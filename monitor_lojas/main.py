import argparse
import importlib
from typing import Optional

import requests

try:
    from . import jogos as jogos_mod
    from .coletor import (
        buscar_ofertas_multi_loja_api,
        buscar_ofertas_playwright_detalhado,
        buscar_ofertas_requests,
        dormir_entre_requisicoes,
        filtrar_jogos_para_atualizar,
        salvar_csv,
    )
    from .config import (
        CAMINHO_CSV,
        CAMINHO_DEBUG_HTML,
        LUDOPEDIA_ACCESS_TOKEN,
        MAX_WORKERS,
        USAR_PLAYWRIGHT,
    )
    from .jogos import ItemJogo
    from .parser import Oferta, normalizar_chave
except ImportError:
    import jogos as jogos_mod
    from coletor import (
        buscar_ofertas_multi_loja_api,
        buscar_ofertas_playwright_detalhado,
        buscar_ofertas_requests,
        dormir_entre_requisicoes,
        filtrar_jogos_para_atualizar,
        salvar_csv,
    )
    from config import (
        CAMINHO_CSV,
        CAMINHO_DEBUG_HTML,
        LUDOPEDIA_ACCESS_TOKEN,
        MAX_WORKERS,
        USAR_PLAYWRIGHT,
    )
    from jogos import ItemJogo
    from parser import Oferta, normalizar_chave


def registrar_resultado(
    nome: str, ofertas: list[Oferta], destino: list[Oferta]
) -> None:
    if not ofertas:
        print(f"[{nome}] Nenhuma oferta válida encontrada nas lojas.")
        return

    mais_barata = ofertas[0]
    destino.append(mais_barata)
    print(
        f"[{nome}] Menor preço: R$ {mais_barata.preco:.2f} "
        f"[{mais_barata.loja_menor_preco}] ({mais_barata.condicao}) - {mais_barata.titulo_anuncio}"
    )


def executar_monitoramento(
    horas_minimas: float = 24.0,
    filtro_jogo: Optional[str] = None,
    validar_anuncio: bool = True,
    consultar_varejo: bool = True,
    max_workers: int = MAX_WORKERS,
    prioridades: Optional[dict[str, int]] = None,
    max_jogos: Optional[int] = None,
) -> list[Oferta]:
    importlib.invalidate_caches()
    importlib.reload(jogos_mod)
    jogos_alvo: list[ItemJogo] = list(jogos_mod.JOGOS)

    if filtro_jogo:
        alvo_norm = normalizar_chave(filtro_jogo)
        jogos_alvo = [j for j in jogos_alvo if alvo_norm in normalizar_chave(j["nome"])]
        if not jogos_alvo:
            print(f"[AVISO] Nenhum jogo encontrado em JOGOS para o filtro: '{filtro_jogo}'")
            return []

    todas_mais_baratas: list[Oferta] = []
    jogos_pendentes, _, registros_anteriores = filtrar_jogos_para_atualizar(
        jogos_alvo,
        caminho_csv=CAMINHO_CSV,
        horas_minimas=horas_minimas,
        prioridades=prioridades,
        max_jogos=max_jogos,
    )
    chaves_fallback_leilao: Optional[set[str]] = None
    if prioridades and jogos_pendentes:
        from collections import Counter

        try:
            from .parser import chave_canonica_jogo
        except ImportError:
            from parser import chave_canonica_jogo
        pri_norm = {}
        for k, v in prioridades.items():
            ck = chave_canonica_jogo(k)
            if ck and (ck not in pri_norm or v < pri_norm[ck]):
                pri_norm[ck] = v
        chaves_fallback_leilao = {ck for ck, r in pri_norm.items() if r <= 2}
        nomes_rank = {0: "trocas", 1: "leilões", 2: "caixas", 3: "desejos", 4: "nerdopedia"}
        cont = Counter(pri_norm.get(chave_canonica_jogo(j["nome"]), 5) for j in jogos_pendentes)
        resumo_pri = ", ".join(
            f"{nomes_rank.get(r, 'restantes')}={cont[r]}"
            for r in sorted(cont.keys())
        )
        print(f"[PRIORIDADE] Ordem de coleta ({len(jogos_pendentes)} jogo(s)): {resumo_pri}")
    erros: set[str] = set()

    if LUDOPEDIA_ACCESS_TOKEN:
        mapa_ofertas, erros = buscar_ofertas_multi_loja_api(
            jogos_pendentes,
            validar_anuncio=validar_anuncio,
            consultar_varejo=consultar_varejo,
            max_workers=max_workers,
            caminho_checkpoint_csv=CAMINHO_CSV,
            registros_anteriores=registros_anteriores,
            checkpoint_a_cada=100,
            chaves_fallback_leilao=chaves_fallback_leilao,
        )
        for item in jogos_pendentes:
            nome = item["nome"]
            if nome in erros:
                continue
            registrar_resultado(nome, mapa_ofertas.get(nome, []), todas_mais_baratas)
    elif USAR_PLAYWRIGHT:
        mapa_ofertas, erros = buscar_ofertas_playwright_detalhado(
            jogos_pendentes,
            validar_anuncio=validar_anuncio,
            caminho_csv=None,
            horas_minimas=0.0,
        )
        for item in jogos_pendentes:
            nome = item["nome"]
            if nome in erros:
                continue
            registrar_resultado(nome, mapa_ofertas.get(nome, []), todas_mais_baratas)
    else:
        with requests.Session() as session:
            for idx, item in enumerate(jogos_pendentes):
                nome = item["nome"]
                try:
                    ofertas = buscar_ofertas_requests(
                        session,
                        nome,
                        item.get("url"),
                        debug_html_path=CAMINHO_DEBUG_HTML if idx == 0 else None,
                    )
                    registrar_resultado(nome, ofertas, todas_mais_baratas)
                except requests.RequestException as exc:
                    print(f"[{nome}] Erro na requisição: {exc}")
                    erros.add(nome)

                if idx < len(jogos_pendentes) - 1:
                    dormir_entre_requisicoes()

    if not LUDOPEDIA_ACCESS_TOKEN:
        nomes_consultados_ok = [
            item["nome"] for item in jogos_pendentes if item["nome"] not in erros
        ]
        salvar_csv(
            todas_mais_baratas,
            CAMINHO_CSV,
            registros_anteriores=registros_anteriores,
            jogos_consultados_nomes=nomes_consultados_ok,
        )
    return todas_mais_baratas


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Monitora os menores preços de jogos base (Ludopedia, Amazon, Mercado Livre e lojas)."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignora o cache de 24h e consulta todos os jogos novamente.",
    )
    parser.add_argument(
        "--horas",
        type=float,
        default=24.0,
        help="Janela de cache em horas antes de consultar novamente (padrão: 24).",
    )
    parser.add_argument(
        "--jogo",
        type=str,
        default=None,
        help="Filtra a execução para jogos cujo nome contenha o texto informado.",
    )
    parser.add_argument(
        "--sem-validar-pagina",
        action="store_true",
        help="Não abre a página individual /produto/... na Ludopedia para validação extra.",
    )
    parser.add_argument(
        "--apenas-ludopedia",
        action="store_true",
        help="Consulta apenas a Ludopedia (pula Amazon, Mercado Livre e outras lojas).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=MAX_WORKERS,
        help=f"Quantidade de workers paralelos na coleta multi-loja (padrão: {MAX_WORKERS}).",
    )
    args = parser.parse_args()

    horas = 0.0 if args.force else args.horas
    executar_monitoramento(
        horas_minimas=horas,
        filtro_jogo=args.jogo,
        validar_anuncio=not args.sem_validar_pagina,
        consultar_varejo=not args.apenas_ludopedia,
        max_workers=args.workers,
    )


if __name__ == "__main__":
    main()
