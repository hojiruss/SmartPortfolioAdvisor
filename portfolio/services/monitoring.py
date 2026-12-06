from decimal import Decimal
from django.conf import settings
from market.redis_interface import PriceStoreUnavailable, get_store
from portfolio.models import Holding


ASSET_PRICE_SYMBOL = {
    'YAGHOUT': 'YAGHOUT_IRT',
    'AYAR': 'AYAR_IRT',
    'ARAM': 'ARAM_IRT',
    'BTC': 'BTC_IRT',
}

CENT = Decimal('0.01')


from decimal import Decimal

from django.conf import settings

from market.redis_interface import PriceStoreUnavailable, get_store
from portfolio.models import Holding

ASSET_PRICE_SYMBOL = {
    'YAGHOUT': 'YAGHOUT_IRT',
    'AYAR': 'AYAR_IRT',
    'ARAM': 'ARAM_IRT',
    'BTC': 'BTC_IRT',
}
CENT = Decimal('0.01')


def monitor(user, recommendation, store=None):
    threshold = Decimal(str(settings.REBALANCE_THRESHOLD_PERCENT))
    base = {'portfolio_code': recommendation.portfolio.code, 'threshold_percent': threshold}
    target = {w.asset_id: w for w in recommendation.portfolio.weights.select_related('asset')}
    holdings = list(Holding.objects.filter(user=user).select_related('asset'))

    if not holdings:
        rows = [{'symbol': w.asset.symbol, 'asset_name': w.asset.asset_name,
                 'target_percent': w.weight} for w in target.values()]
        return {**base, 'status': 'NO_HOLDINGS', 'needs_rebalance': None, 'rows': rows}

    symbols = sorted({ASSET_PRICE_SYMBOL[h.asset.symbol]
                      for h in holdings if h.asset.symbol in ASSET_PRICE_SYMBOL})
    try:
        prices = (store or get_store()).get_all_prices(symbols)
    except PriceStoreUnavailable:
        return {**base, 'status': 'PRICE_UNAVAILABLE', 'needs_rebalance': None, 'rows': []}

    values, missing = {}, []
    for h in holdings:
        item = prices.get(ASSET_PRICE_SYMBOL.get(h.asset.symbol))
        if item is None:
            missing.append(h.asset.asset_name)
        else:
            values[h.asset_id] = h.quantity * Decimal(item['price'])

    total = sum(values.values(), Decimal(0))
    if missing or total <= 0:
        return {**base, 'status': 'PRICE_UNAVAILABLE', 'needs_rebalance': None,
                'missing_prices': missing, 'rows': []}

    assets = {h.asset_id: h.asset for h in holdings} | {k: w.asset for k, w in target.items()}
    rows, worst = [], Decimal(0)
    for asset_id, asset in assets.items():
        target_pct = target[asset_id].weight if asset_id in target else Decimal(0)
        value = values.get(asset_id, Decimal(0))
        current_pct = value / total * 100
        diff = current_pct - target_pct
        worst = max(worst, abs(diff))
        rows.append({
            'symbol': asset.symbol,
            'asset_name': asset.asset_name,
            'value': value.quantize(CENT),
            'current_percent': current_pct.quantize(CENT),
            'target_percent': target_pct,
            'diff_percent': diff.quantize(CENT),
            'exceeds_threshold': abs(diff) > threshold,
        })

    return {**base, 'status': 'OK', 'total_value': total.quantize(CENT),
            'needs_rebalance': worst > threshold, 'rows': rows}