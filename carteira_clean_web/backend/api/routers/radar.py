"""Router: sugestões do radar (engine/radar.py)."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.db.models import RadarSugestao
from carteira_clean_web.backend.engine import radar

router = APIRouter(prefix="/radar", tags=["radar"])


class Resposta(BaseModel):
    aceita: bool
    motivo: str = ""


@router.get("")
def listar(db: Session = Depends(get_db)):
    q = db.query(RadarSugestao).order_by(RadarSugestao.criado_em.desc(), RadarSugestao.id.desc()).limit(60)
    return [radar.para_tela(s) for s in q]


@router.post("/{sugestao_id}/responder")
def responder(sugestao_id: int, body: Resposta, db: Session = Depends(get_db)):
    s = db.get(RadarSugestao, sugestao_id)
    if s is None:
        raise HTTPException(404, "Sugestão não encontrada")
    r = radar.responder(db, s, body.aceita, body.motivo)
    if "erro" in r:
        raise HTTPException(409, r["erro"])
    return radar.para_tela(s)
