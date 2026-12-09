from functools import wraps
from flask import abort
from flask_login import current_user


def current_company_id():
    if current_user.is_authenticated:
        return current_user.company_id
    return None


def roles_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(401)
            if current_user.role not in roles and not current_user.is_admin:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator
