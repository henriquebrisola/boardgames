"""
Inserção manual de preços (fallback de último recurso).

Os valores cadastrados aqui só são usados quando nenhuma loja online
(Ludopedia, RadarTabuleiro, Mesa do Rudi, Mercado Livre, Buscapé,
Quadrado ao Cubo, Fácil Shopping ou SerpApi) retornar preço para o jogo.
"""

from typing import Optional

try:
    from .parser import chave_canonica_jogo
except ImportError:
    from parser import chave_canonica_jogo


PRECOS_MANUAIS: dict[str, dict] = {
    "For the Quest - Caçadores de Monstros": {
        "preco": 150.00,
        "loja": "Preço manual",
        "condicao": "novo",
        "url": "",
    },
}


def obter_preco_manual(nome_jogo: str) -> Optional[dict]:
    """Retorna o preço manual cadastrado para o jogo, ou None se não existir."""
    chave_alvo = chave_canonica_jogo(nome_jogo)
    if not chave_alvo:
        return None
    for nome_cad, info in PRECOS_MANUAIS.items():
        if chave_canonica_jogo(nome_cad) != chave_alvo:
            continue
        try:
            preco = float(info.get("preco") or 0)
        except (TypeError, ValueError):
            return None
        if preco <= 0:
            return None
        return {
            "jogo": nome_cad,
            "preco": preco,
            "loja": str(info.get("loja") or "Preço manual").strip(),
            "condicao": str(info.get("condicao") or "novo").strip(),
            "url": str(info.get("url") or "").strip(),
        }
    return None
