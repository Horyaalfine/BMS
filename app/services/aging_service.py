"""Accounts-receivable aging.

Works out, for each customer, how much of each of their on-credit Sales
Invoices is still outstanding and how overdue it is, so it can be shown
on the invoice itself and summed into an aging report.

Allocation rule (FIFO, oldest invoice first):
  1. A receipt or credit note tied to a specific invoice (``invoice_id`` /
     ``sales_invoice_id`` set) is applied to that invoice first.
  2. Anything left over — an "on account" receipt/return with no invoice
     tagged, or a tagged one that overpays its own invoice — is applied to
     the customer's oldest remaining unpaid invoice(s) in date order.

This mirrors how most simple AR aging works when payments aren't tracked
line-by-line against invoices, and needs no new fields beyond the
``payment_terms_days`` added to ``SalesInvoice``.
"""

from datetime import date as _date
from decimal import Decimal

from app.models.sales import SalesInvoice, Receipt
from app.models.returns import SalesReturn

ZERO = Decimal("0")

# (label, lower day bound, upper day bound or None for open-ended)
AGING_BUCKETS = [
    ("Current", None, 0),
    ("1-30 days", 1, 30),
    ("31-60 days", 31, 60),
    ("61-90 days", 61, 90),
    ("90+ days", 91, None),
]


def _bucket_for(days_overdue):
    for label, lo, hi in AGING_BUCKETS:
        if lo is None:
            if days_overdue <= hi:
                return label
        elif hi is None:
            if days_overdue >= lo:
                return label
        elif lo <= days_overdue <= hi:
            return label
    return AGING_BUCKETS[-1][0]


def customer_invoice_aging(subsidiary_id, customer_id, as_of=None):
    """Return a list of dicts, one per still-open credit Sales Invoice for
    this customer, oldest first: {invoice, outstanding, days_overdue, bucket}.
    Fully-paid invoices (outstanding <= 0) are left out.

    Scoped by subsidiary_id, not company_id: Customer is a shared master
    across a tenant's subsidiaries, but the invoice/receipt/return trail
    being aged here is each subsidiary's own -- a customer's outstanding
    balance in one subsidiary's books is independent of another's."""
    as_of = as_of or _date.today()

    invoices = (
        SalesInvoice.query.filter_by(subsidiary_id=subsidiary_id, customer_id=customer_id, is_credit=True)
        .order_by(SalesInvoice.date.asc(), SalesInvoice.id.asc())
        .all()
    )
    if not invoices:
        return []

    remaining = {inv.id: Decimal(inv.total or 0) for inv in invoices}
    on_account = ZERO

    receipts = Receipt.query.filter_by(subsidiary_id=subsidiary_id, customer_id=customer_id).all()
    returns = SalesReturn.query.filter_by(subsidiary_id=subsidiary_id, customer_id=customer_id).all()

    for r in receipts:
        amt = Decimal(r.amount or 0)
        if r.invoice_id and r.invoice_id in remaining:
            remaining[r.invoice_id] -= amt
        else:
            on_account += amt
    for ret in returns:
        amt = Decimal(ret.total or 0)
        if ret.sales_invoice_id and ret.sales_invoice_id in remaining:
            remaining[ret.sales_invoice_id] -= amt
        else:
            on_account += amt

    # Apply anything on account, and any overpayment spilling off one
    # invoice, to the oldest remaining unpaid invoice(s), in date order.
    for inv in invoices:
        if remaining[inv.id] < 0:
            on_account += -remaining[inv.id]
            remaining[inv.id] = ZERO
    if on_account > 0:
        for inv in invoices:
            if on_account <= 0:
                break
            bal = remaining[inv.id]
            if bal <= 0:
                continue
            applied = min(bal, on_account)
            remaining[inv.id] -= applied
            on_account -= applied

    rows = []
    for inv in invoices:
        outstanding = remaining[inv.id]
        if outstanding <= 0:
            continue
        days_overdue = (as_of - inv.due_date).days
        rows.append({
            "invoice": inv,
            "outstanding": outstanding,
            "days_overdue": days_overdue,
            "bucket": _bucket_for(days_overdue),
        })
    return rows


def company_aging_report(company_id, subsidiary_id, as_of=None):
    """Aging summary for every customer with an open credit balance *in
    this one subsidiary's own books*: [{customer, rows, buckets: {label:
    amount}, total}], customers with nothing outstanding here are left
    out. ``buckets`` always has every label in AGING_BUCKETS, zero-filled
    where there's nothing in it.

    Customer itself is still looked up by company_id (it's a shared
    master across the tenant's subsidiaries), but each customer's own
    aging is scoped to subsidiary_id."""
    as_of = as_of or _date.today()
    from app.models.masters import Customer

    customers = Customer.query.filter_by(company_id=company_id).order_by(Customer.name).all()
    report = []
    for cust in customers:
        rows = customer_invoice_aging(subsidiary_id, cust.id, as_of=as_of)
        if not rows:
            continue
        buckets = {label: ZERO for label, _, _ in AGING_BUCKETS}
        total = ZERO
        for row in rows:
            buckets[row["bucket"]] += row["outstanding"]
            total += row["outstanding"]
        report.append({"customer": cust, "rows": rows, "buckets": buckets, "total": total})
    return report
