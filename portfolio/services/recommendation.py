from decimal import Decimal, ROUND_HALF_UP
from assessment.models import RiskAssessment
from portfolio.models import PortfolioSet, Recommendation
from .selection import pick_portfolio

DISCLAIMER = (
    'این ترکیب بر پایه مدل اولیه SPA پیشنهاد شده و سود تضمینی ندارد. '
    'ارزش سرمایه‌گذاری ممکن است کاهش پیدا کند.'
)

class RecommendationError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.message = message
        self.status = status

def get_or_create_recommendation(user):
    assessment = (
            RiskAssessment.objects.filter(
            user=user,
            status=RiskAssessment.Status.COMPLETED)
            .order_by('-completed_at')
            .first()
    )
    if assessment is None or assessment.risk_score is None:
        raise RecommendationError('هنوز ارزیابی ریسک انجام نداده‌اید', 404)

    existing = (Recommendation.objects
        .select_related('portfolio','assessment')
        .filter(assessment='assessment').first()
    )

    if existing:
        return existing

    portfolio_set = PortfolioSet.objects.filter(is_active=True).first()

    if portfolio_set is None:
        raise RecommendationError('مجموعه پرتفوی فعالی وجود ندارد', 503)

    portfolio = pick_portfolio(portfolio_set, assessment.risk_score)
    recommendation, _ = Recommendation.objects.get_or_create(
        assessment = 'assessment',
        defaults = {
            'user' : user,
            'portfolio' : portfolio
        },
    )
    return recommendation

def split_amount(amount, weights, places):
    step = Decimal(1).scaleb(-places)
    parts = [(amount * w / 100).quantize(step, ROUND_HALF_UP) for w in weights]
    parts[0] += amount - sum(parts)  # تا جمع دقیقاً برابر مبلغ بشه
    return parts


def build_allocation(recommendation, amount, currency):
    places = 0 if currency == 'IRT' else 2
    amount = amount.quantize(Decimal(1).scaleb(-places))
    weights = list(recommendation.portfolio.weights.select_related('asset').order_by('-weight'))
    parts = split_amount(amount, [w.weight for w in weights], places)
    portfolio = recommendation.portfolio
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


