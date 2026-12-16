"""Add amended_from_id to sales_invoices and purchase_invoices, enabling a
real Cancel -> Amend document lifecycle (Draft/Submitted/Cancelled), to
match the reference ERP's document workflow.

Revision ID: b3f7a1c2d4e5
Revises: 9a1d2e4f6b70
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa

revision = "b3f7a1c2d4e5"
down_revision = "9a1d2e4f6b70"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("sales_invoices") as batch_op:
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_si_amended_from", "sales_invoices", ["amended_from_id"], ["id"],
        )

    with op.batch_alter_table("purchase_invoices") as batch_op:
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_pi_amended_from", "purchase_invoices", ["amended_from_id"], ["id"],
        )


def downgrade():
    with op.batch_alter_table("purchase_invoices") as batch_op:
        batch_op.drop_constraint("fk_pi_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")

    with op.batch_alter_table("sales_invoices") as batch_op:
        batch_op.drop_constraint("fk_si_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")
