from datetime import datetime
from decimal import Decimal

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.coa import Account, CONTROL_STOCK
from app.models.masters import Item, StockLocation
from app.models.purchase import PurchaseInvoice
from app.models.stock import StockTransfer, StockTransferLine
from app.models.stock_extra import LandedCostVoucher, StockReconciliation, StockReconciliationLine
from app.models.tenant import ROLE_ADMIN, ROLE_WAREHOUSE
from app.services import gl_service, stock_service
from app.services.numbering import next_number
from app.utils import require_role

bp = Blueprint("stock", __name__)


@bp.route("/on-hand")
@login_required
def on_hand():
    rows = stock_service.stock_on_hand(current_user.company_id)
    items = {i.id: i for i in Item.query.filter_by(company_id=current_user.company_id).all()}
    locations = {l.id: l for l in StockLocation.query.filter_by(company_id=current_user.company_id).all()}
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
    rows = StockTransfer.query.filter_by(company_id=current_user.company_id).order_by(StockTransfer.id.desc()).all()
    return render_template("stock/transfer_list.html", rows=rows)


@bp.route("/transfers/new", methods=["GET", "POST"])
@login_required
def transfer_new():
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(company_id=current_user.company_id).all()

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


# ---------------- Landed Cost Voucher ----------------
@bp.route("/landed-cost-vouchers")
@login_required
def lcv_list():
    rows = LandedCostVoucher.query.filter_by(company_id=current_user.company_id).order_by(LandedCostVoucher.id.desc()).all()
    return render_template("stock/lcv_list.html", rows=rows)


@bp.route("/landed-cost-vouchers/new", methods=["GET", "POST"])
@login_required
def lcv_new():
    invoices = (
        PurchaseInvoice.query.filter_by(company_id=current_user.company_id)
        .order_by(PurchaseInvoice.id.desc()).limit(200).all()
    )
    from app.models.coa import CONTROL_BANK, CONTROL_CASH
    accounts = Account.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Account.code).all()
    cash_bank = [a for a in accounts if a.control_type in (CONTROL_BANK, CONTROL_CASH)]

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
        purchase_invoice_id = int(request.form["purchase_invoice_id"])
        amount = Decimal(request.form["amount"])
        paid_from_account_id = int(request.form["paid_from_account_id"])
        invoice = PurchaseInvoice.query.filter_by(id=purchase_invoice_id, company_id=current_user.company_id).first_or_404()

        if amount <= 0 or not invoice.lines:
            flash("Enter a positive amount against an invoice that has line items.", "danger")
            return redirect(url_for("stock.lcv_new"))

        voucher = LandedCostVoucher(
            company_id=current_user.company_id,
            number=next_number(LandedCostVoucher, current_user.company_id, "landed_cost_voucher"),
            date=datetime.utcnow().date(),
            purchase_invoice_id=purchase_invoice_id,
            charge_type=request.form.get("charge_type"),
            amount=amount,
            paid_from_account_id=paid_from_account_id,
            narration=request.form.get("narration"),
            created_by=current_user.id,
        )
        db.session.add(voucher)
        db.session.flush()

        invoice_subtotal = sum((l.amount for l in invoice.lines), Decimal("0"))
        for l in invoice.lines:
            share = (l.amount / invoice_subtotal * amount) if invoice_subtotal else Decimal("0")
            stock_service.adjust_stock_value(
                current_user.company_id, l.item_id, invoice.location_id, share,
                txn_type="landed_cost", source_id=voucher.id,
            )
            # nudge the item's last-cost up by its per-unit share, for future sales
            if l.qty:
                item = Item.query.get(l.item_id)
                item.cost_price = (item.cost_price or Decimal("0")) + (share / l.qty)

        stock_acct = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_STOCK).first()
        lines = [
            gl_service.dr(stock_acct.id, amount, memo=f"Landed cost {voucher.number}"),
            gl_service.cr(paid_from_account_id, amount, memo=f"Landed cost {voucher.number}"),
        ]
        entry = gl_service.post_journal(
            current_user.company_id, voucher.date, "landed_cost_voucher", lines,
            narration=voucher.narration or f"Landed cost {voucher.number} ({voucher.charge_type or ''})",
            source_id=voucher.id, created_by=current_user.id,
        )
        voucher.journal_entry_id = entry.id
        db.session.commit()
        flash(f"Landed cost voucher {voucher.number} posted.", "success")
        return redirect(url_for("stock.lcv_list"))

    return render_template("stock/lcv_form.html", invoices=invoices, cash_bank=cash_bank)


# ---------------- Stock Reconciliation ----------------
@bp.route("/reconciliations")
@login_required
def recon_list():
    rows = StockReconciliation.query.filter_by(company_id=current_user.company_id).order_by(StockReconciliation.id.desc()).all()
    return render_template("stock/recon_list.html", rows=rows)


@bp.route("/reconciliations/new", methods=["GET", "POST"])
@login_required
def recon_new():
    items = Item.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(Item.name).all()
    locations = StockLocation.query.filter_by(company_id=current_user.company_id).all()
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

        variance_acct = Account.query.filter_by(company_id=current_user.company_id, code="5950").first()
        stock_acct = Account.query.filter_by(company_id=current_user.company_id, control_type=CONTROL_STOCK).first()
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
