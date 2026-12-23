import argparse
import ast
import importlib
import sys
import time
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup

BASE_DIR: Path = Path(__file__).resolve().parent
ROOT_DIR: Path = BASE_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

try:
    from .config import HEADERS
    from .parser import normalizar_chave, normalizar_texto
except ImportError:
    from config import HEADERS
    from parser import normalizar_chave, normalizar_texto


URL_RANKING_LUDOPEDIA = "https://ludopedia.com.br/ranking"
CAMINHO_JOGOS_PY = BASE_DIR / "jogos.py"


def parse_ranking_html(html: str) -> list[str]:
    """Extrai os nomes dos jogos de uma página do ranking da Ludopedia."""
    soup = BeautifulSoup(html, "html.parser")
    nomes: list[str] = []
    vistos: set[str] = set()

    for link in soup.select("h4.media-heading a"):
        nome = normalizar_texto(link.get_text(" ", strip=True))
        if not nome:
            continue
        chave = normalizar_chave(nome)
        if not chave or chave in vistos:
            continue
        vistos.add(chave)
        nomes.append(nome)

    return nomes


def buscar_top_jogos_ludopedia(
    limite: int = 1000,
    categoria: str = "bg",
    delay_segundos: float = 0.6,
    timeout: int = 20,
) -> list[str]:
    """Coleta os `limite` melhores jogos do ranking da Ludopedia (50 por página)."""
    nomes: list[str] = []
    chaves_vistas: set[str] = set()
    pagina = 1

    with requests.Session() as session:
        while len(nomes) < limite:
            resp = session.get(
                URL_RANKING_LUDOPEDIA,
                params={"categoria": categoria, "pagina": pagina},
                headers=HEADERS,
                timeout=timeout,
            )
            resp.raise_for_status()
            lote = parse_ranking_html(resp.text)
            if not lote:
                break

            novos_na_pagina = 0
            for nome in lote:
                chave = normalizar_chave(nome)
                if not chave or chave in chaves_vistas:
                    continue
                chaves_vistas.add(chave)
                nomes.append(nome)
                novos_na_pagina += 1
                if len(nomes) >= limite:
                    break

            print(
                f"[RANKING] Página {pagina}: {len(lote)} jogo(s) encontrado(s) | "
                f"acumulado: {len(nomes)}/{limite}"
            )
            if novos_na_pagina == 0:
                break

            pagina += 1
            if len(nomes) < limite and delay_segundos > 0:
                time.sleep(delay_segundos)

    return nomes


def atualizar_jogos_py_sem_remocao(
    novos_nomes: list[str],
    caminho_jogos_py: Path = CAMINHO_JOGOS_PY,
    dry_run: bool = False,
) -> tuple[list[dict], int]:
    """
    Adiciona os jogos de `novos_nomes` que ainda não existem em `jogos.py`,
    preservando integralmente todos os jogos já existentes e suas URLs.
    Nunca remove jogos da lista.
    """
    if caminho_jogos_py == CAMINHO_JOGOS_PY:
        import monitor_lojas.jogos as jogos_mod

        importlib.invalidate_caches()
        importlib.reload(jogos_mod)
        jogos_atuais = jogos_mod.JOGOS
    elif caminho_jogos_py.exists():
        arvore = ast.parse(caminho_jogos_py.read_text(encoding="utf-8"))
        jogos_atuais = []
        for node in arvore.body:
            if (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "JOGOS"
                and node.value is not None
            ):
                jogos_atuais = ast.literal_eval(node.value)
                break
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "JOGOS":
                        jogos_atuais = ast.literal_eval(node.value)
                        break
    else:
        jogos_atuais = []

    nova_lista: list[dict] = []
    chaves_existentes: set[str] = set()

    for item in jogos_atuais:
        nome_atual = normalizar_texto(str(item.get("nome") or ""))
        chave = normalizar_chave(nome_atual)
        if not chave or chave in chaves_existentes:
            continue
        chaves_existentes.add(chave)
        nova_lista.append({"nome": nome_atual, "url": item.get("url")})

    adicionados = 0
    for nome in novos_nomes:
        nome_limpo = normalizar_texto(nome)
        chave = normalizar_chave(nome_limpo)
        if not chave or chave in chaves_existentes:
            continue
        chaves_existentes.add(chave)
        nova_lista.append({"nome": nome_limpo, "url": None})
        adicionados += 1

    if not dry_run:
        linhas = [
            "from typing import TypedDict",
            "",
            "",
            "class ItemJogo(TypedDict):",
            "    nome: str",
            "    url: str | None",
            "",
            "",
            "JOGOS: list[ItemJogo] = [",
        ]
        for item in nova_lista:
            linhas.append(f'    {{"nome": {repr(item["nome"])}, "url": {repr(item["url"])}}},')
        linhas.append("]")
        linhas.append("")

        caminho_jogos_py.parent.mkdir(parents=True, exist_ok=True)
        caminho_jogos_py.write_text("\n".join(linhas), encoding="utf-8")
        if caminho_jogos_py == CAMINHO_JOGOS_PY:
            importlib.invalidate_caches()
            importlib.reload(jogos_mod)

    return nova_lista, adicionados


def executar_atualizacao_top_jogos(
    limite: int = 1000,
    categoria: str = "bg",
    delay_segundos: float = 0.6,
    dry_run: bool = False,
) -> tuple[list[dict], int]:
    nomes_top = buscar_top_jogos_ludopedia(
        limite=limite,
        categoria=categoria,
        delay_segundos=delay_segundos,
    )
    lista_final, adicionados = atualizar_jogos_py_sem_remocao(
        nomes_top,
        caminho_jogos_py=CAMINHO_JOGOS_PY,
        dry_run=dry_run,
    )
    acao = "seriam adicionados (dry-run)" if dry_run else "adicionado(s)"
    print(
        f"\n[JOGOS] Ranking coletado: {len(nomes_top)} | "
        f"{adicionados} novo(s) {acao} | Total na lista: {len(lista_final)} (nenhum removido)."
    )
    return lista_final, adicionados


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Atualiza monitor_lojas/jogos.py inserindo os melhores jogos do ranking "
            "da Ludopedia sem remover nenhum jogo já existente."
        )
    )
    parser.add_argument(
        "--limite",
        type=int,
        default=1000,
        help="Quantidade de jogos do ranking a inserir (padrão: 1000).",
    )
    parser.add_argument(
        "--categoria",
        type=str,
        default="bg",
        help="Categoria do ranking na Ludopedia (padrão: bg).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.6,
        help="Intervalo em segundos entre páginas (padrão: 0.6).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Apenas simula e exibe quantos jogos novos seriam adicionados.",
    )
    args = parser.parse_args()

    executar_atualizacao_top_jogos(
        limite=args.limite,
        categoria=args.categoria,
        delay_segundos=args.delay,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
