from pathlib import Path

BASE_DIR: Path = Path(__file__).resolve().parent

# Ativado para renderizar o JavaScript da loja da Ludopedia via navegador
USAR_PLAYWRIGHT: bool = True

# Rota base para BoardGames na loja ("/loja/bg" ou "/loja")
ROTA_LOJA_BG: str = "/loja/bg"

# Ordenação padrão na loja ("P" = menor preço ou "V" = recentes)
ORDENACAO_LOJA: str = "P"

# Filtra apenas anúncios de venda direta (tp_anuncio=V), evitando leilões na paginação
APENAS_VENDA_DIRETA: bool = True

# Caminho de saída do CSV com os menores preços encontrados
CAMINHO_CSV: Path = BASE_DIR / "saida" / "precos_ludopedia.csv"

# Caminho do HTML de diagnóstico quando '.grid-loja' não vem no requests
CAMINHO_DEBUG_HTML: Path = BASE_DIR / "saida" / "debug_sem_grid.html"

# Intervalo aleatório (em segundos) entre consultas para reduzir chance de bloqueio
DELAY_MIN_SEGUNDOS: float = 2.0
DELAY_MAX_SEGUNDOS: float = 3.8

HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}

AUCTION_KEYWORDS: tuple[str, ...] = ("leilão", "leilao", "lance", "arremate")
NEW_KEYWORDS: tuple[str, ...] = ("novo", "lacrado")
USED_KEYWORDS: tuple[str, ...] = ("usado", "seminovo", "semi-novo", "brechó", "brecho")

# Termos no título que indicam acessório, componente, organizador, expansão ou complemento
NON_BASE_KEYWORDS: tuple[str, ...] = (
    "player sheet",
    "player sheets",
    "folha",
    "folhas",
    "caneta",
    "canetas",
    "sleeve",
    "sleeves",
    "insert",
    "inserts",
    "playmat",
    "tapete",
    "dado",
    "dados",
    "token",
    "tokens",
    "ficha",
    "fichas",
    "moeda",
    "moedas",
    "marcador",
    "marcadores",
    "organizador",
    "organizer",
    "bandeja",
    "tambor",
    "miniatura",
    "miniaturas",
    "bolachinha",
    "bolachinhas",
    "recursos 3d",
    "kit de componentes",
    "kit melhorias",
    "tile grid",
    "chaves 3d",
    "impressao 3d",
    "3d",
    "pacote",
    "promo",
    "promocional",
    "expansao",
    "expansão",
    "extensao",
    "extensão",
    "acessorio",
    "acessório",
    "bag",
    "bolsa",
)

# Sinais explícitos no subtítulo de que o anúncio não é o jogo base completo
SUBTITLE_NON_BASE_KEYWORDS: tuple[str, ...] = (
    "nao acompanha o jogo",
    "não acompanha o jogo",
    "porta token",
    "impressao 3d",
    "impressão 3d",
    "acessorio",
    "acessório",
    "expansao",
    "expansão",
    "sleeve",
    "insert",
    "combo jogos",
    "conjunto de jogos",
)

# Palavras seguras que podem aparecer como sufixo/observação no título do jogo base
SAFE_TITLE_SUFFIX_TOKENS: frozenset[str] = frozenset(
    {
        "pt",
        "br",
        "pt-br",
        "ptbr",
        "en",
        "ing",
        "ingles",
        "portugues",
        "nacional",
        "importado",
        "importada",
        "lacrado",
        "lacrada",
        "novo",
        "nova",
        "usado",
        "usada",
        "seminovo",
        "seminova",
        "sleevado",
        "sleevada",
        "sleevados",
        "sleevadas",
        "base",
        "jogo",
        "completo",
        "completa",
        "edicao",
        "ed",
        "1a",
        "2a",
        "3a",
        "4a",
        "pronta",
        "entrega",
        "galapagos",
        "devir",
        "grok",
        "papergames",
        "meeplebr",
        "mosaico",
        "conclave",
        "bucaneiros",
        "across",
        "calamity",
        "gears",
    }
)