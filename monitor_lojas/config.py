import os
from pathlib import Path

BASE_DIR: Path = Path(__file__).resolve().parent
ROOT_DIR: Path = BASE_DIR.parent


def _carregar_env_local(caminho_env: Path) -> None:
    """Carrega variáveis de um arquivo .env local sem sobrescrever o ambiente atual."""
    if not caminho_env.exists():
        return
    for linha in caminho_env.read_text(encoding="utf-8").splitlines():
        texto = linha.strip()
        if not texto or texto.startswith("#") or "=" not in texto:
            continue
        chave, _, valor = texto.partition("=")
        chave = chave.strip()
        valor = valor.strip().strip('"').strip("'")
        if chave:
            os.environ.setdefault(chave, valor)


_carregar_env_local(ROOT_DIR / ".env")

# Credenciais oficiais da API da Ludopedia (carregadas via .env ou variáveis de ambiente)
LUDOPEDIA_APP_ID: str = os.environ.get("LUDOPEDIA_APP_ID", "").strip()
LUDOPEDIA_APP_KEY: str = os.environ.get("LUDOPEDIA_APP_KEY", "").strip()
LUDOPEDIA_ACCESS_TOKEN: str = os.environ.get("LUDOPEDIA_ACCESS_TOKEN", "").strip()
LUDOPEDIA_USUARIO: str = os.environ.get("LUDOPEDIA_USUARIO", "hickbrisola").strip()

# Credenciais OAuth opcionais da API oficial do Mercado Livre (developers.mercadolivre.com.br)
MELI_CLIENT_ID: str = os.environ.get("MELI_CLIENT_ID", "").strip()
MELI_CLIENT_SECRET: str = os.environ.get("MELI_CLIENT_SECRET", "").strip()
MELI_REDIRECT_URI: str = os.environ.get("MELI_REDIRECT_URI", "https://localhost").strip()
MELI_REFRESH_TOKEN: str = os.environ.get("MELI_REFRESH_TOKEN", "").strip()
MELI_ACCESS_TOKEN: str = os.environ.get("MELI_ACCESS_TOKEN", "").strip()

# Chave opcional da SerpApi (Google Shopping BR) — usada como fallback para jogos sem preço
SERPAPI_KEY: str = (
    os.environ.get("SERPAPI_KEY", "") or os.environ.get("SERPAPI_API_KEY", "")
).strip()

# Chave opcional do Google Gemini para análise por IA no painel
GEMINI_API_KEY: str = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL: str = (
    os.environ.get("GEMINI_MODEL", "gemini-3-flash-preview").strip()
    or "gemini-3-flash-preview"
)

# URL opcional do Cloudflare Worker para permitir refresh anônimo no GitHub Pages
REFRESH_WEBHOOK_URL: str = os.environ.get("REFRESH_WEBHOOK_URL", "").strip().rstrip("/")
PAINEL_PUBLIC_URL: str = (
    os.environ.get("PAINEL_PUBLIC_URL", "https://henriquebrisola.github.io/boardgames/").strip()
)

# Janelas de cache para execução incremental rápida (em horas)
CACHE_COLECAO_HORAS: float = 6.0
CACHE_NERDOPEDIA_HORAS: float = 24.0

# Limiares para notificação por e-mail exclusiva de OUTLIERS
OUTLIER_REAIS_DESCONTO_PCT: float = 45.0
OUTLIER_NERDOLETA_VANTAGEM_PCT: float = 75.0
OUTLIER_CAIXA_MEDIA_MULT: float = 1.40
OUTLIER_CAIXA_CHANCE_PCT: float = 75.0
OUTLIER_COOLDOWN_HORAS: float = 24.0
CAMINHO_OUTLIERS_CACHE: Path = BASE_DIR / "saida" / "outliers_notificados.json"

# Fallback para Playwright caso não haja ACCESS_TOKEN da API da Ludopedia
USAR_PLAYWRIGHT: bool = True

# Rota base para BoardGames na loja ("/loja/bg" ou "/loja")
ROTA_LOJA_BG: str = "/loja/bg"

# Ordenação padrão na loja ("P" = menor preço ou "V" = recentes)
ORDENACAO_LOJA: str = "P"

# Filtra apenas anúncios de venda direta (tp_anuncio=V), evitando leilões
APENAS_VENDA_DIRETA: bool = True

# Caminhos de saída e cache
CAMINHO_CSV: Path = BASE_DIR / "saida" / "precos_lojas.csv"
CAMINHO_SITEMAP_CACHE: Path = BASE_DIR / "saida" / "radartabuleiro_sitemap.json"
CAMINHO_SITEMAP_MESADORUDI_CACHE: Path = BASE_DIR / "saida" / "mesadorudi_sitemap.json"
CAMINHO_MELI_TOKEN_CACHE: Path = BASE_DIR / "saida" / "meli_token.json"
CAMINHO_DEBUG_HTML: Path = BASE_DIR / "saida" / "debug_sem_grid.html"

# Paralelismo controlado e intervalo aleatório entre requisições por worker
MAX_WORKERS: int = 5
MAX_JOGOS_POR_EXECUCAO: int = 220
DELAY_MIN_SEGUNDOS: float = 0.25
DELAY_MAX_SEGUNDOS: float = 0.6

# Parâmetros de alerta de preço "muito barato"
HORAS_LEILAO_ALERTA: float = 24.0
ALERTA_QUEDA_HISTORICA_PCT: float = 15.0
ALERTA_DESCONTO_MEDIANA_90D_PCT: float = 20.0
ALERTA_DESCONTO_ENTRE_LOJAS_PCT: float = 20.0
ALERTA_VANTAGEM_NERDOLETA_PCT: float = 35.0
LIMITE_PLACEHOLDER_NERDOLETAS: float = 9000.0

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
    "expansion",
    "extensao",
    "extensão",
    "acessorio",
    "acessório",
    "accessory",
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

# Palavras seguras que podem aparecer antes/depois do nome do jogo base (edição, idioma, editora, condição)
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
        "de",
        "tabuleiro",
        "cartas",
        "board",
        "game",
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
        "asmodee",
        "devir",
        "grok",
        "games",
        "papergames",
        "meeplebr",
        "meeple",
        "mosaico",
        "conclave",
        "bucaneiros",
        "buro",
        "grow",
        "copag",
        "across",
        "calamity",
        "gears",
    }
)