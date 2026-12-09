from decimal import Decimal

from django.conf import settings
from django.db import transaction

from portfolio.models import Registration, RegistrationLine

CENT = Decimal('0.01')

MISSING_FUNDS = 'MISSING_FUNDS'
BELOW_MINIMUM = 'BELOW_MINIMUM'
DEVIATION_TOO_HIGH = 'DEVIATION_TOO_HIGH'


class RegistrationError(Exception):
    def __init__(self, message, status, extra=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.extra = extra or {}


def targets_of(proposal):
    """{symbol: (asset, target_weight)} به ترتیب وزن هدف از زیاد به کم"""
    weights = proposal.portfolio.weights.select_related('asset').order_by('-weight')
    return {w.asset.symbol: (w.asset, w.weight) for w in weights}


def evaluate(proposal, amounts):
    """amounts: {symbol: Decimal}. انحراف اولیه از روی سهم مبلغ‌های اختصاصی هر صندوق."""
    targets = targets_of(proposal)
    tolerance = Decimal(str(settings.REGISTRATION_TOLERANCE_PERCENT))
    minimum = Decimal(settings.MIN_INVESTMENT_TOMAN)
    total = sum(amounts.values(), Decimal(0))
    missing = [symbol for symbol in targets if symbol not in amounts]

    rows, abs_sum = [], Decimal(0)
    for symbol, (asset, target) in targets.items():
        amount = amounts.get(symbol)
        share = amount / total * 100 if amount is not None and total > 0 else None
        if share is not None:
            abs_sum += abs(share - target)
        rows.append({
            'symbol': symbol,
            'asset_name': asset.asset_name,
            'target_percent': target,
            'amount': amount,
            'share_percent': None if share is None else share.quantize(CENT),
        })

    problems = []
    deviation = None
    if missing:
        problems.append({'code': MISSING_FUNDS,
                         'message': 'ثبت هر سه صندوق الزامی است',
                         'missing': missing})
    else:
        deviation = abs_sum / 2
        if total < minimum:
            problems.append({'code': BELOW_MINIMUM,
                             'message': f'جمع مبلغ‌های ثبت‌شده باید حداقل {settings.MIN_INVESTMENT_TOMAN:,} تومان باشد'})
        if deviation > tolerance:
            problems.append({'code': DEVIATION_TOO_HIGH,
                             'message': f'انحراف ثبت‌شده از ترکیب پیشنهادی بیش از {tolerance}٪ است'})

    return {
        'rows': rows,
        'total': total,
        'missing': missing,
        'deviation_percent': None if deviation is None else deviation.quantize(CENT),
        'tolerance_percent': tolerance,
        'problems': problems,
        'can_confirm': not problems,
    }


def amounts_of(registration):
    if registration is None:
        return {}
    return {line.asset.symbol: line.amount
            for line in registration.lines.select_related('asset')}


@transaction.atomic
def save_draft(user, proposal, entries):
    """entries: [(symbol, amount)]. کل پیش‌نویس را جایگزین می‌کند؛ ثبت ناقص هم ذخیره می‌شود."""
    targets = targets_of(proposal)
    seen = set()
    for symbol, _ in entries:
        if symbol not in targets:
            raise RegistrationError(f'صندوق {symbol} جزو این پرتفوی نیست', 400)
        if symbol in seen:
            raise RegistrationError(f'صندوق {symbol} بیش از یک بار آمده است', 400)
        seen.add(symbol)

    registration, _ = Registration.objects.get_or_create(
        proposal=proposal, defaults={'user': user})
    if registration.status != Registration.Status.DRAFT:
        raise RegistrationError('این ثبت دیگر قابل ویرایش نیست', 409)

    registration.lines.all().delete()
    RegistrationLine.objects.bulk_create([
        RegistrationLine(registration=registration, asset=targets[symbol][0], amount=amount)
        for symbol, amount in entries
    ])
    registration.save(update_fields=['updated_at'])
    return registration


def expire_active_drafts(user):
    Registration.objects.filter(
        user=user, status=Registration.Status.DRAFT, proposal__status='ACTIVE',
    ).update(status=Registration.Status.EXPIRED)


def expire_draft(proposal):
    Registration.objects.filter(proposal=proposal, status=Registration.Status.DRAFT).update(
        status=Registration.Status.EXPIRED)


@transaction.atomic
def carry_over_draft(old_proposal, new_proposal):
    """بعد از صدور مجدد، مبلغ‌های ثبت‌شده (خرید واقعی) به پیشنهاد جدید منتقل می‌شود."""
    old = Registration.objects.filter(
        proposal=old_proposal, status=Registration.Status.EXPIRED).first()
    if old is None:
        return None
    lines = list(old.lines.select_related('asset'))
    if not lines:
        return None
    targets = targets_of(new_proposal)
    new = Registration.objects.create(user=new_proposal.user, proposal=new_proposal)
    RegistrationLine.objects.bulk_create([
        RegistrationLine(registration=new, asset=line.asset, amount=line.amount)
        for line in lines if line.asset.symbol in targets
    ])
    return new