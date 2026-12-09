from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, CONTROL_CUSTOMER, CONTROL_SUPPLIER, CONTROL_DEPOSITOR, CONTROL_STOCK
from app.models.masters import Customer, Supplier, Depositor, Item, StockLocation
from app.models.tenant import ROLE_ADMIN, ROLES, User
from app.services import gl_service, stock_service
from app.utils import roles_required

bp = Blueprint("setup", __name__, url_prefix="/setup")


def _dec(value, default="0"):
    try:
        return Decimal(value) if value not in (None, "") else Decimal(default)
    except InvalidOperation:
        return Decimal(default)


@bp.route("/startup", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_ADMIN)
def startup():
    company = current_user.company

    plain_accounts = (
        Account.query.filter_by(company_id=company.id, control_type=None, is_active=True)
        .order_by(Account.code)
        .all()
    )
    bank_cash_accounts = (
        Account.query.filter(
            Account.company_id == company.id,
            Account.control_type.in_(["bank", "cash"]),
        )
        .order_by(Account.code)
        .all()
    )
    customers = Customer.query.filter_by(company_id=company.id).order_by(Customer.code).all()
    suppliers = Supplier.query.filter_by(company_id=company.id).order_by(Supplier.code).all()
    depositors = Depositor.query.filter_by(company_id=company.id).order_by(Depositor.code).all()
    items = Item.query.filter_by(company_id=company.id).order_by(Item.code).all()
    locations = StockLocation.query.filter_by(company_id=company.id).order_by(StockLocation.name).all()

    opening_equity = Account.query.filter_by(company_id=company.id, code="3050").first()
    stock_account = Account.query.filter_by(company_id=company.id, control_type=CONTROL_STOCK).first()

    if request.method == "POST":
        lines = []
        total_dr = Decimal("0")
        total_cr = Decimal("0")

        # 1. Plain + bank/cash accounts
        for acct in list(bank_cash_accounts) + list(plain_accounts):
            amount = _dec(request.form.get(f"acct_{acct.id}"))
            side = request.form.get(f"acct_{acct.id}_side", "dr")
            if amount == 0:
                continue
            if side == "dr":
                lines.append(gl_service.dr(acct.id, amount, memo="Opening balance"))
                total_dr += amount
            else:
                lines.append(gl_service.cr(acct.id, amount, memo="Opening balance"))
                total_cr += amount

        # 2. Customers (debit = they owe us) -> control account
        customer_ctrl = Account.query.filter_by(company_id=company.id, control_type=CONTROL_CUSTOMER).first()
        for cust in customers:
            amount = _dec(request.form.get(f"cust_{cust.id}"))
            if amount == 0:
                continue
            lines.append(gl_service.dr(customer_ctrl.id, amount, partner_type="customer", partner_id=cust.id, memo=f"Opening balance: {cust.name}"))
            total_dr += amount
            cust.opening_balance = amount
            cust.opening_balance_side = "dr"

        # 3. Suppliers (credit = we owe them)
        supplier_ctrl = Account.query.filter_by(company_id=company.id, control_type=CONTROL_SUPPLIER).first()
        for sup in suppliers:
            amount = _dec(request.form.get(f"sup_{sup.id}"))
            if amount == 0:
                continue
            lines.append(gl_service.cr(supplier_ctrl.id, amount, partner_type="supplier", partner_id=sup.id, memo=f"Opening balance: {sup.name}"))
            total_cr += amount
            sup.opening_balance = amount
            sup.opening_balance_side = "cr"

        # 4. Depositors (credit = we owe them)
        depositor_ctrl = Account.query.filter_by(company_id=company.id, control_type=CONTROL_DEPOSITOR).first()
        for dep in depositors:
            amount = _dec(request.form.get(f"dep_{dep.id}"))
            if amount == 0:
                continue
            lines.append(gl_service.cr(depositor_ctrl.id, amount, partner_type="depositor", partner_id=dep.id, memo=f"Opening balance: {dep.name}"))
            total_cr += amount
            dep.opening_balance = amount
            dep.opening_balance_side = "cr"

        # 5. Opening stock -> debit Stock-in-Hand
        stock_value_total = Decimal("0")
        for item in items:
            for loc in locations:
                key = f"stock_{item.id}_{loc.id}"
                qty = _dec(request.form.get(f"{key}_qty"))
                cost = _dec(request.form.get(f"{key}_cost"))
                if qty == 0:
                    continue
                stock_service.move_stock(
                    company.id, item.id, loc.id, "in", "opening", qty, cost,
                    date=datetime.utcnow().date(),
                )
                stock_value_total += qty * cost
        if stock_value_total != 0:
            lines.append(gl_service.dr(stock_account.id, stock_value_total, memo="Opening stock value"))
            total_dr += stock_value_total

        # 6. Balance the entry against Opening Balance Equity
        diff = total_dr - total_cr
        if diff > 0:
            lines.append(gl_service.cr(opening_equity.id, diff, memo="Opening balance equity (balancing figure)"))
        elif diff < 0:
            lines.append(gl_service.dr(opening_equity.id, -diff, memo="Opening balance equity (balancing figure)"))

        if lines:
            try:
                gl_service.post_journal(
                    company.id, datetime.utcnow().date(), "opening", lines,
                    narration="Startup / opening balances", created_by=current_user.id,
                )
            except gl_service.PostingError as e:
                db.session.rollback()
                flash(str(e), "danger")
                return redirect(url_for("setup.startup"))

        company.is_setup_complete = True
        db.session.commit()
        flash("Opening balances posted.", "success")
        return redirect(url_for("dashboard.index"))

    return render_template(
        "shared/startup.html",
        plain_accounts=plain_accounts,
        bank_cash_accounts=bank_cash_accounts,
        customers=customers,
        suppliers=suppliers,
        depositors=depositors,
        items=items,
        locations=locations,
    )


# ---------------- Team / Users (admin only) ----------------
@bp.route("/users", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_ADMIN)
def users():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        role = request.form.get("role")

        if not all([name, email, password]) or role not in ROLES:
            flash("Name, email, password and a valid role are required.", "danger")
            return redirect(url_for("setup.users"))

        if User.query.filter_by(email=email).first():
            flash("That email is already registered.", "danger")
            return redirect(url_for("setup.users"))

        user = User(
            company_id=current_user.company_id,
            name=name,
            email=email,
            role=role,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        flash(f"User {name} ({role}) added.", "success")
        return redirect(url_for("setup.users"))

    rows = User.query.filter_by(company_id=current_user.company_id).order_by(User.name).all()
    return render_template("shared/users.html", rows=rows, roles=ROLES)


@bp.route("/users/<int:user_id>/toggle-active", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN)
def user_toggle_active(user_id):
    user = User.query.filter_by(id=user_id, company_id=current_user.company_id).first_or_404()
    if user.id == current_user.id:
        flash("You can't deactivate your own account.", "danger")
        return redirect(url_for("setup.users"))
    user.is_active = not user.is_active
    db.session.commit()
    flash(f"User {user.name} {'activated' if user.is_active else 'deactivated'}.", "success")
    return redirect(url_for("setup.users"))
