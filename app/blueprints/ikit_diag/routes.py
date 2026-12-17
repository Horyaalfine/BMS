import os

from flask import Blueprint, jsonify, request

from app.extensions import db
from app.models.tenant import Company, User

bp = Blueprint("ikit_diag", __name__, url_prefix="/_ikit_diag")


def _check_token():
    token = request.args.get("token") or request.headers.get("X-Migration-Token")
    expected = os.environ.get("IKIT_MIGRATION_TOKEN")
    return expected and token == expected


@bp.route("/state", methods=["GET"])
def state():
    if not _check_token():
        return jsonify({"error": "forbidden"}), 403

    companies = Company.query.all()
    out = []
    for c in companies:
        users = User.query.filter_by(company_id=c.id).all()
        out.append({
            "id": c.id,
            "name": c.name,
            "slug": c.slug,
            "is_setup_complete": getattr(c, "is_setup_complete", None),
            "users": [{"id": u.id, "name": u.name, "email": u.email} for u in users],
        })

    from app.models.masters import Item, Customer, Supplier

    details = {}
    for c in companies:
        if c.slug == "maskan-plumbers-co":
            details["item_count"] = Item.query.filter_by(company_id=c.id).count()
            details["customer_count"] = Customer.query.filter_by(company_id=c.id).count()
            details["supplier_count"] = Supplier.query.filter_by(company_id=c.id).count()

    return jsonify({"companies": out, "maskan_details": details})


@bp.route("/company_detail", methods=["GET"])
def company_detail():
    if not _check_token():
        return jsonify({"error": "forbidden"}), 403

    company_id = request.args.get("company_id", type=int)
    if not company_id:
        return jsonify({"error": "company_id required"}), 400

    from app.models.coa import Account
    from app.models.masters import Customer, Item, StockLocation, Supplier
    from app.models.tenant import Subsidiary
    from app.services import gl_service

    subsidiaries = Subsidiary.query.filter_by(company_id=company_id).all()
    accounts = Account.query.filter_by(company_id=company_id).all()
    accounts_out = []
    for a in accounts:
        try:
            bal = float(gl_service.account_balance(a.id))
        except Exception as e:
            bal = f"err: {e}"
        accounts_out.append({
            "id": a.id, "code": a.code, "name": a.name, "type": a.type,
            "control_type": a.control_type, "is_group": a.is_group,
            "currency_code": a.currency_code, "balance": bal,
        })

    locations = StockLocation.query.filter_by(company_id=company_id).all()
    items = Item.query.filter_by(company_id=company_id).all()
    customers = Customer.query.filter_by(company_id=company_id).all()
    suppliers = Supplier.query.filter_by(company_id=company_id).all()

    return jsonify({
        "company_id": company_id,
        "subsidiaries": [{"id": s.id, "name": s.name, "code": s.code} for s in subsidiaries],
        "stock_locations": [{"id": l.id, "name": l.name} for l in locations],
        "accounts": accounts_out,
        "item_count": len(items),
        "item_codes_sample": [i.code for i in items][:30],
        "customer_count": len(customers),
        "customer_codes_sample": [c.code for c in customers][:10],
        "supplier_count": len(suppliers),
        "supplier_codes_sample": [s.code for s in suppliers][:10],
    })


def _purge_company(company_id):
    """Deletes every row belonging to one company, in dependency-safe
    order (children/line tables before their parents, referencing
    tables before referenced tables), then the company itself."""
    from app.models.coa import Account
    from app.models.dc_book import DeliveryChallan, DeliveryChallanLine
    from app.models.gl import JournalEntry, JournalLine
    from app.models.general import (
        AmaanoTransaction, ExpenseEntry, ExpenseInvoice, FundTransfer,
    )
    from app.models.masters import (
        Currency, Customer, Depositor, ExchangeRate, Item, ItemAttribute,
        ItemAttributeValue, ItemBarcode, ItemGroup, ItemTemplateAttribute,
        ItemVariantAttribute, Shareholder, StockLocation, Supplier,
    )
    from app.models.pipeline import (
        ProformaInvoice, ProformaInvoiceLine, PurchaseOrder, PurchaseOrderLine,
        Quotation, QuotationLine, SalesOrder, SalesOrderLine,
    )
    from app.models.purchase import (
        Payment, PurchaseInvoice, PurchaseInvoiceLine,
    )
    from app.models.returns import (
        PurchaseReturn, PurchaseReturnLine, SalesReturn, SalesReturnLine,
    )
    from app.models.sales import Receipt, SalesInvoice, SalesInvoiceLine
    from app.models.stock import StockLedgerEntry, StockTransfer, StockTransferLine
    from app.models.stock_extra import (
        LandedCostAllocation, LandedCostCharge, LandedCostVoucher,
        StockReconciliation, StockReconciliationLine,
    )
    from app.models.tax import TaxTemplate, TaxTemplateComponent
    from app.models.tenant import Subsidiary, User

    cid = company_id
    counts = {}

    def ids_of(model):
        return [r[0] for r in db.session.query(model.id).filter_by(company_id=cid).all()]

    def del_by(model, **filters):
        n = model.query.filter_by(**filters).delete(synchronize_session=False)
        counts[model.__name__] = counts.get(model.__name__, 0) + n
        return n

    def del_children_by_parent(line_model, fk_name, parent_ids):
        if not parent_ids:
            return 0
        n = line_model.query.filter(getattr(line_model, fk_name).in_(parent_ids)).delete(
            synchronize_session=False
        )
        counts[line_model.__name__] = counts.get(line_model.__name__, 0) + n
        return n

    # 1. Landed Cost Vouchers (allocations reference purchase invoice lines)
    lcv_ids = ids_of(LandedCostVoucher)
    del_children_by_parent(LandedCostCharge, "voucher_id", lcv_ids)
    del_children_by_parent(LandedCostAllocation, "voucher_id", lcv_ids)
    del_by(LandedCostVoucher, company_id=cid)

    # 2. Pipeline/conversion docs (reference sales/purchase invoices)
    q_ids = ids_of(Quotation)
    del_children_by_parent(QuotationLine, "quotation_id", q_ids)
    del_by(Quotation, company_id=cid)

    so_ids = ids_of(SalesOrder)
    del_children_by_parent(SalesOrderLine, "order_id", so_ids)
    del_by(SalesOrder, company_id=cid)

    pf_ids = ids_of(ProformaInvoice)
    del_children_by_parent(ProformaInvoiceLine, "proforma_id", pf_ids)
    del_by(ProformaInvoice, company_id=cid)

    po_ids = ids_of(PurchaseOrder)
    del_children_by_parent(PurchaseOrderLine, "purchase_order_id", po_ids)
    del_by(PurchaseOrder, company_id=cid)

    # 3. Payments/receipts (reference invoices)
    del_by(Payment, company_id=cid)
    del_by(Receipt, company_id=cid)

    # 4. Other simple transactions
    del_by(ExpenseEntry, company_id=cid)
    del_by(ExpenseInvoice, company_id=cid)
    del_by(FundTransfer, company_id=cid)
    del_by(AmaanoTransaction, company_id=cid)

    # 5. Docs with their own lines
    dc_ids = ids_of(DeliveryChallan)
    del_children_by_parent(DeliveryChallanLine, "challan_id", dc_ids)
    del_by(DeliveryChallan, company_id=cid)

    st_ids = ids_of(StockTransfer)
    del_children_by_parent(StockTransferLine, "transfer_id", st_ids)
    del_by(StockTransfer, company_id=cid)

    sr_ids = ids_of(StockReconciliation)
    del_children_by_parent(StockReconciliationLine, "reconciliation_id", sr_ids)
    del_by(StockReconciliation, company_id=cid)

    sret_ids = ids_of(SalesReturn)
    del_children_by_parent(SalesReturnLine, "return_id", sret_ids)
    del_by(SalesReturn, company_id=cid)

    pret_ids = ids_of(PurchaseReturn)
    del_children_by_parent(PurchaseReturnLine, "return_id", pret_ids)
    del_by(PurchaseReturn, company_id=cid)

    # 6. Core invoices
    si_ids = ids_of(SalesInvoice)
    del_children_by_parent(SalesInvoiceLine, "invoice_id", si_ids)
    del_by(SalesInvoice, company_id=cid)

    pi_ids = ids_of(PurchaseInvoice)
    del_children_by_parent(PurchaseInvoiceLine, "invoice_id", pi_ids)
    del_by(PurchaseInvoice, company_id=cid)

    # 7. GL (nothing should reference journal_entries for this company now)
    je_ids = ids_of(JournalEntry)
    del_children_by_parent(JournalLine, "entry_id", je_ids)
    del_by(JournalEntry, company_id=cid)

    # 8. Stock ledger
    del_by(StockLedgerEntry, company_id=cid)

    # 9. Item and its children
    item_ids = ids_of(Item)
    del_children_by_parent(ItemVariantAttribute, "item_id", item_ids)
    del_children_by_parent(ItemTemplateAttribute, "item_id", item_ids)
    del_children_by_parent(ItemBarcode, "item_id", item_ids)
    # null self-reference before deleting, just in case
    if item_ids:
        Item.query.filter(Item.id.in_(item_ids)).update(
            {"variant_of_id": None}, synchronize_session=False
        )
    del_by(Item, company_id=cid)

    attr_ids = ids_of(ItemAttribute)
    del_children_by_parent(ItemAttributeValue, "attribute_id", attr_ids)
    del_by(ItemAttribute, company_id=cid)

    del_by(ItemGroup, company_id=cid)

    # 10. Other masters
    del_by(Customer, company_id=cid)
    del_by(Supplier, company_id=cid)
    del_by(Depositor, company_id=cid)
    del_by(Shareholder, company_id=cid)
    del_by(StockLocation, company_id=cid)
    del_by(Currency, company_id=cid)
    del_by(ExchangeRate, company_id=cid)

    tt_ids = ids_of(TaxTemplate)
    del_children_by_parent(TaxTemplateComponent, "template_id", tt_ids)
    del_by(TaxTemplate, company_id=cid)

    # 11. Accounts
    del_by(Account, company_id=cid)

    # 12. Users, Subsidiary, Company (Users reference Subsidiary via
    # default_subsidiary_id, so they must go first)
    del_by(User, company_id=cid)
    del_by(Subsidiary, company_id=cid)

    company = Company.query.get(cid)
    if company:
        db.session.delete(company)
        counts["Company"] = 1

    db.session.commit()
    return counts


@bp.route("/purge_company", methods=["POST"])
def purge_company():
    if not _check_token():
        return jsonify({"error": "forbidden"}), 403

    company_id = request.args.get("company_id", type=int)
    confirm = request.args.get("confirm")
    if not company_id:
        return jsonify({"error": "company_id required"}), 400
    if confirm != "DELETE":
        return jsonify({"error": "pass confirm=DELETE to proceed"}), 400

    company = Company.query.get(company_id)
    if not company:
        return jsonify({"error": "no such company"}), 404

    name, slug = company.name, company.slug
    counts = _purge_company(company_id)
    return jsonify({
        "purged_company_id": company_id,
        "name": name,
        "slug": slug,
        "rows_deleted": counts,
    })
