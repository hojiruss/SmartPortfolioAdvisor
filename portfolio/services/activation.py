from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from market.history import average_price
from portfolio.models import ActivePortfolio, Holding, Proposal, Registration
from .monitoring import ASSET_PRICE_SYMBOL
from .proposal import EXPIRED_MESSAGE, _lock_user, get_current_proposal
from .registration import RegistrationError, amounts_of, evaluate, save_draft

QUANTITY_STEP = Decimal('0.00000001')
ALREADY_USED_MESSAGE = 'این پیشنهاد قبلاً تأیید و فعال شده است'


def _guard_open_proposal(proposal):
    if proposal.status == Proposal.Status.EXPIRED:
        raise RegistrationError(EXPIRED_MESSAGE, 409, {'can_reissue': True})
    if proposal.status == Proposal.Status.USED:
        raise RegistrationError(ALREADY_USED_MESSAGE, 409)


def registration_payload(proposal, registration):
    base = {
        'proposal_id': proposal.id,
        'proposal_status': proposal.status,
        'expires_at': proposal.expires_at,
    }
    if proposal.status == Proposal.Status.EXPIRED:
        return {**base, 'status': 'PROPOSAL_EXPIRED', 'can_reissue': True, 'message': EXPIRED_MESSAGE}
    result = evaluate(proposal, amounts_of(registration))
    return {**base, 'status': registration.status if registration else Registration.Status.DRAFT, **result}


@transaction.atomic
def save_registration(user, entries, now=None):
    proposal = get_current_proposal(user, now)
    _guard_open_proposal(proposal)
    registration = save_draft(user, proposal, entries)
    return proposal, registration


@transaction.atomic
def confirm_registration(user, now=None):
    now = now or timezone.now()
    _lock_user(user)
    proposal = get_current_proposal(user, now)  # اعتبار پیشنهاد دوباره بررسی می‌شود
    _guard_open_proposal(proposal)
    if ActivePortfolio.objects.filter(user=user, status=ActivePortfolio.Status.ACTIVE).exists():
        raise RegistrationError('شما همین حالا یک پرتفوی فعال دارید', 409)

    registration = Registration.objects.filter(
        proposal=proposal, status=Registration.Status.DRAFT).first()
    if registration is None or not registration.lines.exists():
        raise RegistrationError('هنوز موجودی هیچ صندوقی ثبت نشده است', 422,
                                {'problems': [{'code': 'MISSING_FUNDS', 'message': 'ثبت هر سه صندوق الزامی است'}]})

    result = evaluate(proposal, amounts_of(registration))
    if result['problems']:
        raise RegistrationError(result['problems'][0]['message'], 422,
                                {'problems': result['problems'],
                                 'deviation_percent': result['deviation_percent'],
                                 'tolerance_percent': result['tolerance_percent']})

    registration.status = Registration.Status.CONFIRMED
    registration.confirmed_at = now
    registration.save(update_fields=['status', 'confirmed_at', 'updated_at'])
    proposal.status = Proposal.Status.USED
    proposal.save(update_fields=['status'])
    return ActivePortfolio.objects.create(
        user=user,
        proposal=proposal,
        registration=registration,
        portfolio=proposal.portfolio,
        activated_at=now,
        free_until=now + relativedelta(months=settings.FREE_FOLLOWUP_MONTHS),
    )


def resolve_holdings(active, now=None):
    """بعد از پایان پنجره‌ی قیمت (۴۸ ساعت)، مبلغ هر صندوق را با میانگین قیمت همان بازه به تعداد واحد تبدیل می‌کند."""
    now = now or timezone.now()
    if active.holdings_resolved_at is not None:
        return 'ALREADY'
    window_end = active.activated_at + timedelta(hours=settings.HOLDINGS_PRICE_WINDOW_HOURS)
    if now < window_end:
        return 'WAITING'

    lines = list(active.registration.lines.select_related('asset'))
    averages = {}
    for line in lines:
        price_symbol = ASSET_PRICE_SYMBOL.get(line.asset.symbol)
        average = average_price(price_symbol, active.activated_at, window_end) if price_symbol else None
        if average is None or average <= 0:
            return 'NO_PRICES'
        averages[line.pk] = average

    with transaction.atomic():
        for line in lines:
            line.avg_price = averages[line.pk]
            line.quantity = (line.amount / averages[line.pk]).quantize(QUANTITY_STEP, ROUND_HALF_UP)
            line.save(update_fields=['avg_price', 'quantity'])
            Holding.objects.update_or_create(
                user=active.user, asset=line.asset, defaults={'quantity': line.quantity})
        active.holdings_resolved_at = now
        active.save(update_fields=['holdings_resolved_at'])
    return 'RESOLVED'


def active_payload(active):
    resolved = active.holdings_resolved_at is not None
    window_end = active.activated_at + timedelta(hours=settings.HOLDINGS_PRICE_WINDOW_HOURS)
    lines = active.registration.lines.select_related('asset').order_by('-amount')
    return {
        'status': active.status,
        'portfolio_code': active.portfolio.code,
        'activated_at': active.activated_at,
        'free_until': active.free_until,
        'holdings_status': 'RESOLVED' if resolved else 'PENDING_PRICES',
        'holdings_expected_after': None if resolved else window_end,
        'lines': [{'symbol': l.asset.symbol, 'asset_name': l.asset.asset_name, 'amount': l.amount,
                   'avg_price': l.avg_price, 'quantity': l.quantity} for l in lines],
    }