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

    # Subscription/access status, managed from the Platform Admin console
    # (app/blueprints/platform_admin), separate from any one company's own
    # users. "suspended" blocks every user of this company from logging in
    # (see auth.login) until a platform admin reactivates it.
    status = db.Column(db.String(20), nullable=False, default="active", server_default="active")
    # Free-text note for the platform admin's own tracking (plan, renewal
    # date, payment method, etc.) -- manual for now, ahead of any real
    # billing integration.
    subscription_note = db.Column(db.Text, nullable=True)

    users = db.relationship("User", backref="company", lazy="dynamic")

    STATUS_ACTIVE = "active"
    STATUS_SUSPENDED = "suspended"

    @property
    def is_suspended(self):
        return self.status == self.STATUS_SUSPENDED

    def __repr__(self):
        return f"<Company {self.name}>"


class Subsidiary(db.Model):
    """A legal entity / branch within a tenant, with its own Chart of
    Accounts, currency and books -- matching the reference ERP's Company
    doctype, which a tenant (Company, above) can hold a whole tree of.
    Every GL account, warehouse and transaction belongs to exactly one
    Subsidiary; parent_id links it into a hierarchy so a holding entity's
    subsidiaries can be reported on individually or rolled up together.

    is_group marks a non-posting node that exists only to group its
    children in the tree and in consolidated reports (matching ERPNext's
    "Is Group" company flag) -- nothing should be allowed to post
    directly against a group subsidiary.

    Every tenant gets exactly one Subsidiary auto-created alongside it
    (see app/services/bootstrap.py and the backfill migration), so a
    single-branch business sees no change: there's just one subsidiary,
    silently, behind every transaction."""

    __tablename__ = "subsidiaries"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=True)
    name = db.Column(db.String(150), nullable=False)
    code = db.Column(db.String(20), nullable=False)
    base_currency = db.Column(db.String(3), nullable=False, default="GBP")
    address_line1 = db.Column(db.String(150))
    address_line2 = db.Column(db.String(150))
    address_line3 = db.Column(db.String(150))
    country = db.Column(db.String(80))
    phone = db.Column(db.String(50))
    email = db.Column(db.String(150))
    financial_year_start_month = db.Column(db.Integer, nullable=False, default=1)
    vat_rate = db.Column(db.Numeric(5, 2), nullable=False, default=0)
    is_group = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text("false"))
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    children = db.relationship(
        "Subsidiary", backref=db.backref("parent", remote_side=[id]), lazy="dynamic"
    )

    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_subsidiary_company_code"),
    )

    def __repr__(self):
        return f"<Subsidiary {self.code} {self.name}>"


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
    # Which subsidiary this user posts into by default / lands on after
    # login; can be switched for the session (see subsidiary_service).
    # Nullable so existing users fall back to the tenant's root subsidiary.
    default_subsidiary_id = db.Column(db.Integer, db.ForeignKey("subsidiaries.id"), nullable=True)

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


class PlatformAdmin(UserMixin, db.Model):
    """A login that sits above every tenant: not a member of any one
    Company, and never sees a company's accounting data directly. Used
    only for the Platform Admin console (app/blueprints/platform_admin) --
    listing companies and managing their subscription status (active /
    suspended) and notes. Deliberately kept out of Flask-Login's normal
    `current_user` session (see the platform_admin blueprint's own
    session-based auth) so it can never be confused with, or accidentally
    grant access to, a tenant's own User/company data."""

    __tablename__ = "platform_admins"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f"<PlatformAdmin {self.email}>"


class ContactInquiry(db.Model):
    """A submission from the public marketing site's "Get in touch" form --
    a prospective customer, not yet a tenant. Always saved here first, so
    nothing is lost even if outgoing email isn't configured or fails;
    emailing it to the Platform Admin inbox (see app/services/mailer.py)
    is a best-effort extra on top, not the system of record."""

    __tablename__ = "contact_inquiries"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    business_name = db.Column(db.String(150))
    email = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(50))
    message = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    emailed = db.Column(db.Boolean, default=False)

    def __repr__(self):
        return f"<ContactInquiry {self.email}>"
