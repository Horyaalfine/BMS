from datetime import datetime
from decimal import Decimal

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, ACCOUNT_TYPES, CONTROL_SUPPLIER, CONTROL_BANK, CONTROL_CASH, CONTROL_DEPOSITOR
from app.models.masters import Customer, Item, StockLocation, Supplier, Depositor
from app.models.general import (
    ExpenseEntry, ExpenseInvoice, FundTransfer, UNPAID, PAID, EI_CANCELLED,
    AmaanoTransaction, AMAANO_DEPOSIT, AMAANO_WITHDRAWAL,
)
from app.models.sales import POSTED, CANCELLED
from app.models.gl import JournalEntry
from app.models.dc_book import DeliveryChallan, DeliveryChallanLine, DC_OPEN, DC_INVOICED, DC_RETURNED
from app.models.tenant import ROLE_ADMIN, ROLE_ACCOUNTS, ROLE_SALES, ROLE_WAREHOUSE
from app.services import gl_service, stock_service, subsidiary_service
from app.services.gl_service import partner_balance
from app.services.numbering import next_number
from app.utils import require_role, roles_required

bp = Blueprint("general", __name__)


def _accounts():
    # Group/header accounts (is_group=True) exist only to organize the Chart
    # of Accounts tree and cannot be posted to directly — exclude them.
    return (
        Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), is_active=True, is_group=False)
        .order_by(Account.code).all()
    )


# ---------------- Expense Entry ----------------
@bp.route("/expenses")
@login_required
def expense_list():
    rows = ExpenseEntry.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(ExpenseEntry.id.desc()).all()
    return render_template("general/expense_list.html", rows=rows)


@bp.route("/expenses/new", methods=["GET", "POST"])
@login_required
def expense_new():
    accounts = _accounts()
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
        expense_account_id = int(request.form["expense_account_id"])
        paid_from_account_id = int(request.form["paid_from_account_id"])
        amount = Decimal(request.form["amount"])

        expense = ExpenseEntry(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(ExpenseEntry, current_user.company_id, "expense"),
            date=datetime.utcnow().date(),
            expense_account_id=expense_account_id,
            paid_from_account_id=paid_from_account_id,
            amount=amount,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(expense)
        db.session.flush()

        lines = [
            gl_service.dr(expense_account_id, amount, memo=f"Expense {expense.number}"),
            gl_service.cr(paid_from_account_id, amount, memo=f"Expense {expense.number}"),
        ]
        entry = gl_service.post_journal(
            current_user.company_id, expense.date, "expense", lines,
            narration=expense.narration or f"Expense {expense.number}", source_id=expense.id, created_by=current_user.id,
        )
        expense.journal_entry_id = entry.id
        db.session.commit()
        flash(f"Expense {expense.number} posted.", "success")
        return redirect(url_for("general.expense_list"))

    return render_template("general/expense_form.html", accounts=accounts)


@bp.route("/expenses/<int:expense_id>/cancel", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def expense_cancel(expense_id):
    expense = ExpenseEntry.query.filter_by(id=expense_id, company_id=current_user.company_id).first_or_404()
    if expense.status == CANCELLED:
        flash("This expense is already cancelled.", "warning")
        return redirect(url_for("general.expense_list"))
    entry = JournalEntry.query.get(expense.journal_entry_id) if expense.journal_entry_id else None
    if entry and not entry.is_reversed:
        gl_service.reverse_journal(entry, narration=f"Cancel expense {expense.number}", created_by=current_user.id)
    expense.status = CANCELLED
    db.session.commit()
    flash(f"Expense {expense.number} cancelled.", "success")
    return redirect(url_for("general.expense_list"))


@bp.route("/expenses/<int:expense_id>/amend", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def expense_amend(expense_id):
    original = ExpenseEntry.query.filter_by(id=expense_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled expense can be amended.", "danger")
        return redirect(url_for("general.expense_list"))
    if original.amended_to is not None:
        flash("This expense has already been amended.", "warning")
        return redirect(url_for("general.expense_list"))

    expense = ExpenseEntry(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(ExpenseEntry, current_user.company_id, "expense"),
        date=datetime.utcnow().date(),
        expense_account_id=original.expense_account_id,
        paid_from_account_id=original.paid_from_account_id,
        amount=original.amount,
        narration=original.narration,
        created_by=current_user.id,
        amended_from_id=original.id,
    )
    db.session.add(expense)
    db.session.flush()

    lines = [
        gl_service.dr(expense.expense_account_id, expense.amount, memo=f"Expense {expense.number}"),
        gl_service.cr(expense.paid_from_account_id, expense.amount, memo=f"Expense {expense.number}"),
    ]
    entry = gl_service.post_journal(
        current_user.company_id, expense.date, "expense", lines,
        narration=expense.narration or f"Expense {expense.number}", source_id=expense.id, created_by=current_user.id,
    )
    expense.journal_entry_id = entry.id
    db.session.commit()
    flash(f"Expense {expense.number} created as amendment of {original.number}.", "success")
    return redirect(url_for("general.expense_list"))


# ---------------- Expense Invoice (bill payable later) ----------------
@bp.route("/expense-invoices")
@login_required
def expense_invoice_list():
    rows = ExpenseInvoice.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(ExpenseInvoice.id.desc()).all()
    cash_bank = [a for a in _accounts() if a.control_type in (CONTROL_BANK, CONTROL_CASH)]
    return render_template("general/expense_invoice_list.html", rows=rows, cash_bank=cash_bank)


@bp.route("/expense-invoices/new", methods=["GET", "POST"])
@login_required
def expense_invoice_new():
    accounts = [a for a in _accounts() if a.type == "expense"]
    suppliers = Supplier.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Supplier.name).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
        expense_account_id = int(request.form["expense_account_id"])
        supplier_id = request.form.get("supplier_id") or None
        amount = Decimal(request.form["amount"])
        vat_amount = Decimal(request.form.get("vat_amount") or 0)
        due_date = request.form.get("due_date") or None

        invoice = ExpenseInvoice(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(ExpenseInvoice, current_user.company_id, "expense_invoice"),
            date=datetime.utcnow().date(),
            due_date=datetime.strptime(due_date, "%Y-%m-%d").date() if due_date else None,
            supplier_id=int(supplier_id) if supplier_id else None,
            payee_name=request.form.get("payee_name"),
            expense_account_id=expense_account_id,
            amount=amount,
            vat_amount=vat_amount,
            total=amount + vat_amount,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(invoice)
        db.session.flush()

        vat_input = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="1300").first()
        lines = [gl_service.dr(expense_account_id, amount, memo=f"Expense invoice {invoice.number}")]
        if vat_amount:
            lines.append(gl_service.dr(vat_input.id, vat_amount, memo=f"VAT on {invoice.number}"))

        if invoice.supplier_id:
            supplier_ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_SUPPLIER).first()
            lines.append(gl_service.cr(
                supplier_ctrl.id, invoice.total, partner_type="supplier", partner_id=invoice.supplier_id,
                memo=f"Expense invoice {invoice.number}",
            ))
        else:
            accruals = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="2300").first()
            lines.append(gl_service.cr(accruals.id, invoice.total, memo=f"Expense invoice {invoice.number}"))

        entry = gl_service.post_journal(
            current_user.company_id, invoice.date, "expense_invoice", lines,
            narration=invoice.narration or f"Expense invoice {invoice.number}",
            source_id=invoice.id, created_by=current_user.id,
        )
        invoice.journal_entry_id = entry.id
        db.session.commit()
        flash(f"Expense invoice {invoice.number} posted (unpaid).", "success")
        return redirect(url_for("general.expense_invoice_list"))

    return render_template("general/expense_invoice_form.html", accounts=accounts, suppliers=suppliers)


@bp.route("/expense-invoices/<int:invoice_id>/pay", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def expense_invoice_pay(invoice_id):
    invoice = ExpenseInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if invoice.status == PAID:
        flash("This expense invoice is already paid.", "warning")
        return redirect(url_for("general.expense_invoice_list"))

    paid_from_account_id = int(request.form["paid_from_account_id"])

    if invoice.supplier_id:
        supplier_ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_SUPPLIER).first()
        payable_account_id = supplier_ctrl.id
        partner_kwargs = {"partner_type": "supplier", "partner_id": invoice.supplier_id}
    else:
        accruals = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="2300").first()
        payable_account_id = accruals.id
        partner_kwargs = {}

    lines = [
        gl_service.dr(payable_account_id, invoice.total, memo=f"Payment of {invoice.number}", **partner_kwargs),
        gl_service.cr(paid_from_account_id, invoice.total, memo=f"Payment of {invoice.number}"),
    ]
    entry = gl_service.post_journal(
        current_user.company_id, datetime.utcnow().date(), "expense_invoice_payment", lines,
        narration=f"Payment of expense invoice {invoice.number}", source_id=invoice.id, created_by=current_user.id,
    )
    invoice.status = PAID
    invoice.paid_from_account_id = paid_from_account_id
    invoice.paid_date = datetime.utcnow().date()
    invoice.payment_journal_entry_id = entry.id
    db.session.commit()
    flash(f"Expense invoice {invoice.number} marked paid.", "success")
    return redirect(url_for("general.expense_invoice_list"))


@bp.route("/expense-invoices/<int:invoice_id>/cancel", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def expense_invoice_cancel(invoice_id):
    invoice = ExpenseInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if invoice.status == EI_CANCELLED:
        flash("This expense invoice is already cancelled.", "warning")
        return redirect(url_for("general.expense_invoice_list"))

    # A paid invoice has two journal entries to unwind: the payment (if any)
    # and the original booking — in that order, payment first.
    if invoice.payment_journal_entry_id:
        pay_entry = JournalEntry.query.get(invoice.payment_journal_entry_id)
        if pay_entry and not pay_entry.is_reversed:
            gl_service.reverse_journal(pay_entry, narration=f"Cancel payment of {invoice.number}", created_by=current_user.id)
    if invoice.journal_entry_id:
        book_entry = JournalEntry.query.get(invoice.journal_entry_id)
        if book_entry and not book_entry.is_reversed:
            gl_service.reverse_journal(book_entry, narration=f"Cancel expense invoice {invoice.number}", created_by=current_user.id)

    invoice.status = EI_CANCELLED
    db.session.commit()
    flash(f"Expense invoice {invoice.number} cancelled.", "success")
    return redirect(url_for("general.expense_invoice_list"))


@bp.route("/expense-invoices/<int:invoice_id>/amend", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def expense_invoice_amend(invoice_id):
    original = ExpenseInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if original.status != EI_CANCELLED:
        flash("Only a cancelled expense invoice can be amended.", "danger")
        return redirect(url_for("general.expense_invoice_list"))
    if original.amended_to is not None:
        flash("This expense invoice has already been amended.", "warning")
        return redirect(url_for("general.expense_invoice_list"))

    invoice = ExpenseInvoice(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(ExpenseInvoice, current_user.company_id, "expense_invoice"),
        date=datetime.utcnow().date(),
        due_date=original.due_date,
        supplier_id=original.supplier_id,
        payee_name=original.payee_name,
        expense_account_id=original.expense_account_id,
        amount=original.amount,
        vat_amount=original.vat_amount,
        total=original.total,
        narration=original.narration,
        created_by=current_user.id,
        amended_from_id=original.id,
    )
    db.session.add(invoice)
    db.session.flush()

    vat_input = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="1300").first()
    lines = [gl_service.dr(invoice.expense_account_id, invoice.amount, memo=f"Expense invoice {invoice.number}")]
    if invoice.vat_amount:
        lines.append(gl_service.dr(vat_input.id, invoice.vat_amount, memo=f"VAT on {invoice.number}"))

    if invoice.supplier_id:
        supplier_ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_SUPPLIER).first()
        lines.append(gl_service.cr(
            supplier_ctrl.id, invoice.total, partner_type="supplier", partner_id=invoice.supplier_id,
            memo=f"Expense invoice {invoice.number}",
        ))
    else:
        accruals = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="2300").first()
        lines.append(gl_service.cr(accruals.id, invoice.total, memo=f"Expense invoice {invoice.number}"))

    entry = gl_service.post_journal(
        current_user.company_id, invoice.date, "expense_invoice", lines,
        narration=invoice.narration or f"Expense invoice {invoice.number}",
        source_id=invoice.id, created_by=current_user.id,
    )
    invoice.journal_entry_id = entry.id
    db.session.commit()
    flash(f"Expense invoice {invoice.number} created as amendment of {original.number} (unpaid).", "success")
    return redirect(url_for("general.expense_invoice_list"))


# ---------------- Fund Transfer ----------------
@bp.route("/fund-transfers")
@login_required
def fund_transfer_list():
    rows = FundTransfer.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(FundTransfer.id.desc()).all()
    return render_template("general/fund_transfer_list.html", rows=rows)


@bp.route("/fund-transfers/new", methods=["GET", "POST"])
@login_required
def fund_transfer_new():
    accounts = _accounts()
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
        from_account_id = int(request.form["from_account_id"])
        to_account_id = int(request.form["to_account_id"])
        amount = Decimal(request.form["amount"])

        ft = FundTransfer(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(FundTransfer, current_user.company_id, "fund_transfer"),
            date=datetime.utcnow().date(),
            from_account_id=from_account_id,
            to_account_id=to_account_id,
            amount=amount,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(ft)
        db.session.flush()

        lines = [
            gl_service.dr(to_account_id, amount, memo=f"Fund transfer {ft.number}"),
            gl_service.cr(from_account_id, amount, memo=f"Fund transfer {ft.number}"),
        ]
        entry = gl_service.post_journal(
            current_user.company_id, ft.date, "fund_transfer", lines,
            narration=ft.narration or f"Fund transfer {ft.number}", source_id=ft.id, created_by=current_user.id,
        )
        ft.journal_entry_id = entry.id
        db.session.commit()
        flash(f"Fund transfer {ft.number} posted.", "success")
        return redirect(url_for("general.fund_transfer_list"))

    return render_template("general/fund_transfer_form.html", accounts=accounts)


@bp.route("/fund-transfers/<int:ft_id>/cancel", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def fund_transfer_cancel(ft_id):
    ft = FundTransfer.query.filter_by(id=ft_id, company_id=current_user.company_id).first_or_404()
    if ft.status == CANCELLED:
        flash("This fund transfer is already cancelled.", "warning")
        return redirect(url_for("general.fund_transfer_list"))
    entry = JournalEntry.query.get(ft.journal_entry_id) if ft.journal_entry_id else None
    if entry and not entry.is_reversed:
        gl_service.reverse_journal(entry, narration=f"Cancel fund transfer {ft.number}", created_by=current_user.id)
    ft.status = CANCELLED
    db.session.commit()
    flash(f"Fund transfer {ft.number} cancelled.", "success")
    return redirect(url_for("general.fund_transfer_list"))


@bp.route("/fund-transfers/<int:ft_id>/amend", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def fund_transfer_amend(ft_id):
    original = FundTransfer.query.filter_by(id=ft_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled fund transfer can be amended.", "danger")
        return redirect(url_for("general.fund_transfer_list"))
    if original.amended_to is not None:
        flash("This fund transfer has already been amended.", "warning")
        return redirect(url_for("general.fund_transfer_list"))

    ft = FundTransfer(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(FundTransfer, current_user.company_id, "fund_transfer"),
        date=datetime.utcnow().date(),
        from_account_id=original.from_account_id,
        to_account_id=original.to_account_id,
        amount=original.amount,
        narration=original.narration,
        created_by=current_user.id,
        amended_from_id=original.id,
    )
    db.session.add(ft)
    db.session.flush()

    lines = [
        gl_service.dr(ft.to_account_id, ft.amount, memo=f"Fund transfer {ft.number}"),
        gl_service.cr(ft.from_account_id, ft.amount, memo=f"Fund transfer {ft.number}"),
    ]
    entry = gl_service.post_journal(
        current_user.company_id, ft.date, "fund_transfer", lines,
        narration=ft.narration or f"Fund transfer {ft.number}", source_id=ft.id, created_by=current_user.id,
    )
    ft.journal_entry_id = entry.id
    db.session.commit()
    flash(f"Fund transfer {ft.number} created as amendment of {original.number}.", "success")
    return redirect(url_for("general.fund_transfer_list"))


# ---------------- Amaano Transactions (depositor deposit/withdrawal) ----------------
@bp.route("/amaano-transactions")
@login_required
def amaano_txn_list():
    rows = (
        AmaanoTransaction.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id())
        .order_by(AmaanoTransaction.id.desc()).all()
    )
    # partner_balance() returns dr - cr; a depositor is credit-normal (we
    # owe them), so what we actually owe is the negation of that.
    balances = {
        d.id: -partner_balance(subsidiary_service.active_subsidiary_id(), "depositor", d.id)
        for d in Depositor.query.filter_by(company_id=current_user.company_id).all()
    }
    return render_template("general/amaano_txn_list.html", rows=rows, balances=balances)


@bp.route("/amaano-transactions/new", methods=["GET", "POST"])
@login_required
def amaano_txn_new():
    depositors = Depositor.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Depositor.name).all()
    cash_bank = [a for a in _accounts() if a.control_type in (CONTROL_BANK, CONTROL_CASH)]
    balances = {d.id: -partner_balance(subsidiary_service.active_subsidiary_id(), "depositor", d.id) for d in depositors}

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
        depositor_id = int(request.form["depositor_id"])
        txn_type = request.form.get("txn_type")
        cash_account_id = int(request.form["cash_account_id"])
        amount = Decimal(request.form["amount"])

        if txn_type not in (AMAANO_DEPOSIT, AMAANO_WITHDRAWAL):
            flash("Choose whether this is a deposit or a withdrawal.", "danger")
            return render_template("general/amaano_txn_form.html", depositors=depositors, cash_bank=cash_bank, balances=balances)
        if amount <= 0:
            flash("Amount must be greater than zero.", "danger")
            return render_template("general/amaano_txn_form.html", depositors=depositors, cash_bank=cash_bank, balances=balances)

        depositor = Depositor.query.filter_by(id=depositor_id, company_id=current_user.company_id).first_or_404()
        ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_DEPOSITOR).first()
        if not ctrl:
            flash("No Amaano control account found — check the Chart of Accounts.", "danger")
            return render_template("general/amaano_txn_form.html", depositors=depositors, cash_bank=cash_bank, balances=balances)

        if txn_type == AMAANO_WITHDRAWAL:
            owed = -partner_balance(subsidiary_service.active_subsidiary_id(), "depositor", depositor_id)
            if amount > owed:
                flash(
                    f"{depositor.name} only has {owed:.2f} in Amaano — cannot withdraw {amount:.2f}.",
                    "danger",
                )
                return render_template("general/amaano_txn_form.html", depositors=depositors, cash_bank=cash_bank, balances=balances)

        txn = AmaanoTransaction(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(AmaanoTransaction, current_user.company_id, "amaano_txn"),
            date=datetime.utcnow().date(),
            depositor_id=depositor_id,
            txn_type=txn_type,
            cash_account_id=cash_account_id,
            amount=amount,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(txn)
        db.session.flush()

        memo = f"Amaano {txn_type} {txn.number} — {depositor.name}"
        if txn_type == AMAANO_DEPOSIT:
            lines = [
                gl_service.dr(cash_account_id, amount, memo=memo),
                gl_service.cr(ctrl.id, amount, partner_type="depositor", partner_id=depositor_id, memo=memo),
            ]
        else:
            lines = [
                gl_service.dr(ctrl.id, amount, partner_type="depositor", partner_id=depositor_id, memo=memo),
                gl_service.cr(cash_account_id, amount, memo=memo),
            ]
        entry = gl_service.post_journal(
            current_user.company_id, txn.date, f"amaano_{txn_type}", lines,
            narration=txn.narration or memo, source_id=txn.id, created_by=current_user.id,
        )
        txn.journal_entry_id = entry.id
        db.session.commit()
        flash(f"Amaano {txn_type} {txn.number} posted.", "success")
        return redirect(url_for("general.amaano_txn_list"))

    return render_template("general/amaano_txn_form.html", depositors=depositors, cash_bank=cash_bank, balances=balances)


@bp.route("/amaano-transactions/<int:txn_id>/cancel", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def amaano_txn_cancel(txn_id):
    txn = AmaanoTransaction.query.filter_by(id=txn_id, company_id=current_user.company_id).first_or_404()
    if txn.status == CANCELLED:
        flash("This Amaano transaction is already cancelled.", "warning")
        return redirect(url_for("general.amaano_txn_list"))
    entry = JournalEntry.query.get(txn.journal_entry_id) if txn.journal_entry_id else None
    if entry and not entry.is_reversed:
        gl_service.reverse_journal(entry, narration=f"Cancel Amaano {txn.number}", created_by=current_user.id)
    txn.status = CANCELLED
    db.session.commit()
    flash(f"Amaano transaction {txn.number} cancelled.", "success")
    return redirect(url_for("general.amaano_txn_list"))


@bp.route("/amaano-transactions/<int:txn_id>/amend", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def amaano_txn_amend(txn_id):
    original = AmaanoTransaction.query.filter_by(id=txn_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled Amaano transaction can be amended.", "danger")
        return redirect(url_for("general.amaano_txn_list"))
    if original.amended_to is not None:
        flash("This Amaano transaction has already been amended.", "warning")
        return redirect(url_for("general.amaano_txn_list"))

    ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_DEPOSITOR).first()
    txn = AmaanoTransaction(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(AmaanoTransaction, current_user.company_id, "amaano_txn"),
        date=datetime.utcnow().date(),
        depositor_id=original.depositor_id,
        txn_type=original.txn_type,
        cash_account_id=original.cash_account_id,
        amount=original.amount,
        narration=original.narration,
        created_by=current_user.id,
        amended_from_id=original.id,
    )
    db.session.add(txn)
    db.session.flush()

    memo = f"Amaano {txn.txn_type} {txn.number} — {txn.depositor.name}"
    if txn.txn_type == AMAANO_DEPOSIT:
        lines = [
            gl_service.dr(txn.cash_account_id, txn.amount, memo=memo),
            gl_service.cr(ctrl.id, txn.amount, partner_type="depositor", partner_id=txn.depositor_id, memo=memo),
        ]
    else:
        lines = [
            gl_service.dr(ctrl.id, txn.amount, partner_type="depositor", partner_id=txn.depositor_id, memo=memo),
            gl_service.cr(txn.cash_account_id, txn.amount, memo=memo),
        ]
    entry = gl_service.post_journal(
        current_user.company_id, txn.date, f"amaano_{txn.txn_type}", lines,
        narration=txn.narration or memo, source_id=txn.id, created_by=current_user.id,
    )
    txn.journal_entry_id = entry.id
    db.session.commit()
    flash(f"Amaano transaction {txn.number} created as amendment of {original.number}.", "success")
    return redirect(url_for("general.amaano_txn_list"))


# ---------------- Journal Entry (manual) ----------------
@bp.route("/journals")
@login_required
def journal_list():
    rows = (
        JournalEntry.query.filter_by(company_id=current_user.company_id, source_type="manual")
        .order_by(JournalEntry.id.desc()).all()
    )
    return render_template("general/journal_list.html", rows=rows)


@bp.route("/journals/new", methods=["GET", "POST"])
@login_required
def journal_new():
    accounts = _accounts()
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
        account_ids = request.form.getlist("account_id")
        sides = request.form.getlist("side")
        amounts = request.form.getlist("amount")

        lines = []
        for aid, side, amt in zip(account_ids, sides, amounts):
            amt = Decimal(amt or 0)
            if amt == 0:
                continue
            if side == "dr":
                lines.append(gl_service.dr(int(aid), amt))
            else:
                lines.append(gl_service.cr(int(aid), amt))

        try:
            entry = gl_service.post_journal(
                current_user.company_id, datetime.utcnow().date(), "manual", lines,
                narration=request.form.get("narration"), created_by=current_user.id,
            )
            db.session.commit()
            flash(f"Journal entry {entry.number} posted.", "success")
            return redirect(url_for("general.journal_list"))
        except gl_service.PostingError as e:
            db.session.rollback()
            flash(str(e), "danger")
            return redirect(url_for("general.journal_new"))

    return render_template("general/journal_form.html", accounts=accounts)


@bp.route("/journals/<int:entry_id>/cancel", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_ACCOUNTS)
def journal_cancel(entry_id):
    entry = JournalEntry.query.filter_by(
        id=entry_id, company_id=current_user.company_id, source_type="manual"
    ).first_or_404()
    if entry.is_reversed:
        flash("This journal entry is already cancelled.", "warning")
        return redirect(url_for("general.journal_list"))
    gl_service.reverse_journal(entry, narration=f"Cancel journal entry {entry.number}", created_by=current_user.id)
    db.session.commit()
    flash(f"Journal entry {entry.number} cancelled.", "success")
    return redirect(url_for("general.journal_list"))


# ---------------- DC Book (Delivery Challan) ----------------
@bp.route("/dc-book")
@login_required
def dc_list():
    rows = DeliveryChallan.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(DeliveryChallan.id.desc()).all()
    return render_template("general/dc_list.html", rows=rows)


@bp.route("/dc-book/new", methods=["GET", "POST"])
@login_required
def dc_new():
    customers = Customer.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Customer.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_SALES, ROLE_WAREHOUSE)
        customer_id = int(request.form["customer_id"])
        location_id = int(request.form["location_id"])
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("general.dc_new"))

        dc = DeliveryChallan(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(DeliveryChallan, current_user.company_id, "delivery_challan"),
            date=datetime.utcnow().date(),
            customer_id=customer_id,
            location_id=location_id,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(dc)
        db.session.flush()

        for iid, qty in zip(item_ids, qtys):
            qty = Decimal(qty)
            if qty <= 0:
                continue
            db.session.add(DeliveryChallanLine(challan_id=dc.id, item_id=int(iid), qty=qty))
            stock_service.move_stock(
                current_user.company_id, int(iid), location_id, "out", "delivery_challan", qty, None,
                source_id=dc.id,
            )

        db.session.commit()
        flash(f"Delivery challan {dc.number} issued (stock moved, no invoice yet).", "success")
        return redirect(url_for("general.dc_list"))

    return render_template("general/dc_form.html", customers=customers, items=items, locations=locations)


@bp.route("/dc-book/<int:dc_id>/return", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_SALES, ROLE_WAREHOUSE)
def dc_return(dc_id):
    dc = DeliveryChallan.query.filter_by(id=dc_id, company_id=current_user.company_id).first_or_404()
    if dc.status != DC_OPEN:
        flash("This delivery challan is already closed.", "danger")
        return redirect(url_for("general.dc_list"))

    for l in dc.lines:
        stock_service.move_stock(
            current_user.company_id, l.item_id, dc.location_id, "in", "delivery_challan_return", l.qty, None,
            source_id=dc.id,
        )
    dc.status = DC_RETURNED
    db.session.commit()
    flash(f"Delivery challan {dc.number} marked returned — stock restored.", "success")
    return redirect(url_for("general.dc_list"))


@bp.route("/dc-book/<int:dc_id>/mark-invoiced", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_SALES, ROLE_WAREHOUSE)
def dc_mark_invoiced(dc_id):
    dc = DeliveryChallan.query.filter_by(id=dc_id, company_id=current_user.company_id).first_or_404()
    if dc.status != DC_OPEN:
        flash("This delivery challan is already closed.", "danger")
        return redirect(url_for("general.dc_list"))
    dc.status = DC_INVOICED
    db.session.commit()
    flash(f"Delivery challan {dc.number} marked invoiced. Remember to raise the matching Sales Invoice separately.", "success")
    return redirect(url_for("general.dc_list"))
