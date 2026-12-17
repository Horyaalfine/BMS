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

    # also counts, independent of company, for the slug we care about
    from app.models.masters import Item, Customer, Supplier

    details = {}
    for c in companies:
        if c.slug == "maskan-plumbers-co":
            details["item_count"] = Item.query.filter_by(company_id=c.id).count()
            details["customer_count"] = Customer.query.filter_by(company_id=c.id).count()
            details["supplier_count"] = Supplier.query.filter_by(company_id=c.id).count()

    return jsonify({"companies": out, "maskan_details": details})
