import csv
import random
import time
from dataclasses import asdict
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urlencode

import requests

from config import (
    DELAY_MAX_SEGUNDOS,
    DELAY_MIN_SEGUNDOS,
    HEADERS,
    ROTA_LOJA_BG,
)
from jogos import ItemJogo
from parser import Oferta, parse_ofertas_html

try:
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_DISPONIVEL = True
except ImportError:
    PLAYWRIGHT_DISPONIVEL = False


def montar_url_loja(
    nome_jogo: str, ordenacao: str = "P", log_url: bool = True
) -> str:
    """Monta a URL da loja de BoardGames da Ludopedia filtrando pelo nome do jogo em `q`."""
    params = {
        "q": nome_jogo,
        "o": ordenacao,
    }
    rota = ROTA_LOJA_BG if ROTA_LOJA_BG.startswith("/") else f"/{ROTA_LOJA_BG}"
    url = f"https://ludopedia.com.br{rota}?{urlencode(params)}"
    if log_url:
        print(f"[URL] {nome_jogo} -> {url}")
    return url


def resolver_url_jogo(
    nome_jogo: str, url_alvo: Optional[str] = None, log_url: bool = True
) -> str:
    """Resolve e opcionalmente imprime a URL final de consulta do jogo."""
    if url_alvo:
        if log_url:
            print(f"[URL] {nome_jogo} -> {url_alvo}")
        return url_alvo
    return montar_url_loja(nome_jogo, ordenacao="P", log_url=log_url)


def dormir_entre_requisicoes() -> None:
    """Aguarda um intervalo aleatório entre chamadas."""
    time.sleep(random.uniform(DELAY_MIN_SEGUNDOS, DELAY_MAX_SEGUNDOS))


def buscar_ofertas_requests(
    session: requests.Session,
    nome_jogo: str,
    url_alvo: Optional[str] = None,
    timeout: int = 20,
    debug_html_path: Optional[Path] = None,
) -> list[Oferta]:
    """Consulta a loja da Ludopedia via requests + BeautifulSoup."""
    url = resolver_url_jogo(nome_jogo, url_alvo=url_alvo, log_url=True)
    resp = session.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    html = resp.text

    if debug_html_path is not None and ".grid-loja" not in html and "produto" not in html:
        debug_html_path.parent.mkdir(parents=True, exist_ok=True)
        debug_html_path.write_text(html, encoding="utf-8")

    return parse_ofertas_html(html, nome_jogo, url, debug=True)


def buscar_ofertas_playwright(
    jogos: list[ItemJogo], timeout_ms: int = 30000
) -> dict[str, list[Oferta]]:
    """Coleta ofertas renderizando a página real no Chromium via Playwright."""
    if not PLAYWRIGHT_DISPONIVEL:
        raise RuntimeError(
            "Playwright não está instalado. Instale com: pip install playwright && playwright install chromium"
        )

    resultados: dict[str, list[Oferta]] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=HEADERS["User-Agent"],
            locale="pt-BR",
        )
        page = context.new_page()

        for item in jogos:
            nome = item["nome"]
            url = resolver_url_jogo(nome, url_alvo=item.get("url"), log_url=True)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    page.wait_for_selector(".grid-loja .produto, div.produto", timeout=15000)
                    page.wait_for_function(
                        """() => {
                            const cards = document.querySelectorAll('.grid-loja .produto, div.produto');
                            if (!cards.length) return false;
                            const txt = cards[0].innerText || '';
                            return !txt.includes('{{') && txt.includes('R$');
                        }""",
                        timeout=15000,
                    )
                except Exception:
                    page.wait_for_timeout(2000)

                html = page.content()
                resultados[nome] = parse_ofertas_html(html, nome, url, debug=True)
            except Exception as exc:
                print(f"[{nome}] Erro no Playwright: {exc}")
                resultados[nome] = []

            dormir_entre_requisicoes()

        browser.close()

    return resultados


def salvar_csv(ofertas: Iterable[Oferta], caminho_csv: Path) -> None:
    """Salva as ofertas mais baratas encontradas em um arquivo CSV."""
    linhas = [asdict(o) for o in ofertas]
    if not linhas:
        return
    caminho_csv.parent.mkdir(parents=True, exist_ok=True)
    with caminho_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "jogo",
                "preco",
                "condicao",
                "titulo_anuncio",
                "subtitulo",
                "url",
            ],
        )
        writer.writeheader()
        writer.writerows(linhas)