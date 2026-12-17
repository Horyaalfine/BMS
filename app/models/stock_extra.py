from datetime import datetime
from app.extensions import db
from app.models.sales import POSTED, CANCELLED


AMOUNT = "amount"
QTY = "qty"


class LandedCostVoucher(db.Model):
    """Applies additional charges (freight, customs, clearing, commission...)
    that arrive after a purchase invoice was already posted, onto that
    invoice's items — apportioned across its lines by value or by
    quantity, capitalised into stock without changing quantity, and
    booking a payable to whoever each charge is owed to.

    charge_type/amount/paid_from_account_id are kept, nullable, only so
    older vouchers (posted straight from a bank/cash account, one charge
    at a time) still display correctly — new vouchers use the `charges`
    line items below instead, each billed to its own supplier."""

    __tablename__ = "landed_cost_vouchers"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    purchase_invoice_id = db.Column(db.Integer, db.ForeignKey("purchase_invoices.id"), nullable=False)
    distribute_basis = db.Column(db.String(10), nullable=False, default=AMOUNT, server_default=db.text("'amount'"))
    charge_type = db.Column(db.String(80))  # legacy single-charge vouchers only
    amount = db.Column(db.Numeric(18, 2), nullable=True, default=0)  # legacy; total_charges is used going forward
    paid_from_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=True)  # legacy
    total_charges = db.Column(db.Numeric(18, 2), default=0)
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)
    status = db.Column(db.String(20), nullable=False, default=POSTED)
    amended_from_id = db.Column(db.Integer, db.ForeignKey("landed_cost_vouchers.id"), nullable=True)

    purchase_invoice = db.relationship("PurchaseInvoice")
    paid_from_account = db.relationship("Account")
    charges = db.relationship("LandedCostCharge", backref="voucher", cascade="all, delete-orphan")
    allocations = db.relationship("LandedCostAllocation", backref="voucher", cascade="all, delete-orphan")
    amended_from = db.relationship("LandedCostVoucher", remote_side=[id])

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_lcv_company_number"),
    )

    @property
    def amended_to(self):
        return LandedCostVoucher.query.filter_by(amended_from_id=self.id).first()

    @property
    def grand_total(self):
        """Total charges either way — a legacy single-charge voucher or
        one with multiple named charge lines."""
        return self.total_charges if self.charges else (self.amount or 0)


class LandedCostCharge(db.Model):
    """One named charge on a voucher — who it's owed to and how much."""

    __tablename__ = "landed_cost_charges"

    id = db.Column(db.Integer, primary_key=True)
    voucher_id = db.Column(db.Integer, db.ForeignKey("landed_cost_vouchers.id"), nullable=False)
    remarks = db.Column(db.String(120))
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"), nullable=False)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)

    supplier = db.relationship("Supplier")


class LandedCostAllocation(db.Model):
    """Snapshot of how much of one voucher's charges landed on one
    invoice line, kept for audit even though a later voucher can add
    more cost on top of the same line."""

    __tablename__ = "landed_cost_allocations"

    id = db.Column(db.Integer, primary_key=True)
    voucher_id = db.Column(db.Integer, db.ForeignKey("landed_cost_vouchers.id"), nullable=False)
    invoice_line_id = db.Column(db.Integer, db.ForeignKey("purchase_invoice_lines.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    original_amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)  # qty * unit_cost, the basis
    allocated_charge = db.Column(db.Numeric(18, 2), nullable=False, default=0)  # this line's share of this voucher
    additional_unit_cost = db.Column(db.Numeric(18, 2), nullable=False, default=0)  # allocated_charge / qty
    new_landed_unit_cost = db.Column(db.Numeric(18, 2), nullable=False, default=0)  # cumulative, after this voucher

    invoice_line = db.relationship("PurchaseInvoiceLine")
    item = db.relationship("Item")


class StockReconciliation(db.Model):
    """Physical stock count vs. system quantity; posts the value
    difference to the Stock Adjustment / Variance account."""

    __tablename__ = "stock_reconciliations"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=False)
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)
    status = db.Column(db.String(20), nullable=False, default=POSTED)
    amended_from_id = db.Column(db.Integer, db.ForeignKey("stock_reconciliations.id"), nullable=True)

    location = db.relationship("StockLocation")
    lines = db.relationship("StockReconciliationLine", backref="reconciliation", cascade="all, delete-orphan")
    amended_from = db.relationship("StockReconciliation", remote_side=[id])

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_recon_company_number"),
    )

    @property
    def amended_to(self):
        return StockReconciliation.query.filter_by(amended_from_id=self.id).first()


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
