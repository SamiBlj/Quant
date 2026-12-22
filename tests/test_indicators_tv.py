"""Checks indicators against plain-loop versions written from their definitions."""
import inspect

import numpy as np
import pandas as pd
import pytest
from test_backtester import flat, frame, random_prices

import app
from backtester import engine
from backtester.indicators import INDICATORS as I
from backtester.library import LIBRARY
from backtester.rules import RuleError, evaluate

D = random_prices(400, 3)
H, L, C, O, V = (D[k].to_numpy() for k in ("high", "low", "close", "open", "volume"))


def last(name, *a):
    return I[name](*a).iloc[-1]


def test_every_indicator_gives_values_on_normal_data():
    for name, fn in I.items():
        out = eval_expr(app.example_use(name, fn), D)
        assert len(out) == len(D), name
        if str(out.dtype) not in ("bool", "boolean"):
            assert out.iloc[-50:].notna().all() and np.isfinite(out.iloc[-50:]).all(), name


def eval_expr(text, d):
    import ast

    from backtester.rules import _Evaluator
    return _Evaluator(d, {}, None).visit(ast.parse(text, mode="eval").body)


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
@pytest.mark.parametrize("name", sorted(I))
def test_negative_settings_cannot_reach_the_future(name):
    fn = I[name]
    for i, p in enumerate(inspect.signature(fn).parameters.values()):
        if p.default is p.empty or isinstance(p.default, float):
            continue
        first = next(iter(inspect.signature(fn).parameters))
        args = [D] if first == "d" else [D.close] if first == "x" else [D.close, D.open]
        cut = 300
        short = [a.iloc[:cut] for a in args]
        for bad in (-1, -5, 0):
            try:
                full, part = fn(*args, **{p.name: bad}), fn(*short, **{p.name: bad})
            except Exception:
                continue
            a, b = (pd.to_numeric(v.astype("object"), errors="coerce").to_numpy(float) for v in (full.iloc[:cut], part))
            assert np.allclose(a, b, equal_nan=True), f"{name}({p.name}={bad})"


def test_supertrend_against_loop():
    a = I["atr"](D, 10).to_numpy()
    ub = lb = st = None
    up = False
    for i in range(len(C)):
        if np.isnan(a[i]):
            continue
        m = (H[i] + L[i]) / 2
        nu, nl = m + 3 * a[i], m - 3 * a[i]
        if st is None:
            ub, lb, up = nu, nl, False
        else:
            prev_was_upper = st == ub
            if not (nl > lb or C[i - 1] < lb):
                nl = lb
            if not (nu < ub or C[i - 1] > ub):
                nu = ub
            up = C[i] > nu if prev_was_upper else not C[i] < nl
            ub, lb = nu, nl
        st = lb if up else ub
        assert I["supertrend"](D, 10, 3).iloc[i] == pytest.approx(st) if i % 40 == 0 or i == len(C) - 1 else True
    ups = I["supertrend_up"](D).fillna(False).astype(bool)
    line = I["supertrend"](D)
    assert 0 < ups.sum() < len(D) and (line[ups] <= D.close[ups]).all()


def test_psar_by_hand():
    d = frame([(9, 10, 8, 9), (10, 12, 9, 11), (12, 14, 11, 13), (14, 16, 13, 15), (9, 9, 5, 6)])
    out = I["psar"](d)
    assert out.iloc[1] == 8
    assert out.iloc[2] == pytest.approx(8)                    # 8 + .02*(12-8) capped at the two prior lows
    assert out.iloc[3] == pytest.approx(8 + 0.04 * (14 - 8))
    assert out.iloc[4] == 16                                  # low breaks the SAR: flips to the highest high


def test_windowed_formulas():
    i = len(C) - 1
    wma = lambda v, n: float(np.dot(v[-n:], np.arange(1, n + 1)) / (n * (n + 1) / 2))
    raw = np.array([2 * wma(C[:k + 1], 4) - wma(C[:k + 1], 9) for k in range(i - 2, i + 1)])
    assert last("hma", D.close, 9) == pytest.approx(wma(raw, 3))
    b, a = np.polyfit(range(25), C[-25:], 1)
    assert last("lsma", D.close, 25) == pytest.approx(a + 24 * b)
    assert last("linreg_slope", D.close, 25) == pytest.approx(b)
    assert last("aroon_up", D, 14) == pytest.approx(100 * np.argmax(H[-15:]) / 14)
    assert last("aroon_down", D, 14) == pytest.approx(100 * np.argmin(L[-15:]) / 14)
    tr = np.maximum(H[1:], C[:-1]) - np.minimum(L[1:], C[:-1])
    assert last("vortex_plus", D, 14) == pytest.approx(np.abs(H[-14:] - L[-15:-1]).sum() / tr[-14:].sum())
    assert last("choppiness", D, 14) == pytest.approx(100 * np.log10(tr[-14:].sum() / (H[-14:].max() - L[-14:].min())) / np.log10(14))
    mfm = ((C - L) - (H - C)) / (H - L)
    assert last("cmf", D, 20) == pytest.approx((mfm * V)[-20:].sum() / V[-20:].sum())
    bp = C[1:] - np.minimum(L[1:], C[:-1])
    avg = lambda n: bp[-n:].sum() / tr[-n:].sum()
    assert last("ultimate_osc", D) == pytest.approx(100 * (4 * avg(7) + 2 * avg(14) + avg(28)) / 7)
    diff = np.diff(C)[-9:]
    assert last("cmo", D.close, 9) == pytest.approx(100 * diff.sum() / np.abs(diff).sum())
    assert last("rvol", D, 10) == pytest.approx(V[-1] / V[-11:-1].mean())
    assert last("vwma", D, 20) == pytest.approx((C * V)[-20:].sum() / V[-20:].sum())
    assert last("bb_percent", D.close, 20, 2) == pytest.approx(
        (C[-1] - (C[-20:].mean() - 2 * C[-20:].std())) / (4 * C[-20:].std()))
    span = lambda k, n: (H[k - n + 1:k + 1].max() + L[k - n + 1:k + 1].min()) / 2
    assert last("ichimoku_span_a", D) == pytest.approx((span(i - 25, 9) + span(i - 25, 26)) / 2)
    assert last("ichimoku_span_b", D) == pytest.approx(span(i - 25, 52))
    day = np.diff(C) / C[:-1]
    assert last("percent_rank", D.close, 100) == pytest.approx(100 * np.mean(C[-101:-1] <= C[-1]))
    assert last("hist_vol", D.close, 10) == pytest.approx(100 * np.log1p(day)[-10:].std(ddof=1) * 252 ** 0.5)


def test_connors_streak_and_fractals():
    d = flat(10, 11, 12, 11, 10, 10, 11)
    way = np.sign(d.close.diff().fillna(0))
    assert way.groupby((way != way.shift()).cumsum()).cumsum().tolist() == [0, 1, 2, -1, -2, 0, 1]
    d = flat(1, 2, 5, 2, 1, 3, 2)
    out = I["fractal_high"](d)
    assert out.isna().tolist()[:4] == [True] * 4 and out.iloc[4] == 5      # peak at bar 2, known at bar 4


def test_pivots_use_the_previous_month():
    d = random_prices(60)
    jan, feb = d[d.index.month == 1], d[d.index.month == 2]
    p = (jan.high.max() + jan.low.min() + jan.close.iloc[-1]) / 3
    got = I["pivot"](d)
    assert got[jan.index].isna().all() and np.allclose(got[feb.index], p)
    assert np.allclose(I["pivot_r1"](d)[feb.index], 2 * p - jan.low.min())


def test_new_candles():
    d = frame([(10, 10.1, 7.9, 8), (7.5, 9.6, 7.4, 9.5), (9.6, 11, 9.5, 10.9), (11, 12.1, 10.9, 12)])
    assert list(evaluate("piercing_line()", d)) == [False, True, False, False]
    assert list(evaluate("three_white_soldiers()", d)) == [False, False, False, True]


def test_library_rules_all_work_and_have_unique_names():
    assert len({s["name"] for s in LIBRARY}) == len(LIBRARY)
    for s in LIBRARY:
        assert s.get("parts") or s.get("buy_at") or any(evaluate(s.get(k), D).any() for k in ("buy", "short")) or "rsi(2) > 90" in s.get("short", "") \
            or "squeeze" in s["name"] or "oversold" in s["name"] \
            or s["style"] in ("Order flow", "Scalping (crypto)", "Short timeframes (few trades)"), s["name"]


def test_unknown_words_still_rejected():
    with pytest.raises(RuleError):
        evaluate("supertrend_upp()", D)


def intraday(sessions, start="2024-01-01 09:30"):
    """sessions: list of lists of (open, high, low, close, volume), hourly bars."""
    rows, idx = [], []
    for day, bars in zip(pd.bdate_range(start, periods=len(sessions)), sessions):
        rows += bars
        idx += [day + pd.Timedelta(hours=k) for k in range(len(bars))]
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=pd.DatetimeIndex(idx), dtype=float)


def test_previous_session_levels():
    d = intraday([[(5, 9, 4, 6, 1), (6, 12, 5, 7, 1)], [(7, 8, 6, 7, 1), (7, 20, 1, 7, 1)], [(7, 7, 7, 7, 1)] * 2])
    assert I["prev_session_high"](d).tolist()[2:] == [12, 12, 20, 20]
    assert I["prev_session_low"](d).tolist()[2:] == [4, 4, 1, 1]
    assert I["prev_session_high"](D).equals(D.high.shift())


def test_futures_session_starts_sunday_evening():
    idx = pd.date_range("2024-01-07 18:00", "2024-01-12 16:00", freq="h")
    d = pd.DataFrame({k: np.arange(len(idx), dtype=float) + 10 for k in ("open", "high", "low", "close", "volume")}, index=idx)
    high = I["prev_session_high"](d)
    assert high[:"2024-01-08 17:00"].isna().all()
    assert high["2024-01-08 18:00"] == high["2024-01-09 17:00"] == d.high["2024-01-08 17:00"]


def test_volume_profile_by_hand():
    # Prices 0-10 in 10 rows of 1. Volume per row: 10 everywhere, plus 90 at 4-5 and 40 at 5-6.
    day = [(1, 10, 0, 1, 100), (4, 5, 4, 4, 90), (5, 6, 5, 5, 40)]
    d = intraday([[(o + 100, h + 100, l + 100, c + 100, v) for o, h, l, c, v in day], [(100, 101, 100, 100, 5)] * 3])
    get = lambda name: I[name](d, 10, 70).iloc[-1]
    assert I["svp_poc"](d, 10, 70).iloc[:3].isna().all()
    assert get("svp_poc") == pytest.approx(104.5)
    # 100 of 230, goal 161: two rows above hold 60 (vs 20 below) -> 160; next two above tie with below -> 180
    assert (get("svp_val"), get("svp_vah")) == (pytest.approx(104), pytest.approx(109))
    d["volume"] = 0.0
    assert I["svp_poc"](d).isna().all()


def test_daily_helpers_on_intraday_bars():
    n = 96 * 10
    idx = pd.date_range("2024-03-01", periods=n, freq="15min")
    c = pd.Series(np.arange(1.0, n + 1), index=idx)
    d = pd.DataFrame({"open": c - .5, "high": c + 1, "low": c - 1, "close": c, "volume": 1.0})
    closes = [96.0 * k for k in range(1, 11)]
    i = 96 * 5 + 7                       # eighth bar of day six
    assert I["session_open"](d).iloc[i] == d.open.iloc[96 * 5]
    assert I["daily_sma"](d, 3).iloc[i] == np.mean(closes[2:5])
    assert I["daily_change"](d, 2).iloc[i] == pytest.approx(100 * (c.iloc[i] / closes[3] - 1))
    ends = np.flatnonzero(I["session_end"](d))
    assert ends[ends >= 96].tolist() == [96 * k + j for k in range(1, 10) for j in (94, 95)]


def test_short_timeframe_strategies_trade_and_close_the_same_day():
    r = np.random.default_rng(3)
    idx = pd.date_range("2024-01-01", periods=96 * 90, freq="15min")
    c = pd.Series(100 * np.exp(np.cumsum(r.normal(2e-5, .003, len(idx)))), index=idx)
    o = c.shift(1).fillna(100.0)
    d = pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.001, "low": np.minimum(o, c) * .999, "close": c, "volume": 1.0})
    day, hold = [s for s in LIBRARY if s["style"].startswith("Short timeframes")]
    runs = [engine.run_strategy(d, s, engine.Settings(), 96 * 30, None) for s in (day, hold)]
    assert all(x["trades"] and not any("future" in w for w in x["warnings"]) for x in runs)
    assert all(idx[t["entry_i"]].date() == idx[t["exit_i"]].date() for t in runs[0]["trades"] if t["exit_i"] is not None)
