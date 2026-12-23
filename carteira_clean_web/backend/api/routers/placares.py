"""Router: placares dos avisos e das decisões (engine/placares.py)."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from carteira_clean_web.backend.api import cache as engine_cache
from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.engine import placares, radar
from carteira_clean_web.backend.engine.precos import carregar_benchmarks_da_tabela

router = APIRouter(prefix="/placares", tags=["placares"])


@router.get("")
def obter(db: Session = Depends(get_db)):
    return {
        "radar": radar.placar(db),
        "avisos": placares.placar_avisos(db),
        "decisoes": placares.placar_decisoes(engine_cache.get_estado(), carregar_benchmarks_da_tabela())
        if engine_cache.esta_calculado() else None,
    }
