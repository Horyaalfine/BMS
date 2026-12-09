"""Quick end-to-end smoke test using Flask's test client (no live server)."""
import re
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

# 3. Add an item
r = post("/masters/items", {
    "code": "ITM0001", "name": "Widget A", "unit": "pcs", "category": "Widgets",
    "cost_price": "10.00", "sale_price": "25.00", "reorder_level": "5",
})
assert b"Widget A" in r.data
print("3. Item OK")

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

item_id = _re.search(r'<option value="(\d+)" data-price="25.00">', html).group(1)
customer_id = _re.search(r'<option value="(\d+)">CUS0001', html).group(1)

# 7. Post opening balances: capital 10,000 into bank, give the depositor 2000
startup_html = get("/setup/startup").data.decode()
bank_acct_match = _re.search(r'name="acct_(\d+)"[^>]*>', startup_html)
# find bank account id (control_type bank) specifically by searching for "Bank Account" row
bank_id = _re.search(r'name="acct_(\d+)"[^>]*>[\s\S]{0,5}', startup_html)
# More reliable: parse the "Bank Account" label row
m = _re.search(r'Bank Account.*?name="acct_(\d+)"', startup_html, _re.S)
bank_id = m.group(1)
cap_m = _re.search(r"Owner&#39;s Capital.*?name=\"acct_(\d+)\"", startup_html, _re.S)
capital_id = cap_m.group(1)
dep_m = _re.search(r'DEP0001.*?name="dep_(\d+)"', startup_html, _re.S)
depositor_id = dep_m.group(1)

r = post("/setup/startup", {
    f"acct_{bank_id}": "10000", f"acct_{bank_id}_side": "dr",
    f"acct_{capital_id}": "8000", f"acct_{capital_id}_side": "cr",
    f"dep_{depositor_id}": "2000",
})
print("7. Opening balances posted")

# 8. Purchase invoice: buy 100 widgets @ 8 USD each into warehouse, fx 0.8, transport 40
supplier_html = get("/purchase/invoices/new").data.decode()
supplier_id = _re.search(r'<option value="(\d+)">SUP0001', supplier_html).group(1)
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

print("\nALL SMOKE TESTS PASSED")
