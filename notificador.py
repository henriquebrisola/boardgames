import html
import os
import re
import smtplib
import time
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

from analise_ia import gerar_analise_ia
from monitor_lojas.parser import chave_canonica_jogo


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
    """Converte ocorrências 'R$ 12.34' para o padrão brasileiro 'R$ 12,34'."""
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


def _extrair_motivo_nl(motivo_alerta: str) -> str:
    """Mantém apenas a parte referente a Nerdoletas para não poluir a tabela de NL."""
    partes = [p.strip() for p in (motivo_alerta or "").split("|") if p.strip()]
    partes_nl = [p for p in partes if "/NL" in p or "NL" in p]
    escolhido = " · ".join(partes_nl) if partes_nl else " · ".join(partes)
    return _fmt_brl_em_texto(escolhido)


def _fmt_num_ptbr(valor: float, casas: int = 2) -> str:
    return f"{valor:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _url_curta_txt(url: str) -> str:
    """Encurta URLs gigantes do Google Shopping no corpo em texto puro."""
    texto = (url or "").strip()
    if "google.com/search" in texto and "ibp=oshop" in texto:
        return "[Google Shopping]"
    return texto


def _fmt_taxa_par(row: dict) -> str:
    """Formata 'R$ 0,89/NL · 1,13 NL/R$' a partir de uma linha de alerta em Nerdoletas."""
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


def _badge(texto: str, bg: str, fg: str) -> str:
    return (
        f"<span style='display:inline-block;padding:2px 8px;border-radius:10px;"
        f"font-size:11px;font-weight:700;background:{bg};color:{fg};white-space:nowrap;'>"
        f"{_esc(texto)}</span>"
    )


def _render_secao_caixas_txt(caixas: list[dict]) -> list[str]:
    linhas = [f"\n=== CAIXAS PREMIADAS NERDOLADA ({len(caixas)}) ==="]
    if not caixas:
        linhas.append("Nenhuma caixa premiada encontrada.")
        return linhas
    for c in caixas:
        status = "VALE A PENA" if c.get("vale_a_pena") else "NÃO VALE"
        chance = c.get("chance_acima_preco_pct")
        chance_txt = (
            f" | Chance > pago: {_fmt_num_ptbr(float(chance), 1)}% "
            f"({c.get('jogos_acima_preco', 0)}/{c.get('jogos_base_calculo', 0)})"
            if chance is not None
            else ""
        )
        linhas.append(
            f"- [{status}] {c.get('caixa')}: {_fmt_brl(c.get('preco_caixa_brl'))} | "
            f"Média: {_fmt_brl(c.get('media_brl'))}{chance_txt} | "
            f"Menor: {c.get('menor_jogo')} ({_fmt_brl(c.get('menor_preco_brl'))}) | "
            f"Maior: {c.get('maior_jogo')} ({_fmt_brl(c.get('maior_preco_brl'))})"
        )
        if c.get("bonus_extras"):
            linhas.append(f"  Extras/Cupom: {c['bonus_extras']}")
        if c.get("eh_alacarte") and c.get("melhor_selecao"):
            linhas.append("  Melhor caixa possível (À La Carte):")
            for grp in c["melhor_selecao"]:
                escolhas = ", ".join(
                    f"{e['jogo']} ({_fmt_brl(e['preco_brl'])})"
                    for e in grp.get("escolhidos") or []
                )
                linhas.append(f"    - {grp['grupo']} ({grp['max_escolhas']}): {escolhas}")
        jogos_det = sorted(
            c.get("jogos_detalhe") or [],
            key=lambda j: -float(j.get("preco_brl") or 0),
        )
        if jogos_det:
            max_p = max(float(j.get("preco_brl") or 0) for j in jogos_det) or 1.0
            preco_cx = float(c.get("preco_caixa_brl") or 0)
            linhas.append(f"  Distribuição de preços ({len(jogos_det)} jogos):")
            for j in jogos_det:
                p = float(j.get("preco_brl") or 0)
                blocos = max(1, int(round((p / max_p) * 16)))
                tag = "[+]" if p >= preco_cx else ("[!]" if p < preco_cx * 0.5 else "[~]")
                linhas.append(
                    f"    {tag} {j.get('jogo')}: {'█' * blocos} {_fmt_brl(p)}"
                )
        linhas.append(f"  Veredito: {c.get('motivo_veredito', '')} | {c.get('url_caixa', '')}")
    return linhas


def _coletar_sem_preco(
    linhas: list[dict],
    caixas: list[dict],
    desejos_avaliados: Optional[list[dict]] = None,
) -> tuple[list[str], int]:
    """
    Retorna (lista_ordenada_jogos_sem_preco, total_jogos_unicos_prioritarios)
    considerando apenas jogos em: caixa premiada, leilão (nerdoleta),
    lista de desejos ou mercado de trocas.
    """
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
        for j in c.get("jogos_detalhe") or []:
            nome = str(j.get("jogo") or "").strip()
            if nome:
                chave = chave_canonica_jogo(nome)
                todos.setdefault(chave, nome)
                tem_preco.add(chave)
                sem_preco.pop(chave, None)
        for nome_sp in c.get("jogos_sem_preco") or []:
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

    lista_sem_preco = sorted(sem_preco.values(), key=lambda s: s.lower())
    return lista_sem_preco, len(todos)


def _render_secao_sem_preco_txt(
    jogos_sem_preco: list[str],
    total_prioritarios: int,
    total_com_preco: Optional[int] = None,
    total_monitorados: Optional[int] = None,
) -> list[str]:
    linhas = [
        "\n=== RESUMO DE PRECIFICAÇÃO ===",
        f"- Prioritários sem preço (caixa, leilão, desejos e trocas): "
        f"{len(jogos_sem_preco)}/{total_prioritarios}",
    ]
    if total_com_preco is not None and total_monitorados is not None:
        linhas.append(
            f"- Cobertura geral (com preço / listados): {total_com_preco}/{total_monitorados}"
        )
    if jogos_sem_preco:
        linhas.append("Sem preço (prioritários):")
        for nome in jogos_sem_preco:
            linhas.append(f"  - {nome}")
    else:
        linhas.append("Todos os jogos prioritários possuem preço.")
    return linhas


def _render_secao_sem_preco_html(
    jogos_sem_preco: list[str],
    total_prioritarios: int,
    total_com_preco: Optional[int] = None,
    total_monitorados: Optional[int] = None,
) -> str:
    tem_geral = total_com_preco is not None and total_monitorados is not None
    largura = "50%" if tem_geral else "100%"

    card_pri = (
        f"<td width='{largura}' style='padding:12px 14px;background:#fef2f2;"
        f"border:1px solid #fecaca;border-radius:8px;vertical-align:top;'>"
        "<div style='font-size:10px;color:#991b1b;text-transform:uppercase;font-weight:700;'>"
        "Prioritários sem preço</div>"
        f"<div style='font-size:20px;font-weight:700;color:#7f1d1d;margin-top:3px;'>"
        f"{len(jogos_sem_preco)}/{total_prioritarios}</div>"
        "<div style='font-size:11px;color:#991b1b;margin-top:2px;'>"
        "Caixa, leilão, desejos e trocas</div>"
        "</td>"
    )
    card_geral = (
        f"<td width='50%' style='padding:12px 14px;background:#f8fafc;"
        f"border:1px solid #cbd5e1;border-radius:8px;vertical-align:top;'>"
        "<div style='font-size:10px;color:#475569;text-transform:uppercase;font-weight:700;'>"
        "Cobertura geral</div>"
        f"<div style='font-size:20px;font-weight:700;color:#0f172a;margin-top:3px;'>"
        f"{total_com_preco}/{total_monitorados}</div>"
        "<div style='font-size:11px;color:#64748b;margin-top:2px;'>"
        "Jogos com preço / listados para consulta</div>"
        "</td>"
        if tem_geral
        else ""
    )

    partes = [
        "<tr><td style='padding:16px 24px 8px;'>",
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='6' style='margin:0 -6px;'><tr>",
        card_pri,
        card_geral,
        "</tr></table>",
    ]
    if jogos_sem_preco:
        itens_html = " &bull; ".join(_esc(nome) for nome in jogos_sem_preco)
        partes.append(
            "<div style='margin-top:8px;padding:10px 12px;background:#f8fafc;"
            "border:1px solid #e2e8f0;border-radius:8px;font-size:12px;color:#475569;line-height:1.6;'>"
            f"<strong style='color:#0f172a;'>Sem preço (caixa, leilão, desejos ou trocas):</strong> "
            f"{itens_html}</div>"
        )
    else:
        partes.append(
            "<div style='margin-top:8px;font-size:12px;color:#64748b;'>"
            "Todos os jogos em caixa, leilão, desejos ou trocas possuem preço.</div>"
        )
    partes.append("</td></tr>")
    return "\n".join(partes)


def _render_grafico_caixa_html(c: dict, row_bg: str) -> str:
    """Renderiza gráfico horizontal em HTML/CSS com a distribuição de preços dos jogos da caixa."""
    jogos_det = sorted(
        c.get("jogos_detalhe") or [],
        key=lambda j: -float(j.get("preco_brl") or 0),
    )
    if not jogos_det:
        return ""

    preco_cx = float(c.get("preco_caixa_brl") or 0)
    max_p = max(float(j.get("preco_brl") or 0) for j in jogos_det) or 1.0
    media_txt = _fmt_brl(c.get("media_brl")) if c.get("media_brl") is not None else "—"

    linhas_barras: list[str] = []
    for j in jogos_det:
        p = float(j.get("preco_brl") or 0)
        pct = max(4, min(100, int(round((p / max_p) * 100))))
        if p >= preco_cx:
            cor_barra = "#16a34a"
            cor_txt = "#166534"
        elif p < preco_cx * 0.5:
            cor_barra = "#dc2626"
            cor_txt = "#991b1b"
        else:
            cor_barra = "#d97706"
            cor_txt = "#92400e"

        linhas_barras.append(
            "<tr>"
            f"<td style='padding:2px 8px 2px 0;font-size:11px;color:#334155;"
            f"white-space:nowrap;max-width:190px;overflow:hidden;text-overflow:ellipsis;'>"
            f"{_esc(j.get('jogo'))}</td>"
            "<td width='100%' style='padding:2px 8px 2px 0;vertical-align:middle;'>"
            "<div style='background:#e2e8f0;border-radius:4px;height:10px;width:100%;overflow:hidden;'>"
            f"<div style='background:{cor_barra};height:10px;width:{pct}%;border-radius:4px;'></div>"
            "</div></td>"
            f"<td style='padding:2px 0;font-size:11px;font-weight:700;color:{cor_txt};"
            f"white-space:nowrap;text-align:right;'>{_esc(_fmt_brl(p))}</td>"
            "</tr>"
        )

    legenda = (
        f"<div style='font-size:11px;color:#475569;margin-bottom:6px;'>"
        f"<strong style='color:#0f172a;'>Distribuição de preços ({len(jogos_det)} jogos)</strong> "
        f"&bull; Caixa: <strong>{_esc(_fmt_brl(preco_cx))}</strong> &bull; "
        f"Média: <strong>{_esc(media_txt)}</strong><br>"
        "<span style='color:#16a34a;'>&#9679;</span> &ge; caixa &nbsp; "
        "<span style='color:#d97706;'>&#9679;</span> 50%&ndash;99% &nbsp; "
        "<span style='color:#dc2626;'>&#9679;</span> &lt; 50%</div>"
    )
    return (
        f"<tr style='background:{row_bg};'>"
        "<td colspan='4' style='padding:8px 12px 12px;border-bottom:1px solid #e2e8f0;'>"
        f"{legenda}"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        "style='border-collapse:collapse;'>"
        f"{''.join(linhas_barras)}"
        "</table></td></tr>"
    )


def _render_secao_analise_ia_txt(analise_ia: Optional[dict]) -> list[str]:
    if not analise_ia:
        return []
    pontos = [str(p).strip() for p in (analise_ia.get("pontos") or []) if str(p).strip()]
    if not pontos:
        return []
    fonte = str(analise_ia.get("fonte") or "IA").strip()
    linhas = [f"\n=== ANÁLISE POR IA ({fonte}) ==="]
    for p in pontos:
        linhas.append(f"- {p}")
    return linhas


def _render_secao_analise_ia_html(analise_ia: Optional[dict]) -> str:
    if not analise_ia:
        return ""
    pontos = [str(p).strip() for p in (analise_ia.get("pontos") or []) if str(p).strip()]
    if not pontos:
        return ""
    fonte = str(analise_ia.get("fonte") or "IA").strip()
    itens_html = "".join(
        f"<li style='margin:0 0 6px;color:#1e293b;font-size:13px;line-height:1.5;'>{_esc(p)}</li>"
        for p in pontos
    )
    return (
        "<tr><td style='padding:12px 24px 16px;'>"
        "<div style='padding:14px 16px;background:#eef2ff;border:1px solid #c7d2fe;"
        "border-radius:8px;'>"
        "<div style='font-size:13px;font-weight:700;color:#312e81;margin-bottom:8px;'>"
        f"Análise por IA "
        f"<span style='font-size:11px;font-weight:400;color:#4f46e5;'>({ _esc(fonte) })</span>"
        "</div>"
        f"<ul style='margin:0;padding-left:18px;'>{itens_html}</ul>"
        "</div></td></tr>"
    )


def _render_secao_caixas_html(caixas: list[dict], th_style: str, td_style: str) -> str:
    partes: list[str] = [
        "<tr><td style='padding:16px 24px 8px;'>",
        f"<h3 style='margin:0 0 10px;font-size:16px;color:#0f172a;'>"
        f"Caixas Premiadas Nerdolada ({len(caixas)}) "
        "<span style='font-size:12px;font-weight:400;color:#64748b;'>"
        "Média &gt; preço e menor jogo &ge; 50% da caixa</span></h3>",
    ]
    if not caixas:
        partes.append(
            "<p style='margin:0;font-size:13px;color:#64748b;'>"
            "Nenhuma caixa premiada encontrada hoje.</p>"
        )
    else:
        partes.append(
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            "style='border-collapse:collapse;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;'>"
            "<thead><tr>"
            f"<th style='{th_style}'>Status</th>"
            f"<th style='{th_style}'>Caixa</th>"
            f"<th style='{th_style}'>Média vs Caixa</th>"
            f"<th style='{th_style}'>Menor / Análise</th>"
            "</tr></thead><tbody>"
        )
        for idx, c in enumerate(caixas):
            row_bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
            if c.get("vale_a_pena"):
                status_html = _badge("VALE A PENA", "#dcfce7", "#166534")
            else:
                status_html = _badge("NÃO VALE", "#fee2e2", "#991b1b")
            if c.get("eh_alacarte"):
                status_html += (
                    "<div style='margin-top:4px;'>"
                    + _badge("À LA CARTE", "#e0e7ff", "#3730a3")
                    + "</div>"
                )

            url_caixa = c.get("url_caixa") or ""
            nome_html = (
                f"<a href='{_esc(url_caixa)}' style='color:#0f172a;text-decoration:none;font-weight:700;'>"
                f"{_esc(c.get('caixa'))} &rsaquo;</a>"
                if url_caixa
                else f"<strong>{_esc(c.get('caixa'))}</strong>"
            )
            extra_html = (
                f"<div style='font-size:11px;color:#64748b;margin-top:2px;'>"
                f"{_esc(c['bonus_extras'])}</div>"
                if c.get("bonus_extras")
                else ""
            )
            media_str = _fmt_brl(c.get("media_brl")) if c.get("media_brl") is not None else "—"
            preco_str = _fmt_brl(c.get("preco_caixa_brl"))
            chance_val = c.get("chance_acima_preco_pct")
            chance_html = (
                f"<div style='font-size:11px;color:#0f766e;font-weight:700;margin-top:3px;'>"
                f"Chance &gt; pago: {_fmt_num_ptbr(float(chance_val), 1)}% "
                f"({_esc(c.get('jogos_acima_preco', 0))}/{_esc(c.get('jogos_base_calculo', 0))})</div>"
                if chance_val is not None
                else ""
            )
            menor_str = (
                f"{c.get('menor_jogo')}: {_fmt_brl(c.get('menor_preco_brl'))}"
                if c.get("menor_preco_brl") is not None
                else "—"
            )
            partes.append(
                f"<tr style='background:{row_bg};'>"
                f"<td style='{td_style}white-space:nowrap;'>{status_html}</td>"
                f"<td style='{td_style}'>{nome_html}"
                f"<div style='font-size:11px;color:#64748b;'>"
                f"{_esc(c.get('jogos_com_preco', 0))}/{_esc(c.get('jogos_total', 0))} jogos precificados</div>"
                f"{extra_html}</td>"
                f"<td style='{td_style}white-space:nowrap;'>"
                f"<div><strong>{_esc(media_str)}</strong></div>"
                f"<div style='font-size:12px;color:#475569;'>Caixa: {_esc(preco_str)}</div>"
                f"{chance_html}</td>"
                f"<td style='{td_style}line-height:1.4;'>"
                f"<div style='font-size:12px;color:#0f172a;font-weight:600;'>Menor: {_esc(menor_str)}</div>"
                f"<div style='font-size:11px;color:#475569;'>{_esc(c.get('motivo_veredito', ''))}</div>"
                f"</td></tr>"
            )
            if c.get("eh_alacarte") and c.get("melhor_selecao"):
                grp_linhas = []
                for grp in c["melhor_selecao"]:
                    nomes_g = ", ".join(
                        f"{_esc(e['jogo'])} ({_esc(_fmt_brl(e['preco_brl']))})"
                        for e in grp.get("escolhidos") or []
                    )
                    grp_linhas.append(
                        f"<strong>{_esc(grp['grupo'])} ({_esc(grp['max_escolhas'])}):</strong> {nomes_g}"
                    )
                partes.append(
                    f"<tr style='background:{row_bg};'>"
                    f"<td colspan='4' style='padding:6px 12px 12px;font-size:11px;color:#475569;"
                    f"border-bottom:1px solid #e2e8f0;line-height:1.5;'>"
                    f"<strong style='color:#3730a3;'>Melhor caixa possível:</strong> "
                    f"{'<br>'.join(grp_linhas)}</td></tr>"
                )
            grafico_html = _render_grafico_caixa_html(c, row_bg)
            if grafico_html:
                partes.append(grafico_html)
        partes.append("</tbody></table>")
    partes.append("</td></tr>")
    return "\n".join(partes)


def montar_conteudo_email_caixas(
    caixas: list[dict],
    analise_ia: Optional[dict] = None,
) -> tuple[str, str, str]:
    """Gera e-mail dedicado apenas à análise de Caixas Premiadas."""
    data_str = datetime.now().strftime("%d/%m/%Y")
    boas = sum(1 for c in caixas if c.get("vale_a_pena"))
    jogos_sem_preco, total_jogos = _coletar_sem_preco([], caixas)
    assunto = (
        f"[BoardGames] Caixas Premiadas: {boas} recomendada(s) ({data_str})"
        if boas > 0
        else f"[BoardGames] Caixas Premiadas: nenhuma recomendada ({data_str})"
    )
    txt_parts = [
        f"Análise de Caixas Premiadas — Nerdolada ({data_str})",
        f"Jogos sem precificação: {len(jogos_sem_preco)}/{total_jogos}",
    ]
    txt_parts.extend(_render_secao_caixas_txt(caixas))
    txt_parts.extend(_render_secao_sem_preco_txt(jogos_sem_preco, total_jogos))
    txt_parts.extend(_render_secao_analise_ia_txt(analise_ia))
    corpo_txt = "\n".join(txt_parts)

    th_style = (
        "padding:10px 12px;text-align:left;font-size:12px;text-transform:uppercase;"
        "letter-spacing:0.4px;color:#475569;border-bottom:2px solid #cbd5e1;"
        "background:#f1f5f9;"
    )
    td_style = (
        "padding:10px 12px;font-size:13px;vertical-align:top;"
        "border-bottom:1px solid #e2e8f0;color:#1e293b;"
    )
    corpo_html = "\n".join(
        [
            "<!DOCTYPE html><html lang='pt-BR'><body style='margin:0;padding:16px;"
            "font-family:Arial,Helvetica,sans-serif;background:#f8fafc;color:#1e293b;'>",
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            "style='max-width:740px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;"
            "border-radius:10px;overflow:hidden;'>",
            "<tr><td style='padding:20px 24px;background:#0f172a;color:#f8fafc;'>",
            "<div style='font-size:20px;font-weight:700;margin-bottom:4px;'>Caixas Premiadas — Nerdolada</div>",
            f"<div style='font-size:13px;color:#cbd5e1;'>{_esc(data_str)} &bull; "
            f"{len(caixas)} caixa(s) analisada(s) &bull; {boas} recomendada(s)</div>",
            "</td></tr>",
            "<tr><td style='padding:16px 24px 8px;'>",
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='8' style='margin:0 -8px;'><tr>",
            "<td width='50%' style='padding:12px;background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;'>"
            "<div style='font-size:11px;color:#475569;text-transform:uppercase;font-weight:700;'>Recomendadas</div>"
            f"<div style='font-size:21px;font-weight:700;color:#0f172a;margin-top:2px;'>{boas}/{len(caixas)}</div>"
            "</td>",
            "<td width='50%' style='padding:12px;background:#fef2f2;border:1px solid #fecaca;border-radius:8px;'>"
            "<div style='font-size:11px;color:#991b1b;text-transform:uppercase;font-weight:700;'>Sem preço</div>"
            f"<div style='font-size:21px;font-weight:700;color:#7f1d1d;margin-top:2px;'>{len(jogos_sem_preco)}</div>"
            "</td></tr></table></td></tr>",
            _render_secao_caixas_html(caixas, th_style, td_style),
            _render_secao_sem_preco_html(jogos_sem_preco, total_jogos),
            _render_secao_analise_ia_html(analise_ia),
            "<tr><td style='padding:16px 24px 20px;border-top:1px solid #e2e8f0;'>"
            "<div style='font-size:12px;color:#64748b;'>"
            "Critério: média dos jogos maior que o preço da caixa e menor jogo com pelo menos 50% "
            "do valor da caixa.</div></td></tr>",
            "</table></body></html>",
        ]
    )
    return assunto, corpo_txt, corpo_html


def montar_conteudo_email(resumo: dict) -> tuple[str, str, str]:
    """Gera (assunto, corpo_texto, corpo_html) em pt-BR, organizado em tabelas e cards."""
    alertas_reais = list(resumo.get("alertas_reais") or [])
    alertas_nl = list(resumo.get("alertas_nerdoletas") or [])
    oportunidades_desejos = list(resumo.get("oportunidades_desejos") or [])
    caixas_premiadas = list(resumo.get("caixas_premiadas") or [])
    linhas = resumo.get("linhas") or []
    desejos_avaliados = list(resumo.get("desejos_avaliados") or [])
    jogos_sem_preco, total_jogos_avaliados = _coletar_sem_preco(
        linhas, caixas_premiadas, desejos_avaliados=desejos_avaliados
    )
    total_monitorados = resumo.get("total_jogos_monitorados")
    total_com_preco = resumo.get("total_jogos_com_preco")
    total_alertas = len(alertas_reais) + len(alertas_nl)
    data_str = datetime.now().strftime("%d/%m/%Y")
    ref_nl = resumo.get("mediana_brl_nl")

    if total_alertas > 0 and oportunidades_desejos:
        assunto = (
            f"[BoardGames] {total_alertas} alerta(s) de preço barato "
            f"· {len(oportunidades_desejos)} desejo(s) ({data_str})"
        )
    elif total_alertas > 0:
        assunto = f"[BoardGames] {total_alertas} alerta(s) de preço barato ({data_str})"
    elif oportunidades_desejos:
        assunto = (
            f"[BoardGames] {len(oportunidades_desejos)} oportunidade(s) "
            f"na Lista de Desejos ({data_str})"
        )
    else:
        assunto = f"[BoardGames] Resumo diário — sem alertas ({data_str})"

    # Ordena alertas em R$ do maior desconto para o menor (facilita leitura)
    alertas_reais_ord = sorted(
        alertas_reais,
        key=lambda a: -_extrair_maior_desconto_pct(a.get("motivos") or []),
    )
    alertas_reais_top = alertas_reais_ord[:10]

    # Ordena alertas em NL: leilões expirando logo primeiro, depois trocas
    alertas_nl_ord = sorted(
        alertas_nl,
        key=lambda r: (
            0 if r.get("origem") == "leilao" else 1,
            float(str(r.get("horas_restantes") or "9999").replace(",", ".")),
        ),
    )

    # --- Versão texto puro (ordem: Caixas -> Nerdoletas -> Desejos -> Reais -> Sem preço) ---
    partes_txt: list[str] = [
        f"Monitoramento Diário de Board Games ({data_str})",
        f"Coleção filtrada (Tenho + Favoritos): {resumo.get('total_colecao', 0)} jogos "
        f"({resumo.get('filtrados_colecao', 0)} anúncios removidos)",
        f"Jogos sem precificação: {len(jogos_sem_preco)}/{total_jogos_avaliados}",
    ]
    if ref_nl:
        ref_nl_por_brl = 1.0 / ref_nl
        fonte_ref = resumo.get("fonte_referencia_nl", "trocas_anunciadas")
        if fonte_ref == "leiloes_encerrados":
            qtd_j = resumo.get("qtd_jogos_ref_leilao", 0)
            qtd_v = resumo.get("total_vendas_ref_leilao", 0)
            partes_txt.append(
                f"Referência real (leilões encerrados: {qtd_j} jogos / {qtd_v} vendas): "
                f"1 NL ≈ {_fmt_brl(ref_nl, 2)} · R$ 1,00 ≈ {_fmt_num_ptbr(ref_nl_por_brl, 2)} NL"
            )
            if resumo.get("mediana_brl_nl_trocas"):
                mt = resumo["mediana_brl_nl_trocas"]
                partes_txt.append(
                    f"Comparativo (trocas anunciadas): 1 NL ≈ {_fmt_brl(mt, 2)} · "
                    f"R$ 1,00 ≈ {_fmt_num_ptbr(1.0 / mt, 2)} NL"
                )
        else:
            partes_txt.append(
                f"Referência de mercado (trocas anunciadas): 1 NL ≈ {_fmt_brl(ref_nl, 2)} · "
                f"R$ 1,00 ≈ {_fmt_num_ptbr(ref_nl_por_brl, 2)} NL"
            )

    partes_txt.extend(_render_secao_caixas_txt(caixas_premiadas))

    partes_txt.append(
        f"\n=== MUITO BARATO EM NERDOLETAS — Trocas + Leilões <= 24h ({len(alertas_nl_ord)}) ==="
    )
    if alertas_nl_ord:
        for r in alertas_nl_ord:
            prazo = f" | expira em {_fmt_horas(r['horas_restantes'])}" if r.get("horas_restantes") else ""
            taxa_par = _fmt_taxa_par(r)
            motivo_nl = _extrair_motivo_nl(r.get("motivo_alerta", ""))
            m_vant = re.search(r"\([^)]*\)", motivo_nl)
            vant_txt = f" {m_vant.group(0)}" if m_vant else ""
            if taxa_par:
                detalhe_nl = f"{taxa_par}{vant_txt} | "
            elif motivo_nl:
                detalhe_nl = f"{motivo_nl} | "
            else:
                detalhe_nl = ""
            partes_txt.append(
                f"- [{r['origem'].upper()}] {r['jogo']}: {r['valor_nerdoletas']} NL vs "
                f"{_fmt_brl(r['menor_preco_brl'])} ({r['loja_menor_preco']}){prazo} | "
                f"{detalhe_nl}{_url_curta_txt(r['url_nerdolada'])}"
            )
    else:
        partes_txt.append("Nenhuma pechincha em Nerdoletas hoje.")

    partes_txt.append(f"\n=== LISTA DE DESEJOS ({len(oportunidades_desejos)}) ===")
    if oportunidades_desejos:
        for d in oportunidades_desejos:
            tipo = (d.get("tipo") or "").lower()
            prazo = f" | expira em {_fmt_horas(d['horas_restantes'])}" if d.get("horas_restantes") else ""
            if tipo in ("leilao", "troca"):
                preco_txt = (
                    f" vs {_fmt_brl(d['menor_preco_brl'])} ({d['loja_menor_preco']})"
                    if d.get("menor_preco_brl")
                    else ""
                )
                taxa_par = _fmt_taxa_par(d)
                taxa_info = f" | {taxa_par}" if taxa_par else ""
                partes_txt.append(
                    f"- [{tipo.upper()}] {d['jogo']}: {d['valor_nerdoletas']} NL"
                    f"{preco_txt}{prazo}{taxa_info} | {_url_curta_txt(d.get('url_nerdolada', ''))}"
                )
            else:
                motivo_fmt = _fmt_brl_em_texto(d.get("motivo_alerta") or "")
                partes_txt.append(
                    f"- [PREÇO BOM] {d['jogo']}: {_fmt_brl(d['menor_preco_brl'])} "
                    f"({d['loja_menor_preco']}) | {motivo_fmt} | {_url_curta_txt(d.get('url_menor_preco', ''))}"
                )
    else:
        partes_txt.append("Nenhum jogo da lista de desejos em leilão, troca ou preço bom hoje.")

    partes_txt.append(f"\n=== MUITO BARATO EM REAIS ({len(alertas_reais_ord)}) ===")
    if alertas_reais_top:
        if len(alertas_reais_ord) > len(alertas_reais_top):
            partes_txt.append(
                f"Exibindo top {len(alertas_reais_top)} maiores descontos de {len(alertas_reais_ord)} alertas."
            )
        for a in alertas_reais_top:
            motivos_fmt = " | ".join(_fmt_brl_em_texto(m) for m in (a.get("motivos") or []))
            partes_txt.append(
                f"- {a['jogo']}: {_fmt_brl(a['preco'])} ({a['loja']}) | {motivos_fmt} | {_url_curta_txt(a['url'])}"
            )
    else:
        partes_txt.append("Nenhum jogo muito barato em R$ hoje.")

    partes_txt.extend(
        _render_secao_sem_preco_txt(
            jogos_sem_preco,
            total_jogos_avaliados,
            total_com_preco=total_com_preco,
            total_monitorados=total_monitorados,
        )
    )
    partes_txt.extend(_render_secao_analise_ia_txt(resumo.get("analise_ia")))

    corpo_txt = "\n".join(partes_txt)

    # --- Versão HTML (tabelas e badges compatíveis com Gmail claro/escuro) ---
    th_style = (
        "padding:10px 12px;text-align:left;font-size:12px;text-transform:uppercase;"
        "letter-spacing:0.4px;color:#475569;border-bottom:2px solid #cbd5e1;"
        "background:#f1f5f9;"
    )
    td_style = (
        "padding:10px 12px;font-size:13px;vertical-align:top;"
        "border-bottom:1px solid #e2e8f0;color:#1e293b;"
    )

    kpi_ref_brl_nl = _fmt_brl(ref_nl, 2) if ref_nl else "—"
    kpi_ref_nl_brl = f"{_fmt_num_ptbr(1.0 / ref_nl, 2)} NL" if ref_nl else "—"
    fonte_ref = resumo.get("fonte_referencia_nl", "trocas_anunciadas")
    sub_kpi_ref = (
        f"leilões ({resumo.get('qtd_jogos_ref_leilao', 0)} jogos)"
        if fonte_ref == "leiloes_encerrados" and ref_nl
        else ("trocas" if ref_nl else "")
    )
    sub_kpi_html = (
        f"<div style='font-size:10px;color:#64748b;margin-top:2px;'>{_esc(sub_kpi_ref)}</div>"
        if sub_kpi_ref
        else ""
    )

    html_parts: list[str] = [
        "<!DOCTYPE html><html lang='pt-BR'><body style='margin:0;padding:16px;"
        "font-family:Arial,Helvetica,sans-serif;background:#f8fafc;color:#1e293b;'>",
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        "style='max-width:740px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;"
        "border-radius:10px;overflow:hidden;'>",
        # Cabeçalho
        "<tr><td style='padding:20px 24px;background:#0f172a;color:#f8fafc;'>",
        f"<div style='font-size:20px;font-weight:700;margin-bottom:4px;'>Board Games — Resumo Diário</div>",
        f"<div style='font-size:13px;color:#cbd5e1;'>{_esc(data_str)} &bull; "
        f"Coleção filtrada: {_esc(resumo.get('total_colecao', 0))} jogos "
        f"({_esc(resumo.get('filtrados_colecao', 0))} anúncios ignorados)</div>",
        "</td></tr>",
        # Cards de resumo (KPIs)
        "<tr><td style='padding:16px 24px 8px;'>",
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='6' style='margin:0 -6px;'>",
        "<tr>",
        "<td width='20%' style='padding:10px 10px;background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;'>"
        "<div style='font-size:10px;color:#1e40af;text-transform:uppercase;font-weight:700;'>Alertas NL</div>"
        f"<div style='font-size:19px;font-weight:700;color:#1e3a8a;margin-top:2px;'>{len(alertas_nl_ord)}</div>"
        "</td>",
        "<td width='20%' style='padding:10px 10px;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;'>"
        "<div style='font-size:10px;color:#166534;text-transform:uppercase;font-weight:700;'>Alertas R$</div>"
        f"<div style='font-size:19px;font-weight:700;color:#14532d;margin-top:2px;'>{len(alertas_reais_ord)}</div>"
        "</td>",
        "<td width='20%' style='padding:10px 10px;background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;'>"
        "<div style='font-size:10px;color:#475569;text-transform:uppercase;font-weight:700;'>Ref. (1 NL)</div>"
        f"<div style='font-size:19px;font-weight:700;color:#0f172a;margin-top:2px;'>{_esc(kpi_ref_brl_nl)}</div>"
        f"{sub_kpi_html}</td>",
        "<td width='20%' style='padding:10px 10px;background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;'>"
        "<div style='font-size:10px;color:#475569;text-transform:uppercase;font-weight:700;'>Ref. (R$ 1)</div>"
        f"<div style='font-size:19px;font-weight:700;color:#0f172a;margin-top:2px;'>{_esc(kpi_ref_nl_brl)}</div>"
        f"{sub_kpi_html}</td>",
        "<td width='20%' style='padding:10px 10px;background:#fef2f2;border:1px solid #fecaca;border-radius:8px;'>"
        "<div style='font-size:10px;color:#991b1b;text-transform:uppercase;font-weight:700;'>Sem preço</div>"
        f"<div style='font-size:19px;font-weight:700;color:#7f1d1d;margin-top:2px;'>{len(jogos_sem_preco)}</div>"
        "</td>",
        "</tr></table>",
        "</td></tr>",
    ]

    # 1º: Caixas Premiadas Nerdolada (sempre em primeiro)
    html_parts.append(_render_secao_caixas_html(caixas_premiadas, th_style, td_style))

    # 2º: Muito barato em Nerdoletas
    html_parts.append("<tr><td style='padding:16px 24px 8px;'>")
    html_parts.append(
        f"<h3 style='margin:0 0 10px;font-size:16px;color:#0f172a;'>"
        f"Muito barato em Nerdoletas ({len(alertas_nl_ord)}) "
        "<span style='font-size:12px;font-weight:400;color:#64748b;'>Trocas + leilões &le; 24h</span></h3>"
    )
    if alertas_nl_ord:
        html_parts.append(
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            "style='border-collapse:collapse;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;'>"
            "<thead><tr>"
            f"<th style='{th_style}'>Tipo</th>"
            f"<th style='{th_style}'>Jogo</th>"
            f"<th style='{th_style}'>Nerdolada vs Loja</th>"
            f"<th style='{th_style}'>Vantagem (R$/NL · NL/R$)</th>"
            "</tr></thead><tbody>"
        )
        for idx, r in enumerate(alertas_nl_ord):
            row_bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
            origem = (r.get("origem") or "").lower()
            if origem == "leilao":
                tipo_html = _badge("LEILÃO", "#ffedd5", "#9a3412")
                if r.get("horas_restantes"):
                    tipo_html += (
                        f"<div style='font-size:11px;color:#b45309;font-weight:700;margin-top:3px;'>"
                        f"Expira em {_esc(_fmt_horas(r['horas_restantes']))}</div>"
                    )
            else:
                tipo_html = _badge("TROCA", "#dbeafe", "#1e40af")

            url_nd = r.get("url_nerdolada") or ""
            nome_html = (
                f"<a href='{_esc(url_nd)}' style='color:#0f172a;text-decoration:none;font-weight:700;'>"
                f"{_esc(r['jogo'])} &rsaquo;</a>"
                if url_nd
                else f"<strong>{_esc(r['jogo'])}</strong>"
            )
            url_loja = r.get("url_menor_preco") or ""
            loja_link = (
                f"<div style='font-size:11px;margin-top:2px;'>"
                f"<a href='{_esc(url_loja)}' style='color:#475569;'>Ver na {_esc(r['loja_menor_preco'])}</a></div>"
                if url_loja
                else f"<div style='font-size:11px;color:#64748b;'>{_esc(r['loja_menor_preco'])}</div>"
            )

            vantagem = _extrair_motivo_nl(r.get("motivo_alerta") or "")
            m_pct = re.search(r"\+(\d+)%", vantagem)
            vantagem_badge = _badge(f"+{m_pct.group(1)}%", "#dcfce7", "#166534") + "<br>" if m_pct else ""
            taxa_txt = _fmt_taxa_par(r) or vantagem

            html_parts.append(
                f"<tr style='background:{row_bg};'>"
                f"<td style='{td_style}white-space:nowrap;'>{tipo_html}</td>"
                f"<td style='{td_style}'>{nome_html}{loja_link}</td>"
                f"<td style='{td_style}white-space:nowrap;'>"
                f"<div><strong>{_esc(r['valor_nerdoletas'])} NL</strong></div>"
                f"<div style='font-size:12px;color:#475569;'>vs {_esc(_fmt_brl(r['menor_preco_brl']))}</div>"
                f"</td>"
                f"<td style='{td_style}white-space:nowrap;'>{vantagem_badge}"
                f"<span style='font-size:12px;color:#334155;'>{_esc(taxa_txt)}</span></td>"
                "</tr>"
            )
        html_parts.append("</tbody></table>")
    else:
        html_parts.append(
            "<p style='margin:0;font-size:13px;color:#64748b;'>Nenhuma pechincha em Nerdoletas hoje.</p>"
        )
    html_parts.append("</td></tr>")

    # 3º: Lista de Desejos
    html_parts.append("<tr><td style='padding:16px 24px 8px;'>")
    html_parts.append(
        f"<h3 style='margin:0 0 10px;font-size:16px;color:#0f172a;'>"
        f"Lista de Desejos ({len(oportunidades_desejos)}) "
        "<span style='font-size:12px;font-weight:400;color:#64748b;'>"
        "Leilões, trocas e preços bons</span></h3>"
    )
    if oportunidades_desejos:
        html_parts.append(
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            "style='border-collapse:collapse;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;'>"
            "<thead><tr>"
            f"<th style='{th_style}'>Tipo</th>"
            f"<th style='{th_style}'>Jogo</th>"
            f"<th style='{th_style}'>Valor / Preço</th>"
            f"<th style='{th_style}'>Detalhes</th>"
            "</tr></thead><tbody>"
        )
        for idx, d in enumerate(oportunidades_desejos):
            row_bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
            tipo = (d.get("tipo") or "").lower()
            if tipo == "leilao":
                tipo_html = _badge("LEILÃO", "#ffedd5", "#9a3412")
                if d.get("horas_restantes"):
                    tipo_html += (
                        f"<div style='font-size:11px;color:#b45309;font-weight:700;margin-top:3px;'>"
                        f"Expira em {_esc(_fmt_horas(d['horas_restantes']))}</div>"
                    )
            elif tipo == "troca":
                tipo_html = _badge("TROCA", "#dbeafe", "#1e40af")
            else:
                tipo_html = _badge("PREÇO BOM", "#dcfce7", "#166534")

            url_principal = (
                (d.get("url_nerdolada") or d.get("url_menor_preco") or "")
                if tipo in ("leilao", "troca")
                else (d.get("url_menor_preco") or "")
            )
            nome_html = (
                f"<a href='{_esc(url_principal)}' style='color:#0f172a;text-decoration:none;font-weight:700;'>"
                f"{_esc(d['jogo'])} &rsaquo;</a>"
                if url_principal
                else f"<strong>{_esc(d['jogo'])}</strong>"
            )

            if tipo in ("leilao", "troca"):
                url_loja = d.get("url_menor_preco") or ""
                if url_loja and d.get("loja_menor_preco"):
                    sub_html = (
                        f"<div style='font-size:11px;margin-top:2px;'>"
                        f"<a href='{_esc(url_loja)}' style='color:#475569;'>"
                        f"Ver na {_esc(d['loja_menor_preco'])}</a></div>"
                    )
                elif d.get("loja_menor_preco"):
                    sub_html = (
                        f"<div style='font-size:11px;color:#64748b;'>"
                        f"{_esc(d['loja_menor_preco'])}</div>"
                    )
                else:
                    sub_html = ""
                preco_cmp = (
                    f"<div style='font-size:12px;color:#475569;'>vs {_esc(_fmt_brl(d['menor_preco_brl']))}</div>"
                    if d.get("menor_preco_brl")
                    else "<div style='font-size:12px;color:#94a3b8;'>sem preço em loja</div>"
                )
                valor_html = f"<div><strong>{_esc(d['valor_nerdoletas'])} NL</strong></div>{preco_cmp}"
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
                    alerta_badge = _badge("BARATO EM NL", "#dcfce7", "#166534") + "<br>"
                elif ref_nl and brl_nl_val is not None and brl_nl_val < ref_nl:
                    alerta_badge = _badge("MELHOR EM R$", "#fef3c7", "#92400e") + "<br>"
                else:
                    alerta_badge = ""
                detalhes_html = (
                    f"{alerta_badge}<span style='font-size:12px;color:#334155;'>"
                    f"{_esc(taxa_txt or '—')}</span>"
                )
            else:
                sub_html = ""
                valor_html = (
                    f"<div style='font-weight:700;color:#15803d;font-size:14px;'>"
                    f"{_esc(_fmt_brl(d['menor_preco_brl']))}</div>"
                    f"<div style='font-size:11px;color:#64748b;'>{_esc(d.get('loja_menor_preco', ''))}</div>"
                )
                motivo_fmt = _fmt_brl_em_texto(d.get("motivo_alerta") or "").replace(" | ", "<br>")
                detalhes_html = f"<span style='font-size:12px;color:#475569;'>{_esc(motivo_fmt).replace('&lt;br&gt;', '<br>')}</span>"

            html_parts.append(
                f"<tr style='background:{row_bg};'>"
                f"<td style='{td_style}white-space:nowrap;'>{tipo_html}</td>"
                f"<td style='{td_style}'>{nome_html}{sub_html}</td>"
                f"<td style='{td_style}white-space:nowrap;'>{valor_html}</td>"
                f"<td style='{td_style}line-height:1.4;'>{detalhes_html}</td>"
                "</tr>"
            )
        html_parts.append("</tbody></table>")
    else:
        html_parts.append(
            "<p style='margin:0;font-size:13px;color:#64748b;'>"
            "Nenhum jogo da lista de desejos encontrado em leilão, troca ou preço bom hoje.</p>"
        )
    html_parts.append("</td></tr>")

    # 4º: Muito barato em Reais (mostra apenas top 10, mantendo total no card e título)
    html_parts.append("<tr><td style='padding:16px 24px 8px;'>")
    sub_reais = (
        f" <span style='font-size:12px;font-weight:400;color:#64748b;'>"
        f"Top {len(alertas_reais_top)} maiores descontos</span>"
        if len(alertas_reais_ord) > len(alertas_reais_top)
        else ""
    )
    html_parts.append(
        f"<h3 style='margin:0 0 10px;font-size:16px;color:#0f172a;'>"
        f"Muito barato em Reais ({len(alertas_reais_ord)}){sub_reais}</h3>"
    )
    if alertas_reais_top:
        html_parts.append(
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            "style='border-collapse:collapse;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;'>"
            "<thead><tr>"
            f"<th style='{th_style}'>Jogo</th>"
            f"<th style='{th_style}'>Menor preço</th>"
            f"<th style='{th_style}'>Por que vale a pena</th>"
            "</tr></thead><tbody>"
        )
        for idx, a in enumerate(alertas_reais_top):
            row_bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
            motivos = a.get("motivos") or []
            maior_desc = _extrair_maior_desconto_pct(motivos)
            desc_badge = _badge(f"-{maior_desc}%", "#dcfce7", "#166534") + " " if maior_desc else ""
            motivos_html = "<br>".join(
                f"<span style='color:#475569;'>{_esc(_fmt_brl_em_texto(m))}</span>"
                for m in motivos
            )
            url = a.get("url") or ""
            nome_html = (
                f"<a href='{_esc(url)}' style='color:#0f172a;text-decoration:none;font-weight:700;'>"
                f"{_esc(a['jogo'])} &rsaquo;</a>"
                if url
                else f"<strong>{_esc(a['jogo'])}</strong>"
            )
            html_parts.append(
                f"<tr style='background:{row_bg};'>"
                f"<td style='{td_style}'>{nome_html}</td>"
                f"<td style='{td_style}white-space:nowrap;'>"
                f"<div style='font-weight:700;color:#15803d;font-size:14px;'>{_esc(_fmt_brl(a['preco']))}</div>"
                f"<div style='font-size:11px;color:#64748b;'>{_esc(a['loja'])}</div>"
                f"</td>"
                f"<td style='{td_style}line-height:1.4;'>{desc_badge}{motivos_html}</td>"
                "</tr>"
            )
        html_parts.append("</tbody></table>")
        if len(alertas_reais_ord) > len(alertas_reais_top):
            html_parts.append(
                f"<div style='font-size:11px;color:#64748b;margin-top:6px;'>"
                f"Exibindo os 10 maiores descontos de {len(alertas_reais_ord)} alertas em R$.</div>"
            )
    else:
        html_parts.append(
            "<p style='margin:0;font-size:13px;color:#64748b;'>Nenhum jogo muito barato em R$ hoje.</p>"
        )
    html_parts.append("</td></tr>")

    # 5º (final): Cards de precificação e lista de prioritários sem preço
    html_parts.append(
        _render_secao_sem_preco_html(
            jogos_sem_preco,
            total_jogos_avaliados,
            total_com_preco=total_com_preco,
            total_monitorados=total_monitorados,
        )
    )

    # 6º (análise por IA no final do e-mail)
    analise_html = _render_secao_analise_ia_html(resumo.get("analise_ia"))
    if analise_html:
        html_parts.append(analise_html)

    # Rodapé
    html_parts.append(
        "<tr><td style='padding:16px 24px 20px;border-top:1px solid #e2e8f0;margin-top:12px;'>"
        "<div style='font-size:12px;color:#64748b;'>"
        "Quanto maior o valor em <strong>R$/NL</strong>, mais suas Nerdoletas rendem naquela troca ou leilão."
        "</div></td></tr>"
        "</table></body></html>"
    )
    return assunto, corpo_txt, "\n".join(html_parts)


def _enviar_smtp(
    assunto: str,
    corpo_txt: str,
    corpo_html: str,
    max_tentativas: int = 3,
) -> bool:
    smtp_host = (os.environ.get("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port_str = (os.environ.get("SMTP_PORT") or "465").strip()
    smtp_port = int(smtp_port_str) if smtp_port_str else 465
    smtp_user = (os.environ.get("SMTP_USER") or "").strip()
    smtp_pass = (os.environ.get("SMTP_PASSWORD") or "").strip()
    destinatarios_raw = (os.environ.get("EMAIL_DESTINO") or smtp_user).strip()

    if not smtp_user or not smtp_pass or not destinatarios_raw:
        print(
            "[AVISO EMAIL] SMTP_USER, SMTP_PASSWORD ou EMAIL_DESTINO não configurados; "
            "envio por e-mail ignorado."
        )
        return False

    destinatarios = [d.strip() for d in destinatarios_raw.split(",") if d.strip()]
    msg = EmailMessage()
    msg["Subject"] = assunto
    msg["From"] = smtp_user
    msg["To"] = ", ".join(destinatarios)
    msg.set_content(corpo_txt)
    msg.add_alternative(corpo_html, subtype="html")

    ultimo_erro: Optional[Exception] = None
    for tentativa in range(1, max_tentativas + 1):
        try:
            if smtp_port == 465:
                with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30) as srv:
                    srv.login(smtp_user, smtp_pass)
                    srv.send_message(msg)
            else:
                with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as srv:
                    srv.starttls()
                    srv.login(smtp_user, smtp_pass)
                    srv.send_message(msg)
            print(f"[EMAIL] Resumo enviado para {', '.join(destinatarios)} ({assunto})")
            return True
        except (smtplib.SMTPServerDisconnected, TimeoutError, OSError) as exc:
            ultimo_erro = exc
            if tentativa < max_tentativas:
                espera = 5 * tentativa
                print(
                    f"[AVISO EMAIL] Falha temporária SMTP ({exc}); "
                    f"tentando novamente em {espera}s ({tentativa}/{max_tentativas})..."
                )
                time.sleep(espera)
                continue
            raise

    if ultimo_erro:
        raise ultimo_erro
    return False


def enviar_email_caixas(
    caixas: list[dict],
    somente_com_alertas: bool = False,
    analise_ia: Optional[dict] = None,
) -> bool:
    """Envia e-mail dedicado com a análise das Caixas Premiadas (sem anexos CSV)."""
    boas = [c for c in caixas if c.get("vale_a_pena")]
    if somente_com_alertas and not boas:
        print("[EMAIL] Nenhuma caixa recomendada e --somente-com-alertas ativo (envio pulado).")
        return False
    analise = analise_ia if analise_ia is not None else gerar_analise_ia({"caixas_premiadas": caixas})
    assunto, corpo_txt, corpo_html = montar_conteudo_email_caixas(caixas, analise_ia=analise)
    return _enviar_smtp(assunto, corpo_txt, corpo_html)


def enviar_email_resumo(
    resumo: dict,
    somente_com_alertas: bool = False,
) -> bool:
    """
    Envia o resumo diário por e-mail via SMTP (padrão Gmail SSL porta 465), sem anexos CSV.
    Retorna True se enviou, False se foi pulado (sem alertas ou sem credenciais).
    """
    alertas_reais = resumo.get("alertas_reais") or []
    alertas_nl = resumo.get("alertas_nerdoletas") or []
    oportunidades_desejos = resumo.get("oportunidades_desejos") or []
    caixas_boas = [c for c in (resumo.get("caixas_premiadas") or []) if c.get("vale_a_pena")]
    if somente_com_alertas and not (alertas_reais or alertas_nl or oportunidades_desejos or caixas_boas):
        print("[EMAIL] Nenhum alerta detectado e --somente-com-alertas ativo (envio pulado).")
        return False

    resumo_envio = dict(resumo)
    if "analise_ia" not in resumo_envio:
        resumo_envio["analise_ia"] = gerar_analise_ia(resumo_envio)

    assunto, corpo_txt, corpo_html = montar_conteudo_email(resumo_envio)
    return _enviar_smtp(assunto, corpo_txt, corpo_html)
