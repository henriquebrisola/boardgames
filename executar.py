import argparse

from analise_ia import gerar_analise_ia
from colecao.ludopedia_colecao import atualizar_colecao_ludopedia, carregar_colecao_csv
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
)
from monitor_leiloes.nerdolada_leiloes import executar_coleta_leiloes
from monitor_lojas.config import LUDOPEDIA_ACCESS_TOKEN, MAX_WORKERS
from monitor_lojas.main import executar_monitoramento
from monitor_nerdopedia.nerdolada_jogos import coletar_medias_leilao_nerdolada
from monitor_trocas.nerdolada_trocas import executar_coleta_trocas
from notificador import enviar_email_caixas, enviar_email_resumo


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
    enviar_email: bool = False,
    somente_com_alertas: bool = False,
    max_workers: int = MAX_WORKERS,
) -> dict:
    if so_caixas:
        caixas = executar_analise_caixas(consultar_faltantes=True)
        imprimir_resumo_caixas(caixas)
        analise = gerar_analise_ia({"caixas_premiadas": caixas})
        if enviar_email:
            enviar_email_caixas(
                caixas,
                somente_com_alertas=somente_com_alertas,
                analise_ia=analise,
            )
        return {"caixas_premiadas": caixas, "analise_ia": analise}

    caixas_coletadas = None
    if not so_comparar:
        nomes_desejos: list[str] = []
        if LUDOPEDIA_ACCESS_TOKEN:
            itens_col, chaves_tenho, chaves_favoritos = atualizar_colecao_ludopedia()
        else:
            print("[AVISO] LUDOPEDIA_ACCESS_TOKEN ausente; usando coleção em cache se existir.")
            itens_col, chaves_tenho, chaves_favoritos = carregar_colecao_csv()

        chaves_colecao = chaves_tenho | chaves_favoritos
        nomes_desejos = [
            i["nome"]
            for i in itens_col
            if i.get("desejo", "").lower() == "sim"
        ]

        trocas = executar_coleta_trocas()
        leiloes = executar_coleta_leiloes(incluir_encerrados=incluir_encerrados)

        nomes_caixas: list[str] = []
        if not sem_caixas:
            try:
                caixas_coletadas = coletar_caixas_premiadas()
                nomes_caixas = [j for c in caixas_coletadas for j in c.jogos]
            except Exception as exc:
                print(f"[AVISO] Falha ao coletar caixas premiadas: {exc}")

        nomes_nerdopedia: list[str] = []
        if not sem_nerdopedia:
            try:
                medias_leilao = coletar_medias_leilao_nerdolada()
                nomes_nerdopedia = [m["jogo"] for m in medias_leilao if m.get("jogo")]
            except Exception as exc:
                print(f"[AVISO] Falha ao coletar médias de leilão da Nerdopedia: {exc}")

        nomes_trocas = [a.jogo for a in trocas]
        nomes_leiloes = [l.jogo for l in leiloes]
        nomes_para_monitorar = (
            nomes_trocas + nomes_leiloes + nomes_caixas + nomes_desejos + nomes_nerdopedia
        )
        jogos_lista, adicionados = sincronizar_jogos_py(
            nomes_para_monitorar, chaves_colecao=chaves_colecao
        )
        print(
            f"[JOGOS] {len(jogos_lista)} jogo(s) monitorado(s) ({adicionados} novo(s))."
        )

        # Prioridade: 0=trocas, 1=leilões, 2=caixas, 3=desejos, 4=nerdopedia (demais: mais antigos primeiro)
        prioridades: dict[str, int] = {}
        for rank, grupo in enumerate(
            (nomes_trocas, nomes_leiloes, nomes_caixas, nomes_desejos, nomes_nerdopedia)
        ):
            for nome in grupo:
                prioridades.setdefault(nome, rank)

        executar_monitoramento(
            horas_minimas=0.0 if forcar_precos else horas_cache,
            consultar_varejo=not apenas_ludopedia,
            max_workers=max_workers,
            prioridades=prioridades,
        )

    resumo = gerar_comparacao_unificada(
        incluir_colecao=incluir_colecao,
        incluir_encerrados=incluir_encerrados,
        ordenar_por=ordenar_por,
    )
    imprimir_resumo_unificado(resumo)

    if not sem_caixas and not so_comparar:
        try:
            if caixas_coletadas is not None:
                caixas = avaliar_caixas_premiadas(
                    caixas_coletadas, consultar_faltantes=True
                )
            else:
                caixas = executar_analise_caixas(consultar_faltantes=True)
            resumo["caixas_premiadas"] = caixas
            imprimir_resumo_caixas(caixas)
        except Exception as exc:
            print(f"[AVISO] Falha ao analisar caixas premiadas: {exc}")

    if enviar_email:
        resumo["analise_ia"] = gerar_analise_ia(resumo)
        enviar_email_resumo(
            resumo,
            somente_com_alertas=somente_com_alertas,
        )

    return resumo


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Comando único: atualiza coleção, coleta lojas/Nerdolada, gera comparação unificada e alertas."
    )
    parser.add_argument(
        "--so-comparar",
        action="store_true",
        help="Não faz novas coletas online; apenas gera a comparação unificada com os CSVs atuais.",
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
        help="Ignora o cache de 24h e recoleta os preços de todos os jogos.",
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
        "--enviar-email",
        action="store_true",
        help="Envia o resumo por e-mail via SMTP.",
    )
    parser.add_argument(
        "--somente-com-alertas",
        action="store_true",
        help="Com --enviar-email, só envia o e-mail quando houver alertas de preço barato.",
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
        enviar_email=args.enviar_email,
        somente_com_alertas=args.somente_com_alertas,
        max_workers=args.workers,
    )


if __name__ == "__main__":
    main()
