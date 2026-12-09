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
