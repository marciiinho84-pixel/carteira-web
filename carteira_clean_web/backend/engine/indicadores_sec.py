"""
engine/indicadores_sec.py — Indicadores dos BDRs, pelos balanços na SEC.

BDR não patrocinado não entrega balanço à CVM: a empresa responde à SEC. A API
"companyfacts" (gratuita, sem chave) traz os números oficiais já marcados por
conta. Tudo na moeda da empresa — os indicadores são razões, não precisam de
câmbio.

Quem entrega 10-Q tem dado trimestral; estrangeiras que só entregam 20-F/40-F
(ASML, Nokia, Sigma) têm um dado por ano, e o indicador fica com essa data.
"""
from __future__ import annotations

from datetime import date

import requests

from .indicadores_cvm import _div, _pct
from .ingestao_utils import get_logger, retry_padrao

log = get_logger("indicadores_sec")

# BDR → CIK na SEC. Conferidos pelo nome da empresa na própria resposta.
CIK = {
    "ASML34": 937966, "D1EL34": 1571996, "G1LW34": 24741, "IBMB34": 51143,
    "M2PM34": 1801368, "MSFT34": 789019, "NOKI34": 924613, "S2GM34": 1848309,
}
_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
_HEADERS = {"User-Agent": "monitor-balancos/1.0 (uso pessoal)"}

# Cada campo tenta as contas na ordem; vale a primeira que fecha os 12 meses.
_FLUXOS = {
    "receita": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenue", "RevenueFromContractsWithCustomers"),
    "ebit": ("OperatingIncomeLoss", "ProfitLossFromOperatingActivities"),
    "lucro": ("ProfitLoss", "NetIncomeLoss"),
    "caixa_op": ("NetCashProvidedByUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivities"),
    "da": ("DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet", "DepreciationAndAmortization",
           "AdjustmentsForDepreciationAndAmortisationExpense", "AdjustmentsForDepreciationExpense"),
}
_ANTES_IR = "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"
_APLICACOES = ("ShortTermInvestments", "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
               "DebtSecuritiesAvailableForSaleExcludingAccruedInterestCurrent")


@retry_padrao
def _baixar(cik: int) -> dict:
    r = requests.get(_URL.format(cik=cik), headers=_HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def _series(fatos: dict) -> dict[str, dict[tuple, float]]:
    """{conta: {(inicio|None, fim): valor}}, na moeda do último balanço."""
    contas = {**fatos.get("us-gaap", {}), **fatos.get("ifrs-full", {})}
    out = {}
    for conta, x in contas.items():
        moedas = {u: v for u, v in x.get("units", {}).items() if len(u) == 3}  # descarta "USD/shares", "shares"
        if not moedas:
            continue
        linhas = max(moedas.values(), key=lambda v: max(i["end"] for i in v))
        serie: dict[tuple, float] = {}
        for i in sorted(linhas, key=lambda i: i["filed"]):  # reapresentação: vale a última entrega
            ini = date.fromisoformat(i["start"]) if i.get("start") else None
            serie[(ini, date.fromisoformat(i["end"]))] = float(i["val"])
        out[conta] = serie
    return out


def _doze_meses(serie: dict[tuple, float], fim: date) -> float | None:
    """12 meses até `fim`: o ano fiscal, ou acumulado + ano anterior − mesmo
    acumulado do ano anterior. O ano fiscal de cada empresa começa num mês."""
    def dias(p):
        return (p[1] - p[0]).days

    fluxos = {p: v for p, v in serie.items() if p[0] is not None}
    ate_fim = [p for p in fluxos if p[1] == fim]
    if not ate_fim:
        return None
    acumulado = max((p for p in ate_fim if dias(p) <= 375), key=dias, default=None)
    if acumulado is None:
        return None
    if dias(acumulado) >= 350:
        return fluxos[acumulado]
    ano = next((p for p in fluxos if 350 <= dias(p) <= 375 and abs((acumulado[0] - p[1]).days - 1) <= 4), None)
    if ano is None:
        return None
    mesmo = next((p for p in fluxos if abs((p[0] - ano[0]).days) <= 4 and abs(dias(p) - dias(acumulado)) <= 8), None)
    return fluxos[acumulado] + fluxos[ano] - fluxos[mesmo] if mesmo else None


def calcular(fatos: dict, trimestres: int = 8) -> list[dict]:
    s = _series(fatos)

    def fluxo(campo: str, fim: date):
        return next((v for c in _FLUXOS[campo] if c in s and (v := _doze_meses(s[c], fim)) is not None), None)

    def saldo(fim: date, *contas: str):
        return next((s[c][(None, fim)] for c in contas if (None, fim) in s.get(c, {})), None)

    def soma12(fim: date, *contas: str):
        partes = [_doze_meses(s[c], fim) if c in s else None for c in contas]
        return None if None in partes else sum(partes)

    caixas = [s.get(c, {}) for c in ("CashAndCashEquivalentsAtCarryingValue", "CashAndCashEquivalents")]
    receitas = {p[1] for c in _FLUXOS["receita"] for p in s.get(c, {})}
    fins = sorted({p[1] for c in caixas for p in c if p[0] is None} & receitas)[-trimestres:]
    out = []
    for fim in fins:
        receita, lucro, caixa_op = (fluxo(c, fim) for c in ("receita", "lucro", "caixa_op"))
        ebit = fluxo("ebit", fim)
        if ebit is None:  # IBM não publica resultado operacional
            ebit = soma12(fim, _ANTES_IR, "InterestExpense")
        da = fluxo("da", fim)
        if da is None:
            da = soma12(fim, "Depreciation", "AmortizationOfIntangibleAssets")
        ebitda = ebit + abs(da) if None not in (ebit, da) else None

        bruta = saldo(fim, "Borrowings")
        if bruta is None:
            longo = saldo(fim, "LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations")
            curto = saldo(fim, "DebtCurrent")
            if curto is None:
                curto = (saldo(fim, "ShortTermBorrowings") or 0) + (saldo(fim, "LongTermDebtCurrent") or 0)
            bruta = longo + curto if longo is not None else None
        caixa = saldo(fim, "CashAndCashEquivalentsAtCarryingValue", "CashAndCashEquivalents")
        liquida = bruta - caixa - (saldo(fim, *_APLICACOES) or 0) if None not in (bruta, caixa) else None

        ind = {
            "DIV_LIQ_EBITDA": _div(liquida, ebitda),
            "DIV_BRUTA_EBITDA": _div(bruta, ebitda),
            "MARGEM_EBITDA": _pct(_div(ebitda, receita)),
            "MARGEM_LIQUIDA": _pct(_div(lucro, receita)),
            "CAIXA_SOBRE_LUCRO": _pct(_div(caixa_op, lucro)),
        }
        out.append({"periodo": fim, **ind, "notas": {k: _motivo(k, ebitda, lucro) for k, v in ind.items() if v is None}})
    return out


def _motivo(indicador: str, ebitda: float | None, lucro: float | None) -> str:
    if indicador.startswith("DIV_") and ebitda is not None and ebitda <= 0:
        return "EBITDA negativo em 12 meses: não há geração para comparar com a dívida"
    if indicador == "CAIXA_SOBRE_LUCRO" and lucro is not None and lucro <= 0:
        return "prejuízo em 12 meses: não há lucro para comparar com o caixa"
    return "conta não informada à SEC neste período"


def coletar(tickers: set[str]) -> dict[str, list[dict]]:
    return {t: calcular(_baixar(CIK[t])["facts"]) for t in sorted(tickers & CIK.keys())}
