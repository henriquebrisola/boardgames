import requests

from coletor import (
    buscar_ofertas_playwright,
    buscar_ofertas_requests,
    dormir_entre_requisicoes,
    salvar_csv,
)
from config import CAMINHO_CSV, CAMINHO_DEBUG_HTML, USAR_PLAYWRIGHT
from jogos import JOGOS
from parser import Oferta


def registrar_resultado(
    nome: str, ofertas: list[Oferta], destino: list[Oferta]
) -> None:
    if not ofertas:
        print(f"[{nome}] Nenhuma oferta válida (jogo base, não-leilão) encontrada.")
        return

    mais_barata = ofertas[0]
    destino.append(mais_barata)
    print(
        f"[{nome}] Mais barato: R$ {mais_barata.preco:.2f} "
        f"({mais_barata.condicao}) - {mais_barata.titulo_anuncio}"
    )


def main() -> None:
    todas_mais_baratas: list[Oferta] = []

    if USAR_PLAYWRIGHT:
        mapa_ofertas = buscar_ofertas_playwright(JOGOS)
        for item in JOGOS:
            nome = item["nome"]
            registrar_resultado(nome, mapa_ofertas.get(nome, []), todas_mais_baratas)
    else:
        with requests.Session() as session:
            for idx, item in enumerate(JOGOS):
                nome = item["nome"]
                try:
                    ofertas = buscar_ofertas_requests(
                        session,
                        nome,
                        item.get("url"),
                        debug_html_path=CAMINHO_DEBUG_HTML if idx == 0 else None,
                    )
                    registrar_resultado(nome, ofertas, todas_mais_baratas)
                except requests.RequestException as exc:
                    print(f"[{nome}] Erro na requisição: {exc}")

                dormir_entre_requisicoes()

        if not todas_mais_baratas and CAMINHO_DEBUG_HTML.exists():
            print(
                "\n[AVISO] Nenhuma oferta retornou via requests e o HTML inicial não continha os cards. "
                "A página provavelmente exige JavaScript: instale o Playwright e mude USAR_PLAYWRIGHT = True em config.py."
            )

    salvar_csv(todas_mais_baratas, CAMINHO_CSV)


if __name__ == "__main__":
    main()