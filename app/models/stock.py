from datetime import datetime
from app.extensions import db

IN = "in"
OUT = "out"

RECEIPT = "purchase_receipt"
SALE = "sale"
TRANSFER_OUT = "transfer_out"
TRANSFER_IN = "transfer_in"
OPENING = "opening"
ADJUSTMENT = "adjustment"


class StockLedgerEntry(db.Model):
    """Append-only item movement ledger; running balance kept per
    (company, item, location)."""

    __tablename__ = "stock_ledger_entries"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    direction = db.Column(db.String(3), nullable=False)  # in/out
    txn_type = db.Column(db.String(30), nullable=False)
    source_id = db.Column(db.Integer)
    qty = db.Column(db.Numeric(18, 3), nullable=False)
    unit_cost = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    value = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    balance_qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)
    balance_value = db.Column(db.Numeric(18, 2), nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    item = db.relationship("Item")
    location = db.relationship("StockLocation")

    __table_args__ = (
        db.Index("ix_sle_company_item_loc", "company_id", "item_id", "location_id"),
    )


class StockTransfer(db.Model):
    """Transfer between two locations, e.g. warehouse -> outlet."""

    __tablename__ = "stock_transfers"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    from_location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=False)
    to_location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=False)
    narration = db.Column(db.String(250))
    status = db.Column(db.String(20), default="draft")
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    from_location = db.relationship("StockLocation", foreign_keys=[from_location_id])
    to_location = db.relationship("StockLocation", foreign_keys=[to_location_id])
    lines = db.relationship("StockTransferLine", backref="transfer", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_transfer_company_number"),
    )


class StockTransferLine(db.Model):
    __tablename__ = "stock_transfer_lines"

    id = db.Column(db.Integer, primary_key=True)
    transfer_id = db.Column(db.Integer, db.ForeignKey("stock_transfers.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False)

    item = db.relationship("Item")
