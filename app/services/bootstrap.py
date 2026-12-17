from app.extensions import db
from app.models.tenant import Company, User, Subsidiary, ROLE_ADMIN
from app.models.coa import Account, default_chart_of_accounts
from app.models.masters import Currency, StockLocation


def create_company(name, slug, base_currency, admin_name, admin_email, admin_password, vat_rate=0):
    company = Company(name=name, slug=slug, base_currency=base_currency, vat_rate=vat_rate)
    db.session.add(company)
    db.session.flush()

    # Every tenant gets one root Subsidiary (its own legal entity / set of
    # books) automatically -- a single-branch business never has to think
    # about subsidiaries at all; a second one only appears if they add it.
    subsidiary = Subsidiary(
        company_id=company.id, parent_id=None, name=name, code="MAIN",
        base_currency=base_currency, vat_rate=vat_rate,
    )
    db.session.add(subsidiary)
    db.session.flush()

    seed_chart_of_accounts(company.id, subsidiary.id)
    seed_default_currencies(company.id, base_currency)
    seed_default_locations(company.id, subsidiary.id)

    admin = User(
        company_id=company.id,
        name=admin_name,
        email=admin_email,
        role=ROLE_ADMIN,
        default_subsidiary_id=subsidiary.id,
    )
    admin.set_password(admin_password)
    db.session.add(admin)
    db.session.commit()
    return company, admin


def seed_chart_of_accounts(company_id, subsidiary_id):
    for code, name, type_, control_type in default_chart_of_accounts():
        db.session.add(
            Account(
                company_id=company_id,
                subsidiary_id=subsidiary_id,
                code=code,
                name=name,
                type=type_,
                control_type=control_type,
                is_system=True,
            )
        )


def seed_default_currencies(company_id, base_currency):
    seen = set()
    for code, label in [(base_currency, base_currency), ("USD", "US Dollar"), ("CNY", "Chinese Yuan"), ("GBP", "British Pound")]:
        if code in seen:
            continue
        seen.add(code)
        db.session.add(
            Currency(
                company_id=company_id,
                code=code,
                name=label,
                is_base=(code == base_currency),
            )
        )


def seed_default_locations(company_id, subsidiary_id):
    db.session.add(StockLocation(company_id=company_id, subsidiary_id=subsidiary_id, name="Main Warehouse", type=StockLocation.WAREHOUSE))
    db.session.add(StockLocation(company_id=company_id, subsidiary_id=subsidiary_id, name="Retail Outlet", type=StockLocation.OUTLET))


def seed_subsidiary(company_id, parent_subsidiary, name, code):
    """Create a new (non-root) Subsidiary under an existing one, with its
    own Chart of Accounts cloned from the same template -- so, by
    default, its account codes line up with its parent's for
    consolidated reporting -- and its own default warehouse."""
    subsidiary = Subsidiary(
        company_id=company_id, parent_id=parent_subsidiary.id, name=name, code=code,
        base_currency=parent_subsidiary.base_currency,
        financial_year_start_month=parent_subsidiary.financial_year_start_month,
        vat_rate=parent_subsidiary.vat_rate,
    )
    db.session.add(subsidiary)
    db.session.flush()
    seed_chart_of_accounts(company_id, subsidiary.id)
    db.session.add(StockLocation(company_id=company_id, subsidiary_id=subsidiary.id, name=f"{name} Warehouse", type=StockLocation.WAREHOUSE))
    return subsidiary


def create_demo_company():
    return create_company(
        name="Demo Trading Co",
        slug="demo",
        base_currency="GBP",
        admin_name="Admin",
        admin_email="admin@demo.local",
        admin_password="password123",
    )
