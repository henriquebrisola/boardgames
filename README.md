# Monitor e Comparador de Preços de Board Games

Ferramenta em Python para coletar preços de jogos de tabuleiro base na **Ludopedia** (em `R$`), coletar anúncios ativos no **Mercado de Trocas da Nerdolada** (em **Nerdoletas**) e cruzar as duas bases para estimar a taxa de conversão **Nerdoleta ↔ Real** e identificar as melhores oportunidades de troca.

---

## Estrutura do Projeto

```text
boardgames/
├── comparar_mercados.py              # Orquestrador e comparador Mercado de Trocas ↔ Ludopedia
├── comparar_leiloes.py               # Orquestrador e comparador Leilões Nerdolada ↔ Ludopedia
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
├── monitor_leiloes/
│   ├── __init__.py
│   ├── nerdolada_leiloes.py          # Scraper dos leilões da Nerdolada (/leiloes)
│   └── saida/
│       └── nerdolada_leiloes.csv     # Leilões ordenados por data/hora de expiração
├── saida/
│   ├── comparacao_mercados.csv       # Cruzamento Mercado de Trocas ↔ Ludopedia
│   └── comparacao_leiloes.csv        # Cruzamento Leilões Nerdolada ↔ Ludopedia (por expiração)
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

### 1. Mercado de Trocas (Nerdolada ↔ Ludopedia)

**Pipeline completo** (coleta Nerdolada Trocas → sincroniza `jogos.py` → coleta Ludopedia respeitando cache de 24h → gera `saida/comparacao_mercados.csv`):
```bash
py comparar_mercados.py --executar-coletas
```

Para forçar a recoleta completa na Ludopedia ignorando o cache de 24h:
```bash
py comparar_mercados.py --executar-coletas --forcar-ludopedia
```

**Apenas comparar os CSVs já coletados** (sem acessar os sites):
```bash
py comparar_mercados.py
```

Opções disponíveis:
- `--condicao novo|usado`: filtra a condição considerada na Ludopedia.
- `--ordenar melhor_taxa|valor_nd|jogo`: ordenação de `saida/comparacao_mercados.csv` (padrão: `melhor_taxa`).
- `--sem-atualizar-jogos`: evita adicionar novos jogos em `ludopedia_monitor/jogos.py`.

### 2. Leilões (Nerdolada ↔ Ludopedia)

**Pipeline completo** (coleta Nerdolada Leilões → sincroniza `jogos.py` → coleta Ludopedia respeitando cache de 24h → gera `saida/comparacao_leiloes.csv` ordenado por expiração):
```bash
py comparar_leiloes.py --executar-coletas
```

Para forçar a recoleta completa na Ludopedia ignorando o cache de 24h:
```bash
py comparar_leiloes.py --executar-coletas --forcar-ludopedia
```

**Apenas comparar os CSVs já coletados** (sem acessar os sites):
```bash
py comparar_leiloes.py
```

Opções disponíveis:
- `--incluir-encerrados`: inclui na coleta e na comparação leilões cujo prazo já expirou.
- `--condicao novo|usado`: filtra a condição considerada na Ludopedia.
- `--sem-atualizar-jogos`: evita adicionar novos jogos em `ludopedia_monitor/jogos.py`.

### 3. Executar os coletores individualmente

**Nerdolada Trocas** (usa `requests` e recorre ao Playwright automaticamente se necessário):
```bash
py monitor_trocas/nerdolada_trocas.py
py monitor_trocas/nerdolada_trocas.py --playwright   # força Playwright
```

**Nerdolada Leilões** (coleta `/leiloes` e ordena pela data/hora de expiração):
```bash
py monitor_leiloes/nerdolada_leiloes.py
py monitor_leiloes/nerdolada_leiloes.py --incluir-encerrados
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

### Nerdolada Trocas (`monitor_trocas`) e Leilões (`monitor_leiloes`)
- **Trocas (`/mercado-de-trocas`):** extrai anúncios ativos, ignorando itens encerrados/cancelados (`cancelado`, `trocado`, `vendido`, `concluido`, `finalizado`, `encerrado`, `pausado`) e acessórios/expansões (com correspondência por fronteira de palavra).
- **Leilões (`/leiloes`):** extrai valor do lance atual/inicial, quantidade de lances, condição (`novo`/`usado`) e data/hora de expiração (`data-fim`), filtrando acessórios/expansões e leilões já encerrados por padrão.

### Comparações (`comparar_mercados.py` e `comparar_leiloes.py`)
- **Trocas ↔ Ludopedia (`comparar_mercados.py`):** cruza o menor valor em Nerdoletas com o menor preço em `R$`, detecta **placeholders** (`>= 9000` NL) e **outliers estatísticos** (IQR em `R$/NL`), e exibe mediana, média, taxa ponderada (`∑R$ / ∑NL`) e Top 5 oportunidades.
- **Leilões ↔ Ludopedia (`comparar_leiloes.py`):** cruza cada leilão ativo com o menor preço na Ludopedia e ordena o resultado pela data/hora de expiração crescente (com desempate pela melhor relação `R$/NL`).

---

## Arquivos de Saída (CSV)

- `ludopedia_monitor/saida/precos_ludopedia.csv`: `jogo, preco, condicao, titulo_anuncio, subtitulo, url, atualizado_em`
- `monitor_trocas/saida/nerdolada_trocas.csv` e `nerdolada_trocas_menores.csv`: `jogo, valor_nerdoletas, vendedor, status, url`
- `monitor_leiloes/saida/nerdolada_leiloes.csv`: `jogo, lance_nerdoletas, lances, condicao, expira_em, status, url`
- `saida/comparacao_mercados.csv`: `jogo, valor_nerdoletas, preco_ludopedia_brl, condicao_ludopedia, brl_por_nerdoleta, nerdoletas_por_brl, vendedor_nerdolada, outlier, url_nerdolada, url_ludopedia`
- `saida/comparacao_leiloes.csv`: `expira_em, jogo, condicao_leilao, lance_nerdoletas, lances, preco_ludopedia_brl, condicao_ludopedia, brl_por_nerdoleta, nerdoletas_por_brl, status, url_leilao, url_ludopedia`

---

## Testes

Para rodar a suíte de testes unitários offline:

```bash
py -m unittest discover -s tests -v
```
