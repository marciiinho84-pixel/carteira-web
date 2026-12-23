"""
engine/avisos_rsi.py — Avisos de RSI 30/70 e de preço-alvo da watchlist.

Regra definida pelo usuário (22/12/2026):
  RSI ≤ 30 → carteira E watchlist (zona de entrada)
  RSI ≥ 70 → só carteira (zona de saída)
  preço ≤ alvo → só watchlist

Um aviso por cruzamento: depois de avisar, só volta a avisar se o RSI se
afastar (acima de 35 / abaixo de 65) e cruzar de novo. O texto traz fatos
(preço, MACD, fundamentos, tese, resultado); não recomenda compra ou venda.

Preços do Yahoo, com ~15 min de atraso. Durante o pregão o candle do dia
ainda está aberto, então o RSI pode mudar até o fechamento.
"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from .avisos_queda import varrer_quedas
from .ingestao_utils import get_logger
from .tecnico import _macd, _rsi
from .teses_chamadas import abrir as abrir_chamada, tese_ativa
from ..db.models import Fundamento, IndicadorCVM, Tese, VarreduraEstado, WatchlistItem

log = get_logger("avisos_rsi")

RSI_ENTRADA, RSI_SAIDA = 30.0, 70.0
_REARMA_ENTRADA, _REARMA_SAIDA = 35.0, 65.0
_REARMA_ALVO = 1.03
# RSI de 14 períodos com suavização de Wilder só estabiliza com histórico
_MIN_CANDLES = 60

# Fundamentos mínimos para o aviso de RSI 30, definidos pelo usuário em
# 23/12/2026: não avisa com dívida acima de 3x nem com margem abaixo de 5%
# (no limite exato, avisa). None desliga o filtro.
DIV_LIQ_EBITDA_MAX: float | None = 3.0
MARGEM_EBITDA_MIN: float | None = 5.0  # em %, como na tabela fundamentos

# BDRs de ETF com histórico curto no Yahoo: o RSI é calculado pelo fundo
# original convertido em reais (proporção entre os dois conferida em 22/12/2026).
_FUNDO_ORIGINAL = {"BURA39": "URA", "BAER39": "ITA", "BOTZ39": "BOTZ", "BSLV39": "SLV"}

_BRT = ZoneInfo("America/Sao_Paulo")


def _baixar_fechamentos(tickers: list[str]) -> dict[str, dict]:
    """{ticker: {"closes": [...], "preco": último preço do próprio ativo,
    "anterior": fechamento do pregão anterior, "data": data do último candle,
    "via": fundo original ou None}}"""
    import yfinance as yf

    originais = {t: _FUNDO_ORIGINAL[t] for t in tickers if t in _FUNDO_ORIGINAL}
    simbolos = [f"{t}.SA" for t in tickers] + sorted(set(originais.values()))
    if originais:
        simbolos.append("BRL=X")
    df = yf.download(simbolos, period="1y", interval="1d", auto_adjust=True, progress=False)["Close"]

    out: dict[str, dict] = {}
    for t in tickers:
        if f"{t}.SA" not in df:
            continue
        propria = df[f"{t}.SA"].dropna()
        if propria.empty:
            continue
        serie, via = propria, None
        if len(propria) < _MIN_CANDLES and t in originais:
            via = originais[t]
            serie = (df[via].dropna() * df["BRL=X"].ffill()).dropna()
        if len(serie) < _MIN_CANDLES:
            log.warning(f"rsi: {t} com só {len(serie)} candles — sem aviso")
            continue
        out[t] = {
            "closes": [float(v) for v in serie], "preco": float(propria.iloc[-1]),
            "anterior": float(propria.iloc[-2]) if len(propria) > 1 else None,
            "data": propria.index[-1].date(), "via": via,
        }
    return out


def _estado(db: Session, categoria: str, chave: str) -> VarreduraEstado:
    row = db.query(VarreduraEstado).filter_by(categoria=categoria, chave=chave).first()
    if row is None:
        row = VarreduraEstado(categoria=categoria, chave=chave, valor="NEUTRO", atualizado_em=datetime.utcnow())
        db.add(row)
    return row


def _proximo_estado(anterior: str, rsi: float) -> str:
    if rsi <= RSI_ENTRADA:
        return "ENTRADA"
    if rsi >= RSI_SAIDA:
        return "SAIDA"
    if anterior == "ENTRADA" and rsi < _REARMA_ENTRADA:
        return "ENTRADA"
    if anterior == "SAIDA" and rsi > _REARMA_SAIDA:
        return "SAIDA"
    return "NEUTRO"


def _num(v: float, casas: int = 2) -> str:
    return f"{v:.{casas}f}".replace(".", ",")


def _guardar_leitura(db: Session, ticker: str, d: dict, rsi: float, agora: datetime) -> None:
    """Última leitura, para a tela da tese de swing mostrar sem ir ao Yahoo."""
    macd, sinal, _ = _macd(d["closes"])
    acima = None if macd[-1] is None or sinal[-1] is None else macd[-1] > sinal[-1]
    est = _estado(db, "RSI", f"leitura:{ticker}")
    est.valor = json.dumps({
        "rsi": round(rsi, 1), "macd_acima": acima, "preco": d["preco"],
        "data": str(d["data"]), "hora": f"{agora:%H:%M}" if d["data"] == agora.date() else None,
    })
    est.atualizado_em = datetime.utcnow()


def ultima_leitura(db: Session, ticker: str) -> dict | None:
    est = db.query(VarreduraEstado).filter_by(categoria="RSI", chave=f"leitura:{ticker}").first()
    return json.loads(est.valor) if est is not None else None


def regra_swing(db: Session, tese: Tese) -> dict | None:
    """A regra de entrada e saída do usuário aplicada à tese de swing. RSI em 70
    não derruba a tese: é o ponto em que ela pode ter cumprido o papel."""
    if tese.bloco_ips != "SWING_TRADE":
        return None
    out = {"entrada": RSI_ENTRADA, "saida": RSI_SAIDA, "rsi": None, "zona": None}
    leitura = ultima_leitura(db, tese.ticker)
    if leitura is not None:
        out.update(leitura)
        out["zona"] = "ENTRADA" if out["rsi"] <= RSI_ENTRADA else "SAIDA" if out["rsi"] >= RSI_SAIDA else "ESPERA"
    return out


def _fundamentos(db: Session, ticker: str) -> dict[str, float | None]:
    # Balanço oficial primeiro: o Yahoo chega a dar 4,0x onde o balanço dá 1,3x.
    # Se o oficial existe e está vazio (banco, EBITDA negativo), fica vazio.
    oficiais: dict[str, float | None] = {
        i.indicador: i.valor
        for i in db.query(IndicadorCVM).filter_by(ticker=ticker).order_by(IndicadorCVM.periodo)
    }
    if oficiais:
        return {k: oficiais.get(k) for k in ("DIV_LIQ_EBITDA", "MARGEM_EBITDA", "ROE", "INADIMPLENCIA")}
    out = {}
    for ind in ("DIV_LIQ_EBITDA", "MARGEM_EBITDA"):
        row = (
            db.query(Fundamento.valor)
            .filter(Fundamento.ticker == ticker, Fundamento.indicador == ind, Fundamento.valor.isnot(None))
            .order_by(Fundamento.fetched_at.desc())
            .first()
        )
        out[ind] = row[0] if row else None
    return out


def _fundamentos_reprovam(f: dict[str, float | None]) -> bool:
    """Só reprova com limite definido E dado existente — sem dado, o aviso sai
    e o texto diz que falta."""
    div, margem = f["DIV_LIQ_EBITDA"], f["MARGEM_EBITDA"]
    return bool(
        (DIV_LIQ_EBITDA_MAX is not None and div is not None and div > DIV_LIQ_EBITDA_MAX)
        or (MARGEM_EBITDA_MIN is not None and margem is not None and margem < MARGEM_EBITDA_MIN)
    )


def _contexto(db: Session, ticker: str, d: dict, f: dict, pos, zona: str | None = None) -> tuple[str, dict]:
    macd, sinal, _ = _macd(d["closes"])
    m, s = macd[-1], sinal[-1]
    partes = [f"Preço R$ {_num(d['preco'])}"]
    if m is not None and s is not None:
        partes.append(f"MACD {'acima' if m > s else 'abaixo'} do sinal")
    div, margem = f["DIV_LIQ_EBITDA"], f["MARGEM_EBITDA"]
    if div is not None:
        partes.append(f"dívida líq./EBITDA {_num(div, 1)}x")
    if margem is not None:
        partes.append(f"margem EBITDA {_num(margem, 1)}%")
    if f.get("ROE") is not None:
        partes.append(f"ROE {_num(f['ROE'], 1)}%")
    if f.get("INADIMPLENCIA") is not None:
        partes.append(f"inadimplência {_num(f['INADIMPLENCIA'], 1)}%")
    if all(v is None for v in f.values()):
        partes.append("sem fundamentos cadastrados")
    tese = db.query(Tese.id, Tese.bloco_ips).filter(Tese.ticker == ticker, Tese.status == "ATIVA").first()
    if tese and zona == "SAIDA" and tese.bloco_ips == "SWING_TRADE":
        partes.append("tese de swing chegou ao ponto de avaliar a saída")
    else:
        partes.append("tese ativa" if tese else "sem tese registrada")
    resultado = None
    if pos is not None and pos.custo_medio:
        resultado = (d["preco"] / pos.custo_medio - 1) * 100
        partes.append(f"sua posição {resultado:+.1f}%".replace(".", ","))
    if d["via"]:
        partes.append(f"RSI calculado pelo fundo original ({d['via']})")
    return " · ".join(partes), {
        "preco": d["preco"], "macd": m, "macd_sinal": s, "resultado_pct": resultado,
        "tese_ativa": bool(tese), "via": d["via"], **f,
    }


def varrer_rsi(db: Session, posicoes: dict, emitir, agora: datetime | None = None) -> dict[str, int]:
    """posicoes: {ticker: posição} da carteira gerida em renda variável.
    `emitir` é varredura_feed._emitir (injetado para evitar import circular)."""
    agora = agora or datetime.now(_BRT)
    watch = {w.ticker.upper(): w for w in db.query(WatchlistItem).filter(WatchlistItem.ativo == 1).all()}
    # tese de swing sem posição ainda: acompanha para mostrar o ponto de entrada
    teses = {t for (t,) in db.query(Tese.ticker).filter(Tese.status == "ATIVA", Tese.bloco_ips == "SWING_TRADE")}
    tickers = sorted(set(posicoes) | set(watch) | teses)
    n = {"RSI": 0, "ALVO": 0, "QUEDA": 0}
    if not tickers:
        return n
    dados = _baixar_fechamentos(tickers)
    n["QUEDA"] = varrer_quedas(db, posicoes, dados, emitir, agora)

    for t in tickers:
        d = dados.get(t)
        if d is None:
            continue
        rsi = _rsi(d["closes"])[-1]
        _guardar_leitura(db, t, d, rsi, agora)
        if d["data"] != agora.date():
            continue  # sem negócio hoje: o candle é antigo, não há cruzamento novo
        f = _fundamentos(db, t)
        pos = posicoes.get(t)
        quando = f"(até {agora:%d/%m %H:%M}, preço com ~15 min de atraso)"

        est = _estado(db, "RSI", f"rsi:{t}")
        novo = _proximo_estado(est.valor, rsi)
        if novo == "ENTRADA" and _fundamentos_reprovam(f):
            log.info(f"rsi: {t} em {rsi:.1f}, mas abaixo dos fundamentos mínimos — sem aviso")
            novo = est.valor if est.valor != "SAIDA" else "NEUTRO"
        elif novo != est.valor and (novo == "ENTRADA" or (novo == "SAIDA" and pos is not None)):
            texto, extra = _contexto(db, t, d, f, pos, novo)
            zona = "zona de entrada" if novo == "ENTRADA" else "zona de saída"
            limite = "30 ou menos" if novo == "ENTRADA" else "70 ou mais"
            onde = "carteira" if pos is not None else "watchlist" if t in watch else "tese"
            tese = tese_ativa(db, t) if novo == "SAIDA" else None
            if tese is not None and tese.bloco_ips == "SWING_TRADE":
                abrir_chamada(db, tese, "RSI", f"RSI em {_num(rsi, 1)}: ponto de avaliar a saída do swing")
                extra["responder_tese"] = tese.id
            emitir(
                db, "RSI", f"{t}: RSI em {_num(rsi, 1)} ({limite}, {zona} da sua regra) · {onde} · {texto} {quando}",
                ativo=t, fundamentos={"rsi": rsi, "zona": novo, "origem": onde, **extra},
            )
            n["RSI"] += 1
        if novo != est.valor:
            est.valor, est.atualizado_em = novo, datetime.utcnow()

        w = watch.get(t)
        if w is not None and w.preco_alvo:
            # o alvo entra na chave: mudar o alvo rearma o aviso
            est = _estado(db, "ALVO", f"alvo:{w.id}:{w.preco_alvo}")
            if d["preco"] <= w.preco_alvo and est.valor != "ATINGIDO":
                texto, extra = _contexto(db, t, d, f, pos)
                emitir(
                    db, "ALVO", f"{t}: atingiu seu preço-alvo de entrada de R$ {_num(w.preco_alvo)} · "
                    f"RSI {_num(rsi, 1)} · {texto} {quando}",
                    ativo=t, referencia_id=w.id, fundamentos={"rsi": rsi, "alvo": w.preco_alvo, **extra},
                )
                est.valor, est.atualizado_em = "ATINGIDO", datetime.utcnow()
                n["ALVO"] += 1
            elif d["preco"] > w.preco_alvo * _REARMA_ALVO and est.valor == "ATINGIDO":
                est.valor, est.atualizado_em = "NEUTRO", datetime.utcnow()
    return n
