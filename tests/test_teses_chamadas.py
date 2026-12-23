"""tests/test_teses_chamadas.py — Chamadas do app e respostas do usuário."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.api.routers import sala_de_comando, teses
from carteira_clean_web.backend.db.models import Base, ObservacaoFeed, Tese, TeseChamada
from carteira_clean_web.backend.engine import avisos_rsi as ar, teses_chamadas as ch
from carteira_clean_web.backend.engine.avisos_queda import varrer_quedas
from carteira_clean_web.backend.engine.varredura_feed import _emitir

AGORA = datetime(2026, 12, 22, 15, 20)


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e)()
    yield s
    s.close()


@pytest.fixture
def api(db):
    app = FastAPI()
    app.include_router(teses.router)
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def _tese(db, ticker="POMO4", bloco="SWING_TRADE"):
    t = Tese(ticker=ticker, racional="x", data_criacao=date(2026, 1, 1), status="ATIVA", bloco_ips=bloco)
    db.add(t)
    db.commit()
    return t


def _responder(api, t, resposta, **k):
    return api.post(f"/teses/{t.id}/responder", json={"resposta": resposta, **k})


def test_fato_novo_da_mesma_origem_nao_empilha(db):
    t = _tese(db)
    ch.abrir(db, t, "QUEDA", "caiu 20%"); db.flush()
    ch.abrir(db, t, "QUEDA", "caiu 25%"); ch.abrir(db, t, "RSI", "RSI 71"); db.commit()
    assert [c.motivo for c in db.query(TeseChamada).order_by(TeseChamada.id)] == ["caiu 25%", "RSI 71"]


def test_manter_responde_todas_e_nao_mexe_na_tese(db, api):
    t = _tese(db)
    ch.abrir(db, t, "QUEDA", "a"); ch.abrir(db, t, "RSI", "b"); db.commit()
    r = _responder(api, t, "MANTER")
    assert r.status_code == 200 and {c["estado"] for c in r.json()["chamadas"]} == {"RESPONDIDA"}
    assert t.status == "ATIVA" and t.data_atualizacao is None


@pytest.mark.parametrize("corpo", [
    {"resposta": "AJUSTAR"}, {"resposta": "ENCERRAR", "comentario": "  "}, {"resposta": "ADIAR"},
    {"resposta": "ADIAR", "adiar_ate": "2020-01-01"}, {"resposta": "VENDER"},
])
def test_resposta_incompleta_e_recusada_sem_mudar_nada(db, api, corpo):
    t = _tese(db)
    ch.abrir(db, t, "QUEDA", "a"); db.commit()
    assert _responder(api, t, **corpo).status_code == 422
    assert t.status == "ATIVA" and db.query(TeseChamada).one().estado == "ABERTA"


def test_encerrar_guarda_a_licao_e_nao_aceita_nova_resposta(db, api):
    t = _tese(db)
    assert _responder(api, t, "ENCERRAR", comentario="Comprei depois da alta").status_code == 200
    assert (t.status, t.observacao_encerramento) == ("ENCERRADA", "Comprei depois da alta")
    assert db.query(TeseChamada).one().origem == "USUARIO"  # sem chamada, por iniciativa própria
    assert _responder(api, t, "MANTER").status_code == 409


def test_adiada_volta_na_data_com_um_aviso(db, api):
    t = _tese(db)
    ch.abrir(db, t, "QUEDA", "caiu 20%"); ch.abrir(db, t, "RSI", "RSI 71"); db.commit()
    volta = date.today() + timedelta(days=10)
    assert _responder(api, t, "ADIAR", adiar_ate=str(volta)).status_code == 200
    assert ch.reabrir_vencidas(db, _emitir, volta - timedelta(days=1)) == 0
    assert ch.reabrir_vencidas(db, _emitir, volta) == 1
    db.commit()
    assert ch.reabrir_vencidas(db, _emitir, volta) == 0
    assert {c.estado for c in db.query(TeseChamada)} == {"ABERTA"} and db.query(ObservacaoFeed).count() == 1


def test_posicao_zerada_chama_uma_vez(db):
    t = _tese(db)
    _tese(db, "PRIO3")  # nunca teve posição
    n = [ch.chamar_posicoes_zeradas(db, _emitir, p) or db.commit() for p in ({"POMO4"}, {"POMO4"}, set(), set())]
    assert [x or 0 for x in n] == [0, 0, 1, 0]
    assert db.query(TeseChamada).one().tese_id == t.id


def test_queda_desde_a_compra_abre_chamada_so_com_tese(db):
    t = _tese(db)
    pos = {k: SimpleNamespace(custo_medio=10.0) for k in ("POMO4", "WEGE3")}
    for p in (9.0, 4.0):
        varrer_quedas(db, pos, {k: {"preco": p, "anterior": p, "data": AGORA.date()} for k in pos}, _emitir, AGORA)
        db.commit()
    c = db.query(TeseChamada).one()
    assert (c.tese_id, c.origem) == (t.id, "QUEDA")
    obs = {o["ativo"]: o["tese_id"] for o in sala_de_comando._build_observacoes(db)}
    assert obs == {"POMO4": t.id, "WEGE3": None}
    assert sala_de_comando._build_teses(db)[0]["espera_resposta"] is True


@pytest.mark.parametrize("bloco, chama", [("SWING_TRADE", 1), ("GROWTH", 0)])
def test_rsi_70_chama_so_no_swing(db, bloco, chama):
    _tese(db, bloco=bloco)
    dados = {"POMO4": {"closes": [71.0] * 60, "preco": 9.0, "data": AGORA.date(), "via": None}}
    with patch.object(ar, "_baixar_fechamentos", return_value=dados), patch.object(ar, "_rsi", side_effect=lambda c: [c[-1]]):
        ar.varrer_rsi(db, {"POMO4": SimpleNamespace(custo_medio=9.0)}, _emitir, agora=AGORA)
    db.commit()
    assert db.query(TeseChamada).count() == chama and db.query(ObservacaoFeed).count() == 1


def test_tese_nasce_so_com_ativo_e_estrategia(db, api):
    r = api.post("/teses", json={"ticker": "wege3", "bloco_ips": "GROWTH"})
    assert r.status_code == 201 and r.json()["ticker"] == "WEGE3"
