from flask import Blueprint, request, jsonify

from app.extensions import db
from app.models.tenant import ContactInquiry
from app.services.mailer import send_contact_inquiry_notification

bp = Blueprint("marketing", __name__)


@bp.route("/contact", methods=["POST"])
def contact():
    """Public "Get in touch" form on the marketing landing page. No login
    required -- this is how a prospective customer first reaches us. Always
    saves the inquiry first (so it's never lost), then best-effort emails
    it to the Platform Admin inbox; either way the submitter just sees a
    plain success/error result."""
    # Honeypot: a real visitor never fills in or even sees this field
    # (hidden via CSS on the page); a bot filling in every field will.
    # Pretend success without saving or emailing anything.
    if request.form.get("website"):
        return jsonify(ok=True)

    name = request.form.get("name", "").strip()
    business_name = request.form.get("business_name", "").strip()
    email = request.form.get("email", "").strip()
    phone = request.form.get("phone", "").strip()
    message = request.form.get("message", "").strip()

    if not name or not email or "@" not in email:
        return jsonify(ok=False, error="Please enter your name and a valid email address."), 400

    inquiry = ContactInquiry(
        name=name[:120],
        business_name=business_name[:150] or None,
        email=email[:150],
        phone=phone[:50] or None,
        message=message or None,
    )
    db.session.add(inquiry)
    db.session.commit()

    inquiry.emailed = send_contact_inquiry_notification(inquiry)
    db.session.commit()

    return jsonify(ok=True)
