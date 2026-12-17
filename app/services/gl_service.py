from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime

from app.extensions import db
from app.models.gl import JournalEntry, JournalLine, DR, CR
from app.models.coa import Account, DEBIT_NATURE
from app.services.numbering import next_number

TWOPLACES = Decimal("0.01")


class PostingError(Exception):
    pass


def q(value):
    return Decimal(value).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def dr(account_id, amount, currency_code="GBP", fx_rate=1, partner_type=None, partner_id=None, memo=None):
    amount = Decimal(amount)
    return {
        "account_id": account_id,
        "side": DR,
        "currency_code": currency_code,
        "fx_rate": Decimal(fx_rate),
        "amount": q(amount),
        "base_amount": q(amount * Decimal(fx_rate)),
        "partner_type": partner_type,
        "partner_id": partner_id,
        "memo": memo,
    }


def cr(account_id, amount, currency_code="GBP", fx_rate=1, partner_type=None, partner_id=None, memo=None):
    line = dr(account_id, amount, currency_code, fx_rate, partner_type, partner_id, memo)
    line["side"] = CR
    return line


def post_journal(company_id, date, source_type, lines, narration=None, source_id=None, created_by=None, number=None):
    """Create and persist a balanced JournalEntry from a list of line dicts
    built with dr()/cr(). Raises PostingError if debits != credits (in base
    currency, to 1 penny tolerance)."""
    if not lines:
        raise PostingError("A journal entry needs at least one line.")

    total_dr = sum(l["base_amount"] for l in lines if l["side"] == DR)
    total_cr = sum(l["base_amount"] for l in lines if l["side"] == CR)
    if abs(total_dr - total_cr) > Decimal("0.01"):
        raise PostingError(
            f"Entry does not balance: debit {total_dr} vs credit {total_cr}"
        )

    # A single posting must stay within one subsidiary's own books -- derive
    # the entry's subsidiary from the accounts actually posted to (every
    # Account belongs to exactly one subsidiary since Phase 1/2), rather
    # than trusting a caller-supplied value that could drift from what was
    # actually used.
    account_ids = {l["account_id"] for l in lines}
    subsidiary_ids = {a.subsidiary_id for a in Account.query.filter(Account.id.in_(account_ids)).all()}
    if len(subsidiary_ids) != 1:
        raise PostingError(
            f"Journal entry lines span {len(subsidiary_ids)} subsidiaries "
            "-- a single posting must stay within one subsidiary's books."
        )
    subsidiary_id = subsidiary_ids.pop()

    entry = JournalEntry(
        company_id=company_id,
        subsidiary_id=subsidiary_id,
        number=number or next_number(JournalEntry, company_id, "journal_entry"),
        date=date or datetime.utcnow().date(),
        source_type=source_type,
        source_id=source_id,
        narration=narration,
        created_by=created_by,
    )
    db.session.add(entry)
    db.session.flush()  # get entry.id

    for l in lines:
        db.session.add(JournalLine(entry_id=entry.id, **l))

    return entry


def reverse_journal(entry, narration=None, created_by=None):
    """Create an equal-and-opposite entry to cancel out `entry`."""
    flipped = []
    for l in entry.lines:
        opposite_side = CR if l.side == DR else DR
        flipped.append({
            "account_id": l.account_id,
            "side": opposite_side,
            "currency_code": l.currency_code,
            "fx_rate": l.fx_rate,
            "amount": l.amount,
            "base_amount": l.base_amount,
            "partner_type": l.partner_type,
            "partner_id": l.partner_id,
            "memo": l.memo,
        })
    entry.is_reversed = True
    return post_journal(
        entry.company_id,
        datetime.utcnow().date(),
        "reversal",
        flipped,
        narration=narration or f"Reversal of {entry.number}",
        source_id=entry.id,
        created_by=created_by,
    )


def account_balance(account_id, as_of_date=None):
    """Signed balance in the account's natural direction (positive = normal
    balance side), in base currency."""
    account = Account.query.get(account_id)
    query = JournalLine.query.filter(JournalLine.account_id == account_id).join(JournalEntry)
    if as_of_date:
        query = query.filter(JournalEntry.date <= as_of_date)
    lines = query.all()
    total_dr = sum((l.base_amount for l in lines if l.side == DR), Decimal("0"))
    total_cr = sum((l.base_amount for l in lines if l.side == CR), Decimal("0"))
    if account.type in DEBIT_NATURE:
        return total_dr - total_cr
    return total_cr - total_dr


def partner_balance(subsidiary_id, partner_type, partner_id, as_of_date=None):
    """Net balance for a customer/supplier/depositor across all control
    accounts *of one subsidiary's own books* -- Customer/Supplier/etc
    master records are shared across a tenant's subsidiaries, but each
    subsidiary keeps its own balance for the same partner, the same way
    the reference ERP scopes a shared Customer's Accounts Receivable by
    Company. Positive = debit balance (e.g. customer owes us); negative =
    credit balance (e.g. we owe supplier/depositor).

    Scoped via the account's own subsidiary_id (every control account
    belongs to exactly one subsidiary) rather than requiring every
    JournalEntry to carry its own subsidiary_id -- so this is correct
    today even though transaction headers don't have that column yet."""
    query = (
        JournalLine.query.join(JournalEntry).join(Account, JournalLine.account_id == Account.id)
        .filter(
            Account.subsidiary_id == subsidiary_id,
            JournalLine.partner_type == partner_type,
            JournalLine.partner_id == partner_id,
        )
    )
    if as_of_date:
        query = query.filter(JournalEntry.date <= as_of_date)
    lines = query.all()
    total_dr = sum((l.base_amount for l in lines if l.side == DR), Decimal("0"))
    total_cr = sum((l.base_amount for l in lines if l.side == CR), Decimal("0"))
    return total_dr - total_cr
