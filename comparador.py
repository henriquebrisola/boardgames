import csv
import importlib
import statistics
from datetime import datetime
from pathlib import Path
from typing import Optional

from colecao.ludopedia_colecao import CAMINHO_COLECAO_CSV, carregar_colecao_csv
from monitor_lojas import jogos as jogos_mod
from monitor_nerdopedia.nerdolada_jogos import (
    CAMINHO_CATALOGO_CSV as CAMINHO_MEDIAS_LEILAO_CSV,
    carregar_medias_leilao_csv,
)
from monitor_lojas.config import (
    ALERTA_DESCONTO_ENTRE_LOJAS_PCT,
    ALERTA_DESCONTO_MEDIANA_90D_PCT,
    ALERTA_QUEDA_HISTORICA_PCT,
    ALERTA_VANTAGEM_NERDOLETA_PCT,
    CAMINHO_CSV as CAMINHO_PRECOS_CSV,
    HORAS_LEILAO_ALERTA,
    LIMITE_PLACEHOLDER_NERDOLETAS,
)
from monitor_lojas.parser import chave_canonica_jogo as normalizar_chave
from monitor_lojas.precos_manuais import PRECOS_MANUAIS


BASE_DIR: Path = Path(__file__).resolve().parent
CAMINHO_TROCAS_CSV = BASE_DIR / "monitor_trocas" / "saida" / "nerdolada_trocas.csv"
CAMINHO_LEILOES_CSV = BASE_DIR / "monitor_leiloes" / "saida" / "nerdolada_leiloes.csv"
CAMINHO_SAIDA_UNIFICADA = BASE_DIR / "comparacao_unificada.csv"
CAMINHO_JOGOS_PY = BASE_DIR / "monitor_lojas" / "jogos.py"

CAMPOS_SAIDA_UNIFICADA = [
    "origem",
    "jogo",
    "favorito",
    "desejo",
    "na_colecao",
    "valor_nerdoletas",
    "lances",
    "expira_em",
    "horas_restantes",
    "menor_preco_brl",
    "loja_menor_preco",
    "condicao_menor_preco",
    "preco_ludopedia_brl",
    "preco_amazon_brl",
    "preco_mercadolivre_brl",
    "preco_outras_lojas_brl",
    "loja_outras",
    "brl_por_nerdoleta",
    "nerdoletas_por_brl",
    "media_leilao_nl",
    "vendas_leilao",
    "alerta_barato",
    "motivo_alerta",
    "vendedor_ou_status",
    "url_nerdolada",
    "url_menor_preco",
]


def parse_float_ptbr(valor: Optional[str]) -> Optional[float]:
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


def _fmt_float(valor: Optional[float], casas: int = 2) -> str:
    return f"{valor:.{casas}f}" if valor is not None else ""


def _parse_expiracao(valor: str) -> Optional[datetime]:
    texto = (valor or "").strip()
    if not texto:
        return None
    try:
        dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def carregar_precos_lojas(caminho: Path = CAMINHO_PRECOS_CSV) -> dict[str, dict]:
    """Carrega os menores preços por jogo (Ludopedia, Amazon, Mercado Livre e outras lojas)."""
    if not caminho.exists():
        return {}
    precos: dict[str, dict] = {}
    with caminho.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            jogo = (row.get("jogo") or "").strip()
            chave = normalizar_chave(jogo)
            if not chave:
                continue

            menor = parse_float_ptbr(row.get("preco"))
            if menor is None or menor <= 0:
                continue

            p_ludo = parse_float_ptbr(row.get("preco_ludopedia_brl"))
            if p_ludo is None and not (row.get("loja_menor_preco") or "").strip():
                p_ludo = menor

            p_amz = parse_float_ptbr(row.get("preco_amazon_brl"))
            p_ml = parse_float_ptbr(row.get("preco_mercadolivre_brl"))
            p_outra = parse_float_ptbr(row.get("preco_outras_lojas_brl"))
            mediana_90d = parse_float_ptbr(row.get("mediana_90d_brl"))
            menor_hist = parse_float_ptbr(row.get("menor_historico_brl"))
            preco_ant = parse_float_ptbr(row.get("preco_anterior_brl"))

            precos[chave] = {
                "jogo": jogo,
                "chave": chave,
                "menor_preco_brl": menor,
                "loja_menor_preco": (row.get("loja_menor_preco") or "Ludopedia").strip(),
                "condicao_menor_preco": (row.get("condicao") or "").strip(),
                "url_menor_preco": (row.get("url") or "").strip(),
                "preco_ludopedia_brl": p_ludo,
                "preco_amazon_brl": p_amz,
                "preco_mercadolivre_brl": p_ml,
                "preco_outras_lojas_brl": p_outra,
                "loja_outras": (row.get("loja_outras") or "").strip(),
                "mediana_90d_brl": mediana_90d,
                "menor_historico_brl": menor_hist,
                "preco_anterior_brl": preco_ant,
            }

    # Último recurso: preenche apenas jogos que não obtiveram preço em nenhuma loja
    for nome_cad, info_m in PRECOS_MANUAIS.items():
        chave_m = normalizar_chave(nome_cad)
        if not chave_m or chave_m in precos:
            continue
        preco_m = parse_float_ptbr(str(info_m.get("preco") or ""))
        if preco_m is None or preco_m <= 0:
            continue
        precos[chave_m] = {
            "jogo": nome_cad,
            "chave": chave_m,
            "menor_preco_brl": preco_m,
            "loja_menor_preco": str(info_m.get("loja") or "Preço manual").strip(),
            "condicao_menor_preco": str(info_m.get("condicao") or "novo").strip(),
            "url_menor_preco": str(info_m.get("url") or "").strip(),
            "preco_ludopedia_brl": None,
            "preco_amazon_brl": None,
            "preco_mercadolivre_brl": None,
            "preco_outras_lojas_brl": preco_m,
            "loja_outras": str(info_m.get("loja") or "Preço manual").strip(),
            "mediana_90d_brl": None,
            "menor_historico_brl": None,
            "preco_anterior_brl": None,
        }

    return precos


def carregar_trocas_menores(caminho: Path = CAMINHO_TROCAS_CSV) -> list[dict]:
    if not caminho.exists():
        return []
    menores: dict[str, dict] = {}
    with caminho.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            jogo = (row.get("jogo") or "").strip()
            chave = normalizar_chave(jogo)
            if not chave:
                continue
            status = normalizar_chave(row.get("status") or "ativo")
            if status in ("cancelado", "trocado", "vendido", "concluido", "finalizado", "encerrado"):
                continue
            val = parse_float_ptbr(row.get("valor_nerdoletas"))
            if val is None or val <= 0:
                continue
            atual = menores.get(chave)
            if atual is None or val < atual["valor_nerdoletas"]:
                menores[chave] = {
                    "origem": "troca",
                    "jogo": jogo,
                    "chave": chave,
                    "valor_nerdoletas": val,
                    "lances": "",
                    "expira_em": "",
                    "horas_restantes": None,
                    "vendedor_ou_status": (row.get("vendedor") or "").strip(),
                    "url_nerdolada": (row.get("url") or "").strip(),
                }
    return list(menores.values())


def carregar_leiloes_ativos(
    caminho: Path = CAMINHO_LEILOES_CSV,
    agora: Optional[datetime] = None,
    incluir_encerrados: bool = False,
) -> list[dict]:
    if not caminho.exists():
        return []
    referencia = agora or datetime.now()
    if referencia.tzinfo is not None:
        referencia = referencia.astimezone().replace(tzinfo=None)

    itens: list[dict] = []
    with caminho.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            jogo = (row.get("jogo") or "").strip()
            chave = normalizar_chave(jogo)
            if not chave:
                continue
            lance = parse_float_ptbr(row.get("lance_nerdoletas"))
            if lance is None or lance <= 0:
                continue

            expira_em = (row.get("expira_em") or "").strip()
            dt_fim = _parse_expiracao(expira_em)
            horas_restantes: Optional[float] = None
            encerrado = normalizar_chave(row.get("status") or "") == "encerrado"
            if dt_fim is not None:
                horas_restantes = (dt_fim - referencia).total_seconds() / 3600.0
                if horas_restantes <= 0:
                    encerrado = True

            if encerrado and not incluir_encerrados:
                continue

            try:
                lances = int(str(row.get("lances") or "0").strip() or 0)
            except ValueError:
                lances = 0

            itens.append(
                {
                    "origem": "leilao",
                    "jogo": jogo,
                    "chave": chave,
                    "valor_nerdoletas": lance,
                    "lances": lances,
                    "expira_em": expira_em,
                    "horas_restantes": round(horas_restantes, 1) if horas_restantes is not None else None,
                    "vendedor_ou_status": "encerrado" if encerrado else "ativo",
                    "url_nerdolada": (row.get("url") or "").strip(),
                }
            )
    return itens


def sincronizar_jogos_py(
    nomes_jogos: list[str],
    chaves_colecao: Optional[set[str]] = None,
    caminho_jogos_py: Path = CAMINHO_JOGOS_PY,
    nomes_obrigatorios: Optional[list[str]] = None,
) -> tuple[list[dict], int]:
    """
    Preserva os jogos existentes em JOGOS e adiciona nomes inéditos que não façam
    parte da coleção (Tenho ou Favoritos). Jogos em `nomes_obrigatorios` (ex.:
    itens de Caixas Premiadas) são sempre monitorados mesmo se estiverem na coleção.
    """
    import monitor_lojas.jogos as jogos_mod

    importlib.invalidate_caches()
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
        nova_lista.append({"nome": nome_atual, "url": item.get("url")})

    chaves_obrigatorias = {
        normalizar_chave(n) for n in (nomes_obrigatorios or []) if (n or "").strip()
    }
    adicionados = 0
    for nome in nomes_jogos:
        nome_limpo = (nome or "").strip()
        chave = normalizar_chave(nome_limpo)
        if not chave or chave in chaves_existentes:
            continue
        if chaves_colecao and chave in chaves_colecao and chave not in chaves_obrigatorias:
            continue
        chaves_existentes.add(chave)
        nova_lista.append({"nome": nome_limpo, "url": None})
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
        linhas.append(f'    {{"nome": {repr(item["nome"])}, "url": {repr(item["url"])}}},')
    linhas.append("]")
    linhas.append("")

    caminho_jogos_py.parent.mkdir(parents=True, exist_ok=True)
    caminho_jogos_py.write_text("\n".join(linhas), encoding="utf-8")
    importlib.invalidate_caches()
    importlib.reload(jogos_mod)
    return nova_lista, adicionados


def avaliar_alerta_reais(info_loja: dict) -> list[str]:
    """
    Retorna motivos caso o jogo esteja muito barato em Reais (R$).
    Ignora descontos extremos suspeitos (> 70% vs 2ª loja/mediana 90d ou
    preço < R$ 25 quando a referência passa de R$ 120), comuns em chaves
    digitais, aluguéis ou acessórios cadastrados incorretamente.
    """
    motivos: list[str] = []
    menor = info_loja["menor_preco_brl"]
    med_90d = info_loja.get("mediana_90d_brl")

    precos_lojas = sorted(
        p
        for p in (
            info_loja.get("preco_ludopedia_brl"),
            info_loja.get("preco_amazon_brl"),
            info_loja.get("preco_mercadolivre_brl"),
            info_loja.get("preco_outras_lojas_brl"),
        )
        if p is not None and p > 0
    )
    segunda_menor = precos_lojas[1] if len(precos_lojas) >= 2 else None
    ref_alta = max(v for v in (med_90d or 0.0, segunda_menor or 0.0))

    if ref_alta > 0:
        if menor < 25.0 and ref_alta > 120.0:
            return []
        if ((ref_alta - menor) / ref_alta) * 100.0 > 70.0:
            return []

    p_ant = info_loja.get("preco_anterior_brl")
    if p_ant and p_ant > menor:
        queda_pct = ((p_ant - menor) / p_ant) * 100.0
        if ALERTA_QUEDA_HISTORICA_PCT <= queda_pct <= 70.0:
            motivos.append(f"-{queda_pct:.0f}% vs coleta anterior (era R$ {p_ant:.2f})")

    if med_90d and med_90d > menor:
        desc_90d = ((med_90d - menor) / med_90d) * 100.0
        if desc_90d >= ALERTA_DESCONTO_MEDIANA_90D_PCT:
            motivos.append(f"-{desc_90d:.0f}% vs mediana 90d (R$ {med_90d:.2f})")

    if segunda_menor is not None and segunda_menor > menor:
        desc_loja = ((segunda_menor - menor) / segunda_menor) * 100.0
        if desc_loja >= ALERTA_DESCONTO_ENTRE_LOJAS_PCT:
            motivos.append(f"-{desc_loja:.0f}% abaixo da 2ª loja (R$ {segunda_menor:.2f})")

    return motivos


def _mediana_sem_outliers(valores: list[float]) -> Optional[float]:
    if not valores:
        return None
    if len(valores) >= 5:
        ordenados = sorted(valores)
        q1, _, q3 = statistics.quantiles(ordenados, n=4)
        iqr = q3 - q1
        limpos = [t for t in ordenados if (q1 - 1.5 * iqr) <= t <= (q3 + 1.5 * iqr)]
        return statistics.median(limpos or ordenados)
    return statistics.median(valores)


def gerar_comparacao_unificada(
    caminho_trocas: Path = CAMINHO_TROCAS_CSV,
    caminho_leiloes: Path = CAMINHO_LEILOES_CSV,
    caminho_precos: Path = CAMINHO_PRECOS_CSV,
    caminho_colecao: Path = CAMINHO_COLECAO_CSV,
    caminho_saida: Path = CAMINHO_SAIDA_UNIFICADA,
    caminho_medias_leilao: Path = CAMINHO_MEDIAS_LEILAO_CSV,
    incluir_colecao: bool = False,
    incluir_encerrados: bool = False,
    ordenar_por: str = "oportunidade",
    agora: Optional[datetime] = None,
) -> dict:
    """
    Cruza Trocas + Leilões da Nerdolada com os menores preços multi-loja em R$,
    filtra jogos da coleção ('Tenho' e 'Favoritos') e gera alertas de preço muito
    barato em Reais ou em Nerdoletas (trocas + leilões <= 24h).

    Para referência de conversão R$/NL, prioriza os valores médios reais de
    leilões encerrados da Nerdopedia (/jogos), usando os anúncios de troca
    apenas como fallback quando não houver amostra suficiente.
    """
    itens_col, chaves_tenho_raw, chaves_favoritos_raw = carregar_colecao_csv(caminho_colecao)
    chaves_tenho = {normalizar_chave(c) for c in chaves_tenho_raw}
    chaves_favoritos = {normalizar_chave(c) for c in chaves_favoritos_raw}
    chaves_desejos = {
        normalizar_chave(i["nome"])
        for i in itens_col
        if i.get("desejo", "").lower() == "sim"
    }
    chaves_colecao = chaves_tenho | chaves_favoritos

    precos_map = carregar_precos_lojas(caminho_precos)
    trocas = carregar_trocas_menores(caminho_trocas)
    leiloes = carregar_leiloes_ativos(
        caminho_leiloes, agora=agora, incluir_encerrados=incluir_encerrados
    )
    medias_leilao_lista = carregar_medias_leilao_csv(caminho_medias_leilao)
    medias_leilao_map: dict[str, dict] = {
        normalizar_chave(m["jogo"]): m for m in medias_leilao_lista
    }

    todas_entradas = trocas + leiloes

    # Mediana real R$/NL usando vendas encerradas em leilão (/jogos/<slug>)
    taxas_leiloes_reais: list[float] = []
    soma_brl_pond = 0.0
    soma_nl_pond = 0.0
    total_vendas_ref = 0
    for m in medias_leilao_lista:
        p_info = precos_map.get(normalizar_chave(m["jogo"]))
        media_nl = m["media_leilao_nl"]
        if not p_info or media_nl <= 0:
            continue
        menor_brl_m = p_info["menor_preco_brl"]
        taxas_leiloes_reais.append(menor_brl_m / media_nl)
        peso = max(1, int(m.get("vendas_encerradas") or 0))
        soma_brl_pond += menor_brl_m * peso
        soma_nl_pond += media_nl * peso
        total_vendas_ref += int(m.get("vendas_encerradas") or 0)

    mediana_brl_nl_leiloes = _mediana_sem_outliers(taxas_leiloes_reais)
    media_ponderada_brl_nl_leiloes = (
        (soma_brl_pond / soma_nl_pond) if soma_nl_pond > 0 else None
    )

    # Mediana de mercado R$/NL usando trocas anunciadas (fallback e comparação)
    taxas_troca_validas: list[float] = []
    for item in trocas:
        if item["valor_nerdoletas"] >= LIMITE_PLACEHOLDER_NERDOLETAS:
            continue
        p_info = precos_map.get(item["chave"])
        if p_info:
            taxas_troca_validas.append(p_info["menor_preco_brl"] / item["valor_nerdoletas"])

    mediana_brl_nl_trocas = _mediana_sem_outliers(taxas_troca_validas)

    if len(taxas_leiloes_reais) >= 3 and mediana_brl_nl_leiloes is not None:
        mediana_brl_nl: Optional[float] = mediana_brl_nl_leiloes
        fonte_referencia_nl = "leiloes_encerrados"
    else:
        mediana_brl_nl = mediana_brl_nl_trocas
        fonte_referencia_nl = "trocas_anunciadas"

    # Alertas em R$ para jogos monitorados fora da coleção (Tenho + Favoritos)
    alertas_reais_por_chave: dict[str, list[str]] = {}
    alertas_reais_lista: list[dict] = []
    for chave, info in precos_map.items():
        if not incluir_colecao and chave in chaves_colecao:
            continue
        motivos_r = avaliar_alerta_reais(info)
        if motivos_r:
            alertas_reais_por_chave[chave] = motivos_r
            alertas_reais_lista.append(
                {
                    "jogo": info["jogo"],
                    "favorito": chave in chaves_favoritos,
                    "preco": info["menor_preco_brl"],
                    "loja": info["loja_menor_preco"],
                    "motivos": motivos_r,
                    "url": info["url_menor_preco"],
                }
            )
    alertas_reais_lista.sort(key=lambda a: a["preco"])

    filtrados_colecao = 0
    linhas: list[dict] = []

    for item in todas_entradas:
        chave = item["chave"]
        na_colecao = chave in chaves_colecao
        if na_colecao and not incluir_colecao:
            filtrados_colecao += 1
            continue

        favorito = chave in chaves_favoritos
        desejo = chave in chaves_desejos
        p_info = precos_map.get(chave)
        ref_jogo = medias_leilao_map.get(chave)
        menor_brl = p_info["menor_preco_brl"] if p_info else None
        val_nd = item["valor_nerdoletas"]
        brl_por_nd = (menor_brl / val_nd) if menor_brl else None
        nd_por_brl = (val_nd / menor_brl) if menor_brl else None

        motivos_reais = list(alertas_reais_por_chave.get(chave, []))
        motivos_nl: list[str] = []

        # Alerta em Nerdoletas: todas as trocas OU leilões expirando em até 24h
        horas_rest = item["horas_restantes"]
        elegivel_nl = (item["origem"] == "troca") or (
            item["origem"] == "leilao"
            and horas_rest is not None
            and 0 < horas_rest <= HORAS_LEILAO_ALERTA
        )
        if (
            elegivel_nl
            and brl_por_nd is not None
            and mediana_brl_nl is not None
            and val_nd < LIMITE_PLACEHOLDER_NERDOLETAS
        ):
            vantagem_pct = ((brl_por_nd - mediana_brl_nl) / mediana_brl_nl) * 100.0
            if vantagem_pct >= ALERTA_VANTAGEM_NERDOLETA_PCT:
                motivos_nl.append(
                    f"R$ {brl_por_nd:.2f}/NL (+{vantagem_pct:.0f}% vs mediana R$ {mediana_brl_nl:.2f}/NL)"
                )

        if motivos_reais and motivos_nl:
            alerta_tipo = "REAIS+NERDOLETAS"
        elif motivos_reais:
            alerta_tipo = "REAIS"
        elif motivos_nl:
            alerta_tipo = "NERDOLETAS"
        else:
            alerta_tipo = ""

        motivo_str = " | ".join(motivos_reais + motivos_nl)

        linhas.append(
            {
                "origem": item["origem"],
                "jogo": item["jogo"],
                "favorito": "sim" if favorito else "nao",
                "desejo": "sim" if desejo else "nao",
                "na_colecao": "sim" if na_colecao else "nao",
                "valor_nerdoletas": int(val_nd) if float(val_nd).is_integer() else val_nd,
                "lances": item["lances"],
                "expira_em": item["expira_em"],
                "horas_restantes": f"{horas_rest:.1f}" if horas_rest is not None else "",
                "menor_preco_brl": _fmt_float(menor_brl),
                "loja_menor_preco": p_info["loja_menor_preco"] if p_info else "",
                "condicao_menor_preco": p_info["condicao_menor_preco"] if p_info else "",
                "preco_ludopedia_brl": _fmt_float(p_info["preco_ludopedia_brl"]) if p_info else "",
                "preco_amazon_brl": _fmt_float(p_info["preco_amazon_brl"]) if p_info else "",
                "preco_mercadolivre_brl": _fmt_float(p_info["preco_mercadolivre_brl"]) if p_info else "",
                "preco_outras_lojas_brl": _fmt_float(p_info["preco_outras_lojas_brl"]) if p_info else "",
                "loja_outras": p_info["loja_outras"] if p_info else "",
                "brl_por_nerdoleta": _fmt_float(brl_por_nd, 4),
                "nerdoletas_por_brl": _fmt_float(nd_por_brl, 4),
                "media_leilao_nl": ref_jogo["media_leilao_nl"] if ref_jogo else "",
                "vendas_leilao": ref_jogo["vendas_encerradas"] if ref_jogo else "",
                "alerta_barato": alerta_tipo,
                "motivo_alerta": motivo_str,
                "vendedor_ou_status": item["vendedor_ou_status"],
                "url_nerdolada": item["url_nerdolada"],
                "url_menor_preco": p_info["url_menor_preco"] if p_info else "",
                "_brl_por_nd_num": brl_por_nd or 0.0,
                "_horas_num": horas_rest if horas_rest is not None else 999999.0,
            }
        )

    if ordenar_por == "expiracao":
        linhas.sort(
            key=lambda r: (
                0 if r["origem"] == "leilao" else 1,
                r["_horas_num"],
                -r["_brl_por_nd_num"],
                normalizar_chave(r["jogo"]),
            )
        )
    elif ordenar_por == "jogo":
        linhas.sort(key=lambda r: (normalizar_chave(r["jogo"]), r["origem"]))
    else:
        linhas.sort(
            key=lambda r: (
                0 if r["alerta_barato"] else 1,
                0 if (r["origem"] == "leilao" and r["_horas_num"] <= HORAS_LEILAO_ALERTA) else 1,
                -r["_brl_por_nd_num"],
                r["valor_nerdoletas"],
            )
        )

    csv_rows = [{k: r[k] for k in CAMPOS_SAIDA_UNIFICADA} for r in linhas]

    # Oportunidades da Lista de Desejos (fora de Tenho/Favoritos):
    # leilão na Nerdolada, troca disponível na Nerdolada ou preço bom em loja/Ludopedia.
    oportunidades_desejos: list[dict] = []
    for r in csv_rows:
        if r.get("desejo") != "sim":
            continue
        oportunidades_desejos.append(
            {
                "tipo": r["origem"],
                "jogo": r["jogo"],
                "valor_nerdoletas": r["valor_nerdoletas"],
                "horas_restantes": r["horas_restantes"],
                "menor_preco_brl": r["menor_preco_brl"],
                "loja_menor_preco": r["loja_menor_preco"],
                "brl_por_nerdoleta": r["brl_por_nerdoleta"],
                "nerdoletas_por_brl": r["nerdoletas_por_brl"],
                "alerta_barato": r["alerta_barato"],
                "motivo_alerta": r["motivo_alerta"],
                "url_nerdolada": r["url_nerdolada"],
                "url_menor_preco": r["url_menor_preco"],
            }
        )
    for a in alertas_reais_lista:
        chave_a = normalizar_chave(a["jogo"])
        if chave_a in chaves_desejos:
            oportunidades_desejos.append(
                {
                    "tipo": "preco_bom",
                    "jogo": a["jogo"],
                    "valor_nerdoletas": "",
                    "horas_restantes": "",
                    "menor_preco_brl": _fmt_float(a["preco"]),
                    "loja_menor_preco": a["loja"],
                    "brl_por_nerdoleta": "",
                    "nerdoletas_por_brl": "",
                    "alerta_barato": "REAIS",
                    "motivo_alerta": " | ".join(a["motivos"]),
                    "url_nerdolada": "",
                    "url_menor_preco": a["url"],
                }
            )
    oportunidades_desejos.sort(
        key=lambda d: (
            0 if d["tipo"] == "leilao" else (1 if d["tipo"] == "troca" else 2),
            float(str(d["horas_restantes"] or "9999")),
            normalizar_chave(d["jogo"]),
        )
    )

    # Todos os jogos da Lista de Desejos (fora de Tenho/Favoritos), com ou sem preço
    desejos_avaliados: list[dict] = []
    vistos_desejos: set[str] = set()
    for i in itens_col:
        if i.get("desejo", "").lower() != "sim":
            continue
        nome_d = (i.get("nome") or "").strip()
        chave_d = normalizar_chave(nome_d)
        if not chave_d or chave_d in vistos_desejos:
            continue
        if not incluir_colecao and chave_d in chaves_colecao:
            continue
        vistos_desejos.add(chave_d)
        desejos_avaliados.append(
            {"jogo": nome_d, "tem_preco": chave_d in precos_map}
        )

    # Cobertura geral de todos os jogos listados para consulta
    importlib.invalidate_caches()
    importlib.reload(jogos_mod)
    chaves_monitorados = {
        normalizar_chave(j["nome"]) for j in jogos_mod.JOGOS if j.get("nome")
    }
    total_jogos_monitorados = len(chaves_monitorados)
    total_jogos_com_preco = sum(
        1 for ck in chaves_monitorados if ck in precos_map
    )

    return {
        "linhas": csv_rows,
        "filtrados_colecao": filtrados_colecao,
        "total_tenho": len(chaves_tenho),
        "total_favoritos": len(chaves_favoritos),
        "total_desejos": len(chaves_desejos),
        "total_colecao": len(chaves_colecao),
        "total_jogos_monitorados": total_jogos_monitorados,
        "total_jogos_com_preco": total_jogos_com_preco,
        "desejos_avaliados": desejos_avaliados,
        "mediana_brl_nl": mediana_brl_nl,
        "fonte_referencia_nl": fonte_referencia_nl,
        "mediana_brl_nl_leiloes": mediana_brl_nl_leiloes,
        "media_ponderada_brl_nl_leiloes": media_ponderada_brl_nl_leiloes,
        "mediana_brl_nl_trocas": mediana_brl_nl_trocas,
        "qtd_jogos_ref_leilao": len(taxas_leiloes_reais),
        "total_vendas_ref_leilao": total_vendas_ref,
        "alertas_reais": alertas_reais_lista,
        "alertas_nerdoletas": [r for r in csv_rows if "NERDOLETAS" in r["alerta_barato"]],
        "oportunidades_desejos": oportunidades_desejos,
    }


def imprimir_resumo_unificado(resumo: dict) -> None:
    print("\n=== COLEÇÃO LUDOPEDIA (Tenho + Favoritos) ===")
    print(
        f"Tenho: {resumo['total_tenho']} | Favoritos: {resumo['total_favoritos']} | "
        f"Desejos: {resumo.get('total_desejos', 0)} | "
        f"Total único na coleção (filtrada): {resumo['total_colecao']} | "
        f"Removidos dos resultados: {resumo['filtrados_colecao']}"
    )
    if resumo["mediana_brl_nl"]:
        fonte = resumo.get("fonte_referencia_nl", "trocas_anunciadas")
        nl_por_brl = 1.0 / resumo["mediana_brl_nl"]
        if fonte == "leiloes_encerrados":
            print(
                f"Referência de mercado (leilões encerrados: "
                f"{resumo.get('qtd_jogos_ref_leilao', 0)} jogos / "
                f"{resumo.get('total_vendas_ref_leilao', 0)} vendas): "
                f"1 NL ≈ R$ {resumo['mediana_brl_nl']:.4f} | R$ 1,00 ≈ {nl_por_brl:.2f} NL"
            )
            if resumo.get("media_ponderada_brl_nl_leiloes"):
                mp = resumo["media_ponderada_brl_nl_leiloes"]
                print(
                    f"  Média ponderada por vendas: 1 NL ≈ R$ {mp:.4f} | R$ 1,00 ≈ {1.0/mp:.2f} NL"
                )
            if resumo.get("mediana_brl_nl_trocas"):
                mt = resumo["mediana_brl_nl_trocas"]
                print(
                    f"  Comparativo (trocas anunciadas): 1 NL ≈ R$ {mt:.4f} | R$ 1,00 ≈ {1.0/mt:.2f} NL"
                )
        else:
            print(
                f"Referência de mercado (trocas anunciadas): "
                f"1 NL ≈ R$ {resumo['mediana_brl_nl']:.4f} | R$ 1,00 ≈ {nl_por_brl:.2f} NL"
            )

    oportunidades_desejos = resumo.get("oportunidades_desejos") or []
    print(f"\n=== LISTA DE DESEJOS ({len(oportunidades_desejos)}) ===")
    if oportunidades_desejos:
        for d in oportunidades_desejos:
            prazo = f" | expira em {d['horas_restantes']}h" if d["horas_restantes"] else ""
            if d["tipo"] in ("leilao", "troca"):
                preco_txt = (
                    f" vs R$ {d['menor_preco_brl']} ({d['loja_menor_preco']})"
                    if d["menor_preco_brl"]
                    else ""
                )
                print(
                    f"  - [{d['tipo'].upper()}] {d['jogo']}: {d['valor_nerdoletas']} NL"
                    f"{preco_txt}{prazo}"
                )
            else:
                print(
                    f"  - [PREÇO BOM] {d['jogo']}: R$ {d['menor_preco_brl']} "
                    f"({d['loja_menor_preco']}) -> {d['motivo_alerta']}"
                )
    else:
        print("  Nenhum jogo da lista de desejos encontrado em leilão, troca ou promoção.")

    print("\n=== ALERTAS: JOGOS MUITO BARATOS EM REAIS (R$) ===")
    if resumo["alertas_reais"]:
        for a in resumo["alertas_reais"]:
            print(
                f"  - {a['jogo']}: R$ {a['preco']:.2f} ({a['loja']}) -> {' | '.join(a['motivos'])}"
            )
    else:
        print("  Nenhum jogo muito barato em R$ detectado nesta execução.")

    print("\n=== ALERTAS: MUITO BARATO EM NERDOLETAS (Trocas + Leilões <= 24h) ===")
    if resumo["alertas_nerdoletas"]:
        for r in resumo["alertas_nerdoletas"]:
            prazo = f" | expira em {r['horas_restantes']}h" if r["horas_restantes"] else ""
            print(
                f"  - [{r['origem'].upper()}] {r['jogo']}: {r['valor_nerdoletas']} NL vs "
                f"R$ {r['menor_preco_brl']} ({r['loja_menor_preco']}){prazo} -> {r['motivo_alerta']}"
            )
    else:
        print("  Nenhuma pechincha em Nerdoletas detectada pelos critérios atuais.")

    print(
        f"\n=== VISÃO UNIFICADA: TROCAS + LEILÕES ({len(resumo['linhas'])} linha(s)) ==="
    )
    for r in resumo["linhas"][:25]:
        origem = r["origem"].upper()
        prazo = f" | {r['horas_restantes']}h" if r["horas_restantes"] else ""
        preco_txt = (
            f"R$ {r['menor_preco_brl']} [{r['loja_menor_preco']}] | R$ {r['brl_por_nerdoleta']}/NL"
            if r["menor_preco_brl"]
            else "sem preço em loja"
        )
        alerta = f" | ALERTA: {r['alerta_barato']}" if r["alerta_barato"] else ""
        print(f"  [{origem}] {r['jogo']}: {r['valor_nerdoletas']} NL{prazo} | {preco_txt}{alerta}")
