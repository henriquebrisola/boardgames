import csv
import json
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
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
        LUDOPEDIA_ACCESS_TOKEN,
        MAX_WORKERS,
        ORDENACAO_LOJA,
        ROTA_LOJA_BG,
    )
    from .jogos import ItemJogo
    from .lojas import (
        ResultadoMultiLoja,
        carregar_sitemap_mesadorudi,
        carregar_sitemap_radartabuleiro,
        consultar_todas_lojas_jogo,
    )
    from .parser import (
        Oferta as OfertaBase,
        chave_canonica_jogo,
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
        LUDOPEDIA_ACCESS_TOKEN,
        MAX_WORKERS,
        ORDENACAO_LOJA,
        ROTA_LOJA_BG,
    )
    from jogos import ItemJogo
    from lojas import (
        ResultadoMultiLoja,
        carregar_sitemap_mesadorudi,
        carregar_sitemap_radartabuleiro,
        consultar_todas_lojas_jogo,
    )
    from parser import (
        Oferta as OfertaBase,
        chave_canonica_jogo,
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
    "loja_menor_preco",
    "preco_ludopedia_brl",
    "url_ludopedia",
    "preco_amazon_brl",
    "url_amazon",
    "preco_mercadolivre_brl",
    "url_mercadolivre",
    "preco_outras_lojas_brl",
    "loja_outras",
    "url_outras_lojas",
    "mediana_90d_brl",
    "menor_historico_brl",
    "preco_anterior_brl",
]


@dataclass
class Oferta(OfertaBase):
    atualizado_em: str = field(
        default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds")
    )
    loja_menor_preco: str = "Ludopedia"
    preco_ludopedia_brl: str = ""
    url_ludopedia: str = ""
    preco_amazon_brl: str = ""
    url_amazon: str = ""
    preco_mercadolivre_brl: str = ""
    url_mercadolivre: str = ""
    preco_outras_lojas_brl: str = ""
    loja_outras: str = ""
    url_outras_lojas: str = ""
    mediana_90d_brl: str = ""
    menor_historico_brl: str = ""
    preco_anterior_brl: str = ""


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
        parsed = parse_preco_brl(texto)
        if parsed is not None:
            return parsed
    try:
        return float(texto)
    except ValueError:
        return 0.0


def _fmt_preco(valor: Optional[float]) -> str:
    return f"{valor:.2f}" if valor is not None and valor > 0 else ""


def _caminho_cache_negativo(caminho_csv: Path) -> Path:
    return caminho_csv.with_name("sem_oferta_cache.json")


def _carregar_cache_negativo(caminho_csv: Path) -> dict[str, str]:
    p = _caminho_cache_negativo(caminho_csv)
    if not p.exists():
        return {}
    try:
        dados = json.loads(p.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _salvar_cache_negativo(caminho_csv: Path, dados: dict[str, str]) -> None:
    p = _caminho_cache_negativo(caminho_csv)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def carregar_registros_csv(caminho_csv: Path) -> list[dict]:
    """Carrega registros existentes do CSV se ele existir."""
    if not caminho_csv.exists():
        return []
    with caminho_csv.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return [dict(row) for row in reader if any((v or "").strip() for v in row.values())]


def ordenar_jogos_por_prioridade(
    jogos: list[ItemJogo],
    registros_existentes: list[dict],
    prioridades: Optional[dict[str, int]] = None,
) -> list[ItemJogo]:
    """
    Ordena jogos para coleta:
      1) Menor número de prioridade primeiro (ex.: 0=trocas, 1=leilões, 2=caixas, 3=desejos, 4=demais);
      2) Dentro do mesmo grupo, jogos nunca atualizados primeiro, depois os mais antigos.
    """
    ultima_por_chave: dict[str, datetime] = {}
    for row in registros_existentes:
        chave = chave_canonica_jogo(row.get("jogo") or "")
        if not chave:
            continue
        dt_utc = _parse_data_atualizacao(row.get("atualizado_em"))
        if dt_utc is None:
            continue
        atual = ultima_por_chave.get(chave)
        if atual is None or dt_utc > atual:
            ultima_por_chave[chave] = dt_utc

    pri_canon: dict[str, int] = {}
    if prioridades:
        for nome, rank in prioridades.items():
            ck = chave_canonica_jogo(nome)
            if not ck:
                continue
            atual = pri_canon.get(ck)
            if atual is None or rank < atual:
                pri_canon[ck] = rank

    rank_padrao = (max(pri_canon.values()) + 1) if pri_canon else 0
    dt_min = datetime.min.replace(tzinfo=timezone.utc)

    def _chave_ordem(item: ItemJogo) -> tuple[int, datetime, tuple[str, str]]:
        ck = chave_canonica_jogo(item["nome"])
        rank = pri_canon.get(ck, rank_padrao)
        dt_ult = ultima_por_chave.get(ck, dt_min)
        return (rank, dt_ult, chave_ordenacao_alfabetica(item["nome"]))

    return sorted(jogos, key=_chave_ordem)


def filtrar_jogos_para_atualizar(
    jogos: list[ItemJogo],
    caminho_csv: Path,
    horas_minimas: float = 24.0,
    prioridades: Optional[dict[str, int]] = None,
    max_jogos: Optional[int] = None,
) -> tuple[list[ItemJogo], set[str], list[dict]]:
    """
    Retorna:
      - lista de jogos que precisam ser consultados (ordenada por prioridade e antiguidade)
      - conjunto de chaves normalizadas de jogos dentro da janela de cache
      - registros existentes no CSV para reaproveitamento e histórico de preços
    Quando max_jogos é definido (execução incremental), preserva 100% dos jogos
    prioritários (ranks 0..2: trocas, leilões e caixas) e limita o catálogo restante.
    """
    registros_existentes = carregar_registros_csv(caminho_csv)
    if horas_minimas <= 0:
        ordenados = ordenar_jogos_por_prioridade(
            list(jogos), registros_existentes, prioridades=prioridades
        )
        return ordenados, set(), registros_existentes

    limite_utc = datetime.now(timezone.utc) - timedelta(hours=horas_minimas)

    ultima_atualizacao_por_jogo: dict[str, datetime] = {}
    for row in registros_existentes:
        chave = normalizar_chave(row.get("jogo") or "")
        preco_val = _preco_para_ordenacao(row.get("preco"))
        if not chave or preco_val <= 0:
            continue
        dt_utc = _parse_data_atualizacao(row.get("atualizado_em"))
        if dt_utc is None:
            continue
        atual = ultima_atualizacao_por_jogo.get(chave)
        if atual is None or dt_utc > atual:
            ultima_atualizacao_por_jogo[chave] = dt_utc

    cache_negativo = _carregar_cache_negativo(caminho_csv)
    pendentes: list[ItemJogo] = []
    chaves_recentes: set[str] = set()
    pulados_com_preco = 0
    pulados_sem_oferta = 0

    for item in jogos:
        nome = item["nome"]
        chave = normalizar_chave(nome)
        dt_ultima = ultima_atualizacao_por_jogo.get(chave)
        if dt_ultima is not None and dt_ultima >= limite_utc:
            chaves_recentes.add(chave)
            pulados_com_preco += 1
            continue

        dt_sem_oferta = _parse_data_atualizacao(cache_negativo.get(chave))
        if dt_sem_oferta is not None and dt_sem_oferta >= limite_utc:
            chaves_recentes.add(chave)
            pulados_sem_oferta += 1
            continue

        pendentes.append(item)

    if pulados_com_preco or pulados_sem_oferta:
        print(
            f"[CACHE {horas_minimas:g}H] {pulados_com_preco + pulados_sem_oferta} jogo(s) recentes pulados "
            f"({pulados_com_preco} com preço + {pulados_sem_oferta} sem oferta)."
        )

    pendentes = ordenar_jogos_por_prioridade(
        pendentes, registros_existentes, prioridades=prioridades
    )

    if max_jogos is not None and max_jogos > 0 and len(pendentes) > max_jogos:
        pri_canon: dict[str, int] = {}
        if prioridades:
            for nome_p, rank_p in prioridades.items():
                ck = chave_canonica_jogo(nome_p)
                if ck and (ck not in pri_canon or rank_p < pri_canon[ck]):
                    pri_canon[ck] = rank_p

        essenciais: list[ItemJogo] = []
        restantes: list[ItemJogo] = []
        for item in pendentes:
            rank = pri_canon.get(chave_canonica_jogo(item["nome"]), 99)
            if rank <= 2:
                essenciais.append(item)
            else:
                restantes.append(item)

        vagas_restantes = max(0, max_jogos - len(essenciais))
        selecionados = essenciais + restantes[:vagas_restantes]
        print(
            f"[LOTE] Orçamento incremental: {len(selecionados)}/{len(pendentes)} pendente(s) "
            f"({len(essenciais)} prioritários + {min(len(restantes), vagas_restantes)} catálogo)."
        )
        pendentes = selecionados

    return pendentes, chaves_recentes, registros_existentes


def montar_url_loja(
    nome_jogo: str,
    ordenacao: str = ORDENACAO_LOJA,
    apenas_venda_direta: bool = APENAS_VENDA_DIRETA,
    log_url: bool = True,
) -> str:
    """Monta a URL da loja de BoardGames da Ludopedia filtrando pelo nome do jogo em `q`."""
    params: dict[str, str] = {"q": nome_jogo, "o": ordenacao}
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
    if url_alvo:
        if log_url:
            print(f"[URL] {nome_jogo} -> {url_alvo}")
        return url_alvo
    return montar_url_loja(nome_jogo, ordenacao=ORDENACAO_LOJA, log_url=log_url)


def dormir_entre_requisicoes() -> None:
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
            loja_menor_preco="Ludopedia",
            preco_ludopedia_brl=_fmt_preco(o.preco),
            url_ludopedia=o.url,
        )
        for o in ofertas_base
    ]


def resultado_multi_loja_para_oferta(
    res: ResultadoMultiLoja, timestamp_iso: Optional[str] = None
) -> Optional[Oferta]:
    """Converte um ResultadoMultiLoja na Oferta consolidada com menor preço entre lojas."""
    menor = res.menor_oferta()
    if menor is None:
        return None

    agora = timestamp_iso or datetime.now().astimezone().isoformat(timespec="seconds")
    subtitulo = res.ludopedia.subtitulo if (menor.loja == "Ludopedia" and res.ludopedia) else ""

    return Oferta(
        jogo=res.jogo,
        preco=menor.preco,
        condicao=menor.condicao,
        titulo_anuncio=menor.titulo or res.jogo,
        subtitulo=subtitulo,
        url=menor.url,
        atualizado_em=agora,
        loja_menor_preco=menor.loja,
        preco_ludopedia_brl=_fmt_preco(res.ludopedia.preco if res.ludopedia else None),
        url_ludopedia=res.ludopedia.url if res.ludopedia else "",
        preco_amazon_brl=_fmt_preco(res.amazon.preco if res.amazon else None),
        url_amazon=res.amazon.url if res.amazon else "",
        preco_mercadolivre_brl=_fmt_preco(res.mercadolivre.preco if res.mercadolivre else None),
        url_mercadolivre=res.mercadolivre.url if res.mercadolivre else "",
        preco_outras_lojas_brl=_fmt_preco(res.outras_lojas.preco if res.outras_lojas else None),
        loja_outras=res.outras_lojas.loja if res.outras_lojas else "",
        url_outras_lojas=res.outras_lojas.url if res.outras_lojas else "",
        mediana_90d_brl=_fmt_preco(res.mediana_90d_brl),
        menor_historico_brl=_fmt_preco(res.menor_historico_brl),
    )


def buscar_ofertas_multi_loja_api(
    jogos_pendentes: list[ItemJogo],
    validar_anuncio: bool = True,
    consultar_varejo: bool = True,
    max_workers: int = MAX_WORKERS,
    caminho_checkpoint_csv: Optional[Path] = None,
    registros_anteriores: Optional[list[dict]] = None,
    checkpoint_a_cada: int = 100,
    chaves_fallback_leilao: Optional[set[str]] = None,
) -> tuple[dict[str, list[Oferta]], set[str]]:
    """
    Coleta ofertas via API oficial da Ludopedia + RadarTabuleiro (Mercado Livre / lojas)
    + Buscapé (Amazon / varejo) + Quadrado ao Cubo com paralelismo controlado.
    Cada thread usa sua própria `requests.Session` para segurança de concorrência.
    Salva checkpoints parciais a cada `checkpoint_a_cada` jogos quando `caminho_checkpoint_csv` é informado.
    """
    resultados: dict[str, list[Oferta]] = {}
    erros: set[str] = set()
    chaves_ludopedia_fallback: set[str] = set()
    if not jogos_pendentes:
        return resultados, erros

    workers = max(1, min(int(max_workers or 1), len(jogos_pendentes)))
    total = len(jogos_pendentes)

    with requests.Session() as sess_sitemap:
        slug_map_rt = carregar_sitemap_radartabuleiro(sess_sitemap) if consultar_varejo else {}
        slug_map_mr = carregar_sitemap_mesadorudi(sess_sitemap) if consultar_varejo else {}

    thread_local = threading.local()
    sessions_lock = threading.Lock()
    sessions_abertas: list[requests.Session] = []

    def _obter_session() -> requests.Session:
        sess = getattr(thread_local, "session", None)
        if sess is None:
            sess = requests.Session()
            thread_local.session = sess
            with sessions_lock:
                sessions_abertas.append(sess)
        return sess

    def _salvar_checkpoint(idx: int) -> None:
        if not caminho_checkpoint_csv or checkpoint_a_cada <= 0:
            return
        if idx % checkpoint_a_cada != 0 and idx != total:
            return
        ofertas_parciais = [lst[0] for lst in resultados.values() if lst]
        consultados_ok = [n for n in resultados.keys() if n not in erros]
        salvar_csv(
            ofertas_parciais,
            caminho_checkpoint_csv,
            registros_anteriores=registros_anteriores,
            jogos_consultados_nomes=consultados_ok,
            chaves_ludopedia_fallback=chaves_ludopedia_fallback,
        )
        print(f"[CHECKPOINT] {len(ofertas_parciais)} oferta(s) salvas até agora ({idx}/{total}).")

    def _processar_jogo(nome: str) -> tuple[str, Optional[list[Oferta]], bool, Optional[Exception]]:
        agora = datetime.now().astimezone().isoformat(timespec="seconds")
        sess = _obter_session()
        permitir_leilao = (
            True
            if chaves_fallback_leilao is None
            else (chave_canonica_jogo(nome) in chaves_fallback_leilao)
        )
        try:
            res = consultar_todas_lojas_jogo(
                sess,
                nome,
                slug_map_rt=slug_map_rt,
                slug_map_mr=slug_map_mr,
                validar_pagina_ludopedia=validar_anuncio,
                consultar_varejo=consultar_varejo,
                permitir_fallback_leilao=permitir_leilao,
            )
            oferta = resultado_multi_loja_para_oferta(res, timestamp_iso=agora)
            return (
                nome,
                ([oferta] if oferta is not None else []),
                bool(getattr(res, "ludopedia_indisponivel", False)),
                None,
            )
        except Exception as exc:
            return nome, None, False, exc
        finally:
            if total > 1:
                dormir_entre_requisicoes()

    print(f"[PARALELO] Consultando {total} jogo(s) com {workers} worker(s)...")
    try:
        if workers == 1:
            for idx, item in enumerate(jogos_pendentes, start=1):
                nome, lista, ludo_indisp, exc = _processar_jogo(item["nome"])
                if exc is not None:
                    print(f"[{nome}] Erro na coleta multi-loja: {exc}")
                    erros.add(nome)
                elif ludo_indisp and not lista:
                    erros.add(nome)
                else:
                    if ludo_indisp:
                        chaves_ludopedia_fallback.add(normalizar_chave(nome))
                    resultados[nome] = lista or []
                if idx % 50 == 0 or idx == total:
                    print(f"[PROGRESSO] {idx}/{total} jogo(s) processado(s).")
                _salvar_checkpoint(idx)
        else:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futuros = [
                    executor.submit(_processar_jogo, item["nome"])
                    for item in jogos_pendentes
                ]
                for idx, futuro in enumerate(as_completed(futuros), start=1):
                    nome, lista, ludo_indisp, exc = futuro.result()
                    if exc is not None:
                        print(f"[{nome}] Erro na coleta multi-loja: {exc}")
                        erros.add(nome)
                    elif ludo_indisp and not lista:
                        erros.add(nome)
                    else:
                        if ludo_indisp:
                            chaves_ludopedia_fallback.add(normalizar_chave(nome))
                        resultados[nome] = lista or []
                    if idx % 50 == 0 or idx == total:
                        print(f"[PROGRESSO] {idx}/{total} jogo(s) processado(s).")
                    _salvar_checkpoint(idx)
    finally:
        for sess in sessions_abertas:
            sess.close()

    return resultados, erros


def _filtrar_ofertas_validando_pagina_playwright(
    page, nome_jogo: str, ofertas: list[Oferta], timeout_ms: int = 25000
) -> list[Oferta]:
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
            timeout=max(2000, int((deadline - time.monotonic()) * 1000))
            if time.monotonic() < deadline
            else 2500,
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
                    if not ofertas_base and not item.get("url"):
                        id_jogo = _encontrar_id_jogo_exato(payload, nome)
                        if id_jogo is not None:
                            print(f"[AGRUPADO] {nome}: filtrando por id_jogo={id_jogo}")
                            payloads_capturados.clear()
                            url_filtrada = f"{url}&id_jogo={id_jogo}"
                            page.goto(url_filtrada, wait_until="domcontentloaded", timeout=timeout_ms)
                            _aguardar_resultados_ludopedia(page, payloads_capturados, timeout_ms=18000)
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
    chaves_ludopedia_fallback: Optional[set[str]] = None,
) -> None:
    """
    Salva as ofertas em CSV ordenado alfabeticamente, preservando registros anteriores
    não consultados nesta execução, guardando o preço anterior em `preco_anterior_brl`
    e mantendo o último preço da Ludopedia quando ela estiver em fallback/cooldown.
    """
    preco_anterior_por_chave: dict[str, str] = {}
    registro_anterior_por_chave: dict[str, dict] = {}
    if registros_anteriores:
        for row in registros_anteriores:
            ch = normalizar_chave(row.get("jogo") or "")
            pr = (row.get("preco") or "").strip()
            if ch:
                registro_anterior_por_chave[ch] = row
            if ch and pr:
                preco_anterior_por_chave[ch] = pr

    novas_linhas: list[dict] = []
    chaves_atualizadas: set[str] = set()
    chaves_com_oferta: set[str] = set()

    if jogos_consultados_nomes is not None:
        for nome in jogos_consultados_nomes:
            ch = normalizar_chave(nome)
            if ch:
                chaves_atualizadas.add(ch)

    for o in ofertas:
        d = asdict(o)
        if not d.get("atualizado_em"):
            d["atualizado_em"] = datetime.now().astimezone().isoformat(timespec="seconds")
        ch = normalizar_chave(d.get("jogo") or "")
        chaves_atualizadas.add(ch)
        if ch:
            chaves_com_oferta.add(ch)
        if (
            chaves_ludopedia_fallback
            and ch in chaves_ludopedia_fallback
            and not d.get("preco_ludopedia_brl")
        ):
            ant = registro_anterior_por_chave.get(ch)
            if ant and (ant.get("preco_ludopedia_brl") or "").strip():
                ludo_p_str = ant["preco_ludopedia_brl"].strip()
                ludo_url = (ant.get("url_ludopedia") or "").strip()
                d["preco_ludopedia_brl"] = ludo_p_str
                d["url_ludopedia"] = ludo_url
                ludo_p = _preco_para_ordenacao(ludo_p_str)
                atual_p = _preco_para_ordenacao(d.get("preco"))
                if ludo_p > 0 and (atual_p <= 0 or ludo_p < atual_p):
                    d["preco"] = f"{ludo_p:.2f}"
                    d["loja_menor_preco"] = "Ludopedia"
                    if ludo_url:
                        d["url"] = ludo_url
        if not d.get("preco_anterior_brl") and ch in preco_anterior_por_chave:
            d["preco_anterior_brl"] = preco_anterior_por_chave[ch]
        novas_linhas.append({campo: d.get(campo, "") for campo in CAMPOS_CSV})

    linhas_finais: list[dict] = list(novas_linhas)

    if registros_anteriores:
        for row in registros_anteriores:
            jogo_nome = (row.get("jogo") or "").strip()
            chave = normalizar_chave(jogo_nome)
            if not chave or chave in chaves_atualizadas:
                continue
            linhas_finais.append({campo: (row.get(campo) or "").strip() for campo in CAMPOS_CSV})

    # Atualiza cache negativo para jogos consultados que retornaram 0 ofertas
    if jogos_consultados_nomes is not None:
        cache_neg = _carregar_cache_negativo(caminho_csv)
        agora_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        alterou_neg = False
        for ch in chaves_com_oferta:
            if ch in cache_neg:
                cache_neg.pop(ch, None)
                alterou_neg = True
        for ch in chaves_atualizadas - chaves_com_oferta:
            cache_neg[ch] = agora_iso
            alterou_neg = True
        if alterou_neg:
            _salvar_cache_negativo(caminho_csv, cache_neg)

    if not linhas_finais:
        return

    linhas_finais.sort(
        key=lambda r: (
            *chave_ordenacao_alfabetica(r.get("jogo", "")),
            _preco_para_ordenacao(r.get("preco")),
        )
    )

    caminho_csv.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = caminho_csv.with_suffix(caminho_csv.suffix + ".tmp")
    with tmp_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS_CSV)
        writer.writeheader()
        writer.writerows(linhas_finais)
    os.replace(tmp_path, caminho_csv)
