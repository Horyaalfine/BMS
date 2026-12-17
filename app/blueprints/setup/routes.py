from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import (
    Account, CONTROL_CUSTOMER, CONTROL_SUPPLIER, CONTROL_DEPOSITOR, CONTROL_STOCK,
    CONTROL_SHAREHOLDER, CONTROL_BANK, ASSET,
)
from app.models.masters import Customer, Supplier, Depositor, Shareholder, Item, ItemGroup, StockLocation
from app.models.tenant import ROLE_ADMIN, ROLES, User, Subsidiary
from app.services import gl_service, stock_service, subsidiary_service, bootstrap
from app.utils import roles_required

bp = Blueprint("setup", __name__, url_prefix="/setup")


def _dec(value, default="0"):
    try:
        return Decimal(value) if value not in (None, "") else Decimal(default)
    except InvalidOperation:
        return Decimal(default)


def _next_account_code(subsidiary_id, start):
    """Find the next free account code at/after `start` (e.g. for a new
    bank account created inline in the startup wizard)."""
    n = int(start)
    while Account.query.filter_by(subsidiary_id=subsidiary_id, code=str(n)).first():
        n += 1
    return str(n)


def _next_master_code(model, company_id, prefix, width=4):
    count = model.query.filter_by(company_id=company_id).count()
    code = f"{prefix}{count + 1:0{width}d}"
    while model.query.filter_by(company_id=company_id, code=code).first():
        count += 1
        code = f"{prefix}{count + 1:0{width}d}"
    return code


@bp.route("/startup", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_ADMIN)
def startup():
    company = current_user.company
    # The startup wizard runs right after registration, when a tenant has
    # only its one root subsidiary -- this is the one place in the app
    # that's always true, so resolving it directly (rather than via
    # whatever happens to be the session's active subsidiary) is correct.
    root_sub = subsidiary_service.root_subsidiary(company.id)

    plain_accounts = (
        Account.query.filter_by(subsidiary_id=root_sub.id, control_type=None, is_active=True)
        .order_by(Account.code)
        .all()
    )
    bank_cash_accounts = (
        Account.query.filter(
            Account.subsidiary_id == root_sub.id,
            Account.control_type.in_(["bank", "cash"]),
        )
        .order_by(Account.code)
        .all()
    )
    customers = Customer.query.filter_by(company_id=company.id).order_by(Customer.code).all()
    suppliers = Supplier.query.filter_by(company_id=company.id).order_by(Supplier.code).all()
    depositors = Depositor.query.filter_by(company_id=company.id).order_by(Depositor.code).all()
    shareholders = Shareholder.query.filter_by(company_id=company.id).order_by(Shareholder.code).all()
    items = Item.query.filter_by(company_id=company.id).order_by(Item.code).all()
    locations = StockLocation.query.filter_by(subsidiary_id=root_sub.id).order_by(StockLocation.name).all()

    opening_equity = Account.query.filter_by(subsidiary_id=root_sub.id, code="3050").first()
    stock_account = Account.query.filter_by(subsidiary_id=root_sub.id, control_type=CONTROL_STOCK).first()

    if request.method == "POST":
        lines = []
        total_dr = Decimal("0")
        total_cr = Decimal("0")

        # 0a. NEW bank accounts created inline ----------------------------------
        new_bank_names = request.form.getlist("new_bank_name")
        new_bank_amounts = request.form.getlist("new_bank_amount")
        new_bank_sides = request.form.getlist("new_bank_side")
        for name, amount, side in zip(new_bank_names, new_bank_amounts, new_bank_sides):
            name = (name or "").strip()
            if not name:
                continue
            amount = _dec(amount)
            code = _next_account_code(root_sub.id, "1011")
            acct = Account(company_id=company.id, subsidiary_id=root_sub.id, code=code, name=name, type=ASSET, control_type=CONTROL_BANK)
            db.session.add(acct)
            db.session.flush()
            if amount != 0:
                if side == "cr":
                    lines.append(gl_service.cr(acct.id, amount, memo=f"Opening balance: {name}"))
                    total_cr += amount
                else:
                    lines.append(gl_service.dr(acct.id, amount, memo=f"Opening balance: {name}"))
                    total_dr += amount

        # 0b. NEW shareholders created inline ------------------------------------
        shareholder_ctrl = Account.query.filter_by(subsidiary_id=root_sub.id, control_type=CONTROL_SHAREHOLDER).first()
        new_sh_names = request.form.getlist("new_shareholder_name")
        new_sh_shares = request.form.getlist("new_shareholder_shares")
        new_sh_amounts = request.form.getlist("new_shareholder_amount")
        for name, shares, amount in zip(new_sh_names, new_sh_shares, new_sh_amounts):
            name = (name or "").strip()
            if not name:
                continue
            amount = _dec(amount)
            sh = Shareholder(
                company_id=company.id,
                code=_next_master_code(Shareholder, company.id, "SH"),
                name=name,
                shares_percent=_dec(shares, "0") if shares else None,
                opening_balance=amount,
                opening_balance_side="cr",
            )
            db.session.add(sh)
            db.session.flush()
            if amount != 0 and shareholder_ctrl:
                lines.append(gl_service.cr(
                    shareholder_ctrl.id, amount, partner_type="shareholder", partner_id=sh.id,
                    memo=f"Capital invested: {name}",
                ))
                total_cr += amount

        # 0c. NEW customers created inline ---------------------------------------
        customer_ctrl_new = Account.query.filter_by(subsidiary_id=root_sub.id, control_type=CONTROL_CUSTOMER).first()
        new_cust_names = request.form.getlist("new_customer_name")
        new_cust_phones = request.form.getlist("new_customer_phone")
        new_cust_amounts = request.form.getlist("new_customer_amount")
        for name, phone, amount in zip(new_cust_names, new_cust_phones, new_cust_amounts):
            name = (name or "").strip()
            if not name:
                continue
            amount = _dec(amount)
            cust = Customer(
                company_id=company.id,
                code=_next_master_code(Customer, company.id, "C"),
                name=name,
                phone=phone,
                opening_balance=amount,
                opening_balance_side="dr",
            )
            db.session.add(cust)
            db.session.flush()
            if amount != 0 and customer_ctrl_new:
                lines.append(gl_service.dr(
                    customer_ctrl_new.id, amount, partner_type="customer", partner_id=cust.id,
                    memo=f"Opening balance: {name}",
                ))
                total_dr += amount

        # 0d. NEW suppliers created inline ---------------------------------------
        supplier_ctrl_new = Account.query.filter_by(subsidiary_id=root_sub.id, control_type=CONTROL_SUPPLIER).first()
        new_sup_names = request.form.getlist("new_supplier_name")
        new_sup_phones = request.form.getlist("new_supplier_phone")
        new_sup_amounts = request.form.getlist("new_supplier_amount")
        for name, phone, amount in zip(new_sup_names, new_sup_phones, new_sup_amounts):
            name = (name or "").strip()
            if not name:
                continue
            amount = _dec(amount)
            sup = Supplier(
                company_id=company.id,
                code=_next_master_code(Supplier, company.id, "S"),
                name=name,
                phone=phone,
                opening_balance=amount,
                opening_balance_side="cr",
            )
            db.session.add(sup)
            db.session.flush()
            if amount != 0 and supplier_ctrl_new:
                lines.append(gl_service.cr(
                    supplier_ctrl_new.id, amount, partner_type="supplier", partner_id=sup.id,
                    memo=f"Opening balance: {name}",
                ))
                total_cr += amount

        # 0e. NEW stock items created inline -------------------------------------
        new_stock_names = request.form.getlist("new_stock_name")
        new_stock_units = request.form.getlist("new_stock_unit")
        new_stock_locations = request.form.getlist("new_stock_location_id")
        new_stock_qtys = request.form.getlist("new_stock_qty")
        new_stock_costs = request.form.getlist("new_stock_cost")
        new_stock_total = Decimal("0")
        for name, unit, loc_id, qty, cost in zip(
            new_stock_names, new_stock_units, new_stock_locations, new_stock_qtys, new_stock_costs
        ):
            name = (name or "").strip()
            if not name or not loc_id:
                continue
            qty = _dec(qty)
            cost = _dec(cost)
            general_group = ItemGroup.query.filter_by(company_id=company.id, name="General").first()
            if not general_group:
                general_group = ItemGroup(company_id=company.id, name="General")
                db.session.add(general_group)
                db.session.flush()
            item = Item(
                company_id=company.id,
                code=_next_master_code(Item, company.id, "ITM"),
                name=name,
                unit=unit or "pcs",
                item_group_id=general_group.id,
                maintain_stock=True,
                cost_price=cost,
            )
            db.session.add(item)
            db.session.flush()
            if qty != 0:
                stock_service.move_stock(
                    company.id, item.id, int(loc_id), "in", "opening", qty, cost,
                    date=datetime.utcnow().date(),
                )
                new_stock_total += qty * cost
        if new_stock_total != 0 and stock_account:
            lines.append(gl_service.dr(stock_account.id, new_stock_total, memo="Opening stock value (new items)"))
            total_dr += new_stock_total

        # 1. Plain + bank/cash accounts (existing, pre-seeded)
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
        customer_ctrl = Account.query.filter_by(subsidiary_id=root_sub.id, control_type=CONTROL_CUSTOMER).first()
        for cust in customers:
            amount = _dec(request.form.get(f"cust_{cust.id}"))
            if amount == 0:
                continue
            lines.append(gl_service.dr(customer_ctrl.id, amount, partner_type="customer", partner_id=cust.id, memo=f"Opening balance: {cust.name}"))
            total_dr += amount
            cust.opening_balance = amount
            cust.opening_balance_side = "dr"

        # 3. Suppliers (credit = we owe them)
        supplier_ctrl = Account.query.filter_by(subsidiary_id=root_sub.id, control_type=CONTROL_SUPPLIER).first()
        for sup in suppliers:
            amount = _dec(request.form.get(f"sup_{sup.id}"))
            if amount == 0:
                continue
            lines.append(gl_service.cr(supplier_ctrl.id, amount, partner_type="supplier", partner_id=sup.id, memo=f"Opening balance: {sup.name}"))
            total_cr += amount
            sup.opening_balance = amount
            sup.opening_balance_side = "cr"

        # 4. Depositors (credit = we owe them)
        depositor_ctrl = Account.query.filter_by(subsidiary_id=root_sub.id, control_type=CONTROL_DEPOSITOR).first()
        for dep in depositors:
            amount = _dec(request.form.get(f"dep_{dep.id}"))
            if amount == 0:
                continue
            lines.append(gl_service.cr(depositor_ctrl.id, amount, partner_type="depositor", partner_id=dep.id, memo=f"Opening balance: {dep.name}"))
            total_cr += amount
            dep.opening_balance = amount
            dep.opening_balance_side = "cr"

        # 4b. Existing shareholders (credit = capital invested)
        for sh in shareholders:
            amount = _dec(request.form.get(f"sh_{sh.id}"))
            if amount == 0:
                continue
            if shareholder_ctrl:
                lines.append(gl_service.cr(shareholder_ctrl.id, amount, partner_type="shareholder", partner_id=sh.id, memo=f"Capital invested: {sh.name}"))
                total_cr += amount
            sh.opening_balance = amount
            sh.opening_balance_side = "cr"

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
        shareholders=shareholders,
        items=items,
        locations=locations,
        company=company,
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


# ---------------- Company Profile (admin only) ----------------
_MONTHS = [
    (1, "January"), (2, "February"), (3, "March"), (4, "April"),
    (5, "May"), (6, "June"), (7, "July"), (8, "August"),
    (9, "September"), (10, "October"), (11, "November"), (12, "December"),
]


@bp.route("/profile", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_ADMIN)
def profile():
    company = current_user.company

    if request.method == "POST":
        company.name = request.form.get("name", "").strip() or company.name
        company.address_line1 = request.form.get("address_line1")
        company.address_line2 = request.form.get("address_line2")
        company.address_line3 = request.form.get("address_line3")
        company.country = request.form.get("country")
        company.phone = request.form.get("phone")
        company.email = request.form.get("email")
        company.website = request.form.get("website")
        company.base_currency = request.form.get("base_currency") or company.base_currency
        company.financial_year_start_month = int(request.form.get("financial_year_start_month") or 1)
        company.vat_rate = _dec(request.form.get("vat_rate"), "0")
        db.session.commit()
        flash("Company profile updated.", "success")
        return redirect(url_for("setup.profile"))

    return render_template("shared/company_profile.html", company=company, months=_MONTHS)


# ---------------- Subsidiaries (legal entities / branches) ----------------
@bp.route("/subsidiaries", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_ADMIN)
def subsidiaries():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        code = request.form.get("code", "").strip().upper()
        parent_id = request.form.get("parent_id", type=int)
        parent = Subsidiary.query.filter_by(id=parent_id, company_id=current_user.company_id).first() if parent_id else None

        if not (name and code):
            flash("Name and code are required.", "danger")
        elif Subsidiary.query.filter_by(company_id=current_user.company_id, code=code).first():
            flash("A subsidiary with that code already exists.", "danger")
        elif parent_id and not parent:
            flash("Parent subsidiary not found.", "danger")
        else:
            if parent:
                bootstrap.seed_subsidiary(current_user.company_id, parent, name, code)
            else:
                # A new root subsidiary (independent legal entity, not a
                # subsidiary OF anything) -- its own currency, own COA.
                new_root = Subsidiary(
                    company_id=current_user.company_id, parent_id=None, name=name, code=code,
                    base_currency=request.form.get("base_currency") or current_user.company.base_currency,
                )
                db.session.add(new_root)
                db.session.flush()
                bootstrap.seed_chart_of_accounts(current_user.company_id, new_root.id)
                from app.models.masters import StockLocation
                db.session.add(StockLocation(
                    company_id=current_user.company_id, subsidiary_id=new_root.id,
                    name=f"{name} Warehouse", type=StockLocation.WAREHOUSE,
                ))
            db.session.commit()
            flash(f"Subsidiary {code} — {name} created, with its own Chart of Accounts.", "success")
            return redirect(url_for("setup.subsidiaries"))

    tree = subsidiary_service.list_subsidiaries(current_user.company_id)
    active_id = subsidiary_service.active_subsidiary_id()
    return render_template("shared/subsidiaries.html", tree=tree, active_id=active_id)


@bp.route("/subsidiaries/switch", methods=["POST"])
@login_required
def switch_subsidiary():
    subsidiary_id = request.form.get("subsidiary_id", type=int)
    if subsidiary_service.set_active_subsidiary(subsidiary_id):
        flash(f"Switched to {Subsidiary.query.get(subsidiary_id).name}.", "success")
    else:
        flash("Could not switch subsidiary.", "danger")
    return redirect(request.referrer or url_for("dashboard.index"))
