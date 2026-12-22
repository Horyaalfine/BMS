from functools import wraps

from flask import Blueprint, render_template, request, redirect, url_for, flash, session

from app.extensions import db
from app.models.tenant import PlatformAdmin, Company, ContactInquiry

bp = Blueprint("platform_admin", __name__, url_prefix="/platform")

SESSION_KEY = "platform_admin_id"


def platform_login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get(SESSION_KEY):
            return redirect(url_for("platform_admin.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def _current_admin():
    admin_id = session.get(SESSION_KEY)
    if not admin_id:
        return None
    return PlatformAdmin.query.get(admin_id)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get(SESSION_KEY):
        return redirect(url_for("platform_admin.dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        admin = PlatformAdmin.query.filter_by(email=email).first()
        if admin and admin.is_active and admin.check_password(password):
            session[SESSION_KEY] = admin.id
            flash("Welcome back.", "success")
            return redirect(request.args.get("next") or url_for("platform_admin.dashboard"))
        flash("Invalid email or password.", "danger")
    return render_template("platform_admin/login.html")


@bp.route("/logout")
def logout():
    session.pop(SESSION_KEY, None)
    flash("Logged out.", "success")
    return redirect(url_for("platform_admin.login"))


@bp.route("/")
@platform_login_required
def dashboard():
    companies = Company.query.order_by(Company.created_at.asc()).all()
    return render_template(
        "platform_admin/dashboard.html", companies=companies, admin=_current_admin()
    )


@bp.route("/leads")
@platform_login_required
def leads():
    """Submissions from the public marketing site's "Get in touch" form.
    Always shown here regardless of whether outgoing email is configured
    (see app/services/mailer.py) -- this list is the system of record,
    the inbox notification is just a best-effort convenience on top."""
    inquiries = ContactInquiry.query.order_by(ContactInquiry.created_at.desc()).all()
    return render_template(
        "platform_admin/leads.html", inquiries=inquiries, admin=_current_admin()
    )


@bp.route("/companies/<int:company_id>/status", methods=["POST"])
@platform_login_required
def toggle_status(company_id):
    company = Company.query.get_or_404(company_id)
    if company.status == Company.STATUS_SUSPENDED:
        company.status = Company.STATUS_ACTIVE
        flash(f"{company.name} reactivated.", "success")
    else:
        company.status = Company.STATUS_SUSPENDED
        flash(f"{company.name} suspended — its users can no longer log in.", "warning")
    db.session.commit()
    return redirect(url_for("platform_admin.dashboard"))


@bp.route("/companies/<int:company_id>/note", methods=["POST"])
@platform_login_required
def update_note(company_id):
    company = Company.query.get_or_404(company_id)
    company.subscription_note = request.form.get("subscription_note", "").strip() or None
    db.session.commit()
    flash(f"Note updated for {company.name}.", "success")
    return redirect(url_for("platform_admin.dashboard"))


@bp.route("/account", methods=["GET", "POST"])
@platform_login_required
def account():
    admin = _current_admin()
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not admin.check_password(current_password):
            flash("Current password is incorrect.", "danger")
        elif len(new_password) < 8:
            flash("New password must be at least 8 characters.", "danger")
        elif new_password != confirm_password:
            flash("New password and confirmation don't match.", "danger")
        else:
            admin.set_password(new_password)
            db.session.commit()
            flash("Password updated.", "success")
            return redirect(url_for("platform_admin.dashboard"))
    return render_template("platform_admin/account.html", admin=admin)


@bp.route("/account/email", methods=["POST"])
@platform_login_required
def update_email():
    admin = _current_admin()
    current_password = request.form.get("current_password", "")
    new_email = request.form.get("new_email", "").strip().lower()

    if not admin.check_password(current_password):
        flash("Current password is incorrect.", "danger")
    elif not new_email:
        flash("Email can't be blank.", "danger")
    elif PlatformAdmin.query.filter(PlatformAdmin.email == new_email, PlatformAdmin.id != admin.id).first():
        flash("That email is already in use by another platform admin.", "danger")
    else:
        admin.email = new_email
        db.session.commit()
        flash("Email updated.", "success")
    return redirect(url_for("platform_admin.account"))
