"""Add amended_from_id to expense_invoices, extending the Draft/
Submitted/Cancelled document lifecycle to Expense Invoice. The
existing `status` column (unpaid/paid) gains a third value,
"cancelled" — no schema change needed for that, since it's already a
free-text string column.

Revision ID: a2c4e6f8b0d1
Revises: f1a3c5e7b9d2
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "a2c4e6f8b0d1"
down_revision = "f1a3c5e7b9d2"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("expense_invoices", schema=None) as batch_op:
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_ei_amended_from", "expense_invoices", ["amended_from_id"], ["id"])


def downgrade():
    with op.batch_alter_table("expense_invoices", schema=None) as batch_op:
        batch_op.drop_constraint("fk_ei_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")
