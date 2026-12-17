from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user

from datetime import date
from decimal import Decimal, InvalidOperation

from app.extensions import db
from app.models.coa import Account, CONTROL_BANK, CONTROL_CASH, CONTROL_DEPOSITOR, CONTROL_SHAREHOLDER
from app.models.masters import (
    Item, ItemGroup, ItemAttribute, ItemAttributeValue, ItemTemplateAttribute, ItemVariantAttribute,
    Customer, Supplier, Depositor, Shareholder, StockLocation, ItemBarcode,
)
from app.models.tax import TaxTemplate, TaxTemplateComponent, SALES, PURCHASE
from app.models.tenant import ROLE_ADMIN, ROLE_ACCOUNTS, ROLE_SALES, ROLE_WAREHOUSE
from app.services import gl_service, subsidiary_service
from app.services.gl_service import partner_balance
from app.utils import require_role


def _bank_cash_accounts():
    return (
        Account.query.filter(
            Account.subsidiary_id == subsidiary_service.active_subsidiary_id(),
            Account.control_type.in_([CONTROL_BANK, CONTROL_CASH]),
        ).order_by(Account.code).all()
    )

bp = Blueprint("masters", __name__)


def _next_code(model, company_id, prefix, width=4):
    count = model.query.filter_by(company_id=company_id).count()
    return f"{prefix}{count + 1:0{width}d}"


def _dec(value, default="0"):
    try:
        return Decimal(str(value).strip()) if value not in (None, "") else Decimal(default)
    except InvalidOperation:
        return Decimal(default)


def _post_capital(control_type, partner_type, partner, amount, paid_into_account_id, memo):
    """Post a capital contribution (shareholder) or funds-in (depositor)
    against the relevant control account, tagged to that partner — the
    same sub-ledger pattern used for customer/supplier balances — balanced
    by a debit to the bank/cash account the money was paid into. Used
    whenever a shareholder/depositor is created with a non-zero amount,
    whether at initial company setup or later (e.g. from the Chart of
    Accounts "Add Child" flow)."""
    if amount == 0:
        return None
    active_subsidiary_id = subsidiary_service.active_subsidiary_id()
    ctrl = Account.query.filter_by(subsidiary_id=active_subsidiary_id, control_type=control_type).first()
    paid_into = Account.query.filter_by(id=paid_into_account_id, subsidiary_id=active_subsidiary_id).first()
    if not ctrl or not paid_into:
        return None
    return gl_service.post_journal(
        company_id=partner.company_id,
        date=date.today(),
        source_type=f"{partner_type}_capital",
        lines=[
            gl_service.dr(paid_into.id, amount, memo=memo),
            gl_service.cr(ctrl.id, amount, partner_type=partner_type, partner_id=partner.id, memo=memo),
        ],
        narration=memo,
    )


# ---------- Item Groups ----------
@bp.route("/item-groups", methods=["GET", "POST"])
@login_required
def item_groups():
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
        name = request.form.get("name", "").strip()
        if not name:
            flash("Item Group name is required.", "danger")
        elif ItemGroup.query.filter_by(company_id=current_user.company_id, name=name).first():
            flash(f"An item group named '{name}' already exists.", "danger")
        else:
            db.session.add(ItemGroup(company_id=current_user.company_id, name=name))
            db.session.commit()
            flash("Item Group saved.", "success")
        return redirect(url_for("masters.item_groups"))

    rows = ItemGroup.query.filter_by(company_id=current_user.company_id).order_by(ItemGroup.name).all()
    return render_template("masters/item_groups.html", rows=rows)


@bp.route("/item-groups/<int:group_id>/toggle-active", methods=["POST"])
@login_required
def item_group_toggle_active(group_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
    group = ItemGroup.query.filter_by(id=group_id, company_id=current_user.company_id).first_or_404()
    group.is_active = not group.is_active
    db.session.commit()
    flash(f"{group.name} is now {'active' if group.is_active else 'inactive'}.", "success")
    return redirect(url_for("masters.item_groups"))


def _active_item_groups():
    return ItemGroup.query.filter_by(company_id=current_user.company_id, is_active=True).order_by(ItemGroup.name).all()


# ---------- Item Attributes (for "Create Variant") ----------
@bp.route("/item-attributes", methods=["GET", "POST"])
@login_required
def item_attributes():
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
        name = request.form.get("name", "").strip()
        values_raw = request.form.get("values", "")
        values = [v.strip() for v in values_raw.split(",") if v.strip()]
        if not name:
            flash("Attribute name is required.", "danger")
        elif not values:
            flash("Enter at least one value (comma separated), e.g. Red, Blue, Green.", "danger")
        else:
            attr = ItemAttribute.query.filter_by(company_id=current_user.company_id, name=name).first()
            if not attr:
                attr = ItemAttribute(company_id=current_user.company_id, name=name)
                db.session.add(attr)
                db.session.flush()
            existing_values = {v.value.lower() for v in attr.values}
            added = 0
            for v in values:
                if v.lower() not in existing_values:
                    db.session.add(ItemAttributeValue(attribute_id=attr.id, value=v))
                    existing_values.add(v.lower())
                    added += 1
            db.session.commit()
            flash(f"{attr.name}: {added} value(s) added." if added else f"{attr.name}: no new values (already present).", "success")
        return redirect(url_for("masters.item_attributes"))

    rows = ItemAttribute.query.filter_by(company_id=current_user.company_id).order_by(ItemAttribute.name).all()
    return render_template("masters/item_attributes.html", rows=rows)


def _active_item_attributes():
    return ItemAttribute.query.filter_by(company_id=current_user.company_id).order_by(ItemAttribute.name).all()


def _save_template_attributes(item):
    """Read 'template_attribute_ids' checkboxes from the posted form and
    (re)set the given template item's ItemTemplateAttribute rows."""
    ItemTemplateAttribute.query.filter_by(item_id=item.id).delete()
    attribute_ids = request.form.getlist("template_attribute_ids", type=int)
    valid_ids = {
        a.id for a in ItemAttribute.query.filter(
            ItemAttribute.company_id == current_user.company_id, ItemAttribute.id.in_(attribute_ids)
        ).all()
    } if attribute_ids else set()
    for attribute_id in valid_ids:
        db.session.add(ItemTemplateAttribute(item_id=item.id, attribute_id=attribute_id))
    return valid_ids


# ---------- Items ----------
@bp.route("/items", methods=["GET", "POST"])
@login_required
def items():
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
        item_group_id = request.form.get("item_group_id", type=int)
        has_variants = bool(request.form.get("has_variants"))
        error = None
        if not item_group_id:
            error = "Item Group is required."
        elif has_variants and not request.form.getlist("template_attribute_ids"):
            error = "Pick at least one attribute (e.g. Colour, Size) for a template item with variants."
        if error:
            flash(error, "danger")
            rows = Item.query.filter_by(company_id=current_user.company_id).order_by(Item.code).all()
            return render_template(
                "masters/items.html", rows=rows,
                next_code=_next_code(Item, current_user.company_id, "ITM"),
                item_groups=_active_item_groups(),
                item_attributes=_active_item_attributes(),
            )
        code = request.form.get("code") or _next_code(Item, current_user.company_id, "ITM")
        item = Item(
            company_id=current_user.company_id,
            code=code,
            name=request.form.get("name", "").strip(),
            unit=request.form.get("unit", "pcs"),
            item_group_id=item_group_id,
            barcode=request.form.get("barcode") or None,
            maintain_stock=bool(request.form.get("maintain_stock")),
            has_variants=has_variants,
            cost_price=request.form.get("cost_price") or 0,
            sale_price=request.form.get("sale_price") or 0,
            reorder_level=request.form.get("reorder_level") or 0,
            is_vatable=bool(request.form.get("is_vatable")),
        )
        db.session.add(item)
        db.session.flush()
        if has_variants:
            _save_template_attributes(item)
        db.session.commit()
        flash("Item saved.", "success")
        return redirect(url_for("masters.items"))

    rows = Item.query.filter_by(company_id=current_user.company_id).order_by(Item.code).all()
    return render_template(
        "masters/items.html", rows=rows,
        next_code=_next_code(Item, current_user.company_id, "ITM"),
        item_groups=_active_item_groups(),
        item_attributes=_active_item_attributes(),
    )


@bp.route("/items/quick-add", methods=["POST"])
@login_required
def item_quick_add():
    """Create an item from a small inline form (e.g. the one shown next
    to a line's item dropdown on the Purchase Invoice screen) and return
    it as JSON so the page can add it to every item dropdown on the form
    without a full navigation."""
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
    name = request.form.get("name", "").strip()
    if not name:
        return jsonify({"error": "Name is required."}), 400
    code = request.form.get("code", "").strip() or _next_code(Item, current_user.company_id, "ITM")
    if Item.query.filter_by(company_id=current_user.company_id, code=code).first():
        return jsonify({"error": f"An item with code {code} already exists."}), 400
    # This quick-add form (used inline from other screens) has no Item Group
    # picker, so fall back to a per-company "General" group, creating it the
    # first time it's needed, rather than leaving the item unclassified.
    item_group_id = request.form.get("item_group_id", type=int)
    if not item_group_id:
        general = ItemGroup.query.filter_by(company_id=current_user.company_id, name="General").first()
        if not general:
            general = ItemGroup(company_id=current_user.company_id, name="General")
            db.session.add(general)
            db.session.flush()
        item_group_id = general.id
    item = Item(
        company_id=current_user.company_id,
        code=code,
        name=name,
        unit=request.form.get("unit", "pcs") or "pcs",
        item_group_id=item_group_id,
        barcode=request.form.get("barcode") or None,
        maintain_stock=True,
        cost_price=request.form.get("cost_price") or 0,
        sale_price=request.form.get("sale_price") or 0,
        reorder_level=request.form.get("reorder_level") or 0,
        is_vatable=bool(request.form.get("is_vatable")),
    )
    db.session.add(item)
    db.session.commit()
    return jsonify({
        "id": item.id, "code": item.code, "name": item.name,
        "cost_price": str(item.cost_price), "sale_price": str(item.sale_price),
        "is_vatable": item.is_vatable, "label": f"{item.code} — {item.name}",
    })


@bp.route("/items/<int:item_id>/edit", methods=["GET", "POST"])
@login_required
def item_edit(item_id):
    item = Item.query.filter_by(id=item_id, company_id=current_user.company_id).first_or_404()
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
        item_group_id = request.form.get("item_group_id", type=int)
        # A variant item can't itself become a "has variants" template.
        has_variants = bool(request.form.get("has_variants")) if not item.variant_of_id else False
        error = None
        if not item_group_id:
            error = "Item Group is required."
        elif has_variants and not request.form.getlist("template_attribute_ids"):
            error = "Pick at least one attribute (e.g. Colour, Size) for a template item with variants."
        if error:
            flash(error, "danger")
            return render_template(
                "masters/item_edit.html", item=item,
                item_groups=_active_item_groups(), item_attributes=_active_item_attributes(),
            )
        item.code = request.form.get("code") or item.code
        item.name = request.form.get("name", "").strip() or item.name
        item.unit = request.form.get("unit", "pcs")
        item.item_group_id = item_group_id
        item.barcode = request.form.get("barcode") or None
        item.maintain_stock = bool(request.form.get("maintain_stock"))
        item.cost_price = request.form.get("cost_price") or 0
        item.sale_price = request.form.get("sale_price") or 0
        item.reorder_level = request.form.get("reorder_level") or 0
        item.is_vatable = bool(request.form.get("is_vatable"))
        if not item.variant_of_id:
            item.has_variants = has_variants
            if has_variants:
                _save_template_attributes(item)
            else:
                ItemTemplateAttribute.query.filter_by(item_id=item.id).delete()
        db.session.commit()
        flash("Item updated.", "success")
        return redirect(url_for("masters.items"))

    return render_template(
        "masters/item_edit.html", item=item,
        item_groups=_active_item_groups(), item_attributes=_active_item_attributes(),
    )


@bp.route("/items/<int:item_id>/barcodes/add", methods=["POST"])
@login_required
def item_barcode_add(item_id):
    """Record an additional barcode for this item, alongside its one
    primary `barcode` field -- some items legitimately scan under more
    than one code (different pack sizes, a supplier's own barcode next to
    the manufacturer's)."""
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
    item = Item.query.filter_by(id=item_id, company_id=current_user.company_id).first_or_404()
    barcode = (request.form.get("barcode") or "").strip()
    if not barcode:
        flash("Enter a barcode to add.", "danger")
        return redirect(url_for("masters.item_edit", item_id=item.id))
    if barcode == item.barcode or ItemBarcode.query.filter_by(company_id=current_user.company_id, barcode=barcode).first():
        flash(f'Barcode "{barcode}" is already in use.', "danger")
        return redirect(url_for("masters.item_edit", item_id=item.id))
    db.session.add(ItemBarcode(company_id=current_user.company_id, item_id=item.id, barcode=barcode))
    db.session.commit()
    flash("Barcode added.", "success")
    return redirect(url_for("masters.item_edit", item_id=item.id))


@bp.route("/items/<int:item_id>/barcodes/<int:barcode_id>/delete", methods=["POST"])
@login_required
def item_barcode_delete(item_id, barcode_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
    item = Item.query.filter_by(id=item_id, company_id=current_user.company_id).first_or_404()
    row = ItemBarcode.query.filter_by(id=barcode_id, item_id=item.id, company_id=current_user.company_id).first_or_404()
    db.session.delete(row)
    db.session.commit()
    flash("Barcode removed.", "success")
    return redirect(url_for("masters.item_edit", item_id=item.id))


@bp.route("/items/<int:item_id>/variants/new", methods=["GET", "POST"])
@login_required
def item_variant_new(item_id):
    """'Create Variant' — generate a real, independently-stocked Item from a
    'has_variants' template plus one chosen value per template attribute
    (e.g. Colour=Red, Size=Medium), as in ERPNext's Item variant flow."""
    template = Item.query.filter_by(id=item_id, company_id=current_user.company_id).first_or_404()
    if not template.has_variants:
        flash(f"{template.code} — {template.name} is not a template item (tick 'Has Variants' on it first).", "danger")
        return redirect(url_for("masters.items"))

    template_attrs = (
        ItemTemplateAttribute.query.filter_by(item_id=template.id)
        .join(ItemAttribute).order_by(ItemAttribute.name).all()
    )

    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
        chosen = {}  # attribute_id -> value_id
        missing = []
        for ta in template_attrs:
            value_id = request.form.get(f"value_{ta.attribute_id}", type=int)
            if not value_id:
                missing.append(ta.attribute.name)
            else:
                chosen[ta.attribute_id] = value_id
        if missing:
            flash(f"Choose a value for: {', '.join(missing)}.", "danger")
            return render_template("masters/item_variant_new.html", template=template, template_attrs=template_attrs)

        # Reject an exact duplicate combination — ERPNext does the same
        # ("Item Variant already exists").
        existing_variants = Item.query.filter_by(company_id=current_user.company_id, variant_of_id=template.id).all()
        for v in existing_variants:
            v_values = {va.attribute_id: va.value_id for va in v.variant_attributes}
            if v_values == chosen:
                flash(f"A variant with this exact combination already exists: {v.code} — {v.name}.", "danger")
                return render_template("masters/item_variant_new.html", template=template, template_attrs=template_attrs)

        values_by_attr = {v.id: v for v in ItemAttributeValue.query.filter(ItemAttributeValue.id.in_(chosen.values())).all()}
        ordered_values = [values_by_attr[chosen[ta.attribute_id]] for ta in template_attrs]
        suffix_name = ", ".join(f"{ta.attribute.name}: {values_by_attr[chosen[ta.attribute_id]].value}" for ta in template_attrs)
        suffix_code = "-".join(v.value[:3].upper() for v in ordered_values)

        name = request.form.get("name", "").strip() or f"{template.name} - {suffix_name}"
        code = request.form.get("code", "").strip() or f"{template.code}-{suffix_code}"
        base_code = code
        bump = 2
        while Item.query.filter_by(company_id=current_user.company_id, code=code).first():
            code = f"{base_code}-{bump}"
            bump += 1

        variant = Item(
            company_id=current_user.company_id,
            code=code,
            name=name,
            unit=template.unit,
            item_group_id=template.item_group_id,
            barcode=request.form.get("barcode") or None,
            maintain_stock=template.maintain_stock,
            has_variants=False,
            variant_of_id=template.id,
            cost_price=request.form.get("cost_price") or template.cost_price,
            sale_price=request.form.get("sale_price") or template.sale_price,
            reorder_level=template.reorder_level,
            is_vatable=template.is_vatable,
        )
        db.session.add(variant)
        db.session.flush()
        for attribute_id, value_id in chosen.items():
            db.session.add(ItemVariantAttribute(item_id=variant.id, attribute_id=attribute_id, value_id=value_id))
        db.session.commit()
        flash(f"Variant created: {variant.code} — {variant.name}.", "success")
        return redirect(url_for("masters.items"))

    return render_template("masters/item_variant_new.html", template=template, template_attrs=template_attrs)


def _item_in_use(item_id):
    """True if this item is referenced by any transaction line/stock record,
    or (for a template item) already has variants created from it."""
    from app.models.purchase import PurchaseInvoiceLine
    from app.models.sales import SalesInvoiceLine
    from app.models.stock_extra import StockReconciliationLine
    from app.models.dc_book import DeliveryChallanLine
    from app.models.pipeline import QuotationLine, SalesOrderLine, ProformaInvoiceLine, PurchaseOrderLine
    from app.models.returns import SalesReturnLine, PurchaseReturnLine
    from app.models.stock import StockLedgerEntry, StockTransferLine

    for model in (
        PurchaseInvoiceLine, SalesInvoiceLine, StockReconciliationLine, DeliveryChallanLine,
        QuotationLine, SalesOrderLine, ProformaInvoiceLine, PurchaseOrderLine,
        SalesReturnLine, PurchaseReturnLine, StockLedgerEntry, StockTransferLine,
    ):
        if model.query.filter_by(item_id=item_id).first():
            return True
    if Item.query.filter_by(variant_of_id=item_id).first():
        return True
    return False


@bp.route("/items/<int:item_id>/delete", methods=["POST"])
@login_required
def item_delete(item_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
    item = Item.query.filter_by(id=item_id, company_id=current_user.company_id).first_or_404()
    if _item_in_use(item.id):
        item.is_active = False
        db.session.commit()
        flash(
            f"{item.code} — {item.name} has transactions against it, so it can't be deleted. "
            "It has been deactivated instead and will no longer appear when creating new transactions.",
            "warning",
        )
    else:
        db.session.delete(item)
        db.session.commit()
        flash(f"{item.code} — {item.name} deleted.", "success")
    return redirect(url_for("masters.items"))


@bp.route("/items/<int:item_id>/toggle-active", methods=["POST"])
@login_required
def item_toggle_active(item_id):
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
    item = Item.query.filter_by(id=item_id, company_id=current_user.company_id).first_or_404()
    item.is_active = not item.is_active
    db.session.commit()
    flash(f"{item.code} is now {'active' if item.is_active else 'inactive'}.", "success")
    return redirect(url_for("masters.items"))


# ---------- Customers ----------
@bp.route("/customers", methods=["GET", "POST"])
@login_required
def customers():
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_SALES, ROLE_ACCOUNTS)
        code = request.form.get("code") or _next_code(Customer, current_user.company_id, "CUS")
        c = Customer(
            company_id=current_user.company_id,
            code=code,
            name=request.form.get("name", "").strip(),
            phone=request.form.get("phone"),
            email=request.form.get("email"),
            address=request.form.get("address"),
            credit_limit=request.form.get("credit_limit") or 0,
        )
        db.session.add(c)
        db.session.commit()
        flash("Customer saved.", "success")
        return redirect(url_for("masters.customers"))

    rows = Customer.query.filter_by(company_id=current_user.company_id).order_by(Customer.code).all()
    return render_template("masters/customers.html", rows=rows, next_code=_next_code(Customer, current_user.company_id, "CUS"))


@bp.route("/customers/quick-add", methods=["POST"])
@login_required
def customer_quick_add():
    """Create a customer from a small inline form (e.g. the one shown
    next to the Customer dropdown on the Sales Invoice screen) and
    return it as JSON so the page can add it to the dropdown without a
    full navigation."""
    require_role(ROLE_ADMIN, ROLE_SALES, ROLE_ACCOUNTS)
    name = request.form.get("name", "").strip()
    if not name:
        return jsonify({"error": "Name is required."}), 400
    code = request.form.get("code", "").strip() or _next_code(Customer, current_user.company_id, "CUS")
    if Customer.query.filter_by(company_id=current_user.company_id, code=code).first():
        return jsonify({"error": f"A customer with code {code} already exists."}), 400
    c = Customer(
        company_id=current_user.company_id,
        code=code,
        name=name,
        phone=request.form.get("phone"),
        email=request.form.get("email"),
        address=request.form.get("address"),
        credit_limit=request.form.get("credit_limit") or 0,
    )
    db.session.add(c)
    db.session.commit()
    return jsonify({"id": c.id, "code": c.code, "name": c.name, "label": f"{c.code} — {c.name}"})


# ---------- Suppliers ----------
@bp.route("/suppliers", methods=["GET", "POST"])
@login_required
def suppliers():
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
        code = request.form.get("code") or _next_code(Supplier, current_user.company_id, "SUP")
        s = Supplier(
            company_id=current_user.company_id,
            code=code,
            name=request.form.get("name", "").strip(),
            phone=request.form.get("phone"),
            email=request.form.get("email"),
            address=request.form.get("address"),
            country=request.form.get("country"),
            default_currency=request.form.get("default_currency") or "GBP",
        )
        db.session.add(s)
        db.session.commit()
        flash("Supplier saved.", "success")
        return redirect(url_for("masters.suppliers"))

    rows = Supplier.query.filter_by(company_id=current_user.company_id).order_by(Supplier.code).all()
    return render_template("masters/suppliers.html", rows=rows, next_code=_next_code(Supplier, current_user.company_id, "SUP"))


@bp.route("/suppliers/quick-add", methods=["POST"])
@login_required
def supplier_quick_add():
    """Create a supplier from a small inline form (e.g. the one shown
    next to the Supplier dropdown on the Purchase Invoice screen) and
    return it as JSON so the page can add it to the dropdown without a
    full navigation."""
    require_role(ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_ACCOUNTS)
    name = request.form.get("name", "").strip()
    if not name:
        return jsonify({"error": "Name is required."}), 400
    code = request.form.get("code", "").strip() or _next_code(Supplier, current_user.company_id, "SUP")
    if Supplier.query.filter_by(company_id=current_user.company_id, code=code).first():
        return jsonify({"error": f"A supplier with code {code} already exists."}), 400
    s = Supplier(
        company_id=current_user.company_id,
        code=code,
        name=name,
        phone=request.form.get("phone"),
        email=request.form.get("email"),
        address=request.form.get("address"),
        country=request.form.get("country"),
        default_currency=request.form.get("default_currency") or "GBP",
    )
    db.session.add(s)
    db.session.commit()
    return jsonify({
        "id": s.id, "code": s.code, "name": s.name, "country": s.country or "",
        "label": f"{s.code} — {s.name} ({s.country or ''})",
    })


# ---------- Depositors ----------
@bp.route("/depositors", methods=["GET", "POST"])
@login_required
def depositors():
    bank_accounts = _bank_cash_accounts()
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
        code = request.form.get("code") or _next_code(Depositor, current_user.company_id, "DEP")
        amount = _dec(request.form.get("amount"))
        paid_into_account_id = request.form.get("paid_into_account_id", type=int)
        if amount > 0 and not paid_into_account_id:
            flash("Choose which bank/cash account the deposit was paid into.", "danger")
            rows = Depositor.query.filter_by(company_id=current_user.company_id).order_by(Depositor.code).all()
            return render_template(
                "masters/depositors.html", rows=rows, bank_accounts=bank_accounts,
                next_code=_next_code(Depositor, current_user.company_id, "DEP"),
                balances={r.id: partner_balance(subsidiary_service.active_subsidiary_id(), "depositor", r.id) for r in rows},
            )
        d = Depositor(
            company_id=current_user.company_id,
            code=code,
            name=request.form.get("name", "").strip(),
            phone=request.form.get("phone"),
            notes=request.form.get("notes"),
            opening_balance=amount,
            opening_balance_side="cr",
        )
        db.session.add(d)
        db.session.flush()
        _post_capital(
            CONTROL_DEPOSITOR, "depositor", d, amount, paid_into_account_id,
            memo=f"Deposit received: {d.name}",
        )
        db.session.commit()
        flash("Depositor saved.", "success")
        return redirect(url_for("masters.depositors"))

    rows = Depositor.query.filter_by(company_id=current_user.company_id).order_by(Depositor.code).all()
    return render_template(
        "masters/depositors.html", rows=rows, bank_accounts=bank_accounts,
        next_code=_next_code(Depositor, current_user.company_id, "DEP"),
        balances={r.id: partner_balance(subsidiary_service.active_subsidiary_id(), "depositor", r.id) for r in rows},
    )


# ---------- Shareholders ----------
@bp.route("/shareholders", methods=["GET", "POST"])
@login_required
def shareholders():
    bank_accounts = _bank_cash_accounts()
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
        code = request.form.get("code") or _next_code(Shareholder, current_user.company_id, "SH")
        amount = _dec(request.form.get("amount"))
        paid_into_account_id = request.form.get("paid_into_account_id", type=int)
        if amount > 0 and not paid_into_account_id:
            flash("Choose which bank/cash account the capital was paid into.", "danger")
            rows = Shareholder.query.filter_by(company_id=current_user.company_id).order_by(Shareholder.code).all()
            return render_template(
                "masters/shareholders.html", rows=rows, bank_accounts=bank_accounts,
                next_code=_next_code(Shareholder, current_user.company_id, "SH"),
                balances={r.id: partner_balance(subsidiary_service.active_subsidiary_id(), "shareholder", r.id) for r in rows},
            )
        sh = Shareholder(
            company_id=current_user.company_id,
            code=code,
            name=request.form.get("name", "").strip(),
            phone=request.form.get("phone"),
            email=request.form.get("email"),
            shares_percent=request.form.get("shares_percent") or None,
            notes=request.form.get("notes"),
            opening_balance=amount,
            opening_balance_side="cr",
        )
        db.session.add(sh)
        db.session.flush()
        _post_capital(
            CONTROL_SHAREHOLDER, "shareholder", sh, amount, paid_into_account_id,
            memo=f"Capital invested: {sh.name}",
        )
        db.session.commit()
        flash("Shareholder saved.", "success")
        return redirect(url_for("masters.shareholders"))

    rows = Shareholder.query.filter_by(company_id=current_user.company_id).order_by(Shareholder.code).all()
    return render_template(
        "masters/shareholders.html", rows=rows, bank_accounts=bank_accounts,
        next_code=_next_code(Shareholder, current_user.company_id, "SH"),
        balances={r.id: partner_balance(subsidiary_service.active_subsidiary_id(), "shareholder", r.id) for r in rows},
    )


# ---------- Stock locations (warehouse / outlet) ----------
@bp.route("/locations", methods=["GET", "POST"])
@login_required
def locations():
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_WAREHOUSE)
        loc = StockLocation(
            company_id=current_user.company_id,
            subsidiary_id=subsidiary_service.active_subsidiary_id(),
            name=request.form.get("name", "").strip(),
            type=request.form.get("type", StockLocation.WAREHOUSE),
        )
        db.session.add(loc)
        db.session.commit()
        flash("Location saved.", "success")
        return redirect(url_for("masters.locations"))

    # A warehouse belongs to one subsidiary's books; show this subsidiary's own.
    rows = StockLocation.query.filter_by(subsidiary_id=subsidiary_service.active_subsidiary_id()).all()
    return render_template("masters/locations.html", rows=rows)


# ---------- Tax Templates ----------
def _default_sales_tax_template(company_id):
    return TaxTemplate.query.filter_by(company_id=company_id, direction=SALES, is_default=True, is_active=True).first()


def _default_purchase_tax_template(company_id):
    return TaxTemplate.query.filter_by(company_id=company_id, direction=PURCHASE, is_default=True, is_active=True).first()


def _active_tax_templates(company_id, direction):
    return (
        TaxTemplate.query.filter_by(company_id=company_id, direction=direction, is_active=True)
        .order_by(TaxTemplate.name).all()
    )


@bp.route("/tax-templates", methods=["GET", "POST"])
@login_required
def tax_templates():
    if request.method == "POST":
        require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
        name = request.form.get("name", "").strip()
        direction = request.form.get("direction", SALES)
        make_default = request.form.get("is_default") == "on"
        comp_names = request.form.getlist("comp_name")
        comp_rates = request.form.getlist("comp_rate")
        comp_codes = request.form.getlist("comp_account_code")

        components = []
        for n, r, c in zip(comp_names, comp_rates, comp_codes):
            n, c = n.strip(), c.strip()
            if not n and not c:
                continue
            if not n or not c:
                flash("Each tax component needs both a name and a GL account code.", "danger")
                return redirect(url_for("masters.tax_templates"))
            components.append((n, _dec(r), c))

        if direction not in (SALES, PURCHASE):
            flash("Invalid direction.", "danger")
        elif not name:
            flash("Tax Template name is required.", "danger")
        elif not components:
            flash("Add at least one tax component (name, rate, GL account code).", "danger")
        elif TaxTemplate.query.filter_by(company_id=current_user.company_id, direction=direction, name=name).first():
            flash(f"A {direction} tax template named '{name}' already exists.", "danger")
        else:
            if make_default:
                TaxTemplate.query.filter_by(
                    company_id=current_user.company_id, direction=direction, is_default=True
                ).update({"is_default": False})
            tpl = TaxTemplate(company_id=current_user.company_id, name=name, direction=direction, is_default=make_default)
            db.session.add(tpl)
            db.session.flush()
            for seq, (n, rate, code) in enumerate(components, start=1):
                db.session.add(TaxTemplateComponent(template_id=tpl.id, name=n, rate=rate, account_code=code, sequence=seq))
            db.session.commit()
            flash(f"Tax Template '{name}' saved.", "success")
        return redirect(url_for("masters.tax_templates"))

    sales_rows = _active_tax_templates(current_user.company_id, SALES) + \
        TaxTemplate.query.filter_by(company_id=current_user.company_id, direction=SALES, is_active=False).order_by(TaxTemplate.name).all()
    purchase_rows = _active_tax_templates(current_user.company_id, PURCHASE) + \
        TaxTemplate.query.filter_by(company_id=current_user.company_id, direction=PURCHASE, is_active=False).order_by(TaxTemplate.name).all()
    return render_template("masters/tax_templates.html", sales_rows=sales_rows, purchase_rows=purchase_rows)


@bp.route("/tax-templates/<int:template_id>/toggle-active", methods=["POST"])
@login_required
def tax_template_toggle_active(template_id):
    require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
    tpl = TaxTemplate.query.filter_by(id=template_id, company_id=current_user.company_id).first_or_404()
    tpl.is_active = not tpl.is_active
    if not tpl.is_active and tpl.is_default:
        tpl.is_default = False
    db.session.commit()
    flash(f"{tpl.name} is now {'active' if tpl.is_active else 'inactive'}.", "success")
    return redirect(url_for("masters.tax_templates"))


@bp.route("/tax-templates/<int:template_id>/set-default", methods=["POST"])
@login_required
def tax_template_set_default(template_id):
    require_role(ROLE_ADMIN, ROLE_ACCOUNTS)
    tpl = TaxTemplate.query.filter_by(id=template_id, company_id=current_user.company_id, is_active=True).first_or_404()
    TaxTemplate.query.filter_by(
        company_id=current_user.company_id, direction=tpl.direction, is_default=True
    ).update({"is_default": False})
    tpl.is_default = True
    db.session.commit()
    flash(f"{tpl.name} is now the default {tpl.direction} tax template.", "success")
    return redirect(url_for("masters.tax_templates"))
