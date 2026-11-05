"""
tests/test_datas_fim_de_semana.py — Eventos/cotas datados em fim de semana.

Bug original: a série diária só tem dias úteis e um evento de sábado/domingo
era empurrado para o PRÓXIMO dia útil. A contribuição FUNCEF de sáb 31/10/2026
aparecia em seg 02/11 (outubro fechava sem ela). Pior: calc_twr_e_benchmarks
procurava o fluxo pela data original (31/10), que não existe na série — o
aporte não era reconhecido como fluxo e entrava no TWR total como rendimento.

Correção: dia_util_ancora — fim de semana conta no dia útil anterior do mesmo
mês (ou no próximo, se não houver), aplicado igualmente a eventos, aportes
inferidos, fluxos do TWR e cotas manuais.

Rodar:
    pytest tests/test_datas_fim_de_semana.py -v
"""

import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from carteira_clean_web.backend.engine.twr import calc_evolucao_diaria, calc_twr_e_benchmarks
from carteira_clean_web.backend.engine.utils import dia_util_ancora

D0 = date(2026, 1, 2)          # sexta — DATA_INICIO
SEX_30_OUT = date(2026, 10, 30)
SAB_31_OUT = date(2026, 10, 31)
SEG_02_NOV = date(2026, 11, 2)
D_FIM = date(2026, 11, 3)

ATIVOS = {"FUNCEF": {"familia": "Fundo de Pensão", "composite": "FUNCEF"}}

DIAS_UTEIS = {d.date() for d in pd.bdate_range(D0, D_FIM)}


def _cota_constante(valor: float) -> dict:
    """Cota em todo dia útil da janela — isola o efeito do fluxo."""
    return {"FUNCEF": {d: valor for d in DIAS_UTEIS}}


def _saldo_inicial(qtd: float, cota: float) -> dict:
    return {"data": D0, "ativo": "FUNCEF", "tipo": "SALDO_INICIAL",
            "qtd": qtd, "preco": cota, "valor": qtd * cota, "obs": "", "linha": 1}


def _linha(df, d):
    return df[df["data"] == d].iloc[0]


# ── dia_util_ancora ─────────────────────────────────────────────────────────

def test_ancora_fim_de_semana_volta_para_dia_util_do_mesmo_mes():
    assert dia_util_ancora(SAB_31_OUT, DIAS_UTEIS) == SEX_30_OUT
    assert dia_util_ancora(date(2026, 5, 31), DIAS_UTEIS) == date(2026, 5, 29)  # domingo


def test_ancora_inicio_de_mes_sem_dia_util_anterior_avanca():
    # sáb 01/08 e dom 02/08: voltar cairia em julho → vai para seg 03/08
    assert dia_util_ancora(date(2026, 8, 1), DIAS_UTEIS) == date(2026, 8, 3)
    assert dia_util_ancora(date(2026, 8, 2), DIAS_UTEIS) == date(2026, 8, 3)


def test_ancora_dia_util_fica_intacto():
    assert dia_util_ancora(SEX_30_OUT, DIAS_UTEIS) == SEX_30_OUT


# ── Contribuição de sábado fica no mês certo ────────────────────────────────

def test_contribuicao_sabado_conta_na_sexta_anterior():
    eventos = [
        _saldo_inicial(1000, 6.0),
        {"data": SAB_31_OUT, "ativo": "FUNCEF", "tipo": "CONTRIBUICAO",
         "qtd": 100, "preco": 6.0, "valor": 600.0, "obs": "", "linha": 2},
    ]
    df = calc_evolucao_diaria(eventos, ATIVOS, {}, _cota_constante(6.0), D_FIM)

    assert abs(_linha(df, date(2026, 10, 29))["patrimonio_funcef"] - 6000.0) < 0.01
    assert abs(_linha(df, SEX_30_OUT)["patrimonio_funcef"] - 6600.0) < 0.01, (
        "Contribuição de sáb 31/10 deveria fechar outubro (sex 30/10)"
    )


def test_contribuicao_sabado_e_fluxo_nao_rendimento_no_twr():
    eventos = [
        _saldo_inicial(1000, 6.0),
        {"data": SAB_31_OUT, "ativo": "FUNCEF", "tipo": "CONTRIBUICAO",
         "qtd": 100, "preco": 6.0, "valor": 600.0, "obs": "", "linha": 2},
    ]
    df = calc_evolucao_diaria(eventos, ATIVOS, {}, _cota_constante(6.0), D_FIM)
    df = calc_twr_e_benchmarks(df, eventos, [], ATIVOS)

    # Cota constante → retorno zero; a contribuição é só fluxo.
    for d in (SEX_30_OUT, SEG_02_NOV, D_FIM):
        assert abs(_linha(df, d)["twr_total"]) < 1e-9, (
            f"TWR total em {d} = {_linha(df, d)['twr_total']:.4%} — "
            "contribuição de fim de semana virou rendimento"
        )


# ── Cota manual datada em fim de semana ─────────────────────────────────────

def test_cota_de_domingo_vale_na_sexta_anterior():
    # Cota de abril no último dia útil; cota de maio datada no domingo 31/05.
    precos = {"FUNCEF": {date(2026, 4, 30): 6.0, date(2026, 5, 31): 6.5}}
    df = calc_evolucao_diaria([_saldo_inicial(1000, 6.0)], ATIVOS, {}, precos, date(2026, 6, 2))

    assert abs(_linha(df, date(2026, 5, 28))["patrimonio_funcef"] - 6000.0) < 0.01
    assert abs(_linha(df, date(2026, 5, 29))["patrimonio_funcef"] - 6500.0) < 0.01, (
        "Cota de dom 31/05 deveria fechar maio (sex 29/05)"
    )
