import csv
import os
import re
import statistics
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

try:
    from monitor_lojas.config import (
        CAMINHO_CSV as CAMINHO_PRECOS_CSV,
        HEADERS,
        LUDOPEDIA_ACCESS_TOKEN,
    )
    from monitor_lojas.lojas import consultar_todas_lojas_jogo
    from monitor_lojas.parser import chave_canonica_jogo as normalizar_chave
    from monitor_lojas.precos_manuais import obter_preco_manual
except ImportError:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from monitor_lojas.config import (
        CAMINHO_CSV as CAMINHO_PRECOS_CSV,
        HEADERS,
        LUDOPEDIA_ACCESS_TOKEN,
    )
    from monitor_lojas.lojas import consultar_todas_lojas_jogo
    from monitor_lojas.parser import chave_canonica_jogo as normalizar_chave
    from monitor_lojas.precos_manuais import obter_preco_manual

TIMEOUT_SEGUNDOS = 20

BASE_DIR = Path(__file__).resolve().parent
URL_BASE_NERDOLADA = "https://www.nerdolada.com.br"
URL_CAIXAS_PREMIADAS = f"{URL_BASE_NERDOLADA}/caixas-premiadas"
CAMINHO_CAIXAS_CSV = BASE_DIR / "saida" / "nerdolada_caixas.csv"
CAMINHO_CAIXAS_RESUMO_CSV = BASE_DIR / "saida" / "nerdolada_caixas_resumo.csv"

CAMPOS_CAIXAS_CSV = [
    "caixa",
    "slug",
    "preco_caixa_brl",
    "jogo",
    "preco_jogo_brl",
    "loja",
    "url_jogo",
    "abaixo_metade_caixa",
    "url_caixa",
    "origem_pool",
]

CAMPOS_CAIXAS_RESUMO_CSV = [
    "caixa",
    "slug",
    "url_caixa",
    "preco_caixa_brl",
    "caixas_restantes",
    "jogos_total",
    "jogos_com_preco",
    "jogos_sem_preco",
    "media_brl",
    "mediana_brl",
    "diferenca_media_brl",
    "chance_acima_preco_pct",
    "jogos_acima_preco",
    "menor_jogo",
    "menor_preco_brl",
    "maior_jogo",
    "maior_preco_brl",
    "tem_jogo_extra",
    "bonus_extras",
    "cupons_texto",
    "criterio_media_ok",
    "criterio_minimo_ok",
    "vale_a_pena",
    "motivo_veredito",
    "caixa_extra_qtd_compra",
    "caixa_extra_qtd_ganha",
    "caixa_extra_jogos_total",
    "caixa_extra_media_brl",
    "caixa_extra_menor_preco_brl",
    "combo_custo_brl",
    "combo_media_total_brl",
    "combo_media_por_caixa_brl",
    "combo_piso_total_brl",
    "combo_chance_acima_custo_pct",
    "combo_chance_abaixo_metade_pct",
    "combo_vale_a_pena",
]

_PADRAO_JOGO_EXTRA = re.compile(
    r"(?:jogo\s+extra|caixa\s+extra|pr[eê]mio\s+extra|jogos?\s+gr[aá]tis|"
    r"compre\s+\d+\s+(?:e\s+)?ganh|2\s+por\s+1|b[oô]nus\s+(?:de\s+)?\d+\s+jogo|"
    r"\+\s*\d+\s+jogo\s+extra|jogo\s+de\s+b[oô]nus)",
    re.IGNORECASE,
)

_PADRAO_REGRA_CAIXA_EXTRA = re.compile(
    r"(?:comprando|compre|a\s+cada|na\s+compra\s+de)\s+(\d+)\s+"
    r"(?:caixas?|unidades?)\b.{0,120}?"
    r"(?:ganh[ae]|lev[ae]|receb[ae])\s+"
    r"(uma?|dois|duas|\d+)\s+caixas?\s+extras?",
    re.IGNORECASE | re.DOTALL,
)

_MAPA_NUM_PT = {
    "um": 1,
    "uma": 1,
    "dois": 2,
    "duas": 2,
}


@dataclass
class CaixaPremiada:
    nome: str
    slug: str
    url: str
    preco_brl: float
    cupons_texto: str = ""
    caixas_restantes: Optional[int] = None
    bonus_extras: str = ""
    tem_jogo_extra: bool = False
    jogos: list[str] = field(default_factory=list)
    grupos_alacarte: list[dict] = field(default_factory=list)
    caixa_extra_qtd_compra: Optional[int] = None
    caixa_extra_qtd_ganha: int = 1
    jogos_caixa_extra: list[str] = field(default_factory=list)
    caixa_extra_mesmo_pool: bool = False


def _parse_preco_brl(texto: str) -> Optional[float]:
    m = re.search(r"R\$\s*(\d+(?:\.\d{3})*(?:,\d{1,2})?)", texto or "")
    if not m:
        return None
    valor_str = m.group(1).replace(".", "").replace(",", ".")
    try:
        return float(valor_str)
    except ValueError:
        return None


def _fmt_brl_ptbr(valor: Optional[float]) -> str:
    if valor is None:
        return "—"
    s = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {s}"


_PADRAO_PREMIO_NERDOLETAS = re.compile(
    r"^\s*(\d+(?:[.,]\d+)?)\s*(?:nerdoletas?|nl)\b",
    re.IGNORECASE,
)


def parse_premio_nerdoletas(nome_item: str) -> Optional[float]:
    """
    Identifica prêmios em Nerdoletas (ex.: '100 Nerdoletas', '300 NL')
    e retorna a quantidade numérica de Nerdoletas, ou None se for um jogo normal.
    """
    texto = (nome_item or "").strip()
    if not texto:
        return None
    m = _PADRAO_PREMIO_NERDOLETAS.match(texto)
    if not m:
        return None
    raw = m.group(1)
    if "." in raw and "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        raw = raw.replace(",", ".")
    try:
        qtd = float(raw)
        return qtd if qtd > 0 else None
    except ValueError:
        return None


def _resolver_taxa_brl_por_nl(
    brl_por_nerdoleta: Optional[float],
    precos_map: dict[str, dict],
) -> Optional[float]:
    """
    Retorna a cotação R$/NL explícita ou calcula a mediana de mercado usando
    monitor_nerdopedia/saida/nerdolada_jogos_leiloes.csv + precos_map.
    """
    if brl_por_nerdoleta is not None and brl_por_nerdoleta > 0:
        return float(brl_por_nerdoleta)

    caminho_leiloes = (
        BASE_DIR.parent
        / "monitor_nerdopedia"
        / "saida"
        / "nerdolada_jogos_leiloes.csv"
    )
    if not caminho_leiloes.exists() or not precos_map:
        return None

    taxas: list[float] = []
    try:
        with caminho_leiloes.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                nome = (row.get("jogo") or "").strip()
                nl_str = (row.get("media_leilao_nl") or "").strip()
                if not nome or not nl_str:
                    continue
                try:
                    nl_val = float(nl_str)
                except ValueError:
                    continue
                if nl_val <= 0:
                    continue
                info = precos_map.get(normalizar_chave(nome))
                if info and info.get("preco", 0) > 0:
                    taxas.append(float(info["preco"]) / nl_val)
    except Exception:
        return None

    return statistics.median(taxas) if taxas else None


def _detectar_jogo_extra(texto: str) -> bool:
    """
    Identifica se há premiação garantida de jogo/caixa extra.
    Cupons de sorteio (ex.: '1 cupom pro sorteio') NÃO contam como jogo extra garantido.
    """
    return bool(_PADRAO_JOGO_EXTRA.search(texto or ""))


def _extrair_regra_caixa_extra(texto: str) -> tuple[Optional[int], int]:
    """
    Extrai (qtd_compra, qtd_ganha) de textos como:
      'Comprando 2 caixas dessa (pode ser em compras separadas) você ganha uma CAIXA EXTRA...'
    Retorna (None, 1) se não houver regra quantitativa reconhecida.
    """
    m = _PADRAO_REGRA_CAIXA_EXTRA.search(texto or "")
    if not m:
        return None, 1
    try:
        qtd_compra = int(m.group(1))
    except ValueError:
        return None, 1
    raw_ganha = (m.group(2) or "").strip().lower()
    qtd_ganha = _MAPA_NUM_PT.get(raw_ganha)
    if qtd_ganha is None:
        try:
            qtd_ganha = int(raw_ganha)
        except ValueError:
            qtd_ganha = 1
    if qtd_compra <= 0 or qtd_ganha <= 0:
        return None, 1
    return qtd_compra, qtd_ganha


def _extrair_bloco_caixa_extra(
    soup: BeautifulSoup,
    header_box=None,
) -> tuple[Optional[int], int, list[str], bool, Optional[object]]:
    """
    Localiza na página de detalhe da caixa o bloco promocional de Caixa Extra
    (ex.: 'Comprando 2 caixas dessa ... ganha uma CAIXA EXTRA especial com estes jogos:')
    e extrai:
      (qtd_compra, qtd_ganha, jogos_caixa_extra, mesmo_pool, promo_container)
    Ignora linhas de progresso de usuário logado (ex.: 'Você já tem 0 de 2 caixas...').
    """
    escopos = [header_box, soup] if header_box is not None else [soup]
    heading_el = None
    qtd_compra: Optional[int] = None
    qtd_ganha: int = 1
    heading_txt = ""

    for escopo in escopos:
        if escopo is None:
            continue
        melhor_len = 10**9
        for el in escopo.find_all(["div", "p", "li", "span", "section"]):
            if el.find(["form", "table"]) or el.find_parent(["header", "footer", "nav"]):
                continue
            cls = " ".join(el.get("class") or []).lower()
            if "modal" in cls or "cp-card-premio" in cls or "cp-banner-detalhe" in cls:
                continue
            txt = " ".join(el.get_text(" ", strip=True).split())
            if not txt or len(txt) > 320:
                continue
            qc, qg = _extrair_regra_caixa_extra(txt)
            if qc is not None and len(txt) < melhor_len:
                heading_el = el
                qtd_compra = qc
                qtd_ganha = qg
                heading_txt = txt
                melhor_len = len(txt)
        if heading_el is not None:
            break

    if heading_el is None or qtd_compra is None:
        return None, 1, [], False, None

    # Sobe do texto da regra até o container da promoção que agrupa os cards com <img>
    promo_box = heading_el
    atual = heading_el
    for _ in range(3):
        pai = atual.parent
        if pai is None or getattr(pai, "name", None) in ("body", "html", "[document]"):
            break
        if pai is header_box:
            break
        if pai.find(["form", "table"]) or pai.select_one(".cp-card-premio, .cp-banner-detalhe"):
            break
        # Evita subir para o container que guarda preço/título principal da caixa
        txt_direto = " ".join(
            t.strip() for t in pai.find_all(string=True, recursive=False) if t.strip()
        )
        if _parse_preco_brl(txt_direto) is not None:
            break
        atual = pai
        if atual.find("img"):
            promo_box = atual
            break

    jogos_extra: list[str] = []
    vistos_extra: set[str] = set()
    if promo_box is not None:
        for img in promo_box.find_all("img"):
            card = img.parent
            if card is None or card is promo_box:
                continue
            # Cada card de jogo da Caixa Extra contém apenas a própria capa (1 img)
            if len(card.find_all("img")) != 1:
                continue
            titulo_el = card.find(attrs={"title": True})
            if titulo_el and str(titulo_el.get("title") or "").strip():
                nome_jogo = " ".join(str(titulo_el["title"]).split())
            else:
                nome_jogo = " ".join(card.get_text(" ", strip=True).split())
                if not nome_jogo:
                    nome_jogo = " ".join(str(img.get("alt") or "").split())
            if not nome_jogo:
                continue
            low = nome_jogo.lower()
            if _PADRAO_REGRA_CAIXA_EXTRA.search(nome_jogo) or "caixa extra" in low:
                continue
            chave = normalizar_chave(nome_jogo)
            if chave and chave not in vistos_extra:
                vistos_extra.add(chave)
                jogos_extra.append(nome_jogo)

    menciona_lista_propria = bool(
        re.search(
            r"com\s+(?:estes|esses|os\s+seguintes)\s+jogos",
            heading_txt,
            re.IGNORECASE,
        )
    )
    mesmo_pool = (not jogos_extra) and (not menciona_lista_propria)
    return qtd_compra, qtd_ganha, jogos_extra, mesmo_pool, promo_box


def _extrair_caixas_restantes(texto: str) -> Optional[int]:
    m = re.search(r"caixas?\s+restantes?\s*:?\s*(\d+)", texto or "", re.IGNORECASE)
    return int(m.group(1)) if m else None


def _extrair_slug(url: str) -> str:
    limpa = (url or "").rstrip("/").split("?")[0]
    return limpa.rsplit("/", 1)[-1] if "/" in limpa else limpa


def parse_listagem_caixas_html(html: str) -> list[dict]:
    """Extrai o resumo de cada caixa na página /caixas-premiadas."""
    soup = BeautifulSoup(html, "html.parser")
    encontradas: list[dict] = []

    for card in soup.select("div.cp-card"):
        link_el = card.find("a", href=True)
        href = (link_el["href"] if link_el else "").strip()
        if not href or "/carrinho" in href:
            continue
        url = urljoin(URL_BASE_NERDOLADA, href)
        slug = _extrair_slug(url)

        nome = ""
        if link_el:
            nome_raw = " ".join(link_el.get_text(" ", strip=True).split())
            nome = nome_raw or slug.title()

        preco_el = card.select_one(".cp-card-preco")
        preco_brl = _parse_preco_brl(preco_el.get_text(" ", strip=True) if preco_el else "")
        if preco_brl is None:
            preco_brl = _parse_preco_brl(card.get_text(" ", strip=True))
        if preco_brl is None:
            continue

        cupons_el = card.select_one(".cp-card-cupons")
        cupons_texto = (
            " ".join(cupons_el.get_text(" ", strip=True).split()) if cupons_el else ""
        )

        card_txt = " ".join(card.get_text(" ", strip=True).split())
        caixas_restantes = _extrair_caixas_restantes(card_txt)
        extra_qtd_compra, extra_qtd_ganha = _extrair_regra_caixa_extra(card_txt)

        premios_span = card.select_one(".cp-card-premios span")
        jogos_preview: list[str] = []
        if premios_span:
            jogos_preview = [
                p.strip()
                for p in premios_span.get_text(" ", strip=True).split(",")
                if p.strip()
            ]

        encontradas.append(
            {
                "nome": nome,
                "slug": slug,
                "url": url,
                "preco_brl": preco_brl,
                "cupons_texto": cupons_texto,
                "caixas_restantes": caixas_restantes,
                "jogos_preview": jogos_preview,
                "caixa_extra_qtd_compra": extra_qtd_compra,
                "caixa_extra_qtd_ganha": extra_qtd_ganha,
            }
        )

    return encontradas


def parse_detalhe_caixa_html(html: str, url: str = "") -> dict:
    """Extrai detalhes completos de uma caixa (jogos, preço, cupons e bônus extras)."""
    soup = BeautifulSoup(html, "html.parser")

    jogos: list[str] = []
    vistos: set[str] = set()
    grupos_alacarte: list[dict] = []

    # Caixas À La Carte possuem form#montar com grupos (.cp-al-cont[data-grupo][data-max])
    form_montar = soup.find("form", id="montar")
    if form_montar:
        for cont in form_montar.select(".cp-al-cont[data-grupo][data-max]"):
            nome_grupo = " ".join(str(cont.get("data-grupo") or "").split())
            try:
                max_esc = int(cont.get("data-max") or 0)
            except ValueError:
                max_esc = 0
            if not nome_grupo or max_esc <= 0:
                continue

            jogos_grupo: list[str] = []
            vistos_grupo: set[str] = set()
            for inp in form_montar.select(f'input[data-grupo="{nome_grupo}"]'):
                if inp.get("data-esgotado"):
                    continue
                lbl = inp.parent
                nm_el = lbl.select_one(".cp-al-box [title]") if lbl else None
                if nm_el and nm_el.get("title"):
                    nome_jogo = " ".join(str(nm_el["title"]).split())
                else:
                    nome_jogo = " ".join((lbl.get_text(" ", strip=True) if lbl else "").split())
                if not nome_jogo:
                    continue
                ch = normalizar_chave(nome_jogo)
                if ch not in vistos_grupo:
                    vistos_grupo.add(ch)
                    jogos_grupo.append(nome_jogo)
                if ch not in vistos:
                    vistos.add(ch)
                    jogos.append(nome_jogo)

            if jogos_grupo:
                grupos_alacarte.append(
                    {
                        "grupo": nome_grupo,
                        "max_escolhas": max_esc,
                        "jogos": jogos_grupo,
                    }
                )

    if not jogos:
        for card_premio in soup.select(".cp-card-premio"):
            titulo_el = card_premio.find(attrs={"title": True})
            if titulo_el and titulo_el.get("title"):
                nome_jogo = " ".join(str(titulo_el["title"]).split())
            else:
                nome_jogo = " ".join(card_premio.get_text(" ", strip=True).split())
            chave = normalizar_chave(nome_jogo)
            if nome_jogo and chave not in vistos:
                vistos.add(chave)
                jogos.append(nome_jogo)

    # Isola o bloco de conteúdo da caixa (evita ruído de header/footer/modais do site)
    banner = soup.select_one(".cp-banner-detalhe")
    header_box = banner.parent if banner and banner.parent else None
    header_txt = " ".join(header_box.get_text(" ", strip=True).split()) if header_box else ""

    (
        caixa_extra_qtd_compra,
        caixa_extra_qtd_ganha,
        jogos_caixa_extra,
        caixa_extra_mesmo_pool,
        promo_box,
    ) = _extrair_bloco_caixa_extra(soup, header_box=header_box)

    nome = ""
    preco_brl: Optional[float] = None
    cupons_texto = ""
    caixas_restantes: Optional[int] = None

    if header_box:
        for div in header_box.find_all("div", recursive=True):
            if promo_box is not None and (div is promo_box or promo_box in div.parents):
                continue
            txt = " ".join(div.get_text(" ", strip=True).split())
            if not txt:
                continue
            if div.find("div"):
                continue
            if not nome and not txt.startswith("R$") and "cupom" not in txt.lower() and "restante" not in txt.lower():
                nome = txt
            elif preco_brl is None and txt.startswith("R$"):
                preco_brl = _parse_preco_brl(txt)
            elif "cupom" in txt.lower() or "sorteio" in txt.lower():
                cupons_texto = txt
            elif "restante" in txt.lower():
                caixas_restantes = _extrair_caixas_restantes(txt)

    if caixas_restantes is None:
        caixas_restantes = _extrair_caixas_restantes(soup.get_text(" ", strip=True))

    # Busca textos de bônus/extras apenas em elementos relevantes da página da caixa
    partes_bonus: list[str] = []
    if cupons_texto:
        partes_bonus.append(cupons_texto)

    for el in soup.find_all(["p", "div", "li"]):
        # Ignora elementos muito grandes (containers de página inteira) ou de modais/footer
        if el.find(["form", "table"]) or el.find_parent(["header", "footer", "nav"]):
            continue
        cls = " ".join(el.get("class") or []).lower()
        if "modal" in cls or "cp-card-premio" in cls:
            continue
        txt = " ".join(el.get_text(" ", strip=True).split())
        if not txt or len(txt) > 260:
            continue
        if el.find(["p", "div", "li"]):
            continue
        if "próxima caixa extra" in txt.lower() or "proxima caixa extra" in txt.lower():
            continue
        if _PADRAO_JOGO_EXTRA.search(txt):
            if txt not in partes_bonus:
                partes_bonus.append(txt)

    bonus_extras = " | ".join(partes_bonus)
    tem_jogo_extra = (
        _detectar_jogo_extra(bonus_extras)
        or _detectar_jogo_extra(header_txt)
        or (caixa_extra_qtd_compra is not None)
    )

    return {
        "nome": nome,
        "slug": _extrair_slug(url),
        "url": url,
        "preco_brl": preco_brl,
        "cupons_texto": cupons_texto,
        "caixas_restantes": caixas_restantes,
        "bonus_extras": bonus_extras,
        "tem_jogo_extra": tem_jogo_extra,
        "jogos": jogos,
        "grupos_alacarte": grupos_alacarte,
        "caixa_extra_qtd_compra": caixa_extra_qtd_compra,
        "caixa_extra_qtd_ganha": caixa_extra_qtd_ganha,
        "jogos_caixa_extra": jogos_caixa_extra,
        "caixa_extra_mesmo_pool": caixa_extra_mesmo_pool,
    }


def coletar_caixas_premiadas(
    session: Optional[requests.Session] = None,
) -> list[CaixaPremiada]:
    """Coleta todas as caixas premiadas disponíveis na Nerdolada e seus detalhes."""
    sess = session or requests.Session()
    resp = sess.get(URL_CAIXAS_PREMIADAS, headers=HEADERS, timeout=TIMEOUT_SEGUNDOS)
    resp.raise_for_status()
    resumos = parse_listagem_caixas_html(resp.text)

    caixas: list[CaixaPremiada] = []
    for item in resumos:
        url_det = item["url"]
        det: dict = {}
        try:
            r_det = sess.get(url_det, headers=HEADERS, timeout=TIMEOUT_SEGUNDOS)
            r_det.raise_for_status()
            det = parse_detalhe_caixa_html(r_det.text, url=url_det)
        except requests.RequestException as exc:
            print(f"[CAIXAS] Aviso ao ler {url_det}: {exc}")

        jogos = det.get("jogos") or item.get("jogos_preview") or []
        extra_qtd_compra = det.get("caixa_extra_qtd_compra")
        if extra_qtd_compra is None:
            extra_qtd_compra = item.get("caixa_extra_qtd_compra")
        extra_qtd_ganha = (
            det.get("caixa_extra_qtd_ganha")
            if det.get("caixa_extra_qtd_compra") is not None
            else item.get("caixa_extra_qtd_ganha", 1)
        )
        caixas.append(
            CaixaPremiada(
                nome=det.get("nome") or item["nome"],
                slug=det.get("slug") or item["slug"],
                url=url_det,
                preco_brl=det.get("preco_brl") or item["preco_brl"],
                cupons_texto=det.get("cupons_texto") or item.get("cupons_texto", ""),
                caixas_restantes=(
                    det["caixas_restantes"]
                    if det.get("caixas_restantes") is not None
                    else item.get("caixas_restantes")
                ),
                bonus_extras=det.get("bonus_extras") or item.get("cupons_texto", ""),
                tem_jogo_extra=bool(det.get("tem_jogo_extra") or extra_qtd_compra is not None),
                jogos=jogos,
                grupos_alacarte=det.get("grupos_alacarte") or [],
                caixa_extra_qtd_compra=extra_qtd_compra,
                caixa_extra_qtd_ganha=int(extra_qtd_ganha or 1),
                jogos_caixa_extra=det.get("jogos_caixa_extra") or [],
                caixa_extra_mesmo_pool=bool(det.get("caixa_extra_mesmo_pool")),
            )
        )

    return caixas


def _carregar_precos_csv(caminho_precos: Path = CAMINHO_PRECOS_CSV) -> dict[str, dict]:
    if not caminho_precos.exists():
        return {}
    mapa: dict[str, dict] = {}
    with caminho_precos.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            nome = (row.get("jogo") or "").strip()
            preco_raw = (row.get("preco") or "").strip()
            if not nome or not preco_raw:
                continue
            try:
                preco = float(preco_raw.replace(",", "."))
            except ValueError:
                continue
            if preco <= 0:
                continue
            mapa[normalizar_chave(nome)] = {
                "jogo": nome,
                "preco": preco,
                "loja": (row.get("loja_menor_preco") or "Ludopedia").strip(),
                "url": (row.get("url") or "").strip(),
            }
    return mapa


def _carregar_cache_caixas_csv(caminho_csv: Path = CAMINHO_CAIXAS_CSV) -> dict[str, dict]:
    """Carrega o último preço salvo por jogo em nerdolada_caixas.csv para fallback."""
    if not caminho_csv.exists():
        return {}
    mapa: dict[str, dict] = {}
    with caminho_csv.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            nome = (row.get("jogo") or "").strip()
            preco_raw = (row.get("preco_jogo_brl") or "").strip()
            if not nome or not preco_raw:
                continue
            try:
                preco = float(preco_raw.replace(",", "."))
            except ValueError:
                continue
            if preco <= 0:
                continue
            mapa[normalizar_chave(nome)] = {
                "jogo": nome,
                "preco": preco,
                "loja": (row.get("loja") or "Ludopedia").strip(),
                "url": (row.get("url_jogo") or "").strip(),
            }
    return mapa


def _extrair_espera_retry_after(exc: Exception, espera_padrao: float) -> float:
    resp = getattr(exc, "response", None)
    if resp is not None and getattr(resp, "headers", None):
        ra = str(resp.headers.get("Retry-After") or "").strip()
        if ra.isdigit():
            return float(max(1, min(int(ra), 15)))
    return espera_padrao


def _eh_erro_429(exc: Exception) -> bool:
    resp = getattr(exc, "response", None)
    if resp is not None and getattr(resp, "status_code", None) == 429:
        return True
    return "429" in str(exc)


def _consultar_preco_com_retry(
    sess: requests.Session,
    nome_jogo: str,
    max_tentativas: int = 3,
    backoff_base: float = 2.0,
) -> Optional[dict]:
    """Consulta lojas com retry/backoff quando recebe HTTP 429."""
    for tentativa in range(1, max_tentativas + 1):
        try:
            res = consultar_todas_lojas_jogo(sess, nome_jogo)
            melhor = res.menor_oferta()
            if melhor and melhor.preco > 0:
                return {
                    "jogo": nome_jogo,
                    "preco": float(melhor.preco),
                    "loja": melhor.loja,
                    "url": melhor.url,
                }
            return None
        except Exception as exc:
            if _eh_erro_429(exc) and tentativa < max_tentativas:
                espera = _extrair_espera_retry_after(exc, backoff_base * tentativa)
                print(
                    f"[CAIXAS] HTTP 429 ao consultar '{nome_jogo}'; "
                    f"aguardando {espera:.0f}s (tentativa {tentativa}/{max_tentativas})..."
                )
                time.sleep(espera)
                continue
            print(f"[CAIXAS] Falha ao consultar preço de '{nome_jogo}': {exc}")
            return None
    return None


def _avaliar_lista_itens(
    nomes_itens: list[str],
    caixa: CaixaPremiada,
    origem_pool: str,
    mapa: dict[str, dict],
    taxa_nl: Optional[float],
    cache_anterior: dict[str, dict],
    consultar_faltantes: bool,
    sess: requests.Session,
    linhas_jogos: list[dict],
) -> tuple[list[dict], list[str]]:
    """
    Precifica uma lista de jogos/prêmios (pool principal ou Caixa Extra) com
    conversão de Nerdoletas e cadeia de fallbacks, registrando linhas para o CSV.
    """
    itens_avaliados: list[dict] = []
    sem_preco: list[str] = []

    for nome_jogo in nomes_itens:
        qtd_nl = parse_premio_nerdoletas(nome_jogo)
        if qtd_nl is not None:
            if taxa_nl is not None and taxa_nl > 0:
                info = {
                    "jogo": nome_jogo,
                    "preco": round(qtd_nl * taxa_nl, 2),
                    "loja": f"Conversão NL ({_fmt_brl_ptbr(taxa_nl)}/NL)",
                    "url": caixa.url,
                }
            else:
                info = None
        else:
            chave = normalizar_chave(nome_jogo)
            info = mapa.get(chave)

            if info is None and consultar_faltantes:
                info = _consultar_preco_com_retry(sess, nome_jogo)
                if info is not None:
                    mapa[chave] = info

            if info is None:
                fallback = cache_anterior.get(chave)
                if fallback is not None:
                    info = fallback
                    mapa[chave] = info
                    print(
                        f"[CAIXAS] Fallback: reaproveitando último preço salvo de "
                        f"'{nome_jogo}' ({_fmt_brl_ptbr(info['preco'])} - {info['loja']})."
                    )

            if info is None:
                manual = obter_preco_manual(nome_jogo)
                if manual is not None:
                    info = {
                        "jogo": nome_jogo,
                        "preco": manual["preco"],
                        "loja": manual["loja"],
                        "url": manual["url"],
                    }
                    mapa[chave] = info
                    print(
                        f"[CAIXAS] Fallback manual: usando preço cadastrado para "
                        f"'{nome_jogo}' ({_fmt_brl_ptbr(info['preco'])})."
                    )

        if info is not None:
            abaixo_metade = info["preco"] < (caixa.preco_brl / 2.0)
            item = {
                "jogo": nome_jogo,
                "preco_brl": info["preco"],
                "loja": info["loja"],
                "url": info["url"],
                "abaixo_metade": abaixo_metade,
                "sem_preco": False,
            }
            itens_avaliados.append(item)
            linhas_jogos.append(
                {
                    "caixa": caixa.nome,
                    "slug": caixa.slug,
                    "preco_caixa_brl": f"{caixa.preco_brl:.2f}",
                    "jogo": nome_jogo,
                    "preco_jogo_brl": f"{info['preco']:.2f}",
                    "loja": info["loja"],
                    "url_jogo": info["url"],
                    "abaixo_metade_caixa": "sim" if abaixo_metade else "nao",
                    "url_caixa": caixa.url,
                    "origem_pool": origem_pool,
                }
            )
        else:
            sem_preco.append(nome_jogo)
            # Apenas nas caixas premiadas, jogos sem preço entram no cálculo como R$ 0,00
            itens_avaliados.append(
                {
                    "jogo": nome_jogo,
                    "preco_brl": 0.0,
                    "loja": "Sem preço",
                    "url": "",
                    "abaixo_metade": True,
                    "sem_preco": True,
                }
            )
            linhas_jogos.append(
                {
                    "caixa": caixa.nome,
                    "slug": caixa.slug,
                    "preco_caixa_brl": f"{caixa.preco_brl:.2f}",
                    "jogo": nome_jogo,
                    "preco_jogo_brl": "0.00",
                    "loja": "Sem preço",
                    "url_jogo": "",
                    "abaixo_metade_caixa": "sim",
                    "url_caixa": caixa.url,
                    "origem_pool": origem_pool,
                }
            )

    return itens_avaliados, sem_preco


def _calcular_distribuicao_combo(
    precos_principal: list[float],
    precos_extra: list[float],
    qtd_compra: int,
    qtd_ganha: int,
    custo_total_brl: float,
) -> tuple[Optional[float], Optional[float]]:
    """
    Calcula via convolução discreta exata:
      - P(Soma > custo_total_brl) * 100
      - P(Soma < 0.5 * custo_total_brl) * 100
    para `qtd_compra` sorteios independentes uniformes em `precos_principal`
    somados a `qtd_ganha` sorteios independentes uniformes em `precos_extra`.
    """
    if not precos_principal or not precos_extra or qtd_compra <= 0 or qtd_ganha <= 0:
        return None, None

    escala = 100
    limite_estados = 15000

    def _convoluir(dist: dict[int, float], valores: list[int]) -> dict[int, float]:
        peso = 1.0 / len(valores)
        nova: dict[int, float] = {}
        for soma_atual, prob_atual in dist.items():
            for v in valores:
                chave = soma_atual + v
                nova[chave] = nova.get(chave, 0.0) + prob_atual * peso
        return nova

    def _quantizar_para_reais(dist: dict[int, float]) -> dict[int, float]:
        nova: dict[int, float] = {}
        for soma_cent, prob in dist.items():
            chave = int(round(soma_cent / 100.0))
            nova[chave] = nova.get(chave, 0.0) + prob
        return nova

    vals_main = [int(round(p * escala)) for p in precos_principal]
    vals_extra = [int(round(p * escala)) for p in precos_extra]
    dist: dict[int, float] = {0: 1.0}

    for _ in range(qtd_compra):
        dist = _convoluir(dist, vals_main)
        if escala == 100 and len(dist) > limite_estados:
            dist = _quantizar_para_reais(dist)
            escala = 1
            vals_main = [int(round(p)) for p in precos_principal]
            vals_extra = [int(round(p)) for p in precos_extra]

    for _ in range(qtd_ganha):
        dist = _convoluir(dist, vals_extra)
        if escala == 100 and len(dist) > limite_estados:
            dist = _quantizar_para_reais(dist)
            escala = 1
            vals_extra = [int(round(p)) for p in precos_extra]

    custo_esc = int(round(custo_total_brl * escala))
    prob_acima = sum(prob for soma, prob in dist.items() if soma > custo_esc)
    prob_abaixo_metade = sum(prob for soma, prob in dist.items() if soma * 2 < custo_esc)
    return prob_acima * 100.0, prob_abaixo_metade * 100.0


def avaliar_caixas_premiadas(
    caixas: list[CaixaPremiada],
    precos_map: Optional[dict[str, dict]] = None,
    caminho_precos: Path = CAMINHO_PRECOS_CSV,
    consultar_faltantes: bool = True,
    session: Optional[requests.Session] = None,
    caminho_csv: Path = CAMINHO_CAIXAS_CSV,
    caminho_resumo_csv: Path = CAMINHO_CAIXAS_RESUMO_CSV,
    brl_por_nerdoleta: Optional[float] = None,
) -> list[dict]:
    """
    Avalia se cada caixa premiada vale a pena com base no preço real em R$ de cada jogo:
      1) Média de valor de todos os jogos > valor da caixa (chances iguais por padrão);
      2) Menor jogo >= 50% do valor da caixa.
    Quando houver Caixa Extra por quantidade de compras (ex.: comprando N caixas
    ganha +M Caixa Extra), avalia também o cenário do combo lado a lado.
    Prêmios em Nerdoletas (ex.: '100 Nerdoletas', '300 NL') são convertidos para R$
    usando a cotação R$/NL de mercado (`brl_por_nerdoleta` ou mediana calculada).
    """
    mapa = dict(precos_map) if precos_map is not None else _carregar_precos_csv(caminho_precos)
    taxa_nl = _resolver_taxa_brl_por_nl(brl_por_nerdoleta, mapa)
    cache_anterior = _carregar_cache_caixas_csv(caminho_csv)
    sess = session or requests.Session()
    resultados: list[dict] = []
    linhas_jogos: list[dict] = []
    linhas_resumo: list[dict] = []

    for caixa in caixas:
        itens_avaliados, sem_preco = _avaliar_lista_itens(
            caixa.jogos,
            caixa=caixa,
            origem_pool="principal",
            mapa=mapa,
            taxa_nl=taxa_nl,
            cache_anterior=cache_anterior,
            consultar_faltantes=consultar_faltantes,
            sess=sess,
            linhas_jogos=linhas_jogos,
        )

        eh_alacarte = bool(caixa.grupos_alacarte)
        itens_por_chave: dict[str, dict] = {
            normalizar_chave(i["jogo"]): i for i in itens_avaliados
        }
        melhor_selecao: list[dict] = []
        if eh_alacarte:
            itens_para_calculo: list[dict] = []
            for grp in caixa.grupos_alacarte:
                cands_grp = []
                for nj in grp["jogos"]:
                    it = itens_por_chave.get(normalizar_chave(nj))
                    if it is not None:
                        cands_grp.append(it)
                cands_grp.sort(key=lambda x: -x["preco_brl"])
                escolhidos = cands_grp[: int(grp["max_escolhas"])]
                itens_para_calculo.extend(escolhidos)
                melhor_selecao.append(
                    {
                        "grupo": grp["grupo"],
                        "max_escolhas": int(grp["max_escolhas"]),
                        "escolhidos": [
                            {"jogo": e["jogo"], "preco_brl": e["preco_brl"], "loja": e["loja"]}
                            for e in escolhidos
                        ],
                    }
                )
        else:
            itens_para_calculo = itens_avaliados

        precos_validos = [i["preco_brl"] for i in itens_para_calculo]
        if precos_validos:
            media_brl = statistics.mean(precos_validos)
            mediana_brl = statistics.median(precos_validos)
            diferenca_media = media_brl - caixa.preco_brl
            jogos_acima_preco = sum(1 for p in precos_validos if p > caixa.preco_brl)
            chance_acima_preco_pct = (jogos_acima_preco / len(precos_validos)) * 100.0
            menor_item = min(itens_para_calculo, key=lambda i: i["preco_brl"])
            maior_item = max(itens_para_calculo, key=lambda i: i["preco_brl"])
            menor_jogo = menor_item["jogo"]
            menor_preco = menor_item["preco_brl"]
            maior_jogo = maior_item["jogo"]
            maior_preco = maior_item["preco_brl"]
        else:
            media_brl = None
            mediana_brl = None
            diferenca_media = None
            jogos_acima_preco = 0
            chance_acima_preco_pct = None
            menor_jogo = ""
            menor_preco = None
            maior_jogo = ""
            maior_preco = None

        metade_caixa = caixa.preco_brl / 2.0
        criterio_media_ok = (media_brl is not None) and (media_brl > caixa.preco_brl)
        criterio_minimo_ok = (menor_preco is not None) and (menor_preco >= metade_caixa)
        vale_a_pena = bool(criterio_media_ok and criterio_minimo_ok)

        motivos: list[str] = []
        if media_brl is None:
            motivos.append("Sem preços disponíveis para calcular a média")
        elif criterio_media_ok:
            motivos.append(
                f"Média {_fmt_brl_ptbr(media_brl)} > {_fmt_brl_ptbr(caixa.preco_brl)}"
            )
        else:
            motivos.append(
                f"Média {_fmt_brl_ptbr(media_brl)} <= {_fmt_brl_ptbr(caixa.preco_brl)}"
            )

        if menor_preco is not None:
            if menor_preco >= metade_caixa:
                motivos.append(
                    f"Menor jogo ({menor_jogo}: {_fmt_brl_ptbr(menor_preco)}) >= 50% ({_fmt_brl_ptbr(metade_caixa)})"
                )
            else:
                motivos.append(
                    f"Menor jogo ({menor_jogo}: {_fmt_brl_ptbr(menor_preco)}) < 50% da caixa ({_fmt_brl_ptbr(metade_caixa)})"
                )

        # Avaliação opcional do combo com Caixa Extra por quantidade de compras
        caixa_extra_info: Optional[dict] = None
        qtd_compra = caixa.caixa_extra_qtd_compra
        qtd_ganha = max(1, int(caixa.caixa_extra_qtd_ganha or 1))
        if qtd_compra is not None and qtd_compra > 0 and (
            caixa.jogos_caixa_extra or (caixa.caixa_extra_mesmo_pool and itens_para_calculo)
        ):
            if caixa.jogos_caixa_extra:
                itens_extra, sem_preco_extra = _avaliar_lista_itens(
                    caixa.jogos_caixa_extra,
                    caixa=caixa,
                    origem_pool="extra",
                    mapa=mapa,
                    taxa_nl=taxa_nl,
                    cache_anterior=cache_anterior,
                    consultar_faltantes=consultar_faltantes,
                    sess=sess,
                    linhas_jogos=linhas_jogos,
                )
                extra_mesmo_pool = False
            else:
                itens_extra = list(itens_para_calculo)
                sem_preco_extra = list(sem_preco)
                extra_mesmo_pool = True

            precos_extra = [i["preco_brl"] for i in itens_extra]
            if precos_extra and precos_validos and media_brl is not None and menor_preco is not None:
                extra_media = statistics.mean(precos_extra)
                extra_mediana = statistics.median(precos_extra)
                extra_menor_it = min(itens_extra, key=lambda i: i["preco_brl"])
                extra_maior_it = max(itens_extra, key=lambda i: i["preco_brl"])
                extra_menor_jogo = extra_menor_it["jogo"]
                extra_menor_preco = extra_menor_it["preco_brl"]
                extra_maior_jogo = extra_maior_it["jogo"]
                extra_maior_preco = extra_maior_it["preco_brl"]

                combo_custo = caixa.preco_brl * qtd_compra
                combo_media_total = (media_brl * qtd_compra) + (extra_media * qtd_ganha)
                combo_media_por_caixa = combo_media_total / qtd_compra
                combo_diferenca_media = combo_media_total - combo_custo
                combo_piso_total = (menor_preco * qtd_compra) + (extra_menor_preco * qtd_ganha)
                combo_piso_por_caixa = combo_piso_total / qtd_compra
                combo_chance_acima, combo_chance_abaixo_metade = _calcular_distribuicao_combo(
                    precos_validos,
                    precos_extra,
                    qtd_compra=qtd_compra,
                    qtd_ganha=qtd_ganha,
                    custo_total_brl=combo_custo,
                )

                combo_metade = combo_custo / 2.0
                combo_criterio_media_ok = combo_media_total > combo_custo
                combo_criterio_minimo_ok = combo_piso_total >= combo_metade
                combo_vale_a_pena = bool(combo_criterio_media_ok and combo_criterio_minimo_ok)

                motivos_combo: list[str] = []
                if combo_criterio_media_ok:
                    motivos_combo.append(
                        f"Média combo {_fmt_brl_ptbr(combo_media_total)} "
                        f"({_fmt_brl_ptbr(combo_media_por_caixa)}/caixa) > {_fmt_brl_ptbr(combo_custo)}"
                    )
                else:
                    motivos_combo.append(
                        f"Média combo {_fmt_brl_ptbr(combo_media_total)} <= {_fmt_brl_ptbr(combo_custo)}"
                    )

                if combo_criterio_minimo_ok:
                    motivos_combo.append(
                        f"Piso combo {_fmt_brl_ptbr(combo_piso_total)} >= 50% ({_fmt_brl_ptbr(combo_metade)})"
                    )
                else:
                    motivos_combo.append(
                        f"Piso combo {_fmt_brl_ptbr(combo_piso_total)} < 50% ({_fmt_brl_ptbr(combo_metade)})"
                    )

                extra_com_preco_real = sum(1 for i in itens_extra if not i.get("sem_preco"))
                caixa_extra_info = {
                    "qtd_compra": qtd_compra,
                    "qtd_ganha": qtd_ganha,
                    "mesmo_pool": extra_mesmo_pool,
                    "jogos_total": len(itens_extra),
                    "jogos_com_preco": extra_com_preco_real,
                    "jogos_sem_preco": sem_preco_extra,
                    "media_brl": extra_media,
                    "mediana_brl": extra_mediana,
                    "menor_jogo": extra_menor_jogo,
                    "menor_preco_brl": extra_menor_preco,
                    "maior_jogo": extra_maior_jogo,
                    "maior_preco_brl": extra_maior_preco,
                    "jogos_detalhe": sorted(itens_extra, key=lambda i: i["preco_brl"]),
                    "combo_custo_brl": combo_custo,
                    "combo_media_total_brl": combo_media_total,
                    "combo_media_por_caixa_brl": combo_media_por_caixa,
                    "combo_diferenca_media_brl": combo_diferenca_media,
                    "combo_piso_total_brl": combo_piso_total,
                    "combo_piso_por_caixa_brl": combo_piso_por_caixa,
                    "combo_chance_acima_custo_pct": combo_chance_acima,
                    "combo_chance_abaixo_metade_pct": combo_chance_abaixo_metade,
                    "combo_criterio_media_ok": combo_criterio_media_ok,
                    "combo_criterio_minimo_ok": combo_criterio_minimo_ok,
                    "combo_vale_a_pena": combo_vale_a_pena,
                    "combo_motivo_veredito": " | ".join(motivos_combo),
                }

        jogos_com_preco_real = sum(1 for i in itens_avaliados if not i.get("sem_preco"))
        motivo_veredito = " | ".join(motivos)
        resultado = {
            "caixa": caixa.nome,
            "slug": caixa.slug,
            "url_caixa": caixa.url,
            "preco_caixa_brl": caixa.preco_brl,
            "caixas_restantes": caixa.caixas_restantes,
            "jogos_total": len(caixa.jogos),
            "jogos_com_preco": jogos_com_preco_real,
            "jogos_sem_preco": sem_preco,
            "media_brl": media_brl,
            "mediana_brl": mediana_brl,
            "diferenca_media_brl": diferenca_media,
            "chance_acima_preco_pct": chance_acima_preco_pct,
            "jogos_acima_preco": jogos_acima_preco,
            "jogos_base_calculo": len(precos_validos),
            "menor_jogo": menor_jogo,
            "menor_preco_brl": menor_preco,
            "maior_jogo": maior_jogo,
            "maior_preco_brl": maior_preco,
            "tem_jogo_extra": caixa.tem_jogo_extra,
            "bonus_extras": caixa.bonus_extras,
            "cupons_texto": caixa.cupons_texto,
            "criterio_media_ok": criterio_media_ok,
            "criterio_minimo_ok": criterio_minimo_ok,
            "vale_a_pena": vale_a_pena,
            "motivo_veredito": motivo_veredito,
            "eh_alacarte": eh_alacarte,
            "melhor_selecao": melhor_selecao,
            "jogos_detalhe": sorted(itens_para_calculo, key=lambda i: i["preco_brl"]),
            "caixa_extra": caixa_extra_info,
        }
        resultados.append(resultado)
        linhas_resumo.append(
            {
                "caixa": caixa.nome,
                "slug": caixa.slug,
                "url_caixa": caixa.url,
                "preco_caixa_brl": f"{caixa.preco_brl:.2f}",
                "caixas_restantes": "" if caixa.caixas_restantes is None else caixa.caixas_restantes,
                "jogos_total": len(caixa.jogos),
                "jogos_com_preco": jogos_com_preco_real,
                "jogos_sem_preco": len(sem_preco),
                "media_brl": f"{media_brl:.2f}" if media_brl is not None else "",
                "mediana_brl": f"{mediana_brl:.2f}" if mediana_brl is not None else "",
                "diferenca_media_brl": f"{diferenca_media:.2f}" if diferenca_media is not None else "",
                "chance_acima_preco_pct": f"{chance_acima_preco_pct:.1f}" if chance_acima_preco_pct is not None else "",
                "jogos_acima_preco": jogos_acima_preco,
                "menor_jogo": menor_jogo,
                "menor_preco_brl": f"{menor_preco:.2f}" if menor_preco is not None else "",
                "maior_jogo": maior_jogo,
                "maior_preco_brl": f"{maior_preco:.2f}" if maior_preco is not None else "",
                "tem_jogo_extra": "sim" if caixa.tem_jogo_extra else "nao",
                "bonus_extras": caixa.bonus_extras,
                "cupons_texto": caixa.cupons_texto,
                "criterio_media_ok": "sim" if criterio_media_ok else "nao",
                "criterio_minimo_ok": "sim" if criterio_minimo_ok else "nao",
                "vale_a_pena": "sim" if vale_a_pena else "nao",
                "motivo_veredito": motivo_veredito,
                "caixa_extra_qtd_compra": (
                    caixa_extra_info["qtd_compra"] if caixa_extra_info else ""
                ),
                "caixa_extra_qtd_ganha": (
                    caixa_extra_info["qtd_ganha"] if caixa_extra_info else ""
                ),
                "caixa_extra_jogos_total": (
                    caixa_extra_info["jogos_total"] if caixa_extra_info else ""
                ),
                "caixa_extra_media_brl": (
                    f"{caixa_extra_info['media_brl']:.2f}" if caixa_extra_info else ""
                ),
                "caixa_extra_menor_preco_brl": (
                    f"{caixa_extra_info['menor_preco_brl']:.2f}" if caixa_extra_info else ""
                ),
                "combo_custo_brl": (
                    f"{caixa_extra_info['combo_custo_brl']:.2f}" if caixa_extra_info else ""
                ),
                "combo_media_total_brl": (
                    f"{caixa_extra_info['combo_media_total_brl']:.2f}" if caixa_extra_info else ""
                ),
                "combo_media_por_caixa_brl": (
                    f"{caixa_extra_info['combo_media_por_caixa_brl']:.2f}" if caixa_extra_info else ""
                ),
                "combo_piso_total_brl": (
                    f"{caixa_extra_info['combo_piso_total_brl']:.2f}" if caixa_extra_info else ""
                ),
                "combo_chance_acima_custo_pct": (
                    f"{caixa_extra_info['combo_chance_acima_custo_pct']:.1f}"
                    if caixa_extra_info and caixa_extra_info.get("combo_chance_acima_custo_pct") is not None
                    else ""
                ),
                "combo_chance_abaixo_metade_pct": (
                    f"{caixa_extra_info['combo_chance_abaixo_metade_pct']:.2f}"
                    if caixa_extra_info and caixa_extra_info.get("combo_chance_abaixo_metade_pct") is not None
                    else ""
                ),
                "combo_vale_a_pena": (
                    ("sim" if caixa_extra_info["combo_vale_a_pena"] else "nao")
                    if caixa_extra_info
                    else ""
                ),
            }
        )

    caminho_csv.parent.mkdir(parents=True, exist_ok=True)
    tmp_csv = caminho_csv.with_suffix(".csv.tmp")
    with tmp_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS_CAIXAS_CSV)
        w.writeheader()
        w.writerows(linhas_jogos)
    os.replace(tmp_csv, caminho_csv)

    caminho_resumo_csv.parent.mkdir(parents=True, exist_ok=True)
    tmp_resumo = caminho_resumo_csv.with_suffix(".csv.tmp")
    with tmp_resumo.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS_CAIXAS_RESUMO_CSV)
        w.writeheader()
        w.writerows(linhas_resumo)
    os.replace(tmp_resumo, caminho_resumo_csv)

    return resultados


def imprimir_resumo_caixas(resultados: list[dict]) -> None:
    print(f"\n=== CAIXAS PREMIADAS NERDOLADA ({len(resultados)}) ===")
    if not resultados:
        print("  Nenhuma caixa premiada encontrada.")
        return
    for r in resultados:
        status = "VALE A PENA" if r["vale_a_pena"] else "NÃO VALE"
        print(
            f"\n  [{status}] {r['caixa']} — {_fmt_brl_ptbr(r['preco_caixa_brl'])} "
            f"({r['jogos_com_preco']}/{r['jogos_total']} jogos com preço)"
        )
        chance_txt = (
            f" | Chance > caixa: {r['chance_acima_preco_pct']:.1f}% ({r['jogos_acima_preco']}/{r['jogos_base_calculo']})"
            if r.get("chance_acima_preco_pct") is not None
            else ""
        )
        print(f"    Média: {_fmt_brl_ptbr(r['media_brl'])}{chance_txt} | Menor: {r['menor_jogo']} ({_fmt_brl_ptbr(r['menor_preco_brl'])}) | Maior: {r['maior_jogo']} ({_fmt_brl_ptbr(r['maior_preco_brl'])})")
        if r.get("bonus_extras"):
            print(f"    Extras/Cupom: {r['bonus_extras']}")
        print(f"    Veredito: {r['motivo_veredito']}")
        if r.get("eh_alacarte") and r.get("melhor_selecao"):
            print("    Melhor seleção possível (À La Carte):")
            for grp in r["melhor_selecao"]:
                nomes_g = ", ".join(
                    f"{e['jogo']} ({_fmt_brl_ptbr(e['preco_brl'])})"
                    for e in grp["escolhidos"]
                )
                print(f"      [{grp['grupo']} — top {grp['max_escolhas']}]: {nomes_g}")
        if r.get("jogos_sem_preco"):
            print(f"    Sem preço encontrado: {', '.join(r['jogos_sem_preco'])}")
        for j in r.get("jogos_detalhe") or []:
            marca = " [< 50%]" if j.get("abaixo_metade") else ""
            print(f"      - {j['jogo']}: {_fmt_brl_ptbr(j['preco_brl'])} ({j['loja']}){marca}")
        ex = r.get("caixa_extra")
        if ex:
            st_combo = "VALE NO COMBO" if ex.get("combo_vale_a_pena") else "NÃO VALE NO COMBO"
            ch_lucro = ex.get("combo_chance_acima_custo_pct")
            ch_risco = ex.get("combo_chance_abaixo_metade_pct")
            prob_txt = (
                f" | P(>pago)={ch_lucro:.1f}% | P(<50%)={ch_risco:.2f}%"
                if ch_lucro is not None and ch_risco is not None
                else ""
            )
            print(
                f"    [{st_combo}] Combo {ex['qtd_compra']}x (+{ex['qtd_ganha']} Caixa Extra) — "
                f"Custo: {_fmt_brl_ptbr(ex['combo_custo_brl'])} | "
                f"Média total: {_fmt_brl_ptbr(ex['combo_media_total_brl'])} "
                f"({_fmt_brl_ptbr(ex['combo_media_por_caixa_brl'])}/caixa) | "
                f"Piso: {_fmt_brl_ptbr(ex['combo_piso_total_brl'])}{prob_txt}"
            )
            print(f"    Veredito combo: {ex['combo_motivo_veredito']}")
            if not ex.get("mesmo_pool"):
                print(
                    f"    Caixa Extra ({ex['jogos_com_preco']}/{ex['jogos_total']} precificados, "
                    f"média {_fmt_brl_ptbr(ex['media_brl'])}, menor {ex['menor_jogo']} "
                    f"{_fmt_brl_ptbr(ex['menor_preco_brl'])}, maior {ex['maior_jogo']} "
                    f"{_fmt_brl_ptbr(ex['maior_preco_brl'])}):"
                )
                for j in ex.get("jogos_detalhe") or []:
                    print(f"      * [EXTRA] {j['jogo']}: {_fmt_brl_ptbr(j['preco_brl'])} ({j['loja']})")


def executar_analise_caixas(
    consultar_faltantes: bool = True,
    caminho_precos: Path = CAMINHO_PRECOS_CSV,
    brl_por_nerdoleta: Optional[float] = None,
) -> list[dict]:
    sess = requests.Session()
    caixas = coletar_caixas_premiadas(session=sess)
    resultados = avaliar_caixas_premiadas(
        caixas,
        caminho_precos=caminho_precos,
        consultar_faltantes=consultar_faltantes,
        session=sess,
        brl_por_nerdoleta=brl_por_nerdoleta,
    )
    return resultados


def main() -> None:
    resultados = executar_analise_caixas()
    imprimir_resumo_caixas(resultados)


if __name__ == "__main__":
    main()
