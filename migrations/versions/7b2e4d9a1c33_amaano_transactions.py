"""add amaano_transactions table; correct Amaano control account label

Revision ID: 7b2e4d9a1c33
Revises: 5f1c7a2b9e01
Create Date: 2026-12-14 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '7b2e4d9a1c33'
down_revision = '5f1c7a2b9e01'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'amaano_transactions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('number', sa.String(length=30), nullable=False),
        sa.Column('date', sa.Date(), nullable=False),
        sa.Column('depositor_id', sa.Integer(), nullable=False),
        sa.Column('txn_type', sa.String(length=12), nullable=False),
        sa.Column('cash_account_id', sa.Integer(), nullable=False),
        sa.Column('currency_code', sa.String(length=3), nullable=False),
        sa.Column('fx_rate', sa.Numeric(18, 6), nullable=False),
        sa.Column('amount', sa.Numeric(18, 2), nullable=False),
        sa.Column('narration', sa.String(length=250), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('journal_entry_id', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id']),
        sa.ForeignKeyConstraint(['depositor_id'], ['depositors.id']),
        sa.ForeignKeyConstraint(['cash_account_id'], ['accounts.id']),
        sa.ForeignKeyConstraint(['created_by'], ['users.id']),
        sa.ForeignKeyConstraint(['journal_entry_id'], ['journal_entries.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('company_id', 'number', name='uq_amaano_txn_company_number'),
    )

    # Our first pass at this label implied Amaano was an investment
    # ("Investor Accounts"). The business clarified: it's a liability —
    # customer funds held for safekeeping, withdrawable on demand, never
    # an investment in the business. Correct the control-account label
    # (again, only where it still holds our own previous seeded/renamed
    # text, leaving any company that has since set its own name alone).
    bind = op.get_bind()
    accounts = sa.table(
        "accounts",
        sa.column("id", sa.Integer),
        sa.column("name", sa.String),
        sa.column("control_type", sa.String),
    )
    for old_name in ("Amaano / Investor Accounts", "Depositors / Investor Accounts"):
        bind.execute(
            accounts.update()
            .where(accounts.c.control_type == "depositor")
            .where(accounts.c.name == old_name)
            .values(name="Amaano (Customer Deposits)")
        )


def downgrade():
    op.drop_table('amaano_transactions')
