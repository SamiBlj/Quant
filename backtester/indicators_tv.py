"""More indicators, using TradingView's names and default settings where possible.

All of them use only past and current bars. Tools that redraw their own history
(ZigZag, auto trendlines) are left out: they look perfect in a backtest and
can't be traded.
"""
import numpy as np
import pandas as pd

from .indicators import (_lag, _parts, _true_range, _tri, _wilder, _windows, atr, ema, indicator, roc, rsi, sma, stdev, wma)


def _series(values, like):
    return pd.Series(values, index=like.index, dtype=float)


def _safe(s):
    return s.replace(0, np.nan)


def _hl2(d):
    return (d.high + d.low) / 2


def _hlc3(d):
    return (d.high + d.low + d.close) / 3


# ---- price blends ----
@indicator
def hl2(d):
    """Midpoint of high and low"""
    return _hl2(d)


@indicator
def hlc3(d):
    """Typical price"""
    return _hlc3(d)


@indicator
def ohlc4(d):
    """Average of open, high, low and close"""
    return (d.open + d.high + d.low + d.close) / 4


# ---- moving averages ----
@indicator
def smma(x, n=7):
    """Smoothed moving average (also called RMA)"""
    return _wilder(x, n)


@indicator
def dema(x, n=9):
    """Double EMA"""
    e = ema(x, n)
    return 2 * e - ema(e, n)


@indicator
def tema(x, n=9):
    """Triple EMA"""
    e1 = ema(x, n)
    e2 = ema(e1, n)
    return 3 * (e1 - e2) + ema(e2, n)


@indicator
def hma(x, n=9):
    """Hull moving average"""
    return wma(2 * wma(x, max(n // 2, 1)) - wma(x, n), max(int(n ** 0.5), 1))


@indicator
def vwma(d, n=20):
    """Volume-weighted moving average"""
    return (d.close * d.volume).rolling(n).sum() / _safe(d.volume.rolling(n).sum())


@indicator
def lsma(x, n=25):
    """Least squares moving average (end of a straight-line fit)"""
    return sma(x, n) + linreg_slope(x, n) * (n - 1) / 2


@indicator
def alma(x, n=9, offset=0.85, sigma=6):
    """Arnaud Legoux moving average"""
    i = np.arange(n)
    w = np.exp(-((i - offset * (n - 1)) ** 2) / (2 * (n / sigma) ** 2))
    return _windows(x, n, lambda v: v @ w / w.sum())


@indicator
def kama(x, n=10, fast=2, slow=30):
    """Kaufman adaptive moving average"""
    er = (x - x.shift(n)).abs() / _safe(x.diff().abs().rolling(n).sum())
    sc = ((er.fillna(0) * (2 / (fast + 1) - 2 / (slow + 1)) + 2 / (slow + 1)) ** 2).to_numpy()
    v, out, last = x.to_numpy(float), np.full(len(x), np.nan), np.nan
    for i in range(n, len(v)):
        last = v[i] if np.isnan(last) else last + sc[i] * (v[i] - last)
        out[i] = last
    return _series(out, x)


@indicator
def mcginley(x, n=14):
    """McGinley dynamic"""
    v, out, last = x.to_numpy(float), np.full(len(x), np.nan), np.nan
    for i in range(len(v)):
        if np.isnan(last):
            last = v[i]
        else:
            last += (v[i] - last) / (n * (v[i] / last) ** 4)
        out[i] = last
    return _series(out, x)


@indicator
def session_vwap(d):
    """VWAP that restarts each session (for intraday bars)"""
    day = _session(d)
    return (_hlc3(d) * d.volume).groupby(day).cumsum() / _safe(d.volume.groupby(day).cumsum())


def _vwap_spread(d):
    """Volume-weighted standard deviation of price around the session VWAP."""
    day, vwap_now = _session(d), session_vwap(d)
    square = (_hlc3(d) ** 2 * d.volume).groupby(day).cumsum() / _safe(d.volume.groupby(day).cumsum())
    return (square - vwap_now ** 2).clip(lower=0) ** 0.5


@indicator
def vwap_upper(d, k=2):
    """Upper band: session VWAP plus k standard deviations"""
    return session_vwap(d) + k * _vwap_spread(d)


@indicator
def vwap_lower(d, k=2):
    """Lower band: session VWAP minus k standard deviations"""
    return session_vwap(d) - k * _vwap_spread(d)


# ---- trend systems ----
def _supertrend(d, n, k):
    a, mid = atr(d, n).to_numpy(), _hl2(d).to_numpy()
    c = d.close.to_numpy(float)
    line, up = np.full(len(c), np.nan), np.zeros(len(c), bool)
    hi = lo = None
    rising_ = False
    for i in range(len(c)):
        if np.isnan(a[i]):
            continue
        top, bottom = mid[i] + k * a[i], mid[i] - k * a[i]
        if hi is not None:
            bottom = bottom if bottom > lo or c[i - 1] < lo else lo
            top = top if top < hi or c[i - 1] > hi else hi
            rising_ = c[i] >= bottom if rising_ else c[i] > top
        hi, lo = top, bottom
        line[i], up[i] = (lo if rising_ else hi), rising_
    return _series(line, d), pd.Series(up, index=d.index)


@indicator
def supertrend(d, n=10, k=3):
    """Supertrend line (below price in an uptrend)"""
    return _supertrend(d, n, k)[0]


@indicator
def supertrend_up(d, n=10, k=3):
    """True while Supertrend points up"""
    line, up = _supertrend(d, n, k)
    return _tri(up, line)


@indicator
def psar(d, start=0.02, step=0.02, maximum=0.2):
    """Parabolic SAR"""
    h, l, c = (d[k].to_numpy(float) for k in ("high", "low", "close"))
    out = np.full(len(c), np.nan)
    if len(c) < 2:
        return _series(out, d)
    up = c[1] > c[0]
    sar, ep, af = (l[0], h[1], start) if up else (h[0], l[1], start)
    out[1] = sar
    for i in range(2, len(c)):
        sar += af * (ep - sar)
        sar = min(sar, l[i - 1], l[i - 2]) if up else max(sar, h[i - 1], h[i - 2])
        if (l[i] < sar) if up else (h[i] > sar):          # price touched it: flip
            sar, up, af = ep, not up, start
            ep = h[i] if up else l[i]
        elif (h[i] > ep) if up else (l[i] < ep):
            ep, af = (h[i] if up else l[i]), min(af + step, maximum)
        out[i] = sar
    return _series(out, d)


def _mid(d, n):
    return (d.high.rolling(n).max() + d.low.rolling(n).min()) / 2


@indicator
def ichimoku_conversion(d, n=9):
    """Ichimoku conversion line (Tenkan)"""
    return _mid(d, n)


@indicator
def ichimoku_base(d, n=26):
    """Ichimoku base line (Kijun)"""
    return _mid(d, n)


@indicator
def ichimoku_span_a(d, conversion=9, base=26, displacement=26):
    """Cloud edge A as drawn at this bar"""
    return _lag((_mid(d, conversion) + _mid(d, base)) / 2, displacement - 1)


@indicator
def ichimoku_span_b(d, n=52, displacement=26):
    """Cloud edge B as drawn at this bar"""
    return _lag(_mid(d, n), displacement - 1)


def _since(x, n, pick):
    """Bars since the highest/lowest value of the last n+1 bars (latest one on ties)."""
    return _windows(x, n + 1, lambda v: pick(v[:, ::-1], axis=1))


@indicator
def aroon_up(d, n=14):
    """Aroon up, 0-100"""
    return 100 * (n - _since(d.high, n, np.argmax)) / n


@indicator
def aroon_down(d, n=14):
    """Aroon down, 0-100"""
    return 100 * (n - _since(d.low, n, np.argmin)) / n


@indicator
def vortex_plus(d, n=14):
    """Vortex VI+"""
    return (d.high - d.low.shift()).abs().rolling(n).sum() / _safe(_true_range(d).rolling(n).sum())


@indicator
def vortex_minus(d, n=14):
    """Vortex VI-"""
    return (d.low - d.high.shift()).abs().rolling(n).sum() / _safe(_true_range(d).rolling(n).sum())


@indicator
def alligator_jaw(d, n=13, offset=8):
    """Williams Alligator jaw"""
    return _lag(_wilder(_hl2(d), n), offset)


@indicator
def alligator_teeth(d, n=8, offset=5):
    """Williams Alligator teeth"""
    return _lag(_wilder(_hl2(d), n), offset)


@indicator
def alligator_lips(d, n=5, offset=3):
    """Williams Alligator lips"""
    return _lag(_wilder(_hl2(d), n), offset)


@indicator
def linreg_slope(x, n=20):
    """Slope of a straight-line fit, in price per bar"""
    w = np.arange(n) - (n - 1) / 2
    return _windows(x, n, lambda v: v @ w / (w @ w))


@indicator
def choppiness(d, n=14):
    """Choppiness index (high = sideways, low = trending)"""
    rng = d.high.rolling(n).max() - d.low.rolling(n).min()
    return 100 * np.log10(_true_range(d).rolling(n).sum() / _safe(rng)) / np.log10(n)


@indicator
def mass_index(d, n=10):
    """Mass index"""
    e = ema(d.high - d.low, 9)
    return (e / _safe(ema(e, 9))).rolling(n).sum()


# ---- momentum ----
@indicator
def momentum(x, n=10):
    """Change over n bars"""
    return x - _lag(x, n)


@indicator
def ao(d):
    """Awesome oscillator"""
    m = _hl2(d)
    return sma(m, 5) - sma(m, 34)


@indicator
def ac(d):
    """Accelerator oscillator"""
    return ao(d) - sma(ao(d), 5)


@indicator
def cmo(x, n=9):
    """Chande momentum oscillator, -100 to 100"""
    diff = x.diff()
    up, down = diff.clip(lower=0).rolling(n).sum(), -diff.clip(upper=0).rolling(n).sum()
    return 100 * (up - down) / _safe(up + down)


@indicator
def ppo(x, fast=12, slow=26):
    """Percentage price oscillator"""
    return 100 * (ema(x, fast) / ema(x, slow) - 1)


@indicator
def tsi(x, long=25, short=13):
    """True strength index"""
    diff = x.diff()
    return 100 * ema(ema(diff, long), short) / _safe(ema(ema(diff.abs(), long), short))


@indicator
def tsi_signal(x, long=25, short=13, signal=13):
    """True strength index signal line"""
    return ema(tsi(x, long, short), signal)


@indicator
def trix(x, n=18):
    """TRIX"""
    return 10_000 * ema(ema(ema(np.log(x), n), n), n).diff()


@indicator
def kst(x):
    """Know Sure Thing"""
    return (sma(roc(x, 10), 10) + 2 * sma(roc(x, 15), 10) + 3 * sma(roc(x, 20), 10) + 4 * sma(roc(x, 30), 15))


@indicator
def kst_signal(x, n=9):
    """Know Sure Thing signal line"""
    return sma(kst(x), n)


@indicator
def coppock(x, n=10, long=14, short=11):
    """Coppock curve"""
    return wma(roc(x, long) + roc(x, short), n)


@indicator
def dpo(x, n=21):
    """Detrended price oscillator (not centered)"""
    return x - sma(x, n).shift(n // 2 + 1)


@indicator
def fisher(d, n=9):
    """Fisher transform"""
    m = _hl2(d)
    lo, hi = m.rolling(n).min(), m.rolling(n).max()
    pos = ((m - lo) / _safe(hi - lo) - 0.5).to_numpy()
    out, value, fish = np.full(len(d), np.nan), 0.0, 0.0
    for i in range(n - 1, len(d)):
        value = np.clip(0.66 * (0.0 if np.isnan(pos[i]) else pos[i]) + 0.67 * value, -0.999, 0.999)
        fish = 0.5 * np.log((1 + value) / (1 - value)) + 0.5 * fish
        out[i] = fish
    return _series(out, d)


@indicator
def stoch_rsi_k(x, n=14, rsi_n=14, smooth=3):
    """Stochastic RSI %K"""
    r = rsi(x, rsi_n)
    lo, hi = r.rolling(n).min(), r.rolling(n).max()
    return (100 * (r - lo) / _safe(hi - lo)).rolling(smooth).mean()


@indicator
def stoch_rsi_d(x, n=14, rsi_n=14, smooth=3, signal=3):
    """Stochastic RSI %D"""
    return stoch_rsi_k(x, n, rsi_n, smooth).rolling(signal).mean()


@indicator
def connors_rsi(x, n=3, streak_n=2, rank_n=100):
    """Connors RSI, 0-100"""
    way = np.sign(x.diff().fillna(0))
    streak = way.groupby((way != way.shift()).cumsum()).cumsum()
    change = roc(x, 1)
    # Share of the previous rank_n changes that were smaller than this one.
    rank = _windows(change, rank_n + 1, lambda v: 100 * (v[:, :-1] < v[:, -1:]).mean(axis=1))
    return (rsi(x, n) + rsi(streak, streak_n) + rank) / 3


@indicator
def ultimate_osc(d, fast=7, mid=14, slow=28):
    """Ultimate oscillator, 0-100"""
    pc = d.close.shift()
    low = np.minimum(d.low, pc)
    bp, tr = d.close - low, np.maximum(d.high, pc) - low
    a, b, c = (bp.rolling(n).sum() / _safe(tr.rolling(n).sum()) for n in (fast, mid, slow))
    return 100 * (4 * a + 2 * b + c) / 7


def _swma(x):
    return (x + 2 * x.shift() + 2 * x.shift(2) + x.shift(3)) / 6


@indicator
def rvgi(d, n=10):
    """Relative vigor index"""
    return _swma(d.close - d.open).rolling(n).sum() / _safe(_swma(d.high - d.low).rolling(n).sum())


@indicator
def rvgi_signal(d, n=10):
    """Relative vigor index signal line"""
    return _swma(rvgi(d, n))


@indicator
def bull_power(d, n=13):
    """Elder bull power: high minus EMA"""
    return d.high - ema(d.close, n)


@indicator
def bear_power(d, n=13):
    """Elder bear power: low minus EMA"""
    return d.low - ema(d.close, n)


@indicator
def bop(d):
    """Balance of power, -1 to 1"""
    return (d.close - d.open) / _safe(d.high - d.low)


@indicator
def percent_rank(x, n=100):
    """Percent of the last n values at or below this one"""
    return _windows(x, n + 1, lambda v: 100 * (v[:, :-1] <= v[:, -1:]).mean(axis=1))


# ---- volatility and channels ----
@indicator
def bb_percent(x, n=20, k=2):
    """Bollinger %B: 0 = lower band, 1 = upper band"""
    return (x - sma(x, n)) / _safe(2 * k * stdev(x, n)) + 0.5


@indicator
def bb_width(x, n=20, k=2):
    """Bollinger band width, percent of the middle band"""
    return 100 * 2 * k * stdev(x, n) / sma(x, n)


@indicator
def kc_upper(d, n=20, k=2, atr_n=10):
    """Upper Keltner channel"""
    return ema(d.close, n) + k * atr(d, atr_n)


@indicator
def kc_lower(d, n=20, k=2, atr_n=10):
    """Lower Keltner channel"""
    return ema(d.close, n) - k * atr(d, atr_n)


@indicator
def dc_upper(d, n=20):
    """Upper Donchian channel, including this bar"""
    return d.high.rolling(n).max()


@indicator
def dc_lower(d, n=20):
    """Lower Donchian channel, including this bar"""
    return d.low.rolling(n).min()


@indicator
def dc_mid(d, n=20):
    """Middle of the Donchian channel"""
    return _mid(d, n)


@indicator
def hist_vol(x, n=10):
    """Historical volatility, percent per year (252-bar year)"""
    return 100 * np.log(x / x.shift()).rolling(n).std() * 252 ** 0.5


@indicator
def rel_volatility(x, n=10, smooth=14):
    """Relative volatility index, 0-100"""
    sd, diff = stdev(x, n), x.diff()
    up = ema(sd.where(diff > 0, 0.0).where(sd.notna()), smooth)
    down = ema(sd.where(diff <= 0, 0.0).where(sd.notna()), smooth)
    return 100 * up / _safe(up + down)


@indicator
def chandelier_long(d, n=22, k=3):
    """Chandelier exit for longs"""
    return d.high.rolling(n).max() - k * atr(d, n)


@indicator
def chandelier_short(d, n=22, k=3):
    """Chandelier exit for shorts"""
    return d.low.rolling(n).min() + k * atr(d, n)


# ---- volume ----
def _money_flow(d):
    rng = _safe(d.high - d.low)
    return (((d.close - d.low) - (d.high - d.close)) / rng).fillna(0) * d.volume


@indicator
def adl(d):
    """Accumulation/distribution line"""
    return _money_flow(d).cumsum()


@indicator
def cmf(d, n=20):
    """Chaikin money flow, -1 to 1"""
    return _money_flow(d).rolling(n).sum() / _safe(d.volume.rolling(n).sum())


@indicator
def chaikin_osc(d, fast=3, slow=10):
    """Chaikin oscillator"""
    return ema(adl(d), fast) - ema(adl(d), slow)


@indicator
def force_index(d, n=13):
    """Elder force index"""
    return ema(d.close.diff() * d.volume, n)


@indicator
def ease_of_movement(d, n=14, divisor=10_000):
    """Ease of movement"""
    return (divisor * _hl2(d).diff() * (d.high - d.low) / _safe(d.volume)).rolling(n).mean()


@indicator
def pvt(d):
    """Price volume trend"""
    return (d.close.pct_change(fill_method=None).fillna(0) * d.volume).cumsum()


@indicator
def volume_osc(d, fast=5, slow=10):
    """Volume oscillator, percent"""
    return 100 * (ema(d.volume, fast) / _safe(ema(d.volume, slow)) - 1)


@indicator
def rvol(d, n=10):
    """Relative volume: this bar's volume divided by the average of the n bars before it"""
    return d.volume / _safe(sma(d.volume, n).shift())


@indicator
def klinger(d, fast=34, slow=55):
    """Klinger oscillator"""
    signed = d.volume.where(_hlc3(d).diff() >= 0, -d.volume)
    return ema(signed, fast) - ema(signed, slow)


@indicator
def klinger_signal(d, fast=34, slow=55, signal=13):
    """Klinger signal line"""
    return ema(klinger(d, fast, slow), signal)


# ---- levels ----
def _previous_period(d):
    """High, low, close of the previous day (intraday), month (daily) or year (weekly and up)."""
    gap = pd.Series(d.index).diff().median()
    freq = "D" if gap < pd.Timedelta(hours=20) else "M" if gap < pd.Timedelta(days=5) else "Y"
    key = d.index.to_period(freq)
    done = d.groupby(key).agg({"high": "max", "low": "min", "close": "last"}).shift()
    return done.reindex(key).set_axis(d.index)


@indicator
def pivot(d):
    """Pivot point from the previous day (intraday) or month (daily bars)"""
    return _previous_period(d).mean(axis=1, skipna=False)


@indicator
def pivot_r1(d):
    """First pivot resistance"""
    return 2 * pivot(d) - _previous_period(d).low


@indicator
def pivot_s1(d):
    """First pivot support"""
    return 2 * pivot(d) - _previous_period(d).high


@indicator
def pivot_r2(d):
    """Second pivot resistance"""
    p = _previous_period(d)
    return pivot(d) + p.high - p.low


@indicator
def pivot_s2(d):
    """Second pivot support"""
    p = _previous_period(d)
    return pivot(d) - p.high + p.low


def _intraday(d):
    return pd.Series(d.index).diff().median() < pd.Timedelta(hours=20)


def _session(d):
    """Trading day of each intraday bar. Futures and currencies open on Sunday evening,
    so their day starts at that hour instead of midnight."""
    idx, day = d.index, d.index.day_of_week
    sunday = pd.Series(idx.hour[day == 6], index=idx[day == 6].normalize())
    if len(sunday) and not (day == 5).any():
        opens = int(sunday.groupby(level=0).first().mode().iloc[0])
        if opens >= 12:
            idx = idx + pd.Timedelta(hours=24 - opens)
    return idx.normalize()


def _previous_session(x, d, how):
    if not _intraday(d):
        return x.shift()            # one bar is one session (or week, or month)
    key = _session(d)
    return x.groupby(key).agg(how).shift().reindex(key).set_axis(d.index)


@indicator
def prev_session_high(d):
    """High of the previous session (yesterday's high on daily bars)"""
    return _previous_session(d.high, d, "max")


@indicator
def prev_session_low(d):
    """Low of the previous session (yesterday's low on daily bars)"""
    return _previous_session(d.low, d, "min")


@indicator
def session_open(d):
    """First price of the current session"""
    return d.open.groupby(_session(d)).transform("first") if _intraday(d) else d.open


@indicator
def session_end(d):
    """True near the close of the session, so a trade can be closed the same day"""
    if not _intraday(d):
        return pd.Series(True, index=d.index)
    # The usual session length comes from the five sessions before this one.
    key = _session(d)
    number = d.close.groupby(key).cumcount()
    usual = d.close.groupby(key).size().shift().rolling(5, min_periods=1).max()
    return number >= usual.reindex(key).set_axis(d.index) - 2


def _daily_close(d):
    return d.close.groupby(_session(d)).last() if _intraday(d) else d.close


@indicator
def daily_sma(d, n=20):
    """Average close of the last n finished sessions, on any bar size"""
    average = _daily_close(d).rolling(n).mean().shift()
    return average.reindex(_session(d)).set_axis(d.index) if _intraday(d) else average


@indicator
def daily_change(d, n=28):
    """Percent change from the close n sessions ago, on any bar size"""
    if n < 1:
        raise ValueError("n must be at least 1")
    before = _daily_close(d).shift(n)
    return 100 * (d.close / (before.reindex(_session(d)).set_axis(d.index) if _intraday(d) else before) - 1)


def _profile(low, high, volume, rows, area):
    """(point of control, value area high, value area low) of one session."""
    bottom, top = low.min(), high.max()
    if not volume.sum() > 0:
        return np.nan, np.nan, np.nan
    if top == bottom:
        return top, top, bottom
    edge = np.linspace(bottom, top, rows + 1)
    # Spread each bar's volume evenly over the prices it covered.
    overlap = np.clip(np.minimum(high[:, None], edge[1:]) - np.maximum(low[:, None], edge[:-1]), 0, None)
    flat = high == low
    overlap[flat] = 0
    overlap[flat, np.clip(np.searchsorted(edge, low[flat], "right") - 1, 0, rows - 1)] = 1
    at_price = (overlap / overlap.sum(axis=1, keepdims=True) * volume[:, None]).sum(axis=0)
    a = b = poc = int(at_price.argmax())
    inside, goal = at_price[poc], area / 100 * at_price.sum()
    while inside < goal * (1 - 1e-12) and (a > 0 or b < rows - 1):       # grow toward the busier side, two rows at a time
        above, below = at_price[b + 1:b + 3].sum(), at_price[max(a - 2, 0):a].sum()
        if b < rows - 1 and (above >= below or a == 0):
            inside, b = inside + above, min(b + 2, rows - 1)
        else:
            inside, a = inside + below, max(a - 2, 0)
    return (edge[poc] + edge[poc + 1]) / 2, edge[b + 1], edge[a]


def _svp(d, rows, area, which):
    if rows < 2 or not 0 < area <= 100:
        raise ValueError("rows must be at least 2 and area between 1 and 100")
    # A daily bar has no detail inside it, so daily bars use the previous month's profile.
    gap = pd.Series(d.index).diff().median()
    key = _session(d) if _intraday(d) else d.index.to_period("M" if gap < pd.Timedelta(days=5) else "Y")
    low, high, volume = (d[k].to_numpy(float) for k in ("low", "high", "volume"))
    volume = np.nan_to_num(volume)
    levels = {k: _profile(low[i], high[i], volume[i], int(rows), area)[which]
              for k, i in pd.Series(np.arange(len(d))).groupby(np.asarray(key)).indices.items()}
    return pd.Series(levels, dtype=float).sort_index().shift().reindex(np.asarray(key)).set_axis(d.index)


@indicator
def svp_poc(d, rows=100, area=70):
    """SVP HD point of control: the previous session's most traded price"""
    return _svp(d, rows, area, 0)


@indicator
def svp_vah(d, rows=100, area=70):
    """SVP HD value area high of the previous session"""
    return _svp(d, rows, area, 1)


@indicator
def svp_val(d, rows=100, area=70):
    """SVP HD value area low of the previous session"""
    return _svp(d, rows, area, 2)


@indicator
def fractal_high(d, n=2):
    """Latest Williams fractal high, known only n bars after it forms"""
    peak = _lag(d.high, n)
    return peak.where(peak == d.high.rolling(2 * n + 1).max()).ffill()


@indicator
def fractal_low(d, n=2):
    """Latest Williams fractal low, known only n bars after it forms"""
    dip = _lag(d.low, n)
    return dip.where(dip == d.low.rolling(2 * n + 1).min()).ffill()


def _sweep_side(high, low, close, swing_high, swing_low, bos_bars, wait):
    """Bars where a long setup triggers, and the lowest price since its sweep. Shorts use mirrored prices.

    swept: a bar trades below the latest swing low and closes back above it.
    armed: a close above the swing high before the sweep (break of structure), leaving a fair value gap,
           which is a bar whose low is above the high two bars earlier.
    trigger: price comes back into the gap and closes without falling through it.
    """
    signal, stop = np.zeros(len(close), bool), np.full(len(close), np.nan)
    state, floor, ceiling = "", np.nan, np.nan          # floor and ceiling: latest swing low and high
    for i, (h, l, c) in enumerate(zip(high, low, close)):
        if state:
            bottom = min(bottom, l)
            new_gap = i >= 2 and l > high[i - 2] and (state == "swept" or i == broke + 1)
            if new_gap:
                gap = high[i - 2], l
            elif gap and c < gap[0]:
                gap = None
            if state == "swept":
                if c > target:
                    state, broke = "armed", i
                elif c < swept_low or i - since >= bos_bars:
                    state = ""
            elif not gap:
                state = ""
            elif not new_gap and l <= gap[1]:
                signal[i], stop[i], state = True, bottom, ""
            elif i - broke >= wait:
                state = ""
        if l < floor:
            if state != "armed" and c > floor and ceiling > c:
                state, since, swept_low, bottom, target, gap = "swept", i, l, l, ceiling, None
            floor = np.nan                              # each swing low is used once
        if swing_low[i] == swing_low[i]:
            floor = swing_low[i]
        if swing_high[i] == swing_high[i]:
            ceiling = swing_high[i]
    return signal, stop


def _sweep_fvg(d, swing, bos_bars, wait):
    if min(swing, bos_bars, wait) < 1:
        raise ValueError("swing, bos_bars and wait must be at least 1")
    top, dip, window = _lag(d.high, swing), _lag(d.low, swing), 2 * swing + 1
    top, dip = top.where(top == d.high.rolling(window).max()), dip.where(dip == d.low.rolling(window).min())
    h, l, c, top, dip = (v.to_numpy(float) for v in (d.high, d.low, d.close, top, dip))
    lists = lambda *a: [v.tolist() for v in a]  # noqa: E731
    buy, below = _sweep_side(*lists(h, l, c, top, dip), bos_bars, wait)
    sell, above = _sweep_side(*lists(-l, -h, -c, -dip, -top), bos_bars, wait)
    return pd.Series(buy, d.index), pd.Series(sell, d.index), _series(np.where(buy, below, -above), d).ffill()


@indicator
def sweep_fvg_buy(d, swing=5, bos_bars=20, wait=20):
    """Sweep of a swing low, break of structure up, then a return into the fair value gap"""
    return _sweep_fvg(d, swing, bos_bars, wait)[0]


@indicator
def sweep_fvg_sell(d, swing=5, bos_bars=20, wait=20):
    """Sweep of a swing high, break of structure down, then a return into the fair value gap"""
    return _sweep_fvg(d, swing, bos_bars, wait)[1]


@indicator
def sweep_fvg_stop(d, swing=5, bos_bars=20, wait=20):
    """Far side of the sweep behind the latest sweep_fvg_buy or sweep_fvg_sell signal"""
    return _sweep_fvg(d, swing, bos_bars, wait)[2]


@indicator
def correlation(a, b, n=20):
    """Correlation of two series, e.g. correlation(close, symbol("SPY"), 20)"""
    return a.rolling(n).corr(b)


# ---- more candle patterns ----
def _prior(d):
    return d.open.shift(), d.close.shift()


@indicator
def piercing_line(d):
    """Down candle, then an up candle opening lower and closing above its midpoint"""
    o, c = _prior(d)
    return (c < o) & (d.open < c) & (d.close > (o + c) / 2) & (d.close < o)


@indicator
def dark_cloud_cover(d):
    """Up candle, then a down candle opening higher and closing below its midpoint"""
    o, c = _prior(d)
    return (c > o) & (d.open > c) & (d.close < (o + c) / 2) & (d.close > o)


@indicator
def bullish_harami(d):
    """Big down candle, then a small up candle inside its body"""
    o, c = _prior(d)
    return (c < o) & (d.close > d.open) & (d.open > c) & (d.close < o) & (d.close - d.open < 0.5 * (o - c))


@indicator
def bearish_harami(d):
    """Big up candle, then a small down candle inside its body"""
    o, c = _prior(d)
    return (c > o) & (d.close < d.open) & (d.open < c) & (d.close > o) & (d.open - d.close < 0.5 * (c - o))


def _run(cond):
    return cond & cond.shift(fill_value=False) & cond.shift(2, fill_value=False)


@indicator
def three_white_soldiers(d):
    """Three strong up candles, each closing higher"""
    body, _, _, rng = _parts(d)
    return _run((d.close > d.open) & (body > 0.6 * rng)) & (d.close > d.close.shift()) & (d.close.shift() > d.close.shift(2))


@indicator
def three_black_crows(d):
    """Three strong down candles, each closing lower"""
    body, _, _, rng = _parts(d)
    return _run((d.close < d.open) & (body > 0.6 * rng)) & (d.close < d.close.shift()) & (d.close.shift() < d.close.shift(2))


@indicator
def marubozu_up(d):
    """Up candle that is almost all body"""
    body, _, _, rng = _parts(d)
    return (rng > 0) & (d.close > d.open) & (body >= 0.95 * rng)


@indicator
def marubozu_down(d):
    """Down candle that is almost all body"""
    body, _, _, rng = _parts(d)
    return (rng > 0) & (d.close < d.open) & (body >= 0.95 * rng)


@indicator
def spinning_top(d):
    """Small body in the middle, long shadows both sides"""
    body, up, low, rng = _parts(d)
    return (rng > 0) & (body <= 0.34 * rng) & (body > 0.05 * rng) & (up >= 0.3 * rng) & (low >= 0.3 * rng)


@indicator
def inverted_hammer(d, n=10):
    """Shooting-star shape after a decline (below its n-bar average)"""
    body, up, low, rng = _parts(d)
    shape = (rng > 0) & (body <= 0.35 * rng) & (up >= 2 * body) & (low <= 0.1 * rng)
    return shape & (d.close.shift() < sma(d.close, n).shift())


@indicator
def hanging_man(d, n=10):
    """Hammer shape after a rise (above its n-bar average)"""
    body, up, low, rng = _parts(d)
    shape = (rng > 0) & (body <= 0.35 * rng) & (low >= 2 * body) & (up <= 0.1 * rng)
    return shape & (d.close.shift() > sma(d.close, n).shift())


@indicator
def dragonfly_doji(d):
    """Doji with only a lower shadow"""
    body, up, low, rng = _parts(d)
    return (rng > 0) & (body <= 0.05 * rng) & (up <= 0.05 * rng)


@indicator
def gravestone_doji(d):
    """Doji with only an upper shadow"""
    body, up, low, rng = _parts(d)
    return (rng > 0) & (body <= 0.05 * rng) & (low <= 0.05 * rng)


@indicator
def tweezer_bottom(d, tolerance=0.1):
    """Down then up candle with matching lows (within tolerance percent)"""
    o, c = _prior(d)
    return (c < o) & (d.close > d.open) & ((d.low - d.low.shift()).abs() <= d.low * tolerance / 100)


@indicator
def tweezer_top(d, tolerance=0.1):
    """Up then down candle with matching highs (within tolerance percent)"""
    o, c = _prior(d)
    return (c > o) & (d.close < d.open) & ((d.high - d.high.shift()).abs() <= d.high * tolerance / 100)


GROUPS = {
    "Moving averages": "sma daily_sma ema wma smma dema tema hma vwma vwap session_vwap vwap_upper vwap_lower lsma alma kama mcginley",
    "Trend": "supertrend supertrend_up psar ichimoku_conversion ichimoku_base ichimoku_span_a ichimoku_span_b adx "
             "plus_di minus_di aroon_up aroon_down vortex_plus vortex_minus alligator_jaw alligator_teeth alligator_lips "
             "linreg_slope choppiness mass_index",
    "Momentum": "rsi macd macd_signal macd_hist stoch_k stoch_d stoch_rsi_k stoch_rsi_d cci williams_r roc momentum ao ac "
                "cmo ppo tsi tsi_signal trix kst kst_signal coppock dpo fisher connors_rsi ultimate_osc rvgi rvgi_signal "
                "bull_power bear_power bop percent_rank",
    "Volatility and channels": "atr stdev zscore bb_upper bb_lower bb_percent bb_width kc_upper kc_lower dc_upper "
                               "dc_lower dc_mid hist_vol rel_volatility chandelier_long chandelier_short",
    "Volume": "obv mfi adl cmf chaikin_osc force_index ease_of_movement pvt volume_osc rvol klinger klinger_signal",
    "Order flow (crypto)": "delta delta_percent delta_sum cvd big_buy big_sell absorbed_buying absorbed_selling",
    "Levels": "session_open session_end daily_change prev_session_high prev_session_low svp_poc svp_vah svp_val pivot pivot_r1 pivot_s1 pivot_r2 pivot_s2 fractal_high fractal_low "
              "sweep_fvg_buy sweep_fvg_sell sweep_fvg_stop",
    "Candle patterns": "doji dragonfly_doji gravestone_doji hammer hanging_man inverted_hammer shooting_star "
                       "bullish_engulfing bearish_engulfing bullish_harami bearish_harami piercing_line dark_cloud_cover "
                       "morning_star evening_star three_white_soldiers three_black_crows marubozu_up marubozu_down "
                       "spinning_top tweezer_bottom tweezer_top inside_bar gap_up gap_down",
    "Helpers": "crosses_above crosses_below prev highest lowest rising falling hl2 hlc3 ohlc4 correlation",
}
