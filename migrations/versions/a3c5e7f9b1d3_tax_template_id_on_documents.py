"""Add tax_template_id to every tax-relevant document header and line
table (schema only -- this does not change any route's behaviour yet).

Phase 1 (f2b4d6e8a0c1) built the TaxTemplate/TaxTemplateComponent
models and seeded a default Sales/Purchase template per company, but
nothing uses them yet: every document still computes VAT from a raw
per-line percentage and posts the pooled total to a hardcoded account
(code "2200" for sales, "1300" for purchase).

This migration adds the column everywhere a document or line will
eventually need to reference a template -- the 8 header tables that
carry item lines with their own VAT, and the 8 line tables themselves:

    sales_invoices / sales_invoice_lines
    purchase_invoices / purchase_invoice_lines
    sales_returns / sales_return_lines
    purchase_returns / purchase_return_lines
    quotations / quotation_lines
    sales_orders / sales_order_lines
    proforma_invoices / proforma_invoice_lines
    purchase_orders / purchase_order_lines

Nullable on every table, with no backfill: existing rows predate the
Tax Template feature and keep working exactly as before from their own
`vat_rate` column (untouched by this migration) -- a NULL
tax_template_id simply means "created before this feature, nothing to
attribute it to," the same deliberate non-retroactive stance taken for
subsidiary_id's single-record lookups in the previous phase. Only new
rows, once a given document type's create/amend routes are wired to
set this column (starting with Sales Invoice in this same batch, the
rest to follow), will have it populated.

Revision ID: a3c5e7f9b1d3
Revises: f2b4d6e8a0c1
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "a3c5e7f9b1d3"
down_revision = "f2b4d6e8a0c1"
branch_labels = None
depends_on = None

TABLES = [
    "sales_invoices", "sales_invoice_lines",
    "purchase_invoices", "purchase_invoice_lines",
    "sales_returns", "sales_return_lines",
    "purchase_returns", "purchase_return_lines",
    "quotations", "quotation_lines",
    "sales_orders", "sales_order_lines",
    "proforma_invoices", "proforma_invoice_lines",
    "purchase_orders", "purchase_order_lines",
]


def upgrade():
    for table in TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column("tax_template_id", sa.Integer(), nullable=True))
            batch_op.create_foreign_key(f"fk_{table}_tax_template_id", "tax_templates", ["tax_template_id"], ["id"])


def downgrade():
    for table in reversed(TABLES):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_constraint(f"fk_{table}_tax_template_id", type_="foreignkey")
            batch_op.drop_column("tax_template_id")
