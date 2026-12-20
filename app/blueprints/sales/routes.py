from datetime import datetime
from decimal import Decimal

from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, CONTROL_CUSTOMER, CONTROL_BANK, CONTROL_CASH, CONTROL_STOCK
from app.models.gl import JournalEntry, DR
from app.models.masters import Customer, Item, StockLocation
from app.models.sales import SalesInvoice, SalesInvoiceLine, Receipt, DRAFT, POSTED, CANCELLED
from app.models.returns import SalesReturn, SalesReturnLine
from app.models.pipeline import ProformaInvoice, ProformaInvoiceLine, OPEN, CONVERTED, CANCELLED as PIPE_CANCELLED
from app.models.gl import CR
from app.models.tenant import ROLE_ADMIN, ROLE_ACCOUNTS, ROLE_SALES, User
from app.models.tax import SALES as TAX_SALES
from app.services import gl_service, stock_service, subsidiary_service, tax_service
from app.services.numbering import next_number
from app.utils import require_role, render_printable

bp = Blueprint("sales", __name__)


def _control_account(control_type):
    return Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=control_type).first()


def _apply_discount(subtotal, vat_total, discount_percent):
    """Document-level discount, applied after VAT: discount_percent% of
    (Subtotal + VAT). Returns (discount_amount, grand_total)."""
    discount_percent = discount_percent or Decimal("0")
    discount_amount = ((subtotal + vat_total) * discount_percent / 100).quantize(Decimal("0.01"))
    return discount_amount, subtotal + vat_total - discount_amount


def _discount_account():
    return Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="4100").first()


def _stock_balance_map(company_id):
    """{item_id: {location_id: qty}} for every item/location this company
    has ever moved stock for -- embedded into the Sales Invoice form so the
    "remaining stock" shown for the selected item/location updates purely
    client-side (no per-keystroke round trip), the same way unit price and
    VAT-ability are already baked into each item option's data attributes."""
    balance_map = {}
    for item_id, location_id, qty, _value in stock_service.stock_on_hand(company_id):
        balance_map.setdefault(str(item_id), {})[str(location_id)] = float(qty)
    return balance_map


def _sales_invoice_in_use(invoice_id):
    """True if a (not-cancelled) Receipt or Sales Return already
    references this invoice — in that case it can no longer be safely
    edited/deleted. A cancelled one no longer counts: its effects have
    already been reversed, so it doesn't lock the invoice."""
    return (
        Receipt.query.filter_by(invoice_id=invoice_id).filter(Receipt.status != CANCELLED).first() is not None
        or SalesReturn.query.filter_by(sales_invoice_id=invoice_id).filter(SalesReturn.status != CANCELLED).first() is not None
    )


def _reverse_sales_invoice_postings(invoice, reason):
    """Reverse this invoice's GL journal entry and undo its stock-out
    movements, without touching the invoice row or its lines. Call this
    BEFORE changing/deleting invoice.lines or invoice.location_id."""
    if invoice.journal_entry_id:
        entry = JournalEntry.query.get(invoice.journal_entry_id)
        if entry and not entry.is_reversed:
            gl_service.reverse_journal(entry, narration=f"{reason} {invoice.number}", created_by=current_user.id)
    for line in invoice.lines:
        stock_service.move_stock(
            invoice.company_id, line.item_id, invoice.location_id, "in", "sale_reversal",
            line.qty, line.unit_cost, source_id=invoice.id,
        )


def _original_header_debit_account_id(invoice):
    """The account debited for the invoice's full total in its original
    (possibly now-reversed) journal entry — i.e. the customer control
    account for a credit sale, or whichever bank/cash account was used
    for a cash sale. Used by Amend to replay the same payment side
    without the invoice itself having to store a payment account."""
    if not invoice.journal_entry_id:
        return None
    entry = JournalEntry.query.get(invoice.journal_entry_id)
    if not entry:
        return None
    for jl in entry.lines:
        if jl.side == DR and jl.base_amount == invoice.total:
            return jl.account_id
    return None


def _reverse_sales_return_postings(credit_note, reason):
    """Reverse this credit note's GL journal entry and undo its stock-in
    movement, without touching the row or its lines."""
    if credit_note.journal_entry_id:
        entry = JournalEntry.query.get(credit_note.journal_entry_id)
        if entry and not entry.is_reversed:
            gl_service.reverse_journal(entry, narration=f"{reason} {credit_note.number}", created_by=current_user.id)
    for line in credit_note.lines:
        stock_service.move_stock(
            credit_note.company_id, line.item_id, credit_note.location_id, "out", "sales_return_reversal",
            line.qty, line.unit_cost, source_id=credit_note.id,
        )


# ---------------- Sales Invoice ----------------
@bp.route("/invoices")
@login_required
def invoice_list():
    rows = (
        SalesInvoice.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id())
        .order_by(SalesInvoice.id.desc()).all()
    )
    return render_template("sales/invoice_list.html", rows=rows)


@bp.route("/customers/<int:customer_id>/balance")
@login_required
def customer_balance(customer_id):
    """Live outstanding balance for one customer, in this branch's own
    books -- used by the Sales Invoice form to show the reference system's
    "Outstanding Balance" field as the Customer is selected."""
    customer = Customer.query.filter_by(id=customer_id, company_id=current_user.company_id).first_or_404()
    balance = gl_service.partner_balance(subsidiary_service.active_subsidiary_id(), "customer", customer.id)
    return jsonify({"balance": float(balance)})


@bp.route("/invoices/new", methods=["GET", "POST"])
@login_required
def invoice_new():
    customers = Customer.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Customer.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
    cash_bank = Account.query.filter(
        Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()
    tax_templates = tax_service.active_templates(current_user.company_id, TAX_SALES)
    sales_users = User.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(User.name).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_SALES)
        customer_id = int(request.form["customer_id"])
        location_id = int(request.form["location_id"])
        is_credit = request.form.get("is_credit") == "on"
        payment_account_id = request.form.get("payment_account_id")
        # Payment terms only mean anything for a credit sale — a cash sale
        # is paid in full at checkout, so its due date is the sale date.
        payment_terms_days = int(request.form.get("payment_terms_days") or 0) if is_credit else 0
        header_tax_template = tax_service.get_template(request.form.get("header_tax_template_id"), current_user.company_id)
        sales_person_id = request.form.get("sales_person_id") or None
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        prices = request.form.getlist("unit_price")
        # tax_template_id is what the (new) form posts per line; vat_rate is
        # the old free-typed percentage, kept as a per-line fallback for any
        # caller that still posts it (and used whenever a line's own
        # tax_template_id is blank/unselected, e.g. "— none —") -- posted,
        # exactly as before, to the hardcoded VAT Output account rather than
        # a resolved per-template one, since there's no template to resolve.
        vats = request.form.getlist("vat_rate") or ([""] * len(item_ids))
        line_tax_template_ids = request.form.getlist("tax_template_id") or ([""] * len(item_ids))

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("sales.invoice_new"))
        if not is_credit and not payment_account_id:
            flash("Select a bank/cash account for a cash sale.", "danger")
            return redirect(url_for("sales.invoice_new"))

        posted_date = request.form.get("date")
        invoice_date = datetime.strptime(posted_date, "%Y-%m-%d").date() if posted_date else datetime.utcnow().date()

        invoice = SalesInvoice(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(SalesInvoice, current_user.company_id, "sales_invoice"),
            date=invoice_date,
            customer_id=customer_id,
            location_id=location_id,
            is_credit=is_credit,
            payment_terms_days=payment_terms_days,
            tax_template_id=header_tax_template.id if header_tax_template else None,
            sales_person_id=int(sales_person_id) if sales_person_id else None,
            customer_po=request.form.get("customer_po") or None,
            ref_no=request.form.get("ref_no") or None,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(invoice)
        db.session.flush()

        subtotal = Decimal("0")
        vat_total = Decimal("0")
        cogs_total = Decimal("0")
        tax_breakdown = []
        legacy_vat_total = Decimal("0")

        for iid, qty, price, vat, tpl_id in zip(item_ids, qtys, prices, vats, line_tax_template_ids):
            item = Item.query.get(int(iid))
            qty = Decimal(qty)
            price = Decimal(price)
            amount = qty * price
            line_tpl = tax_service.get_template(tpl_id, current_user.company_id)
            if line_tpl:
                vat_amt = tax_service.tax_amount_for_line(line_tpl, amount)
                tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, amount))
                line_vat_rate = line_tpl.total_rate
            else:
                line_vat_rate = Decimal(vat or 0)
                vat_amt = amount * line_vat_rate / 100
                legacy_vat_total += vat_amt

            stock_entry = stock_service.move_stock(
                current_user.company_id, item.id, location_id, "out", "sale", qty, None,
                source_id=invoice.id,
            )
            if stock_entry:
                cogs_total += stock_entry.value

            db.session.add(SalesInvoiceLine(
                invoice_id=invoice.id, item_id=item.id, qty=qty, unit_price=price,
                unit_cost=stock_entry.unit_cost if stock_entry else item.cost_price,
                tax_template_id=line_tpl.id if line_tpl else None,
                vat_rate=line_vat_rate, amount=amount,
            ))
            subtotal += amount
            vat_total += vat_amt

        discount_percent = Decimal(request.form.get("discount_percent") or 0)
        discount_amount, total = _apply_discount(subtotal, vat_total, discount_percent)
        invoice.subtotal = subtotal
        invoice.vat_amount = vat_total
        invoice.discount_percent = discount_percent
        invoice.discount_amount = discount_amount
        invoice.total = total
        invoice.status = POSTED

        customer_ctrl = _control_account(CONTROL_CUSTOMER)
        sales_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="4000").first()
        cogs_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5000").first()
        stock_acct = _control_account(CONTROL_STOCK)
        discount_acct = _discount_account()
        if discount_amount and not discount_acct:
            flash("Can't apply a discount — the 'Sales Discounts Allowed' account (4100) is missing from this branch's Chart of Accounts.", "danger")
            return redirect(url_for("sales.invoice_new"))

        lines = []
        if is_credit:
            lines.append(gl_service.dr(customer_ctrl.id, total, partner_type="customer", partner_id=customer_id, memo=f"Sales invoice {invoice.number}"))
        else:
            lines.append(gl_service.dr(int(payment_account_id), total, memo=f"Cash sale {invoice.number}"))
        lines.append(gl_service.cr(sales_acct.id, subtotal, memo=f"Sales invoice {invoice.number}"))
        lines.extend(tax_service.gl_lines_for_tax(tax_breakdown, subsidiary_service.active_subsidiary_id(), CR, memo=f"VAT on {invoice.number}"))
        if legacy_vat_total:
            legacy_vat_output = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="2200").first()
            lines.append(gl_service.cr(legacy_vat_output.id, legacy_vat_total, memo=f"VAT on {invoice.number} (no tax template)"))
        if discount_amount:
            lines.append(gl_service.dr(discount_acct.id, discount_amount, memo=f"Discount on {invoice.number}"))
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
        "sales/invoice_form.html", customers=customers, items=items, locations=locations, cash_bank=cash_bank,
        tax_templates=tax_templates, sales_users=sales_users, branch=subsidiary_service.active_subsidiary(),
        stock_balance_map=_stock_balance_map(current_user.company_id),
        today=datetime.utcnow().date().isoformat(),
    )


@bp.route("/invoices/<int:invoice_id>")
@login_required
def invoice_view(invoice_id):
    invoice = SalesInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    can_edit = not _sales_invoice_in_use(invoice_id)
    outstanding = None
    if invoice.is_credit:
        from app.services.aging_service import customer_invoice_aging
        for row in customer_invoice_aging(invoice.subsidiary_id, invoice.customer_id):
            if row["invoice"].id == invoice.id:
                outstanding = row
                break
    return render_template("sales/invoice_view.html", invoice=invoice, can_edit=can_edit, outstanding=outstanding)


def _invoice_balances(invoice):
    """(paid_amount, invoice_balance, previous_balance, current_balance) for
    the printed invoice's "Bill To" block, matching the reference ERP's
    Previous/Invoice/Current Balance lines. A cash sale is paid in full at
    the point of sale (no separate Receipt row), so its own balance is
    always zero; a credit sale's paid amount is whatever Receipts have
    been recorded against it since.

    current_balance is the customer's live outstanding balance across
    this branch's books, right now. previous_balance is approximated as
    that minus this invoice's own outstanding balance -- i.e. "the
    customer's balance from everything other than this invoice" -- since
    BMS computes balances live rather than keeping a running balance per
    transaction."""
    if invoice.is_credit:
        paid = db.session.query(db.func.coalesce(db.func.sum(Receipt.amount), 0)).filter(
            Receipt.invoice_id == invoice.id, Receipt.status != CANCELLED,
        ).scalar() or Decimal("0")
    else:
        paid = invoice.total
    invoice_balance = invoice.total - paid
    current_balance = gl_service.partner_balance(invoice.subsidiary_id, "customer", invoice.customer_id)
    previous_balance = current_balance - invoice_balance
    return paid, invoice_balance, previous_balance, current_balance


@bp.route("/invoices/<int:invoice_id>/print")
@login_required
def invoice_print(invoice_id):
    invoice = SalesInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    paid, invoice_balance, previous_balance, current_balance = _invoice_balances(invoice)
    return render_printable(
        "sales/invoice_print.html", invoice=invoice,
        paid=paid, invoice_balance=invoice_balance,
        previous_balance=previous_balance, current_balance=current_balance,
        pdf_url=url_for("sales.invoice_pdf", invoice_id=invoice.id),
        back_url=url_for("sales.invoice_view", invoice_id=invoice.id),
    )


@bp.route("/invoices/<int:invoice_id>/pdf")
@login_required
def invoice_pdf(invoice_id):
    invoice = SalesInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    paid, invoice_balance, previous_balance, current_balance = _invoice_balances(invoice)
    return render_printable(
        "sales/invoice_print.html", pdf=True, invoice=invoice,
        paid=paid, invoice_balance=invoice_balance,
        previous_balance=previous_balance, current_balance=current_balance,
        pdf_filename=f"Invoice-{invoice.number}.pdf",
    )


@bp.route("/invoices/<int:invoice_id>/edit", methods=["GET", "POST"])
@login_required
def invoice_edit(invoice_id):
    invoice = SalesInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if _sales_invoice_in_use(invoice_id):
        flash("This invoice has a receipt or return against it, so it can no longer be edited.", "danger")
        return redirect(url_for("sales.invoice_view", invoice_id=invoice.id))

    customers = Customer.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Customer.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
    cash_bank = Account.query.filter(
        Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()
    tax_templates = tax_service.active_templates(current_user.company_id, TAX_SALES)
    sales_users = User.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(User.name).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_SALES)
        customer_id = int(request.form["customer_id"])
        location_id = int(request.form["location_id"])
        is_credit = request.form.get("is_credit") == "on"
        payment_account_id = request.form.get("payment_account_id")
        payment_terms_days = int(request.form.get("payment_terms_days") or 0) if is_credit else 0
        header_tax_template = tax_service.get_template(request.form.get("header_tax_template_id"), current_user.company_id)
        sales_person_id = request.form.get("sales_person_id") or None
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        prices = request.form.getlist("unit_price")
        vats = request.form.getlist("vat_rate") or ([""] * len(item_ids))
        line_tax_template_ids = request.form.getlist("tax_template_id") or ([""] * len(item_ids))

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("sales.invoice_edit", invoice_id=invoice.id))
        if not is_credit and not payment_account_id:
            flash("Select a bank/cash account for a cash sale.", "danger")
            return redirect(url_for("sales.invoice_edit", invoice_id=invoice.id))

        posted_date = request.form.get("date")
        if posted_date:
            invoice.date = datetime.strptime(posted_date, "%Y-%m-%d").date()

        # Reverse the original GL postings and stock movements first, while
        # invoice.location_id / invoice.lines still reflect the old version.
        _reverse_sales_invoice_postings(invoice, "Edit reversal of")
        for line in list(invoice.lines):
            db.session.delete(line)
        db.session.flush()

        invoice.customer_id = customer_id
        invoice.location_id = location_id
        invoice.is_credit = is_credit
        invoice.payment_terms_days = payment_terms_days
        invoice.tax_template_id = header_tax_template.id if header_tax_template else None
        invoice.sales_person_id = int(sales_person_id) if sales_person_id else None
        invoice.customer_po = request.form.get("customer_po") or None
        invoice.ref_no = request.form.get("ref_no") or None
        invoice.narration = request.form.get("narration")

        subtotal = Decimal("0")
        vat_total = Decimal("0")
        cogs_total = Decimal("0")
        tax_breakdown = []
        legacy_vat_total = Decimal("0")

        for iid, qty, price, vat, tpl_id in zip(item_ids, qtys, prices, vats, line_tax_template_ids):
            item = Item.query.get(int(iid))
            qty = Decimal(qty)
            price = Decimal(price)
            amount = qty * price
            line_tpl = tax_service.get_template(tpl_id, current_user.company_id)
            if line_tpl:
                vat_amt = tax_service.tax_amount_for_line(line_tpl, amount)
                tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, amount))
                line_vat_rate = line_tpl.total_rate
            else:
                line_vat_rate = Decimal(vat or 0)
                vat_amt = amount * line_vat_rate / 100
                legacy_vat_total += vat_amt

            stock_entry = stock_service.move_stock(
                current_user.company_id, item.id, location_id, "out", "sale", qty, None,
                source_id=invoice.id,
            )
            if stock_entry:
                cogs_total += stock_entry.value

            db.session.add(SalesInvoiceLine(
                invoice_id=invoice.id, item_id=item.id, qty=qty, unit_price=price,
                unit_cost=stock_entry.unit_cost if stock_entry else item.cost_price,
                tax_template_id=line_tpl.id if line_tpl else None,
                vat_rate=line_vat_rate, amount=amount,
            ))
            subtotal += amount
            vat_total += vat_amt

        discount_percent = Decimal(request.form.get("discount_percent") or 0)
        discount_amount, total = _apply_discount(subtotal, vat_total, discount_percent)
        invoice.subtotal = subtotal
        invoice.vat_amount = vat_total
        invoice.discount_percent = discount_percent
        invoice.discount_amount = discount_amount
        invoice.total = total
        invoice.status = POSTED

        customer_ctrl = _control_account(CONTROL_CUSTOMER)
        sales_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="4000").first()
        cogs_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5000").first()
        stock_acct = _control_account(CONTROL_STOCK)
        discount_acct = _discount_account()
        if discount_amount and not discount_acct:
            flash("Can't apply a discount — the 'Sales Discounts Allowed' account (4100) is missing from this branch's Chart of Accounts.", "danger")
            return redirect(url_for("sales.invoice_edit", invoice_id=invoice.id))

        lines = []
        if is_credit:
            lines.append(gl_service.dr(customer_ctrl.id, total, partner_type="customer", partner_id=customer_id, memo=f"Sales invoice {invoice.number} (edited)"))
        else:
            lines.append(gl_service.dr(int(payment_account_id), total, memo=f"Cash sale {invoice.number} (edited)"))
        lines.append(gl_service.cr(sales_acct.id, subtotal, memo=f"Sales invoice {invoice.number} (edited)"))
        lines.extend(tax_service.gl_lines_for_tax(tax_breakdown, subsidiary_service.active_subsidiary_id(), CR, memo=f"VAT on {invoice.number} (edited)"))
        if legacy_vat_total:
            legacy_vat_output = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="2200").first()
            lines.append(gl_service.cr(legacy_vat_output.id, legacy_vat_total, memo=f"VAT on {invoice.number} (edited, no tax template)"))
        if discount_amount:
            lines.append(gl_service.dr(discount_acct.id, discount_amount, memo=f"Discount on {invoice.number} (edited)"))
        if cogs_total:
            lines.append(gl_service.dr(cogs_acct.id, cogs_total, memo=f"COGS {invoice.number} (edited)"))
            lines.append(gl_service.cr(stock_acct.id, cogs_total, memo=f"Stock issued {invoice.number} (edited)"))

        entry = gl_service.post_journal(
            current_user.company_id, invoice.date, "sales_invoice", lines,
            narration=f"Sales invoice {invoice.number} (edited)", source_id=invoice.id, created_by=current_user.id,
        )
        invoice.journal_entry_id = entry.id

        db.session.commit()
        flash(f"Sales invoice {invoice.number} updated.", "success")
        return redirect(url_for("sales.invoice_view", invoice_id=invoice.id))

    return render_template(
        "sales/invoice_form.html", customers=customers, items=items, locations=locations,
        cash_bank=cash_bank, invoice=invoice, tax_templates=tax_templates, sales_users=sales_users,
        branch=invoice.subsidiary,
        stock_balance_map=_stock_balance_map(current_user.company_id),
        today=datetime.utcnow().date().isoformat(),
    )


@bp.route("/invoices/<int:invoice_id>/delete", methods=["POST"])
@login_required
def invoice_delete(invoice_id):
    require_role(ROLE_ADMIN, ROLE_SALES)
    invoice = SalesInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if _sales_invoice_in_use(invoice_id):
        flash("This invoice has a receipt or return against it, so it cannot be deleted.", "danger")
        return redirect(url_for("sales.invoice_view", invoice_id=invoice.id))

    number = invoice.number
    _reverse_sales_invoice_postings(invoice, "Deletion reversal of")
    db.session.delete(invoice)
    db.session.commit()
    flash(f"Sales invoice {number} deleted. Its ledger and stock effects have been reversed.", "success")
    return redirect(url_for("sales.invoice_list"))


@bp.route("/invoices/<int:invoice_id>/cancel", methods=["POST"])
@login_required
def invoice_cancel(invoice_id):
    require_role(ROLE_ADMIN, ROLE_SALES)
    invoice = SalesInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if invoice.status == CANCELLED:
        flash(f"Sales invoice {invoice.number} is already cancelled.", "warning")
        return redirect(url_for("sales.invoice_view", invoice_id=invoice.id))
    if _sales_invoice_in_use(invoice_id):
        flash("This invoice has a receipt or return against it, so it cannot be cancelled until those are removed.", "danger")
        return redirect(url_for("sales.invoice_view", invoice_id=invoice.id))

    _reverse_sales_invoice_postings(invoice, "Cancellation reversal of")
    invoice.status = CANCELLED
    db.session.commit()
    flash(f"Sales invoice {invoice.number} cancelled. Its ledger and stock effects have been reversed; the invoice itself is kept for your records.", "success")
    return redirect(url_for("sales.invoice_view", invoice_id=invoice.id))


@bp.route("/invoices/<int:invoice_id>/amend", methods=["POST"])
@login_required
def invoice_amend(invoice_id):
    require_role(ROLE_ADMIN, ROLE_SALES)
    original = SalesInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled invoice can be amended.", "danger")
        return redirect(url_for("sales.invoice_view", invoice_id=original.id))
    if original.amended_to is not None:
        flash(f"Sales invoice {original.number} has already been amended (see {original.amended_to.number}).", "warning")
        return redirect(url_for("sales.invoice_view", invoice_id=original.id))

    payment_account_id = _original_header_debit_account_id(original)
    if not original.is_credit and not payment_account_id:
        flash("Could not determine the original cash/bank account for this cash sale, so it can't be amended automatically. Raise a new sales invoice instead.", "danger")
        return redirect(url_for("sales.invoice_view", invoice_id=original.id))

    new_invoice = SalesInvoice(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(SalesInvoice, current_user.company_id, "sales_invoice"),
        date=datetime.utcnow().date(),
        customer_id=original.customer_id,
        location_id=original.location_id,
        is_credit=original.is_credit,
        payment_terms_days=original.payment_terms_days,
        sales_person_id=original.sales_person_id,
        customer_po=original.customer_po,
        ref_no=original.ref_no,
        narration=f"Amendment of {original.number}" + (f" — {original.narration}" if original.narration else ""),
        amended_from_id=original.id,
        created_by=current_user.id,
    )
    db.session.add(new_invoice)
    db.session.flush()

    subtotal = Decimal("0")
    vat_total = Decimal("0")
    cogs_total = Decimal("0")
    tax_breakdown = []
    legacy_vat_total = Decimal("0")  # lines predating Tax Templates (no tax_template_id) -- see below

    new_invoice.tax_template_id = original.tax_template_id
    for line in original.lines:
        stock_entry = stock_service.move_stock(
            current_user.company_id, line.item_id, new_invoice.location_id, "out", "sale",
            line.qty, None, source_id=new_invoice.id,
        )
        if stock_entry:
            cogs_total += stock_entry.value
        db.session.add(SalesInvoiceLine(
            invoice_id=new_invoice.id, item_id=line.item_id, qty=line.qty, unit_price=line.unit_price,
            unit_cost=stock_entry.unit_cost if stock_entry else line.unit_cost,
            tax_template_id=line.tax_template_id, vat_rate=line.vat_rate, amount=line.amount,
        ))
        subtotal += line.amount
        if line.tax_template_id:
            line_tpl = tax_service.get_template(line.tax_template_id, current_user.company_id)
            vat_total += tax_service.tax_amount_for_line(line_tpl, line.amount)
            tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, line.amount))
        else:
            # Pre-dates the Tax Template feature: replay its flat vat_rate
            # exactly as the system behaved before, posting to the same
            # hardcoded VAT Output account the original invoice used --
            # no retroactive guess at which template it "should" have had.
            legacy_amt = line.amount * (line.vat_rate or 0) / 100
            vat_total += legacy_amt
            legacy_vat_total += legacy_amt

    discount_amount, total = _apply_discount(subtotal, vat_total, original.discount_percent)
    new_invoice.subtotal = subtotal
    new_invoice.vat_amount = vat_total
    new_invoice.discount_percent = original.discount_percent
    new_invoice.discount_amount = discount_amount
    new_invoice.total = total
    new_invoice.status = POSTED

    customer_ctrl = _control_account(CONTROL_CUSTOMER)
    sales_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="4000").first()
    cogs_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5000").first()
    stock_acct = _control_account(CONTROL_STOCK)
    discount_acct = _discount_account()
    if discount_amount and not discount_acct:
        flash("Can't amend — the 'Sales Discounts Allowed' account (4100) is missing from this branch's Chart of Accounts.", "danger")
        return redirect(url_for("sales.invoice_view", invoice_id=original.id))

    header_account_id = payment_account_id or (customer_ctrl.id if new_invoice.is_credit else None)
    lines = []
    if new_invoice.is_credit:
        lines.append(gl_service.dr(header_account_id or customer_ctrl.id, total, partner_type="customer", partner_id=new_invoice.customer_id, memo=f"Sales invoice {new_invoice.number} (amendment of {original.number})"))
    else:
        lines.append(gl_service.dr(header_account_id, total, memo=f"Cash sale {new_invoice.number} (amendment of {original.number})"))
    lines.append(gl_service.cr(sales_acct.id, subtotal, memo=f"Sales invoice {new_invoice.number} (amendment)"))
    lines.extend(tax_service.gl_lines_for_tax(tax_breakdown, subsidiary_service.active_subsidiary_id(), CR, memo=f"VAT on {new_invoice.number} (amendment)"))
    if legacy_vat_total:
        legacy_vat_output = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="2200").first()
        lines.append(gl_service.cr(legacy_vat_output.id, legacy_vat_total, memo=f"VAT on {new_invoice.number} (amendment, legacy rate)"))
    if discount_amount:
        lines.append(gl_service.dr(discount_acct.id, discount_amount, memo=f"Discount on {new_invoice.number} (amendment)"))
    if cogs_total:
        lines.append(gl_service.dr(cogs_acct.id, cogs_total, memo=f"COGS {new_invoice.number} (amendment)"))
        lines.append(gl_service.cr(stock_acct.id, cogs_total, memo=f"Stock issued {new_invoice.number} (amendment)"))

    entry = gl_service.post_journal(
        current_user.company_id, new_invoice.date, "sales_invoice", lines,
        narration=f"Sales invoice {new_invoice.number} (amendment of {original.number})",
        source_id=new_invoice.id, created_by=current_user.id,
    )
    new_invoice.journal_entry_id = entry.id

    db.session.commit()
    flash(f"Sales invoice {original.number} amended as new invoice {new_invoice.number}.", "success")
    return redirect(url_for("sales.invoice_view", invoice_id=new_invoice.id))


# ---------------- Receipt Entry ----------------
@bp.route("/receipts")
@login_required
def receipt_list():
    rows = Receipt.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(Receipt.id.desc()).all()
    return render_template("sales/receipt_list.html", rows=rows)


@bp.route("/receipts/new", methods=["GET", "POST"])
@login_required
def receipt_new():
    customers = Customer.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Customer.name).all()
    cash_bank = Account.query.filter(
        Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_SALES, ROLE_ACCOUNTS)
        customer_id = int(request.form["customer_id"])
        deposit_account_id = int(request.form["deposit_account_id"])
        amount = Decimal(request.form["amount"])
        invoice_id = request.form.get("invoice_id") or None

        receipt = Receipt(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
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


@bp.route("/receipts/<int:receipt_id>")
@login_required
def receipt_view(receipt_id):
    receipt = Receipt.query.filter_by(id=receipt_id, company_id=current_user.company_id).first_or_404()
    return render_template("sales/receipt_view.html", receipt=receipt)


@bp.route("/receipts/<int:receipt_id>/cancel", methods=["POST"])
@login_required
def receipt_cancel(receipt_id):
    require_role(ROLE_ADMIN, ROLE_SALES, ROLE_ACCOUNTS)
    receipt = Receipt.query.filter_by(id=receipt_id, company_id=current_user.company_id).first_or_404()
    if receipt.status == CANCELLED:
        flash(f"Receipt {receipt.number} is already cancelled.", "warning")
        return redirect(url_for("sales.receipt_view", receipt_id=receipt.id))

    if receipt.journal_entry_id:
        entry = JournalEntry.query.get(receipt.journal_entry_id)
        if entry and not entry.is_reversed:
            gl_service.reverse_journal(entry, narration=f"Cancellation reversal of {receipt.number}", created_by=current_user.id)
    receipt.status = CANCELLED
    db.session.commit()
    flash(f"Receipt {receipt.number} cancelled. Its ledger effect has been reversed; the receipt itself is kept for your records.", "success")
    return redirect(url_for("sales.receipt_view", receipt_id=receipt.id))


@bp.route("/receipts/<int:receipt_id>/amend", methods=["POST"])
@login_required
def receipt_amend(receipt_id):
    require_role(ROLE_ADMIN, ROLE_SALES, ROLE_ACCOUNTS)
    original = Receipt.query.filter_by(id=receipt_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled receipt can be amended.", "danger")
        return redirect(url_for("sales.receipt_view", receipt_id=original.id))
    if original.amended_to is not None:
        flash(f"Receipt {original.number} has already been amended (see {original.amended_to.number}).", "warning")
        return redirect(url_for("sales.receipt_view", receipt_id=original.id))

    new_receipt = Receipt(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(Receipt, current_user.company_id, "receipt"),
        date=datetime.utcnow().date(),
        customer_id=original.customer_id,
        deposit_account_id=original.deposit_account_id,
        invoice_id=original.invoice_id,
        amount=original.amount,
        narration=f"Amendment of {original.number}" + (f" — {original.narration}" if original.narration else ""),
        amended_from_id=original.id,
        created_by=current_user.id,
    )
    db.session.add(new_receipt)
    db.session.flush()

    customer_ctrl = _control_account(CONTROL_CUSTOMER)
    lines = [
        gl_service.dr(new_receipt.deposit_account_id, new_receipt.amount, memo=f"Receipt {new_receipt.number} (amendment of {original.number})"),
        gl_service.cr(customer_ctrl.id, new_receipt.amount, partner_type="customer", partner_id=new_receipt.customer_id, memo=f"Receipt {new_receipt.number} (amendment of {original.number})"),
    ]
    entry = gl_service.post_journal(
        current_user.company_id, new_receipt.date, "receipt", lines,
        narration=f"Receipt {new_receipt.number} (amendment of {original.number})",
        source_id=new_receipt.id, created_by=current_user.id,
    )
    new_receipt.journal_entry_id = entry.id

    db.session.commit()
    flash(f"Receipt {original.number} amended as new receipt {new_receipt.number}.", "success")
    return redirect(url_for("sales.receipt_view", receipt_id=new_receipt.id))


@bp.route("/receipts/<int:receipt_id>/print")
@login_required
def receipt_print(receipt_id):
    receipt = Receipt.query.filter_by(id=receipt_id, company_id=current_user.company_id).first_or_404()
    return render_printable(
        "sales/receipt_print.html", receipt=receipt,
        pdf_url=url_for("sales.receipt_pdf", receipt_id=receipt.id),
        back_url=url_for("sales.receipt_view", receipt_id=receipt.id),
    )


@bp.route("/receipts/<int:receipt_id>/pdf")
@login_required
def receipt_pdf(receipt_id):
    receipt = Receipt.query.filter_by(id=receipt_id, company_id=current_user.company_id).first_or_404()
    return render_printable(
        "sales/receipt_print.html", pdf=True, receipt=receipt,
        pdf_filename=f"Receipt-{receipt.number}.pdf",
    )


# ---------------- Sales Return (Credit Note) ----------------
@bp.route("/returns")
@login_required
def return_list():
    rows = SalesReturn.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(SalesReturn.id.desc()).all()
    return render_template("sales/return_list.html", rows=rows)


@bp.route("/returns/new", methods=["GET", "POST"])
@login_required
def return_new():
    customers = Customer.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Customer.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
    invoices = (
        SalesInvoice.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), status=POSTED)
        .order_by(SalesInvoice.id.desc()).limit(200).all()
    )
    tax_templates = tax_service.active_templates(current_user.company_id, TAX_SALES)

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_SALES, ROLE_ACCOUNTS)
        customer_id = int(request.form["customer_id"])
        location_id = int(request.form["location_id"])
        sales_invoice_id = request.form.get("sales_invoice_id") or None
        header_tax_template = tax_service.get_template(request.form.get("header_tax_template_id"), current_user.company_id)
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        prices = request.form.getlist("unit_price")
        vats = request.form.getlist("vat_rate") or ([""] * len(item_ids))
        line_tax_template_ids = request.form.getlist("tax_template_id") or ([""] * len(item_ids))

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("sales.return_new"))

        credit_note = SalesReturn(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(SalesReturn, current_user.company_id, "sales_return"),
            date=datetime.utcnow().date(),
            customer_id=customer_id,
            sales_invoice_id=int(sales_invoice_id) if sales_invoice_id else None,
            location_id=location_id,
            tax_template_id=header_tax_template.id if header_tax_template else None,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(credit_note)
        db.session.flush()

        subtotal = Decimal("0")
        vat_total = Decimal("0")
        cogs_total = Decimal("0")
        tax_breakdown = []
        legacy_vat_total = Decimal("0")

        for iid, qty, price, vat, tpl_id in zip(item_ids, qtys, prices, vats, line_tax_template_ids):
            item = Item.query.get(int(iid))
            qty = Decimal(qty)
            price = Decimal(price)
            amount = qty * price
            line_tpl = tax_service.get_template(tpl_id, current_user.company_id)
            if line_tpl:
                vat_amt = tax_service.tax_amount_for_line(line_tpl, amount)
                tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, amount))
                line_vat_rate = line_tpl.total_rate
            else:
                line_vat_rate = Decimal(vat or 0)
                vat_amt = amount * line_vat_rate / 100
                legacy_vat_total += vat_amt

            # value the returned stock at the item's current average cost
            bal_qty, bal_value = stock_service.current_balance(current_user.company_id, item.id, location_id)
            unit_cost = (bal_value / bal_qty) if bal_qty else item.cost_price

            stock_entry = stock_service.move_stock(
                current_user.company_id, item.id, location_id, "in", "sales_return", qty, unit_cost,
                source_id=credit_note.id,
            )
            if stock_entry:
                cogs_total += stock_entry.value

            db.session.add(SalesReturnLine(
                return_id=credit_note.id, item_id=item.id, qty=qty, unit_price=price,
                unit_cost=unit_cost, tax_template_id=line_tpl.id if line_tpl else None,
                vat_rate=line_vat_rate, amount=amount,
            ))
            subtotal += amount
            vat_total += vat_amt

        total = subtotal + vat_total
        credit_note.subtotal = subtotal
        credit_note.vat_amount = vat_total
        credit_note.total = total
        credit_note.status = POSTED

        customer_ctrl = _control_account(CONTROL_CUSTOMER)
        sales_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="4000").first()
        cogs_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5000").first()
        stock_acct = _control_account(CONTROL_STOCK)

        lines = [
            gl_service.dr(sales_acct.id, subtotal, memo=f"Sales return {credit_note.number}"),
        ]
        lines.extend(tax_service.gl_lines_for_tax(tax_breakdown, subsidiary_service.active_subsidiary_id(), DR, memo=f"VAT reversed {credit_note.number}"))
        if legacy_vat_total:
            legacy_vat_output = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="2200").first()
            lines.append(gl_service.dr(legacy_vat_output.id, legacy_vat_total, memo=f"VAT reversed {credit_note.number} (no tax template)"))
        lines.append(gl_service.cr(customer_ctrl.id, total, partner_type="customer", partner_id=customer_id, memo=f"Sales return {credit_note.number}"))
        if cogs_total:
            lines.append(gl_service.dr(stock_acct.id, cogs_total, memo=f"Stock returned {credit_note.number}"))
            lines.append(gl_service.cr(cogs_acct.id, cogs_total, memo=f"COGS reversed {credit_note.number}"))

        entry = gl_service.post_journal(
            current_user.company_id, credit_note.date, "sales_return", lines,
            narration=f"Sales return {credit_note.number}", source_id=credit_note.id, created_by=current_user.id,
        )
        credit_note.journal_entry_id = entry.id

        db.session.commit()
        flash(f"Sales return {credit_note.number} posted.", "success")
        return redirect(url_for("sales.return_list"))

    return render_template(
        "sales/return_form.html", customers=customers, items=items, locations=locations, invoices=invoices,
        tax_templates=tax_templates,
    )


@bp.route("/returns/<int:return_id>")
@login_required
def return_view(return_id):
    credit_note = SalesReturn.query.filter_by(id=return_id, company_id=current_user.company_id).first_or_404()
    return render_template("sales/return_view.html", credit_note=credit_note)


@bp.route("/returns/<int:return_id>/cancel", methods=["POST"])
@login_required
def return_cancel(return_id):
    require_role(ROLE_ADMIN, ROLE_SALES, ROLE_ACCOUNTS)
    credit_note = SalesReturn.query.filter_by(id=return_id, company_id=current_user.company_id).first_or_404()
    if credit_note.status == CANCELLED:
        flash(f"Sales return {credit_note.number} is already cancelled.", "warning")
        return redirect(url_for("sales.return_view", return_id=credit_note.id))

    _reverse_sales_return_postings(credit_note, "Cancellation reversal of")
    credit_note.status = CANCELLED
    db.session.commit()
    flash(f"Sales return {credit_note.number} cancelled. Its ledger and stock effects have been reversed; the return itself is kept for your records.", "success")
    return redirect(url_for("sales.return_view", return_id=credit_note.id))


@bp.route("/returns/<int:return_id>/amend", methods=["POST"])
@login_required
def return_amend(return_id):
    require_role(ROLE_ADMIN, ROLE_SALES, ROLE_ACCOUNTS)
    original = SalesReturn.query.filter_by(id=return_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled sales return can be amended.", "danger")
        return redirect(url_for("sales.return_view", return_id=original.id))
    if original.amended_to is not None:
        flash(f"Sales return {original.number} has already been amended (see {original.amended_to.number}).", "warning")
        return redirect(url_for("sales.return_view", return_id=original.id))

    new_return = SalesReturn(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(SalesReturn, current_user.company_id, "sales_return"),
        date=datetime.utcnow().date(),
        customer_id=original.customer_id,
        sales_invoice_id=original.sales_invoice_id,
        location_id=original.location_id,
        tax_template_id=original.tax_template_id,
        narration=f"Amendment of {original.number}" + (f" — {original.narration}" if original.narration else ""),
        amended_from_id=original.id,
        created_by=current_user.id,
    )
    db.session.add(new_return)
    db.session.flush()

    subtotal = Decimal("0")
    vat_total = Decimal("0")
    cogs_total = Decimal("0")
    tax_breakdown = []
    legacy_vat_total = Decimal("0")  # lines predating Tax Templates (no tax_template_id) -- see below
    for line in original.lines:
        stock_entry = stock_service.move_stock(
            current_user.company_id, line.item_id, new_return.location_id, "in", "sales_return",
            line.qty, line.unit_cost, source_id=new_return.id,
        )
        if stock_entry:
            cogs_total += stock_entry.value
        db.session.add(SalesReturnLine(
            return_id=new_return.id, item_id=line.item_id, qty=line.qty, unit_price=line.unit_price,
            unit_cost=line.unit_cost, tax_template_id=line.tax_template_id,
            vat_rate=line.vat_rate, amount=line.amount,
        ))
        subtotal += line.amount
        if line.tax_template_id:
            line_tpl = tax_service.get_template(line.tax_template_id, current_user.company_id)
            vat_amt = tax_service.tax_amount_for_line(line_tpl, line.amount)
            tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, line.amount))
        else:
            legacy_amt = line.amount * (line.vat_rate or 0) / 100
            legacy_vat_total += legacy_amt
            vat_amt = legacy_amt
        vat_total += vat_amt

    total = subtotal + vat_total
    new_return.subtotal = subtotal
    new_return.vat_amount = vat_total
    new_return.total = total
    new_return.status = POSTED

    customer_ctrl = _control_account(CONTROL_CUSTOMER)
    sales_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="4000").first()
    cogs_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5000").first()
    stock_acct = _control_account(CONTROL_STOCK)

    lines = [gl_service.dr(sales_acct.id, subtotal, memo=f"Sales return {new_return.number} (amendment of {original.number})")]
    lines.extend(tax_service.gl_lines_for_tax(tax_breakdown, subsidiary_service.active_subsidiary_id(), DR, memo=f"VAT reversed {new_return.number} (amendment)"))
    if legacy_vat_total:
        legacy_vat_output = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="2200").first()
        lines.append(gl_service.dr(legacy_vat_output.id, legacy_vat_total, memo=f"VAT reversed {new_return.number} (amendment, legacy rate)"))
    lines.append(gl_service.cr(customer_ctrl.id, total, partner_type="customer", partner_id=new_return.customer_id, memo=f"Sales return {new_return.number} (amendment of {original.number})"))
    if cogs_total:
        lines.append(gl_service.dr(stock_acct.id, cogs_total, memo=f"Stock returned {new_return.number} (amendment)"))
        lines.append(gl_service.cr(cogs_acct.id, cogs_total, memo=f"COGS reversed {new_return.number} (amendment)"))

    entry = gl_service.post_journal(
        current_user.company_id, new_return.date, "sales_return", lines,
        narration=f"Sales return {new_return.number} (amendment of {original.number})",
        source_id=new_return.id, created_by=current_user.id,
    )
    new_return.journal_entry_id = entry.id

    db.session.commit()
    flash(f"Sales return {original.number} amended as new return {new_return.number}.", "success")
    return redirect(url_for("sales.return_view", return_id=new_return.id))


# ---------------- Proforma Invoice ----------------
@bp.route("/proformas")
@login_required
def proforma_list():
    rows = ProformaInvoice.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(ProformaInvoice.id.desc()).all()
    return render_template("sales/proforma_list.html", rows=rows)


@bp.route("/proformas/new", methods=["GET", "POST"])
@login_required
def proforma_new():
    customers = Customer.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Customer.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    tax_templates = tax_service.active_templates(current_user.company_id, TAX_SALES)

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_SALES)
        customer_id = int(request.form["customer_id"])
        valid_until = request.form.get("valid_until") or None
        header_tax_template = tax_service.get_template(request.form.get("header_tax_template_id"), current_user.company_id)
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        prices = request.form.getlist("unit_price")
        vats = request.form.getlist("vat_rate") or ([""] * len(item_ids))
        line_tax_template_ids = request.form.getlist("tax_template_id") or ([""] * len(item_ids))

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("sales.proforma_new"))

        proforma = ProformaInvoice(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(ProformaInvoice, current_user.company_id, "proforma_invoice"),
            date=datetime.utcnow().date(),
            customer_id=customer_id,
            valid_until=datetime.strptime(valid_until, "%Y-%m-%d").date() if valid_until else None,
            tax_template_id=header_tax_template.id if header_tax_template else None,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(proforma)
        db.session.flush()

        subtotal = Decimal("0")
        vat_total = Decimal("0")
        for iid, qty, price, vat, tpl_id in zip(item_ids, qtys, prices, vats, line_tax_template_ids):
            qty = Decimal(qty)
            price = Decimal(price)
            amount = qty * price
            line_tpl = tax_service.get_template(tpl_id, current_user.company_id)
            if line_tpl:
                vat_amt = tax_service.tax_amount_for_line(line_tpl, amount)
                line_vat_rate = line_tpl.total_rate
            else:
                line_vat_rate = Decimal(vat or 0)
                vat_amt = amount * line_vat_rate / 100
            subtotal += amount
            vat_total += vat_amt
            db.session.add(ProformaInvoiceLine(
                proforma_id=proforma.id, item_id=int(iid), qty=qty, unit_price=price,
                tax_template_id=line_tpl.id if line_tpl else None,
                vat_rate=line_vat_rate, amount=amount,
            ))

        proforma.subtotal = subtotal
        proforma.vat_amount = vat_total
        proforma.total = subtotal + vat_total
        db.session.commit()
        flash(f"Proforma invoice {proforma.number} saved.", "success")
        return redirect(url_for("sales.proforma_view", proforma_id=proforma.id))

    return render_template("sales/proforma_form.html", customers=customers, items=items, tax_templates=tax_templates)


@bp.route("/proformas/<int:proforma_id>")
@login_required
def proforma_view(proforma_id):
    proforma = ProformaInvoice.query.filter_by(id=proforma_id, company_id=current_user.company_id).first_or_404()
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
    cash_bank = Account.query.filter(
        Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()
    return render_template("sales/proforma_view.html", proforma=proforma, locations=locations, cash_bank=cash_bank)


@bp.route("/proformas/<int:proforma_id>/convert", methods=["POST"])
@login_required
def proforma_to_invoice(proforma_id):
    """Convert an open Proforma Invoice into a posted Sales Invoice once
    the customer confirms — issues stock and posts the GL exactly as a
    normal sale would."""
    require_role(ROLE_ADMIN, ROLE_SALES)
    proforma = ProformaInvoice.query.filter_by(id=proforma_id, company_id=current_user.company_id).first_or_404()
    if proforma.status != OPEN:
        flash("This proforma invoice has already been converted or cancelled.", "danger")
        return redirect(url_for("sales.proforma_view", proforma_id=proforma.id))

    location_id = int(request.form["location_id"])
    is_credit = request.form.get("is_credit") == "on"
    payment_account_id = request.form.get("payment_account_id")
    payment_terms_days = int(request.form.get("payment_terms_days") or 0) if is_credit else 0
    if not is_credit and not payment_account_id:
        flash("Select a bank/cash account for a cash sale.", "danger")
        return redirect(url_for("sales.proforma_view", proforma_id=proforma.id))

    invoice = SalesInvoice(
        company_id=current_user.company_id,
        subsidiary_id=proforma.subsidiary_id,
        number=next_number(SalesInvoice, current_user.company_id, "sales_invoice"),
        date=datetime.utcnow().date(),
        customer_id=proforma.customer_id,
        location_id=location_id,
        is_credit=is_credit,
        payment_terms_days=payment_terms_days,
        tax_template_id=proforma.tax_template_id,
        narration=f"From proforma invoice {proforma.number}",
        created_by=current_user.id,
    )
    db.session.add(invoice)
    db.session.flush()

    subtotal = Decimal("0")
    vat_total = Decimal("0")
    cogs_total = Decimal("0")
    # Same dual-path split as every other GL-posting document: a line
    # carrying its own tax_template_id (set when the proforma was
    # created) replays through the template engine for per-account
    # posting; a legacy line (no template, pre-dates the feature)
    # replays its flat vat_rate into a single pooled posting, exactly
    # as before.
    tax_breakdown = []
    legacy_vat_total = Decimal("0")
    for l in proforma.lines:
        stock_entry = stock_service.move_stock(
            current_user.company_id, l.item_id, location_id, "out", "sale", l.qty, None,
            source_id=invoice.id,
        )
        if stock_entry:
            cogs_total += stock_entry.value
        item = Item.query.get(l.item_id)
        line_tpl = tax_service.get_template(l.tax_template_id, current_user.company_id)
        if line_tpl:
            tax_breakdown.extend(tax_service.component_breakdown_for_line(line_tpl, l.amount))
        else:
            legacy_vat_total += l.amount * l.vat_rate / 100
        db.session.add(SalesInvoiceLine(
            invoice_id=invoice.id, item_id=l.item_id, qty=l.qty, unit_price=l.unit_price,
            unit_cost=stock_entry.unit_cost if stock_entry else item.cost_price,
            tax_template_id=l.tax_template_id, vat_rate=l.vat_rate, amount=l.amount,
        ))
        subtotal += l.amount
        vat_total += l.amount * l.vat_rate / 100

    total = subtotal + vat_total
    invoice.subtotal = subtotal
    invoice.vat_amount = vat_total
    invoice.total = total
    invoice.status = POSTED

    customer_ctrl = _control_account(CONTROL_CUSTOMER)
    sales_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="4000").first()
    cogs_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5000").first()
    stock_acct = _control_account(CONTROL_STOCK)

    lines = []
    if is_credit:
        lines.append(gl_service.dr(customer_ctrl.id, total, partner_type="customer", partner_id=proforma.customer_id, memo=f"Sales invoice {invoice.number}"))
    else:
        lines.append(gl_service.dr(int(payment_account_id), total, memo=f"Cash sale {invoice.number}"))
    lines.append(gl_service.cr(sales_acct.id, subtotal, memo=f"Sales invoice {invoice.number}"))
    lines.extend(tax_service.gl_lines_for_tax(tax_breakdown, subsidiary_service.active_subsidiary_id(), CR, memo=f"VAT on {invoice.number}"))
    if legacy_vat_total:
        legacy_vat_output = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="2200").first()
        lines.append(gl_service.cr(legacy_vat_output.id, legacy_vat_total, memo=f"VAT on {invoice.number} (no tax template)"))
    if cogs_total:
        lines.append(gl_service.dr(cogs_acct.id, cogs_total, memo=f"COGS {invoice.number}"))
        lines.append(gl_service.cr(stock_acct.id, cogs_total, memo=f"Stock issued {invoice.number}"))

    entry = gl_service.post_journal(
        current_user.company_id, invoice.date, "sales_invoice", lines,
        narration=f"Sales invoice {invoice.number} (from proforma {proforma.number})",
        source_id=invoice.id, created_by=current_user.id,
    )
    invoice.journal_entry_id = entry.id
    proforma.status = CONVERTED
    proforma.sales_invoice_id = invoice.id

    db.session.commit()
    flash(f"Proforma invoice {proforma.number} converted to invoice {invoice.number}.", "success")
    return redirect(url_for("sales.invoice_view", invoice_id=invoice.id))


@bp.route("/proformas/<int:proforma_id>/cancel", methods=["POST"])
@login_required
def proforma_cancel(proforma_id):
    require_role(ROLE_ADMIN, ROLE_SALES)
    proforma = ProformaInvoice.query.filter_by(id=proforma_id, company_id=current_user.company_id).first_or_404()
    if proforma.status != OPEN:
        flash("Only an open proforma invoice can be cancelled.", "danger")
        return redirect(url_for("sales.proforma_view", proforma_id=proforma.id))
    proforma.status = PIPE_CANCELLED
    db.session.commit()
    flash(f"Proforma invoice {proforma.number} cancelled.", "success")
    return redirect(url_for("sales.proforma_view", proforma_id=proforma.id))
