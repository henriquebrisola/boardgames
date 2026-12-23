import argparse
import json
import os
import threading
import time
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlencode, urlparse

import requests

try:
    from .config import (
        CAMINHO_MELI_TOKEN_CACHE,
        HEADERS,
        MELI_ACCESS_TOKEN,
        MELI_CLIENT_ID,
        MELI_CLIENT_SECRET,
        MELI_REDIRECT_URI,
        MELI_REFRESH_TOKEN,
        ROOT_DIR,
    )
except ImportError:
    from config import (
        CAMINHO_MELI_TOKEN_CACHE,
        HEADERS,
        MELI_ACCESS_TOKEN,
        MELI_CLIENT_ID,
        MELI_CLIENT_SECRET,
        MELI_REDIRECT_URI,
        MELI_REFRESH_TOKEN,
        ROOT_DIR,
    )

URL_MELI_OAUTH_TOKEN = "https://api.mercadolibre.com/oauth/token"
URL_MELI_AUTH_BASE = "https://auth.mercadolivre.com.br/authorization"
MARGEM_EXPIRACAO_SEGUNDOS = 300

_meli_token_lock = threading.Lock()


def _extrair_codigo(code_ou_url: str) -> str:
    texto = (code_ou_url or "").strip()
    if "code=" in texto:
        parsed = urlparse(texto)
        qs = parse_qs(parsed.query)
        if qs.get("code"):
            return qs["code"][0].strip()
    return texto


def _ler_cache_token(cache_path: Path) -> dict:
    if not cache_path.exists():
        return {}
    try:
        dados = json.loads(cache_path.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _salvar_cache_token(cache_path: Path, payload: dict) -> dict:
    agora = time.time()
    expires_in = int(payload.get("expires_in") or 21600)
    registro = {
        "access_token": str(payload.get("access_token") or "").strip(),
        "refresh_token": str(payload.get("refresh_token") or "").strip(),
        "token_type": str(payload.get("token_type") or "Bearer").strip(),
        "expires_in": expires_in,
        "expires_at": agora + expires_in,
        "updated_at": int(agora),
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")
    return registro


def atualizar_env_local(updates: dict[str, str], caminho_env: Optional[Path] = None) -> None:
    """Atualiza ou adiciona chaves no .env local preservando comentários e demais variáveis."""
    env_path = caminho_env or (ROOT_DIR / ".env")
    linhas = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    pendentes = {k: v for k, v in updates.items() if v}
    novas_linhas: list[str] = []

    for linha in linhas:
        texto = linha.strip()
        if not texto or texto.startswith("#") or "=" not in texto:
            novas_linhas.append(linha)
            continue
        chave = texto.partition("=")[0].strip()
        if chave in pendentes:
            novas_linhas.append(f"{chave}={pendentes.pop(chave)}")
        else:
            novas_linhas.append(linha)

    for chave, valor in pendentes.items():
        novas_linhas.append(f"{chave}={valor}")

    env_path.write_text("\n".join(novas_linhas) + "\n", encoding="utf-8")
    for chave, valor in updates.items():
        if valor:
            os.environ[chave] = valor


def montar_url_autorizacao(
    client_id: Optional[str] = None,
    redirect_uri: Optional[str] = None,
) -> str:
    cid = (client_id or os.environ.get("MELI_CLIENT_ID") or MELI_CLIENT_ID or "").strip()
    redir = (
        redirect_uri
        or os.environ.get("MELI_REDIRECT_URI")
        or MELI_REDIRECT_URI
        or "https://localhost"
    ).strip()
    qs = urlencode(
        {
            "response_type": "code",
            "client_id": cid,
            "redirect_uri": redir,
        }
    )
    return f"{URL_MELI_AUTH_BASE}?{qs}"


def _requisitar_oauth_token(session: requests.Session, data: dict) -> dict:
    resp = session.post(
        URL_MELI_OAUTH_TOKEN,
        data=data,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": HEADERS["User-Agent"],
        },
        timeout=20,
    )
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict) or not payload.get("access_token"):
        raise ValueError("Resposta OAuth do Mercado Livre sem access_token.")
    return payload


def trocar_codigo_por_token(
    code_ou_url: str,
    session: Optional[requests.Session] = None,
    cache_path: Path = CAMINHO_MELI_TOKEN_CACHE,
    atualizar_env: bool = True,
    caminho_env: Optional[Path] = None,
) -> dict:
    """Troca um código OAuth (TG-...) por access_token (APP_USR-...) e refresh_token."""
    cid = (os.environ.get("MELI_CLIENT_ID") or MELI_CLIENT_ID or "").strip()
    csec = (os.environ.get("MELI_CLIENT_SECRET") or MELI_CLIENT_SECRET or "").strip()
    redir = (
        os.environ.get("MELI_REDIRECT_URI") or MELI_REDIRECT_URI or "https://localhost"
    ).strip()
    code = _extrair_codigo(code_ou_url)
    if not cid or not csec or not code:
        raise ValueError("MELI_CLIENT_ID, MELI_CLIENT_SECRET e code são obrigatórios.")

    sess = session or requests.Session()
    payload = _requisitar_oauth_token(
        sess,
        {
            "grant_type": "authorization_code",
            "client_id": cid,
            "client_secret": csec,
            "code": code,
            "redirect_uri": redir,
        },
    )
    registro = _salvar_cache_token(cache_path, payload)
    if atualizar_env:
        updates = {"MELI_ACCESS_TOKEN": registro["access_token"]}
        if registro.get("refresh_token"):
            updates["MELI_REFRESH_TOKEN"] = registro["refresh_token"]
        atualizar_env_local(updates, caminho_env=caminho_env)
    return registro


def obter_token_meli(
    session: Optional[requests.Session] = None,
    forcar_renovacao: bool = False,
    cache_path: Path = CAMINHO_MELI_TOKEN_CACHE,
    atualizar_env: bool = False,
    caminho_env: Optional[Path] = None,
) -> Optional[str]:
    """
    Retorna um token OAuth APP_USR-... válido do Mercado Livre usando:
      1) Cache local (meli_token.json) ainda dentro da validade;
      2) Renovação automática via refresh_token (se MELI_REFRESH_TOKEN existir);
      3) Geração automática via client_credentials (se MELI_CLIENT_ID e MELI_CLIENT_SECRET existirem);
      4) Fallback para MELI_ACCESS_TOKEN do ambiente se já começar com APP_USR-.
    """
    with _meli_token_lock:
        cache = _ler_cache_token(cache_path)
        agora = time.time()

        if not forcar_renovacao:
            tok_cache = str(cache.get("access_token") or "").strip()
            exp_cache = float(cache.get("expires_at") or 0.0)
            if tok_cache.startswith("APP_USR-") and exp_cache > (agora + MARGEM_EXPIRACAO_SEGUNDOS):
                return tok_cache

        cid = (os.environ.get("MELI_CLIENT_ID") or MELI_CLIENT_ID or "").strip()
        csec = (os.environ.get("MELI_CLIENT_SECRET") or MELI_CLIENT_SECRET or "").strip()
        rtok = (
            os.environ.get("MELI_REFRESH_TOKEN")
            or MELI_REFRESH_TOKEN
            or str(cache.get("refresh_token") or "")
        ).strip()
        sess = session or requests.Session()

        # Prioridade 1: refresh_token (mantém contexto de usuário autorizado)
        if cid and csec and rtok:
            try:
                payload = _requisitar_oauth_token(
                    sess,
                    {
                        "grant_type": "refresh_token",
                        "client_id": cid,
                        "client_secret": csec,
                        "refresh_token": rtok,
                    },
                )
                registro = _salvar_cache_token(cache_path, payload)
                if atualizar_env:
                    updates = {"MELI_ACCESS_TOKEN": registro["access_token"]}
                    if registro.get("refresh_token"):
                        updates["MELI_REFRESH_TOKEN"] = registro["refresh_token"]
                    atualizar_env_local(updates, caminho_env=caminho_env)
                return registro["access_token"]
            except Exception as exc:
                print(f"[MELI AUTH] Falha ao renovar via refresh_token: {exc}")

        # Prioridade 2: client_credentials (totalmente automático com CLIENT_ID + CLIENT_SECRET)
        if cid and csec:
            try:
                payload = _requisitar_oauth_token(
                    sess,
                    {
                        "grant_type": "client_credentials",
                        "client_id": cid,
                        "client_secret": csec,
                    },
                )
                registro = _salvar_cache_token(cache_path, payload)
                if atualizar_env:
                    atualizar_env_local(
                        {"MELI_ACCESS_TOKEN": registro["access_token"]},
                        caminho_env=caminho_env,
                    )
                return registro["access_token"]
            except Exception as exc:
                print(f"[MELI AUTH] Falha ao gerar token via client_credentials: {exc}")

        # Fallback: token já presente no ambiente
        if not forcar_renovacao:
            tok_env = (os.environ.get("MELI_ACCESS_TOKEN") or MELI_ACCESS_TOKEN or "").strip()
            if tok_env.startswith("APP_USR-"):
                return tok_env

        return None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Gera e renova automaticamente o token OAuth (APP_USR-...) do Mercado Livre."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignora o cache e força a geração/renovação imediata do token.",
    )
    parser.add_argument(
        "--code",
        type=str,
        default=None,
        help="Troca o código OAuth (TG-... ou URL completa de retorno) por access_token + refresh_token.",
    )
    parser.add_argument(
        "--url-autorizacao",
        action="store_true",
        help="Exibe a URL de autorização OAuth usando MELI_CLIENT_ID e MELI_REDIRECT_URI do .env.",
    )
    args = parser.parse_args()

    if args.url_autorizacao:
        print(montar_url_autorizacao())
        return

    if args.code:
        reg = trocar_codigo_por_token(args.code, atualizar_env=True)
        tok = reg["access_token"]
        print(
            f"[MELI AUTH] Token gerado via authorization_code ({tok[:12]}...) "
            f"| validade: {reg['expires_in']}s | refresh_token: {'sim' if reg.get('refresh_token') else 'nao'}"
        )
        return

    tok = obter_token_meli(forcar_renovacao=args.force, atualizar_env=True)
    if tok:
        print(f"[MELI AUTH] Token APP_USR válido pronto ({tok[:12]}...) e salvo no .env/cache.")
    else:
        print("[MELI AUTH] Não foi possível obter token. Verifique MELI_CLIENT_ID e MELI_CLIENT_SECRET no .env.")


if __name__ == "__main__":
    main()
