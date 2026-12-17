"""One-off data migration: load Maskan Plumbers Co's masters and opening
balances (pulled from their old ikit/ERPNext system) into a brand new BMS
tenant. Triggered once via an authenticated HTTP call, guarded by a shared
secret (IKIT_MIGRATION_TOKEN) and made idempotent by refusing to run again
once the "maskan-plumbers-co" company already exists. Meant to be removed
once it has been run successfully.
"""
import json
import os
from datetime import datetime
from decimal import Decimal

from flask import Blueprint, jsonify, request

from app.extensions import db
from app.models.coa import Account, ASSET, CONTROL_BANK, CONTROL_CUSTOMER, CONTROL_STOCK, CONTROL_SUPPLIER
from app.models.masters import Customer, Item, ItemGroup, StockLocation, Supplier
from app.services import bootstrap, gl_service, stock_service

bp = Blueprint("ikit_migrate", __name__, url_prefix="/_ikit_migrate")

_DATA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))), "migration_data", "maskan_ikit_data.json")


def _dec(value):
    try:
        return Decimal(str(value or 0))
    except Exception:
        return Decimal("0")


@bp.route("/wipe", methods=["POST"])
def wipe():
    """Delete the "maskan-plumbers-co" company entirely, so /run can create
    it fresh. Refuses if it has any real transactions (sales/purchase
    invoices, journal entries, stock movements) -- this is only meant to
    clear out throwaway test setup (a few masters/accounts, no postings)."""
    token = request.args.get("token") or request.headers.get("X-Migration-Token")
    expected = os.environ.get("IKIT_MIGRATION_TOKEN")
    if not expected or token != expected:
        return jsonify({"error": "forbidden"}), 403

    from app.models.tenant import Company, Subsidiary, User
    from app.models.gl import JournalEntry
    from app.models.stock import StockLedgerEntry

    company = Company.query.filter_by(slug="maskan-plumbers-co").first()
    if not company:
        return jsonify({"error": "no such company"}), 404

    je_count = JournalEntry.query.filter_by(company_id=company.id).count()
    sle_count = StockLedgerEntry.query.filter_by(company_id=company.id).count()
    if je_count or sle_count:
        return jsonify({
            "error": "refusing to wipe: real postings exist",
            "journal_entries": je_count,
            "stock_ledger_entries": sle_count,
        }), 409

    cid = company.id
    from app.models.tax import TaxTemplate, TaxTemplateComponent
    from app.models.masters import (
        Currency, ExchangeRate, StockLocation, ItemGroup, ItemAttribute, ItemAttributeValue,
        ItemTemplateAttribute, ItemVariantAttribute, Item, ItemBarcode, Customer, Supplier,
        Depositor, Shareholder,
    )
    from app.models.coa import Account

    db.session.query(TaxTemplateComponent).filter(
        TaxTemplateComponent.template_id.in_(
            db.session.query(TaxTemplate.id).filter_by(company_id=cid)
        )
    ).delete(synchronize_session=False)
    TaxTemplate.query.filter_by(company_id=cid).delete(synchronize_session=False)

    ItemBarcode.query.filter_by(company_id=cid).delete(synchronize_session=False)
    ItemVariantAttribute.query.filter(
        ItemVariantAttribute.item_id.in_(db.session.query(Item.id).filter_by(company_id=cid))
    ).delete(synchronize_session=False)
    ItemTemplateAttribute.query.filter(
        ItemTemplateAttribute.item_id.in_(db.session.query(Item.id).filter_by(company_id=cid))
    ).delete(synchronize_session=False)
    Item.query.filter_by(company_id=cid).update({"variant_of_id": None}, synchronize_session=False)
    Item.query.filter_by(company_id=cid).delete(synchronize_session=False)
    ItemAttributeValue.query.filter(
        ItemAttributeValue.attribute_id.in_(db.session.query(ItemAttribute.id).filter_by(company_id=cid))
    ).delete(synchronize_session=False)
    ItemAttribute.query.filter_by(company_id=cid).delete(synchronize_session=False)
    ItemGroup.query.filter_by(company_id=cid).delete(synchronize_session=False)

    Customer.query.filter_by(company_id=cid).delete(synchronize_session=False)
    Supplier.query.filter_by(company_id=cid).delete(synchronize_session=False)
    Depositor.query.filter_by(company_id=cid).delete(synchronize_session=False)
    Shareholder.query.filter_by(company_id=cid).delete(synchronize_session=False)

    StockLocation.query.filter_by(company_id=cid).delete(synchronize_session=False)
    ExchangeRate.query.filter_by(company_id=cid).delete(synchronize_session=False)
    Currency.query.filter_by(company_id=cid).delete(synchronize_session=False)
    Account.query.filter_by(company_id=cid).delete(synchronize_session=False)

    User.query.filter_by(company_id=cid).delete(synchronize_session=False)
    Subsidiary.query.filter_by(company_id=cid).delete(synchronize_session=False)
    db.session.delete(company)
    db.session.commit()

    return jsonify({"wiped_company_id": cid})


@bp.route("/run", methods=["POST"])
def run():
    token = request.args.get("token") or request.headers.get("X-Migration-Token")
    expected = os.environ.get("IKIT_MIGRATION_TOKEN")
    if not expected or token != expected:
        return jsonify({"error": "forbidden"}), 403

    from app.models.tenant import Company
    if Company.query.filter_by(slug="maskan-plumbers-co").first():
        return jsonify({"error": "already migrated — maskan-plumbers-co already exists"}), 409

    with open(_DATA_PATH) as f:
        data = json.load(f)

    admin_email = request.args.get("admin_email", "admin@maskanplumbers.local")
    admin_password = request.args.get("admin_password", "ChangeMe123!")

    company, admin = bootstrap.create_company(
        name="Maskan Plumbers Co",
        slug="maskan-plumbers-co",
        base_currency="USD",
        admin_name="Admin",
        admin_email=admin_email,
        admin_password=admin_password,
        vat_rate=0,
    )
    from app.models.tenant import Subsidiary
    sub = Subsidiary.query.filter_by(company_id=company.id, parent_id=None).first()

    main_wh = StockLocation.query.filter_by(company_id=company.id, subsidiary_id=sub.id, name="Main Warehouse").first()

    lines = []
    total_dr = Decimal("0")
    total_cr = Decimal("0")

    # ---- Item groups + items ------------------------------------------------
    group_cache = {}
    item_by_code = {}
    for idx, it in enumerate(data["items"], start=1):
        gname = it["group"] or "General"
        group = group_cache.get(gname)
        if group is None:
            group = ItemGroup.query.filter_by(company_id=company.id, name=gname).first()
            if not group:
                group = ItemGroup(company_id=company.id, name=gname)
                db.session.add(group)
                db.session.flush()
            group_cache[gname] = group
        item = Item(
            company_id=company.id,
            code=f"ITM{idx:04d}",
            name=it["name"][:150],
            unit=it["unit"] or "pcs",
            item_group_id=group.id,
            barcode=it["barcode"],
            maintain_stock=it["is_stock_item"],
            cost_price=_dec(it["cost_price"]),
            sale_price=_dec(it["sale_price"]),
            is_active=not it["disabled"],
        )
        db.session.add(item)
        db.session.flush()
        item_by_code[it["code"]] = item
    db.session.flush()

    # ---- Customers ------------------------------------------------------------
    customer_ctrl = Account.query.filter_by(subsidiary_id=sub.id, control_type=CONTROL_CUSTOMER).first()
    n_customers = 0
    for idx, c in enumerate(data["customers"], start=1):
        amount = _dec(c["outstanding"])
        cust = Customer(
            company_id=company.id,
            code=f"C{idx:04d}",
            name=c["name"][:150],
            phone=c["phone"],
            email=c["email"],
            opening_balance=amount,
            opening_balance_side="dr",
            is_active=not c["disabled"],
        )
        db.session.add(cust)
        db.session.flush()
        n_customers += 1
        if amount != 0 and customer_ctrl:
            lines.append(gl_service.dr(customer_ctrl.id, amount, currency_code=company.base_currency,
                                        partner_type="customer", partner_id=cust.id,
                                        memo=f"Opening balance (migrated from ikit): {cust.name}"))
            total_dr += amount

    # ---- Suppliers --------------------------------------------------------------
    supplier_ctrl = Account.query.filter_by(subsidiary_id=sub.id, control_type=CONTROL_SUPPLIER).first()
    n_suppliers = 0
    for idx, s in enumerate(data["suppliers"], start=1):
        amount = _dec(s["outstanding"])
        sup = Supplier(
            company_id=company.id,
            code=f"S{idx:04d}",
            name=s["name"][:150],
            phone=s["phone"],
            country=s["country"],
            opening_balance=amount,
            opening_balance_side="cr",
            is_active=not s["disabled"],
        )
        db.session.add(sup)
        db.session.flush()
        n_suppliers += 1
        if amount != 0 and supplier_ctrl:
            lines.append(gl_service.cr(supplier_ctrl.id, amount, currency_code=company.base_currency,
                                        partner_type="supplier", partner_id=sup.id,
                                        memo=f"Opening balance (migrated from ikit): {sup.name}"))
            total_cr += amount

    # ---- Opening stock ------------------------------------------------------------
    stock_account = Account.query.filter_by(subsidiary_id=sub.id, control_type=CONTROL_STOCK).first()
    stock_value_total = Decimal("0")
    n_stock_lines = 0
    today = datetime.utcnow().date()
    for b in data["bins"]:
        item = item_by_code.get(b["item_code"])
        qty = _dec(b["qty"])
        cost = _dec(b["cost"])
        if not item or qty == 0:
            continue
        stock_service.move_stock(company.id, item.id, main_wh.id, "in", "opening", qty, cost, date=today)
        stock_value_total += qty * cost
        n_stock_lines += 1
    if stock_value_total != 0 and stock_account:
        lines.append(gl_service.dr(stock_account.id, stock_value_total, currency_code=company.base_currency,
                                    memo="Opening stock value (migrated from ikit)"))
        total_dr += stock_value_total

    # ---- Bank/cash balances: one new Account per ikit bank/cash account ---------
    bank_code_n = 1011
    n_bank_accounts = 0
    for name, balance in data["bank_balances"].items():
        amount = _dec(balance)
        while Account.query.filter_by(subsidiary_id=sub.id, code=str(bank_code_n)).first():
            bank_code_n += 1
        acct = Account(company_id=company.id, subsidiary_id=sub.id, code=str(bank_code_n), name=name,
                        type=ASSET, control_type=CONTROL_BANK)
        db.session.add(acct)
        db.session.flush()
        bank_code_n += 1
        n_bank_accounts += 1
        if amount != 0:
            lines.append(gl_service.dr(acct.id, amount, currency_code=company.base_currency,
                                        memo=f"Opening balance (migrated from ikit): {name}"))
            total_dr += amount

    # ---- Balance against Opening Balance Equity -------------------------------
    opening_equity = Account.query.filter_by(subsidiary_id=sub.id, code="3050").first()
    diff = total_dr - total_cr
    if diff > 0:
        lines.append(gl_service.cr(opening_equity.id, diff, currency_code=company.base_currency,
                                    memo="Opening balance equity (balancing figure)"))
    elif diff < 0:
        lines.append(gl_service.dr(opening_equity.id, -diff, currency_code=company.base_currency,
                                    memo="Opening balance equity (balancing figure)"))

    if lines:
        gl_service.post_journal(company.id, today, "opening", lines, narration="Opening balances (migrated from ikit)",
                                 created_by=admin.id)

    company.is_setup_complete = True
    db.session.commit()

    return jsonify({
        "company_id": company.id,
        "company_slug": company.slug,
        "admin_email": admin_email,
        "items": len(item_by_code),
        "customers": n_customers,
        "suppliers": n_suppliers,
        "stock_lines": n_stock_lines,
        "stock_value_total": str(stock_value_total),
        "bank_accounts": n_bank_accounts,
        "total_dr": str(total_dr),
        "total_cr": str(total_cr),
    })
