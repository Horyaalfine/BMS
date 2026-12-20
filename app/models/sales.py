from datetime import datetime, timedelta
from app.extensions import db

DRAFT = "draft"
POSTED = "posted"
CANCELLED = "cancelled"


class SalesInvoice(db.Model):
    __tablename__ = "sales_invoices"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=True)
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    fx_rate = db.Column(db.Numeric(18, 6), nullable=False, default=1)
    is_credit = db.Column(db.Boolean, default=False)  # on invoice (true) vs cash sale (false)
    payment_terms_days = db.Column(db.Integer, nullable=False, default=0, server_default=db.text("0"))
    sales_person_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    customer_po = db.Column(db.String(60))  # the customer's own purchase-order number, if they gave one
    ref_no = db.Column(db.String(60))  # free-text reference (delivery note, project code, etc.)
    subtotal = db.Column(db.Numeric(18, 2), default=0)
    vat_amount = db.Column(db.Numeric(18, 2), default=0)
    # Document-level discount, applied after VAT: Grand Total = (Subtotal +
    # VAT) - Discount, where Discount = discount_percent% of (Subtotal +
    # VAT). Posted to the "Sales Discounts Allowed" contra-revenue account
    # (code 4100) rather than netted off Sales Revenue, so the gross sale
    # and the discount both stay visible in the ledger.
    discount_percent = db.Column(db.Numeric(5, 2), nullable=False, default=0, server_default="0")
    discount_amount = db.Column(db.Numeric(18, 2), nullable=False, default=0, server_default="0")
    total = db.Column(db.Numeric(18, 2), default=0)
    status = db.Column(db.String(20), default=DRAFT)
    narration = db.Column(db.String(250))
    amended_from_id = db.Column(db.Integer, db.ForeignKey("sales_invoices.id"), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)

    customer = db.relationship("Customer")
    location = db.relationship("StockLocation")
    subsidiary = db.relationship("Subsidiary")
    sales_person = db.relationship("User", foreign_keys=[sales_person_id])
    lines = db.relationship("SalesInvoiceLine", backref="invoice", cascade="all, delete-orphan")
    amended_from = db.relationship("SalesInvoice", remote_side=[id], foreign_keys=[amended_from_id])

    @property
    def amended_to(self):
        """The newer invoice that amended this one, if it has been
        cancelled and amended — None otherwise."""
        return SalesInvoice.query.filter_by(amended_from_id=self.id).first()

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_si_company_number"),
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


class SalesInvoiceLine(db.Model):
    __tablename__ = "sales_invoice_lines"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("sales_invoices.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    unit_price = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    unit_cost = db.Column(db.Numeric(18, 2), nullable=False, default=0)  # snapshot for COGS posting
    vat_rate = db.Column(db.Numeric(5, 2), default=0)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)  # qty * unit_price

    item = db.relationship("Item")


class Receipt(db.Model):
    """Money received from a customer — against a specific invoice or
    on account."""

    __tablename__ = "receipts"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    deposit_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False)  # bank/cash
    invoice_id = db.Column(db.Integer, db.ForeignKey("sales_invoices.id"), nullable=True)
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    fx_rate = db.Column(db.Numeric(18, 6), nullable=False, default=1)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    narration = db.Column(db.String(250))
    status = db.Column(db.String(20), default=POSTED)
    amended_from_id = db.Column(db.Integer, db.ForeignKey("receipts.id"), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    journal_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"), nullable=True)

    customer = db.relationship("Customer")
    deposit_account = db.relationship("Account")
    invoice = db.relationship("SalesInvoice")
    amended_from = db.relationship("Receipt", remote_side=[id], foreign_keys=[amended_from_id])

    @property
    def amended_to(self):
        return Receipt.query.filter_by(amended_from_id=self.id).first()

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_receipt_company_number"),
    )
