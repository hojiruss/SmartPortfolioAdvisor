from celery import shared_task
from celery.signals import worker_ready
from .services import update_all_prices, update_symbols
from .redis_interface import get_store
from .history import record_snapshots
from .symbols import PRICE_GROUPS


@shared_task(name='market.update_prices')
def update_prices_task(group=None):
    if group is None:
        return update_all_prices()
    return update_symbols(PRICE_GROUPS[group])

@shared_task(name='market.fill_missing_prices')
def fill_missing_prices_task():
    store = get_store()
    missing = [s for symbols in PRICE_GROUPS.values()
               for s in symbols if store.get_price(s) is None]

    return update_symbols(missing, store)

@worker_ready.connect
def fill_price_on_startup(sender, **kwargs):
    update_prices_task.delay()


@shared_task(name='market.record_fund_snapshots')
def record_fund_snapshots_task():
    return record_snapshots(PRICE_GROUPS['funds'])