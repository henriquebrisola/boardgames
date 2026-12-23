import argparse
import csv
import os
import re
import unicodedata
from pathlib import Path
from typing import Optional

import requests


BASE_DIR: Path = Path(__file__).resolve().parent
ROOT_DIR: Path = BASE_DIR.parent
URL_API_COLECAO = "https://ludopedia.com.br/api/v1/colecao"
CAMINHO_COLECAO_CSV: Path = BASE_DIR / "saida" / "colecao_ludopedia.csv"
CAMPOS_COLECAO_CSV = ["id_jogo", "nome", "tp_jogo", "tenho", "favorito", "desejo", "link"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}


def _carregar_env_local(caminho_env: Path) -> None:
    if not caminho_env.exists():
        return
    for linha in caminho_env.read_text(encoding="utf-8").splitlines():
        texto = linha.strip()
        if not texto or texto.startswith("#") or "=" not in texto:
            continue
        chave, _, valor = texto.partition("=")
        chave = chave.strip()
        valor = valor.strip().strip('"').strip("'")
        if chave:
            os.environ.setdefault(chave, valor)


def _normalizar_texto(texto: str) -> str:
    return re.sub(r"\s+", " ", (texto or "").replace("\xa0", " ")).strip()


def _normalizar_chave(texto: str) -> str:
    base = _normalizar_texto(texto).lower()
    nfkd = unicodedata.normalize("NFKD", base)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def buscar_lista_colecao_api(
    session: requests.Session,
    lista: str,
    access_token: Optional[str] = None,
    rows: int = 50,
) -> list[dict]:
    """Busca todos os itens paginados de uma lista da coleção ('colecao', 'favoritos' ou 'lista_desejos')."""
    _carregar_env_local(ROOT_DIR / ".env")
    token = (access_token or os.environ.get("LUDOPEDIA_ACCESS_TOKEN", "")).strip()
    if not token:
        raise RuntimeError(
            "LUDOPEDIA_ACCESS_TOKEN não configurado (.env ou variável de ambiente)."
        )

    headers = {**HEADERS, "Authorization": f"Bearer {token}"}
    itens: list[dict] = []
    page = 1

    while True:
        resp = session.get(
            URL_API_COLECAO,
            params={"lista": lista, "rows": rows, "page": page},
            headers=headers,
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        lote = data.get("colecao") or []
        if not lote:
            break
        itens.extend(lote)

        total = int(data.get("total") or len(itens))
        if len(itens) >= total or len(lote) < rows:
            break
        page += 1

    return itens


def atualizar_colecao_ludopedia(
    caminho_csv: Path = CAMINHO_COLECAO_CSV,
    access_token: Optional[str] = None,
) -> tuple[list[dict], set[str], set[str]]:
    """
    Consulta as abas Tenho ('colecao'), Favoritos ('favoritos') e Lista de Desejos
    ('lista_desejos') via API oficial da Ludopedia, salva em CSV e retorna
    (itens, chaves_tenho, chaves_favoritos).
    """
    with requests.Session() as session:
        lista_tenho = buscar_lista_colecao_api(
            session, "colecao", access_token=access_token
        )
        lista_favoritos = buscar_lista_colecao_api(
            session, "favoritos", access_token=access_token
        )
        lista_desejos = buscar_lista_colecao_api(
            session, "lista_desejos", access_token=access_token
        )

    por_chave: dict[str, dict] = {}

    def _mesclar(
        registros: list[dict],
        eh_tenho: bool = False,
        eh_favorito: bool = False,
        eh_desejo: bool = False,
    ) -> None:
        for reg in registros:
            nome = _normalizar_texto(str(reg.get("nm_jogo") or ""))
            if not nome:
                continue
            id_jogo = str(reg.get("id_jogo") or "").strip()
            chave = id_jogo or _normalizar_chave(nome)
            atual = por_chave.get(chave)
            if atual is None:
                por_chave[chave] = {
                    "id_jogo": id_jogo,
                    "nome": nome,
                    "tp_jogo": str(reg.get("tp_jogo") or "").strip(),
                    "tenho": "sim" if (eh_tenho or reg.get("fl_tem") == 1) else "nao",
                    "favorito": "sim"
                    if (eh_favorito or reg.get("fl_favorito") == 1)
                    else "nao",
                    "desejo": "sim" if (eh_desejo or reg.get("fl_quer") == 1) else "nao",
                    "link": str(reg.get("link") or "").strip(),
                }
            else:
                if eh_tenho or reg.get("fl_tem") == 1:
                    atual["tenho"] = "sim"
                if eh_favorito or reg.get("fl_favorito") == 1:
                    atual["favorito"] = "sim"
                if eh_desejo or reg.get("fl_quer") == 1:
                    atual["desejo"] = "sim"

    _mesclar(lista_tenho, eh_tenho=True)
    _mesclar(lista_favoritos, eh_favorito=True)
    _mesclar(lista_desejos, eh_desejo=True)

    itens_ordenados = sorted(
        por_chave.values(),
        key=lambda x: (_normalizar_chave(x["nome"]), x["nome"].lower()),
    )

    caminho_csv.parent.mkdir(parents=True, exist_ok=True)
    with caminho_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS_COLECAO_CSV)
        writer.writeheader()
        writer.writerows(itens_ordenados)

    chaves_tenho = {
        _normalizar_chave(i["nome"]) for i in itens_ordenados if i["tenho"] == "sim"
    }
    chaves_favoritos = {
        _normalizar_chave(i["nome"]) for i in itens_ordenados if i["favorito"] == "sim"
    }

    tenho_nomes = [i["nome"] for i in itens_ordenados if i["tenho"] == "sim"]
    fav_nomes = [i["nome"] for i in itens_ordenados if i["favorito"] == "sim"]
    desejo_nomes = [i["nome"] for i in itens_ordenados if i["desejo"] == "sim"]
    print(f"[COLEÇÃO] Tenho ({len(tenho_nomes)}): {', '.join(tenho_nomes)}")
    print(f"[COLEÇÃO] Favoritos ({len(fav_nomes)}): {', '.join(fav_nomes)}")
    print(f"[COLEÇÃO] Lista de Desejos ({len(desejo_nomes)}): {', '.join(desejo_nomes)}")
    print(f"[COLEÇÃO] Salva em {caminho_csv}")

    return itens_ordenados, chaves_tenho, chaves_favoritos


def carregar_colecao_csv(
    caminho_csv: Path = CAMINHO_COLECAO_CSV,
) -> tuple[list[dict], set[str], set[str]]:
    """Carrega a coleção salva localmente em CSV."""
    if not caminho_csv.exists():
        return [], set(), set()

    itens: list[dict] = []
    chaves_tenho: set[str] = set()
    chaves_favoritos: set[str] = set()
    with caminho_csv.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            nome = (row.get("nome") or "").strip()
            if not nome:
                continue
            item = {
                campo: (row.get(campo) or ("nao" if campo == "desejo" else "")).strip()
                for campo in CAMPOS_COLECAO_CSV
            }
            itens.append(item)
            chave = _normalizar_chave(nome)
            if item["tenho"].lower() == "sim":
                chaves_tenho.add(chave)
            if item["favorito"].lower() == "sim":
                chaves_favoritos.add(chave)
    return itens, chaves_tenho, chaves_favoritos


def carregar_chaves_desejos(caminho_csv: Path = CAMINHO_COLECAO_CSV) -> set[str]:
    """Retorna as chaves normalizadas dos jogos marcados na Lista de Desejos."""
    itens, _, _ = carregar_colecao_csv(caminho_csv)
    return {
        _normalizar_chave(i["nome"])
        for i in itens
        if i.get("desejo", "").lower() == "sim"
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Atualiza a coleção da Ludopedia (Tenho, Favoritos e Lista de Desejos)."
    )
    parser.parse_args()
    atualizar_colecao_ludopedia()


if __name__ == "__main__":
    main()
