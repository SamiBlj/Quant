import numpy as np
import pandas as pd
import pytest

import app
import backtest
from backtester import data, engine, indicators, report
from backtester.indicators import INDICATORS, indicator
from backtester.library import LIBRARY
from backtester.rules import RuleError, evaluate, level, peeks_ahead


def frame(rows, start="2024-01-01"):
    d = pd.DataFrame(rows, columns=["open", "high", "low", "close"], dtype=float)
    d.index = pd.bdate_range(start, periods=len(d))
    d["volume"] = 1000.0
    return d


def flat(*prices):
    return frame([(p, p, p, p) for p in prices])


def random_prices(n=600, seed=1):
    r = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(r.normal(0, 0.02, n)))
    o = c * np.exp(r.normal(0, 0.01, n))
    d = frame(np.c_[o, np.maximum(o, c) * 1.01, np.minimum(o, c) * 0.99, c])
    d["volume"] = r.integers(1000, 9000, n).astype(float)
    d["buy_volume"] = (d.volume * r.uniform(0.2, 0.8, n)).round()
    return d


def sig(n, **on):
    return {k: np.isin(np.arange(n), on.get(k, [])) for k in engine.RULES}


def go(d, s=None, **on):
    s = s or engine.Settings(cash=1000, slippage_pct=0)
    return engine.simulate(d, sig(len(d), **on), s)


def test_fills_at_next_open():
    d = frame([(10, 10, 10, 10), (20, 25, 20, 25), (30, 30, 30, 30), (40, 50, 40, 50)])
    eq, tr = go(d, buy=[0], sell=[2])
    assert (tr[0]["entry"], tr[0]["exit"]) == (20, 40)
    assert list(eq) == [1000, 1250, 1500, 2000]


def test_costs_by_hand():
    s = engine.Settings(cash=1000, slippage_pct=1, commission_pct=1, commission_flat=5)
    eq, tr = go(flat(100, 100, 100, 100), s, buy=[0], sell=[1])
    shares = 995 / (101 * 1.01)
    assert eq.iloc[-1] == pytest.approx(shares * 99 * 0.99 - 5)
    assert tr[0]["pnl"] == pytest.approx(eq.iloc[-1] - 1000)


@pytest.mark.parametrize("bar,price,reason", [
    ((100, 101, 85, 95), 90, "stop loss"),     # touched during the bar
    ((80, 85, 75, 82), 80, "stop loss"),       # gapped through: worse fill at the open
    ((100, 125, 99, 110), 120, "target"),
    ((130, 131, 129, 130), 130, "target"),     # gapped past the target
    ((100, 125, 85, 100), 90, "stop loss"),    # both touched: assume the worse one
])
def test_long_stops(bar, price, reason):
    d = frame([(100,) * 4, (100,) * 4, bar, (100,) * 4])
    _, tr = go(d, engine.Settings(cash=1000, slippage_pct=0, stop_loss_pct=10, take_profit_pct=20), buy=[0])
    assert (tr[0]["exit"], tr[0]["reason"], tr[0]["exit_i"]) == (pytest.approx(price), reason, 2)


def test_short_profit_and_stop():
    eq, _ = go(flat(100, 100, 80, 80), short=[0], cover=[1])
    assert eq.iloc[-1] == pytest.approx(1200)
    d = frame([(100,) * 4, (100,) * 4, (100, 115, 95, 100)])
    _, tr = go(d, engine.Settings(cash=1000, slippage_pct=0, stop_loss_pct=10), short=[0])
    assert tr[0]["exit"] == pytest.approx(110) and tr[0]["pnl"] == pytest.approx(-100)


def test_trailing_stop_uses_only_earlier_highs():
    d = frame([(100,) * 4, (100,) * 4, (100, 150, 99, 150), (150, 150, 130, 130)])
    _, tr = go(d, engine.Settings(cash=1000, slippage_pct=0, trailing_stop_pct=10), buy=[0])
    assert tr[0]["exit_i"] == 3 and tr[0]["exit"] == pytest.approx(135)


def test_max_hold_and_reversal():
    _, tr = go(flat(*[10] * 8), engine.Settings(cash=1000, slippage_pct=0, max_hold_bars=3), buy=[0])
    assert tr[0]["exit_i"] - tr[0]["entry_i"] == 3
    _, tr = go(flat(*[10] * 6), buy=[0], short=[2])
    assert [t["side"] for t in tr] == [1, -1] and tr[1]["entry_i"] == 3


def test_profits_add_up_on_random_data():
    for seed in range(20):
        d, r = random_prices(300, seed), np.random.default_rng(seed)
        signals = {k: r.random(300) < 0.1 for k in engine.RULES}
        s = engine.Settings(stop_loss_pct=4, take_profit_pct=6, commission_pct=0.1, commission_flat=1, position_pct=60)
        eq, tr = engine.simulate(d, signals, s)
        assert len(tr) > 10
        assert eq.iloc[-1] == pytest.approx(s.cash + sum(t["pnl"] for t in tr))


def test_metrics_by_hand():
    d = flat(100, 100, 150, 75, 75)
    eq, tr, m = engine.run_window(d, sig(5, buy=[0], sell=[3]), engine.Settings(cash=1000, slippage_pct=0), 0, 5)
    assert m["return"] == pytest.approx(-25) and m["drawdown"] == pytest.approx(-50)
    assert m["trades"] == 1 and m["win_rate"] == 0 and m["exposure"] == pytest.approx(60)


def test_indicator_values():
    d = random_prices(80)
    c = d.close.to_numpy()
    assert evaluate("sma(5) > 0", d).sum() == 76
    assert INDICATORS["sma"](d.close, 5).iloc[-1] == pytest.approx(c[-5:].mean())
    # RSI and EMA recomputed with plain loops
    up = down = None
    for a, b in zip(c, c[1:]):
        g, l = max(b - a, 0), max(a - b, 0)
        up, down = (g, l) if up is None else (up + (g - up) / 14, down + (l - down) / 14)
    # pandas starts smoothing one bar earlier with the same seed, so compare after it converges
    assert INDICATORS["rsi"](d.close, 14).iloc[-1] == pytest.approx(100 * up / (up + down), abs=0.5)
    e = c[0]
    for v in c[1:]:
        e += (v - e) * 2 / 11
    assert INDICATORS["ema"](d.close, 10).iloc[-1] == pytest.approx(e)


def test_candles():
    d = frame([(10, 10.5, 8.5, 9), (8.9, 10.6, 8.8, 10.2), (10, 10.12, 9, 10.1)])
    assert list(evaluate("bullish_engulfing()", d)) == [False, True, False]
    assert list(evaluate("hammer()", d)) == [False, False, True]


@pytest.mark.parametrize("name", sorted(INDICATORS))
def test_no_builtin_uses_the_future(name):
    d = random_prices(300)
    v = app.example_use(name, INDICATORS[name])
    boolean = True
    try:
        evaluate(v, d)
    except RuleError:
        boolean = False
    rule = v if boolean else f"{v} > prev({v}, 3)"
    full = evaluate(rule, d)
    for cut in (120, 200, 299):
        assert evaluate(rule, d.iloc[:cut]).equals(full.iloc[:cut])


def test_future_use_is_caught():
    @indicator
    def cheat(x):
        return x.shift(-1)
    try:
        d = random_prices()
        assert peeks_ahead("cheat() > close", d, {}, None, evaluate("cheat() > close", d))
    finally:
        del INDICATORS["cheat"]
    with pytest.raises(RuleError):
        evaluate("prev(close, -1) > close", d)


def test_rule_logic():
    d = flat(*range(1, 11))
    assert list(evaluate("close > 3 and not close > 5 or close == 9", d)) == [c in (4, 5, 9) for c in range(1, 11)]
    assert evaluate("2 < close <= 4", d).sum() == 2
    assert not evaluate("not close > sma(5)", d).any()      # no value yet is not a signal
    assert evaluate("rsi(3) > 50", d).equals(evaluate("RSI(Close, n) > 50", d, {"N": 3}))


@pytest.mark.parametrize("bad,hint", [
    ("rsii(14) < 30", "rsi"), ("clse > 1", "close"), ("rsi(14)", "yes/no"), ("rsi < 30", "brackets"),
    ("close >", "read the rule"), ("__import__('os').system('ls')", "not allowed"), ("close.shift(-1) > 1", "not allowed"),
])
def test_bad_rules_are_explained(bad, hint):
    with pytest.raises(RuleError, match=hint):
        evaluate(bad, random_prices(50))


def test_extra_data_is_delayed_and_carried_forward(tmp_path):
    f = tmp_path / "s.csv"
    f.write_text("Date,My Score,note\n2024-01-02,5,a\n2024-01-04,7,b\n")
    d = data.add_extra(flat(*[10] * 6), "AAPL", [{"file": str(f)}])
    assert "note" not in d and d.my_score.isna().tolist()[:2] == [True, True]
    assert d.my_score.tolist()[2:] == [5, 5, 7, 7]
    assert "my_score" not in data.add_extra(flat(1, 2), "MSFT", [{"file": str(f), "ticker": "AAPL"}])


def test_unfinished_bar_is_dropped():
    d = flat(1, 2, 3).tz_localize("America/New_York")
    day = d.index[-1]
    assert len(data._drop_unfinished(d, "1d", day + pd.Timedelta(hours=12))) == 2
    assert len(data._drop_unfinished(d, "1d", day + pd.Timedelta(hours=18))) == 3


def test_tuning_never_sees_the_test_period():
    d = random_prices(500)
    st = {"name": "t", "buy": "ema(f) > ema(40)", "sell": "ema(f) < ema(40)", "params": {"f": [3, 5, 8, 13, 21]}}
    a = engine.run_strategy(d, st, engine.Settings(), 0, None)
    d2 = d.copy()
    split = a["tuning"]["split"]
    d2.iloc[split:, :4] *= np.linspace(1, 9, len(d) - split)[:, None]
    b = engine.run_strategy(d2, st, engine.Settings(), 0, None)
    assert a["params"] == b["params"]
    assert [r["train"] for r in a["tuning"]["rows"]] == [r["train"] for r in b["tuning"]["rows"]]


def test_own_csv_end_to_end(tmp_path, monkeypatch, capsys):
    p = tmp_path / "prices.csv"
    random_prices(400).rename_axis("Date").to_csv(p)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text(
        f'[settings]\ntickers=["{p}"]\nstart="2024-01-01"\n[[strategy]]\nname="</script>x"\nbuy="rsi(14)<40"\nsell="rsi(14)>60"\n')
    monkeypatch.setattr("sys.argv", ["backtest.py", "--no-open"])
    assert backtest.main() == 0
    html = next(tmp_path.glob("reports/*/report.html")).read_text()
    assert "</script>x" not in html and "/*DATA*/" not in html
    (tmp_path / "config.toml").write_text('[settings]\ntickrs=["A"]\n')
    assert backtest.main() == 1 and "tickrs" in capsys.readouterr().out


@pytest.mark.parametrize("typed,yahoo", [
    ("xauusd", "GC=F"), ("OANDA:XAUUSD", "GC=F"), ("XAU/USD", "GC=F"), ("EURUSD", "EURUSD=X"), ("BTCUSDT", "BTCUSDT"), ("BTC/USD", "BTCUSDT"), ("BTC-USD", "BTC-USD"),
    ("NASDAQ:AAPL", "AAPL"), ("SPX", "^GSPC"), ("brk.b", "BRK-B"), ("aapl", "AAPL"), ("MC.PA", "MC.PA"),
    ("GC=F", "GC=F"), ("my_data/Gold.csv", "my_data/Gold.csv"),
])
def test_common_names_become_yahoo_symbols(typed, yahoo):
    assert data.resolve(typed)[0] == yahoo


def test_short_bars_start_where_yahoo_has_data():
    start, note = data.limit_start("2015-01-01", "15m")
    assert (pd.Timestamp.now() - pd.Timestamp(start)).days <= 60 and "60 days" in note
    assert data.limit_start("2015-01-01", "1d") == ("2015-01-01", None)


def at_levels(rows, buy_at, sell_at, **risk):
    d = frame(rows)
    signals = {**sig(len(d)), "buy_at": np.full(len(d), buy_at, float), "sell_at": np.full(len(d), sell_at, float)}
    return engine.simulate(d, signals, engine.Settings(cash=1000, slippage_pct=0, **risk))[1]


def test_orders_waiting_at_a_price():
    quiet = (100, 101, 99, 100)
    [t] = at_levels([quiet, (100, 112, 100, 111), (111, 112, 88, 95)], 110, 90)
    assert (t["entry_i"], t["entry"], t["exit_i"], t["exit"]) == (1, 110, 2, 90)
    [t] = at_levels([quiet, (115, 116, 114, 115), (80, 85, 79, 84)], 110, 90)      # gaps: worse fills at the open
    assert (t["entry"], t["exit"]) == (115, 80)
    [t] = at_levels([quiet, (100, 112, 88, 111)], 110, 90)                         # both in one bar: assume the loss
    assert (t["entry"], t["exit"], t["pnl"] < 0) == (110, 90, True)
    [t] = at_levels([quiet, (100, 112, 99, 111)], 110, 120)                        # sell price above entry is no free profit
    assert t["exit"] == 110
    [t] = at_levels([quiet, (100, 125, 100, 124)], 110, 90, take_profit_pct=10)
    assert t["exit"] == pytest.approx(121)


def test_previous_high_low_strategy_against_plain_loop():
    d = random_prices(400, 9)
    st = {"name": "x", "buy_at": "prev_session_high()", "sell_at": "prev_session_low()"}
    r = engine.run_strategy(d, st, engine.Settings(cash=1000, slippage_pct=0), 1, None)
    o, h, l, c = (d[k].to_numpy() for k in ("open", "high", "low", "close"))
    cash, shares = 1000.0, 0.0
    for i in range(1, len(d)):
        if shares and o[i] <= l[i - 1]:
            cash, shares = shares * o[i], 0
        elif shares and l[i] <= l[i - 1]:
            cash, shares = shares * l[i - 1], 0
        elif not shares and h[i] >= h[i - 1]:
            shares = cash / max(o[i], h[i - 1])
            if l[i] <= l[i - 1]:
                cash, shares = shares * l[i - 1], 0
    assert r["equity"].iloc[-1] == pytest.approx(shares * c[-1] if shares else cash)
    assert r["metrics"]["trades"] > 20


def test_order_price_must_be_known_beforehand():
    d = random_prices(200)
    for bad in ("high", "sma(20)", "highest(high, 5)"):
        with pytest.raises(RuleError, match="prev"):
            level(bad, d)
        assert level(f"prev({bad})", d).notna().any()
    with pytest.raises(RuleError, match="must be a price"):
        level("close > 5", d)


def test_combined_system_is_the_sum_of_its_parts():
    d = random_prices(900, 21)
    strat = next(s for s in LIBRARY if s.get("parts"))
    s = engine.Settings(cash=9000, commission_pct=0.1)
    whole = engine.run_strategy(d, strat, s, 250, None)
    alone = [engine.run_strategy(d, p, engine.Settings(cash=3000, commission_pct=0.1, max_hold_bars=p.get("max_hold_bars", 0)),
                                 250, None) for p in strat["parts"]]
    assert np.allclose(whole["equity"], sum(r["equity"] for r in alone))
    assert len(whole["trades"]) == sum(len(r["trades"]) for r in alone) > 10
    assert whole["equity"].iloc[-1] == pytest.approx(9000 + sum(t["pnl"] for t in whole["trades"]))
    assert whole["metrics"]["exposure"] == pytest.approx(np.mean([r["metrics"]["exposure"] for r in alone]))


def test_every_short_bar_goes_back_two_years():
    ago = pd.Timestamp.now() - pd.Timedelta(days=729)
    for interval in ("1m", "5m", "15m", "30m", "1h"):
        for name in ("BTCUSD", "XAUUSD", "EURUSD", "SPX"):
            symbol = data.resolve(name, interval)[0]
            assert pd.Timestamp(data.limit_start("2015-01-01", interval, symbol, 60)[0]) <= ago, (name, interval)


def test_fast_windows_match_pandas():
    x = pd.Series(np.random.default_rng(1).normal(size=900).cumsum())
    x[200] = np.nan
    w = np.arange(1, 8)
    for f, g in ((lambda v: v @ w, lambda v: v @ w), (lambda v: v.max(axis=1) - v.mean(axis=1), lambda v: v.max() - v.mean())):
        for chunk in (1, 100, 5000):
            pd.testing.assert_series_equal(indicators._windows(x, 7, f, chunk), x.rolling(7).apply(g, raw=True))
    assert indicators._windows(x[:3], 7, lambda v: v @ w).isna().all()


def test_several_cores_give_the_same_results(monkeypatch):
    d = random_prices(700)
    _, strategies = backtest.check({**backtest.GENERAL, "tickers": ["X"]}, {},
                                   [s for s in LIBRARY if s["name"] in ("MACD cross", "Three-part system") or s["name"].startswith("RSI")])
    one = backtest.run_strategies(d, strategies, 250, None, 70)
    monkeypatch.setattr(backtest, "BIG", 0)
    many = backtest.run_strategies(d, strategies, 250, None, 70)
    assert [r["name"] for r in many] == [r["name"] for r in one]
    for a, b in zip(one, many):
        assert a["equity"].equals(b["equity"]) and a["metrics"] == b["metrics"] and len(a["trades"]) == len(b["trades"])


def test_few_strategies_can_go_back_further_on_crypto():
    many, few = (data.limit_start("2015-01-01", "15m", "BTCUSDT", k)[0] for k in (6, 5))
    assert (pd.Timestamp(many) - pd.Timestamp(few)).days == 2920 - 1095
    assert data.limit_start("2015-01-01", "15m", "AAPL", 1) == data.limit_start("2015-01-01", "15m", "AAPL", 50)


def test_profits_and_losses_go_into_the_next_trade():
    price = [100, 100, 110, 110, 110, 88, 88, 88, 88]       # up 10%, then down 20%
    d = pd.DataFrame({k: np.array(price, float) for k in ("open", "high", "low", "close")}, index=pd.bdate_range("2024-01-01", periods=9))
    on = lambda *bars: np.isin(np.arange(9), bars)  # noqa: E731
    sig = {"buy": on(0, 3, 6), "sell": on(1, 4), "short": on(), "cover": on()}
    s = engine.Settings(cash=1000, slippage_pct=0, commission_pct=0, commission_flat=0)
    _, trades = engine.simulate(d, sig, s)
    assert [round(t["shares"] * t["entry"], 6) for t in trades] == [1000, 1100, 880]
    half = engine.simulate(d, sig, engine.Settings(cash=1000, position_pct=50, slippage_pct=0, commission_pct=0, commission_flat=0))[1]
    assert [round(t["shares"] * t["entry"], 6) for t in half] == [500, 525, 472.5]


def test_a_late_first_price_is_mentioned(tmp_path):
    f = tmp_path / "late.csv"
    random_prices(300).rename_axis("date").to_csv(f)
    general, st = backtest.check({**backtest.GENERAL, "tickers": [str(f)], "start": "2001-01-01"}, {}, [LIBRARY[0]])
    notes = backtest.run_all(general, engine.Settings(), st, [])[2]
    assert any("first usable price" in n for n in notes)


def test_page_lists_only_the_latest_trades_but_counts_all():
    d = random_prices(900)
    _, st = backtest.check({**backtest.GENERAL, "tickers": ["X"]}, {}, [{"name": "a", "buy": "close > sma(3)", "sell": "close < sma(3)"}])
    run = {**engine.run_strategy(d, st[0], st[0]["settings"], 0, None), "rules": {}, "style": ""}
    hold = engine.buy_and_hold(d, engine.Settings(), 0)
    results = [("X", d, 0, [run], hold, {"split": 600, "rows": []})]
    full, short = (report.payload(results, "", latest=k)["tickers"][0]["runs"][0] for k in (0, 5))
    assert len(full["trades"]) == len(run["trades"]) > 50 and short["trades"] == full["trades"][-5:]
    assert short["metrics"] == full["metrics"]
