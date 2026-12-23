"""Router: gasto com IA por mês e situação do teto."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.engine import gasto_ia

router = APIRouter(tags=["gasto_ia"])


@router.get("/gasto-ia")
def consultar_gasto_ia(db: Session = Depends(get_db)):
    return gasto_ia.resumo(db)
