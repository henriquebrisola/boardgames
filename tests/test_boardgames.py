import csv
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import comparar_leiloes
import comparar_mercados
from ludopedia_monitor import coletor, parser as lp_parser
from monitor_leiloes import nerdolada_leiloes
from monitor_trocas import nerdolada_trocas


class TestLudopediaParser(unittest.TestCase):
    def test_parse_preco_brl(self):
        self.assertEqual(lp_parser.parse_preco_brl("R$\xa069,99"), 69.99)
        self.assertEqual(lp_parser.parse_preco_brl("1.250,00"), 1250.0)
        self.assertIsNone(lp_parser.parse_preco_brl("{{anuncio.vl_venda}}"))
        self.assertIsNone(lp_parser.parse_preco_brl("PlaceHolder"))

    def test_motivo_rejeicao_jogo_base(self):
        self.assertIsNone(lp_parser.motivo_rejeicao_jogo_base("Wingspan", "Wingspan", ""))
        self.assertIsNone(
            lp_parser.motivo_rejeicao_jogo_base("Flip 7", "Flip 7 sleevados", "")
        )
        self.assertIsNone(
            lp_parser.motivo_rejeicao_jogo_base("Wingspan", "Wingspan (PT-BR)", "Lacrado")
        )
        self.assertIsNone(
            lp_parser.motivo_rejeicao_jogo_base(
                "Coffee Rush Inverno", "Coffee Rush: Inverno", ""
            )
        )
        self.assertIsNotNone(
            lp_parser.motivo_rejeicao_jogo_base("Wingspan", "Wingspan: Europa", "")
        )
        self.assertIsNotNone(
            lp_parser.motivo_rejeicao_jogo_base("Wingspan", "Wingspan Pocket", "")
        )
        self.assertIsNotNone(
            lp_parser.motivo_rejeicao_jogo_base(
                "Wingspan", "Kit tokens 3D Premium Recursos WINGSPAN", ""
            )
        )
        self.assertIsNotNone(
            lp_parser.motivo_rejeicao_jogo_base(
                "Brass: Birmingham",
                "Brass: Birmingham",
                "Combo jogos: Brass Birmingham + Cidade Motor",
            )
        )
        self.assertEqual(
            lp_parser.motivo_rejeicao_jogo_base("Wingspan", "PlaceHolder", ""),
            "template_nao_renderizado",
        )

    def test_eh_anuncio_nao_base_pela_pagina_ignora_nav_e_footer(self):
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
        <html>
          <body>
            <main id="produto">
              <h1>Wingspan</h1>
              <p>Atenção: requer o jogo base para jogar.</p>
            </main>
          </body>
        </html>
        """
        self.assertIsNotNone(lp_parser.eh_anuncio_nao_base_pela_pagina(html_expansao))

    def test_parse_ofertas_api_condicao_e_leilao(self):
        payload = {
            "anuncios": [
                {
                    "nm_produto": "Wingspan",
                    "sub_titulo": "",
                    "vl_venda": 250.0,
                    "condicao": "N",
                    "fl_leilao": 1,
                    "fl_venda": 0,
                    "url": "/produto/1/leilao",
                },
                {
                    "nm_produto": "Wingspan: Europa",
                    "sub_titulo": "",
                    "vl_venda": 140.0,
                    "condicao": "N",
                    "fl_leilao": 0,
                    "fl_venda": 1,
                    "url": "/produto/2/europa",
                },
                {
                    "nm_produto": "Wingspan",
                    "sub_titulo": "Completo",
                    "vl_venda": 310.5,
                    "condicao": "U",
                    "fl_leilao": 0,
                    "fl_venda": 1,
                    "url": "/produto/3/wingspan",
                },
                {
                    "nm_produto": "Wingspan (PT-BR)",
                    "sub_titulo": "",
                    "vl_venda": 399.0,
                    "condicao": "N",
                    "fl_leilao": 0,
                    "fl_venda": 1,
                    "url": "/produto/4/wingspan-novo",
                },
            ]
        }
        ofertas = lp_parser.parse_ofertas_api(payload, "Wingspan", "https://fallback", debug=False)
        self.assertEqual(len(ofertas), 2)
        self.assertEqual(ofertas[0].preco, 310.5)
        self.assertEqual(ofertas[0].condicao, "usado")
        self.assertEqual(ofertas[0].url, "https://ludopedia.com.br/produto/3/wingspan")
        self.assertEqual(ofertas[1].preco, 399.0)
        self.assertEqual(ofertas[1].condicao, "novo")


class TestLudopediaColetor(unittest.TestCase):
    def test_cache_24h_e_preservacao_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "precos.csv"
            agora = datetime.now().astimezone()
            recente = agora.isoformat(timespec="seconds")
            antigo = (agora - timedelta(hours=30)).isoformat(timespec="seconds")

            with csv_path.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=coletor.CAMPOS_CSV)
                w.writeheader()
                w.writerow(
                    {
                        "jogo": "Wingspan",
                        "preco": "302.25",
                        "condicao": "usado",
                        "titulo_anuncio": "Wingspan",
                        "subtitulo": "",
                        "url": "https://ludopedia.com.br/produto/1",
                        "atualizado_em": recente,
                    }
                )
                w.writerow(
                    {
                        "jogo": "Everdell",
                        "preco": "383.00",
                        "condicao": "usado",
                        "titulo_anuncio": "Everdell",
                        "subtitulo": "",
                        "url": "https://ludopedia.com.br/produto/2",
                        "atualizado_em": antigo,
                    }
                )

            jogos = [{"nome": "Wingspan", "url": None}, {"nome": "Everdell", "url": None}]
            pendentes, recentes, anteriores = coletor.filtrar_jogos_para_atualizar(
                jogos, csv_path, horas_minimas=24.0
            )
            self.assertEqual([j["nome"] for j in pendentes], ["Everdell"])
            self.assertEqual(recentes, {"wingspan"})

            # Simula que Everdell falhou e não entrou em jogos_consultados_nomes: deve ser preservado
            coletor.salvar_csv([], csv_path, registros_anteriores=anteriores, jogos_consultados_nomes=[])
            linhas = coletor.carregar_registros_csv(csv_path)
            self.assertEqual(len(linhas), 2)


class TestNerdoladaTrocas(unittest.TestCase):
    def test_parse_nerdoletas(self):
        self.assertEqual(nerdolada_trocas.parse_nerdoletas("Wingspan 🪙 1500"), 1500)
        self.assertEqual(nerdolada_trocas.parse_nerdoletas("Flip 7 🪙 1.250"), 1250)
        self.assertEqual(nerdolada_trocas.parse_nerdoletas("500 nerdoletas"), 500)
        self.assertIsNone(nerdolada_trocas.parse_nerdoletas("Flip 7"))

    def test_eh_acessorio_usa_fronteira_de_palavra(self):
        self.assertTrue(nerdolada_trocas.eh_acessorio_ou_expansao("Insert 3D Wingspan"))
        self.assertTrue(nerdolada_trocas.eh_acessorio_ou_expansao("Expansão Europa"))
        self.assertFalse(nerdolada_trocas.eh_acessorio_ou_expansao("A3D2 Game"))

    def test_parse_anuncios_html(self):
        html = """
        <div>
          <a href="/mercado-de-trocas/101">
            <span class="vendedor">👤 João Silva</span>
            <h3 class="titulo">Everdell</h3>
            <span>🪙 1500</span>
          </a>
          <a href="/mercado-de-trocas/102">
            <span class="vendedor">👤 Maria Souza</span>
            <h3 class="titulo">Wingspan</h3>
            <span>(Cancelado) 🪙 1200</span>
          </a>
          <a href="/mercado-de-trocas/103">
            <span class="vendedor">👤 Pedro</span>
            <h3 class="titulo">Insert 3D Everdell</h3>
            <span>🪙 100</span>
          </a>
        </div>
        """
        anuncios = nerdolada_trocas.parse_anuncios_html(html)
        self.assertEqual(len(anuncios), 1)
        self.assertEqual(anuncios[0].jogo, "Everdell")
        self.assertEqual(anuncios[0].vendedor, "João Silva")
        self.assertEqual(anuncios[0].valor_nerdoletas, 1500)


class TestCompararMercados(unittest.TestCase):
    def test_parse_float_ptbr(self):
        self.assertEqual(comparar_mercados.parse_float_ptbr("R$ 1.234,56"), 1234.56)
        self.assertEqual(comparar_mercados.parse_float_ptbr("302.25"), 302.25)
        self.assertIsNone(comparar_mercados.parse_float_ptbr(""))

    def test_comparar_mercados_detecta_placeholder_e_gera_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            nd_csv = tmp_path / "nd.csv"
            lp_csv = tmp_path / "lp.csv"
            out_csv = tmp_path / "comp.csv"

            with nd_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(
                    f, fieldnames=["jogo", "valor_nerdoletas", "vendedor", "status", "url"]
                )
                w.writeheader()
                w.writerow({"jogo": "Everdell", "valor_nerdoletas": "1500", "vendedor": "A", "status": "ativo", "url": "u1"})
                w.writerow({"jogo": "Harmonies", "valor_nerdoletas": "9999", "vendedor": "B", "status": "ativo", "url": "u2"})

            with lp_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(
                    f, fieldnames=["jogo", "preco", "condicao", "titulo_anuncio", "subtitulo", "url"]
                )
                w.writeheader()
                w.writerow({"jogo": "Everdell", "preco": "383.00", "condicao": "usado", "titulo_anuncio": "Everdell", "subtitulo": "", "url": "l1"})
                w.writerow({"jogo": "Harmonies", "preco": "319.56", "condicao": "novo", "titulo_anuncio": "Harmonies", "subtitulo": "", "url": "l2"})

            with mock.patch.object(comparar_mercados, "CAMINHO_NERDOLADA", nd_csv), \
                 mock.patch.object(comparar_mercados, "CAMINHO_LUDOPEDIA", lp_csv), \
                 mock.patch.object(comparar_mercados, "CAMINHO_SAIDA_COMPARACAO", out_csv):
                pares = comparar_mercados.comparar_mercados(atualizar_jogos=False)

            self.assertEqual(len(pares), 2)
            harmonies = next(p for p in pares if p["jogo"] == "Harmonies")
            everdell = next(p for p in pares if p["jogo"] == "Everdell")
            self.assertEqual(harmonies["outlier"], "placeholder")
            self.assertEqual(everdell["outlier"], "")
            self.assertTrue(out_csv.exists())


class TestNerdoladaLeiloes(unittest.TestCase):
    def test_parse_leiloes_html_ordena_por_expiracao_e_filtra_encerrados(self):
        html = """
        <div>
          <div class="leilao-card" data-fim="2026-12-18T22:00:00">
            <a href="/leiloes/dobro-5">
              <div class="leilao-card-condicao">Novo</div>
              <h4>Dobro</h4>
              <div>Lance inicial: 🪙 10</div>
              <div>Seja o primeiro a dar lance!</div>
              <div class="leilao-countdown" data-fim="2026-12-18T22:00:00">--</div>
            </a>
          </div>
          <div class="leilao-card" data-fim="2026-12-16T22:00:00">
            <a href="/leiloes/flip-7-39">
              <div class="leilao-card-condicao">Usado</div>
              <h4>Flip 7</h4>
              <div>🪙 150</div>
              <div>9 lance(s)</div>
              <div class="leilao-countdown" data-fim="2026-12-16T22:00:00">--</div>
            </a>
          </div>
          <div class="leilao-card" data-fim="2026-12-17T22:00:00">
            <a href="/leiloes/ouch">
              <div class="leilao-card-condicao">Novo</div>
              <h4>Ouch!</h4>
              <div>🪙 100</div>
              <div>4 lance(s)</div>
              <div class="leilao-countdown" data-fim="2026-12-17T22:00:00">--</div>
            </a>
          </div>
          <div class="leilao-card" data-fim="2026-12-17T22:00:00">
            <a href="/leiloes/insert-1">
              <div class="leilao-card-condicao">Novo</div>
              <h4>Insert 3D Ouch!</h4>
              <div>🪙 20</div>
              <div class="leilao-countdown" data-fim="2026-12-17T22:00:00">--</div>
            </a>
          </div>
        </div>
        """
        agora = datetime(2026, 12, 16, 22, 45, 0)
        ativos = nerdolada_leiloes.parse_leiloes_html(html, agora=agora)
        self.assertEqual([a.jogo for a in ativos], ["Ouch!", "Dobro"])
        self.assertEqual(ativos[0].lances, 4)
        self.assertEqual(ativos[1].lances, 0)
        self.assertEqual(ativos[1].lance_nerdoletas, 10)

        todos = nerdolada_leiloes.parse_leiloes_html(
            html, agora=agora, incluir_encerrados=True
        )
        self.assertEqual([a.jogo for a in todos], ["Flip 7", "Ouch!", "Dobro"])
        self.assertEqual(todos[0].status, "encerrado")

    def test_comparar_leiloes_ordena_por_expiracao(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            leiloes_csv = tmp_path / "leiloes.csv"
            lp_csv = tmp_path / "lp.csv"
            out_csv = tmp_path / "comp_leiloes.csv"

            with leiloes_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(
                    f, fieldnames=nerdolada_leiloes.CAMPOS_CSV_LEILOES
                )
                w.writeheader()
                w.writerow(
                    {
                        "jogo": "Everdell",
                        "lance_nerdoletas": "1000",
                        "lances": "5",
                        "condicao": "novo",
                        "expira_em": "2026-12-19T22:00:00",
                        "status": "ativo",
                        "url": "u2",
                    }
                )
                w.writerow(
                    {
                        "jogo": "Ouch!",
                        "lance_nerdoletas": "100",
                        "lances": "4",
                        "condicao": "novo",
                        "expira_em": "2026-12-17T22:00:00",
                        "status": "ativo",
                        "url": "u1",
                    }
                )

            with lp_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(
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
                w.writeheader()
                w.writerow(
                    {
                        "jogo": "Ouch!",
                        "preco": "44.44",
                        "condicao": "usado",
                        "titulo_anuncio": "Ouch!",
                        "subtitulo": "",
                        "url": "l1",
                    }
                )
                w.writerow(
                    {
                        "jogo": "Everdell",
                        "preco": "383.00",
                        "condicao": "usado",
                        "titulo_anuncio": "Everdell",
                        "subtitulo": "",
                        "url": "l2",
                    }
                )

            with mock.patch.object(comparar_leiloes, "CAMINHO_LEILOES_NERDOLADA", leiloes_csv), \
                 mock.patch.object(comparar_leiloes, "CAMINHO_LUDOPEDIA", lp_csv), \
                 mock.patch.object(comparar_leiloes, "CAMINHO_SAIDA_LEILOES", out_csv):
                res = comparar_leiloes.comparar_leiloes(atualizar_jogos=False)

            self.assertEqual([r["jogo"] for r in res], ["Ouch!", "Everdell"])
            self.assertAlmostEqual(res[0]["brl_por_nerdoleta"], 0.4444, places=4)
            self.assertTrue(out_csv.exists())


if __name__ == "__main__":
    unittest.main()
