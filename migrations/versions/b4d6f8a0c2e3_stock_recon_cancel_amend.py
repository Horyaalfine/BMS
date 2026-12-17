"""Add status and amended_from_id to stock_reconciliations, extending
the Draft/Submitted/Cancelled document lifecycle to Stock
Reconciliation (it posts both a stock movement per line and a GL
variance entry, so both need reversing on Cancel).

Revision ID: b4d6f8a0c2e3
Revises: d250a2f_pipeline_cancel
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "b4d6f8a0c2e3"
down_revision = "a2c4e6f8b0d1"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("stock_reconciliations", schema=None) as batch_op:
        batch_op.add_column(sa.Column("status", sa.String(length=20), nullable=False, server_default="posted"))
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_recon_amended_from", "stock_reconciliations", ["amended_from_id"], ["id"])


def downgrade():
    with op.batch_alter_table("stock_reconciliations", schema=None) as batch_op:
        batch_op.drop_constraint("fk_recon_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")
        batch_op.drop_column("status")
