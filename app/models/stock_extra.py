from datetime import datetime
from app.extensions import db


class LandedCostVoucher(db.Model):
    """Applies additional cost (customs, clearing, etc.) to goods already
    received under a purchase invoice, apportioned across its lines by
    value and capitalised into stock without changing quantity."""

    __tablename__ = "landed_cost_vouchers"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    purchase_invoice_id = db.Column(db.Integer, db.ForeignKey("purchase_invoices.id"), nullable=False)
    charge_type = db.Column(db.String(80))  # e.g. Customs duty, Clearing agent fee
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    paid_from_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False)
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)

    purchase_invoice = db.relationship("PurchaseInvoice")
    paid_from_account = db.relationship("Account")

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_lcv_company_number"),
    )


class StockReconciliation(db.Model):
    """Physical stock count vs. system quantity; posts the value
    difference to the Stock Adjustment / Variance account."""

    __tablename__ = "stock_reconciliations"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=False)
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)

    location = db.relationship("StockLocation")
    lines = db.relationship("StockReconciliationLine", backref="reconciliation", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_recon_company_number"),
    )


class StockReconciliationLine(db.Model):
    __tablename__ = "stock_reconciliation_lines"

    id = db.Column(db.Integer, primary_key=True)
    reconciliation_id = db.Column(db.Integer, db.ForeignKey("stock_reconciliations.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    system_qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    counted_qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    unit_cost = db.Column(db.Numeric(18, 2), nullable=False, default=0)  # snapshot used to value the variance
    variance_value = db.Column(db.Numeric(18, 2), nullable=False, default=0)

    item = db.relationship("Item")
