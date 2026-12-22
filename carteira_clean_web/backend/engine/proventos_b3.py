"""
engine/proventos_b3.py — Proventos em dinheiro e eventos societários, do site
público de empresas listadas da B3 (fonte oficial, gratuita, sem chave).

Substitui a brapi, que em dez/2026 passou a cobrar por dividendos. Conferido
com o extrato de movimentação de 2026: valor por ação e data de pagamento.
Nos BDRs o valor já vem líquido da tarifa do depositário.

Grava em:
  proventos_anunciados  — valor por ação, data-com e pagamento (previsão)
  eventos_corporativos  — histórico consultado pelo Maestro (fonte='b3')
"""
from __future__ import annotations

import base64
import json
import re
import time
from collections import Counter
from datetime import date, datetime

import requests

from .ingestao_utils import get_logger, registrar_job_run, retry_padrao
from ..db.models import EventoCorporativo, ProventoAnunciado
from ..db.session import get_session

log = get_logger("proventos_b3")

_URL = "https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/CompanyCall/GetListedSupplementCompany/"
_TIMEOUT = 20
_PAUSA_S = 1.0  # uma empresa por vez, sem pressa

# Final do ticker → trecho do ISIN da classe. Uma empresa lista ON e PN juntas.
_ISIN_CLASSE = {"3": "ACNOR", "4": "ACNPR", "5": "ACNPA", "6": "ACNPB"}


@retry_padrao
def _buscar_empresa(emissor: str) -> dict:
    parametro = base64.b64encode(json.dumps({"issuingCompany": emissor, "language": "pt-br"}).encode()).decode()
    resp = requests.get(_URL + parametro, timeout=_TIMEOUT, headers={"User-Agent": "Mozilla/5.0"})
    resp.raise_for_status()
    dados = resp.json()
    if isinstance(dados, str):  # a B3 devolve o JSON como texto dentro do JSON
        dados = json.loads(dados) if dados else []
    if isinstance(dados, list):
        dados = dados[0] if dados else {}
    return dados or {}


def _data(txt) -> date | None:
    try:
        d = datetime.strptime(str(txt or "").strip(), "%d/%m/%Y").date()
    except ValueError:
        return None
    return d if d.year < 9999 else None  # 31/12/9999 = "sem data definida"


def _numero(txt) -> float:
    try:
        return float(str(txt).replace(".", "").replace(",", "."))
    except ValueError:
        return 0.0


def _da_classe(item: dict, ticker: str) -> bool:
    trecho = _ISIN_CLASSE.get(ticker[4:])
    return trecho is None or trecho in str(item.get("assetIssued") or item.get("isinCode") or "")


def extrair_proventos(dados: dict, ticker: str) -> list[dict]:
    """Sem valor ou sem data-com não dá para calcular direito: fica de fora."""
    out = []
    for item in dados.get("cashDividends") or []:
        valor, data_com = _numero(item.get("rate")), _data(item.get("lastDatePrior"))
        if valor <= 0 or not data_com or not _da_classe(item, ticker):
            continue
        label = str(item.get("label") or "").upper()
        out.append({
            "tipo": "JCP" if "JRS" in label or "JUROS" in label else "RENDIMENTO" if "RENDIMENTO" in label else "DIVIDENDO",
            "valor_bruto": valor, "data_com": data_com,
            "aprovado_em": _data(item.get("approvedOn")), "data_pagamento": _data(item.get("paymentDate")),
        })
    return out


def extrair_societarios(dados: dict, ticker: str) -> list[dict]:
    out = []
    for item in dados.get("stockDividends") or []:
        dia = _data(item.get("lastDatePrior")) or _data(item.get("approvedOn"))
        if not dia or not _da_classe(item, ticker):
            continue
        label = str(item.get("label") or "").strip()
        out.append({
            "tipo": "BONIFICACAO" if "BONIFICA" in label.upper() else "DESDOBRAMENTO",
            "data_evento": dia, "descricao": f"{label} — fator {item.get('factor')}",
        })
    return out


def _chave(p) -> tuple:
    g = p.get if isinstance(p, dict) else lambda k: getattr(p, k)
    return (g("tipo"), round(g("valor_bruto"), 8), g("data_com"), g("data_pagamento"))


def sincronizar_anunciados(db, ticker: str, novos: list[dict], agora: datetime) -> None:
    """Acrescenta o que é novo e remove o que a fonte deixou de listar (mudança
    de data ou valor), preservando `visto_em` do que continua igual, o que já
    foi pago e o que o usuário já confirmou."""
    esperado = Counter(_chave(p) for p in novos)  # contagem: parcelas podem ser idênticas
    for a in db.query(ProventoAnunciado).filter_by(ticker=ticker).all():
        k = _chave(a)
        if esperado[k] > 0:
            esperado[k] -= 1
        elif a.evento_id is None and (a.data_pagamento is None or a.data_pagamento >= agora.date()):
            db.delete(a)
    for p in novos:
        k = _chave(p)
        if esperado[k] > 0:
            esperado[k] -= 1
            db.add(ProventoAnunciado(ticker=ticker, fonte="b3", visto_em=agora, **p))


def _gravar(db, ticker: str, dados: dict, agora: datetime) -> int:
    proventos = extrair_proventos(dados, ticker)
    sincronizar_anunciados(db, ticker, proventos, agora)
    # a B3 lista só o último ano: apaga e regrava apenas esse intervalo, para
    # não perder o histórico mais antigo que veio da brapi
    linhas = [
        {"tipo": p["tipo"] if p["tipo"] != "RENDIMENTO" else "DIVIDENDO", "data_evento": p["data_pagamento"] or p["data_com"],
         "descricao": f"{p['tipo']} de R$ {p['valor_bruto']:.6f} por ação, data-com {p['data_com']:%d/%m/%Y}"}
        for p in proventos
    ] + extrair_societarios(dados, ticker)
    if linhas:
        db.query(EventoCorporativo).filter(
            EventoCorporativo.ticker == ticker, EventoCorporativo.fonte.in_(("b3", "brapi")),
            EventoCorporativo.data_evento >= min(l["data_evento"] for l in linhas),
        ).delete()
        db.add_all(EventoCorporativo(ticker=ticker, fonte="b3", fetched_at=agora, **l) for l in linhas)
    return len(linhas)


def coletar_proventos(tickers: list[str]) -> dict:
    """Um ticker com erro não derruba os demais nem apaga o que já se sabia."""
    alvo = sorted({t.upper() for t in tickers if re.fullmatch(r"[A-Z0-9]{4}\d{1,2}", t.upper())})
    with registrar_job_run("proventos_b3") as job:
        n, falhas = 0, 0
        agora = datetime.utcnow()
        cache: dict[str, dict] = {}
        for ticker in alvo:
            emissor = ticker[:4]
            try:
                if emissor not in cache:
                    if cache:
                        time.sleep(_PAUSA_S)
                    cache[emissor] = _buscar_empresa(emissor)
                if cache[emissor]:
                    with get_session() as db:
                        n += _gravar(db, ticker, cache[emissor], agora)
                        db.commit()
            except Exception as e:
                log.warning(f"proventos_b3: falha em {ticker} — {type(e).__name__}: {e}")
                falhas += 1
        job.linhas_gravadas, job.linhas_invalidas = n, falhas
        if alvo and falhas == len(alvo):
            raise RuntimeError("nenhum ativo respondeu — o site da B3 mudou ou está fora do ar")
        log.info(f"proventos_b3: {len(alvo)} ativos, {n} registros, {falhas} falhas")
        return {"linhas_gravadas": n, "linhas_invalidas": falhas, "tickers_processados": len(alvo)}
