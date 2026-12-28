import json
import re
import threading
import time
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
        CAMINHO_SITEMAP_MESADORUDI_CACHE,
        HEADERS,
        LUDOPEDIA_ACCESS_TOKEN,
        MELI_ACCESS_TOKEN,
        MELI_CLIENT_ID,
        MELI_CLIENT_SECRET,
        ORDENACAO_LOJA,
        SERPAPI_KEY,
    )
    from .meli_auth import obter_token_meli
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
    from .precos_manuais import obter_preco_manual
except ImportError:
    from config import (
        APENAS_VENDA_DIRETA,
        CAMINHO_SITEMAP_CACHE,
        CAMINHO_SITEMAP_MESADORUDI_CACHE,
        HEADERS,
        LUDOPEDIA_ACCESS_TOKEN,
        MELI_ACCESS_TOKEN,
        MELI_CLIENT_ID,
        MELI_CLIENT_SECRET,
        ORDENACAO_LOJA,
        SERPAPI_KEY,
    )
    from meli_auth import obter_token_meli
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
    from precos_manuais import obter_preco_manual


URL_LUDOPEDIA_API_ANUNCIOS = "https://ludopedia.com.br/api/v1/anuncios"
URL_RADARTABULEIRO_SITEMAP = "https://www.radartabuleiro.com.br/sitemap.xml"
URL_MESADORUDI_SITEMAP = "https://mesadorudi.com.br/sitemap.xml"
URL_MELI_API_SEARCH = "https://api.mercadolibre.com/sites/MLB/search"
MELI_CATEGORY_BOARDGAMES = "MLB432988"  # Jogos de Tabuleiro e Cartas
URL_BUSCAPE_BUSCA = "https://www.buscape.com.br/search"
URL_QUADRADOAOCUBO_BUSCA = "https://www.quadradoaocubo.com.br/loja/busca.php"
URL_FACILSHOPPING_BUSCA = "https://www.facilshopping.com.br/search/"
URL_SERPAPI_SEARCH = "https://serpapi.com/search.json"

FONTES_EXTERNAS_IGNORADAS_SERPAPI = (
    "ebay",
    "desertcart",
    "czechmovie",
    "ubuy",
    # Lojas estrangeiras / internacionais / não-varejo BR
    "boardgamesnmore",
    "board game bliss",
    "the game steward",
    "kickstarter",
    "miniature market",
    "cardhaus",
    "coolstuffinc",
    "gamenerdz",
    "401 games",
    "zatu",
    "wayland games",
    "philibert",
    "fantasywelt",
    "aliexpress",
    "banggood",
    "dhgate",
    "shein",
    "temu",
    "etsy",
    "stockx",
    "walmart.com",
    "target.com",
    "barnes & noble",
    "best buy",
    "ufpb.br",
    "usp.br",
    "unicamp.br",
    # Lojas de jogos digitais / chaves / consoles / locadoras
    "gamivo",
    "nuuvem",
    "hype games",
    "xbox",
    "steam",
    "playstation",
    "epic games",
    "gog",
    "eneba",
    "g2a",
    "kinguin",
    "green man gaming",
    "fanatical",
    "instant gaming",
    "cdkeys",
    "locadora",
    "aluguel",
    "locacao",
)

TLD_ESTRANGEIROS_IGNORADOS = (
    ".co.uk",
    ".uk",
    ".ca",
    ".de",
    ".fr",
    ".es",
    ".it",
    ".nl",
    ".pl",
    ".eu",
    ".au",
    ".jp",
    ".ae",
    ".sg",
    ".mx",
    ".ar",
    ".cl",
    ".pt",
    ".se",
    ".no",
    ".dk",
    ".cz",
    ".ru",
    ".cn",
    ".tw",
    ".kr",
    ".in",
)

TERMOS_ENVIO_EXTERIOR = (
    "envio internacional",
    "compra internacional",
    "produto internacional",
    "frete internacional",
    "enviado do exterior",
    "enviado da china",
    "envio do exterior",
    "enviado dos eua",
    "enviado por eua",
    "importado da ",
    "importado dos ",
    "remessa conforme",
    "tributos de importacao",
    "impostos de importacao",
    "international shipping",
    "ships from",
    "from abroad",
)

_REGEX_MOEDA_ESTRANGEIRA = re.compile(
    r"(?:US\$|U\$|CA\$|AU\$|NZ\$|MX\$|HK\$|SG\$|€|£|¥|₹|"
    r"\b(?:USD|EUR|GBP|CAD|AUD|JPY|CHF|ARS|CLP|PLN|SEK|CZK|MXN|CNY)\b)",
    re.IGNORECASE,
)


def _eh_moeda_nao_brl(price_str: str = "", currency_str: str = "") -> bool:
    """Retorna True quando moeda ou símbolo de preço não é Real brasileiro (BRL / R$)."""
    curr = (currency_str or "").strip().upper()
    if curr and curr not in ("BRL", "R$"):
        return True
    texto = (price_str or "").strip()
    if not texto:
        return False
    if _REGEX_MOEDA_ESTRANGEIRA.search(texto):
        return True
    if "$" in texto and not re.search(r"R\s*\$", texto, re.IGNORECASE):
        return True
    return False


def _eh_envio_exterior(texto: str) -> bool:
    """Retorna True quando o texto do anúncio/frete indica envio do exterior."""
    norm = normalizar_chave(texto or "")
    return any(termo in norm for termo in TERMOS_ENVIO_EXTERIOR)


def _eh_dominio_estrangeiro(fonte: str, url: str = "") -> bool:
    """Retorna True quando a fonte ou URL (não-Google) usa ccTLD estrangeiro."""
    fonte_low = (fonte or "").strip().lower()
    for tld in TLD_ESTRANGEIROS_IGNORADOS:
        if fonte_low.endswith(tld) or f"{tld}/" in fonte_low:
            return True
    url_low = (url or "").strip().lower()
    if url_low and "google.com" not in url_low:
        m = re.match(r"https?://([^/?#:]+)", url_low)
        host = m.group(1) if m else ""
        if any(host.endswith(tld) for tld in TLD_ESTRANGEIROS_IGNORADOS):
            return True
    return False

TERMOS_NAO_FISICOS_SERPAPI = (
    "steam key",
    "chave digital",
    "jogo digital",
    "aluguel",
    "locacao",
    "xbox",
    "ps4",
    "ps5",
    "nintendo switch",
    "dlc",
    "sleeve",
    "sleeves",
    "insert",
    "expansao",
    "expansion",
    "promo",
    "token",
    " + ",
    "tabuleiro de reserva",
    "peca de reposicao",
    "pecas de reposicao",
    "reposicao",
    "replacement",
    "spare board",
    "spare part",
    "spare parts",
    "somente o tabuleiro",
    "apenas o tabuleiro",
)

_serpapi_lock = threading.Lock()
_serpapi_bloqueado = False


def resetar_estado_serpapi() -> None:
    global _serpapi_bloqueado
    with _serpapi_lock:
        _serpapi_bloqueado = False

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
    ludopedia_indisponivel: bool = False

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


# Controle global adaptativo (AIMD) de taxa e cooldown para a API da Ludopedia
LUDOPEDIA_MIN_INTERVAL_SEGUNDOS: float = 0.60
LUDOPEDIA_MAX_INTERVAL_SEGUNDOS: float = 1.50
LUDOPEDIA_COOLDOWN_PADRAO_SEGUNDOS: float = 45.0
_ludopedia_lock = threading.Lock()
_ludopedia_proximo_slot: float = 0.0
_ludopedia_bloqueado_ate: float = 0.0
_ludopedia_intervalo_atual: float = LUDOPEDIA_MIN_INTERVAL_SEGUNDOS
_ludopedia_sucessos_consecutivos: int = 0


def resetar_cooldown_ludopedia() -> None:
    """Limpa o estado de rate limit/cooldown da Ludopedia (útil em testes)."""
    global _ludopedia_proximo_slot, _ludopedia_bloqueado_ate
    global _ludopedia_intervalo_atual, _ludopedia_sucessos_consecutivos
    with _ludopedia_lock:
        _ludopedia_proximo_slot = 0.0
        _ludopedia_bloqueado_ate = 0.0
        _ludopedia_intervalo_atual = LUDOPEDIA_MIN_INTERVAL_SEGUNDOS
        _ludopedia_sucessos_consecutivos = 0


def _ludopedia_em_cooldown() -> bool:
    with _ludopedia_lock:
        return time.monotonic() < _ludopedia_bloqueado_ate


def _registrar_sucesso_ludopedia() -> None:
    """Reduz gradualmente o intervalo AIMD após 25 sucessos consecutivos sem 429."""
    global _ludopedia_intervalo_atual, _ludopedia_sucessos_consecutivos
    with _ludopedia_lock:
        _ludopedia_sucessos_consecutivos += 1
        if _ludopedia_sucessos_consecutivos >= 25:
            _ludopedia_sucessos_consecutivos = 0
            if _ludopedia_intervalo_atual > LUDOPEDIA_MIN_INTERVAL_SEGUNDOS:
                _ludopedia_intervalo_atual = max(
                    LUDOPEDIA_MIN_INTERVAL_SEGUNDOS,
                    round(_ludopedia_intervalo_atual - 0.05, 3),
                )


def _registrar_cooldown_ludopedia(resp: Optional[requests.Response] = None) -> float:
    global _ludopedia_bloqueado_ate, _ludopedia_intervalo_atual, _ludopedia_sucessos_consecutivos
    espera = LUDOPEDIA_COOLDOWN_PADRAO_SEGUNDOS
    if resp is not None and getattr(resp, "headers", None):
        ra = str(resp.headers.get("Retry-After") or "").strip()
        if ra.isdigit():
            espera = float(max(5, min(int(ra), 60)))
    with _ludopedia_lock:
        agora = time.monotonic()
        _ludopedia_sucessos_consecutivos = 0
        if agora < _ludopedia_bloqueado_ate:
            return max(0.0, _ludopedia_bloqueado_ate - agora)
        _ludopedia_intervalo_atual = min(
            LUDOPEDIA_MAX_INTERVAL_SEGUNDOS,
            round(max(_ludopedia_intervalo_atual, LUDOPEDIA_MIN_INTERVAL_SEGUNDOS) * 1.5, 3),
        )
        _ludopedia_bloqueado_ate = agora + espera
        print(
            f"[RATE LIMIT] Ludopedia retornou HTTP 429; pausando consultas à API por "
            f"{espera:.0f}s (novo intervalo AIMD: {_ludopedia_intervalo_atual:.2f}s) "
            "e usando lojas de fallback."
        )
    return espera


def _aguardar_slot_ludopedia() -> None:
    global _ludopedia_proximo_slot
    with _ludopedia_lock:
        agora = time.monotonic()
        intervalo = max(LUDOPEDIA_MIN_INTERVAL_SEGUNDOS, _ludopedia_intervalo_atual)
        alvo = max(agora, _ludopedia_proximo_slot)
        _ludopedia_proximo_slot = alvo + intervalo
    espera = alvo - agora
    if espera > 0:
        time.sleep(espera)


def _get_ludopedia_com_retry(
    session: requests.Session,
    params: dict,
    headers: dict,
    max_tentativas: int = 2,
) -> requests.Response:
    for tentativa in range(1, max_tentativas + 1):
        _aguardar_slot_ludopedia()
        resp = session.get(URL_LUDOPEDIA_API_ANUNCIOS, params=params, headers=headers, timeout=20)
        if resp.status_code == 429:
            _registrar_cooldown_ludopedia(resp)
            resp.raise_for_status()
        resp.raise_for_status()
        _registrar_sucesso_ludopedia()
        return resp
    raise RuntimeError("Falha inesperada ao consultar API da Ludopedia")


def consultar_ludopedia_api(
    session: requests.Session,
    nome_jogo: str,
    access_token: Optional[str] = None,
    validar_pagina: bool = True,
    debug: bool = True,
    permitir_fallback_leilao: bool = True,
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

    resp = _get_ludopedia_com_retry(session, params, headers)
    payload = resp.json()
    url_fallback = f"https://ludopedia.com.br/loja/bg?q={nome_busca}&o={ORDENACAO_LOJA}"
    ofertas = parse_ofertas_api(payload, nome_busca, url_fallback, debug=debug)

    id_jogo_encontrado: Optional[int] = None
    if not ofertas:
        id_jogo_encontrado = _encontrar_id_jogo_exato(payload, nome_busca)
        if id_jogo_encontrado is not None:
            if debug:
                print(f"[AGRUPADO API] {nome_jogo}: filtrando por id_jogo={id_jogo_encontrado}")
            params["id_jogo"] = id_jogo_encontrado
            resp2 = _get_ludopedia_com_retry(session, params, headers)
            ofertas = parse_ofertas_api(resp2.json(), nome_busca, url_fallback, debug=debug)

    # Fallback seletivo de leilão: executa apenas para jogos prioritários ou quando id_jogo foi encontrado
    if not ofertas and APENAS_VENDA_DIRETA and (permitir_fallback_leilao or id_jogo_encontrado is not None):
        params_leilao = dict(params)
        params_leilao["tp_anuncio"] = "L"
        if id_jogo_encontrado is not None:
            params_leilao["id_jogo"] = id_jogo_encontrado
        if debug:
            print(f"[FALLBACK LEILÃO API] {nome_jogo}: buscando lances de leilão na Ludopedia.")
        resp_l = _get_ludopedia_com_retry(session, params_leilao, headers)
        ofertas = parse_ofertas_api(
            resp_l.json(), nome_busca, url_fallback, debug=debug, incluir_leiloes=True
        )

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

        # Ignora envio do exterior / compra internacional
        if _eh_envio_exterior(texto_norm):
            continue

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
        if _eh_moeda_nao_brl(preco_raw):
            continue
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


def parse_quadradoaocubo_html(
    html: str, nome_jogo: str, url_busca: str = URL_QUADRADOAOCUBO_BUSCA
) -> Optional[OfertaLoja]:
    """Extrai a menor oferta válida de jogo base na loja Quadrado ao Cubo."""
    soup = BeautifulSoup(html, "html.parser")
    melhor: Optional[OfertaLoja] = None
    nome_busca = nome_canonico_jogo(nome_jogo)

    for card in soup.select(".q3-card"):
        classes = " ".join(card.get("class") or []).lower()
        texto_card = normalizar_texto(card.get_text(" ", strip=True))
        texto_norm = normalizar_chave(texto_card)
        if any(
            k in classes or k in texto_norm
            for k in ("esgotado", "indisponivel", "avise me", "avise-me")
        ):
            continue

        el_tit = card.select_one(".q3-card__title, h2, h3")
        titulo = normalizar_texto(el_tit.get_text(" ", strip=True)) if el_tit else ""
        if not titulo:
            continue

        if (
            motivo_rejeicao_jogo_base(nome_jogo, titulo, "") is not None
            and motivo_rejeicao_jogo_base(nome_busca, titulo, "") is not None
        ):
            continue

        el_preco = card.select_one(".q3-price__now, .q3-price")
        preco_raw = el_preco.get_text(" ", strip=True) if el_preco else texto_card
        if _eh_moeda_nao_brl(preco_raw):
            continue
        preco = parse_preco_brl(preco_raw)
        if preco is None or preco <= 0:
            continue

        el_link = card.find("a", href=True)
        href = (el_link.get("href") or "").strip() if el_link else ""
        url_final = urljoin(url_busca, href) if href else url_busca

        cand = OfertaLoja(
            loja="Quadrado ao Cubo",
            preco=preco,
            condicao="novo",
            titulo=titulo,
            url=url_final,
        )
        if melhor is None or cand.preco < melhor.preco:
            melhor = cand

    return melhor


def consultar_quadradoaocubo(
    session: requests.Session, nome_jogo: str
) -> Optional[OfertaLoja]:
    try:
        termo = nome_canonico_jogo(nome_jogo)
        resp = session.get(
            URL_QUADRADOAOCUBO_BUSCA,
            params={"palavra_busca": termo},
            headers=HEADERS,
            timeout=20,
        )
        if resp.status_code != 200:
            return None
        return parse_quadradoaocubo_html(resp.text, nome_jogo, resp.url)
    except requests.RequestException:
        return None


def carregar_sitemap_mesadorudi(
    session: Optional[requests.Session] = None,
    cache_path: Path = CAMINHO_SITEMAP_MESADORUDI_CACHE,
    horas_cache: float = 24.0,
) -> dict[str, str]:
    """Carrega mapa {slug: url_completa} de jogos base do Mesa do Rudi com cache em disco."""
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
        except (ValueError, OSError, json.JSONDecodeError):
            pass

    sess = session or requests.Session()
    try:
        resp = sess.get(URL_MESADORUDI_SITEMAP, headers=HEADERS, timeout=25)
        resp.raise_for_status()
    except requests.RequestException:
        return {}

    slugs: dict[str, str] = {}
    for url in re.findall(r"<loc>(https://mesadorudi\.com\.br/[^<]+)</loc>", resp.text):
        path = url.replace("https://mesadorudi.com.br/", "").strip("/")
        if not path or "/" in path:
            continue
        slugs[path.lower()] = url

    if slugs:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps(
                {
                    "atualizado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "slugs": slugs,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return slugs


def resolver_slug_mesadorudi(nome_jogo: str, slug_map: dict[str, str]) -> Optional[str]:
    if not slug_map:
        return None
    candidatos_nome = [nome_jogo, nome_canonico_jogo(nome_jogo)]
    for cand in candidatos_nome:
        slug = re.sub(r"[^a-z0-9]+", "-", normalizar_chave(cand)).strip("-")
        if slug in slug_map:
            return slug_map[slug]
        sem_edicao = re.sub(
            r"-(?:2a|segunda|1a|primeira|edicao|revisada|deluxe|edition).*$",
            "",
            slug,
        ).strip("-")
        if sem_edicao and sem_edicao in slug_map:
            return slug_map[sem_edicao]
    return None


def parse_mesadorudi_html(
    html: str, url_jogo: str
) -> tuple[Optional[OfertaLoja], Optional[OfertaLoja], Optional[OfertaLoja], Optional[float]]:
    """
    Extrai do Mesa do Rudi:
      - oferta Amazon (bloco .caixa-amazon e tabela)
      - oferta Mercado Livre (tabela de lojas)
      - menor oferta em outras lojas especializadas
      - média histórica em R$ (se presente)
    """
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    titulo_jogo = normalizar_texto(h1.get_text(" ", strip=True)) if h1 else url_jogo

    oferta_amz: Optional[OfertaLoja] = None
    oferta_ml: Optional[OfertaLoja] = None
    outra_loja: Optional[OfertaLoja] = None

    # Extrai média histórica primeiro para descartar ofertas obviamente erradas (ex.: acessório a -88%)
    texto_pagina = normalizar_texto(soup.get_text(" ", strip=True))
    m_med = re.search(r"m[eé]dia\s+(R\$\s*[\d.,]+)", texto_pagina, re.IGNORECASE)
    media_hist = parse_preco_brl(m_med.group(1)) if m_med else None
    piso_valido = (media_hist * 0.30) if (media_hist and media_hist > 0) else 0.0

    # Bloco dedicado da Amazon
    caixa_amz = soup.select_one(".caixa-amazon")
    if caixa_amz:
        el_preco = caixa_amz.select_one(".caixa-amazon-preco b, .caixa-amazon-preco")
        preco = parse_preco_brl(el_preco.get_text(" ", strip=True)) if el_preco else None
        if preco and preco > 0 and preco >= piso_valido:
            a_amz = caixa_amz.find("a", href=True)
            url_amz = urljoin(url_jogo, a_amz["href"]) if a_amz else url_jogo
            oferta_amz = OfertaLoja(
                loja="Amazon",
                preco=preco,
                condicao="novo",
                titulo=titulo_jogo,
                url=url_amz,
            )

    # Tabela de lojas disponíveis (ignora tabelas dentro de <details> como "Esgotados, usados e caixa amassada")
    for tbl in soup.select("table"):
        if tbl.find_parent("details") is not None:
            continue
        prev = tbl.find_previous(["h2", "h3", "summary"])
        prev_txt = normalizar_chave(prev.get_text(" ", strip=True)) if prev else ""
        if any(k in prev_txt for k in ("esgotad", "indisponiv", "amassad")):
            continue

        for tr in tbl.select("tr"):
            chip = tr.select_one(".loja-chip")
            if not chip:
                continue
            nome_loja = normalizar_texto(chip.get_text(" ", strip=True))
            if not nome_loja:
                continue

            td_preco = tr.select_one("td.c-preco")
            if not td_preco:
                continue
            # Pega o primeiro preço (PIX / preço principal) antes do <small> de cartão
            m_preco = re.search(r"R\$\s*[\d.,]+", td_preco.get_text(" ", strip=True))
            preco = parse_preco_brl(m_preco.group(0)) if m_preco else None
            if preco is None or preco <= 0 or preco < piso_valido:
                continue

            link_ir = tr.select_one("td.c-ir a[href]") or tr.find("a", href=True)
            url_oferta = urljoin(url_jogo, link_ir["href"]) if link_ir else url_jogo
            cand = OfertaLoja(
                loja=nome_loja,
                preco=preco,
                condicao="novo",
                titulo=titulo_jogo,
                url=url_oferta,
            )

            loja_norm = normalizar_chave(nome_loja)
            if "mercado livre" in loja_norm or "mercadolivre" in loja_norm:
                if oferta_ml is None or cand.preco < oferta_ml.preco:
                    oferta_ml = cand
            elif "amazon" in loja_norm:
                if oferta_amz is None or cand.preco < oferta_amz.preco:
                    oferta_amz = cand
            else:
                if outra_loja is None or cand.preco < outra_loja.preco:
                    outra_loja = cand

    return oferta_amz, oferta_ml, outra_loja, media_hist


def consultar_mesadorudi(
    session: requests.Session,
    nome_jogo: str,
    slug_map: dict[str, str],
) -> tuple[Optional[OfertaLoja], Optional[OfertaLoja], Optional[OfertaLoja], Optional[float]]:
    url_jogo = resolver_slug_mesadorudi(nome_jogo, slug_map)
    if not url_jogo:
        return None, None, None, None
    try:
        resp = session.get(url_jogo, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            return None, None, None, None
        return parse_mesadorudi_html(resp.text, url_jogo)
    except requests.RequestException:
        return None, None, None, None


def parse_ofertas_mercadolivre_api(
    payload: dict, nome_jogo: str
) -> Optional[OfertaLoja]:
    """Extrai a menor oferta válida de jogo base do JSON de /sites/MLB/search."""
    melhor: Optional[OfertaLoja] = None
    nome_busca = nome_canonico_jogo(nome_jogo)

    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        currency_id = str(item.get("currency_id") or "").strip()
        if _eh_moeda_nao_brl(currency_str=currency_id):
            continue
        titulo = normalizar_texto(str(item.get("title") or ""))
        if not titulo:
            continue
        if _eh_envio_exterior(titulo):
            continue
        shipping = item.get("shipping") if isinstance(item.get("shipping"), dict) else {}
        tags_ship = " ".join(str(t) for t in (shipping.get("tags") or []))
        tags_item = " ".join(str(t) for t in (item.get("tags") or []))
        meta_ship = f"{tags_ship} {tags_item} {shipping.get('logistic_type') or ''}".lower()
        if any(k in meta_ship for k in ("international", "cbt", "cross_border")):
            continue
        if (
            motivo_rejeicao_jogo_base(nome_jogo, titulo, "") is not None
            and motivo_rejeicao_jogo_base(nome_busca, titulo, "") is not None
        ):
            continue
        try:
            preco = float(item.get("price") or 0)
        except (TypeError, ValueError):
            continue
        if preco <= 0:
            continue

        cond_raw = str(item.get("condition") or "").lower()
        condicao = "novo" if cond_raw == "new" else ("usado" if cond_raw == "used" else "nao_informado")
        url_item = str(item.get("permalink") or "").strip()
        cand = OfertaLoja(
            loja="Mercado Livre",
            preco=preco,
            condicao=condicao,
            titulo=titulo,
            url=url_item,
        )
        if melhor is None or cand.preco < melhor.preco:
            melhor = cand

    return melhor


def consultar_mercadolivre_api(
    session: requests.Session,
    nome_jogo: str,
    access_token: Optional[str] = None,
) -> Optional[OfertaLoja]:
    """
    Consulta a API oficial do Mercado Livre, renovando o token APP_USR-...
    automaticamente via MELI_CLIENT_ID/MELI_CLIENT_SECRET/MELI_REFRESH_TOKEN.
    """
    token = (access_token or obter_token_meli(session) or "").strip()
    if not token:
        return None
    termo = nome_canonico_jogo(nome_jogo)
    params = {
        "q": termo,
        "category": MELI_CATEGORY_BOARDGAMES,
        "sort": "price_asc",
        "limit": 20,
    }
    try:
        resp = session.get(
            URL_MELI_API_SEARCH,
            params=params,
            headers={**HEADERS, "Authorization": f"Bearer {token}"},
            timeout=20,
        )
        if resp.status_code == 401 and not access_token:
            novo_token = obter_token_meli(session, forcar_renovacao=True)
            if novo_token:
                resp = session.get(
                    URL_MELI_API_SEARCH,
                    params=params,
                    headers={**HEADERS, "Authorization": f"Bearer {novo_token}"},
                    timeout=20,
                )
        if resp.status_code != 200:
            return None
        return parse_ofertas_mercadolivre_api(resp.json(), nome_jogo)
    except (requests.RequestException, ValueError):
        return None


def parse_facilshopping_html(
    html: str, nome_jogo: str, url_busca: str = URL_FACILSHOPPING_BUSCA
) -> Optional[OfertaLoja]:
    """Extrai a menor oferta válida de jogo base disponível na loja Fácil Shopping (Nuvemshop)."""
    soup = BeautifulSoup(html, "html.parser")
    melhor: Optional[OfertaLoja] = None
    nome_busca = nome_canonico_jogo(nome_jogo)

    for card in soup.select(".js-item-product"):
        texto_card = normalizar_texto(card.get_text(" ", strip=True))
        texto_norm = normalizar_chave(texto_card)
        if not texto_norm:
            continue
        if any(k in texto_norm for k in ("sem estoque", "esgotado", "indisponivel")):
            continue

        el_tit = card.select_one(".js-item-name, [itemprop='name'], h2, h3")
        titulo = normalizar_texto(el_tit.get_text(" ", strip=True)) if el_tit else ""
        if not titulo:
            continue

        if (
            motivo_rejeicao_jogo_base(nome_jogo, titulo, "") is not None
            and motivo_rejeicao_jogo_base(nome_busca, titulo, "") is not None
        ):
            continue

        el_preco = card.select_one(".js-price-display, [itemprop='price'], .item-price")
        preco_raw = el_preco.get_text(" ", strip=True) if el_preco else texto_card
        if _eh_moeda_nao_brl(preco_raw):
            continue
        preco = parse_preco_brl(preco_raw)
        if preco is None or preco <= 0:
            continue

        el_link = card.find("a", href=True)
        href = (el_link.get("href") or "").strip() if el_link else ""
        url_final = urljoin(url_busca, href) if href else url_busca

        cand = OfertaLoja(
            loja="Fácil Shopping",
            preco=preco,
            condicao="novo",
            titulo=titulo,
            url=url_final,
        )
        if melhor is None or cand.preco < melhor.preco:
            melhor = cand

    return melhor


def consultar_facilshopping(
    session: requests.Session, nome_jogo: str
) -> Optional[OfertaLoja]:
    try:
        termo = nome_canonico_jogo(nome_jogo)
        resp = session.get(
            URL_FACILSHOPPING_BUSCA,
            params={"q": termo},
            headers=HEADERS,
            timeout=20,
        )
        if resp.status_code != 200:
            return None
        return parse_facilshopping_html(resp.text, nome_jogo, resp.url)
    except requests.RequestException:
        return None


def parse_serpapi_shopping_json(
    payload: dict, nome_jogo: str
) -> tuple[Optional[OfertaLoja], Optional[OfertaLoja], Optional[OfertaLoja]]:
    """
    Extrai ofertas brasileiras do JSON de Google Shopping da SerpApi, separando:
      (oferta_amazon, oferta_mercadolivre, menor_outra_loja).
    """
    oferta_amz: Optional[OfertaLoja] = None
    oferta_ml: Optional[OfertaLoja] = None
    outra_loja: Optional[OfertaLoja] = None
    nome_busca = nome_canonico_jogo(nome_jogo)
    nome_norm = normalizar_chave(nome_jogo)
    tokens_nome = set(re.findall(r"[a-z0-9-]+", nome_norm))

    for item in payload.get("shopping_results") or []:
        if not isinstance(item, dict):
            continue
        titulo = normalizar_texto(str(item.get("title") or ""))
        if not titulo:
            continue

        fonte_raw = normalizar_texto(str(item.get("source") or "Google Shopping"))
        fonte_norm = normalizar_chave(fonte_raw)
        url_final = str(item.get("product_link") or item.get("link") or "").strip()
        if any(ext in fonte_norm for ext in FONTES_EXTERNAS_IGNORADAS_SERPAPI):
            continue
        if _eh_dominio_estrangeiro(fonte_raw, url_final):
            continue

        # Bloqueia moeda estrangeira e envio internacional
        price_raw_str = str(item.get("price") or "")
        currency_raw_str = str(item.get("currency") or "")
        if _eh_moeda_nao_brl(price_raw_str, currency_raw_str):
            continue
        extensions_str = " ".join(str(e) for e in (item.get("extensions") or []))
        meta_envio = " ".join(
            [
                titulo,
                str(item.get("delivery") or ""),
                str(item.get("tag") or ""),
                str(item.get("snippet") or ""),
                extensions_str,
            ]
        )
        if _eh_envio_exterior(meta_envio):
            continue

        titulo_norm = normalizar_chave(titulo)
        tokens_titulo = set(re.findall(r"[a-z0-9-]+", titulo_norm))
        if any(
            (t in tokens_titulo or (len(t.split()) > 1 and t in titulo_norm))
            and t not in tokens_nome
            and t not in nome_norm
            for t in TERMOS_MIDIA_IGNORADOS_BUSCAPE
        ):
            continue

        # Para resultados vindos do Google Shopping, exige que cada palavra do nome
        # do jogo apareça como palavra inteira no título (evita ex.: "ra" casar com "para").
        titulo_limpo = re.sub(
            r"\b(?:edicao|edizione|inglese|english|pt-br|portugues|espanhol|essential edition)\b",
            " ",
            titulo_norm,
        )
        tokens_titulo_limpo = set(re.findall(r"[a-z0-9]+", titulo_limpo))
        palavras_chave = [p for p in re.findall(r"[a-z0-9]+", nome_norm) if len(p) >= 2]
        if palavras_chave and not all(p in tokens_titulo_limpo for p in palavras_chave):
            continue
        if any(k in titulo_norm for k in TERMOS_NAO_FISICOS_SERPAPI):
            continue

        preco_val = item.get("extracted_price")
        try:
            preco = float(preco_val) if preco_val is not None else None
        except (TypeError, ValueError):
            preco = parse_preco_brl(str(item.get("price") or ""))
        if preco is None or preco <= 0:
            continue

        if "amazon" in fonte_norm:
            loja = "Amazon"
        elif "mercado livre" in fonte_norm or "mercadolivre" in fonte_norm:
            loja = "Mercado Livre"
        else:
            loja = fonte_raw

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


def consultar_serpapi(
    session: requests.Session,
    nome_jogo: str,
    api_key: Optional[str] = None,
) -> tuple[Optional[OfertaLoja], Optional[OfertaLoja], Optional[OfertaLoja]]:
    """
    Consulta Google Shopping BR via SerpApi (requer SERPAPI_KEY).
    Usa circuit breaker para interromper chamadas em caso de HTTP 401/402/429 (cota esgotada).
    """
    global _serpapi_bloqueado
    key = (api_key or SERPAPI_KEY or "").strip()
    if not key:
        return None, None, None
    with _serpapi_lock:
        if _serpapi_bloqueado:
            return None, None, None

    try:
        termo = f"{nome_canonico_jogo(nome_jogo)} jogo de tabuleiro"
        resp = session.get(
            URL_SERPAPI_SEARCH,
            params={
                "engine": "google_shopping",
                "q": termo,
                "google_domain": "google.com.br",
                "gl": "br",
                "hl": "pt-br",
                "api_key": key,
            },
            timeout=25,
        )
        if resp.status_code in (401, 402, 429):
            with _serpapi_lock:
                if not _serpapi_bloqueado:
                    _serpapi_bloqueado = True
                    print(
                        f"[SERPAPI] HTTP {resp.status_code} (chave inválida ou cota esgotada); "
                        "desativando SerpApi pelo restante da execução."
                    )
            return None, None, None
        if resp.status_code != 200:
            return None, None, None
        return parse_serpapi_shopping_json(resp.json(), nome_jogo)
    except (requests.RequestException, ValueError):
        return None, None, None


def parse_ludopedia_leilao_finalizado_html(
    html: str, nome_jogo: str, url: str
) -> Optional[OfertaLoja]:
    """
    Extrai o Lance Vencedor (em R$) de uma página /produto/<id>/<slug> de leilão
    finalizado na Ludopedia, validando que se trata do jogo base.
    """
    soup = BeautifulSoup(html, "html.parser")
    texto = normalizar_texto(soup.get_text(" ", strip=True))
    texto_norm = normalizar_chave(texto)
    if "lance vencedor" not in texto_norm and "leilao finalizado" not in texto_norm:
        return None

    h1 = soup.find("h1")
    titulo_raw = normalizar_texto(h1.get_text(" ", strip=True)) if h1 else ""
    if not titulo_raw and soup.title:
        titulo_raw = normalizar_texto(soup.title.get_text(" ", strip=True))
    titulo = re.sub(r"\s*\(R\$\s*[\d.,]+\)\s*$", "", titulo_raw).strip()
    if not titulo:
        return None

    nome_busca = nome_canonico_jogo(nome_jogo)
    if (
        motivo_rejeicao_jogo_base(nome_jogo, titulo, "") is not None
        and motivo_rejeicao_jogo_base(nome_busca, titulo, "") is not None
    ):
        return None
    if eh_anuncio_nao_base_pela_pagina(html) is not None:
        return None

    m = re.search(
        r"lance\s+vencedor\s*:?\s*(R\$\s*[\d.,]+)",
        texto,
        re.IGNORECASE,
    )
    if not m:
        return None
    preco = parse_preco_brl(m.group(1))
    if preco is None or preco <= 0:
        return None

    return OfertaLoja(
        loja="Ludopedia (Leilão Finalizado)",
        preco=preco,
        condicao="usado",
        titulo=titulo,
        url=url,
    )


def consultar_ludopedia_leilao_finalizado(
    session: requests.Session,
    nome_jogo: str,
    api_key: Optional[str] = None,
) -> Optional[OfertaLoja]:
    """
    Fallback para jogos sem nenhum anúncio ativo: busca páginas de leilões
    finalizados na Ludopedia (/produto/<id>/...) via SerpApi (Google Search)
    e extrai o Lance Vencedor do leilão mais recente do jogo base.
    """
    global _serpapi_bloqueado
    key = (api_key or SERPAPI_KEY or "").strip()
    if not key:
        return None
    with _serpapi_lock:
        if _serpapi_bloqueado:
            return None

    try:
        termo = nome_canonico_jogo(nome_jogo)
        resp = session.get(
            URL_SERPAPI_SEARCH,
            params={
                "engine": "google",
                "q": f'site:ludopedia.com.br/produto/ "{termo}" "Lance Vencedor"',
                "google_domain": "google.com.br",
                "gl": "br",
                "hl": "pt-br",
                "num": 5,
                "api_key": key,
            },
            timeout=25,
        )
        if resp.status_code in (401, 402, 429):
            with _serpapi_lock:
                if not _serpapi_bloqueado:
                    _serpapi_bloqueado = True
                    print(
                        f"[SERPAPI] HTTP {resp.status_code} (chave inválida ou cota esgotada); "
                        "desativando SerpApi pelo restante da execução."
                    )
            return None
        if resp.status_code != 200:
            return None

        urls_prod: list[tuple[int, str]] = []
        vistos: set[str] = set()
        for item in (resp.json().get("organic_results") or []):
            link = str(item.get("link") or "").strip()
            m_id = re.search(r"ludopedia\.com\.br/produto/(\d+)/", link, re.IGNORECASE)
            if not m_id or link in vistos:
                continue
            vistos.add(link)
            urls_prod.append((int(m_id.group(1)), link))

        # Prioriza o leilão finalizado mais recente (maior id_produto)
        urls_prod.sort(key=lambda par: -par[0])
        for _, link in urls_prod[:3]:
            try:
                r_pag = session.get(link, headers=HEADERS, timeout=15)
                if r_pag.status_code != 200:
                    continue
                oferta = parse_ludopedia_leilao_finalizado_html(r_pag.text, nome_jogo, link)
                if oferta is not None:
                    return oferta
            except requests.RequestException:
                continue
        return None
    except (requests.RequestException, ValueError):
        return None


def consultar_todas_lojas_jogo(
    session: requests.Session,
    nome_jogo: str,
    slug_map_rt: Optional[dict[str, str]] = None,
    slug_map_mr: Optional[dict[str, str]] = None,
    validar_pagina_ludopedia: bool = True,
    consultar_varejo: bool = True,
    permitir_fallback_leilao: bool = True,
) -> ResultadoMultiLoja:
    """
    Consulta Ludopedia (API), RadarTabuleiro (ML + lojas), Mesa do Rudi (ML + Amazon + lojas),
    API oficial do Mercado Livre (se MELI_ACCESS_TOKEN estiver configurado),
    Buscapé e Quadrado ao Cubo.
    Cada fonte é isolada para que uma falha (ex.: HTTP 429 na Ludopedia) nunca impeça
    o fallback pelas demais lojas.
    """
    res = ResultadoMultiLoja(jogo=nome_jogo)

    if LUDOPEDIA_ACCESS_TOKEN:
        if _ludopedia_em_cooldown():
            res.ludopedia_indisponivel = True
        else:
            try:
                res.ludopedia = consultar_ludopedia_api(
                    session,
                    nome_jogo,
                    validar_pagina=validar_pagina_ludopedia,
                    debug=True,
                    permitir_fallback_leilao=permitir_fallback_leilao,
                )
            except Exception as exc:
                res.ludopedia_indisponivel = True
                resp_exc = getattr(exc, "response", None)
                if resp_exc is not None and getattr(resp_exc, "status_code", None) == 429:
                    _registrar_cooldown_ludopedia(resp_exc)
                else:
                    print(f"[{nome_jogo}] Fallback sem Ludopedia: {exc}")

    if consultar_varejo:
        if slug_map_rt:
            try:
                ml_rt, outra_rt, mediana_90d, menor_hist = consultar_radartabuleiro(
                    session, nome_jogo, slug_map_rt
                )
                res.mercadolivre = ml_rt
                res.outras_lojas = outra_rt
                res.mediana_90d_brl = mediana_90d
                res.menor_historico_brl = menor_hist
            except Exception as exc:
                print(f"[{nome_jogo}] Aviso RadarTabuleiro: {exc}")

        if slug_map_mr:
            try:
                amz_mr, ml_mr, outra_mr, media_mr = consultar_mesadorudi(
                    session, nome_jogo, slug_map_mr
                )
                if amz_mr is not None and (
                    res.amazon is None or amz_mr.preco < res.amazon.preco
                ):
                    res.amazon = amz_mr
                if ml_mr is not None and (
                    res.mercadolivre is None or ml_mr.preco < res.mercadolivre.preco
                ):
                    res.mercadolivre = ml_mr
                if outra_mr is not None and (
                    res.outras_lojas is None or outra_mr.preco < res.outras_lojas.preco
                ):
                    res.outras_lojas = outra_mr
                if res.mediana_90d_brl is None and media_mr is not None:
                    res.mediana_90d_brl = media_mr
            except Exception as exc:
                print(f"[{nome_jogo}] Aviso Mesa do Rudi: {exc}")

        if MELI_ACCESS_TOKEN or (MELI_CLIENT_ID and MELI_CLIENT_SECRET):
            try:
                ml_api = consultar_mercadolivre_api(session, nome_jogo)
                if ml_api is not None and (
                    res.mercadolivre is None or ml_api.preco < res.mercadolivre.preco
                ):
                    res.mercadolivre = ml_api
            except Exception as exc:
                print(f"[{nome_jogo}] Aviso API Mercado Livre: {exc}")

        try:
            outra_fs = consultar_facilshopping(session, nome_jogo)
            if outra_fs is not None and (
                res.outras_lojas is None or outra_fs.preco < res.outras_lojas.preco
            ):
                res.outras_lojas = outra_fs
        except Exception as exc:
            print(f"[{nome_jogo}] Aviso Fácil Shopping: {exc}")

        # Buscapé e Quadrado ao Cubo rodam apenas como fallback quando ainda não há oferta
        if res.menor_oferta() is None:
            try:
                amz_bp, ml_bp, outra_bp = consultar_buscape(session, nome_jogo)
                if amz_bp is not None and (
                    res.amazon is None or amz_bp.preco < res.amazon.preco
                ):
                    res.amazon = amz_bp
                if ml_bp is not None and (
                    res.mercadolivre is None or ml_bp.preco < res.mercadolivre.preco
                ):
                    res.mercadolivre = ml_bp
                if outra_bp is not None and (
                    res.outras_lojas is None or outra_bp.preco < res.outras_lojas.preco
                ):
                    res.outras_lojas = outra_bp
            except Exception as exc:
                print(f"[{nome_jogo}] Aviso Buscapé: {exc}")

            try:
                outra_q3 = consultar_quadradoaocubo(session, nome_jogo)
                if outra_q3 is not None and (
                    res.outras_lojas is None or outra_q3.preco < res.outras_lojas.preco
                ):
                    res.outras_lojas = outra_q3
            except Exception as exc:
                print(f"[{nome_jogo}] Aviso Quadrado ao Cubo: {exc}")

        # SerpApi é acionada apenas como fallback (economiza cota mensal gratuita)
        if SERPAPI_KEY and res.menor_oferta() is None:
            try:
                amz_sp, ml_sp, outra_sp = consultar_serpapi(session, nome_jogo)
                if amz_sp is not None and (
                    res.amazon is None or amz_sp.preco < res.amazon.preco
                ):
                    res.amazon = amz_sp
                if ml_sp is not None and (
                    res.mercadolivre is None or ml_sp.preco < res.mercadolivre.preco
                ):
                    res.mercadolivre = ml_sp
                if outra_sp is not None and (
                    res.outras_lojas is None or outra_sp.preco < res.outras_lojas.preco
                ):
                    res.outras_lojas = outra_sp
            except Exception as exc:
                print(f"[{nome_jogo}] Aviso SerpApi: {exc}")

        # Fallback: leilão finalizado na Ludopedia (Lance Vencedor) quando ainda sem preço
        if SERPAPI_KEY and res.menor_oferta() is None:
            try:
                leilao_fin = consultar_ludopedia_leilao_finalizado(session, nome_jogo)
                if leilao_fin is not None:
                    res.outras_lojas = leilao_fin
            except Exception as exc:
                print(f"[{nome_jogo}] Aviso Leilão Finalizado Ludopedia: {exc}")

        # Último recurso: preço manual cadastrado em monitor_lojas/precos_manuais.py
        if res.menor_oferta() is None:
            manual = obter_preco_manual(nome_jogo)
            if manual is not None:
                res.outras_lojas = OfertaLoja(
                    loja=manual["loja"],
                    preco=manual["preco"],
                    condicao=manual["condicao"],
                    titulo=manual["jogo"],
                    url=manual["url"],
                )

    return res
