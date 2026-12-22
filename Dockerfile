FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libsqlite3-dev \
    libpq-dev \
    postgresql-client \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY carteira_clean_web/ ./carteira_clean_web/
COPY alembic.ini .
COPY alembic/ ./alembic/
COPY scripts/generate_build_info.py ./scripts/generate_build_info.py

RUN mkdir -p /app/carteira_clean_web/logs

# Commit desta imagem (GET /api/status/deploy), informado por quem monta. Fica no
# fim: muda a cada publicação e não pode invalidar o cache das etapas acima.
ARG GIT_COMMIT_HASH=desconhecido
ARG GIT_COMMIT_DATE=desconhecida
ARG GIT_COMMIT_MESSAGE=
RUN GIT_COMMIT_HASH="$GIT_COMMIT_HASH" GIT_COMMIT_DATE="$GIT_COMMIT_DATE" \
    GIT_COMMIT_MESSAGE="$GIT_COMMIT_MESSAGE" python3 scripts/generate_build_info.py

CMD ["python3", "-m", "uvicorn", "carteira_clean_web.backend.api.main:app", \
     "--host", "0.0.0.0", "--port", "8000", "--log-level", "warning"]
