import re
from decimal import Decimal, InvalidOperation
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_user, logout_user, login_required, current_user

from app.extensions import db
from app.models.tenant import User
from app.services.bootstrap import create_company

bp = Blueprint("auth", __name__)


def slugify(name):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "company"


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(password) and user.is_active:
            if user.company and user.company.is_suspended:
                flash(
                    "This company's account is currently suspended. "
                    "Please contact support.",
                    "danger",
                )
                return render_template("auth/login.html")
            login_user(user)
            flash("Welcome back.", "success")
            return redirect(url_for("dashboard.index"))
        flash("Invalid email or password.", "danger")
    return render_template("auth/login.html")


@bp.route("/register", methods=["GET", "POST"])
def register():
    """Creates a brand new tenant (business) plus its first admin user."""
    if request.method == "POST":
        company_name = request.form.get("company_name", "").strip()
        base_currency = request.form.get("base_currency", "USD").strip().upper()
        try:
            vat_rate = Decimal(request.form.get("vat_rate") or "0")
        except InvalidOperation:
            vat_rate = Decimal("0")
        admin_name = request.form.get("admin_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not all([company_name, admin_name, email, password]):
            flash("All fields are required.", "danger")
            return render_template("auth/register.html")

        if User.query.filter_by(email=email).first():
            flash("That email is already registered.", "danger")
            return render_template("auth/register.html")

        slug_base = slugify(company_name)
        slug = slug_base
        from app.models.tenant import Company
        i = 1
        while Company.query.filter_by(slug=slug).first():
            i += 1
            slug = f"{slug_base}-{i}"

        company, admin = create_company(
            name=company_name,
            slug=slug,
            base_currency=base_currency,
            admin_name=admin_name,
            admin_email=email,
            admin_password=password,
            vat_rate=vat_rate,
        )
        login_user(admin)
        flash("Company created. Let's set your opening balances.", "success")
        return redirect(url_for("setup.startup"))

    return render_template("auth/register.html")


@bp.route("/logout")
@login_required
def logout():
    logout_user()
    flash("Signed out.", "success")
    return redirect(url_for("auth.login"))
