"""acoes_conector — o que o Claude gravou no app em nome do usuário

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    # o backend roda create_all ao subir: a tabela pode já existir
    if "acoes_conector" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "acoes_conector",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("criado_em", sa.DateTime, nullable=False),
        sa.Column("acao", sa.Text, nullable=False),
        sa.Column("dados_json", sa.Text, nullable=False),
        sa.Column("deu_certo", sa.Integer, nullable=False),
        sa.Column("detalhe", sa.Text, nullable=True),
    )


def downgrade():
    op.drop_table("acoes_conector")
