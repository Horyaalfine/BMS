from datetime import datetime, timedelta
from app.extensions import db
from app.models.sales import DRAFT, POSTED, CANCELLED  # noqa: F401 (re-exported for blueprints)

PURCHASE_TYPE_LOCAL = "local"
PURCHASE_TYPE_IMPORT = "import"


class PurchaseInvoice(db.Model):
    __tablename__ = "purchase_invoices"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    number = db.Column(db.String(30), nullable=False)
    supplier_ref = db.Column(db.String(60))  # supplier's own invoice/bill number
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"), nullable=False)
    location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=True)  # goods-in warehouse/branch
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    fx_rate = db.Column(db.Numeric(18, 6), nullable=False, default=1)
    purchase_type = db.Column(db.String(10), nullable=False, default=PURCHASE_TYPE_LOCAL, server_default=PURCHASE_TYPE_LOCAL)
    payment_terms_days = db.Column(db.Integer, nullable=False, default=0, server_default=db.text("0"))
    subtotal = db.Column(db.Numeric(18, 2), default=0)
    vat_amount = db.Column(db.Numeric(18, 2), default=0)
    transport_amount = db.Column(db.Numeric(18, 2), default=0)  # freight / carriage, added to landed cost
    other_charges = db.Column(db.Numeric(18, 2), default=0)
    total = db.Column(db.Numeric(18, 2), default=0)
    status = db.Column(db.String(20), default=DRAFT)
    narration = db.Column(db.String(250))
    amended_from_id = db.Column(db.Integer, db.ForeignKey("purchase_invoices.id"), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)

    supplier = db.relationship("Supplier")
    location = db.relationship("StockLocation")
    lines = db.relationship("PurchaseInvoiceLine", backref="invoice", cascade="all, delete-orphan")
    amended_from = db.relationship("PurchaseInvoice", remote_side=[id], foreign_keys=[amended_from_id])

    @property
    def amended_to(self):
        """The newer invoice that amended this one, if it has been
        cancelled and amended — None otherwise."""
        return PurchaseInvoice.query.filter_by(amended_from_id=self.id).first()

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_pi_company_number"),
    )

    @property
    def due_date(self):
        """Payment due date = invoice date + payment terms (0 = due on
        the invoice date itself, i.e. "due on receipt")."""
        return self.date + timedelta(days=self.payment_terms_days or 0)

    @property
    def days_overdue(self):
        """Positive = overdue by this many days; 0 or negative = not yet due."""
        return (datetime.utcnow().date() - self.due_date).days


class PurchaseInvoiceLine(db.Model):
    __tablename__ = "purchase_invoice_lines"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("purchase_invoices.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    unit_cost = db.Column(db.Numeric(18, 2), nullable=False, default=0)  # excl. VAT, before apportioned transport
    vat_rate = db.Column(db.Numeric(5, 2), default=0)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)  # qty * unit_cost
    landed_unit_cost = db.Column(db.Numeric(18, 2), default=0)  # after apportioning transport/other charges
    # Per-line Accepted/Target Warehouse -- a single PO/Invoice can receive
    # different items into different warehouses. Blank means "use the
    # invoice header's own Branch/Location", so every pre-existing line
    # (and every caller that doesn't set this) behaves exactly as before.
    location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=True)

    item = db.relationship("Item")
    location = db.relationship("StockLocation")


class Payment(db.Model):
    """Money paid to a supplier — against a specific purchase invoice or
    on account."""

    __tablename__ = "payments"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"), nullable=False)
    paid_from_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False)  # bank/cash
    invoice_id = db.Column(db.Integer, db.ForeignKey("purchase_invoices.id"), nullable=True)
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    fx_rate = db.Column(db.Numeric(18, 6), nullable=False, default=1)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    narration = db.Column(db.String(250))
    status = db.Column(db.String(20), default=POSTED)
    amended_from_id = db.Column(db.Integer, db.ForeignKey("payments.id"), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)

    supplier = db.relationship("Supplier")
    paid_from_account = db.relationship("Account")
    invoice = db.relationship("PurchaseInvoice")
    amended_from = db.relationship("Payment", remote_side=[id], foreign_keys=[amended_from_id])

    @property
    def amended_to(self):
        return Payment.query.filter_by(amended_from_id=self.id).first()

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_payment_company_number"),
    )
