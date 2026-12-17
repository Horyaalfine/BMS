"""Add Sales Person, Customer PO and Ref No to Sales Invoice and Sales Order headers

Revision ID: 8d815a1ae14d
Revises: a3c5e7f9b1d3
Create Date: 2026-12-17 19:31:01.484124

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '8d815a1ae14d'
down_revision = 'a3c5e7f9b1d3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('sales_invoices', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sales_person_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('customer_po', sa.String(length=60), nullable=True))
        batch_op.add_column(sa.Column('ref_no', sa.String(length=60), nullable=True))
        batch_op.create_foreign_key('fk_sales_invoices_sales_person_id', 'users', ['sales_person_id'], ['id'])

    with op.batch_alter_table('sales_orders', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sales_person_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('customer_po', sa.String(length=60), nullable=True))
        batch_op.add_column(sa.Column('ref_no', sa.String(length=60), nullable=True))
        batch_op.create_foreign_key('fk_sales_orders_sales_person_id', 'users', ['sales_person_id'], ['id'])


def downgrade():
    with op.batch_alter_table('sales_orders', schema=None) as batch_op:
        batch_op.drop_constraint('fk_sales_orders_sales_person_id', type_='foreignkey')
        batch_op.drop_column('ref_no')
        batch_op.drop_column('customer_po')
        batch_op.drop_column('sales_person_id')

    with op.batch_alter_table('sales_invoices', schema=None) as batch_op:
        batch_op.drop_constraint('fk_sales_invoices_sales_person_id', type_='foreignkey')
        batch_op.drop_column('ref_no')
        batch_op.drop_column('customer_po')
        batch_op.drop_column('sales_person_id')
