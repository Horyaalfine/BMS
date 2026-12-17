"""Add status and amended_from_id to expense_entries and fund_transfers,
extending the Draft/Submitted/Cancelled document lifecycle to Expense
Entry and Fund Transfer.

Revision ID: e8f2a4b6c9d3
Revises: d7e1f3a5b8c2
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "e8f2a4b6c9d3"
down_revision = "d7e1f3a5b8c2"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("expense_entries", schema=None) as batch_op:
        batch_op.add_column(sa.Column("status", sa.String(length=20), nullable=False, server_default="posted"))
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_ee_amended_from", "expense_entries", ["amended_from_id"], ["id"])

    with op.batch_alter_table("fund_transfers", schema=None) as batch_op:
        batch_op.add_column(sa.Column("status", sa.String(length=20), nullable=False, server_default="posted"))
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_ft_amended_from", "fund_transfers", ["amended_from_id"], ["id"])


def downgrade():
    with op.batch_alter_table("fund_transfers", schema=None) as batch_op:
        batch_op.drop_constraint("fk_ft_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")
        batch_op.drop_column("status")

    with op.batch_alter_table("expense_entries", schema=None) as batch_op:
        batch_op.drop_constraint("fk_ee_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")
        batch_op.drop_column("status")
