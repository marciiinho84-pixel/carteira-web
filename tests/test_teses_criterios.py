"""tests/test_teses_criterios.py — critérios medidos, indicadores da CVM e aprovação."""
import csv
import io
import zipfile
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.api.routers import teses as rt
from carteira_clean_web.backend.db.models import Base, IndicadorCVM, MacroIndicador, ObservacaoFeed, Tese, TeseCriterio
from carteira_clean_web.backend.engine import indicadores_cvm as ic
from carteira_clean_web.backend.engine import teses_criterios as tc
from carteira_clean_web.backend.engine.varredura_feed import _emitir
from carteira_clean_web.backend.mcp.tools import portfolio as mt

T1, T2, T3, T4 = date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)


# ─── Regras ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("valores,regra,limite,n,esperado", [
    ([1.7, 1.6, 1.4, 1.3], "MAX", 2.0, 1, "OK"),
    ([1.7, 1.6, 1.4, 1.85], "MAX", 2.0, 1, "ATENCAO"),      # a menos de 10% do limite
    ([1.7, 2.1], "MAX", 2.0, 1, "ACIONADO"),
    ([1.7, 2.1], "MAX", 2.0, 2, "ATENCAO"),                 # 1 de 2 seguidos
    ([2.1, 2.2], "MAX", 2.0, 2, "ACIONADO"),
    ([2.1, 1.0, 2.1], "MAX", 2.0, 2, "ATENCAO"),            # não seguidos
    ([22.4], "MIN", 20.0, 1, "OK"),
    ([19.9], "MIN", 20.0, 1, "ACIONADO"),
    ([1.7, 1.6, 1.4], "NAO_SUBIR", None, 2, "OK"),
    ([1.4, 1.5], "NAO_SUBIR", None, 2, "ATENCAO"),
    ([1.4, 1.5, 1.6], "NAO_SUBIR", None, 2, "ACIONADO"),
    ([10, 9], "NAO_CAIR", None, 1, "ACIONADO"),
    ([10], "NAO_CAIR", None, 1, "SEM_DADO"),
    ([], "MAX", 1.0, 1, "SEM_DADO"),
    ([-55.0], "MIN", -50.0, 1, "ACIONADO"),                 # limite negativo
    ([-20.0], "MIN", -50.0, 1, "OK"),
])
def test_avaliar(valores, regra, limite, n, esperado):
    assert tc.avaliar([(T1, v) for v in valores], regra, limite, n) == esperado


@pytest.mark.parametrize("args", [
    ("INVENTADO", "MAX", 1.0, 1), ("SELIC_META", "MAX", None, 1), ("SELIC_META", "NAO_SUBIR", 10.0, 1),
    ("SELIC_META", "IGUAL", 1.0, 1), (None, "MAX", 1.0, 1), ("SELIC_META", "MAX", 1.0, 9),
    ("RESULTADO_POSICAO", "NAO_CAIR", None, 1),
])
def test_validar_recusa_criterio_sem_sentido(args):
    assert tc.validar(*args)


# ─── Balanços ───────────────────────────────────────────────────────────────

def _zip(ano, linhas):
    """linhas: (tabela, codigo, inicio, fim, ordem, conta, descricao, valor_mil[, versao])"""
    buf, por = io.BytesIO(), {}
    for l in linhas:
        por.setdefault(l[0], []).append(l)
    with zipfile.ZipFile(buf, "w") as z:
        for tab, ls in por.items():
            s = io.StringIO()
            w = csv.writer(s, delimiter=";")
            fluxo = tab.startswith("D")
            w.writerow(["CD_CVM", "VERSAO", "ESCALA_MOEDA", "ORDEM_EXERC"] + (["DT_INI_EXERC"] if fluxo else [])
                       + ["DT_FIM_EXERC", "CD_CONTA", "DS_CONTA", "VL_CONTA"])
            for l in ls:
                w.writerow([l[1], l[8] if len(l) > 8 else 1, "MIL", l[4]] + ([l[2]] if fluxo else []) + [l[3], l[5], l[6], l[7]])
            z.writestr(f"itr_cia_aberta_{tab}_con_{ano}.csv", s.getvalue().encode("latin-1"))
    buf.seek(0)
    return buf


REC, EBIT, LUC = ("3.01", "Receita de Venda de Bens e/ou Serviços"), ("3.05", "Resultado Antes do Resultado Financeiro e dos Tributos"), ("3.11", "Lucro/Prejuízo Consolidado do Período")
CX, DA = ("6.01", "Caixa Líquido Atividades Operacionais"), ("6.01.01.02", "Depreciação e amortização")
U, P = "ÚLTIMO", "PENÚLTIMO"


def _empresa(cod="25690", extra_bpp=(), padrao=(100, 900)):
    linhas = []
    for ini, fim, ordem, v in (("2025-01-01", "2025-12-31", U, (2000, 300, 100, 200, 100)),
                               ("2026-01-01", "2026-09-30", U, (1800, 330, 120, 130, 90)),
                               ("2025-01-01", "2025-09-30", P, (1500, 230, 70, 140, 80))):
        for (conta, desc), valor, tab in zip((REC, EBIT, LUC, CX, DA), v, ("DRE", "DRE", "DRE", "DFC_MI", "DFC_MI")):
            linhas.append((tab, cod, ini, fim, ordem, conta, desc, valor))
    for conta, desc, valor, tab in (("1.01.01", "Caixa e Equivalentes de Caixa", 390, "BPA"), ("1.01.02", "Aplicações Financeiras", 10, "BPA"),
                                    ("2.01.04", "Empréstimos e Financiamentos", padrao[0], "BPP"), ("2.02.01", "Empréstimos e Financiamentos", padrao[1], "BPP"),
                                    *[(c, d, v, "BPP") for c, d, v in extra_bpp]):
        linhas.append((tab, cod, None, "2026-09-30", U, conta, desc, valor))
    return linhas


def _calc(linhas, cod="25690"):
    return ic.calcular_indicadores(ic.ler_demonstracoes(_zip(2026, linhas), {cod})[cod])[-1]


def test_doze_meses_soma_o_ano_e_desconta_o_periodo_repetido():
    i = _calc(_empresa())
    assert i["receita_12m"] == 2_300_000          # 1800 + 2000 − 1500, em milhares
    assert i["ebitda_12m"] == 510_000             # EBIT 400 + D&A 110
    assert i["DIV_LIQ_EBITDA"] == pytest.approx(600 / 510)
    assert i["CAIXA_SOBRE_LUCRO"] == pytest.approx(190 / 150 * 100)


def test_divida_registrada_fora_do_lugar_padrao_entra_na_conta():
    i = _calc(_empresa(padrao=(0, 0), extra_bpp=[
        ("2.01.05.02.05", "Empréstimos, financiamentos e debêntures", 200),
        ("2.02.02.02.07", "Empréstimos, financiamentos e debêntures", 800),
        ("2.02.02.02.08", "Passivo de arrendamento", 999), ("2.01.05.02.06", "Empréstimo compulsório", 999)]))
    assert i["divida_liquida"] == 600_000


def test_quem_tem_seguradora_fica_sem_divida_liquida_e_com_o_motivo():
    i = _calc(_empresa(extra_bpp=[("2.01.05.02.09", "Passivos de contratos de seguro", 5000)]))
    assert i["DIV_LIQ_EBITDA"] is None and "seguradora" in i["notas"]["DIV_LIQ_EBITDA"]
    assert i["MARGEM_EBITDA"] is not None


def test_plano_de_contas_de_banco_nao_vira_indicador():
    linhas = [("DRE", "19348", "2025-01-01", "2025-12-31", U, "3.01", "Receitas de Intermediação Financeira", 999),
              ("BPP", "19348", None, "2025-12-31", U, "2.01.04", "Outros Passivos", 5),
              ("BPA", "19348", None, "2025-12-31", U, "1.01.01", "Caixa e Equivalentes de Caixa", 5)]
    i = _calc(linhas, "19348")
    assert i["receita_12m"] is None and i["DIV_LIQ_EBITDA"] is None
    assert "banco" in i["notas"]["DIV_LIQ_EBITDA"]


def test_reapresentacao_vale_a_ultima_versao_em_qualquer_ordem():
    for a, b in ((1, 2), (2, 1)):
        base = [l for l in _empresa() if not (l[5] == "2.01.04")]
        i = _calc(base + [("BPP", "25690", None, "2026-09-30", U, "2.01.04", "Empréstimos e Financiamentos", 100 * v, v) for v in (a, b)])
        assert i["divida_liquida"] == (200 + 900 - 400) * 1000


def test_sem_o_ano_anterior_nao_inventa_doze_meses():
    i = _calc([l for l in _empresa() if l[3] != "2025-12-31"])
    assert i["receita_12m"] is None and i["DIV_LIQ_EBITDA"] is None


# ─── Fluxo com banco ────────────────────────────────────────────────────────

@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e, expire_on_commit=False)()
    s.add(Tese(id=6, ticker="MATD3", racional="x", data_criacao=T4, status="ATIVA"))
    for p, v in ((T1, 1.67), (T2, 1.58), (T3, 1.43), (T4, 1.32)):
        s.add(IndicadorCVM(ticker="MATD3", periodo=p, indicador="DIV_LIQ_EBITDA", valor=v, calculado_em=datetime.utcnow()))
    s.commit()
    with patch.object(rt, "_resultados", return_value={}):
        yield s
    s.close()


def _propor(db, criterios):
    from contextlib import nullcontext
    with patch("carteira_clean_web.backend.db.session.get_session", side_effect=lambda: nullcontext(db)):
        return mt.fn_propor_criterios_tese(6, criterios)


DIV = {"descricao": "Dívida acima de 2x", "indicador": "DIV_LIQ_EBITDA", "regra": "MAX", "limite": 2.0}


def test_proposta_do_maestro_nao_vale_ate_aprovar(db):
    r = _propor(db, [DIV, {"descricao": "Contas vencidas há mais de 180 dias"}])
    assert [p["situacao_se_valesse_hoje"] for p in r["propostos"]] == ["OK", "MANUAL"]
    db.query(IndicadorCVM).filter_by(periodo=T4).one().valor = 3.0
    assert tc.avaliar_teses(db, _emitir, {}) == 0  # estourou, mas não foi aprovado

    itens = rt.listar_criterios(6, db)["criterios"]
    assert {i["estado"] for i in itens} == {"PROPOSTO"}
    assert len(itens[0]["historico"]) == 4
    assert rt.atualizar_criterio(itens[0]["id"], rt.CriterioUpdate(estado="ATIVO"), db)["situacao"] == "ACIONADO"


def test_nova_proposta_substitui_a_nao_respondida_e_preserva_a_aprovada(db):
    _propor(db, [DIV])
    rt.atualizar_criterio(1, rt.CriterioUpdate(estado="ATIVO"), db)
    _propor(db, [{"descricao": "A"}])
    _propor(db, [{"descricao": "B"}])
    assert [(c.descricao, c.estado) for c in db.query(TeseCriterio).order_by(TeseCriterio.id)] == [
        ("Dívida acima de 2x", "ATIVO"), ("B", "PROPOSTO")]


def test_proposta_invalida_nao_grava_nada(db):
    _propor(db, [DIV])
    assert "erro" in _propor(db, [DIV, {"descricao": "x", "indicador": "LUCRO_MAGICO", "regra": "MAX", "limite": 1}])
    assert db.query(TeseCriterio).count() == 1


def test_avisa_so_quando_piora_e_nao_repete(db):
    rt.criar_criterio(6, rt.CriterioCreate(**DIV), db)
    ind = db.query(IndicadorCVM).filter_by(periodo=T4).one()
    avisos = []
    for v in (1.32, 1.9, 1.9, 2.5, 2.6, 1.2, 2.5):
        ind.valor = v
        avisos.append(tc.avaliar_teses(db, _emitir, {}))
    assert avisos == [0, 1, 0, 1, 0, 0, 1]
    textos = [o.conteudo for o in db.query(ObservacaoFeed).order_by(ObservacaoFeed.id)]
    assert "pede atenção" in textos[0] and "mantém, ajusta, encerra ou adia" in textos[1]
    assert "2,50x, limite 2,00x" in textos[1]
    assert db.get(Tese, 6).nivel_invalidacao == "VERDE"  # o semáforo é do usuário


def test_dado_que_aparece_ja_ruim_avisa(db):
    db.query(IndicadorCVM).delete()
    assert rt.criar_criterio(6, rt.CriterioCreate(**DIV), db)["situacao"] == "SEM_DADO"
    db.add(IndicadorCVM(ticker="MATD3", periodo=T4, indicador="DIV_LIQ_EBITDA", valor=5.0, calculado_em=datetime.utcnow()))
    assert tc.avaliar_teses(db, _emitir, {}) == 1


def test_ultimo_trimestre_sem_valor_nao_mostra_numero_velho(db):
    db.query(IndicadorCVM).filter_by(periodo=T4).update({"valor": None, "nota": "tem seguradora"})
    c = rt.criar_criterio(6, rt.CriterioCreate(**DIV), db)
    assert (c["situacao"], c["valor_atual"], c["nota"]) == ("SEM_DADO", None, "tem seguradora")


def test_prejuizo_nao_some_em_silencio(db):
    linhas = [l[:7] + (-5000,) if l[5] in ("3.05", "3.11") and l[3] == "2026-09-30" else l for l in _empresa()]
    i = _calc(linhas)
    assert i["DIV_LIQ_EBITDA"] is None and "EBITDA negativo" in i["notas"]["DIV_LIQ_EBITDA"]
    assert "prejuízo" in i["notas"]["CAIXA_SOBRE_LUCRO"]

    rt.criar_criterio(6, rt.CriterioCreate(**DIV), db)
    db.query(IndicadorCVM).filter_by(periodo=T4).update({"valor": None, "nota": i["notas"]["DIV_LIQ_EBITDA"]})
    assert [tc.avaliar_teses(db, _emitir, {}) for _ in range(2)] == [1, 0]
    assert "ficou sem medida" in db.query(ObservacaoFeed).one().conteudo


def test_selic_considera_so_as_mudancas(db):
    for i, v in enumerate((14.0, 13.75, 13.75, 13.75)):
        db.add(MacroIndicador(indicador="SELIC_META", data_referencia=date(2026, 12, 1 + i), valor=v, fetched_at=datetime.utcnow()))
    c = rt.criar_criterio(6, rt.CriterioCreate(descricao="Selic voltar a subir", indicador="SELIC_META", regra="NAO_SUBIR"), db)
    assert (c["situacao"], c["valor_texto"]) == ("OK", "13,75 % a.a.")
    db.add(MacroIndicador(indicador="SELIC_META", data_referencia=date(2027, 1, 28), valor=14.0, fetched_at=datetime.utcnow()))
    assert tc.avaliar_teses(db, _emitir, {}) == 1


def test_queda_da_posicao(db):
    estado = {"posicoes": {"MATD3": SimpleNamespace(qtd=100, custo_medio=10.0)}, "hoje": T4, "precos_publicos": {"MATD3": {T4: 4.5}}}
    res = tc.resultados_das_posicoes(estado)
    assert res == {"MATD3": pytest.approx(-55.0)}
    with patch.object(rt, "_resultados", return_value=res):
        c = rt.criar_criterio(6, rt.CriterioCreate(descricao="Queda de 50%", indicador="RESULTADO_POSICAO", regra="MIN", limite=-50), db)
    assert c["situacao"] == "ACIONADO"


def test_ajuste_invalido_e_recusado_sem_alterar(db):
    rt.criar_criterio(6, rt.CriterioCreate(**DIV), db)
    with pytest.raises(HTTPException):
        rt.atualizar_criterio(1, rt.CriterioUpdate(periodos=9), db)
    with pytest.raises(HTTPException):
        rt.atualizar_criterio(1, rt.CriterioUpdate(estado="PROPOSTO"), db)
    assert db.get(TeseCriterio, 1).periodos == 1


# ─── Bancos (Banco Central), BDRs (SEC) e reservas ──────────────────────────

def test_sem_depreciacao_informada_nao_inventa_ebitda():
    i = _calc([l for l in _empresa() if l[5] != DA[0]])
    assert i["MARGEM_EBITDA"] is None and "depreciação" in i["notas"]["DIV_LIQ_EBITDA"]
    assert i["MARGEM_LIQUIDA"] is not None


def test_seguradora_tem_divida_bruta():
    i = _calc(_empresa(extra_bpp=[("2.01.05.02.09", "Passivos de contratos de seguro", 5000)]))
    assert i["DIV_BRUTA_EBITDA"] == pytest.approx(1000 / 510)


def test_banco_lucro_do_semestre_nao_e_contado_em_dobro():
    from carteira_clean_web.backend.engine import indicadores_bcb as bc
    tri = bc._trimestres(date(2026, 12, 22), 5)
    assert (tri[0], tri[-1]) == (date(2025, 9, 30), date(2026, 9, 30))
    # 10 por trimestre: junho e dezembro acumulam 20
    contas = {d: {"Lucro Líquido": 20.0 if d.month in (6, 12) else 10.0, "Patrimônio Líquido": 200.0,
                  "Índice de Basileia": 0.15, "Total Geral": 1000.0, "Inadimplência": 25.0} for d in tri}
    u = bc.calcular(contas)[-1]
    assert (u["ROE"], u["BASILEIA"], u["INADIMPLENCIA"]) == (pytest.approx(20.0), pytest.approx(15.0), pytest.approx(2.5))
    del contas[tri[-1]]["Total Geral"]  # BC ainda não publicou: não vira buraco
    assert "INADIMPLENCIA" not in bc.calcular(contas)[-1]


def _fato(*linhas, un="USD"):
    return {"units": {un: [{"start": a, "end": b, "val": v, "filed": f} for a, b, v, f in linhas]}}


def _fatos_sec():
    ano, acum, antes = ("2025-02-01", "2026-01-30"), ("2026-01-31", "2026-10-30"), ("2025-02-01", "2025-10-31")
    def flx(a, b, c):
        return _fato((*ano, a, "2026-03-01"), (*acum, b, "2026-12-01"), (*antes, c, "2025-12-01"))
    def sld(v):
        return _fato((None, "2026-10-30", v, "2026-12-01"))
    return {"us-gaap": {
        "Revenues": flx(1000, 900, 700), "OperatingIncomeLoss": flx(100, 120, 70), "NetIncomeLoss": flx(60, 70, 40),
        "NetCashProvidedByUsedInOperatingActivities": flx(80, 60, 50), "DepreciationDepletionAndAmortization": flx(40, 30, 30),
        "LongTermDebtNoncurrent": sld(300), "DebtCurrent": sld(100), "CashAndCashEquivalentsAtCarryingValue": sld(160)}}


def test_sec_doze_meses_com_ano_fiscal_fora_do_calendario():
    from carteira_clean_web.backend.engine import indicadores_sec as se
    u = se.calcular(_fatos_sec())[-1]
    assert u["periodo"] == date(2026, 10, 30)
    assert u["DIV_LIQ_EBITDA"] == pytest.approx(240 / 190)   # EBIT 150 + D&A 40
    assert u["DIV_BRUTA_EBITDA"] == pytest.approx(400 / 190)
    assert u["MARGEM_LIQUIDA"] == pytest.approx(90 / 1200 * 100)


def test_sec_vale_a_reapresentacao_e_falta_de_conta_nao_vira_zero():
    from carteira_clean_web.backend.engine import indicadores_sec as se
    f = _fatos_sec()
    f["us-gaap"]["DebtCurrent"]["units"]["USD"].insert(0, {"end": "2026-10-30", "val": 9, "filed": "2026-12-20"})
    assert se.calcular(f)[-1]["DIV_BRUTA_EBITDA"] == pytest.approx(309 / 190)
    del f["us-gaap"]["LongTermDebtNoncurrent"]
    u = se.calcular(f)[-1]
    assert u["DIV_LIQ_EBITDA"] is None and "não informada" in u["notas"]["DIV_LIQ_EBITDA"]


def test_uma_fonte_fora_do_ar_nao_derruba_as_outras(db):
    from contextlib import nullcontext
    linha = {"periodo": T4, "ROE": 20.0, "notas": {}}
    job = SimpleNamespace(linhas_gravadas=0, linhas_invalidas=0)
    with patch.object(tc, "get_session", side_effect=lambda: nullcontext(db)), \
         patch.object(tc, "registrar_job_run", return_value=nullcontext(job)), \
         patch.object(tc, "_da_cvm", side_effect=OSError("fora do ar")), \
         patch("carteira_clean_web.backend.engine.indicadores_bcb.coletar", return_value={"ITUB3": [linha]}), \
         patch("carteira_clean_web.backend.engine.indicadores_sec.coletar", return_value={}):
        with pytest.raises(RuntimeError, match="CVM"):
            tc.coletar_indicadores(["ITUB3"])
    assert tc._serie(db, "ITUB3", "ROE", {}) == ([(T4, 20.0)], None)
    assert "não se aplica" in tc._serie(db, "ITUB3", "DIV_LIQ_EBITDA", {})[1]
    assert "sem balanço oficial" in tc._serie(db, "SMAL11", "ROE", {})[1]
