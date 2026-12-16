import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

from bs4 import BeautifulSoup

from config import (
    AUCTION_KEYWORDS,
    NEW_KEYWORDS,
    NON_BASE_KEYWORDS,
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
    sem_nbsp = texto.replace("\xa0", " ")
    return re.sub(r"\s+", " ", sem_nbsp).strip()


def normalizar_chave(texto: str) -> str:
    """Versão sem acentos e em minúsculas para comparações de nome/palavras."""
    base = normalizar_texto(texto).lower()
    nfkd = unicodedata.normalize("NFKD", base)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def contem_template_nao_renderizado(texto: str) -> bool:
    """Detecta placeholders de template como {{anuncio.nm_produto}}."""
    return "{{" in texto or "}}" in texto


def _contem_termo(alvo_norm: str, termo: str) -> bool:
    termo_norm = normalizar_chave(termo)
    if not termo_norm:
        return False
    if len(termo_norm) <= 4:
        return re.search(rf"(?<!\w){re.escape(termo_norm)}(?!\w)", alvo_norm) is not None
    return termo_norm in alvo_norm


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
    return any(_contem_termo(alvo, p) for p in AUCTION_KEYWORDS)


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
        if _contem_termo(titulo_norm, termo):
            return f"acessorio_ou_nao_base:{termo}"

    if jogo_norm not in titulo_norm:
        return "nome_jogo_ausente_no_titulo"

    padrao_exato = rf"(?<!\w){re.escape(jogo_norm)}(?!\w)"
    if not re.search(padrao_exato, titulo_norm):
        return "casamento_parcial_nome_jogo"

    # Se houver complemento após o nome do jogo (ex.: "Dobro: Pixar - Os Incríveis"),
    # rejeita quando houver separador de subtítulo/expansão ou palavras extras não previstas
    sufixo = re.sub(padrao_exato, "", titulo_norm, count=1).strip(" -–—:/|")
    if sufixo:
        if re.search(r"[-–—:/|]", titulo_norm[len(jogo_norm) :]):
            return f"complemento_no_titulo:{sufixo}"
        return f"palavras_extras_no_titulo:{sufixo}"

    for termo in SUBTITLE_NON_BASE_KEYWORDS:
        if _contem_termo(sub_norm, termo):
            return f"subtitulo_nao_base:{termo}"

    return None


def eh_jogo_base(nome_jogo: str, titulo_anuncio: str, subtitulo: str) -> bool:
    """Retorna True apenas se o anúncio parecer ser o jogo base."""
    return motivo_rejeicao_jogo_base(nome_jogo, titulo_anuncio, subtitulo) is None


def eh_anuncio_nao_base_pela_pagina(html_anuncio: str) -> Optional[str]:
    """
    Inspeciona o HTML da página do anúncio (/produto/...) para detectar indícios
    de expansão, promo pack ou acessório. Retorna o motivo se não for jogo base.
    """
    if not html_anuncio:
        return None

    soup = BeautifulSoup(html_anuncio, "html.parser")
    texto = normalizar_chave(soup.get_text(" ", strip=True))

    indicadores_pagina = (
        "expansao",
        "expansão",
        "promo pack",
        "promocional",
        "acessorio",
        "acessório",
        "e necessario para jogar",
        "é necessário para jogar",
        "requer o jogo base",
        "nao acompanha o jogo",
        "não acompanha o jogo",
    )
    for termo in indicadores_pagina:
        if _contem_termo(texto, termo):
            return f"pagina_anuncio:{termo}"

    return None


def classificar_condicao(condicao_badge: str, subtitulo: str, titulo: str) -> str:
    """Classifica o anúncio como 'novo', 'usado' ou 'nao_informado'."""
    badge_norm = normalizar_chave(condicao_badge)
    if any(_contem_termo(badge_norm, p) for p in USED_KEYWORDS):
        return "usado"
    if any(_contem_termo(badge_norm, p) for p in NEW_KEYWORDS):
        return "novo"

    contexto = normalizar_chave(f"{subtitulo} {titulo}")
    if any(_contem_termo(contexto, p) for p in USED_KEYWORDS):
        return "usado"
    if any(_contem_termo(contexto, p) for p in NEW_KEYWORDS):
        return "novo"

    return "nao_informado"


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
        if preco is None:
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