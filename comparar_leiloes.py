import argparse
import csv
from pathlib import Path
from typing import Optional

from comparar_mercados import (
    CAMINHO_JOGOS_PY,
    CAMINHO_LUDOPEDIA,
    CONDICAO_LUDOPEDIA_ALVO,
    atualizar_jogos_py,
    carregar_menores_ludopedia,
    normalizar_chave,
    parse_float_ptbr,
)


BASE_DIR: Path = Path(__file__).resolve().parent
CAMINHO_LEILOES_NERDOLADA = BASE_DIR / "monitor_leiloes" / "saida" / "nerdolada_leiloes.csv"
CAMINHO_SAIDA_LEILOES = BASE_DIR / "saida" / "comparacao_leiloes.csv"

CAMPOS_SAIDA_LEILOES = [
    "expira_em",
    "jogo",
    "condicao_leilao",
    "lance_nerdoletas",
    "lances",
    "preco_ludopedia_brl",
    "condicao_ludopedia",
    "brl_por_nerdoleta",
    "nerdoletas_por_brl",
    "status",
    "url_leilao",
    "url_ludopedia",
]


def carregar_leiloes_nerdolada(
    caminho: Path, incluir_encerrados: bool = False
) -> list[dict]:
    """Carrega os leilões salvos da Nerdolada."""
    leiloes: list[dict] = []
    with caminho.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            jogo = (row.get("jogo") or "").strip()
            chave = normalizar_chave(jogo)
            if not chave:
                continue

            status = normalizar_chave(row.get("status") or "ativo")
            if status == "encerrado" and not incluir_encerrados:
                continue

            lance = parse_float_ptbr(row.get("lance_nerdoletas") or "")
            if lance is None or lance <= 0:
                continue

            try:
                lances = int(str(row.get("lances") or "0").strip() or 0)
            except ValueError:
                lances = 0

            leiloes.append(
                {
                    "jogo": jogo,
                    "chave": chave,
                    "lance_nerdoletas": lance,
                    "lances": lances,
                    "condicao_leilao": (row.get("condicao") or "").strip(),
                    "expira_em": (row.get("expira_em") or "").strip(),
                    "status": (row.get("status") or "ativo").strip(),
                    "url_leilao": (row.get("url") or "").strip(),
                }
            )
    return leiloes


def comparar_leiloes(
    condicao_alvo: Optional[str] = CONDICAO_LUDOPEDIA_ALVO,
    atualizar_jogos: bool = True,
    incluir_encerrados: bool = False,
) -> list[dict]:
    if not CAMINHO_LEILOES_NERDOLADA.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {CAMINHO_LEILOES_NERDOLADA}")
    if not CAMINHO_LUDOPEDIA.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {CAMINHO_LUDOPEDIA}")

    leiloes = carregar_leiloes_nerdolada(
        CAMINHO_LEILOES_NERDOLADA, incluir_encerrados=incluir_encerrados
    )
    lp_map = carregar_menores_ludopedia(CAMINHO_LUDOPEDIA, condicao_alvo)

    if atualizar_jogos and leiloes:
        jogos_por_chave = {item["chave"]: {"jogo": item["jogo"]} for item in leiloes}
        jogos_atualizados, total_adicionados = atualizar_jogos_py(
            jogos_por_chave, CAMINHO_JOGOS_PY
        )
        print(
            f"[JOGOS] {CAMINHO_JOGOS_PY} atualizado: {len(jogos_atualizados)} jogo(s) no total "
            f"({total_adicionados} novo(s) adicionado(s))."
        )

    comparacoes: list[dict] = []
    for item in leiloes:
        lp_item = lp_map.get(item["chave"])
        preco_brl = lp_item["preco_brl"] if lp_item else None
        lance_nd = item["lance_nerdoletas"]

        brl_por_nd = (preco_brl / lance_nd) if preco_brl else None
        nd_por_brl = (lance_nd / preco_brl) if preco_brl else None

        comparacoes.append(
            {
                "expira_em": item["expira_em"],
                "jogo": item["jogo"],
                "condicao_leilao": item["condicao_leilao"],
                "lance_nerdoletas": (
                    int(lance_nd) if float(lance_nd).is_integer() else lance_nd
                ),
                "lances": item["lances"],
                "preco_brl": preco_brl,
                "condicao_ludopedia": lp_item["condicao"] if lp_item else "",
                "brl_por_nerdoleta": brl_por_nd,
                "nerdoletas_por_brl": nd_por_brl,
                "status": item["status"],
                "url_leilao": item["url_leilao"],
                "url_ludopedia": lp_item["url_ludopedia"] if lp_item else "",
            }
        )

    # Ordena obrigatoriamente por data/hora de expiração crescente;
    # no empate do mesmo horário, mostra primeiro a melhor relação R$/NL.
    comparacoes.sort(
        key=lambda c: (
            0 if c["expira_em"] else 1,
            c["expira_em"] or "9999-12-31T23:59:59",
            -(c["brl_por_nerdoleta"] or 0.0),
            normalizar_chave(c["jogo"]),
        )
    )

    linhas_csv = [
        {
            "expira_em": c["expira_em"],
            "jogo": c["jogo"],
            "condicao_leilao": c["condicao_leilao"],
            "lance_nerdoletas": c["lance_nerdoletas"],
            "lances": c["lances"],
            "preco_ludopedia_brl": f"{c['preco_brl']:.2f}" if c["preco_brl"] is not None else "",
            "condicao_ludopedia": c["condicao_ludopedia"],
            "brl_por_nerdoleta": (
                f"{c['brl_por_nerdoleta']:.4f}" if c["brl_por_nerdoleta"] is not None else ""
            ),
            "nerdoletas_por_brl": (
                f"{c['nerdoletas_por_brl']:.4f}" if c["nerdoletas_por_brl"] is not None else ""
            ),
            "status": c["status"],
            "url_leilao": c["url_leilao"],
            "url_ludopedia": c["url_ludopedia"],
        }
        for c in comparacoes
    ]

    CAMINHO_SAIDA_LEILOES.parent.mkdir(parents=True, exist_ok=True)
    with CAMINHO_SAIDA_LEILOES.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS_SAIDA_LEILOES)
        writer.writeheader()
        writer.writerows(linhas_csv)

    print(
        f"[CSV] Comparação de leilões salva em {CAMINHO_SAIDA_LEILOES} ({len(linhas_csv)} linha(s))."
    )

    if comparacoes:
        print("\n=== LEILÕES NERDOLADA x LUDOPEDIA (ordenados por expiração) ===")
        for c in comparacoes:
            if c["preco_brl"] is not None:
                comp_str = (
                    f"Ludopedia R$ {c['preco_brl']:.2f} ({c['condicao_ludopedia']}) "
                    f"-> R$ {c['brl_por_nerdoleta']:.4f}/NL"
                )
            else:
                comp_str = "Ludopedia: sem oferta"
            print(
                f"  - {c['expira_em'] or 'sem_data'} | {c['jogo']} ({c['condicao_leilao']}) | "
                f"{c['lance_nerdoletas']} NL ({c['lances']} lance(s)) | {comp_str}"
            )
    else:
        print("\n[AVISO] Nenhum leilão encontrado para comparar.")

    return comparacoes


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compara leilões da Nerdolada com os menores preços da Ludopedia, ordenando pela expiração."
    )
    parser.add_argument(
        "--condicao",
        choices=["novo", "usado"],
        default=CONDICAO_LUDOPEDIA_ALVO,
        help="Filtra condição na Ludopedia (padrão: todas).",
    )
    parser.add_argument(
        "--incluir-encerrados",
        action="store_true",
        help="Inclui leilões já encerrados na comparação.",
    )
    parser.add_argument(
        "--sem-atualizar-jogos",
        action="store_true",
        help="Não adiciona novos jogos dos leilões em ludopedia_monitor/jogos.py.",
    )
    parser.add_argument(
        "--executar-coletas",
        action="store_true",
        help="Executa Nerdolada Leilões -> sincroniza jogos.py -> Ludopedia -> comparação.",
    )
    parser.add_argument(
        "--forcar-ludopedia",
        action="store_true",
        help="Com --executar-coletas, ignora cache de 24h na Ludopedia.",
    )
    args = parser.parse_args()

    if args.executar_coletas:
        from monitor_leiloes.nerdolada_leiloes import executar_coleta_leiloes

        leiloes = executar_coleta_leiloes(incluir_encerrados=args.incluir_encerrados)
        if not args.sem_atualizar_jogos and leiloes:
            jogos_por_chave = {
                normalizar_chave(item.jogo): {"jogo": item.jogo} for item in leiloes
            }
            jogos_atualizados, total_adicionados = atualizar_jogos_py(
                jogos_por_chave, CAMINHO_JOGOS_PY
            )
            print(
                f"[JOGOS] {CAMINHO_JOGOS_PY} atualizado: {len(jogos_atualizados)} jogo(s) "
                f"({total_adicionados} adicionado(s))."
            )

        from ludopedia_monitor.main import executar_monitoramento

        executar_monitoramento(horas_minimas=0.0 if args.forcar_ludopedia else 24.0)

    comparar_leiloes(
        condicao_alvo=args.condicao,
        atualizar_jogos=not args.sem_atualizar_jogos and not args.executar_coletas,
        incluir_encerrados=args.incluir_encerrados,
    )


if __name__ == "__main__":
    main()
