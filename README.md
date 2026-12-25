# Monitor e Comparador Unificado de Board Games

Ferramenta em Python para monitorar preços de jogos de tabuleiro base em **múltiplas lojas brasileiras**, cruzar com o **Mercado de Trocas**, **Leilões**, **Nerdopedia** e **Caixas Premiadas** da **Nerdolada**, filtrar sua coleção da **Ludopedia** (`Tenho` e `Favoritos`), destacar a **Lista de Desejos** e enviar um **resumo diário por e-mail** com gráfico de distribuição de preços das caixas e análise por IA.

---

## O que o projeto faz

1. **Coleção e Lista de Desejos (`colecao/`):**
   - Consulta a API oficial da Ludopedia para as abas `Tenho`, `Favoritos` e `Lista de Desejos`, salvando em `colecao/saida/colecao_ludopedia.csv`.
   - **Filtra `Tenho` e `Favoritos`** dos alertas por padrão e **destaca a `Lista de Desejos`** sempre que surge leilão, troca ou preço bom.

2. **Monitoramento Multi-Loja (`monitor_lojas/`):**
   - **Ludopedia (API oficial `/api/v1/anuncios`):** prioriza venda direta de jogos base com validação de página, aliases de nomes conhecidos e **fallback automático para leilões** (`vl_proximo_lance`) quando não há venda direta disponível. Inclui controle global de taxa e cooldown em caso de HTTP 429.
   - **RadarTabuleiro e Mesa do Rudi:** Mercado Livre, Amazon e dezenas de lojas especializadas brasileiras (incluindo mediana de 90 dias e menor histórico).
   - **API do Mercado Livre (`meli_auth.py`):** renovação automática de token OAuth (`refresh_token` → `client_credentials`).
   - **Buscapé, Quadrado ao Cubo e Fácil Shopping:** busca direta com filtros anti-acessório, anti-expansão e anti-mídia (DVD, livros, HQs).
   - **SerpApi (Google Shopping BR):** acionada apenas como **fallback** quando nenhuma loja acima retorna preço, com filtros rígidos contra lojas digitais/chaves, locadoras, peças de reposição, moeda diferente de Real (`BRL`/`R$`), envio internacional e casamento por palavra inteira.
   - **Preço Manual (`precos_manuais.py`):** fallback de **último recurso** versionado no Git para jogos sem preço em nenhuma fonte online.
   - **Fila priorizada e paralelismo controlado:** prioriza jogos de `trocas → leilões → caixas → desejos → nerdopedia → restantes` (sem preço ou mais antigos primeiro), com escrita atômica e checkpoints em `monitor_lojas/saida/precos_lojas.csv`.

3. **Nerdolada (`monitor_trocas/`, `monitor_leiloes/`, `monitor_nerdopedia/` e `monitor_caixas/`):**
   - **Trocas e Leilões:** coleta anúncios ativos de `/mercado-de-trocas` e `/leiloes` (com data/hora de expiração e lances).
   - **Nerdopedia (`/jogos`):** coleta médias reais de leilões encerrados para calcular a referência principal de conversão `R$/NL` e `NL/R$` (com trocas anunciadas como fallback).
   - **Caixas Premiadas (`/caixas-premiadas`):** avalia cada caixa (incluindo otimizador para caixas **À La Carte**, escolhendo os jogos mais valiosos por grupo). Uma caixa só **vale a pena** se a **média dos jogos > preço da caixa** e o **menor jogo >= 50% do preço da caixa**. Calcula também a **% de chance de sair um jogo acima do valor pago**.

4. **Alertas de "Muito Barato" (`comparador.py`):**
   - **Em Reais (`REAIS`):** alerta quando há queda `>= 15%` frente à coleta anterior, `>= 20%` abaixo da mediana 90d ou `>= 20%` abaixo da 2ª loja — com teto de sanidade descartando descontos suspeitos (`> 70%` ou `< R$ 25` frente à referência `> R$ 120`).
   - **Em Nerdoletas (`NERDOLETAS`):** considera todas as trocas e apenas leilões que expiram em até **24h**, alertando quando `R$/NL` supera em `>= 35%` a mediana de referência.

5. **E-mail HTML/Texto (`notificador.py` + `analise_ia.py`):**
   - Enviado **sem anexos CSV** (e sem gerar `comparacao_unificada.csv`), com retry automático SMTP em falhas transitórias.
   - Ordem das seções:
     1. **Cards de resumo** (`Alertas NL`, `Alertas R$`, `Ref. 1 NL`, `Ref. R$ 1`, `Sem preço`)
     2. **Caixas Premiadas Nerdolada** — inclui **gráfico horizontal de distribuição de preços** de cada jogo da caixa (verde `>= caixa`, âmbar `50%–99%`, vermelho `< 50%`)
     3. **Muito barato em Nerdoletas** (`R$/NL · NL/R$`)
     4. **Lista de Desejos**
     5. **Muito barato em Reais** (Top 10 maiores descontos, mantendo o total no card e título)
     6. **Cards finais de precificação** (`Prioritários sem preço` e `Cobertura geral`) + lista de prioritários sem preço
     7. **Análise por IA** no final do e-mail (via **Google Gemini** `gemini-3-flash-preview` com fallback automático entre modelos quando `GEMINI_API_KEY` está configurada, ou análise heurística local caso contrário).

---

## Estrutura do Projeto

```text
boardgames/
├── executar.py                       # Comando único (executa tudo de ponta a ponta)
├── comparador.py                     # Comparação unificada, filtro da coleção e alertas
├── notificador.py                    # E-mail HTML/texto com gráficos, cards e retry SMTP
├── analise_ia.py                     # Análise executiva por IA (Gemini + fallback automático)
├── requirements.txt                  # Dependências Python (requests, beautifulsoup4)
├── .github/workflows/
│   └── monitor_diario.yml            # Automação diária no GitHub Actions (09:00 UTC-3)
├── .env                              # Credenciais locais (ignorado no .gitignore)
├── .gitignore                        # Ignora *.csv, __pycache__, .env e caches temporários
├── colecao/
│   ├── ludopedia_colecao.py          # Consulta oficial (Tenho, Favoritos e Lista de Desejos)
│   └── saida/
├── monitor_lojas/
│   ├── atualizar_top_jogos.py        # Adiciona Top 1000 da Ludopedia em jogos.py (sem remover)
│   ├── config.py                     # Configurações, .env e limiares de alerta
│   ├── jogos.py                      # Lista de jogos monitorados (sincronizada automaticamente)
│   ├── parser.py                     # Aliases, filtro de jogo base e fallback de leilões
│   ├── lojas.py                      # Extratores multi-loja + filtros moeda/exterior/digitais
│   ├── meli_auth.py                  # Renovação automática do token OAuth do Mercado Livre
│   ├── precos_manuais.py             # Preços manuais (fallback de último recurso)
│   ├── coletor.py                    # Coleta paralela com cache 24h, checkpoints e escrita atômica
│   ├── main.py                       # CLI individual do monitoramento de lojas
│   └── saida/
├── monitor_trocas/
│   └── nerdolada_trocas.py           # Scraper de /mercado-de-trocas
├── monitor_leiloes/
│   └── nerdolada_leiloes.py          # Scraper de /leiloes (ordenado por expiração)
├── monitor_nerdopedia/
│   └── nerdolada_jogos.py            # Scraper de /jogos (média real de leilões encerrados)
├── monitor_caixas/
│   └── nerdolada_caixas.py           # Análise de Caixas Premiadas e otimizador À La Carte
└── tests/
    └── test_boardgames.py            # Suíte completa de testes unitários offline
```

---

## Requisitos e Configuração

- **Python 3.11+**
- Dependências:

```bash
pip install -r requirements.txt
```

- **Variáveis no `.env`** (na raiz do projeto, não versionado no Git):

```env
# Ludopedia (obrigatório para coleção e API oficial de anúncios)
LUDOPEDIA_APP_ID=...
LUDOPEDIA_APP_KEY=...
LUDOPEDIA_ACCESS_TOKEN=...
LUDOPEDIA_USUARIO=hickbrisola

# E-mail (SMTP Gmail com Senha de App)
SMTP_HOST=smtp.gmail.com
SMTP_PORT=465
SMTP_USER=seuemail@gmail.com
SMTP_PASSWORD=xxxx xxxx xxxx xxxx
EMAIL_DESTINO=seuemail@gmail.com

# Opcionais
MELI_CLIENT_ID=...
MELI_CLIENT_SECRET=...
MELI_REDIRECT_URI=https://localhost
MELI_REFRESH_TOKEN=...
SERPAPI_KEY=...
GEMINI_API_KEY=...
GEMINI_MODEL=gemini-3-flash-preview
```

---

## Como Usar

Execute sempre a partir da raiz (`boardgames/`).

### Comando único (recomendado)

```bash
py -B executar.py --enviar-email
```

Opções úteis:
```bash
py -B executar.py --force                      # Ignora cache de 24h e recoleta todos os preços
py -B executar.py --so-comparar                # Recalcula alertas usando os CSVs locais em cache
py -B executar.py --so-caixas --enviar-email   # Executa apenas a análise das Caixas Premiadas
py -B executar.py --sem-caixas                 # Pula a análise das Caixas Premiadas
py -B executar.py --sem-nerdopedia             # Pula a coleta de médias em /jogos
py -B executar.py --ordenar expiracao          # Ordena priorizando leilões próximos do vencimento
py -B executar.py --incluir-colecao            # Mantém jogos de Tenho e Favoritos nos resultados
py -B executar.py --apenas-ludopedia           # Consulta apenas a Ludopedia
py -B executar.py --workers 5                  # Define workers paralelos na coleta multi-loja
py -B executar.py --enviar-email --somente-com-alertas
```

### Automação diária na nuvem (GitHub Actions)

O workflow [.github/workflows/monitor_diario.yml](file:///d:/Google%20Drive/Tools/Codes/boardgames/.github/workflows/monitor_diario.yml) executa automaticamente todos os dias às **09:00 (UTC-3)**, em todo `push` na branch `main` e sob demanda (`workflow_dispatch`, com opção de rodar apenas **Caixas Premiadas**).

Configure em **Settings → Secrets and variables → Actions**:
- Obrigatórios: `LUDOPEDIA_ACCESS_TOKEN`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_DESTINO`
- Opcionais: `LUDOPEDIA_APP_ID`, `LUDOPEDIA_APP_KEY`, `MELI_*`, `SERPAPI_KEY`, `GEMINI_API_KEY`, `SMTP_HOST`, `SMTP_PORT`

### Scripts individuais

```bash
py -B colecao/ludopedia_colecao.py
py -B -m monitor_lojas.atualizar_top_jogos          # adiciona Top 1000 da Ludopedia (sem remover)
py -B -m monitor_lojas.main --jogo "Wingspan" --force
py -B monitor_trocas/nerdolada_trocas.py
py -B monitor_leiloes/nerdolada_leiloes.py
py -B monitor_nerdopedia/nerdolada_jogos.py
py -B monitor_caixas/nerdolada_caixas.py
```

---

## Testes

```bash
py -B -m unittest discover -s tests -v
```
