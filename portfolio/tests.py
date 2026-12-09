from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from assessment.models import RiskAssessment
from core.models import AcceptedAssets
from market.redis_interface import PriceStoreUnavailable
from portfolio.models import Holding, Portfolio, PortfolioSet, Proposal
from portfolio.services.monitoring import monitor
from portfolio.services.proposal import ProposalError, get_current_proposal, reissue_proposal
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


AMOUNT = Decimal('50000000')
T0 = timezone.now().replace(microsecond=0)


def completed_assessment(user, score, amount=AMOUNT, completed_at=T0):
    return RiskAssessment.objects.create(
        user=user, status=RiskAssessment.Status.COMPLETED, risk_score=score,
        investment_amount=amount, completed_at=completed_at)


class ProposalIssueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_portfolios_v2')
        cls.user = User.objects.create(email='u@example.com', username='u@example.com')

    def test_first_issue_picks_nearest_model_in_group_and_lasts_48_hours(self):
        assessment = completed_assessment(self.user, 52)
        proposal = get_current_proposal(self.user, now=T0)
        self.assertEqual(proposal.assessment, assessment)
        self.assertEqual(proposal.portfolio.code, 'M2')
        self.assertEqual(proposal.status, Proposal.Status.ACTIVE)
        self.assertEqual(proposal.amount, AMOUNT)
        self.assertEqual(proposal.currency, 'IRT')
        self.assertIsNone(proposal.previous)
        self.assertEqual(proposal.issued_at, T0)
        self.assertEqual(proposal.expires_at - proposal.issued_at, timedelta(hours=48))

    def test_second_call_returns_the_same_proposal(self):
        completed_assessment(self.user, 75)
        first = get_current_proposal(self.user, now=T0)
        second = get_current_proposal(self.user, now=T0 + timedelta(hours=1))
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.portfolio.code, 'A1')
        self.assertEqual(Proposal.objects.count(), 1)

    def test_no_completed_assessment(self):
        with self.assertRaises(ProposalError) as ctx:
            get_current_proposal(self.user)
        self.assertEqual(ctx.exception.status, 404)

    def test_no_active_portfolio_set(self):
        completed_assessment(self.user, 52)
        PortfolioSet.objects.update(is_active=False)
        with self.assertRaises(ProposalError) as ctx:
            get_current_proposal(self.user)
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(Proposal.objects.count(), 0)

    def test_assessment_without_amount_cannot_get_a_proposal(self):
        completed_assessment(self.user, 52, amount=None)
        with self.assertRaises(ProposalError) as ctx:
            get_current_proposal(self.user)
        self.assertEqual(ctx.exception.status, 422)

    def test_still_active_one_second_before_48_hours(self):
        completed_assessment(self.user, 52)
        proposal = get_current_proposal(self.user, now=T0)
        again = get_current_proposal(self.user, now=proposal.expires_at - timedelta(seconds=1))
        self.assertEqual(again.status, Proposal.Status.ACTIVE)

    def test_expires_exactly_at_48_hours_and_is_not_reissued_automatically(self):
        completed_assessment(self.user, 52)
        proposal = get_current_proposal(self.user, now=T0)
        expired = get_current_proposal(self.user, now=proposal.expires_at)
        self.assertEqual(expired.pk, proposal.pk)
        self.assertEqual(expired.status, Proposal.Status.EXPIRED)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, Proposal.Status.EXPIRED)
        self.assertEqual(Proposal.objects.count(), 1)

    def test_database_allows_only_one_active_proposal_per_user(self):
        completed_assessment(self.user, 52)
        proposal = get_current_proposal(self.user, now=T0)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Proposal.objects.create(
                user=self.user, assessment=proposal.assessment, portfolio=proposal.portfolio,
                amount=AMOUNT, expires_at=T0 + timedelta(hours=48))

    def test_new_assessment_supersedes_the_active_proposal(self):
        completed_assessment(self.user, 52, completed_at=T0)
        old = get_current_proposal(self.user, now=T0)
        new_assessment = completed_assessment(self.user, 75, completed_at=T0 + timedelta(hours=1))
        new = get_current_proposal(self.user, now=T0 + timedelta(hours=2))
        self.assertNotEqual(new.pk, old.pk)
        self.assertEqual(new.assessment, new_assessment)
        self.assertEqual(new.portfolio.code, 'A1')
        old.refresh_from_db()
        self.assertEqual(old.status, Proposal.Status.SUPERSEDED)
        self.assertEqual(Proposal.objects.filter(user=self.user, status='ACTIVE').count(), 1)

    def test_new_assessment_after_expiry_issues_a_fresh_proposal_and_keeps_old_expired(self):
        completed_assessment(self.user, 52, completed_at=T0)
        old = get_current_proposal(self.user, now=T0)
        get_current_proposal(self.user, now=old.expires_at)
        new_assessment = completed_assessment(self.user, 20, completed_at=old.expires_at)
        new = get_current_proposal(self.user, now=old.expires_at + timedelta(minutes=1))
        self.assertEqual(new.assessment, new_assessment)
        self.assertEqual(new.status, Proposal.Status.ACTIVE)
        self.assertEqual(new.portfolio.code, 'C2')
        old.refresh_from_db()
        self.assertEqual(old.status, Proposal.Status.EXPIRED)


class ProposalReissueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_portfolios_v2')
        cls.user = User.objects.create(email='r@example.com', username='r@example.com')
        cls.assessment = completed_assessment(cls.user, 52)

    def expired_proposal(self, now=T0):
        proposal = get_current_proposal(self.user, now=now)
        return get_current_proposal(self.user, now=proposal.expires_at)

    def test_cannot_reissue_while_the_proposal_is_valid(self):
        get_current_proposal(self.user, now=T0)
        with self.assertRaises(ProposalError) as ctx:
            reissue_proposal(self.user, now=T0 + timedelta(hours=10))
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(Proposal.objects.count(), 1)

    def test_reissue_after_expiry_keeps_assessment_score_and_amount(self):
        old = self.expired_proposal()
        now = old.expires_at + timedelta(hours=3)
        new = reissue_proposal(self.user, now=now)
        self.assertNotEqual(new.pk, old.pk)
        self.assertEqual(new.status, Proposal.Status.ACTIVE)
        self.assertEqual(new.assessment, self.assessment)
        self.assertEqual(new.portfolio.code, 'M2')
        self.assertEqual(new.amount, old.amount)
        self.assertEqual(new.previous, old)
        self.assertEqual(new.issued_at, now)
        self.assertEqual(new.expires_at, now + timedelta(hours=48))
        old.refresh_from_db()
        self.assertEqual(old.status, Proposal.Status.EXPIRED)
        self.assertEqual(RiskAssessment.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Proposal.objects.filter(user=self.user, status='ACTIVE').count(), 1)

    def test_reissue_uses_the_portfolio_set_that_is_active_now_with_the_same_score(self):
        old = self.expired_proposal()
        call_command('seed_portfolios')
        PortfolioSet.objects.update(is_active=False)
        PortfolioSet.objects.filter(version=1).update(is_active=True)
        new = reissue_proposal(self.user, now=old.expires_at)
        self.assertEqual(new.portfolio.portfolio_set.version, 1)
        self.assertEqual(new.assessment.risk_score, 52)

    def test_second_reissue_right_after_the_first_is_rejected(self):
        old = self.expired_proposal()
        reissue_proposal(self.user, now=old.expires_at)
        with self.assertRaises(ProposalError) as ctx:
            reissue_proposal(self.user, now=old.expires_at + timedelta(minutes=1))
        self.assertEqual(ctx.exception.status, 409)

    def test_reissue_chain_links_each_proposal_to_the_expired_one(self):
        first = self.expired_proposal()
        second = reissue_proposal(self.user, now=first.expires_at)
        get_current_proposal(self.user, now=second.expires_at)
        third = reissue_proposal(self.user, now=second.expires_at)
        self.assertEqual(third.previous, second)
        self.assertEqual(second.previous, first)

    def test_reissue_without_any_assessment(self):
        other = User.objects.create(email='n@example.com', username='n@example.com')
        with self.assertRaises(ProposalError) as ctx:
            reissue_proposal(other)
        self.assertEqual(ctx.exception.status, 404)


class ProposalViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_portfolios_v2')
        cls.user = User.objects.create(email='v@example.com', username='v@example.com')

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = reverse('portfolio_proposal')
        self.reissue_url = reverse('portfolio_proposal_reissue')

    def expire_now(self):
        Proposal.objects.filter(user=self.user).update(
            expires_at=timezone.now() - timedelta(seconds=1))

    def test_requires_authentication(self):
        anonymous = APIClient()
        self.assertEqual(anonymous.get(self.url).status_code, 401)
        self.assertEqual(anonymous.post(self.reissue_url).status_code, 401)

    def test_no_assessment_gives_404(self):
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_active_proposal_shape_and_split(self):
        completed_assessment(self.user, 52)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['status'], 'ACTIVE')
        self.assertEqual(data['portfolio_code'], 'M2')
        self.assertEqual(data['currency'], 'IRT')
        self.assertIn('proposal_id', data)
        self.assertIn('expires_at', data)
        self.assertIn('disclaimer', data)
        items = [(i['symbol'], Decimal(i['weight_percent']), Decimal(i['amount'])) for i in data['items']]
        self.assertEqual(items, [
            ('ARAM', Decimal('40.00'), Decimal('20000000')),
            ('YAGHOUT', Decimal('35.00'), Decimal('17500000')),
            ('AYAR', Decimal('25.00'), Decimal('12500000')),
        ])
        self.assertEqual(sum(i[2] for i in items), AMOUNT)

    def test_amount_query_param_only_changes_the_preview(self):
        completed_assessment(self.user, 52)
        data = self.client.get(self.url, {'amount': '20000000'}).json()
        self.assertEqual(Decimal(data['amount']), Decimal('20000000'))
        self.assertEqual(Proposal.objects.get().amount, AMOUNT)

    def test_invalid_amount_is_rejected(self):
        completed_assessment(self.user, 52)
        for raw in ('abc', '-5', '0', 'NaN', 'Infinity'):
            with self.subTest(raw=raw):
                self.assertEqual(self.client.get(self.url, {'amount': raw}).status_code, 400)

    def test_expired_proposal_returns_message_and_no_allocation(self):
        completed_assessment(self.user, 52)
        self.client.get(self.url)
        self.expire_now()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['status'], 'EXPIRED')
        self.assertTrue(data['can_reissue'])
        self.assertTrue(data['message'])
        self.assertNotIn('items', data)
        self.assertEqual(Proposal.objects.count(), 1)

    def test_reissue_is_rejected_while_valid_and_works_after_expiry(self):
        completed_assessment(self.user, 52)
        first = self.client.get(self.url).json()
        self.assertEqual(self.client.post(self.reissue_url).status_code, 409)
        self.expire_now()
        response = self.client.post(self.reissue_url)
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data['status'], 'ACTIVE')
        self.assertEqual(data['portfolio_code'], 'M2')
        self.assertEqual(len(data['items']), 3)
        self.assertNotEqual(data['proposal_id'], first['proposal_id'])
        self.assertEqual(self.client.get(self.url).json()['proposal_id'], data['proposal_id'])

    def test_reissue_does_not_accept_get(self):
        self.assertEqual(self.client.get(self.reissue_url).status_code, 405)

    def test_monitor_endpoint_uses_the_current_proposal(self):
        completed_assessment(self.user, 52)
        data = self.client.get(reverse('portfolio_monitor')).json()
        self.assertEqual(data['status'], 'NO_HOLDINGS')
        self.assertEqual(data['portfolio_code'], 'M2')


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
        completed_assessment(cls.user, 52)
        cls.proposal = get_current_proposal(cls.user)  # M2: 35/25/40

    def hold(self, yaghout, ayar, aram):
        for symbol, quantity in (('YAGHOUT', yaghout), ('AYAR', ayar), ('ARAM', aram)):
            Holding.objects.create(
                user=self.user, asset=AcceptedAssets.objects.get(symbol=symbol), quantity=Decimal(quantity))

    def run_monitor(self, store=None):
        return monitor(self.user, self.proposal, store or FakeStore())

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