from datetime import datetime
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

from app.extensions import db


class Company(db.Model):
    """A tenant: one business using the system."""

    __tablename__ = "companies"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    slug = db.Column(db.String(50), unique=True, nullable=False)
    base_currency = db.Column(db.String(3), nullable=False, default="GBP")
    address = db.Column(db.String(250))
    phone = db.Column(db.String(50))
    # Business profile
    address_line1 = db.Column(db.String(150))
    address_line2 = db.Column(db.String(150))
    address_line3 = db.Column(db.String(150))
    country = db.Column(db.String(80))
    email = db.Column(db.String(150))
    website = db.Column(db.String(150))
    # Financial year start month: 1 = January ... 12 = December
    financial_year_start_month = db.Column(db.Integer, nullable=False, default=1)
    # Default VAT/sales-tax rate (%), set at registration and editable later.
    # Pre-fills the VAT% field on new transaction lines across the system.
    vat_rate = db.Column(db.Numeric(5, 2), nullable=False, default=0)
    is_setup_complete = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    users = db.relationship("User", backref="company", lazy="dynamic")

    def __repr__(self):
        return f"<Company {self.name}>"


ROLE_ADMIN = "admin"
ROLE_ACCOUNTS = "accounts"
ROLE_SALES = "sales"
ROLE_WAREHOUSE = "warehouse"

ROLES = [ROLE_ADMIN, ROLE_ACCOUNTS, ROLE_SALES, ROLE_WAREHOUSE]


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default=ROLE_ADMIN)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint("company_id", "email", name="uq_user_company_email"),
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def get_id(self):
        # encode company id alongside user id so Flask-Login session carries tenant
        return f"{self.id}"

    @property
    def is_admin(self):
        return self.role == ROLE_ADMIN
