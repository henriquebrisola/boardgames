import csv
import random
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import urlencode

import requests

try:
    from .config import (
        APENAS_VENDA_DIRETA,
        DELAY_MAX_SEGUNDOS,
        DELAY_MIN_SEGUNDOS,
        HEADERS,
        ORDENACAO_LOJA,
        ROTA_LOJA_BG,
    )
    from .jogos import ItemJogo
    from .parser import (
        Oferta as OfertaBase,
        chave_ordenacao_alfabetica,
        eh_anuncio_nao_base_pela_pagina,
        normalizar_chave,
        parse_ofertas_api,
        parse_ofertas_html,
        parse_preco_brl,
    )
except ImportError:
    from config import (
        APENAS_VENDA_DIRETA,
        DELAY_MAX_SEGUNDOS,
        DELAY_MIN_SEGUNDOS,
        HEADERS,
        ORDENACAO_LOJA,
        ROTA_LOJA_BG,
    )
    from jogos import ItemJogo
    from parser import (
        Oferta as OfertaBase,
        chave_ordenacao_alfabetica,
        eh_anuncio_nao_base_pela_pagina,
        normalizar_chave,
        parse_ofertas_api,
        parse_ofertas_html,
        parse_preco_brl,
    )

try:
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_DISPONIVEL = True
except ImportError:
    PLAYWRIGHT_DISPONIVEL = False


CAMPOS_CSV = [
    "jogo",
    "preco",
    "condicao",
    "titulo_anuncio",
    "subtitulo",
    "url",
    "atualizado_em",
]


@dataclass
class Oferta(OfertaBase):
    atualizado_em: str = field(
        default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds")
    )


def _parse_data_atualizacao(valor: Optional[str]) -> Optional[datetime]:
    """Converte string ISO de data/hora para datetime (normalizando timezone)."""
    if not valor:
        return None
    texto = str(valor).strip()
    if not texto:
        return None
    try:
        dt = datetime.fromisoformat(texto)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _preco_para_ordenacao(valor: Any) -> float:
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = str(valor or "").strip()
    if not texto:
        return 0.0
    if "," in texto:
        parsed = parse_preco_brl(texto if "," in texto else f"{texto},00")
        if parsed is not None:
            return parsed
    try:
        return float(texto)
    except ValueError:
        return 0.0


def carregar_registros_csv(caminho_csv: Path) -> list[dict]:
    """Carrega registros existentes do CSV se ele existir."""
    if not caminho_csv.exists():
        return []
    with caminho_csv.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return [dict(row) for row in reader if any((v or "").strip() for v in row.values())]


def filtrar_jogos_para_atualizar(
    jogos: list[ItemJogo],
    caminho_csv: Path,
    horas_minimas: float = 24.0,
) -> tuple[list[ItemJogo], set[str], list[dict]]:
    """
    Retorna:
      - lista de jogos que precisam ser consultados (não atualizados nas últimas `horas_minimas`
        ou removidos manualmente do CSV)
      - conjunto de chaves normalizadas de jogos que estão dentro da janela de `horas_minimas`
      - registros existentes no CSV para reaproveitamento dos jogos não consultados
    """
    registros_existentes = carregar_registros_csv(caminho_csv)
    if horas_minimas <= 0:
        return list(jogos), set(), registros_existentes

    limite_utc = datetime.now(timezone.utc) - timedelta(hours=horas_minimas)

    ultima_atualizacao_por_jogo: dict[str, datetime] = {}
    for row in registros_existentes:
        chave = normalizar_chave(row.get("jogo") or "")
        if not chave:
            continue
        dt_utc = _parse_data_atualizacao(row.get("atualizado_em"))
        if dt_utc is None:
            continue
        atual = ultima_atualizacao_por_jogo.get(chave)
        if atual is None or dt_utc > atual:
            ultima_atualizacao_por_jogo[chave] = dt_utc

    pendentes: list[ItemJogo] = []
    chaves_recentes: set[str] = set()

    for item in jogos:
        nome = item["nome"]
        chave = normalizar_chave(nome)
        dt_ultima = ultima_atualizacao_por_jogo.get(chave)
        if dt_ultima is not None and dt_ultima >= limite_utc:
            chaves_recentes.add(chave)
            print(
                f"[CACHE {horas_minimas:g}H] {nome}: atualizado em "
                f"{dt_ultima.astimezone().strftime('%Y-%m-%d %H:%M:%S')} (pulando)"
            )
        else:
            pendentes.append(item)

    return pendentes, chaves_recentes, registros_existentes


def montar_url_loja(
    nome_jogo: str,
    ordenacao: str = ORDENACAO_LOJA,
    apenas_venda_direta: bool = APENAS_VENDA_DIRETA,
    log_url: bool = True,
) -> str:
    """Monta a URL da loja de BoardGames da Ludopedia filtrando pelo nome do jogo em `q`."""
    params: dict[str, str] = {
        "q": nome_jogo,
        "o": ordenacao,
    }
    if apenas_venda_direta:
        params["tp_anuncio"] = "V"
    rota = ROTA_LOJA_BG if ROTA_LOJA_BG.startswith("/") else f"/{ROTA_LOJA_BG}"
    url = f"https://ludopedia.com.br{rota}?{urlencode(params)}"
    if log_url:
        print(f"[URL] {nome_jogo} -> {url}")
    return url


def resolver_url_jogo(
    nome_jogo: str, url_alvo: Optional[str] = None, log_url: bool = True
) -> str:
    """Resolve e opcionalmente imprime a URL final de consulta do jogo."""
    if url_alvo:
        if log_url:
            print(f"[URL] {nome_jogo} -> {url_alvo}")
        return url_alvo
    return montar_url_loja(nome_jogo, ordenacao=ORDENACAO_LOJA, log_url=log_url)


def dormir_entre_requisicoes() -> None:
    """Aguarda um intervalo aleatório entre chamadas."""
    time.sleep(random.uniform(DELAY_MIN_SEGUNDOS, DELAY_MAX_SEGUNDOS))


def _converter_para_ofertas_com_data(
    ofertas_base: list[OfertaBase], timestamp_iso: str
) -> list[Oferta]:
    return [
        Oferta(
            jogo=o.jogo,
            preco=o.preco,
            condicao=o.condicao,
            titulo_anuncio=o.titulo_anuncio,
            subtitulo=o.subtitulo,
            url=o.url,
            atualizado_em=timestamp_iso,
        )
        for o in ofertas_base
    ]


def _filtrar_ofertas_validando_pagina_playwright(
    page, nome_jogo: str, ofertas: list[Oferta], timeout_ms: int = 25000
) -> list[Oferta]:
    """
    Valida os candidatos em ordem de menor preço abrindo a página do anúncio
    quando necessário para descartar expansões ou promo packs.
    """
    for oferta in ofertas:
        if "/produto/" not in oferta.url:
            return [oferta]

        try:
            page.goto(oferta.url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_timeout(1200)
            motivo_pagina = eh_anuncio_nao_base_pela_pagina(page.content())
            if motivo_pagina is None:
                return [oferta]
            print(
                f"[SKIP {motivo_pagina}] {nome_jogo}: "
                f"titulo='{oferta.titulo_anuncio}' url='{oferta.url}'"
            )
        except Exception as exc:
            print(f"[AVISO pagina_anuncio] {nome_jogo}: {exc}")
            return [oferta]

    return []


def _encontrar_id_jogo_exato(payload: dict[str, Any], nome_jogo: str) -> Optional[int]:
    """Procura na lista agrupada `jogos` da API um jogo com nome exato (normalizado)."""
    alvo = normalizar_chave(nome_jogo)
    for item in payload.get("jogos") or []:
        if not isinstance(item, dict):
            continue
        if normalizar_chave(str(item.get("nm_jogo") or "")) == alvo:
            id_jogo = item.get("id_jogo")
            if id_jogo is not None:
                try:
                    return int(id_jogo)
                except (TypeError, ValueError):
                    return None
    return None


def _aguardar_resultados_ludopedia(
    page, payloads_capturados: list[dict[str, Any]], timeout_ms: int = 18000
) -> None:
    """
    Aguarda até que a API `/api/v1/anuncios` responda ou que os cards reais
    sejam renderizados sem placeholders ('{{' ou 'PlaceHolder' / 'R$ 0,00').
    """
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    while time.monotonic() < deadline:
        if payloads_capturados:
            ultimo = payloads_capturados[-1]
            if isinstance(ultimo, dict) and ultimo.get("total", 0) == 0:
                return
            break
        page.wait_for_timeout(200)

    try:
        page.wait_for_function(
            """() => {
                const cards = Array.from(document.querySelectorAll('.grid-loja .produto, div.produto'));
                if (!cards.length) return false;
                return cards.some(c => {
                    const txt = c.innerText || '';
                    return !txt.includes('{{')
                        && !txt.includes('PlaceHolder')
                        && !txt.includes('R$ 0,00')
                        && txt.includes('R$');
                });
            }""",
            timeout=max(2000, int((deadline - time.monotonic()) * 1000)) if time.monotonic() < deadline else 2500,
        )
        page.wait_for_timeout(400)
    except Exception:
        page.wait_for_timeout(800)


def buscar_ofertas_requests(
    session: requests.Session,
    nome_jogo: str,
    url_alvo: Optional[str] = None,
    timeout: int = 20,
    debug_html_path: Optional[Path] = None,
) -> list[Oferta]:
    """Consulta a loja da Ludopedia via requests + BeautifulSoup."""
    url = resolver_url_jogo(nome_jogo, url_alvo=url_alvo, log_url=True)
    resp = session.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    html = resp.text

    if debug_html_path is not None and ".grid-loja" not in html and "produto" not in html:
        debug_html_path.parent.mkdir(parents=True, exist_ok=True)
        debug_html_path.write_text(html, encoding="utf-8")

    agora = datetime.now().astimezone().isoformat(timespec="seconds")
    ofertas_base = parse_ofertas_html(html, nome_jogo, url, debug=True)
    return _converter_para_ofertas_com_data(ofertas_base, agora)


def buscar_ofertas_playwright_detalhado(
    jogos: list[ItemJogo],
    timeout_ms: int = 35000,
    validar_anuncio: bool = True,
    caminho_csv: Optional[Path] = None,
    horas_minimas: float = 24.0,
) -> tuple[dict[str, list[Oferta]], set[str]]:
    """
    Coleta ofertas renderizando a página real no Chromium via Playwright,
    capturando o JSON estruturado de `/api/v1/anuncios` (com fallback para HTML)
    e filtrando pelo jogo exato em `jogos` agrupados quando necessário.
    Retorna `(mapa_ofertas, nomes_com_erro)`.
    """
    if not PLAYWRIGHT_DISPONIVEL:
        raise RuntimeError(
            "Playwright não está instalado. Instale com: pip install playwright && playwright install chromium"
        )

    if caminho_csv is not None:
        jogos_pendentes, _, _ = filtrar_jogos_para_atualizar(
            jogos, caminho_csv=caminho_csv, horas_minimas=horas_minimas
        )
    else:
        jogos_pendentes = list(jogos)

    resultados: dict[str, list[Oferta]] = {}
    erros: set[str] = set()
    if not jogos_pendentes:
        print(f"[INFO] Nenhum jogo pendente de atualização nas últimas {horas_minimas:g}h.")
        return resultados, erros

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=HEADERS["User-Agent"],
            locale="pt-BR",
        )
        page = context.new_page()

        payloads_capturados: list[dict[str, Any]] = []

        def on_response(resp) -> None:
            if "/api/v1/anuncios" in resp.url and "countdeptos" not in resp.url:
                try:
                    data = resp.json()
                    if isinstance(data, dict):
                        payloads_capturados.append(data)
                except Exception:
                    pass

        page.on("response", on_response)

        for idx, item in enumerate(jogos_pendentes):
            nome = item["nome"]
            url = resolver_url_jogo(nome, url_alvo=item.get("url"), log_url=True)
            agora = datetime.now().astimezone().isoformat(timespec="seconds")
            payloads_capturados.clear()

            try:
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                _aguardar_resultados_ludopedia(page, payloads_capturados, timeout_ms=18000)

                if payloads_capturados:
                    payload = payloads_capturados[-1]
                    ofertas_base = parse_ofertas_api(payload, nome, url, debug=True)

                    # Se não achou na página 1 mista (ex.: Wingspan com muitas expansões baratas),
                    # tenta filtrar pela entidade exata do jogo na seção agrupada
                    if not ofertas_base and not item.get("url"):
                        id_jogo = _encontrar_id_jogo_exato(payload, nome)
                        if id_jogo is not None:
                            print(f"[AGRUPADO] {nome}: filtrando por id_jogo={id_jogo}")
                            payloads_capturados.clear()
                            url_filtrada = f"{url}&id_jogo={id_jogo}"
                            page.goto(url_filtrada, wait_until="domcontentloaded", timeout=timeout_ms)
                            _aguardar_resultados_ludopedia(
                                page, payloads_capturados, timeout_ms=18000
                            )
                            if payloads_capturados:
                                ofertas_base = parse_ofertas_api(
                                    payloads_capturados[-1], nome, url_filtrada, debug=True
                                )
                            else:
                                ofertas_base = parse_ofertas_html(
                                    page.content(), nome, url_filtrada, debug=True
                                )
                else:
                    ofertas_base = parse_ofertas_html(page.content(), nome, url, debug=True)

                ofertas = _converter_para_ofertas_com_data(ofertas_base, agora)
                if validar_anuncio and ofertas:
                    ofertas = _filtrar_ofertas_validando_pagina_playwright(
                        page, nome, ofertas, timeout_ms=timeout_ms
                    )
                resultados[nome] = ofertas
            except Exception as exc:
                print(f"[{nome}] Erro no Playwright: {exc}")
                erros.add(nome)

            if idx < len(jogos_pendentes) - 1:
                dormir_entre_requisicoes()

        browser.close()

    return resultados, erros


def buscar_ofertas_playwright(
    jogos: list[ItemJogo],
    timeout_ms: int = 35000,
    validar_anuncio: bool = True,
    caminho_csv: Optional[Path] = None,
    horas_minimas: float = 24.0,
) -> dict[str, list[Oferta]]:
    """Wrapper compatível retornando apenas o mapa de ofertas."""
    resultados, _ = buscar_ofertas_playwright_detalhado(
        jogos,
        timeout_ms=timeout_ms,
        validar_anuncio=validar_anuncio,
        caminho_csv=caminho_csv,
        horas_minimas=horas_minimas,
    )
    return resultados


def salvar_csv(
    ofertas: Iterable[Oferta],
    caminho_csv: Path,
    registros_anteriores: Optional[list[dict]] = None,
    jogos_consultados_nomes: Optional[Iterable[str]] = None,
) -> None:
    """
    Salva as ofertas em CSV ordenado por ordem alfabética do nome do jogo,
    preservando registros anteriores de jogos que não foram consultados nesta execução
    (e respeitando exclusões manuais no CSV).
    """
    novas_linhas: list[dict] = []
    chaves_atualizadas: set[str] = set()

    if jogos_consultados_nomes is not None:
        for nome in jogos_consultados_nomes:
            ch = normalizar_chave(nome)
            if ch:
                chaves_atualizadas.add(ch)

    for o in ofertas:
        d = asdict(o)
        if not d.get("atualizado_em"):
            d["atualizado_em"] = datetime.now().astimezone().isoformat(timespec="seconds")
        chaves_atualizadas.add(normalizar_chave(d.get("jogo") or ""))
        novas_linhas.append({campo: d.get(campo, "") for campo in CAMPOS_CSV})

    linhas_finais: list[dict] = list(novas_linhas)

    if registros_anteriores:
        for row in registros_anteriores:
            jogo_nome = (row.get("jogo") or "").strip()
            chave = normalizar_chave(jogo_nome)
            if not chave or chave in chaves_atualizadas:
                continue
            linhas_finais.append(
                {
                    "jogo": jogo_nome,
                    "preco": (row.get("preco") or "").strip(),
                    "condicao": (row.get("condicao") or "").strip(),
                    "titulo_anuncio": (row.get("titulo_anuncio") or "").strip(),
                    "subtitulo": (row.get("subtitulo") or "").strip(),
                    "url": (row.get("url") or "").strip(),
                    "atualizado_em": (row.get("atualizado_em") or "").strip(),
                }
            )

    if not linhas_finais:
        return

    linhas_finais.sort(
        key=lambda r: (
            *chave_ordenacao_alfabetica(r.get("jogo", "")),
            _preco_para_ordenacao(r.get("preco")),
        )
    )

    caminho_csv.parent.mkdir(parents=True, exist_ok=True)
    with caminho_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS_CSV)
        writer.writeheader()
        writer.writerows(linhas_finais)
