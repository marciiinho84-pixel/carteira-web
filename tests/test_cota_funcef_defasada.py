"""
tests/test_cota_funcef_defasada.py — Cota de fundo de pensão com mais de 60 dias.

Bug original: o preço manual só valia por 60 dias. A FUNCEF publica a cota do
mês M no início de M+2, então todo fim de mês a cota mais recente disponível
passava de 60 dias e a posição (≈ R$ 1,3 mi) caía para o custo médio — queda
falsa de ~R$ 100 mil no patrimônio e no TWR total (30/11/2026: cota de 30/09,
61 dias).

Correção: família "Fundo de Pensão" usa a última cota conhecida sem limite
(lookback_preco_manual) e validar_cotas_defasadas avisa quando passa de 60 dias.
Demais famílias continuam com o limite de 60 dias.

Rodar:
    pytest tests/test_cota_funcef_defasada.py -v
"""

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from carteira_clean_web.backend.engine.posicoes import Posicao
from carteira_clean_web.backend.engine.twr import calc_evolucao_diaria
from carteira_clean_web.backend.engine.utils import preco_em, lookback_preco_manual
from carteira_clean_web.backend.engine.validacao import validar_cotas_defasadas
from carteira_clean_web.backend.engine.valorizacao import determinar_preco_atual

D0 = date(2026, 1, 2)
COTA_SET = date(2026, 9, 30)
SEX_27_NOV = date(2026, 11, 27)   # 58 dias depois da cota
SEG_30_NOV = date(2026, 11, 30)   # 61 dias depois da cota

ATIVOS = {
    "FUNCEF": {"familia": "Fundo de Pensão", "composite": "FUNCEF"},
    "FUNDO X": {"familia": "Fundo CP", "composite": "Gerida"},
}


def _saldo_inicial(tkr, qtd, cota):
    return {"data": D0, "ativo": tkr, "tipo": "SALDO_INICIAL",
            "qtd": qtd, "preco": cota, "valor": qtd * cota, "obs": "", "linha": 1}


def _linha(df, d):
    return df[df["data"] == d].iloc[0]


# ── Regra de janela ─────────────────────────────────────────────────────────

def test_preco_em_sem_limite():
    serie = {COTA_SET: 6.69}
    assert preco_em(serie, SEG_30_NOV, max_lookback_dias=60) is None
    assert preco_em(serie, SEG_30_NOV, max_lookback_dias=None) == 6.69


def test_lookback_por_familia():
    assert lookback_preco_manual("Fundo de Pensão") is None
    assert lookback_preco_manual("Fundo CP") == 60
    assert lookback_preco_manual("") == 60


def test_preco_atual_funcef_usa_ultima_cota():
    precos = {"FUNCEF": {COTA_SET: 6.69}, "FUNDO X": {COTA_SET: 2.0}}
    assert determinar_preco_atual("FUNCEF", "Fundo de Pensão", {}, precos, SEG_30_NOV) == 6.69
    # Outras famílias mantêm o limite de 60 dias
    assert determinar_preco_atual("FUNDO X", "Fundo CP", {}, precos, SEG_30_NOV) is None


# ── Evolução diária ─────────────────────────────────────────────────────────

def test_funcef_nao_cai_para_custo_apos_60_dias():
    eventos = [_saldo_inicial("FUNCEF", 1000, 6.0)]
    precos = {"FUNCEF": {D0: 6.0, COTA_SET: 6.69}}
    df = calc_evolucao_diaria(eventos, ATIVOS, {}, precos, SEG_30_NOV)

    assert abs(_linha(df, SEX_27_NOV)["patrimonio_funcef"] - 6690.0) < 0.01
    assert abs(_linha(df, SEG_30_NOV)["patrimonio_funcef"] - 6690.0) < 0.01, (
        "Cota de 30/09 com 61 dias deveria continuar valendo (não o custo de 6000)"
    )


def test_outras_familias_mantem_limite_de_60_dias():
    eventos = [_saldo_inicial("FUNDO X", 1000, 1.0)]
    precos = {"FUNDO X": {D0: 1.0, COTA_SET: 2.0}}
    df = calc_evolucao_diaria(eventos, ATIVOS, {}, precos, SEG_30_NOV)

    assert abs(_linha(df, SEX_27_NOV)["patrimonio_gerida"] - 2000.0) < 0.01
    assert abs(_linha(df, SEG_30_NOV)["patrimonio_gerida"] - 1000.0) < 0.01  # custo


# ── Alerta de cota defasada ─────────────────────────────────────────────────

def _posicao(qtd):
    p = Posicao()
    p.qtd = qtd
    p.custo_total = qtd * 6.0
    return p


def test_alerta_quando_cota_passa_de_60_dias():
    precos = {"FUNCEF": {COTA_SET: 6.69}}
    alertas = validar_cotas_defasadas({"FUNCEF": _posicao(1000)}, ATIVOS, precos, SEG_30_NOV)
    assert len(alertas) == 1
    nivel, ativo, msg = alertas[0]
    assert (nivel, ativo) == ("AVISO", "FUNCEF")
    assert "30/09/2026" in msg and "61 dias" in msg


def test_sem_alerta_dentro_de_60_dias_ou_sem_posicao():
    precos = {"FUNCEF": {COTA_SET: 6.69}}
    assert validar_cotas_defasadas({"FUNCEF": _posicao(1000)}, ATIVOS, precos, SEX_27_NOV) == []
    assert validar_cotas_defasadas({"FUNCEF": _posicao(0)}, ATIVOS, precos, SEG_30_NOV) == []
    # Outras famílias não geram este alerta
    precos_x = {"FUNDO X": {COTA_SET: 2.0}}
    assert validar_cotas_defasadas({"FUNDO X": _posicao(1000)}, ATIVOS, precos_x, SEG_30_NOV) == []
