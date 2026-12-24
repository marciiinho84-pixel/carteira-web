"""
scripts/cron_runner.py — Agendador dos coletores de ingestão (Fase 6 da
fatia "Ingestão de dados"). Roda como serviço dedicado `cron` no
docker-compose — não existia nenhum cron real no repo antes desta fatia
(cotações/benchmarks só eram atualizados por clique manual em "Recalcular").

Uso:
    python3 -m carteira_clean_web.backend.scripts.cron_runner --serve
        Roda o loop de agendamento (usado pelo serviço `cron`).
    python3 -m carteira_clean_web.backend.scripts.cron_runner --job <nome>
        Roda 1 job manualmente e sai — usado no backfill inicial e em debug.
        Jobs: cotacoes, proventos, taxonomia, fundamentos_peers, eventos_ipe, noticias,
              documentos_rad, avisos_rsi, indicadores_cvm, criterios_teses,
              documentos_sec, vigia, vigia_noticias, radar

Agenda (todos os horários em UTC):
    cotacoes           21:30 diário
    proventos          10:30 diário
    taxonomia          domingo 09:00  (fundamentos_peers depende dela — roda antes)
    fundamentos_peers  domingo 10:00
    eventos_ipe        domingo 11:00
    indicadores_cvm    domingo 12:00
    criterios_teses    22:00, dias úteis
    noticias           12:00 e 22:30 diário
    observacoes_feed   12:30 diário (pré-abertura B3, pregão abre 13:00 UTC)
    documentos_rad     a cada 15 min, dias úteis, 11:00–02:45
    avisos_rsi         a cada 30 min, dias úteis, 13:20–21:50
    documentos_sec     a cada 30 min, nas mesmas horas (BDRs)
    vigia              5 min depois de cada documentos_rad
    radar              domingo 14:00 (depois dos balanços)
    vigia_noticias     22:50, dias úteis (depois da coleta de notícias)
"""
import argparse

import requests

from carteira_clean_web.backend.engine.ingestao_utils import get_logger

log = get_logger("cron_runner")

_BACKEND_URL = "http://backend:8000"


def _tickers_carteira() -> list[str]:
    from carteira_clean_web.backend.api import cache as engine_cache

    # Sempre relê: o cron fica semanas no ar e o cache é regravado pelo backend.
    # Carregar só na 1ª vez deixava ativo comprado depois do deploy invisível
    # para notícias, eventos e avisos.
    engine_cache.carregar_disco()
    if not engine_cache.esta_calculado():
        log.warning("_tickers_carteira: cache vazio (nenhum cálculo ainda feito)")
        return []
    estado = engine_cache.get_estado()
    return list(estado.get("ativos", {}).keys())


def job_cotacoes():
    """Recálculo diário completo (cotações+benchmarks+índices setoriais+
    preços derivados).

    Chama a API HTTP do próprio backend (não engine_cache.recalcular() direto)
    — recalcular() num processo separado só atualiza o pickle em disco, não
    a memória do processo uvicorn que serve o dashboard; via HTTP o próprio
    backend processa e atualiza seu próprio estado corretamente.
    """
    log.info("job_cotacoes: POST /api/v1/calcular (no_api=False)")
    resp = requests.post(f"{_BACKEND_URL}/api/v1/calcular", params={"no_api": "false"}, timeout=300)
    resp.raise_for_status()
    log.info(f"job_cotacoes: recalculo ok — {resp.json()}")


def job_proventos():
    """Proventos anunciados (site da B3). Separado de job_cotacoes: o recálculo passa
    de 300 s em metade dos dias e, junto, a coleta de proventos era pulada."""
    from carteira_clean_web.backend.engine.proventos_b3 import coletar_proventos

    tickers = _tickers_carteira()
    if tickers:
        coletar_proventos(tickers)


def job_taxonomia():
    from carteira_clean_web.backend.engine.taxonomia import coletar_taxonomia_setorial
    coletar_taxonomia_setorial()


def job_fundamentos_carteira():
    """Fundamentos dos 38 ativos da carteira via yfinance — fonte primária
    (fatia original). Nunca deve tocar tickers de peer: se colidisse com
    brapi no mesmo ticker, os dois virariam fontes concorrentes do mesmo
    dado e "quem coletou por último" passaria a decidir o valor exibido."""
    from carteira_clean_web.backend.engine.fundamentals_client import salvar_fundamentos_db

    tickers = _tickers_carteira()
    if tickers:
        salvar_fundamentos_db(tickers)


def job_fundamentos_peers():
    """Fundamentos só dos PEERS (não da carteira) via brapi — depende de
    job_taxonomia já ter rodado (domingo 9h, antes das 10h): definir_universo_peers
    usa taxonomia_setorial pra achar o setor de cada ticker da carteira."""
    from carteira_clean_web.backend.engine import peers as peers_mod
    from carteira_clean_web.backend.engine.fundamentos_brapi import coletar_fundamentos_peers

    tickers_carteira = _tickers_carteira()
    if not tickers_carteira:
        log.warning("job_fundamentos_peers: sem tickers da carteira — pulando")
        return
    peers_mod.definir_universo_peers(tickers_carteira)
    apenas_peers = peers_mod.carregar_apenas_peers()
    coletar_fundamentos_peers(apenas_peers)


def job_eventos_ipe():
    """Preenche ativos.cnpj_cvm (via brapi summaryProfile) antes de coletar
    — sem CNPJ cadastrado o join do IPE CVM não casa nada com nenhum ticker."""
    from carteira_clean_web.backend.engine.documentos_cvm import atualizar_mapa_cvm, conferencia_semanal
    from carteira_clean_web.backend.engine.eventos_cvm import coletar_eventos_ipe, popular_cnpj_ativos

    # Mapa oficial da CVM primeiro; a brapi só completa o que ele não tiver.
    try:
        atualizar_mapa_cvm()
    except Exception:
        log.exception("eventos_ipe: mapa oficial da CVM indisponível — segue com o cadastro atual")
    tickers = _tickers_carteira()
    if tickers:
        popular_cnpj_ativos(tickers)
    coletar_eventos_ipe()
    conferencia_semanal()


def job_documentos_rad():
    """Documentos da CVM entregues desde a última rodada → Sala de Comando."""
    from carteira_clean_web.backend.db.session import get_session
    from carteira_clean_web.backend.engine.documentos_cvm import (
        RadIndisponivel, coletar_documentos_rad, falhas_seguidas,
    )
    from carteira_clean_web.backend.engine.varredura_feed import (
        avisar_fonte_documentos, rodar_varredura_documentos,
    )

    erro = None
    try:
        coletar_documentos_rad(_tickers_carteira())
    except RadIndisponivel as e:
        # captcha ou mudança de formato: não insiste nem contorna — avisa o usuário
        erro = str(e)
        log.error(f"documentos_rad: {erro}")
    except Exception as e:
        # falha de rede passageira não vira aviso; duas horas seguidas, sim
        log.exception("documentos_rad: falha na coleta")
        if falhas_seguidas() < 8:
            return
        erro = f"site da CVM sem resposta — {type(e).__name__}"
    with get_session() as db:
        avisar_fonte_documentos(db, erro)
        rodar_varredura_documentos(db)


def job_documentos_sec():
    """Documentos dos BDRs entregues à SEC → Sala de Comando."""
    from carteira_clean_web.backend.db.session import get_session
    from carteira_clean_web.backend.engine.documentos_sec import coletar
    from carteira_clean_web.backend.engine.varredura_feed import rodar_varredura_documentos

    try:
        coletar(_tickers_carteira())
    except Exception:
        log.exception("documentos_sec: falha na coleta; tento na próxima rodada")
        return
    with get_session() as db:
        rodar_varredura_documentos(db)


def job_indicadores_cvm():
    """Indicadores trimestrais pelos balanços da CVM → critérios das teses."""
    from carteira_clean_web.backend.engine.teses_criterios import coletar_indicadores

    coletar_indicadores(_tickers_carteira())
    job_criterios_teses()


def job_criterios_teses():
    from carteira_clean_web.backend.db.session import get_session
    from carteira_clean_web.backend.engine.varredura_feed import rodar_avaliacao_teses

    with get_session() as db:
        rodar_avaliacao_teses(db)


def job_avisos_rsi():
    """Avisos de RSI 30/70, de queda e de preço-alvo da watchlist → Sala de Comando."""
    from carteira_clean_web.backend.db.session import get_session
    from carteira_clean_web.backend.engine.varredura_feed import rodar_varredura_rsi

    with get_session() as db:
        rodar_varredura_rsi(db)


def job_noticias():
    """Coleta por ativo e cenário, e a triagem do especialista (usa IA barata)."""
    from carteira_clean_web.backend.db.session import get_session
    from carteira_clean_web.backend.engine import noticias_triagem
    from carteira_clean_web.backend.engine.noticias_rss import coletar_noticias
    from carteira_clean_web.backend.engine.varredura_feed import (
        _carregar_estado, rodar_varredura_noticias, tickers_de_noticia,
    )

    with get_session() as db:
        estado = _carregar_estado()
        if not estado:
            log.warning("noticias: carteira ainda não calculada; pulando")
            return
        coletar_noticias(tickers_de_noticia(db, estado))
        noticias_triagem.triar(db)
        rodar_varredura_noticias(db)


def job_radar():
    """Oportunidades fora da carteira, até 3 por semana (usa IA)."""
    from carteira_clean_web.backend.db.session import get_session
    from carteira_clean_web.backend.engine.varredura_feed import rodar_radar

    with get_session() as db:
        log.info(f"radar: {rodar_radar(db)}")


def job_vigia():
    """Vigia e Crítico leem os documentos novos contra as teses ativas (usa IA)."""
    _rodar_vigia(noticias=False)


def job_vigia_noticias():
    _rodar_vigia(noticias=True)


def _rodar_vigia(noticias: bool):
    from carteira_clean_web.backend.db.session import get_session
    from carteira_clean_web.backend.engine.varredura_feed import rodar_vigia

    with get_session() as db:
        n = rodar_vigia(db, noticias=noticias)
    if n:
        log.info(f"vigia: {n} leitura(s)")


def job_observacoes_feed():
    """Motor de varredura da Sala de Comando (seção "Orquestra") — roda as 7
    categorias de sinal e grava fatos novos em `observacoes_feed`. Pré-abertura
    de mercado para o feed já estar pronto quando o usuário abre o app."""
    from carteira_clean_web.backend.db.session import get_session
    from carteira_clean_web.backend.engine.varredura_feed import rodar_varredura

    with get_session() as db:
        rodar_varredura(db)


_JOBS = {
    "cotacoes": job_cotacoes,
    "proventos": job_proventos,
    "taxonomia": job_taxonomia,
    "fundamentos_carteira": job_fundamentos_carteira,
    "fundamentos_peers": job_fundamentos_peers,
    "eventos_ipe": job_eventos_ipe,
    "noticias": job_noticias,
    "observacoes_feed": job_observacoes_feed,
    "documentos_rad": job_documentos_rad,
    "avisos_rsi": job_avisos_rsi,
    "indicadores_cvm": job_indicadores_cvm,
    "criterios_teses": job_criterios_teses,
    "documentos_sec": job_documentos_sec,
    "vigia": job_vigia,
    "radar": job_radar,
    "vigia_noticias": job_vigia_noticias,
}


def serve():
    from apscheduler.schedulers.blocking import BlockingScheduler
    from apscheduler.triggers.cron import CronTrigger

    sched = BlockingScheduler(timezone="UTC")
    sched.add_job(job_cotacoes, CronTrigger(hour=21, minute=30), id="cotacoes_diario", misfire_grace_time=3600)
    sched.add_job(job_proventos, CronTrigger(hour=10, minute=30), id="proventos_diario", misfire_grace_time=3600)
    sched.add_job(job_taxonomia, CronTrigger(day_of_week="sun", hour=9), id="taxonomia_semanal", misfire_grace_time=3600)
    sched.add_job(job_fundamentos_carteira, CronTrigger(day_of_week="sun", hour=8), id="fundamentos_carteira_semanal", misfire_grace_time=3600)
    sched.add_job(job_fundamentos_peers, CronTrigger(day_of_week="sun", hour=10), id="fundamentos_peers_semanal", misfire_grace_time=3600)
    sched.add_job(job_eventos_ipe, CronTrigger(day_of_week="sun", hour=11), id="eventos_ipe_semanal", misfire_grace_time=3600)
    sched.add_job(job_noticias, CronTrigger(hour=12), id="noticias_meio_dia", misfire_grace_time=1800)
    sched.add_job(job_noticias, CronTrigger(hour=22, minute=30), id="noticias_noite", misfire_grace_time=1800)
    sched.add_job(job_observacoes_feed, CronTrigger(hour=12, minute=30), id="observacoes_feed_diario", misfire_grace_time=1800)
    # A CVM republica os balanços aos domingos (~11h UTC); depende do mapa de eventos_ipe.
    sched.add_job(job_indicadores_cvm, CronTrigger(day_of_week="sun", hour=12), id="indicadores_cvm_semanal", misfire_grace_time=3600)
    sched.add_job(job_radar, CronTrigger(day_of_week="sun", hour=14), id="radar_semanal", misfire_grace_time=3600)
    # Depois do fechamento e do recálculo: Selic e resultado da posição mudam todo dia.
    sched.add_job(job_criterios_teses, CronTrigger(day_of_week="mon-fri", hour=22), id="criterios_teses_diario", misfire_grace_time=3600)
    # 08:00–23:45 de Brasília, dias úteis (há empresa que entrega depois das 20h).
    # O que chegar fora disso entra na primeira rodada seguinte.
    for ident, horas, dias in (("dia", "11-23", "mon-fri"), ("noite", "0-2", "tue-sat")):
        sched.add_job(job_documentos_rad, CronTrigger(day_of_week=dias, hour=horas, minute="*/15"),
                      id=f"documentos_rad_{ident}", misfire_grace_time=600)
        sched.add_job(job_documentos_sec, CronTrigger(day_of_week=dias, hour=horas, minute="2,32"),
                      id=f"documentos_sec_{ident}", misfire_grace_time=600)
        sched.add_job(job_vigia, CronTrigger(day_of_week=dias, hour=horas, minute="5-59/15"),
                      id=f"vigia_{ident}", misfire_grace_time=600)
    sched.add_job(job_vigia_noticias, CronTrigger(day_of_week="mon-fri", hour=22, minute=50),
                  id="vigia_noticias", misfire_grace_time=3600)
    # Pregão: 10:00–18:00 de Brasília. Yahoo tem ~15 min de atraso, daí o :20/:50.
    sched.add_job(job_avisos_rsi, CronTrigger(day_of_week="mon-fri", hour="13-21", minute="20,50"),
                  id="avisos_rsi", misfire_grace_time=600)
    log.info(
        "cron_runner: agendado (UTC) — cotacoes 21:30 diário | proventos 10:30 diário | taxonomia dom 9h | "
        "fundamentos_carteira dom 8h | fundamentos_peers dom 10h | eventos_ipe dom 11h | "
        "noticias 12h e 22:30 diário | observacoes_feed 12:30 diário | "
        "documentos_rad a cada 15 min (dias úteis, 8h–24h BRT) | avisos_rsi a cada 30 min no pregão | indicadores_cvm dom 12h | criterios_teses 22h dias úteis | "
        "vigia 5 min depois dos documentos | vigia_noticias 22:50 dias úteis"
    )
    sched.start()


def main():
    parser = argparse.ArgumentParser()
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--serve", action="store_true", help="Roda o loop de agendamento")
    grupo.add_argument("--job", choices=list(_JOBS.keys()), help="Roda 1 job manualmente e sai")
    args = parser.parse_args()

    if args.serve:
        serve()
    else:
        _JOBS[args.job]()


if __name__ == "__main__":
    main()
