"""Add ItemBarcode for multiple barcodes per Item

Revision ID: 1b20bfa340b4
Revises: 57e79789597e
Create Date: 2026-12-17 19:45:28.748817

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '1b20bfa340b4'
down_revision = '57e79789597e'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('item_barcodes',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('company_id', sa.Integer(), nullable=False),
    sa.Column('item_id', sa.Integer(), nullable=False),
    sa.Column('barcode', sa.String(length=64), nullable=False),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ),
    sa.ForeignKeyConstraint(['item_id'], ['items.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('company_id', 'barcode', name='uq_item_barcode_company_barcode')
    )


def downgrade():
    op.drop_table('item_barcodes')
