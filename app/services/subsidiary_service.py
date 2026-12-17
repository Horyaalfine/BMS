"""Resolves and switches the "active" Subsidiary for the current request
-- the legal entity / branch within the user's tenant that new
transactions get posted into, and that single-subsidiary views (as
opposed to a consolidated report) are scoped to.

Mirrors how current_user.company_id already scopes every query to the
tenant: callers pull active_subsidiary_id() the same way, then filter
or default a form field with it. There is no global before_request
hook for this deliberately -- it stays an explicit, opt-in call at each
site that needs it, the same way company_id scoping is explicit
throughout the rest of the app, rather than a new implicit mechanism
that could silently affect routes nobody has reviewed yet.
"""
from flask import session
from flask_login import current_user

from app.models.tenant import Subsidiary


def list_subsidiaries(company_id):
    """All subsidiaries for this tenant, ordered so a parent always comes
    before its children (good enough for a flat dropdown with indentation
    by depth, or for building the tree)."""
    rows = Subsidiary.query.filter_by(company_id=company_id).order_by(Subsidiary.id).all()
    by_parent = {}
    for r in rows:
        by_parent.setdefault(r.parent_id, []).append(r)

    ordered = []

    def walk(parent_id, depth):
        for r in by_parent.get(parent_id, []):
            ordered.append((r, depth))
            walk(r.id, depth + 1)

    walk(None, 0)
    # Any row whose parent_id doesn't resolve to a row we've seen (shouldn't
    # happen, but don't silently drop data if it does) still gets listed.
    seen_ids = {r.id for r, _ in ordered}
    for r in rows:
        if r.id not in seen_ids:
            ordered.append((r, 0))
    return ordered


def root_subsidiary(company_id):
    return Subsidiary.query.filter_by(company_id=company_id, parent_id=None).order_by(Subsidiary.id).first()


def active_subsidiary_id():
    """The subsidiary the current request should post into / default to:
    whatever was switched to this session, else the user's own default,
    else the tenant's root subsidiary. Always validated against the
    current tenant, so a stale session value from a previous login (or a
    tampered one) can never leak across tenants."""
    company_id = current_user.company_id
    candidate = session.get("active_subsidiary_id")
    if candidate and Subsidiary.query.filter_by(id=candidate, company_id=company_id).first():
        return candidate

    if current_user.default_subsidiary_id and Subsidiary.query.filter_by(
        id=current_user.default_subsidiary_id, company_id=company_id
    ).first():
        return current_user.default_subsidiary_id

    root = root_subsidiary(company_id)
    return root.id if root else None


def active_subsidiary():
    sid = active_subsidiary_id()
    return Subsidiary.query.get(sid) if sid else None


def set_active_subsidiary(subsidiary_id):
    """Switch the session's active subsidiary. Returns False (and sets
    nothing) if subsidiary_id doesn't belong to the current tenant."""
    sub = Subsidiary.query.filter_by(id=subsidiary_id, company_id=current_user.company_id).first()
    if not sub:
        return False
    session["active_subsidiary_id"] = sub.id
    return True


def accessible_subsidiary_ids(subsidiary_id):
    """subsidiary_id plus every descendant, for "consolidated" filtering
    (e.g. a Trial Balance for a holding entity should include all of its
    subsidiaries' postings)."""
    all_rows = Subsidiary.query.filter_by(
        company_id=Subsidiary.query.get(subsidiary_id).company_id
    ).all()
    by_parent = {}
    for r in all_rows:
        by_parent.setdefault(r.parent_id, []).append(r.id)

    ids = [subsidiary_id]
    frontier = [subsidiary_id]
    while frontier:
        next_frontier = []
        for pid in frontier:
            next_frontier.extend(by_parent.get(pid, []))
        ids.extend(next_frontier)
        frontier = next_frontier
    return ids
