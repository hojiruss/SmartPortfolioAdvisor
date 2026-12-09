from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from assessment.models import RiskAssessment
from core.models import AcceptedAssets
from market.redis_interface import PriceStoreUnavailable
from portfolio.models import Holding, Portfolio, PortfolioSet, Recommendation
from portfolio.services.monitoring import monitor
from portfolio.services.recommendation import RecommendationError, get_or_create_recommendation
from portfolio.services.selection import pick_portfolio

User = get_user_model()

EXPECTED_V2 = {
    'C1': (10, {'YAGHOUT': 80, 'AYAR': 15, 'ARAM': 5}),
    'C2': (25, {'YAGHOUT': 70, 'AYAR': 20, 'ARAM': 10}),
    'C3': (30, {'YAGHOUT': 60, 'AYAR': 20, 'ARAM': 20}),
    'M1': (40, {'YAGHOUT': 45, 'AYAR': 25, 'ARAM': 30}),
    'M2': (52, {'YAGHOUT': 35, 'AYAR': 25, 'ARAM': 40}),
    'M3': (60, {'YAGHOUT': 25, 'AYAR': 25, 'ARAM': 50}),
    'A1': (70, {'YAGHOUT': 15, 'AYAR': 25, 'ARAM': 60}),
    'A2': (80, {'YAGHOUT': 10, 'AYAR': 25, 'ARAM': 65}),
    'A3': (90, {'YAGHOUT': 5, 'AYAR': 20, 'ARAM': 75}),
}


class SeedV2Tests(TestCase):
    def setUp(self):
        call_command('seed_portfolios_v2')

    def test_nine_portfolios_with_reference_scores_and_weights(self):
        portfolio_set = PortfolioSet.objects.get(version=2)
        self.assertTrue(portfolio_set.is_active)
        portfolios = {p.code: p for p in portfolio_set.portfolios.prefetch_related('weights__asset')}
        self.assertEqual(set(portfolios), set(EXPECTED_V2))
        for code, (score, weights) in EXPECTED_V2.items():
            with self.subTest(code=code):
                self.assertEqual(portfolios[code].risk_score, score)
                actual = {w.asset.symbol: int(w.weight) for w in portfolios[code].weights.all()}
                self.assertEqual(actual, weights)

    def test_bitcoin_is_in_no_portfolio(self):
        self.assertFalse(
            PortfolioSet.objects.get(version=2).portfolios.filter(weights__asset__symbol='BTC').exists())

    def test_running_twice_does_not_duplicate(self):
        call_command('seed_portfolios_v2')
        self.assertEqual(PortfolioSet.objects.filter(version=2).count(), 1)
        self.assertEqual(Portfolio.objects.count(), 9)

    def test_only_one_set_is_active_when_v1_is_also_seeded(self):
        call_command('seed_portfolios')
        self.assertEqual(PortfolioSet.objects.filter(is_active=True).count(), 1)


class SelectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_portfolios_v2')
        cls.portfolio_set = PortfolioSet.objects.get(version=2)

    def pick(self, score):
        return pick_portfolio(self.portfolio_set, score).code

    def test_group_first_then_nearest_inside_group(self):
        cases = {
            0: 'C1', 10: 'C1', 17: 'C1', 18: 'C2', 25: 'C2', 28: 'C3', 34: 'C3',
            35: 'M1',   # گروه متعادل؛ C3 اگرچه هم‌فاصله است انتخاب نمی‌شود
            40: 'M1', 52: 'M2', 60: 'M3', 64: 'M3', 65: 'M3',
            66: 'A1',   # گروه تهاجمی؛ M3 نزدیک‌تر است ولی انتخاب نمی‌شود
            70: 'A1', 74: 'A1', 80: 'A2', 90: 'A3', 100: 'A3',
        }
        for score, code in cases.items():
            with self.subTest(score=score):
                self.assertEqual(self.pick(score), code)

    def test_tie_inside_group_picks_the_lower_risk_model(self):
        self.assertEqual(self.pick(46), 'M1')   # فاصله ۶ تا M1 و M2
        self.assertEqual(self.pick(56), 'M2')   # فاصله ۴ تا M2 و M3
        self.assertEqual(self.pick(75), 'A1')   # فاصله ۵ تا A1 و A2
        self.assertEqual(self.pick(85), 'A2')   # فاصله ۵ تا A2 و A3


class RecommendationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_portfolios_v2')
        cls.user = User.objects.create(email='u@example.com', username='u@example.com')

    def completed(self, score):
        return RiskAssessment.objects.create(
            user=self.user, status=RiskAssessment.Status.COMPLETED, risk_score=score)

    def test_creates_recommendation_for_the_nearest_model_in_group(self):
        assessment = self.completed(52)
        recommendation = get_or_create_recommendation(self.user)
        self.assertEqual(recommendation.assessment, assessment)
        self.assertEqual(recommendation.portfolio.code, 'M2')

    def test_second_call_returns_the_same_recommendation(self):
        self.completed(75)
        first = get_or_create_recommendation(self.user)
        second = get_or_create_recommendation(self.user)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.portfolio.code, 'A1')
        self.assertEqual(Recommendation.objects.count(), 1)

    def test_no_completed_assessment(self):
        with self.assertRaises(RecommendationError) as ctx:
            get_or_create_recommendation(self.user)
        self.assertEqual(ctx.exception.status, 404)

    def test_no_active_portfolio_set(self):
        self.completed(52)
        PortfolioSet.objects.update(is_active=False)
        with self.assertRaises(RecommendationError) as ctx:
            get_or_create_recommendation(self.user)
        self.assertEqual(ctx.exception.status, 503)


class FakeStore:
    def __init__(self, prices=None, down=False):
        self.prices = prices
        self.down = down

    def get_all_prices(self, symbols):
        if self.down:
            raise PriceStoreUnavailable()
        if self.prices is not None:
            return {s: {'price': self.prices[s]} for s in symbols if s in self.prices}
        return {s: {'price': '1'} for s in symbols}


class MonitoringTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_portfolios_v2')
        cls.user = User.objects.create(email='m@example.com', username='m@example.com')
        RiskAssessment.objects.create(
            user=cls.user, status=RiskAssessment.Status.COMPLETED, risk_score=52)
        cls.recommendation = get_or_create_recommendation(cls.user)  # M2: 35/25/40

    def hold(self, yaghout, ayar, aram):
        for symbol, quantity in (('YAGHOUT', yaghout), ('AYAR', ayar), ('ARAM', aram)):
            Holding.objects.create(
                user=self.user, asset=AcceptedAssets.objects.get(symbol=symbol), quantity=Decimal(quantity))

    def run_monitor(self, store=None):
        return monitor(self.user, self.recommendation, store or FakeStore())

    def test_threshold_is_ten_percent(self):
        self.assertEqual(self.run_monitor()['threshold_percent'], Decimal('10'))

    def test_exact_target_is_green(self):
        self.hold(35, 25, 40)
        result = self.run_monitor()
        self.assertEqual(result['status'], 'OK')
        self.assertEqual(result['deviation_percent'], Decimal('0.00'))
        self.assertEqual(result['zone'], 'GREEN')
        self.assertFalse(result['needs_rebalance'])

    def test_below_ten_is_green(self):
        self.hold(44, 21, 35)     # اختلاف‌ها +9 و -4 و -5 → انحراف ۹
        result = self.run_monitor()
        self.assertEqual(result['deviation_percent'], Decimal('9.00'))
        self.assertEqual(result['zone'], 'GREEN')
        self.assertFalse(result['needs_rebalance'])

    def test_exactly_ten_is_red(self):
        self.hold(45, 20, 35)     # +10 و -5 و -5 → انحراف ۱۰
        result = self.run_monitor()
        self.assertEqual(result['deviation_percent'], Decimal('10.00'))
        self.assertEqual(result['zone'], 'RED')
        self.assertTrue(result['needs_rebalance'])

    def test_between_ten_and_fifteen_is_red_now(self):
        self.hold(47, 20, 33)     # +12 و -5 و -7 → انحراف ۱۲
        self.assertEqual(self.run_monitor()['zone'], 'RED')

    def test_total_deviation_is_half_of_sum_of_absolute_differences(self):
        self.hold(45, 20, 35)
        rows = {r['symbol']: r for r in self.run_monitor()['rows']}
        self.assertEqual(rows['YAGHOUT']['diff_percent'], Decimal('10.00'))
        self.assertEqual(rows['AYAR']['diff_percent'], Decimal('-5.00'))
        self.assertEqual(rows['ARAM']['diff_percent'], Decimal('-5.00'))

    def test_prices_change_the_weights(self):
        self.hold(35, 25, 40)
        # قیمت آرام دو برابر شده؛ وزن آرام بالا می‌رود
        store = FakeStore({'YAGHOUT_IRT': '1', 'AYAR_IRT': '1', 'ARAM_IRT': '2'})
        result = self.run_monitor(store)
        self.assertGreater(result['deviation_percent'], Decimal('10'))
        self.assertEqual(result['zone'], 'RED')

    def test_no_holdings(self):
        result = self.run_monitor()
        self.assertEqual(result['status'], 'NO_HOLDINGS')
        self.assertIsNone(result['zone'])
        self.assertIsNone(result['needs_rebalance'])
        self.assertEqual(len(result['rows']), 3)

    def test_price_store_down(self):
        self.hold(35, 25, 40)
        result = self.run_monitor(FakeStore(down=True))
        self.assertEqual(result['status'], 'PRICE_UNAVAILABLE')
        self.assertIsNone(result['needs_rebalance'])

    def test_missing_price_for_one_asset(self):
        self.hold(35, 25, 40)
        result = self.run_monitor(FakeStore({'YAGHOUT_IRT': '1', 'AYAR_IRT': '1'}))
        self.assertEqual(result['status'], 'PRICE_UNAVAILABLE')
        self.assertEqual(result['missing_prices'], ['آرام مفید'])