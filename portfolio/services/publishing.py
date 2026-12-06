from django.db import transaction
from django.utils import timezone

from portfolio.models import PortfolioSet


def publish_set(portfolio_set):
    with transaction.atomic():
        if portfolio_set.published_at is not None:
            raise ValueError('این نسخه قبلاً منتشر شده')
        portfolios = list(portfolio_set.portfolios.prefetch_related('weights'))
        if len(portfolios) != 9:
            raise ValueError('هر نسخه باید دقیقاً ۹ پرتفوی داشته باشد')
        for p in portfolios:
            weights = [w.weight for w in p.weights.all()]
            if len(weights) != 3 or any(w <= 0 for w in weights) or sum(weights) != 100:
                raise ValueError(f'پرتفوی {p.code} نامعتبر است')
        PortfolioSet.objects.filter(is_active=True).update(is_active=False)
        portfolio_set.is_active = True
        portfolio_set.published_at = timezone.now()
        portfolio_set.save(update_fields=['is_active', 'published_at'])
