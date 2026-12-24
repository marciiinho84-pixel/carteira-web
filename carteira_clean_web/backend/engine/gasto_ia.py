"""
engine/gasto_ia.py — Registro do gasto com IA e teto mensal.

Cada chamada à API grava tokens e custo em `uso_ia`, em dólar e em real pela
última PTAX que o app tem. O teto foi definido pelo usuário (23/12/2026):
R$ 150 por mês. Em 80% e em 100% sai um aviso na Sala de Comando. Passado o
teto, análise automática não roda (`teto_atingido`); a conversa com o Maestro
continua, com aviso na tela.

Não inclui IOF nem tarifa do cartão, e só vê o que passa pelo app.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from ..db import session as _sessao
from ..db.models import MacroIndicador, ObservacaoFeed, UsoIA, VarreduraEstado

log = logging.getLogger("gasto_ia")

TETO_MENSAL_BRL = 150.0
AVISO_PCT = 80.0

ORIGENS = {
    "maestro": "Conversas com o Maestro",
    "importacao": "Leitura de extratos e notas",
    "memoria": "Memória das conversas",
    "vigia": "Leitura de documentos e notícias (Vigia)",
    "critico": "Contestação das leituras (Crítico)",
    "radar": "Radar de oportunidades",
    "noticias": "Triagem das notícias",
}

# US$ por milhão de tokens: (entrada, saída, leitura do cache sobre a entrada).
# Conferido nas páginas oficiais em 23/12/2026.
_PRECOS = {
    "claude-opus-5-6": (4.0, 20.0, 0.05),
    "claude-opus-4-8": (5.0, 25.0, 0.10),
    "claude-sonnet-5-6": (2.0, 10.0, 0.05),
    "claude-sonnet-4-6": (3.0, 15.0, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.10),
    "claude-haiku-4-5": (1.0, 5.0, 0.10),
    "gemini-4-carbon": (4.0, 20.0, 0.05),
    "gemini-4-neon": (3.0, 15.0, 0.05),
    "gemini-helium": (1.5, 7.5, 0.05),
}
# modelo fora da tabela: usa o mais caro em uso, para não subestimar o gasto
_PRECO_PADRAO = (5.0, 25.0, 0.10)
_CACHE_ESCRITA = 1.25  # sobre o preço de entrada
# o Haiku 5.5 custa 5 vezes mais quando a entrada passa de 100 mil tokens
_FAIXA_LONGA = {"claude-haiku-5-5": (100_000, 5.0)}
# proposta de critérios da PRIO3, medida em 23/12/2026: 26 mil tokens de
# entrada e mil de saída. Só serve para comparar um modelo com o outro.
_PERGUNTA_TIPICA = SimpleNamespace(input_tokens=26_000, output_tokens=1_000)
_CAMBIO_PADRAO = 6.0  # só enquanto não houver PTAX no banco

_BRT = ZoneInfo("America/Sao_Paulo")


def _mes(utc: datetime) -> str:
    return f"{utc.replace(tzinfo=timezone.utc).astimezone(_BRT):%Y-%m}"


def _preco(modelo: str) -> tuple[float, float, float]:
    for nome, preco in _PRECOS.items():
        if modelo.startswith(nome):
            return preco
    log.warning(f"gasto_ia: sem preço para {modelo}; usando o padrão")
    return _PRECO_PADRAO


def custo_usd(modelo: str, usage) -> float:
    entrada, saida, leitura = _preco(modelo)
    novos = usage.input_tokens or 0
    lidos = getattr(usage, "cache_read_input_tokens", 0) or 0
    escritos = getattr(usage, "cache_creation_input_tokens", 0) or 0
    total = (novos * entrada + (usage.output_tokens or 0) * saida
             + lidos * entrada * leitura + escritos * entrada * _CACHE_ESCRITA) / 1_000_000
    limite, vezes = _FAIXA_LONGA.get(modelo, (None, 1))
    return total * vezes if limite and novos + lidos + escritos > limite else total


def custo_estimado_brl(db: Session, modelo: str) -> float:
    return custo_usd(modelo, _PERGUNTA_TIPICA) * _cambio(db)


def _cambio(db: Session) -> float:
    linha = (
        db.query(MacroIndicador.valor)
        .filter(MacroIndicador.indicador == "USD_BRL", MacroIndicador.valor.isnot(None))
        .order_by(MacroIndicador.data_referencia.desc(), MacroIndicador.fetched_at.desc())
        .first()
    )
    return linha[0] if linha else _CAMBIO_PADRAO


def _reais(v: float) -> str:
    return f"R$ {v:.2f}".replace(".", ",")


def _avisar(db: Session, antes: float, depois: float) -> None:
    for pct, texto in (
        (100.0, "passou do teto. As análises automáticas param até o mês seguinte; o Maestro continua respondendo"),
        (AVISO_PCT, f"passou de {AVISO_PCT:.0f}% do teto"),
    ):
        limite = TETO_MENSAL_BRL * pct / 100
        if antes < limite <= depois:
            db.add(ObservacaoFeed(
                categoria="ALERTA", criado_em=datetime.utcnow(),
                conteudo=f"Gasto com IA no mês: {_reais(depois)} de {_reais(TETO_MENSAL_BRL)}, {texto}.",
            ))
            return  # uma chamada que cruza os dois limites gera só o aviso maior


def falta_credito(erro: Exception) -> bool:
    """A Anthropic recusa com um erro 400 comum quando o saldo acaba; só o texto
    diferencia de um pedido malformado."""
    return "credit balance" in str(erro).lower()


def avisar_credito(db: Session, falta: bool) -> None:
    """Um aviso quando o saldo acaba; volta a valer depois que a IA responde."""
    e = db.query(VarreduraEstado).filter_by(categoria="ALERTA", chave="credito_ia").first()
    if e is None:
        e = VarreduraEstado(categoria="ALERTA", chave="credito_ia", valor="ok", atualizado_em=datetime.utcnow())
        db.add(e)
    if falta and e.valor == "ok":
        db.add(ObservacaoFeed(
            categoria="ALERTA", criado_em=datetime.utcnow(),
            conteudo="O crédito da conta da Anthropic acabou. O Vigia, o radar e o Maestro param até você recarregar em "
                     "console.anthropic.com. Os documentos que chegarem ficam na fila.",
        ))
    novo = "falta" if falta else "ok"
    if e.valor != novo:
        e.valor, e.atualizado_em = novo, datetime.utcnow()
    db.commit()


def registrar(origem: str, modelo: str, usage) -> None:
    """Nunca propaga erro: falha no registro não pode derrubar a resposta."""
    try:
        db = _sessao.get_session()
        try:
            usd = custo_usd(modelo, usage)
            brl = usd * _cambio(db)
            antes = gasto_do_mes(db)
            db.add(UsoIA(
                criado_em=datetime.utcnow(), origem=origem, modelo=modelo,
                tokens_entrada=(usage.input_tokens or 0)
                + (getattr(usage, "cache_read_input_tokens", 0) or 0)
                + (getattr(usage, "cache_creation_input_tokens", 0) or 0),
                tokens_saida=usage.output_tokens or 0, custo_usd=usd, custo_brl=brl,
            ))
            _avisar(db, antes, antes + brl)
            db.commit()
        finally:
            db.close()
    except Exception:
        log.exception("gasto_ia: falha ao registrar o uso")


def gasto_do_mes(db: Session, agora: datetime | None = None) -> float:
    mes = _mes(agora or datetime.utcnow())
    return sum(brl for quando, brl in db.query(UsoIA.criado_em, UsoIA.custo_brl) if _mes(quando) == mes)


def teto_atingido(db: Session) -> bool:
    """Toda análise automática com IA consulta isto antes de rodar."""
    return gasto_do_mes(db) >= TETO_MENSAL_BRL


def resumo(db: Session, agora: datetime | None = None) -> dict:
    atual = _mes(agora or datetime.utcnow())
    meses: dict[str, dict] = defaultdict(lambda: {"total": 0.0, "chamadas": 0, "origens": defaultdict(float)})
    desde = None
    for quando, origem, brl in db.query(UsoIA.criado_em, UsoIA.origem, UsoIA.custo_brl).order_by(UsoIA.criado_em):
        desde = desde or quando
        m = meses[_mes(quando)]
        m["total"] += brl
        m["chamadas"] += 1
        m["origens"][origem] += brl
    meses[atual]  # o mês corrente aparece mesmo zerado
    total = meses[atual]["total"]
    return {
        "teto": TETO_MENSAL_BRL,
        "mes_atual": atual,
        "total_mes": round(total, 2),
        "pct_teto": round(total / TETO_MENSAL_BRL * 100, 1),
        "situacao": "ACIMA" if total >= TETO_MENSAL_BRL
        else "ATENCAO" if total >= TETO_MENSAL_BRL * AVISO_PCT / 100 else "OK",
        "desde": desde.replace(tzinfo=timezone.utc).isoformat() if desde else None,
        "meses": [
            {
                "mes": mes, "total": round(m["total"], 2), "chamadas": m["chamadas"],
                "origens": [
                    {"nome": ORIGENS.get(o, o), "total": round(v, 2)}
                    for o, v in sorted(m["origens"].items(), key=lambda x: -x[1])
                ],
            }
            for mes, m in sorted(meses.items(), reverse=True)
        ],
    }
