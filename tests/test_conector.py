"""tests/test_conector.py — O Claude ligado ao app: quem entra, o que faz e o que fica registrado."""
import asyncio
import json
from datetime import date
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from fastmcp import Client
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.google import GoogleTokenVerifier
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.testclient import TestClient

from carteira_clean_web.backend.api.routers import conector as rota, watchlist as wl
from carteira_clean_web.backend.db.models import AcaoConector, Alerta, Base, EmpresaCVM, Evento, Tese, WatchlistItem
from carteira_clean_web.backend.mcp import conector as cn

SITE = "https://app.test"
ACOES = {"incluir_na_watchlist", "remover_da_watchlist", "criar_alerta", "registrar_tese", "atualizar_tese",
         "responder_tese", "propor_criterios_da_tese", "anotar_no_diario", "responder_ao_radar"}


@pytest.fixture
def db():
    from datetime import datetime
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    S = sessionmaker(bind=e)
    s = S()
    s.add(EmpresaCVM(ticker="OPCT3", cnpj="1", codigo_cvm="1", nome="X", atualizado_em=datetime.utcnow()))
    s.add(Tese(id=6, ticker="MATD3", racional="x", data_criacao=date(2026, 1, 1), status="ATIVA"))
    s.commit()
    with patch("carteira_clean_web.backend.db.session.get_session", S), patch.object(wl, "_get_cotacao", return_value=None):
        yield s
    s.close()


def _usar(nome, **k):
    async def f():
        async with Client(cn._montar(None)) as c:
            return (await c.call_tool(nome, k)).data
    return asyncio.run(f())


def _ferramentas():
    async def f():
        async with Client(cn._montar(None)) as c:
            return {t.name: t for t in await c.list_tools()}
    return asyncio.run(f())


# ─── O que ele pode fazer ───────────────────────────────────────────────────

def test_le_tudo_e_so_grava_o_combinado():
    fs = _ferramentas()
    assert {n for n, t in fs.items() if not (t.annotations and t.annotations.readOnlyHint)} == ACOES
    assert {"obter_posicoes", "situacao_da_tese", "ler_documento_oficial"} <= set(fs)
    assert {n for n in ACOES if fs[n].annotations.destructiveHint} == {"remover_da_watchlist", "atualizar_tese", "responder_tese"}
    assert not any("aprovar" in n or "excluir" in n or "evento" in n and n != "consultar_eventos_corporativos" for n in fs)


def test_o_servidor_antigo_continua_so_leitura():
    async def f():
        async with Client(cn.leitura) as c:
            return {t.name for t in await c.list_tools()}
    assert not ACOES & asyncio.run(f())


def test_inclui_na_watchlist_e_registra(db):
    assert _usar("incluir_na_watchlist", ticker="opct3", preco_de_entrada=7.7)["acao"] == "incluido"
    assert "erro" in _usar("incluir_na_watchlist", ticker="PCT33")
    db.expire_all()
    assert [w.ticker for w in db.query(WatchlistItem)] == ["OPCT3"]
    r = rota.listar_acoes(db)
    assert [(a["acao"], a["deu_certo"]) for a in r] == [("incluir_na_watchlist", False), ("incluir_na_watchlist", True)]
    assert r[1]["dados"] == {"ticker": "opct3", "preco_de_entrada": 7.7} and "PCT33" in r[0]["detalhe"]


def test_encerrar_tese_exige_licao(db):
    assert "erro" in _usar("responder_tese", tese_id=6, resposta="ENCERRAR")
    assert "erro" in _usar("responder_tese", tese_id=99, resposta="MANTER")
    assert _usar("responder_tese", tese_id=6, resposta="ENCERRAR", comentario="Entrei cedo.")["situacao_da_tese"] == "ENCERRADA"
    assert "encerrada" in _usar("responder_tese", tese_id=6, resposta="MANTER")["erro"]
    assert db.query(AcaoConector).count() == 4


def test_diario_nao_vira_lancamento_e_alerta_e_conferido(db):
    _usar("anotar_no_diario", ticker="OPCT3", acao="COMPRA", racional="fusão", preco=8.2)
    assert db.query(Evento).count() == 0
    assert "erro" in _usar("criar_alerta", ticker="OPCT3", tipo="RSI", condicao="<=", valor=300)
    _usar("criar_alerta", ticker="OPCT3", tipo="preco", condicao="<=", valor=7.7)
    assert [(a.ativo, a.valor_gatilho) for a in db.query(Alerta)] == [("OPCT3", 7.7)]


def test_falha_inesperada_nao_vaza_detalhe(db):
    with patch.object(cn.p, "fn_remover_watchlist", side_effect=RuntimeError("senha=123")):
        r = _usar("remover_da_watchlist", ticker="X")
    assert "senha" not in json.dumps(r) and db.query(AcaoConector).one().deu_certo == 0


# ─── Quem entra ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("claims,entra", [
    ({}, True), ({"email": "DONO@x.com"}, True), ({"email": "outro@x.com"}, False), ({"email": None}, False),
    ({"email_verified": "false"}, False), ({"email_verified": None}, False), ({"aud": "outro-app"}, False),
])
def test_so_a_conta_do_dono_entra(claims, entra):
    c = {"aud": "app", "email": "dono@x.com", "email_verified": "true", **claims}
    t = AccessToken(token="t", client_id="1", scopes=[], claims=c)
    with patch.object(GoogleTokenVerifier, "verify_token", AsyncMock(return_value=t)):
        assert (asyncio.run(cn.SoODono("Dono@x.com", "app").verify_token("t")) is not None) is entra


def test_token_recusado_pelo_google_nao_entra():
    with patch.object(GoogleTokenVerifier, "verify_token", AsyncMock(return_value=None)):
        assert asyncio.run(cn.SoODono("d", "a").verify_token("t")) is None


@pytest.fixture
def site(tmp_path, monkeypatch):
    import fastmcp
    monkeypatch.setattr(fastmcp.settings, "home", tmp_path)
    with TestClient(cn.criar_app(SITE, "id-google", "segredo", "dono@x.com"), base_url=SITE) as c:
        yield c


def test_sem_login_devolve_401_e_diz_onde_entrar(site):
    for cab in ({}, {"Authorization": "Bearer qualquer"}):
        r = site.post("/conector/mcp", json={}, headers=cab)
        assert r.status_code == 401
    onde = r.headers["www-authenticate"].split('resource_metadata="')[1].split('"')[0]
    recurso = site.get(urlparse(onde).path).json()
    assert recurso["resource"] == f"{SITE}/conector/mcp"
    servidor = recurso["authorization_servers"][0].rstrip("/")
    meta = site.get(f"/.well-known/oauth-authorization-server{urlparse(servidor).path}").json()
    for k in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        assert meta[k].startswith(f"{SITE}/conector/")


def _cadastrar(site, volta):
    return site.post("/conector/register", json={"client_name": "Claude", "redirect_uris": [volta],
                                                  "grant_types": ["authorization_code", "refresh_token"],
                                                  "response_types": ["code"], "token_endpoint_auth_method": "none"})


def _autorizar(site, cid, volta):
    return site.get("/conector/authorize", follow_redirects=False, params={
        "client_id": cid, "redirect_uri": volta, "response_type": "code", "state": "s",
        "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", "code_challenge_method": "S256"})


def test_login_mostra_consentimento_e_vai_ao_google_com_o_retorno_certo(site):
    volta = "https://claude.ai/api/mcp/auth_callback"
    r = _autorizar(site, _cadastrar(site, volta).json()["client_id"], volta)
    assert r.status_code in (302, 307) and "/conector/consent" in r.headers["location"]
    pagina = site.get(r.headers["location"])
    import re
    campos = dict(re.findall(r'name="(\w+)" value="([^"]*)"', pagina.text))
    acao = re.search(r'<form[^>]*action="([^"]*)"', pagina.text)
    destino = acao.group(1) if acao and acao.group(1) else r.headers["location"]
    r = site.post(destino, data={**campos, "action": "approve"}, follow_redirects=False)
    google = urlparse(r.headers["location"])
    q = parse_qs(google.query)
    assert google.netloc == "accounts.google.com" and q["redirect_uri"] == [f"{SITE}/conector/auth/callback"]
    assert "segredo" not in r.headers["location"] and "openid" in q["scope"][0]


def test_retorno_para_outro_site_e_recusado(site):
    volta = "https://site.mau/roubar"
    r = _cadastrar(site, volta)
    if r.status_code < 400:
        r = _autorizar(site, r.json()["client_id"], volta)
        assert "site.mau" not in r.headers.get("location", "") and r.status_code >= 400


def test_sem_as_chaves_o_conector_nao_liga(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    assert cn.do_ambiente() is None
