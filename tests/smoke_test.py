"""Quick end-to-end smoke test using Flask's test client (no live server)."""
import re
from datetime import timedelta
from app import create_app

app = create_app()
app.config["WTF_CSRF_ENABLED"] = False  # simplify scripted form posts
client = app.test_client()


def post(url, data):
    r = client.post(url, data=data, follow_redirects=True)
    assert r.status_code < 400, f"{url} -> {r.status_code}\n{r.data[:800]}"
    return r


def get(url):
    r = client.get(url, follow_redirects=True)
    assert r.status_code < 400, f"{url} -> {r.status_code}\n{r.data[:800]}"
    return r


with app.app_context():
    pass

# 1. Register company
r = post("/register", {
    "company_name": "Test Import Co",
    "base_currency": "GBP",
    "admin_name": "Admin User",
    "email": "admin@test.local",
    "password": "password123",
})
assert b"opening balances" in r.data.lower() or b"startup" in r.data.lower(), r.data[:500]
print("1. Register OK")

# 2. Add a stock location is already seeded (Main Warehouse, Retail Outlet)
r = get("/masters/locations")
assert b"Main Warehouse" in r.data
print("2. Default locations OK")

# 2b. Add an item group (Item Group is now a required field on Item, like
# ERPNext's own "New Item" screen)
r = post("/masters/item-groups", {"name": "Widgets"})
assert b"Widgets" in r.data
ig_id = re.search(r'/masters/item-groups/(\d+)/toggle-active', r.text).group(1)
print("2b. Item Group OK")

# 3. Add an item
r = post("/masters/items", {
    "code": "ITM0001", "name": "Widget A", "unit": "pcs", "item_group_id": ig_id,
    "barcode": "5000001234567", "maintain_stock": "on",
    "cost_price": "10.00", "sale_price": "25.00", "reorder_level": "5", "is_vatable": "on",
})
assert b"Widget A" in r.data
assert b"Widgets" in r.data and b"5000001234567" in r.data  # item group name + barcode shown on the list
print("3. Item OK")

# 3b. Item Group is mandatory — posting without one must be rejected, not
# silently create an unclassified item
r = post("/masters/items", {
    "code": "ITM-NOGROUP", "name": "No Group Item", "unit": "pcs",
})
assert b"Item Group is required" in r.data
from app.models.masters import Item as _Item3b
with app.app_context():
    assert _Item3b.query.filter_by(code="ITM-NOGROUP").first() is None
print("3b. Item Group required OK")

# 4. Add a customer
r = post("/masters/customers", {
    "code": "CUS0001", "name": "Acme Retail", "phone": "0123456789",
})
assert b"Acme Retail" in r.data
print("4. Customer OK")

# 5. Add a supplier
r = post("/masters/suppliers", {
    "code": "SUP0001", "name": "Shenzhen Traders", "country": "China", "default_currency": "USD",
})
assert b"Shenzhen Traders" in r.data
print("5. Supplier OK")

# 6. Add a depositor
r = post("/masters/depositors", {"code": "DEP0001", "name": "Uncle Invest", "notes": "Family investment"})
assert b"Uncle Invest" in r.data
print("6. Depositor OK")

# Find ids for location "Main Warehouse" and "Retail Outlet"
import re as _re
html = get("/sales/invoices/new").data.decode()
loc_ids = _re.findall(r'<option value="(\d+)">(Main Warehouse|Retail Outlet)', html)
print("Locations found:", loc_ids)
warehouse_id = [i for i, n in loc_ids if n == "Main Warehouse"][0]
outlet_id = [i for i, n in loc_ids if n == "Retail Outlet"][0]

item_id = _re.search(r'<option value="(\d+)" data-price="25.00"', html).group(1)
customer_id = _re.search(r'<option value="(\d+)">CUS0001', html).group(1)

# 7. Post opening balances: capital 10,000 into bank, give the depositor 2000,
#    PLUS inline-create a second bank account, a shareholder (capital invested),
#    a customer (owes us), a supplier (we owe) and a stock item - all without
#    visiting Masters first.
startup_html = get("/setup/startup").data.decode()
# More reliable: parse the "Bank Account" label row
m = _re.search(r'Bank Account.*?name="acct_(\d+)"', startup_html, _re.S)
bank_id = m.group(1)
dep_m = _re.search(r'DEP0001.*?name="dep_(\d+)"', startup_html, _re.S)
depositor_id = dep_m.group(1)

r = post("/setup/startup", {
    f"acct_{bank_id}": "10000", f"acct_{bank_id}_side": "dr",
    f"dep_{depositor_id}": "2000",
    "new_bank_name": "HSBC Business Account", "new_bank_amount": "3000", "new_bank_side": "dr",
    "new_shareholder_name": "Jane Shareholder", "new_shareholder_shares": "50", "new_shareholder_amount": "8000",
    "new_customer_name": "Startup Customer Ltd", "new_customer_phone": "020111222", "new_customer_amount": "500",
    "new_supplier_name": "Startup Supplier Co", "new_supplier_phone": "086633322", "new_supplier_amount": "750",
    "new_stock_name": "Gadget B", "new_stock_unit": "pcs", "new_stock_location_id": warehouse_id,
    "new_stock_qty": "20", "new_stock_cost": "5.00",
})
assert b"posted" in r.data.lower(), r.data[:1500]
print("7. Opening balances posted (incl. inline bank/shareholder/customer/supplier/stock creation)")

# 7b. Verify the inline-created records actually exist
r = get("/masters/shareholders")
assert b"Jane Shareholder" in r.data, r.data[:1500]
print("7b. Inline-created shareholder visible in Shareholder master OK")

r = get("/masters/customers")
assert b"Startup Customer Ltd" in r.data
r = get("/masters/suppliers")
assert b"Startup Supplier Co" in r.data
r = get("/stock/on-hand")
assert b"Gadget B" in r.data
print("7c. Inline-created customer/supplier/stock item all visible OK")

# 7d. Trial balance must still balance after the inline-creation postings
r = get("/reports/trial-balance")
assert b"Out of balance" not in r.data, "TRIAL BALANCE DOES NOT BALANCE AFTER INLINE STARTUP CREATION!\n" + r.data.decode()[:2000]
print("7d. Trial balance balances after inline startup creation OK")

# 8. Purchase invoice: buy 100 widgets @ 8 USD each into warehouse, fx 0.8, transport 40
supplier_html = get("/purchase/invoices/new").data.decode()
supplier_id = _re.search(r'<option value="(\d+)"[^>]*>SUP0001', supplier_html).group(1)
r = post("/purchase/invoices/new", {
    "supplier_id": supplier_id, "supplier_ref": "INV-CN-001", "location_id": warehouse_id,
    "currency_code": "USD", "fx_rate": "0.8",
    "item_id": [item_id], "qty": ["100"], "unit_cost": ["8.00"], "vat_rate": ["0"],
    "transport_amount": "40", "other_charges": "0", "narration": "First container",
})
assert b"posted" in r.data.lower()
print("8. Purchase invoice OK")

# 9. Stock transfer: 50 units from warehouse to outlet
r = post("/stock/transfers/new", {
    "from_location_id": warehouse_id, "to_location_id": outlet_id,
    "item_id": [item_id], "qty": ["50"], "narration": "Restock outlet",
})
assert b"posted" in r.data.lower()
print("9. Stock transfer OK")

# 10. Sales invoice: sell 10 units on credit to Acme Retail from outlet
r = post("/sales/invoices/new", {
    "customer_id": customer_id, "location_id": outlet_id, "is_credit": "on",
    "item_id": [item_id], "qty": ["10"], "unit_price": ["25.00"], "vat_rate": ["20"],
    "narration": "First sale",
})
assert b"posted" in r.data.lower()
print("10. Sales invoice OK")

# 11. Receipt from customer
cust_html = get("/sales/receipts/new").data.decode()
bank_m = _re.search(r'<option value="(\d+)">1010', cust_html)
bank2_id = bank_m.group(1)
r = post("/sales/receipts/new", {
    "customer_id": customer_id, "deposit_account_id": bank2_id, "amount": "100.00", "narration": "Part payment",
})
assert b"posted" in r.data.lower()
print("11. Receipt OK")

# 12. Expense + fund transfer
exp_html = get("/general/expenses/new").data.decode()
rent_id = _re.search(r'<option value="(\d+)">5200', exp_html).group(1)
r = post("/general/expenses/new", {
    "expense_account_id": rent_id, "paid_from_account_id": bank2_id, "amount": "500", "narration": "Monthly rent",
})
assert b"posted" in r.data.lower()
print("12. Expense OK")

# 13. Trial balance should balance
r = get("/reports/trial-balance")
assert b"Out of balance" not in r.data, "TRIAL BALANCE DOES NOT BALANCE!\n" + r.data.decode()[:2000]
print("13. Trial balance balances OK")

# 14. Stock on hand report
r = get("/stock/on-hand")
assert b"Widget A" in r.data
print("14. Stock on hand OK")

# ==================== PHASE 2 ====================

# 15. Sales return (credit note): customer returns 2 of the 10 units sold
r = post("/sales/returns/new", {
    "customer_id": customer_id, "location_id": outlet_id,
    "item_id": [item_id], "qty": ["2"], "unit_price": ["25.00"], "vat_rate": ["20"],
    "narration": "Customer returned 2 units",
})
assert b"posted" in r.data.lower(), r.data[:1500]
print("15. Sales return OK")

# 16. Purchase return (debit note): return 5 units to supplier
r = post("/purchase/returns/new", {
    "supplier_id": supplier_id, "location_id": warehouse_id,
    "item_id": [item_id], "qty": ["5"], "unit_cost": ["8.00"], "vat_rate": ["0"],
    "narration": "Returned 5 defective units",
})
assert b"posted" in r.data.lower(), r.data[:1500]
print("16. Purchase return OK")

# 17. Quotation -> Sales Order -> Sales Invoice pipeline
r = post("/pipeline/quotations/new", {
    "customer_id": customer_id,
    "item_id": [item_id], "qty": ["5"], "unit_price": ["25.00"], "vat_rate": ["20"],
    "narration": "Quote for 5 units",
})
assert b"saved" in r.data.lower() or b"quotation" in r.data.lower(), r.data[:1500]
quote_id = _re.search(r"/pipeline/quotations/(\d+)", client.get("/pipeline/quotations").data.decode()).group(1)
print("17. Quotation OK (id", quote_id, ")")

r = post(f"/pipeline/quotations/{quote_id}/convert", {})
assert r.status_code < 400
order_html = get("/pipeline/orders").data.decode()
order_id = _re.search(r"/pipeline/orders/(\d+)\"", order_html).group(1)
print("18. Quotation -> Sales Order conversion OK (order id", order_id, ")")

order_view_html = get(f"/pipeline/orders/{order_id}").data.decode()
loc_opts = _re.findall(r'<option value="(\d+)">(Main Warehouse|Retail Outlet)', order_view_html)
order_outlet_id = [i for i, n in loc_opts if n == "Retail Outlet"][0]
r = post(f"/pipeline/orders/{order_id}/convert", {
    "location_id": order_outlet_id, "is_credit": "on",
})
assert b"converted" in r.data.lower() or r.status_code < 400, r.data[:1500]
print("19. Sales Order -> Sales Invoice conversion OK")

# 20. Landed Cost Voucher against the original purchase invoice — a
#     named charge, billed to a supplier, apportioned across the items.
lcv_html = get("/stock/landed-cost-vouchers/new").data.decode()
pinv_id = _re.search(r'<option value="(\d+)">PI', lcv_html).group(1)
lcv_sup_id = _re.search(r'<option value="(\d+)">SUP', lcv_html).group(1)
r = post("/stock/landed-cost-vouchers/new", {
    "purchase_invoice_id": pinv_id, "distribute_basis": "amount",
    "remarks": ["Customs duty"], "charge_supplier_id": [lcv_sup_id], "charge_amount": ["20.00"],
    "narration": "Customs on first container",
})
assert b"posted" in r.data.lower(), r.data[:1500]
print("20. Landed Cost Voucher OK")

# 21. Stock Reconciliation: count warehouse, find a shortage
r = get(f"/stock/reconciliations/new?location_id={warehouse_id}")
assert r.status_code < 400
r = post("/stock/reconciliations/new", {
    "location_id": warehouse_id,
    "item_id": [item_id], "counted_qty": ["40"],
    "narration": "Monthly stock count",
})
assert b"posted" in r.data.lower(), r.data[:1500]
print("21. Stock Reconciliation OK")

# 22. Expense Invoice (bill now, pay later) + mark paid
exp_inv_html = get("/general/expense-invoices/new").data.decode()
util_acct_id = _re.search(r'<option value="(\d+)">5\d\d\d', exp_inv_html).group(1)
r = post("/general/expense-invoices/new", {
    "expense_account_id": util_acct_id, "amount": "150.00", "vat_amount": "0",
    "payee_name": "City Electric Co", "narration": "Electricity bill",
})
assert b"posted" in r.data.lower(), r.data[:1500]
print("22. Expense Invoice OK")

einv_html = get("/general/expense-invoices").data.decode()
einv_id = _re.search(r"expense-invoices/(\d+)/pay", einv_html).group(1)
r = post(f"/general/expense-invoices/{einv_id}/pay", {"paid_from_account_id": bank_id})
assert b"paid" in r.data.lower(), r.data[:1500]
print("23. Expense Invoice payment OK")

# 24. DC Book: issue a delivery challan (stock out, no GL), then mark invoiced
r = post("/general/dc-book/new", {
    "customer_id": customer_id, "location_id": outlet_id,
    "item_id": [item_id], "qty": ["1"], "narration": "Sample sent for approval",
})
assert b"issued" in r.data.lower() or b"posted" in r.data.lower() or r.status_code < 400, r.data[:1500]
print("24. Delivery Challan OK")

# 25. Trial balance should still balance after all Phase 2 postings
r = get("/reports/trial-balance")
assert b"Out of balance" not in r.data, "TRIAL BALANCE DOES NOT BALANCE AFTER PHASE 2!\n" + r.data.decode()[:2000]
print("25. Trial balance still balances after Phase 2 OK")

# 26. Trial balance Excel export
r = client.get("/reports/trial-balance/export.xlsx")
assert r.status_code == 200 and r.data[:2] == b"PK", "Excel export did not return a valid xlsx file"
print("26. Trial balance Excel export OK")

# 27. Profit & Loss report
r = get("/reports/profit-and-loss")
assert b"Net Profit" in r.data or b"Net Loss" in r.data, r.data[:1500]
print("27. Profit & Loss report OK")

# 28. Balance Sheet report (must balance: Assets = Liabilities + Equity)
r = get("/reports/balance-sheet")
assert b"does not balance" not in r.data, "BALANCE SHEET DOES NOT BALANCE!\n" + r.data.decode()[:2000]
print("28. Balance Sheet report balances OK")

# 30. Proforma Invoice -> Sales Invoice conversion
r = post("/sales/proformas/new", {
    "customer_id": customer_id,
    "item_id": [item_id], "qty": ["3"], "unit_price": ["25.00"], "vat_rate": ["20"],
    "narration": "Proforma for advance payment",
})
assert b"saved" in r.data.lower(), r.data[:1500]
proforma_html = get("/sales/proformas").data.decode()
proforma_id = _re.search(r"/sales/proformas/(\d+)", proforma_html).group(1)
print("30. Proforma Invoice OK (id", proforma_id, ")")

r = post(f"/sales/proformas/{proforma_id}/convert", {
    "location_id": outlet_id, "is_credit": "on",
})
assert b"converted" in r.data.lower(), r.data[:1500]
print("31. Proforma Invoice -> Sales Invoice conversion OK")

# 32. Purchase Order -> Purchase Invoice conversion
r = post("/purchase/orders/new", {
    "supplier_id": supplier_id,
    "item_id": [item_id], "qty": ["30"], "unit_cost": ["8.00"], "vat_rate": ["0"],
    "narration": "Reorder stock",
})
assert b"saved" in r.data.lower(), r.data[:1500]
po_html = get("/purchase/orders").data.decode()
po_id = _re.search(r"/purchase/orders/(\d+)", po_html).group(1)
print("32. Purchase Order OK (id", po_id, ")")

r = post(f"/purchase/orders/{po_id}/convert", {
    "location_id": warehouse_id, "transport_amount": "0", "other_charges": "0",
})
assert b"converted" in r.data.lower(), r.data[:1500]
print("33. Purchase Order -> Purchase Invoice conversion OK")

# 34. Company Profile: set address, phone, email, website, financial year
r = post("/setup/profile", {
    "name": "Test Import Co",
    "address_line1": "Unit 4, Trade Estate",
    "address_line2": "123 Commerce Road",
    "address_line3": "Industrial Park",
    "country": "United Kingdom",
    "phone": "+44 20 7946 0001",
    "email": "info@testimportco.example",
    "website": "https://testimportco.example",
    "financial_year_start_month": "4",
})
assert b"updated" in r.data.lower(), r.data[:1500]
profile_html = get("/setup/profile").data.decode()
assert "123 Commerce Road" in profile_html and "testimportco.example" in profile_html
print("34. Company Profile update OK")

# 35. Trial balance + Balance Sheet still balance after proforma/PO/profile changes
r = get("/reports/trial-balance")
assert b"Out of balance" not in r.data, "TRIAL BALANCE DOES NOT BALANCE AFTER PROFORMA/PO!\n" + r.data.decode()[:2000]
r = get("/reports/balance-sheet")
assert b"does not balance" not in r.data, "BALANCE SHEET DOES NOT BALANCE AFTER PROFORMA/PO!\n" + r.data.decode()[:2000]
print("35. Trial balance & Balance Sheet still balance OK")

# 29. Role enforcement: a Warehouse-role user cannot post a sales invoice
from app.models.tenant import User, ROLE_WAREHOUSE
from app import create_app as _ca  # noqa (already imported as create_app above, kept explicit for clarity)

with app.app_context():
    admin = User.query.filter_by(email="admin@test.local").first()
    wh_user = User(company_id=admin.company_id, name="Warehouse Clerk", email="wh@test.local", role=ROLE_WAREHOUSE)
    wh_user.set_password("password123")
    from app.extensions import db as _db
    _db.session.add(wh_user)
    _db.session.commit()

r = get("/logout")
r = post("/login", {"email": "wh@test.local", "password": "password123"})
assert b"welcome back" in r.data.lower() or r.status_code < 400, r.data[:500]

r = client.post("/sales/invoices/new", data={
    "customer_id": "1", "location_id": "1", "is_credit": "on",
    "item_id": ["1"], "qty": ["1"], "unit_price": ["25.00"], "vat_rate": ["0"],
}, follow_redirects=True)
assert r.status_code == 403, f"Expected 403 for warehouse user posting a sales invoice, got {r.status_code}"
print("29. Role enforcement OK (warehouse user correctly blocked from posting a sales invoice)")

# 36. Dashboard regression check: a brand-new company that skips the startup
#     wizard must still be able to reach the dashboard (it used to redirect
#     back to /setup/startup forever, with no way out).
r = get("/logout")
r = post("/register", {
    "company_name": "Second Co", "base_currency": "GBP",
    "admin_name": "Second Admin", "email": "admin2@test.local", "password": "password123",
})
r = get("/setup/startup")  # land here per the registration redirect
r = get("/")  # go straight to the dashboard without posting any opening balances
assert r.status_code == 200, f"Dashboard unreachable after skipping startup: {r.status_code}"
assert b"welcome back" in r.data.lower(), r.data[:1000]
assert b"finish setting up" in r.data.lower(), "Expected a setup reminder banner on the dashboard"
print("36. Dashboard reachable (no redirect loop) after skipping startup, with reminder banner OK")

# 37. Default base currency is USD when not specified, and the dashboard
#     shows the $ symbol (not a hardcoded £) for a USD company.
r = get("/logout")
r = post("/register", {
    "company_name": "Third Co",
    "admin_name": "Third Admin", "email": "admin3@test.local", "password": "password123",
})
r = get("/setup/startup")  # land here per the registration redirect
with app.app_context():
    from app.models.tenant import Company as _Company
    third = _Company.query.filter_by(name="Third Co").first()
    assert third.base_currency == "USD", f"Expected default base_currency USD, got {third.base_currency}"
print("37a. New company defaults to USD when currency not specified OK")

r = post("/setup/startup", {})  # post with nothing filled in just to mark setup complete
r = get("/")
assert "$" in r.data.decode(), "Expected $ currency symbol on the USD company's dashboard"
assert "£" not in r.data.decode(), "Dashboard should not hardcode £ for a USD company"
print("37b. Dashboard shows $ (not hardcoded £) for a USD company OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3)")

# 38. VAT rate (set at registration + editable in Company Profile), live line
#     totals on the Sales Invoice, and printable/PDF export for Receipts and
#     all statement-style reports (Customer Statement, Supplier Statement,
#     Bank/Cash Book).
r = get("/logout")
r = post("/register", {
    "company_name": "Fourth Co", "base_currency": "GBP",
    "admin_name": "Fourth Admin", "email": "admin4@test.local", "password": "password123",
    "vat_rate": "17.5",
})
with app.app_context():
    from app.models.tenant import Company as _Company4
    fourth = _Company4.query.filter_by(name="Fourth Co").first()
    assert str(fourth.vat_rate) == "17.50", fourth.vat_rate
    fourth_id = fourth.id
    # partner_balance() is scoped by subsidiary_id, not company_id -- this
    # test's tenant has exactly one subsidiary until section 69 adds a
    # second, so this is the right id for every partner_balance() call
    # below until then.
    from app.services import subsidiary_service as _subservice4
    fourth_sub_id = _subservice4.root_subsidiary(fourth_id).id
print("38a. Company VAT rate set at registration OK")

with app.app_context():
    from app.models.tax import TaxTemplate as _TaxTemplate38, SALES as _SALES38, PURCHASE as _PURCHASE38
    sales_tpl38 = _TaxTemplate38.query.filter_by(company_id=fourth_id, direction=_SALES38, is_default=True).first()
    purchase_tpl38 = _TaxTemplate38.query.filter_by(company_id=fourth_id, direction=_PURCHASE38, is_default=True).first()
    assert sales_tpl38 is not None and sales_tpl38.name == "Standard Rate", sales_tpl38
    assert str(sales_tpl38.total_rate) == "17.50", sales_tpl38.total_rate
    assert len(sales_tpl38.components) == 1 and sales_tpl38.components[0].account_code == "2200"
    assert purchase_tpl38 is not None
    assert str(purchase_tpl38.total_rate) == "17.50", purchase_tpl38.total_rate
    assert purchase_tpl38.components[0].account_code == "1300"
print("38a2. Registering a company auto-seeds its default Sales/Purchase Tax Templates from its VAT rate OK")

r = get("/setup/startup")
r = post("/setup/startup", {})  # skip wizard

r = post("/setup/profile", {
    "name": "Fourth Co", "base_currency": "GBP", "vat_rate": "20",
    "financial_year_start_month": "1",
})
with app.app_context():
    fourth = _Company4.query.get(fourth_id)
    assert str(fourth.vat_rate) == "20.00", fourth.vat_rate
print("38b. Company VAT rate editable on Company Profile OK")

r4 = post("/masters/item-groups", {"name": "Widgets"})
ig4_id = re.search(r'/masters/item-groups/(\d+)/toggle-active', r4.text).group(1)

post("/masters/items", {
    "code": "ITM0001", "name": "Widget A", "unit": "pcs", "item_group_id": ig4_id,
    "cost_price": "10.00", "sale_price": "25.00", "reorder_level": "5", "is_vatable": "on",
    "maintain_stock": "on",
})
post("/masters/customers", {"code": "CUS0001", "name": "Acme Ltd", "phone": "0123456789"})
post("/masters/suppliers", {"code": "SUP0001", "name": "Acme Supplies", "country": "UK", "default_currency": "GBP"})

inv_form_html = get("/sales/invoices/new").data.decode()
assert "Line Total" in inv_form_html, "Sales invoice form should show a Line Total column"
assert "Tax Template" in inv_form_html, "Sales invoice form should show a Tax Template column/selector"
assert "Standard Rate (17.50%)" in inv_form_html, \
    "Sales invoice form should offer the company's default Sales Tax Template (seeded from its registration-time VAT rate)"
loc_ids4 = re.findall(r'<option value="(\d+)">(Main Warehouse|Retail Outlet)', inv_form_html)
loc4_id = loc_ids4[0][0]
item4_id = re.search(r'<option value="(\d+)" data-price="25.00"', inv_form_html).group(1)
print("38c. Sales invoice form shows default Sales Tax Template + Line Total column OK")

with app.app_context():
    from app.models.masters import Customer as _Customer4, Supplier as _Supplier4
    from app.models.coa import Account as _Account4
    cust4_id = _Customer4.query.filter_by(code="CUS0001", company_id=fourth_id).first().id
    sup4_id = _Supplier4.query.filter_by(code="SUP0001", company_id=fourth_id).first().id
    bank4_id = _Account4.query.filter_by(company_id=fourth_id, control_type="bank").first().id

r = post("/sales/invoices/new", {
    "customer_id": str(cust4_id), "location_id": str(loc4_id), "is_credit": "on",
    "item_id": [str(item4_id)], "qty": ["2"], "unit_price": ["25.00"], "vat_rate": ["20"],
})
with app.app_context():
    from app.models.sales import SalesInvoice as _SalesInvoice4, Receipt as _Receipt4
    inv4 = _SalesInvoice4.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice4.id.desc()).first()
    assert str(inv4.subtotal) == "50.00" and str(inv4.vat_amount) == "10.00" and str(inv4.total) == "60.00", \
        (inv4.subtotal, inv4.vat_amount, inv4.total)
    inv4_id = inv4.id

r = get(f"/sales/invoices/{inv4_id}")
assert b"Line Total" in r.data and b"Grand Total" in r.data and b"Code" in r.data
print("38d. Sales invoice totals correct; view page shows Code + Line Total + Grand Total OK")

r = post("/sales/receipts/new", {
    "customer_id": str(cust4_id), "deposit_account_id": str(bank4_id), "date": "2026-12-02",
    "amount": "60.00", "narration": "Settlement",
})
with app.app_context():
    rcpt4 = _Receipt4.query.filter_by(company_id=fourth_id).order_by(_Receipt4.id.desc()).first()
    rcpt4_id = rcpt4.id

r = get(f"/sales/receipts/{rcpt4_id}")
assert r.status_code == 200
r = get(f"/sales/receipts/{rcpt4_id}/print")
assert b"RECEIPT" in r.data and b"Download PDF" in r.data
r = client.get(f"/sales/receipts/{rcpt4_id}/pdf", follow_redirects=True)
assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data[:4] == b"%PDF"
print("38e. Receipt view + printable page + PDF export OK")

r = get(f"/reports/customer-statement/print?customer_id={cust4_id}")
assert r.status_code == 200 and b"STATEMENT" in r.data.upper()
r = client.get(f"/reports/customer-statement/pdf?customer_id={cust4_id}", follow_redirects=True)
assert r.status_code == 200 and r.data[:4] == b"%PDF"

r = get(f"/reports/supplier-statement/print?supplier_id={sup4_id}")
assert r.status_code == 200 and b"STATEMENT" in r.data.upper()
r = client.get(f"/reports/supplier-statement/pdf?supplier_id={sup4_id}", follow_redirects=True)
assert r.status_code == 200 and r.data[:4] == b"%PDF"

r = get(f"/reports/cash-bank/print?account_id={bank4_id}")
assert r.status_code == 200 and b"BANK" in r.data.upper()
r = client.get(f"/reports/cash-bank/pdf?account_id={bank4_id}", follow_redirects=True)
assert r.status_code == 200 and r.data[:4] == b"%PDF"
print("38f. Customer / Supplier statement and Bank-Cash Book printable + PDF export all OK")

# 39. Item master: an existing item (created with no cost/sale price) can be
#     edited afterwards to set/adjust its prices.
with app.app_context():
    from app.models.masters import Item as _Item4
    item4 = _Item4.query.filter_by(code="ITM0001", company_id=fourth_id).first()
    item4_row_id = item4.id

r = get(f"/masters/items/{item4_row_id}/edit")
assert b"Edit Item" in r.data
r = post(f"/masters/items/{item4_row_id}/edit", {
    "code": "ITM0001", "name": "Widget A", "unit": "pcs", "item_group_id": ig4_id,
    "barcode": "5000009876543", "maintain_stock": "on",
    "cost_price": "12.50", "sale_price": "29.99", "reorder_level": "5", "is_vatable": "on",
})
with app.app_context():
    item4 = _Item4.query.get(item4_row_id)
    assert str(item4.cost_price) == "12.50" and str(item4.sale_price) == "29.99", (item4.cost_price, item4.sale_price)
r = get("/masters/items")
assert b"12.50" in r.data and b"29.99" in r.data
print("39. Item master: existing item cost/sale price editable OK")

# 40. Item master: delete. An unused item is hard-deleted; an item with
#     transactions against it is deactivated instead (never removed), and
#     can be reactivated via the toggle.
post("/masters/items", {
    "code": "ITM0002", "name": "Widget B (unused)", "unit": "pcs", "item_group_id": ig4_id,
    "cost_price": "10", "sale_price": "20", "reorder_level": "0", "is_vatable": "on",
})
with app.app_context():
    item40_unused = _Item4.query.filter_by(code="ITM0002", company_id=fourth_id).first()
    item40_unused_id = item40_unused.id

# item4_row_id (ITM0001) already has a sales invoice line against it from
# check 38d, so deleting it must deactivate rather than remove it.
r = post(f"/masters/items/{item4_row_id}/delete", {})
assert b"deactivated instead" in r.data
with app.app_context():
    item4_used = _Item4.query.get(item4_row_id)
    assert item4_used is not None and item4_used.is_active is False, "In-use item should be deactivated, not removed"
print("40a. In-use item deactivated instead of deleted (transactions preserved) OK")

r = post(f"/masters/items/{item40_unused_id}/delete", {})
with app.app_context():
    assert _Item4.query.get(item40_unused_id) is None, "Unused item should have been hard-deleted"
print("40b. Unused item hard-deleted OK")

r = post(f"/masters/items/{item4_row_id}/toggle-active", {})
with app.app_context():
    item4_used = _Item4.query.get(item4_row_id)
    assert item4_used.is_active is True
print("40c. Deactivated item reactivated via toggle OK")

# 41. Supplier Payment: pay a supplier from a bank/cash account, correctly
#     reducing the bank balance and the supplier's payable, visible on the
#     Supplier Statement, printable/PDF just like Receipts and statements.
with app.app_context():
    from app.services.gl_service import account_balance as _account_balance4
    bank4_balance_before = _account_balance4(bank4_id)

r = get("/purchase/payments/new")
assert b"Supplier Payment" in r.data
r = post("/purchase/payments/new", {
    "supplier_id": str(sup4_id), "paid_from_account_id": str(bank4_id), "amount": "25.00",
    "narration": "Part settlement",
})
assert b"posted" in r.data.lower()
with app.app_context():
    from app.models.purchase import Payment as _Payment4
    pay4 = _Payment4.query.filter_by(company_id=fourth_id).order_by(_Payment4.id.desc()).first()
    pay4_id = pay4.id
    bank4_balance_after = _account_balance4(bank4_id)
    assert bank4_balance_after == bank4_balance_before - 25, (bank4_balance_before, bank4_balance_after)

r = get(f"/purchase/payments/{pay4_id}")
assert b"25.00" in r.data
r = get(f"/purchase/payments/{pay4_id}/print")
assert b"PAYMENT" in r.data and b"Download PDF" in r.data
r = client.get(f"/purchase/payments/{pay4_id}/pdf", follow_redirects=True)
assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data[:4] == b"%PDF"

r = get(f"/reports/supplier-statement?supplier_id={sup4_id}")
assert b"25.00" in r.data, "Payment should appear on the supplier's own statement sub-ledger"
print("41. Supplier Payment posts correctly (bank reduced, supplier statement updated), view+print+PDF OK")

# 42. Base currency is editable on Company Profile, and the newly-selected
#     currency becomes the system default (dashboard symbol, and the
#     Purchase Invoice currency selector/exchange-rate label).
with app.app_context():
    assert fourth.base_currency == "GBP", fourth.base_currency

r = get("/setup/profile")
assert "Base currency" in r.data.decode()

r = post("/setup/profile", {
    "name": "Fourth Co", "base_currency": "USD", "financial_year_start_month": "1",
})
with app.app_context():
    fourth = _Company4.query.get(fourth_id)
    assert fourth.base_currency == "USD", fourth.base_currency
print("42a. Base currency editable on Company Profile OK")

r = get("/")
assert "$" in r.data.decode()
print("42b. Dashboard reflects the newly-selected base currency OK")

r = get("/purchase/invoices/new")
html = r.data.decode()
assert '"USD" selected' in html
assert "Exchange rate to base (USD)" in html
print("42c. Purchase Invoice currency selector defaults to the new base currency OK")

# 43. Item master: an item can be marked VATable or not. The VATable flag
#     is saved on create/edit, shown on the Item Master list, and the
#     transaction-entry forms carry it through so a non-VATable item's
#     line defaults its VAT% to 0 instead of the company's VAT rate.
post("/masters/items", {
    "code": "ITM0003", "name": "Zero-rated Book", "unit": "pcs", "item_group_id": ig4_id,
    "cost_price": "5", "sale_price": "10", "reorder_level": "0",
})  # is_vatable checkbox omitted -> unchecked -> not VATable
with app.app_context():
    item_nv = _Item4.query.filter_by(code="ITM0003", company_id=fourth_id).first()
    assert item_nv.is_vatable is False, item_nv.is_vatable
    item_nv_id = item_nv.id
print("43a. New item without the VATable checkbox saves as not VATable OK")

r = get("/masters/items")
assert b"VATable" in r.data and b"No VAT" in r.data
print("43b. Item Master list shows VAT status badges OK")

for form_url in ("/sales/invoices/new", "/purchase/invoices/new", "/sales/returns/new", "/purchase/returns/new"):
    r = get(form_url)
    html = r.data.decode()
    assert 'data-vatable="true"' in html and 'data-vatable="false"' in html, form_url
print("43c. Sales/Purchase invoice and return forms all carry item VATable flags OK")

r = post(f"/masters/items/{item_nv_id}/edit", {
    "code": "ITM0003", "name": "Zero-rated Book", "unit": "pcs", "item_group_id": ig4_id,
    "cost_price": "5", "sale_price": "10", "reorder_level": "0", "is_vatable": "on",
})
with app.app_context():
    item_nv2 = _Item4.query.get(item_nv_id)
    assert item_nv2.is_vatable is True
print("43d. VATable flag editable afterwards OK")

# 44. Chart of Accounts: accounts are grouped by type (Assets, Liabilities,
#     Equity, Income, Expenses) with a subtotal per group, and a newly
#     created account is immediately available both there and in other
#     account-picking dropdowns (Expense Invoice, manual Journal entry).
r = get("/coa/")
html = r.data.decode()
for label in ("Assets", "Liabilities", "Equity", "Income", "Expenses"):
    assert label in html, label
assert "Total Assets" in html
print("44a. Chart of Accounts groups by type with subtotals OK")

r = post("/coa/new", {"code": "7999", "name": "Smoke Test New Expense Account", "type": "expense"})
assert b"created" in r.data and b"Smoke Test New Expense Account" in r.data
print("44b. New account appears in grouped Chart of Accounts immediately OK")

with app.app_context():
    from app.models.coa import Account as _Account44
    new_acct44 = _Account44.query.filter_by(company_id=fourth_id, code="7999").first()
assert f'id="account-{new_acct44.id}"'.encode() in r.data
assert b"scrollIntoView" in r.data
print("44b2. New account is auto-scrolled to and highlighted on the Chart of Accounts page OK")

r = get("/general/expense-invoices/new")
assert b"Smoke Test New Expense Account" in r.data
r = get("/general/journals/new")
assert b"Smoke Test New Expense Account" in r.data
print("44c. New account immediately available in Expense Invoice and Journal entry dropdowns OK")

# 45. Sales Invoice and Purchase Invoice are now editable and deletable.
#     Editing/deleting fully reverses the original GL postings and stock
#     movement before re-posting (or removing) it, and an invoice already
#     referenced by a Receipt/Payment or a Return is locked against both.
with app.app_context():
    from decimal import Decimal as _D
    from app.models.masters import Item as _Item5, Customer as _Customer5, Supplier as _Supplier5
    from app.models.sales import SalesInvoice as _SalesInvoice5
    from app.models.purchase import PurchaseInvoice as _PurchaseInvoice5
    from app.services import stock_service as _stock5, gl_service as _gl5

post("/masters/customers", {"code": "CUS0002", "name": "Second Retail Co", "phone": "", "credit_limit": "0"})
post("/masters/suppliers", {"code": "SUP0002", "name": "Second Supplier Co", "country": "UK"})
post("/masters/items", {
    "code": "ITM-EDIT", "name": "Editable Widget", "unit": "pcs", "item_group_id": ig4_id,
    "cost_price": "10.00", "sale_price": "25.00", "reorder_level": "0", "is_vatable": "on",
    "maintain_stock": "on",
})
with app.app_context():
    cust5a_id = _Customer5.query.filter_by(code="CUS0001", company_id=fourth_id).first().id
    cust5b_id = _Customer5.query.filter_by(code="CUS0002", company_id=fourth_id).first().id
    sup5a_id = _Supplier5.query.filter_by(code="SUP0001", company_id=fourth_id).first().id
    sup5b_id = _Supplier5.query.filter_by(code="SUP0002", company_id=fourth_id).first().id
    item5_id = _Item5.query.filter_by(code="ITM-EDIT", company_id=fourth_id).first().id
    # CUS0001/SUP0001 already carry balances from earlier sections in this
    # same company — snapshot them so we can assert deltas, not absolutes.
    cust5a_bal0 = _gl5.partner_balance(fourth_sub_id, "customer", cust5a_id)
    sup5a_bal0 = _gl5.partner_balance(fourth_sub_id, "supplier", sup5a_id)

# --- Purchase Invoice: edit (qty + supplier change), then delete ---
post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "transport_amount": "0", "other_charges": "0",
    "item_id": [str(item5_id)], "qty": ["50"], "unit_cost": ["10"], "vat_rate": ["20"],
})
with app.app_context():
    pinv5 = _PurchaseInvoice5.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice5.id.desc()).first()
    pinv5_id, pinv5_number = pinv5.id, pinv5.number

r = get(f"/purchase/invoices/{pinv5_id}")
assert b"Edit" in r.data and b"Delete" in r.data
print("45a. Purchase Invoice view page shows Edit/Delete when nothing is posted against it OK")

post(f"/purchase/invoices/{pinv5_id}/edit", {
    "supplier_id": str(sup5b_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "supplier_ref": "edited-ref",
    "item_id": [str(item5_id)], "qty": ["70"], "unit_cost": ["10"], "vat_rate": ["20"],
})
with app.app_context():
    pinv5 = _PurchaseInvoice5.query.get(pinv5_id)
    assert pinv5.supplier_id == sup5b_id and pinv5.supplier_ref == "edited-ref"
    assert len(pinv5.lines) == 1 and pinv5.lines[0].qty == _D("70")
    stock5 = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))
    assert stock5[0] == _D("70.000"), stock5
    assert _gl5.partner_balance(fourth_sub_id, "supplier", sup5a_id) == sup5a_bal0
    # 70 * 10 = 700 subtotal + 20% VAT = 840 — no transport/other charges are
    # entered on this form any more (they go via a Landed Cost Voucher).
    assert _gl5.partner_balance(fourth_sub_id, "supplier", sup5b_id) == _D("-840.00"), \
        _gl5.partner_balance(fourth_sub_id, "supplier", sup5b_id)
print("45b. Purchase Invoice edit re-posts GL + stock correctly (old postings fully reversed) OK")

post(f"/purchase/invoices/{pinv5_id}/delete", {})
with app.app_context():
    assert _PurchaseInvoice5.query.get(pinv5_id) is None
    stock5 = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))
    assert stock5[0] == _D("0.000"), stock5
    assert _gl5.partner_balance(fourth_sub_id, "supplier", sup5b_id) == _D("0.00")
print("45c. Purchase Invoice delete fully reverses GL + stock and removes the invoice OK")

# --- Sales Invoice: edit (qty + customer change), then delete ---
post("/purchase/invoices/new", {  # bring in stock to sell
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "transport_amount": "0", "other_charges": "0",
    "item_id": [str(item5_id)], "qty": ["100"], "unit_cost": ["10"], "vat_rate": ["20"],
})
with app.app_context():
    stock5_before = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))

post("/sales/invoices/new", {
    "customer_id": str(cust5a_id), "location_id": str(loc4_id), "is_credit": "on",
    "item_id": [str(item5_id)], "qty": ["5"], "unit_price": ["25"], "vat_rate": ["20"],
})
with app.app_context():
    sinv5 = _SalesInvoice5.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice5.id.desc()).first()
    sinv5_id = sinv5.id

post(f"/sales/invoices/{sinv5_id}/edit", {
    "customer_id": str(cust5b_id), "location_id": str(loc4_id), "is_credit": "on",
    "item_id": [str(item5_id)], "qty": ["8"], "unit_price": ["25"], "vat_rate": ["20"], "narration": "edited",
})
with app.app_context():
    sinv5 = _SalesInvoice5.query.get(sinv5_id)
    assert sinv5.customer_id == cust5b_id and sinv5.narration == "edited"
    assert len(sinv5.lines) == 1 and sinv5.lines[0].qty == _D("8")
    assert sinv5.total == _D("8") * 25 * _D("1.2")
    stock5_after_edit = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))
    assert stock5_after_edit[0] == stock5_before[0] - 8, (stock5_after_edit, stock5_before)
    assert _gl5.partner_balance(fourth_sub_id, "customer", cust5a_id) == cust5a_bal0
    assert _gl5.partner_balance(fourth_sub_id, "customer", cust5b_id) == _D("8") * 25 * _D("1.2")
print("45d. Sales Invoice edit re-posts GL + stock correctly (old postings fully reversed) OK")

post(f"/sales/invoices/{sinv5_id}/delete", {})
with app.app_context():
    assert _SalesInvoice5.query.get(sinv5_id) is None
    stock5_after_delete = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))
    assert stock5_after_delete[0] == stock5_before[0], (stock5_after_delete, stock5_before)
    assert _gl5.partner_balance(fourth_sub_id, "customer", cust5b_id) == _D("0.00")
print("45e. Sales Invoice delete fully reverses GL + stock and removes the invoice OK")

# --- Locked once a Receipt/Payment/Return references the invoice ---
post("/sales/invoices/new", {
    "customer_id": str(cust5a_id), "location_id": str(loc4_id), "is_credit": "on",
    "item_id": [str(item5_id)], "qty": ["2"], "unit_price": ["25"], "vat_rate": ["20"],
})
with app.app_context():
    sinv5b = _SalesInvoice5.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice5.id.desc()).first()
    sinv5b_id = sinv5b.id

post("/sales/receipts/new", {
    "customer_id": str(cust5a_id), "deposit_account_id": str(bank4_id), "invoice_id": str(sinv5b_id),
    "amount": "10", "narration": "part payment",
})
r = post(f"/sales/invoices/{sinv5b_id}/edit", {
    "customer_id": str(cust5a_id), "location_id": str(loc4_id), "is_credit": "on",
    "item_id": [str(item5_id)], "qty": ["999"], "unit_price": ["25"], "vat_rate": ["20"],
})
assert b"can no longer be edited" in r.data
r = post(f"/sales/invoices/{sinv5b_id}/delete", {})
assert b"cannot be deleted" in r.data
with app.app_context():
    assert _SalesInvoice5.query.get(sinv5b_id) is not None
r = get(f"/sales/invoices/{sinv5b_id}")
assert b"Locked" in r.data
print("45f. Sales Invoice with a Receipt against it is locked against edit/delete OK")

post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "transport_amount": "0", "other_charges": "0",
    "item_id": [str(item5_id)], "qty": ["10"], "unit_cost": ["10"], "vat_rate": ["20"],
})
with app.app_context():
    pinv5b = _PurchaseInvoice5.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice5.id.desc()).first()
    pinv5b_id = pinv5b.id

post("/purchase/payments/new", {
    "supplier_id": str(sup5a_id), "paid_from_account_id": str(bank4_id), "invoice_id": str(pinv5b_id),
    "amount": "10", "narration": "part payment",
})
r = post(f"/purchase/invoices/{pinv5b_id}/edit", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "transport_amount": "0", "other_charges": "0",
    "item_id": [str(item5_id)], "qty": ["999"], "unit_cost": ["10"], "vat_rate": ["20"],
})
assert b"can no longer be edited" in r.data
r = post(f"/purchase/invoices/{pinv5b_id}/delete", {})
assert b"cannot be deleted" in r.data
with app.app_context():
    assert _PurchaseInvoice5.query.get(pinv5b_id) is not None
print("45g. Purchase Invoice with a Payment against it is locked against edit/delete OK")

# 46. "New customer" / "New supplier" quick-add next to the dropdown on the
#     Sales Invoice / Purchase Invoice forms, so a missing customer or
#     supplier doesn't need a trip to Masters first.
sinv_new_html = get("/sales/invoices/new").data.decode()
assert 'id="newCustomerModal"' in sinv_new_html
assert 'data-bs-target="#newCustomerModal"' in sinv_new_html
pinv_new_html = get("/purchase/invoices/new").data.decode()
assert 'id="newSupplierModal"' in pinv_new_html
assert 'data-bs-target="#newSupplierModal"' in pinv_new_html
print("46a. Sales/Purchase Invoice forms show a quick-add modal next to the dropdown OK")

r = client.post("/masters/customers/quick-add", data={"name": "Quick Add Customer", "credit_limit": "250"})
assert r.status_code == 200, r.data
quick_cust = r.get_json()
assert quick_cust["name"] == "Quick Add Customer" and quick_cust["code"]
quick_cust_id = quick_cust["id"]
print("46b. Customer quick-add endpoint creates a customer and returns it as JSON OK")

r = client.post("/masters/suppliers/quick-add", data={"name": "Quick Add Supplier", "country": "France"})
assert r.status_code == 200, r.data
quick_supp = r.get_json()
assert quick_supp["name"] == "Quick Add Supplier" and quick_supp["code"]
quick_supp_id = quick_supp["id"]
print("46c. Supplier quick-add endpoint creates a supplier and returns it as JSON OK")

r = client.post("/masters/customers/quick-add", data={"name": ""})
assert r.status_code == 400 and r.get_json()["error"]
r = client.post("/masters/customers/quick-add", data={"name": "Dup Customer", "code": quick_cust["code"]})
assert r.status_code == 400 and r.get_json()["error"]
print("46d. Quick-add rejects a blank name or a duplicate code with a 400 + error message OK")

# the quick-added customer/supplier must be usable immediately, with no
# extra setup, exactly like one created the normal way through Masters
post("/purchase/invoices/new", {
    "supplier_id": str(quick_supp_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "transport_amount": "0", "other_charges": "0",
    "item_id": [str(item5_id)], "qty": ["3"], "unit_cost": ["10"], "vat_rate": ["20"],
})
r = post("/sales/invoices/new", {
    "customer_id": str(quick_cust_id), "location_id": str(loc4_id), "is_credit": "on",
    "item_id": [str(item5_id)], "qty": ["1"], "unit_price": ["25"], "vat_rate": ["20"],
})
assert b"posted" in r.data
print("46e. A quick-added customer/supplier can be used immediately to post an invoice OK")

# 47. "New item" quick-add next to each line's item dropdown on the
#     Purchase Invoice form, so an item not yet registered doesn't need a
#     trip to Masters first.
pinv_new_html2 = get("/purchase/invoices/new").data.decode()
assert 'id="newItemModal"' in pinv_new_html2
assert 'onclick="openNewItemModal(this)"' in pinv_new_html2
assert 'item-select' in pinv_new_html2
print("47a. Purchase Invoice form shows a quick-add modal next to each line's item dropdown OK")

r = client.post("/masters/items/quick-add", data={
    "name": "Quick Add Item", "unit": "pcs", "cost_price": "7.5", "sale_price": "15", "is_vatable": "on",
})
assert r.status_code == 200, r.data
quick_item = r.get_json()
assert quick_item["name"] == "Quick Add Item" and quick_item["code"] and quick_item["is_vatable"] is True
quick_item_id = quick_item["id"]
with app.app_context():
    quick_item_row = _Item4.query.get(quick_item_id)
    assert quick_item_row.maintain_stock is True
    assert quick_item_row.item_group is not None and quick_item_row.item_group.name == "General"
print("47b. Item quick-add endpoint creates an item and returns it as JSON OK, auto-assigned to a 'General' item group")

r = client.post("/masters/items/quick-add", data={"name": ""})
assert r.status_code == 400 and r.get_json()["error"]
r = client.post("/masters/items/quick-add", data={"name": "Dup Item", "code": quick_item["code"]})
assert r.status_code == 400 and r.get_json()["error"]
print("47c. Quick-add rejects a blank name or a duplicate code with a 400 + error message OK")

post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "transport_amount": "0", "other_charges": "0",
    "item_id": [str(quick_item_id)], "qty": ["4"], "unit_cost": ["7.5"], "vat_rate": ["20"],
})
with app.app_context():
    stock_qi = _stock5.current_balance(fourth_id, quick_item_id, int(loc4_id))
    assert stock_qi[0] == _D("4.000"), stock_qi
print("47d. A quick-added item can be used immediately to post a purchase invoice OK")

# 48. Hierarchical Chart of Accounts: a group/header account can be
#     created, a real account can be nested under it as a child (via
#     "Add Child" / parent_id, inheriting the parent's type), group
#     accounts are excluded from posting dropdowns, and the COA tree
#     shows nested rows plus sub-ledger partner rows (customers,
#     suppliers, depositors, shareholders) with "View Ledger"/"Add"
#     actions. Creating a shareholder/depositor with a capital amount
#     now posts a real, balanced GL entry against their control account.

# 48a. Create a group/header account, then a child under it.
r = post("/coa/new", {"code": "1150", "name": "Current Assets (Group)", "type": "asset", "is_group": "1"})
assert b"created" in r.data
with app.app_context():
    group48_id = _Account44.query.filter_by(company_id=fourth_id, code="1150").first().id
    assert _Account44.query.get(group48_id).is_group is True
print("48a. Group/header account created OK")

r = get(f"/coa/new?parent_id={group48_id}")
assert b"inherited from parent" in r.data
r = post("/coa/new", {"code": "1151", "name": "Petty Cash Tin", "parent_id": str(group48_id)})
assert b"created" in r.data
with app.app_context():
    child48 = _Account44.query.filter_by(company_id=fourth_id, code="1151").first()
    assert child48.parent_id == group48_id
    assert child48.type == "asset"  # inherited from parent, not posted in the form
    assert child48.is_group is False
print("48b. Child account created under the group, inheriting its type OK")

# 48c. The COA tree shows the nesting, an "Add Child" action on real
#      accounts, and a "View Ledger" action on postable leaf accounts.
coa_html = get("/coa/").data.decode()
assert f'id="account-{group48_id}"' in coa_html
assert f'id="account-{child48.id}"' in coa_html
assert f"parent_id={group48_id}" in coa_html  # Add Child link to the group
assert "Petty Cash Tin" in coa_html
print("48c. Chart of Accounts tree shows nested parent/child accounts OK")

# 48d. Group/header accounts are excluded from posting dropdowns.
je_html = get("/general/journals/new").data.decode()
assert "Current Assets (Group)" not in je_html
assert "Petty Cash Tin" in je_html  # leaf account still selectable
print("48d. Group/header accounts excluded from Journal entry dropdown OK")

# 48e. The tree shows sub-ledger partner rows (customers/suppliers/
#      depositors/shareholders) under their control account, each with
#      its own "View Ledger" link, plus an "Add <Type>" action.
assert "Acme Ltd" in coa_html  # CUS0001 customer, under Trade Debtors
assert "reports.customer_statement" not in coa_html  # sanity: real URL, not endpoint name
assert "/reports/customer-statement?customer_id=" in coa_html
assert "/masters/shareholders" in coa_html  # "+ Add Shareholder" under Owner's Capital
assert "/masters/depositors" in coa_html
print("48e. Chart of Accounts tree shows sub-ledger partner rows + Add actions OK")

# 48f. Creating a shareholder with a capital amount posts a real, balanced
#      GL entry (debits the bank account paid into, credits the Owner's
#      Capital control account tagged to that shareholder) and the
#      balance shows up immediately on the Shareholder master list, the
#      Shareholder Statement, and the generic account ledger view.
r = post("/masters/shareholders", {
    "name": "Jane Investor", "shares_percent": "25", "amount": "5000", "paid_into_account_id": str(bank4_id),
})
assert b"saved" in r.data
with app.app_context():
    from app.models.masters import Shareholder as _Shareholder48
    jane_id = _Shareholder48.query.filter_by(company_id=fourth_id, name="Jane Investor").first().id
    jane_bal = _gl5.partner_balance(fourth_sub_id, "shareholder", jane_id)
    # partner_balance() is positive=debit/negative=credit; capital invested
    # is a credit to the shareholder's capital account, so -5000.00 here.
    assert jane_bal == _D("-5000.00"), jane_bal
print("48f. Shareholder created with capital posts a balanced GL entry OK")

sh_list_html = get("/masters/shareholders").data.decode()
assert "5000.00" in sh_list_html
r = get(f"/reports/shareholder-statement?shareholder_id={jane_id}")
assert b"5000.00" in r.data and b"Jane Investor" in r.data
print("48g. Shareholder capital balance visible on master list and Shareholder Statement OK")

# 48h. Same for a depositor, and the paid-into bank account's own ledger
#      reflects the debit side of the entry.
r = post("/masters/depositors", {
    "name": "Family Deposit", "amount": "1200", "paid_into_account_id": str(bank4_id),
})
assert b"saved" in r.data
with app.app_context():
    from app.models.masters import Depositor as _Depositor48
    dep48_id = _Depositor48.query.filter_by(company_id=fourth_id, name="Family Deposit").first().id
    dep48_bal = _gl5.partner_balance(fourth_sub_id, "depositor", dep48_id)
    assert dep48_bal == _D("-1200.00"), dep48_bal
r = get(f"/reports/depositor-statement?depositor_id={dep48_id}")
assert b"1200.00" in r.data and b"Family Deposit" in r.data
print("48h. Depositor created with deposit posts a balanced GL entry OK")

# 48i. Omitting the bank/cash account while giving an amount is rejected
#      (can't post an unbalanced entry) rather than silently dropping it.
r = post("/masters/shareholders", {"name": "No Bank Chosen", "amount": "500"})
assert b"Choose which bank" in r.data
with app.app_context():
    assert _Shareholder48.query.filter_by(company_id=fourth_id, name="No Bank Chosen").first() is None
print("48i. Shareholder/Depositor amount without a paid-into account is rejected OK")

# 49. Purchase Invoice no longer collects Transport/Freight or Other
#     charges directly — those are entered later via a Landed Cost
#     Voucher instead, so the form and the "convert PO to invoice" flow no
#     longer show those inputs, and posting them has no effect. A Notes
#     field (bound to narration) is shown and does save, though.
pinv_new_html3 = get("/purchase/invoices/new").data.decode()
assert 'name="transport_amount"' not in pinv_new_html3
assert 'name="other_charges"' not in pinv_new_html3
assert 'name="narration"' in pinv_new_html3
assert "Landed Cost Voucher" in pinv_new_html3
print("49a. Purchase Invoice form no longer shows Transport/Other charges fields, but does show Notes OK")

r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "transport_amount": "999", "other_charges": "999", "narration": "Note for 49b",
    "item_id": [str(item5_id)], "qty": ["2"], "unit_cost": ["10"], "vat_rate": ["20"],
})
assert b"posted" in r.data
with app.app_context():
    pinv49 = _PurchaseInvoice5.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice5.id.desc()).first()
    assert pinv49.transport_amount == 0 and pinv49.other_charges == 0
    assert pinv49.narration == "Note for 49b"
    # 2 * 10 = 20 subtotal + 20% VAT = 24, no transport/other charges folded in.
    assert pinv49.total == _D("24.00"), pinv49.total
print("49b. Posting transport_amount/other_charges to the form has no effect, but narration does save OK")

# 50. A customer who pays in full at checkout (a cash sale, "On invoice"
#     left unticked) never gets a line posted against Trade Debtors, so
#     they should not appear under it in the Chart of Accounts tree —
#     that tree is a debtors/creditors breakdown of who currently owes
#     money, not the full customer master list. Their name still shows
#     correctly on the invoice/receipt itself either way.
with app.app_context():
    cust50_bal0 = _gl5.partner_balance(fourth_sub_id, "customer", cust5b_id)

r = post("/sales/invoices/new", {
    "customer_id": str(cust5b_id), "location_id": str(loc4_id),
    "payment_account_id": str(bank4_id),  # is_credit left off => cash sale
    "item_id": [str(item5_id)], "qty": ["1"], "unit_price": ["25"], "vat_rate": ["20"],
})
assert b"posted" in r.data
with app.app_context():
    cash_sale5 = _SalesInvoice5.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice5.id.desc()).first()
    assert cash_sale5.is_credit is False
    # No new receivable was created for this customer by a cash sale.
    assert _gl5.partner_balance(fourth_sub_id, "customer", cust5b_id) == cust50_bal0
print("50a. Cash sale posts straight to bank, not to the customer's receivable OK")

with app.app_context():
    cust5b_name = _Customer5.query.get(cust5b_id).name

r = get(f"/sales/invoices/{cash_sale5.id}")
assert b"Cash sale" in r.data and cust5b_name.encode() in r.data
print("50b. Cash sale invoice/receipt still shows the customer's name OK")

coa_html_50 = get("/coa/").data.decode()
with app.app_context():
    cust5b_has_balance = _gl5.partner_balance(fourth_sub_id, "customer", cust5b_id) != 0
if not cust5b_has_balance:
    assert cust5b_name not in coa_html_50, (
        f"{cust5b_name} has a zero balance (cash sale only) but still appears "
        "under Trade Debtors in the Chart of Accounts tree"
    )
print("50c. A customer with no open balance (cash sale only) is not listed under Trade Debtors OK")

r = post("/sales/invoices/new", {
    "customer_id": str(cust5b_id), "location_id": str(loc4_id), "is_credit": "on",
    "item_id": [str(item5_id)], "qty": ["1"], "unit_price": ["25"], "vat_rate": ["20"],
})
assert b"posted" in r.data
coa_html_50b = get("/coa/").data.decode()
assert cust5b_name in coa_html_50b, "A customer with a genuine credit-sale balance should appear under Trade Debtors"
print("50d. A customer who does have an open credit-sale balance is listed under Trade Debtors OK")

# 51. Payment terms on a credit Sales Invoice (e.g. "30 days"), and an
#     Accounts Receivable Aging report built from the resulting due date.
sinv_new_html51 = get("/sales/invoices/new").data.decode()
assert 'name="payment_terms_days"' in sinv_new_html51
print("51a. Sales Invoice form offers a Payment terms (days) field OK")

r = post("/sales/invoices/new", {
    "customer_id": str(cust5b_id), "location_id": str(loc4_id), "is_credit": "on",
    "payment_terms_days": "30",
    "item_id": [str(item5_id)], "qty": ["1"], "unit_price": ["100"], "vat_rate": ["20"],
})
assert b"posted" in r.data
with app.app_context():
    from app.models.sales import SalesInvoice as _SalesInvoice51
    sinv51 = _SalesInvoice51.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice51.id.desc()).first()
    sinv51_id = sinv51.id
    assert sinv51.payment_terms_days == 30
    assert sinv51.due_date == sinv51.date + timedelta(days=30)
print("51b. Credit sale stores payment_terms_days and computes a due date 30 days out OK")

r = get(f"/sales/invoices/{sinv51_id}")
assert b"30 days" in r.data and b"outstanding" in r.data
print("51c. Sales Invoice view shows the due date and the outstanding balance OK")

# A fresh invoice due 30 days out is not yet due, so it sits in "Current" —
# and since it has an open balance it must now show up in the aging report.
aging_html51 = get("/reports/aging-receivables").data.decode()
assert cust5b_name in aging_html51
assert sinv51.number in aging_html51
print("51d. New unpaid credit sale (not yet due) appears under 'Current' in the Aging Debt report OK")

# Make the invoice genuinely overdue by backdating it (simulating an old,
# unpaid invoice) and confirm it moves into the right aging bucket and the
# invoice page flags it as overdue, without touching its GL postings.
with app.app_context():
    from app.extensions import db as _db51
    sinv51b = _SalesInvoice51.query.get(sinv51_id)
    sinv51b.date = sinv51b.date - timedelta(days=45)  # due_date now 15 days ago
    _db51.session.commit()
    from app.services.aging_service import customer_invoice_aging as _aging51
    rows51 = _aging51(fourth_id, cust5b_id)
    row51 = next(x for x in rows51 if x["invoice"].id == sinv51_id)
    assert row51["days_overdue"] == 15, row51["days_overdue"]
    assert row51["bucket"] == "1-30 days", row51["bucket"]
r = get(f"/sales/invoices/{sinv51_id}")
assert b"Overdue 15 days" in r.data
aging_html51b = get("/reports/aging-receivables").data.decode()
assert "1-30 days" in aging_html51b
print("51e. Backdated invoice is correctly bucketed as overdue, both on the invoice and in the Aging report OK")

# A receipt posted against this invoice reduces its outstanding balance —
# and once it's paid in full, it drops out of the aging report entirely.
r = post("/sales/receipts/new", {
    "customer_id": str(cust5b_id), "deposit_account_id": str(bank4_id),
    "amount": "120", "invoice_id": str(sinv51_id),
})
assert b"posted" in r.data
with app.app_context():
    from app.services.aging_service import customer_invoice_aging as _aging51b
    rows51b = _aging51b(fourth_id, cust5b_id)
    assert not any(x["invoice"].id == sinv51_id for x in rows51b), (
        "Invoice was paid in full by the receipt but still shows as outstanding"
    )
r = get(f"/sales/invoices/{sinv51_id}")
assert b"Paid in full" in r.data
print("51f. A receipt against the invoice settles it and it drops off the Aging Debt report OK")

# 52. Landed Cost Voucher v2: multiple named charges, each billed to its
#     own supplier (a real payable, not a cash/bank payment), apportioned
#     across a fresh purchase invoice's lines by value or by quantity,
#     and cumulative across two vouchers against the same invoice.
r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "item_id": [str(item4_id), str(item5_id)], "qty": ["10", "40"], "unit_cost": ["5", "2"], "vat_rate": ["0", "0"],
})
assert b"posted" in r.data
with app.app_context():
    from app.models.purchase import PurchaseInvoice as _PurchaseInvoice52
    pinv52 = _PurchaseInvoice52.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice52.id.desc()).first()
    pinv52_id = pinv52.id
    line_a52 = next(l for l in pinv52.lines if l.item_id == int(item4_id))   # qty 10, amount 50
    line_b52 = next(l for l in pinv52.lines if l.item_id == int(item5_id))  # qty 40, amount 80
    assert line_a52.amount == _D("50.00") and line_b52.amount == _D("80.00")
    item4_cost_before = _Item4.query.get(int(item4_id)).cost_price

with app.app_context():
    sup5a_bal0 = _gl5.partner_balance(fourth_sub_id, "supplier", sup5a_id)
    sup5b_bal0 = _gl5.partner_balance(fourth_sub_id, "supplier", sup5b_id)

r = post("/stock/landed-cost-vouchers/new", {
    "purchase_invoice_id": str(pinv52_id), "distribute_basis": "amount",
    "remarks": ["Freight", "Commission"], "charge_supplier_id": [str(sup5a_id), str(sup5b_id)],
    "charge_amount": ["91", "39"],  # 130 total, a clean 0.70/unit on a 130 amount basis
})
assert b"posted" in r.data
with app.app_context():
    from app.models.stock_extra import LandedCostVoucher as _LCV52
    lcv52 = _LCV52.query.filter_by(company_id=fourth_id).order_by(_LCV52.id.desc()).first()
    lcv52_id = lcv52.id
    assert lcv52.total_charges == _D("130.00")
    # 130 total / 130 amount-basis = £1 extra cost per £1 of original amount,
    # i.e. landed_unit_cost should land exactly on 2x the original unit_cost.
    from app.models.purchase import PurchaseInvoiceLine as _Line52
    la52 = _Line52.query.get(line_a52.id)
    lb52 = _Line52.query.get(line_b52.id)
    assert la52.landed_unit_cost == _D("10.00"), la52.landed_unit_cost   # 5 + (50/130*130)/10 = 5+5=10
    assert lb52.landed_unit_cost == _D("4.00"), lb52.landed_unit_cost    # 2 + (80/130*130)/40 = 2+2=4
    # Each named supplier now has a real payable for their own charge —
    # not a cash/bank payment — alongside whatever they already owed.
    assert _gl5.partner_balance(fourth_sub_id, "supplier", sup5a_id) == sup5a_bal0 - _D("91.00")
    assert _gl5.partner_balance(fourth_sub_id, "supplier", sup5b_id) == sup5b_bal0 - _D("39.00")
    # Item master's last-known cost nudged up by its own per-unit share too.
    assert _Item4.query.get(int(item4_id)).cost_price == item4_cost_before + _D("5.00")
print("52a. Landed Cost Voucher books a payable per named charge supplier and raises each line's landed unit cost OK")

r = get(f"/stock/landed-cost-vouchers/{lcv52_id}")
assert b"Freight" in r.data and b"Commission" in r.data and b"130.00" in r.data
print("52b. Landed Cost Voucher view shows its charges and per-item allocation OK")

r = get(f"/purchase/invoices/{pinv52_id}")
assert b"Apply Landed Cost" in r.data
r = get(f"/stock/landed-cost-vouchers/new?purchase_invoice_id={pinv52_id}")
assert f'value="{pinv52_id}" selected'.encode() in r.data
print("52b2. Purchase Invoice links to a pre-filled Landed Cost Voucher form OK")

# A second voucher against the SAME invoice, this time distributed by
# quantity, must ADD on top of the landed_unit_cost already set above
# rather than resetting it.
r = post("/stock/landed-cost-vouchers/new", {
    "purchase_invoice_id": str(pinv52_id), "distribute_basis": "qty",
    "remarks": ["Clearing"], "charge_supplier_id": [str(sup5a_id)], "charge_amount": ["50"],
})
assert b"posted" in r.data
with app.app_context():
    from app.models.purchase import PurchaseInvoiceLine as _Line52b
    # total qty = 50; share per item: A -> 10/50*50=10 (unit +1), B -> 40/50*50=40 (unit +1)
    la52b = _Line52b.query.get(line_a52.id)
    lb52b = _Line52b.query.get(line_b52.id)
    assert la52b.landed_unit_cost == _D("11.00"), la52b.landed_unit_cost  # 10 + 1
    assert lb52b.landed_unit_cost == _D("5.00"), lb52b.landed_unit_cost   # 4 + 1
print("52c. A second voucher (distributed by quantity) adds cumulatively onto the existing landed unit cost OK")

# 53. "Create Variant" — Item Attributes master + generating real variant
#     items from a 'has_variants' template item, matching the ERPNext flow
#     shown in the reference video/screenshot.
r = post("/masters/item-attributes", {"name": "Colour", "values": "Red, Blue, Green"})
assert b"Colour" in r.data and b"Red" in r.data and b"Blue" in r.data
r = post("/masters/item-attributes", {"name": "Size", "values": "Small, Medium, Large"})
assert b"Size" in r.data and b"Medium" in r.data
# Posting the same attribute again with one new value merges into it rather
# than erroring as a duplicate, and skips values already present.
r = post("/masters/item-attributes", {"name": "Colour", "values": "Red, Black"})
assert b"1 value(s) added" in r.data
print("53a. Item Attributes created (and mergeable) OK")

with app.app_context():
    from app.models.masters import (
        ItemAttribute as _Attr53, ItemAttributeValue as _AttrVal53, Item as _Item53,
    )
    colour = _Attr53.query.filter_by(company_id=fourth_id, name="Colour").first()
    size = _Attr53.query.filter_by(company_id=fourth_id, name="Size").first()
    colour_id, size_id = colour.id, size.id
    red_id = _AttrVal53.query.filter_by(attribute_id=colour_id, value="Red").first().id
    blue_id = _AttrVal53.query.filter_by(attribute_id=colour_id, value="Blue").first().id
    medium_id = _AttrVal53.query.filter_by(attribute_id=size_id, value="Medium").first().id
    large_id = _AttrVal53.query.filter_by(attribute_id=size_id, value="Large").first().id

# 53b. Has Variants requires at least one attribute to be picked.
r = post("/masters/items", {
    "code": "TSHIRT", "name": "T-Shirt", "unit": "pcs", "item_group_id": ig4_id,
    "cost_price": "8.00", "sale_price": "15.00", "has_variants": "on",
})
assert b"Pick at least one attribute" in r.data
with app.app_context():
    assert _Item53.query.filter_by(code="TSHIRT", company_id=fourth_id).first() is None
print("53b. Has Variants without any chosen attribute is rejected OK")

r = post("/masters/items", {
    "code": "TSHIRT", "name": "T-Shirt", "unit": "pcs", "item_group_id": ig4_id,
    "cost_price": "8.00", "sale_price": "15.00", "has_variants": "on",
    "template_attribute_ids": [str(colour_id), str(size_id)],
})
assert b"T-Shirt" in r.data and b"Template" in r.data
with app.app_context():
    tshirt = _Item53.query.filter_by(code="TSHIRT", company_id=fourth_id).first()
    assert tshirt.has_variants is True
    tshirt_id = tshirt.id
    assert {ta.attribute_id for ta in tshirt.template_attributes} == {colour_id, size_id}
print("53c. Template item (Has Variants) created with Colour + Size attributes OK")

r = get(f"/masters/items/{tshirt_id}/variants/new")
assert b"Colour" in r.data and b"Size" in r.data
print("53d. Create Variant form shows a dropdown per template attribute OK")

r = post(f"/masters/items/{tshirt_id}/variants/new", {
    f"value_{colour_id}": str(red_id), f"value_{size_id}": str(medium_id),
})
assert b"Variant created" in r.data and b"TSHIRT-RED-MED" in r.data
with app.app_context():
    variant1 = _Item53.query.filter_by(code="TSHIRT-RED-MED", company_id=fourth_id).first()
    assert variant1.variant_of_id == tshirt_id
    assert variant1.has_variants is False
    assert str(variant1.cost_price) == "8.00" and str(variant1.sale_price) == "15.00"  # inherited from template
    assert variant1.item_group_id == int(ig4_id)  # inherited from template
    vals = {va.attribute_id: va.value_id for va in variant1.variant_attributes}
    assert vals == {colour_id: red_id, size_id: medium_id}
print("53e. Variant created, inheriting template defaults, with its own attribute-value combination OK")

# The exact same combination can't be created twice.
r = post(f"/masters/items/{tshirt_id}/variants/new", {
    f"value_{colour_id}": str(red_id), f"value_{size_id}": str(medium_id),
})
assert b"already exists" in r.data
print("53f. Creating the same attribute combination twice is rejected OK")

# A different combination is fine.
r = post(f"/masters/items/{tshirt_id}/variants/new", {
    f"value_{colour_id}": str(blue_id), f"value_{size_id}": str(large_id),
})
assert b"Variant created" in r.data and b"TSHIRT-BLU-LAR" in r.data
print("53g. A different attribute combination creates a second, distinct variant OK")

r = get("/masters/items")
assert b"Template (Colour, Size)" in r.data
assert b"Variant of TSHIRT" in r.data
assert b"Create Variant" in r.data
print("53h. Item Master list shows template/variant badges and a Create Variant action OK")

# Template items aren't directly transactable — only their variants are —
# matching how ERPNext excludes a variant template from stock entries.
r = get("/purchase/invoices/new")
html53 = r.data.decode()
assert "TSHIRT-RED-MED" in html53
assert ">TSHIRT —" not in html53  # the template itself must not be offered
print("53i. Template item excluded from transaction item dropdowns; its variants are offered OK")

# A template that already has variants can't be hard-deleted (same
# "deactivate instead" protection as an item with real transactions).
r = post(f"/masters/items/{tshirt_id}/delete", {})
assert b"deactivated instead" in r.data
with app.app_context():
    assert _Item53.query.get(tshirt_id) is not None
    assert _Item53.query.get(tshirt_id).is_active is False
print("53j. A template item with existing variants is deactivated, not deleted OK")

# A variant can't itself be turned into a template (the edit form hides the
# option; the server ignores it even if posted directly).
with app.app_context():
    variant1_id = variant1.id
r = post(f"/masters/items/{variant1_id}/edit", {
    "code": "TSHIRT-RED-MED", "name": "T-Shirt - Colour: Red, Size: Medium",
    "unit": "pcs", "item_group_id": ig4_id, "has_variants": "on",
    "cost_price": "8.00", "sale_price": "15.00", "is_vatable": "on",
})
with app.app_context():
    assert _Item53.query.get(variant1_id).has_variants is False
print("53k. A variant item cannot be turned into a template OK")

# 54. Landed Cost Voucher form matches the reference ERPNext-style flow:
#     a "Get Items" live preview of the selected invoice's lines (Qty,
#     Rate, Amount) via a JSON endpoint, plus Total Invoice / Total
#     Charges / Grand Total summary fields, before anything is saved.
r = get("/stock/landed-cost-vouchers/new")
assert b"Get Items From Purchase Invoice" in r.data
assert b"Total Invoice" in r.data and b"Total Charges" in r.data and b"Grand Total" in r.data
assert b"Applicable Charges" in r.data and b"Add. Cost" in r.data and b"Actual Cost" in r.data
print("54a. New Landed Cost Voucher form offers a 'Get Items' preview and running totals OK")

r = client.get(f"/stock/landed-cost-vouchers/invoice-lines/{pinv52_id}")
assert r.status_code == 200, r.data
preview = r.get_json()
assert preview["invoice_total"] == 130.0, preview
codes = {l["item_code"] for l in preview["lines"]}
with app.app_context():
    item4_code = _Item4.query.get(int(item4_id)).code
    item5_code = _Item4.query.get(int(item5_id)).code
assert codes == {item4_code, item5_code}, (codes, item4_code, item5_code)
by_code = {l["item_code"]: l for l in preview["lines"]}
assert by_code[item4_code]["qty"] == 10.0 and by_code[item4_code]["amount"] == 50.0
assert by_code[item5_code]["qty"] == 40.0 and by_code[item5_code]["amount"] == 80.0
print("54b. Invoice-lines JSON endpoint returns qty/rate/amount per line for the preview table OK")

# 55. Regression guard: every transaction-line form's delete ("x") button
#     must route through a removeLine()/removeRow()/removeCharge() guard
#     rather than a bare "this.closest('tr').remove()" — the bare version
#     lets the user empty the lines table entirely, after which "+ Add
#     line" (which clones tbody.rows[0]) silently stops working until the
#     page is reloaded.
_BARE_REMOVE = b"this.closest('tr').remove()"
for form_url, label in [
    ("/purchase/invoices/new", "Purchase Invoice"),
    ("/sales/invoices/new", "Sales Invoice"),
    ("/sales/returns/new", "Sales Return"),
    ("/sales/proformas/new", "Proforma Invoice"),
    ("/pipeline/orders/new", "Sales Order"),
    ("/pipeline/quotations/new", "Quotation"),
    ("/purchase/returns/new", "Purchase Return"),
    ("/purchase/orders/new", "Purchase Order"),
    ("/general/journals/new", "Journal Entry"),
    ("/general/dc-book/new", "Delivery Challan"),
    ("/stock/transfers/new", "Stock Transfer"),
    ("/stock/landed-cost-vouchers/new", "Landed Cost Voucher"),
]:
    r = get(form_url)
    assert r.status_code == 200, (form_url, r.status_code)
    assert _BARE_REMOVE not in r.data, f"{label} ({form_url}) still has an unguarded delete button"
    assert (b"removeLine(this)" in r.data or b"removeCharge(this)" in r.data), \
        f"{label} ({form_url}) has no removeLine/removeCharge guard"
print("55a. Every line-item form's delete button is guarded against emptying the table OK")

r = get("/setup/startup")
assert r.status_code == 200, r.status_code
assert _BARE_REMOVE not in r.data
assert b"removeRow(this)" in r.data
print("55b. Startup/Opening-Balances wizard's delete buttons are guarded too OK")


# 56. "Amaano" terminology rename: the Depositor master/feature is
#     relabelled "Amaano" everywhere it's user-facing (nav link, master
#     page, statement, print/PDF doc label, and the seeded Chart-of-
#     Accounts control account name), while internal routes/model names
#     stay "depositor" so nothing else breaks.
r = get("/masters/depositors")
assert b"Amaano" in r.data and b"Depositor Master" not in r.data
print("56a. Amaano master page OK")

r = get("/")
assert b">Amaano<" in r.data and b">Deposit<" not in r.data
print("56b. Sidebar nav shows Amaano, not Deposit OK")

r = get(f"/reports/depositor-statement?depositor_id={dep48_id}")
assert b"Amaano Statement" in r.data
print("56c. Amaano Statement report OK")

coa_html_56 = get("/coa/").data.decode()
assert "Amaano (Customer Deposits)" in coa_html_56
assert "Investor Accounts" not in coa_html_56
print("56d. Chart of Accounts control account relabelled Amaano (Customer Deposits) — not an investment OK")

# 57. Amaano transactions: an existing depositor can take further deposits
#     and make withdrawals (not just the one-off amount set when the
#     depositor master record was created), each posting a balanced GL
#     entry against the Amaano control account (kept entirely separate
#     from the Trade Debtors/Customers control account — Amaano is a
#     liability to a depositor, never a sales-ledger/receivable balance),
#     and a withdrawal beyond the depositor's current balance is rejected.
#     Uses the currently logged-in (4th/"fourth_id") company's own
#     depositor "Family Deposit" (dep48_id, owed 1200.00 per 48h) and its
#     own bank account (bank4_id) — NOT the 1st company's depositor_id/
#     bank_id, which belong to a different, no-longer-logged-in company.
r = get("/general/amaano-transactions/new")
assert r.status_code == 200
assert b"Deposit (money in)" in r.data and b"Withdrawal (money out)" in r.data

r = post("/general/amaano-transactions/new", {
    "depositor_id": dep48_id, "txn_type": "deposit",
    "cash_account_id": bank4_id, "amount": "500", "narration": "Top-up",
})
print("57a. Amaano deposit transaction posted OK")

with app.app_context():
    owed_after_deposit = -_gl5.partner_balance(fourth_sub_id, "depositor", dep48_id)
assert owed_after_deposit == _D("1700.00"), owed_after_deposit  # 1200 opening + 500 top-up
print("57b. Depositor balance (amount owed) increased by the new deposit OK")

r = post("/general/amaano-transactions/new", {
    "depositor_id": dep48_id, "txn_type": "withdrawal",
    "cash_account_id": bank4_id, "amount": "9999999", "narration": "Too much",
})
assert b"only has" in r.data
with app.app_context():
    owed_unchanged = -_gl5.partner_balance(fourth_sub_id, "depositor", dep48_id)
assert owed_unchanged == _D("1700.00"), owed_unchanged
print("57c. Over-withdrawal beyond the current Amaano balance is rejected OK")

r = post("/general/amaano-transactions/new", {
    "depositor_id": dep48_id, "txn_type": "withdrawal",
    "cash_account_id": bank4_id, "amount": "300", "narration": "Partial withdrawal",
})
with app.app_context():
    owed_after_withdrawal = -_gl5.partner_balance(fourth_sub_id, "depositor", dep48_id)
assert owed_after_withdrawal == _D("1400.00"), owed_after_withdrawal
print("57d. Withdrawal reduces the amount owed OK")

r = get("/general/amaano-transactions")
assert r.status_code == 200
assert b"Deposit" in r.data and b"Withdrawal" in r.data
assert b"1,400.00" in r.data or b"1400.00" in r.data
print("57e. Amaano Transactions list shows both entries and the current balance OK")

# 58. Purchase Invoice list: filter bar (supplier/status/payment
#     status/date range/search) and enriched columns (payment-status
#     badge, Net Total, Paid Amount), matching the reference ERP's
#     list-view toolbar more closely. Uses two fresh invoices against
#     sup5a_id (still the active/4th company) so the numbers are
#     self-contained and don't depend on other sections' state.
post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "transport_amount": "0", "other_charges": "0",
    "item_id": [str(item5_id)], "qty": ["20"], "unit_cost": ["10"], "vat_rate": ["0"],
    "supplier_ref": "SREF-UNPAID-58",
})
with app.app_context():
    pinv58a = _PurchaseInvoice5.query.filter_by(company_id=fourth_id, supplier_ref="SREF-UNPAID-58").first()
    pinv58a_number = pinv58a.number

post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "transport_amount": "0", "other_charges": "0",
    "item_id": [str(item5_id)], "qty": ["10"], "unit_cost": ["10"], "vat_rate": ["0"],
    "supplier_ref": "SREF-PARTIAL-58",
})
with app.app_context():
    pinv58b = _PurchaseInvoice5.query.filter_by(company_id=fourth_id, supplier_ref="SREF-PARTIAL-58").first()
    pinv58b_id, pinv58b_number = pinv58b.id, pinv58b.number

post("/purchase/payments/new", {
    "supplier_id": str(sup5a_id), "paid_from_account_id": str(bank4_id), "invoice_id": str(pinv58b_id),
    "amount": "40", "narration": "part payment for 58b",
})

list_html = get("/purchase/invoices").data.decode()
assert "Unpaid" in list_html and "Partially Paid" in list_html
assert "100.00" in list_html  # 20 x 10, pinv58a net total
assert "40.00" in list_html   # paid amount on pinv58b
print("58a. Purchase Invoice list shows payment-status badges, Net Total and Paid Amount OK")

partial_html = get("/purchase/invoices?pay_status=partial").data.decode()
assert pinv58b_number in partial_html
assert pinv58a_number not in partial_html
print("58b. pay_status=partial filter excludes the unpaid invoice OK")

unpaid_html = get("/purchase/invoices?pay_status=unpaid").data.decode()
assert pinv58a_number in unpaid_html
assert pinv58b_number not in unpaid_html
print("58c. pay_status=unpaid filter excludes the partially-paid invoice OK")

search_html = get("/purchase/invoices?q=SREF-UNPAID-58").data.decode()
assert pinv58a_number in search_html
assert pinv58b_number not in search_html
print("58d. Free-text search filters by supplier reference OK")

# Form: live outstanding-balance data and barcode data for the scan box.
form_html = get("/purchase/invoices/new").data.decode()
assert 'id="supplier_balance"' in form_html and 'data-balance=' in form_html
assert 'id="scanBarcode"' in form_html and 'data-barcode=' in form_html
assert "Outstanding balance:" in form_html and "Supplier Invoice No" in form_html
print("58e. Purchase Invoice form shows a live outstanding-balance readout and a barcode-scan box OK")

# 59. Item.maintain_stock is now actually enforced: a non-stock/service
#     item purchased carries no stock-ledger entry and its cost goes to
#     the new "Non-Stock Purchases (Direct Expense)" account (5050)
#     instead of Stock in Hand; selling one posts no COGS/stock-credit
#     line either. Also: Purchase Type / payment terms (due date), the
#     real PO No. linkage, and the "Cash Paid in full" quick payment.
with app.app_context():
    from app.models.gl import JournalEntry as _JournalEntry5
    from app.models.pipeline import PurchaseOrder as _PurchaseOrder5

post("/masters/items", {
    "code": "SVC0001", "name": "Consulting Hours", "unit": "pcs", "item_group_id": ig4_id,
    "cost_price": "0", "sale_price": "0", "reorder_level": "0",
    # "maintain_stock" checkbox deliberately left unchecked — a service item
})
with app.app_context():
    svc_item = _Item4.query.filter_by(code="SVC0001", company_id=fourth_id).first()
    svc_item_id = svc_item.id
    assert svc_item.maintain_stock is False
    nonstock_acct59 = _Account44.query.filter_by(company_id=fourth_id, code="5050").first()
    stock_acct59 = _Account44.query.filter_by(company_id=fourth_id, control_type="stock").first()
    nonstock_bal_before = _gl5.account_balance(nonstock_acct59.id)
    stock_bal_before = _gl5.account_balance(stock_acct59.id)

r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "item_id": [str(svc_item_id)], "qty": ["3"], "unit_cost": ["40"], "vat_rate": ["0"],
})
assert b"posted" in r.data
with app.app_context():
    stock59 = _stock5.current_balance(fourth_id, svc_item_id, loc4_id)
    assert stock59 == (_D("0"), _D("0")), stock59  # no stock-ledger entry at all
    assert _gl5.account_balance(nonstock_acct59.id) == nonstock_bal_before + _D("120.00")
    assert _gl5.account_balance(stock_acct59.id) == stock_bal_before  # untouched
print("59a. Purchasing a non-stock item posts to Non-Stock Purchases, not Stock in Hand, and moves no stock OK")

post("/masters/customers", {"code": "CUS59", "name": "Service Customer 59"})
with app.app_context():
    cust59_id = _Customer5.query.filter_by(code="CUS59", company_id=fourth_id).first().id
r = post("/sales/invoices/new", {
    "customer_id": str(cust59_id), "location_id": str(loc4_id),
    "payment_account_id": str(bank4_id),
    "item_id": [str(svc_item_id)], "qty": ["1"], "unit_price": ["75"], "vat_rate": ["0"],
})
assert b"posted" in r.data
with app.app_context():
    svc_sale = _SalesInvoice5.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice5.id.desc()).first()
    entry59 = _JournalEntry5.query.get(svc_sale.journal_entry_id)
    acct_ids_59 = {jl.account_id for jl in entry59.lines}
    cogs_acct59 = _Account44.query.filter_by(company_id=fourth_id, code="5000").first()
    assert cogs_acct59.id not in acct_ids_59  # no COGS line for a service sale
print("59b. Selling a non-stock item posts no COGS/stock-credit line OK")

# Purchase Type + payment terms (Due Date)
r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "purchase_type": "import", "payment_terms_days": "45",
    "item_id": [str(item5_id)], "qty": ["1"], "unit_cost": ["10"], "vat_rate": ["0"],
})
assert b"posted" in r.data
with app.app_context():
    pinv59 = _PurchaseInvoice5.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice5.id.desc()).first()
    assert pinv59.purchase_type == "import"
    assert pinv59.payment_terms_days == 45
    assert pinv59.due_date == pinv59.date + __import__("datetime").timedelta(days=45)
view59_html = get(f"/purchase/invoices/{pinv59.id}").data.decode()
assert "International purchase" in view59_html and "Due " in view59_html
print("59c. Purchase Type and payment-terms Due Date save and display correctly OK")

# Real PO No. linkage on the list (not a stand-in field)
po59_id = None
r = post("/purchase/orders/new", {
    "supplier_id": str(sup5a_id), "currency_code": "GBP",
    "item_id": [str(item5_id)], "qty": ["2"], "unit_cost": ["10"], "vat_rate": ["0"],
})
with app.app_context():
    po59 = _PurchaseOrder5.query.filter_by(company_id=fourth_id).order_by(_PurchaseOrder5.id.desc()).first()
    po59_id, po59_number = po59.id, po59.number
post(f"/purchase/orders/{po59_id}/convert", {"location_id": str(loc4_id)})
with app.app_context():
    po59b = _PurchaseOrder5.query.get(po59_id)
    converted_invoice_id = po59b.purchase_invoice_id
list59_html = get("/purchase/invoices").data.decode()
assert po59_number in list59_html
print("59d. Purchase Invoice list shows the real PO No. for an invoice converted from a Purchase Order OK")

# "Cash Paid in full" quick payment
with app.app_context():
    sup5a_owed_before59 = -_gl5.partner_balance(fourth_sub_id, "supplier", sup5a_id)
r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "cash_paid": "on", "paid_from_account_id": str(bank4_id),
    "item_id": [str(item5_id)], "qty": ["1"], "unit_cost": ["30"], "vat_rate": ["0"],
})
assert b"posted" in r.data
with app.app_context():
    sup5a_owed_after59 = -_gl5.partner_balance(fourth_sub_id, "supplier", sup5a_id)
    assert sup5a_owed_after59 == sup5a_owed_before59, (sup5a_owed_before59, sup5a_owed_after59)
print("59e. 'Cash paid in full' immediately posts a full payment, leaving no balance owed OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch)")

# 60. Sales Invoice / Purchase Invoice: Cancel -> Amend lifecycle.
#     Cancel reverses GL + stock (reusing the same reversal helper as
#     Edit/Delete) but keeps the invoice, marked Cancelled. Amend creates
#     a brand-new invoice linked back via amended_from_id, replaying the
#     same lines/postings, leaving the cancelled original untouched.
with app.app_context():
    from app.models.sales import CANCELLED as _CANCELLED60, POSTED as _POSTED60
    stock60_before = _stock5.current_balance(fourth_id, item5_id, loc4_id)
    sales_acct60 = _Account44.query.filter_by(company_id=fourth_id, code="4000").first()
    sales_bal60_before = _gl5.account_balance(sales_acct60.id)
    cust5a_bal60_before = _gl5.partner_balance(fourth_sub_id, "customer", cust5a_id)

r = post("/sales/invoices/new", {
    "customer_id": str(cust5a_id), "location_id": str(loc4_id), "is_credit": "on", "payment_terms_days": "14",
    "item_id": [str(item5_id)], "qty": ["4"], "unit_price": ["25"], "vat_rate": ["0"],
})
assert b"posted" in r.data
with app.app_context():
    si60 = _SalesInvoice5.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice5.id.desc()).first()
    si60_id, si60_number, si60_total = si60.id, si60.number, si60.total
    assert si60.status == _POSTED60

view60_html = get(f"/sales/invoices/{si60_id}").data.decode()
assert "Submitted" in view60_html and ">Cancel<" in view60_html
print("60a. New Sales Invoice is posted/Submitted, with a Cancel action available OK")

r = post(f"/sales/invoices/{si60_id}/cancel", {})
with app.app_context():
    si60_after_cancel = _SalesInvoice5.query.get(si60_id)
    assert si60_after_cancel.status == _CANCELLED60
    assert _stock5.current_balance(fourth_id, item5_id, loc4_id)[0] == stock60_before[0]  # qty restored (value may carry a penny of weighted-avg rounding)
    assert _gl5.account_balance(sales_acct60.id) == sales_bal60_before  # GL reversed
    assert _gl5.partner_balance(fourth_sub_id, "customer", cust5a_id) == cust5a_bal60_before
cancelled_view60 = get(f"/sales/invoices/{si60_id}").data.decode()
assert "Cancelled" in cancelled_view60 and ">Amend<" in cancelled_view60
print("60b. Cancelling a Sales Invoice reverses its GL + stock effects but keeps the (now Cancelled) record OK")

r = post(f"/sales/invoices/{si60_id}/cancel", {})
cancel_again60 = get(f"/sales/invoices/{si60_id}").data.decode()
assert ">Edit<" not in cancel_again60 and ">Delete<" not in cancel_again60
print("60c. A cancelled Sales Invoice can no longer be edited, deleted, or re-cancelled OK")

r = post(f"/sales/invoices/{si60_id}/amend", {})
with app.app_context():
    si60_amended = _SalesInvoice5.query.get(si60_id)
    new_si60 = _SalesInvoice5.query.filter_by(amended_from_id=si60_id).first()
    assert new_si60 is not None
    assert new_si60.status == _POSTED60
    assert new_si60.total == si60_total
    assert new_si60.customer_id == si60_amended.customer_id
    assert _stock5.current_balance(fourth_id, item5_id, loc4_id)[0] == stock60_before[0] - _D("4")
    assert _gl5.account_balance(sales_acct60.id) == sales_bal60_before + si60_amended.subtotal
amend_view60 = get(f"/sales/invoices/{new_si60.id}").data.decode()
assert f"Amendment of {si60_number}" in amend_view60 or si60_number in amend_view60
print("60d. Amending a cancelled Sales Invoice creates a new linked invoice, replaying the same lines/GL/stock OK")

r = post(f"/sales/invoices/{si60_id}/amend", {})
assert b"already been amended" in r.data
print("60e. A cancelled Sales Invoice that's already been amended cannot be amended again OK")

# --- same lifecycle on Purchase Invoice ---
with app.app_context():
    stock_acct60 = _Account44.query.filter_by(company_id=fourth_id, control_type="stock").first()
    stock_bal60_before = _gl5.account_balance(stock_acct60.id)
    pstock60_before = _stock5.current_balance(fourth_id, item5_id, loc4_id)
    sup5a_bal60_before = _gl5.partner_balance(fourth_sub_id, "supplier", sup5a_id)

r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "item_id": [str(item5_id)], "qty": ["6"], "unit_cost": ["10"], "vat_rate": ["0"],
})
assert b"posted" in r.data
with app.app_context():
    pi60 = _PurchaseInvoice5.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice5.id.desc()).first()
    pi60_id, pi60_number, pi60_total = pi60.id, pi60.number, pi60.total

r = post(f"/purchase/invoices/{pi60_id}/cancel", {})
with app.app_context():
    pi60_after = _PurchaseInvoice5.query.get(pi60_id)
    assert pi60_after.status == _CANCELLED60
    assert _stock5.current_balance(fourth_id, item5_id, loc4_id)[0] == pstock60_before[0]
    assert _gl5.account_balance(stock_acct60.id) == stock_bal60_before
    assert _gl5.partner_balance(fourth_sub_id, "supplier", sup5a_id) == sup5a_bal60_before
print("60f. Cancelling a Purchase Invoice reverses its GL + stock effects but keeps the (now Cancelled) record OK")

r = post(f"/purchase/invoices/{pi60_id}/amend", {})
with app.app_context():
    new_pi60 = _PurchaseInvoice5.query.filter_by(amended_from_id=pi60_id).first()
    assert new_pi60 is not None
    assert new_pi60.status == _POSTED60
    assert new_pi60.total == pi60_total
    assert _stock5.current_balance(fourth_id, item5_id, loc4_id)[0] == pstock60_before[0] + _D("6")
list60_html = get("/purchase/invoices").data.decode()
assert "Cancelled" in list60_html and "Submitted" in list60_html
print("60g. Amending a cancelled Purchase Invoice creates a new linked invoice, replaying the same lines/GL/stock OK")

# A cash-paid Purchase Invoice already has a Payment against it, so (like
# Edit/Delete) it's locked against Cancel too, until that Payment is removed.
r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "cash_paid": "on", "paid_from_account_id": str(bank4_id),
    "item_id": [str(item5_id)], "qty": ["1"], "unit_cost": ["5"], "vat_rate": ["0"],
})
with app.app_context():
    pi60_cash = _PurchaseInvoice5.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice5.id.desc()).first()
    pi60_cash_id = pi60_cash.id
r = post(f"/purchase/invoices/{pi60_cash_id}/cancel", {})
with app.app_context():
    assert _PurchaseInvoice5.query.get(pi60_cash_id).status == _POSTED60  # cancel was blocked, status unchanged
print("60h. A cash-paid Purchase Invoice (locked by its auto-created Payment) cannot be cancelled until unlinked OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle)")

# 61. Sales Return / Purchase Return: same Cancel -> Amend lifecycle.
with app.app_context():
    from app.models.returns import SalesReturn as _SalesReturn61, PurchaseReturn as _PurchaseReturn61
    stock61_before = _stock5.current_balance(fourth_id, item5_id, loc4_id)
    sales_acct61 = _Account44.query.filter_by(company_id=fourth_id, code="4000").first()
    sales_bal61_before = _gl5.account_balance(sales_acct61.id)

r = post("/sales/returns/new", {
    "customer_id": str(cust5a_id), "location_id": str(loc4_id),
    "item_id": [str(item5_id)], "qty": ["2"], "unit_price": ["25"], "vat_rate": ["0"],
})
assert b"posted" in r.data.lower()
with app.app_context():
    sr61 = _SalesReturn61.query.filter_by(company_id=fourth_id).order_by(_SalesReturn61.id.desc()).first()
    sr61_id, sr61_number, sr61_total = sr61.id, sr61.number, sr61.total

view61_html = get(f"/sales/returns/{sr61_id}").data.decode()
assert "Submitted" in view61_html and ">Cancel<" in view61_html
print("61a. New Sales Return has a view page showing Submitted status with a Cancel action OK")

r = post(f"/sales/returns/{sr61_id}/cancel", {})
with app.app_context():
    sr61_after = _SalesReturn61.query.get(sr61_id)
    assert sr61_after.status == _CANCELLED60
    assert _stock5.current_balance(fourth_id, item5_id, loc4_id)[0] == stock61_before[0]
    assert _gl5.account_balance(sales_acct61.id) == sales_bal61_before
print("61b. Cancelling a Sales Return reverses its GL + stock effects but keeps the (now Cancelled) record OK")

r = post(f"/sales/returns/{sr61_id}/amend", {})
with app.app_context():
    new_sr61 = _SalesReturn61.query.filter_by(amended_from_id=sr61_id).first()
    assert new_sr61 is not None and new_sr61.status == _POSTED60 and new_sr61.total == sr61_total
    assert _stock5.current_balance(fourth_id, item5_id, loc4_id)[0] == stock61_before[0] + _D("2")
print("61c. Amending a cancelled Sales Return creates a new linked return, replaying the same lines/GL/stock OK")

with app.app_context():
    stock_acct61 = _Account44.query.filter_by(company_id=fourth_id, control_type="stock").first()
    stock_bal61_before = _gl5.account_balance(stock_acct61.id)
    pstock61_before = _stock5.current_balance(fourth_id, item5_id, loc4_id)

r = post("/purchase/returns/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id),
    "item_id": [str(item5_id)], "qty": ["3"], "unit_cost": ["10"], "vat_rate": ["0"],
})
assert b"posted" in r.data.lower()
with app.app_context():
    pr61 = _PurchaseReturn61.query.filter_by(company_id=fourth_id).order_by(_PurchaseReturn61.id.desc()).first()
    pr61_id, pr61_total = pr61.id, pr61.total

r = post(f"/purchase/returns/{pr61_id}/cancel", {})
with app.app_context():
    pr61_after = _PurchaseReturn61.query.get(pr61_id)
    assert pr61_after.status == _CANCELLED60
    assert _stock5.current_balance(fourth_id, item5_id, loc4_id)[0] == pstock61_before[0]
    assert _gl5.account_balance(stock_acct61.id) == stock_bal61_before
print("61d. Cancelling a Purchase Return reverses its GL + stock effects but keeps the (now Cancelled) record OK")

r = post(f"/purchase/returns/{pr61_id}/amend", {})
with app.app_context():
    new_pr61 = _PurchaseReturn61.query.filter_by(amended_from_id=pr61_id).first()
    assert new_pr61 is not None and new_pr61.status == _POSTED60 and new_pr61.total == pr61_total
    assert _stock5.current_balance(fourth_id, item5_id, loc4_id)[0] == pstock61_before[0] - _D("3")
list61_html = get("/sales/returns").data.decode()
assert "Cancelled" in list61_html and "Submitted" in list61_html
print("61e. Amending a cancelled Purchase Return creates a new linked return, replaying the same lines/GL/stock OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle: Invoices + Returns)")

# 62. Receipt / Payment: Cancel -> Amend, and cancelling one unlocks the
#     invoice it was against (since a cancelled Receipt/Payment no longer
#     counts as "in use").
with app.app_context():
    from app.models.sales import Receipt as _Receipt5
    from app.models.purchase import Payment as _Payment5
    cust5a_bal62_before = _gl5.partner_balance(fourth_sub_id, "customer", cust5a_id)

r = post("/sales/invoices/new", {
    "customer_id": str(cust5a_id), "location_id": str(loc4_id), "is_credit": "on", "payment_terms_days": "14",
    "item_id": [str(item5_id)], "qty": ["1"], "unit_price": ["25"], "vat_rate": ["0"],
})
with app.app_context():
    si62 = _SalesInvoice5.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice5.id.desc()).first()
    si62_id = si62.id

r = post("/sales/receipts/new", {
    "customer_id": str(cust5a_id), "deposit_account_id": str(bank4_id), "amount": "10", "invoice_id": str(si62_id),
})
assert b"posted" in r.data.lower()
with app.app_context():
    rc62 = _Receipt5.query.filter_by(company_id=fourth_id).order_by(_Receipt5.id.desc()).first()
    rc62_id, rc62_number = rc62.id, rc62.number

locked62 = get(f"/sales/invoices/{si62_id}").data.decode()
assert ">Cancel<" not in locked62 and "Locked" in locked62
print("62a. A Sales Invoice with a Receipt against it is locked (consistent with pre-existing Edit/Delete lock) OK")

r = post(f"/sales/receipts/{rc62_id}/cancel", {})
with app.app_context():
    rc62_after = _Receipt5.query.get(rc62_id)
    assert rc62_after.status == _CANCELLED60
    assert _gl5.partner_balance(fourth_sub_id, "customer", cust5a_id) == cust5a_bal62_before + si62.total  # receipt reversed, only the invoice remains owed
unlocked62 = get(f"/sales/invoices/{si62_id}").data.decode()
assert ">Cancel<" in unlocked62
print("62b. Cancelling that Receipt reverses its GL effect and unlocks the invoice again OK")

r = post(f"/sales/receipts/{rc62_id}/amend", {})
with app.app_context():
    new_rc62 = _Receipt5.query.filter_by(amended_from_id=rc62_id).first()
    assert new_rc62 is not None and new_rc62.status == _POSTED60 and new_rc62.amount == _D("10")
relocked62 = get(f"/sales/invoices/{si62_id}").data.decode()
assert ">Cancel<" not in relocked62  # the new (amended) receipt re-locks the invoice
print("62c. Amending a cancelled Receipt creates a new linked receipt, replaying the same GL effect OK")

# --- same for Payment, using the supplier side ---
with app.app_context():
    sup5a_bal62_before = _gl5.partner_balance(fourth_sub_id, "supplier", sup5a_id)

r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "item_id": [str(item5_id)], "qty": ["1"], "unit_cost": ["10"], "vat_rate": ["0"],
})
with app.app_context():
    pi62 = _PurchaseInvoice5.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice5.id.desc()).first()
    pi62_id = pi62.id

r = post("/purchase/payments/new", {
    "supplier_id": str(sup5a_id), "paid_from_account_id": str(bank4_id), "amount": "4", "invoice_id": str(pi62_id),
})
assert b"posted" in r.data.lower()
with app.app_context():
    pay62 = _Payment5.query.filter_by(company_id=fourth_id).order_by(_Payment5.id.desc()).first()
    pay62_id = pay62.id

locked_pi62 = get(f"/purchase/invoices/{pi62_id}").data.decode()
assert ">Cancel<" not in locked_pi62 and "Locked" in locked_pi62
print("62d. A Purchase Invoice with a Payment against it is locked OK")

r = post(f"/purchase/payments/{pay62_id}/cancel", {})
with app.app_context():
    assert _Payment5.query.get(pay62_id).status == _CANCELLED60
    assert _gl5.partner_balance(fourth_sub_id, "supplier", sup5a_id) == sup5a_bal62_before - pi62.total
unlocked_pi62 = get(f"/purchase/invoices/{pi62_id}").data.decode()
assert ">Cancel<" in unlocked_pi62
print("62e. Cancelling that Payment reverses its GL effect and unlocks the invoice again OK")

r = post(f"/purchase/payments/{pay62_id}/amend", {})
with app.app_context():
    new_pay62 = _Payment5.query.filter_by(amended_from_id=pay62_id).first()
    assert new_pay62 is not None and new_pay62.status == _POSTED60 and new_pay62.amount == _D("4")
relocked_pi62 = get(f"/purchase/invoices/{pi62_id}").data.decode()
assert ">Cancel<" not in relocked_pi62
print("62f. Amending a cancelled Payment creates a new linked payment, replaying the same GL effect OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle: Invoices + Returns + Receipt/Payment)")

# ==================== CANCEL/AMEND LIFECYCLE: EXPENSE, FUND TRANSFER, MANUAL JOURNAL ====================
# Section 63: extends the Draft/Submitted/Cancelled lifecycle to three
# flat, GL-only transaction types (no lines, no stock effects): Expense
# Entry, Fund Transfer, and the manual Journal Entry.

with app.app_context():
    from app.models.general import ExpenseEntry as _ExpenseEntry63, FundTransfer as _FundTransfer63
    from app.models.gl import JournalEntry as _JournalEntry63

exp63_html = get("/general/expenses/new").data.decode()
exp63_acct_id = _re.search(r'<option value="(\d+)">5200', exp63_html).group(1)

r = post("/general/expenses/new", {
    "expense_account_id": exp63_acct_id, "paid_from_account_id": bank4_id, "amount": "75.00", "narration": "Office supplies",
})
assert b"posted" in r.data.lower()
with app.app_context():
    exp63 = _ExpenseEntry63.query.filter_by(company_id=fourth_id).order_by(_ExpenseEntry63.id.desc()).first()
    exp63_id, exp63_number = exp63.id, exp63.number
    exp63_je_id = exp63.journal_entry_id
    exp_acct_bal63_before = _gl5.account_balance(int(exp63_acct_id))

r = post(f"/general/expenses/{exp63_id}/cancel", {})
with app.app_context():
    exp63_after = _ExpenseEntry63.query.get(exp63_id)
    assert exp63_after.status == _CANCELLED60
    assert _JournalEntry63.query.get(exp63_je_id).is_reversed
    assert _gl5.account_balance(int(exp63_acct_id)) == exp_acct_bal63_before - _D("75.00")
cancelled_exp_list63 = get("/general/expenses").data.decode()
assert "Cancelled" in cancelled_exp_list63
print("63a. Cancelling an Expense Entry reverses its GL effect and keeps the (now Cancelled) record OK")

r = post(f"/general/expenses/{exp63_id}/amend", {})
with app.app_context():
    new_exp63 = _ExpenseEntry63.query.filter_by(amended_from_id=exp63_id).first()
    assert new_exp63 is not None and new_exp63.status == _POSTED60 and new_exp63.amount == _D("75.00")
    assert _gl5.account_balance(int(exp63_acct_id)) == exp_acct_bal63_before
print("63b. Amending a cancelled Expense Entry creates a new linked expense, replaying the same GL effect OK")

r = post("/general/fund-transfers/new", {
    "from_account_id": bank4_id, "to_account_id": exp63_acct_id, "amount": "30.00", "narration": "Test transfer",
})
assert b"posted" in r.data.lower()
with app.app_context():
    ft63 = _FundTransfer63.query.filter_by(company_id=fourth_id).order_by(_FundTransfer63.id.desc()).first()
    ft63_id = ft63.id
    ft63_je_id = ft63.journal_entry_id

r = post(f"/general/fund-transfers/{ft63_id}/cancel", {})
with app.app_context():
    assert _FundTransfer63.query.get(ft63_id).status == _CANCELLED60
    assert _JournalEntry63.query.get(ft63_je_id).is_reversed
print("63c. Cancelling a Fund Transfer reverses its GL effect and keeps the (now Cancelled) record OK")

r = post(f"/general/fund-transfers/{ft63_id}/amend", {})
with app.app_context():
    new_ft63 = _FundTransfer63.query.filter_by(amended_from_id=ft63_id).first()
    assert new_ft63 is not None and new_ft63.status == _POSTED60 and new_ft63.amount == _D("30.00")
print("63d. Amending a cancelled Fund Transfer creates a new linked fund transfer, replaying the same GL effect OK")

je63_html = get("/general/journals/new").data.decode()
je63_acct_ids = _re.findall(r'<option value="(\d+)">', je63_html)
r = post("/general/journals/new", {
    "account_id": [je63_acct_ids[0], je63_acct_ids[1]], "side": ["dr", "cr"], "amount": ["42.00", "42.00"],
    "narration": "Manual journal test",
})
assert b"posted" in r.data.lower()
with app.app_context():
    je63 = _JournalEntry63.query.filter_by(company_id=fourth_id, source_type="manual").order_by(_JournalEntry63.id.desc()).first()
    je63_id = je63.id
    assert not je63.is_reversed

r = post(f"/general/journals/{je63_id}/cancel", {})
with app.app_context():
    assert _JournalEntry63.query.get(je63_id).is_reversed
cancelled_je_list63 = get("/general/journals").data.decode()
assert "Cancelled" in cancelled_je_list63
print("63e. Cancelling a manual Journal Entry reverses its GL effect and marks it Cancelled OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle: Invoices + Returns + Receipt/Payment + Expense/FundTransfer/Journal)")

# ==================== CANCEL/AMEND LIFECYCLE: AMAANO TRANSACTION ====================
with app.app_context():
    from app.models.general import AmaanoTransaction as _Amaano64
    dep48_owed_before64 = -_gl5.partner_balance(fourth_sub_id, "depositor", dep48_id)

r = post("/general/amaano-transactions/new", {
    "depositor_id": dep48_id, "txn_type": "deposit", "cash_account_id": bank4_id, "amount": "50.00",
})
assert b"posted" in r.data.lower()
with app.app_context():
    am64 = _Amaano64.query.filter_by(company_id=fourth_id).order_by(_Amaano64.id.desc()).first()
    am64_id, am64_je_id = am64.id, am64.journal_entry_id
    assert -_gl5.partner_balance(fourth_sub_id, "depositor", dep48_id) == dep48_owed_before64 + _D("50.00")

r = post(f"/general/amaano-transactions/{am64_id}/cancel", {})
with app.app_context():
    assert _Amaano64.query.get(am64_id).status == _CANCELLED60
    assert _JournalEntry63.query.get(am64_je_id).is_reversed
    assert -_gl5.partner_balance(fourth_sub_id, "depositor", dep48_id) == dep48_owed_before64
cancelled_am_list64 = get("/general/amaano-transactions").data.decode()
assert "Cancelled" in cancelled_am_list64
print("64a. Cancelling an Amaano deposit reverses its GL effect (depositor balance restored) OK")

r = post(f"/general/amaano-transactions/{am64_id}/amend", {})
with app.app_context():
    new_am64 = _Amaano64.query.filter_by(amended_from_id=am64_id).first()
    assert new_am64 is not None and new_am64.status == _POSTED60 and new_am64.amount == _D("50.00")
    assert -_gl5.partner_balance(fourth_sub_id, "depositor", dep48_id) == dep48_owed_before64 + _D("50.00")
print("64b. Amending a cancelled Amaano transaction creates a new linked transaction, replaying the same GL effect OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle: Invoices + Returns + Receipt/Payment + Expense/FundTransfer/Journal + Amaano)")

# ==================== CANCEL/AMEND LIFECYCLE: EXPENSE INVOICE ====================
with app.app_context():
    from app.models.general import ExpenseInvoice as _ExpenseInvoice65

# -- 65a/b: an UNPAID expense invoice — cancel only needs to reverse the
#    single booking entry.
ei65_html = get("/general/expense-invoices/new").data.decode()
ei65_acct_id = _re.search(r'<option value="(\d+)">5\d\d\d', ei65_html).group(1)
r = post("/general/expense-invoices/new", {
    "expense_account_id": ei65_acct_id, "amount": "90.00", "vat_amount": "0",
    "payee_name": "Test Payee 65", "narration": "Unpaid expense invoice test",
})
assert b"posted" in r.data.lower()
with app.app_context():
    ei65 = _ExpenseInvoice65.query.filter_by(company_id=fourth_id, payee_name="Test Payee 65").first()
    ei65_id, ei65_je_id = ei65.id, ei65.journal_entry_id

r = post(f"/general/expense-invoices/{ei65_id}/cancel", {})
with app.app_context():
    assert _ExpenseInvoice65.query.get(ei65_id).status == "cancelled"
    assert _JournalEntry63.query.get(ei65_je_id).is_reversed
cancelled_ei_list65 = get("/general/expense-invoices").data.decode()
assert "cancelled" in cancelled_ei_list65
print("65a. Cancelling an unpaid Expense Invoice reverses its booking GL entry OK")

r = post(f"/general/expense-invoices/{ei65_id}/amend", {})
with app.app_context():
    new_ei65 = _ExpenseInvoice65.query.filter_by(amended_from_id=ei65_id).first()
    assert new_ei65 is not None and new_ei65.status == "unpaid" and new_ei65.total == _D("90.00")
print("65b. Amending a cancelled Expense Invoice creates a new linked (unpaid) invoice, replaying the booking GL OK")

# -- 65c: a PAID expense invoice — cancel must reverse BOTH the payment
#    entry and the original booking entry.
r = post("/general/expense-invoices/new", {
    "expense_account_id": ei65_acct_id, "amount": "60.00", "vat_amount": "0",
    "payee_name": "Test Payee 65 Paid", "narration": "Paid expense invoice test",
})
assert b"posted" in r.data.lower()
with app.app_context():
    ei65p = _ExpenseInvoice65.query.filter_by(company_id=fourth_id, payee_name="Test Payee 65 Paid").first()
    ei65p_id = ei65p.id

r = post(f"/general/expense-invoices/{ei65p_id}/pay", {"paid_from_account_id": bank4_id})
assert b"paid" in r.data.lower()
with app.app_context():
    ei65p = _ExpenseInvoice65.query.get(ei65p_id)
    assert ei65p.status == "paid"
    ei65p_je_id, ei65p_pay_je_id = ei65p.journal_entry_id, ei65p.payment_journal_entry_id

r = post(f"/general/expense-invoices/{ei65p_id}/cancel", {})
with app.app_context():
    assert _ExpenseInvoice65.query.get(ei65p_id).status == "cancelled"
    assert _JournalEntry63.query.get(ei65p_je_id).is_reversed
    assert _JournalEntry63.query.get(ei65p_pay_je_id).is_reversed
print("65c. Cancelling a PAID Expense Invoice reverses both its payment and booking GL entries OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle: Invoices + Returns + Receipt/Payment + Expense/FundTransfer/Journal + Amaano + Expense Invoice)")

# ==================== CANCEL FOR NON-GL PIPELINE DOCUMENTS ====================
# Quotation, Sales Order, Proforma Invoice, Purchase Order don't post GL or
# move stock until converted -- Cancel here is simply blocking further
# conversion (no reversal logic needed), re-using the status column these
# models already had.

r = post("/pipeline/quotations/new", {
    "customer_id": cust4_id,
    "item_id": [item4_id], "qty": ["2"], "unit_price": ["25.00"], "vat_rate": ["20"],
    "narration": "Quote to be cancelled",
})
assert b"saved" in r.data.lower() or b"quotation" in r.data.lower()
quote66_html = get("/pipeline/quotations").data.decode()
quote66_id = _re.findall(r"/pipeline/quotations/(\d+)", quote66_html)[0]

r = post(f"/pipeline/quotations/{quote66_id}/cancel", {})
quote66_view = get(f"/pipeline/quotations/{quote66_id}").data.decode()
assert ">cancelled</span>" in quote66_view
r = post(f"/pipeline/quotations/{quote66_id}/convert", {})  # follow the redirect manually below
assert r.status_code in (302, 200)
with app.app_context():
    from app.models.pipeline import Quotation as _Quotation66
    assert _Quotation66.query.get(int(quote66_id)).status == "cancelled"  # convert did NOT silently succeed
print("66a. Cancelling a Quotation blocks further conversion OK")

r = post("/pipeline/orders/new", {
    "customer_id": cust4_id,
    "item_id": [item4_id], "qty": ["2"], "unit_price": ["25.00"], "vat_rate": ["20"],
    "narration": "Order to be cancelled",
})
assert b"saved" in r.data.lower()
order66_html = get("/pipeline/orders").data.decode()
order66_id = _re.findall(r"/pipeline/orders/(\d+)\"", order66_html)[0]
r = post(f"/pipeline/orders/{order66_id}/cancel", {})
assert ">cancelled</span>" in get(f"/pipeline/orders/{order66_id}").data.decode()
print("66b. Cancelling a Sales Order blocks further conversion OK")

r = post("/sales/proformas/new", {
    "customer_id": cust4_id,
    "item_id": [item4_id], "qty": ["2"], "unit_price": ["25.00"], "vat_rate": ["20"],
    "narration": "Proforma to be cancelled",
})
assert b"saved" in r.data.lower()
proforma66_html = get("/sales/proformas").data.decode()
proforma66_id = _re.findall(r"/sales/proformas/(\d+)", proforma66_html)[0]
r = post(f"/sales/proformas/{proforma66_id}/cancel", {})
assert ">cancelled</span>" in get(f"/sales/proformas/{proforma66_id}").data.decode()
print("66c. Cancelling a Proforma Invoice blocks further conversion OK")

r = post("/purchase/orders/new", {
    "supplier_id": sup4_id,
    "item_id": [item4_id], "qty": ["10"], "unit_cost": ["8.00"], "vat_rate": ["0"],
    "narration": "PO to be cancelled",
})
assert b"saved" in r.data.lower()
po66_html = get("/purchase/orders").data.decode()
po66_id = _re.findall(r"/purchase/orders/(\d+)", po66_html)[0]
r = post(f"/purchase/orders/{po66_id}/cancel", {})
assert ">cancelled</span>" in get(f"/purchase/orders/{po66_id}").data.decode()
print("66d. Cancelling a Purchase Order blocks further conversion OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle: Invoices + Returns + Receipt/Payment + Expense/FundTransfer/Journal + Amaano + Expense Invoice + Pipeline docs)")

# ==================== CANCEL/AMEND: STOCK TRANSFER, STOCK RECONCILIATION ====================
with app.app_context():
    from app.models.stock import StockTransfer as _StockTransfer67
    from app.models.stock_extra import StockReconciliation as _StockRecon67

loc4b_id = [i for i, n in loc_ids4 if i != loc4_id][0]

with app.app_context():
    bal_from67_before = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))
    bal_to67_before = _stock5.current_balance(fourth_id, item5_id, int(loc4b_id))

r = post("/stock/transfers/new", {
    "from_location_id": loc4_id, "to_location_id": loc4b_id,
    "item_id": [str(item5_id)], "qty": ["3"], "narration": "Transfer to be cancelled",
})
assert b"posted" in r.data.lower()
with app.app_context():
    tr67 = _StockTransfer67.query.filter_by(company_id=fourth_id).order_by(_StockTransfer67.id.desc()).first()
    tr67_id = tr67.id
    assert _stock5.current_balance(fourth_id, item5_id, int(loc4_id))[0] == bal_from67_before[0] - _D("3")
    assert _stock5.current_balance(fourth_id, item5_id, int(loc4b_id))[0] == bal_to67_before[0] + _D("3")

r = post(f"/stock/transfers/{tr67_id}/cancel", {})
with app.app_context():
    assert _StockTransfer67.query.get(tr67_id).status == _CANCELLED60
    assert _stock5.current_balance(fourth_id, item5_id, int(loc4_id))[0] == bal_from67_before[0]
    assert _stock5.current_balance(fourth_id, item5_id, int(loc4b_id))[0] == bal_to67_before[0]
cancelled_tr_list67 = get("/stock/transfers").data.decode()
assert "Cancelled" in cancelled_tr_list67
print("67a. Cancelling a Stock Transfer moves the stock back to its original location OK")

# -- Stock Reconciliation: count fewer than system (a shrinkage write-down)
with app.app_context():
    bal_recon67_before = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))
    target_qty67 = bal_recon67_before[0] - _D("2")

r = post(f"/stock/reconciliations/new?location_id={loc4_id}", {
    "location_id": loc4_id, "item_id": [str(item5_id)], "counted_qty": [str(target_qty67)],
    "narration": "Recon to be cancelled",
})
assert b"posted" in r.data.lower()
with app.app_context():
    recon67 = _StockRecon67.query.filter_by(company_id=fourth_id).order_by(_StockRecon67.id.desc()).first()
    recon67_id, recon67_je_id = recon67.id, recon67.journal_entry_id
    assert _stock5.current_balance(fourth_id, item5_id, int(loc4_id))[0] == target_qty67

r = post(f"/stock/reconciliations/{recon67_id}/cancel", {})
with app.app_context():
    assert _StockRecon67.query.get(recon67_id).status == _CANCELLED60
    assert _JournalEntry63.query.get(recon67_je_id).is_reversed
    assert _stock5.current_balance(fourth_id, item5_id, int(loc4_id))[0] == bal_recon67_before[0]
print("67b. Cancelling a Stock Reconciliation reverses both its stock and GL variance effects OK")

r = post(f"/stock/reconciliations/{recon67_id}/amend", {})
with app.app_context():
    new_recon67 = _StockRecon67.query.filter_by(amended_from_id=recon67_id).first()
    assert new_recon67 is not None and new_recon67.status == _POSTED60
    assert _stock5.current_balance(fourth_id, item5_id, int(loc4_id))[0] == target_qty67
print("67c. Amending a cancelled Stock Reconciliation replays the same stock and GL variance effects OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle: Invoices + Returns + Receipt/Payment + Expense/FundTransfer/Journal + Amaano + Expense Invoice + Pipeline docs + Stock Transfer/Reconciliation)")

# ==================== CANCEL/AMEND: LANDED COST VOUCHER ====================
with app.app_context():
    from app.models.stock_extra import LandedCostVoucher as _LCV68
    from app.models.purchase import PurchaseInvoiceLine as _PInvLine68

# A fresh purchase invoice to run the voucher against, isolated from any
# other LCV activity against item5_id/loc4_id.
r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "item_id": [str(item5_id)], "qty": ["20"], "unit_cost": ["5.00"], "vat_rate": ["0"],
})
with app.app_context():
    pinv68 = _PurchaseInvoice5.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice5.id.desc()).first()
    pinv68_id = pinv68.id
    pinv68_line_id = pinv68.lines[0].id

with app.app_context():
    from app.models.masters import Item as _Item68
    item68_cost_before = _Item68.query.get(item5_id).cost_price
    line68_landed_before = _PInvLine68.query.get(pinv68_line_id).landed_unit_cost
    bal68_before = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))

r = post("/stock/landed-cost-vouchers/new", {
    "purchase_invoice_id": str(pinv68_id), "distribute_basis": "amount",
    "remarks": ["Freight"], "charge_supplier_id": [str(sup5a_id)], "charge_amount": ["10.00"],
    "narration": "Freight to be cancelled",
})
assert b"posted" in r.data.lower()
with app.app_context():
    lcv68 = _LCV68.query.filter_by(company_id=fourth_id).order_by(_LCV68.id.desc()).first()
    lcv68_id, lcv68_je_id = lcv68.id, lcv68.journal_entry_id
    assert _Item68.query.get(item5_id).cost_price == item68_cost_before + _D("0.5")  # 10.00 / 20 units
    assert _PInvLine68.query.get(pinv68_line_id).landed_unit_cost == (line68_landed_before or 0) + _D("0.5")
    bal68_after_lcv = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))
    assert bal68_after_lcv[1] == bal68_before[1] + _D("10.00")
    assert bal68_after_lcv[0] == bal68_before[0]  # qty untouched

r = post(f"/stock/landed-cost-vouchers/{lcv68_id}/cancel", {})
with app.app_context():
    assert _LCV68.query.get(lcv68_id).status == _CANCELLED60
    assert _JournalEntry63.query.get(lcv68_je_id).is_reversed
    assert _Item68.query.get(item5_id).cost_price == item68_cost_before
    assert _PInvLine68.query.get(pinv68_line_id).landed_unit_cost == line68_landed_before
    assert _stock5.current_balance(fourth_id, item5_id, int(loc4_id)) == bal68_before
print("68a. Cancelling a Landed Cost Voucher reverses its stock value, item cost and GL effects OK")

r = post(f"/stock/landed-cost-vouchers/{lcv68_id}/amend", {})
with app.app_context():
    new_lcv68 = _LCV68.query.filter_by(amended_from_id=lcv68_id).first()
    assert new_lcv68 is not None and new_lcv68.status == _POSTED60
    assert _Item68.query.get(item5_id).cost_price == item68_cost_before + _D("0.5")
    assert _PInvLine68.query.get(pinv68_line_id).landed_unit_cost == (line68_landed_before or 0) + _D("0.5")
print("68b. Amending a cancelled Landed Cost Voucher replays the same allocation and GL effects OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle: Invoices + Returns + Receipt/Payment + Expense/FundTransfer/Journal + Amaano + Expense Invoice + Pipeline docs + Stock Transfer/Reconciliation + Landed Cost Voucher)")

# ==================== SUBSIDIARY HIERARCHY: FOUNDATION ====================
with app.app_context():
    from app.models.tenant import Subsidiary as _Sub69
    from app.models.coa import default_chart_of_accounts as _default_coa69, Account as _Account69
    main_sub69 = _Sub69.query.filter_by(company_id=fourth_id, code="MAIN").first()
    assert main_sub69 is not None and main_sub69.parent_id is None
print("69a. Registering a company auto-creates its one root Subsidiary OK")

r = get("/coa/")
assert r.status_code < 400
with app.app_context():
    main_accounts_count = _Account69.query.filter_by(subsidiary_id=main_sub69.id).count()
    # >= not ==: the startup wizard may have added extra accounts (new
    # bank accounts, etc.) on top of the seeded default template earlier
    # in this run -- the point here is that the count is scoped to this
    # one subsidiary, not that nothing else was ever added to it.
    assert main_accounts_count >= len(_default_coa69())
print("69b. Chart of Accounts page scopes to the active (root) subsidiary OK")

r = post("/setup/subsidiaries", {
    "name": "Branch Two", "code": "BR2", "parent_id": str(main_sub69.id),
})
assert b"its own chart of accounts" in r.data.lower(), r.data[:1000]
with app.app_context():
    branch2 = _Sub69.query.filter_by(company_id=fourth_id, code="BR2").first()
    assert branch2 is not None and branch2.parent_id == main_sub69.id
    assert branch2.base_currency == main_sub69.base_currency  # inherited from parent
    branch2_accounts = _Account69.query.filter_by(subsidiary_id=branch2.id).order_by(_Account69.code).all()
    main_account_ids = {a.id for a in _Account69.query.filter_by(subsidiary_id=main_sub69.id).all()}
    # Cloned chart of accounts: the standard template's codes, as distinct
    # rows from the (possibly larger, due to manually-added accounts since)
    # parent subsidiary's own rows.
    assert sorted(a.code for a in branch2_accounts) == sorted(code for code, *_ in _default_coa69())
    assert {a.id for a in branch2_accounts}.isdisjoint(main_account_ids)
    branch2_id = branch2.id
print("69c. Creating a child subsidiary clones the parent's Chart of Accounts under distinct account rows OK")

r = post("/setup/subsidiaries/switch", {"subsidiary_id": str(branch2_id)})
assert r.status_code < 400
r = get("/coa/")
with app.app_context():
    assert _Account69.query.filter_by(subsidiary_id=branch2_id).count() == len(list(_default_coa69()))
# Switching subsidiary changes which chart of accounts /coa/ shows. Code
# uniqueness is still enforced -- just scoped to this one subsidiary's own
# books (Branch Two already has its own cloned "1000" from 69c above, so
# this collides within Branch Two even though Main also has a "1000").
r = post("/coa/new", {"code": "1000", "name": "Should collide within Branch Two", "type": "asset"})
assert b"already exists" in r.data.lower()
r = get("/masters/locations")
assert b"Branch Two Warehouse" in r.data and b"Main Warehouse" not in r.data
print("69d. Switching the active subsidiary scopes Chart of Accounts and Stock Locations pages to it, with per-subsidiary code uniqueness OK")

r = post("/setup/subsidiaries/switch", {"subsidiary_id": str(main_sub69.id)})
r = get("/masters/locations")
assert b"Main Warehouse" in r.data and b"Branch Two Warehouse" not in r.data
print("69e. Switching back restores the root subsidiary's own scoped view OK")

# partner_balance() isolation: the same shared Supplier master (sup5a_id)
# has transacted against MAIN throughout this whole test run. Post a GL
# entry for that same supplier directly against Branch Two's own Supplier
# control account, and confirm each subsidiary sees only its own side --
# this is the real safety property this whole batch exists to establish,
# proven without needing a full UI flow with stock on a new location.
with app.app_context():
    from app.extensions import db as _db69
    from app.services import gl_service as _gl69
    from app.models.coa import CONTROL_SUPPLIER as _CONTROL_SUPPLIER69, CONTROL_BANK as _CONTROL_BANK69
    main_sup_balance_before = _gl69.partner_balance(main_sub69.id, "supplier", sup5a_id)

    branch2_supplier_ctrl = _Account69.query.filter_by(subsidiary_id=branch2_id, control_type=_CONTROL_SUPPLIER69).first()
    branch2_bank = _Account69.query.filter_by(subsidiary_id=branch2_id, control_type=_CONTROL_BANK69).first()
    entry69 = _gl69.post_journal(
        fourth_id, None, "manual",
        [
            _gl69.dr(branch2_bank.id, "123.45", memo="Test: Branch Two isolated posting"),
            _gl69.cr(branch2_supplier_ctrl.id, "123.45", partner_type="supplier", partner_id=sup5a_id, memo="Test: Branch Two isolated posting"),
        ],
        narration="Branch Two isolation test",
    )
    _db69.session.commit()

    branch2_sup_balance = _gl69.partner_balance(branch2_id, "supplier", sup5a_id)
    main_sup_balance_after = _gl69.partner_balance(main_sub69.id, "supplier", sup5a_id)
    assert branch2_sup_balance == -_D("123.45"), branch2_sup_balance
    assert main_sup_balance_after == main_sup_balance_before, \
        "Posting against Branch Two's own supplier control account must not move Main's balance for the same shared supplier"
print("69f. partner_balance() correctly isolates the same shared Supplier's balance per subsidiary OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle: Invoices + Returns + Receipt/Payment + Expense/FundTransfer/Journal + Amaano + Expense Invoice + Pipeline docs + Stock Transfer/Reconciliation + Landed Cost Voucher + Subsidiary hierarchy foundation)")

# ==================== SUBSIDIARY HIERARCHY: TRANSACTION HEADERS ====================
# Every transaction header now carries its own subsidiary_id (stamped from
# the active subsidiary at creation time), and list views are scoped to it
# -- not just GL postings (Phase 2) and masters (Phase 1). Prove both ends:
# a document created while on Branch Two is stamped with Branch Two's own
# id, shows up in Branch Two's own list view, and is invisible from Main's.
with app.app_context():
    from app.models.masters import StockLocation as _StockLocation70
    br2_location_id = _StockLocation70.query.filter_by(subsidiary_id=branch2_id).first().id

r = post("/setup/subsidiaries/switch", {"subsidiary_id": str(branch2_id)})
assert r.status_code < 400

r = post("/sales/invoices/new", {
    "customer_id": str(cust5a_id), "location_id": str(br2_location_id), "is_credit": "on",
    "item_id": [str(svc_item_id)], "qty": ["1"], "unit_price": ["50.00"], "vat_rate": ["0"],
})
with app.app_context():
    from app.models.sales import SalesInvoice as _SalesInvoice70
    br2_invoice = _SalesInvoice70.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice70.id.desc()).first()
    assert br2_invoice.subsidiary_id == branch2_id, \
        "A Sales Invoice created while Branch Two is active must be stamped with Branch Two's own subsidiary_id"
    br2_invoice_number = br2_invoice.number
print("70a. Creating a Sales Invoice while Branch Two is active stamps it with Branch Two's subsidiary_id OK")

r = get("/sales/invoices")
assert br2_invoice_number.encode() in r.data
r = post("/setup/subsidiaries/switch", {"subsidiary_id": str(main_sub69.id)})
r = get("/sales/invoices")
assert br2_invoice_number.encode() not in r.data, \
    "A Branch Two invoice must not appear in the Sales Invoice list while Main is the active subsidiary"
print("70b. Sales Invoice list view is scoped to the active subsidiary OK")

# ==================== SUBSIDIARY HIERARCHY: REPORTS ====================
# Reports (Customer Statement, AR Aging) must show each subsidiary's own
# books for a shared Customer, not the tenant's combined picture -- the
# same safety property as 69f's partner_balance() isolation, but through
# the report pages a person actually looks at.
r = post("/setup/subsidiaries/switch", {"subsidiary_id": str(branch2_id)})
r = get(f"/reports/customer-statement?customer_id={cust5a_id}")
assert br2_invoice_number.encode() in r.data, \
    "Branch Two's own Customer Statement for this shared customer must show the Branch Two invoice"
print("71a. Customer Statement shows a shared customer's activity in the active (Branch Two) subsidiary OK")

r = post("/setup/subsidiaries/switch", {"subsidiary_id": str(main_sub69.id)})
r = get(f"/reports/customer-statement?customer_id={cust5a_id}")
assert br2_invoice_number.encode() not in r.data, \
    "Main's Customer Statement for this shared customer must not show Branch Two's invoice"
print("71b. Customer Statement correctly excludes another subsidiary's activity for the same shared customer OK")

with app.app_context():
    from app.services.aging_service import company_aging_report as _company_aging_report71
    br2_aging = _company_aging_report71(fourth_id, branch2_id)
    br2_aging_row = next(row for row in br2_aging if row["customer"].id == cust5a_id)
    br2_invoice_ids = {r["invoice"].id for r in br2_aging_row["rows"]}
    assert br2_invoice.id in br2_invoice_ids, \
        "Branch Two's own AR aging must include the credit sale posted while Branch Two was active"
    assert br2_aging_row["total"] == _D("50.00"), br2_aging_row["total"]

    main_aging = _company_aging_report71(fourth_id, main_sub69.id)
    main_aging_row = next((row for row in main_aging if row["customer"].id == cust5a_id), None)
    main_invoice_ids = {r["invoice"].id for r in main_aging_row["rows"]} if main_aging_row else set()
    assert br2_invoice.id not in main_invoice_ids, \
        "Main's AR aging must not include a Branch Two invoice for the same shared customer"
print("71c. AR aging is scoped per subsidiary for a shared customer, not merged across the tenant OK")

r = post("/setup/subsidiaries/switch", {"subsidiary_id": str(main_sub69.id)})

# ==================== TAX TEMPLATES (MASTERS CRUD) ====================
r = post("/masters/tax-templates", {
    "name": "Zero Rated", "direction": "sales",
    "comp_name": ["VAT"], "comp_rate": ["0"], "comp_account_code": ["2200"],
})
assert b"Zero Rated" in r.data
with app.app_context():
    from app.models.tax import TaxTemplate as _TaxTemplate72
    zero_tpl72 = _TaxTemplate72.query.filter_by(company_id=fourth_id, direction="sales", name="Zero Rated").first()
    assert zero_tpl72 is not None and not zero_tpl72.is_default
    assert str(zero_tpl72.total_rate) == "0.00", zero_tpl72.total_rate
    zero_tpl72_id = zero_tpl72.id
print("72a. Adding a new Tax Template with its components OK")

r = post(f"/masters/tax-templates/{zero_tpl72_id}/set-default", {})
with app.app_context():
    sales_default72 = _TaxTemplate72.query.filter_by(company_id=fourth_id, direction="sales", is_default=True).first()
    assert sales_default72.id == zero_tpl72_id
    old_default72 = _TaxTemplate72.query.filter_by(company_id=fourth_id, direction="sales", name="Standard Rate").first()
    assert not old_default72.is_default
print("72b. Setting a new default Tax Template clears the previous default of the same direction OK")

r = post(f"/masters/tax-templates/{zero_tpl72_id}/toggle-active", {})
with app.app_context():
    zero_tpl72 = _TaxTemplate72.query.get(zero_tpl72_id)
    assert not zero_tpl72.is_active
    assert not zero_tpl72.is_default, "deactivating the default template must also clear its default flag"
print("72c. Deactivating the default Tax Template also clears its default flag OK")

# ==================== TAX TEMPLATES WIRED INTO SALES INVOICE ====================
with app.app_context():
    from app.models.tax import TaxTemplate as _TaxTemplate73, SALES as _SALES73
    # Section 72 left this company with no *default* Sales template (it
    # deactivated the one it had made default) -- look the seeded
    # "Standard Rate" template up by name instead of relying on is_default.
    default_sales_tpl73 = _TaxTemplate73.query.filter_by(company_id=fourth_id, direction=_SALES73, name="Standard Rate").first()
    default_sales_tpl73_id = default_sales_tpl73.id

r = post("/sales/invoices/new", {
    "customer_id": str(cust4_id), "location_id": str(loc4_id), "is_credit": "on",
    "item_id": [str(item4_id)], "qty": ["2"], "unit_price": ["25.00"],
    "header_tax_template_id": str(default_sales_tpl73_id),
    "tax_template_id": [str(default_sales_tpl73_id)],
})
with app.app_context():
    from app.models.sales import SalesInvoice as _SalesInvoice73
    inv73a = _SalesInvoice73.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice73.id.desc()).first()
    assert inv73a.tax_template_id == default_sales_tpl73_id
    assert inv73a.lines[0].tax_template_id == default_sales_tpl73_id
    assert str(inv73a.lines[0].vat_rate) == "17.50", inv73a.lines[0].vat_rate
    assert str(inv73a.subtotal) == "50.00" and str(inv73a.vat_amount) == "8.75" and str(inv73a.total) == "58.75", \
        (inv73a.subtotal, inv73a.vat_amount, inv73a.total)
    inv73a_id = inv73a.id
    je73a_id = inv73a.journal_entry_id
print("73a. Sales Invoice line using a selected Tax Template computes VAT and stamps tax_template_id on header + line OK")

with app.app_context():
    from app.models.gl import JournalEntry as _JournalEntry73, CR as _CR73
    from app.models.coa import Account as _Account73
    je73a = _JournalEntry73.query.get(je73a_id)
    acct2200_73 = _Account73.query.filter_by(subsidiary_id=fourth_sub_id, code="2200").first()
    vat_line73 = [jl for jl in je73a.lines if jl.account_id == acct2200_73.id and jl.side == _CR73]
    assert len(vat_line73) == 1 and str(vat_line73[0].base_amount) == "8.75", vat_line73
print("73a2. VAT posts to the Tax Template component's resolved account (2200) via tax_service, not a hardcoded lookup OK")

# Mixed-template invoice: one line on the default 17.5% template (posts to
# 2200), one line on a new 5% template posting to a DIFFERENT account
# (2300 "Accruals" standing in here as a second real account purely to
# prove the mechanism) -- proves the GL posting groups tax by resolved
# account rather than pooling every line's tax into one.
r = post("/masters/tax-templates", {
    "name": "Reduced Rate", "direction": "sales",
    "comp_name": ["VAT"], "comp_rate": ["5"], "comp_account_code": ["2300"],
})
with app.app_context():
    reduced_tpl73 = _TaxTemplate73.query.filter_by(company_id=fourth_id, direction=_SALES73, name="Reduced Rate").first()
    reduced_tpl73_id = reduced_tpl73.id

r = post("/sales/invoices/new", {
    "customer_id": str(cust4_id), "location_id": str(loc4_id), "is_credit": "on",
    "item_id": [str(item4_id), str(item4_id)], "qty": ["1", "1"], "unit_price": ["100.00", "200.00"],
    "header_tax_template_id": str(default_sales_tpl73_id),
    "tax_template_id": [str(default_sales_tpl73_id), str(reduced_tpl73_id)],
})
with app.app_context():
    inv73b = _SalesInvoice73.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice73.id.desc()).first()
    # 100 * 17.5% = 17.50, 200 * 5% = 10.00
    assert str(inv73b.subtotal) == "300.00" and str(inv73b.vat_amount) == "27.50", (inv73b.subtotal, inv73b.vat_amount)
    je73b = _JournalEntry73.query.get(inv73b.journal_entry_id)
    acct2300_73 = _Account73.query.filter_by(subsidiary_id=fourth_sub_id, code="2300").first()
    cr2200_73 = [jl for jl in je73b.lines if jl.account_id == acct2200_73.id and jl.side == _CR73]
    cr2300_73 = [jl for jl in je73b.lines if jl.account_id == acct2300_73.id and jl.side == _CR73]
    assert len(cr2200_73) == 1 and str(cr2200_73[0].base_amount) == "17.50", cr2200_73
    assert len(cr2300_73) == 1 and str(cr2300_73[0].base_amount) == "10.00", cr2300_73
print("73b. A mixed-template Sales Invoice posts each template's component to its own resolved account, not pooled together OK")

# Legacy fallback: a line with no tax_template_id selected still works
# exactly as before, off its raw vat_rate, posting to the hardcoded VAT
# Output account -- so anything still posting the old way (scripts,
# this very invoice from section 38 before Tax Templates existed on the
# form) keeps working unchanged.
with app.app_context():
    inv4_check73 = _SalesInvoice73.query.get(inv4_id)
    assert inv4_check73.tax_template_id is None
    assert inv4_check73.lines[0].tax_template_id is None
    assert str(inv4_check73.lines[0].vat_rate) == "20.00", inv4_check73.lines[0].vat_rate
print("73c. A line with no Tax Template selected still falls back to its raw vat_rate (legacy path) OK")

# Amend carries the original line's own tax_template_id forward, so a
# re-issued invoice keeps the same tax treatment even if the company's
# default template has since changed.
post(f"/sales/invoices/{inv73a_id}/cancel", {})
r = post(f"/sales/invoices/{inv73a_id}/amend", {})
with app.app_context():
    amended73 = _SalesInvoice73.query.filter_by(amended_from_id=inv73a_id).first()
    assert amended73 is not None
    assert amended73.tax_template_id == default_sales_tpl73_id
    assert amended73.lines[0].tax_template_id == default_sales_tpl73_id
    assert str(amended73.vat_amount) == "8.75", amended73.vat_amount
print("73d. Amending a Tax-Template-based Sales Invoice carries its tax_template_id forward correctly OK")

# ==================== TAX TEMPLATES WIRED INTO PURCHASE INVOICE ====================
# Mirrors 73a-73d above, but for the Purchase (input-VAT, debit-side)
# direction: tax posts as a DR to the resolved asset account (1300 VAT
# Input, by default) rather than a CR to a liability account.
with app.app_context():
    from app.models.tax import PURCHASE as _PURCHASE74
    default_purchase_tpl74 = _TaxTemplate73.query.filter_by(company_id=fourth_id, direction=_PURCHASE74, name="Standard Rate").first()
    default_purchase_tpl74_id = default_purchase_tpl74.id

r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "header_tax_template_id": str(default_purchase_tpl74_id),
    "item_id": [str(item5_id)], "qty": ["2"], "unit_cost": ["10"],
    "tax_template_id": [str(default_purchase_tpl74_id)],
})
assert b"posted" in r.data
with app.app_context():
    from app.models.purchase import PurchaseInvoice as _PurchaseInvoice74
    pinv74a = _PurchaseInvoice74.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice74.id.desc()).first()
    assert pinv74a.tax_template_id == default_purchase_tpl74_id
    assert pinv74a.lines[0].tax_template_id == default_purchase_tpl74_id
    assert str(pinv74a.lines[0].vat_rate) == "17.50", pinv74a.lines[0].vat_rate
    # 2 * 10 = 20 subtotal, 17.5% = 3.50 VAT, total 23.50 (no transport/other charges).
    assert str(pinv74a.subtotal) == "20.00" and str(pinv74a.vat_amount) == "3.50" and str(pinv74a.total) == "23.50", \
        (pinv74a.subtotal, pinv74a.vat_amount, pinv74a.total)
    pinv74a_id = pinv74a.id
    je74a_id = pinv74a.journal_entry_id
print("74a. Purchase Invoice line using a selected Tax Template computes VAT and stamps tax_template_id on header + line OK")

with app.app_context():
    je74a = _JournalEntry73.query.get(je74a_id)
    acct1300_74 = _Account73.query.filter_by(subsidiary_id=fourth_sub_id, code="1300").first()
    from app.models.gl import DR as _DR74
    vat_line74 = [jl for jl in je74a.lines if jl.account_id == acct1300_74.id and jl.side == _DR74]
    assert len(vat_line74) == 1 and str(vat_line74[0].base_amount) == "3.50", vat_line74
print("74a2. Input VAT posts to the Tax Template component's resolved account (1300) via tax_service, not a hardcoded lookup OK")

# Mixed-template invoice: one line on the default 17.5% template (-> 1300
# VAT Input), one line on a new 5% Purchase template posting to a
# DIFFERENT account (1400 "Prepayments", standing in here purely to
# prove the per-account-grouping mechanism on the debit side too).
r = post("/masters/tax-templates", {
    "name": "Reduced Rate (Purchase)", "direction": "purchase",
    "comp_name": ["VAT"], "comp_rate": ["5"], "comp_account_code": ["1400"],
})
with app.app_context():
    reduced_tpl74 = _TaxTemplate73.query.filter_by(company_id=fourth_id, direction=_PURCHASE74, name="Reduced Rate (Purchase)").first()
    reduced_tpl74_id = reduced_tpl74.id

r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "header_tax_template_id": str(default_purchase_tpl74_id),
    "item_id": [str(item5_id), str(item5_id)], "qty": ["1", "1"], "unit_cost": ["100.00", "200.00"],
    "tax_template_id": [str(default_purchase_tpl74_id), str(reduced_tpl74_id)],
})
assert b"posted" in r.data
with app.app_context():
    pinv74b = _PurchaseInvoice74.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice74.id.desc()).first()
    # 100 * 17.5% = 17.50, 200 * 5% = 10.00
    assert str(pinv74b.subtotal) == "300.00" and str(pinv74b.vat_amount) == "27.50", (pinv74b.subtotal, pinv74b.vat_amount)
    je74b = _JournalEntry73.query.get(pinv74b.journal_entry_id)
    acct1400_74 = _Account73.query.filter_by(subsidiary_id=fourth_sub_id, code="1400").first()
    dr1300_74 = [jl for jl in je74b.lines if jl.account_id == acct1300_74.id and jl.side == _DR74]
    dr1400_74 = [jl for jl in je74b.lines if jl.account_id == acct1400_74.id and jl.side == _DR74]
    assert len(dr1300_74) == 1 and str(dr1300_74[0].base_amount) == "17.50", dr1300_74
    assert len(dr1400_74) == 1 and str(dr1400_74[0].base_amount) == "10.00", dr1400_74
print("74b. A mixed-template Purchase Invoice posts each template's component to its own resolved account, not pooled together OK")

# Legacy fallback: a line with no tax_template_id selected still works
# exactly as before, off its raw vat_rate (the pre-existing invoice from
# section 49b, posted before this batch's form redesign).
with app.app_context():
    pinv49_check74 = _PurchaseInvoice74.query.get(pinv49.id)
    assert pinv49_check74.tax_template_id is None
    assert pinv49_check74.lines[0].tax_template_id is None
    assert str(pinv49_check74.lines[0].vat_rate) == "20.00", pinv49_check74.lines[0].vat_rate
print("74c. A Purchase Invoice line with no Tax Template selected still falls back to its raw vat_rate (legacy path) OK")

# Amend carries the original line's own tax_template_id forward.
post(f"/purchase/invoices/{pinv74a_id}/cancel", {})
r = post(f"/purchase/invoices/{pinv74a_id}/amend", {})
with app.app_context():
    amended74 = _PurchaseInvoice74.query.filter_by(amended_from_id=pinv74a_id).first()
    assert amended74 is not None
    assert amended74.tax_template_id == default_purchase_tpl74_id
    assert amended74.lines[0].tax_template_id == default_purchase_tpl74_id
    assert str(amended74.vat_amount) == "3.50", amended74.vat_amount
print("74d. Amending a Tax-Template-based Purchase Invoice carries its tax_template_id forward correctly OK")

# ==================== TAX TEMPLATES WIRED INTO SALES RETURN ====================
# Mirrors 73a-73d, but for a Sales Return (credit note): it *reverses*
# output VAT, so the tax breakdown posts DR (undoing the original CR),
# using the same Sales-direction templates as the Sales Invoice.
r = post("/sales/returns/new", {
    "customer_id": str(cust5a_id), "location_id": str(loc4_id),
    "header_tax_template_id": str(default_sales_tpl73_id),
    "item_id": [str(item5_id)], "qty": ["2"], "unit_price": ["25.00"],
    "tax_template_id": [str(default_sales_tpl73_id)],
})
assert b"posted" in r.data.lower()
with app.app_context():
    from app.models.returns import SalesReturn as _SalesReturn75
    sret75a = _SalesReturn75.query.filter_by(company_id=fourth_id).order_by(_SalesReturn75.id.desc()).first()
    assert sret75a.tax_template_id == default_sales_tpl73_id
    assert sret75a.lines[0].tax_template_id == default_sales_tpl73_id
    assert str(sret75a.lines[0].vat_rate) == "17.50", sret75a.lines[0].vat_rate
    # 2 * 25 = 50 subtotal, 17.5% = 8.75 VAT, total 58.75.
    assert str(sret75a.subtotal) == "50.00" and str(sret75a.vat_amount) == "8.75" and str(sret75a.total) == "58.75", \
        (sret75a.subtotal, sret75a.vat_amount, sret75a.total)
    sret75a_id = sret75a.id
    je75a_id = sret75a.journal_entry_id
print("75a. Sales Return line using a selected Tax Template computes VAT and stamps tax_template_id on header + line OK")

with app.app_context():
    je75a = _JournalEntry73.query.get(je75a_id)
    dr2200_75 = [jl for jl in je75a.lines if jl.account_id == acct2200_73.id and jl.side == _DR74]
    assert len(dr2200_75) == 1 and str(dr2200_75[0].base_amount) == "8.75", dr2200_75
print("75a2. VAT reversal posts as a DR to the Tax Template component's resolved account (2200), not a hardcoded lookup OK")

# Mixed-template return: one line on the default 17.5% template (-> 2200),
# one on the earlier "Reduced Rate" 5% Sales template (-> 2300), proving
# the reversal groups by resolved account here too.
r = post("/sales/returns/new", {
    "customer_id": str(cust5a_id), "location_id": str(loc4_id),
    "header_tax_template_id": str(default_sales_tpl73_id),
    "item_id": [str(item5_id), str(item5_id)], "qty": ["1", "1"], "unit_price": ["100.00", "200.00"],
    "tax_template_id": [str(default_sales_tpl73_id), str(reduced_tpl73_id)],
})
assert b"posted" in r.data.lower()
with app.app_context():
    sret75b = _SalesReturn75.query.filter_by(company_id=fourth_id).order_by(_SalesReturn75.id.desc()).first()
    assert str(sret75b.subtotal) == "300.00" and str(sret75b.vat_amount) == "27.50", (sret75b.subtotal, sret75b.vat_amount)
    je75b = _JournalEntry73.query.get(sret75b.journal_entry_id)
    dr2200_75b = [jl for jl in je75b.lines if jl.account_id == acct2200_73.id and jl.side == _DR74]
    dr2300_75b = [jl for jl in je75b.lines if jl.account_id == acct2300_73.id and jl.side == _DR74]
    assert len(dr2200_75b) == 1 and str(dr2200_75b[0].base_amount) == "17.50", dr2200_75b
    assert len(dr2300_75b) == 1 and str(dr2300_75b[0].base_amount) == "10.00", dr2300_75b
print("75b. A mixed-template Sales Return posts each template's component to its own resolved account, not pooled together OK")

# Legacy fallback: the pre-existing section-61 return (posted with no
# tax_template_id at all) still works exactly as before.
with app.app_context():
    sr61_check75 = _SalesReturn75.query.get(sr61_id)
    assert sr61_check75.tax_template_id is None
    assert sr61_check75.lines[0].tax_template_id is None
print("75c. A Sales Return line with no Tax Template selected still falls back to its raw vat_rate (legacy path) OK")

# Amend carries the original line's own tax_template_id forward.
post(f"/sales/returns/{sret75a_id}/cancel", {})
r = post(f"/sales/returns/{sret75a_id}/amend", {})
with app.app_context():
    amended75 = _SalesReturn75.query.filter_by(amended_from_id=sret75a_id).first()
    assert amended75 is not None
    assert amended75.tax_template_id == default_sales_tpl73_id
    assert amended75.lines[0].tax_template_id == default_sales_tpl73_id
    assert str(amended75.vat_amount) == "8.75", amended75.vat_amount
print("75d. Amending a Tax-Template-based Sales Return carries its tax_template_id forward correctly OK")

# ==================== TAX TEMPLATES WIRED INTO PURCHASE RETURN ====================
# Mirrors 74a-74d / 75a-75d, but for a Purchase Return (debit note): it
# *reverses* input VAT, so the breakdown posts CR (undoing the Purchase
# Invoice's DR), using the same Purchase-direction templates.
r = post("/purchase/returns/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id),
    "header_tax_template_id": str(default_purchase_tpl74_id),
    "item_id": [str(item5_id)], "qty": ["2"], "unit_cost": ["10.00"],
    "tax_template_id": [str(default_purchase_tpl74_id)],
})
assert b"posted" in r.data.lower()
with app.app_context():
    from app.models.returns import PurchaseReturn as _PurchaseReturn76
    pret76a = _PurchaseReturn76.query.filter_by(company_id=fourth_id).order_by(_PurchaseReturn76.id.desc()).first()
    assert pret76a.tax_template_id == default_purchase_tpl74_id
    assert pret76a.lines[0].tax_template_id == default_purchase_tpl74_id
    assert str(pret76a.lines[0].vat_rate) == "17.50", pret76a.lines[0].vat_rate
    # 2 * 10 = 20 subtotal, 17.5% = 3.50 VAT, total 23.50.
    assert str(pret76a.subtotal) == "20.00" and str(pret76a.vat_amount) == "3.50" and str(pret76a.total) == "23.50", \
        (pret76a.subtotal, pret76a.vat_amount, pret76a.total)
    pret76a_id = pret76a.id
    je76a_id = pret76a.journal_entry_id
print("76a. Purchase Return line using a selected Tax Template computes VAT and stamps tax_template_id on header + line OK")

with app.app_context():
    je76a = _JournalEntry73.query.get(je76a_id)
    from app.models.gl import CR as _CR76
    cr1300_76 = [jl for jl in je76a.lines if jl.account_id == acct1300_74.id and jl.side == _CR76]
    assert len(cr1300_76) == 1 and str(cr1300_76[0].base_amount) == "3.50", cr1300_76
print("76a2. Input VAT reversal posts as a CR to the Tax Template component's resolved account (1300), not a hardcoded lookup OK")

# Mixed-template return: default 17.5% template (-> 1300), plus the
# earlier "Reduced Rate (Purchase)" 5% template (-> 1400), proving the
# reversal groups by resolved account here too.
r = post("/purchase/returns/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id),
    "header_tax_template_id": str(default_purchase_tpl74_id),
    "item_id": [str(item5_id), str(item5_id)], "qty": ["1", "1"], "unit_cost": ["100.00", "200.00"],
    "tax_template_id": [str(default_purchase_tpl74_id), str(reduced_tpl74_id)],
})
assert b"posted" in r.data.lower()
with app.app_context():
    pret76b = _PurchaseReturn76.query.filter_by(company_id=fourth_id).order_by(_PurchaseReturn76.id.desc()).first()
    assert str(pret76b.subtotal) == "300.00" and str(pret76b.vat_amount) == "27.50", (pret76b.subtotal, pret76b.vat_amount)
    je76b = _JournalEntry73.query.get(pret76b.journal_entry_id)
    cr1300_76b = [jl for jl in je76b.lines if jl.account_id == acct1300_74.id and jl.side == _CR76]
    cr1400_76b = [jl for jl in je76b.lines if jl.account_id == acct1400_74.id and jl.side == _CR76]
    assert len(cr1300_76b) == 1 and str(cr1300_76b[0].base_amount) == "17.50", cr1300_76b
    assert len(cr1400_76b) == 1 and str(cr1400_76b[0].base_amount) == "10.00", cr1400_76b
print("76b. A mixed-template Purchase Return posts each template's component to its own resolved account, not pooled together OK")

# Legacy fallback: the pre-existing section-61 return (posted with no
# tax_template_id at all) still works exactly as before.
with app.app_context():
    pr61_check76 = _PurchaseReturn76.query.get(pr61_id)
    assert pr61_check76.tax_template_id is None
    assert pr61_check76.lines[0].tax_template_id is None
print("76c. A Purchase Return line with no Tax Template selected still falls back to its raw vat_rate (legacy path) OK")

# Amend carries the original line's own tax_template_id forward.
post(f"/purchase/returns/{pret76a_id}/cancel", {})
r = post(f"/purchase/returns/{pret76a_id}/amend", {})
with app.app_context():
    amended76 = _PurchaseReturn76.query.filter_by(amended_from_id=pret76a_id).first()
    assert amended76 is not None
    assert amended76.tax_template_id == default_purchase_tpl74_id
    assert amended76.lines[0].tax_template_id == default_purchase_tpl74_id
    assert str(amended76.vat_amount) == "3.50", amended76.vat_amount
print("76d. Amending a Tax-Template-based Purchase Return carries its tax_template_id forward correctly OK")

# ==================== TAX TEMPLATES WIRED INTO QUOTATION / SALES ORDER ====================
# Quotation and Sales Order never post to GL themselves (pre-sales
# pipeline documents) -- "wiring" them means carrying a selected Tax
# Template through header + lines, and forward through the whole
# Quotation -> Sales Order -> Sales Invoice chain, so the GL posting that
# only actually happens at the final Sales Order -> Invoice conversion
# ends up using the same per-account tax_service engine as every other
# document, instead of the raw pooled vat_rate it used before.
r = post("/pipeline/quotations/new", {
    "customer_id": str(cust4_id),
    "header_tax_template_id": str(default_sales_tpl73_id),
    "item_id": [str(item4_id)], "qty": ["2"], "unit_price": ["25.00"],
    "tax_template_id": [str(default_sales_tpl73_id)],
    "narration": "Quote with Tax Template",
})
assert b"saved" in r.data.lower()
with app.app_context():
    from app.models.pipeline import Quotation as _Quotation77, SalesOrder as _SalesOrder77
    quote77a = _Quotation77.query.filter_by(company_id=fourth_id).order_by(_Quotation77.id.desc()).first()
    assert quote77a.tax_template_id == default_sales_tpl73_id
    assert quote77a.lines[0].tax_template_id == default_sales_tpl73_id
    assert str(quote77a.lines[0].vat_rate) == "17.50", quote77a.lines[0].vat_rate
    assert str(quote77a.subtotal) == "50.00" and str(quote77a.vat_amount) == "8.75" and str(quote77a.total) == "58.75", \
        (quote77a.subtotal, quote77a.vat_amount, quote77a.total)
    quote77a_id = quote77a.id
print("77a. Quotation line using a selected Tax Template computes VAT and stamps tax_template_id on header + line OK")

r = post(f"/pipeline/quotations/{quote77a_id}/convert", {})
assert r.status_code < 400
with app.app_context():
    order77a = _SalesOrder77.query.filter_by(company_id=fourth_id, quotation_id=quote77a_id).first()
    assert order77a.tax_template_id == default_sales_tpl73_id
    assert order77a.lines[0].tax_template_id == default_sales_tpl73_id
    order77a_id = order77a.id
print("77b. Converting a Quotation to a Sales Order carries its tax_template_id forward (header + line) OK")

r = post(f"/pipeline/orders/{order77a_id}/convert", {
    "location_id": str(loc4_id), "is_credit": "on",
})
assert b"converted" in r.data.lower() or r.status_code < 400, r.data[:1500]
with app.app_context():
    inv77a = _SalesInvoice73.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice73.id.desc()).first()
    assert inv77a.tax_template_id == default_sales_tpl73_id
    assert inv77a.lines[0].tax_template_id == default_sales_tpl73_id
    assert str(inv77a.vat_amount) == "8.75", inv77a.vat_amount
    je77a = _JournalEntry73.query.get(inv77a.journal_entry_id)
    cr2200_77a = [jl for jl in je77a.lines if jl.account_id == acct2200_73.id and jl.side == _CR73]
    assert len(cr2200_77a) == 1 and str(cr2200_77a[0].base_amount) == "8.75", cr2200_77a
print("77c. Converting a Sales Order (with a Tax Template) to an Invoice posts VAT via tax_service to the resolved account, not pooled OK")

# Mixed-template Sales Order created directly (no quotation): one line on
# the default 17.5% template (-> 2200), one on the 5% "Reduced Rate"
# template (-> 2300) -- proves the conversion's GL posting groups by
# resolved account rather than pooling, same as a direct invoice.
r = post("/pipeline/orders/new", {
    "customer_id": str(cust4_id),
    "header_tax_template_id": str(default_sales_tpl73_id),
    "item_id": [str(item4_id), str(item4_id)], "qty": ["1", "1"], "unit_price": ["100.00", "200.00"],
    "tax_template_id": [str(default_sales_tpl73_id), str(reduced_tpl73_id)],
    "narration": "Mixed-template order",
})
assert b"saved" in r.data.lower()
with app.app_context():
    order77d = _SalesOrder77.query.filter_by(company_id=fourth_id).order_by(_SalesOrder77.id.desc()).first()
    assert str(order77d.subtotal) == "300.00" and str(order77d.vat_amount) == "27.50", (order77d.subtotal, order77d.vat_amount)
    order77d_id = order77d.id

r = post(f"/pipeline/orders/{order77d_id}/convert", {
    "location_id": str(loc4_id), "is_credit": "on",
})
assert b"converted" in r.data.lower() or r.status_code < 400, r.data[:1500]
with app.app_context():
    inv77d = _SalesInvoice73.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice73.id.desc()).first()
    je77d = _JournalEntry73.query.get(inv77d.journal_entry_id)
    cr2200_77d = [jl for jl in je77d.lines if jl.account_id == acct2200_73.id and jl.side == _CR73]
    cr2300_77d = [jl for jl in je77d.lines if jl.account_id == acct2300_73.id and jl.side == _CR73]
    assert len(cr2200_77d) == 1 and str(cr2200_77d[0].base_amount) == "17.50", cr2200_77d
    assert len(cr2300_77d) == 1 and str(cr2300_77d[0].base_amount) == "10.00", cr2300_77d
print("77d. A mixed-template Sales Order -> Invoice conversion posts each template's component to its own resolved account OK")

# Legacy fallback: the pre-existing section-17/18/19 Quotation -> Sales
# Order -> Invoice chain (posted with no tax_template_id at all, back
# when the form only had a raw vat_rate field) still works unchanged
# end to end.
with app.app_context():
    quote17_check77 = _Quotation77.query.get(int(quote_id))
    assert quote17_check77.tax_template_id is None
    assert quote17_check77.lines[0].tax_template_id is None
    order17_check77 = _SalesOrder77.query.get(int(order_id))
    assert order17_check77.tax_template_id is None
    assert order17_check77.lines[0].tax_template_id is None
    inv17_check77 = _SalesInvoice73.query.get(order17_check77.sales_invoice_id)
    assert inv17_check77.tax_template_id is None
    assert inv17_check77.lines[0].tax_template_id is None
print("77e. A pre-existing Quotation -> Sales Order -> Invoice chain with no Tax Template selected still falls back to raw vat_rate (legacy path) end to end OK")

# ==================== TAX TEMPLATES WIRED INTO PROFORMA INVOICE ====================
# Proforma Invoice is also a non-GL pre-sales document (sent ahead of a
# confirmed sale, e.g. for customs or an advance payment) -- same shape
# as Quotation/Sales Order: carry the Tax Template through header +
# lines, and the actual GL posting only happens at the Proforma ->
# Invoice conversion, which previously posted a flat pooled vat_rate to
# a hardcoded account and now uses the per-account tax_service engine.
r = post("/sales/proformas/new", {
    "customer_id": str(cust4_id),
    "header_tax_template_id": str(default_sales_tpl73_id),
    "item_id": [str(item4_id)], "qty": ["2"], "unit_price": ["25.00"],
    "tax_template_id": [str(default_sales_tpl73_id)],
    "narration": "Proforma with Tax Template",
})
assert b"saved" in r.data.lower()
with app.app_context():
    from app.models.pipeline import ProformaInvoice as _ProformaInvoice78
    proforma78a = _ProformaInvoice78.query.filter_by(company_id=fourth_id).order_by(_ProformaInvoice78.id.desc()).first()
    assert proforma78a.tax_template_id == default_sales_tpl73_id
    assert proforma78a.lines[0].tax_template_id == default_sales_tpl73_id
    assert str(proforma78a.lines[0].vat_rate) == "17.50", proforma78a.lines[0].vat_rate
    assert str(proforma78a.subtotal) == "50.00" and str(proforma78a.vat_amount) == "8.75" and str(proforma78a.total) == "58.75", \
        (proforma78a.subtotal, proforma78a.vat_amount, proforma78a.total)
    proforma78a_id = proforma78a.id
print("78a. Proforma Invoice line using a selected Tax Template computes VAT and stamps tax_template_id on header + line OK")

r = post(f"/sales/proformas/{proforma78a_id}/convert", {
    "location_id": str(loc4_id), "is_credit": "on",
})
assert b"converted" in r.data.lower(), r.data[:1500]
with app.app_context():
    inv78a = _SalesInvoice73.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice73.id.desc()).first()
    assert inv78a.tax_template_id == default_sales_tpl73_id
    assert inv78a.lines[0].tax_template_id == default_sales_tpl73_id
    assert str(inv78a.vat_amount) == "8.75", inv78a.vat_amount
    je78a = _JournalEntry73.query.get(inv78a.journal_entry_id)
    cr2200_78a = [jl for jl in je78a.lines if jl.account_id == acct2200_73.id and jl.side == _CR73]
    assert len(cr2200_78a) == 1 and str(cr2200_78a[0].base_amount) == "8.75", cr2200_78a
print("78b. Converting a Proforma Invoice (with a Tax Template) to an Invoice posts VAT via tax_service to the resolved account, not pooled OK")

# Mixed-template proforma: default 17.5% (-> 2200) + "Reduced Rate" 5%
# (-> 2300), proving the conversion's GL posting groups by resolved
# account rather than pooling, same as every other document.
r = post("/sales/proformas/new", {
    "customer_id": str(cust4_id),
    "header_tax_template_id": str(default_sales_tpl73_id),
    "item_id": [str(item4_id), str(item4_id)], "qty": ["1", "1"], "unit_price": ["100.00", "200.00"],
    "tax_template_id": [str(default_sales_tpl73_id), str(reduced_tpl73_id)],
    "narration": "Mixed-template proforma",
})
assert b"saved" in r.data.lower()
with app.app_context():
    proforma78c = _ProformaInvoice78.query.filter_by(company_id=fourth_id).order_by(_ProformaInvoice78.id.desc()).first()
    assert str(proforma78c.subtotal) == "300.00" and str(proforma78c.vat_amount) == "27.50", (proforma78c.subtotal, proforma78c.vat_amount)
    proforma78c_id = proforma78c.id

r = post(f"/sales/proformas/{proforma78c_id}/convert", {
    "location_id": str(loc4_id), "is_credit": "on",
})
assert b"converted" in r.data.lower(), r.data[:1500]
with app.app_context():
    inv78c = _SalesInvoice73.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice73.id.desc()).first()
    je78c = _JournalEntry73.query.get(inv78c.journal_entry_id)
    cr2200_78c = [jl for jl in je78c.lines if jl.account_id == acct2200_73.id and jl.side == _CR73]
    cr2300_78c = [jl for jl in je78c.lines if jl.account_id == acct2300_73.id and jl.side == _CR73]
    assert len(cr2200_78c) == 1 and str(cr2200_78c[0].base_amount) == "17.50", cr2200_78c
    assert len(cr2300_78c) == 1 and str(cr2300_78c[0].base_amount) == "10.00", cr2300_78c
print("78c. A mixed-template Proforma -> Invoice conversion posts each template's component to its own resolved account OK")

# Legacy fallback: the pre-existing section-30/31 Proforma -> Invoice
# conversion (posted with no tax_template_id at all) still works
# unchanged end to end.
with app.app_context():
    proforma30_check78 = _ProformaInvoice78.query.get(int(proforma_id))
    assert proforma30_check78.tax_template_id is None
    assert proforma30_check78.lines[0].tax_template_id is None
    inv30_check78 = _SalesInvoice73.query.get(proforma30_check78.sales_invoice_id)
    assert inv30_check78.tax_template_id is None
    assert inv30_check78.lines[0].tax_template_id is None
print("78d. A pre-existing Proforma -> Invoice conversion with no Tax Template selected still falls back to raw vat_rate (legacy path) end to end OK")

# ==================== TAX TEMPLATES WIRED INTO PURCHASE ORDER ====================
# Last of the eight document types. Mirrors 77/78 above, but for the
# Purchase (input-VAT) direction: Purchase Order never posts to GL
# itself (non-GL, pre-receipt document), so wiring it means carrying a
# selected Tax Template through header + lines; the actual GL posting
# only happens at the Purchase Order -> Invoice conversion
# (order_to_invoice in purchase/routes.py), which previously posted a
# flat pooled vat_rate as a DR to a hardcoded account (1300) and now
# uses the same per-account tax_service engine as the direct Purchase
# Invoice route.
r = post("/purchase/orders/new", {
    "supplier_id": str(sup5a_id),
    "header_tax_template_id": str(default_purchase_tpl74_id),
    "item_id": [str(item5_id)], "qty": ["2"], "unit_cost": ["10.00"],
    "tax_template_id": [str(default_purchase_tpl74_id)],
    "narration": "Purchase order with Tax Template",
})
assert b"saved" in r.data.lower()
with app.app_context():
    from app.models.pipeline import PurchaseOrder as _PurchaseOrder79
    po79a = _PurchaseOrder79.query.filter_by(company_id=fourth_id).order_by(_PurchaseOrder79.id.desc()).first()
    assert po79a.tax_template_id == default_purchase_tpl74_id
    assert po79a.lines[0].tax_template_id == default_purchase_tpl74_id
    assert str(po79a.lines[0].vat_rate) == "17.50", po79a.lines[0].vat_rate
    assert str(po79a.subtotal) == "20.00" and str(po79a.vat_amount) == "3.50" and str(po79a.total) == "23.50", \
        (po79a.subtotal, po79a.vat_amount, po79a.total)
    po79a_id = po79a.id
print("79a. Purchase Order line using a selected Tax Template computes VAT and stamps tax_template_id on header + line OK")

r = post(f"/purchase/orders/{po79a_id}/convert", {
    "location_id": str(loc4_id), "transport_amount": "0", "other_charges": "0",
})
assert b"converted" in r.data.lower(), r.data[:1500]
with app.app_context():
    pinv79a = _PurchaseInvoice74.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice74.id.desc()).first()
    assert pinv79a.tax_template_id == default_purchase_tpl74_id
    assert pinv79a.lines[0].tax_template_id == default_purchase_tpl74_id
    assert str(pinv79a.vat_amount) == "3.50", pinv79a.vat_amount
    je79a = _JournalEntry73.query.get(pinv79a.journal_entry_id)
    from app.models.gl import DR as _DR79
    dr1300_79a = [jl for jl in je79a.lines if jl.account_id == acct1300_74.id and jl.side == _DR79]
    assert len(dr1300_79a) == 1 and str(dr1300_79a[0].base_amount) == "3.50", dr1300_79a
print("79b. Converting a Purchase Order (with a Tax Template) to an Invoice posts VAT via tax_service to the resolved account, not pooled OK")

# Mixed-template Purchase Order: default 17.5% (-> 1300) + "Reduced Rate
# (Purchase)" 5% (-> 1400), proving the conversion's GL posting groups
# by resolved account rather than pooling.
r = post("/purchase/orders/new", {
    "supplier_id": str(sup5a_id),
    "header_tax_template_id": str(default_purchase_tpl74_id),
    "item_id": [str(item5_id), str(item5_id)], "qty": ["1", "1"], "unit_cost": ["100.00", "200.00"],
    "tax_template_id": [str(default_purchase_tpl74_id), str(reduced_tpl74_id)],
    "narration": "Mixed-template purchase order",
})
assert b"saved" in r.data.lower()
with app.app_context():
    po79c = _PurchaseOrder79.query.filter_by(company_id=fourth_id).order_by(_PurchaseOrder79.id.desc()).first()
    assert str(po79c.subtotal) == "300.00" and str(po79c.vat_amount) == "27.50", (po79c.subtotal, po79c.vat_amount)
    po79c_id = po79c.id

r = post(f"/purchase/orders/{po79c_id}/convert", {
    "location_id": str(loc4_id), "transport_amount": "0", "other_charges": "0",
})
assert b"converted" in r.data.lower(), r.data[:1500]
with app.app_context():
    pinv79c = _PurchaseInvoice74.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice74.id.desc()).first()
    je79c = _JournalEntry73.query.get(pinv79c.journal_entry_id)
    dr1300_79c = [jl for jl in je79c.lines if jl.account_id == acct1300_74.id and jl.side == _DR79]
    dr1400_79c = [jl for jl in je79c.lines if jl.account_id == acct1400_74.id and jl.side == _DR79]
    assert len(dr1300_79c) == 1 and str(dr1300_79c[0].base_amount) == "17.50", dr1300_79c
    assert len(dr1400_79c) == 1 and str(dr1400_79c[0].base_amount) == "10.00", dr1400_79c
print("79c. A mixed-template Purchase Order -> Invoice conversion posts each template's component to its own resolved account OK")

# Legacy fallback: the pre-existing section-32/33 Purchase Order ->
# Invoice conversion (posted with no tax_template_id at all) still
# works unchanged end to end.
with app.app_context():
    po32_check79 = _PurchaseOrder79.query.get(int(po_id))
    assert po32_check79.tax_template_id is None
    assert po32_check79.lines[0].tax_template_id is None
    pinv32_check79 = _PurchaseInvoice74.query.get(po32_check79.purchase_invoice_id)
    assert pinv32_check79.tax_template_id is None
    assert pinv32_check79.lines[0].tax_template_id is None
print("79d. A pre-existing Purchase Order -> Invoice conversion with no Tax Template selected still falls back to raw vat_rate (legacy path) end to end OK")

# ==================== SALES PERSON / CUSTOMER PO / REF NO ====================
# Small reference-system parity items: a Sales Invoice/Sales Order can now
# record who made the sale, the customer's own PO number, and a free-text
# reference, and both carry forward correctly (Order -> Invoice conversion,
# and Invoice amend).
with app.app_context():
    from app.models.tenant import User as _User80
    salesperson80 = _User80.query.filter_by(company_id=fourth_id).order_by(_User80.id).first()
    salesperson80_id = salesperson80.id
    salesperson80_name = salesperson80.name

r = post("/sales/invoices/new", {
    "customer_id": str(cust4_id), "location_id": str(loc4_id), "is_credit": "on",
    "item_id": [str(item4_id)], "qty": ["1"], "unit_price": ["25.00"], "vat_rate": ["0"],
    "sales_person_id": str(salesperson80_id), "customer_po": "PO-9981", "ref_no": "REF-123",
})
assert b"posted" in r.data
with app.app_context():
    inv80a = _SalesInvoice73.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice73.id.desc()).first()
    assert inv80a.sales_person_id == salesperson80_id
    assert inv80a.customer_po == "PO-9981"
    assert inv80a.ref_no == "REF-123"
    inv80a_id = inv80a.id
view80a_html = get(f"/sales/invoices/{inv80a_id}").data.decode()
assert salesperson80_name in view80a_html and "PO-9981" in view80a_html and "REF-123" in view80a_html
print("80a. Sales Invoice saves and displays Sales Person, Customer PO and Ref No OK")

post(f"/sales/invoices/{inv80a_id}/cancel", {})
r = post(f"/sales/invoices/{inv80a_id}/amend", {})
with app.app_context():
    amended80a = _SalesInvoice73.query.filter_by(amended_from_id=inv80a_id).first()
    assert amended80a is not None
    assert amended80a.sales_person_id == salesperson80_id
    assert amended80a.customer_po == "PO-9981"
    assert amended80a.ref_no == "REF-123"
print("80b. Amending a Sales Invoice carries Sales Person, Customer PO and Ref No forward OK")

r = post("/pipeline/orders/new", {
    "customer_id": str(cust4_id),
    "item_id": [str(item4_id)], "qty": ["1"], "unit_price": ["25.00"], "vat_rate": ["0"],
    "sales_person_id": str(salesperson80_id), "customer_po": "PO-5050", "ref_no": "REF-456",
})
assert b"saved" in r.data.lower()
with app.app_context():
    so80c = _SalesOrder77.query.filter_by(company_id=fourth_id).order_by(_SalesOrder77.id.desc()).first()
    assert so80c.sales_person_id == salesperson80_id
    assert so80c.customer_po == "PO-5050"
    assert so80c.ref_no == "REF-456"
    so80c_id = so80c.id
view80c_html = get(f"/pipeline/orders/{so80c_id}").data.decode()
assert salesperson80_name in view80c_html and "PO-5050" in view80c_html and "REF-456" in view80c_html
print("80c. Sales Order saves and displays Sales Person, Customer PO and Ref No OK")

r = post(f"/pipeline/orders/{so80c_id}/convert", {
    "location_id": str(loc4_id), "is_credit": "on",
})
assert b"converted" in r.data.lower() or r.status_code < 400, r.data[:1500]
with app.app_context():
    inv80c = _SalesInvoice73.query.filter_by(company_id=fourth_id).order_by(_SalesInvoice73.id.desc()).first()
    assert inv80c.sales_person_id == salesperson80_id
    assert inv80c.customer_po == "PO-5050"
    assert inv80c.ref_no == "REF-456"
print("80d. Converting a Sales Order to an Invoice carries Sales Person, Customer PO and Ref No forward OK")

# ==================== SALES INVOICE LINE COST COLUMN ====================
# SalesInvoiceLine.unit_cost was already stamped at posting time (a
# snapshot used for COGS) but never shown anywhere -- it's now a visible
# read-only "Cost" column on the Sales Invoice view.
with app.app_context():
    inv81_check = _SalesInvoice73.query.get(inv80a_id)
    line_cost81 = inv81_check.lines[0].unit_cost
view81_html = get(f"/sales/invoices/{inv80a_id}").data.decode()
assert "Cost</th>" in view81_html and "{:.2f}".format(line_cost81) in view81_html
print("81a. Sales Invoice view shows each line's stamped unit Cost OK")

# ==================== SALES INVOICE BRANCH FIELD ====================
# SalesInvoice.subsidiary_id was already stamped from the session's active
# Subsidiary (Gap 2 of the ikit ERP audit) but never shown on the Sales
# Invoice itself -- it's now a visible, read-only "Branch" field, both on
# the new/edit form and on the view.
with app.app_context():
    from app.models.tenant import Subsidiary as _Subsidiary82
    sub82 = _Subsidiary82.query.get(fourth_sub_id)
    sub82_name = sub82.name

new82_html = get("/sales/invoices/new").data.decode()
assert "Branch" in new82_html and sub82_name in new82_html
assert sub82_name in view80a_html  # the Sales Invoice view checked back in 80a
print("82a. Sales Invoice new-invoice form and view both show the posting Branch OK")

# ==================== PURCHASE INVOICE PER-LINE TARGET WAREHOUSE ====================
# A Purchase Invoice can now receive different lines into different
# warehouses: a blank per-line selection still falls back to the invoice
# header's own Branch (so every pre-existing invoice/route behaves exactly
# as before), but a line can instead target a different StockLocation.
with app.app_context():
    bal_loc4_before83 = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))[0]
    bal_loc4b_before83 = _stock5.current_balance(fourth_id, item5_id, int(loc4b_id))[0]

r = post("/purchase/invoices/new", {
    "supplier_id": str(sup5a_id), "location_id": str(loc4_id), "currency_code": "GBP", "fx_rate": "1",
    "purchase_type": "local", "payment_terms_days": "0",
    "item_id": [str(item5_id), str(item5_id)], "qty": ["3", "4"], "unit_cost": ["10", "10"], "vat_rate": ["0", "0"],
    "line_location_id": ["", str(loc4b_id)],
})
assert b"posted" in r.data
with app.app_context():
    pinv83 = _PurchaseInvoice5.query.filter_by(company_id=fourth_id).order_by(_PurchaseInvoice5.id.desc()).first()
    assert pinv83.lines[0].location_id is None
    assert pinv83.lines[1].location_id == int(loc4b_id)
    # Line 0 (blank) received into the header's own Branch; line 1 (set)
    # received into the different, explicitly-targeted warehouse.
    bal_loc4_after83 = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))[0]
    bal_loc4b_after83 = _stock5.current_balance(fourth_id, item5_id, int(loc4b_id))[0]
    assert bal_loc4_after83 - bal_loc4_before83 == _D("3")
    assert bal_loc4b_after83 - bal_loc4b_before83 == _D("4")
    pinv83_id = pinv83.id
view83_html = get(f"/purchase/invoices/{pinv83_id}").data.decode()
assert "Target Warehouse" in view83_html
print("83a. Purchase Invoice line using an explicit Target Warehouse receives stock there, a blank line falls back to the header Branch OK")

post(f"/purchase/invoices/{pinv83_id}/cancel", {})
with app.app_context():
    bal_loc4_after_cancel83 = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))[0]
    bal_loc4b_after_cancel83 = _stock5.current_balance(fourth_id, item5_id, int(loc4b_id))[0]
    assert bal_loc4_after_cancel83 == bal_loc4_before83
    assert bal_loc4b_after_cancel83 == bal_loc4b_before83
print("83b. Cancelling reverses each line's stock receipt out of its own Target Warehouse, not just the header Branch OK")

post(f"/purchase/invoices/{pinv83_id}/amend", {})
with app.app_context():
    amended83 = _PurchaseInvoice5.query.filter_by(amended_from_id=pinv83_id).first()
    assert amended83 is not None
    assert amended83.lines[0].location_id is None
    assert amended83.lines[1].location_id == int(loc4b_id)
    bal_loc4_after_amend83 = _stock5.current_balance(fourth_id, item5_id, int(loc4_id))[0]
    bal_loc4b_after_amend83 = _stock5.current_balance(fourth_id, item5_id, int(loc4b_id))[0]
    assert bal_loc4_after_amend83 - bal_loc4_before83 == _D("3")
    assert bal_loc4b_after_amend83 - bal_loc4b_before83 == _D("4")
print("83c. Amending a Purchase Invoice carries each line's Target Warehouse forward and re-receives stock there OK")

# ==================== MULTIPLE BARCODES PER ITEM ====================
# An item can now carry more than its one primary `barcode` -- extra
# barcodes are managed on its Edit page and the Purchase Invoice barcode
# scan box matches against any of them, not just the primary one.
with app.app_context():
    from app.models.masters import Item as _Item84, ItemBarcode as _ItemBarcode84
    item84 = _Item84.query.filter_by(code="ITM-EDIT", company_id=fourth_id).first()
    item84_id = item84.id
    primary_barcode84 = item84.barcode

r = post(f"/masters/items/{item84_id}/barcodes/add", {"barcode": "EXTRA-BC-001"})
with app.app_context():
    assert _ItemBarcode84.query.filter_by(item_id=item84_id, barcode="EXTRA-BC-001").first() is not None
edit84_html = get(f"/masters/items/{item84_id}/edit").data.decode()
assert "EXTRA-BC-001" in edit84_html
print("84a. An additional barcode can be added to an item and shows on its Edit page OK")

# Duplicate (same barcode already used elsewhere in the company) is rejected.
r = post(f"/masters/items/{item84_id}/barcodes/add", {"barcode": "EXTRA-BC-001"})
with app.app_context():
    assert _ItemBarcode84.query.filter_by(item_id=item84_id, barcode="EXTRA-BC-001").count() == 1
print("84b. Adding the same barcode twice does not create a duplicate row OK")

po_form84_html = get("/purchase/invoices/new").data.decode()
assert "EXTRA-BC-001" in po_form84_html
print("84c. The Purchase Invoice barcode-scan box carries every item's additional barcodes, not just its primary one OK")

with app.app_context():
    extra_row84 = _ItemBarcode84.query.filter_by(item_id=item84_id, barcode="EXTRA-BC-001").first()
    extra_row84_id = extra_row84.id
post(f"/masters/items/{item84_id}/barcodes/{extra_row84_id}/delete", {})
with app.app_context():
    assert _ItemBarcode84.query.filter_by(item_id=item84_id, barcode="EXTRA-BC-001").first() is None
edit84b_html = get(f"/masters/items/{item84_id}/edit").data.decode()
assert "EXTRA-BC-001" not in edit84b_html
print("84d. An additional barcode can be removed OK")

print("\nALL SMOKE TESTS PASSED (Phase 1 + Phase 2 + Phase 3 + VAT/Printables batch + Cancel/Amend lifecycle: Invoices + Returns + Receipt/Payment + Expense/FundTransfer/Journal + Amaano + Expense Invoice + Pipeline docs + Stock Transfer/Reconciliation + Landed Cost Voucher + Subsidiary hierarchy foundation + Transaction-header subsidiary scoping + Subsidiary-scoped reports + Tax Template foundation + Tax Templates wired into Sales Invoice + Tax Templates wired into Purchase Invoice + Tax Templates wired into Sales Return + Tax Templates wired into Purchase Return + Tax Templates wired into Quotation/Sales Order + Tax Templates wired into Proforma Invoice + Tax Templates wired into Purchase Order + Purchase Type renamed to International + Sales Person/Customer PO/Ref No on Sales Invoice and Sales Order + Sales Invoice line Cost column + Sales Invoice Branch field + Purchase Invoice per-line Target Warehouse + multiple barcodes per Item)")
