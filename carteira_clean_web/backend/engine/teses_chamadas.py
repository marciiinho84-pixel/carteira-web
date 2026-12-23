"""
engine/teses_chamadas.py — O app chama, o usuário responde.

Uma chamada nasce quando um critério é acionado, a queda desde a compra passa
do limite, o RSI chega à saída numa tese de swing, a posição é zerada ou um
adiamento vence. O usuário responde manter, ajustar, encerrar ou adiar com
data. Só a resposta dele muda a tese; encerrar pede uma lição curta.

Há no máximo uma chamada em aberto por tese e origem: fato novo da mesma origem
atualiza o motivo, em vez de empilhar.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy.orm import Session

from ..db.models import Tese, TeseChamada, VarreduraEstado

RESPOSTAS = ("MANTER", "AJUSTAR", "ENCERRAR", "ADIAR")
EM_ABERTO = ("ABERTA", "ADIADA")


def abrir(db: Session, tese: Tese, origem: str, motivo: str) -> TeseChamada:
    c = (
        db.query(TeseChamada)
        .filter(TeseChamada.tese_id == tese.id, TeseChamada.origem == origem, TeseChamada.estado.in_(EM_ABERTO))
        .first()
    )
    if c is None:
        c = TeseChamada(tese_id=tese.id, origem=origem)
        db.add(c)
    c.motivo, c.estado, c.adiada_ate, c.aberta_em = motivo, "ABERTA", None, datetime.utcnow()
    return c


def tese_ativa(db: Session, ticker: str) -> Tese | None:
    return db.query(Tese).filter(Tese.ticker == ticker, Tese.status == "ATIVA").order_by(Tese.id.desc()).first()


def validar(resposta: str, comentario: str, adiar_ate: date | None, hoje: date) -> str | None:
    if resposta not in RESPOSTAS:
        return f"Resposta inválida: {resposta}."
    if resposta == "AJUSTAR" and not comentario:
        return "Escreva o que mudou na tese."
    if resposta == "ENCERRAR" and not comentario:
        return "Escreva em uma frase o que você aprendeu."
    if resposta == "ADIAR" and (adiar_ate is None or adiar_ate <= hoje):
        return "Escolha uma data futura para voltar ao assunto."
    return None


def responder(db: Session, tese: Tese, resposta: str, comentario: str, adiar_ate: date | None) -> TeseChamada:
    """Responde todas as chamadas em aberto da tese (sem commit). Sem nenhuma,
    registra a revisão que o usuário fez por conta própria."""
    abertas = db.query(TeseChamada).filter(TeseChamada.tese_id == tese.id, TeseChamada.estado.in_(EM_ABERTO)).all()
    if not abertas:
        nova = TeseChamada(tese_id=tese.id, origem="USUARIO", motivo="Revisão por sua iniciativa", aberta_em=datetime.utcnow())
        db.add(nova)
        abertas = [nova]
    for c in abertas:
        c.resposta, c.comentario, c.respondida_em = resposta, comentario or None, datetime.utcnow()
        c.estado, c.adiada_ate = ("ADIADA", adiar_ate) if resposta == "ADIAR" else ("RESPONDIDA", None)
    if resposta in ("AJUSTAR", "ENCERRAR"):
        tese.data_atualizacao = date.today()
    if resposta == "ENCERRAR":
        tese.status, tese.observacao_encerramento = "ENCERRADA", comentario
    return abertas[-1]


def reabrir_vencidas(db: Session, emitir, hoje: date | None = None) -> int:
    hoje = hoje or date.today()
    q = (
        db.query(TeseChamada, Tese).join(Tese, Tese.id == TeseChamada.tese_id)
        .filter(TeseChamada.estado == "ADIADA", TeseChamada.adiada_ate <= hoje, Tese.status == "ATIVA")
    )
    por_tese: dict[int, tuple[Tese, list[str]]] = {}
    for c, tese in q.all():
        c.estado, c.adiada_ate = "ABERTA", None
        por_tese.setdefault(tese.id, (tese, []))[1].append(c.motivo)
    for tese, motivos in por_tese.values():
        emitir(
            db, "TESE", f"{tese.ticker}: chegou a data que você marcou para voltar à tese. Assunto: {'; '.join(motivos)}",
            ativo=tese.ticker, referencia_id=tese.id, fundamentos={"responder_tese": tese.id},
        )
    return len(por_tese)


def chamar_posicoes_zeradas(db: Session, emitir, com_posicao: set[str]) -> int:
    """Posição que existia e foi zerada com a tese ainda ativa. A primeira
    leitura só registra: tese aberta antes da compra não é posição zerada."""
    n = 0
    for tese in db.query(Tese).filter(Tese.status == "ATIVA").all():
        agora = "COM" if tese.ticker in com_posicao else "SEM"
        est = db.query(VarreduraEstado).filter_by(categoria="TESE", chave=f"posicao:{tese.id}").first()
        if est is None:
            db.add(VarreduraEstado(categoria="TESE", chave=f"posicao:{tese.id}", valor=agora, atualizado_em=datetime.utcnow()))
            continue
        if est.valor == "COM" and agora == "SEM":
            motivo = "Você zerou a posição"
            abrir(db, tese, "POSICAO", motivo)
            emitir(
                db, "TESE", f"{tese.ticker}: você zerou a posição e a tese continua ativa. Quer encerrar e anotar o que aprendeu?",
                ativo=tese.ticker, referencia_id=tese.id, fundamentos={"responder_tese": tese.id},
            )
            n += 1
        if est.valor != agora:
            est.valor, est.atualizado_em = agora, datetime.utcnow()
    return n
