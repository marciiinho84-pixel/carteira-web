"""
tests/test_cron_runner.py — Orquestração dos jobs agendados (Fase 6 da
fatia "Ingestão de dados"). Não testa o agendamento do APScheduler em si
(seria um teste de integração de tempo real) — testa que cada job chama as
funções certas, na ordem certa, com os dados certos.

Casos:
  1) job_cotacoes: POST /api/v1/calcular no backend (não recalcular()
     direto — é o fix pro bug de estado obsoleto entre processos).
     job_proventos é separado: não depende do recálculo.
  2) job_fundamentos_peers: sem tickers da carteira → não tenta nada;
     com tickers → define universo e coleta fundamentos do universo
     completo (carteira + peers), não só da carteira.
  3) job_noticias: só coleta se houver tickers.
  4) job_taxonomia / job_eventos_ipe: delegação direta.

Rodar:
    pytest tests/test_cron_runner.py -v
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from carteira_clean_web.backend.scripts import cron_runner as cr


def _mock_estado(tickers):
    return {"ativos": {t: {} for t in tickers}}


# ─── 1: job_cotacoes ─────────────────────────────────────────────────────────

def test_job_cotacoes_chama_api_http_nao_recalcular_direto():
    resp = MagicMock()
    resp.json.return_value = {"ok": True}
    resp.raise_for_status = MagicMock()

    with patch("carteira_clean_web.backend.scripts.cron_runner.requests.post", return_value=resp) as mock_post, \
         patch("carteira_clean_web.backend.engine.proventos_b3.coletar_proventos") as mock_prov:
        cr.job_cotacoes()

    mock_post.assert_called_once_with(
        "http://backend:8000/api/v1/calcular", params={"no_api": "false"}, timeout=300,
    )
    mock_prov.assert_not_called()  # job próprio: não pode depender do recálculo


def test_job_proventos_coleta_os_ativos_da_carteira():
    with patch.object(cr, "_tickers_carteira", return_value=["ITUB3"]), \
         patch("carteira_clean_web.backend.engine.proventos_b3.coletar_proventos") as mock_prov:
        cr.job_proventos()
    mock_prov.assert_called_once_with(["ITUB3"])


def test_job_cotacoes_propaga_erro_http():
    resp = MagicMock()
    resp.raise_for_status.side_effect = ConnectionError("backend fora do ar")

    with patch("carteira_clean_web.backend.scripts.cron_runner.requests.post", return_value=resp), \
         patch("carteira_clean_web.backend.engine.proventos_b3.coletar_proventos") as mock_prov:
        try:
            cr.job_cotacoes()
            assert False, "deveria ter propagado a exceção"
        except ConnectionError:
            pass
    mock_prov.assert_not_called()


# ─── 2: job_fundamentos_peers / job_fundamentos_carteira ────────────────────

def test_job_fundamentos_peers_sem_carteira_nao_faz_nada():
    with patch.object(cr, "_tickers_carteira", return_value=[]), \
         patch("carteira_clean_web.backend.engine.peers.definir_universo_peers") as mock_def, \
         patch("carteira_clean_web.backend.engine.fundamentos_brapi.coletar_fundamentos_peers") as mock_col:
        cr.job_fundamentos_peers()
    mock_def.assert_not_called()
    mock_col.assert_not_called()


def test_job_fundamentos_peers_usa_so_peers_nao_carteira():
    """Regressão: fundamentos da carteira (yfinance) sumiram porque esse job
    rodava brapi também sobre os tickers da própria carteira — agora usa
    carregar_apenas_peers(), não carregar_universo_peers()."""
    with patch.object(cr, "_tickers_carteira", return_value=["ITUB3"]), \
         patch("carteira_clean_web.backend.engine.peers.definir_universo_peers") as mock_def, \
         patch("carteira_clean_web.backend.engine.peers.carregar_apenas_peers", return_value=["BBDC4"]), \
         patch("carteira_clean_web.backend.engine.fundamentos_brapi.coletar_fundamentos_peers") as mock_col:
        cr.job_fundamentos_peers()
    mock_def.assert_called_once_with(["ITUB3"])
    mock_col.assert_called_once_with(["BBDC4"])  # só peer, ITUB3 (carteira) fora


def test_job_fundamentos_carteira_sem_carteira_nao_coleta():
    with patch.object(cr, "_tickers_carteira", return_value=[]), \
         patch("carteira_clean_web.backend.engine.fundamentals_client.salvar_fundamentos_db") as mock_col:
        cr.job_fundamentos_carteira()
    mock_col.assert_not_called()


def test_job_fundamentos_carteira_usa_yfinance():
    with patch.object(cr, "_tickers_carteira", return_value=["ITUB3", "WEGE3"]), \
         patch("carteira_clean_web.backend.engine.fundamentals_client.salvar_fundamentos_db") as mock_col:
        cr.job_fundamentos_carteira()
    mock_col.assert_called_once_with(["ITUB3", "WEGE3"])


# ─── 3: job_noticias ──────────────────────────────────────────────────────────

def test_job_noticias_coleta_tria_e_entrega_nessa_ordem():
    from carteira_clean_web.backend.engine import noticias_rss, noticias_triagem, varredura_feed as vf
    ordem = MagicMock()
    with patch.object(vf, "_carregar_estado", return_value={"x": 1}), patch.object(vf, "tickers_de_noticia", return_value=["CENARIO", "ITUB3"]), \
         patch.object(noticias_rss, "coletar_noticias", ordem.coleta), patch.object(noticias_triagem, "triar", ordem.triagem), \
         patch.object(vf, "rodar_varredura_noticias", ordem.entrega):
        cr.job_noticias()
    assert [c[0] for c in ordem.mock_calls] == ["coleta", "triagem", "entrega"]
    ordem.coleta.assert_called_once_with(["CENARIO", "ITUB3"])


def test_job_noticias_sem_carteira_nao_coleta():
    from carteira_clean_web.backend.engine import noticias_rss, varredura_feed as vf
    with patch.object(vf, "_carregar_estado", return_value={}), patch.object(noticias_rss, "coletar_noticias") as col:
        cr.job_noticias()
    col.assert_not_called()


# ─── 4: delegação direta ─────────────────────────────────────────────────────

def test_job_taxonomia_delega():
    with patch("carteira_clean_web.backend.engine.taxonomia.coletar_taxonomia_setorial") as mock_col:
        cr.job_taxonomia()
    mock_col.assert_called_once()


def test_job_eventos_ipe_popula_cnpj_antes_de_coletar():
    with patch.object(cr, "_tickers_carteira", return_value=["ITUB3"]), \
         patch("carteira_clean_web.backend.engine.eventos_cvm.popular_cnpj_ativos") as mock_cnpj, \
         patch("carteira_clean_web.backend.engine.documentos_cvm.atualizar_mapa_cvm"), \
         patch("carteira_clean_web.backend.engine.documentos_cvm.conferencia_semanal") as mock_conf, \
         patch("carteira_clean_web.backend.engine.eventos_cvm.coletar_eventos_ipe") as mock_col:
        cr.job_eventos_ipe()
    mock_cnpj.assert_called_once_with(["ITUB3"])
    mock_conf.assert_called_once()
    mock_col.assert_called_once()


def test_job_eventos_ipe_sem_carteira_so_coleta():
    with patch.object(cr, "_tickers_carteira", return_value=[]), \
         patch("carteira_clean_web.backend.engine.eventos_cvm.popular_cnpj_ativos") as mock_cnpj, \
         patch("carteira_clean_web.backend.engine.documentos_cvm.atualizar_mapa_cvm"), \
         patch("carteira_clean_web.backend.engine.documentos_cvm.conferencia_semanal") as mock_conf, \
         patch("carteira_clean_web.backend.engine.eventos_cvm.coletar_eventos_ipe") as mock_col:
        cr.job_eventos_ipe()
    mock_cnpj.assert_not_called()
    mock_conf.assert_called_once()
    mock_col.assert_called_once()


# ─── _tickers_carteira ────────────────────────────────────────────────────────

def test_tickers_carteira_cache_vazio_retorna_lista_vazia():
    with patch("carteira_clean_web.backend.api.cache.esta_calculado", return_value=False), \
         patch("carteira_clean_web.backend.api.cache.carregar_disco"):
        assert cr._tickers_carteira() == []


def test_tickers_carteira_le_do_cache():
    with patch("carteira_clean_web.backend.api.cache.esta_calculado", return_value=True), \
         patch("carteira_clean_web.backend.api.cache.get_estado", return_value=_mock_estado(["ITUB3", "PETR4"])):
        assert sorted(cr._tickers_carteira()) == ["ITUB3", "PETR4"]


def test_tickers_carteira_rele_o_disco_mesmo_ja_carregado():
    """O cron fica semanas no ar: sem reler, ativo comprado depois do deploy
    nunca entrava em notícias/eventos."""
    with patch("carteira_clean_web.backend.api.cache.esta_calculado", return_value=True), \
         patch("carteira_clean_web.backend.api.cache.carregar_disco") as mock_disco, \
         patch("carteira_clean_web.backend.api.cache.get_estado", return_value=_mock_estado(["MATD3"])):
        cr._tickers_carteira()
    mock_disco.assert_called_once()
