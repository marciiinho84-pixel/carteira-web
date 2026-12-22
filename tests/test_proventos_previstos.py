"""tests/test_proventos_previstos.py — previsão de proventos, coleta e confirmação."""
from datetime import date, datetime
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.api.routers import proventos as rp
from carteira_clean_web.backend.api.routers import resultados
from carteira_clean_web.backend.db.models import Base, Evento, EventoCorporativo, ProventoAnunciado
from carteira_clean_web.backend.engine import proventos_b3 as pb
from carteira_clean_web.backend.engine import proventos_previstos as pp

HOJE = date(2026, 12, 22)
ATIVOS = {"PETR4": {"familia": "Ação BR"}, "MSFT34": {"familia": "BDR"}, "LCI-X": {"familia": "Letra de Crédito"}}


def _ev(tipo="COMPRA", qtd=10.0, data=date(2026, 1, 5), ativo="PETR4", valor=100.0):
    return {"ativo": ativo, "tipo": tipo, "qtd": qtd, "data": data, "valor": valor}


def _an(id=1, ticker="PETR4", tipo="DIVIDENDO", bruto=1.0, com=date(2026, 12, 7), pag=date(2026, 12, 24), aprov=date(2026, 11, 1)):
    return {"id": id, "ticker": ticker, "tipo": tipo, "valor_bruto": bruto, "data_com": com,
            "data_pagamento": pag, "aprovado_em": aprov}


def _prev(eventos, anunciados, hoje=HOJE):
    return pp.proventos_a_receber(eventos, anunciados, ATIVOS, hoje)


# ─── Valor ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ticker,tipo,bruto,com,esperado", [
    ("PETR4", "JCP", 0.47160378, date(2025, 12, 22), 0.400863),  # data-com em 2025, pago em 2026: 15%
    ("ITUB3", "JCP", 0.018182, date(2026, 10, 30), 0.015),       # aprovado em 2025, data-com em 2026: 17,5%
    ("RDOR3", "JCP", 0.159148, date(2026, 3, 1), 0.131297),      # 17,5%
    ("PETR4", "DIVIDENDO", 0.29642144, date(2025, 11, 1), 0.296421),
    ("PETR4", "RENDIMENTO", 0.01649003, date(2026, 4, 1), 0.012780),
    ("MSFT34", "DIVIDENDO", 0.158478, date(2026, 11, 17), 0.158478),
])
def test_liquido_confere_com_o_extrato_da_b3(ticker, tipo, bruto, com, esperado):
    assert pp.valor_liquido_por_acao(ticker, tipo, bruto, com) == pytest.approx(esperado, abs=1e-6)


def test_quantidade_e_a_da_data_com():
    evs = [_ev(qtd=10), _ev(qtd=5, data=date(2026, 12, 7)), _ev(qtd=20, data=date(2026, 12, 8)),
           _ev("VENDA", 12, date(2026, 12, 10))]
    assert _prev(evs, [_an()])[0]["valor"] == 15.0  # comprou na data-com: tem direito; vendeu depois: mantém


def test_sem_posicao_na_data_com_ou_fora_da_bolsa_nao_aparece():
    assert _prev([_ev(data=date(2026, 12, 9))], [_an()]) == []
    assert _prev([_ev(ativo="LCI-X")], [_an(ticker="LCI-X")]) == []
    assert _prev([_ev()], [_an(com=date(2026, 12, 23), pag=date(2027, 1, 5))]) == []  # data-com ainda não passou


# ─── Quando ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("pag,quando,situacao", [
    (date(2026, 12, 24), "em 2 dias", "previsto"),
    (date(2026, 12, 23), "amanhã", "previsto"),
    (date(2026, 12, 22), "hoje", "previsto"),
    (date(2026, 12, 21), "ontem", "confirmar"),
    (date(2026, 12, 12), "há 10 dias", "confirmar"),
    (None, "sem data", "sem_data"),
])
def test_quando_e_situacao(pag, quando, situacao):
    i = _prev([_ev()], [_an(pag=pag)])[0]
    assert (i["quando"], i["situacao"]) == (quando, situacao)


def test_previsto_antigo_sai_da_lista():
    assert _prev([_ev()], [_an(com=date(2026, 9, 1), pag=date(2026, 11, 1))]) == []


# ─── Já lançado ─────────────────────────────────────────────────────────────

def test_lancado_sai_da_lista_mesmo_com_data_e_valor_um_pouco_diferentes():
    pago = _ev("DIVIDENDO", 10, date(2026, 12, 23), valor=9.99)
    assert _prev([_ev(), pago], [_an(pag=date(2026, 12, 21))]) == []


def test_um_lancamento_quita_uma_so_parcela():
    pago = _ev("DIVIDENDO", 10, date(2026, 12, 21), valor=10.0)
    itens = _prev([_ev(), pago], [_an(1, pag=date(2026, 12, 21)), _an(2, pag=date(2026, 12, 21))])
    assert [i["id"] for i in itens] == [2]


def test_lancamento_de_outro_tipo_ou_valor_nao_quita():
    pagos = [_ev("JCP", 10, date(2026, 12, 21), valor=10.0), _ev("DIVIDENDO", 10, date(2026, 12, 21), valor=30.0)]
    assert len(_prev([_ev(), *pagos], [_an(pag=date(2026, 12, 21))])) == 1


# ─── Banco: coleta, API e caixa ─────────────────────────────────────────────

@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e)()
    yield s
    s.close()


def _pay(rate="1,00000000000", com="07/12/2026", pag="24/12/2026", label="DIVIDENDO", isin="BRPETRACNPR6"):
    return {"assetIssued": isin, "isinCode": isin, "rate": rate, "lastDatePrior": com, "paymentDate": pag,
            "approvedOn": "01/11/2026", "label": label}


def _sync(db, itens, agora=datetime(2026, 12, 22, 10)):
    pb.sincronizar_anunciados(db, "PETR4", pb.extrair_proventos({"cashDividends": itens}, "PETR4"), agora)
    db.commit()
    return db.query(ProventoAnunciado).order_by(ProventoAnunciado.id).all()


def test_extrai_tipo_valor_e_ignora_incompletos_e_outra_classe():
    out = pb.extrair_proventos({"cashDividends": [
        _pay("0,01818200000", label="JRS CAP PROPRIO"), _pay(label="RENDIMENTO"), _pay("1.234,50"),
        _pay(rate=""), _pay(com=""), _pay(isin="BRPETRACNOR9")]}, "PETR4")
    assert [(o["tipo"], o["valor_bruto"]) for o in out] == [("JCP", 0.018182), ("RENDIMENTO", 1.0), ("DIVIDENDO", 1234.5)]


def test_data_9999_vira_sem_data():
    assert pb.extrair_proventos({"cashDividends": [_pay(pag="31/12/9999")]}, "PETR4")[0]["data_pagamento"] is None


def test_bdr_nao_filtra_por_classe():
    assert len(pb.extrair_proventos({"cashDividends": [_pay(isin="BRMSFTBDR005")]}, "MSFT34")) == 1


def test_coletar_isola_falha_e_nao_duplica(db):
    from contextlib import nullcontext
    from types import SimpleNamespace

    def busca(emissor):
        if emissor == "QUEB":
            raise ConnectionError("fora")
        return {"cashDividends": [_pay()], "stockDividends": [
            {"assetIssued": "BRPETRACNPR6", "label": "DESDOBRAMENTO", "factor": "100", "lastDatePrior": "01/12/2026"}]}

    db.add(EventoCorporativo(ticker="PETR4", tipo="DIVIDENDO", data_evento=date(2020, 1, 1), fonte="brapi", fetched_at=datetime.utcnow()))
    db.add(EventoCorporativo(ticker="PETR4", tipo="DIVIDENDO", data_evento=date(2026, 12, 24), fonte="brapi", fetched_at=datetime.utcnow()))
    db.commit()
    with patch.object(pb, "_buscar_empresa", side_effect=busca), patch.object(pb, "_PAUSA_S", 0), \
         patch.object(pb, "get_session", side_effect=lambda: nullcontext(db)), \
         patch.object(pb, "registrar_job_run", side_effect=lambda n: nullcontext(SimpleNamespace())):
        pb.coletar_proventos(["PETR4", "QUEB3", "CAIXA LCI"])
        r = pb.coletar_proventos(["PETR4", "QUEB3", "CAIXA LCI"])
        with pytest.raises(RuntimeError):
            pb.coletar_proventos(["QUEB3"])
    assert (r["tickers_processados"], r["linhas_invalidas"]) == (2, 1)
    assert db.query(ProventoAnunciado).count() == 1
    # histórico antigo da brapi preservado; o do período coberto, substituído
    assert sorted((str(e.data_evento), e.tipo, e.fonte) for e in db.query(EventoCorporativo)) == [
        ("2020-01-01", "DIVIDENDO", "brapi"), ("2026-12-01", "DESDOBRAMENTO", "b3"), ("2026-12-24", "DIVIDENDO", "b3")]


def test_sincronizar_preserva_a_primeira_previsao_e_troca_a_que_mudou(db):
    _sync(db, [_pay(), _pay()])  # duas parcelas idênticas são duas parcelas
    depois = _sync(db, [_pay(), _pay()], datetime(2026, 12, 23, 10))
    assert len(depois) == 2 and {p.visto_em.day for p in depois} == {22}
    mudou = _sync(db, [_pay(pag="30/12/2026")], datetime(2026, 12, 23, 10))
    assert [str(p.data_pagamento) for p in mudou] == ["2026-12-30"]


def test_sincronizar_nao_apaga_o_que_ja_foi_pago(db):
    _sync(db, [_pay(pag="10/12/2026")])
    assert len(_sync(db, [])) == 1


@pytest.fixture
def cenario(db):
    db.add(Evento(linha_excel=5, data=date(2026, 1, 5), ativo="PETR4", tipo="COMPRA", qtd=10, preco=30, valor=300))
    db.add(ProventoAnunciado(ticker="PETR4", tipo="DIVIDENDO", valor_bruto=1.0, data_com=date(2026, 12, 7),
                             data_pagamento=HOJE, fonte="brapi", visto_em=datetime.utcnow()))
    db.commit()
    estado = {"posicoes": {}, "ativos": ATIVOS, "eventos": [], "hoje": date(2026, 12, 21),
              "df_evo": pd.DataFrame([{"data": HOJE, "caixa": 500.0}])}
    with patch.multiple(rp.engine_cache, esta_calculado=lambda: True, get_estado=lambda: estado,
                        recalcular=lambda **k: None), \
         patch.object(rp, "hoje_brt", return_value=HOJE), patch.object(resultados, "hoje_brt", return_value=HOJE):
        yield db


def test_confirmar_lanca_uma_vez_com_o_valor_do_banco(cenario):
    item = rp.a_receber(db=cenario)["itens"][0]
    rp.confirmar(item["id"], rp.Confirmacao(valor=9.98), db=cenario)
    ev = cenario.query(Evento).filter_by(tipo="DIVIDENDO").one()
    assert (ev.valor, ev.qtd, ev.data) == (9.98, 10, HOJE)
    assert rp.a_receber(db=cenario)["itens"] == []
    with pytest.raises(HTTPException) as e:
        rp.confirmar(item["id"], rp.Confirmacao(), db=cenario)
    assert e.value.status_code == 409
    assert cenario.query(Evento).filter_by(tipo="DIVIDENDO").count() == 1


def test_confirmar_com_valor_muito_diferente_tambem_nao_repete(cenario):
    item = rp.a_receber(db=cenario)["itens"][0]
    rp.confirmar(item["id"], rp.Confirmacao(valor=5.0), db=cenario)
    assert rp.a_receber(db=cenario)["itens"] == []


def test_apagar_o_lancamento_devolve_o_previsto(cenario):
    item = rp.a_receber(db=cenario)["itens"][0]
    rp.confirmar(item["id"], rp.Confirmacao(valor=5.0), db=cenario)
    cenario.delete(cenario.query(Evento).filter_by(tipo="DIVIDENDO").one())
    cenario.commit()
    assert len(rp.a_receber(db=cenario)["itens"]) == 1


def test_provento_aparece_no_caixa_sem_inflar_o_saldo_atual(cenario):
    r = resultados.carteira_rv(db=cenario)
    assert (r.caixa_atual, r.saldo_projetado, r.entrando_5d, r.proventos_previstos) == (500.0, 500.0, 0.0, 10.0)
    p = r.pendentes[0]
    assert (p["ativo"], p["quando"], p["impacto"], p["saldo_projetado"]) == ("PETR4", "hoje", 10.0, 510.0)
