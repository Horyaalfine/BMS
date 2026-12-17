from datetime import datetime
from app.extensions import db
from app.models.sales import POSTED, CANCELLED  # noqa: F401 (re-exported for blueprints)


class SalesReturn(db.Model):
    """Credit note: goods returned by a customer."""

    __tablename__ = "sales_returns"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    sales_invoice_id = db.Column(db.Integer, db.ForeignKey("sales_invoices.id"), nullable=True)
    location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=False)  # stock returns here
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    fx_rate = db.Column(db.Numeric(18, 6), nullable=False, default=1)
    subtotal = db.Column(db.Numeric(18, 2), default=0)
    vat_amount = db.Column(db.Numeric(18, 2), default=0)
    total = db.Column(db.Numeric(18, 2), default=0)
    status = db.Column(db.String(20), default=POSTED)
    narration = db.Column(db.String(250))
    amended_from_id = db.Column(db.Integer, db.ForeignKey("sales_returns.id"), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)

    customer = db.relationship("Customer")
    location = db.relationship("StockLocation")
    original_invoice = db.relationship("SalesInvoice")
    lines = db.relationship("SalesReturnLine", backref="credit_note", cascade="all, delete-orphan")
    amended_from = db.relationship("SalesReturn", remote_side=[id], foreign_keys=[amended_from_id])

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_sr_company_number"),
    )

    @property
    def amended_to(self):
        return SalesReturn.query.filter_by(amended_from_id=self.id).first()


class SalesReturnLine(db.Model):
    __tablename__ = "sales_return_lines"

    id = db.Column(db.Integer, primary_key=True)
    return_id = db.Column(db.Integer, db.ForeignKey("sales_returns.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    unit_price = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    unit_cost = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    vat_rate = db.Column(db.Numeric(5, 2), default=0)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)

    item = db.relationship("Item")


class PurchaseReturn(db.Model):
    """Debit note: goods returned to a supplier."""

    __tablename__ = "purchase_returns"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"), nullable=False)
    purchase_invoice_id = db.Column(db.Integer, db.ForeignKey("purchase_invoices.id"), nullable=True)
    location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=False)  # stock leaves from here
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    fx_rate = db.Column(db.Numeric(18, 6), nullable=False, default=1)
    subtotal = db.Column(db.Numeric(18, 2), default=0)
    vat_amount = db.Column(db.Numeric(18, 2), default=0)
    total = db.Column(db.Numeric(18, 2), default=0)
    status = db.Column(db.String(20), default=POSTED)
    narration = db.Column(db.String(250))
    amended_from_id = db.Column(db.Integer, db.ForeignKey("purchase_returns.id"), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)

    supplier = db.relationship("Supplier")
    location = db.relationship("StockLocation")
    original_invoice = db.relationship("PurchaseInvoice")
    lines = db.relationship("PurchaseReturnLine", backref="debit_note", cascade="all, delete-orphan")
    amended_from = db.relationship("PurchaseReturn", remote_side=[id], foreign_keys=[amended_from_id])

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_pr_company_number"),
    )

    @property
    def amended_to(self):
        return PurchaseReturn.query.filter_by(amended_from_id=self.id).first()


class PurchaseReturnLine(db.Model):
    __tablename__ = "purchase_return_lines"

    id = db.Column(db.Integer, primary_key=True)
    return_id = db.Column(db.Integer, db.ForeignKey("purchase_returns.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    unit_cost = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    vat_rate = db.Column(db.Numeric(5, 2), default=0)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)

    item = db.relationship("Item")
