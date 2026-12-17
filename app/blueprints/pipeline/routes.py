from datetime import datetime
from decimal import Decimal

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, CONTROL_CUSTOMER, CONTROL_BANK, CONTROL_CASH, CONTROL_STOCK
from app.models.masters import Customer, Item, StockLocation
from app.models.sales import SalesInvoice, SalesInvoiceLine, POSTED
from app.models.pipeline import Quotation, QuotationLine, SalesOrder, SalesOrderLine, OPEN, CONVERTED, CANCELLED
from app.models.tenant import ROLE_ADMIN, ROLE_SALES
from app.services import gl_service, stock_service, subsidiary_service
from app.services.numbering import next_number
from app.utils import require_role, roles_required

bp = Blueprint("pipeline", __name__)


# ---------------- Quotation ----------------
@bp.route("/quotations")
@login_required
def quotation_list():
    rows = Quotation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(Quotation.id.desc()).all()
    return render_template("pipeline/quotation_list.html", rows=rows)


@bp.route("/quotations/new", methods=["GET", "POST"])
@login_required
def quotation_new():
    customers = Customer.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Customer.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_SALES)
        customer_id = int(request.form["customer_id"])
        valid_until = request.form.get("valid_until") or None
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        prices = request.form.getlist("unit_price")
        vats = request.form.getlist("vat_rate")

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("pipeline.quotation_new"))

        quote = Quotation(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(Quotation, current_user.company_id, "quotation"),
            date=datetime.utcnow().date(),
            customer_id=customer_id,
            valid_until=datetime.strptime(valid_until, "%Y-%m-%d").date() if valid_until else None,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(quote)
        db.session.flush()

        subtotal = Decimal("0")
        vat_total = Decimal("0")
        for iid, qty, price, vat in zip(item_ids, qtys, prices, vats):
            qty = Decimal(qty)
            price = Decimal(price)
            vat_rate = Decimal(vat or 0)
            amount = qty * price
            subtotal += amount
            vat_total += amount * vat_rate / 100
            db.session.add(QuotationLine(
                quotation_id=quote.id, item_id=int(iid), qty=qty, unit_price=price,
                vat_rate=vat_rate, amount=amount,
            ))

        quote.subtotal = subtotal
        quote.vat_amount = vat_total
        quote.total = subtotal + vat_total
        db.session.commit()
        flash(f"Quotation {quote.number} saved.", "success")
        return redirect(url_for("pipeline.quotation_view", quotation_id=quote.id))

    return render_template("pipeline/quotation_form.html", customers=customers, items=items)


@bp.route("/quotations/<int:quotation_id>")
@login_required
def quotation_view(quotation_id):
    quote = Quotation.query.filter_by(id=quotation_id, company_id=current_user.company_id).first_or_404()
    return render_template("pipeline/quotation_view.html", quote=quote)


@bp.route("/quotations/<int:quotation_id>/convert", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_SALES)
def quotation_to_order(quotation_id):
    quote = Quotation.query.filter_by(id=quotation_id, company_id=current_user.company_id).first_or_404()
    if quote.status != OPEN:
        flash("This quotation has already been converted or cancelled.", "danger")
        return redirect(url_for("pipeline.quotation_view", quotation_id=quote.id))

    order = SalesOrder(
        company_id=current_user.company_id,
        subsidiary_id=quote.subsidiary_id,
        number=next_number(SalesOrder, current_user.company_id, "sales_order"),
        date=datetime.utcnow().date(),
        customer_id=quote.customer_id,
        quotation_id=quote.id,
        subtotal=quote.subtotal,
        vat_amount=quote.vat_amount,
        total=quote.total,
        narration=f"From quotation {quote.number}",
        created_by=current_user.id,
    )
    db.session.add(order)
    db.session.flush()
    for l in quote.lines:
        db.session.add(SalesOrderLine(
            order_id=order.id, item_id=l.item_id, qty=l.qty, unit_price=l.unit_price,
            vat_rate=l.vat_rate, amount=l.amount,
        ))
    quote.status = CONVERTED
    db.session.commit()
    flash(f"Sales order {order.number} created from quotation {quote.number}.", "success")
    return redirect(url_for("pipeline.order_view", order_id=order.id))


@bp.route("/quotations/<int:quotation_id>/cancel", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_SALES)
def quotation_cancel(quotation_id):
    quote = Quotation.query.filter_by(id=quotation_id, company_id=current_user.company_id).first_or_404()
    if quote.status != OPEN:
        flash("Only an open quotation can be cancelled.", "danger")
        return redirect(url_for("pipeline.quotation_view", quotation_id=quote.id))
    quote.status = CANCELLED
    db.session.commit()
    flash(f"Quotation {quote.number} cancelled.", "success")
    return redirect(url_for("pipeline.quotation_view", quotation_id=quote.id))


# ---------------- Sales Order ----------------
@bp.route("/orders")
@login_required
def order_list():
    rows = SalesOrder.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(SalesOrder.id.desc()).all()
    return render_template("pipeline/order_list.html", rows=rows)


@bp.route("/orders/new", methods=["GET", "POST"])
@login_required
def order_new():
    customers = Customer.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Customer.name).all()
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_SALES)
        customer_id = int(request.form["customer_id"])
        delivery_date = request.form.get("delivery_date") or None
        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        prices = request.form.getlist("unit_price")
        vats = request.form.getlist("vat_rate")

        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("pipeline.order_new"))

        order = SalesOrder(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(SalesOrder, current_user.company_id, "sales_order"),
            date=datetime.utcnow().date(),
            customer_id=customer_id,
            delivery_date=datetime.strptime(delivery_date, "%Y-%m-%d").date() if delivery_date else None,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(order)
        db.session.flush()

        subtotal = Decimal("0")
        vat_total = Decimal("0")
        for iid, qty, price, vat in zip(item_ids, qtys, prices, vats):
            qty = Decimal(qty)
            price = Decimal(price)
            vat_rate = Decimal(vat or 0)
            amount = qty * price
            subtotal += amount
            vat_total += amount * vat_rate / 100
            db.session.add(SalesOrderLine(
                order_id=order.id, item_id=int(iid), qty=qty, unit_price=price,
                vat_rate=vat_rate, amount=amount,
            ))

        order.subtotal = subtotal
        order.vat_amount = vat_total
        order.total = subtotal + vat_total
        db.session.commit()
        flash(f"Sales order {order.number} saved.", "success")
        return redirect(url_for("pipeline.order_view", order_id=order.id))

    return render_template("pipeline/order_form.html", customers=customers, items=items)


@bp.route("/orders/<int:order_id>")
@login_required
def order_view(order_id):
    order = SalesOrder.query.filter_by(id=order_id, company_id=current_user.company_id).first_or_404()
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
    cash_bank = Account.query.filter(
        Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
        Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
    ).all()
    return render_template("pipeline/order_view.html", order=order, locations=locations, cash_bank=cash_bank)


@bp.route("/orders/<int:order_id>/convert", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_SALES)
def order_to_invoice(order_id):
    """Convert an open Sales Order into a posted Sales Invoice: issues
    stock and posts the same GL entries a normal sales invoice would."""
    order = SalesOrder.query.filter_by(id=order_id, company_id=current_user.company_id).first_or_404()
    if order.status != OPEN:
        flash("This sales order has already been converted or cancelled.", "danger")
        return redirect(url_for("pipeline.order_view", order_id=order.id))

    location_id = int(request.form["location_id"])
    is_credit = request.form.get("is_credit") == "on"
    payment_account_id = request.form.get("payment_account_id")
    if not is_credit and not payment_account_id:
        flash("Select a bank/cash account for a cash sale.", "danger")
        return redirect(url_for("pipeline.order_view", order_id=order.id))

    invoice = SalesInvoice(
        company_id=current_user.company_id,
        subsidiary_id=order.subsidiary_id,
        number=next_number(SalesInvoice, current_user.company_id, "sales_invoice"),
        date=datetime.utcnow().date(),
        customer_id=order.customer_id,
        location_id=location_id,
        is_credit=is_credit,
        narration=f"From sales order {order.number}",
        created_by=current_user.id,
    )
    db.session.add(invoice)
    db.session.flush()

    subtotal = Decimal("0")
    vat_total = Decimal("0")
    cogs_total = Decimal("0")
    for l in order.lines:
        stock_entry = stock_service.move_stock(
            current_user.company_id, l.item_id, location_id, "out", "sale", l.qty, None,
            source_id=invoice.id,
        )
        if stock_entry:
            cogs_total += stock_entry.value
        item = Item.query.get(l.item_id)
        db.session.add(SalesInvoiceLine(
            invoice_id=invoice.id, item_id=l.item_id, qty=l.qty, unit_price=l.unit_price,
            unit_cost=stock_entry.unit_cost if stock_entry else item.cost_price, vat_rate=l.vat_rate, amount=l.amount,
        ))
        subtotal += l.amount
        vat_total += l.amount * l.vat_rate / 100

    total = subtotal + vat_total
    invoice.subtotal = subtotal
    invoice.vat_amount = vat_total
    invoice.total = total
    invoice.status = POSTED

    customer_ctrl = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_CUSTOMER).first()
    sales_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="4000").first()
    vat_output = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="2200").first()
    cogs_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5000").first()
    stock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_STOCK).first()

    lines = []
    if is_credit:
        lines.append(gl_service.dr(customer_ctrl.id, total, partner_type="customer", partner_id=order.customer_id, memo=f"Sales invoice {invoice.number}"))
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
        narration=f"Sales invoice {invoice.number} (from order {order.number})",
        source_id=invoice.id, created_by=current_user.id,
    )
    invoice.journal_entry_id = entry.id
    order.status = CONVERTED
    order.sales_invoice_id = invoice.id

    db.session.commit()
    flash(f"Sales order {order.number} converted to invoice {invoice.number}.", "success")
    return redirect(url_for("sales.invoice_view", invoice_id=invoice.id))


@bp.route("/orders/<int:order_id>/cancel", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN, ROLE_SALES)
def order_cancel(order_id):
    order = SalesOrder.query.filter_by(id=order_id, company_id=current_user.company_id).first_or_404()
    if order.status != OPEN:
        flash("Only an open sales order can be cancelled.", "danger")
        return redirect(url_for("pipeline.order_view", order_id=order.id))
    order.status = CANCELLED
    db.session.commit()
    flash(f"Sales order {order.number} cancelled.", "success")
    return redirect(url_for("pipeline.order_view", order_id=order.id))
