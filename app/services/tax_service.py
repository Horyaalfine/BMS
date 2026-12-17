from decimal import Decimal

from app.models.coa import Account
from app.models.gl import DR, CR
from app.models.tax import TaxTemplate, SALES, PURCHASE
from app.services import gl_service
from app.services.gl_service import PostingError


def default_template(company_id, direction):
    """The active default TaxTemplate for this company/direction, or
    None if there isn't one (e.g. every template for that direction has
    been deactivated) -- callers must handle that gracefully (a
    document with no tax template at all is legitimate, e.g. a
    non-vatable business)."""
    return TaxTemplate.query.filter_by(
        company_id=company_id, direction=direction, is_default=True, is_active=True
    ).first()


def active_templates(company_id, direction):
    return (
        TaxTemplate.query.filter_by(company_id=company_id, direction=direction, is_active=True)
        .order_by(TaxTemplate.name).all()
    )


def get_template(template_id, company_id):
    """Look up a template by id, scoped to this company -- a plain
    Query.get() would let one tenant pick another's template id."""
    if not template_id:
        return None
    return TaxTemplate.query.filter_by(id=template_id, company_id=company_id).first()


def tax_amount_for_line(tax_template, net_amount):
    """Total tax for one line's net amount, summed across every
    component of the given template (almost always just one, e.g.
    "VAT"). None/no-template means no tax."""
    if not tax_template:
        return Decimal("0")
    net_amount = Decimal(net_amount)
    return sum((net_amount * Decimal(c.rate) / 100 for c in tax_template.components), Decimal("0"))


def component_breakdown_for_line(tax_template, net_amount):
    """[(component, amount), ...] -- this line's net amount split across
    the template's own components, each still tagged with the
    component it came from so it can be posted to that component's own
    account rather than pooled with every other line's tax."""
    if not tax_template:
        return []
    net_amount = Decimal(net_amount)
    return [(c, net_amount * Decimal(c.rate) / 100) for c in tax_template.components]


def resolve_component_account(component, subsidiary_id):
    """A TaxTemplateComponent names an account *code*, not an Account
    row id, because the template is a company-level shared master while
    each subsidiary has its own (cloned) Chart of Accounts -- so the
    actual account to post to is resolved by this code within whichever
    subsidiary is posting, the same way the old hardcoded
    code="2200"/"1300" lookups already worked."""
    return Account.query.filter_by(subsidiary_id=subsidiary_id, code=component.account_code).first()


def gl_lines_for_tax(line_breakdowns, subsidiary_id, side, memo):
    """Turn every line's (component, amount) breakdown for one document
    into GL posting lines, one per distinct resolved account -- so a
    mixed-tax document (some lines standard-rated, some zero-rated, on
    different templates) posts each rate's tax to its own account
    instead of pooling everything into one, and a multi-component
    template posts each component to its own account too.

    line_breakdowns: list of (component, amount) pairs, typically the
    concatenation of component_breakdown_for_line() across every line
    of the document.
    side: DR or CR (app.models.gl) -- which side this document's tax
    posts to (e.g. CR for a Sales Invoice's output VAT liability, DR
    for a Purchase Invoice's input VAT asset; the reverse for a return/
    credit note reversing it).

    Raises PostingError if a component's account_code has no matching
    Account in this subsidiary -- a misconfigured template should fail
    loudly, not silently drop part of the posting."""
    totals = {}
    for component, amount in line_breakdowns:
        if not amount:
            continue
        account = resolve_component_account(component, subsidiary_id)
        if not account:
            raise PostingError(
                f"Tax component '{component.name}' (account code {component.account_code}) has no "
                f"matching account in this subsidiary's Chart of Accounts."
            )
        totals[account.id] = totals.get(account.id, Decimal("0")) + amount

    post = gl_service.dr if side == DR else gl_service.cr
    return [post(account_id, amount, memo=memo) for account_id, amount in totals.items() if amount]
