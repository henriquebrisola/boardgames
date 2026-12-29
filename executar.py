import argparse
from concurrent.futures import ThreadPoolExecutor
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from alerta_outliers import notificar_outliers
from analise_ia import gerar_analise_ia
from colecao.ludopedia_colecao import (
    CAMINHO_COLECAO_CSV,
    atualizar_colecao_ludopedia,
    carregar_colecao_csv,
)
from comparador import (
    gerar_comparacao_unificada,
    imprimir_resumo_unificado,
    sincronizar_jogos_py,
)
from monitor_caixas.nerdolada_caixas import (
    avaliar_caixas_premiadas,
    coletar_caixas_premiadas,
    executar_analise_caixas,
    imprimir_resumo_caixas,
    parse_premio_nerdoletas,
)
from monitor_leiloes.nerdolada_leiloes import executar_coleta_leiloes
from monitor_lojas.config import (
    CACHE_COLECAO_HORAS,
    CACHE_NERDOPEDIA_HORAS,
    LUDOPEDIA_ACCESS_TOKEN,
    MAX_JOGOS_POR_EXECUCAO,
    MAX_WORKERS,
)
from monitor_lojas.main import executar_monitoramento
from monitor_nerdopedia.nerdolada_jogos import (
    CAMINHO_CATALOGO_CSV as CAMINHO_NERDOPEDIA_CSV,
    carregar_medias_leilao_csv,
    coletar_medias_leilao_nerdolada,
)
from monitor_trocas.nerdolada_trocas import executar_coleta_trocas
from painel_html import CAMINHO_PAINEL_HTML, gerar_painel_html


def _arquivo_esta_fresco(caminho: Path, max_horas: float) -> bool:
    """Retorna True se o arquivo existe, não está vazio e foi modificado dentro da janela."""
    if max_horas <= 0 or not caminho.exists():
        return False
    try:
        st = caminho.stat()
        if st.st_size <= 0:
            return False
        mod_dt = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
        return (datetime.now(timezone.utc) - mod_dt) < timedelta(hours=max_horas)
    except OSError:
        return False


def executar_tudo(
    so_comparar: bool = False,
    so_caixas: bool = False,
    sem_caixas: bool = False,
    sem_nerdopedia: bool = False,
    forcar_precos: bool = False,
    horas_cache: float = 24.0,
    incluir_colecao: bool = False,
    incluir_encerrados: bool = False,
    apenas_ludopedia: bool = False,
    ordenar_por: str = "oportunidade",
    sem_painel: bool = False,
    sem_outliers_email: bool = False,
    max_workers: int = MAX_WORKERS,
) -> dict:
    t_inicio_total = time.perf_counter()
    tempos_etapas: dict[str, float] = {}
    etapas_puladas: list[str] = []

    if so_caixas:
        t0 = time.perf_counter()
        caixas = executar_analise_caixas(consultar_faltantes=True)
        tempos_etapas["caixas_avaliacao"] = round(time.perf_counter() - t0, 3)
        imprimir_resumo_caixas(caixas)

        t0 = time.perf_counter()
        analise = gerar_analise_ia({"caixas_premiadas": caixas})
        tempos_etapas["analise_ia"] = round(time.perf_counter() - t0, 3)

        resumo_cx = {
            "caixas_premiadas": caixas,
            "analise_ia": analise,
            "tempos_etapas": tempos_etapas,
            "etapas_puladas": etapas_puladas,
        }
        if not sem_painel:
            t0 = time.perf_counter()
            gerar_painel_html(resumo_cx, caminho_saida=CAMINHO_PAINEL_HTML)
            tempos_etapas["painel_html"] = round(time.perf_counter() - t0, 3)
        if not sem_outliers_email:
            t0 = time.perf_counter()
            resumo_cx["outliers_resultado"] = notificar_outliers(resumo_cx)
            tempos_etapas["alerta_outliers"] = round(time.perf_counter() - t0, 3)
        tempos_etapas["total"] = round(time.perf_counter() - t_inicio_total, 3)
        return resumo_cx

    caixas_coletadas = None
    if not so_comparar:
        # 1..4) Coletas iniciais independentes executadas em paralelo (com cache condicional)
        def _run_colecao():
            t0 = time.perf_counter()
            pulada = None
            if not forcar_precos and _arquivo_esta_fresco(CAMINHO_COLECAO_CSV, CACHE_COLECAO_HORAS):
                res_c = carregar_colecao_csv()
                pulada = f"colecao (cache < {CACHE_COLECAO_HORAS:.0f}h)"
                print(f"[CACHE] Coleção recente (< {CACHE_COLECAO_HORAS:.0f}h); pulando consulta à API.")
            elif LUDOPEDIA_ACCESS_TOKEN:
                res_c = atualizar_colecao_ludopedia()
            else:
                print("[AVISO] LUDOPEDIA_ACCESS_TOKEN ausente; usando coleção em cache se existir.")
                res_c = carregar_colecao_csv()
                pulada = "colecao (sem token)"
            return res_c, round(time.perf_counter() - t0, 3), pulada

        def _run_trocas():
            t0 = time.perf_counter()
            res_t = executar_coleta_trocas()
            return res_t, round(time.perf_counter() - t0, 3)

        def _run_leiloes():
            t0 = time.perf_counter()
            res_l = executar_coleta_leiloes(incluir_encerrados=incluir_encerrados)
            return res_l, round(time.perf_counter() - t0, 3)

        def _run_caixas_list():
            if sem_caixas:
                return None, [], 0.0
            t0 = time.perf_counter()
            try:
                cx = coletar_caixas_premiadas()
                nomes = list(
                    dict.fromkeys(
                        j
                        for c in cx
                        for j in (*c.jogos, *c.jogos_caixa_extra)
                        if parse_premio_nerdoletas(j) is None
                    )
                )
                return cx, nomes, round(time.perf_counter() - t0, 3)
            except Exception as exc:
                print(f"[AVISO] Falha ao coletar caixas premiadas: {exc}")
                return None, [], round(time.perf_counter() - t0, 3)

        def _run_nerdopedia():
            if sem_nerdopedia:
                return [], 0.0, None
            t0 = time.perf_counter()
            if not forcar_precos and _arquivo_esta_fresco(CAMINHO_NERDOPEDIA_CSV, CACHE_NERDOPEDIA_HORAS):
                medias = carregar_medias_leilao_csv()
                nomes = [m["jogo"] for m in medias if m.get("jogo")]
                pulada = f"nerdopedia (cache < {CACHE_NERDOPEDIA_HORAS:.0f}h)"
                print(
                    f"[CACHE] Nerdopedia recente (< {CACHE_NERDOPEDIA_HORAS:.0f}h, "
                    f"{len(medias)} jogos); pulando scraping de /jogos."
                )
                return nomes, round(time.perf_counter() - t0, 3), pulada
            try:
                medias = coletar_medias_leilao_nerdolada()
                nomes = [m["jogo"] for m in medias if m.get("jogo")]
                return nomes, round(time.perf_counter() - t0, 3), None
            except Exception as exc:
                print(f"[AVISO] Falha ao coletar médias de leilão da Nerdopedia: {exc}")
                return [], round(time.perf_counter() - t0, 3), None

        with ThreadPoolExecutor(max_workers=5) as pool:
            f_col = pool.submit(_run_colecao)
            f_tro = pool.submit(_run_trocas)
            f_lei = pool.submit(_run_leiloes)
            f_cxl = pool.submit(_run_caixas_list)
            f_nrd = pool.submit(_run_nerdopedia)

            (itens_col, chaves_tenho, chaves_favoritos), tempos_etapas["colecao"], p_col = f_col.result()
            if p_col:
                etapas_puladas.append(p_col)
            trocas, tempos_etapas["trocas"] = f_tro.result()
            leiloes, tempos_etapas["leiloes"] = f_lei.result()
            caixas_coletadas, nomes_caixas, t_cxl = f_cxl.result()
            if not sem_caixas:
                tempos_etapas["caixas_listagem"] = t_cxl
            nomes_nerdopedia, t_nrd, p_nrd = f_nrd.result()
            if not sem_nerdopedia:
                tempos_etapas["nerdopedia"] = t_nrd
            if p_nrd:
                etapas_puladas.append(p_nrd)

        chaves_colecao = chaves_tenho | chaves_favoritos
        nomes_desejos = [
            i["nome"]
            for i in itens_col
            if i.get("desejo", "").lower() == "sim"
        ]

        # 5) Sincronização de jogos e coleta multi-loja (incremental por padrão)
        t0 = time.perf_counter()
        nomes_trocas = [a.jogo for a in trocas]
        nomes_leiloes = [l.jogo for l in leiloes]
        nomes_para_monitorar = (
            nomes_trocas + nomes_leiloes + nomes_caixas + nomes_desejos + nomes_nerdopedia
        )
        jogos_lista, adicionados = sincronizar_jogos_py(
            nomes_para_monitorar,
            chaves_colecao=chaves_colecao,
            nomes_obrigatorios=nomes_caixas,
        )
        print(
            f"[JOGOS] {len(jogos_lista)} jogo(s) monitorado(s) ({adicionados} novo(s))."
        )
        tempos_etapas["sincronizar_jogos"] = round(time.perf_counter() - t0, 3)

        # Prioridade: 0=trocas, 1=leilões, 2=caixas, 3=desejos, 4=nerdopedia (demais: mais antigos primeiro)
        prioridades: dict[str, int] = {}
        for rank, grupo in enumerate(
            (nomes_trocas, nomes_leiloes, nomes_caixas, nomes_desejos, nomes_nerdopedia)
        ):
            for nome in grupo:
                prioridades.setdefault(nome, rank)

        t0 = time.perf_counter()
        executar_monitoramento(
            horas_minimas=0.0 if forcar_precos else horas_cache,
            consultar_varejo=not apenas_ludopedia,
            max_workers=max_workers,
            prioridades=prioridades,
            max_jogos=None if forcar_precos else MAX_JOGOS_POR_EXECUCAO,
        )
        tempos_etapas["monitor_lojas"] = round(time.perf_counter() - t0, 3)
    else:
        etapas_puladas.append("coletas_online (--so-comparar)")

    # 6) Comparação unificada
    t0 = time.perf_counter()
    resumo = gerar_comparacao_unificada(
        incluir_colecao=incluir_colecao,
        incluir_encerrados=incluir_encerrados,
        ordenar_por=ordenar_por,
    )
    tempos_etapas["comparador"] = round(time.perf_counter() - t0, 3)
    imprimir_resumo_unificado(resumo)

    # 7) Avaliação de Caixas Premiadas (evita reconsultar jogos que já passaram por monitor_lojas)
    if not sem_caixas:
        t0 = time.perf_counter()
        try:
            taxa_nl = resumo.get("mediana_brl_nl")
            if caixas_coletadas is not None:
                caixas = avaliar_caixas_premiadas(
                    caixas_coletadas,
                    consultar_faltantes=False,
                    brl_por_nerdoleta=taxa_nl,
                )
            else:
                caixas = executar_analise_caixas(
                    consultar_faltantes=False,
                    brl_por_nerdoleta=taxa_nl,
                )
            resumo["caixas_premiadas"] = caixas
            imprimir_resumo_caixas(caixas)
        except Exception as exc:
            print(f"[AVISO] Falha ao analisar caixas premiadas: {exc}")
        tempos_etapas["caixas_avaliacao"] = round(time.perf_counter() - t0, 3)

    # 8) Análise por IA + Painel HTML
    if not sem_painel:
        t0 = time.perf_counter()
        resumo["analise_ia"] = gerar_analise_ia(resumo)
        tempos_etapas["analise_ia"] = round(time.perf_counter() - t0, 3)

        t0 = time.perf_counter()
        gerar_painel_html(resumo, caminho_saida=CAMINHO_PAINEL_HTML)
        tempos_etapas["painel_html"] = round(time.perf_counter() - t0, 3)

    # 9) Notificação por e-mail APENAS para outliers inéditos
    if not sem_outliers_email:
        t0 = time.perf_counter()
        resumo["outliers_resultado"] = notificar_outliers(resumo)
        tempos_etapas["alerta_outliers"] = round(time.perf_counter() - t0, 3)

    tempos_etapas["total"] = round(time.perf_counter() - t_inicio_total, 3)
    resumo["tempos_etapas"] = tempos_etapas
    resumo["etapas_puladas"] = etapas_puladas

    print(
        "[PERF] Tempo total: "
        f"{tempos_etapas['total']:.2f}s | "
        + " · ".join(f"{k}={v:.2f}s" for k, v in tempos_etapas.items() if k != "total")
    )
    return resumo


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Comando único: atualiza coleção, coleta lojas/Nerdolada, gera painel HTML e notifica outliers."
    )
    parser.add_argument(
        "--so-comparar",
        action="store_true",
        help="Não faz novas coletas online; recalcula alertas e regenera site/index.html com os CSVs atuais.",
    )
    parser.add_argument(
        "--so-caixas",
        action="store_true",
        help="Executa apenas a análise das Caixas Premiadas da Nerdolada.",
    )
    parser.add_argument(
        "--sem-caixas",
        action="store_true",
        help="Pula a análise das Caixas Premiadas na execução completa.",
    )
    parser.add_argument(
        "--sem-nerdopedia",
        action="store_true",
        help="Pula a coleta de médias de leilões encerrados em /jogos na execução completa.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignora caches (coleção, Nerdopedia e 24h de preços) e recoleta tudo.",
    )
    parser.add_argument(
        "--horas",
        type=float,
        default=24.0,
        help="Janela do cache de preços em horas (padrão: 24).",
    )
    parser.add_argument(
        "--incluir-colecao",
        action="store_true",
        help="Mantém nos resultados os jogos da coleção (Tenho e Favoritos).",
    )
    parser.add_argument(
        "--incluir-encerrados",
        action="store_true",
        help="Inclui leilões já encerrados.",
    )
    parser.add_argument(
        "--apenas-ludopedia",
        action="store_true",
        help="Consulta apenas a Ludopedia (pula Amazon, Mercado Livre e lojas parceiras).",
    )
    parser.add_argument(
        "--ordenar",
        choices=["oportunidade", "expiracao", "jogo"],
        default="oportunidade",
        help="Ordenação da saída unificada (padrão: oportunidade).",
    )
    parser.add_argument(
        "--sem-painel",
        action="store_true",
        help="Não gera o painel HTML interativo em site/index.html.",
    )
    parser.add_argument(
        "--sem-outliers-email",
        action="store_true",
        help="Não envia e-mail de notificação de outliers.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=MAX_WORKERS,
        help=f"Workers paralelos na coleta multi-loja (padrão: {MAX_WORKERS}).",
    )
    args = parser.parse_args()

    executar_tudo(
        so_comparar=args.so_comparar,
        so_caixas=args.so_caixas,
        sem_caixas=args.sem_caixas,
        sem_nerdopedia=args.sem_nerdopedia,
        forcar_precos=args.force,
        horas_cache=args.horas,
        incluir_colecao=args.incluir_colecao,
        incluir_encerrados=args.incluir_encerrados,
        apenas_ludopedia=args.apenas_ludopedia,
        ordenar_por=args.ordenar,
        sem_painel=args.sem_painel,
        sem_outliers_email=args.sem_outliers_email,
        max_workers=args.workers,
    )


if __name__ == "__main__":
    main()
