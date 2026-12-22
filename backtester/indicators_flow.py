"""Order flow: who was in a hurry, buyers or sellers?

Needs a buy_volume column (Binance crypto has it) or a delta column in your own price file.
"""
from .indicators import _tri, indicator


class NoOrderFlow(Exception):
    pass


def _delta(d):
    if "buy_volume" in d:
        return 2 * d.buy_volume - d.volume
    if "delta" in d:
        return d.delta
    raise NoOrderFlow("there is no order flow data for this symbol. Use crypto such as BTCUSD, "
                      "or a price file with a delta column")


@indicator
def delta(d):
    """Aggressive buying minus aggressive selling in this bar"""
    return _delta(d)


@indicator
def delta_percent(d):
    """Delta as a percent of the bar's volume, -100 to 100"""
    return 100 * _delta(d) / d.volume.where(d.volume > 0)


@indicator
def delta_sum(d, n=50):
    """Net aggressive buying over the last n bars"""
    return _delta(d).rolling(n).sum()


@indicator
def cvd(d):
    """Cumulative volume delta: the running total of delta"""
    return _delta(d).cumsum()


def _big(d, percent, n):
    size = _delta(d).abs()
    limit = size.rolling(n, min_periods=min(n, 200)).quantile(percent / 100).shift()
    return size > limit, limit


@indicator
def big_buy(d, percent=99, n=1000):
    """Net buying bigger than percent% of the last n bars"""
    big, limit = _big(d, percent, n)
    return _tri(big & (_delta(d) > 0), limit)


@indicator
def big_sell(d, percent=99, n=1000):
    """Net selling bigger than percent% of the last n bars"""
    big, limit = _big(d, percent, n)
    return _tri(big & (_delta(d) < 0), limit)


@indicator
def absorbed_buying(d, percent=99, n=1000):
    """Big net buying, yet the bar closed down: sellers absorbed it"""
    return big_buy(d, percent, n) & (d.close < d.open)


@indicator
def absorbed_selling(d, percent=99, n=1000):
    """Big net selling, yet the bar closed up: buyers absorbed it"""
    return big_sell(d, percent, n) & (d.close > d.open)


FLOW = "delta delta_percent delta_sum cvd big_buy big_sell absorbed_buying absorbed_selling".split()
