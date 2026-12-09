# BMS — Business Management System

A multi-tenant Flask/PostgreSQL business management system for a trading
business that imports goods (e.g. from China) and buys locally, sells
through a warehouse + walk-in outlet, and needs full double-entry
accounting (trial balance, customer/supplier ledgers, multi-currency).

## Status: Phase 1 (MVP) complete

Implemented:

- **Multi-tenant**: each signup creates an isolated company with its own
  Chart of Accounts, users, masters and transactions.
- **Multi-currency**: every transaction carries a currency + exchange
  rate; the ledger always posts in the base currency.
- **Masters**: Item, Customer, Supplier, Depositor, Stock Location, Chart
  of Accounts.
- **Startup / Opening Balances** wizard: capital, account balances,
  customer/supplier/depositor opening balances, opening stock.
- **Sales**: Sales Invoice (cash or credit, auto COGS + stock issue),
  Receipt Entry.
- **Purchase**: Purchase Invoice (multi-currency, VAT, transport/other
  charges apportioned into landed cost, auto stock receipt).
- **Stock**: Stock on Hand report, Stock Transfer (warehouse ⇄ outlet),
  perpetual moving-average costing.
- **General**: Expense Entry, Fund Transfer, manual Journal Entry.
- **Reports**: Trial Balance, Customer Statement, Supplier Statement,
  Bank/Cash Book.
- **Dashboard**: cash/bank, receivables, payables, sales MTD, recent
  invoices.

## Deferred to Phase 2

- Sales Return Invoice, Purchase Return Invoice
- Sales Pipeline: Quotation, Sales Order
- Landed Cost Voucher (standalone, for costs invoiced separately from
  the purchase), Stock Reconciliation
- Expense Invoice, DC Book
- Balance Sheet, Profit & Loss, full report suite + Excel export
- Role-based permission enforcement in the UI (roles exist on the User
  model already: admin / accounts / sales / warehouse)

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
→ purchase → transfer → sale → receipt → expense → trial balance):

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
