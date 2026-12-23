"""The liquidity sweep + break of structure + fair value gap strategy, and stops at a price."""
import numpy as np
import pandas as pd
import pytest
from test_backtester import frame, random_prices

import backtest
from backtester import engine
from backtester.indicators import INDICATORS as I
from backtester.library import LIBRARY
from backtester.rules import RuleError, level

STRATEGY = next(s for s in LIBRARY if s["name"] == "Liquidity sweep + BOS + FVG")
# swing=1: swing low 95 at bar 1, swing high 105 at bar 3.
SETUP = [(100, 101, 99, 100), (99, 100, 95, 97), (97, 103, 97, 102), (102, 105, 100, 101), (101, 102, 97, 98),
         (98, 99, 93, 97),        # 5: sweeps 95, closes back above
         (97, 103, 96, 103),      # 6
         (103, 108, 101, 107),    # 7: closes above 105, and leaves a gap from 99 to 101
         (107, 109, 104, 108),    # 8: its low is above bar 6's high, so the gap is now 103 to 104
         (108, 110, 106, 109),    # 9
         (109, 109, 103.5, 105),  # 10: back into the gap
         (105, 107, 104, 106), (106, 140, 105, 139)]


def mirror(rows):
    return [(200 - o, 200 - l, 200 - h, 200 - c) for o, h, l, c in rows]


def test_setup_by_hand_both_ways():
    for rows, name, stop in ((SETUP, "sweep_fvg_buy", 93), (mirror(SETUP), "sweep_fvg_sell", 107)):
        d = frame(rows)
        assert np.flatnonzero(I[name](d, 1, 5, 5)).tolist() == [10]
        assert I["sweep_fvg_stop"](d, 1, 5, 5).iloc[10] == stop
        other = {"sweep_fvg_buy": "sweep_fvg_sell", "sweep_fvg_sell": "sweep_fvg_buy"}[name]
        assert not I[other](d, 1, 5, 5).any()


@pytest.mark.parametrize("bar,row", [
    (5, (98, 99, 95.5, 97)),        # never goes below the swing low
    (5, (98, 99, 93, 94)),          # goes below it and stays there
    (7, (103, 104.9, 101, 104.5)),  # no close above the swing high in time (with the later bars held down below)
    (10, (109, 109, 101, 102)),     # falls through the gap
    (10, (109, 109, 104.5, 105)),   # doesn't reach the gap
])
def test_every_step_is_needed(bar, row):
    rows = list(SETUP[:11])
    rows[bar] = row
    if bar == 7:
        rows[8:] = [(104, 104.9, 103.5, 104.5)] * 3
    assert not I["sweep_fvg_buy"](frame(rows), 1, 5, 5).any()


def test_time_limits():
    assert not I["sweep_fvg_buy"](frame(SETUP), 1, 1, 5).any()      # the break came 2 bars after the sweep
    assert not I["sweep_fvg_buy"](frame(SETUP), 1, 5, 2).any()      # the return came 3 bars after the break


def test_signals_on_random_prices_follow_the_definition():
    found = 0
    for seed in range(6):
        d = random_prices(1500, seed)
        for flip in (False, True):
            h, l, c = ((-d.low, -d.high, -d.close) if flip else (d.high, d.low, d.close))
            h, l, c = (v.to_numpy() for v in (h, l, c))
            stop = I["sweep_fvg_stop"](d).to_numpy() * (-1 if flip else 1)
            swing_low = [k for k in range(5, len(c) - 5) if l[k] == l[k - 5:k + 6].min()]
            swing_high = [k for k in range(5, len(c) - 5) if h[k] == h[k - 5:k + 6].max()]
            both = I["sweep_fvg_buy"](d) & I["sweep_fvg_sell"](d)
            for i in np.flatnonzero(I["sweep_fvg_sell" if flip else "sweep_fvg_buy"](d) & ~both):
                found += 1

                def valid(s):
                    lows, highs = ([k for k in ks if k + 5 < s] for ks in (swing_low, swing_high))
                    if not lows or not highs or not l[s] < l[lows[-1]] < c[s]:
                        return False
                    b = next((k for k in range(s + 1, min(s + 21, i)) if c[k] > h[highs[-1]]), None)
                    if b is None or i - b > 20 or stop[i] != l[s:i + 1].min():
                        return False
                    return any(l[g] > h[g - 2] and l[i] <= l[g] and c[i] >= h[g - 2] for g in range(s + 1, min(b + 2, i)))
                assert any(valid(s) for s in range(max(i - 41, 0), i)), (seed, flip, i)
    assert found > 20


def test_later_bars_never_change_a_signal():
    d = random_prices(900, 4)
    for name in ("sweep_fvg_buy", "sweep_fvg_sell", "sweep_fvg_stop"):
        full = I[name](d)
        for k in range(300, 900, 37):
            pd.testing.assert_series_equal(I[name](d.iloc[:k]), full.iloc[:k], check_freq=False)


def trade(rows, stop, side="buy", **risk):
    d, off = frame(rows), np.zeros(len(rows), bool)
    first = off.copy()
    first[0] = True
    signals = {**{k: off for k in engine.RULES}, side: first, "stop_at": np.full(len(rows), stop, float)}
    return engine.simulate(d, signals, engine.Settings(cash=1000, slippage_pct=0, **risk))[1]


def test_stop_and_target_prices():
    quiet = (100, 101, 99, 100)
    [t] = trade([quiet, quiet, (100, 100, 94, 96)], 95, target_r=2)
    assert (t["exit"], t["reason"], t["target_price"]) == (95, "stop loss", 110)
    [t] = trade([quiet, quiet, (100, 112, 99, 111)], 95, target_r=2)
    assert (t["exit"], t["reason"]) == (110, "target")
    [t] = trade([quiet, quiet, (100, 112, 94, 111)], 95, target_r=2)            # both in one bar: assume the loss
    assert t["reason"] == "stop loss"
    [t] = trade([quiet, quiet, (90, 92, 89, 91)], 95, target_r=2)               # opens past the stop
    assert t["exit"] == 90
    [t] = trade([quiet, quiet, (100, 101, 85, 88)], 105, "short", target_r=3)
    assert (t["exit"], t["reason"]) == (85, "target")
    [t] = trade([quiet, quiet, (100, 106, 99, 105)], 105, "short", target_r=3)
    assert (t["exit"], t["reason"]) == (105, "stop loss")
    [t] = trade([quiet, quiet, (100, 112, 99, 111)], 95, target_r=2, take_profit_pct=4)     # the nearer target counts
    assert t["exit"] == pytest.approx(104)
    assert trade([quiet, quiet], 101) == trade([quiet, quiet], 99, "short") == trade([quiet, quiet], np.nan) == []


def test_strategy_risks_one_to_make_two():
    d = random_prices(6000, 8)
    trades = engine.run_strategy(d, STRATEGY, engine.Settings(slippage_pct=0, target_r=STRATEGY["target_r"]), 100, None)["trades"]
    assert {t["side"] for t in trades} == {1, -1} and {"target", "stop loss"} <= {t["reason"] for t in trades}
    for t in trades:
        assert t["target_price"] - t["entry"] == pytest.approx(2 * (t["entry"] - t["stop_price"]))
        assert t["side"] * (t["entry"] - t["stop_price"]) > 0


def test_mistakes_are_explained(monkeypatch):
    with pytest.raises(backtest.ConfigError, match="stop_at"):
        backtest.check({**backtest.GENERAL, "tickers": ["X"]}, {}, [{"name": "a", "buy": "close > 1", "target_r": 2}])
    future = lambda d: d.low.shift(-1)  # noqa: E731
    monkeypatch.setitem(I, "tomorrow", future)
    with pytest.raises(RuleError, match="future"):
        level("tomorrow()", random_prices(200), at_close=True)
