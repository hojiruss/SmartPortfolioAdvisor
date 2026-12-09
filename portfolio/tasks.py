from celery import shared_task

from .models import ActivePortfolio
from .services.activation import resolve_holdings


@shared_task(name='portfolio.resolve_pending_holdings')
def resolve_pending_holdings_task():
    pending = ActivePortfolio.objects.filter(
        status=ActivePortfolio.Status.ACTIVE, holdings_resolved_at__isnull=True,
    ).select_related('user', 'registration')
    return {active.pk: resolve_holdings(active) for active in pending}