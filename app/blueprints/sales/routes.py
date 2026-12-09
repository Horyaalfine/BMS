from datetime import datetime
from decimal import Decimal

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, CONTROL_CUSTOMER, CONTROL_BANK, CONTROL_CASH, CONTROL_STOCK
from app.models.masters import Customer, Item, StockLocation
from app.models.sales import SalesInvoice, SalesInvoiceLine, Receipt, DRAFT, POSTED
from app.services import gl_service, stock_service
from app.services.numbering import next_number

bp = Blueprint("sales", __name__)


def _control_account(control_type):
    return Account.query.filter_by(company_id=current_user.company_id, control_type=control_type).first()


# ---------------- Sales Invoice ----------------
@bp.route("/invoices")
@login_required
def invoice_list():
    rows = (
        SalesInvoice.query.filter_by(company_id=current_user.company_id)
        .order_by(SalesInvoice.id.desc()).all()
    )
    return render_template("sales/invoice_list.html", rows=rows)


@bp.route("/invoices/new", methods=["GET", "POST"])
@login_required
def invoice_new():
    customers = Customer.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Customer.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(company_id=current_user.company_id).all()
    cash_bank = Account.query.filter(
        Account.company_id == current_user.company_id,
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()

    if request.method == "POST":
        customer_id = int(request.form["customer_id"])
        location_id = int(request.form["location_id"])
        is_credit = request.form.get("is_credit") == "on"
        payment_account_id = request.form.get("payment_account_id")
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        prices = request.form.getlist("unit_price")
        vats = request.form.getlist("vat_rate")

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("sales.invoice_new"))
        if not is_credit and not payment_account_id:
            flash("Select a bank/cash account for a cash sale.", "danger")
            return redirect(url_for("sales.invoice_new"))

        invoice = SalesInvoice(
            company_id=current_user.company_id,
            number=next_number(SalesInvoice, current_user.company_id, "sales_invoice"),
            date=datetime.utcnow().date(),
            customer_id=customer_id,
            location_id=location_id,
            is_credit=is_credit,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(invoice)
        db.session.flush()

        subtotal = Decimal("0")
        vat_total = Decimal("0")
        cogs_total = Decimal("0")

        for iid, qty, price, vat in zip(item_ids, qtys, prices, vats):
            item = Item.query.get(int(iid))
            qty = Decimal(qty)
            price = Decimal(price)
            vat_rate = Decimal(vat or 0)
            amount = qty * price
            vat_amt = amount * vat_rate / 100

            stock_entry = stock_service.move_stock(
                current_user.company_id, item.id, location_id, "out", "sale", qty, None,
                source_id=invoice.id,
            )
            cogs_total += stock_entry.value

            db.session.add(SalesInvoiceLine(
                invoice_id=invoice.id, item_id=item.id, qty=qty, unit_price=price,
                unit_cost=stock_entry.unit_cost, vat_rate=vat_rate, amount=amount,
            ))
            subtotal += amount
            vat_total += vat_amt

        total = subtotal + vat_total
        invoice.subtotal = subtotal
        invoice.vat_amount = vat_total
        invoice.total = total
        invoice.status = POSTED

        customer_ctrl = _control_account(CONTROL_CUSTOMER)
        sales_acct = Account.query.filter_by(company_id=current_user.company_id, code="4000").first()
        vat_output = Account.query.filter_by(company_id=current_user.company_id, code="2200").first()
        cogs_acct = Account.query.filter_by(company_id=current_user.company_id, code="5000").first()
        stock_acct = _control_account(CONTROL_STOCK)

        lines = []
        if is_credit:
            lines.append(gl_service.dr(customer_ctrl.id, total, partner_type="customer", partner_id=customer_id, memo=f"Sales invoice {invoice.number}"))
        else:
            lines.append(gl_service.dr(int(payment_account_id), total, memo=f"Cash sale {invoice.number}"))
        lines.append(gl_service.cr(sales_acct.id, subtotal, memo=f"Sales invoice {invoice.number}"))
        if vat_total:
            lines.append(gl_service.cr(vat_output.id, vat_total, memo=f"VAT on {invoice.number}"))
        if cogs_total:
            lines.append(gl_service.dr(cogs_acct.id, cogs_total, memo=f"COGS {invoice.number}"))
            lines.append(gl_service.cr(stock_acct.id, cogs_total, memo=f"Stock issued {invoice.number}"))

        entry = gl_service.post_journal(
            current_user.company_id, invoice.date, "sales_invoice", lines,
            narration=f"Sales invoice {invoice.number}", source_id=invoice.id, created_by=current_user.id,
        )
        invoice.journal_entry_id = entry.id

        db.session.commit()
        flash(f"Sales invoice {invoice.number} posted.", "success")
        return redirect(url_for("sales.invoice_view", invoice_id=invoice.id))

    return render_template(
        "sales/invoice_form.html", customers=customers, items=items, locations=locations, cash_bank=cash_bank
    )


@bp.route("/invoices/<int:invoice_id>")
@login_required
def invoice_view(invoice_id):
    invoice = SalesInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    return render_template("sales/invoice_view.html", invoice=invoice)


# ---------------- Receipt Entry ----------------
@bp.route("/receipts")
@login_required
def receipt_list():
    rows = Receipt.query.filter_by(company_id=current_user.company_id).order_by(Receipt.id.desc()).all()
    return render_template("sales/receipt_list.html", rows=rows)


@bp.route("/receipts/new", methods=["GET", "POST"])
@login_required
def receipt_new():
    customers = Customer.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Customer.name).all()
    cash_bank = Account.query.filter(
        Account.company_id == current_user.company_id,
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()

    if request.method == "POST":
        customer_id = int(request.form["customer_id"])
        deposit_account_id = int(request.form["deposit_account_id"])
        amount = Decimal(request.form["amount"])
        invoice_id = request.form.get("invoice_id") or None

        receipt = Receipt(
            company_id=current_user.company_id,
            number=next_number(Receipt, current_user.company_id, "receipt"),
            date=datetime.utcnow().date(),
            customer_id=customer_id,
            deposit_account_id=deposit_account_id,
            invoice_id=int(invoice_id) if invoice_id else None,
            amount=amount,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(receipt)
        db.session.flush()

        customer_ctrl = _control_account(CONTROL_CUSTOMER)
        lines = [
            gl_service.dr(deposit_account_id, amount, memo=f"Receipt {receipt.number}"),
            gl_service.cr(customer_ctrl.id, amount, partner_type="customer", partner_id=customer_id, memo=f"Receipt {receipt.number}"),
        ]
        entry = gl_service.post_journal(
            current_user.company_id, receipt.date, "receipt", lines,
            narration=f"Receipt {receipt.number}", source_id=receipt.id, created_by=current_user.id,
        )
        receipt.journal_entry_id = entry.id
        db.session.commit()
        flash(f"Receipt {receipt.number} posted.", "success")
        return redirect(url_for("sales.receipt_list"))

    return render_template("sales/receipt_form.html", customers=customers, cash_bank=cash_bank)
