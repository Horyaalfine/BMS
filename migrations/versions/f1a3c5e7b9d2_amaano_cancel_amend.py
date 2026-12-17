"""Add status and amended_from_id to amaano_transactions, extending the
Draft/Submitted/Cancelled document lifecycle to Amaano Transaction.

Revision ID: f1a3c5e7b9d2
Revises: e8f2a4b6c9d3
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "f1a3c5e7b9d2"
down_revision = "e8f2a4b6c9d3"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("amaano_transactions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("status", sa.String(length=20), nullable=False, server_default="posted"))
        batch_op.add_column(sa.Column("amended_from_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_amaano_amended_from", "amaano_transactions", ["amended_from_id"], ["id"])


def downgrade():
    with op.batch_alter_table("amaano_transactions", schema=None) as batch_op:
        batch_op.drop_constraint("fk_amaano_amended_from", type_="foreignkey")
        batch_op.drop_column("amended_from_id")
        batch_op.drop_column("status")
