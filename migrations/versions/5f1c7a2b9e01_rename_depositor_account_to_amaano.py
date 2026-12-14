"""rename depositor control account label to Amaano

Revision ID: 5f1c7a2b9e01
Revises: 3a2bba22fe7c
Create Date: 2026-12-14 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '5f1c7a2b9e01'
down_revision = '3a2bba22fe7c'
branch_labels = None
depends_on = None


def upgrade():
    # Pure data rename, no schema change: the default seeded Chart-of-Accounts
    # control account for the depositor/depositor-partner control type was
    # labelled "Depositors / Investor Accounts". The business wants this
    # relabelled "Amaano / Investor Accounts" to match the terminology its
    # customers actually use. Only rename rows that still hold the exact
    # original seeded name, so a company that has since renamed its own
    # account (to something else entirely) is left untouched.
    bind = op.get_bind()
    accounts = sa.table(
        "accounts",
        sa.column("id", sa.Integer),
        sa.column("name", sa.String),
        sa.column("control_type", sa.String),
    )
    bind.execute(
        accounts.update()
        .where(accounts.c.control_type == "depositor")
        .where(accounts.c.name == "Depositors / Investor Accounts")
        .values(name="Amaano / Investor Accounts")
    )


def downgrade():
    bind = op.get_bind()
    accounts = sa.table(
        "accounts",
        sa.column("id", sa.Integer),
        sa.column("name", sa.String),
        sa.column("control_type", sa.String),
    )
    bind.execute(
        accounts.update()
        .where(accounts.c.control_type == "depositor")
        .where(accounts.c.name == "Amaano / Investor Accounts")
        .values(name="Depositors / Investor Accounts")
    )
