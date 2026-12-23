"""tests/test_avisos_queda.py — Avisos de queda no dia e desde a compra."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.db.models import Base, ObservacaoFeed, Tese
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


def _rodar(db, precos, custo=10.0, anterior=None, agora=AGORA, data=None):
    """precos: {ticker: preço}. Sem `anterior`, o dia fica estável."""
    pos = {t: SimpleNamespace(qtd=100, custo_medio=custo) for t in precos}
    dados = {t: {"preco": p, "anterior": anterior or p, "data": data or agora.date()} for t, p in precos.items()}
    n = varrer_quedas(db, pos, dados, _emitir, agora)
    db.commit()
    return n


def _tese(db, bloco, ticker="POMO4"):
    db.add(Tese(ticker=ticker, racional="x", data_criacao=AGORA.date(), status="ATIVA", bloco_ips=bloco))
    db.commit()


def _textos(db):
    return [o.conteudo for o in db.query(ObservacaoFeed).order_by(ObservacaoFeed.id)]


@pytest.mark.parametrize("preco, avisa", [(9.01, 0), (9.0, 1), (7.0, 1)])
def test_queda_no_dia_a_partir_de_10(db, preco, avisa):
    assert _rodar(db, {"POMO4": preco}, anterior=10.0) == avisa


def test_queda_no_dia_avisa_uma_vez_por_dia(db):
    assert [_rodar(db, {"POMO4": p}, anterior=10.0) for p in (8.9, 8.5, 9.5, 8.8)] == [1, 0, 0, 0]
    assert _rodar(db, {"POMO4": 8.0}, anterior=9.0, agora=AGORA + timedelta(days=1)) == 1


def test_queda_geral_sai_num_aviso_so_do_maior_para_o_menor(db):
    assert _rodar(db, {"POMO4": 8.5, "ITUB3": 8.9, "WEGE3": 8.0}, anterior=10.0) == 1
    t = _textos(db)[0]
    assert t.startswith("3 ativos") and t.index("WEGE3") < t.index("POMO4") < t.index("ITUB3")
    # quem já entrou na lista não se repete na rodada seguinte
    assert _rodar(db, {"POMO4": 8.0, "ITUB3": 8.0, "WEGE3": 8.0}, anterior=10.0) == 0


def test_sem_negocio_hoje_nao_avisa(db):
    assert _rodar(db, {"POMO4": 5.0}, anterior=10.0, data=AGORA.date() - timedelta(days=1)) == 0


@pytest.mark.parametrize("bloco, antes, depois", [("SWING_TRADE", 8.1, 8.0), ("GROWTH", 5.1, 5.0), (None, 5.1, 5.0)])
def test_limite_desde_a_compra_segue_a_estrategia(db, bloco, antes, depois):
    if bloco:
        _tese(db, bloco)
    assert _rodar(db, {"POMO4": antes}) == 0
    assert _rodar(db, {"POMO4": depois}) == 1
    t = _textos(db)[0]
    assert ("20%" if bloco == "SWING_TRADE" else "50%") in t
    assert ("sem tese registrada" in t) == (bloco is None)


def test_quem_ja_estava_abaixo_so_avisa_se_recuperar_e_cruzar_de_novo(db):
    assert [_rodar(db, {"S2GM34": p}) for p in (2.3, 2.0, 5.4, 4.9, 5.6, 4.9)] == [0, 0, 0, 0, 0, 1]


def test_primeira_leitura_perto_do_limite_nao_perde_o_cruzamento(db):
    assert [_rodar(db, {"POMO4": p}) for p in (5.2, 4.9)] == [0, 1]


def test_posicao_sem_custo_medio_nao_quebra(db):
    assert _rodar(db, {"POMO4": 5.0}, custo=None) == 0
