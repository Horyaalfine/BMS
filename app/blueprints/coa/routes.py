from decimal import Decimal

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, ACCOUNT_TYPES, ASSET, LIABILITY, EQUITY, INCOME, EXPENSE
from app.models.tenant import ROLE_ADMIN, ROLE_ACCOUNTS
from app.services.gl_service import account_balance
from app.utils import roles_required

bp = Blueprint("coa", __name__)

# Display order and labels for grouping the Chart of Accounts.
TYPE_GROUPS = [
    (ASSET, "Assets"),
    (LIABILITY, "Liabilities"),
    (EQUITY, "Equity"),
    (INCOME, "Income"),
    (EXPENSE, "Expenses"),
]


@bp.route("/")
@login_required
def index():
    accounts = (
        Account.query.filter_by(company_id=current_user.company_id)
        .order_by(Account.code).all()
    )
    balances = {a.id: account_balance(a.id) for a in accounts}

    groups = []
    for type_, label in TYPE_GROUPS:
        rows = [a for a in accounts if a.type == type_]
        if not rows:
            continue
        subtotal = sum((balances[a.id] for a in rows), Decimal("0"))
        groups.append({"type": type_, "label": label, "accounts": rows, "subtotal": subtotal})

    highlight_id = request.args.get("new", type=int)
    return render_template("coa/index.html", groups=groups, balances=balances, highlight_id=highlight_id)


@bp.route("/new", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def new():
    if request.method == "POST":
        code = request.form.get("code", "").strip()
        name = request.form.get("name", "").strip()
        type_ = request.form.get("type")
        if not (code and name and type_ in ACCOUNT_TYPES):
            flash("Code, name and a valid type are required.", "danger")
        elif Account.query.filter_by(company_id=current_user.company_id, code=code).first():
            flash("An account with that code already exists.", "danger")
        else:
            acct = Account(
                company_id=current_user.company_id, code=code, name=name, type=type_,
            )
            db.session.add(acct)
            db.session.commit()
            flash(f"Account {acct.code} — {acct.name} created.", "success")
            return redirect(url_for("coa.index", new=acct.id))
    return render_template("coa/form.html", account_types=ACCOUNT_TYPES)
