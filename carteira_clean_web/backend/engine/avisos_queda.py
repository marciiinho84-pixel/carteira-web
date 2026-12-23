"""
engine/avisos_queda.py — Avisos de queda das posições da carteira.

Limites definidos pelo usuário (23/12/2026):
  no dia              → 10% contra o fechamento anterior, uma vez por dia
  desde a compra      → 20% com tese de swing ativa; 50% nas demais posições

O aviso desde a compra vale para quem CRUZAR o limite: posição que já está
abaixo na primeira leitura é registrada em silêncio. Depois de avisar, só volta
a avisar se a queda recuar 5 pontos e cruzar de novo.

Em dia de queda geral, sai um aviso único com a lista. O texto traz fatos e
chama para rever a tese; não recomenda compra ou venda.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from ..db.models import Tese, VarreduraEstado
from .teses_chamadas import abrir as abrir_chamada, tese_ativa

QUEDA_DIA = 10.0
QUEDA_SWING, QUEDA_DEMAIS = 20.0, 50.0
_FOLGA_REARME = 5.0
# a partir de quantas quedas na mesma rodada o aviso vira um só
_AGRUPAR = 3
_ARREDONDA = 1e-9  # 9,00 contra 10,00 é exatamente 10%, apesar do ponto flutuante


def _pct(v: float) -> str:
    return f"{v:+.1f}%".replace(".", ",")


def _preco(v: float) -> str:
    return f"R$ {v:.2f}".replace(".", ",")


def _mudou(db: Session, chave: str, valor: str) -> str | None:
    """Grava o valor novo e devolve o anterior (None na primeira leitura)."""
    est = db.query(VarreduraEstado).filter_by(categoria="ALERTA", chave=chave).first()
    if est is None:
        db.add(VarreduraEstado(categoria="ALERTA", chave=chave, valor=valor, atualizado_em=datetime.utcnow()))
        return None
    anterior = est.valor
    if anterior != valor:
        est.valor, est.atualizado_em = valor, datetime.utcnow()
    return anterior


def varrer_quedas(db: Session, posicoes: dict, dados: dict[str, dict], emitir, agora: datetime) -> int:
    """`dados` é o retorno de avisos_rsi._baixar_fechamentos."""
    swing = {t for (t,) in db.query(Tese.ticker).filter(Tese.status == "ATIVA", Tese.bloco_ips == "SWING_TRADE")}
    com_tese = {t for (t,) in db.query(Tese.ticker).filter(Tese.status == "ATIVA")}
    quando = f"(até {agora:%d/%m %H:%M}, preço com ~15 min de atraso)"
    no_dia: list[tuple[str, float, float, float | None]] = []
    n = 0

    for t, pos in sorted(posicoes.items()):
        d = dados.get(t)
        if d is None or d["data"] != agora.date():
            continue  # sem negócio hoje: não há queda nova
        preco, anterior = d["preco"], d.get("anterior")
        resultado = (preco / pos.custo_medio - 1) * 100 if pos.custo_medio else None

        if anterior:
            var = (preco / anterior - 1) * 100
            hoje = str(agora.date())
            if var <= -QUEDA_DIA + _ARREDONDA and _mudou(db, f"queda_dia:{t}", hoje) != hoje:
                no_dia.append((t, var, preco, resultado))

        if resultado is None:
            continue
        limite = QUEDA_SWING if t in swing else QUEDA_DEMAIS
        # o limite entra na chave: virar swing (ou deixar de ser) começa leitura nova
        chave = f"queda_compra:{limite:.0f}:{t}"
        if resultado <= -limite + _ARREDONDA:
            if _mudou(db, chave, "ABAIXO") == "ACIMA":
                regra = "da sua regra de swing" if t in swing else "da sua regra de longo prazo"
                tese = "hora de rever a tese" if t in com_tese else "sem tese registrada: hora de rever a posição"
                tese_obj = tese_ativa(db, t)
                if tese_obj:
                    abrir_chamada(db, tese_obj, "QUEDA", f"Queda de {_pct(resultado)} desde a compra (limite de {limite:.0f}%)")
                emitir(
                    db, "ALERTA", f"{t}: {_pct(resultado)} desde a compra, passou do limite de {limite:.0f}% {regra} · "
                    f"Preço {_preco(preco)}, custo médio {_preco(pos.custo_medio)} · {tese} {quando}",
                    ativo=t, fundamentos={"tipo": "queda_compra", "limite": limite, "resultado_pct": resultado, "preco": preco,
                                          "responder_tese": tese_obj.id if tese_obj else None},
                )
                n += 1
        elif resultado > -(limite - _FOLGA_REARME) or _primeira_leitura(db, chave):
            _mudou(db, chave, "ACIMA")

    no_dia.sort(key=lambda q: q[1])
    if len(no_dia) >= _AGRUPAR:
        lista = ", ".join(f"{t} {_pct(v)}" for t, v, _, _ in no_dia)
        emitir(
            db, "ALERTA", f"{len(no_dia)} ativos da carteira caíram {QUEDA_DIA:.0f}% ou mais hoje: {lista} {quando}",
            fundamentos={"tipo": "queda_dia", "limite": QUEDA_DIA, "ativos": {t: v for t, v, _, _ in no_dia}},
        )
        n += 1
    else:
        for t, v, preco, resultado in no_dia:
            posicao = f" · sua posição {_pct(resultado)}" if resultado is not None else ""
            tese = "tese ativa" if t in com_tese else "sem tese registrada"
            emitir(
                db, "ALERTA", f"{t}: {_pct(v)} hoje · Preço {_preco(preco)}{posicao} · {tese} {quando}",
                ativo=t, fundamentos={"tipo": "queda_dia", "limite": QUEDA_DIA, "variacao_pct": v, "preco": preco},
            )
            n += 1
    return n


def _primeira_leitura(db: Session, chave: str) -> bool:
    return db.query(VarreduraEstado.id).filter_by(categoria="ALERTA", chave=chave).first() is None
