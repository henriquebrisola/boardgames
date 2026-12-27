---
name: actions-perf-analyst
description: >-
  Aciona um subagente do Antigravity especializado em analisar o tempo de execução
  e os logs dos workflows do GitHub Actions (monitor_diario.yml) do projeto Board Games,
  identificando gargalos reais e retornando recomendações acionáveis para o agente
  principal iterar no código.
---

# GitHub Actions Performance Analyst (Agente Antigravity)

Use esta skill sempre que o usuário pedir para analisar a performance das execuções
no GitHub Actions, investigar lentidão no workflow `monitor_diario.yml` ou iterar
otimizações com base nos logs reais da nuvem.

## Procedimento

1. **Definir o subagente especializado (`define_subagent`):**
   - `Name`: `actions_perf_analyst`
   - `EnableWriteTools`: `true` (necessário para consultar a API/CLI do GitHub Actions via `run_command` em modo leitura; o subagente NÃO deve editar arquivos do projeto).
   - `SystemPrompt`: instruir o subagente a coletar métricas reais das últimas execuções de `henriquebrisola/boardgames` (`monitor_diario.yml`), analisar tempos por job/step e logs (`[PERF]`, `[RATE LIMIT]`, `[CACHE]`, `[SERPAPI]`, timeouts), cruzar com o código-fonte do repositório e retornar um diagnóstico objetivo com:
     - Tabela comparativa das últimas 5 execuções (duração total, evento, conclusão, tempo de cada step);
     - Top 3–5 gargalos reais comprovados pelos logs/tempos;
     - Propostas concretas de otimização apontando arquivo, função e ganho estimado.

2. **Coleta de dados do GitHub Actions (executada pelo subagente):**
   - Com o plugin oficial do GitHub instalado (`gh` no PATH ou `C:\Users\henri\.gemini\config\plugins\github\skills\github\scripts\gh.cmd` no Windows):
     - Listar execuções recentes: `gh run list -R henriquebrisola/boardgames -w monitor_diario.yml -L 8 --json databaseId,event,status,conclusion,createdAt,updatedAt`
     - Inspecionar tempos de jobs/steps: `gh api repos/henriquebrisola/boardgames/actions/runs/{run_id}/jobs`
     - Baixar e filtrar logs da execução mais recente: `gh run view {run_id} -R henriquebrisola/boardgames --log` procurando por `[PERF]`, `[RATE LIMIT]`, `[CACHE`, `[PROGRESSO]`, `[SERPAPI]`, `[OUTLIERS]` e `[IA]`.
   - Caso `gh` não esteja disponível, usar a API pública REST para tempos de runs/jobs e informar a indisponibilidade dos logs.

3. **Iteração no código (agente principal):**
   - Ao receber o relatório do subagente `actions_perf_analyst`, o agente principal apresenta os achados ao usuário e aplica as otimizações priorizadas, validando com `py -B -m unittest discover -s tests -v`.
