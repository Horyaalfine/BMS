from datetime import datetime
from decimal import Decimal

from sqlalchemy import func

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, CONTROL_SUPPLIER, CONTROL_STOCK, CONTROL_BANK, CONTROL_CASH
from app.models.gl import JournalEntry
from app.models.masters import Supplier, Item, StockLocation
from app.models.purchase import PurchaseInvoice, PurchaseInvoiceLine, Payment, POSTED, DRAFT
from app.models.returns import PurchaseReturn, PurchaseReturnLine
from app.models.pipeline import PurchaseOrder, PurchaseOrderLine, OPEN, CONVERTED
from app.models.tenant import ROLE_ADMIN, ROLE_ACCOUNTS, ROLE_WAREHOUSE
from app.services import gl_service, stock_service
from app.services.numbering import next_number
from app.utils import require_role, render_printable, age_label

bp = Blueprint("purchase", __name__)


def _purchase_invoice_in_use(invoice_id):
    """True if a Payment or Purchase Return already references this
    invoice — in that case it can no longer be safely edited/deleted."""
    return (
        Payment.query.filter_by(invoice_id=invoice_id).first() is not None
        or PurchaseReturn.query.filter_by(purchase_invoice_id=invoice_id).first() is not None
    )


def _reverse_purchase_invoice_postings(invoice, reason):
    """Reverse this invoice's GL journal entry and undo its stock-in
    movements, without touching the invoice row or its lines. Call this
    BEFORE changing/deleting invoice.lines or invoice.location_id."""
    if invoice.journal_entry_id:
        entry = JournalEntry.query.get(invoice.journal_entry_id)
        if entry and not entry.is_reversed:
            gl_service.reverse_journal(entry, narration=f"{reason} {invoice.number}", created_by=current_user.id)
    for line in invoice.lines:
        base_landed_cost = line.landed_unit_cost * invoice.fx_rate
        stock_service.move_stock(
            invoice.company_id, line.item_id, invoice.location_id, "out", "purchase_reversal",
            line.qty, base_landed_cost, source_id=invoice.id,
        )


@bp.route("/invoices")
@login_required
def invoice_list():
    q = PurchaseInvoice.query.filter_by(company_id=current_user.company_id)

    supplier_id = request.args.get("supplier_id", type=int)
    status = request.args.get("status") or ""
    pay_status = request.args.get("pay_status") or ""
    date_from = request.args.get("date_from") or ""
    date_to = request.args.get("date_to") or ""
    search = (request.args.get("q") or "").strip()

    if supplier_id:
        q = q.filter(PurchaseInvoice.supplier_id == supplier_id)
    if status:
        q = q.filter(PurchaseInvoice.status == status)
    if date_from:
        q = q.filter(PurchaseInvoice.date >= date_from)
    if date_to:
        q = q.filter(PurchaseInvoice.date <= date_to)
    if search:
        like = f"%{search}%"
        q = q.filter(db.or_(PurchaseInvoice.number.ilike(like), PurchaseInvoice.supplier_ref.ilike(like)))

    rows = q.order_by(PurchaseInvoice.id.desc()).all()

    # Paid amount per invoice — one grouped query instead of N+1.
    paid_by_invoice = {}
    if rows:
        paid_rows = (
            db.session.query(Payment.invoice_id, func.sum(Payment.amount))
            .filter(Payment.invoice_id.in_([r.id for r in rows]))
            .group_by(Payment.invoice_id).all()
        )
        paid_by_invoice = {inv_id: amount for inv_id, amount in paid_rows}

    def _pay_status(inv):
        paid = paid_by_invoice.get(inv.id, Decimal("0"))
        if inv.total <= 0:
            return "unpaid"
        if paid <= 0:
            return "unpaid"
        if paid >= inv.total:
            return "paid"
        return "partial"

    if pay_status:
        rows = [r for r in rows if _pay_status(r) == pay_status]

    suppliers = Supplier.query.filter_by(company_id=current_user.company_id).order_by(Supplier.name).all()

    return render_template(
        "purchase/invoice_list.html", rows=rows, suppliers=suppliers,
        paid_by_invoice=paid_by_invoice, pay_status_of=_pay_status, age_label=age_label,
        filters={
            "supplier_id": supplier_id, "status": status, "pay_status": pay_status,
            "date_from": date_from, "date_to": date_to, "q": search,
        },
    )


@bp.route("/invoices/new", methods=["GET", "POST"])
@login_required
def invoice_new():
    suppliers = Supplier.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Supplier.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(company_id=current_user.company_id).all()
    # Outstanding balance per supplier — owed is -partner_balance (dr - cr;
    # a supplier is credit-normal, so what we owe them is the negation).
    supplier_balances = {
        s.id: -gl_service.partner_balance(current_user.company_id, "supplier", s.id) for s in suppliers
    }

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
        supplier_id = int(request.form["supplier_id"])
        location_id = int(request.form["location_id"])
        currency_code = request.form.get("currency_code") or current_user.company.base_currency
        fx_rate = Decimal(request.form.get("fx_rate") or 1)
        # Transport/Freight and Other charges are no longer entered on the
        # Purchase Invoice itself — they're added afterwards via the
        # Landed Cost Voucher, which apportions them across stock and
        # adjusts item cost without having to edit/reverse the invoice.
        transport_amount = Decimal("0")
        other_charges = Decimal("0")

        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        costs = request.form.getlist("unit_cost")
        vats = request.form.getlist("vat_rate")

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("purchase.invoice_new"))

        invoice = PurchaseInvoice(
            company_id=current_user.company_id,
            number=next_number(PurchaseInvoice, current_user.company_id, "purchase_invoice"),
            supplier_ref=request.form.get("supplier_ref"),
            date=datetime.utcnow().date(),
            supplier_id=supplier_id,
            location_id=location_id,
            currency_code=currency_code,
            fx_rate=fx_rate,
            transport_amount=transport_amount,
            other_charges=other_charges,
            created_by=current_user.id,
        )
        db.session.add(invoice)
        db.session.flush()

        line_data = []
        subtotal = Decimal("0")
        vat_total = Decimal("0")
        for iid, qty, cost, vat in zip(item_ids, qtys, costs, vats):
            qty = Decimal(qty)
            cost = Decimal(cost)
            vat_rate = Decimal(vat or 0)
            amount = qty * cost
            vat_amt = amount * vat_rate / 100
            subtotal += amount
            vat_total += vat_amt
            line_data.append({"item_id": int(iid), "qty": qty, "cost": cost, "vat_rate": vat_rate, "amount": amount})

        extra_landed = transport_amount + other_charges
        for ld in line_data:
            share = (ld["amount"] / subtotal * extra_landed) if subtotal else Decimal("0")
            landed_unit_cost = ld["cost"] + (share / ld["qty"] if ld["qty"] else Decimal("0"))
            db.session.add(PurchaseInvoiceLine(
                invoice_id=invoice.id, item_id=ld["item_id"], qty=ld["qty"], unit_cost=ld["cost"],
                vat_rate=ld["vat_rate"], amount=ld["amount"], landed_unit_cost=landed_unit_cost,
            ))
            # base-currency landed cost per unit, for stock valuation
            base_landed_cost = landed_unit_cost * fx_rate
            stock_service.move_stock(
                current_user.company_id, ld["item_id"], location_id, "in", "purchase_receipt",
                ld["qty"], base_landed_cost, source_id=invoice.id,
            )
            # keep item master cost_price roughly current (simple last-cost update)
            item = Item.query.get(ld["item_id"])
            item.cost_price = base_landed_cost

        total = subtotal + vat_total + extra_landed
        invoice.subtotal = subtotal
        invoice.vat_amount = vat_total
        invoice.total = total
        invoice.status = POSTED

        supplier_ctrl = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_SUPPLIER).first()
        stock_acct = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_STOCK).first()
        vat_input = Account.query.filter_by(company_id=current_user.company_id, code="1300").first()

        base_stock_value = (subtotal + extra_landed) * fx_rate
        base_vat = vat_total * fx_rate

        lines = [
            gl_service.dr(stock_acct.id, base_stock_value, memo=f"Goods received {invoice.number}"),
        ]
        if base_vat:
            lines.append(gl_service.dr(vat_input.id, base_vat, memo=f"VAT on {invoice.number}"))
        lines.append(gl_service.cr(
            supplier_ctrl.id, total, currency_code=currency_code, fx_rate=fx_rate,
            partner_type="supplier", partner_id=supplier_id, memo=f"Purchase invoice {invoice.number}",
        ))
        entry = gl_service.post_journal(
            current_user.company_id, invoice.date, "purchase_invoice", lines,
            narration=f"Purchase invoice {invoice.number}", source_id=invoice.id, created_by=current_user.id,
        )
        invoice.journal_entry_id = entry.id

        db.session.commit()
        flash(f"Purchase invoice {invoice.number} posted.", "success")
        return redirect(url_for("purchase.invoice_view", invoice_id=invoice.id))

    return render_template(
        "purchase/invoice_form.html", suppliers=suppliers, items=items, locations=locations,
        supplier_balances=supplier_balances,
    )


@bp.route("/invoices/<int:invoice_id>")
@login_required
def invoice_view(invoice_id):
    invoice = PurchaseInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    can_edit = not _purchase_invoice_in_use(invoice_id)
    return render_template("purchase/invoice_view.html", invoice=invoice, can_edit=can_edit)


@bp.route("/invoices/<int:invoice_id>/edit", methods=["GET", "POST"])
@login_required
def invoice_edit(invoice_id):
    invoice = PurchaseInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if _purchase_invoice_in_use(invoice_id):
        flash("This invoice has a payment or return against it, so it can no longer be edited.", "danger")
        return redirect(url_for("purchase.invoice_view", invoice_id=invoice.id))

    suppliers = Supplier.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Supplier.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(company_id=current_user.company_id).all()
    supplier_balances = {
        s.id: -gl_service.partner_balance(current_user.company_id, "supplier", s.id) for s in suppliers
    }

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
        supplier_id = int(request.form["supplier_id"])
        location_id = int(request.form["location_id"])
        currency_code = request.form.get("currency_code") or current_user.company.base_currency
        fx_rate = Decimal(request.form.get("fx_rate") or 1)
        # Transport/Freight and Other charges are no longer edited here —
        # preserve whatever the invoice already carries (0 for anything
        # created after this change; a pre-existing value for an older
        # invoice that had them entered directly) so editing other fields
        # doesn't silently wipe out a historical landed-cost allocation.
        transport_amount = invoice.transport_amount or Decimal("0")
        other_charges = invoice.other_charges or Decimal("0")

        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        costs = request.form.getlist("unit_cost")
        vats = request.form.getlist("vat_rate")

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("purchase.invoice_edit", invoice_id=invoice.id))

        # Reverse the original GL postings and stock movements first, while
        # invoice.location_id / invoice.lines / invoice.fx_rate still
        # reflect the old version.
        _reverse_purchase_invoice_postings(invoice, "Edit reversal of")
        for line in list(invoice.lines):
            db.session.delete(line)
        db.session.flush()

        invoice.supplier_id = supplier_id
        invoice.location_id = location_id
        invoice.supplier_ref = request.form.get("supplier_ref")
        invoice.currency_code = currency_code
        invoice.fx_rate = fx_rate
        invoice.transport_amount = transport_amount
        invoice.other_charges = other_charges
        # narration is no longer editable on this form — preserved as-is

        line_data = []
        subtotal = Decimal("0")
        vat_total = Decimal("0")
        for iid, qty, cost, vat in zip(item_ids, qtys, costs, vats):
            qty = Decimal(qty)
            cost = Decimal(cost)
            vat_rate = Decimal(vat or 0)
            amount = qty * cost
            vat_amt = amount * vat_rate / 100
            subtotal += amount
            vat_total += vat_amt
            line_data.append({"item_id": int(iid), "qty": qty, "cost": cost, "vat_rate": vat_rate, "amount": amount})

        extra_landed = transport_amount + other_charges
        for ld in line_data:
            share = (ld["amount"] / subtotal * extra_landed) if subtotal else Decimal("0")
            landed_unit_cost = ld["cost"] + (share / ld["qty"] if ld["qty"] else Decimal("0"))
            db.session.add(PurchaseInvoiceLine(
                invoice_id=invoice.id, item_id=ld["item_id"], qty=ld["qty"], unit_cost=ld["cost"],
                vat_rate=ld["vat_rate"], amount=ld["amount"], landed_unit_cost=landed_unit_cost,
            ))
            base_landed_cost = landed_unit_cost * fx_rate
            stock_service.move_stock(
                current_user.company_id, ld["item_id"], location_id, "in", "purchase_receipt",
                ld["qty"], base_landed_cost, source_id=invoice.id,
            )
            item = Item.query.get(ld["item_id"])
            item.cost_price = base_landed_cost

        total = subtotal + vat_total + extra_landed
        invoice.subtotal = subtotal
        invoice.vat_amount = vat_total
        invoice.total = total
        invoice.status = POSTED

        supplier_ctrl = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_SUPPLIER).first()
        stock_acct = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_STOCK).first()
        vat_input = Account.query.filter_by(company_id=current_user.company_id, code="1300").first()

        base_stock_value = (subtotal + extra_landed) * fx_rate
        base_vat = vat_total * fx_rate

        lines = [
            gl_service.dr(stock_acct.id, base_stock_value, memo=f"Goods received {invoice.number} (edited)"),
        ]
        if base_vat:
            lines.append(gl_service.dr(vat_input.id, base_vat, memo=f"VAT on {invoice.number} (edited)"))
        lines.append(gl_service.cr(
            supplier_ctrl.id, total, currency_code=currency_code, fx_rate=fx_rate,
            partner_type="supplier", partner_id=supplier_id, memo=f"Purchase invoice {invoice.number} (edited)",
        ))
        entry = gl_service.post_journal(
            current_user.company_id, invoice.date, "purchase_invoice", lines,
            narration=f"Purchase invoice {invoice.number} (edited)", source_id=invoice.id, created_by=current_user.id,
        )
        invoice.journal_entry_id = entry.id

        db.session.commit()
        flash(f"Purchase invoice {invoice.number} updated.", "success")
        return redirect(url_for("purchase.invoice_view", invoice_id=invoice.id))

    return render_template(
        "purchase/invoice_form.html", suppliers=suppliers, items=items, locations=locations, invoice=invoice,
        supplier_balances=supplier_balances,
    )


@bp.route("/invoices/<int:invoice_id>/delete", methods=["POST"])
@login_required
def invoice_delete(invoice_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
    invoice = PurchaseInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if _purchase_invoice_in_use(invoice_id):
        flash("This invoice has a payment or return against it, so it cannot be deleted.", "danger")
        return redirect(url_for("purchase.invoice_view", invoice_id=invoice.id))

    number = invoice.number
    _reverse_purchase_invoice_postings(invoice, "Deletion reversal of")
    db.session.delete(invoice)
    db.session.commit()
    flash(f"Purchase invoice {number} deleted. Its ledger and stock effects have been reversed.", "success")
    return redirect(url_for("purchase.invoice_list"))


# ---------------- Supplier Payment ----------------
@bp.route("/payments")
@login_required
def payment_list():
    rows = Payment.query.filter_by(company_id=current_user.company_id).order_by(Payment.id.desc()).all()
    return render_template("purchase/payment_list.html", rows=rows)


@bp.route("/payments/new", methods=["GET", "POST"])
@login_required
def payment_new():
    suppliers = Supplier.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Supplier.name).all()
    cash_bank = Account.query.filter(
        Account.company_id == current_user.company_id,
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
        supplier_id = int(request.form["supplier_id"])
        paid_from_account_id = int(request.form["paid_from_account_id"])
        amount = Decimal(request.form["amount"])
        invoice_id = request.form.get("invoice_id") or None

        payment = Payment(
            company_id=current_user.company_id,
            number=next_number(Payment, current_user.company_id, "payment"),
            date=datetime.utcnow().date(),
            supplier_id=supplier_id,
            paid_from_account_id=paid_from_account_id,
            invoice_id=int(invoice_id) if invoice_id else None,
            amount=amount,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(payment)
        db.session.flush()

        supplier_ctrl = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_SUPPLIER).first()
        lines = [
            gl_service.dr(supplier_ctrl.id, amount, partner_type="supplier", partner_id=supplier_id, memo=f"Payment {payment.number}"),
            gl_service.cr(paid_from_account_id, amount, memo=f"Payment {payment.number}"),
        ]
        entry = gl_service.post_journal(
            current_user.company_id, payment.date, "payment", lines,
            narration=f"Payment {payment.number}", source_id=payment.id, created_by=current_user.id,
        )
        payment.journal_entry_id = entry.id
        db.session.commit()
        flash(f"Payment {payment.number} posted.", "success")
        return redirect(url_for("purchase.payment_list"))

    return render_template("purchase/payment_form.html", suppliers=suppliers, cash_bank=cash_bank)


@bp.route("/payments/<int:payment_id>")
@login_required
def payment_view(payment_id):
    payment = Payment.query.filter_by(id=payment_id, company_id=current_user.company_id).first_or_404()
    return render_template("purchase/payment_view.html", payment=payment)


@bp.route("/payments/<int:payment_id>/print")
@login_required
def payment_print(payment_id):
    payment = Payment.query.filter_by(id=payment_id, company_id=current_user.company_id).first_or_404()
    return render_printable(
        "purchase/payment_print.html", payment=payment,
        pdf_url=url_for("purchase.payment_pdf", payment_id=payment.id),
        back_url=url_for("purchase.payment_view", payment_id=payment.id),
    )


@bp.route("/payments/<int:payment_id>/pdf")
@login_required
def payment_pdf(payment_id):
    payment = Payment.query.filter_by(id=payment_id, company_id=current_user.company_id).first_or_404()
    return render_printable(
        "purchase/payment_print.html", pdf=True, payment=payment,
        pdf_filename=f"Payment-{payment.number}.pdf",
    )


# ---------------- Purchase Return (Debit Note) ----------------
@bp.route("/returns")
@login_required
def return_list():
    rows = PurchaseReturn.query.filter_by(company_id=current_user.company_id).order_by(PurchaseReturn.id.desc()).all()
    return render_template("purchase/return_list.html", rows=rows)


@bp.route("/returns/new", methods=["GET", "POST"])
@login_required
def return_new():
    suppliers = Supplier.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Supplier.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(company_id=current_user.company_id).all()
    invoices = (
        PurchaseInvoice.query.filter_by(company_id=current_user.company_id, status=POSTED)
        .order_by(PurchaseInvoice.id.desc()).limit(200).all()
    )

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
        supplier_id = int(request.form["supplier_id"])
        location_id = int(request.form["location_id"])
        purchase_invoice_id = request.form.get("purchase_invoice_id") or None
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        costs = request.form.getlist("unit_cost")
        vats = request.form.getlist("vat_rate")

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("purchase.return_new"))

        debit_note = PurchaseReturn(
            company_id=current_user.company_id,
            number=next_number(PurchaseReturn, current_user.company_id, "purchase_return"),
            date=datetime.utcnow().date(),
            supplier_id=supplier_id,
            purchase_invoice_id=int(purchase_invoice_id) if purchase_invoice_id else None,
            location_id=location_id,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(debit_note)
        db.session.flush()

        subtotal = Decimal("0")
        vat_total = Decimal("0")

        for iid, qty, cost, vat in zip(item_ids, qtys, costs, vats):
            qty = Decimal(qty)
            cost = Decimal(cost)
            vat_rate = Decimal(vat or 0)
            amount = qty * cost
            vat_amt = amount * vat_rate / 100
            subtotal += amount
            vat_total += vat_amt

            stock_service.move_stock(
                current_user.company_id, int(iid), location_id, "out", "purchase_return", qty, cost,
                source_id=debit_note.id,
            )
            db.session.add(PurchaseReturnLine(
                return_id=debit_note.id, item_id=int(iid), qty=qty, unit_cost=cost,
                vat_rate=vat_rate, amount=amount,
            ))

        total = subtotal + vat_total
        debit_note.subtotal = subtotal
        debit_note.vat_amount = vat_total
        debit_note.total = total
        debit_note.status = POSTED

        supplier_ctrl = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_SUPPLIER).first()
        stock_acct = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_STOCK).first()
        vat_input = Account.query.filter_by(company_id=current_user.company_id, code="1300").first()

        lines = [
            gl_service.dr(supplier_ctrl.id, total, partner_type="supplier", partner_id=supplier_id, memo=f"Purchase return {debit_note.number}"),
            gl_service.cr(stock_acct.id, subtotal, memo=f"Stock returned {debit_note.number}"),
        ]
        if vat_total:
            lines.append(gl_service.cr(vat_input.id, vat_total, memo=f"VAT reversed {debit_note.number}"))

        entry = gl_service.post_journal(
            current_user.company_id, debit_note.date, "purchase_return", lines,
            narration=f"Purchase return {debit_note.number}", source_id=debit_note.id, created_by=current_user.id,
        )
        debit_note.journal_entry_id = entry.id

        db.session.commit()
        flash(f"Purchase return {debit_note.number} posted.", "success")
        return redirect(url_for("purchase.return_list"))

    return render_template(
        "purchase/return_form.html", suppliers=suppliers, items=items, locations=locations, invoices=invoices
    )


# ---------------- Purchase Order ----------------
@bp.route("/orders")
@login_required
def order_list():
    rows = PurchaseOrder.query.filter_by(company_id=current_user.company_id).order_by(PurchaseOrder.id.desc()).all()
    return render_template("purchase/order_list.html", rows=rows)


@bp.route("/orders/new", methods=["GET", "POST"])
@login_required
def order_new():
    suppliers = Supplier.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Supplier.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
        supplier_id = int(request.form["supplier_id"])
        expected_date = request.form.get("expected_date") or None
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        costs = request.form.getlist("unit_cost")
        vats = request.form.getlist("vat_rate")

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("purchase.order_new"))

        po = PurchaseOrder(
            company_id=current_user.company_id,
            number=next_number(PurchaseOrder, current_user.company_id, "purchase_order"),
            date=datetime.utcnow().date(),
            supplier_id=supplier_id,
            expected_date=datetime.strptime(expected_date, "%Y-%m-%d").date() if expected_date else None,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(po)
        db.session.flush()

        subtotal = Decimal("0")
        vat_total = Decimal("0")
        for iid, qty, cost, vat in zip(item_ids, qtys, costs, vats):
            qty = Decimal(qty)
            cost = Decimal(cost)
            vat_rate = Decimal(vat or 0)
            amount = qty * cost
            subtotal += amount
            vat_total += amount * vat_rate / 100
            db.session.add(PurchaseOrderLine(
                purchase_order_id=po.id, item_id=int(iid), qty=qty, unit_cost=cost,
                vat_rate=vat_rate, amount=amount,
            ))

        po.subtotal = subtotal
        po.vat_amount = vat_total
        po.total = subtotal + vat_total
        db.session.commit()
        flash(f"Purchase order {po.number} saved.", "success")
        return redirect(url_for("purchase.order_view", order_id=po.id))

    return render_template("purchase/order_form.html", suppliers=suppliers, items=items)


@bp.route("/orders/<int:order_id>")
@login_required
def order_view(order_id):
    po = PurchaseOrder.query.filter_by(id=order_id, company_id=current_user.company_id).first_or_404()
    locations = StockLocation.query.filter_by(company_id=current_user.company_id).all()
    return render_template("purchase/order_view.html", po=po, locations=locations)


@bp.route("/orders/<int:order_id>/convert", methods=["POST"])
@login_required
def order_to_invoice(order_id):
    """Convert an open Purchase Order into a posted Purchase Invoice when
    the goods actually arrive — records stock receipt and posts the GL
    exactly as a normal purchase invoice would."""
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
    po = PurchaseOrder.query.filter_by(id=order_id, company_id=current_user.company_id).first_or_404()
    if po.status != OPEN:
        flash("This purchase order has already been converted or cancelled.", "danger")
        return redirect(url_for("purchase.order_view", order_id=po.id))

    location_id = int(request.form["location_id"])
    # Transport/Freight and Other charges are entered later via the Landed
    # Cost Voucher, not at conversion time.
    transport_amount = Decimal("0")
    other_charges = Decimal("0")

    invoice = PurchaseInvoice(
        company_id=current_user.company_id,
        number=next_number(PurchaseInvoice, current_user.company_id, "purchase_invoice"),
        date=datetime.utcnow().date(),
        supplier_id=po.supplier_id,
        location_id=location_id,
        currency_code=po.currency_code,
        fx_rate=Decimal("1"),
        transport_amount=transport_amount,
        other_charges=other_charges,
        narration=f"From purchase order {po.number}",
        created_by=current_user.id,
    )
    db.session.add(invoice)
    db.session.flush()

    line_data = []
    subtotal = Decimal("0")
    vat_total = Decimal("0")
    for l in po.lines:
        amount = l.qty * l.unit_cost
        subtotal += amount
        vat_total += amount * l.vat_rate / 100
        line_data.append({"item_id": l.item_id, "qty": l.qty, "cost": l.unit_cost, "vat_rate": l.vat_rate, "amount": amount})

    extra_landed = transport_amount + other_charges
    for ld in line_data:
        share = (ld["amount"] / subtotal * extra_landed) if subtotal else Decimal("0")
        landed_unit_cost = ld["cost"] + (share / ld["qty"] if ld["qty"] else Decimal("0"))
        db.session.add(PurchaseInvoiceLine(
            invoice_id=invoice.id, item_id=ld["item_id"], qty=ld["qty"], unit_cost=ld["cost"],
            vat_rate=ld["vat_rate"], amount=ld["amount"], landed_unit_cost=landed_unit_cost,
        ))
        stock_service.move_stock(
            current_user.company_id, ld["item_id"], location_id, "in", "purchase_receipt",
            ld["qty"], landed_unit_cost, source_id=invoice.id,
        )
        item = Item.query.get(ld["item_id"])
        item.cost_price = landed_unit_cost

    total = subtotal + vat_total + extra_landed
    invoice.subtotal = subtotal
    invoice.vat_amount = vat_total
    invoice.total = total
    invoice.status = POSTED

    supplier_ctrl = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_SUPPLIER).first()
    stock_acct = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_STOCK).first()
    vat_input = Account.query.filter_by(company_id=current_user.company_id, code="1300").first()

    base_stock_value = subtotal + extra_landed

    lines = [gl_service.dr(stock_acct.id, base_stock_value, memo=f"Goods received {invoice.number}")]
    if vat_total:
        lines.append(gl_service.dr(vat_input.id, vat_total, memo=f"VAT on {invoice.number}"))
    lines.append(gl_service.cr(
        supplier_ctrl.id, total, partner_type="supplier", partner_id=po.supplier_id,
        memo=f"Purchase invoice {invoice.number}",
    ))
    entry = gl_service.post_journal(
        current_user.company_id, invoice.date, "purchase_invoice", lines,
        narration=f"Purchase invoice {invoice.number} (from order {po.number})",
        source_id=invoice.id, created_by=current_user.id,
    )
    invoice.journal_entry_id = entry.id
    po.status = CONVERTED
    po.purchase_invoice_id = invoice.id

    db.session.commit()
    flash(f"Purchase order {po.number} converted to invoice {invoice.number}.", "success")
    return redirect(url_for("purchase.invoice_view", invoice_id=invoice.id))
