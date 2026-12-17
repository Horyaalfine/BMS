"""Add status and amended_from_id to landed_cost_vouchers, extending the
Draft/Submitted/Cancelled document lifecycle to Landed Cost Voucher.

Revision ID: c6e8f0a2d4b5
Revises: b4d6f8a0c2e3
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "c6e8f0a2d4b5"
down_revision = "b4d6f8a0c2e3"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("landed_cost_vouchers", schema=None) as batch_op:
        batch_op.add_column(sa.Column("status", sa.String(length=20), nullable=False, server_default="posted"))
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_lcv_amended_from", "landed_cost_vouchers", ["amended_from_id"], ["id"])


def downgrade():
    with op.batch_alter_table("landed_cost_vouchers", schema=None) as batch_op:
        batch_op.drop_constraint("fk_lcv_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")
        batch_op.drop_column("status")
