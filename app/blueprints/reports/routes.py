import io
from decimal import Decimal

from flask import Blueprint, render_template, request, send_file, url_for

from flask_login import login_required, current_user

from app.models.coa import Account, DEBIT_NATURE, ASSET, LIABILITY, EQUITY, INCOME, EXPENSE, CONTROL_BANK, CONTROL_CASH
from app.models.masters import Customer, Supplier, Depositor, Shareholder
from app.models.gl import JournalLine, JournalEntry, DR, CR
from app.services.gl_service import account_balance, partner_balance
from app.services import subsidiary_service
from app.utils import render_printable

bp = Blueprint("reports", __name__)


def _trial_balance_rows(as_of_date=None):
    accounts = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), is_active=True).order_by(Account.code).all()
    rows = []
    total_dr = Decimal("0")
    total_cr = Decimal("0")
    for a in accounts:
        bal = account_balance(a.id, as_of_date=as_of_date)
        if bal == 0:
            continue
        if a.type in DEBIT_NATURE:
            dr_amt, cr_amt = (bal, Decimal("0")) if bal >= 0 else (Decimal("0"), -bal)
        else:
            cr_amt, dr_amt = (bal, Decimal("0")) if bal >= 0 else (Decimal("0"), -bal)
        total_dr += dr_amt
        total_cr += cr_amt
        rows.append({"account": a, "dr": dr_amt, "cr": cr_amt})
    return rows, total_dr, total_cr


@bp.route("/trial-balance")
@login_required
def trial_balance():
    rows, total_dr, total_cr = _trial_balance_rows()
    return render_template("reports/trial_balance.html", rows=rows, total_dr=total_dr, total_cr=total_cr)


@bp.route("/trial-balance/export.xlsx")
@login_required
def trial_balance_export():
    import openpyxl
    from openpyxl.styles import Font

    rows, total_dr, total_cr = _trial_balance_rows()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Trial Balance"
    ws.append(["Code", "Account", "Type", "Debit", "Credit"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for r in rows:
        ws.append([r["account"].code, r["account"].name, r["account"].type, float(r["dr"]), float(r["cr"])])
    ws.append(["", "", "Total", float(total_dr), float(total_cr)])
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for col in "ABCDE":
        ws.column_dimensions[col].width = 22

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(
        buf, as_attachment=True, download_name="trial_balance.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.route("/profit-and-loss")
@login_required
def profit_and_loss():
    income_accts = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), is_active=True, type=INCOME).order_by(Account.code).all()
    expense_accts = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), is_active=True, type=EXPENSE).order_by(Account.code).all()

    income_rows = [{"account": a, "amount": account_balance(a.id)} for a in income_accts]
    expense_rows = [{"account": a, "amount": account_balance(a.id)} for a in expense_accts]
    total_income = sum((r["amount"] for r in income_rows), Decimal("0"))
    total_expense = sum((r["amount"] for r in expense_rows), Decimal("0"))
    net_profit = total_income - total_expense

    return render_template(
        "reports/profit_and_loss.html",
        income_rows=income_rows, expense_rows=expense_rows,
        total_income=total_income, total_expense=total_expense, net_profit=net_profit,
    )


@bp.route("/balance-sheet")
@login_required
def balance_sheet():
    asset_accts = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), is_active=True, type=ASSET).order_by(Account.code).all()
    liability_accts = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), is_active=True, type=LIABILITY).order_by(Account.code).all()
    equity_accts = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), is_active=True, type=EQUITY).order_by(Account.code).all()
    income_accts = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), is_active=True, type=INCOME).all()
    expense_accts = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), is_active=True, type=EXPENSE).all()

    asset_rows = [{"account": a, "amount": account_balance(a.id)} for a in asset_accts]
    liability_rows = [{"account": a, "amount": account_balance(a.id)} for a in liability_accts]
    equity_rows = [{"account": a, "amount": account_balance(a.id)} for a in equity_accts]

    total_assets = sum((r["amount"] for r in asset_rows), Decimal("0"))
    total_liabilities = sum((r["amount"] for r in liability_rows), Decimal("0"))
    total_equity_posted = sum((r["amount"] for r in equity_rows), Decimal("0"))

    # Retained earnings for the period = all income less all expense to date,
    # not yet closed into an equity account by a journal entry.
    net_profit = (
        sum((account_balance(a.id) for a in income_accts), Decimal("0"))
        - sum((account_balance(a.id) for a in expense_accts), Decimal("0"))
    )
    total_equity = total_equity_posted + net_profit

    return render_template(
        "reports/balance_sheet.html",
        asset_rows=asset_rows, liability_rows=liability_rows, equity_rows=equity_rows,
        total_assets=total_assets, total_liabilities=total_liabilities,
        total_equity_posted=total_equity_posted, net_profit=net_profit, total_equity=total_equity,
        balances=(total_assets == total_liabilities + total_equity),
    )


@bp.route("/customer-statement")
@login_required
def customer_statement():
    customers = Customer.query.filter_by(company_id=current_user.company_id).order_by(Customer.name).all()
    customer_id = request.args.get("customer_id", type=int)
    lines = []
    balance = Decimal("0")
    selected = None
    if customer_id:
        selected = Customer.query.filter_by(id=customer_id, company_id=current_user.company_id).first_or_404()
        q = (
            JournalLine.query.join(JournalEntry).join(Account, JournalLine.account_id == Account.id)
            .filter(
                Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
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


def _customer_statement_data(customer_id):
    selected = Customer.query.filter_by(id=customer_id, company_id=current_user.company_id).first_or_404()
    lines = []
    balance = Decimal("0")
    q = (
        JournalLine.query.join(JournalEntry).join(Account, JournalLine.account_id == Account.id)
        .filter(
            Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
            JournalLine.partner_type == "customer",
            JournalLine.partner_id == customer_id,
        )
        .order_by(JournalEntry.date, JournalEntry.id)
    )
    for l in q.all():
        delta = l.base_amount if l.side == DR else -l.base_amount
        balance += delta
        lines.append({"entry": l.entry, "line": l, "balance": balance})
    return selected, lines, balance


@bp.route("/customer-statement/print")
@login_required
def customer_statement_print():
    customer_id = request.args.get("customer_id", type=int)
    selected, lines, balance = _customer_statement_data(customer_id)
    return render_printable(
        "reports/statement_print.html", doc_label="Customer Statement", party=selected, lines=lines, balance=balance,
        balance_label="Closing balance",
        pdf_url=url_for("reports.customer_statement_pdf", customer_id=customer_id),
        back_url=url_for("reports.customer_statement", customer_id=customer_id),
    )


@bp.route("/customer-statement/pdf")
@login_required
def customer_statement_pdf():
    customer_id = request.args.get("customer_id", type=int)
    selected, lines, balance = _customer_statement_data(customer_id)
    return render_printable(
        "reports/statement_print.html", pdf=True, doc_label="Customer Statement", party=selected, lines=lines,
        balance=balance, balance_label="Closing balance",
        pdf_filename=f"Customer-Statement-{selected.code}.pdf",
    )


@bp.route("/aging-receivables")
@login_required
def aging_receivables():
    from app.services.aging_service import company_aging_report, AGING_BUCKETS
    report = company_aging_report(current_user.company_id, subsidiary_service.active_subsidiary_id())
    bucket_labels = [label for label, _, _ in AGING_BUCKETS]
    grand_totals = {label: Decimal("0") for label in bucket_labels}
    grand_total = Decimal("0")
    for row in report:
        for label in bucket_labels:
            grand_totals[label] += row["buckets"][label]
        grand_total += row["total"]
    return render_template(
        "reports/aging_receivables.html", report=report, bucket_labels=bucket_labels,
        grand_totals=grand_totals, grand_total=grand_total,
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
        selected = Supplier.query.filter_by(id=supplier_id, company_id=current_user.company_id).first_or_404()
        q = (
            JournalLine.query.join(JournalEntry).join(Account, JournalLine.account_id == Account.id)
            .filter(
                Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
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


def _supplier_statement_data(supplier_id):
    selected = Supplier.query.filter_by(id=supplier_id, company_id=current_user.company_id).first_or_404()
    lines = []
    balance = Decimal("0")
    q = (
        JournalLine.query.join(JournalEntry).join(Account, JournalLine.account_id == Account.id)
        .filter(
            Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
            JournalLine.partner_type == "supplier",
            JournalLine.partner_id == supplier_id,
        )
        .order_by(JournalEntry.date, JournalEntry.id)
    )
    for l in q.all():
        delta = l.base_amount if l.side == CR else -l.base_amount
        balance += delta
        lines.append({"entry": l.entry, "line": l, "balance": balance})
    return selected, lines, balance


@bp.route("/supplier-statement/print")
@login_required
def supplier_statement_print():
    supplier_id = request.args.get("supplier_id", type=int)
    selected, lines, balance = _supplier_statement_data(supplier_id)
    return render_printable(
        "reports/statement_print.html", doc_label="Supplier Statement", party=selected, lines=lines, balance=balance,
        balance_label="Closing balance (we owe)",
        pdf_url=url_for("reports.supplier_statement_pdf", supplier_id=supplier_id),
        back_url=url_for("reports.supplier_statement", supplier_id=supplier_id),
    )


@bp.route("/supplier-statement/pdf")
@login_required
def supplier_statement_pdf():
    supplier_id = request.args.get("supplier_id", type=int)
    selected, lines, balance = _supplier_statement_data(supplier_id)
    return render_printable(
        "reports/statement_print.html", pdf=True, doc_label="Supplier Statement", party=selected, lines=lines,
        balance=balance, balance_label="Closing balance (we owe)",
        pdf_filename=f"Supplier-Statement-{selected.code}.pdf",
    )


@bp.route("/depositor-statement")
@login_required
def depositor_statement():
    depositors = Depositor.query.filter_by(company_id=current_user.company_id).order_by(Depositor.name).all()
    depositor_id = request.args.get("depositor_id", type=int)
    lines = []
    balance = Decimal("0")
    selected = None
    if depositor_id:
        selected = Depositor.query.filter_by(id=depositor_id, company_id=current_user.company_id).first_or_404()
        q = (
            JournalLine.query.join(JournalEntry).join(Account, JournalLine.account_id == Account.id)
            .filter(
                Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
                JournalLine.partner_type == "depositor",
                JournalLine.partner_id == depositor_id,
            )
            .order_by(JournalEntry.date, JournalEntry.id)
        )
        for l in q.all():
            delta = l.base_amount if l.side == CR else -l.base_amount
            balance += delta
            lines.append({"entry": l.entry, "line": l, "balance": balance})
    return render_template(
        "reports/depositor_statement.html", depositors=depositors, lines=lines, selected=selected, balance=balance
    )


def _depositor_statement_data(depositor_id):
    selected = Depositor.query.filter_by(id=depositor_id, company_id=current_user.company_id).first_or_404()
    lines = []
    balance = Decimal("0")
    q = (
        JournalLine.query.join(JournalEntry).join(Account, JournalLine.account_id == Account.id)
        .filter(
            Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
            JournalLine.partner_type == "depositor",
            JournalLine.partner_id == depositor_id,
        )
        .order_by(JournalEntry.date, JournalEntry.id)
    )
    for l in q.all():
        delta = l.base_amount if l.side == CR else -l.base_amount
        balance += delta
        lines.append({"entry": l.entry, "line": l, "balance": balance})
    return selected, lines, balance


@bp.route("/depositor-statement/print")
@login_required
def depositor_statement_print():
    depositor_id = request.args.get("depositor_id", type=int)
    selected, lines, balance = _depositor_statement_data(depositor_id)
    return render_printable(
        "reports/statement_print.html", doc_label="Amaano Statement", party=selected, lines=lines, balance=balance,
        balance_label="Closing balance (we owe)",
        pdf_url=url_for("reports.depositor_statement_pdf", depositor_id=depositor_id),
        back_url=url_for("reports.depositor_statement", depositor_id=depositor_id),
    )


@bp.route("/depositor-statement/pdf")
@login_required
def depositor_statement_pdf():
    depositor_id = request.args.get("depositor_id", type=int)
    selected, lines, balance = _depositor_statement_data(depositor_id)
    return render_printable(
        "reports/statement_print.html", pdf=True, doc_label="Amaano Statement", party=selected, lines=lines,
        balance=balance, balance_label="Closing balance (we owe)",
        pdf_filename=f"Amaano-Statement-{selected.code}.pdf",
    )


@bp.route("/shareholder-statement")
@login_required
def shareholder_statement():
    shareholders = Shareholder.query.filter_by(company_id=current_user.company_id).order_by(Shareholder.name).all()
    shareholder_id = request.args.get("shareholder_id", type=int)
    lines = []
    balance = Decimal("0")
    selected = None
    if shareholder_id:
        selected = Shareholder.query.filter_by(id=shareholder_id, company_id=current_user.company_id).first_or_404()
        q = (
            JournalLine.query.join(JournalEntry).join(Account, JournalLine.account_id == Account.id)
            .filter(
                Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
                JournalLine.partner_type == "shareholder",
                JournalLine.partner_id == shareholder_id,
            )
            .order_by(JournalEntry.date, JournalEntry.id)
        )
        for l in q.all():
            delta = l.base_amount if l.side == CR else -l.base_amount
            balance += delta
            lines.append({"entry": l.entry, "line": l, "balance": balance})
    return render_template(
        "reports/shareholder_statement.html", shareholders=shareholders, lines=lines, selected=selected, balance=balance
    )


def _shareholder_statement_data(shareholder_id):
    selected = Shareholder.query.filter_by(id=shareholder_id, company_id=current_user.company_id).first_or_404()
    lines = []
    balance = Decimal("0")
    q = (
        JournalLine.query.join(JournalEntry).join(Account, JournalLine.account_id == Account.id)
        .filter(
            Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
            JournalLine.partner_type == "shareholder",
            JournalLine.partner_id == shareholder_id,
        )
        .order_by(JournalEntry.date, JournalEntry.id)
    )
    for l in q.all():
        delta = l.base_amount if l.side == CR else -l.base_amount
        balance += delta
        lines.append({"entry": l.entry, "line": l, "balance": balance})
    return selected, lines, balance


@bp.route("/shareholder-statement/print")
@login_required
def shareholder_statement_print():
    shareholder_id = request.args.get("shareholder_id", type=int)
    selected, lines, balance = _shareholder_statement_data(shareholder_id)
    return render_printable(
        "reports/statement_print.html", doc_label="Shareholder Statement", party=selected, lines=lines, balance=balance,
        balance_label="Closing balance (capital invested)",
        pdf_url=url_for("reports.shareholder_statement_pdf", shareholder_id=shareholder_id),
        back_url=url_for("reports.shareholder_statement", shareholder_id=shareholder_id),
    )


@bp.route("/shareholder-statement/pdf")
@login_required
def shareholder_statement_pdf():
    shareholder_id = request.args.get("shareholder_id", type=int)
    selected, lines, balance = _shareholder_statement_data(shareholder_id)
    return render_printable(
        "reports/statement_print.html", pdf=True, doc_label="Shareholder Statement", party=selected, lines=lines,
        balance=balance, balance_label="Closing balance (capital invested)",
        pdf_filename=f"Shareholder-Statement-{selected.code}.pdf",
    )


@bp.route("/account-ledger")
@login_required
def account_ledger():
    """Generic ledger view for any single Chart-of-Accounts account —
    used by the COA tree's "View Ledger" action on non-control leaf
    accounts (bank/cash accounts have their own dedicated page below,
    but this covers everything else: VAT accounts, expense accounts,
    group-less equity accounts, etc.)."""
    account_id = request.args.get("account_id", type=int)
    account = Account.query.filter_by(id=account_id, subsidiary_id=subsidiary_service.active_subsidiary_id()).first_or_404()
    lines = []
    balance = Decimal("0")
    q = (
        JournalLine.query.join(JournalEntry)
        .filter(JournalEntry.company_id == current_user.company_id, JournalLine.account_id == account_id)
        .order_by(JournalEntry.date, JournalEntry.id)
    )
    for l in q.all():
        delta = l.base_amount if l.side == DR else -l.base_amount
        balance += delta
        lines.append({"entry": l.entry, "line": l, "balance": balance})
    return render_template("reports/account_ledger.html", account=account, lines=lines, balance=balance)


@bp.route("/cash-bank")
@login_required
def cash_bank():
    accounts = Account.query.filter(
        Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()
    account_id = request.args.get("account_id", type=int)
    lines = []
    balance = Decimal("0")
    selected = None
    if account_id:
        selected = Account.query.filter_by(id=account_id, subsidiary_id=subsidiary_service.active_subsidiary_id()).first_or_404()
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


def _cash_bank_data(account_id):
    selected = Account.query.filter_by(id=account_id, subsidiary_id=subsidiary_service.active_subsidiary_id()).first_or_404()
    lines = []
    balance = Decimal("0")
    q = (
        JournalLine.query.join(JournalEntry)
        .filter(JournalEntry.company_id == current_user.company_id, JournalLine.account_id == account_id)
        .order_by(JournalEntry.date, JournalEntry.id)
    )
    for l in q.all():
        delta = l.base_amount if l.side == DR else -l.base_amount
        balance += delta
        lines.append({"entry": l.entry, "line": l, "balance": balance})
    return selected, lines, balance


@bp.route("/cash-bank/print")
@login_required
def cash_bank_print():
    account_id = request.args.get("account_id", type=int)
    selected, lines, balance = _cash_bank_data(account_id)
    return render_printable(
        "reports/statement_print.html", doc_label="Bank / Cash Book", party=selected, lines=lines, balance=balance,
        balance_label="Closing balance",
        pdf_url=url_for("reports.cash_bank_pdf", account_id=account_id),
        back_url=url_for("reports.cash_bank", account_id=account_id),
    )


@bp.route("/cash-bank/pdf")
@login_required
def cash_bank_pdf():
    account_id = request.args.get("account_id", type=int)
    selected, lines, balance = _cash_bank_data(account_id)
    return render_printable(
        "reports/statement_print.html", pdf=True, doc_label="Bank / Cash Book", party=selected, lines=lines,
        balance=balance, balance_label="Closing balance",
        pdf_filename=f"Bank-Cash-Book-{selected.code}.pdf",
    )
