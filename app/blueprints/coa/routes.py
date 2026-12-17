from decimal import Decimal

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import (
    Account, ACCOUNT_TYPES, ASSET, LIABILITY, EQUITY, INCOME, EXPENSE, DEBIT_NATURE,
    CONTROL_CUSTOMER, CONTROL_SUPPLIER, CONTROL_DEPOSITOR, CONTROL_SHAREHOLDER,
)
from app.models.masters import Customer, Supplier, Depositor, Shareholder
from app.models.tenant import ROLE_ADMIN, ROLE_ACCOUNTS
from app.services.gl_service import account_balance, partner_balance
from app.services import subsidiary_service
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

# Control accounts that carry a sub-ledger of individual master records,
# keyed to: (model, partner_type tag used on journal lines, the masters
# blueprint endpoint used to create a new one, and the reports endpoint
# used to view one partner's own ledger).
PARTNER_MASTERS = {
    CONTROL_CUSTOMER: (Customer, "customer", "masters.customers", "reports.customer_statement", "customer_id"),
    CONTROL_SUPPLIER: (Supplier, "supplier", "masters.suppliers", "reports.supplier_statement", "supplier_id"),
    CONTROL_DEPOSITOR: (Depositor, "depositor", "masters.depositors", "reports.depositor_statement", "depositor_id"),
    CONTROL_SHAREHOLDER: (Shareholder, "shareholder", "masters.shareholders", "reports.shareholder_statement", "shareholder_id"),
}


def _build_node(acct, balances):
    """Recursively build a tree node for `acct`: its own balance, its real
    child accounts (via parent_id), and — if it's a control account — the
    individual sub-ledger partners (customers/suppliers/depositors/
    shareholders) that post against it, shown as leaf rows underneath."""
    node = {
        "account": acct,
        "balance": balances.get(acct.id, Decimal("0")),
        "children": [_build_node(c, balances) for c in acct.children.order_by(Account.code)],
        "partners": [],
        "add_partner_endpoint": None,
    }
    masters_info = PARTNER_MASTERS.get(acct.control_type)
    if masters_info:
        model, ptype, add_endpoint, ledger_endpoint, ledger_arg = masters_info
        node["add_partner_endpoint"] = add_endpoint
        rows = model.query.filter_by(company_id=acct.company_id).order_by(model.code).all()
        for r in rows:
            bal = partner_balance(acct.subsidiary_id, ptype, r.id)
            # A customer paid in full at checkout (a cash sale) never gets a
            # line posted against this control account at all — only an
            # on-credit sale does — so partner_balance() is 0 for them, same
            # as a customer/supplier who has simply been settled in full.
            # Only list partners who currently have an open balance here;
            # this is a debtors/creditors breakdown, not the full customer
            # master list (Masters -> Customers has that).
            if bal == 0:
                continue
            # partner_balance() is positive=debit balance / negative=credit
            # balance; flip the sign for credit-normal control accounts
            # (supplier/depositor/shareholder) so the tree shows a normal,
            # positive balance the same way account_balance() does.
            if acct.type not in DEBIT_NATURE:
                bal = -bal
            node["partners"].append({
                "partner": r,
                "balance": bal,
                "ledger_endpoint": ledger_endpoint,
                "ledger_arg": ledger_arg,
            })
    return node


@bp.route("/")
@login_required
def index():
    active_subsidiary_id = subsidiary_service.active_subsidiary_id()
    accounts = (
        Account.query.filter_by(subsidiary_id=active_subsidiary_id)
        .order_by(Account.code).all()
    )
    balances = {a.id: account_balance(a.id) for a in accounts}

    groups = []
    for type_, label in TYPE_GROUPS:
        rows = [a for a in accounts if a.type == type_]
        if not rows:
            continue
        roots = [a for a in rows if a.parent_id is None]
        subtotal = sum((balances[a.id] for a in rows), Decimal("0"))
        tree = [_build_node(a, balances) for a in roots]
        groups.append({"type": type_, "label": label, "tree": tree, "subtotal": subtotal})

    highlight_id = request.args.get("new", type=int)
    return render_template("coa/index.html", groups=groups, highlight_id=highlight_id)


@bp.route("/new", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def new():
    active_subsidiary_id = subsidiary_service.active_subsidiary_id()
    parent_id = request.values.get("parent_id", type=int)
    parent = None
    if parent_id:
        parent = Account.query.filter_by(id=parent_id, subsidiary_id=active_subsidiary_id).first()
        if not parent:
            flash("Parent account not found.", "danger")
            return redirect(url_for("coa.index"))

    if request.method == "POST":
        code = request.form.get("code", "").strip()
        name = request.form.get("name", "").strip()
        type_ = parent.type if parent else request.form.get("type")
        is_group = bool(request.form.get("is_group"))
        if not (code and name and type_ in ACCOUNT_TYPES):
            flash("Code, name and a valid type are required.", "danger")
        elif Account.query.filter_by(subsidiary_id=active_subsidiary_id, code=code).first():
            flash("An account with that code already exists.", "danger")
        else:
            acct = Account(
                company_id=current_user.company_id, subsidiary_id=active_subsidiary_id,
                code=code, name=name, type=type_,
                parent_id=parent.id if parent else None, is_group=is_group,
            )
            db.session.add(acct)
            db.session.commit()
            flash(f"Account {acct.code} — {acct.name} created.", "success")
            return redirect(url_for("coa.index", new=acct.id))
    return render_template("coa/form.html", account_types=ACCOUNT_TYPES, parent=parent)
