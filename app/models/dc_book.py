from datetime import datetime
from app.extensions import db

DC_OPEN = "open"
DC_INVOICED = "invoiced"
DC_RETURNED = "returned"


class DeliveryChallan(db.Model):
    """Delivery Challan (DC): goods physically delivered to a customer
    (e.g. on approval, inter-branch, samples) without an invoice yet.
    Moves stock out with no GL impact; can later be marked invoiced
    (billed separately) or returned (stock comes back)."""

    __tablename__ = "delivery_challans"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=False)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    location_id = db.Column(db.Integer, db.ForeignKey("stock_locations.id"), nullable=False)
    status = db.Column(db.String(20), default=DC_OPEN)
    narration = db.Column(db.String(250))
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    customer = db.relationship("Customer")
    location = db.relationship("StockLocation")
    lines = db.relationship("DeliveryChallanLine", backref="challan", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("company_id", "number", name="uq_dc_company_number"),
    )


class DeliveryChallanLine(db.Model):
    __tablename__ = "delivery_challan_lines"

    id = db.Column(db.Integer, primary_key=True)
    challan_id = db.Column(db.Integer, db.ForeignKey("delivery_challans.id"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Numeric(18, 3), nullable=False, default=0)

    item = db.relationship("Item")
