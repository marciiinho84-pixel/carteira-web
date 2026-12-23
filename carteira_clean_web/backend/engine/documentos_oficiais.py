"""
engine/documentos_oficiais.py — Resultados e comunicados de QUALQUER empresa da
B3, sob demanda, para o Maestro não depender de site de terceiros.

Fonte: arquivo do IPE (CVM, atualizado toda semana) mais a consulta do RAD para
os dias que o arquivo ainda não tem. Nada é gravado no banco. O documento é
escolhido pelo número do protocolo; o endereço sai sempre da lista da CVM, nunca
de um texto recebido.
"""
from __future__ import annotations

import csv
import io
import os
import re
import tempfile
import time
import unicodedata
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from .documentos_cvm import (
    _BRT, _HEADERS, _TIMEOUT, RadIndisponivel, _baixar_pdf, _codigo, _consultar_rad, parse_rad,
)
from .eventos_cvm import _URL_IPE
from .ingestao_utils import get_logger
from ..db.models import EmpresaCVM
from ..db.session import get_session

log = get_logger("documentos_oficiais")

_VALE_ARQUIVO = 12 * 3600
_VALE_RAD = 600
_RAD_MAX_DIAS = 10
_MAX_LISTA = 40
_MAX_PAGINAS = 120
_MAX_TEXTO = 40_000  # ~13 mil tokens: o suficiente para as páginas de número

# formalidade que só ocuparia a lista
_FORA = ("Valores Mobiliários negociados", "Assembleia", "Calendário", "Política", "Código de Conduta",
         "Regimento", "Estatuto", "Plano de Remuneração", "Escrituras", "Relatório Proventos")
_OUTRO_IDIOMA = re.compile(r"ingl[eê]s|english", re.I)
_NUMEROS = ("divida liquida", "divida bruta", "alavancagem", "ebitda", "receita liquida", "lucro liquido",
            "fluxo de caixa", "caixa liquido", "guidance", "backlog", "endividamento", "margem")

_rad_cache: dict[date, tuple[float, list[dict]]] = {}


def _arquivo_ipe(ano: int) -> Path:
    destino = Path(os.getenv("CACHE_DIR") or tempfile.gettempdir()) / f"ipe_{ano}.zip"
    if destino.exists() and time.time() - destino.stat().st_mtime < _VALE_ARQUIVO:
        return destino
    try:
        r = requests.get(_URL_IPE.format(ano=ano), timeout=_TIMEOUT, headers=_HEADERS)
        r.raise_for_status()
        parcial = destino.with_suffix(f".{os.getpid()}.tmp")
        parcial.write_bytes(r.content)
        parcial.replace(destino)
    except requests.RequestException:
        if not destino.exists():
            raise
        log.warning("ipe: CVM fora do ar; usando o arquivo anterior")
    return destino


def _do_ipe(ano: int, codigo: str) -> tuple[list[dict], date | None]:
    """Documentos da empresa e a última data de entrega que o arquivo cobre."""
    docs, ultima = [], ""
    with zipfile.ZipFile(_arquivo_ipe(ano)) as zf:
        nome = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
        with zf.open(nome) as f:
            for r in csv.DictReader(io.TextIOWrapper(f, encoding="latin-1"), delimiter=";"):
                ultima = max(ultima, r["Data_Entrega"])
                prot = re.search(r"numProtocolo=(\d+)", r["Link_Download"])
                if _codigo(r["Codigo_CVM"]) != codigo or not prot:
                    continue
                docs.append({
                    "protocolo": prot.group(1), "data": r["Data_Entrega"], "categoria": r["Categoria"].strip(),
                    "tipo": r["Tipo"].strip(), "assunto": r["Assunto"].strip(), "url": r["Link_Download"],
                })
    return docs, date.fromisoformat(ultima) if ultima else None


def _do_rad(desde: date, hoje: date, codigo: str) -> list[dict]:
    desde = max(desde, hoje - timedelta(days=_RAD_MAX_DIAS))
    quando, docs = _rad_cache.get(desde, (0.0, []))
    if time.time() - quando > _VALE_RAD:
        docs = parse_rad(_consultar_rad(desde, hoje))
        _rad_cache.clear()
        _rad_cache[desde] = (time.time(), docs)
    return [
        {"protocolo": d["protocolo"], "data": f"{d['entregue_em']:%Y-%m-%d}", "categoria": d["categoria"],
         "tipo": d["tipo"] or "", "assunto": d["assunto"] or "", "url": d["url"]}
        for d in docs if d["codigo_cvm"] == codigo and "frmDownloadDocumento" in d["url"]
    ]


def _empresa(ticker: str) -> EmpresaCVM | None:
    with get_session() as db:
        return db.query(EmpresaCVM).filter_by(ticker=ticker).first()


def _todos(ticker: str, dias: int) -> dict:
    empresa = _empresa(ticker)
    if empresa is None:
        return {"erro": f"{ticker} não está no cadastro de empresas da CVM. BDR, ETF e fundo não entregam documento lá."}
    hoje = datetime.now(_BRT).date()
    corte = hoje - timedelta(days=dias)
    docs: dict[str, dict] = {}
    cobre: date | None = None
    aviso = None
    for ano in range(corte.year, hoje.year + 1):
        try:
            lista, ate = _do_ipe(ano, empresa.codigo_cvm)
        except requests.HTTPError:
            continue  # em janeiro o arquivo do ano novo ainda não existe
        cobre = max(filter(None, (cobre, ate)), default=None)
        docs.update({d["protocolo"]: d for d in lista})
    try:
        docs.update({d["protocolo"]: d for d in _do_rad(cobre or corte, hoje, empresa.codigo_cvm)})
    except (RadIndisponivel, requests.RequestException) as e:
        log.warning(f"rad indisponível: {e}")
        aviso = f"A consulta do dia na CVM falhou: pode faltar documento entregue depois de {cobre}."
    recentes = [d for d in docs.values() if d["data"] >= str(corte)]
    return {"empresa": empresa.nome, "docs": sorted(recentes, key=lambda d: d["data"], reverse=True), "aviso": aviso}


def listar(ticker: str, dias: int = 200) -> dict:
    ticker = ticker.strip().upper()
    r = _todos(ticker, max(1, min(int(dias), 730)))
    if "erro" in r:
        return r
    uteis = [d for d in r["docs"] if not d["categoria"].startswith(_FORA) and not _OUTRO_IDIOMA.search(d["assunto"])]
    return {
        "ticker": ticker, "empresa": r["empresa"], "fonte": "CVM (documentos entregues pela própria empresa)",
        "documentos": [{k: v[:200] for k, v in d.items() if k != "url" and v} for d in uteis[:_MAX_LISTA]],
        **({"aviso": r["aviso"]} if r["aviso"] else {}),
    }


def _simples(txt: str) -> str:
    return unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode().lower()


def escolher_paginas(paginas: list[str], foco: str = "", limite: int = _MAX_TEXTO) -> list[int]:
    """Índices das páginas que cabem no limite: a abertura e as que mais tratam
    do foco pedido e dos números que sustentam uma análise."""
    if sum(map(len, paginas)) <= limite:
        return list(range(len(paginas)))
    termos = [t for t in _simples(foco).split() if len(t) > 3]

    def nota(i: int) -> float:
        p = _simples(paginas[i])
        tabela = min(len(re.findall(r"\d", p)), 400) / 100
        return sum(3 * min(p.count(t), 5) for t in termos) + sum(min(p.count(t), 4) for t in _NUMEROS) + tabela

    escolhidas, total = [], 0
    for i in [0, 1, *sorted(range(2, len(paginas)), key=nota, reverse=True)]:
        if i < len(paginas) and total + len(paginas[i]) <= limite:
            escolhidas.append(i)
            total += len(paginas[i])
    return sorted(escolhidas)


def ler(ticker: str, protocolo: str, foco: str = "", paginas: list[int] | None = None) -> dict:
    from pypdf import PdfReader

    ticker = ticker.strip().upper()
    r = _todos(ticker, 730)
    if "erro" in r:
        return r
    doc = next((d for d in r["docs"] if d["protocolo"] == str(protocolo).strip()), None)
    if doc is None:
        return {"erro": f"O protocolo {protocolo} não é de um documento de {ticker}. Use a lista de documentos."}
    try:
        leitor = PdfReader(io.BytesIO(_baixar_pdf(doc["url"])))
        textos = [p.extract_text() or "" for p in leitor.pages[:_MAX_PAGINAS]]
    except Exception as e:  # rede ou PDF quebrado
        log.warning(f"não abri o protocolo {protocolo}: {type(e).__name__}")
        return {"erro": "Não consegui abrir este documento na CVM agora.", "url": doc["url"]}
    if sum(map(len, textos)) < 200:
        return {"erro": "O documento é uma imagem digitalizada, sem texto para ler.", "url": doc["url"]}
    if paginas:
        pedidas = [n - 1 for n in paginas if 1 <= n <= len(textos)]
        usar = [pedidas[i] for i in escolher_paginas([textos[i] for i in pedidas], foco)]
    else:
        usar = escolher_paginas(textos, foco)
    lidas = {i + 1 for i in usar}
    faltam = [n for n in range(1, len(textos) + 1) if n not in lidas]
    return {
        "ticker": ticker, "empresa": r["empresa"], "documento": doc["assunto"] or doc["categoria"], "data": doc["data"],
        "url": doc["url"], "fonte": "documento oficial entregue à CVM",
        "texto": "\n".join(f"[página {i + 1}]\n{textos[i]}" for i in usar),
        **({"paginas_nao_mostradas": faltam} if faltam else {}),
    }
