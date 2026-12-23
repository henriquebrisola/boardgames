import html
import os
import smtplib
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Optional


def montar_conteudo_email(resumo: dict) -> tuple[str, str, str]:
    """Gera (assunto, corpo_texto, corpo_html) a partir do resumo de comparador.py."""
    alertas_reais = resumo.get("alertas_reais") or []
    alertas_nl = resumo.get("alertas_nerdoletas") or []
    linhas = resumo.get("linhas") or []
    total_alertas = len(alertas_reais) + len(alertas_nl)
    data_str = datetime.now().strftime("%d/%m/%Y")

    if total_alertas > 0:
        assunto = (
            f"[BoardGames] {total_alertas} alerta(s) de preço barato ({data_str})"
        )
    else:
        assunto = f"[BoardGames] Resumo diário — sem alertas ({data_str})"

    partes_txt: list[str] = [
        f"Monitoramento Diário de Board Games ({data_str})",
        f"Coleção filtrada (Tenho + Favoritos): {resumo.get('total_colecao', 0)} jogos "
        f"({resumo.get('filtrados_colecao', 0)} anúncios removidos)",
    ]
    if resumo.get("mediana_brl_nl"):
        partes_txt.append(
            f"Referência de mercado (trocas): 1 Nerdoleta ≈ R$ {resumo['mediana_brl_nl']:.4f}"
        )

    partes_txt.append("\n=== ALERTAS: MUITO BARATO EM REAIS (R$) ===")
    if alertas_reais:
        for a in alertas_reais:
            partes_txt.append(
                f"- {a['jogo']}: R$ {a['preco']:.2f} ({a['loja']}) -> {' | '.join(a['motivos'])} | {a['url']}"
            )
    else:
        partes_txt.append("Nenhum jogo muito barato em R$ hoje.")

    partes_txt.append("\n=== ALERTAS: MUITO BARATO EM NERDOLETAS (Trocas + Leilões <= 24h) ===")
    if alertas_nl:
        for r in alertas_nl:
            prazo = f" | expira em {r['horas_restantes']}h" if r.get("horas_restantes") else ""
            partes_txt.append(
                f"- [{r['origem'].upper()}] {r['jogo']}: {r['valor_nerdoletas']} NL vs "
                f"R$ {r['menor_preco_brl']} ({r['loja_menor_preco']}){prazo} -> "
                f"{r['motivo_alerta']} | {r['url_nerdolada']}"
            )
    else:
        partes_txt.append("Nenhuma pechincha em Nerdoletas hoje.")

    partes_txt.append(f"\n=== TOP 15 VISÃO UNIFICADA ({len(linhas)} itens no CSV anexo) ===")
    for r in linhas[:15]:
        prazo = f" | {r['horas_restantes']}h" if r.get("horas_restantes") else ""
        preco_txt = (
            f"R$ {r['menor_preco_brl']} [{r['loja_menor_preco']}] | R$ {r['brl_por_nerdoleta']}/NL"
            if r.get("menor_preco_brl")
            else "sem preço em loja"
        )
        partes_txt.append(f"- [{r['origem'].upper()}] {r['jogo']}: {r['valor_nerdoletas']} NL{prazo} | {preco_txt}")

    corpo_txt = "\n".join(partes_txt)

    # HTML simples e legível para clientes de e-mail (Gmail)
    def _esc(v: object) -> str:
        return html.escape(str(v or ""))

    blocos_html: list[str] = [
        "<html><body style='font-family:Arial,sans-serif;color:#222;line-height:1.45;'>",
        f"<h2>Monitoramento Diário de Board Games ({_esc(data_str)})</h2>",
        f"<p><strong>Coleção filtrada (Tenho + Favoritos):</strong> {_esc(resumo.get('total_colecao', 0))} jogos "
        f"({_esc(resumo.get('filtrados_colecao', 0))} anúncios removidos)</p>",
    ]
    if resumo.get("mediana_brl_nl"):
        blocos_html.append(
            f"<p><strong>Referência de mercado:</strong> 1 Nerdoleta ≈ R$ {resumo['mediana_brl_nl']:.4f}</p>"
        )

    blocos_html.append("<h3>Alertas: Muito Barato em Reais (R$)</h3>")
    if alertas_reais:
        blocos_html.append("<ul>")
        for a in alertas_reais:
            blocos_html.append(
                f"<li><strong>{_esc(a['jogo'])}</strong>: R$ {a['preco']:.2f} "
                f"({_esc(a['loja'])}) — {_esc(' | '.join(a['motivos']))} "
                f"[<a href='{_esc(a['url'])}'>link</a>]</li>"
            )
        blocos_html.append("</ul>")
    else:
        blocos_html.append("<p>Nenhum jogo muito barato em R$ hoje.</p>")

    blocos_html.append("<h3>Alertas: Muito Barato em Nerdoletas (Trocas + Leilões &le; 24h)</h3>")
    if alertas_nl:
        blocos_html.append("<ul>")
        for r in alertas_nl:
            prazo = f" | expira em {_esc(r['horas_restantes'])}h" if r.get("horas_restantes") else ""
            blocos_html.append(
                f"<li><strong>[{_esc(r['origem'].upper())}] {_esc(r['jogo'])}</strong>: "
                f"{_esc(r['valor_nerdoletas'])} NL vs R$ {_esc(r['menor_preco_brl'])} "
                f"({_esc(r['loja_menor_preco'])}){prazo} — {_esc(r['motivo_alerta'])} "
                f"[<a href='{_esc(r['url_nerdolada'])}'>Nerdolada</a>]</li>"
            )
        blocos_html.append("</ul>")
    else:
        blocos_html.append("<p>Nenhuma pechincha em Nerdoletas hoje.</p>")

    blocos_html.append(
        "<p style='color:#666;font-size:12px;'>O arquivo completo <code>comparacao_unificada.csv</code> segue em anexo.</p>"
        "</body></html>"
    )
    return assunto, corpo_txt, "\n".join(blocos_html)


def enviar_email_resumo(
    resumo: dict,
    caminho_csv: Optional[Path] = None,
    somente_com_alertas: bool = False,
) -> bool:
    """
    Envia o resumo diário por e-mail via SMTP (padrão Gmail SSL porta 465).
    Retorna True se enviou, False se foi pulado (sem alertas ou sem credenciais).
    """
    alertas_reais = resumo.get("alertas_reais") or []
    alertas_nl = resumo.get("alertas_nerdoletas") or []
    if somente_com_alertas and not (alertas_reais or alertas_nl):
        print("[EMAIL] Nenhum alerta detectado e --somente-com-alertas ativo (envio pulado).")
        return False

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
    assunto, corpo_txt, corpo_html = montar_conteudo_email(resumo)

    msg = EmailMessage()
    msg["Subject"] = assunto
    msg["From"] = smtp_user
    msg["To"] = ", ".join(destinatarios)
    msg.set_content(corpo_txt)
    msg.add_alternative(corpo_html, subtype="html")

    anexo = caminho_csv or resumo.get("caminho_saida")
    if isinstance(anexo, Path) and anexo.exists():
        msg.add_attachment(
            anexo.read_bytes(),
            maintype="text",
            subtype="csv",
            filename=anexo.name,
        )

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
