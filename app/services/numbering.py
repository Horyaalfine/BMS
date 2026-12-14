"""Simple per-company, per-document-type sequential numbering.

Counts existing rows for the company and prefix; good enough for Phase 1
single-writer usage. Phase 2 can move to a dedicated counters table with
row locking if concurrent writers become an issue.
"""
from datetime import datetime


PREFIXES = {
    "sales_invoice": "SI",
    "receipt": "RC",
    "purchase_invoice": "PI",
    "expense": "EXP",
    "fund_transfer": "FT",
    "journal_entry": "JV",
    "stock_transfer": "STR",
    "sales_return": "SRN",
    "purchase_return": "PRN",
    "quotation": "QTN",
    "sales_order": "SO",
    "landed_cost_voucher": "LCV",
    "stock_reconciliation": "SRC",
    "expense_invoice": "EXI",
    "delivery_challan": "DC",
    "proforma_invoice": "PFI",
    "purchase_order": "PO",
    "payment": "PV",
    "amaano_txn": "AMN",
}


def next_number(model, company_id, doc_type, number_field="number"):
    prefix = PREFIXES.get(doc_type, doc_type.upper()[:3])
    year = datetime.utcnow().strftime("%y")
    count = model.query.filter_by(company_id=company_id).count()
    return f"{prefix}-{year}-{count + 1:05d}"
