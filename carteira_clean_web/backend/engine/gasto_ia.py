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
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from ..db import session as _sessao
from ..db.models import MacroIndicador, ObservacaoFeed, UsoIA

log = logging.getLogger("gasto_ia")

TETO_MENSAL_BRL = 150.0
AVISO_PCT = 80.0

ORIGENS = {
    "maestro": "Conversas com o Maestro",
    "importacao": "Leitura de extratos e notas",
    "memoria": "Memória das conversas",
}

# US$ por milhão de tokens: (entrada, saída). Conferido em 12/2026.
_PRECOS = {
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
}
# modelo fora da tabela: usa o mais caro em uso, para não subestimar o gasto
_PRECO_PADRAO = (5.0, 25.0)
_CACHE_LEITURA, _CACHE_ESCRITA = 0.10, 1.25  # sobre o preço de entrada
_CAMBIO_PADRAO = 6.0  # só enquanto não houver PTAX no banco

_BRT = ZoneInfo("America/Sao_Paulo")


def _mes(utc: datetime) -> str:
    return f"{utc.replace(tzinfo=timezone.utc).astimezone(_BRT):%Y-%m}"


def _preco(modelo: str) -> tuple[float, float]:
    for nome, preco in _PRECOS.items():
        if modelo.startswith(nome):
            return preco
    log.warning(f"gasto_ia: sem preço para {modelo}; usando o padrão")
    return _PRECO_PADRAO


def custo_usd(modelo: str, usage) -> float:
    entrada, saida = _preco(modelo)
    return (
        (usage.input_tokens or 0) * entrada
        + (usage.output_tokens or 0) * saida
        + (getattr(usage, "cache_read_input_tokens", 0) or 0) * entrada * _CACHE_LEITURA
        + (getattr(usage, "cache_creation_input_tokens", 0) or 0) * entrada * _CACHE_ESCRITA
    ) / 1_000_000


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
