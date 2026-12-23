"""tese_chamadas — o app chama, o usuário responde

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    # o backend roda create_all ao subir: a tabela pode já existir
    if "tese_chamadas" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "tese_chamadas",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("tese_id", sa.Integer, sa.ForeignKey("teses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("origem", sa.Text, nullable=False),
        sa.Column("motivo", sa.Text, nullable=False),
        sa.Column("estado", sa.Text, nullable=False, server_default="ABERTA"),
        sa.Column("resposta", sa.Text, nullable=True),
        sa.Column("comentario", sa.Text, nullable=True),
        sa.Column("adiada_ate", sa.Date, nullable=True),
        sa.Column("aberta_em", sa.DateTime, nullable=False),
        sa.Column("respondida_em", sa.DateTime, nullable=True),
        sa.CheckConstraint("estado IN ('ABERTA','ADIADA','RESPONDIDA')", name="ck_tese_chamadas_estado"),
        sa.CheckConstraint(
            "resposta IS NULL OR resposta IN ('MANTER','AJUSTAR','ENCERRAR','ADIAR')", name="ck_tese_chamadas_resposta"),
    )
    op.create_index("ix_tese_chamadas_tese", "tese_chamadas", ["tese_id"])


def downgrade():
    op.drop_table("tese_chamadas")
