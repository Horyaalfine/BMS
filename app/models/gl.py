from datetime import datetime
from app.extensions import db

DR = "dr"
CR = "cr"


class JournalEntry(db.Model):
    """One balanced batch of postings. Created either directly (manual
    Journal Entry transaction) or automatically by a source transaction
    (Sales Invoice, Purchase Invoice, Receipt, Expense, Fund Transfer)."""

    __tablename__ = "journal_entries"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    source_type = db.Column(db.String(30), nullable=False)  # sales_invoice, purchase_invoice, receipt, expense, fund_transfer, manual, opening
    source_id = db.Column(db.Integer, nullable=True)
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_reversed = db.Column(db.Boolean, default=False)

    lines = db.relationship(
        "JournalLine", backref="entry", cascade="all, delete-orphan", lazy="joined"
    )

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_je_company_number"),
        db.Index("ix_je_company_source", "company_id", "source_type", "source_id"),
    )

    def total_debit(self):
        return sum(l.base_amount for l in self.lines if l.side == DR)

    def total_credit(self):
        return sum(l.base_amount for l in self.lines if l.side == CR)


class JournalLine(db.Model):
    __tablename__ = "journal_lines"

    id = db.Column(db.Integer, primary_key=True)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=False)
    account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False)
    side = db.Column(db.String(2), nullable=False)  # 'dr' or 'cr'
    currency_code = db.Column(db.String(3), nullable=False)
    fx_rate = db.Column(db.Numeric(18, 6), nullable=False, default=1)
    amount = db.Column(db.Numeric(18, 2), nullable=False)       # in currency_code
    base_amount = db.Column(db.Numeric(18, 2), nullable=False)  # amount * fx_rate, in company base currency
    partner_type = db.Column(db.String(20), nullable=True)   # customer/supplier/depositor
    partner_id = db.Column(db.Integer, nullable=True)
    memo = db.Column(db.String(250))

    account = db.relationship("Account")

    def __repr__(self):
        return f"<JournalLine {self.side} {self.base_amount} acct={self.account_id}>"
