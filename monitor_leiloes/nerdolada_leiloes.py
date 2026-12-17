import argparse
import csv
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_DIR: Path = Path(__file__).resolve().parent
ROOT_DIR: Path = BASE_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from monitor_trocas.nerdolada_trocas import (
    HEADERS,
    PLAYWRIGHT_DISPONIVEL,
    eh_acessorio_ou_expansao,
    normalizar_chave,
    normalizar_texto,
    parse_nerdoletas,
)

if PLAYWRIGHT_DISPONIVEL:
    from playwright.sync_api import sync_playwright


URL_LEILOES = "https://www.nerdolada.com.br/leiloes"
CAMINHO_CSV_LEILOES = BASE_DIR / "saida" / "nerdolada_leiloes.csv"

CAMPOS_CSV_LEILOES = [
    "jogo",
    "lance_nerdoletas",
    "lances",
    "condicao",
    "expira_em",
    "status",
    "url",
]


@dataclass
class LeilaoNerdolada:
    jogo: str
    lance_nerdoletas: int
    lances: int
    condicao: str
    expira_em: str
    status: str
    url: str


def _parse_expiracao_iso(valor: str) -> Optional[datetime]:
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


def _extrair_qtd_lances(texto_bloco: str) -> int:
    match = re.search(r"(\d+)\s*lance\(s\)", texto_bloco, flags=re.IGNORECASE)
    if match:
        return int(match.group(1))
    return 0


def _chave_ordenacao_expiracao(leilao: LeilaoNerdolada) -> tuple[int, str, str]:
    """Ordena por data/hora de expiração crescente (sem data ao final)."""
    dt = _parse_expiracao_iso(leilao.expira_em)
    if dt is None:
        return (1, "9999-12-31T23:59:59", normalizar_chave(leilao.jogo))
    return (0, dt.isoformat(timespec="seconds"), normalizar_chave(leilao.jogo))


def parse_leiloes_html(
    html: str,
    base_url: str = URL_LEILOES,
    agora: Optional[datetime] = None,
    incluir_encerrados: bool = False,
) -> list[LeilaoNerdolada]:
    """
    Extrai os leilões da página `/leiloes` da Nerdolada, ordenados pela
    data/hora de expiração (`expira_em`).
    """
    soup = BeautifulSoup(html, "html.parser")
    referencia = agora or datetime.now()
    if referencia.tzinfo is not None:
        referencia = referencia.astimezone().replace(tzinfo=None)

    leiloes: list[LeilaoNerdolada] = []
    urls_vistas: set[str] = set()

    cards = soup.select(".leilao-card")
    if not cards:
        # Fallback caso o layout mude e os cards estejam apenas nos links
        cards = [
            a.parent or a
            for a in soup.select("a[href*='/leiloes/']")
            if (a.get("href") or "").strip() not in ("", "/leiloes/criar")
        ]

    for card in cards:
        link = card if card.name == "a" else card.select_one("a[href*='/leiloes/']")
        if not link:
            continue
        href = (link.get("href") or "").strip()
        if not href or href.rstrip("/").endswith("/leiloes/criar"):
            continue

        url_completa = urljoin(base_url, href)
        if url_completa in urls_vistas:
            continue

        el_titulo = card.select_one("h4, h3, h2, [class*='titulo']")
        titulo = normalizar_texto(el_titulo.get_text(" ", strip=True)) if el_titulo else ""
        if not titulo or eh_acessorio_ou_expansao(titulo):
            continue

        el_cd = card.select_one(".leilao-countdown")
        cd_texto = normalizar_chave(el_cd.get_text(" ", strip=True)) if el_cd else ""
        expira_raw = (
            (card.get("data-fim") or "").strip()
            or (el_cd.get("data-fim") if el_cd else "")
            or ""
        ).strip()

        # Remove o texto do countdown (que frequentemente vem como "--" antes do JS)
        # para não interferir no parser de Nerdoletas.
        texto_sem_cd = " ".join(
            s.strip()
            for s in card.find_all(string=True)
            if s.strip() and (el_cd is None or (s is not el_cd and el_cd not in s.parents))
        )
        texto_bloco = normalizar_texto(texto_sem_cd or card.get_text(" ", strip=True))
        valor = parse_nerdoletas(texto_bloco)
        if valor is None or valor <= 0:
            continue

        el_cond = card.select_one(".leilao-card-condicao")
        condicao = normalizar_texto(el_cond.get_text(" ", strip=True)).lower() if el_cond else "nao_informado"
        if condicao not in ("novo", "usado"):
            condicao = "nao_informado"

        dt_fim = _parse_expiracao_iso(expira_raw)
        expira_em = dt_fim.isoformat(timespec="seconds") if dt_fim else expira_raw

        encerrado = ("encerrado" in cd_texto) or (dt_fim is not None and dt_fim <= referencia)
        status = "encerrado" if encerrado else "ativo"
        if encerrado and not incluir_encerrados:
            continue

        urls_vistas.add(url_completa)
        leiloes.append(
            LeilaoNerdolada(
                jogo=titulo,
                lance_nerdoletas=valor,
                lances=_extrair_qtd_lances(texto_bloco),
                condicao=condicao,
                expira_em=expira_em,
                status=status,
                url=url_completa,
            )
        )

    leiloes.sort(key=_chave_ordenacao_expiracao)
    return leiloes


def obter_html_leiloes(
    url: str = URL_LEILOES,
    timeout_ms: int = 30000,
    usar_playwright: Optional[bool] = None,
) -> str:
    """
    Obtém o HTML de `/leiloes`. Tenta primeiro via `requests` e recorre ao
    Playwright apenas se necessário.
    """
    if usar_playwright is not True:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=20)
            resp.raise_for_status()
            html_req = resp.text
            if usar_playwright is False or parse_leiloes_html(
                html_req, url, incluir_encerrados=True
            ):
                return html_req
        except requests.RequestException:
            if usar_playwright is False or not PLAYWRIGHT_DISPONIVEL:
                raise

    if not PLAYWRIGHT_DISPONIVEL:
        raise RuntimeError(
            "Playwright não está disponível e requests não retornou leilões."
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
            page.wait_for_selector(".leilao-card, a[href*='/leiloes/']", timeout=12000)
            page.wait_for_timeout(1200)
        except Exception:
            page.wait_for_timeout(2000)
        html = page.content()
        browser.close()
        return html


def salvar_csv_leiloes(leiloes: Iterable[LeilaoNerdolada], caminho: Path) -> None:
    lista = sorted(leiloes, key=_chave_ordenacao_expiracao)
    linhas = [asdict(item) for item in lista]

    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS_CSV_LEILOES)
        writer.writeheader()
        writer.writerows(linhas)


def executar_coleta_leiloes(
    incluir_encerrados: bool = False,
    usar_playwright: Optional[bool] = None,
) -> list[LeilaoNerdolada]:
    print(f"[URL] {URL_LEILOES}")
    html = obter_html_leiloes(URL_LEILOES, usar_playwright=usar_playwright)
    leiloes = parse_leiloes_html(
        html,
        base_url=URL_LEILOES,
        incluir_encerrados=incluir_encerrados,
    )

    for item in leiloes:
        print(
            f"[LEILAO] {item.expira_em or 'sem_data'} | {item.jogo} ({item.condicao}) "
            f"| {item.lance_nerdoletas} NL ({item.lances} lance(s)) [{item.status}]"
        )

    salvar_csv_leiloes(leiloes, CAMINHO_CSV_LEILOES)
    print(f"\nTotal de leilões salvos: {len(leiloes)} -> {CAMINHO_CSV_LEILOES}")
    return leiloes


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Coleta leilões da Nerdolada ordenados pela data/hora de expiração."
    )
    parser.add_argument(
        "--incluir-encerrados",
        action="store_true",
        help="Inclui também leilões já encerrados no CSV.",
    )
    parser.add_argument(
        "--playwright",
        action="store_true",
        help="Força o uso do Chromium via Playwright em vez de tentar requests primeiro.",
    )
    args = parser.parse_args()
    executar_coleta_leiloes(
        incluir_encerrados=args.incluir_encerrados,
        usar_playwright=True if args.playwright else None,
    )


if __name__ == "__main__":
    main()
