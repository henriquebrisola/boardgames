# Monitor e Comparador Unificado de Board Games

Ferramenta em Python para monitorar preços de jogos de tabuleiro base em **múltiplas lojas** (**Ludopedia**, **Amazon**, **Mercado Livre** e lojas especializadas via **RadarTabuleiro** / **Buscapé**), cruzar com o **Mercado de Trocas** e **Leilões** da **Nerdolada**, filtrar jogos que você já possui ou marcou como favoritos na Ludopedia e alertar quando algum jogo fica **muito barato** em **Reais (R$)** ou em **Nerdoletas**.

---

## O que o projeto faz

1. **Coleção Ludopedia (`colecao/`):** consulta a API oficial da Ludopedia para as abas `Tenho` e `Favoritos`, salva em `colecao/saida/colecao_ludopedia.csv` e **filtra ambos (`Tenho` e `Favoritos`)** dos resultados por padrão.
2. **Monitoramento de Lojas (`monitor_lojas/`):**
   - **Ludopedia** via API oficial (`/api/v1/anuncios`), filtrando apenas venda direta e jogos base (com fallback para Playwright caso não haja token).
   - **Mercado Livre e Lojas Especializadas** (*Tubaleria*, *Caixinha Boardgames*, *Pira no Board Game*, *Alquimistas dos Jogos*, *Board Game Barato*, etc.) via **RadarTabuleiro**, incluindo mediana de 90 dias.
   - **Amazon e Varejo** via **Buscapé**, com filtro de categoria e jogo base.
   - Consolida o menor preço em `R$` entre todas as lojas em `monitor_lojas/saida/precos_lojas.csv`.
3. **Monitoramento de Trocas (`monitor_trocas/`) e Leilões (`monitor_leiloes/`):** coleta anúncios ativos de `/mercado-de-trocas` e `/leiloes` da Nerdolada (com data/hora de expiração e quantidade de lances).
4. **Alertas de "Muito Barato":**
   - **Em Reais (`REAIS`):** avisa quando um jogo (fora da coleção) teve queda `>= 15%` frente à coleta anterior, está `>= 20%` abaixo da mediana de 90 dias ou `>= 20%` abaixo da 2ª loja mais barata.
   - **Em Nerdoletas (`NERDOLETAS`):** considera **todos os anúncios do Mercado de Trocas** e **apenas leilões que expiram nas próximas 24 horas**, alertando quando a relação `R$/Nerdoleta` supera em `>= 35%` a mediana de mercado.
5. **Visão Unificada na Raiz:** gera o arquivo `comparacao_unificada.csv` diretamente na raiz do projeto com a coluna `origem` (`troca` ou `leilao`) e imprime o resumo no terminal.

---

## Estrutura do Projeto

```text
boardgames/
├── executar.py                       # Comando único (executa tudo de ponta a ponta)
├── comparador.py                     # Comparação unificada, filtro da coleção e alertas
├── notificador.py                    # Envio do resumo diário e CSV anexo por e-mail (SMTP)
├── comparacao_unificada.csv          # Saída unificada na raiz (ignorada no .gitignore)
├── requirements.txt                  # Dependências Python do projeto
├── .github/workflows/
│   └── monitor_diario.yml            # Automação diária no GitHub Actions (com e-mail)
├── .env                              # Credenciais locais da API da Ludopedia (ignorado no .gitignore)
├── .gitignore                        # Ignora todos *.csv, __pycache__, .env e caches
├── colecao/
│   ├── __init__.py
│   ├── ludopedia_colecao.py          # Consulta oficial da coleção (Tenho e Favoritos)
│   └── saida/
│       └── colecao_ludopedia.csv
├── monitor_lojas/
│   ├── __init__.py
│   ├── atualizar_top_jogos.py        # Insere o Top 1000 do ranking da Ludopedia em jogos.py (sem remover)
│   ├── config.py                     # Configurações, carregamento do .env e limiares de alerta
│   ├── jogos.py                      # Lista de jogos monitorados (sincronizada automaticamente)
│   ├── parser.py                     # Filtros anti-expansão, anti-acessório e anti-leilão
│   ├── lojas.py                      # Extratores: Ludopedia API, RadarTabuleiro e Buscapé
│   ├── coletor.py                    # Coleta multi-loja com cache 24h e histórico de preços
│   ├── main.py                       # CLI individual do monitoramento de lojas
│   └── saida/
│       └── precos_lojas.csv          # Menores preços consolidados entre todas as lojas
├── monitor_trocas/
│   ├── __init__.py
│   ├── nerdolada_trocas.py           # Scraper de /mercado-de-trocas
│   └── saida/
│       ├── nerdolada_trocas.csv
│       └── nerdolada_trocas_menores.csv
├── monitor_leiloes/
│   ├── __init__.py
│   ├── nerdolada_leiloes.py          # Scraper de /leiloes (com data/hora de expiração)
│   └── saida/
│       └── nerdolada_leiloes.csv
└── tests/
    └── test_boardgames.py            # Testes unitários offline
```

---

## Requisitos e Configuração

- **Python 3.11+**
- Dependências:

```bash
pip install -r requirements.txt
# Opcional (apenas se rodar Ludopedia sem LUDOPEDIA_ACCESS_TOKEN):
pip install playwright && playwright install chromium
```

- **Token da API da Ludopedia:** configure no arquivo `.env` na raiz do projeto (não versionado no Git):

```env
LUDOPEDIA_APP_ID=...
LUDOPEDIA_APP_KEY=...
LUDOPEDIA_ACCESS_TOKEN=...
LUDOPEDIA_USUARIO=hickbrisola
```

---

## Como Usar

Execute sempre a partir da raiz (`boardgames/`).

### Comando único (recomendado)

Executa todo o fluxo em sequência: **Coleção (`Tenho` + `Favoritos`) → Nerdolada Trocas → Nerdolada Leilões → Sincronização de jogos → Preços multi-loja → `comparacao_unificada.csv` + Alertas**:

```bash
py executar.py
```

Opções úteis do comando único:
```bash
py executar.py --force               # Ignora cache de 24h e recoleta preços de todas as lojas
py executar.py --so-comparar         # Apenas recalcula comparacao_unificada.csv e alertas com os CSVs locais
py executar.py --ordenar expiracao   # Ordena priorizando leilões próximos do vencimento
py executar.py --ordenar jogo        # Ordena alfabeticamente
py executar.py --incluir-colecao     # Mostra também jogos das abas Tenho e Favoritos
py executar.py --incluir-encerrados  # Inclui leilões já expirados
py executar.py --apenas-ludopedia    # Consulta apenas a Ludopedia (pula Amazon/ML/lojas)
py executar.py --enviar-email        # Envia o resumo e comparacao_unificada.csv por e-mail
py executar.py --enviar-email --somente-com-alertas
```

### Automação diária na nuvem (GitHub Actions)

O workflow [.github/workflows/monitor_diario.yml](file:///d:/Google%20Drive/Tools/Codes/boardgames/.github/workflows/monitor_diario.yml) executa o projeto automaticamente todos os dias às **09:00 (UTC-3)** e envia o resumo + `comparacao_unificada.csv` por e-mail, sem depender do PC ligado.

No repositório do GitHub, acesse **Settings → Secrets and variables → Actions → New repository secret** e configure:
- `LUDOPEDIA_ACCESS_TOKEN` (e opcionalmente `LUDOPEDIA_APP_ID`, `LUDOPEDIA_APP_KEY`)
- `SMTP_USER`: seu e-mail remetente (ex.: seu Gmail)
- `SMTP_PASSWORD`: **Senha de App** do Gmail (não a senha comum da conta)
- `EMAIL_DESTINO`: e-mail(s) destinatário(s) separados por vírgula
- *(Opcional)* `SMTP_HOST` (padrão `smtp.gmail.com`) e `SMTP_PORT` (padrão `465`)

### Scripts individuais (opcional)

```bash
py colecao/ludopedia_colecao.py
py -m monitor_lojas.atualizar_top_jogos          # adiciona Top 1000 da Ludopedia (sem remover)
py -m monitor_lojas.atualizar_top_jogos --dry-run
py -m monitor_lojas.main --jogo "Wingspan" --force
py monitor_trocas/nerdolada_trocas.py
py monitor_leiloes/nerdolada_leiloes.py
```

---

## Testes

```bash
py -m unittest discover -s tests -v
```
