"""noticias: triagem do especialista

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-24
"""
from alembic import op
import sqlalchemy as sa

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

_CK = "ck_noticias_triagem"


def upgrade():
    with op.batch_alter_table("noticias") as t:
        t.add_column(sa.Column("triagem", sa.Text, nullable=True))
        t.add_column(sa.Column("resumo", sa.Text, nullable=True))
        t.add_column(sa.Column("importancia", sa.Integer, nullable=True))
        t.create_check_constraint(_CK, "triagem IS NULL OR triagem IN ('FATO','REPETIDA','RUIDO')")


def downgrade():
    with op.batch_alter_table("noticias") as t:
        t.drop_constraint(_CK, type_="check")
        t.drop_column("importancia")
        t.drop_column("resumo")
        t.drop_column("triagem")
