"""tests/test_documentos_oficiais.py — Documentos da CVM sob demanda e watchlist
por comando, sem rede e sem IA."""
import asyncio
import io
import json
import os
import time
import zipfile
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.api.routers import maestro_chat as chat, watchlist as wl
from carteira_clean_web.backend.db.models import Base, EmpresaCVM, WatchlistItem
from carteira_clean_web.backend.engine import documentos_oficiais as do
from carteira_clean_web.backend.mcp.tools import portfolio as mt

HOJE = datetime.now(do._BRT).date()
LINK = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo={}&x=1"


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e, expire_on_commit=False)
    x = s()
    x.add(EmpresaCVM(ticker="OPCT3", cnpj="1", codigo_cvm="25500", nome="OCEANPACT", atualizado_em=datetime.utcnow()))
    x.commit()
    with patch.object(do, "get_session", s), patch("carteira_clean_web.backend.db.session.get_session", s), \
         patch.object(wl, "_get_cotacao", return_value=None):
        do._rad_cache.clear()
        yield x
    x.close()


def _zip(*linhas):
    cab = "CNPJ_Companhia;Nome_Companhia;Codigo_CVM;Data_Referencia;Categoria;Tipo;Especie;Assunto;Data_Entrega;Versao;Link_Download"
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("ipe.csv", "\n".join([cab, *linhas]).encode("latin-1"))
    return b.getvalue()


def _linha(prot, dias, cat="Fato Relevante", tipo="", assunto="Venda de navio", codigo="025500"):
    return f"1;EMPRESA;{codigo};x;{cat};{tipo};;{assunto};{HOJE - timedelta(days=dias)};1;{LINK.format(prot)}"


@pytest.fixture
def cvm(db, tmp_path, monkeypatch):
    monkeypatch.setenv("CACHE_DIR", str(tmp_path))
    zips = _zip(
        _linha(1, 40, "Dados Econômico-Financeiros", "Press-release", "Release 3T26"),
        _linha(2, 39, "Dados Econômico-Financeiros", "Press-release", "Release 3T26 (Inglês)"),
        _linha(3, 20), _linha(4, 20, codigo="1"), _linha(5, 15, "Assembleia"), _linha(6, 500))
    resp = SimpleNamespace(content=zips, raise_for_status=lambda: None)
    rad = [{"protocolo": "7", "codigo_cvm": "25500", "entregue_em": datetime.now(), "categoria": "Comunicado ao Mercado",
            "tipo": None, "assunto": "Venda concluída", "url": LINK.format(7)},
           {"protocolo": "8", "codigo_cvm": "25500", "entregue_em": datetime.now(), "categoria": "ITR", "tipo": None,
            "assunto": None, "url": "https://www.rad.cvm.gov.br/ENET/tela"}]
    with patch.object(do.requests, "get", return_value=resp) as baixar, \
         patch.object(do, "_consultar_rad", return_value="x") as consulta, patch.object(do, "parse_rad", return_value=rad):
        yield SimpleNamespace(baixar=baixar, consulta=consulta, pasta=tmp_path)


# ─── Lista ──────────────────────────────────────────────────────────────────

def test_lista_junta_arquivo_e_consulta_do_dia_sem_formalidade(cvm):
    r = do.listar("opct3")
    assert [d["protocolo"] for d in r["documentos"]] == ["7", "3", "1"] and "aviso" not in r
    assert all("url" not in d for d in r["documentos"])


def test_arquivo_e_consulta_ficam_guardados(cvm):
    do.listar("OPCT3"); n = cvm.baixar.call_count; do.listar("OPCT3")
    assert cvm.baixar.call_count == n and cvm.consulta.call_count == 1


def test_cvm_fora_do_ar_usa_o_arquivo_anterior_e_avisa(cvm):
    do.listar("OPCT3")
    for f in cvm.pasta.iterdir():
        os.utime(f, (time.time() - 99999,) * 2)
    do._rad_cache.clear()
    cvm.baixar.side_effect = requests.ConnectionError()
    cvm.consulta.side_effect = do.RadIndisponivel("captcha")
    r = do.listar("OPCT3")
    assert [d["protocolo"] for d in r["documentos"]] == ["3", "1"] and "pode faltar" in r["aviso"]


def test_ativo_sem_cadastro_na_cvm(cvm):
    assert "BDR" in do.listar("NVDC34")["erro"] and cvm.baixar.call_count == 0


# ─── Leitura ────────────────────────────────────────────────────────────────

def _pdf(paginas):
    return patch("pypdf.PdfReader", return_value=SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda t=t: t) for t in paginas]))


def test_le_so_protocolo_da_propria_empresa(cvm):
    with patch.object(do, "_baixar_pdf", return_value=b"") as baixar, _pdf(["a" * 300]):
        assert "não é de um documento de OPCT3" in do.ler("OPCT3", "4")["erro"]
        assert "erro" in do.ler("OPCT3", "https://site.mau/x.pdf")
        baixar.assert_not_called()
        r = do.ler("OPCT3", "1")
    baixar.assert_called_once_with(LINK.format(1))
    assert r["texto"].startswith("[página 1]") and "paginas_nao_mostradas" not in r


def test_documento_longo_traz_abertura_foco_e_diz_o_que_faltou(cvm):
    pags = ["Capa " * 1500, "Mensagem " * 800] + ["Texto institucional. " * 400] * 8
    pags[7] = "Dívida Líquida 4.939 EBITDA 1.888 endividamento " * 100
    with patch.object(do, "_baixar_pdf", return_value=b""), _pdf(pags):
        r = do.ler("OPCT3", "1", foco="endividamento")
        assert "[página 8]" in r["texto"] and "[página 1]" in r["texto"] and len(r["texto"]) < 41_000
        assert r["paginas_nao_mostradas"] and 8 not in r["paginas_nao_mostradas"]
        assert do.ler("OPCT3", "1", paginas=[4, 99])["texto"].startswith("[página 4]")


def test_pdf_escaneado_ou_quebrado_vira_aviso(cvm):
    with patch.object(do, "_baixar_pdf", return_value=b""), _pdf([" "]):
        assert "imagem" in do.ler("OPCT3", "1")["erro"]
    with patch.object(do, "_baixar_pdf", side_effect=OSError()):
        assert "Não consegui abrir" in do.ler("OPCT3", "1")["erro"]


# ─── Watchlist por comando ──────────────────────────────────────────────────

def _ativos(db):
    db.expire_all()
    return [(w.ticker, w.preco_alvo) for w in db.query(WatchlistItem).filter_by(ativo=1)]


def test_inclui_sem_preco_depois_completa_sem_duplicar(db):
    r = mt.fn_incluir_watchlist("opct3")
    assert r["acao"] == "incluido" and len(r["o_app_vai_avisar"]) == 1
    assert mt.fn_incluir_watchlist("OPCT3")["acao"] == "ja_estava"
    r = mt.fn_incluir_watchlist("OPCT3", preco_alvo=7.7, motivo="fusão")
    assert r["acao"] == "atualizado" and len(r["o_app_vai_avisar"]) == 2 and _ativos(db) == [("OPCT3", 7.7)]


@pytest.mark.parametrize("args", [("PCT33",), ("",), ("OPCT3", -1), ("OPCT3", 7, 8)])
def test_codigo_errado_ou_preco_invalido_nao_grava(db, args):
    assert "erro" in mt.fn_incluir_watchlist(*args) and _ativos(db) == []


def test_remove_e_avisa_se_nao_estava(db):
    mt.fn_incluir_watchlist("OPCT3")
    assert mt.fn_remover_watchlist("opct3")["acao"] == "removido" and _ativos(db) == []
    assert "erro" in mt.fn_remover_watchlist("OPCT3")


def test_tela_aceita_item_sem_preco_de_entrada(db):
    app = FastAPI(); app.include_router(wl.router); app.dependency_overrides[get_db] = lambda: db
    api = TestClient(app)
    r = api.post("/watchlist", json={"ticker": "OPCT3"})
    assert r.status_code == 201 and r.json()["sinal"] is None and r.json()["preco_alvo"] is None
    assert api.get("/watchlist").json()[0]["distancia_alvo_pct"] is None
    assert api.put(f"/watchlist/{r.json()['id']}", json={"stop_loss": 5}).status_code == 200
    assert api.post("/watchlist", json={"ticker": "X", "preco_alvo": 0}).status_code == 422


@pytest.mark.parametrize("cot,alvo,s", [(7, 8, "NA_ZONA"), (8.2, 8, "PROXIMO"), (9, 8, "ACIMA"), (None, 8, "SEM_DADOS"), (9, None, None)])
def test_sinal_unico_para_tela_e_maestro(cot, alvo, s):
    assert wl._sinal(cot, alvo) == s


# ─── Rascunho fora da resposta ──────────────────────────────────────────────

def _conversar(*passos):
    fila = list(passos)
    conversa = SimpleNamespace(passo=lambda: fila.pop(0), resultados=lambda r: None)
    salvas = []

    async def tudo():
        return [json.loads(e[6:]) async for e in chat._stream_chat(chat.ChatRequest(messages=[{"role": "user", "content": "x"}]))]
    with patch.object(chat.llm, "abrir_conversa", return_value=conversa), patch.object(chat, "_modelo_escolhido", return_value="m"), \
         patch.object(chat, "_db_criar_ou_obter_conversa", return_value=(1, False)), patch.object(chat.gasto_ia, "registrar"), \
         patch.object(chat, "_dispatch_tool", return_value={}), \
         patch.object(chat, "_db_salvar_mensagens", side_effect=lambda c, u, a: salvas.append(a)):
        ev = asyncio.run(tudo())
    return "".join(e["delta"] for e in ev if e["type"] == "TEXT_MESSAGE_CONTENT"), salvas[0]


def _passo(texto, consulta=False):
    ch = [SimpleNamespace(id="1", name="obter_posicoes", input={})] if consulta else []
    return SimpleNamespace(textos=[texto] if texto else [], chamadas=ch, uso=None, aviso=None)


def test_anotacao_entre_consultas_nao_aparece_nem_e_gravada():
    tela, gravado = _conversar(_passo("Falta buscar o 3T26 e a alavancagem.", True), _passo("", True), _passo("**OPCT3** está em queda."))
    assert tela == gravado == "**OPCT3** está em queda."


def test_resposta_longa_junto_de_consulta_nao_se_perde():
    longa = "Análise completa. " * 50
    tela, gravado = _conversar(_passo(longa, True), _passo("Critérios gravados."))
    assert gravado == f"{longa}\n\nCritérios gravados." and longa in tela


def test_toda_ferramenta_tem_execucao():
    import inspect
    corpo = inspect.getsource(chat._dispatch_tool)
    assert [t["name"] for t in chat.TOOLS if f'"{t["name"]}":' not in corpo] == []


def test_no_maximo_tres_documentos_por_pergunta():
    def ler(n):
        return SimpleNamespace(textos=[], uso=None, aviso=None, chamadas=[
            SimpleNamespace(id=str(i), name="ler_documento_oficial", input={}) for i in range(n)])
    fila, devolvidos = [ler(2), ler(2), _passo("pronto")], []
    conversa = SimpleNamespace(passo=lambda: fila.pop(0), resultados=lambda r: devolvidos.extend(x for _, x in r))

    async def tudo():
        return [e async for e in chat._stream_chat(chat.ChatRequest(messages=[{"role": "user", "content": "x"}]))]
    with patch.object(chat.llm, "abrir_conversa", return_value=conversa), patch.object(chat, "_modelo_escolhido", return_value="m"), \
         patch.object(chat, "_db_criar_ou_obter_conversa", return_value=(1, False)), patch.object(chat.gasto_ia, "registrar"), \
         patch.object(chat, "_dispatch_tool", return_value={"texto": "ok"}) as d, patch.object(chat, "_db_salvar_mensagens"):
        asyncio.run(tudo())
    assert d.call_count == 3 and "Limite de 3" in devolvidos[3]["erro"]
