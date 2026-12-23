"""tests/test_avisos_rsi.py — Avisos de RSI 30/70 e de preço-alvo da watchlist."""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.db.models import Base, Fundamento, IndicadorCVM, ObservacaoFeed, Tese, WatchlistItem
from carteira_clean_web.backend.engine import avisos_rsi as ar
from carteira_clean_web.backend.engine.varredura_feed import _emitir

AGORA = datetime(2026, 12, 22, 15, 20)
POS = {"POMO4": SimpleNamespace(qtd=500, custo_medio=10.0)}


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e)()
    yield s
    s.close()


def _rodar(db, rsis, posicoes=POS, preco=9.0, dia=AGORA):
    """Uma rodada com o RSI dado por ticker."""
    dados = {t: {"closes": [float(v)] * 60, "preco": preco, "data": AGORA.date(), "via": None} for t, v in rsis.items()}
    with patch.object(ar, "_baixar_fechamentos", return_value=dados), \
         patch.object(ar, "_rsi", side_effect=lambda closes: [closes[-1]]):
        n = ar.varrer_rsi(db, posicoes, _emitir, agora=dia)
    db.commit()
    return n


def _watch(db, ticker="RDOR3", alvo=5.0):
    db.add(WatchlistItem(ticker=ticker, preco_alvo=alvo, ativo=1))
    db.commit()


def test_carteira_avisa_nos_dois_sentidos(db):
    assert _rodar(db, {"POMO4": 30.0})["RSI"] == 1
    assert _rodar(db, {"POMO4": 70.0})["RSI"] == 1
    textos = [o.conteudo for o in db.query(ObservacaoFeed).order_by(ObservacaoFeed.id)]
    assert "zona de entrada" in textos[0] and "zona de saída" in textos[1]


def test_watchlist_avisa_so_no_30(db):
    _watch(db)
    assert _rodar(db, {"RDOR3": 75.0}, posicoes={})["RSI"] == 0
    assert _rodar(db, {"RDOR3": 29.0}, posicoes={})["RSI"] == 1


def test_um_aviso_por_cruzamento_e_so_rearma_quando_se_afasta(db):
    avisos = [_rodar(db, {"POMO4": r})["RSI"] for r in (29, 28, 31, 29, 34.9, 29, 36, 29)]
    assert avisos == [1, 0, 0, 0, 0, 0, 0, 1]


def test_entre_30_e_70_nao_avisa(db):
    assert _rodar(db, {"POMO4": 30.1})["RSI"] == 0
    assert _rodar(db, {"POMO4": 69.9})["RSI"] == 0


def test_candle_de_outro_dia_nao_gera_aviso(db):
    assert _rodar(db, {"POMO4": 20}, dia=datetime(2026, 12, 23, 15, 20))["RSI"] == 0


def test_texto_traz_fundamentos_tese_e_resultado(db):
    for ind, v in (("DIV_LIQ_EBITDA", 1.4), ("MARGEM_EBITDA", 22.4)):
        db.add(Fundamento(ticker="POMO4", indicador=ind, valor=v, fonte="t",
                          data_referencia=AGORA.date(), fetched_at=AGORA))
    db.add(Tese(ticker="POMO4", racional="x", data_criacao=AGORA.date(), status="ATIVA"))
    db.commit()
    _rodar(db, {"POMO4": 29})
    t = db.query(ObservacaoFeed).one().conteudo
    for trecho in ("dívida líq./EBITDA 1,4x", "margem EBITDA 22,4%", "tese ativa", "sua posição -10,0%", "15 min"):
        assert trecho in t


@pytest.mark.parametrize("divida, avisa", [(2.9, 1), (3.0, 1), (3.1, 0), (None, 1)])
def test_divida_acima_de_3x_nao_avisa_a_entrada_mas_avisa_a_saida(db, divida, avisa):
    if divida is not None:
        db.add(IndicadorCVM(ticker="POMO4", periodo=AGORA.date(), indicador="DIV_LIQ_EBITDA",
                            valor=divida, calculado_em=AGORA))
        db.commit()
    assert _rodar(db, {"POMO4": 29})["RSI"] == avisa
    assert _rodar(db, {"POMO4": 71})["RSI"] == 1


@pytest.mark.parametrize("margem, avisa", [(5.0, 1), (4.9, 0), (-29.0, 0)])
def test_margem_abaixo_de_5_nao_avisa_a_entrada_mas_avisa_a_saida(db, margem, avisa):
    # EBITDA negativo: a dívida/EBITDA fica vazia e quem barra é a margem
    db.add_all([
        IndicadorCVM(ticker="POMO4", periodo=AGORA.date(), indicador="MARGEM_EBITDA", valor=margem, calculado_em=AGORA),
        IndicadorCVM(ticker="POMO4", periodo=AGORA.date(), indicador="DIV_LIQ_EBITDA", valor=None, calculado_em=AGORA),
    ])
    db.commit()
    assert _rodar(db, {"POMO4": 29})["RSI"] == avisa
    assert _rodar(db, {"POMO4": 71})["RSI"] == 1


def test_preco_alvo_avisa_uma_vez_e_rearma(db):
    _watch(db, alvo=5.0)
    avisos = [_rodar(db, {"RDOR3": 50}, posicoes={}, preco=p)["ALVO"] for p in (5.5, 5.0, 4.8, 5.1, 4.9, 5.2, 5.0)]
    assert avisos == [0, 1, 0, 0, 0, 0, 1]


def test_bdr_de_fundo_com_historico_curto_usa_o_fundo_original():
    idx = pd.bdate_range(end="2026-12-22", periods=80)
    df = pd.DataFrame({"URA": range(100, 180), "BRL=X": 5.0}, index=idx, dtype=float)
    df["BURA39.SA"] = pd.Series([28.0] * 15, index=idx[-15:])
    df["NOVO3.SA"] = pd.Series([10.0] * 15, index=idx[-15:])
    with patch("yfinance.download", return_value={"Close": df}):
        out = ar._baixar_fechamentos(["BURA39", "NOVO3"])
    assert set(out) == {"BURA39"}  # sem original e sem histórico: não inventa RSI
    assert out["BURA39"]["via"] == "URA" and out["BURA39"]["preco"] == 28.0
    assert out["BURA39"]["closes"][-1] == 179 * 5


# ─── RSI na tese de swing e fundamentos oficiais ────────────────────────────

def test_tese_de_swing_mostra_a_leitura_e_a_zona(db):
    t = Tese(ticker="POMO4", racional="x", data_criacao=AGORA.date(), status="ATIVA", bloco_ips="SWING_TRADE")
    db.add(t); db.commit()
    assert ar.regra_swing(db, t)["rsi"] is None  # ainda sem leitura
    for rsi, zona in ((28.0, "ENTRADA"), (50.0, "ESPERA"), (72.0, "SAIDA")):
        _rodar(db, {"POMO4": rsi})
        r = ar.regra_swing(db, t)
        assert (r["rsi"], r["zona"], r["hora"]) == (rsi, zona, "15:20")
    ultimo = db.query(ObservacaoFeed).order_by(ObservacaoFeed.id.desc()).first().conteudo
    assert "avaliar a saída" in ultimo
    t.bloco_ips = "GROWTH"
    assert ar.regra_swing(db, t) is None


def test_aviso_usa_o_balanco_oficial_e_nao_o_yahoo(db):
    db.add_all([
        Fundamento(ticker="POMO4", indicador="DIV_LIQ_EBITDA", valor=4.0, fetched_at=AGORA, data_referencia=AGORA.date()),
        IndicadorCVM(ticker="POMO4", periodo=AGORA.date(), indicador="DIV_LIQ_EBITDA", valor=1.3, calculado_em=AGORA),
    ])
    db.commit()
    _rodar(db, {"POMO4": 28.0})
    texto = db.query(ObservacaoFeed).one().conteudo
    assert "1,3x" in texto and "4,0x" not in texto
