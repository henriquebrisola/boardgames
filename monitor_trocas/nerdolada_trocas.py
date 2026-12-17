import argparse
import csv
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

try:
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_DISPONIVEL = True
except ImportError:
    PLAYWRIGHT_DISPONIVEL = False


BASE_DIR: Path = Path(__file__).resolve().parent
URL_MERCADO_TROCAS = "https://www.nerdolada.com.br/mercado-de-trocas"
CAMINHO_CSV_TROCAS = BASE_DIR / "saida" / "nerdolada_trocas.csv"
CAMINHO_CSV_MENORES_TROCAS = BASE_DIR / "saida" / "nerdolada_trocas_menores.csv"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}

NON_BASE_KEYWORDS = (
    "player sheet",
    "player sheets",
    "sleeve",
    "sleeves",
    "insert",
    "inserts",
    "playmat",
    "tapete",
    "token",
    "tokens",
    "organizador",
    "organizer",
    "miniatura",
    "miniaturas",
    "impressao 3d",
    "impressão 3d",
    "3d",
    "promo",
    "promocional",
    "expansao",
    "expansão",
    "acessorio",
    "acessório",
)

INACTIVE_STATUS_KEYWORDS = (
    "cancelado",
    "trocado",
    "vendido",
    "concluido",
    "finalizado",
    "encerrado",
    "pausado",
)

TEXTOS_IGNORADOS_LINK = {
    "",
    "ver mais",
    "detalhes",
    "anunciar meu item",
    "comprar",
    "trocar",
}


@dataclass
class AnuncioTroca:
    jogo: str
    valor_nerdoletas: int
    vendedor: str
    status: str
    url: str


def normalizar_texto(texto: str) -> str:
    return re.sub(r"\s+", " ", (texto or "").replace("\xa0", " ")).strip()


def normalizar_chave(texto: str) -> str:
    base = normalizar_texto(texto).lower()
    nfkd = unicodedata.normalize("NFKD", base)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _chave_ordenacao_alfabetica(nome_jogo: str) -> tuple[str, str]:
    base = normalizar_texto(nome_jogo).lower()
    sem_acentos = normalizar_chave(base)
    return (sem_acentos, base)


def _contem_termo(alvo_norm: str, termo: str) -> bool:
    termo_norm = normalizar_chave(termo)
    if not termo_norm:
        return False
    if len(termo_norm) <= 4:
        return re.search(rf"(?<!\w){re.escape(termo_norm)}(?!\w)", alvo_norm) is not None
    return termo_norm in alvo_norm


def parse_nerdoletas(texto: str) -> Optional[int]:
    """
    Extrai o valor inteiro completo em Nerdoletas após `🪙` ou 'nerdoleta(s)',
    evitando números do título do jogo e preservando todos os dígitos (ex.: 1500, 1.500, 2000).
    """
    if not texto or "{{" in texto or "--" in texto:
        return None
    limpo = normalizar_texto(texto)

    m_coin = re.search(r"🪙\s*(\d+(?:[\.,]\d{3})*|\d+)", limpo)
    if m_coin:
        try:
            return int(m_coin.group(1).replace(".", "").replace(",", ""))
        except ValueError:
            pass

    m_word = re.search(
        r"(\d+(?:[\.,]\d{3})*|\d+)\s*nerdoletas?", limpo, flags=re.IGNORECASE
    )
    if m_word:
        try:
            return int(m_word.group(1).replace(".", "").replace(",", ""))
        except ValueError:
            pass

    return None


def _remover_prefixo_vendedor(titulo: str, vendedor: str) -> str:
    titulo_limpo = normalizar_texto(titulo)
    vendedor_limpo = normalizar_texto(vendedor)
    if not titulo_limpo or not vendedor_limpo:
        return titulo_limpo

    t_chave = normalizar_chave(titulo_limpo)
    v_chave = normalizar_chave(vendedor_limpo)
    if t_chave.startswith(v_chave) and len(titulo_limpo) > len(vendedor_limpo):
        resto = titulo_limpo[len(vendedor_limpo) :].strip(" -–—|•:")
        if resto:
            return resto
    return titulo_limpo


def extrair_vendedor_e_jogo(
    container, link_el, texto_bloco: str
) -> tuple[str, str]:
    """
    Separa `vendedor` e `jogo` de forma limpa, evitando deixar o nome do vendedor
    dentro de `jogo` ou o texto completo do card dentro de `vendedor`.
    """
    vendedor = ""
    jogo = ""

    if container is not None:
        el_vend = container.select_one(
            "[class*='vendedor'], [class*='usuario'], [class*='autor'], [class*='seller'], [data-vendedor]"
        )
        if el_vend:
            vendedor = normalizar_texto(
                el_vend.get("data-vendedor") or el_vend.get_text(" ", strip=True)
            ).lstrip("👤").strip()

        el_tit = container.select_one(
            "[class*='titulo'], [class*='jogo'], [class*='produto'], h2, h3, h4"
        )
        if el_tit:
            jogo = normalizar_texto(el_tit.get_text(" ", strip=True))

    texto_link = normalizar_texto(link_el.get_text(" ", strip=True)) if link_el else ""
    if not jogo and texto_link.lower() not in TEXTOS_IGNORADOS_LINK:
        jogo = re.sub(r"🪙.*$", "", texto_link).strip()

    sem_valor = re.sub(r"🪙.*$", "", normalizar_texto(texto_bloco)).strip()
    if "👤" in sem_valor and not vendedor:
        apos_icone = sem_valor.split("👤", 1)[1].strip()
        jogo_limpo_comp = jogo.lstrip("👤").strip()
        if jogo_limpo_comp and jogo_limpo_comp != apos_icone and jogo_limpo_comp in apos_icone:
            antes, _, _ = apos_icone.partition(jogo_limpo_comp)
            vendedor = antes.strip(" -–—|•:")

    if not jogo or "👤" in jogo:
        sem_icone = sem_valor.lstrip("👤").strip()
        partes = [p.strip() for p in sem_icone.split("•") if p.strip()]
        jogo = partes[0] if partes else sem_icone

    jogo = _remover_prefixo_vendedor(jogo, vendedor)
    if "👤" in jogo:
        jogo = normalizar_texto(jogo.split("👤")[-1])
    jogo = _remover_prefixo_vendedor(jogo, vendedor)

    return normalizar_texto(vendedor), normalizar_texto(jogo)


def eh_acessorio_ou_expansao(titulo: str) -> bool:
    t_norm = normalizar_chave(titulo)
    return any(_contem_termo(t_norm, kw) for kw in NON_BASE_KEYWORDS)


def _eh_anuncio_inativo(texto_norm: str) -> bool:
    return any(_contem_termo(texto_norm, st) for st in INACTIVE_STATUS_KEYWORDS)


def _encontrar_card_anuncio(link):
    """Sobe na árvore HTML até o menor contêiner que represente um único anúncio."""
    atual = link
    for _ in range(5):
        pai = atual.find_parent(["article", "li", "div"])
        if pai is None:
            break
        links_anuncio = pai.select("a[href*='/mercado-de-trocas/']")
        ids = {
            m.group(0)
            for a in links_anuncio
            for m in [re.search(r"/mercado-de-trocas/\d+", a.get("href") or "")]
            if m
        }
        if len(ids) > 1:
            break
        atual = pai
    return atual


def parse_anuncios_html(
    html: str, base_url: str = URL_MERCADO_TROCAS
) -> list[AnuncioTroca]:
    """Extrai anúncios ativos de /mercado-de-trocas a partir de links ou cards de anúncio."""
    soup = BeautifulSoup(html, "html.parser")
    anuncios: list[AnuncioTroca] = []
    urls_vistas: set[str] = set()

    for link in soup.select("a[href*='/mercado-de-trocas/']"):
        href = (link.get("href") or "").strip()
        if not href:
            continue

        url_completa = urljoin(base_url, href)
        if not re.search(r"/mercado-de-trocas/\d+", url_completa):
            continue

        container = _encontrar_card_anuncio(link)
        texto_bloco = normalizar_texto(container.get_text(" ", strip=True))
        texto_norm = normalizar_chave(texto_bloco)

        if _eh_anuncio_inativo(texto_norm):
            continue

        vendedor, titulo = extrair_vendedor_e_jogo(container, link, texto_bloco)
        if not titulo or eh_acessorio_ou_expansao(titulo):
            continue

        valor = parse_nerdoletas(texto_bloco)
        if valor is None or valor <= 0:
            continue

        chave_unica = f"{url_completa}|{normalizar_chave(titulo)}|{normalizar_chave(vendedor)}|{valor}"
        if chave_unica in urls_vistas:
            continue
        urls_vistas.add(chave_unica)

        anuncios.append(
            AnuncioTroca(
                jogo=titulo,
                valor_nerdoletas=valor,
                vendedor=vendedor,
                status="ativo",
                url=url_completa,
            )
        )

    anuncios.sort(
        key=lambda a: (*_chave_ordenacao_alfabetica(a.jogo), a.valor_nerdoletas)
    )
    return anuncios


def obter_html_mercado_trocas(
    url: str = URL_MERCADO_TROCAS,
    timeout_ms: int = 30000,
    usar_playwright: Optional[bool] = None,
) -> str:
    """
    Obtém o HTML do Mercado de Trocas.
    Quando `usar_playwright` é None (padrão), tenta primeiro via `requests` (muito mais rápido)
    e recorre ao Playwright apenas se nenhum anúncio for encontrado no HTML inicial.
    """
    if usar_playwright is not True:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=20)
            resp.raise_for_status()
            html_req = resp.text
            if usar_playwright is False or parse_anuncios_html(html_req, url):
                return html_req
        except requests.RequestException:
            if usar_playwright is False or not PLAYWRIGHT_DISPONIVEL:
                raise

    if not PLAYWRIGHT_DISPONIVEL:
        raise RuntimeError(
            "Playwright não está disponível e requests não retornou anúncios."
        )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=HEADERS["User-Agent"],
            locale="pt-BR",
        )
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            page.wait_for_selector("a[href*='/mercado-de-trocas/']", timeout=12000)
            page.wait_for_timeout(1500)
        except Exception:
            page.wait_for_timeout(2000)
        html = page.content()
        browser.close()
        return html


def salvar_csv_trocas(anuncios: Iterable[AnuncioTroca], caminho: Path) -> None:
    linhas = [asdict(a) for a in anuncios]
    if not linhas:
        return

    linhas.sort(
        key=lambda r: (
            *_chave_ordenacao_alfabetica(r.get("jogo", "")),
            int(r.get("valor_nerdoletas", 0)),
        )
    )

    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["jogo", "valor_nerdoletas", "vendedor", "status", "url"],
        )
        writer.writeheader()
        writer.writerows(linhas)


def salvar_csv_menores_por_jogo(
    anuncios: Iterable[AnuncioTroca], caminho: Path
) -> list[AnuncioTroca]:
    menores: dict[str, AnuncioTroca] = {}
    for a in anuncios:
        chave = normalizar_chave(a.jogo)
        atual = menores.get(chave)
        if atual is None or a.valor_nerdoletas < atual.valor_nerdoletas:
            menores[chave] = a

    ordenados = sorted(
        menores.values(),
        key=lambda x: (*_chave_ordenacao_alfabetica(x.jogo), x.valor_nerdoletas),
    )
    salvar_csv_trocas(ordenados, caminho)
    return ordenados


def executar_coleta_trocas(usar_playwright: Optional[bool] = None) -> list[AnuncioTroca]:
    print(f"[URL] {URL_MERCADO_TROCAS}")
    html = obter_html_mercado_trocas(URL_MERCADO_TROCAS, usar_playwright=usar_playwright)
    anuncios = parse_anuncios_html(html, URL_MERCADO_TROCAS)

    for a in anuncios:
        print(
            f"[TROCA] {a.jogo} | {a.valor_nerdoletas} Nerdoletas "
            f"| vendedor='{a.vendedor}' ({a.url})"
        )

    salvar_csv_trocas(anuncios, CAMINHO_CSV_TROCAS)
    menores = salvar_csv_menores_por_jogo(anuncios, CAMINHO_CSV_MENORES_TROCAS)
    print(f"\nTotal de anúncios salvos: {len(anuncios)} | Jogos únicos: {len(menores)}")
    return anuncios


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Coleta anúncios do Mercado de Trocas da Nerdolada."
    )
    parser.add_argument(
        "--playwright",
        action="store_true",
        help="Força o uso do Chromium via Playwright em vez de tentar requests primeiro.",
    )
    args = parser.parse_args()
    executar_coleta_trocas(usar_playwright=True if args.playwright else None)


if __name__ == "__main__":
    main()
