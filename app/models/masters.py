from datetime import datetime
from app.extensions import db


class Currency(db.Model):
    __tablename__ = "currencies"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(3), nullable=False)  # GBP, USD, CNY
    name = db.Column(db.String(50), nullable=False)
    is_base = db.Column(db.Boolean, default=False)

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_currency_company_code"),
    )


class ExchangeRate(db.Model):
    """Rate to convert 1 unit of `currency_code` into the company's base currency."""

    __tablename__ = "exchange_rates"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    currency_code = db.Column(db.String(3), nullable=False)
    rate_to_base = db.Column(db.Numeric(18, 6), nullable=False)
    as_of_date = db.Column(db.Date, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.Index("ix_fx_company_ccy_date", "company_id", "currency_code", "as_of_date"),
    )


class StockLocation(db.Model):
    __tablename__ = "stock_locations"

    WAREHOUSE = "warehouse"
    OUTLET = "outlet"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    # Each warehouse/outlet belongs to exactly one subsidiary -- its stock
    # and the GL stock postings it drives belong to that subsidiary's own
    # books. Nullable only until the backfill migration sets it.
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=True)
    name = db.Column(db.String(100), nullable=False)
    type = db.Column(db.String(20), nullable=False, default=WAREHOUSE)
    is_active = db.Column(db.Boolean, default=True)


class ItemGroup(db.Model):
    """Item Group master (e.g. ERPNext's mandatory 'Item Group' field) —
    lets items be classified under a controlled, per-company list rather
    than free text, and used for grouping on reports."""

    __tablename__ = "item_groups"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    is_active = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint("company_id", "name", name="uq_item_group_company_name"),
    )


class ItemAttribute(db.Model):
    """Item Attribute master (e.g. 'Colour', 'Size') — the set of
    attributes a template item can vary by, as in ERPNext's Item Attribute
    list used by 'Create Variant'."""

    __tablename__ = "item_attributes"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    name = db.Column(db.String(60), nullable=False)

    values = db.relationship(
        "ItemAttributeValue", backref="attribute", cascade="all, delete-orphan",
        order_by="ItemAttributeValue.value",
    )

    __table_args__ = (
        db.UniqueConstraint("company_id", "name", name="uq_item_attribute_company_name"),
    )


class ItemAttributeValue(db.Model):
    """One allowed value of an Item Attribute, e.g. 'Red' under 'Colour'."""

    __tablename__ = "item_attribute_values"

    id = db.Column(db.Integer, primary_key=True)
    attribute_id = db.Column(db.Integer, db.ForeignKey("item_attributes.id"), nullable=False)
    value = db.Column(db.String(60), nullable=False)

    __table_args__ = (
        db.UniqueConstraint("attribute_id", "value", name="uq_item_attribute_value"),
    )


class ItemTemplateAttribute(db.Model):
    """Which attributes a 'has_variants' template item varies by. One row
    per attribute the template uses (e.g. a T-shirt template using Colour
    and Size); variants of that template each pick one value per attribute."""

    __tablename__ = "item_template_attributes"

    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)  # the template item
    attribute_id = db.Column(db.Integer, db.ForeignKey("item_attributes.id"), nullable=False)

    attribute = db.relationship("ItemAttribute")

    __table_args__ = (
        db.UniqueConstraint("item_id", "attribute_id", name="uq_item_template_attribute"),
    )


class ItemVariantAttribute(db.Model):
    """The specific attribute=value combination that defines one variant
    item, e.g. this variant's Colour=Red, Size=Medium."""

    __tablename__ = "item_variant_attributes"

    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)  # the variant item
    attribute_id = db.Column(db.Integer, db.ForeignKey("item_attributes.id"), nullable=False)
    value_id = db.Column(db.Integer, db.ForeignKey("item_attribute_values.id"), nullable=False)

    attribute = db.relationship("ItemAttribute")
    value = db.relationship("ItemAttributeValue")

    __table_args__ = (
        db.UniqueConstraint("item_id", "attribute_id", name="uq_item_variant_attribute"),
    )


class Item(db.Model):
    __tablename__ = "items"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    unit = db.Column(db.String(20), default="pcs")
    category = db.Column(db.String(80))  # legacy free-text category, kept for old data
    item_group_id = db.Column(db.Integer, db.ForeignKey("item_groups.id"), nullable=True)
    barcode = db.Column(db.String(64))
    maintain_stock = db.Column(db.Boolean, nullable=False, default=True, server_default=db.text("true"))
    has_variants = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text("false"))
    variant_of_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=True)
    cost_price = db.Column(db.Numeric(18, 2), default=0)  # last/average cost, base currency
    sale_price = db.Column(db.Numeric(18, 2), default=0)
    reorder_level = db.Column(db.Numeric(18, 2), default=0)
    is_active = db.Column(db.Boolean, default=True)
    is_vatable = db.Column(db.Boolean, nullable=False, default=True)  # some items carry no VAT

    item_group = db.relationship("ItemGroup")
    variant_of = db.relationship("Item", remote_side=[id])
    template_attributes = db.relationship(
        "ItemTemplateAttribute", cascade="all, delete-orphan",
        primaryjoin="Item.id == ItemTemplateAttribute.item_id",
    )
    variant_attributes = db.relationship(
        "ItemVariantAttribute", cascade="all, delete-orphan",
        primaryjoin="Item.id == ItemVariantAttribute.item_id",
    )

    barcodes = db.relationship("ItemBarcode", backref="item", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_item_company_code"),
        db.Index("ix_item_barcode", "company_id", "barcode"),
    )

    @property
    def all_barcodes(self):
        """Every barcode that should scan to this item: the original single
        `barcode` column (kept as the item's "primary" one, so every
        existing page that reads/edits it keeps working unchanged) plus any
        additional ones recorded in ItemBarcode."""
        extra = [b.barcode for b in self.barcodes]
        return ([self.barcode] if self.barcode else []) + extra


class ItemBarcode(db.Model):
    """An additional barcode for an Item, beyond its one primary `barcode`
    column -- some items (different pack sizes, a supplier's own barcode
    alongside the manufacturer's) legitimately scan under more than one
    code. Item.barcode itself is left as the "primary" barcode for
    backward compatibility; this table is purely the extra ones."""

    __tablename__ = "item_barcodes"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    barcode = db.Column(db.String(64), nullable=False)

    __table_args__ = (
        db.UniqueConstraint("company_id", "barcode", name="uq_item_barcode_company_barcode"),
    )


class Customer(db.Model):
    __tablename__ = "customers"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(50))
    email = db.Column(db.String(150))
    address = db.Column(db.String(250))
    credit_limit = db.Column(db.Numeric(18, 2), default=0)
    opening_balance = db.Column(db.Numeric(18, 2), default=0)  # debit = customer owes us
    opening_balance_side = db.Column(db.String(2), default="dr")
    is_active = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_customer_company_code"),
    )


class Supplier(db.Model):
    __tablename__ = "suppliers"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(50))
    email = db.Column(db.String(150))
    address = db.Column(db.String(250))
    country = db.Column(db.String(80))  # e.g. "China", "Local"
    default_currency = db.Column(db.String(3))
    opening_balance = db.Column(db.Numeric(18, 2), default=0)  # credit = we owe supplier
    opening_balance_side = db.Column(db.String(2), default="cr")
    is_active = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_supplier_company_code"),
    )


class Depositor(db.Model):
    """A party who deposits money with the business (e.g. an investor /
    family member) for safekeeping or working capital — tracked as a
    liability, separate from trade suppliers."""

    __tablename__ = "depositors"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(50))
    notes = db.Column(db.String(250))
    opening_balance = db.Column(db.Numeric(18, 2), default=0)  # credit = we owe depositor
    opening_balance_side = db.Column(db.String(2), default="cr")
    is_active = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_depositor_company_code"),
    )


class Shareholder(db.Model):
    """A shareholder/owner who has invested capital into the business —
    tracked as a sub-ledger of the Owner's Capital / Share Capital equity
    account, the same way customers/suppliers/depositors are tracked
    against their own control accounts."""

    __tablename__ = "shareholders"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(50))
    email = db.Column(db.String(150))
    shares_percent = db.Column(db.Numeric(5, 2))  # optional, e.g. 50.00 for 50%
    notes = db.Column(db.String(250))
    opening_balance = db.Column(db.Numeric(18, 2), default=0)  # credit = capital invested
    opening_balance_side = db.Column(db.String(2), default="cr")
    is_active = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_shareholder_company_code"),
    )
