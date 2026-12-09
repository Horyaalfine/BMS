# BMS — Business Management System

A multi-tenant Flask/PostgreSQL business management system for a trading
business that imports goods (e.g. from China) and buys locally, sells
through a warehouse + walk-in outlet, and needs full double-entry
accounting (trial balance, customer/supplier ledgers, multi-currency).

## Status: Phase 1 + Phase 2 + Phase 3 complete

Implemented:

- **Multi-tenant**: each signup creates an isolated company with its own
  Chart of Accounts, users, masters and transactions.
- **Multi-currency**: every transaction carries a currency + exchange
  rate; the ledger always posts in the base currency.
- **Masters**: Item, Customer, Supplier, Depositor, Shareholder, Stock
  Location, Chart of Accounts.
- **Startup / Opening Balances** wizard: capital, account balances,
  customer/supplier/depositor/shareholder opening balances, opening
  stock — and you can create brand-new bank accounts, shareholders,
  customers, suppliers and stock items inline, right there in the
  wizard, with no need to visit Masters first.
- **Company Profile** (admin only): business name, 3-line address +
  country, phone, email, website, and financial year start month.
- **Team / Users** (admin only): add teammates with a role (Admin,
  Accounts, Sales, Warehouse) and activate/deactivate them.
- **Sales**: Sales Invoice (cash or credit, auto COGS + stock issue),
  Sales Return Invoice (credit note, restocks at original cost),
  Proforma Invoice (pre-sale document, no GL/stock impact until
  converted to a Sales Invoice), Receipt Entry.
- **Purchase**: Purchase Invoice (multi-currency, VAT, transport/other
  charges apportioned into landed cost, auto stock receipt), Purchase
  Return Invoice (debit note), Purchase Order (pre-purchase document,
  no GL/stock impact until goods arrive and it's converted to a
  Purchase Invoice).
- **Sales Pipeline**: Quotation → convert to Sales Order → convert to
  Sales Invoice (issues stock and posts the GL exactly like a normal
  sale at the final step).
- **Stock**: Stock on Hand report, Stock Transfer (warehouse ⇄ outlet),
  perpetual moving-average costing, Landed Cost Voucher (apportion a
  cost invoiced separately from the original purchase, e.g. customs,
  across that invoice's items by value), Stock Reconciliation (physical
  count vs. system, posts the variance).
- **General**: Expense Entry, Expense Invoice (bill now, pay later —
  posts a payable, mark-paid separately), Fund Transfer, manual Journal
  Entry, DC Book (Delivery Challan — stock out with no GL impact, for
  goods sent before an invoice; mark invoiced or returned later).
- **Reports**: Trial Balance (+ Excel export), Profit & Loss, Balance
  Sheet, Customer Statement, Supplier Statement, Bank/Cash Book.
- **Role-based permissions**: Admin has full access; Accounts handles
  the general ledger side (expenses, expense invoices, fund transfers,
  journals, depositors, chart of accounts, opening balances); Sales
  handles sales invoices/returns, quotations, sales orders, receipts and
  customers; Warehouse handles purchase invoices/returns, stock
  transfers, landed cost, stock reconciliation, items and suppliers.
  Everyone can view reports.
- **Dashboard**: cash/bank, receivables, payables, sales MTD, recent
  invoices.

## Possible future enhancements

- Multi-step approval workflows (e.g. a draft invoice awaiting sign-off)
- Email/PDF generation for customer-facing documents (invoices, DCs)
- Per-branch (warehouse/outlet) P&L
- A dedicated counters table with row locking for document numbering at
  higher concurrency (current numbering is a simple per-company count)

## Local development

```bash
pip install -r requirements.txt
export FLASK_APP=wsgi.py
flask db upgrade          # creates instance/bms_dev.db (SQLite) by default
python wsgi.py             # http://localhost:5000
```

Or point `DATABASE_URL` at a Postgres instance to develop against
Postgres locally.

Run the smoke test (exercises registration → masters → opening balances
→ purchase → transfer → sale → receipt → expense → trial balance →
sales/purchase returns → quotation→order→invoice pipeline → landed cost
→ stock reconciliation → expense invoice → DC book → P&L/balance sheet
→ Excel export → role enforcement):

```bash
PYTHONPATH=. python tests/smoke_test.py
```

## Deployment (Railway)

The app is a standard Flask + gunicorn app:

- `Procfile` runs `flask db upgrade` then `gunicorn wsgi:app` on boot, so
  every deploy migrates the database automatically.
- Add a Postgres plugin on Railway and set `DATABASE_URL` (Railway sets
  this automatically when you attach Postgres to the service).
- Set `SECRET_KEY` to a long random value.
- Optionally set `BASE_CURRENCY` (defaults to GBP; this is only a
  fallback — each company's own base currency is chosen at signup).

## Architecture notes

- **Double-entry engine** (`app/services/gl_service.py`): every
  transaction (sales invoice, purchase invoice, receipt, expense, fund
  transfer, journal entry, opening balances) posts through
  `post_journal()`, which rejects unbalanced entries. Customer/supplier/
  depositor sub-ledgers are tracked via `partner_type`/`partner_id` on
  each journal line against the relevant control account, so the Trial
  Balance is always guaranteed to balance by construction.
- **Stock** (`app/services/stock_service.py`): a perpetual, moving
  average-cost ledger per (item, location). Purchases value stock at
  landed cost; sales and transfers draw down at the current average
  cost.
- **Multi-tenancy**: every table carries `company_id`; there is no
  cross-tenant query path in the blueprints (always filtered by
  `current_user.company_id`).
