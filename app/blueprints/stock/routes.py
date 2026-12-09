from datetime import datetime
from decimal import Decimal

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models.masters import Item, StockLocation
from app.models.stock import StockTransfer, StockTransferLine
from app.services import stock_service
from app.services.numbering import next_number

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
