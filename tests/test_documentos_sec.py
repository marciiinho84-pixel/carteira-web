"""tests/test_documentos_sec.py — Documentos dos BDRs, sem rede."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.db.models import Base, DocumentoCVM, JobRun, ObservacaoFeed, Tese
from carteira_clean_web.backend.engine import documentos_sec as ds, ingestao_utils, varredura_feed as vf, vigia as vg

URL = "https://www.sec.gov/Archives/edgar/data/51143/000005114326000093/ibm.htm"


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    S = sessionmaker(bind=e, expire_on_commit=False)
    s = S()
    s.add(Tese(id=3, ticker="IBMB34", racional="x", data_criacao=date(2026, 1, 1), status="ATIVA"))
    s.commit()
    with patch.object(ds, "get_session", S), patch.object(ingestao_utils, "get_session", S), patch.object(ds.time, "sleep"):
        yield s
    s.close()


def _lista(*linhas):
    campos = ("form", "items", "acceptanceDateTime", "accessionNumber", "primaryDocument", "reportDate")
    return {"filings": {"recent": {c: [l[i] for l in linhas] for i, c in enumerate(campos)}}}


def _f(form, itens="", quando="2026-10-21T20:19:17.000Z", n="0000051143-26-000093"):
    return (form, itens, quando, n, "ibm.htm", "2026-09-30")


def test_traduz_assunto_hora_e_endereco():
    d, = ds.ler_lista(_lista(_f("8-K", "2.02,9.01")), 51143, date(2026, 10, 1))
    assert d["assunto"] == "resultado do período" and d["categoria"] == ds.COMUNICADO and d["url"] == URL
    assert d["entregue_em"] == datetime(2026, 10, 21, 17, 19, 17)  # Brasília


@pytest.mark.parametrize("form,itens,entra", [
    ("4", "", False), ("424B5", "", False), ("8-K", "9.01", False), ("8-K", "5.03,5.07,9.01", False),
    ("8-K", "5.07,1.01", True), ("6-K", "", True), ("10-Q", "", True), ("8-K/A", "2.02", True)])
def test_so_o_que_importa(form, itens, entra):
    assert bool(ds.ler_lista(_lista(_f(form, itens)), 1, date(2026, 10, 1))) is entra


def test_antigo_fica_de_fora():
    assert ds.ler_lista(_lista(_f("10-Q")), 1, date(2026, 10, 22)) == []


def test_coleta_nao_repete_e_so_do_que_acompanha(db):
    agora = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.000Z")
    with patch.object(ds, "_baixar_lista", return_value=_lista(_f("8-K", "2.02", agora))) as b:
        assert ds.coletar(["PETR4"])["linhas_gravadas"] == 1 and ds.coletar(["PETR4"])["linhas_gravadas"] == 0
        assert {c.args[0] for c in b.call_args_list} == {51143}
        ds.coletar(["MSFT34"])
        assert {c.args[0] for c in b.call_args_list} == {51143, 789019}
    assert db.query(DocumentoCVM).filter_by(ticker="IBMB34").one().fonte == "sec"


def test_uma_empresa_fora_do_ar_nao_para_as_outras_mas_todas_sim(db):
    agora = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.000Z")
    with patch.object(ds, "_baixar_lista", side_effect=[requests.ConnectionError(), _lista(_f("10-Q", "", agora))]):
        r = ds.coletar(["MSFT34"])
    assert r["linhas_gravadas"] == 1 and len(r["falhas"]) == 1
    with patch.object(ds, "_baixar_lista", side_effect=requests.ConnectionError()), pytest.raises(RuntimeError):
        ds.coletar([])
    assert db.query(JobRun).order_by(JobRun.id.desc()).first().status == "erro"


def test_aviso_na_sala_diz_sec(db):
    db.add(DocumentoCVM(ticker="IBMB34", protocolo="1", versao=1, categoria=ds.COMUNICADO, tipo="8-K", assunto="resultado do período",
                        entregue_em=datetime.now(), url=URL, fonte="sec", coletado_em=datetime.utcnow()))
    db.commit()
    assert vf._varrer_documentos(db, {"IBMB34"}) == 1
    db.flush()
    assert "resultado do período (entregue à SEC em" in db.query(ObservacaoFeed).one().conteudo


ENTREGA = """<SEC-HEADER>x</SEC-HEADER><DOCUMENT><TYPE>8-K<TEXT><html><title>t</title><p>Item 2.02 Results</p></html></TEXT></DOCUMENT>
<DOCUMENT><TYPE>EX-10.1<TEXT><p>contrato enorme</p></TEXT></DOCUMENT>
<DOCUMENT><TYPE>EX-99.1<TEXT><style>a{}</style><ix:header>oculto</ix:header><table><tr><td>Revenue</td><td>$17,200</td></tr></table>
<p>Revenue grew 8&#160;percent &amp; cash rose.</p></TEXT></DOCUMENT><DOCUMENT><TYPE>EX-101.SCH<TEXT>dados</TEXT></DOCUMENT>"""


def test_texto_traz_o_comunicado_e_o_anexo_99():
    t = ds.extrair_partes(ENTREGA)
    assert "Item 2.02 Results" in t and "Revenue $17,200" in t and "grew 8 percent & cash rose." in t
    assert not any(x in t for x in ("contrato enorme", "oculto", "dados", "a{}", "<"))


def test_sem_contato_nao_acessa_a_sec(monkeypatch):
    monkeypatch.delenv("SEC_CONTATO", raising=False)
    with patch.object(ds.requests, "get") as g, pytest.raises(RuntimeError):
        ds.baixar_texto(URL)
    g.assert_not_called()
    assert not vg._interessa(SimpleNamespace(fonte="sec", categoria=ds.COMUNICADO))


def test_com_contato_identifica_e_le_so_a_sec(monkeypatch):
    monkeypatch.setenv("SEC_CONTATO", "contato@exemplo.test")
    r = MagicMock()
    r.__enter__.return_value.iter_content.return_value = [ENTREGA.encode()]
    with patch.object(ds.requests, "get", return_value=r) as g:
        assert "Revenue" in ds.baixar_texto(URL)
        assert g.call_args.args[0].endswith("/000005114326000093/0000051143-26-000093.txt")
        assert "contato@exemplo.test" in g.call_args.kwargs["headers"]["User-Agent"]
        with pytest.raises(ValueError):
            ds.baixar_texto("https://site.mau/Archives/edgar/data/1/000005114326000093/x")
        m = vg.material_do_documento(SimpleNamespace(id=1, fonte="sec", url=URL, categoria=ds.COMUNICADO, tipo="8-K",
                                                     assunto="resultado do período", entregue_em=datetime(2026, 10, 21)))
    assert "Revenue" in m.texto and "resultado do período" in m.titulo
    assert vg._interessa(SimpleNamespace(fonte="sec", categoria=ds.COMUNICADO))
    assert not vg._interessa(SimpleNamespace(fonte="sec", categoria=ds.BALANCO))
