"""
GET  /api/v1/proventos/a-receber       — o que deve cair na conta, quanto e quando
POST /api/v1/proventos/{id}/confirmar  — o crédito caiu: vira evento e entra no caixa
"""
from datetime import date, datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from carteira_clean_web.backend.api import cache as engine_cache
from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.db.models import Evento, ProventoAnunciado
from carteira_clean_web.backend.engine.proventos_previstos import DIAS_A_CONFIRMAR, proventos_a_receber

router = APIRouter(prefix="/proventos", tags=["Proventos"])


def hoje_brt() -> date:
    return datetime.now(ZoneInfo("America/Sao_Paulo")).date()


def listar_a_receber(db: Session, hoje: Optional[date] = None) -> list[dict]:
    hoje = hoje or hoje_brt()
    ativos = engine_cache.get_estado()["ativos"] if engine_cache.esta_calculado() else {}
    # direto do banco: um lançamento recém-confirmado não pode depender do recálculo
    eventos = [{**e.to_dict(), "id": e.id} for e in db.query(Evento).all()]
    corte = hoje - timedelta(days=DIAS_A_CONFIRMAR)
    anunciados = [
        p.to_dict() for p in db.query(ProventoAnunciado).filter(
            (ProventoAnunciado.data_pagamento.is_(None) & (ProventoAnunciado.data_com >= hoje - timedelta(days=400)))
            | (ProventoAnunciado.data_pagamento >= corte)
        ).all()
    ]
    return proventos_a_receber(eventos, anunciados, ativos, hoje)


@router.get("/a-receber")
def a_receber(db: Session = Depends(get_db)):
    itens = listar_a_receber(db)
    futuros = [i for i in itens if i["situacao"] == "previsto"]
    return {
        "itens": itens,
        "total_previsto": round(sum(i["valor"] for i in futuros), 2),
        "total_30d": round(sum(i["valor"] for i in futuros if i["dias"] <= 30), 2),
        "total_a_confirmar": round(sum(i["valor"] for i in itens if i["situacao"] == "confirmar"), 2),
    }


class Confirmacao(BaseModel):
    valor: Optional[float] = Field(None, gt=0)
    data: Optional[date] = None


@router.post("/{provento_id}/confirmar", status_code=201)
def confirmar(provento_id: int, corpo: Confirmacao, db: Session = Depends(get_db)):
    """Lança o crédito. Só aceita o que ainda está na lista — repetir o clique
    não lança duas vezes."""
    item = next((i for i in listar_a_receber(db) if i["id"] == provento_id), None)
    if item is None:
        raise HTTPException(409, "Este provento já foi lançado ou não está mais previsto.")
    dia = corpo.data or min(item["data_pagamento"] or hoje_brt(), hoje_brt())
    if dia > hoje_brt():
        raise HTTPException(422, "A data do crédito não pode ser futura.")
    valor = round(corpo.valor if corpo.valor is not None else item["valor"], 2)
    ultima = db.query(func.max(Evento.linha_excel)).scalar() or 4
    evento = Evento(
        linha_excel=ultima + 1, data=dia, ativo=item["ativo"], tipo=item["tipo"],
        qtd=item["qtd"], preco=round(valor / item["qtd"], 6), valor=valor,
        obs=f"Provento confirmado no app (previsto R$ {item['valor']:.2f} para {item['data_pagamento']})",
    )
    db.add(evento)
    db.flush()
    db.get(ProventoAnunciado, provento_id).evento_id = evento.id
    db.commit()
    db.refresh(evento)
    try:
        engine_cache.recalcular(no_api=True)
    except Exception:
        pass  # mesmo critério de criar_evento: o lançamento já está salvo
    return {"evento_id": evento.id, "ativo": evento.ativo, "valor": evento.valor, "data": str(evento.data)}
