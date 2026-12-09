from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from assessment.models import RiskAssessment
from portfolio.models import PortfolioSet, Proposal
from .registration import carry_over_draft, expire_active_drafts, expire_draft
from .selection import pick_portfolio

DISCLAIMER = (
    'این ترکیب بر پایه مدل اولیه SPA پیشنهاد شده و سود تضمینی ندارد. '
    'ارزش سرمایه‌گذاری ممکن است کاهش پیدا کند.'
)
EXPIRED_MESSAGE = (
    'اعتبار این پیشنهاد به پایان رسیده است. برای ادامه، پیشنهاد جدید دریافت کنید؛ '
    'نیازی به پر کردن دوباره پرسش‌نامه نیست.'
)


class ProposalError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.message = message
        self.status = status


def _lock_user(user):
    # قفل ردیف کاربر تا دو درخواست هم‌زمان دو پیشنهاد فعال نسازند
    get_user_model().objects.select_for_update().get(pk=user.pk)


def _latest_completed_assessment(user):
    assessment = (
        RiskAssessment.objects.filter(user=user, status=RiskAssessment.Status.COMPLETED)
        .order_by('-completed_at')
        .first()
    )
    if assessment is None or assessment.risk_score is None:
        raise ProposalError('هنوز ارزیابی ریسک انجام نداده‌اید', 404)
    return assessment


def _sync_status(proposal, now):
    if proposal.status == Proposal.Status.ACTIVE and now >= proposal.expires_at:
        proposal.status = Proposal.Status.EXPIRED
        proposal.save(update_fields=['status'])
        expire_draft(proposal)
    return proposal


def _issue(user, assessment, amount, now, previous=None):
    if amount is None:
        raise ProposalError('مبلغ سرمایه‌گذاری در ارزیابی ثبت نشده است', 422)
    portfolio_set = PortfolioSet.objects.filter(is_active=True).first()
    if portfolio_set is None:
        raise ProposalError('مجموعه پرتفوی فعالی وجود ندارد', 503)
    portfolio = pick_portfolio(portfolio_set, assessment.risk_score)
    expire_active_drafts(user)
    Proposal.objects.filter(user=user, status=Proposal.Status.ACTIVE).update(
        status=Proposal.Status.SUPERSEDED)
    return Proposal.objects.create(
        user=user,
        assessment=assessment,
        portfolio=portfolio,
        previous=previous,
        amount=amount,
        currency=assessment.currency,
        issued_at=now,
        expires_at=now + timedelta(hours=settings.PROPOSAL_VALIDITY_HOURS),
    )


def _current(user, now):
    assessment = _latest_completed_assessment(user)
    proposal = (Proposal.objects.select_related('portfolio', 'assessment')
                .filter(user=user).first())
    if proposal is None or proposal.assessment_id != assessment.id:
        return _issue(user, assessment, assessment.investment_amount, now)
    return _sync_status(proposal, now)


@transaction.atomic
def get_current_proposal(user, now=None):
    """آخرین پیشنهاد کاربر؛ اگر هنوز پیشنهادی نداشته باشد (یا ارزیابی جدیدی ثبت شده باشد) صادر می‌شود.
    پیشنهاد منقضی‌شده خودکار دوباره صادر نمی‌شود؛ باید reissue_proposal صدا زده شود."""
    now = now or timezone.now()
    _lock_user(user)
    return _current(user, now)


@transaction.atomic
def reissue_proposal(user, now=None):
    """صدور مجدد پیشنهاد منقضی‌شده با همان ارزیابی و نمره ریسک، روی مجموعه پرتفوی فعالِ همین لحظه."""
    now = now or timezone.now()
    _lock_user(user)
    current = _current(user, now)
    if current.status == Proposal.Status.USED:
        raise ProposalError('این پیشنهاد قبلاً تأیید و فعال شده است', 409)
    if current.status != Proposal.Status.EXPIRED:
        raise ProposalError('پیشنهاد فعلی هنوز معتبر است', 409)
    new = _issue(user, current.assessment, current.amount, now, previous=current)
    carry_over_draft(current, new)
    return new


def split_amount(amount, weights, places):
    step = Decimal(1).scaleb(-places)
    parts = [(amount * w / 100).quantize(step, ROUND_HALF_UP) for w in weights]
    parts[0] += amount - sum(parts)  # تا جمع دقیقاً برابر مبلغ بشه
    return parts


def build_allocation(proposal, amount, currency):
    places = 0 if currency == 'IRT' else 2
    amount = amount.quantize(Decimal(1).scaleb(-places))
    weights = list(proposal.portfolio.weights.select_related('asset').order_by('-weight'))
    parts = split_amount(amount, [w.weight for w in weights], places)
    portfolio = proposal.portfolio
    return {
        'portfolio_code': portfolio.code,
        'profile': portfolio.profile,
        'description': portfolio.description,
        'currency': currency,
        'amount': amount,
        'items': [
            {'symbol': w.asset.symbol, 'asset_name': w.asset.asset_name,
             'weight_percent': w.weight, 'amount': part}
            for w, part in zip(weights, parts)
        ],
        'disclaimer': DISCLAIMER,
    }


def proposal_payload(proposal, amount=None):
    meta = {
        'proposal_id': proposal.id,
        'status': proposal.status,
        'issued_at': proposal.issued_at,
        'expires_at': proposal.expires_at,
    }
    if proposal.status == Proposal.Status.EXPIRED:
        return {**meta, 'can_reissue': True, 'message': EXPIRED_MESSAGE}
    allocation = build_allocation(proposal, amount if amount is not None else proposal.amount,
                                  proposal.currency)
    return {**meta, **allocation}