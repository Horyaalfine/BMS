"""Add subsidiary_id to every transaction header table, so each
document belongs to one subsidiary's own books, not just its tenant's.

Phase 2 made GL postings land in the right subsidiary by scoping every
Account/StockLocation lookup -- but the transaction headers themselves
(the Sales Invoice, Payment, Journal Entry, etc. rows) had no record of
which subsidiary they belonged to, so list views and reports couldn't
be filtered or split by subsidiary. This migration adds that column to
all 19 header tables.

Backfill assumption (documented, not guessed at silently): every
existing row is backfilled onto its company's root subsidiary (the one
auto-created in d8f0a2c4e6b7, parent_id IS NULL). This is correct for
every tenant today because Phase 2 (the migration that made a second
subsidiary possible to create and actually transact against) only just
shipped -- no tenant has had the opportunity to create a second
subsidiary and post real transactions against it yet. If that
assumption is ever wrong for a given deployment, the fix is a one-off
data correction after this migration, not a change to it.

Revision ID: e1a3c5d7f9b1
Revises: d8f0a2c4e6b7
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "e1a3c5d7f9b1"
down_revision = "d8f0a2c4e6b7"
branch_labels = None
depends_on = None

# (table, fk constraint name)
TABLES = [
    "sales_invoices",
    "receipts",
    "purchase_invoices",
    "payments",
    "sales_returns",
    "purchase_returns",
    "journal_entries",
    "expense_entries",
    "expense_invoices",
    "fund_transfers",
    "amaano_transactions",
    "quotations",
    "sales_orders",
    "proforma_invoices",
    "purchase_orders",
    "stock_transfers",
    "landed_cost_vouchers",
    "stock_reconciliations",
    "delivery_challans",
]


def upgrade():
    bind = op.get_bind()

    for table in TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column("subsidiary_id", sa.Integer(), nullable=True))
            batch_op.create_foreign_key(f"fk_{table}_subsidiary", "subsidiaries", ["subsidiary_id"], ["id"])

        bind.execute(sa.text(
            f"UPDATE {table} SET subsidiary_id = ("
            f"SELECT id FROM subsidiaries WHERE subsidiaries.company_id = {table}.company_id "
            f"AND subsidiaries.parent_id IS NULL)"
        ))

        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.alter_column("subsidiary_id", nullable=False)


def downgrade():
    for table in TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_constraint(f"fk_{table}_subsidiary", type_="foreignkey")
            batch_op.drop_column("subsidiary_id")
