import csv
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import comparador
import painel_html
from colecao import ludopedia_colecao as colecao
from monitor_caixas import nerdolada_caixas
from monitor_leiloes import nerdolada_leiloes
from monitor_lojas import atualizar_top_jogos, coletor, lojas, meli_auth, parser as lp_parser
from monitor_nerdopedia import nerdolada_jogos
from monitor_trocas import nerdolada_trocas


class TestLudopediaParser(unittest.TestCase):
    def test_parse_preco_brl(self):
        self.assertEqual(lp_parser.parse_preco_brl("R$\xa069,99"), 69.99)
        self.assertEqual(lp_parser.parse_preco_brl("1.250,00"), 1250.0)
        self.assertIsNone(lp_parser.parse_preco_brl("{{anuncio.vl_venda}}"))
        self.assertIsNone(lp_parser.parse_preco_brl("PlaceHolder"))

    def test_aliases_e_chave_canonica_jogo(self):
        self.assertEqual(
            lp_parser.nome_canonico_jogo("Linez - Sucessos dos Videogames"),
            "Linez: Sucessos do Video Game",
        )
        self.assertEqual(
            lp_parser.nome_canonico_jogo("Ticket to Ride NY"),
            "Ticket to Ride: New York",
        )
        self.assertEqual(
            lp_parser.chave_canonica_jogo("Palácios de Carrara"),
            lp_parser.chave_canonica_jogo("Os Palácios de Carrara"),
        )
        self.assertEqual(
            lp_parser.chave_canonica_jogo("Os Palácios de Carrara"),
            lp_parser.chave_canonica_jogo("Os Palácios de Carrara: Segunda Edição"),
        )
        self.assertEqual(
            lp_parser.nome_canonico_jogo("Mlem"),
            "MLEM: Space Agency",
        )
        self.assertEqual(
            lp_parser.nome_canonico_jogo("Homem Morcego"),
            "Homem-Morcego: O Jogo de Cartas",
        )

    def test_parse_ofertas_api_fallback_leilao(self):
        payload_venda = {
            "jogos": [{"id_jogo": 64409, "nm_jogo": "Rebirth"}],
            "anuncios": [
                {
                    "nm_produto": "Conjunto de bolsas compatível com Rebirth",
                    "fl_venda": 1,
                    "fl_leilao": 0,
                    "vl_venda": 69.9,
                    "condicao": "N",
                    "url": "https://ludopedia.com.br/produto/1/bolsas",
                },
                {
                    "nm_produto": "Rebirth",
                    "fl_venda": 1,
                    "fl_leilao": 1,
                    "vl_venda": 611,
                    "vl_proximo_lance": 550,
                    "condicao": "U",
                    "sub_titulo": "Pouco usado",
                    "url": "https://ludopedia.com.br/produto/458509/rebirth",
                },
            ],
        }
        # Sem incluir_leiloes, ignora leilão e bolsa -> vazio
        self.assertEqual(
            lp_parser.parse_ofertas_api(payload_venda, "Rebirth", "u", debug=False),
            [],
        )
        # Com incluir_leiloes=True, usa vl_proximo_lance (550) do jogo base e ignora bolsa
        ofertas_l = lp_parser.parse_ofertas_api(
            payload_venda, "Rebirth", "u", debug=False, incluir_leiloes=True
        )
        self.assertEqual(len(ofertas_l), 1)
        self.assertEqual(ofertas_l[0].preco, 550.0)
        self.assertIn("[leilão]", ofertas_l[0].subtitulo)

    def test_motivo_rejeicao_jogo_base(self):
        self.assertIsNone(lp_parser.motivo_rejeicao_jogo_base("Wingspan", "Wingspan", ""))
        self.assertIsNone(lp_parser.motivo_rejeicao_jogo_base("Flip 7", "Flip 7 sleevados", ""))
        self.assertIsNone(lp_parser.motivo_rejeicao_jogo_base("Wingspan", "Wingspan (PT-BR)", "Lacrado"))
        self.assertIsNone(lp_parser.motivo_rejeicao_jogo_base("Everdell", "Jogo de Tabuleiro Everdell - Galápagos", ""))
        self.assertIsNone(lp_parser.motivo_rejeicao_jogo_base("Coffee Rush Inverno", "Coffee Rush: Inverno", ""))
        self.assertIsNotNone(lp_parser.motivo_rejeicao_jogo_base("Wingspan", "Wingspan: Europa", ""))
        self.assertIsNotNone(lp_parser.motivo_rejeicao_jogo_base("Wingspan", "Wingspan Pocket", ""))
        self.assertIsNotNone(lp_parser.motivo_rejeicao_jogo_base("Wingspan", "Kit tokens 3D Premium Recursos WINGSPAN", ""))
        self.assertIsNotNone(
            lp_parser.motivo_rejeicao_jogo_base(
                "Brass: Birmingham",
                "Brass: Birmingham",
                "Combo jogos: Brass Birmingham + Cidade Motor",
            )
        )

    def test_eh_anuncio_nao_base_pela_pagina_ignora_carrossel_e_nav(self):
        html_ok = """
        <html>
          <body>
            <header><nav>Expansões | Acessórios | Promocional</nav></header>
            <div id="produto-view">
              <div class="produto-main">
                <h1 class="prod-title">Viva Catrina</h1>
                <p class="descricao">Jogo base em ótimo estado, completo e conferido.</p>
              </div>
              <div class="owl-carousel outros-anuncios">
                <div class="item produto">Carcassonne: Expansão 5</div>
              </div>
            </div>
            <footer>Veja também expansões e sleeves</footer>
          </body>
        </html>
        """
        self.assertIsNone(lp_parser.eh_anuncio_nao_base_pela_pagina(html_ok))

        html_expansao = """
        <html><body><div id="produto-view"><p>Requer o jogo base para jogar.</p></div></body></html>
        """
        self.assertIsNotNone(lp_parser.eh_anuncio_nao_base_pela_pagina(html_expansao))

        html_batalha = """
        <html><body><div id="produto-view">
          <p>Batalha dos Deuses é um jogo onde você usa entidades, acessórios e expansões.</p>
        </div></body></html>
        """
        self.assertIsNone(lp_parser.eh_anuncio_nao_base_pela_pagina(html_batalha))


class TestMultiLojaExtractors(unittest.TestCase):
    def test_parse_radartabuleiro_html(self):
        html = """
        <html><body>
          <h1>Everdell</h1>
          <section class="gp-stores">
            <table>
              <tr><th>Loja</th><th>Pix</th><th>Cartão</th><th>Link</th></tr>
              <tr>
                <td><a class="gp-table__store" href="/lojas/mercado-livre">Mercado Livre</a></td>
                <td>R$ 461,69</td><td>R$ 461,69</td>
                <td><a class="gp-table__go" href="https://meli.la/123">Ir</a></td>
              </tr>
              <tr>
                <td><a class="gp-table__store" href="/lojas/amazon">Amazon.com.br</a></td>
                <td>Preço na loja</td><td></td>
                <td><a class="gp-table__go" href="https://www.amazon.com.br/dp/B09">Ver preço</a></td>
              </tr>
              <tr>
                <td><a class="gp-table__store" href="/lojas/pira-no-boardgame"><span aria-hidden="true" class="store-icon store-icon--letter">P</span> Pira no Board Game</a></td>
                <td>R$ 404,99</td><td>R$ 449,99</td>
                <td><a class="gp-table__go" href="https://www.piranoboardgame.com.br/everdell">Ir</a></td>
              </tr>
            </table>
          </section>
          <p>O menor preço que registramos foi R$ 368,73, em 27 de abr. de 2026.</p>
          <p>0% abaixo da mediana de 90 dias (R$ 420,00).</p>
        </body></html>
        """
        ml, outra, med_90d, min_hist = lojas.parse_radartabuleiro_html(
            html, "https://www.radartabuleiro.com.br/jogo/everdell"
        )
        self.assertIsNotNone(ml)
        self.assertEqual(ml.preco, 461.69)
        self.assertIsNotNone(outra)
        self.assertEqual(outra.loja, "Pira no Board Game")
        self.assertEqual(outra.preco, 404.99)
        self.assertEqual(med_90d, 420.00)
        self.assertEqual(min_hist, 368.73)

    def test_parse_buscape_html_filtra_acessorios_e_categorias_erradas(self):
        html = """
        <div>
          <div data-testid="product-card">
            <a data-testid="product-card::card" href="/suplementos/pre-treino">
              <h2 data-testid="product-card::name">Everdell Suplemento</h2>
              <span>Via Amazon</span>
              <div data-testid="product-card::price">R$ 39,90</div>
            </a>
          </div>
          <div data-testid="product-card">
            <a data-testid="product-card::card" href="/lead?oid=1">
              <h2 data-testid="product-card::name">Galápagos Everdell: Mistwood (Expansão)</h2>
              <span>Amazon</span>
              <div data-testid="product-card::price">R$ 264,09</div>
            </a>
          </div>
          <div data-testid="product-card">
            <a data-testid="product-card::card" href="/dvd/a-ilha-do-tesouro">
              <h2 data-testid="product-card::name">Everdell</h2>
              <span>Via Amazon</span>
              <div data-testid="product-card::price">R$ 75,00</div>
            </a>
          </div>
          <div data-testid="product-card">
            <a data-testid="product-card::card" href="/lead?oid=99">
              <h2 data-testid="product-card::name">Everdell DVD</h2>
              <span>Via Amazon</span>
              <div data-testid="product-card::price">R$ 49,90</div>
            </a>
          </div>
          <div data-testid="product-card">
            <a data-testid="product-card::card" href="/lead?oid=2">
              <h2 data-testid="product-card::name">Jogo de Tabuleiro Everdell - Galápagos</h2>
              <span>Via Amazon</span>
              <div data-testid="product-card::price">R$ 419,90</div>
            </a>
          </div>
        </div>
        """
        amz, ml, outra = lojas.parse_buscape_html(html, "Everdell")
        self.assertIsNotNone(amz)
        self.assertEqual(amz.preco, 419.90)
        self.assertIsNone(ml)
        self.assertIsNone(outra)

    def test_parse_quadradoaocubo_html(self):
        html = """
        <div>
          <div class="q3-card q3-card--prevenda">
            <a href="https://www.quadradoaocubo.com.br/cartas/moustache">
              <div class="q3-card__title">Moustache</div>
              <div class="q3-price"><span class="q3-price__now">R$ 109,00</span></div>
            </a>
          </div>
          <div class="q3-card">
            <a href="https://www.quadradoaocubo.com.br/cartas/moustache-promo">
              <div class="q3-card__title">Moustache Promo</div>
              <div class="q3-price"><span class="q3-price__now">R$ 29,00</span></div>
            </a>
          </div>
          <div class="q3-card q3-card--esgotado">
            <a href="https://www.quadradoaocubo.com.br/cartas/moustache-usado">
              <div class="q3-card__title">Moustache</div>
              <div class="q3-price"><span class="q3-price__now">R$ 50,00</span></div>
            </a>
          </div>
        </div>
        """
        oferta = lojas.parse_quadradoaocubo_html(html, "moustache")
        self.assertIsNotNone(oferta)
        self.assertEqual(oferta.loja, "Quadrado ao Cubo")
        self.assertEqual(oferta.preco, 109.00)
        self.assertEqual(oferta.url, "https://www.quadradoaocubo.com.br/cartas/moustache")

    def test_parse_facilshopping_html(self):
        html = """
        <div>
          <div class="js-item-product">
            <a href="https://www.facilshopping.com.br/produtos/everdell/">
              <div class="js-item-name">Everdell - Galápagos</div>
              <span class="js-price-display">R$ 399,90</span>
            </a>
          </div>
          <div class="js-item-product">
            <a href="https://www.facilshopping.com.br/produtos/everdell-esg/">
              <div class="js-item-name">Everdell</div>
              <span class="js-price-display">R$ 199,90</span>
              <span>Sem estoque</span>
            </a>
          </div>
        </div>
        """
        oferta = lojas.parse_facilshopping_html(html, "Everdell")
        self.assertIsNotNone(oferta)
        self.assertEqual(oferta.loja, "Fácil Shopping")
        self.assertEqual(oferta.preco, 399.90)

    def test_parse_serpapi_shopping_json(self):
        payload = {
            "shopping_results": [
                {
                    "title": "Kit de Sleeve para Feed the Kraken",
                    "extracted_price": 32.11,
                    "source": "Bucaneiros Jogos",
                    "link": "https://ex/sleeve",
                },
                {
                    "title": "Feed The Kraken Essential Edition",
                    "extracted_price": 859.92,
                    "source": "Desertcart.ae",
                    "link": "https://ex/desertcart",
                },
                {
                    "title": "Outset Media Feed The Kraken Essential Edition",
                    "extracted_price": 518.78,
                    "source": "Mercado Livre",
                    "product_link": "https://ex/ml",
                },
                {
                    "title": "Jogo de tabuleiro Pegasus Spiele Feed the Kraken",
                    "extracted_price": 719.00,
                    "source": "Quadrado ao Cubo",
                    "product_link": "https://ex/q3",
                },
            ]
        }
        amz, ml, outra = lojas.parse_serpapi_shopping_json(payload, "Feed the Kraken")
        self.assertIsNone(amz)
        self.assertIsNotNone(ml)
        self.assertEqual(ml.loja, "Mercado Livre")
        self.assertEqual(ml.preco, 518.78)
        self.assertIsNotNone(outra)
        self.assertEqual(outra.loja, "Quadrado ao Cubo")
        self.assertEqual(outra.preco, 719.00)

    def test_parse_mesadorudi_html(self):
        html = """
        <html><body>
          <h1>Everdell</h1>
          <p>média R$ 432,16</p>
          <div class="caixa-amazon">
            <div class="caixa-amazon-preco"><b>R$ 28,99</b><s>R$ 499,99</s></div>
            <a href="/ir/bogus?de=/everdell">Comprar na Amazon</a>
          </div>
          <table>
            <tr class="melhor">
              <td><div class="c-loja"><span class="loja-chip">Board Game Barato</span></div></td>
              <td class="c-preco">R$ 404,99<small>no PIX · R$ 449,99 no cartão</small></td>
              <td class="c-ir"><a href="/ir/36657?de=/everdell">Ir à loja</a></td>
            </tr>
            <tr>
              <td><div class="c-loja"><span class="loja-chip">Mercado Livre</span></div></td>
              <td class="c-preco">R$ 525,99</td>
              <td class="c-ir"><a href="/ir/60862?de=/everdell">Ir à loja</a></td>
            </tr>
          </table>
          <details>
            <summary>Esgotados, usados e caixa amassada (1)</summary>
            <table>
              <tr>
                <td><div class="c-loja"><span class="loja-chip">Loja Esgotada</span></div></td>
                <td class="c-preco">R$ 299,00</td>
                <td class="c-ir"><a href="/ir/999?de=/everdell">Ir à loja</a></td>
              </tr>
            </table>
          </details>
        </body></html>
        """
        amz, ml, outra, media = lojas.parse_mesadorudi_html(html, "https://mesadorudi.com.br/everdell")
        self.assertIsNone(amz)  # R$ 28,99 < 30% da média (R$ 432,16) -> descartado!
        self.assertIsNotNone(ml)
        self.assertEqual(ml.loja, "Mercado Livre")
        self.assertEqual(ml.preco, 525.99)
        self.assertEqual(ml.url, "https://mesadorudi.com.br/ir/60862?de=/everdell")
        self.assertIsNotNone(outra)
        self.assertEqual(outra.loja, "Board Game Barato")
        self.assertEqual(outra.preco, 404.99)
        self.assertEqual(media, 432.16)

    def test_parse_ofertas_mercadolivre_api(self):
        payload = {
            "results": [
                {
                    "title": "Expansão Everdell: Spirecrest",
                    "price": 199.90,
                    "condition": "new",
                    "permalink": "https://mercadolivre.com.br/exp",
                },
                {
                    "title": "Jogo de Tabuleiro Everdell - Galápagos",
                    "price": 459.90,
                    "condition": "new",
                    "permalink": "https://mercadolivre.com.br/base",
                },
            ]
        }
        oferta = lojas.parse_ofertas_mercadolivre_api(payload, "Everdell")
        self.assertIsNotNone(oferta)
        self.assertEqual(oferta.loja, "Mercado Livre")
        self.assertEqual(oferta.preco, 459.90)
        self.assertEqual(oferta.condicao, "novo")
        self.assertEqual(oferta.url, "https://mercadolivre.com.br/base")

    def test_consultar_todas_lojas_faz_fallback_em_429_ludopedia(self):
        import requests

        lojas.resetar_cooldown_ludopedia()
        resp_429 = mock.Mock()
        resp_429.status_code = 429
        resp_429.headers = {"Retry-After": "10"}
        err_429 = requests.HTTPError("429 Too Many Requests", response=resp_429)

        oferta_q3 = lojas.OfertaLoja(
            loja="Quadrado ao Cubo",
            preco=109.0,
            condicao="novo",
            titulo="Moustache",
            url="https://www.quadradoaocubo.com.br/cartas/moustache",
        )
        with mock.patch.object(lojas, "LUDOPEDIA_ACCESS_TOKEN", "fake"), \
             mock.patch.object(lojas, "consultar_ludopedia_api", side_effect=err_429), \
             mock.patch.object(lojas, "consultar_buscape", return_value=(None, None, None)), \
             mock.patch.object(lojas, "consultar_quadradoaocubo", return_value=oferta_q3):
            res = lojas.consultar_todas_lojas_jogo(requests.Session(), "moustache")
        lojas.resetar_cooldown_ludopedia()

        self.assertTrue(res.ludopedia_indisponivel)
        self.assertIsNone(res.ludopedia)
        self.assertIsNotNone(res.outras_lojas)
        self.assertEqual(res.outras_lojas.loja, "Quadrado ao Cubo")
        self.assertEqual(res.outras_lojas.preco, 109.0)

    def test_aguardar_slot_ludopedia_sem_unbound_local(self):
        lojas.resetar_cooldown_ludopedia()
        with mock.patch.object(lojas, "LUDOPEDIA_MIN_INTERVAL_SEGUNDOS", 0.0), \
             mock.patch.object(lojas.time, "sleep", return_value=None):
            lojas._aguardar_slot_ludopedia()
            lojas._aguardar_slot_ludopedia()
        lojas.resetar_cooldown_ludopedia()


class TestColecaoECache(unittest.TestCase):
    def test_atualizar_e_carregar_colecao_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "colecao.csv"
            with mock.patch.object(
                colecao,
                "buscar_lista_colecao_api",
                side_effect=[
                    [{"id_jogo": 1, "nm_jogo": "Flip 7", "tp_jogo": "b", "fl_tem": 1, "link": "u1"}],
                    [{"id_jogo": 2, "nm_jogo": "Pessoa", "tp_jogo": "b", "fl_favorito": 1, "link": "u2"}],
                    [{"id_jogo": 3, "nm_jogo": "Harmonies", "tp_jogo": "b", "fl_quer": 1, "link": "u3"}],
                ],
            ):
                itens, tenho, fav = colecao.atualizar_colecao_ludopedia(
                    caminho_csv=csv_path, access_token="fake-token"
                )
            self.assertEqual(len(itens), 3)
            self.assertEqual(tenho, {"flip 7"})
            self.assertEqual(fav, {"pessoa"})

            itens2, tenho2, fav2 = colecao.carregar_colecao_csv(csv_path)
            self.assertEqual(len(itens2), 3)
            self.assertEqual(tenho2, {"flip 7"})
            self.assertEqual(fav2, {"pessoa"})
            self.assertEqual(colecao.carregar_chaves_desejos(csv_path), {"harmonies"})

    def test_salvar_csv_guarda_preco_anterior_e_preserva_erros(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "precos_lojas.csv"
            antigo = (datetime.now().astimezone() - timedelta(hours=30)).isoformat(timespec="seconds")
            with csv_path.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=coletor.CAMPOS_CSV)
                w.writeheader()
                w.writerow(
                    {
                        "jogo": "Everdell",
                        "preco": "450.00",
                        "condicao": "novo",
                        "titulo_anuncio": "Everdell",
                        "subtitulo": "",
                        "url": "u1",
                        "atualizado_em": antigo,
                        "loja_menor_preco": "Amazon",
                    }
                )

            _, _, anteriores = coletor.filtrar_jogos_para_atualizar(
                [{"nome": "Everdell", "url": None}], csv_path, horas_minimas=24.0
            )
            nova = coletor.Oferta(
                jogo="Everdell",
                preco=350.00,
                condicao="novo",
                titulo_anuncio="Everdell",
                subtitulo="",
                url="u2",
                loja_menor_preco="Board Game Barato",
            )
            coletor.salvar_csv([nova], csv_path, registros_anteriores=anteriores, jogos_consultados_nomes=["Everdell"])
            linhas = coletor.carregar_registros_csv(csv_path)
            self.assertEqual(len(linhas), 1)
            self.assertEqual(linhas[0]["preco"], "350.0")
            self.assertEqual(linhas[0]["preco_anterior_brl"], "450.00")
            self.assertFalse(csv_path.with_suffix(".csv.tmp").exists())

            # Cache negativo: jogo consultado sem oferta entra no cache e é pulado na janela 24h
            coletor.salvar_csv([], csv_path, registros_anteriores=linhas, jogos_consultados_nomes=["Jogo Sem Estoque"])
            pendentes, recentes, _ = coletor.filtrar_jogos_para_atualizar(
                [{"nome": "Jogo Sem Estoque", "url": None}], csv_path, horas_minimas=24.0
            )
            self.assertEqual(pendentes, [])
            self.assertIn("jogo sem estoque", recentes)
            # Com horas_minimas=0 (--force), volta a ser consultado
            pendentes_force, _, _ = coletor.filtrar_jogos_para_atualizar(
                [{"nome": "Jogo Sem Estoque", "url": None}], csv_path, horas_minimas=0.0
            )
            self.assertEqual(len(pendentes_force), 1)

            # Orçamento escalonado (max_jogos): preserva 100% dos prioritários (rank <= 2) e limita catálogo
            jogos_lote = [
                {"nome": "TrocaA", "url": None},
                {"nome": "CaixaB", "url": None},
                {"nome": "Cat1", "url": None},
                {"nome": "Cat2", "url": None},
                {"nome": "Cat3", "url": None},
            ]
            pend_lote, _, _ = coletor.filtrar_jogos_para_atualizar(
                jogos_lote,
                csv_path,
                horas_minimas=24.0,
                prioridades={"TrocaA": 0, "CaixaB": 2},
                max_jogos=3,
            )
            self.assertEqual([j["nome"] for j in pend_lote], ["TrocaA", "CaixaB", "Cat1"])

    def test_ludopedia_aimd_e_fallback_leilao_seletivo(self):
        lojas.resetar_cooldown_ludopedia()
        self.assertEqual(lojas._ludopedia_intervalo_atual, lojas.LUDOPEDIA_MIN_INTERVAL_SEGUNDOS)

        # 429 aumenta intervalo multiplicativamente (x1.5)
        lojas._registrar_cooldown_ludopedia()
        self.assertAlmostEqual(
            lojas._ludopedia_intervalo_atual,
            round(lojas.LUDOPEDIA_MIN_INTERVAL_SEGUNDOS * 1.5, 3),
            places=3,
        )

        # 25 sucessos consecutivos reduzem gradualmente (-0.05s)
        intervalo_pos_429 = lojas._ludopedia_intervalo_atual
        for _ in range(25):
            lojas._registrar_sucesso_ludopedia()
        self.assertAlmostEqual(
            lojas._ludopedia_intervalo_atual,
            round(intervalo_pos_429 - 0.05, 3),
            places=3,
        )
        lojas.resetar_cooldown_ludopedia()

        # Fallback de leilão seletivo: quando permitir_fallback_leilao=False e sem id_jogo, faz só 1 chamada
        fake_resp = mock.Mock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {"jogos": [], "anuncios": []}
        with mock.patch.object(lojas, "_get_ludopedia_com_retry", return_value=fake_resp) as get_mock:
            res_sem = lojas.consultar_ludopedia_api(
                mock.MagicMock(),
                "Jogo Inexistente",
                access_token="tok",
                debug=False,
                permitir_fallback_leilao=False,
            )
            self.assertIsNone(res_sem)
            self.assertEqual(get_mock.call_count, 1)

            # Com permitir_fallback_leilao=True, tenta o fallback tp_anuncio=L (2 chamadas)
            res_com = lojas.consultar_ludopedia_api(
                mock.MagicMock(),
                "Jogo Inexistente",
                access_token="tok",
                debug=False,
                permitir_fallback_leilao=True,
            )
            self.assertIsNone(res_com)
            self.assertEqual(get_mock.call_count, 3)

    def test_buscar_ofertas_multi_loja_api_paralelo(self):
        jogos = [
            {"nome": "Everdell", "url": None},
            {"nome": "Wingspan", "url": None},
            {"nome": "ErroSimulado", "url": None},
        ]

        def _fake_consultar(session, nome, **kwargs):
            if nome == "ErroSimulado":
                raise RuntimeError("falha de rede simulada")
            return lojas.ResultadoMultiLoja(
                jogo=nome,
                amazon=lojas.OfertaLoja(
                    loja="Amazon",
                    preco=100.0,
                    condicao="novo",
                    titulo=nome,
                    url="https://amazon.com.br/x",
                ),
            )

        with mock.patch.object(coletor, "consultar_todas_lojas_jogo", side_effect=_fake_consultar), \
             mock.patch.object(coletor, "dormir_entre_requisicoes", return_value=None):
            resultados, erros = coletor.buscar_ofertas_multi_loja_api(
                jogos, consultar_varejo=False, max_workers=3
            )

        self.assertEqual(erros, {"ErroSimulado"})
        self.assertEqual(set(resultados.keys()), {"Everdell", "Wingspan"})
        self.assertEqual(resultados["Everdell"][0].preco, 100.0)

    def test_ordenar_jogos_por_prioridade_e_antiguidade(self):
        jogos = [
            {"nome": "Recente", "url": None},
            {"nome": "Antigo", "url": None},
            {"nome": "Nunca", "url": None},
            {"nome": "Desejo1", "url": None},
            {"nome": "Caixa1", "url": None},
            {"nome": "Leilao1", "url": None},
            {"nome": "Troca1", "url": None},
        ]
        registros = [
            {"jogo": "Recente", "atualizado_em": "2026-12-22T20:00:00-03:00"},
            {"jogo": "Antigo", "atualizado_em": "2026-12-01T10:00:00-03:00"},
        ]
        prioridades = {
            "Troca1": 0,
            "Leilao1": 1,
            "Caixa1": 2,
            "Desejo1": 3,
        }
        ordenados = coletor.ordenar_jogos_por_prioridade(
            jogos, registros, prioridades=prioridades
        )
        self.assertEqual(
            [j["nome"] for j in ordenados],
            ["Troca1", "Leilao1", "Caixa1", "Desejo1", "Nunca", "Antigo", "Recente"],
        )


class TestComparadorUnificado(unittest.TestCase):
    def test_comparacao_unificada_filtra_tenho_e_favoritos_e_alerta_24h(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trocas_csv = tmp_path / "trocas.csv"
            leiloes_csv = tmp_path / "leiloes.csv"
            precos_csv = tmp_path / "precos_lojas.csv"
            colecao_csv = tmp_path / "colecao.csv"
            saida_csv = tmp_path / "comparacao_unificada.csv"

            with colecao_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=colecao.CAMPOS_COLECAO_CSV)
                w.writeheader()
                w.writerow({"id_jogo": "1", "nome": "Flip 7", "tp_jogo": "b", "tenho": "sim", "favorito": "nao", "desejo": "sim", "link": ""})
                w.writerow({"id_jogo": "2", "nome": "Pessoa", "tp_jogo": "b", "tenho": "nao", "favorito": "sim", "desejo": "nao", "link": ""})
                w.writerow({"id_jogo": "3", "nome": "Trio", "tp_jogo": "b", "tenho": "nao", "favorito": "nao", "desejo": "sim", "link": ""})
                w.writerow({"id_jogo": "4", "nome": "Ouch!", "tp_jogo": "b", "tenho": "nao", "favorito": "nao", "desejo": "sim", "link": ""})

            with trocas_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["jogo", "valor_nerdoletas", "vendedor", "status", "url"])
                w.writeheader()
                w.writerow({"jogo": "Flip 7", "valor_nerdoletas": "200", "vendedor": "V1", "status": "ativo", "url": "t0"})
                w.writerow({"jogo": "Pessoa", "valor_nerdoletas": "300", "vendedor": "V2", "status": "ativo", "url": "t1"})
                w.writerow({"jogo": "Trio", "valor_nerdoletas": "200", "vendedor": "V3", "status": "ativo", "url": "t2"})

            agora = datetime(2026, 12, 22, 20, 0, 0)
            with leiloes_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=nerdolada_leiloes.CAMPOS_CSV_LEILOES)
                w.writeheader()
                # Leilão dentro das 24h com taxa ótima -> deve alertar NERDOLETAS
                w.writerow({"jogo": "Ouch!", "lance_nerdoletas": "50", "lances": "3", "condicao": "novo", "expira_em": "2026-12-23T12:00:00", "status": "ativo", "url": "l1"})
                # Leilão > 24h com taxa ótima -> NÃO deve alertar NERDOLETAS
                w.writerow({"jogo": "Everdell", "lance_nerdoletas": "100", "lances": "2", "condicao": "novo", "expira_em": "2026-12-25T12:00:00", "status": "ativo", "url": "l2"})

            with precos_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=coletor.CAMPOS_CSV)
                w.writeheader()
                w.writerow({"jogo": "Pessoa", "preco": "150.00", "condicao": "novo", "titulo_anuncio": "Pessoa", "subtitulo": "", "url": "u1", "atualizado_em": "2026-12-22T19:00:00", "loja_menor_preco": "Amazon", "mediana_90d_brl": "220.00"})
                w.writerow({"jogo": "Trio", "preco": "45.00", "condicao": "usado", "titulo_anuncio": "Trio", "subtitulo": "", "url": "u2", "atualizado_em": "2026-12-22T19:00:00", "loja_menor_preco": "Ludopedia"})
                w.writerow({"jogo": "Ouch!", "preco": "44.00", "condicao": "novo", "titulo_anuncio": "Ouch!", "subtitulo": "", "url": "u3", "atualizado_em": "2026-12-22T19:00:00", "loja_menor_preco": "Ludopedia", "mediana_90d_brl": "65.00"})
                w.writerow({"jogo": "Everdell", "preco": "380.00", "condicao": "novo", "titulo_anuncio": "Everdell", "subtitulo": "", "url": "u4", "atualizado_em": "2026-12-22T19:00:00", "loja_menor_preco": "Amazon"})

            resumo = comparador.gerar_comparacao_unificada(
                caminho_trocas=trocas_csv,
                caminho_leiloes=leiloes_csv,
                caminho_precos=precos_csv,
                caminho_colecao=colecao_csv,
                caminho_saida=saida_csv,
                agora=agora,
            )

            jogos_saida = {r["jogo"]: r for r in resumo["linhas"]}
            self.assertNotIn("Flip 7", jogos_saida)   # filtrado por Tenho
            self.assertNotIn("Pessoa", jogos_saida)   # filtrado por Favoritos
            self.assertEqual(resumo["filtrados_colecao"], 2)
            self.assertEqual(jogos_saida["Ouch!"]["origem"], "leilao")
            self.assertEqual(jogos_saida["Ouch!"]["alerta_barato"], "REAIS+NERDOLETAS")
            self.assertEqual(jogos_saida["Everdell"]["alerta_barato"], "")
            self.assertEqual(resumo["total_desejos"], 3)
            desejos_tipos = [(d["tipo"], d["jogo"]) for d in resumo["oportunidades_desejos"]]
            self.assertEqual(
                desejos_tipos,
                [("leilao", "Ouch!"), ("troca", "Trio"), ("preco_bom", "Ouch!")],
            )
            self.assertFalse(saida_csv.exists())

            # Com incluir_colecao=True ambos voltam marcados na_colecao='sim'
            resumo_com_col = comparador.gerar_comparacao_unificada(
                caminho_trocas=trocas_csv,
                caminho_leiloes=leiloes_csv,
                caminho_precos=precos_csv,
                caminho_colecao=colecao_csv,
                caminho_saida=saida_csv,
                incluir_colecao=True,
                agora=agora,
            )
            jogos_todos = {r["jogo"]: r for r in resumo_com_col["linhas"]}
            self.assertEqual(jogos_todos["Pessoa"]["na_colecao"], "sim")
            self.assertEqual(jogos_todos["Pessoa"]["favorito"], "sim")


class TestNerdoladaScrapers(unittest.TestCase):
    def test_parse_nerdoletas_e_trocas(self):
        self.assertEqual(nerdolada_trocas.parse_nerdoletas("Wingspan 🪙 1500"), 1500)
        html = """
        <div>
          <a href="/mercado-de-trocas/101"><span class="vendedor">👤 João</span><h3 class="titulo">Everdell</h3><span>🪙 1500</span></a>
          <a href="/mercado-de-trocas/102"><span class="vendedor">👤 Maria</span><h3 class="titulo">Wingspan</h3><span>(Cancelado) 🪙 1200</span></a>
        </div>
        """
        anuncios = nerdolada_trocas.parse_anuncios_html(html)
        self.assertEqual(len(anuncios), 1)
        self.assertEqual(anuncios[0].jogo, "Everdell")

    def test_parse_leiloes_html_ordena_por_expiracao(self):
        html = """
        <div>
          <div class="leilao-card" data-fim="2026-12-24T22:00:00">
            <a href="/leiloes/dobro-5"><div class="leilao-card-condicao">Novo</div><h4>Dobro</h4><div>Lance inicial: 🪙 10</div><div class="leilao-countdown" data-fim="2026-12-24T22:00:00">--</div></a>
          </div>
          <div class="leilao-card" data-fim="2026-12-23T22:00:00">
            <a href="/leiloes/ouch"><div class="leilao-card-condicao">Novo</div><h4>Ouch!</h4><div>🪙 100</div><div>4 lance(s)</div><div class="leilao-countdown" data-fim="2026-12-23T22:00:00">--</div></a>
          </div>
        </div>
        """
        ativos = nerdolada_leiloes.parse_leiloes_html(html, agora=datetime(2026, 12, 22, 20, 0, 0))
        self.assertEqual([a.jogo for a in ativos], ["Ouch!", "Dobro"])


class TestPainelHtml(unittest.TestCase):
    def test_montar_e_gerar_painel_html_secoes_fechadas_e_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            saida_html = Path(tmp) / "index.html"
            resumo = {
                "total_colecao": 35,
                "filtrados_colecao": 18,
                "mediana_brl_nl": 0.2447,
                "alertas_reais": [
                    {
                        "jogo": "Wingspan",
                        "preco": 399.36,
                        "loja": "Tubaleria",
                        "motivos": ["-42% vs coleta anterior"],
                        "url": "https://tubaleria.store/wingspan",
                    }
                ],
                "alertas_nerdoletas": [
                    {
                        "origem": "troca",
                        "jogo": "Scout",
                        "valor_nerdoletas": 200,
                        "menor_preco_brl": "88.50",
                        "loja_menor_preco": "Ludopedia",
                        "horas_restantes": "",
                        "brl_por_nerdoleta": "0.4425",
                        "nerdoletas_por_brl": "2.2599",
                        "motivo_alerta": "R$ 0.44/NL (+81% vs mediana)",
                        "url_nerdolada": "https://www.nerdolada.com.br/mercado-de-trocas/732",
                    }
                ],
                "linhas": [
                    {
                        "origem": "troca",
                        "jogo": "Scout",
                        "valor_nerdoletas": 200,
                        "horas_restantes": "",
                        "menor_preco_brl": "88.50",
                        "loja_menor_preco": "Ludopedia",
                        "brl_por_nerdoleta": "0.4425",
                    },
                    {
                        "origem": "troca",
                        "jogo": "Jogo Sem Preco",
                        "valor_nerdoletas": 100,
                        "horas_restantes": "",
                        "menor_preco_brl": "",
                        "loja_menor_preco": "",
                        "brl_por_nerdoleta": "",
                    },
                ],
                "total_jogos_monitorados": 100,
                "total_jogos_com_preco": 60,
                "desejos_avaliados": [
                    {"jogo": "Scout", "tem_preco": True},
                    {"jogo": "Desejo Sem Preco", "tem_preco": False},
                ],
                "analise_ia": {"fonte": "Análise automática", "pontos": ["Resumo ok."], "usou_llm": False},
            }

            gerado = painel_html.gerar_painel_html(resumo, caminho_saida=saida_html)
            self.assertTrue(gerado.exists())
            self.assertFalse(saida_html.with_suffix(".html.tmp").exists())
            corpo_html = gerado.read_text(encoding="utf-8")

            # Todas as seções retráteis vêm fechadas por padrão
            self.assertEqual(corpo_html.count("<details class='accordion'"), 6)
            self.assertNotIn("<details class='accordion' open", corpo_html)
            # Botão de refresh e integração com GitHub Actions
            self.assertIn('id="updated-at" datetime="', corpo_html)
            self.assertIn("id=\"btn-refresh\"", corpo_html)
            self.assertIn("dispatches", corpo_html)
            self.assertIn("Wingspan", corpo_html)
            self.assertIn("Scout", corpo_html)
            self.assertIn("2,26 NL/R$", corpo_html)
            self.assertIn("4,09 NL", corpo_html)
            self.assertIn("Ref. (R$ 1)", corpo_html)
            self.assertIn("Prioritários sem preço", corpo_html)
            self.assertIn("2/3", corpo_html)
            self.assertIn("60/100", corpo_html)
            self.assertIn("Jogo Sem Preco", corpo_html)
            self.assertIn("Desejo Sem Preco", corpo_html)
            self.assertIn("Análise por IA", corpo_html)
            self.assertNotIn("comparacao_unificada.csv", corpo_html)

            # Modo refresh anônimo via Cloudflare Worker (oculta botão de config de token)
            html_anon = painel_html.montar_painel_html(
                resumo,
                refresh_webhook_url="https://boardgames-refresh.example.workers.dev/",
            )
            self.assertIn(
                'const WEBHOOK_URL = "https://boardgames-refresh.example.workers.dev";',
                html_anon,
            )
            self.assertNotIn('id="btn-config-token"', html_anon)

    def test_secao_reais_oculta_extras_alem_do_top_10_com_botao_mostrar_todos(self):
        alertas = [
            {
                "jogo": f"Jogo {i:02d}",
                "preco": 50.0 + i,
                "loja": "Ludopedia",
                "motivos": [f"-{50 - i}% vs mediana 90d (R$ 100.00)"],
                "url": f"https://ex/{i}",
            }
            for i in range(15)
        ]
        resumo = {
            "total_colecao": 10,
            "filtrados_colecao": 0,
            "alertas_reais": alertas,
            "alertas_nerdoletas": [],
            "linhas": [],
        }
        corpo_html = painel_html.montar_painel_html(resumo)
        self.assertIn("Muito barato em Reais (15)", corpo_html)
        self.assertIn("Mostrar todos (15)", corpo_html)
        self.assertIn("Jogo 00", corpo_html)
        self.assertIn("extra-reais hidden", corpo_html)

    def test_painel_exibe_secao_lista_de_desejos(self):
        resumo = {
            "total_colecao": 35,
            "filtrados_colecao": 10,
            "mediana_brl_nl": 0.25,
            "alertas_reais": [],
            "alertas_nerdoletas": [],
            "oportunidades_desejos": [
                {
                    "tipo": "leilao",
                    "jogo": "Harmonies",
                    "valor_nerdoletas": 300,
                    "horas_restantes": "10.5",
                    "menor_preco_brl": "250.00",
                    "loja_menor_preco": "Ludopedia",
                    "brl_por_nerdoleta": "0.8333",
                    "nerdoletas_por_brl": "1.2000",
                    "alerta_barato": "NERDOLETAS",
                    "motivo_alerta": "",
                    "url_nerdolada": "https://www.nerdolada.com.br/leiloes/harmonies",
                    "url_menor_preco": "https://ludopedia.com.br/jogo/harmonies",
                },
                {
                    "tipo": "troca",
                    "jogo": "Azul Mini",
                    "valor_nerdoletas": 456,
                    "horas_restantes": "",
                    "menor_preco_brl": "97.99",
                    "loja_menor_preco": "Ludopedia",
                    "brl_por_nerdoleta": "0.2149",
                    "nerdoletas_por_brl": "4.6535",
                    "alerta_barato": "REAIS",
                    "motivo_alerta": "-32% vs mediana 90d (R$ 143.91)",
                    "url_nerdolada": "https://www.nerdolada.com.br/mercado-de-trocas/999",
                    "url_menor_preco": "https://ludopedia.com.br/jogo/azul-mini",
                },
                {
                    "tipo": "preco_bom",
                    "jogo": "Kariba",
                    "valor_nerdoletas": "",
                    "horas_restantes": "",
                    "menor_preco_brl": "59.90",
                    "loja_menor_preco": "Ludopedia",
                    "brl_por_nerdoleta": "",
                    "nerdoletas_por_brl": "",
                    "alerta_barato": "REAIS",
                    "motivo_alerta": "-30% vs mediana 90d (R$ 85.00)",
                    "url_nerdolada": "",
                    "url_menor_preco": "https://ludopedia.com.br/jogo/kariba",
                },
            ],
            "linhas": [],
        }
        corpo_html = painel_html.montar_painel_html(resumo)
        self.assertIn("Lista de Desejos (3)", corpo_html)
        self.assertIn("Harmonies", corpo_html)
        self.assertIn("Azul Mini", corpo_html)
        self.assertIn("Kariba", corpo_html)
        self.assertIn("LEILÃO", corpo_html)
        self.assertIn("BARATO EM NL", corpo_html)
        self.assertIn("MELHOR EM R$", corpo_html)
        self.assertIn("PREÇO BOM", corpo_html)
        self.assertIn("Expira em 10h30", corpo_html)

    def test_serpapi_bloqueia_digitais_e_locadoras(self):
        payload = {
            "shopping_results": [
                {"title": "Small World Steam Key", "extracted_price": 1.53, "source": "Gamivo", "link": "https://ex/1"},
                {"title": "Meadow", "extracted_price": 5.35, "source": "Nuuvem", "link": "https://ex/2"},
                {"title": "Seasons", "extracted_price": 7.00, "source": "Hype Games", "link": "https://ex/3"},
                {"title": "Dungeon Lords", "extracted_price": 6.99, "source": "xbox.com", "link": "https://ex/4"},
                {"title": "Istanbul", "extracted_price": 10.00, "source": "Home VR - Locadora", "link": "https://ex/5"},
                {"title": "Azul - Galápagos", "extracted_price": 219.90, "source": "Amazon.com.br", "link": "https://ex/ok"},
            ]
        }
        amz, ml, outra = lojas.parse_serpapi_shopping_json(payload, "Azul")
        self.assertIsNotNone(amz)
        self.assertEqual(amz.preco, 219.90)
        self.assertIsNone(ml)
        self.assertIsNone(outra)

    def test_bloqueia_moeda_estrangeira_e_envio_exterior(self):
        payload = {
            "shopping_results": [
                {"title": "Azul", "price": "US$ 35.00", "extracted_price": 35.0, "source": "Loja A", "link": "https://loja.com.br/1"},
                {"title": "Azul", "price": "$ 45.00", "extracted_price": 45.0, "source": "Loja B", "link": "https://loja.com.br/2"},
                {"title": "Azul", "price": "€ 29.99", "extracted_price": 29.99, "source": "Loja C", "link": "https://loja.com.br/3"},
                {"title": "Azul", "price": "R$ 150,00", "currency": "USD", "extracted_price": 150.0, "source": "Loja D", "link": "https://loja.com.br/4"},
                {"title": "Azul", "price": "R$ 120,00", "extracted_price": 120.0, "source": "Loja E", "delivery": "Envio internacional", "link": "https://loja.com.br/5"},
                {"title": "Azul", "price": "R$ 110,00", "extracted_price": 110.0, "source": "Shopee", "extensions": ["Compra internacional"], "link": "https://shopee.com.br/6"},
                {"title": "Azul", "price": "R$ 115,00", "extracted_price": 115.0, "source": "BoardGamesNMore", "link": "https://boardgamesnmore.com/azul"},
                {"title": "Azul", "price": "R$ 118,00", "extracted_price": 118.0, "source": "Loja UK", "link": "https://store.co.uk/azul"},
                {"title": "Azul", "price": "R$ 50,00", "extracted_price": 50.0, "source": "ufpb.br", "link": "https://ufpb.br/azul"},
                {"title": "Azul", "price": "R$ 239,90", "currency": "BRL", "extracted_price": 239.90, "source": "Amazon.com.br", "link": "https://amazon.com.br/azul"},
            ]
        }
        amz, ml, outra = lojas.parse_serpapi_shopping_json(payload, "Azul")
        self.assertIsNotNone(amz)
        self.assertEqual(amz.preco, 239.90)
        self.assertIsNone(ml)
        self.assertIsNone(outra)

        # Mercado Livre API: bloqueia moeda != BRL e frete internacional (cbt)
        ml_payload = {
            "results": [
                {"title": "Azul Jogo de Tabuleiro", "price": 50.0, "currency_id": "USD", "condition": "new", "permalink": "https://ml/1"},
                {"title": "Azul Jogo de Tabuleiro", "price": 60.0, "currency_id": "BRL", "condition": "new", "permalink": "https://ml/2", "shipping": {"tags": ["cbt_international"]}},
                {"title": "Azul Jogo de Tabuleiro", "price": 240.0, "currency_id": "BRL", "condition": "new", "permalink": "https://ml/3", "shipping": {"tags": ["self_service_in"]}},
            ]
        }
        oferta_ml = lojas.parse_ofertas_mercadolivre_api(ml_payload, "Azul")
        self.assertIsNotNone(oferta_ml)
        self.assertEqual(oferta_ml.preco, 240.0)

        # Buscapé: bloqueia envio internacional
        html_bs = """
        <div>
          <div data-testid="product-card">
            <a data-testid="product-card::card" href="/lead?oid=1">
              <h2 data-testid="product-card::name">Jogo de Tabuleiro Azul</h2>
              <span>Via Shopee · Compra internacional</span>
              <div data-testid="product-card::price">R$ 89,90</div>
            </a>
          </div>
          <div data-testid="product-card">
            <a data-testid="product-card::card" href="/lead?oid=2">
              <h2 data-testid="product-card::name">Jogo de Tabuleiro Azul</h2>
              <span>Via Amazon</span>
              <div data-testid="product-card::price">R$ 249,90</div>
            </a>
          </div>
        </div>
        """
        amz_b, _, outra_b = lojas.parse_buscape_html(html_bs, "Azul")
        self.assertIsNotNone(amz_b)
        self.assertEqual(amz_b.preco, 249.90)
        self.assertIsNone(outra_b)

    def test_serpapi_exige_palavra_inteira_e_bloqueia_reposicao(self):
        payload_ra = {
            "shopping_results": [
                {
                    "title": "Jogo de Ludo de 16 peças - Um Jogo para toda família",
                    "price": "R$ 43,89",
                    "extracted_price": 43.89,
                    "source": "Shopee",
                    "link": "https://shopee.com.br/ludo",
                },
                {
                    "title": "Rá - Jogo de Tabuleiro - Galápagos",
                    "price": "R$ 249,90",
                    "extracted_price": 249.90,
                    "source": "Amazon.com.br",
                    "link": "https://amazon.com.br/ra",
                },
            ]
        }
        amz_ra, ml_ra, outra_ra = lojas.parse_serpapi_shopping_json(payload_ra, "Rá")
        self.assertIsNone(outra_ra)
        self.assertIsNone(ml_ra)
        self.assertIsNotNone(amz_ra)
        self.assertEqual(amz_ra.preco, 249.90)

        payload_ric = {
            "shopping_results": [
                {
                    "title": "Tabuleiro de Reserva - Ricardo Coração de Leão / RPG",
                    "price": "R$ 18,00",
                    "extracted_price": 18.00,
                    "source": "Shopee",
                    "link": "https://shopee.com.br/reserva",
                },
            ]
        }
        self.assertEqual(
            lojas.parse_serpapi_shopping_json(payload_ric, "Ricardo Coração de Leão"),
            (None, None, None),
        )

    def test_parse_e_consulta_leilao_finalizado_ludopedia(self):
        html_ok = """
        <html><head><title>Terrorscape (R$ 620,00)</title></head><body>
          <div id="produto-view">
            <h1>Terrorscape</h1>
            <div>Leilão Finalizado (26/07 22:00)</div>
            <div>Lance Vencedor: R$ 610,00</div>
          </div>
        </body></html>
        """
        oferta = lojas.parse_ludopedia_leilao_finalizado_html(
            html_ok, "Terrorscape", "https://ludopedia.com.br/produto/391796/terrorscape"
        )
        self.assertIsNotNone(oferta)
        self.assertEqual(oferta.preco, 610.0)
        self.assertEqual(oferta.loja, "Ludopedia (Leilão Finalizado)")
        self.assertEqual(oferta.url, "https://ludopedia.com.br/produto/391796/terrorscape")

        # Rejeita expansão em leilão finalizado
        html_exp = """
        <html><body><h1>Terrorscape: Feral Instincts</h1>
        <div>Leilão Finalizado</div><div>Lance Vencedor: R$ 190,00</div></body></html>
        """
        self.assertIsNone(
            lojas.parse_ludopedia_leilao_finalizado_html(
                html_exp, "Terrorscape", "https://ludopedia.com.br/produto/999/exp"
            )
        )

        # Consulta via SerpApi escolhe o maior id_produto (mais recente)
        lojas.resetar_estado_serpapi()
        resp_serp = mock.Mock()
        resp_serp.status_code = 200
        resp_serp.json.return_value = {
            "organic_results": [
                {"link": "https://ludopedia.com.br/produto/300000/terrorscape"},
                {"link": "https://ludopedia.com.br/produto/391796/terrorscape"},
            ]
        }
        resp_pag = mock.Mock()
        resp_pag.status_code = 200
        resp_pag.text = html_ok
        sess = mock.Mock()
        sess.get.side_effect = [resp_serp, resp_pag]
        res = lojas.consultar_ludopedia_leilao_finalizado(sess, "Terrorscape", api_key="fake")
        self.assertIsNotNone(res)
        self.assertEqual(res.preco, 610.0)
        self.assertEqual(res.url, "https://ludopedia.com.br/produto/391796/terrorscape")

    def test_preco_manual_ultimo_recurso(self):
        from monitor_lojas import precos_manuais

        info = precos_manuais.obter_preco_manual("For the Quest: Caçadores de Monstros")
        self.assertIsNotNone(info)
        self.assertEqual(info["preco"], 150.0)
        self.assertEqual(info["loja"], "Preço manual")

        # Só é usado quando nenhuma loja online retorna oferta
        with mock.patch.object(lojas, "LUDOPEDIA_ACCESS_TOKEN", ""), \
             mock.patch.object(lojas, "SERPAPI_KEY", ""), \
             mock.patch.object(lojas, "consultar_buscape", return_value=(None, None, None)), \
             mock.patch.object(lojas, "consultar_quadradoaocubo", return_value=None), \
             mock.patch.object(lojas, "consultar_facilshopping", return_value=None):
            res = lojas.consultar_todas_lojas_jogo(
                mock.MagicMock(), "For the Quest - Caçadores de Monstros"
            )
        melhor = res.menor_oferta()
        self.assertIsNotNone(melhor)
        self.assertEqual(melhor.preco, 150.0)
        self.assertEqual(melhor.loja, "Preço manual")

        # Quando há oferta real online, a loja online tem prioridade sobre o preço manual
        oferta_real = lojas.OfertaLoja(
            loja="Quadrado ao Cubo", preco=180.0, condicao="novo",
            titulo="For the Quest - Caçadores de Monstros", url="https://ex/real",
        )
        with mock.patch.object(lojas, "LUDOPEDIA_ACCESS_TOKEN", ""), \
             mock.patch.object(lojas, "SERPAPI_KEY", ""), \
             mock.patch.object(lojas, "consultar_buscape", return_value=(None, None, None)), \
             mock.patch.object(lojas, "consultar_quadradoaocubo", return_value=oferta_real), \
             mock.patch.object(lojas, "consultar_facilshopping", return_value=None):
            res_real = lojas.consultar_todas_lojas_jogo(
                mock.MagicMock(), "For the Quest - Caçadores de Monstros"
            )
        self.assertEqual(res_real.menor_oferta().preco, 180.0)
        self.assertEqual(res_real.menor_oferta().loja, "Quadrado ao Cubo")

    def test_avaliar_alerta_reais_bloqueia_desconto_suspeito(self):
        falso_positivo = {
            "menor_preco_brl": 14.00,
            "mediana_90d_brl": 650.00,
            "preco_ludopedia_brl": 650.00,
            "preco_outras_lojas_brl": 14.00,
        }
        self.assertEqual(comparador.avaliar_alerta_reais(falso_positivo), [])

        desconto_baixo_abs = {
            "menor_preco_brl": 19.90,
            "mediana_90d_brl": 130.00,
            "preco_ludopedia_brl": 130.00,
            "preco_outras_lojas_brl": 19.90,
        }
        self.assertEqual(comparador.avaliar_alerta_reais(desconto_baixo_abs), [])

        desconto_legitimo = {
            "menor_preco_brl": 180.00,
            "mediana_90d_brl": 260.00,
            "preco_ludopedia_brl": 250.00,
            "preco_outras_lojas_brl": 180.00,
        }
        motivos = comparador.avaliar_alerta_reais(desconto_legitimo)
        self.assertTrue(any("mediana 90d" in m for m in motivos))
        self.assertTrue(any("2ª loja" in m for m in motivos))


class TestAtualizarTopJogos(unittest.TestCase):
    def test_parse_ranking_html_extrai_apenas_titulos(self):
        html = """
        <div class="media">
          <div class="media-body">
            <h4 class="media-heading"><a href="/jogo/brass-birmingham">Brass: Birmingham</a></h4>
            <div class="rank-info"><a href="/jogo/brass-birmingham">1723</a></div>
          </div>
        </div>
        <div class="media">
          <div class="media-body">
            <h4 class="media-heading"><a href="/jogo/projeto-gaia">Projeto Gaia</a></h4>
          </div>
        </div>
        """
        self.assertEqual(
            atualizar_top_jogos.parse_ranking_html(html),
            ["Brass: Birmingham", "Projeto Gaia"],
        )

    def test_atualizar_jogos_py_sem_remocao(self):
        with tempfile.TemporaryDirectory() as tmp:
            jogos_path = Path(tmp) / "jogos.py"
            jogos_path.write_text(
                'JOGOS = [{"nome": "Meu Jogo Custom", "url": "https://ex.com"}]\n',
                encoding="utf-8",
            )
            lista, adicionados = atualizar_top_jogos.atualizar_jogos_py_sem_remocao(
                ["meu jogo custom", "Brass: Birmingham", "Gloomhaven"],
                caminho_jogos_py=jogos_path,
            )
            self.assertEqual(adicionados, 2)
            self.assertEqual(len(lista), 3)
            self.assertEqual(lista[0], {"nome": "Meu Jogo Custom", "url": "https://ex.com"})
            self.assertIn("Brass: Birmingham", jogos_path.read_text(encoding="utf-8"))


class TestCaixasPremiadas(unittest.TestCase):
    def test_parse_listagem_e_detalhe_caixa(self):
        html_list = """
        <div class="cp-card">
          <a href="/caixas-premiadas/bronze"><div>Caixa Épica</div></a>
          <div class="cp-card-preco">R$ 100</div>
          <div class="cp-card-cupons">1 cupom pro sorteio</div>
          <div>Caixas restantes: 11</div>
          <div class="cp-card-premios"><span>Luthier, Scout, Ouch!</span></div>
        </div>
        """
        lista = nerdolada_caixas.parse_listagem_caixas_html(html_list)
        self.assertEqual(len(lista), 1)
        self.assertEqual(lista[0]["nome"], "Caixa Épica")
        self.assertEqual(lista[0]["preco_brl"], 100.0)
        self.assertEqual(lista[0]["caixas_restantes"], 11)
        self.assertEqual(lista[0]["jogos_preview"], ["Luthier", "Scout", "Ouch!"])

        html_det = """
        <div>
          <div>
            <div class="cp-banner-detalhe"></div>
            <div>
              <div>Caixa Épica</div>
              <div>R$ 100</div>
              <div>1 Cupom para o Sorteio do Terra do Sol</div>
              <div>Caixas restantes: 11</div>
            </div>
          </div>
          <div class="cp-card-premio"><div title="Luthier">Luthier</div></div>
          <div class="cp-card-premio"><div title="Ouch!">Ouch!</div></div>
        </div>
        """
        det = nerdolada_caixas.parse_detalhe_caixa_html(
            html_det, url="https://www.nerdolada.com.br/caixas-premiadas/bronze"
        )
        self.assertEqual(det["jogos"], ["Luthier", "Ouch!"])
        self.assertFalse(det["tem_jogo_extra"])

    def test_avaliar_criterios_caixa_premiada(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            precos_map = {
                "jogo caro": {"jogo": "Jogo Caro", "preco": 300.0, "loja": "Loja A", "url": "u1"},
                "jogo medio": {"jogo": "Jogo Medio", "preco": 80.0, "loja": "Loja B", "url": "u2"},
                "jogo barato": {"jogo": "Jogo Barato", "preco": 30.0, "loja": "Loja C", "url": "u3"},
            }
            caixas = [
                nerdolada_caixas.CaixaPremiada(
                    nome="Boa Sem Barato",
                    slug="boa",
                    url="https://ex/boa",
                    preco_brl=100.0,
                    jogos=["Jogo Caro", "Jogo Medio"],
                    tem_jogo_extra=False,
                ),
                nerdolada_caixas.CaixaPremiada(
                    nome="Ruim Menor Metade",
                    slug="ruim-min",
                    url="https://ex/ruim-min",
                    preco_brl=100.0,
                    jogos=["Jogo Caro", "Jogo Barato"],
                    tem_jogo_extra=False,
                ),
                nerdolada_caixas.CaixaPremiada(
                    nome="Boa Com Extra",
                    slug="boa-extra",
                    url="https://ex/boa-extra",
                    preco_brl=100.0,
                    jogos=["Jogo Caro", "Jogo Barato"],
                    tem_jogo_extra=True,
                ),
                nerdolada_caixas.CaixaPremiada(
                    nome="Ruim Media Baixa",
                    slug="ruim-media",
                    url="https://ex/ruim-media",
                    preco_brl=100.0,
                    jogos=["Jogo Medio"],
                    tem_jogo_extra=True,
                ),
            ]
            res = nerdolada_caixas.avaliar_caixas_premiadas(
                caixas,
                precos_map=precos_map,
                consultar_faltantes=False,
                caminho_csv=tmp_path / "caixas.csv",
                caminho_resumo_csv=tmp_path / "resumo.csv",
            )
            por_slug = {r["slug"]: r for r in res}
            self.assertTrue(por_slug["boa"]["vale_a_pena"])
            self.assertFalse(por_slug["ruim-min"]["vale_a_pena"])
            self.assertFalse(por_slug["boa-extra"]["vale_a_pena"])
            self.assertFalse(por_slug["ruim-media"]["vale_a_pena"])

            corpo_html = painel_html.montar_painel_html({"caixas_premiadas": res})
            self.assertIn("VALE A PENA", corpo_html)
            self.assertIn("NÃO VALE", corpo_html)
            self.assertIn("Ruim Menor Metade", corpo_html)

    def test_retry_429_e_fallback_cache_caixas(self):
        import requests

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            caixas_csv = tmp_path / "nerdolada_caixas.csv"
            resumo_csv = tmp_path / "nerdolada_caixas_resumo.csv"

            # Salva preço anterior de Got Five! para servir de fallback
            with caixas_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=nerdolada_caixas.CAMPOS_CAIXAS_CSV)
                w.writeheader()
                w.writerow(
                    {
                        "caixa": "Caixa Épica",
                        "slug": "bronze",
                        "preco_caixa_brl": "100.00",
                        "jogo": "Got Five!",
                        "preco_jogo_brl": "173.05",
                        "loja": "Ludopedia",
                        "url_jogo": "https://ludopedia/got-five",
                        "abaixo_metade_caixa": "nao",
                        "url_caixa": "https://nerdolada/bronze",
                    }
                )

            resp_429 = mock.Mock()
            resp_429.status_code = 429
            resp_429.headers = {"Retry-After": "1"}
            err_429 = requests.HTTPError("429 Too Many Requests", response=resp_429)

            res_luthier = lojas.ResultadoMultiLoja(
                jogo="Luthier",
                amazon=lojas.OfertaLoja(
                    loja="Ludopedia",
                    preco=572.05,
                    condicao="novo",
                    titulo="Luthier",
                    url="https://ludopedia/luthier",
                ),
            )

            chamadas: dict[str, int] = {"Luthier": 0, "Got Five!": 0}

            def _fake_consulta(sess, nome):
                chamadas[nome] = chamadas.get(nome, 0) + 1
                if nome == "Luthier" and chamadas[nome] == 1:
                    raise err_429
                if nome == "Luthier":
                    return res_luthier
                raise err_429

            caixas = [
                nerdolada_caixas.CaixaPremiada(
                    nome="Caixa Épica",
                    slug="bronze",
                    url="https://nerdolada/bronze",
                    preco_brl=100.0,
                    jogos=["Luthier", "Got Five!", "Jogo Sem Nada"],
                )
            ]

            with mock.patch.object(
                nerdolada_caixas, "consultar_todas_lojas_jogo", side_effect=_fake_consulta
            ), mock.patch.object(nerdolada_caixas.time, "sleep", return_value=None):
                res = nerdolada_caixas.avaliar_caixas_premiadas(
                    caixas,
                    precos_map={},
                    consultar_faltantes=True,
                    caminho_csv=caixas_csv,
                    caminho_resumo_csv=resumo_csv,
                )

            self.assertEqual(chamadas["Luthier"], 2)  # falhou 429 e recuperou no retry
            self.assertEqual(chamadas["Got Five!"], 3)  # esgotou retries e caiu no fallback
            self.assertEqual(res[0]["jogos_com_preco"], 2)
            self.assertEqual(res[0]["jogos_sem_preco"], ["Jogo Sem Nada"])
            precos = {j["jogo"]: j["preco_brl"] for j in res[0]["jogos_detalhe"]}
            self.assertEqual(precos["Luthier"], 572.05)
            self.assertEqual(precos["Got Five!"], 173.05)
            # Jogo sem preço entra apenas na caixa como R$ 0,00
            self.assertEqual(precos["Jogo Sem Nada"], 0.0)
            self.assertEqual(res[0]["menor_jogo"], "Jogo Sem Nada")
            self.assertEqual(res[0]["menor_preco_brl"], 0.0)
            self.assertFalse(res[0]["vale_a_pena"])
            self.assertAlmostEqual(res[0]["media_brl"], (572.05 + 173.05 + 0.0) / 3.0, places=2)

            # E continua aparecendo como sem preço no painel HTML
            html_cx = painel_html.montar_painel_html({"caixas_premiadas": res})
            self.assertIn("Prioritários sem preço", html_cx)
            self.assertIn("1/3", html_cx)
            self.assertIn("Jogo Sem Nada", html_cx)

    def test_sincronizar_jogos_mantem_obrigatorios_mesmo_na_colecao(self):
        with tempfile.TemporaryDirectory() as tmp:
            jogos_path = Path(tmp) / "jogos.py"
            lista, adicionados = comparador.sincronizar_jogos_py(
                ["DC Arena", "Jogo Colecao Ignorado"],
                chaves_colecao={"dc arena", "jogo colecao ignorado"},
                caminho_jogos_py=jogos_path,
                nomes_obrigatorios=["DC Arena"],
            )
            nomes = {j["nome"] for j in lista}
            self.assertEqual(adicionados, 1)
            self.assertIn("DC Arena", nomes)
            self.assertNotIn("Jogo Colecao Ignorado", nomes)

    def test_caixa_converte_premio_em_nerdoletas_para_reais(self):
        self.assertEqual(nerdolada_caixas.parse_premio_nerdoletas("100 Nerdoletas"), 100.0)
        self.assertEqual(nerdolada_caixas.parse_premio_nerdoletas("300 NL"), 300.0)
        self.assertIsNone(nerdolada_caixas.parse_premio_nerdoletas("Everdell Duo"))

        caixa = nerdolada_caixas.CaixaPremiada(
            nome="Luthier",
            slug="custom-luthier",
            url="https://www.nerdolada.com.br/caixas-premiadas/custom-luthier",
            preco_brl=300.0,
            jogos=["Luthier", "300 Nerdoletas"],
        )
        precos_map = {
            "luthier": {"jogo": "Luthier", "preco": 570.0, "loja": "Ludopedia", "url": "https://ex/luthier"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            res = nerdolada_caixas.avaliar_caixas_premiadas(
                [caixa],
                precos_map=precos_map,
                consultar_faltantes=False,
                caminho_csv=Path(tmp) / "c.csv",
                caminho_resumo_csv=Path(tmp) / "r.csv",
                brl_por_nerdoleta=0.31,
            )
        self.assertEqual(res[0]["jogos_com_preco"], 2)
        self.assertEqual(res[0]["jogos_sem_preco"], [])
        precos = {j["jogo"]: j["preco_brl"] for j in res[0]["jogos_detalhe"]}
        self.assertAlmostEqual(precos["300 Nerdoletas"], 93.0, places=2)
        self.assertAlmostEqual(res[0]["media_brl"], (570.0 + 93.0) / 2.0, places=2)
        self.assertEqual(res[0]["menor_jogo"], "300 Nerdoletas")
        self.assertFalse(res[0]["vale_a_pena"])  # 93 < 150 (50% de R$ 300)

    def test_alacarte_escolhe_jogos_mais_valiosos_por_grupo(self):
        html_al = """
        <html><body>
          <div class="cp-banner-detalhe"></div>
          <form id="montar">
            <div><span class="cp-al-cont" data-grupo="Jogos Grandes" data-max="1">0/1</span></div>
            <label><input type="checkbox" data-grupo="Jogos Grandes"><div class="cp-al-box"><div title="Grande Caro">Grande Caro</div></div></label>
            <label><input type="checkbox" data-grupo="Jogos Grandes"><div class="cp-al-box"><div title="Grande Barato">Grande Barato</div></div></label>
            <label><input type="checkbox" data-grupo="Jogos Grandes" data-esgotado="1"><div class="cp-al-box"><div title="Grande Esgotado">Grande Esgotado</div></div></label>
            <div><span class="cp-al-cont" data-grupo="Jogos Pequenos" data-max="1">0/1</span></div>
            <label><input type="checkbox" data-grupo="Jogos Pequenos"><div class="cp-al-box"><div title="Pequeno Ok">Pequeno Ok</div></div></label>
            <label><input type="checkbox" data-grupo="Jogos Pequenos"><div class="cp-al-box"><div title="Pequeno Muito Barato">Pequeno Muito Barato</div></div></label>
          </form>
        </body></html>
        """
        det = nerdolada_caixas.parse_detalhe_caixa_html(
            html_al, url="https://www.nerdolada.com.br/caixas-premiadas/custom-a-la-carte-de-100"
        )
        self.assertEqual(len(det["grupos_alacarte"]), 2)
        self.assertEqual(det["grupos_alacarte"][0]["jogos"], ["Grande Caro", "Grande Barato"])

        caixa = nerdolada_caixas.CaixaPremiada(
            nome="À La Carte de 100",
            slug="custom-a-la-carte-de-100",
            url="https://www.nerdolada.com.br/caixas-premiadas/custom-a-la-carte-de-100",
            preco_brl=100.0,
            jogos=det["jogos"],
            grupos_alacarte=det["grupos_alacarte"],
        )
        precos_map = {
            "grande caro": {"jogo": "Grande Caro", "preco": 500.0, "loja": "L1", "url": "u1"},
            "grande barato": {"jogo": "Grande Barato", "preco": 200.0, "loja": "L2", "url": "u2"},
            "pequeno ok": {"jogo": "Pequeno Ok", "preco": 60.0, "loja": "L3", "url": "u3"},
            "pequeno muito barato": {"jogo": "Pequeno Muito Barato", "preco": 20.0, "loja": "L4", "url": "u4"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            res = nerdolada_caixas.avaliar_caixas_premiadas(
                [caixa],
                precos_map=precos_map,
                consultar_faltantes=False,
                caminho_csv=Path(tmp) / "c.csv",
                caminho_resumo_csv=Path(tmp) / "r.csv",
            )
        self.assertTrue(res[0]["eh_alacarte"])
        self.assertTrue(res[0]["vale_a_pena"])  # média (500+60)/2 = 280 > 100 e menor = 60 >= 50
        self.assertEqual(res[0]["chance_acima_preco_pct"], 50.0)
        self.assertEqual(res[0]["jogos_acima_preco"], 1)
        self.assertEqual(res[0]["menor_jogo"], "Pequeno Ok")
        self.assertEqual(res[0]["maior_jogo"], "Grande Caro")
        corpo_html = painel_html.montar_painel_html({"caixas_premiadas": res})
        self.assertIn("À LA CARTE", corpo_html)
        self.assertIn("Melhor caixa possível", corpo_html)
        self.assertIn("Distribuição de preços", corpo_html)
        self.assertIn("50,0%", corpo_html)
        self.assertIn("Grande Caro", corpo_html)

    def test_analise_ia_heuristica_e_gemini_no_email(self):
        import analise_ia

        resumo = {
            "total_colecao": 20,
            "filtrados_colecao": 5,
            "mediana_brl_nl": 0.31,
            "caixas_premiadas": [
                {
                    "caixa": "Caixa Teste",
                    "preco_caixa_brl": 200.0,
                    "media_brl": 300.0,
                    "chance_acima_preco_pct": 75.0,
                    "jogos_acima_preco": 3,
                    "jogos_base_calculo": 4,
                    "menor_jogo": "Jogo A",
                    "menor_preco_brl": 120.0,
                    "maior_jogo": "Jogo D",
                    "maior_preco_brl": 500.0,
                    "vale_a_pena": True,
                    "jogos_detalhe": [
                        {"jogo": "Jogo A", "preco_brl": 120.0, "loja": "L1"},
                        {"jogo": "Jogo D", "preco_brl": 500.0, "loja": "L2"},
                    ],
                }
            ],
            "alertas_nerdoletas": [],
            "alertas_reais": [],
            "linhas": [],
        }

        # Sem GEMINI_API_KEY -> usa análise heurística
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
            analise_loc = analise_ia.gerar_analise_ia(resumo, api_key="")
        self.assertFalse(analise_loc["usou_llm"])
        self.assertTrue(len(analise_loc["pontos"]) >= 1)
        self.assertIn("Caixa Teste", analise_loc["pontos"][0])

        # Com GEMINI_API_KEY -> chama API do Gemini e renderiza no final do e-mail
        fake_resp = mock.Mock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": "- Caixa Teste apresenta ótimo retorno.\n- Priorize leilões curtos."}
                        ]
                    }
                }
            ]
        }
        fake_sess = mock.Mock()
        fake_sess.post.return_value = fake_resp
        analise_llm = analise_ia.gerar_analise_ia(
            resumo, api_key="fake-gemini-key", modelo="gemini-2.5-flash", session=fake_sess
        )
        self.assertTrue(analise_llm["usou_llm"])
        self.assertEqual(len(analise_llm["pontos"]), 2)

        resumo["analise_ia"] = analise_llm
        corpo_html = painel_html.montar_painel_html(resumo)
        self.assertIn("Análise por IA", corpo_html)
        self.assertIn("Gemini (gemini-2.5-flash)", corpo_html)
        self.assertIn("Caixa Teste apresenta ótimo retorno.", corpo_html)
        self.assertIn("Distribuição de preços (2 jogos)", corpo_html)
        self.assertLess(
            corpo_html.index("Prioritários sem preço"),
            corpo_html.index("Análise por IA"),
        )

        # Contexto enriquecido: ordena R$ por maior % desconto (não menor preço), inclui mediana, À La Carte, taxa NL e outliers
        resumo_ctx = {
            "mediana_brl_nl": 0.30,
            "total_jogos_com_preco": 900,
            "total_jogos_monitorados": 1000,
            "caixas_premiadas": [
                {
                    "caixa": "Caixa Natal",
                    "preco_caixa_brl": 200.0,
                    "media_brl": 310.0,
                    "mediana_brl": 240.0,
                    "chance_acima_preco_pct": 75.0,
                    "jogos_com_preco": 24,
                    "jogos_total": 24,
                    "menor_jogo": "Caper",
                    "menor_preco_brl": 126.0,
                    "maior_jogo": "Deep Regrets",
                    "maior_preco_brl": 782.0,
                    "bonus_extras": "2 Cupons",
                    "eh_alacarte": True,
                    "melhor_selecao": [
                        {"grupo": "Grandes", "max_escolhas": 1, "escolhidos": [{"jogo": "Deep Regrets", "preco_brl": 782.0}]}
                    ],
                    "vale_a_pena": True,
                }
            ],
            "oportunidades_desejos": [
                {
                    "tipo": "leilao",
                    "jogo": "Harmonies",
                    "valor_nerdoletas": 300,
                    "horas_restantes": "3.5",
                    "menor_preco_brl": "250.00",
                    "loja_menor_preco": "Ludopedia",
                    "brl_por_nerdoleta": "0.8333",
                    "motivo_alerta": "+177% vs mediana",
                }
            ],
            "alertas_reais": [
                {"jogo": "Baratinho", "preco": 15.0, "loja": "L1", "motivos": ["-21% vs mediana 90d (R$ 19.00)"]},
                {"jogo": "Galactic Cruise", "preco": 519.87, "loja": "Bravo", "motivos": ["-59% abaixo da 2ª loja (R$ 1282.00)"]},
            ],
        }
        ctx = analise_ia._montar_contexto_prompt(resumo_ctx)
        self.assertIn("mediana=R$ 240,00", ctx)
        self.assertIn("precificados=24/24", ctx)
        self.assertIn("Melhor seleção À La Carte", ctx)
        self.assertIn("taxa=R$0.8333/NL", ctx)
        self.assertIn("expira=3.5h", ctx)
        self.assertIn("OUTLIERS DESTACADOS", ctx)
        self.assertIn("COBERTURA GERAL: 900/1000", ctx)
        self.assertLess(ctx.index("Galactic Cruise"), ctx.index("Baratinho"))

    def test_grafico_caixa_inclui_links_nos_jogos(self):
        resumo = {
            "caixas_premiadas": [
                {
                    "caixa": "Caixa Linkada",
                    "preco_caixa_brl": 150.0,
                    "media_brl": 250.0,
                    "menor_jogo": "MLEM",
                    "menor_preco_brl": 136.0,
                    "maior_jogo": "Rebirth",
                    "maior_preco_brl": 550.0,
                    "vale_a_pena": True,
                    "jogos_detalhe": [
                        {"jogo": "MLEM", "preco_brl": 136.0, "loja": "Ludopedia", "url": "https://ludopedia.com.br/produto/1/mlem"},
                        {"jogo": "Rebirth", "preco_brl": 550.0, "loja": "Ludopedia", "url": "https://ludopedia.com.br/produto/2/rebirth"},
                        {"jogo": "For the Quest", "preco_brl": 150.0, "loja": "Preço manual", "url": ""},
                        {"jogo": "Jogo Desconhecido", "preco_brl": 0.0, "loja": "Sem preço", "url": "", "sem_preco": True},
                    ],
                }
            ]
        }
        corpo_html = painel_html.montar_painel_html(resumo)
        self.assertIn("href='https://ludopedia.com.br/produto/1/mlem'", corpo_html)
        self.assertIn("href='https://ludopedia.com.br/produto/2/rebirth'", corpo_html)
        self.assertIn(">MLEM</a>", corpo_html)
        self.assertNotIn("MLEM*", corpo_html)
        self.assertIn("For the Quest*", corpo_html)
        self.assertIn("Jogo Desconhecido*", corpo_html)
        self.assertIn("Jogos marcados com asterisco não tiveram preço encontrado nas lojas online", corpo_html)

    def test_parse_detalhe_caixa_com_caixa_extra_e_progresso_logado(self):
        html_det = """
        <html><body>
          <div>
            <div class="cp-banner-detalhe"><img src="/banner.png"/></div>
            <div>
              <div>Especial de 200</div>
              <div>R$ 200</div>
              <div>🎟️ 2 Cupons para o Sorteio do Everdell Silverfrost - Semana #12</div>
              <div style="background:linear-gradient(135deg,#2a1250,#16082b);">
                <div>⭐ Comprando 2 caixas dessa (pode ser em compras separadas) você ganha uma <b>CAIXA EXTRA</b> especial com estes jogos:</div>
                <div>
                  <div><img src="/a.jpg"/><div>Clank!: Catacombs</div></div>
                  <div><img src="/b.jpg"/><div>Terra do Sol</div></div>
                  <div><img src="/c.jpg"/><div>Acquire (2023 Edition)</div></div>
                  <div><img src="/d.jpg"/><div>Got Five!</div></div>
                  <div><img src="/e.jpg"/><div>Wingspan Pocket</div></div>
                  <div><img src="/f.jpg"/><div>Emblems</div></div>
                </div>
                <div>Você já tem <b>0 de 2</b> caixas pra próxima caixa extra</div>
              </div>
              <form action="/caixas-premiadas/carrinho/adicionar" method="POST">
                <button type="submit">⚡ Comprar agora</button>
              </form>
            </div>
          </div>
          <div class="cp-card-premio"><div title="Rebirth">Rebirth</div></div>
          <div class="cp-card-premio"><div title="Patchwork">Patchwork</div></div>
        </body></html>
        """
        det = nerdolada_caixas.parse_detalhe_caixa_html(
            html_det, url="https://www.nerdolada.com.br/caixas-premiadas/custom-especial-de-200"
        )
        self.assertEqual(det["nome"], "Especial de 200")
        self.assertEqual(det["preco_brl"], 200.0)
        self.assertTrue(det["tem_jogo_extra"])
        self.assertEqual(det["caixa_extra_qtd_compra"], 2)
        self.assertEqual(det["caixa_extra_qtd_ganha"], 1)
        self.assertFalse(det["caixa_extra_mesmo_pool"])
        self.assertEqual(
            det["jogos_caixa_extra"],
            [
                "Clank!: Catacombs",
                "Terra do Sol",
                "Acquire (2023 Edition)",
                "Got Five!",
                "Wingspan Pocket",
                "Emblems",
            ],
        )
        # Linha de progresso logado não deve entrar como jogo nem poluir bonus_extras
        self.assertNotIn("0 de 2", det["bonus_extras"])

        # Variação sem lista separada -> caixa extra do mesmo catálogo
        html_mesmo_pool = """
        <html><body>
          <div>
            <div class="cp-banner-detalhe"></div>
            <div>
              <div>Caixa Clássica</div>
              <div>R$ 150</div>
              <div>Compre 3 caixas e ganhe 1 caixa extra</div>
            </div>
          </div>
          <div class="cp-card-premio"><div title="Everdell">Everdell</div></div>
        </body></html>
        """
        det_mp = nerdolada_caixas.parse_detalhe_caixa_html(
            html_mesmo_pool, url="https://www.nerdolada.com.br/caixas-premiadas/classica"
        )
        self.assertEqual(det_mp["caixa_extra_qtd_compra"], 3)
        self.assertEqual(det_mp["caixa_extra_qtd_ganha"], 1)
        self.assertEqual(det_mp["jogos_caixa_extra"], [])
        self.assertTrue(det_mp["caixa_extra_mesmo_pool"])

    def test_avaliar_caixa_com_caixa_extra_combo_aprovado_e_reprovado(self):
        precos_map = {
            "jogo caro": {"jogo": "Jogo Caro", "preco": 400.0, "loja": "L1", "url": "https://ex/caro"},
            "jogo piso baixo": {"jogo": "Jogo Piso Baixo", "preco": 80.0, "loja": "L2", "url": "https://ex/baixo"},
            "extra forte": {"jogo": "Extra Forte", "preco": 300.0, "loja": "L3", "url": "https://ex/ef"},
            "extra medio": {"jogo": "Extra Medio", "preco": 100.0, "loja": "L4", "url": "https://ex/em"},
            "extra fraco": {"jogo": "Extra Fraco", "preco": 20.0, "loja": "L5", "url": "https://ex/efr"},
        }
        # Caixa 1: R$ 200, compre 2 -> +1 extra.
        # Avulsa: média 240 > 200, mas menor 80 < 100 -> REPROVA avulsa.
        # Combo 2x (custo 400): média total = 2*240 + 200 = 680 (340/caixa);
        # piso = 2*80 + 100 = 260 >= 200 (50% de 400) -> APROVA no combo!
        cx_combo_ok = nerdolada_caixas.CaixaPremiada(
            nome="Especial 200 Combo OK",
            slug="esp-200-ok",
            url="https://ex/esp-200-ok",
            preco_brl=200.0,
            tem_jogo_extra=True,
            jogos=["Jogo Caro", "Jogo Piso Baixo"],
            caixa_extra_qtd_compra=2,
            caixa_extra_qtd_ganha=1,
            jogos_caixa_extra=["Extra Forte", "Extra Medio"],
        )
        # Caixa 2: R$ 200, compre 2 -> +1 extra com piso muito baixo (2*80 + 20 = 180 < 200) -> REPROVA no combo!
        # Também inclui prêmio em Nerdoletas (100 NL * 0.30 = R$ 30) e jogo sem preço (R$ 0,00) numa 3ª caixa.
        cx_combo_ruim = nerdolada_caixas.CaixaPremiada(
            nome="Especial 200 Piso Baixo",
            slug="esp-200-ruim",
            url="https://ex/esp-200-ruim",
            preco_brl=200.0,
            tem_jogo_extra=True,
            jogos=["Jogo Caro", "Jogo Piso Baixo"],
            caixa_extra_qtd_compra=2,
            caixa_extra_qtd_ganha=1,
            jogos_caixa_extra=["Extra Forte", "Extra Fraco"],
        )
        cx_extra_nl_sem_preco = nerdolada_caixas.CaixaPremiada(
            nome="Especial Extra NL",
            slug="esp-extra-nl",
            url="https://ex/esp-extra-nl",
            preco_brl=100.0,
            tem_jogo_extra=True,
            jogos=["Jogo Caro", "Jogo Piso Baixo"],
            caixa_extra_qtd_compra=2,
            caixa_extra_qtd_ganha=1,
            jogos_caixa_extra=["200 Nerdoletas", "Extra Desconhecido"],
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            caixas_csv = tmp_path / "caixas.csv"
            resumo_csv = tmp_path / "resumo.csv"
            res = nerdolada_caixas.avaliar_caixas_premiadas(
                [cx_combo_ok, cx_combo_ruim, cx_extra_nl_sem_preco],
                precos_map=precos_map,
                consultar_faltantes=False,
                caminho_csv=caixas_csv,
                caminho_resumo_csv=resumo_csv,
                brl_por_nerdoleta=0.30,
            )
            por_slug = {r["slug"]: r for r in res}

            r_ok = por_slug["esp-200-ok"]
            self.assertFalse(r_ok["vale_a_pena"])
            ex_ok = r_ok["caixa_extra"]
            self.assertIsNotNone(ex_ok)
            self.assertTrue(ex_ok["combo_vale_a_pena"])
            self.assertAlmostEqual(ex_ok["combo_custo_brl"], 400.0, places=2)
            self.assertAlmostEqual(ex_ok["combo_media_total_brl"], 680.0, places=2)
            self.assertAlmostEqual(ex_ok["combo_media_por_caixa_brl"], 340.0, places=2)
            self.assertAlmostEqual(ex_ok["combo_piso_total_brl"], 260.0, places=2)
            # 8 combinações equiprováveis: apenas (80,80,100)=260 fica <= 400 -> 7/8 = 87.5% > 400 e 0% < 200
            self.assertAlmostEqual(ex_ok["combo_chance_acima_custo_pct"], 87.5, places=2)
            self.assertAlmostEqual(ex_ok["combo_chance_abaixo_metade_pct"], 0.0, places=2)

            r_ruim = por_slug["esp-200-ruim"]
            ex_ruim = r_ruim["caixa_extra"]
            self.assertFalse(ex_ruim["combo_vale_a_pena"])
            self.assertAlmostEqual(ex_ruim["combo_piso_total_brl"], 180.0, places=2)
            # (80,80,20)=180 < 200 -> 1/8 = 12.5% abaixo de 50%
            self.assertAlmostEqual(ex_ruim["combo_chance_abaixo_metade_pct"], 12.5, places=2)

            r_nl = por_slug["esp-extra-nl"]
            ex_nl = r_nl["caixa_extra"]
            precos_ex_nl = {j["jogo"]: j["preco_brl"] for j in ex_nl["jogos_detalhe"]}
            self.assertAlmostEqual(precos_ex_nl["200 Nerdoletas"], 60.0, places=2)
            self.assertEqual(precos_ex_nl["Extra Desconhecido"], 0.0)
            self.assertEqual(ex_nl["jogos_sem_preco"], ["Extra Desconhecido"])

            # Verifica colunas gravadas nos CSVs
            with caixas_csv.open(encoding="utf-8", newline="") as f:
                rows_j = list(csv.DictReader(f))
            self.assertTrue(any(r["origem_pool"] == "extra" and r["jogo"] == "Extra Forte" for r in rows_j))
            with resumo_csv.open(encoding="utf-8", newline="") as f:
                rows_r = {r["slug"]: r for r in csv.DictReader(f)}
            self.assertEqual(rows_r["esp-200-ok"]["combo_vale_a_pena"], "sim")
            self.assertEqual(rows_r["esp-200-ruim"]["combo_vale_a_pena"], "nao")

    def test_painel_analise_ia_e_outliers_caixa_extra(self):
        import alerta_outliers
        import analise_ia

        caixa_combo_only = {
            "caixa": "Especial de 200",
            "slug": "custom-especial-de-200",
            "url_caixa": "https://nerdolada/esp-200",
            "preco_caixa_brl": 200.0,
            "jogos_total": 2,
            "jogos_com_preco": 2,
            "jogos_sem_preco": [],
            "media_brl": 240.0,
            "mediana_brl": 240.0,
            "chance_acima_preco_pct": 50.0,
            "jogos_acima_preco": 1,
            "jogos_base_calculo": 2,
            "menor_jogo": "Jogo Piso Baixo",
            "menor_preco_brl": 80.0,
            "maior_jogo": "Jogo Caro",
            "maior_preco_brl": 400.0,
            "vale_a_pena": False,
            "motivo_veredito": "Média R$ 240,00 > R$ 200,00 | Menor jogo < 50%",
            "jogos_detalhe": [
                {"jogo": "Jogo Piso Baixo", "preco_brl": 80.0, "loja": "L1", "url": "https://ex/1"},
                {"jogo": "Jogo Caro", "preco_brl": 400.0, "loja": "L2", "url": "https://ex/2"},
            ],
            "caixa_extra": {
                "qtd_compra": 2,
                "qtd_ganha": 1,
                "mesmo_pool": False,
                "jogos_total": 2,
                "jogos_com_preco": 1,
                "jogos_sem_preco": ["Extra Sem Preco"],
                "media_brl": 200.0,
                "mediana_brl": 200.0,
                "menor_jogo": "Extra Sem Preco",
                "menor_preco_brl": 100.0,
                "maior_jogo": "Clank!: Catacombs",
                "maior_preco_brl": 500.0,
                "jogos_detalhe": [
                    {"jogo": "Clank!: Catacombs", "preco_brl": 500.0, "loja": "Asmodee", "url": "https://ex/clank"},
                    {"jogo": "Extra Sem Preco", "preco_brl": 0.0, "loja": "Sem preço", "url": "", "sem_preco": True},
                ],
                "combo_custo_brl": 400.0,
                "combo_media_total_brl": 680.0,
                "combo_media_por_caixa_brl": 340.0,
                "combo_diferenca_media_brl": 280.0,
                "combo_piso_total_brl": 260.0,
                "combo_piso_por_caixa_brl": 130.0,
                "combo_chance_acima_custo_pct": 87.5,
                "combo_chance_abaixo_metade_pct": 0.0,
                "combo_criterio_media_ok": True,
                "combo_criterio_minimo_ok": True,
                "combo_vale_a_pena": True,
                "combo_motivo_veredito": "Média combo R$ 680,00 (R$ 340,00/caixa) > R$ 400,00 | Piso combo R$ 260,00 >= 50% (R$ 200,00)",
            },
        }
        resumo = {"caixas_premiadas": [caixa_combo_only], "linhas": []}

        # Painel HTML exibe cards da caixa individual + badge VALE NO COMBO, gráfico extra, link e sem preço extra
        html_out = painel_html.montar_painel_html(resumo)
        self.assertIn("class='caixa-stats-grid'", html_out)
        self.assertIn("<span class='lbl'>Média</span>", html_out)
        self.assertIn("<span class='lbl'>Chance &gt; pago</span>", html_out)
        self.assertIn("<span class='lbl'>Piso</span>", html_out)
        self.assertIn("VALE NO COMBO (2x)", html_out)
        self.assertIn("1 VALE NO COMBO", html_out)
        self.assertIn("Combo 2x &rarr; +1 Caixa Extra", html_out)
        self.assertIn("Distribuição da Caixa Extra (2 jogos)", html_out)
        self.assertIn("href='https://ex/clank'", html_out)
        self.assertIn("Extra Sem Preco*", html_out)
        self.assertIn("1/4", html_out)  # 1 prioritário sem preço de 4 jogos (2 principais + 2 extras)

        # Análise IA (prompt + heurística) inclui métricas do combo
        ctx = analise_ia._montar_contexto_prompt(resumo)
        self.assertIn("Combo 2x (+1 Caixa Extra) [COMBO VALE A PENA]", ctx)
        self.assertIn("+70.0%", ctx)
        self.assertIn("P(>pago)=87.5%", ctx)
        pontos_h = analise_ia.gerar_analise_heuristica(resumo)
        self.assertTrue(any("Combo 2x" in p and "Especial de 200" in p for p in pontos_h))

        # Quando o combo reprova apenas pelo piso absoluto (< 50%), o contexto sinaliza explicitamente
        caixa_piso_only = dict(
            caixa_combo_only,
            caixa_extra=dict(
                caixa_combo_only["caixa_extra"],
                combo_criterio_media_ok=True,
                combo_criterio_minimo_ok=False,
                combo_vale_a_pena=False,
            ),
        )
        ctx_piso = analise_ia._montar_contexto_prompt({"caixas_premiadas": [caixa_piso_only]})
        self.assertIn("COMBO REPROVADO APENAS PELO PISO < 50%", ctx_piso)

        # Outliers: emite CAIXA (COMBO 2x) quando avulsa não passa mas combo é outlier
        outliers = alerta_outliers.detectar_outliers(resumo)
        self.assertEqual(len(outliers), 1)
        self.assertEqual(outliers[0]["tipo"], "CAIXA (COMBO 2x)")
        self.assertEqual(outliers[0]["chave"], "caixa_combo:especial de 200")

        # Quando avulsa TAMBÉM é outlier, não duplica entrada (enriquece a mesma)
        caixa_ambas = dict(caixa_combo_only, vale_a_pena=True, media_brl=320.0, chance_acima_preco_pct=80.0)
        outliers_ambas = alerta_outliers.detectar_outliers({"caixas_premiadas": [caixa_ambas]})
        self.assertEqual(len(outliers_ambas), 1)
        self.assertEqual(outliers_ambas[0]["tipo"], "CAIXA")
        self.assertIn("Combo 2x (+1 extra)", outliers_ambas[0]["detalhe"])

    def test_executar_coleta_inclui_jogos_caixa_extra_nos_monitorados(self):
        import executar

        cx = nerdolada_caixas.CaixaPremiada(
            nome="Especial de 200",
            slug="custom-especial-de-200",
            url="https://nerdolada/esp-200",
            preco_brl=200.0,
            jogos=["Rebirth", "100 Nerdoletas"],
            caixa_extra_qtd_compra=2,
            jogos_caixa_extra=["Clank!: Catacombs", "Rebirth", "200 Nerdoletas"],
        )
        capturado: dict[str, list[str]] = {}

        def _fake_sync(nomes, chaves_colecao=None, nomes_obrigatorios=None, **kwargs):
            capturado["nomes"] = list(nomes)
            capturado["obrigatorios"] = list(nomes_obrigatorios or [])
            return [{"nome": n, "url": None} for n in nomes], len(nomes)

        with mock.patch.object(executar, "_arquivo_esta_fresco", return_value=False), \
             mock.patch.object(executar, "LUDOPEDIA_ACCESS_TOKEN", ""), \
             mock.patch.object(executar, "carregar_colecao_csv", return_value=([], set(), set())), \
             mock.patch.object(executar, "executar_coleta_trocas", return_value=[]), \
             mock.patch.object(executar, "executar_coleta_leiloes", return_value=[]), \
             mock.patch.object(executar, "coletar_caixas_premiadas", return_value=[cx]), \
             mock.patch.object(executar, "sincronizar_jogos_py", side_effect=_fake_sync), \
             mock.patch.object(executar, "executar_monitoramento", return_value=None), \
             mock.patch.object(executar, "gerar_comparacao_unificada", return_value={"linhas": [], "alertas_reais": [], "alertas_nerdoletas": [], "oportunidades_desejos": [], "total_tenho": 0, "total_favoritos": 0, "total_desejos": 0, "total_colecao": 0, "filtrados_colecao": 0, "mediana_brl_nl": None}), \
             mock.patch.object(executar, "imprimir_resumo_unificado", return_value=None), \
             mock.patch.object(executar, "avaliar_caixas_premiadas", return_value=[]), \
             mock.patch.object(executar, "imprimir_resumo_caixas", return_value=None):
            executar.executar_tudo(
                sem_nerdopedia=True,
                sem_painel=True,
                sem_outliers_email=True,
            )

        self.assertEqual(capturado["obrigatorios"], ["Rebirth", "Clank!: Catacombs"])
        self.assertIn("Clank!: Catacombs", capturado["nomes"])
        self.assertNotIn("200 Nerdoletas", capturado["nomes"])

    def test_alerta_outliers_deteccao_e_deduplicacao(self):
        import alerta_outliers

        resumo = {
            "mediana_brl_nl": 0.30,
            "caixas_premiadas": [
                {
                    "caixa": "Caixa Super",
                    "preco_caixa_brl": 200.0,
                    "media_brl": 310.0,
                    "chance_acima_preco_pct": 80.0,
                    "vale_a_pena": True,
                    "url_caixa": "https://nerdolada/super",
                }
            ],
            "alertas_nerdoletas": [
                {
                    "origem": "leilao",
                    "jogo": "Linez",
                    "valor_nerdoletas": 100,
                    "menor_preco_brl": "80.00",
                    "horas_restantes": "2.0",
                    "brl_por_nerdoleta": "0.80",
                    "motivo_alerta": "R$ 0.80/NL (+166% vs mediana)",
                    "url_nerdolada": "https://nerdolada/leilao/linez",
                },
                {
                    "origem": "troca",
                    "jogo": "Normal",
                    "valor_nerdoletas": 200,
                    "menor_preco_brl": "84.00",
                    "horas_restantes": "",
                    "brl_por_nerdoleta": "0.42",
                    "motivo_alerta": "R$ 0.42/NL (+40% vs mediana)",
                    "url_nerdolada": "https://nerdolada/troca/normal",
                },
            ],
            "alertas_reais": [
                {"jogo": "Baratissimo", "preco": 50.0, "loja": "Ludopedia", "motivos": ["-55% vs mediana 90d (R$ 111.00)"], "url": "https://ex/1"},
                {"jogo": "DescontoComum", "preco": 80.0, "loja": "Ludopedia", "motivos": ["-25% vs mediana 90d (R$ 106.00)"], "url": "https://ex/2"},
            ],
        }
        outliers = alerta_outliers.detectar_outliers(resumo)
        titulos = [o["titulo"] for o in outliers]
        self.assertIn("Caixa Super", titulos)
        self.assertIn("Linez", titulos)
        self.assertIn("Baratissimo", titulos)
        self.assertNotIn("Normal", titulos)
        self.assertNotIn("DescontoComum", titulos)

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "outliers.json"
            with mock.patch.object(alerta_outliers, "_enviar_smtp", return_value=True) as smtp_mock:
                r1 = alerta_outliers.notificar_outliers(resumo, caminho_cache=cache)
                # Segunda chamada imediata -> deduplicado, não reenvia
                r2 = alerta_outliers.notificar_outliers(resumo, caminho_cache=cache)
            self.assertTrue(r1["enviado"])
            self.assertEqual(r1["novos"], 3)
            self.assertFalse(r2["enviado"])
            self.assertEqual(r2["novos"], 0)
            self.assertEqual(smtp_mock.call_count, 1)


class TestNerdopediaLeiloes(unittest.TestCase):
    def test_parse_listagem_e_media_leilao(self):
        html_list = """
        <div>
          <a class="jogo-card" href="/jogos/7-wonders-duel">
            <div class="jogo-card-corpo"><h4>7 Wonders Duel</h4></div>
          </a>
          <a class="jogo-card" href="/jogos/brass-birmingham">
            <div class="jogo-card-corpo"><h4>Brass: Birmingham</h4></div>
          </a>
        </div>
        """
        jogos = nerdolada_jogos.parse_listagem_jogos_html(html_list)
        self.assertEqual([j["slug"] for j in jogos], ["7-wonders-duel", "brass-birmingham"])

        html_det = """
        <html><body>
          <h1>7 Wonders Duel</h1>
          <div>
            <h3>💰 Valor médio em leilão</h3>
            <p>🪙 550</p>
            <p>Média de 2 venda(s) já encerrada(s) desse jogo em Nerdoletas.</p>
          </div>
        </body></html>
        """
        det = nerdolada_jogos.parse_media_leilao_html(
            html_det, url="https://www.nerdolada.com.br/jogos/7-wonders-duel"
        )
        self.assertIsNotNone(det)
        self.assertEqual(det["jogo"], "7 Wonders Duel")
        self.assertEqual(det["media_leilao_nl"], 550)
        self.assertEqual(det["vendas_encerradas"], 2)

    def test_comparador_prioriza_referencia_leiloes_encerrados(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trocas_csv = tmp_path / "trocas.csv"
            leiloes_csv = tmp_path / "leiloes.csv"
            precos_csv = tmp_path / "precos.csv"
            colecao_csv = tmp_path / "colecao.csv"
            medias_csv = tmp_path / "medias.csv"
            saida_csv = tmp_path / "saida.csv"

            with colecao_csv.open("w", encoding="utf-8", newline="") as f:
                csv.DictWriter(f, fieldnames=colecao.CAMPOS_COLECAO_CSV).writeheader()
            with leiloes_csv.open("w", encoding="utf-8", newline="") as f:
                csv.DictWriter(f, fieldnames=nerdolada_leiloes.CAMPOS_CSV_LEILOES).writeheader()
            with trocas_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["jogo", "valor_nerdoletas", "vendedor", "status", "url"])
                w.writeheader()
                # Trocas inflacionadas (~R$ 0,10/NL)
                w.writerow({"jogo": "Jogo A", "valor_nerdoletas": "1000", "vendedor": "V1", "status": "ativo", "url": "t1"})
            with precos_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=coletor.CAMPOS_CSV)
                w.writeheader()
                w.writerow({"jogo": "Jogo A", "preco": "100.00", "condicao": "novo", "titulo_anuncio": "Jogo A", "subtitulo": "", "url": "u1", "atualizado_em": "2026-12-22T19:00:00", "loja_menor_preco": "Ludopedia"})
                w.writerow({"jogo": "Jogo B", "preco": "150.00", "condicao": "novo", "titulo_anuncio": "Jogo B", "subtitulo": "", "url": "u2", "atualizado_em": "2026-12-22T19:00:00", "loja_menor_preco": "Ludopedia"})
                w.writerow({"jogo": "Jogo C", "preco": "200.00", "condicao": "novo", "titulo_anuncio": "Jogo C", "subtitulo": "", "url": "u3", "atualizado_em": "2026-12-22T19:00:00", "loja_menor_preco": "Ludopedia"})
            with medias_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=nerdolada_jogos.CAMPOS_CATALOGO_CSV)
                w.writeheader()
                # Leilões reais (~R$ 0,33/NL)
                w.writerow({"jogo": "Jogo A", "slug": "jogo-a", "url_jogo": "u", "media_leilao_nl": "300", "vendas_encerradas": "5", "atualizado_em": "2026-12-23T10:00:00"})
                w.writerow({"jogo": "Jogo B", "slug": "jogo-b", "url_jogo": "u", "media_leilao_nl": "450", "vendas_encerradas": "3", "atualizado_em": "2026-12-23T10:00:00"})
                w.writerow({"jogo": "Jogo C", "slug": "jogo-c", "url_jogo": "u", "media_leilao_nl": "600", "vendas_encerradas": "2", "atualizado_em": "2026-12-23T10:00:00"})

            resumo = comparador.gerar_comparacao_unificada(
                caminho_trocas=trocas_csv,
                caminho_leiloes=leiloes_csv,
                caminho_precos=precos_csv,
                caminho_colecao=colecao_csv,
                caminho_saida=saida_csv,
                caminho_medias_leilao=medias_csv,
            )
            self.assertEqual(resumo["fonte_referencia_nl"], "leiloes_encerrados")
            self.assertAlmostEqual(resumo["mediana_brl_nl"], 1.0 / 3.0, places=3)
            self.assertEqual(resumo["qtd_jogos_ref_leilao"], 3)
            self.assertEqual(resumo["total_vendas_ref_leilao"], 10)
            self.assertAlmostEqual(resumo["mediana_brl_nl_trocas"], 0.10, places=3)
            self.assertEqual(resumo["linhas"][0]["media_leilao_nl"], 300)


class TestMeliAuth(unittest.TestCase):
    def test_obter_token_meli_client_credentials_e_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache_path = tmp_path / "meli_token.json"
            env_path = tmp_path / ".env"
            env_path.write_text("MELI_CLIENT_ID=123\nMELI_CLIENT_SECRET=sec\n", encoding="utf-8")

            fake_resp = {
                "access_token": "APP_USR-fake-token-123456",
                "token_type": "Bearer",
                "expires_in": 21600,
            }
            with mock.patch.dict(
                os.environ,
                {"MELI_CLIENT_ID": "123", "MELI_CLIENT_SECRET": "sec", "MELI_REFRESH_TOKEN": ""},
                clear=False,
            ), mock.patch.object(
                meli_auth, "_requisitar_oauth_token", return_value=fake_resp
            ) as req_mock:
                tok1 = meli_auth.obter_token_meli(
                    forcar_renovacao=True,
                    cache_path=cache_path,
                    atualizar_env=True,
                    caminho_env=env_path,
                )
                # Segunda chamada usa cache sem nova requisição HTTP
                tok2 = meli_auth.obter_token_meli(cache_path=cache_path)

            self.assertEqual(tok1, "APP_USR-fake-token-123456")
            self.assertEqual(tok2, "APP_USR-fake-token-123456")
            self.assertEqual(req_mock.call_count, 1)
            self.assertIn("MELI_ACCESS_TOKEN=APP_USR-fake-token-123456", env_path.read_text(encoding="utf-8"))

    def test_trocar_codigo_por_token_extrai_code_de_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache_path = tmp_path / "meli_token.json"
            env_path = tmp_path / ".env"
            env_path.write_text("LUDOPEDIA_USUARIO=hickbrisola\n", encoding="utf-8")

            fake_resp = {
                "access_token": "APP_USR-from-code-999",
                "refresh_token": "TG-refresh-888",
                "expires_in": 21600,
            }
            with mock.patch.dict(
                os.environ,
                {
                    "MELI_CLIENT_ID": "123",
                    "MELI_CLIENT_SECRET": "sec",
                    "MELI_REDIRECT_URI": "https://localhost",
                },
                clear=False,
            ), mock.patch.object(
                meli_auth, "_requisitar_oauth_token", return_value=fake_resp
            ) as req_mock:
                reg = meli_auth.trocar_codigo_por_token(
                    "https://localhost/?code=TG-abc123",
                    cache_path=cache_path,
                    atualizar_env=True,
                    caminho_env=env_path,
                )

            self.assertEqual(reg["access_token"], "APP_USR-from-code-999")
            self.assertEqual(req_mock.call_args[0][1]["code"], "TG-abc123")
            env_txt = env_path.read_text(encoding="utf-8")
            self.assertIn("MELI_ACCESS_TOKEN=APP_USR-from-code-999", env_txt)
            self.assertIn("MELI_REFRESH_TOKEN=TG-refresh-888", env_txt)
            self.assertIn("LUDOPEDIA_USUARIO=hickbrisola", env_txt)


if __name__ == "__main__":
    unittest.main()
