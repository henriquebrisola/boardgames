"""
Gera uma análise executiva por IA (Google Gemini) para o painel interativo.

Quando GEMINI_API_KEY está configurada no .env ou nas variáveis de ambiente,
consulta a API oficial do Gemini (via requests, sem dependências extras),
com fallback automático entre modelos e análise heurística local.
"""

import os
import re
from typing import Optional

import requests

from alerta_outliers import detectar_outliers

try:
    from monitor_lojas.config import GEMINI_API_KEY, GEMINI_MODEL
except ImportError:
    GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
    GEMINI_MODEL = (
        os.environ.get("GEMINI_MODEL", "gemini-3-flash-preview").strip()
        or "gemini-3-flash-preview"
    )


URL_GEMINI_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
)
MODELOS_GEMINI_FALLBACK: tuple[str, ...] = (
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite-preview",
    "gemini-flash-lite-latest",
)


def _fmt_brl(valor: Optional[float]) -> str:
    if valor is None:
        return "—"
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _maior_desconto_pct(motivos: list[str]) -> int:
    valores = [int(m) for texto in (motivos or []) for m in re.findall(r"-(\d+)%", texto)]
    return max(valores) if valores else 0


def _montar_contexto_prompt(resumo: dict) -> str:
    linhas: list[str] = []

    # 1) Caixas Premiadas (com mediana, cobertura, extras e À La Carte)
    caixas = resumo.get("caixas_premiadas") or []
    if caixas:
        linhas.append("CAIXAS PREMIADAS:")
        for c in caixas:
            status = "VALE A PENA" if c.get("vale_a_pena") else "NÃO VALE"
            chance = c.get("chance_acima_preco_pct")
            chance_txt = f", chance>pago={float(chance):.1f}%" if chance is not None else ""
            mediana_txt = (
                f", mediana={_fmt_brl(c.get('mediana_brl'))}"
                if c.get("mediana_brl") is not None
                else ""
            )
            cobertura_txt = (
                f", precificados={c.get('jogos_com_preco', 0)}/{c.get('jogos_total', 0)}"
                if c.get("jogos_total")
                else ""
            )
            extras_txt = f", extras={c['bonus_extras']}" if c.get("bonus_extras") else ""
            alacarte_tag = " [À LA CARTE]" if c.get("eh_alacarte") else ""
            linhas.append(
                f"- {c.get('caixa')}{alacarte_tag} [{status}]: preço={_fmt_brl(c.get('preco_caixa_brl'))}, "
                f"média={_fmt_brl(c.get('media_brl'))}{mediana_txt}{chance_txt}{cobertura_txt}, "
                f"menor={c.get('menor_jogo')} ({_fmt_brl(c.get('menor_preco_brl'))}), "
                f"maior={c.get('maior_jogo')} ({_fmt_brl(c.get('maior_preco_brl'))}){extras_txt}"
            )
            if c.get("eh_alacarte") and c.get("melhor_selecao"):
                partes_sel = []
                for grp in c["melhor_selecao"]:
                    nomes_g = ", ".join(
                        f"{e['jogo']} ({_fmt_brl(e['preco_brl'])})"
                        for e in (grp.get("escolhidos") or [])
                    )
                    partes_sel.append(f"{grp['grupo']}({grp['max_escolhas']}): {nomes_g}")
                linhas.append(f"  Melhor seleção À La Carte: {' | '.join(partes_sel)}")
            ex = c.get("caixa_extra")
            if isinstance(ex, dict):
                if ex.get("combo_vale_a_pena"):
                    st_ex = "COMBO VALE A PENA"
                elif ex.get("combo_criterio_media_ok") and not ex.get("combo_criterio_minimo_ok"):
                    st_ex = "COMBO REPROVADO APENAS PELO PISO < 50%"
                else:
                    st_ex = "COMBO NÃO VALE"
                custo_ex = float(ex.get("combo_custo_brl") or 0)
                media_tot_ex = float(ex.get("combo_media_total_brl") or 0)
                ganho_ex_txt = (
                    f" ({((media_tot_ex / custo_ex) - 1.0) * 100.0:+.1f}%)"
                    if custo_ex > 0 and media_tot_ex > 0
                    else ""
                )
                ch_ex = ex.get("combo_chance_acima_custo_pct")
                ch_ex_txt = f", P(>pago)={float(ch_ex):.1f}%" if ch_ex is not None else ""
                risco_ex = ex.get("combo_chance_abaixo_metade_pct")
                risco_ex_txt = f", P(<50%)={float(risco_ex):.2f}%" if risco_ex is not None else ""
                pool_txt = (
                    "mesmo catálogo da principal"
                    if ex.get("mesmo_pool")
                    else (
                        f"{ex.get('jogos_com_preco', 0)}/{ex.get('jogos_total', 0)} precificados, "
                        f"média extra={_fmt_brl(ex.get('media_brl'))}, "
                        f"menor={ex.get('menor_jogo')} ({_fmt_brl(ex.get('menor_preco_brl'))}), "
                        f"maior={ex.get('maior_jogo')} ({_fmt_brl(ex.get('maior_preco_brl'))})"
                    )
                )
                linhas.append(
                    f"  Combo {ex.get('qtd_compra')}x (+{ex.get('qtd_ganha', 1)} Caixa Extra) [{st_ex}]: "
                    f"custo={_fmt_brl(ex.get('combo_custo_brl'))}, "
                    f"média_total={_fmt_brl(ex.get('combo_media_total_brl'))}{ganho_ex_txt} "
                    f"({_fmt_brl(ex.get('combo_media_por_caixa_brl'))}/caixa), "
                    f"piso_absoluto={_fmt_brl(ex.get('combo_piso_total_brl'))}"
                    f"{ch_ex_txt}{risco_ex_txt} | Extra: {pool_txt}"
                )

    # 2) Referência de Nerdoletas + Alertas em NL
    ref_nl = resumo.get("mediana_brl_nl")
    if ref_nl:
        linhas.append(
            f"REFERÊNCIA NERDOLETA: 1 NL ≈ {_fmt_brl(ref_nl)} (R$ 1 ≈ {1.0/ref_nl:.2f} NL, "
            f"fonte={resumo.get('fonte_referencia_nl', 'trocas')})"
        )

    alertas_nl = resumo.get("alertas_nerdoletas") or []
    if alertas_nl:
        linhas.append(f"ALERTAS EM NERDOLETAS ({len(alertas_nl)}):")
        for r in alertas_nl[:8]:
            prazo = f", expira={r['horas_restantes']}h" if r.get("horas_restantes") else ""
            linhas.append(
                f"- [{str(r.get('origem') or '').upper()}] {r.get('jogo')}: "
                f"{r.get('valor_nerdoletas')} NL vs R$ {r.get('menor_preco_brl')} "
                f"({r.get('loja_menor_preco')}){prazo} | {r.get('motivo_alerta', '')}"
            )

    # 3) Lista de Desejos (com taxa R$/NL, urgência e motivo do desconto)
    desejos = resumo.get("oportunidades_desejos") or []
    if desejos:
        linhas.append(f"LISTA DE DESEJOS ({len(desejos)}):")
        for d in desejos[:10]:
            extras_d: list[str] = []
            if d.get("horas_restantes"):
                extras_d.append(f"expira={d['horas_restantes']}h")
            if d.get("brl_por_nerdoleta"):
                extras_d.append(f"taxa=R${d['brl_por_nerdoleta']}/NL")
            if d.get("motivo_alerta"):
                extras_d.append(str(d["motivo_alerta"]))
            det_d = f" | {' · '.join(extras_d)}" if extras_d else ""
            linhas.append(
                f"- [{str(d.get('tipo') or '').upper()}] {d.get('jogo')}: "
                f"NL={d.get('valor_nerdoletas') or '-'}, R$={d.get('menor_preco_brl') or '-'} "
                f"({d.get('loja_menor_preco') or '-'}){det_d}"
            )

    # 4) Top Alertas em Reais — ordenados por MAIOR % DE DESCONTO (não menor preço absoluto)
    alertas_r = sorted(
        list(resumo.get("alertas_reais") or []),
        key=lambda a: (-_maior_desconto_pct(a.get("motivos") or []), float(a.get("preco") or 0)),
    )
    if alertas_r:
        linhas.append(f"TOP 10 MAIORES DESCONTOS EM REAIS (total={len(alertas_r)}):")
        for a in alertas_r[:10]:
            motivos = "; ".join(a.get("motivos") or [])
            linhas.append(
                f"- {a.get('jogo')}: {_fmt_brl(a.get('preco'))} ({a.get('loja')}) | {motivos}"
            )

    # 5) Outliers destacados + Cobertura geral
    outliers = detectar_outliers(resumo)
    if outliers:
        linhas.append(f"OUTLIERS DESTACADOS ({len(outliers)}):")
        for o in outliers[:8]:
            linhas.append(f"- [{o['tipo']}] {o['titulo']}: {o['valor_txt']} | {o['detalhe']}")

    tot_com = resumo.get("total_jogos_com_preco")
    tot_mon = resumo.get("total_jogos_monitorados")
    if tot_com is not None and tot_mon:
        linhas.append(f"COBERTURA GERAL: {tot_com}/{tot_mon} jogos precificados.")

    return "\n".join(linhas)


def gerar_analise_heuristica(resumo: dict) -> list[str]:
    """Fallback determinístico em pt-BR quando GEMINI_API_KEY não está configurada."""
    pontos: list[str] = []

    caixas = resumo.get("caixas_premiadas") or []
    caixas_boas = [c for c in caixas if c.get("vale_a_pena")]
    caixas_combo_boas = [
        c
        for c in caixas
        if isinstance(c.get("caixa_extra"), dict) and c["caixa_extra"].get("combo_vale_a_pena")
    ]
    if caixas_boas:
        melhor = max(
            caixas_boas,
            key=lambda c: (c.get("media_brl") or 0.0) - (c.get("preco_caixa_brl") or 0.0),
        )
        preco = float(melhor.get("preco_caixa_brl") or 0.0)
        media = float(melhor.get("media_brl") or 0.0)
        ganho = media - preco
        chance = melhor.get("chance_acima_preco_pct")
        chance_txt = f" e {chance:.1f}% de chance de sair acima do valor pago" if chance is not None else ""
        ex_m = melhor.get("caixa_extra")
        extra_txt = ""
        if isinstance(ex_m, dict) and ex_m.get("combo_vale_a_pena"):
            extra_txt = (
                f" Comprando {ex_m['qtd_compra']}x (+{ex_m.get('qtd_ganha', 1)} Caixa Extra), "
                f"a média sobe para {_fmt_brl(ex_m.get('combo_media_por_caixa_brl'))}/caixa."
            )
        pontos.append(
            f"Caixas Premiadas: {melhor.get('caixa')} está favorável "
            f"(valor esperado {_fmt_brl(media)} vs {_fmt_brl(preco)}, ganho médio de {_fmt_brl(ganho)}{chance_txt}; "
            f"piso em {melhor.get('menor_jogo')} por {_fmt_brl(melhor.get('menor_preco_brl'))}).{extra_txt}"
        )
    elif caixas_combo_boas:
        melhor_c = max(
            caixas_combo_boas,
            key=lambda c: float((c["caixa_extra"].get("combo_diferenca_media_brl") or 0.0)),
        )
        ex_c = melhor_c["caixa_extra"]
        ch_c = ex_c.get("combo_chance_acima_custo_pct")
        ch_c_txt = f" e {float(ch_c):.1f}% de chance de lucro" if ch_c is not None else ""
        pontos.append(
            f"Caixas Premiadas (Combo {ex_c['qtd_compra']}x): {melhor_c.get('caixa')} vale a pena no combo "
            f"(custo {_fmt_brl(ex_c.get('combo_custo_brl'))}, retorno esperado {_fmt_brl(ex_c.get('combo_media_total_brl'))} "
            f"ou {_fmt_brl(ex_c.get('combo_media_por_caixa_brl'))}/caixa{ch_c_txt}; "
            f"piso absoluto {_fmt_brl(ex_c.get('combo_piso_total_brl'))})."
        )
    elif caixas:
        combos_com_extra = [
            c for c in caixas if isinstance(c.get("caixa_extra"), dict)
        ]
        if combos_com_extra:
            melhor_ex = max(
                combos_com_extra,
                key=lambda c: float(c["caixa_extra"].get("combo_chance_acima_custo_pct") or 0.0),
            )
            ex_d = melhor_ex["caixa_extra"]
            ch_d = ex_d.get("combo_chance_acima_custo_pct")
            ch_d_txt = f" ({float(ch_d):.1f}% de chance de lucro)" if ch_d is not None else ""
            pontos.append(
                f"Caixas Premiadas: nenhuma caixa passou hoje na trava de piso mínimo de 50% (nem avulsa nem no combo), "
                f"embora {melhor_ex.get('caixa')} no combo {ex_d['qtd_compra']}x (+{ex_d.get('qtd_ganha', 1)} extra) "
                f"tenha retorno esperado de {_fmt_brl(ex_d.get('combo_media_total_brl'))} "
                f"para {_fmt_brl(ex_d.get('combo_custo_brl'))}{ch_d_txt}."
            )
        else:
            pontos.append(
                "Caixas Premiadas: nenhuma caixa ativa passou hoje nos critérios de retorno médio e piso mínimo de 50%."
            )

    alertas_nl = resumo.get("alertas_nerdoletas") or []
    if alertas_nl:
        leiloes_urg = [r for r in alertas_nl if r.get("origem") == "leilao"]
        if leiloes_urg:
            top_l = min(
                leiloes_urg,
                key=lambda r: float(str(r.get("horas_restantes") or "999").replace(",", ".")),
            )
            pontos.append(
                f"Nerdoletas (urgente): leilão de {top_l.get('jogo')} por {top_l.get('valor_nerdoletas')} NL "
                f"(vs R$ {top_l.get('menor_preco_brl')} em {top_l.get('loja_menor_preco')}) "
                f"expira em {top_l.get('horas_restantes')}h."
            )
        trocas_nl = [r for r in alertas_nl if r.get("origem") == "troca"]
        if trocas_nl:
            top_t = max(
                trocas_nl,
                key=lambda r: float(str(r.get("brl_por_nerdoleta") or "0").replace(",", ".")),
            )
            pontos.append(
                f"Melhor troca em Nerdoletas: {top_t.get('jogo')} ({top_t.get('valor_nerdoletas')} NL "
                f"vs R$ {top_t.get('menor_preco_brl')}), rendendo acima da referência de mercado."
            )

    desejos = resumo.get("oportunidades_desejos") or []
    if desejos:
        nomes = ", ".join(dict.fromkeys(str(d.get("jogo") or "") for d in desejos[:4]))
        pontos.append(
            f"Lista de Desejos: {len(desejos)} oportunidade(s) ativa(s) hoje, com destaque para {nomes}."
        )

    alertas_r = sorted(
        list(resumo.get("alertas_reais") or []),
        key=lambda a: (-_maior_desconto_pct(a.get("motivos") or []), float(a.get("preco") or 0)),
    )
    if alertas_r:
        top_r = alertas_r[0]
        desc_r = _maior_desconto_pct(top_r.get("motivos") or [])
        desc_txt = f" (-{desc_r}%)" if desc_r else ""
        pontos.append(
            f"Oportunidades em Reais: {len(alertas_r)} alerta(s) válido(s), maior desconto em "
            f"{top_r.get('jogo')} por {_fmt_brl(top_r.get('preco'))}{desc_txt} ({top_r.get('loja')})."
        )

    if not pontos:
        pontos.append(
            "Dia sem grandes destaques fora da curva; vale acompanhar apenas os leilões próximos do encerramento."
        )

    return pontos


def gerar_analise_ia(
    resumo: dict,
    api_key: Optional[str] = None,
    modelo: Optional[str] = None,
    session: Optional[requests.Session] = None,
) -> dict:
    """
    Retorna {'fonte': str, 'pontos': list[str], 'usou_llm': bool}.
    Usa Google Gemini quando GEMINI_API_KEY está presente; caso contrário usa análise heurística.
    """
    chave = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "") or GEMINI_API_KEY).strip()
    mod = (modelo or os.environ.get("GEMINI_MODEL", "") or GEMINI_MODEL or MODELOS_GEMINI_FALLBACK[0]).strip()

    if chave:
        contexto = _montar_contexto_prompt(resumo)
        prompt = (
            "Você é um analista especialista em mercado brasileiro de jogos de tabuleiro (board games).\n"
            "IMPORTANTE sobre Nerdoletas (NL): quanto MAIOR o valor em R$/NL (acima da mediana de referência), "
            "MAIS VANTAJOSO é comprar/trocar com Nerdoletas, pois cada NL rende mais reais.\n"
            "IMPORTANTE sobre Caixas Premiadas e combos com Caixa Extra: o status 'NÃO VALE' ou "
            "'REPROVADO APENAS PELO PISO < 50%' pode ocorrer unicamente pela trava rígida de pior caso teórico "
            "(menor jogo ou piso absoluto < 50% do custo), mesmo quando o retorno esperado é muito superior ao "
            "valor pago, P(>pago) é alta e P(<50%) é muito baixa. Nunca classifique um combo com retorno esperado "
            "muito positivo e alta P(>pago) como 'baixo retorno' ou 'risco elevado': diferencie explicitamente "
            "o retorno esperado e as probabilidades da reprovação pela trava do piso mínimo.\n"
            "Com base exclusivamente nos dados abaixo do monitoramento de hoje, escreva de 3 a 5 tópicos curtos "
            "e objetivos em português do Brasil (uma linha por tópico, começando com '- ', sem negrito/markdown) "
            "destacando: (1) veredito prático sobre Caixas Premiadas (considerando média vs mediana, risco, À La Carte e cenário de combo com Caixa Extra se houver), "
            "(2) melhores oportunidades em Nerdoletas/leilões, "
            "(3) destaques da Lista de Desejos (indicando se vale pagar em NL ou R$) e maiores descontos reais em R$/outliers, "
            "e (4) uma recomendação final de ação.\n\n"
            f"{contexto}"
        )
        sess = session or requests.Session()
        candidatos_modelos = list(dict.fromkeys([mod, *MODELOS_GEMINI_FALLBACK]))
        for mod_atual in candidatos_modelos:
            try:
                resp = sess.post(
                    URL_GEMINI_TEMPLATE.format(modelo=mod_atual),
                    params={"key": chave},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 2500},
                    },
                    timeout=30,
                )
                if resp.status_code == 200:
                    dados = resp.json()
                    cands = dados.get("candidates") or []
                    partes = (
                        cands[0].get("content", {}).get("parts", [])
                        if cands and isinstance(cands[0], dict)
                        else []
                    )
                    texto = "\n".join(
                        str(p.get("text") or "")
                        for p in partes
                        if not p.get("thought")
                    ).strip()
                    pontos = [
                        linha.lstrip("-•* ").strip()
                        for linha in texto.splitlines()
                        if linha.strip()
                    ]
                    if pontos:
                        return {
                            "fonte": f"Gemini ({mod_atual})",
                            "pontos": pontos[:6],
                            "usou_llm": True,
                        }
                elif resp.status_code in (404, 429, 500, 503):
                    print(f"[IA] Modelo {mod_atual} retornou HTTP {resp.status_code}; tentando próximo modelo...")
                    continue
                else:
                    print(f"[IA] Gemini retornou HTTP {resp.status_code}; usando análise automática local.")
                    break
            except (requests.RequestException, ValueError, KeyError) as exc:
                print(f"[IA] Falha ao consultar {mod_atual} ({exc}); tentando próximo modelo...")
                continue

    return {
        "fonte": "Análise automática",
        "pontos": gerar_analise_heuristica(resumo),
        "usou_llm": False,
    }
