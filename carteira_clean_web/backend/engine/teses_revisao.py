"""
engine/teses_revisao.py — Revisão curta de cada tese quando sai o balanço.

Junta o que o app já mede e já leu; não chama IA. Aparece na Sala de Comando e
vira uma chamada (origem REVISAO), respondida como as outras: manter, ajustar,
encerrar ou adiar.

A tese escrita depois do balanço já nasceu sabendo dele: a primeira revisão dela
é a do trimestre seguinte. Ativo sem balanço (ETF) é revisto a cada 90 dias.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from . import teses_chamadas as ch
from .teses_criterios import INDICADORES, numero
from ..db.models import IndicadorCVM, Investigacao, Tese, TeseChamada, TeseCriterio, TesePergunta, TeseRevisao

ORIGEM = "REVISAO"
PRAZO_DO_BALANCO = 45     # dias entre o fim do trimestre e o prazo de entrega
_VALIDADE_BALANCO = 200   # quem só publica por ano não gera revisão com dado velho
_SEM_BALANCO_A_CADA = 90

# indicador: (subir é bom?, menor mudança que conta)
_MOSTRA = {
    "DIV_LIQ_EBITDA": (False, 0.1), "DIV_BRUTA_EBITDA": (False, 0.1), "MARGEM_EBITDA": (True, 0.5), "MARGEM_LIQUIDA": (True, 0.5),
    "ROE": (True, 0.5), "INADIMPLENCIA": (False, 0.1), "BASILEIA": (None, 0.5),
}


def trimestre(d: date) -> str:
    return f"{(d.month - 1) // 3 + 1}T{d:%y}"


def _series(db: Session, ticker: str) -> dict[str, dict[date, float]]:
    out: dict[str, dict[date, float]] = {}
    for i in db.query(IndicadorCVM).filter(IndicadorCVM.ticker == ticker, IndicadorCVM.valor.isnot(None)):
        out.setdefault(i.indicador, {})[i.periodo] = i.valor
    return out


def _indicadores(series: dict[str, dict[date, float]], fim: date) -> list[dict]:
    ano_antes = next((p for s in series.values() for p in s if (p.year, p.month) == (fim.year - 1, fim.month)), None)
    itens = []
    for ind, (subir_e_bom, minimo) in _MOSTRA.items():
        s = series.get(ind, {})
        # a dívida bruta só entra quando a líquida não se aplica (seguradora)
        if fim not in s or (ind == "DIV_BRUTA_EBITDA" and fim in series.get("DIV_LIQ_EBITDA", {})):
            continue
        antes = s.get(ano_antes)
        rumo = None
        if antes is not None and subir_e_bom is not None:
            mudou = s[fim] - antes
            rumo = "ESTAVEL" if abs(mudou) < minimo else "MELHOROU" if (mudou > 0) == subir_e_bom else "PIOROU"
        itens.append({"nome": INDICADORES[ind][0], "agora": numero(s[fim], ind), "ano_antes": numero(antes, ind) if antes is not None else None, "rumo": rumo})
    return itens


def _plural(n: int, um: str, varios: str) -> str:
    return f"{n} {um if n == 1 else varios}"


def _frase(ind: list[dict], criterios: list[dict]) -> str:
    """O resumo de uma linha: conta os fatos, não opina."""
    bons, ruins = (sum(i["rumo"] == r for i in ind) for r in ("MELHOROU", "PIOROU"))
    partes = [_plural(bons, "indicador melhorou", "indicadores melhoraram")] if bons else []
    if ruins:
        partes.append(_plural(ruins, "piorou", "pioraram") if bons else _plural(ruins, "indicador piorou", "indicadores pioraram"))
    frase = " e ".join(partes) + " em um ano" if partes else ("Indicadores estáveis em um ano" if ind else "Ativo sem balanço para comparar")
    acionados, atencao = (sum(c["situacao"] == s for c in criterios) for s in ("ACIONADO", "ATENCAO"))
    if acionados:
        frase += f"; {_plural(acionados, 'critério acionado', 'critérios acionados')}"
    elif atencao:
        frase += f"; {_plural(atencao, 'critério perto do limite', 'critérios perto do limite')}"
    elif criterios:
        frase += "; nenhum critério acionado"
    return frase[0].upper() + frase[1:] + "."


def montar(db: Session, tese: Tese, fim: date | None, resultados: dict[str, float], agora: datetime) -> dict:
    ultima = db.query(TeseRevisao).filter_by(tese_id=tese.id).order_by(TeseRevisao.criado_em.desc()).first()
    desde = ultima.criado_em if ultima else agora - timedelta(days=100)
    ind = _indicadores(_series(db, tese.ticker), fim) if fim else []
    criterios = [
        {"descricao": c.descricao, "situacao": c.situacao, "valor": numero(c.valor_atual, c.indicador) if c.valor_atual is not None else None}
        for c in db.query(TeseCriterio).filter_by(tese_id=tese.id, estado="ATIVO").order_by(TeseCriterio.id)
    ]
    lidas = db.query(Investigacao).filter(
        Investigacao.tese_id == tese.id, Investigacao.criado_em > desde, Investigacao.resultado.in_(("CHAMADA", "DUVIDA", "REFORCA", "SEM_EFEITO")),
    ).order_by(Investigacao.criado_em.desc()).all()
    peso = {"CHAMADA": 0, "DUVIDA": 1, "REFORCA": 2}
    relevantes = sorted((i for i in lidas if i.resultado in peso), key=lambda i: peso[i.resultado])[:3]
    resposta = (
        db.query(TeseChamada).filter(TeseChamada.tese_id == tese.id, TeseChamada.resposta.isnot(None))
        .order_by(TeseChamada.respondida_em.desc()).first()
    )
    return {
        "frase": _frase(ind, criterios),
        "resultado_posicao": round(resultados[tese.ticker], 1) if tese.ticker in resultados else None,
        "indicadores": ind, "criterios": criterios,
        "criterios_propostos": db.query(TeseCriterio).filter_by(tese_id=tese.id, estado="PROPOSTO").count(),
        "lidos": len(lidas), "leituras": [{"titulo": i.titulo, "resultado": i.resultado, "resumo": i.resumo, "url": i.url} for i in relevantes],
        "perguntas": [p for (p,) in db.query(TesePergunta.pergunta).filter_by(tese_id=tese.id, estado="ABERTA").order_by(TesePergunta.id)],
        "ultima_resposta": {"resposta": resposta.resposta, "comentario": resposta.comentario, "em": str(resposta.respondida_em.date())} if resposta else None,
    }


def _qual_revisao(db: Session, tese: Tese, hoje: date) -> tuple[str, date | None] | None:
    """(rótulo, fim do trimestre) da revisão devida, ou None."""
    fim = max((p for s in _series(db, tese.ticker).values() for p in s), default=None)
    if fim and (hoje - fim).days <= _VALIDADE_BALANCO:
        return (trimestre(fim), fim) if tese.data_criacao < fim + timedelta(days=PRAZO_DO_BALANCO) else None
    ultima = db.query(TeseRevisao.criado_em).filter_by(tese_id=tese.id).order_by(TeseRevisao.criado_em.desc()).first()
    base = ultima[0].date() if ultima else tese.data_criacao
    return (f"{hoje:%m/%Y}", None) if (hoje - base).days >= _SEM_BALANCO_A_CADA else None


def rodar(db: Session, resultados: dict[str, float], agora: datetime | None = None) -> int:
    """Uma revisão por tese e balanço (sem commit). Não vai para a lista de
    avisos: a Sala de Comando tem um quadro só para elas."""
    agora = agora or datetime.utcnow()
    n = 0
    for tese in db.query(Tese).filter(Tese.status == "ATIVA").order_by(Tese.id):
        devida = _qual_revisao(db, tese, agora.date())
        if devida is None or db.query(TeseRevisao.id).filter_by(tese_id=tese.id, rotulo=devida[0]).first():
            continue
        rotulo, fim = devida
        conteudo = montar(db, tese, fim, resultados, agora)
        db.add(TeseRevisao(tese_id=tese.id, rotulo=rotulo, conteudo_json=json.dumps(conteudo, ensure_ascii=False), criado_em=agora))
        ch.abrir(db, tese, ORIGEM, f"Revisão do {rotulo}: {conteudo['frase']}" if fim else f"Revisão de {rotulo}: {conteudo['frase']}")
        db.flush()
        n += 1
    return n


def pendentes(db: Session) -> list[dict]:
    """As que esperam resposta, com o conteúdo da revisão mais recente."""
    out = []
    q = (
        db.query(Tese).join(TeseChamada, TeseChamada.tese_id == Tese.id)
        .filter(Tese.status == "ATIVA", TeseChamada.origem == ORIGEM, TeseChamada.estado == "ABERTA").order_by(Tese.ticker)
    )
    for tese in q:
        r = db.query(TeseRevisao).filter_by(tese_id=tese.id).order_by(TeseRevisao.criado_em.desc()).first()
        if r is not None:
            out.append(para_tela(tese, r))
    return out


def para_tela(tese: Tese, r: TeseRevisao) -> dict:
    return {
        "tese_id": tese.id, "ticker": tese.ticker, "bloco_ips": tese.bloco_ips, "racional": tese.racional, "rotulo": r.rotulo,
        "criado_em": r.criado_em.isoformat() + "Z", **json.loads(r.conteudo_json),
    }
