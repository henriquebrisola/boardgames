"""
Notificação por e-mail exclusiva para OUTLIERS (oportunidades muito acima da média):
  - Caixas Premiadas: vale a pena + (média >= 1,40x preço da caixa OU chance > pago >= 75%)
  - Nerdoletas (Trocas ou Leilões <= 24h): vantagem >= 75% acima da mediana R$/NL
  - Venda em Reais (R$): desconto >= 45% (já filtrado pelo teto de sanidade <= 70%)

Inclui deduplicação em disco (outliers_notificados.json) para evitar reenvio
repetido do mesmo anúncio durante 24h, exceto se o preço/lance cair >= 10%.
"""

import html
import json
import os
import re
import smtplib
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

from monitor_lojas.config import (
    CAMINHO_OUTLIERS_CACHE,
    OUTLIER_CAIXA_CHANCE_PCT,
    OUTLIER_CAIXA_MEDIA_MULT,
    OUTLIER_COOLDOWN_HORAS,
    OUTLIER_NERDOLETA_VANTAGEM_PCT,
    OUTLIER_REAIS_DESCONTO_PCT,
    PAINEL_PUBLIC_URL,
)
from monitor_lojas.parser import chave_canonica_jogo


def _esc(valor: object) -> str:
    return html.escape(str(valor or ""))


def _fmt_brl(valor: object) -> str:
    try:
        num = float(str(valor).replace("R$", "").replace(",", ".").strip())
    except (TypeError, ValueError):
        return str(valor or "")
    return "R$ " + f"{num:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _maior_desconto_pct(motivos: list[str]) -> int:
    vals = [int(m) for t in (motivos or []) for m in re.findall(r"-(\d+)%", t)]
    return max(vals) if vals else 0


def _vantagem_nl_pct(row: dict, mediana_brl_nl: Optional[float]) -> float:
    motivo = str(row.get("motivo_alerta") or "")
    m = re.search(r"\+(\d+)%", motivo)
    if m:
        return float(m.group(1))
    if mediana_brl_nl and mediana_brl_nl > 0:
        try:
            brl_nl = float(str(row.get("brl_por_nerdoleta") or "").replace(",", "."))
            return ((brl_nl - mediana_brl_nl) / mediana_brl_nl) * 100.0
        except ValueError:
            return 0.0
    return 0.0


def detectar_outliers(resumo: dict) -> list[dict]:
    """Identifica apenas oportunidades excepcionais (outliers) em caixas, NL e R$."""
    outliers: list[dict] = []
    mediana_nl = resumo.get("mediana_brl_nl")

    # 1) Caixas Premiadas muito vantajosas (avulsa e/ou combo com Caixa Extra)
    for c in resumo.get("caixas_premiadas") or []:
        avulsa_outlier = None
        if c.get("vale_a_pena"):
            preco = float(c.get("preco_caixa_brl") or 0)
            media = float(c.get("media_brl") or 0)
            chance = c.get("chance_acima_preco_pct")
            if preco > 0 and media > 0:
                razao = media / preco
                eh_outlier = (razao >= OUTLIER_CAIXA_MEDIA_MULT) or (
                    chance is not None and float(chance) >= OUTLIER_CAIXA_CHANCE_PCT
                )
                if eh_outlier:
                    ganho_pct = (razao - 1.0) * 100.0
                    chance_txt = (
                        f" · {float(chance):.1f}% chance > pago"
                        if chance is not None
                        else ""
                    )
                    avulsa_outlier = {
                        "chave": f"caixa:{chave_canonica_jogo(str(c.get('caixa') or ''))}",
                        "tipo": "CAIXA",
                        "titulo": str(c.get("caixa") or ""),
                        "valor_num": preco,
                        "valor_txt": f"{_fmt_brl(preco)} (média {_fmt_brl(media)})",
                        "detalhe": f"+{ganho_pct:.0f}% sobre o valor pago{chance_txt}",
                        "url": str(c.get("url_caixa") or PAINEL_PUBLIC_URL),
                    }
                    outliers.append(avulsa_outlier)

        extra = c.get("caixa_extra")
        if isinstance(extra, dict) and extra.get("combo_vale_a_pena"):
            custo_combo = float(extra.get("combo_custo_brl") or 0)
            media_combo = float(extra.get("combo_media_total_brl") or 0)
            chance_combo = extra.get("combo_chance_acima_custo_pct")
            qtd_c = int(extra.get("qtd_compra") or 0)
            qtd_g = int(extra.get("qtd_ganha") or 1)
            if custo_combo > 0 and media_combo > 0 and qtd_c > 0:
                razao_combo = media_combo / custo_combo
                eh_outlier_combo = (razao_combo >= OUTLIER_CAIXA_MEDIA_MULT) or (
                    chance_combo is not None
                    and float(chance_combo) >= OUTLIER_CAIXA_CHANCE_PCT
                )
                if eh_outlier_combo:
                    ganho_combo_pct = (razao_combo - 1.0) * 100.0
                    chance_combo_txt = (
                        f" · {float(chance_combo):.1f}% chance > pago"
                        if chance_combo is not None
                        else ""
                    )
                    if avulsa_outlier is not None:
                        avulsa_outlier["detalhe"] += (
                            f" · Combo {qtd_c}x (+{qtd_g} extra): "
                            f"+{ganho_combo_pct:.0f}% média{chance_combo_txt}"
                        )
                    else:
                        outliers.append(
                            {
                                "chave": f"caixa_combo:{chave_canonica_jogo(str(c.get('caixa') or ''))}",
                                "tipo": f"CAIXA (COMBO {qtd_c}x)",
                                "titulo": str(c.get("caixa") or ""),
                                "valor_num": custo_combo,
                                "valor_txt": (
                                    f"{_fmt_brl(custo_combo)} "
                                    f"({qtd_c}x → +{qtd_g} extra, média {_fmt_brl(media_combo)})"
                                ),
                                "detalhe": (
                                    f"+{ganho_combo_pct:.0f}% sobre o valor pago{chance_combo_txt}"
                                ),
                                "url": str(c.get("url_caixa") or PAINEL_PUBLIC_URL),
                            }
                        )

    # 2) Nerdoletas (trocas + leilões <= 24h com vantagem excepcional)
    for r in resumo.get("alertas_nerdoletas") or []:
        vant_pct = _vantagem_nl_pct(r, mediana_nl)
        if vant_pct < OUTLIER_NERDOLETA_VANTAGEM_PCT:
            continue
        origem = str(r.get("origem") or "troca").upper()
        val_nl = float(str(r.get("valor_nerdoletas") or 0).replace(",", "."))
        prazo = f" · expira em {r['horas_restantes']}h" if r.get("horas_restantes") else ""
        outliers.append(
            {
                "chave": f"nl:{origem.lower()}:{chave_canonica_jogo(str(r.get('jogo') or ''))}",
                "tipo": f"NL ({origem})",
                "titulo": str(r.get("jogo") or ""),
                "valor_num": val_nl,
                "valor_txt": f"{int(val_nl) if val_nl.is_integer() else val_nl} NL vs {_fmt_brl(r.get('menor_preco_brl'))}",
                "detalhe": f"+{vant_pct:.0f}% acima da mediana R$/NL{prazo}",
                "url": str(r.get("url_nerdolada") or PAINEL_PUBLIC_URL),
            }
        )

    # 3) Vendas em Reais com desconto excepcional
    alertas_r = sorted(
        list(resumo.get("alertas_reais") or []),
        key=lambda a: -_maior_desconto_pct(a.get("motivos") or []),
    )
    for a in alertas_r:
        desc = _maior_desconto_pct(a.get("motivos") or [])
        if desc < OUTLIER_REAIS_DESCONTO_PCT:
            continue
        preco = float(a.get("preco") or 0)
        motivos = " | ".join(a.get("motivos") or [])
        outliers.append(
            {
                "chave": f"reais:{chave_canonica_jogo(str(a.get('jogo') or ''))}",
                "tipo": "REAIS",
                "titulo": str(a.get("jogo") or ""),
                "valor_num": preco,
                "valor_txt": f"{_fmt_brl(preco)} ({a.get('loja', '')})",
                "detalhe": f"-{desc}% · {motivos}",
                "url": str(a.get("url") or PAINEL_PUBLIC_URL),
            }
        )

    return outliers


def _carregar_cache_outliers(caminho: Path = CAMINHO_OUTLIERS_CACHE) -> dict[str, dict]:
    if not caminho.exists():
        return {}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _salvar_cache_outliers(cache: dict[str, dict], caminho: Path = CAMINHO_OUTLIERS_CACHE) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, caminho)


def filtrar_outliers_novos(
    outliers: list[dict],
    caminho_cache: Path = CAMINHO_OUTLIERS_CACHE,
    cooldown_horas: float = OUTLIER_COOLDOWN_HORAS,
    agora: Optional[datetime] = None,
) -> tuple[list[dict], dict[str, dict]]:
    """Retorna apenas outliers inéditos, fora do cooldown de 24h ou com queda >= 10%."""
    ref = agora or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)

    cache = _carregar_cache_outliers(caminho_cache)
    novos: list[dict] = []
    novo_cache = dict(cache)

    # Limpa entradas muito antigas (> 7 dias)
    for k in list(novo_cache.keys()):
        try:
            dt = datetime.fromisoformat(str(novo_cache[k].get("enviado_em") or ""))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if ref - dt > timedelta(days=7):
                novo_cache.pop(k, None)
        except ValueError:
            novo_cache.pop(k, None)

    for item in outliers:
        chave = item["chave"]
        reg = novo_cache.get(chave)
        deve_notificar = True
        if reg is not None:
            try:
                dt_ant = datetime.fromisoformat(str(reg.get("enviado_em") or ""))
                if dt_ant.tzinfo is None:
                    dt_ant = dt_ant.replace(tzinfo=timezone.utc)
                dentro_cooldown = (ref - dt_ant) < timedelta(hours=cooldown_horas)
            except ValueError:
                dentro_cooldown = False

            val_ant = float(reg.get("valor_num") or 0)
            val_atual = float(item.get("valor_num") or 0)
            caiu_10pct = val_ant > 0 and val_atual > 0 and val_atual <= val_ant * 0.90
            if dentro_cooldown and not caiu_10pct:
                deve_notificar = False

        if deve_notificar:
            novos.append(item)
            novo_cache[chave] = {
                "valor_num": item.get("valor_num"),
                "enviado_em": ref.isoformat(timespec="seconds"),
            }

    return novos, novo_cache


def montar_email_outliers(outliers: list[dict], painel_url: str = PAINEL_PUBLIC_URL) -> tuple[str, str, str]:
    data_str = datetime.now().strftime("%d/%m/%Y %H:%M")
    assunto = f"[BoardGames OUTLIER] {len(outliers)} oportunidade(s) fora da curva ({data_str})"

    linhas_txt = [
        f"Alertas de Outliers — Board Games ({data_str})",
        f"Painel completo: {painel_url}\n",
    ]
    linhas_html: list[str] = []

    for o in outliers[:20]:
        linhas_txt.append(
            f"- [{o['tipo']}] {o['titulo']}: {o['valor_txt']} | {o['detalhe']} | {o['url']}"
        )
        linhas_html.append(
            "<tr>"
            f"<td style='padding:10px;border-bottom:1px solid #e2e8f0;white-space:nowrap;'>"
            f"<span style='padding:2px 8px;border-radius:10px;font-size:11px;font-weight:700;"
            f"background:#dcfce7;color:#166534;'>{_esc(o['tipo'])}</span></td>"
            f"<td style='padding:10px;border-bottom:1px solid #e2e8f0;'>"
            f"<a href='{_esc(o['url'])}' style='color:#0f172a;font-weight:700;text-decoration:none;'>"
            f"{_esc(o['titulo'])} &rsaquo;</a>"
            f"<div style='font-size:12px;color:#475569;margin-top:2px;'>{_esc(o['detalhe'])}</div></td>"
            f"<td style='padding:10px;border-bottom:1px solid #e2e8f0;white-space:nowrap;"
            f"font-weight:700;color:#15803d;'>{_esc(o['valor_txt'])}</td>"
            "</tr>"
        )

    corpo_txt = "\n".join(linhas_txt)
    corpo_html = (
        "<!DOCTYPE html><html lang='pt-BR'><body style='margin:0;padding:16px;"
        "font-family:Arial,Helvetica,sans-serif;background:#f8fafc;color:#1e293b;'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        "style='max-width:680px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;'>"
        "<tr><td style='padding:18px 22px;background:#0f172a;color:#f8fafc;'>"
        f"<div style='font-size:18px;font-weight:700;'>Outliers Detectados ({len(outliers)})</div>"
        f"<div style='font-size:12px;color:#cbd5e1;margin-top:3px;'>{_esc(data_str)} &bull; "
        "Apenas oportunidades muito abaixo do preço normal</div></td></tr>"
        "<tr><td style='padding:14px 20px;'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='border-collapse:collapse;'>"
        f"{''.join(linhas_html)}</table>"
        "<div style='margin-top:16px;text-align:center;'>"
        f"<a href='{_esc(painel_url)}' style='display:inline-block;padding:10px 18px;border-radius:8px;"
        "background:#2563eb;color:#ffffff;font-weight:700;font-size:13px;text-decoration:none;'>"
        "Abrir Painel Interativo</a></div>"
        "</td></tr></table></body></html>"
    )
    return assunto, corpo_txt, corpo_html


def _enviar_smtp(assunto: str, corpo_txt: str, corpo_html: str, max_tentativas: int = 3) -> bool:
    smtp_host = (os.environ.get("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port_str = (os.environ.get("SMTP_PORT") or "465").strip()
    smtp_port = int(smtp_port_str) if smtp_port_str else 465
    smtp_user = (os.environ.get("SMTP_USER") or "").strip()
    smtp_pass = (os.environ.get("SMTP_PASSWORD") or "").strip()
    destinatarios_raw = (os.environ.get("EMAIL_DESTINO") or smtp_user).strip()

    if not smtp_user or not smtp_pass or not destinatarios_raw:
        print("[OUTLIERS] Credenciais SMTP não configuradas; e-mail de outliers ignorado.")
        return False

    destinatarios = [d.strip() for d in destinatarios_raw.split(",") if d.strip()]
    msg = EmailMessage()
    msg["Subject"] = assunto
    msg["From"] = smtp_user
    msg["To"] = ", ".join(destinatarios)
    msg.set_content(corpo_txt)
    msg.add_alternative(corpo_html, subtype="html")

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
            print(f"[OUTLIERS] E-mail enviado para {', '.join(destinatarios)} ({len(destinatarios)} dest.)")
            return True
        except (smtplib.SMTPServerDisconnected, TimeoutError, OSError) as exc:
            if tentativa < max_tentativas:
                time.sleep(5 * tentativa)
                continue
            raise
    return False


def notificar_outliers(
    resumo: dict,
    caminho_cache: Path = CAMINHO_OUTLIERS_CACHE,
    forcar_envio: bool = False,
) -> dict:
    """Detecta outliers, aplica deduplicação e envia e-mail apenas se houver novidade."""
    todos = detectar_outliers(resumo)
    if not todos:
        print("[OUTLIERS] Nenhum outlier detectado nesta execução.")
        return {"total_outliers": 0, "novos": 0, "enviado": False}

    if forcar_envio:
        novos = todos
        novo_cache = _carregar_cache_outliers(caminho_cache)
    else:
        novos, novo_cache = filtrar_outliers_novos(todos, caminho_cache=caminho_cache)

    if not novos:
        print(f"[OUTLIERS] {len(todos)} outlier(s) detectado(s), mas todos já foram notificados recentemente.")
        return {"total_outliers": len(todos), "novos": 0, "enviado": False}

    assunto, corpo_txt, corpo_html = montar_email_outliers(novos)
    enviado = _enviar_smtp(assunto, corpo_txt, corpo_html)
    if enviado:
        _salvar_cache_outliers(novo_cache, caminho_cache)
    return {"total_outliers": len(todos), "novos": len(novos), "enviado": enviado}
