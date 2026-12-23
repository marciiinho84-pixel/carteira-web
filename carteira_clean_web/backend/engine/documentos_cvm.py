"""
engine/documentos_cvm.py — Documentos entregues à CVM, com minutos de atraso.

Fonte principal: consulta pública do RAD (rad.cvm.gov.br), que lista em ~1 min
os documentos do dia de TODAS as empresas numa única chamada. Não é uma API
oficial: se a CVM ligar o captcha ou mudar o formato, o coletor PARA com
RadIndisponivel — nunca tenta contornar. O arquivo semanal do IPE
(eventos_cvm.py) continua como conferência e plano B (`conferir_com_ipe`).

O casamento documento → ticker usa o mapa oficial da própria CVM
(Formulário Cadastral, tabela empresas_cvm), não um cadastro manual.

Horários: `entregue_em` fica no horário de Brasília (como a CVM publica);
`coletado_em` em UTC, como as demais tabelas.
"""
from __future__ import annotations

import csv
import html
import io
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from .ingestao_utils import get_logger, registrar_job_run, retry_padrao
from ..db.models import Ativo, DocumentoCVM, EmpresaCVM, EventoCorporativo, JobRun, Tese, WatchlistItem
from ..db.session import get_session

log = get_logger("documentos_cvm")

_RAD_PAGINA = "https://www.rad.cvm.gov.br/ENETWeb/frmConsultaExternaCVM.aspx"
_RAD_DOWNLOAD = (
    "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?Tela=ext"
    "&descTipo={desc}&CodigoInstituicao=1&numProtocolo={prot}&numSequencia={seq}&numVersao={ver}"
)
_RAD_VER = "https://www.rad.cvm.gov.br/ENET/"
_URL_FCA = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/DADOS/fca_cia_aberta_{ano}.zip"
_HEADERS = {"User-Agent": "monitor-documentos-cvm/1.0 (uso pessoal)"}
_TIMEOUT = 60

JOB_RAD = "documentos_rad"
_JANELA_MAX_DIAS = 10
_JANELA_INICIAL_DIAS = 3

_BRT = ZoneInfo("America/Sao_Paulo")
_DATA = r"\d{2}/\d{2}/\d{4}"


class RadIndisponivel(RuntimeError):
    """O RAD pediu captcha, devolveu erro ou mudou de formato."""


# Empresas que preenchem o Formulário Cadastral sem o código de negociação
_SEM_TICKER_NO_FCA = {
    "AURA33": {"cnpj": "07857093000114", "codigo_cvm": "80187", "nome": "AURA MINERALS INC."},
}


def _so_digitos(txt) -> str:
    return "".join(c for c in str(txt or "") if c.isdigit())


def _data_br(txt: str) -> date:
    return datetime.strptime(txt, "%d/%m/%Y").date()


def _codigo(txt) -> str:
    """'02569-0' (RAD) e '025690' (FCA) → '25690'."""
    return _so_digitos(txt).lstrip("0")


# ─── Mapa oficial ticker → empresa ──────────────────────────────────────────

@retry_padrao
def _baixar_fca(ano: int) -> bytes:
    resp = requests.get(_URL_FCA.format(ano=ano), timeout=_TIMEOUT, headers=_HEADERS)
    resp.raise_for_status()
    return resp.content


def _ler_fca(conteudo: bytes, ano: int) -> dict[str, dict]:
    """{ticker: {cnpj, codigo_cvm, nome}} a partir do ZIP do Formulário Cadastral."""
    with zipfile.ZipFile(io.BytesIO(conteudo)) as zf:
        def ler(tabela: str):
            with zf.open(f"fca_cia_aberta_{tabela}_{ano}.csv") as f:
                yield from csv.DictReader(io.TextIOWrapper(f, encoding="latin-1"), delimiter=";")

        codigo_por_cnpj = {
            _so_digitos(r["CNPJ_Companhia"]): _codigo(r["Codigo_CVM"]) for r in ler("geral")
        }
        mapa: dict[str, dict] = {}
        for r in ler("valor_mobiliario"):
            ticker = (r["Codigo_Negociacao"] or "").strip().upper()
            cnpj = _so_digitos(r["CNPJ_Companhia"])
            codigo = codigo_por_cnpj.get(cnpj)
            if not re.fullmatch(r"[A-Z0-9]{4}\d{1,2}", ticker) or not codigo:
                continue
            if (r.get("Data_Fim_Negociacao") or "").strip():
                continue
            mapa[ticker] = {"cnpj": cnpj, "codigo_cvm": codigo, "nome": r["Nome_Empresarial"].strip()}
    return mapa


def atualizar_mapa_cvm(ano: int | None = None) -> dict:
    """Atualiza empresas_cvm e preenche ativos.cnpj_cvm VAZIO (nunca sobrescreve)."""
    ano = ano or date.today().year
    with registrar_job_run("mapa_cvm") as job:
        try:
            mapa = _ler_fca(_baixar_fca(ano), ano)
        except requests.HTTPError as e:
            # em janeiro o arquivo do ano novo pode ainda não existir
            if e.response is None or e.response.status_code != 404:
                raise
            mapa = _ler_fca(_baixar_fca(ano - 1), ano - 1)
        if not mapa:
            raise ValueError("Formulário Cadastral sem nenhum ticker — formato mudou?")

        mapa = {**_SEM_TICKER_NO_FCA, **mapa}
        agora = datetime.utcnow()
        with get_session() as db:
            atuais = {e.ticker: e for e in db.query(EmpresaCVM).all()}
            for ticker, d in mapa.items():
                e = atuais.get(ticker)
                if e is None:
                    db.add(EmpresaCVM(ticker=ticker, atualizado_em=agora, **d))
                else:
                    e.cnpj, e.codigo_cvm, e.nome, e.atualizado_em = d["cnpj"], d["codigo_cvm"], d["nome"], agora
            for a in db.query(Ativo).filter(Ativo.cnpj_cvm.is_(None)).all():
                if a.ticker in mapa:
                    a.cnpj_cvm = mapa[a.ticker]["cnpj"]
            db.commit()
        job.linhas_gravadas = len(mapa)
        return {"linhas_gravadas": len(mapa)}


def _tickers_por_codigo(tickers: list[str] | None) -> dict[str, list[str]]:
    """{codigo_cvm: [tickers]}: carteira/cadastro + watchlist ativa + teses ativas."""
    with get_session() as db:
        alvo = {t.upper() for t in tickers or []}
        alvo |= {t.upper() for (t,) in db.query(Ativo.ticker).all()}
        alvo |= {t.upper() for (t,) in db.query(WatchlistItem.ticker).filter(WatchlistItem.ativo == 1).all()}
        alvo |= {t.upper() for (t,) in db.query(Tese.ticker).filter(Tese.status == "ATIVA").all()}
        linhas = db.query(EmpresaCVM.ticker, EmpresaCVM.codigo_cvm).filter(EmpresaCVM.ticker.in_(alvo)).all()
    out: dict[str, list[str]] = {}
    for ticker, codigo in linhas:
        out.setdefault(codigo, []).append(ticker)
    return out


# ─── RAD ────────────────────────────────────────────────────────────────────

@retry_padrao
def _consultar_rad(de: date, ate: date) -> str:
    """Linhas brutas dos documentos entregues no período, de todas as empresas."""
    s = requests.Session()
    s.headers.update(_HEADERS)
    pagina = s.get(_RAD_PAGINA, timeout=_TIMEOUT)
    pagina.raise_for_status()
    captcha = re.search(r'id="hdnHabilitaCaptcha"\s+value="(\w*)"', pagina.text)
    if captcha is None:
        raise RadIndisponivel("página do RAD mudou de formato")
    if captcha.group(1).upper() != "N":
        raise RadIndisponivel("RAD passou a exigir captcha")

    resp = s.post(
        f"{_RAD_PAGINA}/ListarDocumentos",
        json={
            "dataDe": de.strftime("%d/%m/%Y"), "dataAte": ate.strftime("%d/%m/%Y"),
            "empresa": "", "setorAtividade": "-1", "categoriaEmissor": "-1",
            "situacaoEmissor": "-1", "tipoParticipante": "-1", "dataReferencia": "",
            "categoria": "EST_-1,IPE_-1_-1_-1", "periodo": "2", "horaIni": "", "horaFim": "",
            "palavraChave": "", "ultimaDtRef": "false", "tipoEmpresa": "0",
            "token": "", "versaoCaptcha": "",
        },
        headers={"X-Requested-With": "XMLHttpRequest", "Referer": _RAD_PAGINA},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    try:
        d = resp.json()["d"]
        if d.get("SolicitarCaptcha") == "S":
            raise RadIndisponivel("RAD passou a exigir captcha")
        if d.get("temErro"):
            raise RadIndisponivel(f"RAD devolveu erro: {d.get('msgErro')}")
        return d["dados"] or ""
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise RadIndisponivel(f"resposta do RAD em formato inesperado: {e}") from e


def _limpar(campo: str) -> str:
    txt = html.unescape(re.sub(r"<[^>]*>", " ", campo or ""))
    return re.sub(r"\s+", " ", txt).strip(" -")


def parse_rad(bruto: str) -> list[dict]:
    """Converte a resposta do RAD em documentos. Linhas inativas/canceladas
    são ignoradas. Se NENHUMA linha for legível, o formato mudou → erro."""
    linhas = [l for l in bruto.split("&*") if l.strip()]
    docs, ilegiveis = [], 0
    for linha in linhas:
        c = linha.split("$&")
        if len(c) < 11:
            ilegiveis += 1
            continue
        if _limpar(c[7]) != "Ativo":
            continue
        dl = re.search(r"OpenDownloadDocumentos\('([^']+)','([^']+)','([^']*)','([^']*)'\)", c[10])
        entrega = re.search(r"(\d{2}/\d{2}/\d{4} \d{2}:\d{2})", c[6])
        if not dl or not entrega:
            ilegiveis += 1
            continue
        seq, ver, prot, desc = dl.groups()
        ver_tela = re.search(r"OpenPopUpVer\('([^']+)'\)", c[10])
        # IPE abre direto em PDF; estruturados (ITR/DFP/FRE) abrem no visualizador
        url = (
            _RAD_DOWNLOAD.format(desc=desc, prot=prot, seq=seq, ver=ver)
            if desc == "IPE" or not ver_tela else _RAD_VER + html.unescape(ver_tela.group(1))
        )
        docs.append({
            "codigo_cvm": _codigo(c[0]),
            "protocolo": prot,
            "versao": int(ver),
            "categoria": _limpar(c[2]),
            "tipo": _limpar(c[3]) or None,
            "especie": _limpar(c[4]) or None,
            "assunto": (_limpar(c[11]) if len(c) > 11 else "") or None,
            "referencia": re.sub(r"^\d{8}\s+", "", _limpar(c[5])) or None,
            "entregue_em": datetime.strptime(entrega.group(1), "%d/%m/%Y %H:%M"),
            "url": url,
        })
    if ilegiveis and not docs:
        raise RadIndisponivel(f"nenhuma das {len(linhas)} linhas do RAD pôde ser lida")
    if ilegiveis:
        log.warning(f"parse_rad: {ilegiveis} de {len(linhas)} linhas ilegíveis")
    return docs


def _gravar(docs: list[dict], por_codigo: dict[str, list[str]], fonte: str) -> int:
    """Grava os documentos das empresas acompanhadas que ainda não existem."""
    novos = 0
    agora = datetime.utcnow()
    with get_session() as db:
        for d in docs:
            for ticker in por_codigo.get(d["codigo_cvm"], []):
                existe = db.query(DocumentoCVM.id).filter_by(
                    ticker=ticker, protocolo=d["protocolo"], versao=d["versao"],
                ).first()
                if existe:
                    continue
                campos = {k: v for k, v in d.items() if k != "codigo_cvm"}
                db.add(DocumentoCVM(ticker=ticker, fonte=fonte, coletado_em=agora, **campos))
                db.flush()
                novos += 1
        db.commit()
    return novos


def _desde(hoje: date) -> date:
    """Início da janela: o dia da última coleta que funcionou (recupera noites,
    fins de semana e quedas), limitado a _JANELA_MAX_DIAS."""
    with get_session() as db:
        ultimo = (
            db.query(JobRun.iniciado_em)
            .filter(JobRun.job == JOB_RAD, JobRun.status == "sucesso")
            .order_by(JobRun.iniciado_em.desc())
            .first()
        )
    if ultimo is None:
        return hoje - timedelta(days=_JANELA_INICIAL_DIAS)
    ultimo_brt = ultimo[0].replace(tzinfo=timezone.utc).astimezone(_BRT)
    return max(ultimo_brt.date(), hoje - timedelta(days=_JANELA_MAX_DIAS))


def falhas_seguidas() -> int:
    """Quantas coletas falharam desde a última que funcionou."""
    n = 0
    with get_session() as db:
        q = db.query(JobRun.status).filter(JobRun.job == JOB_RAD).order_by(JobRun.iniciado_em.desc()).limit(50)
        for (status,) in q:
            if status == "sucesso":
                break
            n += status == "erro"
    return n


def coletar_documentos_rad(tickers: list[str] | None = None, hoje: date | None = None) -> dict:
    """Busca no RAD o que foi entregue desde a última coleta e grava o que é
    das empresas acompanhadas."""
    hoje = hoje or datetime.now(_BRT).date()
    por_codigo = _tickers_por_codigo(tickers)
    if not por_codigo:
        atualizar_mapa_cvm()  # primeira execução: mapa ainda vazio
        por_codigo = _tickers_por_codigo(tickers)
    desde = _desde(hoje)  # antes de abrir o job_run desta rodada
    with registrar_job_run(JOB_RAD) as job:
        docs = parse_rad(_consultar_rad(desde, hoje))
        job.linhas_gravadas = _gravar(docs, por_codigo, "rad")
        return {"consultados": len(docs), "linhas_gravadas": job.linhas_gravadas, "desde": str(desde)}


# ─── Conferência semanal e plano B ──────────────────────────────────────────

def conferir_com_ipe(df, tickers: list[str] | None = None, dias: int = 8) -> dict:
    """Compara com o arquivo semanal oficial e grava o que o RAD deixou passar.

    `faltantes` maior que zero com o RAD funcionando indica falha do coletor.
    """
    por_codigo = _tickers_por_codigo(tickers)
    corte = str(date.today() - timedelta(days=dias))
    docs = []
    for r in df.fillna("").to_dict("records"):
        if r.get("Data_Entrega", "") < corte or _codigo(r.get("Codigo_CVM")) not in por_codigo:
            continue
        link = r.get("Link_Download", "")
        prot = re.search(r"numProtocolo=(\d+)", link)
        if not prot:
            continue
        docs.append({
            "codigo_cvm": _codigo(r["Codigo_CVM"]),
            "protocolo": prot.group(1),
            "versao": int(r.get("Versao") or 1),
            "categoria": r["Categoria"].strip(),
            "tipo": r.get("Tipo", "").strip() or None,
            "especie": r.get("Especie", "").strip() or None,
            "assunto": r.get("Assunto", "").strip() or None,
            "referencia": r.get("Data_Referencia") or None,
            "entregue_em": datetime.strptime(r["Data_Entrega"], "%Y-%m-%d"),
            "url": link,
        })
    faltantes = _gravar(docs, por_codigo, "ipe")
    log.info(f"conferir_com_ipe: {len(docs)} no arquivo semanal, {faltantes} faltavam no RAD")
    return {"conferidos": len(docs), "faltantes": faltantes}


def conferencia_semanal(ano: int | None = None) -> dict:
    """Baixa o arquivo semanal do IPE, confere o RAD e atualiza a agenda."""
    from .eventos_cvm import _baixar_ipe

    df = _baixar_ipe(ano or date.today().year)
    return {**conferir_com_ipe(df), "agenda": atualizar_agenda(df)}


# ─── Agenda de resultados ───────────────────────────────────────────────────

def parse_calendario(texto: str) -> list[tuple[date, str]]:
    """Datas de divulgação de resultado do Calendário Anual de Eventos.

    O formulário é padronizado, mas a quebra de linha varia entre empresas —
    por isso o texto é lido corrido. Só interessam a DFP e os três ITRs; as
    versões em inglês e as apresentações repetem os trimestres e são ignoradas.
    """
    t = re.sub(r"\s+", " ", texto)
    out: list[tuple[date, str]] = []

    dfp = re.search(rf"Anuais Completas.*?findo em {_DATA} ({_DATA})", t)
    if dfp:
        out.append((_data_br(dfp.group(1)), "Resultado anual (DFP)"))

    itr = re.search(r"Informações Trimestrais – ITR(.*?)(?:Informações Trimestrais traduzidas|Assembleia Geral|$)", t)
    if itr:
        for tri, d in re.findall(rf"Referentes ao (\dº) trimestre ({_DATA})", itr.group(1)):
            out.append((_data_br(d), f"Resultado do {tri} trimestre (ITR)"))
    return out


@retry_padrao
def _baixar_pdf(url: str) -> bytes:
    resp = requests.get(url, timeout=_TIMEOUT, headers=_HEADERS)
    resp.raise_for_status()
    return resp.content


def _texto_pdf(conteudo: bytes) -> str:
    from pypdf import PdfReader

    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(conteudo)).pages)


def atualizar_agenda(df, tickers: list[str] | None = None) -> dict:
    """Grava as datas reais de balanço (EARNINGS_DATE, fonte 'cvm_calendario')
    lendo o calendário mais recente de cada empresa e ano no arquivo do IPE."""
    por_codigo = _tickers_por_codigo(tickers)
    recentes: dict[tuple[str, str], dict] = {}
    for r in df.fillna("").to_dict("records"):
        codigo = _codigo(r.get("Codigo_CVM"))
        if codigo not in por_codigo or not r.get("Categoria", "").startswith("Calendário de Eventos"):
            continue
        chave = (codigo, r.get("Data_Referencia", "")[:4])
        ordem = (r["Data_Entrega"], int(r.get("Versao") or 1))
        if chave not in recentes or ordem >= recentes[chave]["_ordem"]:
            recentes[chave] = {**r, "_ordem": ordem}

    gravadas, falhas = 0, 0
    agora = datetime.utcnow()
    with registrar_job_run("agenda_resultados") as job:
        eventos: dict[str, dict[date, str]] = {}
        for (codigo, _ano), r in recentes.items():
            try:
                datas = parse_calendario(_texto_pdf(_baixar_pdf(r["Link_Download"])))
            except Exception as e:
                log.warning(f"agenda: falha no calendário de {r.get('Nome_Companhia')} — {e}")
                datas = []
            if not datas:
                falhas += 1
                continue
            for ticker in por_codigo[codigo]:
                eventos.setdefault(ticker, {}).update(dict(datas))
        with get_session() as db:
            for ticker, datas in eventos.items():
                db.query(EventoCorporativo).filter_by(ticker=ticker, fonte="cvm_calendario").delete()
                for d, desc in datas.items():
                    db.add(EventoCorporativo(
                        ticker=ticker, tipo="EARNINGS_DATE", data_evento=d,
                        descricao=desc, fonte="cvm_calendario", fetched_at=agora,
                    ))
                    gravadas += 1
            db.commit()
        job.linhas_gravadas, job.linhas_invalidas = gravadas, falhas
    return {"linhas_gravadas": gravadas, "linhas_invalidas": falhas}
