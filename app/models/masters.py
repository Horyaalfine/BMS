from datetime import datetime
from app.extensions import db


class Currency(db.Model):
    __tablename__ = "currencies"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(3), nullable=False)  # GBP, USD, CNY
    name = db.Column(db.String(50), nullable=False)
    is_base = db.Column(db.Boolean, default=False)

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_currency_company_code"),
    )


class ExchangeRate(db.Model):
    """Rate to convert 1 unit of `currency_code` into the company's base currency."""

    __tablename__ = "exchange_rates"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    currency_code = db.Column(db.String(3), nullable=False)
    rate_to_base = db.Column(db.Numeric(18, 6), nullable=False)
    as_of_date = db.Column(db.Date, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.Index("ix_fx_company_ccy_date", "company_id", "currency_code", "as_of_date"),
    )


class StockLocation(db.Model):
    __tablename__ = "stock_locations"

    WAREHOUSE = "warehouse"
    OUTLET = "outlet"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    type = db.Column(db.String(20), nullable=False, default=WAREHOUSE)
    is_active = db.Column(db.Boolean, default=True)


class ItemGroup(db.Model):
    """Item Group master (e.g. ERPNext's mandatory 'Item Group' field) —
    lets items be classified under a controlled, per-company list rather
    than free text, and used for grouping on reports."""

    __tablename__ = "item_groups"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    is_active = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint("company_id", "name", name="uq_item_group_company_name"),
    )


class Item(db.Model):
    __tablename__ = "items"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    unit = db.Column(db.String(20), default="pcs")
    category = db.Column(db.String(80))  # legacy free-text category, kept for old data
    item_group_id = db.Column(db.Integer, db.ForeignKey("item_groups.id"), nullable=True)
    barcode = db.Column(db.String(64))
    maintain_stock = db.Column(db.Boolean, nullable=False, default=True, server_default=db.text("true"))
    cost_price = db.Column(db.Numeric(18, 2), default=0)  # last/average cost, base currency
    sale_price = db.Column(db.Numeric(18, 2), default=0)
    reorder_level = db.Column(db.Numeric(18, 2), default=0)
    is_active = db.Column(db.Boolean, default=True)
    is_vatable = db.Column(db.Boolean, nullable=False, default=True)  # some items carry no VAT

    item_group = db.relationship("ItemGroup")

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_item_company_code"),
        db.Index("ix_item_barcode", "company_id", "barcode"),
    )


class Customer(db.Model):
    __tablename__ = "customers"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(50))
    email = db.Column(db.String(150))
    address = db.Column(db.String(250))
    credit_limit = db.Column(db.Numeric(18, 2), default=0)
    opening_balance = db.Column(db.Numeric(18, 2), default=0)  # debit = customer owes us
    opening_balance_side = db.Column(db.String(2), default="dr")
    is_active = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_customer_company_code"),
    )


class Supplier(db.Model):
    __tablename__ = "suppliers"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(50))
    email = db.Column(db.String(150))
    address = db.Column(db.String(250))
    country = db.Column(db.String(80))  # e.g. "China", "Local"
    default_currency = db.Column(db.String(3))
    opening_balance = db.Column(db.Numeric(18, 2), default=0)  # credit = we owe supplier
    opening_balance_side = db.Column(db.String(2), default="cr")
    is_active = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_supplier_company_code"),
    )


class Depositor(db.Model):
    """A party who deposits money with the business (e.g. an investor /
    family member) for safekeeping or working capital — tracked as a
    liability, separate from trade suppliers."""

    __tablename__ = "depositors"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(50))
    notes = db.Column(db.String(250))
    opening_balance = db.Column(db.Numeric(18, 2), default=0)  # credit = we owe depositor
    opening_balance_side = db.Column(db.String(2), default="cr")
    is_active = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_depositor_company_code"),
    )


class Shareholder(db.Model):
    """A shareholder/owner who has invested capital into the business —
    tracked as a sub-ledger of the Owner's Capital / Share Capital equity
    account, the same way customers/suppliers/depositors are tracked
    against their own control accounts."""

    __tablename__ = "shareholders"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(50))
    email = db.Column(db.String(150))
    shares_percent = db.Column(db.Numeric(5, 2))  # optional, e.g. 50.00 for 50%
    notes = db.Column(db.String(250))
    opening_balance = db.Column(db.Numeric(18, 2), default=0)  # credit = capital invested
    opening_balance_side = db.Column(db.String(2), default="cr")
    is_active = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_shareholder_company_code"),
    )
