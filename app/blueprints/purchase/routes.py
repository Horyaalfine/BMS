from datetime import datetime
from decimal import Decimal

from sqlalchemy import func

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, CONTROL_SUPPLIER, CONTROL_STOCK, CONTROL_BANK, CONTROL_CASH
from app.models.gl import JournalEntry, DR, CR
from app.models.masters import Supplier, Item, StockLocation
from app.models.purchase import (
    PurchaseInvoice, PurchaseInvoiceLine, Payment, POSTED, DRAFT, CANCELLED,
    PURCHASE_TYPE_LOCAL, PURCHASE_TYPE_IMPORT,
)
from app.models.returns import PurchaseReturn, PurchaseReturnLine
from app.models.pipeline import PurchaseOrder, PurchaseOrderLine, OPEN, CONVERTED
from app.models.tax import PURCHASE as TAX_PURCHASE
from app.models.tenant import ROLE_ADMIN, ROLE_ACCOUNTS, ROLE_WAREHOUSE
from app.services import gl_service, stock_service, subsidiary_service, tax_service
from app.services.numbering import next_number
from app.utils import require_role, render_printable, age_label

bp = Blueprint("purchase", __name__)


def _purchase_invoice_in_use(invoice_id):
    """True if a (not-cancelled) Payment or Purchase Return already
    references this invoice — in that case it can no longer be safely
    edited/deleted. A cancelled one no longer counts: its effects have
    already been reversed, so it doesn't lock the invoice."""
    return (
        Payment.query.filter_by(invoice_id=invoice_id).filter(Payment.status != CANCELLED).first() is not None
        or PurchaseReturn.query.filter_by(purchase_invoice_id=invoice_id).filter(PurchaseReturn.status != CANCELLED).first() is not None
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
            invoice.company_id, line.item_id, line.location_id or invoice.location_id, "out", "purchase_reversal",
            line.qty, base_landed_cost, source_id=invoice.id,
        )


def _reverse_purchase_return_postings(debit_note, reason):
    """Reverse this debit note's GL journal entry and undo its stock-out
    movement, without touching the row or its lines."""
    if debit_note.journal_entry_id:
        entry = JournalEntry.query.get(debit_note.journal_entry_id)
        if entry and not entry.is_reversed:
            gl_service.reverse_journal(entry, narration=f"{reason} {debit_note.number}", created_by=current_user.id)
    for line in debit_note.lines:
        stock_service.move_stock(
            debit_note.company_id, line.item_id, debit_note.location_id, "in", "purchase_return_reversal",
            line.qty, line.unit_cost, source_id=debit_note.id,
        )


def _split_stock_vs_nonstock_value(line_data, fx_rate):
    """Given the same per-line dicts used to build PurchaseInvoiceLine rows
    (each with item_id/qty/cost/amount and a computed landed_unit_cost),
    split their total landed cost (in base currency) between items that
    are stock-tracked (Item.maintain_stock) and those that aren't — a
    non-stock/service item's cost is a direct expense, never inventory."""
    stock_value = Decimal("0")
    nonstock_value = Decimal("0")
    for ld in line_data:
        item = Item.query.get(ld["item_id"])
        base_landed_cost = ld["landed_unit_cost"] * fx_rate
        value = ld["qty"] * base_landed_cost
        if item is not None and not item.maintain_stock:
            nonstock_value += value
        else:
            stock_value += value
    return stock_value, nonstock_value


def _post_supplier_payment(company_id, supplier_id, paid_from_account_id, amount, invoice_id, narration, created_by):
    """Shared by the standalone Payment form and the Purchase Invoice
    form's "Cash Paid" quick full-payment option."""
    payment = Payment(
        company_id=company_id,
        subsidiary_id=subsidiary_service.active_subsidiary_id(),
        number=next_number(Payment, company_id, "payment"),
        date=datetime.utcnow().date(),
        supplier_id=supplier_id,
        paid_from_account_id=paid_from_account_id,
        invoice_id=invoice_id,
        amount=amount,
        narration=narration,
        created_by=created_by,
    )
    db.session.add(payment)
    db.session.flush()

    # Always called from within a request (the standalone Payment form or
    # the Purchase Invoice form's "Cash Paid" option), so the active
    # subsidiary is the right one regardless of the company_id param.
    supplier_ctrl = Account.query.filter_by(
        subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_SUPPLIER
    ).first()
    lines = [
        gl_service.dr(supplier_ctrl.id, amount, partner_type="supplier", partner_id=supplier_id, memo=f"Payment {payment.number}"),
        gl_service.cr(paid_from_account_id, amount, memo=f"Payment {payment.number}"),
    ]
    entry = gl_service.post_journal(
        company_id, payment.date, "payment", lines,
        narration=f"Payment {payment.number}", source_id=payment.id, created_by=created_by,
    )
    payment.journal_entry_id = entry.id
    return payment


@bp.route("/invoices")
@login_required
def invoice_list():
    q = PurchaseInvoice.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id())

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

    # Real "PO No." for an invoice that came from converting a Purchase
    # Order — PurchaseOrder.purchase_invoice_id is the only place that
    # link lives; there's no such column on PurchaseInvoice itself, so
    # this is looked up rather than guessed from another field.
    po_number_by_invoice = {}
    if rows:
        po_rows = (
            db.session.query(PurchaseOrder.purchase_invoice_id, PurchaseOrder.number)
            .filter(PurchaseOrder.purchase_invoice_id.in_([r.id for r in rows]))
            .all()
        )
        po_number_by_invoice = {inv_id: number for inv_id, number in po_rows}

    suppliers = Supplier.query.filter_by(company_id=current_user.company_id).order_by(Supplier.name).all()

    return render_template(
        "purchase/invoice_list.html", rows=rows, suppliers=suppliers,
        paid_by_invoice=paid_by_invoice, pay_status_of=_pay_status, age_label=age_label,
        po_number_by_invoice=po_number_by_invoice,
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
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
    # Outstanding balance per supplier — owed is -partner_balance (dr - cr;
    # a supplier is credit-normal, so what we owe them is the negation).
    supplier_balances = {
        s.id: -gl_service.partner_balance(subsidiary_service.active_subsidiary_id(), "supplier", s.id) for s in suppliers
    }

    cash_bank = Account.query.filter(
        Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()
    tax_templates = tax_service.active_templates(current_user.company_id, TAX_PURCHASE)

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
        supplier_id = int(request.form["supplier_id"])
        location_id = int(request.form["location_id"])
        currency_code = request.form.get("currency_code") or current_user.company.base_currency
        fx_rate = Decimal(request.form.get("fx_rate") or 1)
        purchase_type = request.form.get("purchase_type") or PURCHASE_TYPE_LOCAL
        if purchase_type not in (PURCHASE_TYPE_LOCAL, PURCHASE_TYPE_IMPORT):
            purchase_type = PURCHASE_TYPE_LOCAL
        payment_terms_days = int(request.form.get("payment_terms_days") or 0)
        cash_paid = request.form.get("cash_paid") == "on"
        paid_from_account_id = request.form.get("paid_from_account_id") or None
        header_tax_template = tax_service.get_template(request.form.get("header_tax_template_id"), current_user.company_id)
        # Transport/Freight and Other charges are no longer entered on the
        # Purchase Invoice itself — they're added afterwards via the
        # Landed Cost Voucher, which apportions them across stock and
        # adjusts item cost without having to edit/reverse the invoice.
        transport_amount = Decimal("0")
        other_charges = Decimal("0")

        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        costs = request.form.getlist("unit_cost")
        # tax_template_id is what the (new) form posts per line; vat_rate is
        # the old free-typed percentage, kept as a per-line fallback for any
        # caller that still posts it (and used whenever a line's own
        # tax_template_id is blank/unselected, e.g. "— none —") -- posted,
        # exactly as before, to the hardcoded VAT Input account rather than
        # a resolved per-template one, since there's no template to resolve.
        vats = request.form.getlist("vat_rate") or ([""] * len(item_ids))
        line_tax_template_ids = request.form.getlist("tax_template_id") or ([""] * len(item_ids))
        # Per-line Accepted/Target Warehouse -- blank means "use the
        # invoice header's own Branch", exactly as before this field existed.
        line_location_ids = request.form.getlist("line_location_id") or ([""] * len(item_ids))

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("purchase.invoice_new"))

        if cash_paid and not paid_from_account_id:
            flash("Pick which cash/bank account the invoice was paid from.", "danger")
            return redirect(url_for("purchase.invoice_new"))

        invoice = PurchaseInvoice(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(PurchaseInvoice, current_user.company_id, "purchase_invoice"),
            supplier_ref=request.form.get("supplier_ref"),
            date=datetime.utcnow().date(),
            supplier_id=supplier_id,
            location_id=location_id,
            currency_code=currency_code,
            fx_rate=fx_rate,
            purchase_type=purchase_type,
            payment_terms_days=payment_terms_days,
            transport_amount=transport_amount,
            other_charges=other_charges,
            tax_template_id=header_tax_template.id if header_tax_template else None,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(invoice)
        db.session.flush()

        line_data = []
        subtotal = Decimal("0")
        vat_total = Decimal("0")
        tax_breakdown = []
        legacy_vat_total = Decimal("0")
        for iid, qty, cost, vat, tpl_id, line_loc in zip(item_ids, qtys, costs, vats, line_tax_template_ids, line_location_ids):
            qty = Decimal(qty)
            cost = Decimal(cost)
            amount = qty * cost
            line_tpl = tax_service.get_template(tpl_id, current_user.company_id)
            if line_tpl:
                vat_amt = tax_service.tax_amount_for_line(line_tpl, amount)
                # Document-currency breakdown now; converted to base currency
                # (like every other GL amount below) just before posting.
                tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, amount))
                vat_rate = line_tpl.total_rate
            else:
                vat_rate = Decimal(vat or 0)
                vat_amt = amount * vat_rate / 100
                legacy_vat_total += vat_amt
            subtotal += amount
            vat_total += vat_amt
            line_data.append({
                "item_id": int(iid), "qty": qty, "cost": cost, "vat_rate": vat_rate, "amount": amount,
                "tax_template_id": line_tpl.id if line_tpl else None,
                "location_id": int(line_loc) if line_loc else None,
            })

        extra_landed = transport_amount + other_charges
        for ld in line_data:
            share = (ld["amount"] / subtotal * extra_landed) if subtotal else Decimal("0")
            landed_unit_cost = ld["cost"] + (share / ld["qty"] if ld["qty"] else Decimal("0"))
            ld["landed_unit_cost"] = landed_unit_cost
            db.session.add(PurchaseInvoiceLine(
                invoice_id=invoice.id, item_id=ld["item_id"], qty=ld["qty"], unit_cost=ld["cost"],
                tax_template_id=ld["tax_template_id"], location_id=ld["location_id"],
                vat_rate=ld["vat_rate"], amount=ld["amount"], landed_unit_cost=landed_unit_cost,
            ))
            # base-currency landed cost per unit, for stock valuation
            base_landed_cost = landed_unit_cost * fx_rate
            stock_service.move_stock(
                current_user.company_id, ld["item_id"], ld["location_id"] or location_id, "in", "purchase_receipt",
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

        supplier_ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_SUPPLIER).first()
        stock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_STOCK).first()
        nonstock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5050").first()

        stock_value, nonstock_value = _split_stock_vs_nonstock_value(line_data, fx_rate)
        base_tax_breakdown = [(component, amount * fx_rate) for component, amount in tax_breakdown]
        base_legacy_vat = legacy_vat_total * fx_rate

        lines = []
        if stock_value:
            lines.append(gl_service.dr(stock_acct.id, stock_value, memo=f"Goods received {invoice.number}"))
        if nonstock_value:
            lines.append(gl_service.dr(nonstock_acct.id, nonstock_value, memo=f"Non-stock purchase {invoice.number}"))
        lines.extend(tax_service.gl_lines_for_tax(base_tax_breakdown, subsidiary_service.active_subsidiary_id(), DR, memo=f"VAT on {invoice.number}"))
        if base_legacy_vat:
            legacy_vat_input = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="1300").first()
            lines.append(gl_service.dr(legacy_vat_input.id, base_legacy_vat, memo=f"VAT on {invoice.number} (no tax template)"))
        lines.append(gl_service.cr(
            supplier_ctrl.id, total, currency_code=currency_code, fx_rate=fx_rate,
            partner_type="supplier", partner_id=supplier_id, memo=f"Purchase invoice {invoice.number}",
        ))
        entry = gl_service.post_journal(
            current_user.company_id, invoice.date, "purchase_invoice", lines,
            narration=f"Purchase invoice {invoice.number}", source_id=invoice.id, created_by=current_user.id,
        )
        invoice.journal_entry_id = entry.id

        if cash_paid:
            _post_supplier_payment(
                current_user.company_id, supplier_id, int(paid_from_account_id), total,
                invoice.id, f"Cash paid in full for {invoice.number}", current_user.id,
            )

        db.session.commit()
        flash(f"Purchase invoice {invoice.number} posted.", "success")
        return redirect(url_for("purchase.invoice_view", invoice_id=invoice.id))

    return render_template(
        "purchase/invoice_form.html", suppliers=suppliers, items=items, locations=locations,
        supplier_balances=supplier_balances, cash_bank=cash_bank, tax_templates=tax_templates,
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
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
    supplier_balances = {
        s.id: -gl_service.partner_balance(subsidiary_service.active_subsidiary_id(), "supplier", s.id) for s in suppliers
    }

    cash_bank = Account.query.filter(
        Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()
    tax_templates = tax_service.active_templates(current_user.company_id, TAX_PURCHASE)

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
        supplier_id = int(request.form["supplier_id"])
        location_id = int(request.form["location_id"])
        currency_code = request.form.get("currency_code") or current_user.company.base_currency
        fx_rate = Decimal(request.form.get("fx_rate") or 1)
        purchase_type = request.form.get("purchase_type") or PURCHASE_TYPE_LOCAL
        if purchase_type not in (PURCHASE_TYPE_LOCAL, PURCHASE_TYPE_IMPORT):
            purchase_type = PURCHASE_TYPE_LOCAL
        payment_terms_days = int(request.form.get("payment_terms_days") or 0)
        header_tax_template = tax_service.get_template(request.form.get("header_tax_template_id"), current_user.company_id)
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
        vats = request.form.getlist("vat_rate") or ([""] * len(item_ids))
        line_tax_template_ids = request.form.getlist("tax_template_id") or ([""] * len(item_ids))
        line_location_ids = request.form.getlist("line_location_id") or ([""] * len(item_ids))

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
        invoice.purchase_type = purchase_type
        invoice.payment_terms_days = payment_terms_days
        invoice.transport_amount = transport_amount
        invoice.other_charges = other_charges
        invoice.tax_template_id = header_tax_template.id if header_tax_template else None
        invoice.narration = request.form.get("narration")

        line_data = []
        subtotal = Decimal("0")
        vat_total = Decimal("0")
        tax_breakdown = []
        legacy_vat_total = Decimal("0")
        for iid, qty, cost, vat, tpl_id, line_loc in zip(item_ids, qtys, costs, vats, line_tax_template_ids, line_location_ids):
            qty = Decimal(qty)
            cost = Decimal(cost)
            amount = qty * cost
            line_tpl = tax_service.get_template(tpl_id, current_user.company_id)
            if line_tpl:
                vat_amt = tax_service.tax_amount_for_line(line_tpl, amount)
                tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, amount))
                vat_rate = line_tpl.total_rate
            else:
                vat_rate = Decimal(vat or 0)
                vat_amt = amount * vat_rate / 100
                legacy_vat_total += vat_amt
            subtotal += amount
            vat_total += vat_amt
            line_data.append({
                "item_id": int(iid), "qty": qty, "cost": cost, "vat_rate": vat_rate, "amount": amount,
                "tax_template_id": line_tpl.id if line_tpl else None,
                "location_id": int(line_loc) if line_loc else None,
            })

        extra_landed = transport_amount + other_charges
        for ld in line_data:
            share = (ld["amount"] / subtotal * extra_landed) if subtotal else Decimal("0")
            landed_unit_cost = ld["cost"] + (share / ld["qty"] if ld["qty"] else Decimal("0"))
            ld["landed_unit_cost"] = landed_unit_cost
            db.session.add(PurchaseInvoiceLine(
                invoice_id=invoice.id, item_id=ld["item_id"], qty=ld["qty"], unit_cost=ld["cost"],
                tax_template_id=ld["tax_template_id"], location_id=ld["location_id"],
                vat_rate=ld["vat_rate"], amount=ld["amount"], landed_unit_cost=landed_unit_cost,
            ))
            base_landed_cost = landed_unit_cost * fx_rate
            stock_service.move_stock(
                current_user.company_id, ld["item_id"], ld["location_id"] or location_id, "in", "purchase_receipt",
                ld["qty"], base_landed_cost, source_id=invoice.id,
            )
            item = Item.query.get(ld["item_id"])
            item.cost_price = base_landed_cost

        total = subtotal + vat_total + extra_landed
        invoice.subtotal = subtotal
        invoice.vat_amount = vat_total
        invoice.total = total
        invoice.status = POSTED

        supplier_ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_SUPPLIER).first()
        stock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_STOCK).first()
        nonstock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5050").first()

        stock_value, nonstock_value = _split_stock_vs_nonstock_value(line_data, fx_rate)
        base_tax_breakdown = [(component, amount * fx_rate) for component, amount in tax_breakdown]
        base_legacy_vat = legacy_vat_total * fx_rate

        lines = []
        if stock_value:
            lines.append(gl_service.dr(stock_acct.id, stock_value, memo=f"Goods received {invoice.number} (edited)"))
        if nonstock_value:
            lines.append(gl_service.dr(nonstock_acct.id, nonstock_value, memo=f"Non-stock purchase {invoice.number} (edited)"))
        lines.extend(tax_service.gl_lines_for_tax(base_tax_breakdown, subsidiary_service.active_subsidiary_id(), DR, memo=f"VAT on {invoice.number} (edited)"))
        if base_legacy_vat:
            legacy_vat_input = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="1300").first()
            lines.append(gl_service.dr(legacy_vat_input.id, base_legacy_vat, memo=f"VAT on {invoice.number} (edited, no tax template)"))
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
        supplier_balances=supplier_balances, cash_bank=cash_bank, tax_templates=tax_templates,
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


@bp.route("/invoices/<int:invoice_id>/cancel", methods=["POST"])
@login_required
def invoice_cancel(invoice_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
    invoice = PurchaseInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if invoice.status == CANCELLED:
        flash(f"Purchase invoice {invoice.number} is already cancelled.", "warning")
        return redirect(url_for("purchase.invoice_view", invoice_id=invoice.id))
    if _purchase_invoice_in_use(invoice_id):
        flash("This invoice has a payment or return against it, so it cannot be cancelled until those are removed.", "danger")
        return redirect(url_for("purchase.invoice_view", invoice_id=invoice.id))

    _reverse_purchase_invoice_postings(invoice, "Cancellation reversal of")
    invoice.status = CANCELLED
    db.session.commit()
    flash(f"Purchase invoice {invoice.number} cancelled. Its ledger and stock effects have been reversed; the invoice itself is kept for your records.", "success")
    return redirect(url_for("purchase.invoice_view", invoice_id=invoice.id))


@bp.route("/invoices/<int:invoice_id>/amend", methods=["POST"])
@login_required
def invoice_amend(invoice_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
    original = PurchaseInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled invoice can be amended.", "danger")
        return redirect(url_for("purchase.invoice_view", invoice_id=original.id))
    if original.amended_to is not None:
        flash(f"Purchase invoice {original.number} has already been amended (see {original.amended_to.number}).", "warning")
        return redirect(url_for("purchase.invoice_view", invoice_id=original.id))

    new_invoice = PurchaseInvoice(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(PurchaseInvoice, current_user.company_id, "purchase_invoice"),
        supplier_ref=original.supplier_ref,
        date=datetime.utcnow().date(),
        supplier_id=original.supplier_id,
        location_id=original.location_id,
        currency_code=original.currency_code,
        fx_rate=original.fx_rate,
        purchase_type=original.purchase_type,
        payment_terms_days=original.payment_terms_days,
        transport_amount=original.transport_amount,
        other_charges=original.other_charges,
        tax_template_id=original.tax_template_id,
        narration=f"Amendment of {original.number}" + (f" — {original.narration}" if original.narration else ""),
        amended_from_id=original.id,
        created_by=current_user.id,
    )
    db.session.add(new_invoice)
    db.session.flush()

    line_data = []
    subtotal = Decimal("0")
    vat_total = Decimal("0")
    tax_breakdown = []
    legacy_vat_total = Decimal("0")  # lines predating Tax Templates (no tax_template_id) -- see below
    for line in original.lines:
        line_data.append({
            "item_id": line.item_id, "qty": line.qty, "cost": line.unit_cost,
            "vat_rate": line.vat_rate, "amount": line.amount, "landed_unit_cost": line.landed_unit_cost,
        })
        subtotal += line.amount
        if line.tax_template_id:
            # Replay via the template engine -- same template the line was
            # originally posted with, even if the company's default has
            # since changed.
            line_tpl = tax_service.get_template(line.tax_template_id, current_user.company_id)
            vat_amt = tax_service.tax_amount_for_line(line_tpl, line.amount)
            tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, line.amount))
        else:
            # Pre-dates the Tax Template feature (or was posted with no
            # template selected) -- replay the same flat vat_rate math it
            # was originally posted with. No retroactive guess at which
            # template it "should" have had.
            legacy_amt = line.amount * (line.vat_rate or 0) / 100
            legacy_vat_total += legacy_amt
            vat_amt = legacy_amt
        vat_total += vat_amt
        db.session.add(PurchaseInvoiceLine(
            invoice_id=new_invoice.id, item_id=line.item_id, qty=line.qty, unit_cost=line.unit_cost,
            tax_template_id=line.tax_template_id, location_id=line.location_id,
            vat_rate=line.vat_rate, amount=line.amount, landed_unit_cost=line.landed_unit_cost,
        ))
        base_landed_cost = line.landed_unit_cost * new_invoice.fx_rate
        stock_service.move_stock(
            current_user.company_id, line.item_id, line.location_id or new_invoice.location_id, "in", "purchase_receipt",
            line.qty, base_landed_cost, source_id=new_invoice.id,
        )

    extra_landed = (new_invoice.transport_amount or Decimal("0")) + (new_invoice.other_charges or Decimal("0"))
    total = subtotal + vat_total + extra_landed
    new_invoice.subtotal = subtotal
    new_invoice.vat_amount = vat_total
    new_invoice.total = total
    new_invoice.status = POSTED

    supplier_ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_SUPPLIER).first()
    stock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_STOCK).first()
    nonstock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5050").first()

    stock_value, nonstock_value = _split_stock_vs_nonstock_value(line_data, new_invoice.fx_rate)
    base_tax_breakdown = [(component, amount * new_invoice.fx_rate) for component, amount in tax_breakdown]
    base_legacy_vat = legacy_vat_total * new_invoice.fx_rate

    lines = []
    if stock_value:
        lines.append(gl_service.dr(stock_acct.id, stock_value, memo=f"Goods received {new_invoice.number} (amendment of {original.number})"))
    if nonstock_value:
        lines.append(gl_service.dr(nonstock_acct.id, nonstock_value, memo=f"Non-stock purchase {new_invoice.number} (amendment)"))
    lines.extend(tax_service.gl_lines_for_tax(base_tax_breakdown, subsidiary_service.active_subsidiary_id(), DR, memo=f"VAT on {new_invoice.number} (amendment)"))
    if base_legacy_vat:
        legacy_vat_input = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="1300").first()
        lines.append(gl_service.dr(legacy_vat_input.id, base_legacy_vat, memo=f"VAT on {new_invoice.number} (amendment, legacy rate)"))
    lines.append(gl_service.cr(
        supplier_ctrl.id, total, currency_code=new_invoice.currency_code, fx_rate=new_invoice.fx_rate,
        partner_type="supplier", partner_id=new_invoice.supplier_id, memo=f"Purchase invoice {new_invoice.number} (amendment of {original.number})",
    ))
    entry = gl_service.post_journal(
        current_user.company_id, new_invoice.date, "purchase_invoice", lines,
        narration=f"Purchase invoice {new_invoice.number} (amendment of {original.number})",
        source_id=new_invoice.id, created_by=current_user.id,
    )
    new_invoice.journal_entry_id = entry.id

    db.session.commit()
    flash(f"Purchase invoice {original.number} amended as new invoice {new_invoice.number}.", "success")
    return redirect(url_for("purchase.invoice_view", invoice_id=new_invoice.id))


# ---------------- Supplier Payment ----------------
@bp.route("/payments")
@login_required
def payment_list():
    rows = Payment.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(Payment.id.desc()).all()
    return render_template("purchase/payment_list.html", rows=rows)


@bp.route("/payments/new", methods=["GET", "POST"])
@login_required
def payment_new():
    suppliers = Supplier.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Supplier.name).all()
    cash_bank = Account.query.filter(
        Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
        supplier_id = int(request.form["supplier_id"])
        paid_from_account_id = int(request.form["paid_from_account_id"])
        amount = Decimal(request.form["amount"])
        invoice_id = request.form.get("invoice_id") or None

        payment = _post_supplier_payment(
            current_user.company_id, supplier_id, paid_from_account_id, amount,
            int(invoice_id) if invoice_id else None, request.form.get("narration"), current_user.id,
        )
        db.session.commit()
        flash(f"Payment {payment.number} posted.", "success")
        return redirect(url_for("purchase.payment_list"))

    return render_template("purchase/payment_form.html", suppliers=suppliers, cash_bank=cash_bank)


@bp.route("/payments/<int:payment_id>")
@login_required
def payment_view(payment_id):
    payment = Payment.query.filter_by(id=payment_id, company_id=current_user.company_id).first_or_404()
    return render_template("purchase/payment_view.html", payment=payment)


@bp.route("/payments/<int:payment_id>/cancel", methods=["POST"])
@login_required
def payment_cancel(payment_id):
    require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
    payment = Payment.query.filter_by(id=payment_id, company_id=current_user.company_id).first_or_404()
    if payment.status == CANCELLED:
        flash(f"Payment {payment.number} is already cancelled.", "warning")
        return redirect(url_for("purchase.payment_view", payment_id=payment.id))

    if payment.journal_entry_id:
        entry = JournalEntry.query.get(payment.journal_entry_id)
        if entry and not entry.is_reversed:
            gl_service.reverse_journal(entry, narration=f"Cancellation reversal of {payment.number}", created_by=current_user.id)
    payment.status = CANCELLED
    db.session.commit()
    flash(f"Payment {payment.number} cancelled. Its ledger effect has been reversed; the payment itself is kept for your records.", "success")
    return redirect(url_for("purchase.payment_view", payment_id=payment.id))


@bp.route("/payments/<int:payment_id>/amend", methods=["POST"])
@login_required
def payment_amend(payment_id):
    require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
    original = Payment.query.filter_by(id=payment_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled payment can be amended.", "danger")
        return redirect(url_for("purchase.payment_view", payment_id=original.id))
    if original.amended_to is not None:
        flash(f"Payment {original.number} has already been amended (see {original.amended_to.number}).", "warning")
        return redirect(url_for("purchase.payment_view", payment_id=original.id))

    new_payment = _post_supplier_payment(
        current_user.company_id, original.supplier_id, original.paid_from_account_id, original.amount,
        original.invoice_id, f"Amendment of {original.number}" + (f" — {original.narration}" if original.narration else ""),
        current_user.id,
    )
    new_payment.amended_from_id = original.id
    db.session.commit()
    flash(f"Payment {original.number} amended as new payment {new_payment.number}.", "success")
    return redirect(url_for("purchase.payment_view", payment_id=new_payment.id))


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
    rows = PurchaseReturn.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(PurchaseReturn.id.desc()).all()
    return render_template("purchase/return_list.html", rows=rows)


@bp.route("/returns/new", methods=["GET", "POST"])
@login_required
def return_new():
    suppliers = Supplier.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Supplier.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
    invoices = (
        PurchaseInvoice.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), status=POSTED)
        .order_by(PurchaseInvoice.id.desc()).limit(200).all()
    )
    tax_templates = tax_service.active_templates(current_user.company_id, TAX_PURCHASE)

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
        supplier_id = int(request.form["supplier_id"])
        location_id = int(request.form["location_id"])
        purchase_invoice_id = request.form.get("purchase_invoice_id") or None
        header_tax_template = tax_service.get_template(request.form.get("header_tax_template_id"), current_user.company_id)
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        costs = request.form.getlist("unit_cost")
        vats = request.form.getlist("vat_rate") or ([""] * len(item_ids))
        line_tax_template_ids = request.form.getlist("tax_template_id") or ([""] * len(item_ids))

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("purchase.return_new"))

        debit_note = PurchaseReturn(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(PurchaseReturn, current_user.company_id, "purchase_return"),
            date=datetime.utcnow().date(),
            supplier_id=supplier_id,
            purchase_invoice_id=int(purchase_invoice_id) if purchase_invoice_id else None,
            location_id=location_id,
            tax_template_id=header_tax_template.id if header_tax_template else None,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(debit_note)
        db.session.flush()

        subtotal = Decimal("0")
        vat_total = Decimal("0")
        stock_subtotal = Decimal("0")
        nonstock_subtotal = Decimal("0")
        tax_breakdown = []
        legacy_vat_total = Decimal("0")

        for iid, qty, cost, vat, tpl_id in zip(item_ids, qtys, costs, vats, line_tax_template_ids):
            qty = Decimal(qty)
            cost = Decimal(cost)
            amount = qty * cost
            line_tpl = tax_service.get_template(tpl_id, current_user.company_id)
            if line_tpl:
                vat_amt = tax_service.tax_amount_for_line(line_tpl, amount)
                tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, amount))
                vat_rate = line_tpl.total_rate
            else:
                vat_rate = Decimal(vat or 0)
                vat_amt = amount * vat_rate / 100
                legacy_vat_total += vat_amt
            subtotal += amount
            vat_total += vat_amt

            item = Item.query.get(int(iid))
            if item is not None and not item.maintain_stock:
                nonstock_subtotal += amount
            else:
                stock_subtotal += amount

            stock_service.move_stock(
                current_user.company_id, int(iid), location_id, "out", "purchase_return", qty, cost,
                source_id=debit_note.id,
            )
            db.session.add(PurchaseReturnLine(
                return_id=debit_note.id, item_id=int(iid), qty=qty, unit_cost=cost,
                tax_template_id=line_tpl.id if line_tpl else None,
                vat_rate=vat_rate, amount=amount,
            ))

        total = subtotal + vat_total
        debit_note.subtotal = subtotal
        debit_note.vat_amount = vat_total
        debit_note.total = total
        debit_note.status = POSTED

        supplier_ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_SUPPLIER).first()
        stock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_STOCK).first()
        nonstock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5050").first()

        lines = [
            gl_service.dr(supplier_ctrl.id, total, partner_type="supplier", partner_id=supplier_id, memo=f"Purchase return {debit_note.number}"),
        ]
        if stock_subtotal:
            lines.append(gl_service.cr(stock_acct.id, stock_subtotal, memo=f"Stock returned {debit_note.number}"))
        if nonstock_subtotal:
            lines.append(gl_service.cr(nonstock_acct.id, nonstock_subtotal, memo=f"Non-stock purchase returned {debit_note.number}"))
        lines.extend(tax_service.gl_lines_for_tax(tax_breakdown, subsidiary_service.active_subsidiary_id(), CR, memo=f"VAT reversed {debit_note.number}"))
        if legacy_vat_total:
            legacy_vat_input = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="1300").first()
            lines.append(gl_service.cr(legacy_vat_input.id, legacy_vat_total, memo=f"VAT reversed {debit_note.number} (no tax template)"))

        entry = gl_service.post_journal(
            current_user.company_id, debit_note.date, "purchase_return", lines,
            narration=f"Purchase return {debit_note.number}", source_id=debit_note.id, created_by=current_user.id,
        )
        debit_note.journal_entry_id = entry.id

        db.session.commit()
        flash(f"Purchase return {debit_note.number} posted.", "success")
        return redirect(url_for("purchase.return_list"))

    return render_template(
        "purchase/return_form.html", suppliers=suppliers, items=items, locations=locations, invoices=invoices,
        tax_templates=tax_templates,
    )


@bp.route("/returns/<int:return_id>")
@login_required
def return_view(return_id):
    debit_note = PurchaseReturn.query.filter_by(id=return_id, company_id=current_user.company_id).first_or_404()
    return render_template("purchase/return_view.html", debit_note=debit_note)


@bp.route("/returns/<int:return_id>/cancel", methods=["POST"])
@login_required
def return_cancel(return_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
    debit_note = PurchaseReturn.query.filter_by(id=return_id, company_id=current_user.company_id).first_or_404()
    if debit_note.status == CANCELLED:
        flash(f"Purchase return {debit_note.number} is already cancelled.", "warning")
        return redirect(url_for("purchase.return_view", return_id=debit_note.id))

    _reverse_purchase_return_postings(debit_note, "Cancellation reversal of")
    debit_note.status = CANCELLED
    db.session.commit()
    flash(f"Purchase return {debit_note.number} cancelled. Its ledger and stock effects have been reversed; the return itself is kept for your records.", "success")
    return redirect(url_for("purchase.return_view", return_id=debit_note.id))


@bp.route("/returns/<int:return_id>/amend", methods=["POST"])
@login_required
def return_amend(return_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
    original = PurchaseReturn.query.filter_by(id=return_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled purchase return can be amended.", "danger")
        return redirect(url_for("purchase.return_view", return_id=original.id))
    if original.amended_to is not None:
        flash(f"Purchase return {original.number} has already been amended (see {original.amended_to.number}).", "warning")
        return redirect(url_for("purchase.return_view", return_id=original.id))

    new_return = PurchaseReturn(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(PurchaseReturn, current_user.company_id, "purchase_return"),
        date=datetime.utcnow().date(),
        supplier_id=original.supplier_id,
        purchase_invoice_id=original.purchase_invoice_id,
        location_id=original.location_id,
        currency_code=original.currency_code,
        fx_rate=original.fx_rate,
        tax_template_id=original.tax_template_id,
        narration=f"Amendment of {original.number}" + (f" — {original.narration}" if original.narration else ""),
        amended_from_id=original.id,
        created_by=current_user.id,
    )
    db.session.add(new_return)
    db.session.flush()

    subtotal = Decimal("0")
    vat_total = Decimal("0")
    stock_subtotal = Decimal("0")
    nonstock_subtotal = Decimal("0")
    tax_breakdown = []
    legacy_vat_total = Decimal("0")  # lines predating Tax Templates (no tax_template_id) -- see below
    for line in original.lines:
        amount = line.amount
        subtotal += amount
        if line.tax_template_id:
            line_tpl = tax_service.get_template(line.tax_template_id, current_user.company_id)
            vat_amt = tax_service.tax_amount_for_line(line_tpl, amount)
            tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, amount))
        else:
            legacy_amt = amount * (line.vat_rate or 0) / 100
            legacy_vat_total += legacy_amt
            vat_amt = legacy_amt
        vat_total += vat_amt
        item = Item.query.get(line.item_id)
        if item is not None and not item.maintain_stock:
            nonstock_subtotal += amount
        else:
            stock_subtotal += amount
        stock_service.move_stock(
            current_user.company_id, line.item_id, new_return.location_id, "out", "purchase_return",
            line.qty, line.unit_cost, source_id=new_return.id,
        )
        db.session.add(PurchaseReturnLine(
            return_id=new_return.id, item_id=line.item_id, qty=line.qty, unit_cost=line.unit_cost,
            tax_template_id=line.tax_template_id,
            vat_rate=line.vat_rate, amount=amount,
        ))

    total = subtotal + vat_total
    new_return.subtotal = subtotal
    new_return.vat_amount = vat_total
    new_return.total = total
    new_return.status = POSTED

    supplier_ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_SUPPLIER).first()
    stock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_STOCK).first()
    nonstock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5050").first()

    lines = [gl_service.dr(supplier_ctrl.id, total, partner_type="supplier", partner_id=new_return.supplier_id, memo=f"Purchase return {new_return.number} (amendment of {original.number})")]
    if stock_subtotal:
        lines.append(gl_service.cr(stock_acct.id, stock_subtotal, memo=f"Stock returned {new_return.number} (amendment)"))
    if nonstock_subtotal:
        lines.append(gl_service.cr(nonstock_acct.id, nonstock_subtotal, memo=f"Non-stock purchase returned {new_return.number} (amendment)"))
    lines.extend(tax_service.gl_lines_for_tax(tax_breakdown, subsidiary_service.active_subsidiary_id(), CR, memo=f"VAT reversed {new_return.number} (amendment)"))
    if legacy_vat_total:
        legacy_vat_input = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="1300").first()
        lines.append(gl_service.cr(legacy_vat_input.id, legacy_vat_total, memo=f"VAT reversed {new_return.number} (amendment, legacy rate)"))

    entry = gl_service.post_journal(
        current_user.company_id, new_return.date, "purchase_return", lines,
        narration=f"Purchase return {new_return.number} (amendment of {original.number})",
        source_id=new_return.id, created_by=current_user.id,
    )
    new_return.journal_entry_id = entry.id

    db.session.commit()
    flash(f"Purchase return {original.number} amended as new return {new_return.number}.", "success")
    return redirect(url_for("purchase.return_view", return_id=new_return.id))


# ---------------- Purchase Order ----------------
@bp.route("/orders")
@login_required
def order_list():
    rows = PurchaseOrder.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(PurchaseOrder.id.desc()).all()
    return render_template("purchase/order_list.html", rows=rows)


@bp.route("/orders/new", methods=["GET", "POST"])
@login_required
def order_new():
    suppliers = Supplier.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Supplier.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    tax_templates = tax_service.active_templates(current_user.company_id, TAX_PURCHASE)

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
        supplier_id = int(request.form["supplier_id"])
        expected_date = request.form.get("expected_date") or None
        header_tax_template = tax_service.get_template(request.form.get("header_tax_template_id"), current_user.company_id)
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        costs = request.form.getlist("unit_cost")
        vats = request.form.getlist("vat_rate") or ([""] * len(item_ids))
        line_tax_template_ids = request.form.getlist("tax_template_id") or ([""] * len(item_ids))

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("purchase.order_new"))

        po = PurchaseOrder(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(PurchaseOrder, current_user.company_id, "purchase_order"),
            date=datetime.utcnow().date(),
            supplier_id=supplier_id,
            expected_date=datetime.strptime(expected_date, "%Y-%m-%d").date() if expected_date else None,
            tax_template_id=header_tax_template.id if header_tax_template else None,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(po)
        db.session.flush()

        subtotal = Decimal("0")
        vat_total = Decimal("0")
        for iid, qty, cost, vat, tpl_id in zip(item_ids, qtys, costs, vats, line_tax_template_ids):
            qty = Decimal(qty)
            cost = Decimal(cost)
            amount = qty * cost
            line_tpl = tax_service.get_template(tpl_id, current_user.company_id)
            if line_tpl:
                vat_amt = tax_service.tax_amount_for_line(line_tpl, amount)
                line_vat_rate = line_tpl.total_rate
            else:
                line_vat_rate = Decimal(vat or 0)
                vat_amt = amount * line_vat_rate / 100
            subtotal += amount
            vat_total += vat_amt
            db.session.add(PurchaseOrderLine(
                purchase_order_id=po.id, item_id=int(iid), qty=qty, unit_cost=cost,
                tax_template_id=line_tpl.id if line_tpl else None,
                vat_rate=line_vat_rate, amount=amount,
            ))

        po.subtotal = subtotal
        po.vat_amount = vat_total
        po.total = subtotal + vat_total
        db.session.commit()
        flash(f"Purchase order {po.number} saved.", "success")
        return redirect(url_for("purchase.order_view", order_id=po.id))

    return render_template("purchase/order_form.html", suppliers=suppliers, items=items, tax_templates=tax_templates)


@bp.route("/orders/<int:order_id>")
@login_required
def order_view(order_id):
    po = PurchaseOrder.query.filter_by(id=order_id, company_id=current_user.company_id).first_or_404()
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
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
        subsidiary_id=po.subsidiary_id,
        number=next_number(PurchaseInvoice, current_user.company_id, "purchase_invoice"),
        date=datetime.utcnow().date(),
        supplier_id=po.supplier_id,
        location_id=location_id,
        currency_code=po.currency_code,
        fx_rate=Decimal("1"),
        tax_template_id=po.tax_template_id,
        transport_amount=transport_amount,
        other_charges=other_charges,
        narration=f"From purchase order {po.number}",
        created_by=current_user.id,
    )
    db.session.add(invoice)
    db.session.flush()

    # Same dual-path split as every other GL-posting document: a line
    # carrying its own tax_template_id (set when the order was created)
    # replays through the template engine for per-account posting; a
    # legacy line (no template, pre-dates the feature) replays its flat
    # vat_rate into a single pooled posting, exactly as before.
    line_data = []
    subtotal = Decimal("0")
    vat_total = Decimal("0")
    tax_breakdown = []
    legacy_vat_total = Decimal("0")
    for l in po.lines:
        amount = l.qty * l.unit_cost
        subtotal += amount
        vat_total += amount * l.vat_rate / 100
        line_tpl = tax_service.get_template(l.tax_template_id, current_user.company_id)
        if line_tpl:
            tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, amount))
        else:
            legacy_vat_total += amount * l.vat_rate / 100
        line_data.append({
            "item_id": l.item_id, "qty": l.qty, "cost": l.unit_cost,
            "tax_template_id": l.tax_template_id, "vat_rate": l.vat_rate, "amount": amount,
        })

    extra_landed = transport_amount + other_charges
    for ld in line_data:
        share = (ld["amount"] / subtotal * extra_landed) if subtotal else Decimal("0")
        landed_unit_cost = ld["cost"] + (share / ld["qty"] if ld["qty"] else Decimal("0"))
        ld["landed_unit_cost"] = landed_unit_cost
        db.session.add(PurchaseInvoiceLine(
            invoice_id=invoice.id, item_id=ld["item_id"], qty=ld["qty"], unit_cost=ld["cost"],
            tax_template_id=ld["tax_template_id"], vat_rate=ld["vat_rate"], amount=ld["amount"],
            landed_unit_cost=landed_unit_cost,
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

    supplier_ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_SUPPLIER).first()
    stock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_STOCK).first()
    nonstock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5050").first()

    stock_value, nonstock_value = _split_stock_vs_nonstock_value(line_data, invoice.fx_rate)
    # tax_breakdown/legacy_vat_total were accumulated in document currency
    # (matching how `amount` is computed above); convert to base currency
    # immediately before posting, same as every other monetary amount on
    # this document -- fx_rate is always 1 here (set above), so this is a
    # no-op in practice, but keeps the same shape as the direct Purchase
    # Invoice route in case that ever changes.
    base_tax_breakdown = [(component, amount * invoice.fx_rate) for component, amount in tax_breakdown]
    base_legacy_vat = legacy_vat_total * invoice.fx_rate

    lines = []
    if stock_value:
        lines.append(gl_service.dr(stock_acct.id, stock_value, memo=f"Goods received {invoice.number}"))
    if nonstock_value:
        lines.append(gl_service.dr(nonstock_acct.id, nonstock_value, memo=f"Non-stock purchase {invoice.number}"))
    lines.extend(tax_service.gl_lines_for_tax(base_tax_breakdown, subsidiary_service.active_subsidiary_id(), DR, memo=f"VAT on {invoice.number}"))
    if base_legacy_vat:
        legacy_vat_input = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="1300").first()
        lines.append(gl_service.dr(legacy_vat_input.id, base_legacy_vat, memo=f"VAT on {invoice.number} (no tax template)"))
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


@bp.route("/orders/<int:order_id>/cancel", methods=["POST"])
@login_required
def order_cancel(order_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
    po = PurchaseOrder.query.filter_by(id=order_id, company_id=current_user.company_id).first_or_404()
    if po.status != OPEN:
        flash("Only an open purchase order can be cancelled.", "danger")
        return redirect(url_for("purchase.order_view", order_id=po.id))
    po.status = CANCELLED
    db.session.commit()
    flash(f"Purchase order {po.number} cancelled.", "success")
    return redirect(url_for("purchase.order_view", order_id=po.id))
