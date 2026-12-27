# Monitor e Comparador Unificado de Board Games

Ferramenta em Python para monitorar preços de jogos de tabuleiro base em **múltiplas lojas brasileiras**, cruzar com o **Mercado de Trocas**, **Leilões**, **Nerdopedia** e **Caixas Premiadas** da **Nerdolada**, filtrar sua coleção da **Ludopedia** (`Tenho` e `Favoritos`), destacar a **Lista de Desejos** e publicar um **painel HTML interativo no GitHub Pages** com seções retráteis, gráficos por caixa, análise por IA e botão de atualização sob demanda.

---

## O que o projeto faz

1. **Coleção e Lista de Desejos (`colecao/`):**
   - Consulta a API oficial da Ludopedia para as abas `Tenho`, `Favoritos` e `Lista de Desejos`, salvando em `colecao/saida/colecao_ludopedia.csv`.
   - **Filtra `Tenho` e `Favoritos`** dos alertas por padrão e **destaca a `Lista de Desejos`** sempre que surge leilão, troca ou preço bom.

2. **Monitoramento Multi-Loja (`monitor_lojas/`):**
   - **Ludopedia (API oficial `/api/v1/anuncios`):** prioriza venda direta de jogos base com validação de página, aliases de nomes conhecidos e **fallback seletivo para leilões** (`vl_proximo_lance`, acionado para jogos prioritários ou quando `id_jogo` é identificado). Inclui controle adaptativo **AIMD** (`0,60s` inicial, sobe `×1,5` até `1,50s` em 429 e reduz gradualmente após 25 sucessos) com cooldown imediato (`45s`).
   - **RadarTabuleiro, Mesa do Rudi e Fácil Shopping:** Mercado Livre, Amazon e dezenas de lojas especializadas brasileiras (incluindo mediana de 90 dias e menor histórico).
   - **API do Mercado Livre (`meli_auth.py`):** renovação automática de token OAuth (`refresh_token` → `client_credentials`).
   - **Buscapé e Quadrado ao Cubo (fallback):** acionados apenas quando as fontes principais não retornam oferta, economizando milhares de requisições HTTP sem perder cobertura de jogos exclusivos.
   - **SerpApi (Google Shopping BR — fallback):** acionada apenas quando nenhuma loja acima retorna preço, com filtros rígidos contra lojas digitais/chaves, locadoras, peças de reposição, moeda diferente de Real (`BRL`/`R$`), envio internacional e casamento por palavra inteira.
   - **Preço Manual (`precos_manuais.py`):** fallback de **último recurso** versionado no Git para jogos sem preço em nenhuma fonte online.
   - **Fila priorizada, orçamento escalonado e cache positivo/negativo (24h):** prioriza `trocas → leilões → caixas → desejos → nerdopedia → restantes` com escrita atômica e checkpoints em `monitor_lojas/saida/precos_lojas.csv`. No modo incremental (sem `--force`), limita cada execução a `MAX_JOGOS_POR_EXECUCAO = 220` (sempre mantendo 100% dos prioritários), evitando picos de 24h, e registra jogos sem oferta no **cache negativo** (`sem_oferta_cache.json`, TTL 24h).

3. **Nerdolada (`monitor_trocas/`, `monitor_leiloes/`, `monitor_nerdopedia/` e `monitor_caixas/`):**
   - **Trocas e Leilões:** coleta anúncios ativos de `/mercado-de-trocas` e `/leiloes` (com data/hora de expiração e lances).
   - **Nerdopedia (`/jogos`):** coleta médias reais de leilões encerrados para calcular a referência principal de conversão `R$/NL` e `NL/R$` (com trocas anunciadas como fallback).
   - **Caixas Premiadas (`/caixas-premiadas`):** avalia cada caixa (incluindo otimizador para caixas **À La Carte**, escolhendo os jogos mais valiosos por grupo). Uma caixa só **vale a pena** se a **média dos jogos > preço da caixa** e o **menor jogo >= 50% do preço da caixa**. Calcula também a **% de chance de sair um jogo acima do valor pago**.

4. **Alertas de "Muito Barato" (`comparador.py`):**
   - **Em Reais (`REAIS`):** alerta quando há queda `>= 15%` frente à coleta anterior, `>= 20%` abaixo da mediana 90d ou `>= 20%` abaixo da 2ª loja — com teto de sanidade descartando descontos suspeitos (`> 70%` ou `< R$ 25` frente à referência `> R$ 120`).
   - **Em Nerdoletas (`NERDOLETAS`):** considera todas as trocas e apenas leilões que expiram em até **24h**, alertando quando `R$/NL` supera em `>= 35%` a mediana de referência.

5. **Painel HTML Interativo no GitHub Pages (`painel_html.py` + `analise_ia.py`) e Alertas de Outliers (`alerta_outliers.py`):**
   - Gera `site/index.html` e publica automaticamente a cada **4 horas** em **`https://henriquebrisola.github.io/boardgames/`** (horário ajustado ao fuso do navegador).
   - **Todas as seções vêm fechadas por padrão** (`<details>/<summary>`) com **links clicáveis nos gráficos de distribuição de preços das caixas**, botões **Abrir todas / Fechar todas**, **KPIs clicáveis** e **filtro de busca em tempo real**.
   - **E-mail exclusivo para outliers (`alerta_outliers.py`):** envia e-mail enxuto (com deduplicação de 24h) **apenas** quando surge uma oportunidade muito acima do normal:
     - **Caixa Premiada** aprovada com média `>= 1,40x` o valor pago ou chance `>= 75%`;
     - **Nerdoletas** (troca ou leilão `<= 24h`) com vantagem `>= 75%` acima da mediana `R$/NL`;
     - **Venda em Reais** com desconto `>= 45%` (dentro do teto de sanidade `<= 70%`).
   - **Execução condicional e Agente de Performance Antigravity (`.agents/skills/actions-perf-analyst/`):** pula etapas já frescas em cache (coleção `< 6h`, Nerdopedia `< 24h`, preços `< 24h`), registra `[PERF]` nos logs de cada etapa e permite acionar o agente `actions-perf-analyst` no Antigravity para inspecionar os tempos/logs reais do GitHub Actions e propor otimizações.
   - **Botão "Atualizar dados" (Refresh):** permite atualização anônima com 1 clique via **Cloudflare Worker** (`REFRESH_WEBHOOK_URL`, com CORS e cooldown de 10 min) ou, caso não configurado, via Personal Access Token salvo no `localStorage` do navegador.

---

## Arquitetura e Fluxo

### Arquitetura Geral

```mermaid
flowchart TD
    subgraph FontesExternas["Fontes Externas"]
        LudoAPI["Ludopedia API (Colecao + Anuncios + Fallback Leiloes)"]
        Varejo["Lojas BR (RadarTabuleiro, Mesa do Rudi, Buscape, Quadrado ao Cubo, Facil Shopping, ML API)"]
        Serp["SerpApi Google Shopping BR (Fallback)"]
        Manual["precos_manuais.py (Ultimo Recurso)"]
        Nerd["Nerdolada (Trocas, Leiloes, Nerdopedia /jogos, Caixas Premiadas)"]
        Gemini["Google Gemini API (gemini-3-flash-preview + Fallback)"]
    end

    subgraph Pipeline["Pipeline Python (executar.py)"]
        Col["colecao/ludopedia_colecao.py (Tenho, Favoritos, Desejos)"]
        Scrapers["monitor_trocas + monitor_leiloes + monitor_nerdopedia"]
        Coletor["monitor_lojas/coletor.py (Fila Priorizada + Cache Positivo/Negativo 24h)"]
        Filtros["Filtros: Jogo Base, Aliases, Sem Digitais/Locadoras, Apenas BRL, Sem Exterior, Palavra Inteira"]
        Comparador["comparador.py (Ref. R$/NL, Alertas NL <=24h, Alertas R$ <=70%, Lista de Desejos)"]
        Caixas["monitor_caixas/nerdolada_caixas.py (Media > Caixa, Menor >=50%, Otimizador A La Carte)"]
        IA["analise_ia.py (Resumo Executivo IA ou Heuristico)"]
        Painel["painel_html.py (site/index.html com Secoes Retrateis + Graficos com Links)"]
        Outliers["alerta_outliers.py (E-mail Deduplicado Apenas para Outliers)"]
    end

    subgraph Nuvem["Automacao e Publicacao"]
        GHA["GitHub Actions (Cron 4h Incremental, Push main, Dispatch)"]
        Pages["GitHub Pages (henriquebrisola.github.io/boardgames)"]
        Worker["Cloudflare Worker (boardgames-refresh: CORS + Cooldown 10m)"]
        Email["SMTP (Alertas de Outliers)"]
        User["Usuario / Acesso Anonimo (Navegador)"]
    end

    LudoAPI --> Col
    LudoAPI --> Coletor
    Varejo --> Coletor
    Serp --> Coletor
    Manual --> Coletor
    Coletor --> Filtros

    Nerd --> Scrapers
    Nerd --> Caixas

    Col --> Comparador
    Scrapers --> Comparador
    Filtros --> Comparador
    Filtros --> Caixas

    Comparador --> IA
    Caixas --> IA
    Comparador --> Painel
    Caixas --> Painel
    IA --> Painel
    Comparador --> Outliers
    Caixas --> Outliers

    GHA --> Pipeline
    Painel --> Pages
    Outliers --> Email
    User --> Pages
    User -- "Botao Atualizar dados" --> Worker
    Worker -- "POST workflow_dispatch + GET status" --> GHA
```

### Fluxo de Execução Ponta a Ponta (`executar.py`)

```mermaid
flowchart TD
    Start(["Inicio: executar.py"]) --> Step1["1. Coletas Iniciais em Paralelo: Colecao (cache 6h), Trocas, Leiloes, Caixas e Nerdopedia (cache 24h)"]
    Step1 --> Step3["2. Sincroniza monitor_lojas/jogos.py (mantem historico, ignora Tenho/Favoritos)"]
    Step3 --> Step4["3. Filtra Caches 24h (precos_lojas.csv + sem_oferta_cache.json) e Ordena por Prioridade"]
    Step4 --> Step5["4. Coleta Multi-Loja Paralela: Ludopedia (1.1s/45s) + RadarTabuleiro + Mesa do Rudi + Facil Shopping"]

    Step5 --> FallbackCheck{"Encontrou preco nas lojas principais?"}
    FallbackCheck -- "Sim" --> SaveCache["Salva em precos_lojas.csv"]
    FallbackCheck -- "Nao" --> SerpTry["Fallbacks: Buscape -> Quadrado ao Cubo -> SerpApi BR -> precos_manuais.py"]
    SerpTry --> SerpFound{"Encontrou oferta?"}
    SerpFound -- "Sim" --> SaveCache
    SerpFound -- "Nao" --> SaveNeg["Registra em sem_oferta_cache.json (24h)"]

    SaveCache --> Step6["5. Comparador Unificado: filtra Tenho/Favoritos, calcula Ref. R$/NL via Leiloes Encerrados"]
    SaveNeg --> Step6
    Step6 --> Step7["6. Avalia Caixas Premiadas (Media > Preco, Menor >= 50%, % Chance > Pago, A La Carte)"]
    Step7 --> Step8["7. Analise por IA (Gemini 3 Flash Preview -> fallback modelos -> analise local)"]
    Step8 --> Step9["8. Gera site/index.html (6 secoes retrateis fechadas + graficos com links)"]
    Step9 --> Step10["9. alerta_outliers.py: envia e-mail apenas para outliers ineditos (cooldown 24h)"]
    Step10 --> Deploy(["Deploy automatico no GitHub Pages"])
```

### Sequência do Refresh Anônimo (Cloudflare Worker)

```mermaid
sequenceDiagram
    actor Visitante as Visitante Anonimo
    participant Pages as GitHub Pages (index.html)
    participant Worker as Cloudflare Worker (GH_TOKEN secreto)
    participant GH as GitHub Actions API

    Visitante->>Pages: Clica em "Atualizar dados"
    Pages->>Worker: POST / (Origin: henriquebrisola.github.io)
    Worker->>Worker: Valida CORS / Origin
    Worker->>GH: GET /actions/workflows/monitor_diario.yml/runs?per_page=1

    alt Ja existe run em andamento (queued / in_progress)
        GH-->>Worker: status = in_progress
        Worker-->>Pages: 200 already_running
    else Ultimo run terminou ha menos de 10 min
        GH-->>Worker: updated_at recente
        Worker-->>Pages: 429 cooldown (aguarde X min)
    else Liberado para atualizar
        Worker->>GH: POST /dispatches (ref=main, forcar_precos=true)
        GH-->>Worker: 204 No Content
        Worker-->>Pages: 202 started
    end

    loop Polling a cada 10s
        Pages->>Worker: GET /status
        Worker->>GH: GET /runs?per_page=1
        GH-->>Worker: status / conclusion
        Worker-->>Pages: JSON { status, conclusion, html_url }
    end

    Pages->>Pages: status == completed -> window.location.reload()
```

---

## Estrutura do Projeto

```text
boardgames/
├── executar.py                       # Comando único (execução condicional, perfilamento e painel)
├── comparador.py                     # Comparação unificada, filtro da coleção e alertas
├── painel_html.py                    # Gerador do painel HTML interativo (GitHub Pages)
├── alerta_outliers.py                # Notificação por e-mail exclusiva para outliers (deduplicada)
├── analise_ia.py                     # Análise executiva por IA (Gemini + fallback automático)
├── .agents/skills/actions-perf-analyst/
│   └── SKILL.md                      # Skill/agente Antigravity de análise de performance do Actions
├── requirements.txt                  # Dependências Python (requests, beautifulsoup4)
├── .github/workflows/
│   └── monitor_diario.yml            # Automação diária + deploy no GitHub Pages
├── worker/                           # Cloudflare Worker para refresh anônimo (sem token no navegador)
│   ├── wrangler.jsonc
│   └── src/index.js
├── .env                              # Credenciais locais (ignorado no .gitignore)
├── .gitignore                        # Ignora *.csv, site/, __pycache__, .env e caches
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
py -B executar.py
```

Ao terminar, abra `site/index.html` no navegador.

Opções úteis:
```bash
py -B executar.py --force                      # Ignora cache de 24h e recoleta todos os preços
py -B executar.py --so-comparar                # Recalcula alertas e regenera site/index.html com os CSVs locais
py -B executar.py --so-caixas                  # Executa apenas a análise das Caixas Premiadas e gera o painel
py -B executar.py --sem-caixas                 # Pula a análise das Caixas Premiadas
py -B executar.py --sem-nerdopedia             # Pula a coleta de médias em /jogos
py -B executar.py --sem-painel                 # Não gera site/index.html
py -B executar.py --sem-outliers-email         # Não envia e-mail de outliers
py -B executar.py --ordenar expiracao          # Ordena priorizando leilões próximos do vencimento
py -B executar.py --incluir-colecao            # Mantém jogos de Tenho e Favoritos nos resultados
py -B executar.py --apenas-ludopedia           # Consulta apenas a Ludopedia
py -B executar.py --workers 5                  # Define workers paralelos na coleta multi-loja
```

### Automação diária e GitHub Pages

O workflow [.github/workflows/monitor_diario.yml](.github/workflows/monitor_diario.yml) executa automaticamente **a cada 4 horas** (modo incremental), em todo `push` na branch `main` e sob demanda (inclusive pelo botão **Atualizar dados** no próprio painel).

1. **Ativar o GitHub Pages (uma única vez):**
   No repositório do GitHub, acesse **Settings → Pages → Build and deployment → Source** e selecione **GitHub Actions**.
2. **Secrets do repositório** (**Settings → Secrets and variables → Actions**):
   - Obrigatório: `LUDOPEDIA_ACCESS_TOKEN`
   - Opcionais: `LUDOPEDIA_APP_ID`, `LUDOPEDIA_APP_KEY`, `MELI_*`, `SERPAPI_KEY`, `GEMINI_API_KEY`
   - Opcionais (e-mail de outliers): `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_DESTINO`, `SMTP_HOST`, `SMTP_PORT`
3. **Ativar o botão "Atualizar dados" para qualquer acesso anônimo (Cloudflare Worker — gratuito):**
   - **Pelo painel web da Cloudflare (sem precisar de Node.js):** crie um Worker chamado `boardgames-refresh` em **Compute (Workers) → Workers & Pages**, cole o código de [worker/src/index.js](worker/src/index.js) e configure em **Settings → Variables and Secrets**:
     - Text: `GITHUB_REPO=henriquebrisola/boardgames`, `GITHUB_WORKFLOW=monitor_diario.yml`, `ALLOWED_ORIGIN=https://henriquebrisola.github.io`, `COOLDOWN_MINUTES=10`
     - Secret: `GH_TOKEN` (Fine-grained PAT do GitHub com **Actions: Read and write** apenas no repo `boardgames`)
   - **Ou via CLI (se tiver Node.js):**
     ```bash
     cd worker
     npx wrangler login
     npx wrangler secret put GH_TOKEN
     npx wrangler deploy
     ```
   - Copie a URL gerada (`https://boardgames-refresh.<seu-subdominio>.workers.dev`) e cadastre no GitHub em **Settings → Secrets and variables → Actions → Variables** como `REFRESH_WEBHOOK_URL`.
   - A partir daí, qualquer visitante pode clicar em **↻ Atualizar dados** sem login/token, protegido por CORS e cooldown de 10 minutos. *(Sem `REFRESH_WEBHOOK_URL`, o botão usa automaticamente o fallback com token salvo no `localStorage`.)*

---

## Testes

```bash
py -B -m unittest discover -s tests -v
```
