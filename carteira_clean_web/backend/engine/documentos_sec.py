"""
engine/documentos_sec.py — Documentos dos BDRs, entregues à SEC.

A lista (data, hora, formulário e assunto) é pública e aberta em data.sec.gov.
O texto fica em www.sec.gov, que só atende programa identificado com um contato:
é a regra de acesso deles. O contato vem de SEC_CONTATO, definido pelo usuário;
sem ele o app avisa que o documento saiu, com o link, e o Vigia não lê.

`entregue_em` fica no horário de Brasília, como nos documentos da CVM.
"""
from __future__ import annotations

import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser

import requests

from .documentos_cvm import _BRT
from .indicadores_sec import CIK
from .ingestao_utils import get_logger, registrar_job_run, retry_padrao
from ..db.models import DocumentoCVM, JobRun, Tese, WatchlistItem
from ..db.session import get_session

log = get_logger("documentos_sec")

JOB = "documentos_sec"
_LISTA = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
_PASTA = "https://www.sec.gov/Archives/edgar/data/{cik}/{pasta}/{arquivo}"
_AGENTE = "monitor-documentos/1.0 (uso pessoal)"
_JANELA_INICIAL_DIAS, _JANELA_MAX_DIAS = 3, 10
_MAX_BYTES = 12_000_000

COMUNICADO, BALANCO = "Comunicado à SEC", "Balanço na SEC"
_FORMULARIOS = {"8-K": COMUNICADO, "6-K": COMUNICADO, "10-Q": BALANCO, "10-K": BALANCO, "20-F": BALANCO, "40-F": BALANCO}
_ITENS = {
    "1.01": "contrato relevante", "1.02": "fim de contrato relevante", "1.03": "recuperação judicial ou falência",
    "1.05": "incidente de segurança digital", "2.01": "compra ou venda de ativos concluída", "2.02": "resultado do período",
    "2.03": "nova dívida relevante", "2.04": "vencimento antecipado de dívida", "2.05": "custos de reestruturação",
    "2.06": "perda contábil relevante", "3.01": "aviso de saída da bolsa", "3.02": "emissão privada de ações",
    "4.01": "troca de auditor", "4.02": "balanço anterior deixou de ser confiável", "5.01": "mudança de controle",
    "5.02": "mudança na diretoria ou no conselho", "7.01": "comunicado ao mercado", "8.01": "outros fatos relevantes",
}
_NOME_BALANCO = {"10-Q": "balanço trimestral", "10-K": "balanço anual", "20-F": "balanço anual", "40-F": "balanço anual"}


def contato() -> str:
    return os.environ.get("SEC_CONTATO", "").strip()


@retry_padrao
def _baixar_lista(cik: int) -> dict:
    r = requests.get(_LISTA.format(cik=cik), headers={"User-Agent": _AGENTE}, timeout=30)
    r.raise_for_status()
    return r.json()


def ler_lista(dados: dict, cik: int, desde: date) -> list[dict]:
    """Formulários que importam. Comunicado só com itens de rotina (anexos,
    estatuto, resultado de assembleia) não entra."""
    r = dados["filings"]["recent"]
    docs = []
    for i, form in enumerate(r["form"]):
        base = form.removesuffix("/A")
        if base not in _FORMULARIOS:
            continue
        aceito = datetime.fromisoformat(r["acceptanceDateTime"][i].replace("Z", "+00:00"))
        if aceito.tzinfo is None:
            aceito = aceito.replace(tzinfo=timezone.utc)
        entregue = aceito.astimezone(_BRT).replace(tzinfo=None, microsecond=0)
        if entregue.date() < desde:
            continue
        itens = [x.strip() for x in (r["items"][i] or "").split(",") if x.strip()]
        assuntos = [_ITENS[x] for x in itens if x in _ITENS]
        if base == "8-K" and not assuntos:
            continue
        assunto = _NOME_BALANCO.get(base) or ", ".join(assuntos) or None
        docs.append({
            "protocolo": r["accessionNumber"][i], "versao": 1, "categoria": _FORMULARIOS[base], "tipo": form,
            "especie": ",".join(itens) or None, "referencia": r["reportDate"][i] or None, "entregue_em": entregue,
            "assunto": (assunto + (" (correção)" if form.endswith("/A") else "")) if assunto else None,
            "url": _PASTA.format(cik=cik, pasta=r["accessionNumber"][i].replace("-", ""), arquivo=r["primaryDocument"][i]),
        })
    return docs


def _acompanhados(db, tickers: list[str]) -> list[str]:
    alvo = {t.upper() for t in tickers}
    alvo |= {t.upper() for (t,) in db.query(WatchlistItem.ticker).filter(WatchlistItem.ativo == 1)}
    alvo |= {t.upper() for (t,) in db.query(Tese.ticker).filter(Tese.status == "ATIVA")}
    return sorted(alvo & set(CIK))


def _desde(db, hoje: date) -> date:
    ultimo = (
        db.query(JobRun.iniciado_em).filter(JobRun.job == JOB, JobRun.status == "sucesso")
        .order_by(JobRun.iniciado_em.desc()).first()
    )
    if ultimo is None:
        return hoje - timedelta(days=_JANELA_INICIAL_DIAS)
    # um dia de folga: documento da noite aparece na lista com atraso
    return max(ultimo[0].date() - timedelta(days=1), hoje - timedelta(days=_JANELA_MAX_DIAS))


def coletar(tickers: list[str], hoje: date | None = None) -> dict:
    hoje = hoje or datetime.now(_BRT).date()
    with get_session() as db:
        alvo, desde = _acompanhados(db, tickers), _desde(db, hoje)
    with registrar_job_run(JOB) as job:
        novos, falhas = 0, []
        for ticker in alvo:
            try:
                docs = ler_lista(_baixar_lista(CIK[ticker]), CIK[ticker], desde)
            except (requests.RequestException, KeyError, ValueError) as e:
                falhas.append(f"{ticker}: {type(e).__name__}")
                continue
            with get_session() as db:
                for d in docs:
                    if db.query(DocumentoCVM.id).filter_by(ticker=ticker, protocolo=d["protocolo"], versao=1).first() is None:
                        db.add(DocumentoCVM(ticker=ticker, fonte="sec", coletado_em=datetime.utcnow(), **d))
                        novos += 1
                db.commit()
            time.sleep(0.2)  # bem abaixo do limite público de 10 por segundo
        job.linhas_gravadas, job.linhas_invalidas = novos, len(falhas)
        if falhas and len(falhas) == len(alvo):
            raise RuntimeError("; ".join(falhas))
    return {"linhas_gravadas": novos, "falhas": falhas}


# ─── Texto do documento ─────────────────────────────────────────────────────

class _Texto(HTMLParser):
    _FORA = {"script", "style", "ix:header", "title"}
    _QUEBRA = {"p", "div", "tr", "br", "li", "h1", "h2", "h3", "h4", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.partes, self._mudo = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self._FORA:
            self._mudo += 1
        elif tag in self._QUEBRA:
            self.partes.append("\n")
        elif tag in ("td", "th"):
            self.partes.append(" ")

    def handle_endtag(self, tag):
        if tag in self._FORA and self._mudo:
            self._mudo -= 1

    def handle_data(self, data):
        if not self._mudo:
            self.partes.append(data)


def html_para_texto(html: str) -> str:
    p = _Texto()
    p.feed(html)
    linhas = (re.sub(r"[ \t\xa0]+", " ", l).strip() for l in "".join(p.partes).split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(linhas)).strip()


def extrair_partes(bruto: str) -> str:
    """O arquivo da entrega traz o formulário e os anexos em sequência. Serve o
    formulário e o anexo 99, onde vem o comunicado de fato."""
    textos = []
    for doc in bruto.split("<DOCUMENT>")[1:]:
        tipo = (re.search(r"<TYPE>([^\s<]+)", doc) or [None, ""])[1]
        if tipo.startswith(("8-K", "6-K", "EX-99")):
            corpo = doc.split("<TEXT>", 1)[-1].split("</TEXT>", 1)[0]
            textos.append(html_para_texto(corpo))
    return "\n\n".join(t for t in textos if t)


def baixar_texto(url: str) -> str:
    """Só com contato definido. Para no primeiro anexo de dados ou no limite."""
    quem = contato()
    if not quem:
        raise RuntimeError("SEC_CONTATO não definido")
    partes = re.fullmatch(r"https://www\.sec\.gov/Archives/edgar/data/(\d+)/(\d{10})(\d{2})(\d{6})/.+", url)
    if not partes:
        raise ValueError("endereço fora do padrão da SEC")
    cik, a, b, c = partes.groups()
    completo = f"https://www.sec.gov/Archives/edgar/data/{cik}/{a}{b}{c}/{a}-{b}-{c}.txt"
    pedacos, total = [], 0
    with requests.get(completo, headers={"User-Agent": f"{_AGENTE.split(' ')[0]} {quem}"}, timeout=60, stream=True) as r:
        r.raise_for_status()
        for p in r.iter_content(65_536):
            pedacos.append(p)
            total += len(p)
            if total > _MAX_BYTES or b"<TYPE>EX-101" in p or b"<TYPE>GRAPHIC" in p:
                break
    return extrair_partes(b"".join(pedacos).decode("utf-8", "replace"))
