"""
engine/llm_maestro.py — Modelos que o Maestro pode usar e a conversa com cada um.

O chat não sabe qual provedor está por trás: pede um `passo()`, recebe textos e
chamadas de ferramenta, executa e devolve os resultados. A escolha vale para o
app todo (computador e celular) e fica em `varredura_estado`.

A chave de cada provedor vem do ambiente; sem ela, o modelo aparece como
indisponível em vez de falhar no meio da conversa.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from types import SimpleNamespace

import httpx
from sqlalchemy.orm import Session

from ..db.models import VarreduraEstado
from .gasto_ia import custo_estimado_brl, falta_credito

MODELO_PADRAO = "claude-opus-4-8"

# id: (nome, provedor, para que serve)
MODELOS = {
    "claude-opus-5-6": ("Claude Opus 5.6", "anthropic", "O mais capaz desta lista da Claude"),
    "claude-opus-4-8": ("Claude Opus 4.8", "anthropic", "Geração anterior, o que o Maestro já usava"),
    "claude-sonnet-5-6": ("Claude Sonnet 5.6", "anthropic", "Equilíbrio entre qualidade, rapidez e custo"),
    "claude-haiku-5-5": ("Claude Haiku 5.5", "anthropic", "O mais barato, para perguntas simples"),
    "gemini-4-carbon": ("Gemini Carbon", "google", "O mais capaz do Google"),
    "gemini-4-neon": ("Gemini Neon", "google", "Quase tão capaz, mais rápido"),
    "gemini-helium": ("Gemini Helium", "google", "O mais econômico do Google nesta lista"),
}
_CHAVE = {"anthropic": "ANTHROPIC_API_KEY", "google": "GEMINI_API_KEY"}
_NOME_PROVEDOR = {"anthropic": "Anthropic", "google": "Google"}

# inclui o raciocínio do modelo, que nos mais novos conta como saída
_MAX_SAIDA = 16000
_TIMEOUT = 180
_GUARDAR = {"type": "ephemeral"}


class ErroLLM(Exception):
    """Mensagem já pronta para o usuário."""


@dataclass
class Passo:
    textos: list[str] = field(default_factory=list)
    chamadas: list[SimpleNamespace] = field(default_factory=list)  # id, name, input
    uso: SimpleNamespace | None = None
    aviso: str | None = None  # resposta interrompida pelo provedor


# ─── Escolha do modelo ──────────────────────────────────────────────────────

def disponivel(modelo: str) -> bool:
    return bool(os.environ.get(_CHAVE[MODELOS[modelo][1]]))


def _linha(db: Session) -> VarreduraEstado | None:
    return db.query(VarreduraEstado).filter_by(categoria="CONFIG", chave="maestro:modelo").first()


def modelo_atual(db: Session) -> str:
    linha = _linha(db)
    return linha.valor if linha and linha.valor in MODELOS else MODELO_PADRAO


def escolher(db: Session, modelo: str) -> None:
    if modelo not in MODELOS:
        raise ErroLLM("Modelo desconhecido.")
    if not disponivel(modelo):
        raise ErroLLM(f"Falta a chave de acesso ({_NOME_PROVEDOR[MODELOS[modelo][1]]}) no servidor.")
    linha = _linha(db)
    if linha is None:
        db.add(VarreduraEstado(categoria="CONFIG", chave="maestro:modelo", valor=modelo, atualizado_em=datetime.utcnow()))
    else:
        linha.valor, linha.atualizado_em = modelo, datetime.utcnow()


def listar(db: Session) -> dict:
    return {
        "atual": modelo_atual(db),
        "modelos": [
            {
                "id": m, "nome": nome, "provedor": _NOME_PROVEDOR[prov], "descricao": desc,
                "disponivel": disponivel(m), "custo_estimado": round(custo_estimado_brl(db, m), 2),
            }
            for m, (nome, prov, desc) in MODELOS.items()
        ],
    }


# ─── Conversas ──────────────────────────────────────────────────────────────

class ConversaClaude:
    def __init__(self, modelo: str, sistema: str, ferramentas: list[dict], mensagens: list[dict]):
        import anthropic

        self._erros = anthropic
        self._cliente = anthropic.Anthropic(api_key=os.environ[_CHAVE["anthropic"]])
        self._base = {"model": modelo, "max_tokens": _MAX_SAIDA, "tools": ferramentas, "timeout": _TIMEOUT}
        # ferramentas e instruções são iguais em toda pergunta: ficam guardadas
        self._base["system"] = [{"type": "text", "text": sistema, "cache_control": _GUARDAR}]
        self._mensagens = list(mensagens)

    def _com_marca(self) -> list[dict]:
        """Cada etapa reenvia a conversa inteira. A marca na última mensagem faz
        a etapa seguinte pagar só uma fração pelo que já foi enviado. Vai numa
        cópia: a conversa guardada continua como o modelo a escreveu."""
        *antes, ultima = self._mensagens
        c = ultima["content"]
        blocos = [{"type": "text", "text": c}] if isinstance(c, str) else list(c)
        return [*antes, {**ultima, "content": [*blocos[:-1], {**blocos[-1], "cache_control": _GUARDAR}]}]

    def passo(self) -> Passo:
        try:
            r = self._cliente.messages.create(messages=self._com_marca(), **self._base)
        except self._erros.APIStatusError as e:
            if falta_credito(e):
                raise ErroLLM("O crédito da conta da Anthropic acabou. Recarregue em console.anthropic.com ou troque para um modelo do Google.") from e
            raise ErroLLM(_erro_http("Anthropic", e.status_code)) from e
        except self._erros.APIConnectionError as e:
            raise ErroLLM("A Anthropic não respondeu. Tente de novo em instantes.") from e
        p = Passo(uso=r.usage)
        for b in r.content:
            if b.type == "text":
                p.textos.append(b.text)
            elif b.type == "tool_use":
                p.chamadas.append(SimpleNamespace(id=b.id, name=b.name, input=dict(b.input or {})))
        if r.stop_reason in ("refusal", "max_tokens"):
            p.chamadas = []  # pedido cortado no meio não é executado
            p.aviso = _INTERROMPIDA[r.stop_reason]
        # blocos inteiros, com o raciocínio: a API exige de volta sem alteração
        self._mensagens.append({"role": "assistant", "content": r.content})
        return p

    def resultados(self, itens: list[tuple[SimpleNamespace, dict]]) -> None:
        self._mensagens.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c.id, "content": _json(r)} for c, r in itens
        ]})


class ConversaGemini:
    _URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"

    def __init__(self, modelo: str, sistema: str, ferramentas: list[dict], mensagens: list[dict]):
        self._url = self._URL.format(modelo)
        self._conteudo = [
            {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
            for m in mensagens if m["content"].strip()
        ]
        self._base = {
            "systemInstruction": {"parts": [{"text": sistema}]},
            "tools": [{"functionDeclarations": [_declaracao(f) for f in ferramentas]}],
            "generationConfig": {"maxOutputTokens": _MAX_SAIDA},
        }

    def passo(self) -> Passo:
        try:
            # a chave vai no cabeçalho: na URL, apareceria em log
            r = httpx.post(
                self._url, json={**self._base, "contents": self._conteudo},
                headers={"x-goog-api-key": os.environ[_CHAVE["google"]]}, timeout=_TIMEOUT,
            )
        except httpx.HTTPError as e:
            raise ErroLLM("O Google não respondeu. Tente de novo em instantes.") from e
        if r.status_code != 200:
            raise ErroLLM(_erro_http("Google", r.status_code))
        dados = r.json()
        p = Passo(uso=_uso_gemini(dados.get("usageMetadata") or {}))
        candidato = (dados.get("candidates") or [{}])[0]
        partes = (candidato.get("content") or {}).get("parts") or []
        for i, parte in enumerate(partes):
            if parte.get("functionCall"):
                f = parte["functionCall"]
                p.chamadas.append(SimpleNamespace(id=f.get("id") or f"{len(self._conteudo)}-{i}", name=f["name"],
                                                  input=f.get("args") or {}, id_original=f.get("id")))
            elif parte.get("text") and not parte.get("thought"):
                p.textos.append(parte["text"])
        fim = candidato.get("finishReason")
        if fim not in ("STOP", None) or not partes:
            p.chamadas = []
            p.aviso = _INTERROMPIDA["max_tokens" if fim == "MAX_TOKENS" else "refusal"]
        # partes inteiras: a assinatura de raciocínio precisa voltar onde veio
        self._conteudo.append({"role": "model", "parts": partes})
        return p

    def resultados(self, itens: list[tuple[SimpleNamespace, dict]]) -> None:
        self._conteudo.append({"role": "user", "parts": [
            {"functionResponse": {
                **({"id": c.id_original} if c.id_original else {}), "name": c.name,
                "response": json.loads(_json(r if isinstance(r, dict) else {"resultado": r})),
            }}
            for c, r in itens
        ]})


def abrir_conversa(modelo: str, sistema: str, ferramentas: list[dict], mensagens: list[dict]):
    if not disponivel(modelo):
        raise ErroLLM(f"Falta a chave de acesso ({_NOME_PROVEDOR[MODELOS[modelo][1]]}) no servidor.")
    classe = ConversaGemini if MODELOS[modelo][1] == "google" else ConversaClaude
    return classe(modelo, sistema, ferramentas, mensagens)


_INTERROMPIDA = {
    "refusal": "O modelo não quis ou não conseguiu responder a este pedido. Reformule ou troque de modelo.",
    "max_tokens": "A resposta ficou longa demais e foi cortada. Peça em partes menores.",
}


def _json(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _declaracao(f: dict) -> dict:
    d = {"name": f["name"], "description": f["description"]}
    if f["input_schema"].get("properties"):  # objeto sem propriedades é recusado
        d["parameters"] = f["input_schema"]
    return d


def _uso_gemini(u: dict) -> SimpleNamespace:
    lido = u.get("cachedContentTokenCount") or 0
    return SimpleNamespace(
        input_tokens=(u.get("promptTokenCount") or 0) - lido + (u.get("toolUsePromptTokenCount") or 0),
        output_tokens=(u.get("candidatesTokenCount") or 0) + (u.get("thoughtsTokenCount") or 0),
        cache_read_input_tokens=lido, cache_creation_input_tokens=0,
    )


def _erro_http(quem: str, codigo: int) -> str:
    if codigo in (401, 403):
        return f"{quem}: a chave de acesso foi recusada. Confira a chave no servidor."
    if codigo == 429:
        return f"{quem}: limite de uso ou de crédito atingido. Espere um pouco ou troque de modelo."
    if codigo >= 500:
        return f"{quem}: serviço instável agora. Tente de novo ou troque de modelo."
    return f"{quem}: o pedido foi recusado (erro {codigo}). Troque de modelo e tente de novo."
