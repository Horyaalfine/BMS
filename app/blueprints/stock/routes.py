from datetime import datetime
from decimal import Decimal

from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, CONTROL_STOCK, CONTROL_SUPPLIER
from app.models.masters import Item, StockLocation, Supplier
from app.models.purchase import PurchaseInvoice, PurchaseInvoiceLine
from app.models.stock import StockTransfer, StockTransferLine
from app.models.stock_extra import (
    LandedCostVoucher, LandedCostCharge, LandedCostAllocation, AMOUNT, QTY,
    StockReconciliation, StockReconciliationLine,
)
from app.models.sales import POSTED, CANCELLED
from app.models.gl import JournalEntry
from app.models.tenant import ROLE_ADMIN, ROLE_WAREHOUSE
from app.services import gl_service, stock_service, subsidiary_service
from app.services.numbering import next_number
from app.utils import require_role

bp = Blueprint("stock", __name__)


@bp.route("/on-hand")
@login_required
def on_hand():
    rows = stock_service.stock_on_hand(current_user.company_id)
    items = {i.id: i for i in Item.query.filter_by(company_id=current_user.company_id).all()}
    locations = {l.id: l for l in StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()}
    data = [
        {
            "item": items.get(iid),
            "location": locations.get(lid),
            "qty": qty,
            "value": value,
        }
        for iid, lid, qty, value in rows
        if qty != 0
    ]
    data.sort(key=lambda r: (r["item"].name if r["item"] else "", r["location"].name if r["location"] else ""))
    return render_template("stock/on_hand.html", rows=data)


@bp.route("/transfers")
@login_required
def transfer_list():
    rows = StockTransfer.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(StockTransfer.id.desc()).all()
    return render_template("stock/transfer_list.html", rows=rows)


@bp.route("/transfers/new", methods=["GET", "POST"])
@login_required
def transfer_new():
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
        from_location_id = int(request.form["from_location_id"])
        to_location_id = int(request.form["to_location_id"])
        if from_location_id == to_location_id:
            flash("From and To locations must be different.", "danger")
            return redirect(url_for("stock.transfer_new"))

        item_ids = request.form.getlist("item_id")
        qtys = request.form.getlist("qty")
        if not item_ids:
            flash("Add at least one line item.", "danger")
            return redirect(url_for("stock.transfer_new"))

        transfer = StockTransfer(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(StockTransfer, current_user.company_id, "stock_transfer"),
            date=datetime.utcnow().date(),
            from_location_id=from_location_id,
            to_location_id=to_location_id,
            narration=request.form.get("narration"),
            status="posted",
            created_by=current_user.id,
        )
        db.session.add(transfer)
        db.session.flush()

        for iid, qty in zip(item_ids, qtys):
            qty = Decimal(qty)
            if qty <= 0:
                continue
            db.session.add(StockTransferLine(transfer_id=transfer.id, item_id=int(iid), qty=qty))
            out_entry = stock_service.move_stock(
                current_user.company_id, int(iid), from_location_id, "out", "transfer_out", qty, None,
                source_id=transfer.id,
            )
            stock_service.move_stock(
                current_user.company_id, int(iid), to_location_id, "in", "transfer_in", qty, out_entry.unit_cost,
                source_id=transfer.id,
            )

        db.session.commit()
        flash(f"Stock transfer {transfer.number} posted.", "success")
        return redirect(url_for("stock.transfer_list"))

    return render_template("stock/transfer_form.html", items=items, locations=locations)


@bp.route("/transfers/<int:transfer_id>/cancel", methods=["POST"])
@login_required
def transfer_cancel(transfer_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
    transfer = StockTransfer.query.filter_by(id=transfer_id, company_id=current_user.company_id).first_or_404()
    if transfer.status == CANCELLED:
        flash("This stock transfer is already cancelled.", "warning")
        return redirect(url_for("stock.transfer_list"))

    for l in transfer.lines:
        # Undo: move the qty back from "to" to "from", at the same cost
        # the original transfer carried it at (read off the transfer_in
        # ledger line so the reversal is exact even after further
        # movement/valuation changes at either location).
        from app.models.stock import StockLedgerEntry
        in_entry = StockLedgerEntry.query.filter_by(
            company_id=current_user.company_id, item_id=l.item_id, location_id=transfer.to_location_id,
            txn_type="transfer_in", source_id=transfer.id,
        ).first()
        unit_cost = in_entry.unit_cost if in_entry else None
        stock_service.move_stock(
            current_user.company_id, l.item_id, transfer.to_location_id, "out", "transfer_cancel", l.qty, unit_cost,
            source_id=transfer.id,
        )
        stock_service.move_stock(
            current_user.company_id, l.item_id, transfer.from_location_id, "in", "transfer_cancel", l.qty, unit_cost,
            source_id=transfer.id,
        )

    transfer.status = CANCELLED
    db.session.commit()
    flash(f"Stock transfer {transfer.number} cancelled — stock moved back.", "success")
    return redirect(url_for("stock.transfer_list"))


# ---------------- Landed Cost Voucher ----------------
@bp.route("/landed-cost-vouchers")
@login_required
def lcv_list():
    rows = LandedCostVoucher.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(LandedCostVoucher.id.desc()).all()
    return render_template("stock/lcv_list.html", rows=rows)


@bp.route("/landed-cost-vouchers/invoice-lines/<int:invoice_id>")
@login_required
def lcv_invoice_lines(invoice_id):
    """JSON: the selected purchase invoice's lines, for the 'Get Items From
    Purchase Receipts' live preview on the New Landed Cost Voucher form —
    so the user sees what they're apportioning charges across before they
    save anything."""
    invoice = PurchaseInvoice.query.filter_by(id=invoice_id, company_id=current_user.company_id).first_or_404()
    return jsonify({
        "invoice_total": float(invoice.total or 0),
        "lines": [
            {
                "item_code": l.item.code if l.item else "",
                "item_name": l.item.name if l.item else "",
                "qty": float(l.qty),
                "rate": float(l.landed_unit_cost or l.unit_cost),
                "amount": float(l.amount),
            }
            for l in invoice.lines
        ],
    })


@bp.route("/landed-cost-vouchers/new", methods=["GET", "POST"])
@login_required
def lcv_new():
    invoices = (
        PurchaseInvoice.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id())
        .order_by(PurchaseInvoice.id.desc()).limit(200).all()
    )
    suppliers = Supplier.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Supplier.name).all()
    preselect_invoice_id = request.args.get("purchase_invoice_id", type=int)

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
        purchase_invoice_id = int(request.form["purchase_invoice_id"])
        distribute_basis = request.form.get("distribute_basis") or AMOUNT
        if distribute_basis not in (AMOUNT, QTY):
            distribute_basis = AMOUNT
        invoice = PurchaseInvoice.query.filter_by(id=purchase_invoice_id, company_id=current_user.company_id).first_or_404()

        remarks_list = request.form.getlist("remarks")
        supplier_ids = request.form.getlist("charge_supplier_id")
        amounts = request.form.getlist("charge_amount")
        charge_rows = [
            {"remarks": r, "supplier_id": int(s), "amount": Decimal(a)}
            for r, s, a in zip(remarks_list, supplier_ids, amounts)
            if s and a and Decimal(a) > 0
        ]

        if not charge_rows:
            flash("Add at least one charge with a supplier and a positive amount.", "danger")
            return redirect(url_for("stock.lcv_new"))
        if not invoice.lines:
            flash("The selected purchase invoice has no line items.", "danger")
            return redirect(url_for("stock.lcv_new"))

        total_charges = sum((c["amount"] for c in charge_rows), Decimal("0"))

        voucher = LandedCostVoucher(
            company_id=current_user.company_id,
            subsidiary_id=invoice.subsidiary_id,
            number=next_number(LandedCostVoucher, current_user.company_id, "landed_cost_voucher"),
            date=datetime.utcnow().date(),
            purchase_invoice_id=purchase_invoice_id,
            distribute_basis=distribute_basis,
            total_charges=total_charges,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(voucher)
        db.session.flush()

        for c in charge_rows:
            db.session.add(LandedCostCharge(
                voucher_id=voucher.id, remarks=c["remarks"], supplier_id=c["supplier_id"], amount=c["amount"],
            ))

        _apply_lcv_allocations_and_gl(voucher, invoice, charge_rows, distribute_basis, total_charges)
        db.session.commit()
        flash(f"Landed cost voucher {voucher.number} posted.", "success")
        return redirect(url_for("stock.lcv_view", voucher_id=voucher.id))

    return render_template(
        "stock/lcv_form.html", invoices=invoices, suppliers=suppliers, preselect_invoice_id=preselect_invoice_id,
    )


def _apply_lcv_allocations_and_gl(voucher, invoice, charge_rows, distribute_basis, total_charges):
    """Apportion the total charges across the invoice's lines, by value or
    by quantity, and capitalise the result into stock without changing
    quantity on hand. landed_unit_cost and item.cost_price are cumulative
    running totals, so this just adds this voucher's own share on top --
    which is also what makes _reverse_lcv_allocations below safe to do in
    any order relative to other vouchers on the same invoice: it only
    ever subtracts the exact delta this voucher itself added. Posts the
    GL entry (Dr Stock, Cr each charge's supplier) and shared by both
    lcv_new and lcv_amend."""
    if distribute_basis == QTY:
        total_basis = sum((l.qty for l in invoice.lines), Decimal("0"))
    else:
        total_basis = sum((l.amount for l in invoice.lines), Decimal("0"))

    for l in invoice.lines:
        basis_value = l.qty if distribute_basis == QTY else l.amount
        share = (basis_value / total_basis * total_charges) if total_basis else Decimal("0")
        additional_unit_cost = (share / l.qty) if l.qty else Decimal("0")
        new_landed_unit_cost = (l.landed_unit_cost or l.unit_cost) + additional_unit_cost
        l.landed_unit_cost = new_landed_unit_cost

        stock_service.adjust_stock_value(
            voucher.company_id, l.item_id, invoice.location_id, share,
            txn_type="landed_cost", date=voucher.date, source_id=voucher.id,
        )
        # nudge the item's last-known cost up by its per-unit share, for future reference
        item = Item.query.get(l.item_id)
        item.cost_price = (item.cost_price or Decimal("0")) + additional_unit_cost

        db.session.add(LandedCostAllocation(
            voucher_id=voucher.id, invoice_line_id=l.id, item_id=l.item_id, qty=l.qty,
            original_amount=l.amount, allocated_charge=share,
            additional_unit_cost=additional_unit_cost, new_landed_unit_cost=new_landed_unit_cost,
        ))

    # The invoice's own location pins this to a real subsidiary -- the
    # voucher itself has no subsidiary_id of its own yet.
    lcv_subsidiary_id = invoice.location.subsidiary_id
    stock_acct = Account.query.filter_by(subsidiary_id=lcv_subsidiary_id, control_type=CONTROL_STOCK).first()
    supplier_ctrl = Account.query.filter_by(subsidiary_id=lcv_subsidiary_id, control_type=CONTROL_SUPPLIER).first()
    gl_lines = [gl_service.dr(stock_acct.id, total_charges, memo=f"Landed cost {voucher.number}")]
    for c in charge_rows:
        gl_lines.append(gl_service.cr(
            supplier_ctrl.id, c["amount"], partner_type="supplier", partner_id=c["supplier_id"],
            memo=f"Landed cost {voucher.number}" + (f" — {c['remarks']}" if c["remarks"] else ""),
        ))
    entry = gl_service.post_journal(
        voucher.company_id, voucher.date, "landed_cost_voucher", gl_lines,
        narration=voucher.narration or f"Landed cost voucher {voucher.number}",
        source_id=voucher.id, created_by=voucher.created_by,
    )
    voucher.journal_entry_id = entry.id


def _reverse_lcv_allocations(voucher):
    """Unwind exactly what this voucher's own allocations added: subtract
    each line's additional_unit_cost back out of landed_unit_cost and the
    item's running cost_price, and reverse the capitalised stock value at
    that location. This is safe regardless of whether later vouchers have
    since added further charges on top of the same invoice, because each
    allocation only ever recorded its own delta -- it never overwrote
    another voucher's contribution.

    One real limitation: if the stock from this invoice has since been
    fully (or mostly) sold out of that location, the value being
    subtracted here was already partly recognised as COGS at the time of
    those sales. Reversing it now can leave the location's remaining
    stock value looking low (or, for a fully-depleted item, slightly
    negative) rather than retroactively correcting that past COGS -- the
    same kind of post-hoc drift this app already accepts elsewhere with
    weighted-average costing. It does not corrupt quantities, which this
    function never touches."""
    for a in voucher.allocations:
        line = PurchaseInvoiceLine.query.get(a.invoice_line_id)
        if line:
            line.landed_unit_cost = (line.landed_unit_cost or 0) - a.additional_unit_cost
        stock_service.adjust_stock_value(
            voucher.company_id, a.item_id, voucher.purchase_invoice.location_id, -a.allocated_charge,
            txn_type="landed_cost_cancel", date=datetime.utcnow().date(), source_id=voucher.id,
        )
        item = Item.query.get(a.item_id)
        if item:
            item.cost_price = (item.cost_price or Decimal("0")) - a.additional_unit_cost

    entry = JournalEntry.query.get(voucher.journal_entry_id) if voucher.journal_entry_id else None
    if entry and not entry.is_reversed:
        gl_service.reverse_journal(entry, narration=f"Cancel landed cost voucher {voucher.number}", created_by=current_user.id)


@bp.route("/landed-cost-vouchers/<int:voucher_id>")
@login_required
def lcv_view(voucher_id):
    voucher = LandedCostVoucher.query.filter_by(id=voucher_id, company_id=current_user.company_id).first_or_404()
    return render_template("stock/lcv_view.html", voucher=voucher)


@bp.route("/landed-cost-vouchers/<int:voucher_id>/cancel", methods=["POST"])
@login_required
def lcv_cancel(voucher_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
    voucher = LandedCostVoucher.query.filter_by(id=voucher_id, company_id=current_user.company_id).first_or_404()
    if voucher.status == CANCELLED:
        flash("This landed cost voucher is already cancelled.", "warning")
        return redirect(url_for("stock.lcv_view", voucher_id=voucher.id))
    if not voucher.allocations:
        flash("This is a legacy single-charge voucher with no allocation records, so it can't be safely cancelled from here.", "danger")
        return redirect(url_for("stock.lcv_view", voucher_id=voucher.id))

    _reverse_lcv_allocations(voucher)
    voucher.status = CANCELLED
    db.session.commit()
    flash(f"Landed cost voucher {voucher.number} cancelled — stock, cost and GL effects reversed.", "success")
    return redirect(url_for("stock.lcv_view", voucher_id=voucher.id))


@bp.route("/landed-cost-vouchers/<int:voucher_id>/amend", methods=["POST"])
@login_required
def lcv_amend(voucher_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
    original = LandedCostVoucher.query.filter_by(id=voucher_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled landed cost voucher can be amended.", "danger")
        return redirect(url_for("stock.lcv_view", voucher_id=original.id))
    if original.amended_to is not None:
        flash("This landed cost voucher has already been amended.", "warning")
        return redirect(url_for("stock.lcv_view", voucher_id=original.id))

    invoice = PurchaseInvoice.query.get(original.purchase_invoice_id)
    charge_rows = [
        {"remarks": c.remarks, "supplier_id": c.supplier_id, "amount": c.amount}
        for c in original.charges
    ]

    voucher = LandedCostVoucher(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(LandedCostVoucher, current_user.company_id, "landed_cost_voucher"),
        date=datetime.utcnow().date(),
        purchase_invoice_id=original.purchase_invoice_id,
        distribute_basis=original.distribute_basis,
        total_charges=original.total_charges,
        narration=original.narration,
        created_by=current_user.id,
        amended_from_id=original.id,
    )
    db.session.add(voucher)
    db.session.flush()

    for c in charge_rows:
        db.session.add(LandedCostCharge(
            voucher_id=voucher.id, remarks=c["remarks"], supplier_id=c["supplier_id"], amount=c["amount"],
        ))

    _apply_lcv_allocations_and_gl(voucher, invoice, charge_rows, original.distribute_basis, original.total_charges)
    db.session.commit()
    flash(f"Landed cost voucher {voucher.number} created as amendment of {original.number}.", "success")
    return redirect(url_for("stock.lcv_view", voucher_id=voucher.id))


# ---------------- Stock Reconciliation ----------------
@bp.route("/reconciliations")
@login_required
def recon_list():
    rows = StockReconciliation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).order_by(StockReconciliation.id.desc()).all()
    return render_template("stock/recon_list.html", rows=rows)


@bp.route("/reconciliations/new", methods=["GET", "POST"])
@login_required
def recon_new():
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True, has_variants=False).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
    selected_location_id = request.args.get("location_id", type=int)
    current_qty = {}
    if selected_location_id:
        for item in items:
            bal_qty, _ = stock_service.current_balance(current_user.company_id, item.id, selected_location_id)
            current_qty[item.id] = bal_qty

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
        location_id = int(request.form["location_id"])
        item_ids = request.form.getlist("item_id")
        counted_qtys = request.form.getlist("counted_qty")

        recon = StockReconciliation(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            number=next_number(StockReconciliation, current_user.company_id, "stock_reconciliation"),
            date=datetime.utcnow().date(),
            location_id=location_id,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(recon)
        db.session.flush()

        net_variance_value = Decimal("0")
        any_lines = False
        for iid, counted in zip(item_ids, counted_qtys):
            if counted in (None, ""):
                continue
            counted_qty = Decimal(counted)
            bal_qty, bal_value = stock_service.current_balance(current_user.company_id, int(iid), location_id)
            if counted_qty == bal_qty:
                continue
            any_lines = True
            unit_cost = (bal_value / bal_qty) if bal_qty else Item.query.get(int(iid)).cost_price
            diff_qty = counted_qty - bal_qty
            variance_value = diff_qty * unit_cost

            db.session.add(StockReconciliationLine(
                reconciliation_id=recon.id, item_id=int(iid), system_qty=bal_qty,
                counted_qty=counted_qty, unit_cost=unit_cost, variance_value=variance_value,
            ))
            stock_service.move_stock(
                current_user.company_id, int(iid), location_id,
                "in" if diff_qty > 0 else "out", "stock_reconciliation", abs(diff_qty), unit_cost,
                source_id=recon.id,
            )
            net_variance_value += variance_value

        if not any_lines:
            db.session.rollback()
            flash("No differences entered — nothing to reconcile.", "warning")
            return redirect(url_for("stock.recon_new"))

        variance_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5950").first()
        stock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_STOCK).first()
        lines = []
        if net_variance_value > 0:
            # counted more than system: stock value went up, offset to the variance account as a credit (reduces expense)
            lines.append(gl_service.dr(stock_acct.id, net_variance_value, memo=f"Stock reconciliation {recon.number}"))
            lines.append(gl_service.cr(variance_acct.id, net_variance_value, memo=f"Stock reconciliation {recon.number}"))
        elif net_variance_value < 0:
            lines.append(gl_service.dr(variance_acct.id, -net_variance_value, memo=f"Stock reconciliation {recon.number}"))
            lines.append(gl_service.cr(stock_acct.id, -net_variance_value, memo=f"Stock reconciliation {recon.number}"))

        if lines:
            entry = gl_service.post_journal(
                current_user.company_id, recon.date, "stock_reconciliation", lines,
                narration=recon.narration or f"Stock reconciliation {recon.number}",
                source_id=recon.id, created_by=current_user.id,
            )
            recon.journal_entry_id = entry.id

        db.session.commit()
        flash(f"Stock reconciliation {recon.number} posted.", "success")
        return redirect(url_for("stock.recon_list"))

    return render_template(
        "stock/recon_form.html", items=items, locations=locations,
        selected_location_id=selected_location_id, current_qty=current_qty,
    )


def _reverse_recon_postings(recon, reason):
    for l in recon.lines:
        diff_qty = l.counted_qty - l.system_qty
        # Reverse the original stock move: counted-more posted an "in",
        # so undo it with an "out" of the same qty/cost, and vice versa.
        stock_service.move_stock(
            recon.company_id, l.item_id, recon.location_id,
            "out" if diff_qty > 0 else "in", "stock_reconciliation_cancel", abs(diff_qty), l.unit_cost,
            source_id=recon.id,
        )
    entry = JournalEntry.query.get(recon.journal_entry_id) if recon.journal_entry_id else None
    if entry and not entry.is_reversed:
        gl_service.reverse_journal(entry, narration=reason, created_by=current_user.id)


@bp.route("/reconciliations/<int:recon_id>/cancel", methods=["POST"])
@login_required
def recon_cancel(recon_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
    recon = StockReconciliation.query.filter_by(id=recon_id, company_id=current_user.company_id).first_or_404()
    if recon.status == CANCELLED:
        flash("This stock reconciliation is already cancelled.", "warning")
        return redirect(url_for("stock.recon_list"))
    _reverse_recon_postings(recon, f"Cancel stock reconciliation {recon.number}")
    recon.status = CANCELLED
    db.session.commit()
    flash(f"Stock reconciliation {recon.number} cancelled — stock and ledger effects reversed.", "success")
    return redirect(url_for("stock.recon_list"))


@bp.route("/reconciliations/<int:recon_id>/amend", methods=["POST"])
@login_required
def recon_amend(recon_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
    original = StockReconciliation.query.filter_by(id=recon_id, company_id=current_user.company_id).first_or_404()
    if original.status != CANCELLED:
        flash("Only a cancelled stock reconciliation can be amended.", "danger")
        return redirect(url_for("stock.recon_list"))
    if original.amended_to is not None:
        flash("This stock reconciliation has already been amended.", "warning")
        return redirect(url_for("stock.recon_list"))

    recon = StockReconciliation(
        company_id=current_user.company_id,
        subsidiary_id=original.subsidiary_id,
        number=next_number(StockReconciliation, current_user.company_id, "stock_reconciliation"),
        date=datetime.utcnow().date(),
        location_id=original.location_id,
        narration=original.narration,
        created_by=current_user.id,
        amended_from_id=original.id,
    )
    db.session.add(recon)
    db.session.flush()

    net_variance_value = Decimal("0")
    for l in original.lines:
        diff_qty = l.counted_qty - l.system_qty
        db.session.add(StockReconciliationLine(
            reconciliation_id=recon.id, item_id=l.item_id, system_qty=l.system_qty,
            counted_qty=l.counted_qty, unit_cost=l.unit_cost, variance_value=l.variance_value,
        ))
        stock_service.move_stock(
            current_user.company_id, l.item_id, recon.location_id,
            "in" if diff_qty > 0 else "out", "stock_reconciliation", abs(diff_qty), l.unit_cost,
            source_id=recon.id,
        )
        net_variance_value += l.variance_value

    variance_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), code="5950").first()
    stock_acct = Account.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id(), control_type=CONTROL_STOCK).first()
    lines = []
    if net_variance_value > 0:
        lines.append(gl_service.dr(stock_acct.id, net_variance_value, memo=f"Stock reconciliation {recon.number}"))
        lines.append(gl_service.cr(variance_acct.id, net_variance_value, memo=f"Stock reconciliation {recon.number}"))
    elif net_variance_value < 0:
        lines.append(gl_service.dr(variance_acct.id, -net_variance_value, memo=f"Stock reconciliation {recon.number}"))
        lines.append(gl_service.cr(stock_acct.id, -net_variance_value, memo=f"Stock reconciliation {recon.number}"))

    if lines:
        entry = gl_service.post_journal(
            current_user.company_id, recon.date, "stock_reconciliation", lines,
            narration=recon.narration or f"Stock reconciliation {recon.number}",
            source_id=recon.id, created_by=current_user.id,
        )
        recon.journal_entry_id = entry.id

    db.session.commit()
    flash(f"Stock reconciliation {recon.number} created as amendment of {original.number}.", "success")
    return redirect(url_for("stock.recon_list"))
