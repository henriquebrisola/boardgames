import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Optional

from bs4 import BeautifulSoup

try:
    from .config import (
        AUCTION_KEYWORDS,
        NEW_KEYWORDS,
        NON_BASE_KEYWORDS,
        SAFE_TITLE_SUFFIX_TOKENS,
        SUBTITLE_NON_BASE_KEYWORDS,
        USED_KEYWORDS,
    )
except ImportError:
    from config import (
        AUCTION_KEYWORDS,
        NEW_KEYWORDS,
        NON_BASE_KEYWORDS,
        SAFE_TITLE_SUFFIX_TOKENS,
        SUBTITLE_NON_BASE_KEYWORDS,
        USED_KEYWORDS,
    )


@dataclass
class Oferta:
    jogo: str
    preco: float
    condicao: str  # "novo", "usado" ou "nao_informado"
    titulo_anuncio: str
    subtitulo: str
    url: str


def normalizar_texto(texto: str) -> str:
    """Remove &nbsp; e normaliza espaços em branco."""
    sem_nbsp = (texto or "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", sem_nbsp).strip()


def normalizar_chave(texto: str) -> str:
    """Versão sem acentos e em minúsculas para comparações de nome/palavras."""
    base = normalizar_texto(texto).lower()
    nfkd = unicodedata.normalize("NFKD", base)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


# Aliases conhecidos entre nomes da Nerdolada e nomes oficiais da Ludopedia
ALIASES_JOGOS: dict[str, str] = {
    "linez sucessos dos videogames": "Linez: Sucessos do Video Game",
    "linez sucessos do videogame": "Linez: Sucessos do Video Game",
    "ticket to ride ny": "Ticket to Ride: New York",
    "palacios de carrara": "Os Palácios de Carrara: Segunda Edição",
    "os palacios de carrara": "Os Palácios de Carrara: Segunda Edição",
    "palacios de carrara segunda edicao": "Os Palácios de Carrara: Segunda Edição",
    "mlem": "MLEM: Space Agency",
    "homem morcego": "Homem-Morcego: O Jogo de Cartas",
}


def _limpar_para_alias(texto: str) -> str:
    base = normalizar_chave(texto)
    return re.sub(r"[^a-z0-9]+", " ", base).strip()


def nome_canonico_jogo(nome_jogo: str) -> str:
    """Retorna o nome canônico da Ludopedia quando há alias conhecido."""
    limpo = normalizar_texto(nome_jogo)
    return ALIASES_JOGOS.get(_limpar_para_alias(limpo), limpo)


def chave_canonica_jogo(nome_jogo: str) -> str:
    """Chave estável que unifica aliases e artigos iniciais ('o', 'a', 'os', 'as')."""
    canonico = nome_canonico_jogo(nome_jogo)
    chave = _limpar_para_alias(canonico)
    chave = re.sub(r"^(?:os|as|o|a)\s+", "", chave).strip()
    return chave


def chave_ordenacao_alfabetica(nome_jogo: str) -> tuple[str, str]:
    """Chave de ordenação case-insensitive e sem acentos, preservando desempate."""
    base = normalizar_texto(nome_jogo).lower()
    sem_acentos = normalizar_chave(base)
    return (sem_acentos, base)


def contem_template_nao_renderizado(texto: str) -> bool:
    """Detecta placeholders de template como {{anuncio.nm_produto}} ou 'PlaceHolder'."""
    t = normalizar_texto(texto)
    return "{{" in t or "}}" in t or t.lower() == "placeholder"


def contem_termo(alvo_norm: str, termo: str) -> bool:
    """Verifica ocorrência de termo, usando fronteira de palavra para termos curtos."""
    termo_norm = normalizar_chave(termo)
    if not termo_norm:
        return False
    if len(termo_norm) <= 4:
        return re.search(rf"(?<!\w){re.escape(termo_norm)}(?!\w)", alvo_norm) is not None
    return termo_norm in alvo_norm


def _eh_sufixo_seguro(sufixo_norm: str) -> bool:
    """Retorna True se as palavras extras no título forem apenas marcadores de edição/idioma/condição."""
    limpo = re.sub(r"[\(\)\[\]\{\}.,!+/\-–—:|]+", " ", sufixo_norm).strip()
    if not limpo:
        return True
    tokens = limpo.split()
    return all(tok in SAFE_TITLE_SUFFIX_TOKENS for tok in tokens)


def parse_preco_brl(texto: str) -> Optional[float]:
    """Converte strings como 'R$ 69,99' ou '1.250,00' para float."""
    if not texto or contem_template_nao_renderizado(texto):
        return None
    limpo = normalizar_texto(texto)
    match = re.search(r"(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})", limpo)
    if not match:
        return None
    valor_str = match.group(1).replace(".", "").replace(",", ".")
    try:
        return float(valor_str)
    except ValueError:
        return None


def eh_leilao(texto_item: str) -> bool:
    """Retorna True se o card contiver indicativo de leilão."""
    alvo = normalizar_chave(texto_item)
    return any(contem_termo(alvo, p) for p in AUCTION_KEYWORDS)


def _normalizar_pontuacao_titulo(texto_norm: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[:\-–—]+", " ", texto_norm)).strip()


def motivo_rejeicao_jogo_base(
    nome_jogo: str, titulo_anuncio: str, subtitulo: str
) -> Optional[str]:
    """Retorna o motivo se o anúncio não parecer ser o jogo base, ou None se for válido."""
    if contem_template_nao_renderizado(titulo_anuncio):
        return "template_nao_renderizado"

    titulo_norm = normalizar_chave(titulo_anuncio)
    jogo_norm = normalizar_chave(nome_jogo)
    sub_norm = normalizar_chave(subtitulo)

    if not titulo_norm:
        return "titulo_vazio"

    for termo in NON_BASE_KEYWORDS:
        if contem_termo(titulo_norm, termo):
            return f"acessorio_ou_nao_base:{termo}"

    match_exato = None
    titulo_para_sufixo = titulo_norm
    if jogo_norm in titulo_norm:
        padrao_exato = rf"(?<!\w){re.escape(jogo_norm)}(?!\w)"
        match_exato = re.search(padrao_exato, titulo_norm)
        if not match_exato:
            return "casamento_parcial_nome_jogo"
    else:
        titulo_sem_pont = _normalizar_pontuacao_titulo(titulo_norm)
        jogo_sem_pont = _normalizar_pontuacao_titulo(jogo_norm)
        if not jogo_sem_pont or jogo_sem_pont not in titulo_sem_pont:
            return "nome_jogo_ausente_no_titulo"
        padrao_sem_pont = rf"(?<!\w){re.escape(jogo_sem_pont)}(?!\w)"
        match_exato = re.search(padrao_sem_pont, titulo_sem_pont)
        if not match_exato:
            return "casamento_parcial_nome_jogo"
        titulo_para_sufixo = titulo_sem_pont

    # Se houver complemento após/fora do nome do jogo (ex.: "Wingspan: Europa"),
    # rejeita quando não se tratar apenas de marcador seguro (ex.: "(PT-BR)", "sleevados")
    resto_bruto = (
        titulo_para_sufixo[: match_exato.start()]
        + " "
        + titulo_para_sufixo[match_exato.end() :]
    ).strip()
    sufixo = resto_bruto.strip(" -–—:/|")
    if sufixo and not _eh_sufixo_seguro(sufixo):
        if re.search(r"[-–—:/|]", resto_bruto):
            return f"complemento_no_titulo:{sufixo}"
        return f"palavras_extras_no_titulo:{sufixo}"

    for termo in SUBTITLE_NON_BASE_KEYWORDS:
        if contem_termo(sub_norm, termo):
            return f"subtitulo_nao_base:{termo}"

    return None


def eh_jogo_base(nome_jogo: str, titulo_anuncio: str, subtitulo: str) -> bool:
    """Retorna True apenas se o anúncio parecer ser o jogo base."""
    return motivo_rejeicao_jogo_base(nome_jogo, titulo_anuncio, subtitulo) is None


def eh_anuncio_nao_base_pela_pagina(html_anuncio: str) -> Optional[str]:
    """
    Inspeciona o HTML da página do anúncio (/produto/...) para detectar indícios
    de expansão, promo pack ou acessório, ignorando menus, rodapé e carrosséis
    de outros anúncios do vendedor.
    """
    if not html_anuncio:
        return None

    soup = BeautifulSoup(html_anuncio, "html.parser")
    for tag in soup.select(
        "header, nav, footer, .navbar, .breadcrumb, "
        ".owl-carousel, .owl-stage, .outros-anuncios, .bloco-itens-leilao, "
        "script, style"
    ):
        tag.decompose()

    container = (
        soup.select_one(
            "#produto-view, .produto-main, .produto-compra, "
            "#produto, .produto-detalhe, .produto-info, main, #main"
        )
        or soup.body
        or soup
    )
    texto = normalizar_chave(container.get_text(" ", strip=True))

    # Apenas frases inequívocas no corpo da página (palavras isoladas como "acessório"
    # ou "expansão" aparecem na descrição oficial de vários jogos base, ex.: Batalha dos Deuses).
    indicadores_pagina = (
        "promo pack",
        "e necessario para jogar",
        "é necessário para jogar",
        "requer o jogo base",
        "necessita do jogo base",
        "precisa do jogo base",
        "nao acompanha o jogo",
        "não acompanha o jogo",
        "nao inclui o jogo",
        "não inclui o jogo",
        "nao e o jogo base",
        "não é o jogo base",
        "apenas a expansao",
        "apenas a expansão",
        "somente a expansao",
        "somente a expansão",
        "trata-se de uma expansao",
        "trata-se de uma expansão",
    )
    for termo in indicadores_pagina:
        if contem_termo(texto, termo):
            return f"pagina_anuncio:{termo}"

    return None


def classificar_condicao(condicao_badge: str, subtitulo: str, titulo: str) -> str:
    """Classifica o anúncio como 'novo', 'usado' ou 'nao_informado'."""
    badge_norm = normalizar_chave(condicao_badge)
    if badge_norm in ("n", "novo"):
        return "novo"
    if badge_norm in ("u", "usado"):
        return "usado"

    if any(contem_termo(badge_norm, p) for p in USED_KEYWORDS):
        return "usado"
    if any(contem_termo(badge_norm, p) for p in NEW_KEYWORDS):
        return "novo"

    contexto = normalizar_chave(f"{subtitulo} {titulo}")
    if any(contem_termo(contexto, p) for p in USED_KEYWORDS):
        return "usado"
    if any(contem_termo(contexto, p) for p in NEW_KEYWORDS):
        return "novo"

    return "nao_informado"


def parse_ofertas_api(
    payload: dict[str, Any],
    nome_jogo: str,
    url_fallback: str,
    debug: bool = True,
    incluir_leiloes: bool = False,
) -> list[Oferta]:
    """
    Extrai ofertas estruturadas do JSON retornado por /api/v1/anuncios.
    Por padrão ignora leilões; quando incluir_leiloes=True (fallback), usa
    vl_proximo_lance (ou vl_venda) de leilões ativos do jogo base.
    """
    anuncios = payload.get("anuncios") or []
    ofertas: list[Oferta] = []
    if debug:
        print(f"[DEBUG] {nome_jogo}: {len(anuncios)} anúncio(s) no JSON da API.")

    for item in anuncios:
        if not isinstance(item, dict):
            continue
        eh_leilao_item = item.get("fl_leilao") == 1 or item.get("fl_venda") == 0
        if eh_leilao_item and not incluir_leiloes:
            if debug:
                print(f"[SKIP leilão] {nome_jogo}: {item.get('nm_produto', '')}")
            continue

        titulo = normalizar_texto(str(item.get("nm_produto") or ""))
        subtitulo = normalizar_texto(str(item.get("sub_titulo") or ""))
        motivo = motivo_rejeicao_jogo_base(nome_jogo, titulo, subtitulo)
        if motivo is not None:
            if debug:
                print(f"[SKIP jogo_base ({motivo})] {nome_jogo}: titulo='{titulo}'")
            continue

        if eh_leilao_item:
            preco_raw = item.get("vl_proximo_lance")
            if preco_raw is None:
                preco_raw = item.get("vl_venda")
        else:
            preco_raw = item.get("vl_venda")

        try:
            preco = float(preco_raw) if preco_raw is not None else None
        except (TypeError, ValueError):
            preco = parse_preco_brl(str(preco_raw or ""))

        if preco is None or preco <= 0:
            if debug:
                print(f"[SKIP preco_invalido] {nome_jogo}: titulo='{titulo}' preco_raw='{preco_raw}'")
            continue

        cond_raw = str(item.get("condicao") or "").strip()
        condicao = classificar_condicao(cond_raw, subtitulo, titulo)
        if eh_leilao_item:
            subtitulo = f"[leilão] {subtitulo}".strip()

        href = str(item.get("url") or "").strip()
        if href.startswith("/"):
            href = f"https://ludopedia.com.br{href}"

        ofertas.append(
            Oferta(
                jogo=nome_jogo,
                preco=preco,
                condicao=condicao,
                titulo_anuncio=titulo or nome_jogo,
                subtitulo=subtitulo,
                url=href or url_fallback,
            )
        )

    ofertas.sort(key=lambda o: o.preco)
    return ofertas


def parse_ofertas_html(
    html: str, nome_jogo: str, url_fallback: str, debug: bool = True
) -> list[Oferta]:
    """Extrai, filtra (sem leilão e apenas jogo base) e ordena do menor para o maior preço."""
    soup = BeautifulSoup(html, "html.parser")
    ofertas: list[Oferta] = []

    cards = soup.select(".grid-loja .produto") or soup.select("div.produto")
    if debug:
        print(f"[DEBUG] {nome_jogo}: {len(cards)} card(s) '.produto' encontrado(s) no HTML.")

    for card in cards:
        texto_card = normalizar_texto(card.get_text(" ", strip=True))
        if eh_leilao(texto_card):
            if debug:
                print(f"[SKIP leilão] {nome_jogo}: {texto_card[:90]}")
            continue

        el_link = card.select_one("h4.produto-title a") or card.select_one(".produto-img a")
        el_sub = card.select_one(".produto-subtitle")
        el_preco = card.select_one(".produto-valor")
        el_cond = card.select_one(".condicao")

        titulo = normalizar_texto(el_link.get_text(" ", strip=True)) if el_link else ""
        subtitulo = normalizar_texto(el_sub.get_text(" ", strip=True)) if el_sub else ""

        motivo = motivo_rejeicao_jogo_base(nome_jogo, titulo, subtitulo)
        if motivo is not None:
            if debug:
                print(f"[SKIP jogo_base ({motivo})] {nome_jogo}: titulo='{titulo}'")
            continue

        preco_raw = el_preco.get_text(" ", strip=True) if el_preco else ""
        preco = parse_preco_brl(preco_raw)
        if preco is None or preco <= 0:
            if debug:
                print(
                    f"[SKIP preco_invalido] {nome_jogo}: titulo='{titulo}' preco_raw='{preco_raw}'"
                )
            continue

        cond_badge = normalizar_texto(el_cond.get_text(" ", strip=True)) if el_cond else ""
        condicao = classificar_condicao(cond_badge, subtitulo, titulo)

        href = el_link.get("href", "").strip() if el_link else ""
        if href.startswith("/"):
            href = f"https://ludopedia.com.br{href}"

        ofertas.append(
            Oferta(
                jogo=nome_jogo,
                preco=preco,
                condicao=condicao,
                titulo_anuncio=titulo or nome_jogo,
                subtitulo=subtitulo,
                url=href or url_fallback,
            )
        )

    # Prioriza sempre o menor preço primeiro
    ofertas.sort(key=lambda o: o.preco)
    return ofertas
