from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from portfolio.management.commands.seed_portfolios import ASSETS, get_asset
from portfolio.models import Portfolio, PortfolioSet, PortfolioWeight
from portfolio.services.publishing import publish_set

SEED_V2 = {
    'C1': ('LOW', 10, {'YAGHOUT': 80, 'AYAR': 15, 'ARAM': 5}),
    'C2': ('LOW', 25, {'YAGHOUT': 70, 'AYAR': 20, 'ARAM': 10}),
    'C3': ('LOW', 30, {'YAGHOUT': 60, 'AYAR': 20, 'ARAM': 20}),
    'M1': ('MEDIUM', 40, {'YAGHOUT': 45, 'AYAR': 25, 'ARAM': 30}),
    'M2': ('MEDIUM', 52, {'YAGHOUT': 35, 'AYAR': 25, 'ARAM': 40}),
    'M3': ('MEDIUM', 60, {'YAGHOUT': 25, 'AYAR': 25, 'ARAM': 50}),
    'A1': ('HIGH', 70, {'YAGHOUT': 15, 'AYAR': 25, 'ARAM': 60}),
    'A2': ('HIGH', 80, {'YAGHOUT': 10, 'AYAR': 25, 'ARAM': 65}),
    'A3': ('HIGH', 90, {'YAGHOUT': 5, 'AYAR': 20, 'ARAM': 75}),
}


class Command(BaseCommand):
    help = 'Seed portfolio set v2 (9 fixed portfolios, no BTC)'

    @transaction.atomic
    def handle(self, *args, **options):
        if PortfolioSet.objects.filter(version=2).exists():
            self.stdout.write('v2 already exists')
            return

        symbols = {s for _, _, weights in SEED_V2.values() for s in weights}
        assets = {s: get_asset(s, *ASSETS[s]) for s in symbols}
        portfolio_set = PortfolioSet.objects.create(version=2)

        for code, (profile, score, weights) in SEED_V2.items():
            if sum(weights.values()) != 100 or len(weights) != 3 or min(weights.values()) <= 0:
                raise ValueError(f'invalid weights for {code}')
            portfolio = Portfolio.objects.create(
                portfolio_set=portfolio_set, code=code, profile=profile, risk_score=score)
            PortfolioWeight.objects.bulk_create([
                PortfolioWeight(portfolio=portfolio, asset=assets[s], weight=Decimal(w))
                for s, w in weights.items()
            ])

        publish_set(portfolio_set)
        self.stdout.write('v2 created and published')