from datetime import datetime, timedelta, timezone
from decimal import Decimal

from django.test import TestCase

from .history import average_price, record_snapshots
from .models import PriceSnapshot

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


class FakeStore:
    def __init__(self, prices):
        self.prices = prices

    def get_all_prices(self, symbols):
        return {s: self.prices.get(s) for s in symbols}


def item(price, at):
    return {'price': price, 'updated_at': at.isoformat(), 'sources_used': 2}


class SnapshotTests(TestCase):
    def test_records_each_symbol_and_skips_missing(self):
        store = FakeStore({'AYAR_IRT': item('1500', T0), 'ARAM_IRT': None})
        saved = record_snapshots(['AYAR_IRT', 'ARAM_IRT'], store)
        self.assertEqual(saved, 1)
        snap = PriceSnapshot.objects.get()
        self.assertEqual((snap.symbol, snap.price, snap.observed_at), ('AYAR_IRT', Decimal('1500'), T0))

    def test_recording_the_same_price_twice_does_not_duplicate(self):
        store = FakeStore({'AYAR_IRT': item('1500', T0)})
        record_snapshots(['AYAR_IRT'], store)
        self.assertEqual(record_snapshots(['AYAR_IRT'], store), 0)
        self.assertEqual(PriceSnapshot.objects.count(), 1)

    def test_average_uses_only_the_requested_window_and_symbol(self):
        for hours, price in ((0, '100'), (24, '200'), (48, '300'), (49, '9999')):
            PriceSnapshot.objects.create(symbol='AYAR_IRT', price=Decimal(price),
                                         observed_at=T0 + timedelta(hours=hours))
        PriceSnapshot.objects.create(symbol='ARAM_IRT', price=Decimal('1'), observed_at=T0)
        self.assertEqual(average_price('AYAR_IRT', T0, T0 + timedelta(hours=48)), Decimal('200'))

    def test_average_is_none_without_data(self):
        self.assertIsNone(average_price('AYAR_IRT', T0, T0 + timedelta(hours=48)))