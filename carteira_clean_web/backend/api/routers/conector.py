"""Router: o que o Claude gravou no app pelo conector (mcp/conector.py)."""
import json

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.db.models import AcaoConector

router = APIRouter(prefix="/conector", tags=["conector"])


@router.get("/acoes")
def listar_acoes(db: Session = Depends(get_db)):
    return [
        {"id": a.id, "criado_em": a.criado_em.isoformat() + "Z", "acao": a.acao, "dados": json.loads(a.dados_json),
         "deu_certo": bool(a.deu_certo), "detalhe": a.detalhe}
        for a in db.query(AcaoConector).order_by(AcaoConector.id.desc()).limit(50)
    ]
