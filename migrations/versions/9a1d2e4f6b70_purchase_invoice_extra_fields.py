"""Purchase Invoice: payment terms/due date, purchase type; seed non-stock expense account

Revision ID: 9a1d2e4f6b70
Revises: 7b2e4d9a1c33
Create Date: 2026-12-14 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9a1d2e4f6b70'
down_revision = '7b2e4d9a1c33'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'purchase_invoices',
        sa.Column('purchase_type', sa.String(length=10), nullable=False, server_default='local'),
    )
    op.add_column(
        'purchase_invoices',
        sa.Column('payment_terms_days', sa.Integer(), nullable=False, server_default='0'),
    )

    # Seed the new "Non-Stock Purchases (Direct Expense)" control-free
    # expense account (code 5050) for every existing company, the same
    # way 5000/5100/etc. were seeded at company creation — so a
    # non-stock item's purchase cost has somewhere real to post to
    # instead of unconditionally going to Stock in Hand.
    bind = op.get_bind()
    companies = sa.table("companies", sa.column("id", sa.Integer))
    accounts = sa.table(
        "accounts",
        sa.column("id", sa.Integer),
        sa.column("company_id", sa.Integer),
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("type", sa.String),
        sa.column("is_system", sa.Boolean),
        sa.column("is_active", sa.Boolean),
        sa.column("is_group", sa.Boolean),
        sa.column("opening_balance", sa.Numeric(18, 2)),
        sa.column("opening_balance_side", sa.String),
    )
    existing = {
        row[0]
        for row in bind.execute(sa.select(accounts.c.company_id).where(accounts.c.code == "5050"))
    }
    for (company_id,) in bind.execute(sa.select(companies.c.id)):
        if company_id in existing:
            continue
        bind.execute(
            accounts.insert().values(
                company_id=company_id,
                code="5050",
                name="Non-Stock Purchases (Direct Expense)",
                type="expense",
                is_system=True,
                is_active=True,
                is_group=False,
                opening_balance=0,
                opening_balance_side="dr",
            )
        )


def downgrade():
    op.drop_column('purchase_invoices', 'payment_terms_days')
    op.drop_column('purchase_invoices', 'purchase_type')
