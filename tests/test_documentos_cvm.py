"""
tests/test_documentos_cvm.py — Documentos da CVM em minutos (RAD), mapa
oficial ticker→empresa, conferência semanal e agenda de resultados.

As linhas do RAD e os textos de calendário são recortes reais de 22/12/2026.
"""
import io
import zipfile
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from carteira_clean_web.backend.db.models import (
    Ativo, Base, DocumentoCVM, EmpresaCVM, EventoCorporativo, JobRun, ObservacaoFeed, WatchlistItem,
)
from carteira_clean_web.backend.engine import documentos_cvm as dc
from carteira_clean_web.backend.engine import varredura_feed as vf

HOJE = date(2026, 12, 22)


def _linha(cod="02569-0", nome="HOSPITAL MATER DEI S.A.", cat="Fato Relevante", assunto="Cancelamento de ações",
           entrega="22/12/2026 08:27", status="Ativo", ver="1", prot="1603597"):
    return "$&".join([
        cod, nome, cat, " - ", f"<spanOrder>{assunto}</spanOrder> - ",
        "<spanOrder>20261222</spanOrder> 22/12/2026", f"<spanOrder>20261222</spanOrder> {entrega}", status, ver, "AP",
        f"<i onclick=OpenPopUpVer('frmExibirArquivoIPEExterno.aspx?NumeroProtocoloEntrega={prot}')> </i>"
        f"<i onclick=OpenDownloadDocumentos('1128303','{ver}','{prot}','IPE')> </i>", assunto, "",
    ])


_FRE = "$&".join([
    "02235-7", "ALLOS S.A.", "FRE - Formulário de Referência", " - ", "<spanOrder></spanOrder> - ",
    "<spanOrder>20261231</spanOrder> 2026", "<spanOrder>20261222</spanOrder> 22/12/2026 09:33", "Ativo", "11", "RE",
    "<i onclick=OpenPopUpVer('frmGerenciaPaginaFRE.aspx?NumeroSequencialDocumento=163246&CodigoTipoInstituicao=1')> </i>"
    "<i onclick=OpenDownloadDocumentos('163246','11','022357FRE202620261100163246-61','')> </i>", "", "",
])


@pytest.fixture
def Session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 't.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine)
    with patch.object(dc, "get_session", side_effect=lambda: S()), \
         patch("carteira_clean_web.backend.engine.ingestao_utils.get_session", side_effect=lambda: S()):
        yield S


def _seed(S, carteira=("MATD3",), watchlist=()):
    codigos = {"MATD3": "25690", "ALOS3": "22357", "RDOR3": "24821"}
    db = S()
    for t in carteira:
        db.add(Ativo(ticker=t, composite="Gerida"))
    for t in watchlist:
        db.add(WatchlistItem(ticker=t, preco_alvo=10, ativo=1))
    for t, c in codigos.items():
        db.add(EmpresaCVM(ticker=t, cnpj="1", codigo_cvm=c, nome=t, atualizado_em=datetime.utcnow()))
    db.commit()
    db.close()


# ─── RAD: leitura ───────────────────────────────────────────────────────────

def test_parse_rad_le_documento_com_hora_e_link():
    d = dc.parse_rad(_linha())[0]
    assert d["codigo_cvm"] == "25690"
    assert d["entregue_em"] == datetime(2026, 12, 22, 8, 27)
    assert d["assunto"] == "Cancelamento de ações"
    assert "numProtocolo=1603597" in d["url"] and "numSequencia=1128303" in d["url"]


def test_parse_rad_documento_estruturado_abre_no_visualizador():
    d = dc.parse_rad(_FRE)[0]
    assert d["codigo_cvm"] == "22357" and d["versao"] == 11 and d["assunto"] is None
    assert d["url"].endswith("frmGerenciaPaginaFRE.aspx?NumeroSequencialDocumento=163246&CodigoTipoInstituicao=1")


def test_parse_rad_ignora_cancelado_e_dia_vazio():
    assert dc.parse_rad(_linha(status="Cancelado")) == []
    assert dc.parse_rad("") == []


def test_parse_rad_formato_novo_falha_alto_em_vez_de_devolver_vazio():
    with pytest.raises(dc.RadIndisponivel):
        dc.parse_rad("qualquer$&coisa&*outra")


def _sessao_http(pagina, resposta=None):
    s = MagicMock()
    s.headers = {}
    s.get.return_value.text = pagina
    s.post.return_value.json.return_value = resposta
    return s


@pytest.mark.parametrize("pagina,resposta", [
    ('<input id="hdnHabilitaCaptcha" value="S" />', None),
    ("<html>outra página</html>", None),
    ('<input id="hdnHabilitaCaptcha" value="N" />', {"d": {"SolicitarCaptcha": "S", "dados": ""}}),
    ('<input id="hdnHabilitaCaptcha" value="N" />', {"d": {"temErro": True, "msgErro": "x"}}),
    ('<input id="hdnHabilitaCaptcha" value="N" />', {"outra": 1}),
])
def test_consultar_rad_para_com_captcha_ou_mudanca(pagina, resposta):
    s = _sessao_http(pagina, resposta)
    with patch.object(dc.requests, "Session", return_value=s), pytest.raises(dc.RadIndisponivel):
        dc._consultar_rad(HOJE, HOJE)
    if resposta is None:
        s.post.assert_not_called()  # com captcha, nem tenta a consulta


# ─── RAD: gravação ──────────────────────────────────────────────────────────

def test_coletar_grava_so_acompanhados_e_nao_duplica(Session):
    _seed(Session, carteira=("MATD3",), watchlist=("RDOR3",))
    bruto = "&*".join([
        _linha(), _linha(cod="02482-1", nome="REDE D'OR", prot="2"), _linha(cod="99999-9", nome="OUTRA", prot="3"),
    ])
    with patch.object(dc, "_consultar_rad", return_value=bruto):
        r1 = dc.coletar_documentos_rad(hoje=HOJE)
        r2 = dc.coletar_documentos_rad(hoje=HOJE)
    assert (r1["consultados"], r1["linhas_gravadas"], r2["linhas_gravadas"]) == (3, 2, 0)
    assert {d.ticker for d in Session().query(DocumentoCVM).all()} == {"MATD3", "RDOR3"}


def test_coletar_versao_nova_do_mesmo_documento_entra(Session):
    _seed(Session)
    with patch.object(dc, "_consultar_rad", side_effect=[_linha(), _linha(ver="2")]):
        dc.coletar_documentos_rad(hoje=HOJE)
        assert dc.coletar_documentos_rad(hoje=HOJE)["linhas_gravadas"] == 1


@pytest.mark.parametrize("ultimo_utc,esperado", [
    (None, date(2026, 12, 19)),                              # 1ª vez
    (datetime(2026, 12, 19, 2, 45), date(2026, 12, 18)),     # sexta 23h45 em Brasília → cobre o fim de semana
    (datetime(2026, 12, 22, 14, 0), date(2026, 12, 22)),     # mesma manhã
    (datetime(2026, 11, 1, 14, 0), date(2026, 12, 12)),      # parada longa: limite de 10 dias
])
def test_janela_retoma_da_ultima_coleta_que_funcionou(Session, ultimo_utc, esperado):
    db = Session()
    if ultimo_utc:
        db.add(JobRun(job=dc.JOB_RAD, iniciado_em=ultimo_utc, status="sucesso"))
        db.add(JobRun(job=dc.JOB_RAD, iniciado_em=datetime(2026, 12, 22, 14, 5), status="erro"))
        db.commit()
    assert dc._desde(HOJE) == esperado


def test_falhas_seguidas_zera_no_sucesso(Session):
    db = Session()
    for i, st in enumerate(["erro", "sucesso", "erro", "erro"]):
        db.add(JobRun(job=dc.JOB_RAD, iniciado_em=datetime(2026, 12, 22, 10, i), status=st))
    db.commit()
    assert dc.falhas_seguidas() == 2


# ─── Mapa oficial ───────────────────────────────────────────────────────────

def _zip_fca():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("fca_cia_aberta_geral_2026.csv",
                   "CNPJ_Companhia;Codigo_CVM\n16.676.520/0001-59;025690\n11.111.111/0001-11;000999\n".encode("latin-1"))
        z.writestr("fca_cia_aberta_valor_mobiliario_2026.csv", (
            "CNPJ_Companhia;Nome_Empresarial;Codigo_Negociacao;Data_Fim_Negociacao\n"
            "16.676.520/0001-59;HOSPITAL MATER DEI S.A.;MATD3;\n"
            "11.111.111/0001-11;ENCERRADA S.A.;VELH3;2020-01-01\n"
            "11.111.111/0001-11;SEM TICKER S.A.;;\n").encode("latin-1"))
    return buf.getvalue()


def test_mapa_oficial_preenche_cnpj_vazio_sem_sobrescrever(Session):
    db = Session()
    db.add_all([Ativo(ticker="MATD3", composite="Gerida"), Ativo(ticker="ITUB3", composite="Gerida", cnpj_cvm="manual")])
    db.commit()
    with patch.object(dc, "_baixar_fca", return_value=_zip_fca()):
        # 1 do cadastro + a Aura, que não informa o código de negociação lá
        assert dc.atualizar_mapa_cvm(2026)["linhas_gravadas"] == 2
        dc.atualizar_mapa_cvm(2026)  # idempotente
    db = Session()
    assert db.query(EmpresaCVM).filter_by(ticker="MATD3").one().codigo_cvm == "25690"
    assert {a.ticker: a.cnpj_cvm for a in db.query(Ativo).all()} == {"MATD3": "16676520000159", "ITUB3": "manual"}


# ─── Conferência semanal ────────────────────────────────────────────────────

def _df_ipe(**extra):
    base = {"Codigo_CVM": "25690", "Nome_Companhia": "HOSPITAL MATER DEI S.A.", "Categoria": "Fato Relevante",
            "Tipo": "", "Especie": "", "Assunto": "x", "Data_Entrega": str(date.today()), "Data_Referencia": "2026-12-22",
            "Versao": "1", "Link_Download": "https://x/?numProtocolo=1603597&numVersao=1"}
    return pd.DataFrame([{**base, **extra}])


def test_conferencia_reconhece_o_que_o_rad_ja_trouxe_e_grava_o_que_faltou(Session):
    _seed(Session)
    with patch.object(dc, "_consultar_rad", return_value=_linha()):
        dc.coletar_documentos_rad(hoje=HOJE)
    assert dc.conferir_com_ipe(_df_ipe())["faltantes"] == 0
    assert dc.conferir_com_ipe(_df_ipe(Link_Download="https://x/?numProtocolo=777"))["faltantes"] == 1
    assert Session().query(DocumentoCVM).filter_by(protocolo="777").one().fonte == "ipe"


# ─── Agenda de resultados ───────────────────────────────────────────────────

_CAL_QUEBRADO = """Demonstrações Financeiras Anuais Completas e Demonstrações Financeiras Padronizadas – DFP relativas ao exercício social findo em
31/12/2026
04/03/2027
Demonstrações Financeiras Anuais traduzidas para o inglês, relativas ao exercício social findo em 31/12/2026
05/03/2027
Informações Trimestrais – ITR
Referentes ao 1º trimestre
13/05/2027
Referentes ao 2º trimestre
05/08/2027
Referentes ao 3º trimestre
09/11/2027
Informações Trimestrais traduzidas para o inglês
Referentes ao 1º trimestre
18/05/2027
Assembleia Geral Ordinária"""

_CAL_CORRIDO = """Demonstrações Financeiras Anuais Completas e Demonstrações Financeiras
Padronizadas – DFP relativas ao exercício social findo em 31/12/2025 22/03/2026
Informações Trimestrais – ITR
Referentes ao 1º trimestre 06/05/2026
Referentes ao 2º trimestre 12/08/2026
Referentes ao 3º trimestre 09/11/2026
Assembleia Geral Ordinária
Apresentação Pública sobre Divulgação de Resultados
Referentes ao 1º trimestre 07/05/2026"""


@pytest.mark.parametrize("texto,datas", [
    (_CAL_QUEBRADO, [date(2027, 3, 4), date(2027, 5, 13), date(2027, 8, 5), date(2027, 11, 9)]),
    (_CAL_CORRIDO, [date(2026, 3, 22), date(2026, 5, 6), date(2026, 8, 12), date(2026, 11, 9)]),
    ("documento sem o formulário padrão", []),
])
def test_parse_calendario(texto, datas):
    assert [d for d, _ in dc.parse_calendario(texto)] == datas


def test_agenda_usa_o_calendario_mais_recente_e_conta_falha(Session):
    _seed(Session, carteira=("MATD3", "ALOS3"))
    cal = {"Categoria": "Calendário de Eventos Corporativos", "Data_Referencia": "2027-12-31"}
    df = pd.concat([
        _df_ipe(**cal, Data_Entrega="2026-12-01", Link_Download="velho"),
        _df_ipe(**cal, Data_Entrega="2026-12-10", Link_Download="novo"),
        _df_ipe(**cal, Codigo_CVM="22357", Link_Download="quebrado"),
    ])
    with patch.object(dc, "_baixar_pdf", side_effect=lambda u: u), \
         patch.object(dc, "_texto_pdf", side_effect=lambda u: {"novo": _CAL_QUEBRADO, "velho": _CAL_CORRIDO}.get(u, "")):
        r = dc.atualizar_agenda(df)
        dc.atualizar_agenda(df)  # não duplica
    assert r == {"linhas_gravadas": 4, "linhas_invalidas": 1}
    evs = Session().query(EventoCorporativo).all()
    assert len(evs) == 4 and {e.ticker for e in evs} == {"MATD3"}
    assert min(e.data_evento for e in evs) == date(2027, 3, 4)


# ─── Sala de Comando ────────────────────────────────────────────────────────

def _doc(db, **k):
    base = dict(ticker="MATD3", protocolo="1", versao=1, categoria="Fato Relevante", assunto="Recompra",
                entregue_em=datetime.utcnow(), url="http://x", fonte="rad", coletado_em=datetime.utcnow())
    d = DocumentoCVM(**{**base, **k})
    db.add(d)
    db.commit()
    return d


def test_documento_novo_vai_ao_feed_uma_vez_com_link(Session):
    db = Session()
    d = _doc(db)
    assert vf._varrer_documentos(db, {"MATD3"}) == 1
    db.commit()
    assert vf._varrer_documentos(db, {"MATD3"}) == 0
    o = db.query(ObservacaoFeed).one()
    assert (o.categoria, o.referencia_id, o.ativo) == ("DOCUMENTO", d.id, "MATD3")
    assert "Recompra" in o.conteudo and "http://x" in o.fundamentos_json


@pytest.mark.parametrize("campos", [
    {"ticker": "WEGE3"},                                                   # não acompanhado
    {"categoria": "Reunião da Administração"},                             # burocrático
    {"categoria": "Dados Econômico-Financeiros", "tipo": "Relatório de Agente Fiduciário"},
    {"entregue_em": datetime.utcnow() - timedelta(days=30)},               # antigo
])
def test_documento_que_nao_interrompe(Session, campos):
    db = Session()
    _doc(db, **campos)
    assert vf._varrer_documentos(db, {"MATD3"}) == 0


def test_queda_da_fonte_avisa_uma_vez_e_avisa_a_volta(Session):
    db = Session()
    for erro in (None, "captcha", "captcha", None, None):
        vf.avisar_fonte_documentos(db, erro)
    textos = [o.conteudo for o in db.query(ObservacaoFeed).order_by(ObservacaoFeed.id)]
    assert len(textos) == 2 and "parou" in textos[0] and "voltou" in textos[1]


def test_queda_logo_na_primeira_execucao_tambem_avisa(Session):
    db = Session()
    vf.avisar_fonte_documentos(db, "captcha")
    assert db.query(ObservacaoFeed).count() == 1
