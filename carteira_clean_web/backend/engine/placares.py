"""
engine/placares.py — O que funcionou, medido.

Avisos: o que o usuário achou de cada um, por tipo.

Decisões: cada ciclo de um ativo (da primeira compra até zerar, ou até hoje) é
comparado com pôr o mesmo dinheiro, nos mesmos dias, no índice do bloco. Venda
parcial tira do índice a mesma fração. Posição aberta conta: olhar só o que foi
vendido esconde as perdas que continuam na carteira.

Só renda variável da carteira gerida. FUNCEF e renda fixa ficam de fora.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from statistics import mean

from sqlalchemy.orm import Session

from .brinson import _BENCH_BLOCO
from .constantes import COTIZADO_PUBLICO, PROVENTOS
from .utils import preco_em
from ..db.models import ObservacaoFeed

AVALIACOES = ("UTIL", "MUDOU", "RUIDO", "TARDE")
AMOSTRA_MINIMA = 20
_NOME_INDICE = {"IBOV": "Ibovespa", "NASDAQ_BRL": "Nasdaq em reais", "OURO_BRL": "ouro em reais"}
_ENTRADAS = {"COMPRA", "SALDO_INICIAL", "APORTE"}
_SAIDAS = {"VENDA", "VENCIMENTO", "RESGATE"}


# ─── Avisos ─────────────────────────────────────────────────────────────────

def placar_avisos(db: Session, dias: int = 90, agora: datetime | None = None) -> dict:
    desde = (agora or datetime.utcnow()) - timedelta(days=dias)
    tipos: dict[str, dict] = {}
    for cat, av in db.query(ObservacaoFeed.categoria, ObservacaoFeed.avaliacao).filter(ObservacaoFeed.criado_em >= desde):
        t = tipos.setdefault(cat, {"categoria": cat, "enviados": 0, **{a.lower(): 0 for a in AVALIACOES}})
        t["enviados"] += 1
        if av:
            t[av.lower()] += 1
    for t in tipos.values():
        t["avaliados"] = sum(t[a.lower()] for a in AVALIACOES)
        t["pct_bons"] = round((t["util"] + t["mudou"]) / t["avaliados"] * 100) if t["avaliados"] else None
    return {
        "dias": dias, "avaliados": sum(t["avaliados"] for t in tipos.values()), "amostra_minima": AMOSTRA_MINIMA,
        "tipos": sorted(tipos.values(), key=lambda t: (-t["avaliados"], -t["enviados"])),
    }


# ─── Decisões ───────────────────────────────────────────────────────────────

def serie_do_indice(nome: str, benchmarks: dict) -> dict[date, float]:
    if nome == "IBOV":
        return benchmarks.get("IBOV", {})
    base = benchmarks.get({"NASDAQ_BRL": "NASDAQ", "OURO_BRL": "OURO"}[nome], {})
    dolar = benchmarks.get("USDBRL", {})
    return {d: v * c for d, v in base.items() if v and (c := preco_em(dolar, d))}


def ciclos_do_ativo(eventos: list[dict], preco_hoje: float | None, indice: dict[date, float], hoje: date) -> list[dict]:
    """eventos: só os do ativo, em ordem. Provento depois de zerar entra no
    ciclo que o gerou."""
    ciclos: list[dict] = []
    atual: dict | None = None
    for ev in eventos:
        tipo, qtd, valor, dia = ev["tipo"], abs(ev["qtd"] or 0.0), abs(ev["valor"] or 0.0), ev["data"]
        if tipo in _ENTRADAS and qtd > 0:
            if atual is None:
                atual = {"inicio": dia, "fim": None, "qtd": 0.0, "posto": 0.0, "tirado": 0.0, "cotas": 0.0, "indice_tirado": 0.0,
                         "comparavel": True}
                ciclos.append(atual)
            p = preco_em(indice, dia)
            # saldo inicial entra pelo custo, de uma compra em data desconhecida
            if tipo == "SALDO_INICIAL" or not p:
                atual["comparavel"] = False
            else:
                atual["cotas"] += valor / p
            atual["qtd"] += qtd
            atual["posto"] += valor
        elif tipo == "BONIFICACAO" and atual is not None:
            atual["qtd"] += qtd
        elif tipo in _SAIDAS and atual is not None and atual["qtd"] > 1e-9:
            fracao = min(qtd / atual["qtd"], 1.0)
            p = preco_em(indice, dia)
            if p:
                atual["indice_tirado"] += atual["cotas"] * fracao * p
            else:
                atual["comparavel"] = False
            atual["cotas"] *= 1 - fracao
            atual["qtd"] -= qtd
            atual["tirado"] += valor
            if atual["qtd"] <= 1e-6:
                atual["qtd"], atual["fim"], atual = 0.0, dia, None
        elif tipo in PROVENTOS and ciclos:
            ciclos[-1]["tirado"] += valor

    out = []
    p_hoje = preco_em(indice, hoje)
    for c in ciclos:
        aberta = c["fim"] is None
        if c["posto"] <= 0 or (aberta and not preco_hoje):
            continue  # sem preço não há resultado a medir
        resultado = c["tirado"] + (c["qtd"] * preco_hoje if aberta else 0.0) - c["posto"]
        no_indice = None
        if c["comparavel"] and (not aberta or p_hoje):
            no_indice = c["indice_tirado"] + (c["cotas"] * p_hoje if aberta else 0.0) - c["posto"]
        out.append({
            "inicio": c["inicio"], "fim": c["fim"], "aberta": aberta, "dias": ((c["fim"] or hoje) - c["inicio"]).days,
            "posto": c["posto"], "resultado": resultado, "resultado_pct": resultado / c["posto"] * 100,
            "indice_pct": no_indice / c["posto"] * 100 if no_indice is not None else None,
            "diferenca": resultado - no_indice if no_indice is not None else None,
        })
    return out


def _resumo(ciclos: list[dict]) -> dict:
    ganhos = [c for c in ciclos if c["resultado"] > 0]
    perdas = [c for c in ciclos if c["resultado"] < 0]
    comp = [c for c in ciclos if c["diferenca"] is not None]
    g = mean(c["resultado_pct"] for c in ganhos) if ganhos else None
    p = mean(c["resultado_pct"] for c in perdas) if perdas else None
    return {
        "total": len(ciclos), "com_ganho": len(ganhos), "com_perda": len(perdas),
        "ganho_medio_pct": g, "perda_media_pct": p, "ganho_sobre_perda": g / -p if g is not None and p else None,
        "dias_ganho": round(mean(c["dias"] for c in ganhos)) if ganhos else None,
        "dias_perda": round(mean(c["dias"] for c in perdas)) if perdas else None,
        "comparaveis": len(comp), "venceram_indice": sum(c["diferenca"] > 0 for c in comp),
        "diferenca_total": sum(c["diferenca"] for c in comp) if comp else None,
        # os dois lados da conta, só com o que tem comparação: a diferença é um menos o outro
        "resultado_comparavel": sum(c["resultado"] for c in comp) if comp else None,
        "indice_comparavel": sum(c["resultado"] - c["diferenca"] for c in comp) if comp else None,
        "resultado_total": sum(c["resultado"] for c in ciclos),
    }


def placar_decisoes(estado: dict, benchmarks: dict) -> dict:
    ativos, hoje = estado.get("ativos", {}), estado["hoje"]
    por_ativo: dict[str, list[dict]] = {}
    for ev in estado.get("eventos", []):
        por_ativo.setdefault(ev["ativo"], []).append(ev)
    series = {n: serie_do_indice(n, benchmarks) for n in _NOME_INDICE}
    itens = []
    for ticker, evs in por_ativo.items():
        info = ativos.get(ticker, {})
        if info.get("familia") not in COTIZADO_PUBLICO or info.get("composite") != "Gerida":
            continue
        bloco = info.get("bloco_ips") or "FORA_IPS"
        nome = _BENCH_BLOCO.get(bloco, "IBOV")
        nome = nome if nome in series else "IBOV"
        preco = preco_em(estado.get("precos_publicos", {}).get(ticker, {}), hoje)
        for c in ciclos_do_ativo(evs, preco, series[nome], hoje):
            itens.append({"ticker": ticker, "bloco": bloco, "indice": _NOME_INDICE[nome], **c})
    itens.sort(key=lambda c: c["diferenca"] if c["diferenca"] is not None else c["resultado"])
    return {
        "amostra_minima": AMOSTRA_MINIMA, "geral": _resumo(itens),
        "abertas": _resumo([c for c in itens if c["aberta"]]), "encerradas": _resumo([c for c in itens if not c["aberta"]]),
        "blocos": [{"bloco": b, **_resumo([c for c in itens if c["bloco"] == b])} for b in sorted({c["bloco"] for c in itens})],
        "itens": itens,
    }
