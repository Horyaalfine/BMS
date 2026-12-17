"""Add per-line target warehouse to Purchase Invoice lines

Revision ID: 57e79789597e
Revises: 8d815a1ae14d
Create Date: 2026-12-17 19:40:50.165769

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '57e79789597e'
down_revision = '8d815a1ae14d'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('purchase_invoice_lines', schema=None) as batch_op:
        batch_op.add_column(sa.Column('location_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key('fk_purchase_invoice_lines_location_id', 'stock_locations', ['location_id'], ['id'])


def downgrade():
    with op.batch_alter_table('purchase_invoice_lines', schema=None) as batch_op:
        batch_op.drop_constraint('fk_purchase_invoice_lines_location_id', type_='foreignkey')
        batch_op.drop_column('location_id')
