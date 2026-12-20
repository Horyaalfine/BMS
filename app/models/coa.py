from app.extensions import db

ASSET = "asset"
LIABILITY = "liability"
EQUITY = "equity"
INCOME = "income"
EXPENSE = "expense"

ACCOUNT_TYPES = [ASSET, LIABILITY, EQUITY, INCOME, EXPENSE]
DEBIT_NATURE = {ASSET, EXPENSE}
CREDIT_NATURE = {LIABILITY, EQUITY, INCOME}

# control_type marks accounts that are auto-managed subledger control accounts
CONTROL_CUSTOMER = "customer"
CONTROL_SUPPLIER = "supplier"
CONTROL_DEPOSITOR = "depositor"
CONTROL_SHAREHOLDER = "shareholder"
CONTROL_BANK = "bank"
CONTROL_CASH = "cash"
CONTROL_STOCK = "stock"


class Account(db.Model):
    """Chart of Accounts entry."""

    __tablename__ = "accounts"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    # The Chart of Accounts is per-subsidiary (each legal entity has its
    # own books), matching the reference ERP. company_id is kept too, for
    # tenant-wide queries and indexing, but code uniqueness and lookups
    # are scoped by subsidiary_id. Nullable only until the backfill
    # migration sets it on every existing row.
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=True)
    code = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    type = db.Column(db.String(20), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=True)
    is_group = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text("false"))
    control_type = db.Column(db.String(20), nullable=True)  # customer/supplier/depositor/bank/cash/stock
    currency_code = db.Column(db.String(3), nullable=True)  # if set, account is a foreign-currency account
    is_system = db.Column(db.Boolean, default=False)  # protected default accounts, not deletable
    is_active = db.Column(db.Boolean, default=True)
    opening_balance = db.Column(db.Numeric(18, 2), default=0)
    opening_balance_side = db.Column(db.String(2), default="dr")  # 'dr' or 'cr'

    children = db.relationship(
        "Account", backref=db.backref("parent", remote_side=[id]), lazy="dynamic"
    )

    __table_args__ = (
        # Scoped by subsidiary, not company: two subsidiaries of the same
        # tenant are expected to reuse the same account codes (they're
        # normally cloned from the same chart-of-accounts template), so
        # code only needs to be unique within one subsidiary's own books.
        db.UniqueConstraint("subsidiary_id", "code", name="uq_account_subsidiary_code"),
    )

    def __repr__(self):
        return f"<Account {self.code} {self.name}>"

    @property
    def normal_balance_is_debit(self):
        return self.type in DEBIT_NATURE


def default_chart_of_accounts():
    """Returns a list of (code, name, type, control_type) tuples used to
    seed a brand-new company's Chart of Accounts."""
    return [
        # Assets
        ("1000", "Cash in Hand", ASSET, CONTROL_CASH),
        ("1010", "Bank Account", ASSET, CONTROL_BANK),
        ("1100", "Trade Debtors (Customers)", ASSET, CONTROL_CUSTOMER),
        ("1200", "Stock in Hand", ASSET, CONTROL_STOCK),
        ("1300", "VAT Input / Recoverable", ASSET, None),
        ("1400", "Prepayments", ASSET, None),
        ("1900", "Fixed Assets", ASSET, None),
        # Liabilities
        ("2000", "Trade Creditors (Suppliers)", LIABILITY, CONTROL_SUPPLIER),
        ("2100", "Amaano (Customer Deposits)", LIABILITY, CONTROL_DEPOSITOR),
        ("2200", "VAT Output / Payable", LIABILITY, None),
        ("2300", "Accruals", LIABILITY, None),
        # Equity
        ("3000", "Owner's Capital / Share Capital", EQUITY, CONTROL_SHAREHOLDER),
        ("3050", "Opening Balance Equity", EQUITY, None),
        ("3100", "Retained Earnings", EQUITY, None),
        ("3200", "Drawings", EQUITY, None),
        # Income
        ("4000", "Sales Revenue", INCOME, None),
        # Contra-revenue: carries a debit balance (reduces net income), kept
        # separate from Sales Revenue so the gross sale and any document
        # discount both stay visible in the ledger rather than being netted
        # together. Shown as a deduction within Income on reports.
        ("4100", "Sales Discounts Allowed", INCOME, None),
        ("4900", "Other Income", INCOME, None),
        # Expenses
        ("5000", "Cost of Goods Sold", EXPENSE, None),
        ("5050", "Non-Stock Purchases (Direct Expense)", EXPENSE, None),
        ("5100", "Purchase Carriage / Transport", EXPENSE, None),
        ("5200", "Rent", EXPENSE, None),
        ("5300", "Salaries & Wages", EXPENSE, None),
        ("5400", "Utilities", EXPENSE, None),
        ("5500", "Bank Charges", EXPENSE, None),
        ("5600", "General & Admin Expenses", EXPENSE, None),
        ("5900", "Foreign Exchange Gain/Loss", EXPENSE, None),
        ("5950", "Stock Adjustment / Variance", EXPENSE, None),
    ]
