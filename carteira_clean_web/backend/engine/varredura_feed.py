"""
engine/varredura_feed.py — Motor de varredura da Sala de Comando ("Orquestra").

Roda 1x/dia (cron pré-abertura de mercado B3) e grava em `observacoes_feed`
só fatos fundamentados (tool/tabela real, nunca texto livre do modelo),
pertinentes (afetam posição, tese ativa ou banda IPS) e novos (o usuário
ainda não viu). Função de backend sob o mesmo processo do maestro — não é
um agente/instrumentista novo (mantém D2).

As 7 categorias de sinal:
  ALERTA           — tabela alertas + verificar_alertas
  TESE             — tabela teses, transição ATIVA → INVALIDADA
  IPS              — _calc_blocos_ips (sala_de_comando), desvio de banda
  TECNICO          — analise_tecnica, mudança de rating -1/0/+1
  FUNDAMENTALISTA  — analise_fundamentalista, cruzamento de zona de valuation
  NOTICIA          — noticias_rss (Noticia), notícia nova por posição
  MACRO            — regime_mercado + impacto_macro via matriz_sensibilidade

Categorias ALERTA/TESE/IPS/TECNICO/FUNDAMENTALISTA/MACRO são "edge-triggered":
a varredura guarda a última classificação conhecida por (categoria, chave) em
`varredura_estado` e só grava um item novo quando a classificação MUDA para
um estado de sinal (ex.: rating técnico virou "compra", banda IPS saiu de
"OK"). Isso evita repetir o mesmo fato todo dia enquanto a condição persiste
e satisfaz "marcar como visto remove permanentemente" — a próxima aparição
exige uma transição nova de verdade, não a mesma condição contínua.

NOTICIA é diferente: não é uma máquina de estados (cada notícia é um fato
discreto), então a deduplicação usa a própria `observacoes_feed` — uma
notícia (por id da tabela `noticias`, já deduplicada na ingestão) só entra
uma vez, nunca mais.

Varredura rápida (`rodar_varredura_documentos` / `rodar_varredura_rsi`), várias
vezes por dia, separada das 7 categorias acima:
  DOCUMENTO        — documentos_cvm, documento novo de carteira ou watchlist
  RSI / ALVO       — avisos_rsi, cruzamento de 30/70 e preço-alvo da watchlist
  ALERTA           — avisos_queda, queda forte no dia ou desde a compra
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from . import noticias_filtro as filtro
from .constantes import COTIZADO_PUBLICO
from ..db.models import (
    Alerta, DocumentoCVM, Noticia, ObservacaoFeed, Tese, VarreduraEstado, WatchlistItem,
)

log = logging.getLogger("varredura_feed")

_JANELA_NOTICIA_DIAS = 2
_NOTICIAS_POR_ATIVO, _NOTICIAS_CENARIO = 3, 8  # por rodada; são duas por dia

_MACRO_EIXOS = {
    # eixo: (indicador, {classificacao_sinal: variacao}, classificacao_neutra)
    "juros":    ("SELIC_META", {"subindo": "ALTA", "caindo": "QUEDA"}, "estavel"),
    "inflacao": ("IPCA",       {"acelerando": "ALTA", "desacelerando": "QUEDA"}, "controlada"),
    "cambio":   ("USD_BRL",    {"depreciacao": "ALTA", "apreciacao": "QUEDA"}, "estavel"),
}


# ─── Helpers de estado / emissão ────────────────────────────────────────────

def _transicionou(db: Session, categoria: str, chave: str, estado_atual: str, sinais: set[str]) -> bool:
    """Compara `estado_atual` com o último valor gravado para (categoria, chave)
    e sempre atualiza o registro. Retorna True só quando havia estado anterior
    diferente do atual E o atual é um estado de sinal (não neutro)."""
    row = (
        db.query(VarreduraEstado)
        .filter(VarreduraEstado.categoria == categoria, VarreduraEstado.chave == chave)
        .first()
    )
    anterior = row.valor if row else None
    agora = datetime.utcnow()
    if row is None:
        db.add(VarreduraEstado(categoria=categoria, chave=chave, valor=estado_atual, atualizado_em=agora))
    elif row.valor != estado_atual:
        row.valor = estado_atual
        row.atualizado_em = agora
    return anterior is not None and anterior != estado_atual and estado_atual in sinais


def _emitir(
    db: Session,
    categoria: str,
    conteudo: str,
    ativo: str | None = None,
    referencia_id: int | None = None,
    fundamentos: dict | None = None,
) -> None:
    db.add(ObservacaoFeed(
        categoria=categoria,
        ativo=ativo,
        referencia_id=referencia_id,
        conteudo=conteudo,
        fundamentos_json=json.dumps(fundamentos, default=str) if fundamentos is not None else None,
        criado_em=datetime.utcnow(),
        visualizado_em=None,
    ))


def _tickers_rv_gerida(estado: dict) -> list[str]:
    """Tickers em posição (qtd>0), Carteira Gerida, cotizados publicamente —
    universo elegível a técnico/fundamentalista/notícia (RENDA_FIXA/FUNCEF
    não têm série de preço nem múltiplos comparáveis)."""
    posicoes = estado.get("posicoes", {})
    ativos = estado.get("ativos", {})
    out = []
    for tkr, pos in posicoes.items():
        if pos.qtd <= 1e-9:
            continue
        info = ativos.get(tkr, {})
        if info.get("composite") != "Gerida":
            continue
        if info.get("familia") not in COTIZADO_PUBLICO:
            continue
        out.append(tkr)
    return out


# ─── Categoria 1: Alerta disparado ──────────────────────────────────────────

def _varrer_alertas(db: Session) -> int:
    from ..mcp.tools.portfolio import fn_verificar_alertas

    n = 0
    try:
        res = fn_verificar_alertas()
    except Exception:
        log.exception("varrer_alertas: falha em verificar_alertas")
        return 0

    disparados_por_id = {h["alerta_id"]: h for h in res.get("disparados", [])}
    todos_ids = [row.id for row in db.query(Alerta.id).filter(Alerta.ativo_bool == 1).all()]
    for alerta_id in todos_ids:
        hit = disparados_por_id.get(alerta_id)
        estado_atual = "disparado" if hit else "ok"
        if _transicionou(db, "ALERTA", f"alerta:{alerta_id}", estado_atual, {"disparado"}):
            ativo_ticker = hit["ativo"] if hit["tipo"] in ("RSI", "preco") else None
            _emitir(
                db, "ALERTA", hit["mensagem"],
                ativo=ativo_ticker, referencia_id=alerta_id, fundamentos=hit,
            )
            n += 1
    return n


# ─── Categoria 2: Tese invalidada ───────────────────────────────────────────

def _varrer_teses(db: Session) -> int:
    n = 0
    for t in db.query(Tese).all():
        if _transicionou(db, "TESE", f"tese:{t.id}", t.status, {"INVALIDADA"}):
            criterio = t.criterio_invalidacao or "critério de invalidação atingido"
            _emitir(
                db, "TESE",
                f"Tese de {t.ticker} invalidada — {criterio}",
                ativo=t.ticker, referencia_id=t.id, fundamentos=t.to_dict(),
            )
            n += 1
    return n


# ─── Categoria 3: Desvio de banda IPS ───────────────────────────────────────

_BLOCO_LABEL = {
    "SWING_TRADE": "Swing Trade", "GROWTH": "Growth", "DEFENSIVOS": "Defensivos",
    "RENDA_FIXA": "Renda Fixa", "FORA_IPS": "Fora IPS",
}


def _varrer_ips(db: Session) -> int:
    from ..api.routers.sala_de_comando import _build_kpis, _calc_blocos_ips

    n = 0
    try:
        kpis = _build_kpis()
        if not kpis.get("engine_ok"):
            return 0
        blocos = _calc_blocos_ips(kpis.get("patrimonio_gerida", 0))
    except Exception:
        log.exception("varrer_ips: falha ao calcular blocos IPS")
        return 0

    for b in blocos:
        if _transicionou(db, "IPS", f"ips:{b['bloco']}", b["status"], {"ABAIXO", "ACIMA"}):
            label = _BLOCO_LABEL.get(b["bloco"], b["bloco"])
            direcao = "acima" if b["status"] == "ACIMA" else "abaixo"
            pct_real = round(b["pct_real"] * 100, 1)
            pct_min = round(b["banda_min"] * 100, 1)
            pct_max = round(b["banda_max"] * 100, 1)
            _emitir(
                db, "IPS",
                f"Bloco {label} {direcao} da banda IPS: {pct_real}% "
                f"(banda {pct_min}–{pct_max}%)",
                ativo=None, referencia_id=None, fundamentos=b,
            )
            n += 1
    return n


# ─── Categoria 4: Gatilho técnico ───────────────────────────────────────────

def _varrer_tecnico(db: Session, tickers: list[str]) -> int:
    from ..mcp.tools.portfolio import fn_analise_tecnica

    n = 0
    for tkr in tickers:
        try:
            res = fn_analise_tecnica(tkr)
        except Exception:
            log.warning("varrer_tecnico: falha em %s", tkr, exc_info=True)
            continue
        if not res or res.get("erro"):
            continue
        rating_texto = res.get("rating_texto")
        if not rating_texto:
            continue
        if _transicionou(db, "TECNICO", f"tecnico:{tkr}", rating_texto, {"compra", "venda"}):
            rating = res.get("rating_geral")
            sinais = res.get("sinais") or []
            detalhe = f" — {sinais[0]}" if sinais else ""
            _emitir(
                db, "TECNICO",
                f"{tkr}: sistema técnico mudou para sinal de {rating_texto} "
                f"(rating {rating:+.2f}){detalhe}",
                ativo=tkr, referencia_id=None, fundamentos=res,
            )
            n += 1
    return n


# ─── Categoria 5: Gatilho fundamentalista ───────────────────────────────────

def _varrer_fundamentalista(db: Session, tickers: list[str]) -> int:
    from ..mcp.tools.portfolio import fn_analise_fundamentalista

    n = 0
    for tkr in tickers:
        try:
            res = fn_analise_fundamentalista(tkr)
        except Exception:
            log.warning("varrer_fundamentalista: falha em %s", tkr, exc_info=True)
            continue
        if not res or res.get("erro"):
            continue
        for linha in res.get("dimensoes", {}).get("valuation", []):
            posicao = linha.get("posicao")
            if posicao is None:
                continue
            indicador = linha["indicador"]
            chave = f"fund:{tkr}:{indicador}"
            if _transicionou(db, "FUNDAMENTALISTA", chave, posicao, {"acima da média", "abaixo da média"}):
                _emitir(
                    db, "FUNDAMENTALISTA",
                    f"{tkr}: {indicador} ficou {posicao} do setor "
                    f"(atual {linha.get('valor_atual')}, média setor {linha.get('media_setor')})",
                    ativo=tkr, referencia_id=None,
                    fundamentos={"ticker": tkr, **linha},
                )
                n += 1
    return n


# ─── Categoria 6: Notícia relevante ──────────────────────────────────────────

def tickers_de_noticia(db: Session, estado: dict) -> list[str]:
    """O que ele tem (inclusive LCI, Tesouro e fundos), acompanha ou tem tese, mais
    o cenário. FUNCEF fica fora da gestão dele, e ativo vendido não interessa mais."""
    ativos, posicoes = estado.get("ativos", {}), estado.get("posicoes", {})
    alvo = {
        t for t, p in posicoes.items()
        if (p.qtd > 1e-9 or p.custo_total > 1) and ativos.get(t, {}).get("composite") == "Gerida"
    }
    alvo |= {t for (t,) in db.query(WatchlistItem.ticker).filter(WatchlistItem.ativo == 1)}
    alvo |= {t for (t,) in db.query(Tese.ticker).filter(Tese.status == "ATIVA")}
    return [filtro.CENARIO, *sorted(t.upper() for t in alvo if filtro.pesquisavel(t))]


def _limpar_noticias_antigas(db: Session, tickers: list[str]) -> int:
    """Uma vez só: tira da lista (sem apagar) o acúmulo de antes do filtro."""
    chave = {"categoria": "NOTICIA", "chave": "limpeza:v1"}
    if db.query(VarreduraEstado.id).filter_by(**chave).first():
        return 0
    from .taxonomia import nome_empresa

    agora = datetime.utcnow()
    velhas, n = agora - timedelta(days=_JANELA_NOTICIA_DIAS), 0
    noticias = {x.id: x for x in db.query(Noticia)}
    registro = {t: nome_empresa(t) for t in tickers}
    vistas: dict[str, list[str]] = {}
    for o in db.query(ObservacaoFeed).filter(ObservacaoFeed.categoria == "NOTICIA", ObservacaoFeed.visualizado_em.is_(None)).order_by(ObservacaoFeed.id.desc()):
        x = noticias.get(o.referencia_id)
        fica = (
            x is not None and o.criado_em >= velhas and x.ticker in registro and filtro.relevante(x.titulo, x.ticker, registro[x.ticker])
            and not any(filtro.mesma_noticia(x.titulo, y) for y in vistas.get(x.ticker, []))
        )
        if fica:
            vistas.setdefault(x.ticker, []).append(x.titulo)
        else:
            o.visualizado_em = agora
            n += 1
    db.add(VarreduraEstado(**chave, valor=str(n), atualizado_em=agora))
    return n


def _varrer_noticias(db: Session, tickers: list[str]) -> int:
    if not tickers:
        return 0
    log.info(f"noticias: {_limpar_noticias_antigas(db, tickers)} antigas saíram da lista")
    corte = datetime.utcnow() - timedelta(days=_JANELA_NOTICIA_DIAS)
    rows = (
        db.query(Noticia)
        .filter(
            Noticia.ticker.in_(tickers), Noticia.triagem.is_(None) | (Noticia.triagem == "FATO"),
            (Noticia.publicado_em >= corte)
            | (Noticia.publicado_em.is_(None) & (Noticia.coletado_em >= corte)),
        )
        .order_by(Noticia.id).all()
    )
    ja = {r for (r,) in db.query(ObservacaoFeed.referencia_id).filter(ObservacaoFeed.categoria == "NOTICIA", ObservacaoFeed.referencia_id.in_([r.id for r in rows]))}
    entregues: dict[str, list[str]] = {}
    for r in rows:
        if r.id in ja:
            entregues.setdefault(r.ticker, []).append(r.titulo)
    # as mais importantes primeiro. O que não couber não se perde: continua na
    # tela do ativo e nas consultas do Maestro
    novas = sorted((r for r in rows if r.id not in ja and r.importancia != 1), key=lambda r: (-(r.importancia or 2), -r.id))
    por_ativo: dict[str, int] = {}
    escolhidas: list[Noticia] = []
    for r in novas:
        # sem triagem, a repetição ainda pode ser barrada pela semelhança do título
        if r.triagem is None and any(filtro.mesma_noticia(r.titulo, t) for t in entregues.get(r.ticker, [])):
            continue
        if por_ativo.get(r.ticker, 0) >= (_NOTICIAS_CENARIO if r.ticker == filtro.CENARIO else _NOTICIAS_POR_ATIVO):
            continue
        por_ativo[r.ticker] = por_ativo.get(r.ticker, 0) + 1
        entregues.setdefault(r.ticker, []).append(r.titulo)
        escolhidas.append(r)
    # a Sala mostra o último gravado em cima: a mais importante entra por último
    for r in reversed(escolhidas):
        cenario = r.ticker == filtro.CENARIO
        fonte = f" ({r.fonte})" if r.fonte else ""
        _emitir(
            db, "NOTICIA",
            f"{'Cenário' if cenario else r.ticker}: {r.resumo or filtro.sem_fonte(r.titulo)}{fonte}",
            ativo=None if cenario else r.ticker, referencia_id=r.id,
            fundamentos={"titulo": r.titulo, "fonte": r.fonte, "url": r.url, "publicado_em": r.publicado_em},
        )
    return len(escolhidas)


# ─── Categoria 7: Fato macro relevante ──────────────────────────────────────

def _varrer_macro(db: Session) -> int:
    from ..mcp.tools.portfolio import fn_impacto_macro, fn_regime_mercado

    n = 0
    try:
        regime = fn_regime_mercado()
    except Exception:
        log.exception("varrer_macro: falha em regime_mercado")
        return 0

    _EIXO_PARA_CHAVE_REGIME = {"juros": "juros", "inflacao": "inflacao", "cambio": "cambio"}
    for eixo, (indicador, mapa_variacao, neutro) in _MACRO_EIXOS.items():
        bloco = regime.get(eixo, {})
        classificacao = bloco.get("classificacao")
        if not classificacao:
            continue
        sinais = set(mapa_variacao.keys())
        if not _transicionou(db, "MACRO", f"macro:{eixo}", classificacao, sinais):
            continue
        variacao = mapa_variacao[classificacao]
        try:
            impacto = fn_impacto_macro(indicador=indicador, variacao=variacao)
        except Exception:
            log.warning("varrer_macro: falha em impacto_macro(%s,%s)", indicador, variacao, exc_info=True)
            continue
        ativos_afetados = impacto.get("ativos_carteira_afetados") or []
        if not ativos_afetados:
            continue  # regime mudou, mas nenhuma posição afetada — ausência de sinal é válida
        tickers_afetados = [a["ticker"] for a in ativos_afetados]
        _emitir(
            db, "MACRO",
            f"Regime macro: {eixo} mudou para \"{classificacao}\" — afeta "
            f"{', '.join(tickers_afetados)}",
            ativo=None, referencia_id=None,
            fundamentos={"eixo": eixo, "classificacao": classificacao, **impacto},
        )
        n += 1
    return n


# ─── Varredura rápida: documentos da CVM ─────────────────────────────────────

# O que interrompe o usuário. O resto (atas, FRE, posição de administradores…)
# fica guardado em documentos_cvm, sem aviso.
_DOCS_AVISAM = (
    "Fato Relevante", "Comunicado ao Mercado", "Aviso aos Acionistas",
    "Dados Econômico-Financeiros", "Comunicação sobre Transação", "ITR", "DFP",
    "Comunicado à SEC", "Balanço na SEC",
)
_DOCS_IGNORAR = ("Agente Fiduciário",)
_JANELA_DOC_COLETA_DIAS = 3
_JANELA_DOC_ENTREGA_DIAS = 7


def _carregar_estado() -> dict:
    from ..api import cache as engine_cache

    # O cron é outro processo: o cache em disco é regravado pelo backend, então
    # é relido a cada rodada para não usar posições antigas.
    engine_cache.carregar_disco()
    return engine_cache.get_estado() if engine_cache.esta_calculado() else {}


def _tickers_watchlist(db: Session) -> set[str]:
    return {t.upper() for (t,) in db.query(WatchlistItem.ticker).filter(WatchlistItem.ativo == 1).all()}


def _varrer_documentos(db: Session, tickers: set[str]) -> int:
    if not tickers:
        return 0
    agora = datetime.utcnow()
    docs = (
        db.query(DocumentoCVM)
        .filter(
            DocumentoCVM.ticker.in_(tickers),
            DocumentoCVM.coletado_em >= agora - timedelta(days=_JANELA_DOC_COLETA_DIAS),
            DocumentoCVM.entregue_em >= agora - timedelta(days=_JANELA_DOC_ENTREGA_DIAS),
        )
        .order_by(DocumentoCVM.entregue_em)
        .all()
    )
    vistos = {
        r for (r,) in db.query(ObservacaoFeed.referencia_id)
        .filter(ObservacaoFeed.categoria == "DOCUMENTO",
                ObservacaoFeed.referencia_id.in_([d.id for d in docs])).all()
    }
    n = 0
    for d in docs:
        if d.id in vistos or not d.categoria.startswith(_DOCS_AVISAM):
            continue
        if any(x in (d.tipo or "") for x in _DOCS_IGNORAR):
            continue
        titulo = d.assunto or d.especie or d.tipo
        # 00:00 = veio do arquivo semanal, que não informa a hora
        hora = f"{d.entregue_em:%d/%m %H:%M}" if d.entregue_em.time() != datetime.min.time() else f"{d.entregue_em:%d/%m}"
        versao = f", versão {d.versao}" if d.versao > 1 else ""
        _emitir(
            db, "DOCUMENTO",
            f"{d.ticker}: {d.categoria}" + (f" — {titulo}" if titulo else "") + f" (entregue {'à SEC' if d.fonte == 'sec' else 'à CVM'} em {hora}{versao})",
            ativo=d.ticker, referencia_id=d.id,
            fundamentos={"categoria": d.categoria, "tipo": d.tipo, "assunto": d.assunto,
                         "entregue_em": d.entregue_em, "url": d.url, "protocolo": d.protocolo},
        )
        n += 1
    return n


def rodar_varredura_documentos(db: Session) -> int:
    tickers = set(_tickers_rv_gerida(_carregar_estado())) | _tickers_watchlist(db)
    n = _varrer_documentos(db, tickers)
    db.commit()
    return n


def avisar_fonte_documentos(db: Session, erro: str | None) -> None:
    """Avisa UMA vez quando a consulta rápida à CVM cai, e uma quando volta."""
    nunca_rodou = (
        db.query(VarreduraEstado.id).filter_by(categoria="ALERTA", chave="fonte:rad").first() is None
    )
    mudou = _transicionou(db, "ALERTA", "fonte:rad", "falha" if erro else "ok", {"falha", "ok"})
    if mudou or (nunca_rodou and erro):
        _emitir(
            db, "ALERTA",
            f"A consulta rápida de documentos da CVM parou ({erro}). Até voltar, os documentos "
            "chegam só pelo arquivo semanal." if erro else
            "A consulta rápida de documentos da CVM voltou a funcionar.",
        )
    db.commit()


def rodar_avaliacao_teses(db: Session) -> int:
    from .teses_chamadas import chamar_posicoes_zeradas, reabrir_vencidas
    from .teses_criterios import avaliar_teses, resultados_das_posicoes

    from .teses_revisao import rodar as rodar_revisoes

    estado = _carregar_estado()
    resultados = resultados_das_posicoes(estado)
    n = avaliar_teses(db, _emitir, resultados) + reabrir_vencidas(db, _emitir)
    # depois de medir os critérios: a revisão mostra a situação de hoje
    n += rodar_revisoes(db, resultados)
    if estado.get("posicoes"):
        n += chamar_posicoes_zeradas(db, _emitir, {t for t, p in estado["posicoes"].items() if p.qtd > 1e-9})
    db.commit()
    return n


def rodar_varredura_noticias(db: Session) -> int:
    """Entrega o que acabou de ser coletado, sem esperar a rodada da manhã."""
    estado = _carregar_estado()
    n = _varrer_noticias(db, tickers_de_noticia(db, estado)) if estado else 0
    db.commit()
    return n


def rodar_radar(db: Session) -> dict:
    from .radar import rodar

    return rodar(db, _emitir)


def rodar_vigia(db: Session, noticias: bool = False) -> int:
    from . import vigia

    return (vigia.rodar_noticias if noticias else vigia.rodar_documentos)(db, _emitir)


def rodar_varredura_rsi(db: Session) -> dict[str, int]:
    from .avisos_rsi import varrer_rsi

    estado = _carregar_estado()
    posicoes = {t: estado["posicoes"][t] for t in _tickers_rv_gerida(estado)} if estado else {}
    n = varrer_rsi(db, posicoes, _emitir)
    db.commit()
    return n


# ─── Orquestrador ────────────────────────────────────────────────────────────

def rodar_varredura(db: Session) -> dict[str, int]:
    """Roda as 7 categorias e grava fatos novos em `observacoes_feed`.

    Chamado 1x/dia pelo cron pré-abertura de mercado (scripts/cron_runner.py).
    Cada categoria é isolada em try/except — falha em uma (ex.: yfinance fora
    do ar) não impede as demais de rodar.
    """
    estado = _carregar_estado()
    tickers = _tickers_rv_gerida(estado) if estado else []

    resultado: dict[str, int] = {}
    categorias: list[tuple[str, callable]] = [
        ("ALERTA", lambda: _varrer_alertas(db)),
        ("TESE", lambda: _varrer_teses(db)),
        ("IPS", lambda: _varrer_ips(db)),
        ("TECNICO", lambda: _varrer_tecnico(db, tickers)),
        ("FUNDAMENTALISTA", lambda: _varrer_fundamentalista(db, tickers)),
        ("NOTICIA", lambda: _varrer_noticias(db, tickers_de_noticia(db, estado) if estado else [])),
        ("MACRO", lambda: _varrer_macro(db)),
    ]
    for nome, fn in categorias:
        try:
            resultado[nome] = fn()
        except Exception:
            log.exception("rodar_varredura: categoria %s falhou", nome)
            resultado[nome] = 0
        db.commit()

    log.info("rodar_varredura: %s", resultado)
    return resultado
