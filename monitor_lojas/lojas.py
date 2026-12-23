import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

try:
    from .config import (
        APENAS_VENDA_DIRETA,
        CAMINHO_SITEMAP_CACHE,
        HEADERS,
        LUDOPEDIA_ACCESS_TOKEN,
        ORDENACAO_LOJA,
    )
    from .parser import (
        Oferta,
        eh_anuncio_nao_base_pela_pagina,
        motivo_rejeicao_jogo_base,
        nome_canonico_jogo,
        normalizar_chave,
        normalizar_texto,
        parse_ofertas_api,
        parse_preco_brl,
    )
except ImportError:
    from config import (
        APENAS_VENDA_DIRETA,
        CAMINHO_SITEMAP_CACHE,
        HEADERS,
        LUDOPEDIA_ACCESS_TOKEN,
        ORDENACAO_LOJA,
    )
    from parser import (
        Oferta,
        eh_anuncio_nao_base_pela_pagina,
        motivo_rejeicao_jogo_base,
        nome_canonico_jogo,
        normalizar_chave,
        normalizar_texto,
        parse_ofertas_api,
        parse_preco_brl,
    )


URL_LUDOPEDIA_API_ANUNCIOS = "https://ludopedia.com.br/api/v1/anuncios"
URL_RADARTABULEIRO_SITEMAP = "https://www.radartabuleiro.com.br/sitemap.xml"
URL_BUSCAPE_BUSCA = "https://www.buscape.com.br/search"

CATEGORIAS_BUSCAPE_IGNORADAS = (
    "/suplementos/",
    "/moveis/",
    "/livros/",
    "/ebook/",
    "/audiobook/",
    "/dvd/",
    "/blu-ray/",
    "/bluray/",
    "/filme/",
    "/filmes/",
    "/musica/",
    "/cd/",
    "/vinil/",
    "/hq/",
    "/hqs/",
    "/quadrinhos/",
    "/celulares/",
    "/eletrodomesticos/",
    "/eletronicos/",
    "/beleza/",
    "/perfumaria/",
    "/moda/",
    "/roupas/",
    "/calcados/",
    "/informatica/",
    "/cama-mesa-banho/",
    "/bebes/",
    "/automotivo/",
    "/video-game/",
    "/videogame/",
    "/console/",
    "/relogios/",
    "/poster/",
)

TERMOS_MIDIA_IGNORADOS_BUSCAPE = (
    "dvd",
    "blu-ray",
    "bluray",
    "livro",
    "ebook",
    "capa dura",
    "brochura",
    "hq",
    "quadrinho",
    "vinil",
    "trilha sonora",
    "soundtrack",
    "camiseta",
    "camisa",
    "caneca",
    "poster",
)

TERMOS_CONTEXTO_BG = (
    "jogo",
    "jogos",
    "tabuleiro",
    "cartas",
    "board game",
    "boardgame",
    "card game",
    "galapagos",
    "devir",
    "grok",
    "papergames",
    "asmodee",
    "buro",
    "meeple",
    "conclave",
    "bucaneiros",
    "mosaico",
    "grow",
    "copag",
)


@dataclass
class OfertaLoja:
    loja: str
    preco: float
    condicao: str
    titulo: str
    url: str


@dataclass
class ResultadoMultiLoja:
    jogo: str
    ludopedia: Optional[Oferta] = None
    amazon: Optional[OfertaLoja] = None
    mercadolivre: Optional[OfertaLoja] = None
    outras_lojas: Optional[OfertaLoja] = None
    mediana_90d_brl: Optional[float] = None
    menor_historico_brl: Optional[float] = None

    def todas_ofertas_loja(self) -> list[OfertaLoja]:
        lista: list[OfertaLoja] = []
        if self.ludopedia is not None:
            lista.append(
                OfertaLoja(
                    loja="Ludopedia",
                    preco=self.ludopedia.preco,
                    condicao=self.ludopedia.condicao,
                    titulo=self.ludopedia.titulo_anuncio,
                    url=self.ludopedia.url,
                )
            )
        for o in (self.amazon, self.mercadolivre, self.outras_lojas):
            if o is not None:
                lista.append(o)
        lista.sort(key=lambda x: x.preco)
        return lista

    def menor_oferta(self) -> Optional[OfertaLoja]:
        todas = self.todas_ofertas_loja()
        return todas[0] if todas else None

    def segunda_menor_oferta(self) -> Optional[OfertaLoja]:
        todas = self.todas_ofertas_loja()
        return todas[1] if len(todas) >= 2 else None


def _encontrar_id_jogo_exato(payload: dict, nome_jogo: str) -> Optional[int]:
    alvo = normalizar_chave(nome_jogo)
    for item in payload.get("jogos") or []:
        if not isinstance(item, dict):
            continue
        if normalizar_chave(str(item.get("nm_jogo") or "")) == alvo:
            id_jogo = item.get("id_jogo")
            if id_jogo is not None:
                try:
                    return int(id_jogo)
                except (TypeError, ValueError):
                    return None
    return None


def consultar_ludopedia_api(
    session: requests.Session,
    nome_jogo: str,
    access_token: Optional[str] = None,
    validar_pagina: bool = True,
    debug: bool = True,
) -> Optional[Oferta]:
    """Consulta a menor oferta válida de jogo base via API oficial da Ludopedia."""
    token = (access_token or LUDOPEDIA_ACCESS_TOKEN or "").strip()
    if not token:
        return None

    nome_busca = nome_canonico_jogo(nome_jogo)
    headers = {**HEADERS, "Authorization": f"Bearer {token}"}
    params = {
        "search": nome_busca,
        "page": 1,
        "rows": 40,
        "o": ORDENACAO_LOJA,
        "id_departamento": 1,
        "agrupado_jogos": 1,
    }
    if APENAS_VENDA_DIRETA:
        params["tp_anuncio"] = "V"

    resp = session.get(URL_LUDOPEDIA_API_ANUNCIOS, params=params, headers=headers, timeout=20)
    resp.raise_for_status()
    payload = resp.json()
    url_fallback = f"https://ludopedia.com.br/loja/bg?q={nome_busca}&o={ORDENACAO_LOJA}"
    ofertas = parse_ofertas_api(payload, nome_busca, url_fallback, debug=debug)

    if not ofertas:
        id_jogo = _encontrar_id_jogo_exato(payload, nome_busca)
        if id_jogo is not None:
            if debug:
                print(f"[AGRUPADO API] {nome_jogo}: filtrando por id_jogo={id_jogo}")
            params["id_jogo"] = id_jogo
            resp2 = session.get(
                URL_LUDOPEDIA_API_ANUNCIOS, params=params, headers=headers, timeout=20
            )
            resp2.raise_for_status()
            ofertas = parse_ofertas_api(resp2.json(), nome_busca, url_fallback, debug=debug)

    if not ofertas:
        return None

    for o in ofertas:
        o.jogo = nome_jogo

    if not validar_pagina:
        return ofertas[0]

    for oferta in ofertas:
        if "/produto/" not in oferta.url:
            return oferta
        try:
            r_pag = session.get(oferta.url, headers=HEADERS, timeout=15)
            if r_pag.status_code != 200:
                return oferta
            motivo = eh_anuncio_nao_base_pela_pagina(r_pag.text)
            if motivo is None:
                return oferta
            if debug:
                print(
                    f"[SKIP {motivo}] {nome_jogo}: "
                    f"titulo='{oferta.titulo_anuncio}' url='{oferta.url}'"
                )
        except requests.RequestException:
            return oferta

    return None


def carregar_sitemap_radartabuleiro(
    session: Optional[requests.Session] = None,
    cache_path: Path = CAMINHO_SITEMAP_CACHE,
    horas_cache: float = 24.0,
) -> dict[str, str]:
    """Carrega mapa {slug: url_completa} de jogos do RadarTabuleiro com cache em disco."""
    if cache_path.exists() and horas_cache > 0:
        try:
            dados = json.loads(cache_path.read_text(encoding="utf-8"))
            dt_str = dados.get("atualizado_em") or ""
            dt = datetime.fromisoformat(dt_str) if dt_str else None
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - dt.astimezone(timezone.utc) <= timedelta(
                    hours=horas_cache
                ):
                    slugs = dados.get("slugs") or {}
                    if isinstance(slugs, dict) and slugs:
                        return slugs
        except Exception:
            pass

    sess = session or requests.Session()
    try:
        resp = sess.get(URL_RADARTABULEIRO_SITEMAP, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        pares = re.findall(
            r"<loc>(https://www\.radartabuleiro\.com\.br/jogo/([^<\s]+))</loc>",
            resp.text,
        )
        slug_map = {slug: url for url, slug in pares}
        if slug_map:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(
                json.dumps(
                    {
                        "atualizado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "slugs": slug_map,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        return slug_map
    except Exception:
        return {}
    finally:
        if session is None:
            sess.close()


def resolver_slug_radartabuleiro(nome_jogo: str, slug_map: dict[str, str]) -> Optional[str]:
    """Tenta resolver a URL de um jogo no sitemap do RadarTabuleiro a partir do nome."""
    if not slug_map:
        return None

    candidatos_texto = [
        nome_jogo,
        re.sub(r"\([^)]*\)", "", nome_jogo).strip(),
        re.sub(r":\s*edi[cç][aã]o.*$", "", nome_jogo, flags=re.IGNORECASE).strip(),
        re.sub(r"\bsegunda\s+edi[cç][aã]o\b", "", nome_jogo, flags=re.IGNORECASE).strip(),
    ]
    for texto in candidatos_texto:
        slug = re.sub(r"[^a-z0-9]+", "-", normalizar_chave(texto)).strip("-")
        if slug and slug in slug_map:
            return slug_map[slug]

    return None


def parse_radartabuleiro_html(
    html: str, url_jogo: str
) -> tuple[Optional[OfertaLoja], Optional[OfertaLoja], Optional[float], Optional[float]]:
    """
    Extrai de `/jogo/<slug>` no RadarTabuleiro:
      - oferta no Mercado Livre (se disponível)
      - menor oferta entre as demais lojas especializadas
      - mediana dos últimos 90 dias (se informada)
      - menor preço histórico registrado (se informado)
    """
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.select_one("h1")
    titulo_jogo = normalizar_texto(h1.get_text(" ", strip=True)) if h1 else ""

    oferta_ml: Optional[OfertaLoja] = None
    menor_outra: Optional[OfertaLoja] = None

    for tr in soup.select("section.gp-stores table tr"):
        cols = tr.select("th, td")
        if len(cols) < 3:
            continue

        a_loja = tr.select_one("a.gp-table__store")
        if a_loja:
            partes_loja = [
                str(s).strip()
                for s in a_loja.find_all(string=True)
                if str(s).strip()
                and not any(
                    "store-icon" in (p.get("class") or []) or p.get("aria-hidden") == "true"
                    for p in s.parents
                )
            ]
            nome_loja = normalizar_texto(" ".join(partes_loja) or a_loja.get_text(" ", strip=True))
        else:
            nome_loja = normalizar_texto(cols[0].get_text(" ", strip=True))
        if not nome_loja or normalizar_chave(nome_loja) == "loja":
            continue

        # Ignora linha da Amazon sem preço numérico ("Preço na loja / Ver preço")
        preco_pix = parse_preco_brl(cols[1].get_text(" ", strip=True))
        preco_cartao = parse_preco_brl(cols[2].get_text(" ", strip=True))
        precos_validos = [p for p in (preco_pix, preco_cartao) if p is not None and p > 0]
        if not precos_validos:
            continue
        preco = min(precos_validos)

        a_ir = tr.select_one("a.gp-table__go, td:last-child a[href]")
        href = (a_ir.get("href") or "").strip() if a_ir else ""
        url_oferta = urljoin(url_jogo, href) if href else url_jogo

        if "mercado livre" in normalizar_chave(nome_loja):
            if oferta_ml is None or preco < oferta_ml.preco:
                oferta_ml = OfertaLoja(
                    loja="Mercado Livre",
                    preco=preco,
                    condicao="novo",
                    titulo=titulo_jogo,
                    url=url_oferta,
                )
        else:
            if menor_outra is None or preco < menor_outra.preco:
                menor_outra = OfertaLoja(
                    loja=nome_loja,
                    preco=preco,
                    condicao="novo",
                    titulo=titulo_jogo,
                    url=url_oferta,
                )

    texto_pagina = normalizar_texto(soup.get_text(" ", strip=True))
    mediana_90d: Optional[float] = None
    menor_hist: Optional[float] = None

    m_med = re.search(
        r"mediana\s+(?:dos\s+últimos|de)\s+90\s+dias\s*\(?\s*R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})",
        texto_pagina,
        flags=re.IGNORECASE,
    )
    if m_med:
        mediana_90d = parse_preco_brl(m_med.group(1))

    m_min = re.search(
        r"Menor preço que registramos foi\s*R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})",
        texto_pagina,
        flags=re.IGNORECASE,
    )
    if m_min:
        menor_hist = parse_preco_brl(m_min.group(1))

    return oferta_ml, menor_outra, mediana_90d, menor_hist


def consultar_radartabuleiro(
    session: requests.Session,
    nome_jogo: str,
    slug_map: dict[str, str],
) -> tuple[Optional[OfertaLoja], Optional[OfertaLoja], Optional[float], Optional[float]]:
    url_jogo = resolver_slug_radartabuleiro(nome_jogo, slug_map)
    if not url_jogo:
        return None, None, None, None

    try:
        resp = session.get(url_jogo, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            return None, None, None, None
        return parse_radartabuleiro_html(resp.text, url_jogo)
    except requests.RequestException:
        return None, None, None, None


def _identificar_loja_buscape(texto_card: str) -> str:
    chave = normalizar_chave(texto_card)
    if "amazon" in chave:
        return "Amazon"
    if "mercado livre" in chave or "mercadolivre" in chave:
        return "Mercado Livre"
    if "magazine luiza" in chave or "magalu" in chave:
        return "Magazine Luiza"
    if "americanas" in chave:
        return "Americanas"
    if "casas bahia" in chave:
        return "Casas Bahia"
    if "kabum" in chave:
        return "KaBuM!"
    return "Buscapé"


def parse_buscape_html(
    html: str, nome_jogo: str, url_busca: str = URL_BUSCAPE_BUSCA
) -> tuple[Optional[OfertaLoja], Optional[OfertaLoja], Optional[OfertaLoja]]:
    """
    Extrai do Buscapé as menores ofertas válidas para o jogo base, separando:
      (oferta_amazon, oferta_mercadolivre, menor_outro_varejo).
    """
    soup = BeautifulSoup(html, "html.parser")
    oferta_amz: Optional[OfertaLoja] = None
    oferta_ml: Optional[OfertaLoja] = None
    outra_loja: Optional[OfertaLoja] = None

    nome_curto = len(normalizar_chave(nome_jogo).split()) <= 1

    for card in soup.select("[data-testid='product-card']"):
        el_tit = card.select_one("h2[data-testid='product-card::name'], h2")
        el_preco = card.select_one("[data-testid='product-card::price']")
        el_link = card.select_one("a[href]") or (card if card.name == "a" else None)

        titulo = normalizar_texto(el_tit.get_text(" ", strip=True)) if el_tit else ""
        if not titulo:
            continue

        href = (el_link.get("href") or "").strip() if el_link else ""
        href_norm = normalizar_chave(href)
        if any(cat in href_norm for cat in CATEGORIAS_BUSCAPE_IGNORADAS):
            continue

        texto_card = normalizar_texto(card.get_text(" ", strip=True))
        texto_norm = normalizar_chave(texto_card)
        titulo_norm = normalizar_chave(titulo)
        nome_norm = normalizar_chave(nome_jogo)

        # Ignora mídias e produtos não relacionados (ex.: DVD, livro, HQ, camiseta)
        tokens_titulo = set(re.findall(r"[a-z0-9-]+", titulo_norm))
        tokens_nome = set(re.findall(r"[a-z0-9-]+", nome_norm))
        if any(
            (t in tokens_titulo or (len(t.split()) > 1 and t in titulo_norm))
            and t not in tokens_nome
            and t not in nome_norm
            for t in TERMOS_MIDIA_IGNORADOS_BUSCAPE
        ):
            continue

        # Para nomes de 1 palavra (ex.: "Trio", "Oak", "Pessoa"), exige contexto de board game
        if nome_curto:
            tem_contexto = (
                "/jogos" in href_norm
                or "/brinquedos" in href_norm
                or any(t in texto_norm for t in TERMOS_CONTEXTO_BG)
            )
            if not tem_contexto:
                continue

        if motivo_rejeicao_jogo_base(nome_jogo, titulo, "") is not None:
            continue

        preco_raw = el_preco.get_text(" ", strip=True) if el_preco else texto_card
        preco = parse_preco_brl(preco_raw)
        if preco is None or preco <= 0:
            continue

        loja = _identificar_loja_buscape(texto_card)
        url_final = urljoin(url_busca, href) if href else url_busca
        cand = OfertaLoja(
            loja=loja,
            preco=preco,
            condicao="novo",
            titulo=titulo,
            url=url_final,
        )

        if loja == "Amazon":
            if oferta_amz is None or cand.preco < oferta_amz.preco:
                oferta_amz = cand
        elif loja == "Mercado Livre":
            if oferta_ml is None or cand.preco < oferta_ml.preco:
                oferta_ml = cand
        else:
            if outra_loja is None or cand.preco < outra_loja.preco:
                outra_loja = cand

    return oferta_amz, oferta_ml, outra_loja


def consultar_buscape(
    session: requests.Session, nome_jogo: str
) -> tuple[Optional[OfertaLoja], Optional[OfertaLoja], Optional[OfertaLoja]]:
    try:
        termo = f"{nome_jogo} jogo" if len(normalizar_chave(nome_jogo).split()) <= 1 else nome_jogo
        resp = session.get(
            URL_BUSCAPE_BUSCA,
            params={"q": termo},
            headers=HEADERS,
            timeout=20,
        )
        if resp.status_code != 200:
            return None, None, None
        return parse_buscape_html(resp.text, nome_jogo, resp.url)
    except requests.RequestException:
        return None, None, None


def consultar_todas_lojas_jogo(
    session: requests.Session,
    nome_jogo: str,
    slug_map_rt: Optional[dict[str, str]] = None,
    validar_pagina_ludopedia: bool = True,
    consultar_varejo: bool = True,
) -> ResultadoMultiLoja:
    """Consulta Ludopedia (API), RadarTabuleiro (ML + lojas especializadas) e Buscapé (Amazon + varejo)."""
    res = ResultadoMultiLoja(jogo=nome_jogo)

    if LUDOPEDIA_ACCESS_TOKEN:
        res.ludopedia = consultar_ludopedia_api(
            session,
            nome_jogo,
            validar_pagina=validar_pagina_ludopedia,
            debug=True,
        )

    if consultar_varejo:
        if slug_map_rt:
            ml_rt, outra_rt, mediana_90d, menor_hist = consultar_radartabuleiro(
                session, nome_jogo, slug_map_rt
            )
            res.mercadolivre = ml_rt
            res.outras_lojas = outra_rt
            res.mediana_90d_brl = mediana_90d
            res.menor_historico_brl = menor_hist

        amz_bp, ml_bp, outra_bp = consultar_buscape(session, nome_jogo)
        res.amazon = amz_bp
        if ml_bp is not None and (
            res.mercadolivre is None or ml_bp.preco < res.mercadolivre.preco
        ):
            res.mercadolivre = ml_bp
        if outra_bp is not None and (
            res.outras_lojas is None or outra_bp.preco < res.outras_lojas.preco
        ):
            res.outras_lojas = outra_bp

    return res
