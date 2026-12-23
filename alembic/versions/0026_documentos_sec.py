"""documentos_cvm aceita documento entregue à SEC (BDRs)

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-23
"""
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

_CK = "ck_documentos_cvm_fonte"


def upgrade():
    with op.batch_alter_table("documentos_cvm") as t:
        t.drop_constraint(_CK, type_="check")
        t.create_check_constraint(_CK, "fonte IN ('rad','ipe','sec')")


def downgrade():
    op.execute("DELETE FROM documentos_cvm WHERE fonte = 'sec'")
    with op.batch_alter_table("documentos_cvm") as t:
        t.drop_constraint(_CK, type_="check")
        t.create_check_constraint(_CK, "fonte IN ('rad','ipe')")
