from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, render_template
from flask_login import current_user

from app.models.coa import (
    Account, CONTROL_BANK, CONTROL_CASH, CONTROL_CUSTOMER, CONTROL_SUPPLIER, CONTROL_STOCK,
)
from app.models.sales import SalesInvoice
from app.models.purchase import PurchaseInvoice
from app.services.gl_service import account_balance
from app.services import subsidiary_service
from app.utils import currency_symbol

bp = Blueprint("dashboard", __name__)


@bp.route("/")
def index():
    # Anonymous visitors (e.g. landing on somswift.com) see the public
    # marketing page instead of being bounced to the login form; an
    # existing customer can still sign in via the "Sign in" link in its
    # nav, which lands them right back here, now authenticated.
    if not current_user.is_authenticated:
        return render_template("marketing/landing.html")

    company = current_user.company

    # Setup is a *reminder*, not a gate: showing a banner (with a link to
    # finish it) is friendlier than bouncing the user back to the Startup
    # page every single time they land here, which left them with no way
    # to ever reach the dashboard if they'd clicked "Skip for now".
    setup_incomplete = not company.is_setup_complete

    # Dashboard shows the active subsidiary's own books, consistent with
    # Chart of Accounts / Stock Locations -- not a tenant-wide total.
    active_subsidiary_id = subsidiary_service.active_subsidiary_id()
    bank_cash = Account.query.filter(
        Account.subsidiary_id == active_subsidiary_id, Account.control_type.in_([CONTROL_BANK, CONTROL_CASH])
    ).all()
    cash_total = sum((account_balance(a.id) for a in bank_cash), Decimal("0"))

    customer_ctrl = Account.query.filter_by(subsidiary_id=active_subsidiary_id, control_type=CONTROL_CUSTOMER).first()
    supplier_ctrl = Account.query.filter_by(subsidiary_id=active_subsidiary_id, control_type=CONTROL_SUPPLIER).first()
    stock_ctrl = Account.query.filter_by(subsidiary_id=active_subsidiary_id, control_type=CONTROL_STOCK).first()
    receivables = account_balance(customer_ctrl.id) if customer_ctrl else Decimal("0")
    payables = account_balance(supplier_ctrl.id) if supplier_ctrl else Decimal("0")
    stock_value = account_balance(stock_ctrl.id) if stock_ctrl else Decimal("0")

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

    # Sales for the last 7 days, for a tiny trend chart.
    trend_days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    week_start = trend_days[0]
    recent_sales = SalesInvoice.query.filter(
        SalesInvoice.company_id == company.id,
        SalesInvoice.date >= week_start,
        SalesInvoice.status != "cancelled",
    ).all()
    by_day = {}
    for s in recent_sales:
        by_day[s.date] = by_day.get(s.date, Decimal("0")) + (s.total or Decimal("0"))
    sales_trend_labels = [d.strftime("%a") for d in trend_days]
    sales_trend_values = [float(by_day.get(d, Decimal("0"))) for d in trend_days]

    recent_invoices = (
        SalesInvoice.query.filter_by(company_id=company.id)
        .order_by(SalesInvoice.id.desc()).limit(8).all()
    )

    return render_template(
        "dashboard/index.html",
        today=today,
        currency=currency_symbol(company.base_currency),
        setup_incomplete=setup_incomplete,
        cash_total=cash_total,
        receivables=receivables,
        payables=payables,
        stock_value=stock_value,
        sales_mtd_total=sales_mtd_total,
        purch_mtd_total=purch_mtd_total,
        sales_trend_labels=sales_trend_labels,
        sales_trend_values=sales_trend_values,
        recent_invoices=recent_invoices,
    )
