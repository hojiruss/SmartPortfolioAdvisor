from decimal import Decimal

from django.db.models import Avg
from django.utils.dateparse import parse_datetime

from .models import PriceSnapshot
from .redis_interface import get_store


def record_snapshots(symbols, store=None):
    """آخرین قیمت هر نماد را (اگر قبلاً ثبت نشده) در تاریخچه ذخیره می‌کند."""
    store = store or get_store()
    saved = 0
    for symbol, item in store.get_all_prices(list(symbols)).items():
        if item is None:
            continue
        _, created = PriceSnapshot.objects.get_or_create(
            symbol=symbol,
            observed_at=parse_datetime(item['updated_at']),
            defaults={'price': Decimal(item['price'])},
        )
        saved += created
    return saved


def average_price(symbol, start, end):
    value = PriceSnapshot.objects.filter(
        symbol=symbol, observed_at__gte=start, observed_at__lte=end,
    ).aggregate(avg=Avg('price'))['avg']
    return None if value is None else Decimal(str(value))