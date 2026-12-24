"""
engine/noticias_rss.py — Notícias por ativo via Google News RSS.

yfinance .news é descontinuado como fonte (instável, frequentemente vazio) —
substituído por Google News RSS, persistido em `noticias` (UPSERT por
ticker+titulo, dedupe pedido na Fase 5) e lido de lá por noticias_ativos.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import quote

import feedparser
import pandas as pd
import requests

from . import noticias_filtro as filtro, taxonomia
from .ingestao_utils import get_logger, registrar_job_run, retry_padrao, upsert_df
from ..db.models import Noticia
from ..db.session import get_session

log = get_logger("noticias_rss")

_RSS_BASE = "https://news.google.com/rss/search"
_TIMEOUT = 20

def _url_rss(query: str) -> str:
    return f"{_RSS_BASE}?q={quote(query)}&hl=pt-BR&gl=BR&ceid=BR:pt-419"


@retry_padrao
def _buscar_feed(url: str):
    resp = requests.get(url, timeout=_TIMEOUT)
    resp.raise_for_status()
    return feedparser.parse(resp.content)


def _extrair_publicado_em(entry) -> datetime | None:
    parsed = entry.get("published_parsed")
    if not parsed:
        return None
    try:
        return datetime(*parsed[:6])
    except (TypeError, ValueError):
        return None


def _extrair_fonte(entry) -> str | None:
    src = entry.get("source")
    if isinstance(src, dict) and src.get("title"):
        return src["title"]
    # Google News RSS costuma sufixar o título com " - Nome da Fonte"
    titulo = entry.get("title", "")
    if " - " in titulo:
        return titulo.rsplit(" - ", 1)[-1]
    return None


def coletar_noticias_ticker(ticker: str) -> list[dict]:
    """Notícias dos últimos 2 dias de um ativo (ou do cenário), só as que casam
    com ele (engine/noticias_filtro.py). O Google alarga a busca com poucos
    resultados e devolve manchete popular: se nada casar, não entra nada."""
    nome = taxonomia.nome_empresa(ticker)
    consulta = filtro.consulta(ticker, nome)
    if consulta is None:
        return []
    feed = _buscar_feed(_url_rss(consulta))

    vistos: set[str] = set()
    out, descartadas = [], 0
    for entry in feed.entries:
        titulo = entry.get("title", "").strip()
        if not titulo or titulo in vistos:
            continue
        vistos.add(titulo)
        if not filtro.relevante(titulo, ticker, nome):
            descartadas += 1
            continue
        out.append({
            "ticker": ticker.upper(),
            "titulo": titulo,
            "fonte": _extrair_fonte(entry),
            "url": entry.get("link"),
            "publicado_em": _extrair_publicado_em(entry),
        })
    if descartadas:
        log.info(f"noticias_rss: {ticker}: {descartadas} sem relação, {len(out)} mantidas")
    return out


def coletar_noticias(tickers: list[str]) -> dict:
    """Coleta notícias via Google News RSS para os tickers dados. UPSERT
    (ticker+titulo) em `noticias` — dedupe entre coletas do mesmo dia."""
    with registrar_job_run("noticias_rss") as job:
        agora = datetime.utcnow()
        linhas: list[dict] = []
        invalidos = 0

        for ticker in tickers:
            try:
                itens = coletar_noticias_ticker(ticker)
            except Exception as e:
                log.warning(f"noticias_rss: falha em {ticker} — {e}")
                invalidos += 1
                continue
            for item in itens:
                item["coletado_em"] = agora
                linhas.append(item)

        n = 0
        if linhas:
            df = pd.DataFrame(linhas)
            with get_session() as db:
                n = upsert_df(db, Noticia.__table__, ["ticker", "titulo"], df)

        job.linhas_gravadas = n
        job.linhas_invalidas = invalidos
        log.info(f"noticias_rss: {len(tickers)} tickers, {n} notícias, {invalidos} inválidos")
        return {"linhas_gravadas": n, "linhas_invalidas": invalidos, "tickers_processados": len(tickers)}


def ler_noticias(tickers: list[str] | None = None, dias: int = 7) -> list[dict]:
    """Lê notícias persistidas dos últimos `dias` dias (por publicado_em, ou
    coletado_em se a data de publicação não veio no feed)."""
    corte = datetime.utcnow() - timedelta(days=dias)
    with get_session() as db:
        q = db.query(Noticia).filter(
            (Noticia.publicado_em >= corte) | (Noticia.publicado_em.is_(None) & (Noticia.coletado_em >= corte))
        ).order_by(Noticia.publicado_em.desc().nullslast())
        q = q.filter(Noticia.triagem.is_(None) | (Noticia.triagem == "FATO"))
        if tickers:
            q = q.filter(Noticia.ticker.in_([t.upper() for t in tickers]))
        return [
            {
                "ticker": r.ticker,
                "titulo": r.titulo,
                "resumo": r.resumo,
                "fonte": r.fonte,
                "link": r.url,
                "data": r.publicado_em.strftime("%Y-%m-%d") if r.publicado_em else "",
            }
            for r in q.all()
        ]
