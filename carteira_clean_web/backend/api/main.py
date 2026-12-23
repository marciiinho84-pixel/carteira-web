"""
main.py — App FastAPI da Carteira Clean.

Executa com:
    python -m carteira_clean_web.backend.api.main
    ou
    uvicorn carteira_clean_web.backend.api.main:app --reload
"""

import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from carteira_clean_web.backend.api.routers import (
    ativos, eventos, precos_manuais, calcular, resultados, backup, decisoes, importacao, agenda,
    watchlist, sinais, memoria, teses, diario_decisoes, regra_aportes, macro, comportamento,
    sala_de_comando, alertas, proventos, gasto_ia, conector, placares, radar,
)
from carteira_clean_web.backend.api.routers import auth
from carteira_clean_web.backend.api.routers import maestro_chat
from carteira_clean_web.backend.api.routers import ativo_detalhe

log = logging.getLogger("api.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Startup: carrega o último resultado do cache em disco.
    Se o cache não existir (primeira execução), recalcula localmente.
    Assim cotações buscadas via API persistem entre restarts.
    """
    # Cria tabelas novas sem afetar as existentes
    from carteira_clean_web.backend.db.models import Base
    from carteira_clean_web.backend.db.session import get_engine
    from sqlalchemy import text
    engine = get_engine()
    Base.metadata.create_all(engine)

    # Migração inline — cada DDL em transação própria para evitar cascade de aborted transaction
    _ddls = [
        "ALTER TABLE conversas ADD COLUMN IF NOT EXISTS resumo_historico TEXT",
        "ALTER TABLE mensagens ADD COLUMN IF NOT EXISTS incluida_no_resumo INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE ativos ADD COLUMN IF NOT EXISTS ultima_reconciliacao_lci DATE",
    ]
    for ddl in _ddls:
        with engine.connect() as conn:
            try:
                conn.execute(text(ddl))
                conn.commit()
            except Exception as exc:
                conn.rollback()
                log.debug(f"Startup DDL ignorado ({exc.__class__.__name__}): {ddl[:60]}")

    # Auto-registrar tickers LCI-*/LCA-* importados sem cadastro em ativos
    with engine.connect() as conn:
        try:
            compras_lci = conn.execute(text(
                "SELECT DISTINCT ativo, MIN(data) as data FROM eventos "
                "WHERE tipo = 'COMPRA' AND (ativo LIKE 'LCI-%' OR ativo LIKE 'LCA-%') "
                "GROUP BY ativo"
            )).fetchall()
            for ativo, data_compra in compras_lci:
                existente = conn.execute(
                    text("SELECT id FROM ativos WHERE ticker = :t"), {"t": ativo}
                ).fetchone()
                if existente is None:
                    conn.execute(text(
                        "INSERT INTO ativos "
                        "(ticker, classe, familia, composite, bloco_ips, ultima_reconciliacao_lci) "
                        "VALUES (:t, 'RENDA_FIXA', 'Letra de Crédito', 'Gerida', 'RENDA_FIXA', :d)"
                    ), {"t": ativo, "d": str(data_compra)[:10]})
                    log.info(f"Startup: auto-registrado ativo LCI {ativo}")
            conn.commit()
        except Exception as exc:
            conn.rollback()
            log.warning(f"Startup: auto-registro LCI falhou ({exc})")

    # Deduplicar precos_manuais: manter o id maior por (ticker, data)
    with engine.connect() as conn:
        try:
            conn.execute(text("""
                DELETE FROM precos_manuais
                WHERE id NOT IN (
                    SELECT MAX(id)
                    FROM precos_manuais
                    GROUP BY ticker, data
                )
            """))
            conn.commit()
        except Exception:
            conn.rollback()

    # Adicionar unique constraint (ticker, data) se ainda não existir
    with engine.connect() as conn:
        try:
            conn.execute(text(
                "ALTER TABLE precos_manuais "
                "ADD CONSTRAINT uq_preco_data_ticker UNIQUE (data, ticker)"
            ))
            conn.commit()
        except Exception:
            conn.rollback()  # constraint já existe

    from carteira_clean_web.backend.api import cache as engine_cache
    if engine_cache.carregar_disco():
        log.info("Startup: cache carregado do disco — pronto imediatamente")
    else:
        log.info("Startup: sem cache em disco — primeiro boot, buscando preços externos...")
        try:
            engine_cache.recalcular(no_api=False)
            log.info("Startup: engine calculado com API e salvo em disco")
        except Exception as e:
            log.warning(f"Startup engine falhou (não crítico): {e}")
    yield


app = FastAPI(
    title="Carteira Clean API",
    description=(
        "API REST do projeto Carteira Clean. "
        "O engine é inicializado automaticamente na startup."
    ),
    version="2.5.1",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# CORS: ALLOWED_ORIGINS env var (comma-separated) ou wildcard para dev
_raw_origins = os.environ.get("ALLOWED_ORIGINS", "*")
_origins = [o.strip() for o in _raw_origins.split(",")] if _raw_origins != "*" else ["*"]

# Tudo que chega da internet passa pelo Caddy, que sempre acrescenta
# X-Forwarded-For; chamadas entre containers (cron, Streamlit, healthcheck) não
# têm esse cabeçalho. De fora, só o login, o health e os gráficos dispensam token.
_SEM_LOGIN = ("/api/v1/auth/google", "/api/v1/health", "/api/v1/charts/", "/api/status/deploy")


@app.middleware("http")
async def exigir_login(request: Request, call_next):
    externo = "x-forwarded-for" in request.headers
    if externo and request.method != "OPTIONS" and not request.url.path.startswith(_SEM_LOGIN):
        esquema, _, token = request.headers.get("authorization", "").partition(" ")
        try:
            if esquema.lower() != "bearer":
                raise HTTPException(401)
            auth.verificar_token(token)
        except HTTPException:
            return JSONResponse({"detail": "Não autorizado (401)."}, status_code=401)
    return await call_next(request)


# Depois do middleware acima: o último acrescentado é o mais externo, e o 401
# também precisa sair com os cabeçalhos de CORS.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

PREFIX = "/api/v1"

app.include_router(ativos.router, prefix=PREFIX)
app.include_router(eventos.router, prefix=PREFIX)
app.include_router(precos_manuais.router, prefix=PREFIX)
app.include_router(calcular.router, prefix=PREFIX)
app.include_router(resultados.router, prefix=PREFIX)
app.include_router(backup.router, prefix=PREFIX)
app.include_router(decisoes.router, prefix=PREFIX)
app.include_router(importacao.router, prefix=PREFIX)
app.include_router(agenda.router, prefix=PREFIX)
app.include_router(watchlist.router, prefix=PREFIX)
app.include_router(sinais.router, prefix=PREFIX)
app.include_router(memoria.router, prefix=PREFIX)
app.include_router(teses.router, prefix=PREFIX)
app.include_router(diario_decisoes.router, prefix=PREFIX)
app.include_router(regra_aportes.router, prefix=PREFIX)
app.include_router(macro.router, prefix=PREFIX)
app.include_router(comportamento.router, prefix=PREFIX)
app.include_router(auth.router, prefix=PREFIX)
app.include_router(sala_de_comando.router, prefix=PREFIX)
app.include_router(maestro_chat.router, prefix=PREFIX)
app.include_router(ativo_detalhe.router, prefix=PREFIX)
app.include_router(alertas.router, prefix=PREFIX)
app.include_router(proventos.router, prefix=PREFIX)
app.include_router(gasto_ia.router, prefix=PREFIX)
app.include_router(conector.router, prefix=PREFIX)
app.include_router(placares.router, prefix=PREFIX)
app.include_router(radar.router, prefix=PREFIX)

# Serve HTML charts gerados por fn_grafico_tecnico
_charts_dir = "/data/charts"
os.makedirs(_charts_dir, exist_ok=True)
app.mount(f"{PREFIX}/charts", StaticFiles(directory=_charts_dir), name="charts")


@app.get("/api/v1/health", include_in_schema=False)
def health():
    """Health check para o Next.js dashboard e Docker Compose."""
    return {"status": "ok", "version": "2.5.1"}


@app.get("/api/status/deploy", include_in_schema=False)
def status_deploy():
    """
    Status somente-leitura e público: qual commit está rodando na VM.
    Sem dados de portfólio/credenciais — só metadado de build + DB reachable.
    """
    import json

    build_info: dict = {}
    build_info_path = Path("/app/build_info.json")
    if build_info_path.exists():
        try:
            build_info = json.loads(build_info_path.read_text())
        except Exception:
            build_info = {}

    db_ok = True
    try:
        from carteira_clean_web.backend.db.session import get_engine
        from sqlalchemy import text
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        db_ok = False

    return {
        "git_commit_hash": build_info.get("git_commit_hash"),
        "git_commit_date": build_info.get("git_commit_date"),
        "git_commit_message": build_info.get("git_commit_message"),
        "deployed_at": build_info.get("build_time"),
        "status": "ok" if db_ok else "degraded",
    }


@app.get("/", include_in_schema=False)
def root():
    return {
        "projeto": "Carteira Clean",
        "versao": "2.5.1",
        "docs": "/docs",
        "dica": "Chame POST /api/v1/calcular para inicializar o engine.",
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("carteira_clean_web.backend.api.main:app", host="0.0.0.0", port=8000, reload=True)
