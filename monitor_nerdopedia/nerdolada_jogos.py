import csv
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

try:
    from monitor_lojas.config import HEADERS
    from monitor_lojas.parser import chave_canonica_jogo
except ImportError:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from monitor_lojas.config import HEADERS
    from monitor_lojas.parser import chave_canonica_jogo

BASE_DIR = Path(__file__).resolve().parent
URL_BASE_NERDOLADA = "https://www.nerdolada.com.br"
URL_JOGOS_CATALOGO = f"{URL_BASE_NERDOLADA}/jogos"
CAMINHO_CATALOGO_CSV = BASE_DIR / "saida" / "nerdolada_jogos_leiloes.csv"

CAMPOS_CATALOGO_CSV = [
    "jogo",
    "slug",
    "url_jogo",
    "media_leilao_nl",
    "vendas_encerradas",
    "atualizado_em",
]

TIMEOUT_SEGUNDOS = 20


def _parse_inteiro_ptbr(texto: str) -> Optional[int]:
    limpo = re.sub(r"[^\d]", "", texto or "")
    if not limpo:
        return None
    try:
        return int(limpo)
    except ValueError:
        return None


def _extrair_slug(url: str) -> str:
    limpa = (url or "").rstrip("/").split("?")[0]
    return limpa.rsplit("/", 1)[-1] if "/" in limpa else limpa


def parse_listagem_jogos_html(html: str) -> list[dict]:
    """Extrai os jogos listados em uma página de /jogos."""
    soup = BeautifulSoup(html, "html.parser")
    jogos: list[dict] = []
    vistos: set[str] = set()

    for card in soup.select("a.jogo-card[href]"):
        href = (card.get("href") or "").strip()
        if not href.startswith("/jogos/") or "?" in href:
            continue
        url = urljoin(URL_BASE_NERDOLADA, href)
        slug = _extrair_slug(url)
        if not slug or slug in vistos:
            continue
        vistos.add(slug)

        h4 = card.find("h4")
        nome = " ".join((h4.get_text(" ", strip=True) if h4 else card.get_text(" ", strip=True)).split())
        if not nome:
            continue
        jogos.append({"jogo": nome, "slug": slug, "url_jogo": url})

    return jogos


def parse_media_leilao_html(html: str, url: str = "") -> Optional[dict]:
    """
    Extrai o valor médio praticado em leilões encerrados (em Nerdoletas)
    da página de um jogo (/jogos/<slug>).
    """
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    nome_jogo = " ".join(h1.get_text(" ", strip=True).split()) if h1 else ""

    for h3 in soup.find_all(["h3", "h2", "h4"]):
        titulo_secao = " ".join(h3.get_text(" ", strip=True).split()).lower()
        if "valor médio em leilão" not in titulo_secao and "valor medio em leilao" not in titulo_secao:
            continue
        bloco = h3.parent
        if bloco is None:
            continue

        paragrafos = [" ".join(p.get_text(" ", strip=True).split()) for p in bloco.find_all("p")]
        if not paragrafos:
            continue

        media_nl: Optional[int] = None
        vendas_encerradas = 0
        for p_txt in paragrafos:
            m_vendas = re.search(r"(\d+)\s+venda", p_txt, re.IGNORECASE)
            if m_vendas:
                vendas_encerradas = int(m_vendas.group(1))
                continue
            if media_nl is None:
                valor = _parse_inteiro_ptbr(p_txt)
                if valor is not None and valor > 0:
                    media_nl = valor

        if media_nl is None or media_nl <= 0:
            return None

        return {
            "jogo": nome_jogo,
            "slug": _extrair_slug(url),
            "url_jogo": url,
            "media_leilao_nl": media_nl,
            "vendas_encerradas": vendas_encerradas,
        }

    return None


def listar_catalogo_jogos(
    session: Optional[requests.Session] = None,
    max_paginas: int = 20,
) -> list[dict]:
    """Percorre todas as páginas de /jogos e retorna a lista única de jogos."""
    sess = session or requests.Session()
    todos: list[dict] = []
    vistos: set[str] = set()

    for pagina in range(1, max_paginas + 1):
        resp = sess.get(
            URL_JOGOS_CATALOGO,
            params={"pagina": pagina},
            headers=HEADERS,
            timeout=TIMEOUT_SEGUNDOS,
        )
        resp.raise_for_status()
        encontrados = parse_listagem_jogos_html(resp.text)
        if not encontrados:
            break
        novos = 0
        for item in encontrados:
            if item["slug"] in vistos:
                continue
            vistos.add(item["slug"])
            todos.append(item)
            novos += 1
        if novos == 0:
            break

    return todos


def coletar_medias_leilao_nerdolada(
    session: Optional[requests.Session] = None,
    max_workers: int = 4,
    caminho_csv: Path = CAMINHO_CATALOGO_CSV,
) -> list[dict]:
    """
    Coleta os valores médios reais praticados em leilões encerrados da Nerdolada
    (páginas /jogos/<slug>) e salva em CSV.
    """
    catalogo = listar_catalogo_jogos(session=session)
    print(f"[NERDOPEDIA] {len(catalogo)} jogo(s) encontrados no catálogo /jogos.")
    if not catalogo:
        return []

    agora_iso = datetime.now().astimezone().isoformat(timespec="seconds")
    thread_local = threading.local()
    sessions_abertas: list[requests.Session] = []
    lock = threading.Lock()

    def _get_session() -> requests.Session:
        sess = getattr(thread_local, "session", None)
        if sess is None:
            sess = requests.Session()
            thread_local.session = sess
            with lock:
                sessions_abertas.append(sess)
        return sess

    def _buscar_jogo(item: dict) -> Optional[dict]:
        sess = _get_session()
        try:
            resp = sess.get(item["url_jogo"], headers=HEADERS, timeout=TIMEOUT_SEGUNDOS)
            resp.raise_for_status()
            det = parse_media_leilao_html(resp.text, url=item["url_jogo"])
            if det is None:
                return None
            if not det.get("jogo"):
                det["jogo"] = item["jogo"]
            det["atualizado_em"] = agora_iso
            return det
        except requests.RequestException as exc:
            print(f"[NERDOPEDIA] Erro ao ler {item['url_jogo']}: {exc}")
            return None
        finally:
            time.sleep(random.uniform(0.1, 0.25))

    resultados: list[dict] = []
    try:
        with ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
            futuros = [executor.submit(_buscar_jogo, item) for item in catalogo]
            for fut in as_completed(futuros):
                det = fut.result()
                if det is not None:
                    resultados.append(det)
    finally:
        for s in sessions_abertas:
            s.close()

    resultados.sort(
        key=lambda r: (-int(r.get("vendas_encerradas") or 0), chave_canonica_jogo(r.get("jogo", "")))
    )

    caminho_csv.parent.mkdir(parents=True, exist_ok=True)
    with caminho_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS_CATALOGO_CSV)
        writer.writeheader()
        writer.writerows(
            {k: r.get(k, "") for k in CAMPOS_CATALOGO_CSV} for r in resultados
        )

    total_vendas = sum(int(r.get("vendas_encerradas") or 0) for r in resultados)
    print(
        f"[NERDOPEDIA] {len(resultados)} jogo(s) com média de leilão encerrado "
        f"({total_vendas} venda(s) no total) salvos em {caminho_csv}"
    )
    return resultados


def carregar_medias_leilao_csv(caminho_csv: Path = CAMINHO_CATALOGO_CSV) -> list[dict]:
    if not caminho_csv.exists():
        return []
    itens: list[dict] = []
    with caminho_csv.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            jogo = (row.get("jogo") or "").strip()
            media_raw = (row.get("media_leilao_nl") or "").strip()
            if not jogo or not media_raw:
                continue
            try:
                media_nl = int(float(media_raw.replace(",", ".")))
            except ValueError:
                continue
            if media_nl <= 0:
                continue
            try:
                vendas = int((row.get("vendas_encerradas") or "0").strip() or 0)
            except ValueError:
                vendas = 0
            itens.append(
                {
                    "jogo": jogo,
                    "slug": (row.get("slug") or "").strip(),
                    "url_jogo": (row.get("url_jogo") or "").strip(),
                    "media_leilao_nl": media_nl,
                    "vendas_encerradas": vendas,
                    "atualizado_em": (row.get("atualizado_em") or "").strip(),
                }
            )
    return itens


def main() -> None:
    coletar_medias_leilao_nerdolada()


if __name__ == "__main__":
    main()
