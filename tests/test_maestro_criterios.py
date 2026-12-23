"""tests/test_maestro_criterios.py — O que o Maestro vê e o que o app confere
antes de um critério ser proposto. Caso real: PRIO3, 23/12/2026."""
import json
from contextlib import nullcontext
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.api.routers import maestro_chat as chat, teses as rt
from carteira_clean_web.backend.db.models import Alerta, Base, Evento, IndicadorCVM, Tese, TeseCriterio, VarreduraEstado
from carteira_clean_web.backend.engine import teses_criterios as tc
from carteira_clean_web.backend.mcp.tools import portfolio as mt

TRI = [date(2024, 12, 31), date(2025, 3, 31), date(2025, 6, 30), date(2025, 9, 30),
       date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)]
DIVIDA = [1.95, 1.84, 2.32, 2.29, 3.27, 2.55, 1.74, 1.11]
AGORA = datetime(2026, 12, 23, 12, 30)


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e, expire_on_commit=False)()
    s.add(Tese(id=5, ticker="PRIO3", racional="x", data_criacao=date(2026, 11, 10), status="ATIVA", bloco_ips="SWING_TRADE"))
    s.add_all(IndicadorCVM(ticker="PRIO3", periodo=p, indicador="DIV_LIQ_EBITDA", valor=v, calculado_em=AGORA)
              for p, v in zip(TRI, DIVIDA))
    s.add(Alerta(tipo="preco", ativo="PRIO3", condicao="<=", valor_gatilho=57, ativo_bool=1, disparado_em=AGORA, criado_em=AGORA))
    s.add(Evento(linha_excel=5, data=date(2026, 5, 6), ativo="PRIO3", tipo="VENDA", qtd=1, preco=70.5, valor=70.5))
    s.add(VarreduraEstado(categoria="RSI", chave="leitura:PRIO3", atualizado_em=AGORA, valor=json.dumps(
        {"rsi": 39.4, "macd_acima": False, "preco": 55.42, "data": "2026-12-23", "hora": "10:20"})))
    s.commit()
    with patch("carteira_clean_web.backend.db.session.get_session", side_effect=lambda: nullcontext(s)):
        yield s
    s.close()


def _carteira(**posicoes):
    return patch.object(mt, "_estado_da_carteira", return_value={"posicoes": posicoes or {"X": SimpleNamespace(qtd=1, custo_medio=1)}})


def _divida(periodos, limite=2.5):
    return [{"descricao": "Dívida", "indicador": "DIV_LIQ_EBITDA", "regra": "MAX", "limite": limite, "periodos": periodos}]


def test_contexto_mostra_o_que_a_resposta_real_deixou_passar(db):
    with _carteira():
        c = mt.fn_consultar_contexto_tese(5)
    assert c["posicao"]["situacao"].startswith("SEM POSIÇÃO") and c["posicao"]["ultima_venda"]["preco"] == 70.5
    assert "JÁ DISPAROU em 23/12/2026" in c["alertas_do_ativo"][0]["situacao"]
    assert c["leitura_de_mercado"]["preco"] == 55.42
    assert any("20% desde a compra" in r for r in c["o_app_ja_acompanha"])
    assert "baixa contábil" not in json.dumps(c, ensure_ascii=False)


def test_contexto_com_posicao_e_com_carteira_nao_calculada(db):
    with _carteira(PRIO3=SimpleNamespace(qtd=10, custo_medio=60.0)):
        assert mt.fn_consultar_contexto_tese(5)["posicao"]["resultado_pct"] == -7.6
    with patch.object(mt, "_estado_da_carteira", return_value={}):
        assert "desconhecida" in mt.fn_consultar_contexto_tese(5)["posicao"]["situacao"]


def test_historico_desmente_o_limite_de_dois_trimestres():
    serie = list(zip(TRI, DIVIDA))
    assert tc.disparos(serie, "MAX", 2.5, 2) == [TRI[5]]
    assert tc.disparos(serie, "MAX", 2.5, 1) == [TRI[4], TRI[5]]
    assert tc.disparos(serie, "MAX", 4.0, 1) == []


def test_swing_nao_espera_dois_balancos_e_preserva_a_proposta_anterior(db):
    with _carteira():
        ok = mt.fn_propor_criterios_tese(5, _divida(1))
        assert ok["propostos"][0]["teria_acionado_em"] == ["2025-12-31", "2026-03-31"]
        assert "periodos=1" in mt.fn_propor_criterios_tese(5, _divida(2))["erro"]
    assert db.query(TeseCriterio).count() == 1
    with patch.object(rt, "_resultados", return_value={}):
        assert rt.listar_criterios(5, db)["criterios"][0]["teria_acionado"] == [TRI[4], TRI[5]]


def test_longo_prazo_continua_podendo_esperar_dois(db):
    db.get(Tese, 5).bloco_ips = "GROWTH"
    with _carteira():
        assert "ok" in mt.fn_propor_criterios_tese(5, _divida(2))


def test_ferramentas_do_chat_tem_execucao(db):
    with _carteira():
        assert chat._dispatch_tool("consultar_contexto_tese", {"tese_id": 5})["tese"]["ticker"] == "PRIO3"
