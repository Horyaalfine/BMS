from datetime import date
from decimal import Decimal

from flask import Blueprint, render_template
from flask_login import login_required, current_user

from app.models.coa import Account, CONTROL_BANK, CONTROL_CASH, CONTROL_CUSTOMER, CONTROL_SUPPLIER
from app.models.sales import SalesInvoice
from app.models.purchase import PurchaseInvoice
from app.services.gl_service import account_balance

bp = Blueprint("dashboard", __name__)


@bp.route("/")
@login_required
def index():
    company = current_user.company

    if not company.is_setup_complete:
        from flask import redirect, url_for, flash
        flash("Welcome! Set up your opening balances to get started.", "info")
        return redirect(url_for("setup.startup"))

    bank_cash = Account.query.filter(
        Account.company_id == company.id, Account.control_type.in_([CONTROL_BANK, CONTROL_CASH])
    ).all()
    cash_total = sum((account_balance(a.id) for a in bank_cash), Decimal("0"))

    customer_ctrl = Account.query.filter_by(company_id=company.id, control_type=CONTROL_CUSTOMER).first()
    supplier_ctrl = Account.query.filter_by(company_id=company.id, control_type=CONTROL_SUPPLIER).first()
    receivables = account_balance(customer_ctrl.id) if customer_ctrl else Decimal("0")
    payables = account_balance(supplier_ctrl.id) if supplier_ctrl else Decimal("0")

    today = date.today()
    month_start = today.replace(day=1)
    sales_mtd = (
        SalesInvoice.query.filter(
            SalesInvoice.company_id == company.id,
            SalesInvoice.date >= month_start,
            SalesInvoice.status != "cancelled",
        ).all()
    )
    sales_mtd_total = sum((s.total or Decimal("0") for s in sales_mtd), Decimal("0"))

    purch_mtd = (
        PurchaseInvoice.query.filter(
            PurchaseInvoice.company_id == company.id,
            PurchaseInvoice.date >= month_start,
            PurchaseInvoice.status != "cancelled",
        ).all()
    )
    purch_mtd_total = sum((p.total or Decimal("0") for p in purch_mtd), Decimal("0"))

    recent_invoices = (
        SalesInvoice.query.filter_by(company_id=company.id)
        .order_by(SalesInvoice.id.desc()).limit(8).all()
    )

    return render_template(
        "dashboard/index.html",
        cash_total=cash_total,
        receivables=receivables,
        payables=payables,
        sales_mtd_total=sales_mtd_total,
        purch_mtd_total=purch_mtd_total,
        recent_invoices=recent_invoices,
    )
