from decimal import Decimal
from datetime import datetime

from app.extensions import db
from app.models.stock import StockLedgerEntry, IN, OUT
from app.models.masters import Item


def _last_balance(company_id, item_id, location_id):
    last = (
        StockLedgerEntry.query.filter_by(
            company_id=company_id, item_id=item_id, location_id=location_id
        )
        .order_by(StockLedgerEntry.id.desc())
        .first()
    )
    if last:
        return last.balance_qty, last.balance_value
    return Decimal("0"), Decimal("0")


def move_stock(company_id, item_id, location_id, direction, txn_type, qty, unit_cost, date=None, source_id=None):
    """Record one stock movement and roll the running balance forward.
    direction: 'in' or 'out'. unit_cost is used for 'in' moves (and valuing
    'out' moves at current average cost when unit_cost is None).

    Returns None, with no ledger entry created, for an item whose
    Item.maintain_stock is False (a non-stock/service item) — it carries
    no quantity and no inventory cost to track. Callers must not assume
    a StockLedgerEntry always comes back; the item's cost for GL purposes
    is a direct-expense line instead of a stock movement (see callers in
    the purchase/sales blueprints)."""
    item = Item.query.get(item_id)
    if item is not None and not item.maintain_stock:
        return None

    qty = Decimal(qty)
    bal_qty, bal_value = _last_balance(company_id, item_id, location_id)
    avg_cost = (bal_value / bal_qty) if bal_qty else Decimal("0")

    if direction == IN:
        cost = Decimal(unit_cost) if unit_cost is not None else avg_cost
        value = qty * cost
        new_qty = bal_qty + qty
        new_value = bal_value + value
    else:
        cost = Decimal(unit_cost) if unit_cost is not None else avg_cost
        value = qty * cost
        new_qty = bal_qty - qty
        new_value = bal_value - value

    entry = StockLedgerEntry(
        company_id=company_id,
        item_id=item_id,
        location_id=location_id,
        date=date or datetime.utcnow().date(),
        direction=direction,
        txn_type=txn_type,
        source_id=source_id,
        qty=qty,
        unit_cost=cost,
        value=value,
        balance_qty=new_qty,
        balance_value=new_value,
    )
    db.session.add(entry)
    return entry


def adjust_stock_value(company_id, item_id, location_id, value_delta, txn_type="landed_cost", date=None, source_id=None):
    """Add (or subtract, with a negative value_delta) value to an item's
    stock balance at a location WITHOUT changing its quantity — used to
    capitalise extra landed costs (customs, clearing) after the goods
    were already received."""
    bal_qty, bal_value = _last_balance(company_id, item_id, location_id)
    new_value = bal_value + Decimal(value_delta)

    entry = StockLedgerEntry(
        company_id=company_id,
        item_id=item_id,
        location_id=location_id,
        date=date or datetime.utcnow().date(),
        direction=IN if value_delta >= 0 else OUT,
        txn_type=txn_type,
        source_id=source_id,
        qty=Decimal("0"),
        unit_cost=Decimal("0"),
        value=Decimal(value_delta),
        balance_qty=bal_qty,
        balance_value=new_value,
    )
    db.session.add(entry)
    return entry


def current_balance(company_id, item_id, location_id):
    """Current (qty, value) for one item/location, e.g. to value a
    reconciliation or landed-cost apportionment."""
    return _last_balance(company_id, item_id, location_id)


def stock_on_hand(company_id, item_id=None, location_id=None):
    """Returns list of (item_id, location_id, qty, value) current balances."""
    from sqlalchemy import func

    q = db.session.query(
        StockLedgerEntry.item_id,
        StockLedgerEntry.location_id,
    )
    if item_id:
        q = q.filter(StockLedgerEntry.item_id == item_id)
    if location_id:
        q = q.filter(StockLedgerEntry.location_id == location_id)
    q = q.filter(StockLedgerEntry.company_id == company_id).distinct()

    results = []
    for iid, lid in q.all():
        last = (
            StockLedgerEntry.query.filter_by(
                company_id=company_id, item_id=iid, location_id=lid
            )
            .order_by(StockLedgerEntry.id.desc())
            .first()
        )
        if last:
            results.append((iid, lid, last.balance_qty, last.balance_value))
    return results
