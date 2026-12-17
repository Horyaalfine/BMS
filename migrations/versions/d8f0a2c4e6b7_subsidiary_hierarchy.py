"""Introduce the Subsidiary (legal entity / branch) hierarchy beneath a
tenant Company, matching the reference ERP's Company tree: each
subsidiary gets its own Chart of Accounts and its own warehouses.

One Subsidiary is auto-created for every existing Company, and every
existing Account/StockLocation row is backfilled onto it, so a
single-branch tenant sees no behaviour change -- there's just one
subsidiary, silently, behind everything that already existed.

Revision ID: d8f0a2c4e6b7
Revises: c6e8f0a2d4b5
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa

revision = "d8f0a2c4e6b7"
down_revision = "c6e8f0a2d4b5"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "subsidiaries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("parent_id", sa.Integer(), sa.ForeignKey("subsidiaries.id"), nullable=True),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("base_currency", sa.String(length=3), nullable=False, server_default="GBP"),
        sa.Column("address_line1", sa.String(length=150)),
        sa.Column("address_line2", sa.String(length=150)),
        sa.Column("address_line3", sa.String(length=150)),
        sa.Column("country", sa.String(length=80)),
        sa.Column("phone", sa.String(length=50)),
        sa.Column("email", sa.String(length=150)),
        sa.Column("financial_year_start_month", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("vat_rate", sa.Numeric(5, 2), nullable=False, server_default="0"),
        sa.Column("is_group", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime()),
        sa.UniqueConstraint("company_id", "code", name="uq_subsidiary_company_code"),
    )

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("default_subsidiary_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_users_default_subsidiary", "subsidiaries", ["default_subsidiary_id"], ["id"])

    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.add_column(sa.Column("subsidiary_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_accounts_subsidiary", "subsidiaries", ["subsidiary_id"], ["id"])

    with op.batch_alter_table("stock_locations", schema=None) as batch_op:
        batch_op.add_column(sa.Column("subsidiary_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_stock_locations_subsidiary", "subsidiaries", ["subsidiary_id"], ["id"])

    bind = op.get_bind()
    companies = bind.execute(sa.text(
        "SELECT id, name, base_currency, country, phone, email, "
        "address_line1, address_line2, address_line3, financial_year_start_month, vat_rate "
        "FROM companies"
    )).fetchall()

    subsidiaries_table = sa.table(
        "subsidiaries",
        sa.column("id", sa.Integer),
        sa.column("company_id", sa.Integer),
        sa.column("parent_id", sa.Integer),
        sa.column("name", sa.String),
        sa.column("code", sa.String),
        sa.column("base_currency", sa.String),
        sa.column("address_line1", sa.String),
        sa.column("address_line2", sa.String),
        sa.column("address_line3", sa.String),
        sa.column("country", sa.String),
        sa.column("phone", sa.String),
        sa.column("email", sa.String),
        sa.column("financial_year_start_month", sa.Integer),
        sa.column("vat_rate", sa.Numeric),
        sa.column("is_group", sa.Boolean),
        sa.column("is_active", sa.Boolean),
        sa.column("created_at", sa.DateTime),
    )

    for c in companies:
        result = bind.execute(
            subsidiaries_table.insert().values(
                company_id=c.id, parent_id=None, name=c.name, code="MAIN",
                base_currency=c.base_currency, address_line1=c.address_line1,
                address_line2=c.address_line2, address_line3=c.address_line3,
                country=c.country, phone=c.phone, email=c.email,
                financial_year_start_month=c.financial_year_start_month,
                vat_rate=c.vat_rate, is_group=False, is_active=True,
                created_at=sa.func.now(),
            ).returning(subsidiaries_table.c.id)
        )
        subsidiary_id = result.scalar()

        bind.execute(sa.text("UPDATE accounts SET subsidiary_id = :sid WHERE company_id = :cid"),
                     {"sid": subsidiary_id, "cid": c.id})
        bind.execute(sa.text("UPDATE stock_locations SET subsidiary_id = :sid WHERE company_id = :cid"),
                     {"sid": subsidiary_id, "cid": c.id})
        bind.execute(sa.text("UPDATE users SET default_subsidiary_id = :sid WHERE company_id = :cid"),
                     {"sid": subsidiary_id, "cid": c.id})

    # Every row now has its subsidiary_id backfilled; make it mandatory
    # for accounts and stock_locations going forward. (users.default_
    # subsidiary_id stays nullable -- a brand-new user before a subsidiary
    # is assigned, or an edge case, should fall back to the root rather
    # than fail.)
    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.alter_column("subsidiary_id", nullable=False)
    with op.batch_alter_table("stock_locations", schema=None) as batch_op:
        batch_op.alter_column("subsidiary_id", nullable=False)

    # Code is now only unique within a subsidiary, not across the whole
    # tenant (two subsidiaries are expected to reuse the same codes).
    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.drop_constraint("uq_account_company_code", type_="unique")
        batch_op.create_unique_constraint("uq_account_subsidiary_code", ["subsidiary_id", "code"])


def downgrade():
    # Note: this will fail with a unique-constraint violation if any
    # tenant has, by this point, created a second subsidiary whose cloned
    # Chart of Accounts reuses a code its parent also uses (the normal,
    # intended case) -- re-adding the old tenant-wide (company_id, code)
    # uniqueness is then impossible without renaming or deleting data.
    # That's an acceptable one-way door: it only blocks downgrading after
    # the feature has actually been used to create a second subsidiary.
    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.drop_constraint("uq_account_subsidiary_code", type_="unique")
        batch_op.create_unique_constraint("uq_account_company_code", ["company_id", "code"])
        batch_op.drop_constraint("fk_accounts_subsidiary", type_="foreignkey")
        batch_op.drop_column("subsidiary_id")

    with op.batch_alter_table("stock_locations", schema=None) as batch_op:
        batch_op.drop_constraint("fk_stock_locations_subsidiary", type_="foreignkey")
        batch_op.drop_column("subsidiary_id")

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_constraint("fk_users_default_subsidiary", type_="foreignkey")
        batch_op.drop_column("default_subsidiary_id")

    op.drop_table("subsidiaries")
