"""Add contact_inquiries table for the marketing site's contact form

Revision ID: 32cb4dfe3069
Revises: f37f32c4223c
Create Date: 2026-12-22 18:45:10.445932

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '32cb4dfe3069'
down_revision = 'f37f32c4223c'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('contact_inquiries',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('business_name', sa.String(length=150), nullable=True),
    sa.Column('email', sa.String(length=150), nullable=False),
    sa.Column('phone', sa.String(length=50), nullable=True),
    sa.Column('message', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('emailed', sa.Boolean(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    # Note: autogenerate also picked up pre-existing, unrelated nullable
    # drift on accounts.subsidiary_id / stock_locations.subsidiary_id --
    # deliberately left out of this migration, same as f51cc2d3e69d and
    # f37f32c4223c before it.


def downgrade():
    op.drop_table('contact_inquiries')
