from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from assessment.models import RiskAssessment
from market.models import PriceSnapshot
from portfolio.models import ActivePortfolio, Holding, Proposal, Registration
from portfolio.services.activation import confirm_registration, resolve_holdings, save_registration
from portfolio.services.proposal import get_current_proposal, reissue_proposal
from portfolio.services.registration import RegistrationError, evaluate
from portfolio.tasks import resolve_pending_holdings_task

User = get_user_model()
T0 = datetime(2026, 12, 9, 10, 0, tzinfo=dt_timezone.utc)

# پرتفوی M2 = یاقوت ۳۵ / عیار ۲۵ / آرام ۴۰
EXACT = [('YAGHOUT', Decimal('17500000')), ('AYAR', Decimal('12500000')), ('ARAM', Decimal('20000000'))]
EXACT_VALUES = ('17500000', '12500000', '20000000')


def make_user(email):
    user = User.objects.create(email=email, username=email)
    RiskAssessment.objects.create(
        user=user, status=RiskAssessment.Status.COMPLETED, risk_score=52,
        investment_amount=Decimal('50000000'), completed_at=T0)
    return user


def amounts(y, a, r):
    return [('YAGHOUT', Decimal(y)), ('AYAR', Decimal(a)), ('ARAM', Decimal(r))]


class BaseCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_portfolios_v2')

    def setUp(self):
        self.user = make_user(f'{self._testMethodName[:30]}@example.com')

    def proposal(self, now=T0):
        return get_current_proposal(self.user, now=now)


class EvaluateTests(BaseCase):
    def check(self, y, a, r):
        return evaluate(self.proposal(), {'YAGHOUT': Decimal(y), 'AYAR': Decimal(a), 'ARAM': Decimal(r)})

    def test_exact_split_has_zero_deviation(self):
        result = self.check(17_500_000, 12_500_000, 20_000_000)
        self.assertEqual(result['deviation_percent'], Decimal('0.00'))
        self.assertTrue(result['can_confirm'])

    def test_exactly_two_percent_is_accepted(self):
        result = self.check(37_000_000, 25_000_000, 38_000_000)   # +2 و ۰ و -2
        self.assertEqual(result['deviation_percent'], Decimal('2.00'))
        self.assertTrue(result['can_confirm'])

    def test_just_over_two_percent_is_rejected(self):
        result = self.check(37_010_000, 25_000_000, 37_990_000)
        self.assertEqual(result['problems'][0]['code'], 'DEVIATION_TOO_HIGH')
        self.assertFalse(result['can_confirm'])

    def test_missing_fund_is_reported_and_blocks(self):
        result = evaluate(self.proposal(), {'YAGHOUT': Decimal('17500000'), 'AYAR': Decimal('12500000')})
        self.assertEqual(result['problems'][0]['code'], 'MISSING_FUNDS')
        self.assertEqual(result['missing'], ['ARAM'])
        self.assertIsNone(result['deviation_percent'])

    def test_total_below_minimum_blocks_even_with_exact_split(self):
        result = self.check(3_465_000, 2_475_000, 3_960_000)     # جمع ۹٫۹ میلیون
        self.assertEqual([p['code'] for p in result['problems']], ['BELOW_MINIMUM'])

    def test_exactly_the_minimum_is_accepted(self):
        self.assertTrue(self.check(3_500_000, 2_500_000, 4_000_000)['can_confirm'])


class DraftTests(BaseCase):
    def test_partial_draft_is_saved_and_replaced_as_a_whole(self):
        save_registration(self.user, [('YAGHOUT', Decimal('1000000'))], now=T0)
        _, reg = save_registration(self.user, [('AYAR', Decimal('5')), ('ARAM', Decimal('6'))], now=T0)
        self.assertEqual({l.asset.symbol: l.amount for l in reg.lines.all()},
                         {'AYAR': Decimal('5'), 'ARAM': Decimal('6')})
        self.assertEqual(Registration.objects.count(), 1)

    def test_unknown_or_duplicate_fund_is_rejected(self):
        with self.assertRaises(RegistrationError) as ctx:
            save_registration(self.user, [('BTC', Decimal('1'))], now=T0)
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(RegistrationError):
            save_registration(self.user, [('AYAR', Decimal('1')), ('AYAR', Decimal('2'))], now=T0)

    def test_saving_on_an_expired_proposal_is_rejected(self):
        proposal = self.proposal()
        with self.assertRaises(RegistrationError) as ctx:
            save_registration(self.user, amounts(*EXACT_VALUES), now=proposal.expires_at)
        self.assertEqual(ctx.exception.status, 409)
        self.assertTrue(ctx.exception.extra['can_reissue'])


class ConfirmTests(BaseCase):
    def test_confirm_activates_portfolio_and_starts_one_free_month(self):
        proposal = self.proposal()
        save_registration(self.user, amounts(*EXACT_VALUES), now=T0)
        active = confirm_registration(self.user, now=T0 + timedelta(hours=5))
        self.assertEqual(active.activated_at, T0 + timedelta(hours=5))
        self.assertEqual(active.free_until, datetime(2027, 1, 9, 15, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(active.portfolio.code, 'M2')
        self.assertIsNone(active.holdings_resolved_at)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, Proposal.Status.USED)
        self.assertEqual(proposal.registration.status, Registration.Status.CONFIRMED)

    def test_free_month_is_a_calendar_month_with_end_of_month_clamping(self):
        issued = datetime(2027, 1, 31, 7, 0, tzinfo=dt_timezone.utc)
        self.proposal(now=issued)
        save_registration(self.user, amounts(*EXACT_VALUES), now=issued)
        active = confirm_registration(self.user, now=datetime(2027, 1, 31, 8, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(active.free_until, datetime(2027, 2, 28, 8, 0, tzinfo=dt_timezone.utc))

    def test_incomplete_registration_is_not_confirmed(self):
        proposal = self.proposal()
        save_registration(self.user, EXACT[:2], now=T0)
        with self.assertRaises(RegistrationError) as ctx:
            confirm_registration(self.user, now=T0)
        self.assertEqual(ctx.exception.status, 422)
        self.assertEqual(ctx.exception.extra['problems'][0]['code'], 'MISSING_FUNDS')
        self.assertFalse(ActivePortfolio.objects.exists())
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, Proposal.Status.ACTIVE)

    def test_nothing_registered_at_all(self):
        self.proposal()
        with self.assertRaises(RegistrationError) as ctx:
            confirm_registration(self.user, now=T0)
        self.assertEqual(ctx.exception.status, 422)

    def test_deviation_over_tolerance_is_not_confirmed(self):
        self.proposal()
        save_registration(self.user, amounts('37010000', '25000000', '37990000'), now=T0)
        with self.assertRaises(RegistrationError) as ctx:
            confirm_registration(self.user, now=T0)
        self.assertEqual(ctx.exception.extra['problems'][0]['code'], 'DEVIATION_TOO_HIGH')
        self.assertEqual(ctx.exception.extra['deviation_percent'], Decimal('2.01'))

    def test_confirm_rechecks_proposal_validity(self):
        proposal = self.proposal()
        save_registration(self.user, amounts(*EXACT_VALUES), now=T0)
        with self.assertRaises(RegistrationError) as ctx:
            confirm_registration(self.user, now=proposal.expires_at)
        self.assertEqual(ctx.exception.status, 409)
        self.assertFalse(ActivePortfolio.objects.exists())

    def test_confirming_twice_is_rejected(self):
        self.proposal()
        save_registration(self.user, amounts(*EXACT_VALUES), now=T0)
        confirm_registration(self.user, now=T0)
        with self.assertRaises(RegistrationError) as ctx:
            confirm_registration(self.user, now=T0 + timedelta(minutes=1))
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ActivePortfolio.objects.count(), 1)

    def test_a_used_proposal_cannot_expire_or_be_reissued(self):
        proposal = self.proposal()
        save_registration(self.user, amounts(*EXACT_VALUES), now=T0)
        confirm_registration(self.user, now=T0)
        later = proposal.expires_at + timedelta(days=30)
        self.assertEqual(get_current_proposal(self.user, now=later).status, Proposal.Status.USED)
        from portfolio.services.proposal import ProposalError
        with self.assertRaises(ProposalError) as ctx:
            reissue_proposal(self.user, now=later)
        self.assertEqual(ctx.exception.status, 409)

    def test_database_allows_one_active_portfolio_per_user(self):
        self.proposal()
        save_registration(self.user, amounts(*EXACT_VALUES), now=T0)
        active = confirm_registration(self.user, now=T0)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ActivePortfolio.objects.create(
                user=self.user, proposal=active.proposal, registration=active.registration,
                portfolio=active.portfolio, activated_at=T0, free_until=T0)


class ExpiryTests(BaseCase):
    def test_expiry_removes_the_draft_from_the_active_flow(self):
        proposal = self.proposal()
        save_registration(self.user, EXACT[:2], now=T0)
        get_current_proposal(self.user, now=proposal.expires_at)
        self.assertEqual(Registration.objects.get().status, Registration.Status.EXPIRED)

    def test_reissue_carries_the_registered_amounts_to_the_new_proposal(self):
        old = self.proposal()
        save_registration(self.user, amounts(*EXACT_VALUES), now=T0)
        get_current_proposal(self.user, now=old.expires_at)
        new = reissue_proposal(self.user, now=old.expires_at)
        carried = Registration.objects.get(proposal=new)
        self.assertEqual(carried.status, Registration.Status.DRAFT)
        self.assertEqual({l.asset.symbol: l.amount for l in carried.lines.all()},
                         {'YAGHOUT': Decimal('17500000'), 'AYAR': Decimal('12500000'), 'ARAM': Decimal('20000000')})
        self.assertEqual(Registration.objects.get(proposal=old).status, Registration.Status.EXPIRED)
        # بدون ثبت دوباره، همان مبلغ‌ها تأیید می‌شوند
        active = confirm_registration(self.user, now=old.expires_at)
        self.assertEqual(active.proposal, new)
        self.assertEqual(active.registration.lines.count(), 3)

    def test_carried_amounts_are_rechecked_against_the_new_proposal(self):
        old = self.proposal()
        save_registration(self.user, amounts('37010000', '25000000', '37990000'), now=T0)
        get_current_proposal(self.user, now=old.expires_at)
        reissue_proposal(self.user, now=old.expires_at)
        with self.assertRaises(RegistrationError) as ctx:
            confirm_registration(self.user, now=old.expires_at)
        self.assertEqual(ctx.exception.extra['problems'][0]['code'], 'DEVIATION_TOO_HIGH')

    def test_reissue_without_a_draft_creates_no_registration(self):
        old = self.proposal()
        get_current_proposal(self.user, now=old.expires_at)
        reissue_proposal(self.user, now=old.expires_at)
        self.assertEqual(Registration.objects.count(), 0)

    def test_new_assessment_removes_the_old_draft_from_the_active_flow(self):
        self.proposal()
        save_registration(self.user, EXACT[:2], now=T0)
        RiskAssessment.objects.create(
            user=self.user, status=RiskAssessment.Status.COMPLETED, risk_score=75,
            investment_amount=Decimal('50000000'), completed_at=T0 + timedelta(hours=1))
        get_current_proposal(self.user, now=T0 + timedelta(hours=2))
        self.assertEqual(Registration.objects.get().status, Registration.Status.EXPIRED)


class ResolveHoldingsTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.proposal()
        save_registration(self.user, amounts(*EXACT_VALUES), now=T0)
        self.active = confirm_registration(self.user, now=T0)

    def snap(self, symbol, price, hours):
        PriceSnapshot.objects.create(symbol=symbol, price=Decimal(price),
                                     observed_at=T0 + timedelta(hours=hours))

    def seed_prices(self):
        for symbol, a, b in (('YAGHOUT_IRT', '1000', '1200'), ('AYAR_IRT', '10000', '10000'),
                             ('ARAM_IRT', '2000', '3000')):
            self.snap(symbol, a, 1)
            self.snap(symbol, b, 40)
            self.snap(symbol, '99999999', 60)       # بیرون از پنجره‌ی ۴۸ ساعته

    def test_waits_until_the_48_hour_window_is_over(self):
        self.seed_prices()
        self.assertEqual(resolve_holdings(self.active, now=T0 + timedelta(hours=47)), 'WAITING')
        self.assertFalse(Holding.objects.exists())

    def test_no_prices_keeps_it_pending(self):
        self.assertEqual(resolve_holdings(self.active, now=T0 + timedelta(hours=49)), 'NO_PRICES')
        self.active.refresh_from_db()
        self.assertIsNone(self.active.holdings_resolved_at)

    def test_one_fund_without_prices_keeps_everything_pending(self):
        self.snap('YAGHOUT_IRT', '1000', 1)
        self.snap('AYAR_IRT', '1000', 1)
        self.assertEqual(resolve_holdings(self.active, now=T0 + timedelta(hours=49)), 'NO_PRICES')
        self.assertFalse(Holding.objects.exists())

    def test_amount_is_divided_by_the_two_day_average_price(self):
        self.seed_prices()
        now = T0 + timedelta(hours=49)
        self.assertEqual(resolve_holdings(self.active, now=now), 'RESOLVED')
        qty = {h.asset.symbol: h.quantity for h in Holding.objects.select_related('asset')}
        self.assertEqual(qty['YAGHOUT'], Decimal('15909.09090909'))   # ۱۷٫۵ میلیون ÷ میانگین ۱۱۰۰
        self.assertEqual(qty['AYAR'], Decimal('1250'))
        self.assertEqual(qty['ARAM'], Decimal('8000'))                # میانگین ۲۵۰۰
        self.active.refresh_from_db()
        self.assertEqual(self.active.holdings_resolved_at, now)

    def test_resolving_is_idempotent_and_overwrites_manual_holdings(self):
        self.seed_prices()
        aram = self.active.registration.lines.get(asset__symbol='ARAM').asset
        Holding.objects.create(user=self.user, asset=aram, quantity=Decimal('1'))
        now = T0 + timedelta(hours=49)
        resolve_holdings(self.active, now=now)
        self.assertEqual(resolve_holdings(self.active, now=now + timedelta(hours=1)), 'ALREADY')
        self.assertEqual(Holding.objects.count(), 3)
        self.assertEqual(Holding.objects.get(asset=aram).quantity, Decimal('8000'))

    def test_celery_task_resolves_only_due_registrations(self):
        self.seed_prices()
        from unittest import mock
        with mock.patch('portfolio.services.activation.timezone.now', return_value=T0 + timedelta(hours=49)):
            result = resolve_pending_holdings_task()
        self.assertEqual(result, {self.active.pk: 'RESOLVED'})


class RegistrationViewTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = reverse('portfolio_registration')
        self.confirm_url = reverse('portfolio_registration_confirm')
        self.active_url = reverse('portfolio_active')

    def lines(self, y, a, r):
        return {'lines': [{'symbol': 'YAGHOUT', 'amount': y}, {'symbol': 'AYAR', 'amount': a},
                          {'symbol': 'ARAM', 'amount': r}]}

    def test_requires_authentication(self):
        anon = APIClient()
        for call in (anon.get(self.url), anon.put(self.url, {}, format='json'),
                     anon.post(self.confirm_url), anon.get(self.active_url)):
            self.assertEqual(call.status_code, 401)

    def test_empty_registration_shape(self):
        data = self.client.get(self.url).json()
        self.assertEqual(data['status'], 'DRAFT')
        self.assertEqual(data['missing'], ['ARAM', 'YAGHOUT', 'AYAR'])
        self.assertFalse(data['can_confirm'])
        self.assertEqual(Decimal(data['tolerance_percent']), Decimal('2'))

    def test_put_then_get_and_confirm_flow(self):
        response = self.client.put(self.url, self.lines('17500000', '12500000', '20000000'), format='json')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['can_confirm'])
        self.assertEqual(Decimal(data['deviation_percent']), Decimal('0'))
        self.assertEqual(self.client.get(self.active_url).status_code, 404)

        confirmed = self.client.post(self.confirm_url)
        self.assertEqual(confirmed.status_code, 201)
        body = confirmed.json()
        self.assertEqual(body['holdings_status'], 'PENDING_PRICES')
        self.assertEqual(body['portfolio_code'], 'M2')
        self.assertEqual(len(body['lines']), 3)
        self.assertEqual(self.client.get(self.active_url).json()['status'], 'ACTIVE')
        self.assertEqual(self.client.post(self.confirm_url).status_code, 409)
        self.assertEqual(self.client.get(reverse('portfolio_proposal')).json()['status'], 'USED')

    def test_confirm_with_incomplete_registration_returns_problems(self):
        self.client.put(self.url, {'lines': [{'symbol': 'AYAR', 'amount': '12500000'}]}, format='json')
        response = self.client.post(self.confirm_url)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()['problems'][0]['code'], 'MISSING_FUNDS')

    def test_invalid_input_is_rejected(self):
        for body in ({}, {'lines': []}, {'lines': [{'symbol': 'AYAR', 'amount': '0'}]},
                     {'lines': [{'symbol': 'AYAR', 'amount': '10.5'}]},
                     {'lines': [{'symbol': 'AYAR', 'amount': '-3'}]}, {'lines': [{'symbol': 'AYAR'}]}):
            with self.subTest(body=body):
                self.assertEqual(self.client.put(self.url, body, format='json').status_code, 400)
        response = self.client.put(self.url, {'lines': [{'symbol': 'BTC', 'amount': '5'}]}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_expired_proposal_shows_message_and_blocks_writes(self):
        self.client.get(self.url)
        Proposal.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        data = self.client.get(self.url).json()
        self.assertEqual(data['status'], 'PROPOSAL_EXPIRED')
        self.assertTrue(data['can_reissue'])
        self.assertEqual(self.client.put(self.url, self.lines('1', '1', '1'), format='json').status_code, 409)
        self.assertEqual(self.client.post(self.confirm_url).status_code, 409)

    def test_full_expiry_reissue_confirm_without_re_entering(self):
        self.client.put(self.url, self.lines('17500000', '12500000', '20000000'), format='json')
        Proposal.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.get(self.url).json()['status'], 'PROPOSAL_EXPIRED')
        self.assertEqual(self.client.post(reverse('portfolio_proposal_reissue')).status_code, 201)
        data = self.client.get(self.url).json()
        self.assertEqual(data['status'], 'DRAFT')
        self.assertTrue(data['can_confirm'])
        self.assertEqual(self.client.post(self.confirm_url).status_code, 201)