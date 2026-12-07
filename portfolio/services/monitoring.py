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


def classify(deviation, yellow, red):
    if deviation >= red:
        return 'RED'
    if deviation >= yellow:
        return 'YELLOW'
    return 'GREEN'


def monitor(user, recommendation, store=None):
    yellow = Decimal(str(settings.REBALANCE_YELLOW_FROM_PERCENT))
    red = Decimal(str(settings.REBALANCE_RED_FROM_PERCENT))
    base = {'portfolio_code': recommendation.portfolio.code,
            'yellow_from_percent': yellow, 'red_from_percent': red}
    target = {w.asset_id: w for w in recommendation.portfolio.weights.select_related('asset')}
    holdings = list(Holding.objects.filter(user=user).select_related('asset'))

    if not holdings:
        rows = [{'symbol': w.asset.symbol, 'asset_name': w.asset.asset_name,
                 'target_percent': w.weight} for w in target.values()]
        return {**base, 'status': 'NO_HOLDINGS', 'color': None,
                'needs_rebalance': None, 'rows': rows}

    symbols = sorted({ASSET_PRICE_SYMBOL[h.asset.symbol]
                      for h in holdings if h.asset.symbol in ASSET_PRICE_SYMBOL})
    try:
        prices = (store or get_store()).get_all_prices(symbols)
    except PriceStoreUnavailable:
        return {**base, 'status': 'PRICE_UNAVAILABLE', 'color': None,
                'needs_rebalance': None, 'rows': []}

    values, missing = {}, []
    for h in holdings:
        item = prices.get(ASSET_PRICE_SYMBOL.get(h.asset.symbol))
        if item is None:
            missing.append(h.asset.asset_name)
        else:
            values[h.asset_id] = h.quantity * Decimal(item['price'])

    total = sum(values.values(), Decimal(0))
    if missing or total <= 0:
        return {**base, 'status': 'PRICE_UNAVAILABLE', 'color': None,
                'needs_rebalance': None, 'missing_prices': missing, 'rows': []}

    assets = {h.asset_id: h.asset for h in holdings} | {k: w.asset for k, w in target.items()}
    rows, abs_sum = [], Decimal(0)
    for asset_id, asset in assets.items():
        target_pct = target[asset_id].weight if asset_id in target else Decimal(0)
        value = values.get(asset_id, Decimal(0))
        current_pct = value / total * 100
        diff = current_pct - target_pct
        abs_sum += abs(diff)
        rows.append({
            'symbol': asset.symbol,
            'asset_name': asset.asset_name,
            'value': value.quantize(CENT),
            'current_percent': current_pct.quantize(CENT),
            'target_percent': target_pct,
            'diff_percent': diff.quantize(CENT),
        })

    deviation = abs_sum / 2
    color = classify(deviation, yellow, red)
    return {**base, 'status': 'OK', 'total_value': total.quantize(CENT),
            'deviation_percent': deviation.quantize(CENT), 'color': color,
            'needs_rebalance': color != 'GREEN', 'rows': rows}