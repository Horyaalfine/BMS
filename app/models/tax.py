from datetime import datetime
from decimal import Decimal
from app.extensions import db

SALES = "sales"
PURCHASE = "purchase"


class TaxTemplate(db.Model):
    """A named, reusable tax definition -- e.g. "Standard Rate (20%)",
    "Zero Rated", "Exempt", "Reverse Charge EU" -- selected at document
    header level and used to default every line's own tax (lines may
    still pick a different template for a mixed-tax document, e.g. an
    export invoice with both zero-rated and standard-rated items).

    Like Item/Customer/Supplier, this is a company-level shared master,
    not a subsidiary-level one: the same named templates are available
    to every subsidiary. What differs per subsidiary is which GL account
    each component's rate posts to -- see TaxTemplateComponent.account_code.

    `direction` separates sales (output tax, e.g. VAT Output/Payable, a
    liability) from purchase (input tax, e.g. VAT Input/Recoverable, an
    asset) use of the same named rate, since the two post to different
    control accounts and appear on different boxes of a VAT return --
    matching the reference ERP's separate Sales/Purchase Taxes Template
    doctypes, without duplicating the component model."""

    __tablename__ = "tax_templates"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    direction = db.Column(db.String(10), nullable=False)  # SALES or PURCHASE
    is_default = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text("false"))
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.text("true"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    components = db.relationship(
        "TaxTemplateComponent", backref="template", cascade="all, delete-orphan",
        order_by="TaxTemplateComponent.sequence",
    )

    __table_args__ = (
        db.UniqueConstraint("company_id", "direction", "name", name="uq_taxtemplate_company_direction_name"),
    )

    @property
    def total_rate(self):
        return sum((c.rate for c in self.components), Decimal("0"))

    def __repr__(self):
        return f"<TaxTemplate {self.name} ({self.direction})>"


class TaxTemplateComponent(db.Model):
    """One rate within a TaxTemplate -- almost always just one ("VAT"),
    but a template can hold several (e.g. "VAT" + "Municipality Duty")
    so each is tracked and posted to its own account rather than pooled
    into one number.

    account_code is a Chart of Accounts code (e.g. "2200"), not an
    Account row id: the template is shared across subsidiaries, each of
    which has its own Account rows (even for the "same" code, cloned per
    subsidiary -- see Subsidiary hierarchy), so the actual Account to
    post to is resolved by this code within the active subsidiary at
    posting time, the same way the old hardcoded code="2200"/"1300"
    lookups already worked."""

    __tablename__ = "tax_template_components"

    id = db.Column(db.Integer, primary_key=True)
    template_id = db.Column(db.Integer, db.ForeignKey("tax_templates.id"), nullable=False)
    name = db.Column(db.String(50), nullable=False)
    rate = db.Column(db.Numeric(5, 2), nullable=False, default=0)
    account_code = db.Column(db.String(20), nullable=False)
    sequence = db.Column(db.Integer, nullable=False, default=1)
