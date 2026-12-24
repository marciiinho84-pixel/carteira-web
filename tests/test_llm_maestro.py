"""tests/test_llm_maestro.py — Troca de modelo do Maestro e conversa com cada provedor."""
import asyncio
import json
from types import SimpleNamespace as N
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from carteira_clean_web.backend.api.deps import get_db
from carteira_clean_web.backend.api.routers import maestro_chat as chat
from carteira_clean_web.backend.db.models import Base, Mensagem, UsoIA
from carteira_clean_web.backend.engine import gasto_ia, llm_maestro as llm

FERRAMENTAS = [{"name": "sem_dados", "description": "d", "input_schema": {"type": "object", "properties": {}, "required": []}},
               {"name": "cotacao", "description": "d", "input_schema": {"type": "object", "properties": {"t": {"type": "string"}}}}]


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("GEMINI_API_KEY", "segredo")
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(e)
    fabrica = sessionmaker(bind=e)
    s = fabrica()
    with patch.object(chat, "get_session", side_effect=fabrica), patch.object(gasto_ia._sessao, "get_session", side_effect=fabrica):
        yield s
    s.close()


@pytest.fixture
def api(db):
    app = FastAPI()
    app.include_router(chat.router)
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def _gemini(*respostas):
    """Google de mentira: devolve as respostas em ordem e guarda os pedidos."""
    pedidos, fila = [], list(respostas)

    def post(url, json, headers, timeout):
        pedidos.append(N(url=url, corpo=__import__("copy").deepcopy(json), headers=headers))
        r = fila.pop(0)
        return httpx.Response(r if isinstance(r, int) else 200, json={} if isinstance(r, int) else r)

    return pedidos, patch.object(llm.httpx, "post", side_effect=post)


def _cand(*partes, fim="STOP", **uso):
    return {"candidates": [{"content": {"role": "model", "parts": list(partes)}, "finishReason": fim}],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10, **uso}}


def _eventos(texto="oi"):
    async def rodar():
        return [json.loads(e[6:]) async for e in chat._stream_chat(chat.ChatRequest(messages=[{"role": "user", "content": texto}]))]
    return asyncio.run(rodar())


def _texto(eventos):
    return "".join(e["delta"] for e in eventos if e["type"] == "TEXT_MESSAGE_CONTENT")


# ─── Escolha ────────────────────────────────────────────────────────────────

def test_padrao_e_o_que_ja_estava_em_uso_e_a_troca_fica_gravada(db, api):
    assert api.get("/maestro/modelos").json()["atual"] == "claude-opus-4-8"
    assert api.put("/maestro/modelo", json={"modelo": "gemini-helium"}).json()["atual"] == "gemini-helium"
    assert llm.modelo_atual(db) == "gemini-helium"


def test_sem_chave_o_modelo_aparece_mas_nao_pode_ser_escolhido(db, api, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    disp = {m["id"]: m["disponivel"] for m in api.get("/maestro/modelos").json()["modelos"]}
    assert disp["claude-opus-5-6"] and not disp["gemini-4-neon"]
    r = api.put("/maestro/modelo", json={"modelo": "gemini-4-neon"})
    assert r.status_code == 422 and "chave" in r.json()["detail"]
    assert api.put("/maestro/modelo", json={"modelo": "inventado"}).status_code == 422
    assert llm.modelo_atual(db) == "claude-opus-4-8"


def test_todo_modelo_tem_preco_conferido():
    assert all(m in gasto_ia._PRECOS for m in llm.MODELOS)


def test_haiku_cobra_a_faixa_longa():
    curto, longo = (gasto_ia.custo_usd("claude-haiku-5-5", N(input_tokens=n, output_tokens=0)) for n in (100_000, 200_000))
    assert (curto, longo) == (pytest.approx(0.01), pytest.approx(0.10))


# ─── Gemini ─────────────────────────────────────────────────────────────────

def test_gemini_devolve_a_assinatura_e_o_id_no_lugar(db):
    chamada = {"functionCall": {"id": "abc", "name": "cotacao", "args": {"t": "PRIO3"}}, "thoughtSignature": "SIG"}
    pedidos, falso = _gemini(_cand({"text": "pensando", "thought": True}, chamada), _cand({"text": "R$ 55"}))
    with falso:
        c = llm.abrir_conversa("gemini-helium", "sistema", FERRAMENTAS, [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}])
        p = c.passo()
        assert p.textos == [] and (p.chamadas[0].name, p.chamadas[0].input) == ("cotacao", {"t": "PRIO3"})
        c.resultados([(p.chamadas[0], {"preco": 55})])
        assert c.passo().textos == ["R$ 55"]
    um, dois = pedidos[0], pedidos[1].corpo["contents"]
    assert [m["role"] for m in um.corpo["contents"]] == ["user", "model", "user"]
    assert dois[3]["parts"][1] == chamada
    assert dois[4]["parts"][0]["functionResponse"] == {"id": "abc", "name": "cotacao", "response": {"preco": 55}}
    decl = um.corpo["tools"][0]["functionDeclarations"]
    assert "parameters" not in decl[0] and "parameters" in decl[1]
    assert um.headers["x-goog-api-key"] == "segredo" and "segredo" not in um.url


def test_gemini_conta_raciocinio_e_cache():
    u = llm._uso_gemini({"promptTokenCount": 100, "cachedContentTokenCount": 40, "candidatesTokenCount": 10, "thoughtsTokenCount": 5})
    assert (u.input_tokens, u.cache_read_input_tokens, u.output_tokens) == (60, 40, 15)


@pytest.mark.parametrize("fim", ["SAFETY", "MAX_TOKENS", "MALFORMED_FUNCTION_CALL"])
def test_resposta_interrompida_avisa_e_nao_executa_ferramenta(db, fim):
    llm.escolher(db, "gemini-helium"); db.commit()
    _, falso = _gemini(_cand({"functionCall": {"name": "cotacao", "args": {}}}, fim=fim))
    with falso, patch.object(chat, "_dispatch_tool") as ferramenta:
        ev = _eventos()
    assert not ferramenta.called and _texto(ev) and ev[-1]["type"] == "RUN_FINISHED"


# ─── Chat completo ──────────────────────────────────────────────────────────

def test_chat_com_gemini_executa_ferramenta_grava_e_registra_o_gasto(db):
    llm.escolher(db, "gemini-4-neon"); db.commit()
    _, falso = _gemini(_cand({"functionCall": {"name": "cotacao", "args": {"t": "X"}}, "thoughtSignature": "S"}), _cand({"text": "Pronto."}))
    with falso, patch.object(chat, "_dispatch_tool", return_value={"ok": 1}) as ferramenta:
        ev = _eventos("quanto?")
    ferramenta.assert_called_once_with("cotacao", {"t": "X"})
    assert _texto(ev) == "Pronto." and "TOOL_CALL_RESULT" in [e["type"] for e in ev]
    assert [m.content for m in db.query(Mensagem).order_by(Mensagem.id)] == ["quanto?", "Pronto."]
    assert {u.modelo for u in db.query(UsoIA)} == {"gemini-4-neon"} and db.query(UsoIA).count() == 2


@pytest.mark.parametrize("codigo, trecho", [(403, "chave"), (429, "limite"), (503, "instável"), (400, "recusado")])
def test_erro_do_google_vira_mensagem_clara_sem_vazar_a_chave(db, codigo, trecho):
    llm.escolher(db, "gemini-helium"); db.commit()
    _, falso = _gemini(codigo)
    with falso:
        ev = _eventos()
    assert trecho in _texto(ev) and "segredo" not in json.dumps(ev) and ev[-1]["type"] == "RUN_FINISHED"


def _claude(*respostas):
    pedidos, fila = [], list(respostas)

    def create(messages, **k):
        pedidos.append(N(mensagens=list(messages), **k))
        return fila.pop(0)

    return pedidos, patch("anthropic.Anthropic", return_value=N(messages=N(create=create)))


def _bloco(tipo, **k):
    return N(type=tipo, **k)


def test_chat_com_claude_devolve_o_raciocinio_intacto(db):
    llm.escolher(db, "claude-opus-5-6"); db.commit()
    uso = N(input_tokens=10, output_tokens=5)
    primeiro = [_bloco("thinking", thinking="", signature="S"), _bloco("tool_use", id="1", name="cotacao", input={"t": "X"})]
    pedidos, falso = _claude(N(content=primeiro, stop_reason="tool_use", usage=uso), N(content=[_bloco("text", text="Feito.")], stop_reason="end_turn", usage=uso))
    with falso, patch.object(chat, "_dispatch_tool", return_value={"ok": 1}):
        assert _texto(_eventos()) == "Feito."
    assert pedidos[1].model == "claude-opus-5-6"
    assert pedidos[1].mensagens[1]["content"] is primeiro
    assert pedidos[1].mensagens[2]["content"][0]["tool_use_id"] == "1"


def test_conversa_sem_fim_e_interrompida(db):
    uso = N(input_tokens=1, output_tokens=1)
    r = [N(content=[_bloco("tool_use", id=str(i), name="cotacao", input={})], stop_reason="tool_use", usage=uso) for i in range(30)]
    pedidos, falso = _claude(*r)
    with falso, patch.object(chat, "_dispatch_tool", return_value={}):
        ev = _eventos()
    assert len(pedidos) == chat._MAX_PASSOS and "Parei aqui" in _texto(ev)


def test_claude_reaproveita_o_texto_repetido_sem_alterar_a_conversa(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    uso = N(input_tokens=1, output_tokens=1)
    pensou = N(type="thinking")
    chamou = N(type="tool_use", id="t1", name="f", input={})
    respostas = [N(content=[pensou, chamou], stop_reason="tool_use", usage=uso),
                 N(content=[N(type="text", text="ok")], stop_reason="end_turn", usage=uso)]
    with patch("anthropic.Anthropic") as cli:
        criar = cli.return_value.messages.create
        criar.side_effect = respostas
        c = llm.ConversaClaude("claude-opus-5-6", "instruções", [], [{"role": "user", "content": "oi"}])
        c.resultados([(ch, {"r": 1}) for ch in c.passo().chamadas])
        c.passo()
    marca = {"type": "ephemeral"}
    p1, p2 = (k.kwargs for k in criar.call_args_list)
    assert p1["system"][0]["cache_control"] == marca
    assert p1["messages"] == [{"role": "user", "content": [{"type": "text", "text": "oi", "cache_control": marca}]}]
    assert p2["messages"][0] == {"role": "user", "content": "oi"}  # só a última leva a marca
    assert p2["messages"][1]["content"] == [pensou, chamou]        # raciocínio volta intacto
    assert p2["messages"][2]["content"][-1]["cache_control"] == marca
    assert "cache_control" not in str(c._mensagens)


def test_maestro_diz_quando_falta_credito(monkeypatch):
    import anthropic
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    resp = httpx.Response(400, request=httpx.Request("POST", "https://api.anthropic.com"))
    c = llm.ConversaClaude("claude-opus-5-6", "s", [], [{"role": "user", "content": "oi"}])
    with patch.object(c, "_cliente") as cli, pytest.raises(llm.ErroLLM) as e:
        cli.messages.create.side_effect = anthropic.BadRequestError("Your credit balance is too low", response=resp, body=None)
        c.passo()
    assert "crédito" in str(e.value) and "console.anthropic.com" in str(e.value)
