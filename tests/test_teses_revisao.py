"""tests/test_teses_revisao.py — Revisão das teses depois do balanço."""
import json
from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.api.routers import sala_de_comando, teses
from carteira_clean_web.backend.db.models import (
    Base, IndicadorCVM, Investigacao, ObservacaoFeed, Tese, TeseChamada, TeseCriterio, TesePergunta, TeseRevisao,
)
from carteira_clean_web.backend.engine import teses_chamadas as ch, teses_revisao as tr

AGORA = datetime(2026, 12, 24, 22)
T3, T2, T3_25 = date(2026, 9, 30), date(2026, 6, 30), date(2025, 9, 30)


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e)()
    yield s
    s.close()


def _tese(db, ticker="PRIO3", criada=date(2026, 11, 10)):
    t = Tese(ticker=ticker, racional="Geração de caixa", data_criacao=criada, status="ATIVA", bloco_ips="SWING_TRADE")
    db.add(t); db.commit()
    return t


def _ind(db, ticker="PRIO3", **k):
    """_ind(DIV_LIQ_EBITDA=(ano antes, agora))"""
    for nome, valores in k.items():
        for p, v in zip((T3_25, T3), valores):
            db.add(IndicadorCVM(ticker=ticker, periodo=p, indicador=nome, valor=v, calculado_em=AGORA))
    db.commit()


def _conteudo(db):
    return json.loads(db.query(TeseRevisao).order_by(TeseRevisao.id.desc()).first().conteudo_json)


def test_revisao_compara_com_um_ano_antes_e_abre_chamada_sem_aviso(db):
    t = _tese(db)
    _ind(db, DIV_LIQ_EBITDA=(2.29, 1.11), MARGEM_EBITDA=(54.5, 54.7), MARGEM_LIQUIDA=(70.2, 23.5))
    assert tr.rodar(db, {"PRIO3": -3.44}, AGORA) == 1
    c = _conteudo(db)
    assert [(i["nome"], i["ano_antes"], i["agora"], i["rumo"]) for i in c["indicadores"]] == [
        ("Dívida líquida / EBITDA", "2,29x", "1,11x", "MELHOROU"), ("Margem EBITDA", "54,5%", "54,7%", "ESTAVEL"),
        ("Margem líquida", "70,2%", "23,5%", "PIOROU")]
    assert c["frase"] == "1 indicador melhorou e 1 piorou em um ano." and c["resultado_posicao"] == -3.4
    ab = db.query(TeseChamada).one()
    assert (ab.origem, ab.estado, ab.tese_id) == ("REVISAO", "ABERTA", t.id) and ab.motivo.startswith("Revisão do 3T26:")
    assert db.query(ObservacaoFeed).count() == 0
    assert tr.rodar(db, {}, AGORA) == 0  # uma por balanço


@pytest.mark.parametrize("criada,gera", [(date(2026, 11, 10), 1), (date(2026, 11, 14), 0), (date(2026, 12, 14), 0)])
def test_tese_escrita_depois_do_balanco_espera_o_proximo(db, criada, gera):
    _tese(db, criada=criada); _ind(db, ROE=(20, 21))
    assert tr.rodar(db, {}, AGORA) == gera


def test_balanco_velho_nao_vira_revisao_nova(db):
    _tese(db, criada=date(2026, 1, 1)); _ind(db, ROE=(20, 21))
    n = tr.rodar(db, {}, datetime(2027, 6, 1))
    assert n == 1 and db.query(TeseRevisao).one().rotulo == "06/2027" and _conteudo(db)["indicadores"] == []


def test_ativo_sem_balanco_e_revisto_a_cada_noventa_dias(db):
    _tese(db, "BURA39", date(2026, 9, 1))
    assert tr.rodar(db, {}, AGORA) == 1 and "sem balanço" in _conteudo(db)["frase"]
    assert tr.rodar(db, {}, AGORA + timedelta(days=40)) == 0 and tr.rodar(db, {}, AGORA + timedelta(days=91)) == 1


def test_seguradora_usa_divida_bruta_e_basileia_nao_tem_lado(db):
    _tese(db); _ind(db, DIV_BRUTA_EBITDA=(3.35, 2.10), BASILEIA=(16.4, 15.4))
    tr.rodar(db, {}, AGORA)
    assert [(i["nome"], i["rumo"]) for i in _conteudo(db)["indicadores"]] == [("Dívida bruta / EBITDA", "MELHOROU"), ("Índice de Basileia", None)]
    _ind(db, DIV_LIQ_EBITDA=(1.0, 1.0))
    assert "Dívida bruta / EBITDA" not in {i["nome"] for i in tr._indicadores(tr._series(db, "PRIO3"), T3)}


def test_junta_criterios_leituras_perguntas_e_a_ultima_resposta(db):
    t = _tese(db); _ind(db, ROE=(20, 20.1))
    ch.responder(db, t, "MANTER", "esperar o Brent", None)
    db.add_all([
        TeseCriterio(tese_id=t.id, descricao="Dívida até 2x", estado="ATIVO", origem="usuario", situacao="ACIONADO", indicador="DIV_LIQ_EBITDA",
                     regra="MAX", limite=2, periodos=1, valor_atual=2.4, criado_em=AGORA),
        TeseCriterio(tese_id=t.id, descricao="Proposta", estado="PROPOSTO", origem="maestro", situacao="OK", periodos=1, criado_em=AGORA),
        *(Investigacao(tese_id=t.id, chave=str(i), titulo=f"doc {i}", resultado=r, resumo="r", criado_em=AGORA - timedelta(days=d))
          for i, (r, d) in enumerate([("SEM_EFEITO", 1), ("REFORCA", 1), ("CHAMADA", 5), ("ERRO", 1), ("REFORCA", 300)])),
        TesePergunta(tese_id=t.id, pergunta="E a dívida?", criado_em=AGORA), TesePergunta(tese_id=t.id, pergunta="velha", estado="DISPENSADA", criado_em=AGORA)])
    db.commit()
    tr.rodar(db, {}, AGORA)
    c = _conteudo(db)
    assert c["frase"] == "Indicadores estáveis em um ano; 1 critério acionado."
    assert c["criterios"] == [{"descricao": "Dívida até 2x", "situacao": "ACIONADO", "valor": "2,40x"}] and c["criterios_propostos"] == 1
    assert c["lidos"] == 3 and [l["resultado"] for l in c["leituras"]] == ["CHAMADA", "REFORCA"]
    assert c["perguntas"] == ["E a dívida?"] and c["ultima_resposta"]["comentario"] == "esperar o Brent" and c["resultado_posicao"] is None


def test_aparece_na_sala_e_some_ao_responder_mas_volta_se_adiar(db):
    t = _tese(db); _ind(db, ROE=(20, 21)); tr.rodar(db, {}, AGORA); db.commit()
    app = FastAPI(); app.include_router(teses.router); app.dependency_overrides[get_db] = lambda: db
    api = TestClient(app)
    r, = tr.pendentes(db)
    assert (r["ticker"], r["rotulo"], r["racional"]) == ("PRIO3", "3T26", "Geração de caixa")
    ate = date.today() + timedelta(days=5)
    assert api.post(f"/teses/{t.id}/responder", json={"resposta": "ADIAR", "adiar_ate": str(ate)}).status_code == 200
    assert tr.pendentes(db) == []
    ch.reabrir_vencidas(db, lambda *a, **k: None, ate)
    assert len(tr.pendentes(db)) == 1
    api.post(f"/teses/{t.id}/responder", json={"resposta": "MANTER"})
    assert tr.pendentes(db) == [] and [x["rotulo"] for x in api.get(f"/teses/{t.id}/revisoes").json()] == ["3T26"]


@pytest.mark.parametrize("rumos,frase", [
    (["PIOROU"], "1 indicador piorou em um ano."), (["PIOROU", "PIOROU"], "2 indicadores pioraram em um ano."),
    (["MELHOROU", "PIOROU", "PIOROU"], "1 indicador melhorou e 2 pioraram em um ano."), ([None, "ESTAVEL"], "Indicadores estáveis em um ano."),
    ([], "Ativo sem balanço para comparar.")])
def test_frase_sempre_diz_do_que_fala(rumos, frase):
    assert tr._frase([{"rumo": r} for r in rumos], []) == frase
