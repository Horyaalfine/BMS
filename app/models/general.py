from datetime import datetime
from app.extensions import db


class ExpenseEntry(db.Model):
    __tablename__ = "expense_entries"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    expense_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False)
    paid_from_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False)
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    fx_rate = db.Column(db.Numeric(18, 6), nullable=False, default=1)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)

    expense_account = db.relationship("Account", foreign_keys=[expense_account_id])
    paid_from_account = db.relationship("Account", foreign_keys=[paid_from_account_id])

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_expense_company_number"),
    )


UNPAID = "unpaid"
PAID = "paid"


class ExpenseInvoice(db.Model):
    """An expense billed on credit terms (a bill to pay later), as
    opposed to ExpenseEntry which is paid immediately from cash/bank."""

    __tablename__ = "expense_invoices"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    due_date = db.Column(db.Date, nullable=True)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"), nullable=True)  # optional payee
    payee_name = db.Column(db.String(150))  # used when there's no supplier record
    expense_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    vat_amount = db.Column(db.Numeric(18, 2), default=0)
    total = db.Column(db.Numeric(18, 2), default=0)
    status = db.Column(db.String(20), default=UNPAID)
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)
    payment_journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)
    paid_from_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=True)
    paid_date = db.Column(db.Date, nullable=True)

    supplier = db.relationship("Supplier")
    expense_account = db.relationship("Account", foreign_keys=[expense_account_id])
    paid_from_account = db.relationship("Account", foreign_keys=[paid_from_account_id])

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_ei_company_number"),
    )


class FundTransfer(db.Model):
    """Movement of money between two own accounts (e.g. cash -> bank,
    bank A -> bank B)."""

    __tablename__ = "fund_transfers"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    from_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False)
    to_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False)
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    fx_rate = db.Column(db.Numeric(18, 6), nullable=False, default=1)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)

    from_account = db.relationship("Account", foreign_keys=[from_account_id])
    to_account = db.relationship("Account", foreign_keys=[to_account_id])

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_ft_company_number"),
    )
