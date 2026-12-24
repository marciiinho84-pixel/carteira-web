"""Router: CRUD de teses de investimento (Fatia 4)."""

import json
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.db.models import IndicadorCVM, Investigacao, Tese, TeseChamada, TeseCriterio, TesePergunta, TeseRevisao
from carteira_clean_web.backend.engine import teses_chamadas as ch
from carteira_clean_web.backend.engine import teses_criterios as tc
from carteira_clean_web.backend.engine import teses_revisao
from carteira_clean_web.backend.engine.avisos_rsi import regra_swing

router = APIRouter(tags=["teses"])

_NIVEIS = ("VERDE", "AMARELO", "VERMELHO")
_STATUS = ("ATIVA", "INVALIDADA", "ENCERRADA")
_BLOCOS = ("SWING_TRADE", "GROWTH", "DEFENSIVOS", "RENDA_FIXA", "FORA_IPS")


class TeseCreate(BaseModel):
    ticker: str
    bloco_ips: Optional[str] = None
    racional: str = ""  # registro livre: só ativo e estratégia bastam
    cenario_esperado: Optional[str] = None
    criterio_invalidacao: Optional[str] = None
    nivel_invalidacao: str = "VERDE"


class TeseUpdate(BaseModel):
    nivel_invalidacao: Optional[str] = None
    criterio_invalidacao: Optional[str] = None
    cenario_esperado: Optional[str] = None
    status: Optional[str] = None
    observacao_encerramento: Optional[str] = None


@router.get("/teses")
def listar_teses(
    ticker: Optional[str] = None,
    status_f: Optional[str] = None,
    db: Session = Depends(get_db),
):
    q = db.query(Tese).order_by(Tese.data_criacao.desc())
    if ticker:
        q = q.filter(Tese.ticker == ticker.upper())
    if status_f:
        q = q.filter(Tese.status == status_f.upper())
    return [t.to_dict() for t in q.all()]


@router.get("/teses/{tese_id}")
def obter_tese(tese_id: int, db: Session = Depends(get_db)):
    t = db.get(Tese, tese_id)
    if not t:
        raise HTTPException(status_code=404, detail="Tese não encontrada")
    return t.to_dict()


@router.post("/teses", status_code=status.HTTP_201_CREATED)
def criar_tese(body: TeseCreate, db: Session = Depends(get_db)):
    if body.nivel_invalidacao not in _NIVEIS:
        raise HTTPException(422, f"nivel_invalidacao inválido: {body.nivel_invalidacao}")
    t = Tese(
        ticker=body.ticker.upper(),
        bloco_ips=body.bloco_ips,
        racional=body.racional,
        cenario_esperado=body.cenario_esperado,
        criterio_invalidacao=body.criterio_invalidacao,
        nivel_invalidacao=body.nivel_invalidacao,
        data_criacao=date.today(),
        status="ATIVA",
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return t.to_dict()


@router.patch("/teses/{tese_id}")
def atualizar_tese(tese_id: int, body: TeseUpdate, db: Session = Depends(get_db)):
    t = db.get(Tese, tese_id)
    if not t:
        raise HTTPException(status_code=404, detail="Tese não encontrada")
    if body.nivel_invalidacao is not None:
        if body.nivel_invalidacao not in _NIVEIS:
            raise HTTPException(422, f"nivel_invalidacao inválido: {body.nivel_invalidacao}")
        t.nivel_invalidacao = body.nivel_invalidacao
    if body.criterio_invalidacao is not None:
        t.criterio_invalidacao = body.criterio_invalidacao
    if body.cenario_esperado is not None:
        t.cenario_esperado = body.cenario_esperado
    if body.status is not None:
        if body.status not in _STATUS:
            raise HTTPException(422, f"status inválido: {body.status}")
        t.status = body.status
        if body.status in ("INVALIDADA", "ENCERRADA"):
            t.data_atualizacao = date.today()
    if body.observacao_encerramento is not None:
        t.observacao_encerramento = body.observacao_encerramento
    db.commit()
    db.refresh(t)
    return t.to_dict()


@router.delete("/teses/{tese_id}", status_code=status.HTTP_204_NO_CONTENT)
def excluir_tese(tese_id: int, db: Session = Depends(get_db)):
    t = db.get(Tese, tese_id)
    if not t:
        raise HTTPException(status_code=404, detail="Tese não encontrada")
    db.delete(t)
    db.commit()


# ─── Chamadas e respostas ───────────────────────────────────────────────────

class RespostaCreate(BaseModel):
    resposta: str
    comentario: str = ""
    adiar_ate: Optional[date] = None


@router.get("/teses/{tese_id}/chamadas")
def listar_chamadas(tese_id: int, db: Session = Depends(get_db)):
    if not db.get(Tese, tese_id):
        raise HTTPException(404, "Tese não encontrada")
    itens = db.query(TeseChamada).filter_by(tese_id=tese_id).order_by(TeseChamada.aberta_em.desc(), TeseChamada.id.desc())
    return [c.to_dict() for c in itens]


@router.post("/teses/{tese_id}/responder")
def responder_chamada(tese_id: int, body: RespostaCreate, db: Session = Depends(get_db)):
    t = db.get(Tese, tese_id)
    if not t:
        raise HTTPException(404, "Tese não encontrada")
    if t.status != "ATIVA":
        raise HTTPException(409, "Esta tese já foi encerrada.")
    comentario = body.comentario.strip()
    erro = ch.validar(body.resposta, comentario, body.adiar_ate, date.today())
    if erro:
        raise HTTPException(422, erro)
    ch.responder(db, t, body.resposta, comentario, body.adiar_ate)
    db.commit()
    return {"tese": t.to_dict(), "chamadas": listar_chamadas(tese_id, db)}


@router.get("/teses/{tese_id}/revisoes")
def listar_revisoes(tese_id: int, db: Session = Depends(get_db)):
    t = db.get(Tese, tese_id)
    if not t:
        raise HTTPException(404, "Tese não encontrada")
    q = db.query(TeseRevisao).filter_by(tese_id=tese_id).order_by(TeseRevisao.criado_em.desc())
    return [teses_revisao.para_tela(t, r) for r in q]


# ─── Investigações do Vigia e do Crítico ────────────────────────────────────

def _leitura_out(x: dict) -> dict:
    return {k: x[k] for k in ("efeito", "resumo", "citacoes", "contas", "sustentada", "descartes")}


@router.get("/teses/{tese_id}/investigacoes")
def listar_investigacoes(tese_id: int, db: Session = Depends(get_db)):
    if not db.get(Tese, tese_id):
        raise HTTPException(404, "Tese não encontrada")
    itens = (
        db.query(Investigacao).filter_by(tese_id=tese_id)
        .order_by(Investigacao.criado_em.desc(), Investigacao.id.desc()).limit(30)
    )
    perguntas = db.query(TesePergunta).filter_by(tese_id=tese_id).order_by(TesePergunta.id.desc()).limit(20)
    saida = []
    for i in itens:
        d = json.loads(i.detalhe_json) if i.detalhe_json else {}
        saida.append({
            "id": i.id, "titulo": i.titulo, "url": i.url, "resultado": i.resultado, "resumo": i.resumo,
            "criado_em": i.criado_em.isoformat() + "Z", "so_manchetes": d.get("so_manchetes", False),
            "leituras": [{"quem": nome, **_leitura_out(d[k])} for k, nome in (("vigia", "Vigia"), ("critico", "Crítico")) if k in d],
        })
    return {
        "investigacoes": saida,
        "perguntas": [
            {"id": p.id, "pergunta": p.pergunta, "estado": p.estado, "resposta": p.resposta,
             "criado_em": p.criado_em.isoformat() + "Z"} for p in perguntas
        ],
    }


@router.post("/teses/perguntas/{pergunta_id}/dispensar")
def dispensar_pergunta(pergunta_id: int, db: Session = Depends(get_db)):
    p = db.get(TesePergunta, pergunta_id)
    if not p:
        raise HTTPException(404, "Pergunta não encontrada")
    if p.estado == "ABERTA":
        p.estado, p.fechada_em = "DISPENSADA", datetime.utcnow()
        db.commit()
    return {"id": p.id, "estado": p.estado}


# ─── Critérios medidos ──────────────────────────────────────────────────────

class CriterioCreate(BaseModel):
    descricao: str
    indicador: Optional[str] = None
    regra: Optional[str] = None
    limite: Optional[float] = None
    periodos: int = 1


class CriterioUpdate(BaseModel):
    estado: Optional[str] = None  # ATIVO aprova, RECUSADO recusa
    descricao: Optional[str] = None
    limite: Optional[float] = None
    periodos: Optional[int] = None


def _resultados() -> dict[str, float]:
    from carteira_clean_web.backend.api import cache as engine_cache

    return tc.resultados_das_posicoes(engine_cache.get_estado()) if engine_cache.esta_calculado() else {}


def _criterio_out(c: TeseCriterio, historico: list[dict], disparos: list | None = None) -> dict:
    nome, unidade, origem = tc.INDICADORES.get(c.indicador, (None, None, None))
    return {
        **c.to_dict(), "indicador_nome": nome, "unidade": unidade, "origem_dado": origem,
        "valor_texto": tc.numero(c.valor_atual, c.indicador),
        "limite_texto": tc.numero(c.limite, c.indicador) if c.limite is not None else None,
        "historico": historico,
        "teria_acionado": disparos,  # None = sem histórico para testar
    }


@router.get("/teses/{tese_id}/criterios")
def listar_criterios(tese_id: int, db: Session = Depends(get_db)):
    t = db.get(Tese, tese_id)
    if not t:
        raise HTTPException(404, "Tese não encontrada")
    historico: dict[str, list[dict]] = {}
    for i in db.query(IndicadorCVM).filter_by(ticker=t.ticker).order_by(IndicadorCVM.periodo):
        if i.valor is not None:
            historico.setdefault(i.indicador, []).append(
                {"periodo": i.periodo, "texto": tc.numero(i.valor, i.indicador)})
    itens = (
        db.query(TeseCriterio).filter(TeseCriterio.tese_id == tese_id, TeseCriterio.estado != "RECUSADO")
        .order_by(TeseCriterio.id).all()
    )
    return {
        "swing": regra_swing(db, t),
        "criterios": [_criterio_out(c, historico.get(c.indicador, [])[-5:], tc.disparos_do_criterio(db, c, t.ticker)) for c in itens],
        "indicadores": [{"codigo": k, "nome": n, "unidade": u, "origem": o} for k, (n, u, o) in tc.INDICADORES.items()],
    }


@router.post("/teses/{tese_id}/criterios", status_code=status.HTTP_201_CREATED)
def criar_criterio(tese_id: int, body: CriterioCreate, db: Session = Depends(get_db)):
    """Criado pelo próprio usuário: já nasce ativo."""
    t = db.get(Tese, tese_id)
    if not t:
        raise HTTPException(404, "Tese não encontrada")
    if not body.descricao.strip():
        raise HTTPException(422, "Descreva o critério.")
    erro = tc.validar(body.indicador, body.regra, body.limite, body.periodos)
    if erro:
        raise HTTPException(422, erro)
    c = TeseCriterio(tese_id=tese_id, estado="ATIVO", origem="usuario", criado_em=datetime.utcnow(), **body.model_dump())
    tc.medir(db, c, t.ticker, _resultados())
    db.add(c)
    db.commit()
    db.refresh(c)
    return _criterio_out(c, [])


@router.patch("/teses/criterios/{criterio_id}")
def atualizar_criterio(criterio_id: int, body: CriterioUpdate, db: Session = Depends(get_db)):
    c = db.get(TeseCriterio, criterio_id)
    if not c:
        raise HTTPException(404, "Critério não encontrado")
    if body.estado is not None and body.estado not in ("ATIVO", "RECUSADO"):
        raise HTTPException(422, f"estado inválido: {body.estado}")
    for campo, valor in body.model_dump(exclude_none=True).items():
        setattr(c, campo, valor)
    erro = tc.validar(c.indicador, c.regra, c.limite, c.periodos)
    if erro:
        db.rollback()
        raise HTTPException(422, erro)
    if c.estado == "ATIVO":
        tc.medir(db, c, db.get(Tese, c.tese_id).ticker, _resultados())
    db.commit()
    db.refresh(c)
    return _criterio_out(c, [])


@router.delete("/teses/criterios/{criterio_id}", status_code=status.HTTP_204_NO_CONTENT)
def excluir_criterio(criterio_id: int, db: Session = Depends(get_db)):
    c = db.get(TeseCriterio, criterio_id)
    if not c:
        raise HTTPException(404, "Critério não encontrado")
    db.delete(c)
    db.commit()
