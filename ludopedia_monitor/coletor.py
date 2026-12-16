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
    ORDENACAO_LOJA,
    ROTA_LOJA_BG,
)
from jogos import ItemJogo
from parser import Oferta, eh_anuncio_nao_base_pela_pagina, parse_ofertas_html

try:
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_DISPONIVEL = True
except ImportError:
    PLAYWRIGHT_DISPONIVEL = False


def montar_url_loja(
    nome_jogo: str, ordenacao: str = ORDENACAO_LOJA, log_url: bool = True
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
    return montar_url_loja(nome_jogo, ordenacao=ORDENACAO_LOJA, log_url=log_url)


def dormir_entre_requisicoes() -> None:
    """Aguarda um intervalo aleatório entre chamadas."""
    time.sleep(random.uniform(DELAY_MIN_SEGUNDOS, DELAY_MAX_SEGUNDOS))


def _filtrar_ofertas_validando_pagina_playwright(
    page, nome_jogo: str, ofertas: list[Oferta], timeout_ms: int = 25000
) -> list[Oferta]:
    """
    Valida os candidatos em ordem de menor preço abrindo a página do anúncio
    quando necessário para descartar expansões ou promo packs.
    """
    for oferta in ofertas:
        if "/produto/" not in oferta.url:
            return [oferta]

        try:
            page.goto(oferta.url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_timeout(1200)
            motivo_pagina = eh_anuncio_nao_base_pela_pagina(page.content())
            if motivo_pagina is None:
                return [oferta]
            print(
                f"[SKIP {motivo_pagina}] {nome_jogo}: "
                f"titulo='{oferta.titulo_anuncio}' url='{oferta.url}'"
            )
        except Exception as exc:
            print(f"[AVISO pagina_anuncio] {nome_jogo}: {exc}")
            return [oferta]

    return []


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
    jogos: list[ItemJogo], timeout_ms: int = 35000, validar_anuncio: bool = True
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
                            const cards = Array.from(document.querySelectorAll('.grid-loja .produto, div.produto'));
                            if (!cards.length) return false;
                            return cards.some(c => {
                                const txt = c.innerText || '';
                                return !txt.includes('{{') && txt.includes('R$');
                            });
                        }""",
                        timeout=18000,
                    )
                    page.wait_for_timeout(1000)
                except Exception:
                    page.wait_for_timeout(2500)

                ofertas = parse_ofertas_html(page.content(), nome, url, debug=True)
                if validar_anuncio and ofertas:
                    ofertas = _filtrar_ofertas_validando_pagina_playwright(
                        page, nome, ofertas, timeout_ms=timeout_ms
                    )
                resultados[nome] = ofertas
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