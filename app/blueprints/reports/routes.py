from decimal import Decimal

from flask import Blueprint, render_template, request
from flask_login import login_required, current_user

from app.models.coa import Account, DEBIT_NATURE, CONTROL_BANK, CONTROL_CASH
from app.models.masters import Customer, Supplier
from app.models.gl import JournalLine, JournalEntry, DR, CR
from app.services.gl_service import account_balance, partner_balance

bp = Blueprint("reports", __name__)


@bp.route("/trial-balance")
@login_required
def trial_balance():
    accounts = Account.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Account.code).all()
    rows = []
    total_dr = Decimal("0")
    total_cr = Decimal("0")
    for a in accounts:
        bal = account_balance(a.id)
        if bal == 0:
            continue
        if a.type in DEBIT_NATURE:
            dr_amt, cr_amt = (bal, Decimal("0")) if bal >= 0 else (Decimal("0"), -bal)
        else:
            cr_amt, dr_amt = (bal, Decimal("0")) if bal >= 0 else (Decimal("0"), -bal)
        total_dr += dr_amt
        total_cr += cr_amt
        rows.append({"account": a, "dr": dr_amt, "cr": cr_amt})
    return render_template("reports/trial_balance.html", rows=rows, total_dr=total_dr, total_cr=total_cr)


@bp.route("/customer-statement")
@login_required
def customer_statement():
    customers = Customer.query.filter_by(company_id=current_user.company_id).order_by(Customer.name).all()
    customer_id = request.args.get("customer_id", type=int)
    lines = []
    balance = Decimal("0")
    selected = None
    if customer_id:
        selected = Customer.query.get(customer_id)
        q = (
            JournalLine.query.join(JournalEntry)
            .filter(
                JournalEntry.company_id == current_user.company_id,
                JournalLine.partner_type == "customer",
                JournalLine.partner_id == customer_id,
            )
            .order_by(JournalEntry.date, JournalEntry.id)
        )
        for l in q.all():
            delta = l.base_amount if l.side == DR else -l.base_amount
            balance += delta
            lines.append({"entry": l.entry, "line": l, "balance": balance})
    return render_template(
        "reports/customer_statement.html", customers=customers, lines=lines, selected=selected, balance=balance
    )


@bp.route("/supplier-statement")
@login_required
def supplier_statement():
    suppliers = Supplier.query.filter_by(company_id=current_user.company_id).order_by(Supplier.name).all()
    supplier_id = request.args.get("supplier_id", type=int)
    lines = []
    balance = Decimal("0")
    selected = None
    if supplier_id:
        selected = Supplier.query.get(supplier_id)
        q = (
            JournalLine.query.join(JournalEntry)
            .filter(
                JournalEntry.company_id == current_user.company_id,
                JournalLine.partner_type == "supplier",
                JournalLine.partner_id == supplier_id,
            )
            .order_by(JournalEntry.date, JournalEntry.id)
        )
        for l in q.all():
            delta = l.base_amount if l.side == CR else -l.base_amount
            balance += delta
            lines.append({"entry": l.entry, "line": l, "balance": balance})
    return render_template(
        "reports/supplier_statement.html", suppliers=suppliers, lines=lines, selected=selected, balance=balance
    )


@bp.route("/cash-bank")
@login_required
def cash_bank():
    accounts = Account.query.filter(
        Account.company_id == current_user.company_id,
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()
    account_id = request.args.get("account_id", type=int)
    lines = []
    balance = Decimal("0")
    selected = None
    if account_id:
        selected = Account.query.get(account_id)
        q = (
            JournalLine.query.join(JournalEntry)
            .filter(JournalEntry.company_id == current_user.company_id, JournalLine.account_id == account_id)
            .order_by(JournalEntry.date, JournalEntry.id)
        )
        for l in q.all():
            delta = l.base_amount if l.side == DR else -l.base_amount
            balance += delta
            lines.append({"entry": l.entry, "line": l, "balance": balance})
    return render_template("reports/cash_bank.html", accounts=accounts, lines=lines, selected=selected, balance=balance)
