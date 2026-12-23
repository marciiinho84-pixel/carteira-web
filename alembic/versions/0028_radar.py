"""radar_sugestoes e a categoria RADAR na Sala de Comando

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

_CK = "ck_observacoes_feed_categoria"
_ANTES = "categoria IN ('ALERTA','TESE','IPS','TECNICO','FUNDAMENTALISTA','NOTICIA','MACRO','DOCUMENTO','RSI','ALVO')"
_DEPOIS = _ANTES[:-1] + ",'RADAR')"


def _categoria(regra):
    with op.batch_alter_table("observacoes_feed") as t:
        t.drop_constraint(_CK, type_="check")
        t.create_check_constraint(_CK, regra)


def upgrade():
    _categoria(_DEPOIS)
    # o backend roda create_all ao subir: a tabela pode já existir
    if "radar_sugestoes" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "radar_sugestoes",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("ticker", sa.Text, nullable=False),
        sa.Column("nome", sa.Text, nullable=False),
        sa.Column("setor", sa.Text, nullable=True),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("sinais", sa.Text, nullable=False),
        sa.Column("resumo", sa.Text, nullable=False, server_default=""),
        sa.Column("detalhe_json", sa.Text, nullable=True),
        sa.Column("motivo_recusa", sa.Text, nullable=True),
        sa.Column("criado_em", sa.DateTime, nullable=False),
        sa.Column("respondido_em", sa.DateTime, nullable=True),
        sa.Column("preco_inicial", sa.Float, nullable=False),
        sa.Column("indice_inicial", sa.Float, nullable=False),
        sa.Column("preco_atual", sa.Float, nullable=True),
        sa.Column("indice_atual", sa.Float, nullable=True),
        sa.Column("medido_em", sa.DateTime, nullable=True),
        sa.Column("encerrado", sa.Integer, nullable=False, server_default="0"),
        sa.CheckConstraint("estado IN ('SUGERIDA','ACEITA','RECUSADA','DERRUBADA')", name="ck_radar_sugestoes_estado"),
    )
    op.create_index("ix_radar_sugestoes_ticker", "radar_sugestoes", ["ticker"])


def downgrade():
    op.drop_table("radar_sugestoes")
    op.execute("DELETE FROM observacoes_feed WHERE categoria = 'RADAR'")
    _categoria(_ANTES)
