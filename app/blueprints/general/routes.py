from datetime import datetime
from decimal import Decimal

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, ACCOUNT_TYPES
from app.models.general import ExpenseEntry, FundTransfer
from app.models.gl import JournalEntry
from app.services import gl_service
from app.services.numbering import next_number

bp = Blueprint("general", __name__)


def _accounts():
    return Account.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Account.code).all()


# ---------------- Expense Entry ----------------
@bp.route("/expenses")
@login_required
def expense_list():
    rows = ExpenseEntry.query.filter_by(company_id=current_user.company_id).order_by(ExpenseEntry.id.desc()).all()
    return render_template("general/expense_list.html", rows=rows)


@bp.route("/expenses/new", methods=["GET", "POST"])
@login_required
def expense_new():
    accounts = _accounts()
    if request.method == "POST":
        expense_account_id = int(request.form["expense_account_id"])
        paid_from_account_id = int(request.form["paid_from_account_id"])
        amount = Decimal(request.form["amount"])

        expense = ExpenseEntry(
            company_id=current_user.company_id,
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


# ---------------- Fund Transfer ----------------
@bp.route("/fund-transfers")
@login_required
def fund_transfer_list():
    rows = FundTransfer.query.filter_by(company_id=current_user.company_id).order_by(FundTransfer.id.desc()).all()
    return render_template("general/fund_transfer_list.html", rows=rows)


@bp.route("/fund-transfers/new", methods=["GET", "POST"])
@login_required
def fund_transfer_new():
    accounts = _accounts()
    if request.method == "POST":
        from_account_id = int(request.form["from_account_id"])
        to_account_id = int(request.form["to_account_id"])
        amount = Decimal(request.form["amount"])

        ft = FundTransfer(
            company_id=current_user.company_id,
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
