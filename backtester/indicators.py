"""Built-in indicators and candle patterns.

How arguments work (add your own in my_indicators.py the same way):
  * a first argument called `d` receives the whole price table automatically
    (d.open, d.high, d.low, d.close, d.volume), so users write atr(14).
  * a first argument called `x` is a series; if it is left out, close is used,
    so rsi(14) means rsi(close, 14).
"""
import numpy as np
import pandas as pd

INDICATORS = {}


def indicator(fn):
    """Decorator: make a function usable by name inside strategy rules."""
    INDICATORS[fn.__name__.lower()] = fn
    return fn


def _lag(x, n):
    """x from n bars ago. Refuses negative n, which would be the future."""
    if n < 0:
        raise ValueError("can't look into the future: use a positive number of bars")
    return x.shift(n)


def _windows(x, n, f, chunk=20_000):
    """f over every window of n values. f gets a table with one window per row.
    Same as rolling(n).apply(f), but many times faster on long histories."""
    v = x.to_numpy(float)
    out = np.full(len(v), np.nan)
    if len(v) >= n:
        rows = np.lib.stride_tricks.sliding_window_view(v, n)
        for i in range(0, len(rows), chunk):        # in pieces, to keep memory small
            part = rows[i:i + chunk]
            with np.errstate(invalid="ignore"):
                got = np.asarray(f(part), float)
            out[n - 1 + i:n - 1 + i + len(part)] = np.where(np.isnan(part).any(axis=1), np.nan, got)
    return pd.Series(out, index=x.index)


def _wilder(x, n):
    return x.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def _true_range(d):
    pc = d.close.shift()
    return pd.concat([d.high - d.low, (d.high - pc).abs(), (d.low - pc).abs()], axis=1).max(axis=1)


def _tri(result, *inputs):
    """True/False, but 'unknown' where an input has no value yet."""
    result = result.astype("boolean")
    for s in inputs:
        if isinstance(s, pd.Series):
            result = result.mask(s.isna())
    return result


# ---- moving averages ----
@indicator
def sma(x, n=20):
    """Simple moving average"""
    return x.rolling(n).mean()


@indicator
def ema(x, n=20):
    """Exponential moving average"""
    return x.ewm(span=n, adjust=False, min_periods=n).mean()


@indicator
def wma(x, n=20):
    """Linearly weighted moving average"""
    w = np.arange(1, n + 1)
    return _windows(x, n, lambda v: v @ w / w.sum())


@indicator
def vwap(d, n=20):
    """Volume-weighted average price over the last n bars"""
    tp = (d.high + d.low + d.close) / 3
    return (tp * d.volume).rolling(n).sum() / d.volume.rolling(n).sum()


# ---- momentum ----
@indicator
def rsi(x, n=14):
    """Relative strength index, 0-100 (Wilder smoothing)"""
    diff = x.diff()
    up, down = _wilder(diff.clip(lower=0), n), _wilder(-diff.clip(upper=0), n)
    total = up + down
    return (100 * up / total).mask(total == 0, 50.0)


@indicator
def macd(x, fast=12, slow=26):
    """MACD line"""
    return ema(x, fast) - ema(x, slow)


@indicator
def macd_signal(x, fast=12, slow=26, signal=9):
    """MACD signal line"""
    return ema(macd(x, fast, slow), signal)


@indicator
def macd_hist(x, fast=12, slow=26, signal=9):
    """MACD histogram"""
    return macd(x, fast, slow) - macd_signal(x, fast, slow, signal)


@indicator
def roc(x, n=10):
    """Percent change over n bars"""
    return 100 * (x / _lag(x, n) - 1)


@indicator
def stoch_k(d, n=14, smooth=3):
    """Stochastic %K"""
    lo, hi = d.low.rolling(n).min(), d.high.rolling(n).max()
    return (100 * (d.close - lo) / (hi - lo).replace(0, np.nan)).rolling(smooth).mean()


@indicator
def stoch_d(d, n=14, smooth=3, signal=3):
    """Stochastic %D"""
    return stoch_k(d, n, smooth).rolling(signal).mean()


@indicator
def williams_r(d, n=14):
    """Williams %R, -100 to 0"""
    lo, hi = d.low.rolling(n).min(), d.high.rolling(n).max()
    return -100 * (hi - d.close) / (hi - lo).replace(0, np.nan)


@indicator
def cci(d, n=20):
    """Commodity channel index"""
    tp = (d.high + d.low + d.close) / 3
    mad = _windows(tp, n, lambda v: np.abs(v - v.mean(axis=1, keepdims=True)).mean(axis=1))
    return (tp - tp.rolling(n).mean()) / (0.015 * mad.replace(0, np.nan))


# ---- trend strength ----
def _di(d, n):
    up, down = d.high.diff(), -d.low.diff()
    plus = up.where((up > down) & (up > 0), 0.0)
    minus = down.where((down > up) & (down > 0), 0.0)
    a = _wilder(_true_range(d), n)
    return 100 * _wilder(plus, n) / a, 100 * _wilder(minus, n) / a


@indicator
def plus_di(d, n=14):
    """+DI (upward directional movement)"""
    return _di(d, n)[0]


@indicator
def minus_di(d, n=14):
    """-DI (downward directional movement)"""
    return _di(d, n)[1]


@indicator
def adx(d, n=14):
    """Average directional index (trend strength)"""
    p, m = _di(d, n)
    return _wilder(100 * (p - m).abs() / (p + m).replace(0, np.nan), n)


# ---- volatility ----
@indicator
def atr(d, n=14):
    """Average true range"""
    return _wilder(_true_range(d), n)


@indicator
def stdev(x, n=20):
    """Rolling standard deviation"""
    return x.rolling(n).std(ddof=0)


@indicator
def zscore(x, n=20):
    """Standard deviations away from the n-bar mean"""
    return (x - sma(x, n)) / stdev(x, n).replace(0, np.nan)


@indicator
def bb_upper(x, n=20, k=2):
    """Upper Bollinger band"""
    return sma(x, n) + k * stdev(x, n)


@indicator
def bb_lower(x, n=20, k=2):
    """Lower Bollinger band"""
    return sma(x, n) - k * stdev(x, n)


# ---- volume ----
@indicator
def obv(d):
    """On-balance volume"""
    return (np.sign(d.close.diff()).fillna(0) * d.volume).cumsum()


@indicator
def mfi(d, n=14):
    """Money flow index, 0-100"""
    tp = (d.high + d.low + d.close) / 3
    flow, diff = tp * d.volume, tp.diff()
    up = flow.where(diff > 0, 0.0).rolling(n).sum()
    total = up + flow.where(diff < 0, 0.0).rolling(n).sum()
    return (100 * up / total).mask(total == 0, 50.0)


# ---- helpers ----
@indicator
def prev(x, n=1):
    """Value n bars ago"""
    return _lag(x, n)


@indicator
def highest(x, n=20):
    """Highest value of the last n bars, including this one"""
    return x.rolling(n).max()


@indicator
def lowest(x, n=20):
    """Lowest value of the last n bars, including this one"""
    return x.rolling(n).min()


@indicator
def crosses_above(a, b):
    """True on the bar where a moves from at-or-below b to above b"""
    pa = a.shift()
    pb = b.shift() if isinstance(b, pd.Series) else b
    return _tri((a > b) & (pa <= pb), a, b, pa, pb)


@indicator
def crosses_below(a, b):
    """True on the bar where a moves from at-or-above b to below b"""
    pa = a.shift()
    pb = b.shift() if isinstance(b, pd.Series) else b
    return _tri((a < b) & (pa >= pb), a, b, pa, pb)


@indicator
def rising(x, n=1):
    """True if x went up on each of the last n bars"""
    return _tri((x.diff() > 0).rolling(n).sum() == n, x.shift(n))


@indicator
def falling(x, n=1):
    """True if x went down on each of the last n bars"""
    return _tri((x.diff() < 0).rolling(n).sum() == n, x.shift(n))


# ---- candle patterns ----
def _parts(d):
    body = (d.close - d.open).abs()
    top, bottom = d[["open", "close"]].max(axis=1), d[["open", "close"]].min(axis=1)
    return body, d.high - top, bottom - d.low, d.high - d.low


@indicator
def doji(d, max_body=0.1):
    """Open and close nearly equal"""
    body, _, _, rng = _parts(d)
    return (rng > 0) & (body <= max_body * rng)


@indicator
def hammer(d):
    """Small body near the top, long lower shadow"""
    body, up, low, rng = _parts(d)
    return (rng > 0) & (body <= 0.35 * rng) & (low >= 2 * body) & (up <= 0.1 * rng)


@indicator
def shooting_star(d):
    """Small body near the bottom, long upper shadow"""
    body, up, low, rng = _parts(d)
    return (rng > 0) & (body <= 0.35 * rng) & (up >= 2 * body) & (low <= 0.1 * rng)


@indicator
def bullish_engulfing(d):
    """Up candle whose body covers the previous down candle's body"""
    po, pc = d.open.shift(), d.close.shift()
    return (pc < po) & (d.close > d.open) & (d.open <= pc) & (d.close >= po)


@indicator
def bearish_engulfing(d):
    """Down candle whose body covers the previous up candle's body"""
    po, pc = d.open.shift(), d.close.shift()
    return (pc > po) & (d.close < d.open) & (d.open >= pc) & (d.close <= po)


@indicator
def morning_star(d):
    """Big down candle, small candle, then a close above the first one's midpoint"""
    body, _, _, rng = _parts(d)
    o2, c2 = d.open.shift(2), d.close.shift(2)
    return ((c2 < o2) & (body.shift(2) > 0.5 * rng.shift(2)) & (body.shift() < 0.5 * body.shift(2))
            & (d.close > d.open) & (d.close > (o2 + c2) / 2))


@indicator
def evening_star(d):
    """Big up candle, small candle, then a close below the first one's midpoint"""
    body, _, _, rng = _parts(d)
    o2, c2 = d.open.shift(2), d.close.shift(2)
    return ((c2 > o2) & (body.shift(2) > 0.5 * rng.shift(2)) & (body.shift() < 0.5 * body.shift(2))
            & (d.close < d.open) & (d.close < (o2 + c2) / 2))


@indicator
def inside_bar(d):
    """Whole range inside the previous bar's range"""
    return (d.high < d.high.shift()) & (d.low > d.low.shift())


@indicator
def gap_up(d, pct=0):
    """Opens above the previous high by more than pct percent"""
    return d.open > d.high.shift() * (1 + pct / 100)


@indicator
def gap_down(d, pct=0):
    """Opens below the previous low by more than pct percent"""
    return d.open < d.low.shift() * (1 - pct / 100)
