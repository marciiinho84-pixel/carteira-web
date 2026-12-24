"""tests/test_placares.py — Placar dos avisos e das decisões contra o índice."""
from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.api.routers import sala_de_comando
from carteira_clean_web.backend.db.models import Base, ObservacaoFeed
from carteira_clean_web.backend.engine import placares as pl
from carteira_clean_web.backend.engine.vieses import calcular_disposition_effect

D = [date(2026, 3, 2), date(2026, 4, 1), date(2026, 5, 4), date(2026, 6, 1)]
INDICE = {D[0]: 100.0, D[1]: 110.0, D[2]: 120.0, D[3]: 150.0}


def _ev(tipo, dia, qtd=0, valor=0, ativo="X"):
    return {"ativo": ativo, "tipo": tipo, "data": dia, "qtd": qtd, "valor": valor, "preco": valor / qtd if qtd else None}


def _um(evs, preco=None, hoje=D[3]):
    c, = pl.ciclos_do_ativo(evs, preco, INDICE, hoje)
    return c


def test_posicao_aberta_contra_o_indice():
    c = _um([_ev("COMPRA", D[0], 10, 1000)], preco=130)
    assert c["aberta"] and c["resultado"] == 300 and c["indice_pct"] == pytest.approx(50) and c["diferenca"] == pytest.approx(-200)


def test_duas_compras_e_venda_parcial_tiram_do_indice_a_mesma_fracao():
    evs = [_ev("COMPRA", D[0], 10, 1000), _ev("COMPRA", D[1], 10, 1100), _ev("VENDA", D[2], 10, 1500)]
    c = _um(evs, preco=100)
    # índice: 20 cotas; metade sai a 120 (1200), metade vale 150 (1500)
    assert c["resultado"] == pytest.approx(1500 + 1000 - 2100) and c["diferenca"] == pytest.approx(400 - (2700 - 2100))


def test_zerar_fecha_o_ciclo_e_provento_atrasado_entra_nele():
    evs = [_ev("COMPRA", D[0], 10, 1000), _ev("VENDA", D[1], 10, 1050), _ev("DIVIDENDO", D[2], 0, 30), _ev("COMPRA", D[3], 5, 500)]
    a, b = pl.ciclos_do_ativo(evs, 100, INDICE, D[3])
    assert (a["aberta"], a["resultado"], a["dias"]) == (False, 80, 30) and b["aberta"] and b["resultado"] == 0


def test_bonificacao_aumenta_a_quantidade_sem_custo():
    assert _um([_ev("COMPRA", D[0], 10, 1000), _ev("BONIFICACAO", D[1], 1, 90)], preco=100)["resultado"] == pytest.approx(100)


def test_saldo_inicial_ou_indice_sem_dado_nao_se_compara():
    assert _um([_ev("SALDO_INICIAL", D[0], 10, 1000)], preco=120)["diferenca"] is None
    assert _um([_ev("COMPRA", date(2020, 1, 1), 10, 1000)], preco=120)["indice_pct"] is None
    assert pl.ciclos_do_ativo([_ev("COMPRA", D[0], 10, 1000)], None, INDICE, D[3]) == []


def _estado():
    info = {"familia": "Ação BR", "composite": "Gerida", "bloco_ips": "SWING_TRADE"}
    return {
        "hoje": D[3], "ativos": {"X": info, "Y": {**info, "bloco_ips": "GROWTH"}, "F": {**info, "composite": "FUNCEF"},
                                  "R": {**info, "familia": "Tesouro Direto"}},
        "eventos": [_ev("COMPRA", D[0], 10, 1000, a) for a in "XYFR"],
        "precos_publicos": {a: {D[3]: p} for a, p in (("X", 200), ("Y", 50), ("F", 1), ("R", 1))},
    }


def test_placar_usa_o_indice_do_bloco_e_ignora_funcef_e_renda_fixa():
    r = pl.placar_decisoes(_estado(), {"IBOV": INDICE, "NASDAQ": {D[0]: 10.0, D[3]: 10.0}, "USDBRL": {D[0]: 5.0, D[3]: 4.0}})
    assert [(c["ticker"], c["indice"]) for c in r["itens"]] == [("Y", "Nasdaq em reais"), ("X", "Ibovespa")]
    assert r["itens"][0]["indice_pct"] == pytest.approx(-20)
    g = r["geral"]
    assert (g["total"], g["com_ganho"], g["venceram_indice"], g["comparaveis"]) == (2, 1, 1, 2)
    assert g["ganho_medio_pct"] == 100 and g["perda_media_pct"] == -50 and g["ganho_sobre_perda"] == 2
    assert g["resultado_comparavel"] == pytest.approx(sum(c["resultado"] for c in r["itens"]))
    assert g["resultado_comparavel"] - g["indice_comparavel"] == pytest.approx(g["diferenca_total"])
    assert r["encerradas"]["resultado_comparavel"] is None
    assert r["encerradas"]["total"] == 0 and r["encerradas"]["ganho_medio_pct"] is None


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e)()
    yield s
    s.close()


def test_um_toque_avalia_tira_da_lista_e_vai_ao_placar(db):
    agora = datetime.utcnow()
    db.add_all([ObservacaoFeed(categoria="RSI", conteudo=str(i), criado_em=agora) for i in range(3)]
               + [ObservacaoFeed(categoria="NOTICIA", conteudo="velha", criado_em=agora - timedelta(days=200))])
    db.commit()
    app = FastAPI(); app.include_router(sala_de_comando.router); app.dependency_overrides[get_db] = lambda: db
    api = TestClient(app)
    for i, a in ((1, "UTIL"), (2, "RUIDO")):
        assert api.post(f"/sala-de-comando/observacoes/{i}/avaliar", json={"avaliacao": a}).status_code == 200
    assert api.post("/sala-de-comando/observacoes/3/avaliar", json={"avaliacao": "OTIMO"}).status_code == 422
    assert api.post("/sala-de-comando/observacoes/99/avaliar", json={"avaliacao": "UTIL"}).status_code == 404
    assert [o["id"] for o in sala_de_comando._build_observacoes(db)] == [3, 4]
    t, = pl.placar_avisos(db)["tipos"]
    assert (t["enviados"], t["avaliados"], t["util"], t["ruido"], t["pct_bons"]) == (3, 2, 1, 1, 50)


# ─── O teste que só olhava posições vendidas ────────────────────────────────

def _carteira(vendidas_ganho, vendidas_perda, abertas_ganho, abertas_perda):
    evs, cot = [], {}
    for n, (venda, hoje) in enumerate([(12, 0)] * vendidas_ganho + [(8, 0)] * vendidas_perda + [(0, 12)] * abertas_ganho + [(0, 8)] * abertas_perda):
        a = f"A{n}"
        evs.append({"ativo": a, "tipo": "COMPRA", "data": D[0], "qtd": 1, "preco": 10})
        if venda:
            evs.append({"ativo": a, "tipo": "VENDA", "data": D[1], "qtd": 1, "preco": venda})
        cot[a] = {str(D[3]): hoje or 10}
    return calcular_disposition_effect(evs, cot)


def test_perda_nunca_realizada_agora_aparece():
    v = _carteira(6, 0, 2, 7)
    assert v["detectado"] and v["severidade"] == "CRITICO" and "0 de 7 com prejuízo" in v["fato_mensuravel"]
    assert "7 com prejuízo continuam" in v["fato_mensuravel"]


def test_vender_perda_no_mesmo_ritmo_nao_e_vies_e_amostra_pequena_nao_acusa():
    assert not _carteira(3, 3, 3, 3)["detectado"]
    v = _carteira(2, 0, 0, 3)
    assert not v["detectado"] and "Amostra pequena" in v["fato_mensuravel"]


def test_noticia_nao_empurra_aviso_importante_para_fora_da_lista(db):
    agora = datetime.utcnow()
    db.add(ObservacaoFeed(categoria="TESE", conteudo="responda", criado_em=agora - timedelta(days=5)))
    db.add_all([ObservacaoFeed(categoria="NOTICIA", conteudo=str(i), criado_em=agora) for i in range(60)])
    db.commit()
    lista = sala_de_comando._build_observacoes(db)
    assert len(lista) == 30 and lista[-1]["categoria"] == "TESE"
