"""tests/test_radar.py — Radar de oportunidades, sem rede e sem IA."""
import json
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.api.routers import radar as rota, watchlist as wl
from carteira_clean_web.backend.db.models import (
    Base, EmpresaCVM, Evento, ObservacaoFeed, RadarSugestao, Tese, UsoIA, WatchlistItem,
)
from carteira_clean_web.backend.engine import ingestao_utils, radar as r, vigia as vg
from carteira_clean_web.backend.engine.varredura_feed import _emitir

HOJE = date(2026, 12, 27)
AGORA = datetime(2026, 12, 27, 14)


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    S = sessionmaker(bind=e, expire_on_commit=False)
    s = S()
    with patch.object(ingestao_utils, "get_session", S), patch("carteira_clean_web.backend.db.session.get_session", S), \
         patch.object(wl, "_get_cotacao", return_value=10.0):
        yield s
    s.close()


def _papel(t, giro=20e6, tipo="stock", setor="A"):
    return {"stock": t, "type": tipo, "close": 10.0, "volume": giro / 10, "name": f"Empresa {t}", "sector": setor}


# ─── Universo ───────────────────────────────────────────────────────────────

def test_universo_um_papel_por_empresa_com_liquidez_e_fora_da_carteira():
    linhas = [_papel("AAAA3", 9e6), _papel("AAAA4", 30e6), _papel("BBBB3", 1e6), _papel("CCCC34", 3e6, "bdr"), _papel("DDDD39", 9e6, "bdr"),
              _papel("FIIX11", 50e6, "fund"), _papel("PRIO3"), _papel("PETR4"), _papel("LONGO12")]
    assert set(r.universo(linhas, {"PRIO3", "PETR3"})) == {"AAAA4", "CCCC34"}  # quem tem PETR3 já conhece PETR4


def test_nao_traz_o_que_ja_conhece_nem_repete(db):
    def ev(a, t, q): return Evento(linha_excel=1, data=HOJE, ativo=a, tipo=t, qtd=q, valor=1)
    db.add_all([ev("TEMX3", "COMPRA", 10), ev("SAIU3", "COMPRA", 10), ev("SAIU3", "VENDA", 10),
                WatchlistItem(ticker="WATC3", data_adicao=HOJE, ativo=1), WatchlistItem(ticker="VELH3", data_adicao=HOJE, ativo=0),
                Tese(ticker="TESE3", racional="x", data_criacao=HOJE, status="ATIVA"), _sug("RECE3", dias=30), _sug("ANTI3", dias=120)])
    db.commit()
    assert r._ja_conhecidos(db, HOJE) == {"TEMX3", "WATC3", "TESE3", "RECE3"}


# ─── Sinais e filtro ────────────────────────────────────────────────────────

def _m(**k):
    return {"preco": 10.0, "giro_medio": 20e6, "rsi": 50.0, "alta_3m": 0.0, "do_topo": 30.0, "volume_relativo": 1.0, **k}


def _tri(m0, m1, d0, d1):
    return [{"periodo": date(2025, 9, 30), "MARGEM_EBITDA": m0, "DIV_LIQ_EBITDA": d0}, {"periodo": date(2026, 9, 30), "MARGEM_EBITDA": m1, "DIV_LIQ_EBITDA": d1}]


@pytest.mark.parametrize("m,tri,esperado", [
    (_m(rsi=30.0), [], ["RSI"]), (_m(rsi=31.0), [], []),
    (_m(alta_3m=45.0, volume_relativo=1.5), [], ["ALTA"]), (_m(alta_3m=45.0), [], []),
    (_m(), _tri(10, 13, 2, 1), ["RESULTADO"]), (_m(do_topo=5.0), _tri(10, 13, 2, 1), []), (_m(), _tri(10, 13, 1, 2), []),
    (_m(), _tri(10, None, 2, 1), []), (_m(), _tri(10, 13, 2, 1)[1:], [])])
def test_sinais(m, tri, esperado):
    assert [c for c, _ in r.sinais(m, tri)] == esperado


@pytest.mark.parametrize("div,margem,ok", [(3.0, 5.0, True), (3.1, 20, False), (1, 4.9, False), (None, 20, False), (1, None, False), (0.2, 242, False), (-1, 20, True)])
def test_fundamentos_minimos_sem_dado_nao_passa(div, margem, ok):
    assert r.passa({"DIV_LIQ_EBITDA": div, "MARGEM_EBITDA": margem}) is ok


def test_medidas():
    m = r.medir({"closes": [10.0] * 200 + [13.0], "volumes": [1e6] * 201})
    assert m["alta_3m"] == pytest.approx(30) and m["do_topo"] == 0 and m["giro_medio"] == pytest.approx(10.15e6)


def _c(t, *sin, setor="A", giro=1.0, **k):
    return {"ticker": t, "nome": f"Empresa {t}", "setor": setor, "bdr": False, "sinais": [(s, f"sinal {s} forte") for s in sin], "medidas": _m(giro_medio=giro),
            "fundamentos": {"DIV_LIQ_EBITDA": 1.0, "MARGEM_EBITDA": 20.0}, "trimestres": [], **k}


def test_escolha_reveza_sinais_e_nao_repete_setor():
    cs = [_c("A", "RESULTADO", setor="1", giro=9), _c("B", "RESULTADO", setor="1", giro=8), _c("C", "RESULTADO", setor="2"),
          _c("D", "RSI", setor="3"), _c("E", "ALTA", setor="3", giro=5), _c("F", "ALTA", setor="4")]
    assert [c["ticker"] for c in r.escolher(cs)] == ["A", "D", "F", "C"]


# ─── Contestação ────────────────────────────────────────────────────────────

CERTO = {"trecho": "margem EBITDA 20,0% (CVM, 12 meses)", "por_que": "x"}


def _ia(defesa="OLHAR", ataque="OLHAR", trecho=CERTO):
    def f(modelo, sistema, conteudo, origem, esquema):
        f.pedidos.append((modelo, sistema, conteudo))
        p = defesa if len(f.pedidos) % 2 or modelo == vg.MODELO_VIGIA else ataque
        p = defesa if modelo == vg.MODELO_VIGIA else ataque
        return {"parecer": p, "resumo": f"{'defesa' if modelo == vg.MODELO_VIGIA else 'ataque'} de texto", "trechos": [trecho], "observar": "o próximo balanço"}
    f.pedidos = []
    return f


@pytest.fixture(autouse=True)
def sem_documento():
    with patch.object(r, "_resultado_oficial", return_value=("", None)):
        yield


def test_passa_so_com_os_dois_e_trecho_verdadeiro():
    assert r.contestar(_c("A", "RSI"), _ia())[0]
    assert not r.contestar(_c("A", "RSI"), _ia(ataque="DESCARTAR"))[0]
    assert not r.contestar(_c("A", "RSI"), _ia(trecho={"trecho": "a empresa vai dobrar de tamanho em 2027", "por_que": "x"}))[0]


def test_ataque_nao_ve_a_defesa_e_nao_e_pago_se_ela_cai():
    ia = _ia()
    r.contestar(_c("A", "RSI"), ia)
    (m1, s1, c1), (m2, s2, c2) = ia.pedidos
    assert m1 != m2 and s1 != s2 and c1 == c2 and "defesa de texto" not in c2
    ia = _ia(defesa="DESCARTAR")
    assert not r.contestar(_c("A", "RSI"), ia)[0] and len(ia.pedidos) == 1


# ─── Semana ─────────────────────────────────────────────────────────────────

def _sug(t, dias=0, estado="SUGERIDA", **k):
    return RadarSugestao(ticker=t, nome=t, estado=estado, sinais="s", resumo="r", criado_em=AGORA - timedelta(days=dias),
                         preco_inicial=10.0, indice_inicial=100.0, **k)


def _rodar(db, n=5, ia=None, indice=(100.0,)):
    cs = [_c(f"NOV{i}3", "RSI", setor=str(i)) for i in range(n)]
    ia = ia or _ia()
    with patch.object(r, "procurar", return_value=(cs, {"passaram": n})) as p, patch.object(r, "_fechamentos_do_indice", return_value=list(indice)), \
         patch.object(r, "_baixar_precos", return_value={}):
        return r.rodar(db, _emitir, AGORA, ia), ia, p


def test_no_maximo_tres_por_semana_e_vai_para_a_sala(db):
    res, ia, _ = _rodar(db)
    assert res["sugeridas"] == 3 and len(ia.pedidos) == 6
    avisos = db.query(ObservacaoFeed).filter_by(categoria="RADAR").all()
    assert len(avisos) == 3 and "Contra: ataque de texto" in avisos[0].conteudo
    res, ia, p = _rodar(db)
    assert res["sugeridas"] == 0 and ia.pedidos == [] and not p.called


def test_derrubadas_ficam_registradas_sem_aviso_nem_ocupar_vaga(db):
    res, *_ = _rodar(db, ia=_ia(ataque="DESCARTAR"))
    assert (res["sugeridas"], res["derrubadas"]) == (0, 5) and db.query(ObservacaoFeed).count() == 0
    assert _rodar(db)[0]["sugeridas"] == 3


def test_teto_do_mes_ou_falta_do_indice_param_antes_de_gastar(db):
    with pytest.raises(RuntimeError):
        _rodar(db, indice=())
    db.add(UsoIA(criado_em=datetime.utcnow(), origem="x", modelo="m", tokens_entrada=1, tokens_saida=1, custo_usd=1, custo_brl=150)); db.commit()
    _, ia, p = _rodar(db)
    assert ia.pedidos == [] and not p.called and db.query(RadarSugestao).count() == 0


def test_falha_da_ia_em_uma_nao_para_as_outras(db):
    def ia(modelo, *a):
        ia.n += 1
        if ia.n == 1:
            raise vg.FalhaIA("fora")
        return _ia()(modelo, *a)
    ia.n = 0
    assert _rodar(db, n=2, ia=ia)[0]["sugeridas"] == 1


def test_placar_mede_contra_o_indice_e_congela_em_oito_semanas(db):
    db.add_all([_sug("AAAA3", 56, "RECUSADA"), _sug("BBBB3", 10, "ACEITA"), _sug("CCCC3", 60, "DERRUBADA", preco_atual=5.0, indice_atual=100.0, encerrado=1)])
    db.commit()
    precos = {t: {"closes": [12.0]} for t in ("AAAA3", "BBBB3", "CCCC3")}
    with patch.object(r, "_baixar_precos", return_value=precos) as b, patch.object(r, "_fechamentos_do_indice", return_value=[105.0]):
        assert r.atualizar_placar(db, AGORA) == 2
    assert b.call_args.args[0] == ["AAAA3", "BBBB3"]
    g = {x["grupo"]: x for x in r.placar(db)["grupos"]}
    assert g["Recusadas por você"]["diferenca_media_pct"] == pytest.approx(15) and g["Recusadas por você"]["venceram"] == 1
    assert g["Aceitas por você"]["completas"] == 0 and g["Derrubadas na contestação"]["diferenca_media_pct"] == -50


def test_aceitar_poe_na_watchlist_e_recusar_guarda_o_motivo(db):
    db.add_all([_sug("AAAA3"), _sug("BBBB3")]); db.commit()
    app = FastAPI(); app.include_router(rota.router); app.dependency_overrides[get_db] = lambda: db
    api = TestClient(app)
    assert api.post("/radar/1/responder", json={"aceita": True}).json()["estado"] == "ACEITA"
    assert api.post("/radar/2/responder", json={"aceita": False, "motivo": " setor ruim "}).json()["motivo_recusa"] == "setor ruim"
    assert api.post("/radar/2/responder", json={"aceita": True}).status_code == 409 and api.post("/radar/9/responder", json={"aceita": True}).status_code == 404
    assert [(w.ticker, w.preco_alvo) for w in db.query(WatchlistItem)] == [("AAAA3", None)]
    assert {x["ticker"] for x in api.get("/radar").json()} == {"AAAA3", "BBBB3"}
