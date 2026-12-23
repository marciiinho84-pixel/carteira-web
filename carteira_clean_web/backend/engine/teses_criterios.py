"""
engine/teses_criterios.py — Critérios de tese que o app mede sozinho.

Um critério ATIVO diz até onde a tese continua de pé:
  MAX        saudável enquanto o valor for no máximo o limite
  MIN        saudável enquanto o valor for no mínimo o limite
  NAO_SUBIR  saudável enquanto não subir (tendência, sem limite)
  NAO_CAIR   saudável enquanto não cair

`periodos` é quantos resultados seguidos precisam violar a regra para acionar;
antes disso, fica em ATENCAO. Critério sem indicador é MANUAL: o app o mostra,
mas não finge que mede.

O critério só passa a valer depois de aprovado pelo usuário, e acionar não
muda a tese: avisa e pergunta.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy.orm import Session

from .ingestao_utils import get_logger, registrar_job_run
from .teses_chamadas import abrir as abrir_chamada
from ..db.models import EmpresaCVM, IndicadorCVM, MacroIndicador, Tese, TeseCriterio, WatchlistItem
from ..db.session import get_session

log = get_logger("teses_criterios")

# código: (nome, unidade, origem)
INDICADORES = {
    "DIV_LIQ_EBITDA": ("Dívida líquida / EBITDA", "x", "balanço oficial, 12 meses"),
    "DIV_BRUTA_EBITDA": ("Dívida bruta / EBITDA", "x", "balanço oficial, 12 meses; para quem tem seguradora"),
    "MARGEM_EBITDA": ("Margem EBITDA", "%", "balanço oficial, 12 meses"),
    "MARGEM_LIQUIDA": ("Margem líquida", "%", "balanço oficial, 12 meses"),
    "CAIXA_SOBRE_LUCRO": ("Caixa das operações / lucro", "%", "balanço oficial, 12 meses"),
    "ROE": ("ROE (rentabilidade)", "%", "Banco Central, 12 meses; só bancos"),
    "BASILEIA": ("Índice de Basileia", "%", "Banco Central; só bancos"),
    "INADIMPLENCIA": ("Inadimplência", "%", "Banco Central; só bancos"),
    "SELIC_META": ("Selic", "% a.a.", "Banco Central"),
    "RESULTADO_POSICAO": ("Resultado da posição", "%", "sua carteira"),
}
_DE_BALANCO = tuple(INDICADORES)[:8]  # os que ficam na tabela indicadores_cvm
SEM_BALANCO = "sem balanço oficial para este ativo (ETF, fundo ou ainda não coletado)"


def fonte_do_balanco(ticker: str) -> str:
    from . import indicadores_bcb, indicadores_sec

    if ticker in indicadores_sec.CIK:
        return "SEC, na moeda da empresa; ASML, Nokia e Sigma só publicam uma vez por ano"
    if ticker in indicadores_bcb.CONGLOMERADO:
        return "Banco Central (IF.data), conglomerado no Brasil, lucro contábil"
    return "CVM (ITR/DFP); dívida sem arrendamento, EBITDA contábil sem ajustes"


REGRAS = ("MAX", "MIN", "NAO_SUBIR", "NAO_CAIR")
_FAIXA_ATENCAO = 0.10  # a menos de 10% do limite já merece olhar


def validar(indicador: str | None, regra: str | None, limite: float | None, periodos: int) -> str | None:
    """Mensagem de erro, ou None se o critério faz sentido."""
    if indicador is None:
        return None if regra is None and limite is None else "critério manual não tem regra nem limite"
    if indicador not in INDICADORES:
        return f"indicador desconhecido: {indicador}. Disponíveis: {', '.join(INDICADORES)}"
    if regra not in REGRAS:
        return f"regra inválida: {regra}. Use {', '.join(REGRAS)}"
    if regra in ("MAX", "MIN") and limite is None:
        return f"a regra {regra} precisa de um limite"
    if regra in ("NAO_SUBIR", "NAO_CAIR") and limite is not None:
        return f"a regra {regra} não usa limite"
    if indicador == "RESULTADO_POSICAO" and (regra not in ("MAX", "MIN") or periodos != 1):
        return "o resultado da posição só aceita MAX ou MIN, com 1 período"
    if not 1 <= periodos <= 4:
        return "periodos deve ficar entre 1 e 4"
    return None


def avaliar(serie: list[tuple[date, float]], regra: str, limite: float | None, periodos: int) -> str:
    """Situação a partir da série, do mais antigo ao mais recente."""
    valores = [v for _, v in serie]
    if not valores or (regra.startswith("NAO_") and len(valores) < 2):
        return "SEM_DADO"
    if regra == "MAX":
        violou = [v > limite for v in valores]
    elif regra == "MIN":
        violou = [v < limite for v in valores]
    else:
        pares = zip(valores, valores[1:])
        violou = [b > a for a, b in pares] if regra == "NAO_SUBIR" else [b < a for a, b in pares]

    seguidos = 0
    for v in reversed(violou):
        if not v:
            break
        seguidos += 1
    if seguidos >= periodos:
        return "ACIONADO"
    if seguidos > 0:
        return "ATENCAO"
    if limite is not None and abs(valores[-1] - limite) <= abs(limite) * _FAIXA_ATENCAO:
        return "ATENCAO"
    return "OK"


def disparos(serie: list[tuple[date, float]], regra: str, limite: float | None, periodos: int) -> list[date]:
    """Em que resultados do histórico o critério teria sido acionado."""
    return [serie[i][0] for i in range(len(serie)) if avaliar(serie[:i + 1], regra, limite, periodos) == "ACIONADO"]


def disparos_do_criterio(db: Session, c: TeseCriterio, ticker: str) -> list[date] | None:
    """None quando não há histórico para testar (manual, posição, sem balanço)."""
    if c.indicador is None or c.indicador == "RESULTADO_POSICAO":
        return None
    serie, _ = _serie(db, ticker, c.indicador, {})
    return disparos(serie, c.regra, c.limite, c.periodos) if len(serie) > 1 else None


# ─── De onde vem cada série ─────────────────────────────────────────────────

def _serie(db: Session, ticker: str, indicador: str, resultados: dict[str, float]) -> tuple[list, str | None]:
    """([(data, valor)], nota)."""
    if indicador in _DE_BALANCO:
        linhas = (
            db.query(IndicadorCVM).filter_by(ticker=ticker, indicador=indicador)
            .order_by(IndicadorCVM.periodo).all()
        )
        if not linhas:
            tem_outros = db.query(IndicadorCVM.id).filter_by(ticker=ticker).first()
            return [], "indicador não se aplica a este ativo" if tem_outros else SEM_BALANCO
        # buraco no último trimestre: não apresenta um número velho como atual
        if linhas[-1].valor is None:
            return [], linhas[-1].nota or "indicador não se aplica a esta empresa"
        return [(l.periodo, l.valor) for l in linhas if l.valor is not None], None
    if indicador == "SELIC_META":
        # a série do BC é diária: só interessam as mudanças
        out: list = []
        q = (
            db.query(MacroIndicador.data_referencia, MacroIndicador.valor)
            .filter(MacroIndicador.indicador == "SELIC_META", MacroIndicador.valor.isnot(None))
            .order_by(MacroIndicador.data_referencia)
        )
        for d, v in q:
            if not out or out[-1][1] != v:
                out.append((d, v))
        return out, None if out else "Selic ainda não coletada"
    if indicador == "RESULTADO_POSICAO":
        if ticker not in resultados:
            return [], "sem posição aberta"
        return [(date.today(), resultados[ticker])], None
    return [], "indicador desconhecido"


def resultados_das_posicoes(estado: dict) -> dict[str, float]:
    """{ticker: resultado em %} com o preço do último cálculo da carteira."""
    from .utils import preco_em

    out = {}
    for ticker, p in (estado.get("posicoes") or {}).items():
        preco = preco_em(estado.get("precos_publicos", {}).get(ticker, {}), estado.get("hoje"))
        if p.qtd > 1e-9 and p.custo_medio and preco:
            out[ticker] = (preco / p.custo_medio - 1) * 100
    return out


# ─── Avaliação ──────────────────────────────────────────────────────────────

def numero(v: float | None, indicador: str | None) -> str:
    if v is None:
        return "—"
    unidade = INDICADORES[indicador][1] if indicador in INDICADORES else ""
    texto = f"{v:.2f}" if unidade == "x" or unidade.startswith("% a") else f"{v:.1f}"
    return texto.replace(".", ",") + (unidade if unidade in ("x", "%") else f" {unidade}")


def medir(db: Session, c: TeseCriterio, ticker: str, resultados: dict[str, float]) -> None:
    """Atualiza situação, valor e nota do critério (sem commit)."""
    c.avaliado_em = datetime.utcnow()
    if c.indicador is None:
        c.situacao, c.valor_atual, c.periodo_atual, c.nota = "MANUAL", None, None, None
        return
    serie, nota = _serie(db, ticker, c.indicador, resultados)
    c.nota = nota
    c.situacao = avaliar(serie, c.regra, c.limite, c.periodos)
    c.periodo_atual, c.valor_atual = serie[-1] if serie else (None, None)


def avaliar_teses(db: Session, emitir, resultados: dict[str, float]) -> int:
    """Mede os critérios das teses ativas e avisa quando um piora. O aviso
    pergunta; a tese e o semáforo continuam como o usuário deixou."""
    avisos = 0
    q = (
        db.query(TeseCriterio, Tese).join(Tese, Tese.id == TeseCriterio.tese_id)
        .filter(Tese.status == "ATIVA", TeseCriterio.estado == "ATIVO")
    )
    gravidade = {"OK": 0, "ATENCAO": 1, "ACIONADO": 2}
    for c, tese in q.all():
        antes, primeira = c.situacao, c.avaliado_em is None
        medir(db, c, tese.ticker, resultados)
        if primeira:
            continue
        if c.situacao == "SEM_DADO" and antes in gravidade:
            # EBITDA ou lucro negativo some com a conta: calar aqui esconderia a piora
            abrir_chamada(db, tese, "CRITERIO", f"Critério sem medida: {c.descricao}. {c.nota}")
            emitir(
                db, "TESE", f"{tese.ticker}: critério da tese ficou sem medida — {c.descricao}. Motivo: {c.nota}.",
                ativo=tese.ticker, referencia_id=tese.id,
                fundamentos={"criterio_id": c.id, "de": antes, "para": "SEM_DADO", "responder_tese": tese.id},
            )
            avisos += 1
            continue
        if gravidade.get(c.situacao, 0) <= gravidade.get(antes, 0):
            continue
        medido = f"{INDICADORES[c.indicador][0]}: {numero(c.valor_atual, c.indicador)}"
        if c.limite is not None:
            medido += f", limite {numero(c.limite, c.indicador)}"
        if c.situacao == "ACIONADO":
            texto = f"{tese.ticker}: critério da tese acionado — {c.descricao}. {medido}. Você mantém, ajusta, encerra ou adia?"
            abrir_chamada(db, tese, "CRITERIO", f"Critério acionado: {c.descricao}. {medido}")
        else:
            texto = f"{tese.ticker}: critério da tese pede atenção — {c.descricao}. {medido}."
        emitir(
            db, "TESE", texto, ativo=tese.ticker, referencia_id=tese.id,
            fundamentos={"criterio_id": c.id, "de": antes, "para": c.situacao, "valor": c.valor_atual,
                         "limite": c.limite, "periodo": c.periodo_atual,
                         "responder_tese": tese.id if c.situacao == "ACIONADO" else None},
        )
        avisos += 1
    return avisos


# ─── Coleta dos indicadores ─────────────────────────────────────────────────

def _da_cvm(alvo: set[str]) -> dict[str, list[dict]]:
    from .indicadores_cvm import coletar

    with get_session() as db:
        codigos: dict[str, list[str]] = {}
        for ticker, codigo in db.query(EmpresaCVM.ticker, EmpresaCVM.codigo_cvm).filter(EmpresaCVM.ticker.in_(alvo)):
            codigos.setdefault(codigo, []).append(ticker)
    if not codigos:
        return {}
    return {t: tri for codigo, tri in coletar(set(codigos)).items() for t in codigos[codigo]}


def _gravar(ticker: str, trimestres: list[dict]) -> int:
    agora, n = datetime.utcnow(), 0
    with get_session() as db:
        atuais = {(i.periodo, i.indicador): i for i in db.query(IndicadorCVM).filter_by(ticker=ticker)}
        for t in trimestres:
            for ind in _DE_BALANCO:
                if ind not in t:
                    continue
                i = atuais.get((t["periodo"], ind))
                if i is None:
                    i = IndicadorCVM(ticker=ticker, periodo=t["periodo"], indicador=ind)
                    db.add(i)
                i.valor, i.nota, i.calculado_em = t[ind], t["notas"].get(ind), agora
                n += 1
        db.commit()
    return n


def coletar_indicadores(tickers: list[str]) -> dict:
    """Recalcula os indicadores dos ativos da carteira, das teses e da
    watchlist: CVM
    (empresas), Banco Central (bancos) e SEC (BDRs)."""
    from . import indicadores_bcb, indicadores_sec

    with registrar_job_run("indicadores_cvm") as job:
        with get_session() as db:
            alvo = {t.upper() for t in tickers} | {t for (t,) in db.query(Tese.ticker).filter(Tese.status == "ATIVA")}
            # o aviso de RSI 30 da watchlist também confere dívida e margem
            alvo |= {t.upper() for (t,) in db.query(WatchlistItem.ticker).filter(WatchlistItem.ativo == 1)}
        n, vazias, falhas = 0, 0, []
        for nome, fonte in (("CVM", _da_cvm), ("Banco Central", indicadores_bcb.coletar), ("SEC", indicadores_sec.coletar)):
            # uma fonte fora do ar não pode impedir as outras
            try:
                for ticker, trimestres in fonte(alvo).items():
                    vazias += not trimestres
                    n += _gravar(ticker, trimestres)
            except Exception as e:  # noqa: BLE001
                log.exception(f"indicadores: {nome} falhou")
                falhas.append(f"{nome}: {e}")
        job.linhas_gravadas, job.linhas_invalidas = n, vazias
        if falhas:
            raise RuntimeError("; ".join(falhas))
        return {"linhas_gravadas": n, "linhas_invalidas": vazias}
