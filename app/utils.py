from functools import wraps
from flask import abort
from flask_login import current_user


def current_company_id():
    if current_user.is_authenticated:
        return current_user.company_id
    return None


CURRENCY_SYMBOLS = {
    "USD": "$", "GBP": "£", "EUR": "€", "CNY": "¥", "JPY": "¥",
    "AED": "AED ", "INR": "₹", "CAD": "C$", "AUD": "A$",
}


def currency_symbol(code):
    """Display symbol for a base/transaction currency code, falling back
    to the code itself + a space for anything not in the common list."""
    if not code:
        return "$"
    return CURRENCY_SYMBOLS.get(code.upper(), code.upper() + " ")


def age_label(moment):
    """Compact relative-age label for a datetime/date, e.g. '2 D', '1 W',
    '3 M', '1 Y' — matching the recency badge shown on list pages in the
    reference ERP. Falls back to the date itself past a year."""
    from datetime import datetime, date as _date

    if moment is None:
        return ""
    if isinstance(moment, datetime):
        moment = moment.date()
    elif not isinstance(moment, _date):
        return ""
    days = (_date.today() - moment).days
    if days < 0:
        return "Today"
    if days == 0:
        return "Today"
    if days < 7:
        return f"{days} D"
    if days < 30:
        return f"{days // 7} W"
    if days < 365:
        return f"{days // 30} M"
    return f"{days // 365} Y"


def roles_required(*roles):
    """Decorator: restrict an entire view (GET and POST) to the given roles."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            require_role(*roles)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def require_role(*roles):
    """Call inline (e.g. inside an `if request.method == "POST":` block) to
    restrict just the mutating part of a combined list+create view, while
    leaving the GET/list view open to any authenticated user."""
    if not current_user.is_authenticated:
        abort(401)
    if current_user.role not in roles and not current_user.is_admin:
        abort(403)


def render_printable(template_name, pdf=False, **context):
    """Render a document/statement that extends shared/print_base.html,
    either as a normal HTML page (for the browser's own Print dialog) or
    as a PDF file download, from the exact same template and data — so
    what you print and what you download always match.
    """
    from datetime import datetime
    from flask import render_template, send_file
    from io import BytesIO
    from app.services.pdf_service import html_to_pdf_bytes

    context.setdefault("company", current_user.company)
    context["for_pdf"] = pdf
    context.setdefault("generated_at", datetime.utcnow().strftime("%d %b %Y %H:%M UTC"))

    html = render_template(template_name, **context)
    if not pdf:
        return html

    pdf_bytes, had_errors = html_to_pdf_bytes(html)
    filename = context.pop("pdf_filename", "document.pdf")
    return send_file(
        BytesIO(pdf_bytes), mimetype="application/pdf",
        as_attachment=False, download_name=filename,
    )
