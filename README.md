# Monitor e Comparador de Preços de Board Games

Ferramenta em Python para coletar preços de jogos de tabuleiro base na **Ludopedia** (em `R$`), coletar anúncios ativos no **Mercado de Trocas da Nerdolada** (em **Nerdoletas**) e cruzar as duas bases para estimar a taxa de conversão **Nerdoleta ↔ Real** e identificar as melhores oportunidades de troca.

---

## Estrutura do Projeto

```text
boardgames/
├── comparar_mercados.py              # Orquestrador do pipeline e comparador Ludopedia ↔ Nerdolada
├── ludopedia_monitor/
│   ├── __init__.py
│   ├── config.py                     # Configurações, filtros de jogo base, delays e caminhos
│   ├── jogos.py                      # Lista de jogos monitorados (sincronizada automaticamente)
│   ├── parser.py                     # Parse da API/HTML da Ludopedia e filtros anti-expansão/leilão
│   ├── coletor.py                    # Coleta via Playwright/requests, cache 24h e exportação CSV
│   ├── main.py                       # CLI do monitor da Ludopedia
│   └── saida/
│       └── precos_ludopedia.csv      # Menores preços encontrados na Ludopedia
├── monitor_trocas/
│   ├── __init__.py
│   ├── nerdolada_trocas.py           # Scraper do Mercado de Trocas da Nerdolada
│   └── saida/
│       ├── nerdolada_trocas.csv      # Todos os anúncios ativos encontrados
│       └── nerdolada_trocas_menores.csv  # Menor valor em Nerdoletas por jogo
├── saida/
│   └── comparacao_mercados.csv       # Cruzamento final entre Nerdolada e Ludopedia
└── tests/
    └── test_boardgames.py            # Testes unitários offline
```

---

## Requisitos e Instalação

- **Python 3.11+** (testado no Python 3.14)
- Dependências externas:

```bash
pip install requests beautifulsoup4 playwright
playwright install chromium
```

---

## Como Usar

Execute sempre a partir da raiz do repositório (`boardgames/`).

### 1. Pipeline completo (recomendado)
Executa em sequência: coleta da Nerdolada → sincronização de `ludopedia_monitor/jogos.py` → coleta da Ludopedia (respeitando cache de 24h) → geração da comparação:

```bash
py comparar_mercados.py --executar-coletas
```

Para forçar a recoleta completa da Ludopedia ignorando o cache de 24h:

```bash
py comparar_mercados.py --executar-coletas --forcar-ludopedia
```

### 2. Apenas comparar os CSVs já coletados

```bash
py comparar_mercados.py
```

Opções úteis:
- `--condicao novo|usado`: filtra a condição considerada na Ludopedia.
- `--ordenar melhor_taxa|valor_nd|jogo`: define a ordenação de `saida/comparacao_mercados.csv` (padrão: `melhor_taxa`).
- `--sem-atualizar-jogos`: evita adicionar novos jogos da Nerdolada em `ludopedia_monitor/jogos.py`.

### 3. Executar os coletores individualmente

**Nerdolada** (usa `requests` e recorre ao Playwright automaticamente se necessário):
```bash
py monitor_trocas/nerdolada_trocas.py
py monitor_trocas/nerdolada_trocas.py --playwright   # força Playwright
```

**Ludopedia** (usa Playwright para capturar `/api/v1/anuncios` com fallback de jogo agrupado por `id_jogo`):
```bash
py -m ludopedia_monitor.main
py -m ludopedia_monitor.main --force
py -m ludopedia_monitor.main --jogo "Wingspan" --force
py -m ludopedia_monitor.main --horas 12
py -m ludopedia_monitor.main --sem-validar-pagina
```

---

## Como Funcionam os Filtros e o Cruzamento

### Ludopedia (`ludopedia_monitor`)
- **Somente venda direta:** consulta com `tp_anuncio=V` (além de filtro local contra leilões).
- **Apenas jogo base:** descarta acessórios, inserts, sleeves, tokens 3D, promos, expansões e combos de múltiplos jogos (`NON_BASE_KEYWORDS` e `SUBTITLE_NON_BASE_KEYWORDS` em `config.py`), permitindo sufixos seguros no título como `(PT-BR)`, `lacrado` ou `sleevados`.
- **Fallback por jogo agrupado:** se a primeira página mista tiver apenas expansões/acessórios (ex.: *Wingspan*), busca o `id_jogo` exato retornado pela busca e refaz a consulta filtrada para aquele jogo.
- **Cache incremental de 24h:** pula jogos atualizados recentemente e preserva registros anteriores no CSV mesmo se alguma consulta pontual falhar.

### Nerdolada (`monitor_trocas`)
- Extrai anúncios ativos de `/mercado-de-trocas`, ignorando itens encerrados/cancelados (`cancelado`, `trocado`, `vendido`, `concluido`, `finalizado`, `encerrado`, `pausado`) e acessórios/expansões (com correspondência por fronteira de palavra para evitar falsos positivos).

### Comparação (`comparar_mercados.py`)
- Cruza o menor valor em Nerdoletas com o menor preço em `R$` na Ludopedia.
- Detecta **placeholders** (ex.: `>= 9000` Nerdoletas) e **outliers estatísticos** (critério IQR em `R$/Nerdoleta`), registrando o motivo na coluna `outlier` de `saida/comparacao_mercados.csv`.
- Exibe no terminal mediana, média e taxa ponderada (`∑R$ / ∑NL`) para a base filtrada, base bruta e segmentação por condição (`usado` vs `novo`), além do **Top 5 melhores oportunidades**.

---

## Arquivos de Saída (CSV)

- `ludopedia_monitor/saida/precos_ludopedia.csv`: `jogo, preco, condicao, titulo_anuncio, subtitulo, url, atualizado_em`
- `monitor_trocas/saida/nerdolada_trocas.csv` e `nerdolada_trocas_menores.csv`: `jogo, valor_nerdoletas, vendedor, status, url`
- `saida/comparacao_mercados.csv`: `jogo, valor_nerdoletas, preco_ludopedia_brl, condicao_ludopedia, brl_por_nerdoleta, nerdoletas_por_brl, vendedor_nerdolada, outlier, url_nerdolada, url_ludopedia`

---

## Testes

Para rodar a suíte de testes unitários offline:

```bash
py -m unittest discover -s tests -v
```
