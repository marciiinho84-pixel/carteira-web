"""observacoes_feed: o que o usuário achou de cada aviso

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

_CK = "ck_observacoes_feed_avaliacao"


def upgrade():
    with op.batch_alter_table("observacoes_feed") as t:
        t.add_column(sa.Column("avaliacao", sa.Text, nullable=True))
        t.add_column(sa.Column("avaliado_em", sa.DateTime, nullable=True))
        t.create_check_constraint(_CK, "avaliacao IS NULL OR avaliacao IN ('UTIL','MUDOU','RUIDO','TARDE')")


def downgrade():
    with op.batch_alter_table("observacoes_feed") as t:
        t.drop_constraint(_CK, type_="check")
        t.drop_column("avaliado_em")
        t.drop_column("avaliacao")
