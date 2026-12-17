import argparse
import csv
import importlib
import re
import statistics
import unicodedata
from pathlib import Path
from typing import Optional


BASE_DIR: Path = Path(__file__).resolve().parent
CAMINHO_NERDOLADA = BASE_DIR / "monitor_trocas" / "saida" / "nerdolada_trocas.csv"
CAMINHO_LUDOPEDIA = BASE_DIR / "ludopedia_monitor" / "saida" / "precos_ludopedia.csv"
CAMINHO_SAIDA_COMPARACAO = BASE_DIR / "saida" / "comparacao_mercados.csv"
CAMINHO_JOGOS_PY = BASE_DIR / "ludopedia_monitor" / "jogos.py"

# Opcional: filtrar condição na Ludopedia ("novo", "usado" ou None para qualquer condição)
CONDICAO_LUDOPEDIA_ALVO: Optional[str] = None

# Valores em Nerdoletas >= este limite costumam ser placeholders ("faça sua oferta" / "9999")
LIMITE_PLACEHOLDER_NERDOLETAS: float = 9000.0


def normalizar_chave(texto: str) -> str:
    base = re.sub(r"\s+", " ", (texto or "").replace("\xa0", " ")).strip().lower()
    nfkd = unicodedata.normalize("NFKD", base)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def parse_float_ptbr(valor: str) -> Optional[float]:
    if valor is None:
        return None
    s = str(valor).strip().replace("R$", "").replace("\xa0", "").strip()
    if not s:
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def carregar_menores_nerdolada(caminho: Path) -> dict[str, dict]:
    """Retorna o menor valor em Nerdoletas por jogo normalizado."""
    menores: dict[str, dict] = {}
    with caminho.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            jogo = (row.get("jogo") or "").strip()
            chave = normalizar_chave(jogo)
            if not chave:
                continue

            status = normalizar_chave(row.get("status") or "ativo")
            if status in ("cancelado", "trocado", "vendido", "concluido", "finalizado", "encerrado"):
                continue

            val = parse_float_ptbr(row.get("valor_nerdoletas") or "")
            if val is None or val <= 0:
                continue

            atual = menores.get(chave)
            if atual is None or val < atual["valor_nerdoletas"]:
                menores[chave] = {
                    "jogo": jogo,
                    "chave": chave,
                    "valor_nerdoletas": val,
                    "vendedor": (row.get("vendedor") or "").strip(),
                    "url_nerdolada": (row.get("url") or "").strip(),
                }
    return menores


def carregar_menores_ludopedia(
    caminho: Path, condicao_alvo: Optional[str] = None
) -> dict[str, dict]:
    """Retorna o menor preço em R$ por jogo normalizado na Ludopedia."""
    menores: dict[str, dict] = {}
    cond_filtro = normalizar_chave(condicao_alvo) if condicao_alvo else None

    with caminho.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            jogo = (row.get("jogo") or "").strip()
            chave = normalizar_chave(jogo)
            if not chave:
                continue

            condicao = normalizar_chave(row.get("condicao") or "")
            if cond_filtro and condicao != cond_filtro:
                continue

            preco = parse_float_ptbr(row.get("preco") or "")
            if preco is None or preco <= 0:
                continue

            atual = menores.get(chave)
            if atual is None or preco < atual["preco_brl"]:
                menores[chave] = {
                    "jogo": jogo,
                    "chave": chave,
                    "preco_brl": preco,
                    "condicao": (row.get("condicao") or "").strip(),
                    "titulo_anuncio": (row.get("titulo_anuncio") or "").strip(),
                    "url_ludopedia": (row.get("url") or "").strip(),
                }
    return menores


def atualizar_jogos_py(
    jogos_nerdolada: dict[str, dict], caminho_jogos_py: Path
) -> tuple[list[dict], int]:
    """
    Preserva todos os jogos já existentes em JOGOS (e suas URLs)
    e adiciona apenas os jogos da Nerdolada que ainda não estavam na lista.
    """
    import ludopedia_monitor.jogos as jogos_mod

    importlib.reload(jogos_mod)
    jogos_atuais = jogos_mod.JOGOS

    nova_lista: list[dict] = []
    chaves_existentes: set[str] = set()

    for item in jogos_atuais:
        nome_atual = (item.get("nome") or "").strip()
        chave = normalizar_chave(nome_atual)
        if not chave or chave in chaves_existentes:
            continue
        chaves_existentes.add(chave)
        nova_lista.append(
            {
                "nome": nome_atual,
                "url": item.get("url"),
            }
        )

    adicionados = 0
    for chave, info in jogos_nerdolada.items():
        if chave in chaves_existentes:
            continue
        chaves_existentes.add(chave)
        nova_lista.append(
            {
                "nome": info["jogo"],
                "url": None,
            }
        )
        adicionados += 1

    linhas = [
        "from typing import TypedDict",
        "",
        "",
        "class ItemJogo(TypedDict):",
        "    nome: str",
        "    url: str | None",
        "",
        "",
        "JOGOS: list[ItemJogo] = [",
    ]
    for item in nova_lista:
        nome_repr = repr(item["nome"])
        url_repr = repr(item["url"])
        linhas.append(f'    {{"nome": {nome_repr}, "url": {url_repr}}},')
    linhas.append("]")
    linhas.append("")

    caminho_jogos_py.parent.mkdir(parents=True, exist_ok=True)
    caminho_jogos_py.write_text("\n".join(linhas), encoding="utf-8")
    importlib.invalidate_caches()
    importlib.reload(jogos_mod)
    return nova_lista, adicionados


def marcar_outliers(pares: list[dict]) -> None:
    """
    Marca placeholders (ex.: >= 9000 Nerdoletas) e outliers estatísticos (IQR de R$/NL)
    diretamente em cada item pareado.
    """
    candidatos = [
        p
        for p in pares
        if p["brl_por_nerdoleta"] is not None
        and p["valor_nerdoletas"] < LIMITE_PLACEHOLDER_NERDOLETAS
    ]

    limite_inf = None
    limite_sup = None
    if len(candidatos) >= 5:
        valores = sorted(p["brl_por_nerdoleta"] for p in candidatos)
        q1, _, q3 = statistics.quantiles(valores, n=4)
        iqr = q3 - q1
        limite_inf = q1 - 1.5 * iqr
        limite_sup = q3 + 1.5 * iqr

    for p in pares:
        if p["valor_nerdoletas"] >= LIMITE_PLACEHOLDER_NERDOLETAS:
            p["outlier"] = "placeholder"
        elif (
            p["brl_por_nerdoleta"] is not None
            and limite_inf is not None
            and limite_sup is not None
            and (p["brl_por_nerdoleta"] < limite_inf or p["brl_por_nerdoleta"] > limite_sup)
        ):
            p["outlier"] = "outlier_iqr"
        else:
            p["outlier"] = ""


def _resumir_bloco_estatisticas(titulo: str, itens: list[dict]) -> None:
    if not itens:
        return
    razoes_brl_nd = [p["brl_por_nerdoleta"] for p in itens]
    razoes_nd_brl = [p["nerdoletas_por_brl"] for p in itens]
    soma_brl = sum(p["preco_brl"] for p in itens)
    soma_nd = sum(p["valor_nerdoletas"] for p in itens)
    ponderada_brl_nd = soma_brl / soma_nd if soma_nd else 0.0
    ponderada_nd_brl = soma_nd / soma_brl if soma_brl else 0.0

    print(f"\n--- {titulo} ({len(itens)} jogo(s)) ---")
    print(
        f"1 Nerdoleta ≈ R$ {statistics.median(razoes_brl_nd):.4f} (mediana) | "
        f"R$ {statistics.mean(razoes_brl_nd):.4f} (média) | "
        f"R$ {ponderada_brl_nd:.4f} (ponderada)"
    )
    print(
        f"R$ 1,00 ≈ {statistics.median(razoes_nd_brl):.4f} NL (mediana) | "
        f"{statistics.mean(razoes_nd_brl):.4f} NL (média) | "
        f"{ponderada_nd_brl:.4f} NL (ponderada)"
    )


def comparar_mercados(
    condicao_alvo: Optional[str] = CONDICAO_LUDOPEDIA_ALVO,
    atualizar_jogos: bool = True,
    ordenar_por: str = "melhor_taxa",
) -> list[dict]:
    if not CAMINHO_NERDOLADA.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {CAMINHO_NERDOLADA}")
    if not CAMINHO_LUDOPEDIA.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {CAMINHO_LUDOPEDIA}")

    nd_map = carregar_menores_nerdolada(CAMINHO_NERDOLADA)
    lp_map = carregar_menores_ludopedia(CAMINHO_LUDOPEDIA, condicao_alvo)

    if atualizar_jogos:
        jogos_atualizados, total_adicionados = atualizar_jogos_py(nd_map, CAMINHO_JOGOS_PY)
        print(
            f"[JOGOS] {CAMINHO_JOGOS_PY} atualizado: {len(jogos_atualizados)} jogo(s) no total "
            f"({total_adicionados} novo(s) adicionado(s), nenhum removido)."
        )

    pares: list[dict] = []
    for chave, nd_item in nd_map.items():
        lp_item = lp_map.get(chave)
        preco_brl = lp_item["preco_brl"] if lp_item else None
        val_nd = nd_item["valor_nerdoletas"]

        brl_por_nd = (preco_brl / val_nd) if preco_brl else None
        nd_por_brl = (val_nd / preco_brl) if preco_brl else None

        pares.append(
            {
                "jogo": nd_item["jogo"],
                "valor_nerdoletas": val_nd,
                "preco_brl": preco_brl,
                "condicao_ludopedia": lp_item["condicao"] if lp_item else "",
                "brl_por_nerdoleta": brl_por_nd,
                "nerdoletas_por_brl": nd_por_brl,
                "vendedor_nerdolada": nd_item["vendedor"],
                "url_nerdolada": nd_item["url_nerdolada"],
                "url_ludopedia": lp_item["url_ludopedia"] if lp_item else "",
                "outlier": "",
            }
        )

    marcar_outliers(pares)

    if ordenar_por == "valor_nd":
        pares.sort(key=lambda p: (p["valor_nerdoletas"], p["jogo"].lower()))
    elif ordenar_por == "jogo":
        pares.sort(key=lambda p: normalizar_chave(p["jogo"]))
    else:
        pares.sort(
            key=lambda p: (
                0 if (p["brl_por_nerdoleta"] is not None and not p["outlier"]) else (1 if p["brl_por_nerdoleta"] is not None else 2),
                -(p["brl_por_nerdoleta"] or 0.0),
                p["valor_nerdoletas"],
            )
        )

    comparacoes_csv = [
        {
            "jogo": p["jogo"],
            "valor_nerdoletas": (
                int(p["valor_nerdoletas"])
                if float(p["valor_nerdoletas"]).is_integer()
                else p["valor_nerdoletas"]
            ),
            "preco_ludopedia_brl": f"{p['preco_brl']:.2f}" if p["preco_brl"] is not None else "",
            "condicao_ludopedia": p["condicao_ludopedia"],
            "brl_por_nerdoleta": (
                f"{p['brl_por_nerdoleta']:.4f}" if p["brl_por_nerdoleta"] is not None else ""
            ),
            "nerdoletas_por_brl": (
                f"{p['nerdoletas_por_brl']:.4f}" if p["nerdoletas_por_brl"] is not None else ""
            ),
            "vendedor_nerdolada": p["vendedor_nerdolada"],
            "outlier": p["outlier"],
            "url_nerdolada": p["url_nerdolada"],
            "url_ludopedia": p["url_ludopedia"],
        }
        for p in pares
    ]

    CAMINHO_SAIDA_COMPARACAO.parent.mkdir(parents=True, exist_ok=True)
    with CAMINHO_SAIDA_COMPARACAO.open("w", newline="", encoding="utf-8") as f:
        fieldnames = [
            "jogo",
            "valor_nerdoletas",
            "preco_ludopedia_brl",
            "condicao_ludopedia",
            "brl_por_nerdoleta",
            "nerdoletas_por_brl",
            "vendedor_nerdolada",
            "outlier",
            "url_nerdolada",
            "url_ludopedia",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(comparacoes_csv)

    print(
        f"[CSV] Comparação salva em {CAMINHO_SAIDA_COMPARACAO} ({len(comparacoes_csv)} linha(s))."
    )

    pareados = [p for p in pares if p["brl_por_nerdoleta"] is not None]
    if pareados:
        limpos = [p for p in pareados if not p["outlier"]]
        outliers = [p for p in pareados if p["outlier"]]
        print("\n=== CONVERSÃO MÉDIA NERDOLETA <-> REAL ===")
        if limpos:
            _resumir_bloco_estatisticas("Base filtrada (sem outliers/placeholders)", limpos)
        _resumir_bloco_estatisticas("Todos os jogos pareados", pareados)
        _resumir_bloco_estatisticas(
            "Somente Ludopedia: usado",
            [p for p in limpos if normalizar_chave(p["condicao_ludopedia"]) == "usado"],
        )
        _resumir_bloco_estatisticas(
            "Somente Ludopedia: novo",
            [p for p in limpos if normalizar_chave(p["condicao_ludopedia"]) == "novo"],
        )

        if outliers:
            print("\n[OUTLIERS/PLACEHOLDERS DETECTADOS]")
            for o in outliers:
                print(
                    f"  - {o['jogo']}: {int(o['valor_nerdoletas'])} NL vs R$ {o['preco_brl']:.2f} "
                    f"({o['brl_por_nerdoleta']:.4f} R$/NL) [{o['outlier']}]"
                )

        if limpos:
            melhores = sorted(limpos, key=lambda x: x["brl_por_nerdoleta"], reverse=True)[:5]
            print("\n=== TOP 5 MELHORES OPORTUNIDADES (maior R$/Nerdoleta) ===")
            for m in melhores:
                print(
                    f"  - {m['jogo']}: {int(m['valor_nerdoletas'])} NL vs R$ {m['preco_brl']:.2f} "
                    f"({m['condicao_ludopedia']}) -> R$ {m['brl_por_nerdoleta']:.4f}/NL"
                )
    else:
        print("\n[AVISO] Nenhum jogo coincidiu entre as duas bases para calcular a conversão.")

    return pares


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compara preços entre Nerdolada (Nerdoletas) e Ludopedia (R$)."
    )
    parser.add_argument(
        "--condicao",
        choices=["novo", "usado"],
        default=CONDICAO_LUDOPEDIA_ALVO,
        help="Filtra condição na Ludopedia (padrão: todas).",
    )
    parser.add_argument(
        "--sem-atualizar-jogos",
        action="store_true",
        help="Não adiciona jogos novos da Nerdolada em ludopedia_monitor/jogos.py.",
    )
    parser.add_argument(
        "--executar-coletas",
        action="store_true",
        help="Executa Nerdolada -> sincroniza jogos.py -> Ludopedia -> comparação.",
    )
    parser.add_argument(
        "--forcar-ludopedia",
        action="store_true",
        help="Com --executar-coletas, ignora cache de 24h na Ludopedia.",
    )
    parser.add_argument(
        "--ordenar",
        choices=["melhor_taxa", "valor_nd", "jogo"],
        default="melhor_taxa",
        help="Critério de ordenação do CSV de comparação (padrão: melhor_taxa).",
    )
    args = parser.parse_args()

    if args.executar_coletas:
        from monitor_trocas.nerdolada_trocas import executar_coleta_trocas

        executar_coleta_trocas()
        if not args.sem_atualizar_jogos:
            nd_map = carregar_menores_nerdolada(CAMINHO_NERDOLADA)
            jogos_atualizados, total_adicionados = atualizar_jogos_py(nd_map, CAMINHO_JOGOS_PY)
            print(
                f"[JOGOS] {CAMINHO_JOGOS_PY} atualizado: {len(jogos_atualizados)} jogo(s) "
                f"({total_adicionados} adicionado(s))."
            )

        from ludopedia_monitor.main import executar_monitoramento

        executar_monitoramento(horas_minimas=0.0 if args.forcar_ludopedia else 24.0)

    comparar_mercados(
        condicao_alvo=args.condicao,
        atualizar_jogos=not args.sem_atualizar_jogos and not args.executar_coletas,
        ordenar_por=args.ordenar,
    )


if __name__ == "__main__":
    main()
