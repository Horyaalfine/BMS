"""Add amended_from_id to sales_returns and purchase_returns, extending the
Draft/Submitted/Cancelled document lifecycle (already added to Sales and
Purchase Invoice) to Sales Return (Credit Note) and Purchase Return
(Debit Note).

Revision ID: c4a8b2d6e9f1
Revises: b3f7a1c2d4e5
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "c4a8b2d6e9f1"
down_revision = "b3f7a1c2d4e5"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("sales_returns") as batch_op:
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_sret_amended_from", "sales_returns", ["amended_from_id"], ["id"],
        )

    with op.batch_alter_table("purchase_returns") as batch_op:
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_pret_amended_from", "purchase_returns", ["amended_from_id"], ["id"],
        )


def downgrade():
    with op.batch_alter_table("purchase_returns") as batch_op:
        batch_op.drop_constraint("fk_pret_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")

    with op.batch_alter_table("sales_returns") as batch_op:
        batch_op.drop_constraint("fk_sret_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")
