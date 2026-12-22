"""Minimal, dependency-free outgoing email: just enough to notify the
Platform Admin inbox of a new contact-form submission. There is no app-wide
mail infrastructure (no Flask-Mail, no queue) -- this is a best-effort,
synchronous send using plain smtplib, configured entirely via environment
variables so no SMTP credentials ever live in source control.

If the SMTP_* variables aren't set (or the send fails for any reason), this
quietly does nothing and returns False. The contact form's own route always
saves the inquiry to the database first, so a submission is never lost just
because email isn't configured or a provider hiccups.
"""
import os
import smtplib
from email.message import EmailMessage


def send_contact_inquiry_notification(inquiry):
    """Email a new ContactInquiry to CONTACT_NOTIFY_EMAIL (default
    admin@somswift.com) via SMTP. Returns True if the send succeeded,
    False otherwise -- never raises."""
    host = os.environ.get("SMTP_HOST")
    username = os.environ.get("SMTP_USERNAME")
    password = os.environ.get("SMTP_PASSWORD")
    if not (host and username and password):
        return False

    port = int(os.environ.get("SMTP_PORT", "587"))
    to_addr = os.environ.get("CONTACT_NOTIFY_EMAIL", "admin@somswift.com")
    from_addr = os.environ.get("SMTP_FROM", username)

    body_lines = [
        f"New SomSwift contact-form submission (#{inquiry.id}):",
        "",
        f"Name: {inquiry.name}",
        f"Business: {inquiry.business_name or '(not given)'}",
        f"Email: {inquiry.email}",
        f"Phone: {inquiry.phone or '(not given)'}",
        "",
        "Message:",
        inquiry.message or "(none)",
        "",
        f"Submitted: {inquiry.created_at.strftime('%Y-%m-%d %H:%M UTC')}",
    ]

    msg = EmailMessage()
    msg["Subject"] = f"SomSwift inquiry from {inquiry.name}"
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Reply-To"] = inquiry.email
    msg.set_content("\n".join(body_lines))

    try:
        with smtplib.SMTP(host, port, timeout=10) as server:
            server.starttls()
            server.login(username, password)
            server.send_message(msg)
        return True
    except Exception:
        # Best-effort only -- the inquiry is already saved in the database
        # regardless, so a bad SMTP config or a transient provider error
        # must never break the contact form for the person submitting it.
        return False
