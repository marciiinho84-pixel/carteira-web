"""tests/test_vigia.py — O Vigia e o Crítico, sem chamar a IA de verdade."""
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.api.routers import teses
from carteira_clean_web.backend.db.models import (
    Base, DocumentoCVM, Investigacao, Noticia, ObservacaoFeed, Tese, TeseChamada, TesePergunta, UsoIA,
)
from carteira_clean_web.backend.engine import vigia as vg
from carteira_clean_web.backend.engine.varredura_feed import _emitir

AGORA = datetime.utcnow()
TEXTO = (
    "A dívida líquida encerrou o trimestre em R$ 1.200,0 milhões, contra R$ 1.000,0 milhões um ano antes.\n"
    "A Companhia aprovou o adita-\nmento dos contratos de locação com a controladora. " + "Texto de apoio. " * 30
)
CITA = {"trecho": "A dívida líquida encerrou o trimestre em R$ 1.200,0 milhões", "por_que": "a dívida subiu"}


def _l(efeito="NENHUM", citacoes=(), contas=(), perguntas=(), respostas=(), resumo=None):
    return {"efeito": efeito, "resumo": resumo or f"resumo {efeito}", "citacoes": list(citacoes),
            "contas": list(contas), "perguntas": list(perguntas), "respostas": list(respostas)}


def _ia(vigia, critico):
    def f(modelo, sistema, conteudo, origem):
        f.pedidos.append((modelo, sistema, conteudo, origem))
        r = vigia if origem == "vigia" else critico
        if isinstance(r, Exception):
            raise r
        return r
    f.pedidos = []
    return f


@pytest.fixture
def db():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    s = sessionmaker(bind=e)()
    s.add(Tese(id=6, ticker="MATD3", racional="Dívida em queda", data_criacao=date(2026, 1, 1), status="ATIVA"))
    s.commit()
    yield s
    s.close()


def _investigar(db, v, c, texto=TEXTO, **k):
    ia = _ia(v, c)
    return vg.investigar(db, db.get(Tese, 6), vg.Material("doc:1", "Fato Relevante", texto, **k), _emitir, ia), ia


def _doc(db, id, categoria="Fato Relevante", tipo=None, assunto=None, ticker="MATD3", coletado=None):
    db.add(DocumentoCVM(id=id, ticker=ticker, protocolo=str(id), versao=1, categoria=categoria, tipo=tipo, assunto=assunto,
                        entregue_em=AGORA, url=f"http://x/{id}", fonte="rad", coletado_em=coletado or datetime.utcnow() + timedelta(seconds=5)))
    db.commit()


# ─── Conferência ────────────────────────────────────────────────────────────

def test_citacao_verdadeira_passa_apesar_da_quebra_de_linha_do_pdf():
    r = vg.conferir(_l("ENFRAQUECE", [{"trecho": "aprovou o aditamento dos contratos de locação", "por_que": "x"}]), TEXTO)
    assert r["sustentada"] and not r["descartes"]


@pytest.mark.parametrize("trecho", ["A dívida líquida encerrou o trimestre em R$ 1.300,0 milhões", "dívida", ""])
def test_citacao_inventada_ou_curta_demais_cai(trecho):
    r = vg.conferir(_l("INVALIDA", [{"trecho": trecho, "por_que": "x"}]), TEXTO)
    assert not r["sustentada"] and r["citacoes"] == [] and len(r["descartes"]) == 1


@pytest.mark.parametrize("op,a,b,res,ok", [
    ("VARIACAO_PCT", 1000, 1200, 20.0, True), ("VARIACAO_PCT", 1000, 1200, 25.0, False),
    ("RAZAO", 1200, 1000, 1.2, True), ("DIFERENCA", 1200, 1000, 200, True), ("SOMA", 1200, 1000, 2200, True),
    ("RAZAO", 1200, 0, 1.0, False), ("DIFERENCA", 1200, 999, 201, False),  # 999 não está no texto
])
def test_conta_e_refeita(op, a, b, res, ok):
    r = vg.conferir(_l("ENFRAQUECE", [CITA], [{"descricao": "d", "operacao": op, "a": a, "b": b, "resultado": res}]), TEXTO)
    assert (len(r["contas"]) == 1) is ok and r["conta_errada"] is not ok


def test_conta_errada_avisa_no_resumo(db):
    ruim = _l("ENFRAQUECE", [CITA], [{"descricao": "d", "operacao": "SOMA", "a": 1200, "b": 1000, "resultado": 9}])
    inv, _ = _investigar(db, ruim, ruim)
    assert inv.resultado == "CHAMADA" and "não fechou" in inv.resumo


# ─── Decisão ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("v,c,esperado", [
    ("NENHUM", "NENHUM", "SEM_EFEITO"), ("REFORCA", "REFORCA", "REFORCA"),
    ("ENFRAQUECE", "ENFRAQUECE", "CHAMADA"), ("ENFRAQUECE", "INVALIDA", "CHAMADA"),
    ("ENFRAQUECE", "NENHUM", "DUVIDA"), ("REFORCA", "ENFRAQUECE", "DUVIDA"), ("NENHUM", "INVALIDA", "CHAMADA"),
])
def test_so_chama_quando_muda_a_tese(db, v, c, esperado):
    inv, _ = _investigar(db, _l(v, [CITA]), _l(c, [CITA]))
    assert inv.resultado == esperado
    assert (db.query(TeseChamada).count(), db.query(ObservacaoFeed).count()) == ((1, 1) if esperado == "CHAMADA" else (0, 0))
    assert db.get(Tese, 6).status == "ATIVA" and db.get(Tese, 6).racional == "Dívida em queda"


def test_conclusao_grave_sem_citacao_verdadeira_nao_chama(db):
    falsa = _l("INVALIDA", [{"trecho": "a companhia pediu recuperação judicial ontem", "por_que": "x"}])
    inv, _ = _investigar(db, falsa, falsa)
    assert inv.resultado == "DUVIDA" and "Descartei" in inv.resumo and db.query(TeseChamada).count() == 0
    inv, _ = _investigar(db, falsa, _l("NENHUM"))
    assert inv.resultado == "DUVIDA" and "resumo NENHUM" in inv.resumo and db.query(ObservacaoFeed).count() == 0


def test_divergencia_grave_mostra_os_dois_lados(db):
    inv, _ = _investigar(db, _l("NENHUM", resumo="é formalidade."), _l("INVALIDA", [CITA], resumo="a dívida dobrou."))
    assert inv.resumo == "a dívida dobrou. A outra leitura discorda: é formalidade."


def test_critico_nao_sabe_do_vigia_e_e_outro_modelo(db):
    _, ia = _investigar(db, _l("INVALIDA", [CITA], resumo="SEGREDO DO VIGIA"), _l())
    (m1, s1, c1, _), (m2, s2, c2, _) = ia.pedidos
    assert c1 == c2 and m1 != m2 and s1 != s2
    assert "SEGREDO" not in c2 and "vigia" not in (s2 + c2).lower()


# ─── Falhas ─────────────────────────────────────────────────────────────────

def test_pdf_sem_texto_nao_gasta_ia(db):
    inv, ia = _investigar(db, _l(), _l(), texto="  \n ")
    assert inv.resultado == "SEM_TEXTO" and ia.pedidos == []


def test_falha_da_ia_tenta_de_novo_ate_tres_vezes(db):
    vg._inicio(db)
    _doc(db, 1)
    ia = _ia(vg.FalhaIA("fora"), _l())
    with patch.object(vg, "_baixar_pdf"), patch.object(vg, "_ler_pdf", return_value=TEXTO), \
         patch.object(vg.investigar, "__defaults__", (ia,)):
        for _ in range(5):
            vg.rodar_documentos(db, _emitir)
    inv = db.query(Investigacao).one()
    assert (inv.resultado, inv.tentativas, len(ia.pedidos)) == ("ERRO", 3, 3) and "Desisti" in inv.resumo


def _resposta(stop="end_turn", texto=None):
    return SimpleNamespace(stop_reason=stop, usage=SimpleNamespace(input_tokens=1, output_tokens=1),
                           content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=texto or json.dumps(_l()))])


@pytest.mark.parametrize("r,ok", [
    (_resposta(), True), (_resposta("max_tokens"), False), (_resposta("refusal"), False),
    (_resposta("schema_enforcement_failed"), False), (_resposta(texto="oi"), False),
])
def test_resposta_incompleta_nunca_vira_conclusao_mas_o_gasto_conta(monkeypatch, r, ok):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "teste")
    with patch("anthropic.Anthropic") as cli, patch.object(vg.gasto_ia, "registrar") as reg:
        cli.return_value.messages.create.return_value = r
        if ok:
            assert vg._perguntar("m", "s", "c", "vigia")["efeito"] == "NENHUM"
        else:
            with pytest.raises(vg.FalhaIA):
                vg._perguntar("m", "s", "c", "vigia")
        reg.assert_called_once()


# ─── O que é lido ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("cat,tipo,assunto,ok", [
    ("Fato Relevante", None, "Aquisição", True),
    ("Fato Relevante", None, "Contratação de Formador de Mercado", False),
    ("Comunicado ao Mercado", "Outros", "Convite Reunião Interativa", False),
    ("Dados Econômico-Financeiros", "Press-release", "Release 4T25", True),
    ("Dados Econômico-Financeiros", "Press-release", "Release de Resultados (Inglês)", False),
    ("Dados Econômico-Financeiros", "Demonstrações Financeiras Anuais Completas", None, False),
    ("Reunião da Administração", "Conselho de Administração", "Contratos de locação", True),
    ("Reunião da Administração", "Conselho Fiscal", None, False),
    ("Assembleia", "AGE", "Mapa sintético", False), ("Calendário de Eventos Corporativos", None, None, False),
])
def test_filtro_sem_ia(cat, tipo, assunto, ok):
    assert vg._interessa(SimpleNamespace(fonte="rad", categoria=cat, tipo=tipo, assunto=assunto)) is ok


def _rodar_docs(db, ia=None):
    ia = ia or _ia(_l(), _l())
    with patch.object(vg, "_baixar_pdf"), patch.object(vg, "_ler_pdf", return_value=TEXTO), \
         patch.object(vg.investigar, "__defaults__", (ia,)):
        return vg.rodar_documentos(db, _emitir), ia


def test_estreia_ignora_o_acervo_e_cada_documento_e_lido_uma_vez(db):
    _doc(db, 1, coletado=AGORA - timedelta(days=2))
    assert _rodar_docs(db)[0] == 0
    _doc(db, 2); _doc(db, 3, ticker="WEGE3")  # sem tese: não lê
    assert _rodar_docs(db)[0] == 1 and _rodar_docs(db)[0] == 0
    assert [i.chave for i in db.query(Investigacao)] == ["doc:2"]


def test_limite_por_rodada_por_dia_e_fato_relevante_primeiro(db, monkeypatch):
    vg._inicio(db)
    for i in range(1, 7):
        _doc(db, i, "Comunicado ao Mercado")
    _doc(db, 9)
    assert _rodar_docs(db)[0] == 4
    assert "doc:9" in {i.chave for i in db.query(Investigacao)}
    monkeypatch.setattr(vg, "MAX_POR_DIA", 5)
    assert _rodar_docs(db)[0] == 1 and _rodar_docs(db)[0] == 0


def test_teto_do_mes_para_tudo(db):
    vg._inicio(db)
    _doc(db, 1)
    db.add(UsoIA(criado_em=datetime.utcnow(), origem="maestro", modelo="m", tokens_entrada=1, tokens_saida=1, custo_usd=30, custo_brl=150))
    db.commit()
    n, ia = _rodar_docs(db)
    assert n == 0 and ia.pedidos == []


def test_noticias_uma_leitura_por_dia_com_ressalva_de_manchete(db):
    vg._inicio(db)
    for i, pub in enumerate((datetime.utcnow(), AGORA - timedelta(days=90))):
        db.add(Noticia(ticker="MATD3", titulo=f"Mater Dei anuncia compra número {i}", fonte="Jornal", publicado_em=pub,
                       coletado_em=datetime.utcnow() + timedelta(seconds=5)))
    db.commit()
    cita = {"trecho": "Mater Dei anuncia compra número 0", "por_que": "x"}
    ia = _ia(_l("ENFRAQUECE", [cita]), _l("ENFRAQUECE", [cita]))
    with patch.object(vg.investigar, "__defaults__", (ia,)):
        assert vg.rodar_noticias(db, _emitir) == 1 and vg.rodar_noticias(db, _emitir) == 0
    assert "número 1" not in ia.pedidos[0][2] and "só manchetes" in ia.pedidos[0][2]
    assert "só li as manchetes" in db.query(TeseChamada).one().motivo


def test_manchete_sem_efeito_dispensa_a_segunda_leitura(db):
    inv, ia = _investigar(db, _l(), _l("INVALIDA"), texto="- Nada de novo (Jornal)", so_manchetes=True)
    assert inv.resultado == "SEM_EFEITO" and len(ia.pedidos) == 1 and "critico" not in json.loads(inv.detalhe_json)
    assert len(_investigar(db, _l(), _l())[1].pedidos) == 2  # documento: sempre as duas


# ─── Perguntas em aberto ────────────────────────────────────────────────────

def test_pergunta_nasce_volta_na_proxima_leitura_e_fecha_com_trecho(db):
    _investigar(db, _l(perguntas=["O aluguel passa do teto?"]), _l(perguntas=["O aluguel passa do teto?"]))
    p = db.query(TesePergunta).one()
    falsa = _l(respostas=[{"pergunta_id": p.id, "resposta": "sim", "trecho": "o aluguel passou de seis por cento"}])
    _, ia = _investigar(db, falsa, _l())
    assert f"{p.id}: O aluguel passa do teto?" in ia.pedidos[0][2] and p.estado == "ABERTA"
    _investigar(db, _l(respostas=[{"pergunta_id": p.id, "resposta": "Não", "trecho": CITA["trecho"]}]), _l())
    assert p.estado == "RESPONDIDA" and p.resposta.startswith("Não (trecho")


# perguntas que os dois modelos fizeram de verdade em 23/12/2026
ALUGUEL = ("Os aditamentos dos aluguéis com a acionista controladora mudam valor, prazo ou reajuste a ponto de afetar a margem EBITDA ou a dívida líquida/EBITDA?",
           "Quais são os novos valores, prazos e reajustes dos aluguéis com a acionista controladora, e quanto eles mudam a margem EBITDA e a dívida (incluindo arrendamentos) em 2027?")
CAIXA = ("A geração de caixa operacional e as contas a receber melhoram a ponto de a dívida líquida seguir caindo no 4T26 e no 1T27?",
         "O caixa operacional voltará a crescer junto com o lucro, ou contas a receber e provisões para glosas continuarão consumindo caixa nos próximos trimestres?")
GLOSAS = "O que explica o aumento da provisão para glosas em 2026, e ela continua alta nos próximos trimestres?"
AQUISICAO = "Quanto a dívida líquida/EBITDA subirá quando forem pagos os cerca de R$ 70 milhões de aquisições que vencem no curto prazo?"


def test_mesma_duvida_com_outras_palavras_nao_repete():
    assert vg._parecidas(*ALUGUEL) and vg._parecidas(*CAIXA)
    for a, b in ((ALUGUEL[0], GLOSAS), (ALUGUEL[0], AQUISICAO), (CAIXA[0], ALUGUEL[0]), (GLOSAS, AQUISICAO), (CAIXA[0], GLOSAS)):
        assert not vg._parecidas(a, b), (a, b)


def test_no_maximo_cinco_perguntas_em_aberto(db):
    for i in range(4):
        _investigar(db, _l(perguntas=[f"p{i}a?", f"p{i}b?"]), _l(perguntas=[f"p{i}c?"]))
    assert db.query(TesePergunta).count() == 5


def test_api_mostra_leituras_e_dispensa_pergunta(db):
    _investigar(db, _l("ENFRAQUECE", [CITA], perguntas=["E agora?"]), _l())
    app = FastAPI(); app.include_router(teses.router); app.dependency_overrides[get_db] = lambda: db
    api = TestClient(app)
    r = api.get("/teses/6/investigacoes").json()
    assert r["investigacoes"][0]["resultado"] == "DUVIDA"
    assert [x["quem"] for x in r["investigacoes"][0]["leituras"]] == ["Vigia", "Crítico"]
    pid = r["perguntas"][0]["id"]
    assert api.post(f"/teses/perguntas/{pid}/dispensar").json()["estado"] == "DISPENSADA"
    assert api.post("/teses/perguntas/999/dispensar").status_code == 404 and api.get("/teses/99/investigacoes").status_code == 404


# ─── Saldo da conta ─────────────────────────────────────────────────────────

def _erro_400(texto):
    import anthropic
    import httpx
    resp = httpx.Response(400, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    return anthropic.BadRequestError(texto, response=resp, body=None)


@pytest.mark.parametrize("texto,classe", [("Your credit balance is too low to access the API", vg.SemCredito), ("messages: invalid", vg.FalhaIA)])
def test_distingue_saldo_de_pedido_errado(monkeypatch, texto, classe):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    with patch("anthropic.Anthropic") as cli, pytest.raises(vg.FalhaIA) as e:
        cli.return_value.messages.create.side_effect = _erro_400(texto)
        vg._perguntar("m", "s", "c", "vigia")
    assert type(e.value) is classe


def test_sem_credito_avisa_uma_vez_e_o_documento_espera(db):
    vg._inicio(db)
    _doc(db, 1); _doc(db, 2)
    sem = _ia(vg.SemCredito("x"), _l())
    for _ in range(5):
        assert _rodar_docs(db, sem)[0] == 0
    assert len(sem.pedidos) == 5  # uma tentativa por rodada, não uma por documento
    aviso, = db.query(ObservacaoFeed).all()
    assert "crédito" in aviso.conteudo and "recarregar" in aviso.conteudo
    assert _rodar_docs(db)[0] == 2 and {i.resultado for i in db.query(Investigacao)} == {"SEM_EFEITO"}
    _doc(db, 3); _rodar_docs(db, sem)
    assert db.query(ObservacaoFeed).count() == 2  # acabou de novo: avisa de novo


def test_manchete_sem_credito_para_na_primeira(db):
    vg._inicio(db)
    db.add(Tese(ticker="PRIO3", racional="x", data_criacao=date(2026, 1, 1), status="ATIVA"))
    for t in ("MATD3", "PRIO3"):
        db.add(Noticia(ticker=t, titulo=f"{t} anuncia algo novo", publicado_em=datetime.utcnow(), coletado_em=datetime.utcnow() + timedelta(seconds=5)))
    db.commit()
    sem = _ia(vg.SemCredito("x"), _l())
    with patch.object(vg.investigar, "__defaults__", (sem,)):
        vg.rodar_noticias(db, _emitir)
    assert len(sem.pedidos) == 1
