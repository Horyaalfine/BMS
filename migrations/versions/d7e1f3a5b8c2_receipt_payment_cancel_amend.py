"""Add amended_from_id to receipts and payments, extending the
Draft/Submitted/Cancelled document lifecycle to Receipt and Payment.

Revision ID: d7e1f3a5b8c2
Revises: c4a8b2d6e9f1
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "d7e1f3a5b8c2"
down_revision = "c4a8b2d6e9f1"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("receipts") as batch_op:
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_receipt_amended_from", "receipts", ["amended_from_id"], ["id"],
        )

    with op.batch_alter_table("payments") as batch_op:
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_payment_amended_from", "payments", ["amended_from_id"], ["id"],
        )


def downgrade():
    with op.batch_alter_table("payments") as batch_op:
        batch_op.drop_constraint("fk_payment_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")

    with op.batch_alter_table("receipts") as batch_op:
        batch_op.drop_constraint("fk_receipt_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")
