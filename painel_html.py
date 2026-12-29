"""
Gera o painel HTML interativo (site/index.html) para publicação no GitHub Pages.

Recursos:
- Todas as seções retráteis (<details>/<summary>) fechadas por padrão;
- Botões "Abrir todas" / "Fechar todas" e filtro de busca em tempo real;
- Gráfico horizontal de distribuição de preços para cada Caixa Premiada;
- Seção de Análise por IA (Google Gemini ou análise automática);
- Botão "Atualizar dados" (Refresh) que dispara o workflow monitor_diario.yml
  via GitHub Actions API (usando token salvo localmente no navegador) e acompanha
  a execução até recarregar a página automaticamente.
"""

import html
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from analise_ia import gerar_analise_ia
from monitor_lojas.config import REFRESH_WEBHOOK_URL
from monitor_lojas.parser import chave_canonica_jogo


BASE_DIR: Path = Path(__file__).resolve().parent
CAMINHO_PAINEL_HTML: Path = BASE_DIR / "site" / "index.html"
GITHUB_REPO_PADRAO: str = "henriquebrisola/boardgames"
GITHUB_WORKFLOW_PADRAO: str = "monitor_diario.yml"


def _esc(valor: object) -> str:
    return html.escape(str(valor or ""))


def _fmt_brl(valor: object, casas: int = 2) -> str:
    try:
        num = float(str(valor).replace("R$", "").replace(",", ".").strip())
    except (TypeError, ValueError):
        return str(valor or "")
    formatado = f"{num:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {formatado}"


def _fmt_brl_em_texto(texto: str) -> str:
    return re.sub(
        r"R\$\s*(\d+)\.(\d{2,4})",
        lambda m: f"R$ {m.group(1)},{m.group(2)}",
        texto or "",
    )


def _fmt_horas(horas_raw: object) -> str:
    texto = str(horas_raw or "").strip()
    if not texto:
        return ""
    try:
        total_min = max(0, int(round(float(texto.replace(",", ".")) * 60)))
        h, m = divmod(total_min, 60)
        return f"{h}h{m:02d}" if m else f"{h}h"
    except ValueError:
        return f"{texto}h"


def _fmt_num_ptbr(valor: float, casas: int = 2) -> str:
    return f"{valor:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _extrair_motivo_nl(motivo_alerta: str) -> str:
    partes = [p.strip() for p in (motivo_alerta or "").split("|") if p.strip()]
    partes_nl = [p for p in partes if "/NL" in p or "NL" in p]
    escolhido = " · ".join(partes_nl) if partes_nl else " · ".join(partes)
    return _fmt_brl_em_texto(escolhido)


def _fmt_taxa_par(row: dict) -> str:
    brl_nl_raw = row.get("brl_por_nerdoleta")
    nl_brl_raw = row.get("nerdoletas_por_brl")
    try:
        brl_nl = float(str(brl_nl_raw).replace(",", ".").strip()) if brl_nl_raw not in (None, "") else None
    except ValueError:
        brl_nl = None
    try:
        nl_brl = float(str(nl_brl_raw).replace(",", ".").strip()) if nl_brl_raw not in (None, "") else None
    except ValueError:
        nl_brl = None
    if nl_brl is None and brl_nl and brl_nl > 0:
        nl_brl = 1.0 / brl_nl

    partes: list[str] = []
    if brl_nl is not None:
        partes.append(f"{_fmt_brl(brl_nl)}/NL")
    if nl_brl is not None:
        partes.append(f"{_fmt_num_ptbr(nl_brl, 2)} NL/R$")
    return " · ".join(partes)


def _extrair_maior_desconto_pct(motivos: list[str]) -> int:
    valores = [int(m) for texto in motivos for m in re.findall(r"-(\d+)%", texto)]
    return max(valores) if valores else 0


def _coletar_sem_preco(
    linhas: list[dict],
    caixas: list[dict],
    desejos_avaliados: Optional[list[dict]] = None,
) -> tuple[list[str], int]:
    todos: dict[str, str] = {}
    sem_preco: dict[str, str] = {}
    tem_preco: set[str] = set()

    for r in linhas:
        nome = str(r.get("jogo") or "").strip()
        if not nome:
            continue
        chave = chave_canonica_jogo(nome)
        todos.setdefault(chave, nome)
        if str(r.get("menor_preco_brl") or "").strip():
            tem_preco.add(chave)
            sem_preco.pop(chave, None)
        elif chave not in tem_preco:
            sem_preco.setdefault(chave, nome)

    for c in caixas:
        grupos_detalhe = [c.get("jogos_detalhe") or []]
        grupos_sem_preco = [c.get("jogos_sem_preco") or []]
        ex = c.get("caixa_extra")
        if isinstance(ex, dict) and not ex.get("mesmo_pool"):
            grupos_detalhe.append(ex.get("jogos_detalhe") or [])
            grupos_sem_preco.append(ex.get("jogos_sem_preco") or [])

        for lista_det in grupos_detalhe:
            for j in lista_det:
                nome = str(j.get("jogo") or "").strip()
                if not nome:
                    continue
                chave = chave_canonica_jogo(nome)
                todos.setdefault(chave, nome)
                if j.get("sem_preco") or float(j.get("preco_brl") or 0) <= 0:
                    if chave not in tem_preco:
                        sem_preco.setdefault(chave, nome)
                else:
                    tem_preco.add(chave)
                    sem_preco.pop(chave, None)
        for lista_sp in grupos_sem_preco:
            for nome_sp in lista_sp:
                nome = str(nome_sp or "").strip()
                if nome:
                    chave = chave_canonica_jogo(nome)
                    todos.setdefault(chave, nome)
                    if chave not in tem_preco:
                        sem_preco.setdefault(chave, nome)

    for d in desejos_avaliados or []:
        nome = str(d.get("jogo") or "").strip()
        if not nome:
            continue
        chave = chave_canonica_jogo(nome)
        todos.setdefault(chave, nome)
        if d.get("tem_preco"):
            tem_preco.add(chave)
            sem_preco.pop(chave, None)
        elif chave not in tem_preco:
            sem_preco.setdefault(chave, nome)

    return sorted(sem_preco.values(), key=lambda s: s.lower()), len(todos)


def _badge(texto: str, classe: str) -> str:
    return f"<span class='badge {classe}'>{_esc(texto)}</span>"


def _eh_sem_preco_online(loja: object, preco: object = None, sem_preco_flag: bool = False) -> bool:
    """Retorna True quando o jogo não teve preço encontrado online (sem preço ou preço manual)."""
    if sem_preco_flag:
        return True
    loja_norm = chave_canonica_jogo(str(loja or ""))
    if loja_norm in ("preco manual", "sem preco"):
        return True
    if preco in (None, ""):
        return True
    try:
        return float(str(preco).replace("R$", "").replace(",", ".").strip()) <= 0
    except ValueError:
        return True


def _rotulo_jogo(nome: object, sem_preco_online: bool) -> str:
    texto = str(nome or "").strip()
    return f"{texto}*" if (texto and sem_preco_online) else texto


def _render_grafico_itens(
    jogos_det_raw: list[dict],
    preco_ref: float,
    media_val: Optional[float],
    titulo_header: str,
    rotulo_ref: str = "Caixa",
) -> str:
    jogos_det = sorted(
        jogos_det_raw or [],
        key=lambda j: -float(j.get("preco_brl") or 0),
    )
    if not jogos_det:
        return ""

    max_p = max(float(j.get("preco_brl") or 0) for j in jogos_det) or 1.0
    media_txt = _fmt_brl(media_val) if media_val is not None else "—"

    linhas: list[str] = []
    for j in jogos_det:
        p = float(j.get("preco_brl") or 0)
        pct = max(4, min(100, int(round((p / max_p) * 100))))
        if p >= preco_ref:
            cls = "bar-green"
        elif p < preco_ref * 0.5:
            cls = "bar-red"
        else:
            cls = "bar-amber"
        loja = str(j.get("loja") or "").strip()
        loja_tip = f" title='{_esc(loja)}'" if loja else ""
        url_j = str(j.get("url") or "").strip()
        marcado = _eh_sem_preco_online(loja, p, bool(j.get("sem_preco")))
        nome_exib = _rotulo_jogo(j.get("jogo"), marcado)
        nome_j_html = (
            f"<a href='{_esc(url_j)}' target='_blank' rel='noopener'>{_esc(nome_exib)}</a>"
            if url_j
            else _esc(nome_exib)
        )
        linhas.append(
            f"<div class='chart-row' data-search='{_esc(str(j.get('jogo') or '').lower())}'>"
            f"<div class='chart-label'{loja_tip}>{nome_j_html}</div>"
            f"<div class='chart-track'><div class='chart-fill {cls}' style='width:{pct}%'></div></div>"
            f"<div class='chart-val {cls}-txt'>{_esc(_fmt_brl(p))}</div>"
            "</div>"
        )

    return (
        "<div class='chart-box'>"
        "<div class='chart-header'>"
        f"<span><strong>{_esc(titulo_header)} ({len(jogos_det)} jogos)</strong> · "
        f"{_esc(rotulo_ref)}: <strong>{_esc(_fmt_brl(preco_ref))}</strong> · "
        f"Média: <strong>{_esc(media_txt)}</strong></span>"
        "<span class='chart-legend'>"
        "<i class='dot green'></i> &ge; caixa "
        "<i class='dot amber'></i> 50%–99% "
        "<i class='dot red'></i> &lt; 50%"
        "</span></div>"
        f"<div class='chart-rows'>{''.join(linhas)}</div>"
        "</div>"
    )


def _render_grafico_caixa(c: dict) -> str:
    return _render_grafico_itens(
        c.get("jogos_detalhe") or [],
        preco_ref=float(c.get("preco_caixa_brl") or 0),
        media_val=c.get("media_brl"),
        titulo_header="Distribuição de preços",
    )


def _render_caixa_extra_bloco(c: dict) -> str:
    ex = c.get("caixa_extra")
    if not isinstance(ex, dict):
        return ""

    qtd_c = int(ex.get("qtd_compra") or 0)
    qtd_g = int(ex.get("qtd_ganha") or 1)
    if qtd_c <= 0:
        return ""

    preco_cx = float(c.get("preco_caixa_brl") or 0)
    custo = float(ex.get("combo_custo_brl") or 0)
    media_tot = float(ex.get("combo_media_total_brl") or 0)
    media_un = float(ex.get("combo_media_por_caixa_brl") or 0)
    piso_tot = float(ex.get("combo_piso_total_brl") or 0)
    ganho_pct = ((media_tot / custo) - 1.0) * 100.0 if custo > 0 else 0.0
    piso_pct = (piso_tot / custo) * 100.0 if custo > 0 else 0.0
    ch_lucro = ex.get("combo_chance_acima_custo_pct")
    ch_risco = ex.get("combo_chance_abaixo_metade_pct")

    st_badge = (
        _badge("VALE NO COMBO", "b-teal")
        if ex.get("combo_vale_a_pena")
        else _badge("NÃO VALE NO COMBO", "b-red")
    )
    lucro_str = f"{_fmt_num_ptbr(float(ch_lucro), 1)}%" if ch_lucro is not None else "—"
    risco_str = f"{_fmt_num_ptbr(float(ch_risco), 2)}%" if ch_risco is not None else "—"
    sinal_ganho = "+" if ganho_pct >= 0 else ""

    if ex.get("mesmo_pool"):
        detalhe_pool_html = (
            "<div class='sub' style='margin-top:8px;'>"
            "A Caixa Extra sorteia do mesmo catálogo da caixa principal."
            "</div>"
        )
    else:
        sem_preco_ex = {
            chave_canonica_jogo(str(j.get("jogo") or "")): _eh_sem_preco_online(
                j.get("loja"), j.get("preco_brl"), bool(j.get("sem_preco"))
            )
            for j in (ex.get("jogos_detalhe") or [])
        }
        menor_ex_nome = _rotulo_jogo(
            ex.get("menor_jogo"),
            sem_preco_ex.get(
                chave_canonica_jogo(str(ex.get("menor_jogo") or "")),
                (ex.get("menor_preco_brl") or 0) <= 0,
            ),
        )
        maior_ex_nome = _rotulo_jogo(
            ex.get("maior_jogo"),
            sem_preco_ex.get(
                chave_canonica_jogo(str(ex.get("maior_jogo") or "")),
                (ex.get("maior_preco_brl") or 0) <= 0,
            ),
        )
        grafico_ex = _render_grafico_itens(
            ex.get("jogos_detalhe") or [],
            preco_ref=preco_cx,
            media_val=ex.get("media_brl"),
            titulo_header="Distribuição da Caixa Extra",
        )
        detalhe_pool_html = (
            "<div class='sub' style='margin-top:8px;'>"
            f"<strong>Caixa Extra ({_esc(ex.get('jogos_com_preco', 0))}/{_esc(ex.get('jogos_total', 0))} precificados):</strong> "
            f"Média {_esc(_fmt_brl(ex.get('media_brl')))} &bull; "
            f"Menor: {_esc(menor_ex_nome)} ({_esc(_fmt_brl(ex.get('menor_preco_brl')))}) &bull; "
            f"Maior: {_esc(maior_ex_nome)} ({_esc(_fmt_brl(ex.get('maior_preco_brl')))})"
            "</div>"
            f"{grafico_ex}"
        )

    return (
        "<div class='extra-box'>"
        "<div class='extra-top'>"
        f"<div class='extra-title'>&#11088; Combo {qtd_c}x &rarr; +{qtd_g} Caixa Extra</div>"
        f"<div>{st_badge}</div>"
        "</div>"
        "<div class='extra-stats-grid'>"
        "<div class='extra-stat'>"
        "<span class='lbl'>Custo do combo</span>"
        f"<strong>{_esc(_fmt_brl(custo))}</strong>"
        f"<div class='sub'>{qtd_c} &times; {_esc(_fmt_brl(preco_cx))}</div>"
        "</div>"
        "<div class='extra-stat'>"
        "<span class='lbl'>Retorno esperado</span>"
        f"<strong>{_esc(_fmt_brl(media_tot))}</strong>"
        f"<div class='sub'>{_esc(_fmt_brl(media_un))}/caixa ({sinal_ganho}{_fmt_num_ptbr(ganho_pct, 1)}%)</div>"
        "</div>"
        "<div class='extra-stat'>"
        "<span class='lbl'>Chance &gt; pago</span>"
        f"<strong class='meta-teal-val'>{_esc(lucro_str)}</strong>"
        f"<div class='sub'>P(&lt; 50%): {_esc(risco_str)}</div>"
        "</div>"
        "<div class='extra-stat'>"
        "<span class='lbl'>Piso absoluto</span>"
        f"<strong>{_esc(_fmt_brl(piso_tot))}</strong>"
        f"<div class='sub'>{_fmt_num_ptbr(piso_pct, 1)}% do custo</div>"
        "</div>"
        "</div>"
        f"<div class='sub' style='margin-top:8px;'>{_esc(ex.get('combo_motivo_veredito', ''))}</div>"
        f"{detalhe_pool_html}"
        "</div>"
    )


def _render_caixas_body(caixas: list[dict]) -> str:
    if not caixas:
        return "<p class='empty'>Nenhuma caixa premiada encontrada hoje.</p>"

    blocos: list[str] = []
    for c in caixas:
        status = _badge("VALE A PENA", "b-green") if c.get("vale_a_pena") else _badge("NÃO VALE", "b-red")
        ex = c.get("caixa_extra")
        if isinstance(ex, dict) and ex.get("qtd_compra"):
            if ex.get("combo_vale_a_pena"):
                status += " " + _badge(f"VALE NO COMBO ({ex['qtd_compra']}x)", "b-teal")
            else:
                status += " " + _badge(f"CAIXA EXTRA ({ex['qtd_compra']}x)", "b-purple")
        if c.get("eh_alacarte"):
            status += " " + _badge("À LA CARTE", "b-indigo")

        url_cx = c.get("url_caixa") or ""
        titulo = (
            f"<a href='{_esc(url_cx)}' target='_blank' rel='noopener'>{_esc(c.get('caixa'))} &rsaquo;</a>"
            if url_cx
            else _esc(c.get("caixa"))
        )
        preco_num = float(c.get("preco_caixa_brl") or 0)
        media_val = c.get("media_brl")
        media_str = _fmt_brl(media_val) if media_val is not None else "—"
        preco_str = _fmt_brl(preco_num)
        if media_val is not None and preco_num > 0:
            ganho_ind_pct = ((float(media_val) / preco_num) - 1.0) * 100.0
            sinal_ind = "+" if ganho_ind_pct >= 0 else ""
            media_sub = f"vs {preco_str} ({sinal_ind}{_fmt_num_ptbr(ganho_ind_pct, 1)}%)"
        else:
            media_sub = f"Caixa: {preco_str}"

        chance = c.get("chance_acima_preco_pct")
        chance_val_str = f"{_fmt_num_ptbr(float(chance), 1)}%" if chance is not None else "—"
        jogos_det_ind = c.get("jogos_detalhe") or []
        base_calc_ind = int(c.get("jogos_base_calculo") or len(jogos_det_ind) or 0)
        if chance is not None and base_calc_ind > 0:
            chance_sub = f"{c.get('jogos_acima_preco', 0)}/{base_calc_ind} jogos"
            if jogos_det_ind and preco_num > 0:
                qtd_abaixo_50 = sum(
                    1
                    for j in jogos_det_ind
                    if j.get("abaixo_metade")
                    or float(j.get("preco_brl") or 0) < (preco_num * 0.5)
                )
                pct_abaixo_50 = (qtd_abaixo_50 / len(jogos_det_ind)) * 100.0
                chance_sub += f" · P(< 50%): {_fmt_num_ptbr(pct_abaixo_50, 1)}%"
        else:
            chance_sub = "—"

        sem_preco_por_chave = {
            chave_canonica_jogo(str(j.get("jogo") or "")): _eh_sem_preco_online(
                j.get("loja"), j.get("preco_brl"), bool(j.get("sem_preco"))
            )
            for j in jogos_det_ind
        }
        menor_nome = _rotulo_jogo(
            c.get("menor_jogo"),
            sem_preco_por_chave.get(
                chave_canonica_jogo(str(c.get("menor_jogo") or "")),
                (c.get("menor_preco_brl") or 0) <= 0,
            ),
        )
        maior_nome = _rotulo_jogo(
            c.get("maior_jogo"),
            sem_preco_por_chave.get(
                chave_canonica_jogo(str(c.get("maior_jogo") or "")),
                (c.get("maior_preco_brl") or 0) <= 0,
            ),
        )
        menor_val = c.get("menor_preco_brl")
        piso_val_str = _fmt_brl(menor_val) if menor_val is not None else "—"
        if menor_val is not None and preco_num > 0:
            piso_ind_pct = (float(menor_val) / preco_num) * 100.0
            piso_sub = f"{_fmt_num_ptbr(piso_ind_pct, 1)}% do custo"
            if menor_nome:
                piso_sub += f" · {menor_nome}"
        else:
            piso_sub = menor_nome or "—"

        menor_str = (
            f"{menor_nome}: {_fmt_brl(menor_val)}"
            if menor_val is not None
            else "—"
        )
        maior_str = (
            f"{maior_nome}: {_fmt_brl(c.get('maior_preco_brl'))}"
            if c.get("maior_preco_brl") is not None
            else "—"
        )
        extras_html = (
            f"<div class='sub'>{_esc(c['bonus_extras'])}</div>" if c.get("bonus_extras") else ""
        )
        alacarte_html = ""
        if c.get("eh_alacarte") and c.get("melhor_selecao"):
            linhas_g = []
            for grp in c["melhor_selecao"]:
                nomes_g = ", ".join(
                    f"{_esc(_rotulo_jogo(e['jogo'], _eh_sem_preco_online(e.get('loja'), e.get('preco_brl'))))} ({_esc(_fmt_brl(e['preco_brl']))})"
                    for e in grp.get("escolhidos") or []
                )
                linhas_g.append(
                    f"<div><strong>{_esc(grp['grupo'])} ({_esc(grp['max_escolhas'])}):</strong> {nomes_g}</div>"
                )
            alacarte_html = (
                "<div class='alacarte-box'>"
                "<div class='alacarte-title'>Melhor caixa possível (À La Carte)</div>"
                f"{''.join(linhas_g)}</div>"
            )

        stats_ind_html = (
            "<div class='caixa-stats-grid'>"
            "<div class='caixa-stat'>"
            "<span class='lbl'>Média</span>"
            f"<strong>{_esc(media_str)}</strong>"
            f"<div class='sub'>{_esc(media_sub)}</div>"
            "</div>"
            "<div class='caixa-stat'>"
            "<span class='lbl'>Chance &gt; pago</span>"
            f"<strong class='meta-teal-val'>{_esc(chance_val_str)}</strong>"
            f"<div class='sub'>{_esc(chance_sub)}</div>"
            "</div>"
            "<div class='caixa-stat'>"
            "<span class='lbl'>Piso</span>"
            f"<strong>{_esc(piso_val_str)}</strong>"
            f"<div class='sub'>{_esc(piso_sub)}</div>"
            "</div>"
            "</div>"
        )

        blocos.append(
            "<div class='caixa-card'>"
            "<div class='caixa-top'>"
            f"<div><div class='caixa-badges'>{status}</div>"
            f"<h4 class='caixa-title'>{titulo}</h4>"
            f"<div class='sub'>{_esc(c.get('jogos_com_preco', 0))}/{_esc(c.get('jogos_total', 0))} jogos precificados</div>"
            f"{extras_html}</div>"
            "<div class='caixa-stats'>"
            f"<div><span class='lbl'>Caixa</span><strong>{_esc(preco_str)}</strong></div>"
            "</div></div>"
            f"{stats_ind_html}"
            f"<div class='caixa-veredito'><strong>Menor:</strong> {_esc(menor_str)} &bull; "
            f"<strong>Maior:</strong> {_esc(maior_str)}<br>"
            f"<span class='sub'>{_esc(c.get('motivo_veredito', ''))}</span></div>"
            f"{alacarte_html}"
            f"{_render_grafico_caixa(c)}"
            f"{_render_caixa_extra_bloco(c)}"
            "</div>"
        )
    return "".join(blocos)


def _render_nerdoletas_body(alertas_nl: list[dict]) -> str:
    if not alertas_nl:
        return "<p class='empty'>Nenhuma pechincha em Nerdoletas hoje.</p>"

    rows: list[str] = []
    for r in alertas_nl:
        origem = (r.get("origem") or "").lower()
        if origem == "leilao":
            tipo = _badge("LEILÃO", "b-amber")
            if r.get("horas_restantes"):
                tipo += f"<div class='expira'>Expira em {_esc(_fmt_horas(r['horas_restantes']))}</div>"
        else:
            tipo = _badge("TROCA", "b-blue")

        url_nd = r.get("url_nerdolada") or ""
        nome_nd = _rotulo_jogo(
            r["jogo"],
            _eh_sem_preco_online(r.get("loja_menor_preco"), r.get("menor_preco_brl")),
        )
        nome = (
            f"<a href='{_esc(url_nd)}' target='_blank' rel='noopener'>{_esc(nome_nd)} &rsaquo;</a>"
            if url_nd
            else _esc(nome_nd)
        )
        url_loja = r.get("url_menor_preco") or ""
        loja = (
            f"<div class='sub'><a href='{_esc(url_loja)}' target='_blank' rel='noopener'>Ver na {_esc(r['loja_menor_preco'])}</a></div>"
            if url_loja
            else f"<div class='sub'>{_esc(r.get('loja_menor_preco', ''))}</div>"
        )
        vant = _extrair_motivo_nl(r.get("motivo_alerta") or "")
        m_pct = re.search(r"\+(\d+)%", vant)
        badge_v = (_badge(f"+{m_pct.group(1)}%", "b-green") + "<br>") if m_pct else ""
        taxa_txt = _fmt_taxa_par(r) or vant

        rows.append(
            f"<tr data-search='{_esc(str(r.get('jogo') or '').lower())}'>"
            f"<td class='nowrap'>{tipo}</td>"
            f"<td><div class='game-name'>{nome}</div>{loja}</td>"
            f"<td class='nowrap'><strong>{_esc(r['valor_nerdoletas'])} NL</strong>"
            f"<div class='sub'>vs {_esc(_fmt_brl(r['menor_preco_brl']))}</div></td>"
            f"<td class='nowrap'>{badge_v}<span class='sub-strong'>{_esc(taxa_txt)}</span></td>"
            "</tr>"
        )

    return (
        "<div class='table-wrap'><table><thead><tr>"
        "<th>Tipo</th><th>Jogo</th><th>Nerdolada vs Loja</th><th>Vantagem</th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _render_desejos_body(desejos: list[dict], ref_nl: Optional[float]) -> str:
    if not desejos:
        return "<p class='empty'>Nenhum jogo da lista de desejos em leilão, troca ou preço bom hoje.</p>"

    rows: list[str] = []
    for d in desejos:
        tipo = (d.get("tipo") or "").lower()
        if tipo == "leilao":
            tipo_html = _badge("LEILÃO", "b-amber")
            if d.get("horas_restantes"):
                tipo_html += f"<div class='expira'>Expira em {_esc(_fmt_horas(d['horas_restantes']))}</div>"
        elif tipo == "troca":
            tipo_html = _badge("TROCA", "b-blue")
        else:
            tipo_html = _badge("PREÇO BOM", "b-green")

        url_p = (
            (d.get("url_nerdolada") or d.get("url_menor_preco") or "")
            if tipo in ("leilao", "troca")
            else (d.get("url_menor_preco") or "")
        )
        nome_d = _rotulo_jogo(
            d["jogo"],
            _eh_sem_preco_online(d.get("loja_menor_preco"), d.get("menor_preco_brl")),
        )
        nome = (
            f"<a href='{_esc(url_p)}' target='_blank' rel='noopener'>{_esc(nome_d)} &rsaquo;</a>"
            if url_p
            else _esc(nome_d)
        )

        if tipo in ("leilao", "troca"):
            url_loja = d.get("url_menor_preco") or ""
            sub_html = (
                f"<div class='sub'><a href='{_esc(url_loja)}' target='_blank' rel='noopener'>Ver na {_esc(d['loja_menor_preco'])}</a></div>"
                if url_loja and d.get("loja_menor_preco")
                else f"<div class='sub'>{_esc(d.get('loja_menor_preco', ''))}</div>"
            )
            preco_cmp = (
                f"<div class='sub'>vs {_esc(_fmt_brl(d['menor_preco_brl']))}</div>"
                if d.get("menor_preco_brl")
                else "<div class='sub'>sem preço em loja</div>"
            )
            valor_html = f"<strong>{_esc(d['valor_nerdoletas'])} NL</strong>{preco_cmp}"
            taxa_txt = _fmt_taxa_par(d)
            alerta_str = d.get("alerta_barato") or ""
            try:
                brl_nl_val = (
                    float(str(d.get("brl_por_nerdoleta")).replace(",", ".").strip())
                    if d.get("brl_por_nerdoleta") not in (None, "")
                    else None
                )
            except ValueError:
                brl_nl_val = None
            if "NERDOLETAS" in alerta_str:
                badge_d = _badge("BARATO EM NL", "b-green") + "<br>"
            elif ref_nl and brl_nl_val is not None and brl_nl_val < ref_nl:
                badge_d = _badge("MELHOR EM R$", "b-amber") + "<br>"
            else:
                badge_d = ""
            detalhes_html = f"{badge_d}<span class='sub-strong'>{_esc(taxa_txt or '—')}</span>"
        else:
            sub_html = ""
            valor_html = (
                f"<div class='price-green'>{_esc(_fmt_brl(d['menor_preco_brl']))}</div>"
                f"<div class='sub'>{_esc(d.get('loja_menor_preco', ''))}</div>"
            )
            motivo_fmt = _fmt_brl_em_texto(d.get("motivo_alerta") or "").replace(" | ", "<br>")
            detalhes_html = f"<span class='sub'>{_esc(motivo_fmt).replace('&lt;br&gt;', '<br>')}</span>"

        rows.append(
            f"<tr data-search='{_esc(str(d.get('jogo') or '').lower())}'>"
            f"<td class='nowrap'>{tipo_html}</td>"
            f"<td><div class='game-name'>{nome}</div>{sub_html}</td>"
            f"<td class='nowrap'>{valor_html}</td>"
            f"<td>{detalhes_html}</td>"
            "</tr>"
        )

    return (
        "<div class='table-wrap'><table><thead><tr>"
        "<th>Tipo</th><th>Jogo</th><th>Valor / Preço</th><th>Detalhes</th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _render_reais_body(alertas_reais: list[dict]) -> str:
    if not alertas_reais:
        return "<p class='empty'>Nenhum jogo muito barato em R$ hoje.</p>"

    rows: list[str] = []
    for idx, a in enumerate(alertas_reais):
        motivos = a.get("motivos") or []
        maior_desc = _extrair_maior_desconto_pct(motivos)
        badge_desc = (_badge(f"-{maior_desc}%", "b-green") + " ") if maior_desc else ""
        motivos_html = "<br>".join(_esc(_fmt_brl_em_texto(m)) for m in motivos)
        url = a.get("url") or ""
        nome_r = _rotulo_jogo(a["jogo"], _eh_sem_preco_online(a.get("loja"), a.get("preco")))
        nome = (
            f"<a href='{_esc(url)}' target='_blank' rel='noopener'>{_esc(nome_r)} &rsaquo;</a>"
            if url
            else _esc(nome_r)
        )
        extra_cls = " extra-reais hidden" if idx >= 10 else ""
        rows.append(
            f"<tr class='{extra_cls.strip()}' data-search='{_esc(str(a.get('jogo') or '').lower())}'>"
            f"<td><div class='game-name'>{nome}</div></td>"
            f"<td class='nowrap'><div class='price-green'>{_esc(_fmt_brl(a['preco']))}</div>"
            f"<div class='sub'>{_esc(a['loja'])}</div></td>"
            f"<td>{badge_desc}<span class='sub'>{motivos_html}</span></td>"
            "</tr>"
        )

    btn_mais = ""
    if len(alertas_reais) > 10:
        btn_mais = (
            "<div class='show-more-wrap'>"
            f"<button type='button' class='btn-secondary' id='btn-toggle-reais' "
            f"data-total='{len(alertas_reais)}'>Mostrar todos ({len(alertas_reais)})</button>"
            "</div>"
        )

    return (
        "<div class='table-wrap'><table><thead><tr>"
        "<th>Jogo</th><th>Menor preço</th><th>Por que vale a pena</th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>{btn_mais}"
    )


def _render_cobertura_body(
    jogos_sem_preco: list[str],
    total_prioritarios: int,
    total_com_preco: Optional[int],
    total_monitorados: Optional[int],
) -> str:
    card_geral = (
        "<div class='cov-card'>"
        "<div class='lbl'>Cobertura geral</div>"
        f"<div class='cov-num'>{total_com_preco}/{total_monitorados}</div>"
        "<div class='sub'>Jogos com preço / listados para consulta</div>"
        "</div>"
        if total_com_preco is not None and total_monitorados is not None
        else ""
    )
    lista_html = (
        "<div class='chips'>"
        + "".join(
            f"<span class='chip' data-search='{_esc(nome.lower())}'>{_esc(_rotulo_jogo(nome, True))}</span>"
            for nome in jogos_sem_preco
        )
        + "</div>"
        if jogos_sem_preco
        else "<p class='empty'>Todos os jogos prioritários possuem preço.</p>"
    )
    return (
        "<div class='cov-grid'>"
        "<div class='cov-card cov-red'>"
        "<div class='lbl'>Prioritários sem preço</div>"
        f"<div class='cov-num'>{len(jogos_sem_preco)}/{total_prioritarios}</div>"
        "<div class='sub'>Caixa, leilão, desejos e trocas</div>"
        "</div>"
        f"{card_geral}"
        "</div>"
        f"{lista_html}"
    )


def _render_ia_body(analise_ia: Optional[dict]) -> str:
    if not analise_ia:
        return "<p class='empty'>Análise por IA indisponível nesta execução.</p>"
    pontos = [str(p).strip() for p in (analise_ia.get("pontos") or []) if str(p).strip()]
    if not pontos:
        return "<p class='empty'>Sem observações geradas nesta execução.</p>"
    itens = "".join(f"<li>{_esc(p)}</li>" for p in pontos)
    return f"<ul class='ia-list'>{itens}</ul>"


def _secao_retratil(
    sec_id: str,
    titulo: str,
    subtitulo: str,
    badge_html: str,
    corpo_html: str,
) -> str:
    # Fechada por padrão (sem atributo 'open')
    return (
        f"<details class='accordion' id='{_esc(sec_id)}'>"
        "<summary>"
        "<div class='sum-left'>"
        "<span class='chevron' aria-hidden='true'>&#9656;</span>"
        f"<span class='sum-title'>{_esc(titulo)}</span>"
        f"<span class='sum-sub'>{_esc(subtitulo)}</span>"
        "</div>"
        f"<div class='sum-right'>{badge_html}</div>"
        "</summary>"
        f"<div class='acc-body'>{corpo_html}</div>"
        "</details>"
    )


def montar_painel_html(
    resumo: dict,
    repo: Optional[str] = None,
    workflow: str = GITHUB_WORKFLOW_PADRAO,
    refresh_webhook_url: Optional[str] = None,
) -> str:
    """Gera o HTML completo e autossuficiente do painel interativo."""
    alertas_reais = sorted(
        list(resumo.get("alertas_reais") or []),
        key=lambda a: -_extrair_maior_desconto_pct(a.get("motivos") or []),
    )
    alertas_nl = sorted(
        list(resumo.get("alertas_nerdoletas") or []),
        key=lambda r: (
            0 if r.get("origem") == "leilao" else 1,
            float(str(r.get("horas_restantes") or "9999").replace(",", ".")),
        ),
    )
    desejos = list(resumo.get("oportunidades_desejos") or [])
    caixas = list(resumo.get("caixas_premiadas") or [])
    linhas = list(resumo.get("linhas") or [])
    desejos_avaliados = list(resumo.get("desejos_avaliados") or [])
    jogos_sem_preco, total_prioritarios = _coletar_sem_preco(
        linhas, caixas, desejos_avaliados=desejos_avaliados
    )
    total_monitorados = resumo.get("total_jogos_monitorados")
    total_com_preco = resumo.get("total_jogos_com_preco")
    ref_nl = resumo.get("mediana_brl_nl")
    analise_ia = resumo.get("analise_ia")

    agora_utc = datetime.now(timezone.utc)
    agora_iso = agora_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
    agora_fallback = agora_utc.strftime("%d/%m/%Y às %H:%M UTC")
    repo_slug = (repo or os.environ.get("GITHUB_REPOSITORY") or GITHUB_REPO_PADRAO).strip()
    webhook_url = (
        refresh_webhook_url
        if refresh_webhook_url is not None
        else (os.environ.get("REFRESH_WEBHOOK_URL") or REFRESH_WEBHOOK_URL)
    ).strip().rstrip("/")
    btn_config_html = (
        ""
        if webhook_url
        else "<button type=\"button\" class=\"btn-icon\" id=\"btn-config-token\" title=\"Configurar token de atualização\">&#9881;</button>"
    )

    caixas_avulsa_boas = sum(1 for c in caixas if c.get("vale_a_pena"))
    caixas_combo_only = sum(
        1
        for c in caixas
        if not c.get("vale_a_pena")
        and isinstance(c.get("caixa_extra"), dict)
        and c["caixa_extra"].get("combo_vale_a_pena")
    )
    caixas_boas = caixas_avulsa_boas + caixas_combo_only
    kpi_ref_brl_nl = _fmt_brl(ref_nl, 2) if ref_nl else "—"
    kpi_ref_nl_brl = f"{_fmt_num_ptbr(1.0 / ref_nl, 2)} NL" if ref_nl else "—"
    fonte_ref = resumo.get("fonte_referencia_nl", "trocas_anunciadas")
    sub_ref = (
        f"leilões ({resumo.get('qtd_jogos_ref_leilao', 0)} jogos)"
        if fonte_ref == "leiloes_encerrados" and ref_nl
        else ("trocas" if ref_nl else "")
    )

    ia_fonte = str((analise_ia or {}).get("fonte") or "IA")
    if caixas_avulsa_boas > 0 and caixas_combo_only > 0:
        badge_caixas = _badge(
            f"{caixas_avulsa_boas} VALE · {caixas_combo_only} COMBO", "b-green"
        )
    elif caixas_avulsa_boas > 0:
        badge_caixas = _badge(f"{caixas_avulsa_boas} VALE A PENA", "b-green")
    elif caixas_combo_only > 0:
        badge_caixas = _badge(f"{caixas_combo_only} VALE NO COMBO", "b-teal")
    else:
        badge_caixas = _badge(f"{len(caixas)} caixa(s)", "b-slate")

    secoes_html = "\n".join(
        [
            _secao_retratil(
                "sec-caixas",
                f"Caixas Premiadas Nerdolada ({len(caixas)})",
                "Média > preço e menor jogo >= 50% + gráfico de distribuição",
                badge_caixas,
                _render_caixas_body(caixas),
            ),
            _secao_retratil(
                "sec-nerdoletas",
                f"Muito barato em Nerdoletas ({len(alertas_nl)})",
                "Trocas + leilões expirando em até 24h",
                _badge(f"{len(alertas_nl)} alerta(s)", "b-blue" if alertas_nl else "b-slate"),
                _render_nerdoletas_body(alertas_nl),
            ),
            _secao_retratil(
                "sec-desejos",
                f"Lista de Desejos ({len(desejos)})",
                "Leilões, trocas e preços bons",
                _badge(f"{len(desejos)} item(ns)", "b-teal" if desejos else "b-slate"),
                _render_desejos_body(desejos, ref_nl),
            ),
            _secao_retratil(
                "sec-reais",
                f"Muito barato em Reais ({len(alertas_reais)})",
                "Ordenado pelos maiores descontos válidos",
                _badge(f"{len(alertas_reais)} alerta(s)", "b-green" if alertas_reais else "b-slate"),
                _render_reais_body(alertas_reais),
            ),
            _secao_retratil(
                "sec-cobertura",
                "Cobertura e Jogos sem Preço",
                f"Prioritários sem preço: {len(jogos_sem_preco)}/{total_prioritarios}",
                _badge(f"{len(jogos_sem_preco)} sem preço", "b-red" if jogos_sem_preco else "b-green"),
                _render_cobertura_body(
                    jogos_sem_preco,
                    total_prioritarios,
                    total_com_preco,
                    total_monitorados,
                ),
            ),
            _secao_retratil(
                "sec-ia",
                "Análise por IA",
                ia_fonte,
                _badge(ia_fonte, "b-indigo"),
                _render_ia_body(analise_ia),
            ),
        ]
    )

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Board Games — Painel Diário</title>
  <style>
    :root {{
      --bg: #0b1120;
      --surface: #111827;
      --surface-2: #1e293b;
      --border: #263248;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --green: #22c55e;
      --green-bg: rgba(34, 197, 94, .14);
      --blue: #60a5fa;
      --blue-bg: rgba(59, 130, 246, .16);
      --amber: #f59e0b;
      --amber-bg: rgba(245, 158, 11, .16);
      --red: #f87171;
      --red-bg: rgba(239, 68, 68, .15);
      --indigo: #a5b4fc;
      --indigo-bg: rgba(99, 102, 241, .18);
      --purple: #d8b4fe;
      --purple-bg: rgba(168, 85, 247, .20);
      --teal: #2dd4bf;
      --teal-bg: rgba(45, 212, 191, .15);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }}
    a {{ color: #93c5fd; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .wrap {{ max-width: 960px; margin: 0 auto; padding: 20px 16px 48px; }}
    .header {{
      display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between;
      background: linear-gradient(135deg, #0f172a, #1e1b4b);
      border: 1px solid var(--border); border-radius: 14px; padding: 20px 22px; margin-bottom: 16px;
    }}
    .header h1 {{ margin: 0; font-size: 22px; letter-spacing: -0.3px; }}
    .header-sub {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
    .header-actions {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }}
    button {{
      font: inherit; cursor: pointer; border-radius: 9px; border: 1px solid var(--border);
      padding: 8px 14px; font-size: 13px; font-weight: 600; transition: .15s ease;
    }}
    .btn-primary {{ background: #2563eb; border-color: #3b82f6; color: #fff; }}
    .btn-primary:hover {{ background: #1d4ed8; }}
    .btn-primary:disabled {{ opacity: .6; cursor: wait; }}
    .btn-secondary {{ background: var(--surface-2); color: var(--text); }}
    .btn-secondary:hover {{ background: #293548; }}
    .btn-icon {{ background: transparent; color: var(--muted); padding: 8px 10px; }}
    .btn-icon:hover {{ color: var(--text); background: var(--surface-2); }}
    .status-banner {{
      display: none; margin-bottom: 14px; padding: 10px 14px; border-radius: 10px;
      font-size: 13px; border: 1px solid var(--border); background: var(--surface);
    }}
    .status-banner.show {{ display: flex; align-items: center; justify-content: space-between; gap: 10px; }}
    .status-banner.ok {{ border-color: #16a34a; background: rgba(22, 163, 74, .12); color: #bbf7d0; }}
    .status-banner.err {{ border-color: #dc2626; background: rgba(220, 38, 38, .12); color: #fecaca; }}
    .kpi-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(135px, 1fr));
      gap: 10px; margin-bottom: 16px;
    }}
    .kpi {{
      background: var(--surface); border: 1px solid var(--border); border-radius: 11px;
      padding: 12px 14px; text-align: left; color: inherit;
    }}
    .kpi:hover {{ border-color: #475569; }}
    .kpi .lbl {{ font-size: 10px; text-transform: uppercase; letter-spacing: .5px; color: var(--muted); font-weight: 700; }}
    .kpi .val {{ font-size: 21px; font-weight: 700; margin-top: 3px; }}
    .kpi .sub {{ font-size: 11px; color: var(--muted); margin-top: 2px; }}
    .kpi-blue .val {{ color: var(--blue); }}
    .kpi-green .val {{ color: var(--green); }}
    .kpi-red .val {{ color: var(--red); }}
    .kpi-indigo .val {{ color: var(--indigo); }}
    .toolbar {{
      display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between;
      margin-bottom: 14px;
    }}
    .search-input {{
      flex: 1 1 220px; background: var(--surface); border: 1px solid var(--border);
      color: var(--text); border-radius: 9px; padding: 9px 12px; font-size: 13px;
    }}
    .search-input:focus {{ outline: 2px solid #3b82f6; border-color: transparent; }}
    .toolbar-btns {{ display: flex; gap: 8px; }}
    details.accordion {{
      background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
      margin-bottom: 12px; overflow: hidden;
    }}
    details.accordion summary {{
      list-style: none; cursor: pointer; padding: 15px 18px;
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
      user-select: none;
    }}
    details.accordion summary::-webkit-details-marker {{ display: none; }}
    details.accordion summary:hover {{ background: rgba(255,255,255,.03); }}
    .sum-left {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
    .chevron {{ display: inline-block; transition: transform .18s ease; color: var(--muted); font-size: 14px; }}
    details.accordion[open] .chevron {{ transform: rotate(90deg); color: var(--text); }}
    .sum-title {{ font-size: 15px; font-weight: 700; }}
    .sum-sub {{ font-size: 12px; color: var(--muted); }}
    .acc-body {{ padding: 4px 18px 18px; border-top: 1px solid var(--border); }}
    .badge {{
      display: inline-block; padding: 3px 9px; border-radius: 999px;
      font-size: 11px; font-weight: 700; white-space: nowrap;
    }}
    .b-green {{ background: var(--green-bg); color: #86efac; }}
    .b-red {{ background: var(--red-bg); color: #fca5a5; }}
    .b-blue {{ background: var(--blue-bg); color: #93c5fd; }}
    .b-amber {{ background: var(--amber-bg); color: #fcd34d; }}
    .b-indigo {{ background: var(--indigo-bg); color: #c7d2fe; }}
    .b-purple {{ background: var(--purple-bg); color: #e9d5ff; }}
    .b-teal {{ background: var(--teal-bg); color: #5eead4; }}
    .b-slate {{ background: var(--surface-2); color: var(--muted); }}
    .table-wrap {{ overflow-x: auto; margin-top: 10px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th {{
      text-align: left; font-size: 11px; text-transform: uppercase; letter-spacing: .4px;
      color: var(--muted); padding: 10px 10px; border-bottom: 1px solid var(--border);
    }}
    td {{ padding: 10px 10px; border-bottom: 1px solid rgba(255,255,255,.05); vertical-align: top; }}
    tr:last-child td {{ border-bottom: none; }}
    .nowrap {{ white-space: nowrap; }}
    .game-name a, .game-name {{ font-weight: 700; color: var(--text); }}
    .sub {{ font-size: 12px; color: var(--muted); margin-top: 2px; }}
    .sub-strong {{ font-size: 12px; color: #cbd5e1; }}
    .price-green {{ font-weight: 700; color: #4ade80; font-size: 14px; }}
    .expira {{ font-size: 11px; color: #fbbf24; font-weight: 700; margin-top: 3px; }}
    .empty {{ color: var(--muted); font-size: 13px; margin: 12px 0 0; }}
    .hidden {{ display: none !important; }}
    .show-more-wrap {{ margin-top: 12px; text-align: center; }}
    .caixa-card {{
      margin-top: 12px; background: #0f172a; border: 1px solid var(--border);
      border-radius: 10px; padding: 14px 16px;
    }}
    .caixa-top {{ display: flex; flex-wrap: wrap; justify-content: space-between; gap: 12px; }}
    .caixa-title {{ margin: 6px 0 2px; font-size: 16px; }}
    .caixa-title a {{ color: var(--text); }}
    .caixa-stats {{ text-align: right; font-size: 13px; }}
    .caixa-stats .lbl {{ color: var(--muted); margin-right: 6px; font-size: 11px; text-transform: uppercase; }}
    .caixa-stats-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 8px; margin-top: 10px;
    }}
    .caixa-stat {{
      background: rgba(30, 41, 59, .55); border: 1px solid var(--border);
      border-radius: 8px; padding: 8px 10px;
    }}
    .caixa-stat .lbl {{
      display: block; font-size: 10px; text-transform: uppercase; letter-spacing: .4px;
      color: var(--muted); font-weight: 700; margin-bottom: 2px;
    }}
    .caixa-stat strong {{ font-size: 14px; }}
    .meta-teal {{ color: var(--teal); font-size: 12px; margin-top: 4px; }}
    .caixa-veredito {{ margin-top: 10px; font-size: 13px; padding-top: 10px; border-top: 1px solid var(--border); }}
    .alacarte-box {{
      margin-top: 10px; padding: 10px 12px; border-radius: 8px;
      background: rgba(99, 102, 241, .10); border: 1px solid rgba(99, 102, 241, .28); font-size: 12px;
    }}
    .alacarte-title {{ font-weight: 700; color: var(--indigo); margin-bottom: 4px; }}
    .extra-box {{
      margin-top: 12px; padding: 12px 14px; border-radius: 10px;
      background: rgba(168, 85, 247, .09); border: 1px solid rgba(168, 85, 247, .34); font-size: 12px;
    }}
    .extra-top {{
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 8px; margin-bottom: 10px;
    }}
    .extra-title {{ font-weight: 700; font-size: 13px; color: var(--purple); }}
    .extra-stats-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
      gap: 8px;
    }}
    .extra-stat {{
      background: rgba(15, 23, 42, .72); border: 1px solid rgba(168, 85, 247, .22);
      border-radius: 8px; padding: 8px 10px;
    }}
    .extra-stat .lbl {{
      display: block; font-size: 10px; text-transform: uppercase; letter-spacing: .4px;
      color: var(--muted); font-weight: 700; margin-bottom: 2px;
    }}
    .extra-stat strong {{ font-size: 14px; }}
    .meta-teal-val {{ color: var(--teal); }}
    .chart-box {{ margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--border); }}
    .chart-header {{
      display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px;
      font-size: 12px; color: var(--muted); margin-bottom: 8px;
    }}
    .chart-legend {{ display: inline-flex; align-items: center; gap: 8px; }}
    .dot {{ display: inline-block; width: 8px; height: 8px; border-radius: 50%; }}
    .dot.green {{ background: #22c55e; }}
    .dot.amber {{ background: #f59e0b; }}
    .dot.red {{ background: #ef4444; }}
    .chart-row {{
      display: grid; grid-template-columns: minmax(110px, 210px) 1fr 82px;
      align-items: center; gap: 10px; margin: 4px 0; font-size: 12px;
    }}
    .chart-label {{ white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: #cbd5e1; }}
    .chart-label a {{ color: #cbd5e1; }}
    .chart-label a:hover {{ color: #93c5fd; }}
    .chart-track {{ background: var(--surface-2); height: 10px; border-radius: 5px; overflow: hidden; }}
    .chart-fill {{ height: 100%; border-radius: 5px; }}
    .bar-green {{ background: #22c55e; }}
    .bar-amber {{ background: #f59e0b; }}
    .bar-red {{ background: #ef4444; }}
    .chart-val {{ text-align: right; font-weight: 700; font-variant-numeric: tabular-nums; }}
    .bar-green-txt {{ color: #86efac; }}
    .bar-amber-txt {{ color: #fcd34d; }}
    .bar-red-txt {{ color: #fca5a5; }}
    .cov-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; margin-top: 12px; }}
    .cov-card {{ background: #0f172a; border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }}
    .cov-red {{ border-color: rgba(239, 68, 68, .35); }}
    .cov-num {{ font-size: 22px; font-weight: 700; margin-top: 4px; }}
    .chips {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; }}
    .chip {{ background: var(--surface-2); border: 1px solid var(--border); border-radius: 999px; padding: 4px 10px; font-size: 12px; color: #cbd5e1; }}
    .ia-list {{ margin: 12px 0 0; padding-left: 18px; }}
    .ia-list li {{ margin-bottom: 8px; font-size: 14px; color: #e2e8f0; }}
    footer {{ margin-top: 24px; text-align: center; font-size: 12px; color: var(--muted); }}
    dialog {{
      background: var(--surface); color: var(--text); border: 1px solid var(--border);
      border-radius: 14px; padding: 20px; max-width: 440px; width: calc(100% - 32px);
    }}
    dialog::backdrop {{ background: rgba(0, 0, 0, .65); }}
    dialog h3 {{ margin: 0 0 8px; font-size: 17px; }}
    dialog p {{ margin: 0 0 12px; font-size: 13px; color: var(--muted); }}
    dialog input[type="password"] {{
      width: 100%; background: #0f172a; border: 1px solid var(--border); color: var(--text);
      border-radius: 8px; padding: 9px 11px; font-size: 13px; margin-bottom: 10px;
    }}
    .chk-row {{ display: flex; gap: 8px; align-items: center; font-size: 13px; margin: 6px 0; }}
    .dlg-actions {{ display: flex; justify-content: flex-end; gap: 8px; margin-top: 14px; flex-wrap: wrap; }}
    @media (max-width: 600px) {{
      .chart-row {{ grid-template-columns: minmax(90px, 130px) 1fr 72px; gap: 6px; }}
      .caixa-stats {{ text-align: left; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="header">
      <div>
        <h1>Board Games — Painel Diário</h1>
        <div class="header-sub">
          Atualizado em <strong><time id="updated-at" datetime="{_esc(agora_iso)}">{_esc(agora_fallback)}</time></strong> &bull;
          Coleção filtrada: {_esc(resumo.get('total_colecao', 0))} jogos
          ({_esc(resumo.get('filtrados_colecao', 0))} anúncios ignorados)
        </div>
      </div>
      <div class="header-actions">
        <button type="button" class="btn-primary" id="btn-refresh">&#8635; Atualizar dados</button>
        {btn_config_html}
      </div>
    </header>

    <div class="status-banner" id="status-banner">
      <span id="status-msg"></span>
      <a id="status-link" href="https://github.com/{_esc(repo_slug)}/actions" target="_blank" rel="noopener">Ver no GitHub Actions</a>
    </div>

    <section class="kpi-grid">
      <button type="button" class="kpi kpi-indigo" data-open="sec-caixas">
        <div class="lbl">Caixas OK</div>
        <div class="val">{caixas_boas}/{len(caixas)}</div>
        <div class="sub">Clique para abrir</div>
      </button>
      <button type="button" class="kpi kpi-blue" data-open="sec-nerdoletas">
        <div class="lbl">Alertas NL</div>
        <div class="val">{len(alertas_nl)}</div>
        <div class="sub">Trocas + leilões &le; 24h</div>
      </button>
      <button type="button" class="kpi kpi-green" data-open="sec-reais">
        <div class="lbl">Alertas R$</div>
        <div class="val">{len(alertas_reais)}</div>
        <div class="sub">Maiores descontos</div>
      </button>
      <button type="button" class="kpi" data-open="sec-nerdoletas">
        <div class="lbl">Ref. (1 NL)</div>
        <div class="val">{_esc(kpi_ref_brl_nl)}</div>
        <div class="sub">{_esc(sub_ref)}</div>
      </button>
      <button type="button" class="kpi" data-open="sec-nerdoletas">
        <div class="lbl">Ref. (R$ 1)</div>
        <div class="val">{_esc(kpi_ref_nl_brl)}</div>
        <div class="sub">{_esc(sub_ref)}</div>
      </button>
      <button type="button" class="kpi kpi-red" data-open="sec-cobertura">
        <div class="lbl">Sem preço</div>
        <div class="val">{len(jogos_sem_preco)}</div>
        <div class="sub">Prioritários</div>
      </button>
    </section>

    <div class="toolbar">
      <input type="search" id="search-input" class="search-input" placeholder="Filtrar jogos nas seções...">
      <div class="toolbar-btns">
        <button type="button" class="btn-secondary" id="btn-open-all">Abrir todas</button>
        <button type="button" class="btn-secondary" id="btn-close-all">Fechar todas</button>
      </div>
    </div>

    <main>
      {secoes_html}
    </main>

    <footer>
      <div>Quanto maior o valor em <strong>R$/NL</strong>, mais suas Nerdoletas rendem naquela troca ou leilão.</div>
      <div style="margin-top:6px;">
        <strong>*</strong> Jogos marcados com asterisco não tiveram preço encontrado nas lojas online
        (podem estar usando valor manual cadastrado ou R$ 0,00 nas Caixas Premiadas).
      </div>
    </footer>
  </div>

  <dialog id="dlg-refresh">
    <h3>Atualizar dados via GitHub Actions</h3>
    <p>
      Informe um Personal Access Token (fine-grained) do GitHub com permissão
      <strong>Actions: Read and write</strong> no repositório <code>{_esc(repo_slug)}</code>.
      Ele fica salvo apenas no seu navegador (<code>localStorage</code>).
    </p>
    <input type="password" id="inp-gh-token" placeholder="github_pat_...">
    <label class="chk-row"><input type="checkbox" id="chk-force" checked> Forçar recoleta completa de preços (--force)</label>
    <label class="chk-row"><input type="checkbox" id="chk-caixas"> Atualizar apenas Caixas Premiadas (--so-caixas)</label>
    <div class="dlg-actions">
      <button type="button" class="btn-secondary" id="btn-clear-token">Limpar token</button>
      <button type="button" class="btn-secondary" id="btn-cancel-dlg">Cancelar</button>
      <button type="button" class="btn-primary" id="btn-confirm-refresh">Salvar e atualizar</button>
    </div>
  </dialog>

  <script>
    (function() {{
      const REPO = "{_esc(repo_slug)}";
      const WORKFLOW = "{_esc(workflow)}";
      const WEBHOOK_URL = "{_esc(webhook_url)}";
      const TOKEN_KEY = "bg_gh_actions_token";

      const elUpdated = document.getElementById("updated-at");
      if (elUpdated && elUpdated.dateTime) {{
        const dt = new Date(elUpdated.dateTime);
        if (!Number.isNaN(dt.getTime())) {{
          const dataFmt = new Intl.DateTimeFormat("pt-BR", {{
            day: "2-digit", month: "2-digit", year: "numeric"
          }}).format(dt);
          const horaFmt = new Intl.DateTimeFormat("pt-BR", {{
            hour: "2-digit", minute: "2-digit", hour12: false
          }}).format(dt);
          const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
          elUpdated.textContent = dataFmt + " às " + horaFmt;
          if (tz) elUpdated.title = "Fuso do navegador: " + tz;
        }}
      }}

      const accordions = () => Array.from(document.querySelectorAll("details.accordion"));
      document.getElementById("btn-open-all").addEventListener("click", () => {{
        accordions().forEach(d => d.open = true);
      }});
      document.getElementById("btn-close-all").addEventListener("click", () => {{
        accordions().forEach(d => d.open = false);
      }});

      document.querySelectorAll("[data-open]").forEach(btn => {{
        btn.addEventListener("click", () => {{
          const el = document.getElementById(btn.dataset.open);
          if (el) {{
            el.open = true;
            el.scrollIntoView({{ behavior: "smooth", block: "start" }});
          }}
        }});
      }});

      const btnMais = document.getElementById("btn-toggle-reais");
      if (btnMais) {{
        let expanded = false;
        btnMais.addEventListener("click", () => {{
          expanded = !expanded;
          document.querySelectorAll(".extra-reais").forEach(tr => tr.classList.toggle("hidden", !expanded));
          btnMais.textContent = expanded ? "Mostrar apenas Top 10" : "Mostrar todos (" + btnMais.dataset.total + ")";
        }});
      }}

      const searchInput = document.getElementById("search-input");
      searchInput.addEventListener("input", () => {{
        const q = searchInput.value.trim().toLowerCase();
        document.querySelectorAll("[data-search]").forEach(el => {{
          const match = !q || (el.dataset.search || "").includes(q);
          if (el.classList.contains("extra-reais") && !q && btnMais && btnMais.textContent.startsWith("Mostrar todos")) {{
            el.classList.add("hidden");
          }} else {{
            el.classList.toggle("hidden", !match);
          }}
        }});
        if (q) accordions().forEach(d => d.open = true);
      }});

      const banner = document.getElementById("status-banner");
      const statusMsg = document.getElementById("status-msg");
      const statusLink = document.getElementById("status-link");
      const btnRefresh = document.getElementById("btn-refresh");
      const dlg = document.getElementById("dlg-refresh");
      const inpToken = document.getElementById("inp-gh-token");
      const chkForce = document.getElementById("chk-force");
      const chkCaixas = document.getElementById("chk-caixas");

      function showStatus(msg, cls, url) {{
        statusMsg.textContent = msg;
        banner.className = "status-banner show " + (cls || "");
        if (url) statusLink.href = url;
      }}

      async function pollWorkflow(token, startedAtIso) {{
        for (let i = 0; i < 90; i++) {{
          await new Promise(r => setTimeout(r, 10000));
          try {{
            const resp = await fetch(
              `https://api.github.com/repos/${{REPO}}/actions/workflows/${{WORKFLOW}}/runs?per_page=3`,
              {{ headers: {{ Authorization: "Bearer " + token, Accept: "application/vnd.github+json" }} }}
            );
            if (!resp.ok) continue;
            const data = await resp.json();
            const run = (data.workflow_runs || []).find(r => r.created_at >= startedAtIso) || (data.workflow_runs || [])[0];
            if (!run) continue;
            if (run.status === "completed") {{
              if (run.conclusion === "success") {{
                showStatus("Atualização concluída! Recarregando painel...", "ok", run.html_url);
                setTimeout(() => window.location.reload(), 3000);
              }} else {{
                showStatus("Execução finalizada com status: " + run.conclusion, "err", run.html_url);
                btnRefresh.disabled = false;
              }}
              return;
            }}
            showStatus("Atualização em andamento (" + run.status + ")...", "", run.html_url);
          }} catch (_) {{}}
        }}
        btnRefresh.disabled = false;
      }}

      async function dispararAtualizacao(token) {{
        btnRefresh.disabled = true;
        showStatus("Disparando atualização no GitHub Actions...", "");
        const startedAt = new Date(Date.now() - 5000).toISOString();
        try {{
          const resp = await fetch(
            `https://api.github.com/repos/${{REPO}}/actions/workflows/${{WORKFLOW}}/dispatches`,
            {{
              method: "POST",
              headers: {{
                Authorization: "Bearer " + token,
                Accept: "application/vnd.github+json",
                "Content-Type": "application/json"
              }},
              body: JSON.stringify({{
                ref: "main",
                inputs: {{
                  forcar_precos: Boolean(chkForce.checked),
                  so_caixas: Boolean(chkCaixas.checked)
                }}
              }})
            }}
          );
          if (resp.status === 204) {{
            showStatus("Atualização iniciada! Acompanhando execução (pode levar alguns minutos)...", "ok");
            pollWorkflow(token, startedAt);
          }} else if (resp.status === 401 || resp.status === 403) {{
            showStatus("Token inválido ou sem permissão Actions: Read and write.", "err");
            btnRefresh.disabled = false;
            dlg.showModal();
          }} else {{
            const txt = await resp.text();
            showStatus("Erro HTTP " + resp.status + " ao disparar workflow: " + txt.slice(0, 140), "err");
            btnRefresh.disabled = false;
          }}
        }} catch (err) {{
          showStatus("Falha de rede ao acionar GitHub Actions: " + err, "err");
          btnRefresh.disabled = false;
        }}
      }}

      async function pollWebhook(startedAtIso) {{
        for (let i = 0; i < 90; i++) {{
          await new Promise(r => setTimeout(r, 10000));
          try {{
            const resp = await fetch(WEBHOOK_URL + "/status", {{ cache: "no-store" }});
            if (!resp.ok) continue;
            const data = await resp.json();
            const run = data && data.run;
            if (!run) continue;
            if (run.created_at && run.created_at < startedAtIso && run.status === "completed") continue;
            if (run.status === "completed") {{
              if (run.conclusion === "success") {{
                showStatus("Atualização concluída! Recarregando painel...", "ok", run.html_url);
                setTimeout(() => window.location.reload(), 3000);
              }} else {{
                showStatus("Execução finalizada com status: " + run.conclusion, "err", run.html_url);
                btnRefresh.disabled = false;
              }}
              return;
            }}
            showStatus("Atualização em andamento (" + run.status + ")...", "", run.html_url);
          }} catch (_) {{}}
        }}
        btnRefresh.disabled = false;
      }}

      async function dispararViaWebhook() {{
        btnRefresh.disabled = true;
        showStatus("Disparando atualização...", "");
        const startedAt = new Date(Date.now() - 15000).toISOString();
        try {{
          const resp = await fetch(WEBHOOK_URL, {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ forcar_precos: true, so_caixas: false }})
          }});
          const data = await resp.json().catch(() => ({{}}));
          if (resp.status === 202 || data.started) {{
            showStatus(data.message || "Atualização iniciada! Acompanhando execução...", "ok", data.html_url);
            pollWebhook(startedAt);
          }} else if (data.already_running) {{
            showStatus(data.message || "Já existe uma atualização em andamento...", "ok", data.html_url);
            pollWebhook("1970-01-01T00:00:00Z");
          }} else if (resp.status === 429) {{
            showStatus(data.message || "Atualização recente já realizada. Aguarde alguns minutos.", "", data.html_url);
            btnRefresh.disabled = false;
          }} else {{
            showStatus(data.message || ("Erro HTTP " + resp.status + " ao disparar atualização."), "err", data.html_url);
            btnRefresh.disabled = false;
          }}
        }} catch (err) {{
          showStatus("Falha de rede ao acionar o serviço de atualização: " + err, "err");
          btnRefresh.disabled = false;
        }}
      }}

      btnRefresh.addEventListener("click", () => {{
        if (WEBHOOK_URL) {{
          dispararViaWebhook();
          return;
        }}
        const saved = localStorage.getItem(TOKEN_KEY) || "";
        if (!saved) {{
          inpToken.value = "";
          dlg.showModal();
        }} else {{
          dispararAtualizacao(saved);
        }}
      }});

      const btnConfig = document.getElementById("btn-config-token");
      if (btnConfig) {{
        btnConfig.addEventListener("click", () => {{
          inpToken.value = localStorage.getItem(TOKEN_KEY) || "";
          dlg.showModal();
        }});
      }}

      document.getElementById("btn-cancel-dlg").addEventListener("click", () => dlg.close());
      document.getElementById("btn-clear-token").addEventListener("click", () => {{
        localStorage.removeItem(TOKEN_KEY);
        inpToken.value = "";
        showStatus("Token removido do navegador.", "");
        dlg.close();
      }});
      document.getElementById("btn-confirm-refresh").addEventListener("click", () => {{
        const tok = inpToken.value.trim();
        if (!tok) {{
          showStatus("Informe um token válido ou abra o GitHub Actions manualmente.", "err");
          return;
        }}
        localStorage.setItem(TOKEN_KEY, tok);
        dlg.close();
        dispararAtualizacao(tok);
      }});
    }})();
  </script>
</body>
</html>
"""


def gerar_painel_html(
    resumo: dict,
    caminho_saida: Path = CAMINHO_PAINEL_HTML,
    incluir_ia: bool = True,
    repo: Optional[str] = None,
    refresh_webhook_url: Optional[str] = None,
) -> Path:
    """Gera (e grava atomicamente) o painel HTML interativo em site/index.html."""
    dados = dict(resumo)
    if incluir_ia and "analise_ia" not in dados:
        dados["analise_ia"] = gerar_analise_ia(dados)

    conteudo = montar_painel_html(
        dados, repo=repo, refresh_webhook_url=refresh_webhook_url
    )
    caminho_saida.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = caminho_saida.with_suffix(".html.tmp")
    tmp_path.write_text(conteudo, encoding="utf-8")
    os.replace(tmp_path, caminho_saida)
    print(f"[PAINEL] Painel interativo salvo em {caminho_saida}")
    return caminho_saida
