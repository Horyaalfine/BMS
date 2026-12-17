"""Tax Template foundation: the "Header-level Tax Template" item from the
original ikit ERP audit.

Today, VAT is just a raw percentage typed into each line (SalesInvoiceLine.
vat_rate etc.), and every sales document pools the lot into one hardcoded
GL account (code "2200"), every purchase document into another (code
"1300") -- see app/blueprints/sales/routes.py and purchase/routes.py. That
means: no reusable, named, auditable tax definition; no way to separate
zero-rated/exempt/reverse-charge amounts onto their own GL accounts for
correct VAT-return reporting; and no way to have more than one tax
component (e.g. VAT + a duty) on a single rate.

This migration lays the foundation only (mirrors how the Subsidiary
hierarchy was built -- foundation, then wiring, then transaction headers,
each its own reviewed batch): two new tables, and one default Sales
template + one default Purchase template seeded for every existing
company from that company's current flat `companies.vat_rate`, posting
to the same accounts ("2200" / "1300") the hardcoded lookups already use
-- so a single-rate business sees no behaviour change yet. Wiring every
document header/line to actually use these templates (replacing the raw
vat_rate columns) is deliberately left to the next batch.

Revision ID: f2b4d6e8a0c1
Revises: e1a3c5d7f9b1
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa
from datetime import datetime

revision = "f2b4d6e8a0c1"
down_revision = "e1a3c5d7f9b1"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tax_templates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("company_id", "direction", "name", name="uq_taxtemplate_company_direction_name"),
    )
    op.create_table(
        "tax_template_components",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("template_id", sa.Integer(), sa.ForeignKey("tax_templates.id"), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("rate", sa.Numeric(5, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("account_code", sa.String(length=20), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )

    conn = op.get_bind()
    companies = conn.execute(sa.text("SELECT id, vat_rate FROM companies")).fetchall()
    tax_templates = sa.table(
        "tax_templates",
        sa.column("id", sa.Integer), sa.column("company_id", sa.Integer),
        sa.column("name", sa.String), sa.column("direction", sa.String),
        sa.column("is_default", sa.Boolean), sa.column("is_active", sa.Boolean),
        sa.column("created_at", sa.DateTime),
    )
    tax_template_components = sa.table(
        "tax_template_components",
        sa.column("id", sa.Integer), sa.column("template_id", sa.Integer),
        sa.column("name", sa.String), sa.column("rate", sa.Numeric),
        sa.column("account_code", sa.String), sa.column("sequence", sa.Integer),
    )
    now = datetime.utcnow()
    for company_id, vat_rate in companies:
        vat_rate = vat_rate or 0
        sales_id = conn.execute(
            tax_templates.insert().values(
                company_id=company_id, name="Standard Rate", direction="sales",
                is_default=True, is_active=True, created_at=now,
            ).returning(tax_templates.c.id)
        ).scalar()
        conn.execute(
            tax_template_components.insert().values(
                template_id=sales_id, name="VAT", rate=vat_rate, account_code="2200", sequence=1,
            )
        )
        purchase_id = conn.execute(
            tax_templates.insert().values(
                company_id=company_id, name="Standard Rate", direction="purchase",
                is_default=True, is_active=True, created_at=now,
            ).returning(tax_templates.c.id)
        ).scalar()
        conn.execute(
            tax_template_components.insert().values(
                template_id=purchase_id, name="VAT", rate=vat_rate, account_code="1300", sequence=1,
            )
        )


def downgrade():
    op.drop_table("tax_template_components")
    op.drop_table("tax_templates")
