from datetime import datetime
from app.extensions import db

OPEN = "open"
CONVERTED = "converted"
CANCELLED = "cancelled"


class Quotation(db.Model):
    __tablename__ = "quotations"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    valid_until = db.Column(db.Date, nullable=True)
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    subtotal = db.Column(db.Numeric(18, 2), default=0)
    vat_amount = db.Column(db.Numeric(18, 2), default=0)
    total = db.Column(db.Numeric(18, 2), default=0)
    status = db.Column(db.String(20), default=OPEN)
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    customer = db.relationship("Customer")
    lines = db.relationship("QuotationLine", backref="quotation", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_quote_company_number"),
    )


class QuotationLine(db.Model):
    __tablename__ = "quotation_lines"

    id = db.Column(db.Integer, primary_key=True)
    quotation_id = db.Column(db.Integer, db.ForeignKey("quotations.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    unit_price = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    vat_rate = db.Column(db.Numeric(5, 2), default=0)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)

    item = db.relationship("Item")


class SalesOrder(db.Model):
    __tablename__ = "sales_orders"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    quotation_id = db.Column(db.Integer, db.ForeignKey("quotations.id"), nullable=True)
    delivery_date = db.Column(db.Date, nullable=True)
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    sales_person_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    customer_po = db.Column(db.String(60))  # the customer's own purchase-order number, if they gave one
    ref_no = db.Column(db.String(60))  # free-text reference (delivery note, project code, etc.)
    subtotal = db.Column(db.Numeric(18, 2), default=0)
    vat_amount = db.Column(db.Numeric(18, 2), default=0)
    total = db.Column(db.Numeric(18, 2), default=0)
    status = db.Column(db.String(20), default=OPEN)  # open / converted (invoiced) / cancelled
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    sales_invoice_id = db.Column(db.Integer, db.ForeignKey("sales_invoices.id"), nullable=True)

    customer = db.relationship("Customer")
    quotation = db.relationship("Quotation")
    sales_person = db.relationship("User", foreign_keys=[sales_person_id])
    lines = db.relationship("SalesOrderLine", backref="order", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_so_company_number"),
    )


class SalesOrderLine(db.Model):
    __tablename__ = "sales_order_lines"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("sales_orders.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    unit_price = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    vat_rate = db.Column(db.Numeric(5, 2), default=0)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)

    item = db.relationship("Item")


class ProformaInvoice(db.Model):
    """A document sent to a customer ahead of the real sale (for an
    advance payment, customs purposes, or simply to confirm terms before
    committing stock). Non-GL and does not move stock; converts directly
    into a posted Sales Invoice when the customer confirms."""

    __tablename__ = "proforma_invoices"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    valid_until = db.Column(db.Date, nullable=True)
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    subtotal = db.Column(db.Numeric(18, 2), default=0)
    vat_amount = db.Column(db.Numeric(18, 2), default=0)
    total = db.Column(db.Numeric(18, 2), default=0)
    status = db.Column(db.String(20), default=OPEN)  # open / converted (invoiced) / cancelled
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    sales_invoice_id = db.Column(db.Integer, db.ForeignKey("sales_invoices.id"), nullable=True)

    customer = db.relationship("Customer")
    lines = db.relationship("ProformaInvoiceLine", backref="proforma", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_proforma_company_number"),
    )


class ProformaInvoiceLine(db.Model):
    __tablename__ = "proforma_invoice_lines"

    id = db.Column(db.Integer, primary_key=True)
    proforma_id = db.Column(db.Integer, db.ForeignKey("proforma_invoices.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    unit_price = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    vat_rate = db.Column(db.Numeric(5, 2), default=0)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)

    item = db.relationship("Item")


class PurchaseOrder(db.Model):
    """A document issued to a supplier confirming an order before the
    goods are received. Non-GL and does not move stock; converts into a
    posted Purchase Invoice once the goods actually arrive."""

    __tablename__ = "purchase_orders"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"), nullable=False)
    expected_date = db.Column(db.Date, nullable=True)
    currency_code = db.Column(db.String(3), nullable=False, default="GBP")
    subtotal = db.Column(db.Numeric(18, 2), default=0)
    vat_amount = db.Column(db.Numeric(18, 2), default=0)
    total = db.Column(db.Numeric(18, 2), default=0)
    status = db.Column(db.String(20), default=OPEN)  # open / converted (received) / cancelled
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    purchase_invoice_id = db.Column(db.Integer, db.ForeignKey("purchase_invoices.id"), nullable=True)

    supplier = db.relationship("Supplier")
    lines = db.relationship("PurchaseOrderLine", backref="purchase_order", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_po_company_number"),
    )


class PurchaseOrderLine(db.Model):
    __tablename__ = "purchase_order_lines"

    id = db.Column(db.Integer, primary_key=True)
    purchase_order_id = db.Column(db.Integer, db.ForeignKey("purchase_orders.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    unit_cost = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    vat_rate = db.Column(db.Numeric(5, 2), default=0)
    tax_template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=True)
    amount = db.Column(db.Numeric(18, 2), nullable=False, default=0)

    item = db.relationship("Item")
