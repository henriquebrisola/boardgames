# Monitor de Preços — Ludopedia (`ludopedia_monitor`)

Script modular em Python para consultar localmente ofertas de jogos de tabuleiro na loja da **Ludopedia** (`https://ludopedia.com.br/loja/bg`), **desconsiderar leilões**, **filtrar apenas jogos base** (excluindo acessórios, componentes avulsos e expansões), **identificar a condição** (`novo`, `usado` ou `nao_informado`), **priorizar o menor preço** e exportar os resultados para `CSV`.

---

## Estrutura do Projeto

```text
ludopedia_monitor/
├── config.py     # Configurações, rota da loja, delays, filtros e palavras-chave
├── jogos.py      # Lista de jogos a consultar (nome e URL opcional)
├── parser.py     # Normalização de texto, filtro de leilão/jogo base, condição e parse HTML
├── coletor.py    # Montagem de URL, coleta via requests ou Playwright e exportação CSV
├── main.py       # Orquestração da execução, logs e resumo no terminal
└── README.md     # Documentação do projeto