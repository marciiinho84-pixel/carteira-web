"""
engine/proventos_previstos.py — Quanto e quando cada provento deve cair na conta.

Cruza os proventos anunciados (valor por ação, data-com, pagamento) com a
quantidade que a carteira tinha na data-com e desconta o imposto. Nada é
lançado sozinho: o crédito só vira evento (e só entra no caixa) quando o
usuário confirma que caiu.

Regras conferidas com o extrato de movimentação da B3 de 2026:
  JCP        15% de IR com data-com até 2025; 17,5% a partir de 2026
             (vale a data-com: ITUB3 aprovou em 12/2025 e pagou com 17,5%)
  RENDIMENTO 22,5% (correção pela Selic paga por ações); FII/ETF: isento aqui
  DIVIDENDO  isento
  BDR        a B3 já informa o valor líquido da tarifa do depositário
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from .constantes import COMPRAS, COTIZADO_PUBLICO, PROVENTOS, VENDAS

IR_JCP_ATE_2025, IR_JCP = 0.15, 0.175
IR_RENDIMENTO_ACAO = 0.225

# Depois disso, um previsto sem confirmação sai da lista (some da tela, não do banco)
DIAS_A_CONFIRMAR = 30
# O crédito pode cair alguns dias depois da data anunciada
_TOLERANCIA_DIAS = 7
_TOLERANCIA_VALOR = 0.10

_RE_BDR = re.compile(r"^[A-Z0-9]{4}(3[1-9])$")


def e_bdr(ticker: str) -> bool:
    return bool(_RE_BDR.match(ticker))


def valor_liquido_por_acao(ticker: str, tipo: str, bruto: float, data_com: date) -> float:
    if e_bdr(ticker):
        return bruto
    if tipo == "JCP":
        return bruto * (1 - (IR_JCP_ATE_2025 if data_com.year <= 2025 else IR_JCP))
    if tipo == "RENDIMENTO" and not ticker.endswith("11"):
        return bruto * (1 - IR_RENDIMENTO_ACAO)
    return bruto


def quantidade_em(eventos: list[dict], ticker: str, dia: date) -> float:
    """Quantidade em carteira no fim do dia `dia` (compra na data-com dá direito)."""
    qtd = 0.0
    for ev in eventos:
        if ev["ativo"] != ticker or ev["data"] > dia:
            continue
        if ev["tipo"] in COMPRAS:
            qtd += ev["qtd"] or 0
        elif ev["tipo"] in VENDAS:
            qtd -= ev["qtd"] or 0
    return max(qtd, 0.0)


def quando(dias: int) -> str:
    if dias == 0:
        return "hoje"
    if dias == 1:
        return "amanhã"
    if dias > 1:
        return f"em {dias} dias"
    return "ontem" if dias == -1 else f"há {-dias} dias"


def proventos_a_receber(eventos: list[dict], anunciados: list[dict], ativos: dict, hoje: date) -> list[dict]:
    """Proventos previstos e ainda não lançados, do mais próximo ao mais distante.

    situacao: 'previsto' (pagamento hoje ou depois), 'confirmar' (a data já
    passou e não há lançamento) ou 'sem_data' (anunciado, sem data de pagamento).
    """
    ids_eventos = {e.get("id") for e in eventos} - {None}
    confirmados = {a.get("evento_id") for a in anunciados} & ids_eventos
    lancados = [
        {"ativo": e["ativo"], "tipo": e["tipo"], "data": e["data"], "valor": abs(e["valor"] or 0)}
        for e in eventos if e["tipo"] in PROVENTOS and e.get("id") not in confirmados
    ]
    itens = []
    for a in sorted(anunciados, key=lambda a: (a["data_pagamento"] or date.max, a["ticker"], a["id"])):
        ticker, pagamento = a["ticker"], a["data_pagamento"]
        if a.get("evento_id") in confirmados:
            continue
        if ativos.get(ticker, {}).get("familia") not in COTIZADO_PUBLICO:
            continue
        if pagamento and pagamento < hoje - timedelta(days=DIAS_A_CONFIRMAR):
            continue
        if a["data_com"] > hoje:
            continue  # ainda dá para comprar ou vender antes da data-com: não é direito adquirido
        qtd = quantidade_em(eventos, ticker, a["data_com"])
        if qtd <= 1e-9:
            continue
        valor = round(qtd * valor_liquido_por_acao(
            ticker, a["tipo"], a["valor_bruto"], a["data_com"]), 2)
        if valor < 0.01:
            continue

        if pagamento:
            # cada lançamento quita um único previsto (parcelas têm o mesmo valor)
            ja = next((
                l for l in lancados
                if l["ativo"] == ticker and l["tipo"] == a["tipo"]
                and abs((l["data"] - pagamento).days) <= _TOLERANCIA_DIAS
                and abs(l["valor"] - valor) <= max(0.05, _TOLERANCIA_VALOR * valor)
            ), None)
            if ja:
                lancados.remove(ja)
                continue
        dias = (pagamento - hoje).days if pagamento else None
        itens.append({
            "id": a["id"], "ativo": ticker, "tipo": a["tipo"], "qtd": qtd,
            "data_com": a["data_com"], "data_pagamento": pagamento,
            "valor": valor, "dias": dias,
            "quando": quando(dias) if dias is not None else "sem data",
            "situacao": "sem_data" if dias is None else "previsto" if dias >= 0 else "confirmar",
        })
    return itens
