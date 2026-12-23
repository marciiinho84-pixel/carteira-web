"""tests/test_gasto_ia.py — Registro do gasto com IA e teto mensal."""
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.db.models import Base, MacroIndicador, ObservacaoFeed, UsoIA
from carteira_clean_web.backend.engine import gasto_ia as g


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    fabrica = sessionmaker(bind=e)
    with patch.object(g._sessao, "get_session", side_effect=fabrica):
        s = fabrica()
        s.add(MacroIndicador(indicador="USD_BRL", data_referencia=date(2026, 12, 22), valor=5.0, fetched_at=datetime.utcnow()))
        s.commit()
        yield s
        s.close()


def _uso(entrada=0, saida=0, lido=0, escrito=0):
    return SimpleNamespace(input_tokens=entrada, output_tokens=saida,
                           cache_read_input_tokens=lido, cache_creation_input_tokens=escrito)


def _gasto(db, brl, quando=None, origem="maestro"):
    db.add(UsoIA(criado_em=quando or datetime.utcnow(), origem=origem, modelo="m", tokens_entrada=1,
                 tokens_saida=1, custo_usd=brl / 5, custo_brl=brl))
    db.commit()


@pytest.mark.parametrize("modelo, usd", [
    ("claude-opus-4-8", 30.0), ("claude-sonnet-4-6", 18.0), ("claude-haiku-4-5-20251001", 6.0), ("modelo-novo", 30.0),
])
def test_custo_por_modelo(modelo, usd):
    assert g.custo_usd(modelo, _uso(1_000_000, 1_000_000)) == pytest.approx(usd)


def test_cache_tem_preco_proprio():
    assert g.custo_usd("claude-sonnet-4-6", _uso(lido=1_000_000, escrito=1_000_000)) == pytest.approx(0.30 + 3.75)


def test_registra_em_reais_pela_ptax(db):
    g.registrar("maestro", "claude-opus-4-8", _uso(100_000, 10_000))
    u = db.query(UsoIA).one()
    assert (u.custo_usd, u.custo_brl) == (pytest.approx(0.75), pytest.approx(3.75))


def test_falha_no_registro_nao_derruba_a_resposta():
    with patch.object(g._sessao, "get_session", side_effect=RuntimeError("banco fora")):
        g.registrar("maestro", "claude-opus-4-8", _uso(1, 1))


def test_avisa_uma_vez_em_80_e_uma_em_100(db):
    um = _uso(entrada=1_000_000)  # R$ 25 por chamada
    avisos = []
    for _ in range(8):
        g.registrar("maestro", "claude-opus-4-8", um)
        avisos.append(db.query(ObservacaoFeed).count())
    assert avisos == [0, 0, 0, 0, 1, 2, 2, 2]  # 125 passa de 120; 150 chega ao teto
    assert "análises automáticas param" in db.query(ObservacaoFeed).order_by(ObservacaoFeed.id.desc()).first().conteudo


def test_chamada_que_cruza_os_dois_limites_gera_um_aviso(db):
    g.registrar("maestro", "claude-opus-4-8", _uso(entrada=8_000_000))
    assert db.query(ObservacaoFeed).count() == 1


def test_teto_zera_na_virada_do_mes_de_brasilia(db):
    _gasto(db, 200.0, datetime(2027, 1, 1, 2, 0))  # 23h de 31/12 em Brasília
    assert g.gasto_do_mes(db, datetime(2027, 1, 1, 2, 30)) == 200.0
    assert g.gasto_do_mes(db, datetime(2027, 1, 1, 3, 30)) == 0


def test_teto_atingido(db):
    _gasto(db, 149.99)
    assert not g.teto_atingido(db)
    _gasto(db, 0.01)
    assert g.teto_atingido(db)


def test_resumo_por_mes_e_origem(db):
    _gasto(db, 10.0, datetime(2026, 11, 10))
    _gasto(db, 100.0, datetime(2026, 12, 10))
    _gasto(db, 25.0, datetime(2026, 12, 11), "importacao")
    r = g.resumo(db, datetime(2026, 12, 23))
    assert (r["total_mes"], r["pct_teto"], r["situacao"]) == (125.0, 83.3, "ATENCAO")
    assert [(m["mes"], m["total"]) for m in r["meses"]] == [("2026-12", 125.0), ("2026-11", 10.0)]
    assert [o["nome"] for o in r["meses"][0]["origens"]] == ["Conversas com o Maestro", "Leitura de extratos e notas"]


def test_resumo_sem_uso_mostra_o_mes_zerado(db):
    r = g.resumo(db, datetime(2026, 12, 23))
    assert r["desde"] is None and [(m["mes"], m["total"]) for m in r["meses"]] == [("2026-12", 0)]


def test_extracao_truncada_tambem_conta(db):
    from carteira_clean_web.backend.engine.importacao import claude_client as c
    resp = SimpleNamespace(usage=_uso(1000, 16000), stop_reason="max_tokens", content=[])
    cliente = SimpleNamespace(messages=SimpleNamespace(create=lambda **k: resp))
    with patch.object(c, "_get_client", return_value=cliente), pytest.raises(ValueError):
        c.chamar_claude_com_pdf(b"x", "s", "u")
    assert db.query(UsoIA).one().origem == "importacao"
