"""One-time endpoint to create the very first Platform Admin account.

Guarded two ways: (1) requires a secret token matching the
PLATFORM_ADMIN_BOOTSTRAP_TOKEN env var, and (2) only runs while zero
PlatformAdmin rows exist yet. Once the first admin is created, this route
permanently refuses to do anything further -- so, unlike the earlier
ikit migration routes, it's safe to leave in the codebase rather than
needing to be torn out after use. Clearing the env var afterwards is
still good practice (belt and braces).
"""
import os

from flask import Blueprint, request, jsonify

from app.extensions import db
from app.models.tenant import PlatformAdmin

bp = Blueprint("platform_admin_bootstrap", __name__, url_prefix="/platform")


@bp.route("/_bootstrap", methods=["POST"])
def bootstrap():
    token = os.environ.get("PLATFORM_ADMIN_BOOTSTRAP_TOKEN")
    if not token or request.args.get("token") != token:
        return jsonify({"error": "forbidden"}), 403

    if PlatformAdmin.query.count() > 0:
        return jsonify({"error": "a platform admin already exists"}), 409

    data = request.get_json(silent=True) or request.form
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    if not all([name, email, password]):
        return jsonify({"error": "name, email, and password are required"}), 400

    admin = PlatformAdmin(name=name, email=email)
    admin.set_password(password)
    db.session.add(admin)
    db.session.commit()
    return jsonify({"ok": True, "id": admin.id, "email": admin.email})
