"""tese_revisoes — revisão de cada tese quando sai o balanço

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-24
"""
from alembic import op
import sqlalchemy as sa

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    # o backend roda create_all ao subir: a tabela pode já existir
    if "tese_revisoes" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "tese_revisoes",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("tese_id", sa.Integer, sa.ForeignKey("teses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rotulo", sa.Text, nullable=False),
        sa.Column("conteudo_json", sa.Text, nullable=False),
        sa.Column("criado_em", sa.DateTime, nullable=False),
        sa.UniqueConstraint("tese_id", "rotulo", name="uq_tese_revisoes_tese_rotulo"),
    )


def downgrade():
    op.drop_table("tese_revisoes")
