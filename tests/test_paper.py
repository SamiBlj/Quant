import time
from dataclasses import asdict

import numpy as np
import pandas as pd
import pytest

import backtest
from backtester import data, engine, paper
from backtester.library import LIBRARY
from test_app import BASE, server  # noqa: F401  (server is a fixture)

INFO = dict(id="t", typed="BTCUSD", source="binance", symbol="BTCUSDT", note="")
RISKY = {"name": "Risky", "buy": "close > sma(5)", "short": "close < sma(5)", "stop_loss_pct": 0.4, "take_profit_pct": 0.6, "max_hold_bars": 9}
TUNED = {"name": "Tuned", "buy": "ema(fast) > ema(20)", "sell": "ema(fast) < ema(20)", "params": {"fast": [5, 10]}}


def bars(count=1500, seed=1, freq="15min"):
    r = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(r.normal(0, 0.003, count)))
    o = np.r_[100, c[:-1]] * (1 + r.normal(0, 0.0003, count))
    d = pd.DataFrame({"open": o, "high": np.maximum(o, c) * (1 + r.random(count) * 0.002),
                      "low": np.minimum(o, c) * (1 - r.random(count) * 0.002), "close": c, "volume": r.random(count) * 100},
                     index=pd.date_range("2026-03-02", periods=count, freq=freq, name="date UTC").astype("datetime64[s]"))
    return d.assign(buy_volume=d.volume * r.random(count))


class Feed:
    """Plays prices back: bars before `now` are finished, and bar `now` is part of the way through."""

    def __init__(self, d, now):
        self.d, self.now, self.part = d, now, 0

    def __call__(self, market, interval, start):
        d = self.d.iloc[:self.now + 1].copy()
        if self.part < 2:
            x, k = d.iloc[-1], d.index[-1]
            half = x.open if self.part == 0 else (x.open + x.close) / 2
            top, low = max(x.open, half), min(x.open, half)
            d.loc[k, ["high", "low", "close", "volume", "buy_volume"]] = [top, low, half, x.volume * self.part / 2, x.buy_volume * self.part / 2]
        return d[d.index >= start]


def make(tmp_path, strategies, at, d, **base):
    info = dict(INFO, interval="15m", base=asdict(engine.Settings(slippage_pct=0.02, **base)), strategies=strategies,
                started=str(d.index[at - 1] + pd.Timedelta(minutes=5)))
    return paper.Test(tmp_path, info)


def same(a, b, shift):
    key = lambda t, k: (t["side"], t["entry_i"] + k, None if t["exit_i"] is None else t["exit_i"] + k, t["reason"])  # noqa: E731
    assert [key(t, shift) for t in a] == [key(t, 0) for t in b]
    assert np.allclose([t["pnl"] for t in a], [t["pnl"] for t in b])


@pytest.mark.parametrize("group", range(4))
def test_live_trades_match_the_backtest(tmp_path, monkeypatch, group):
    d, at = bars(780, group), 700
    feed = Feed(d, at - 1)
    monkeypatch.setattr(paper, "fetch", feed)
    chosen = [dict(st) for st in LIBRARY[group::4]] + [RISKY]
    test = make(tmp_path, chosen, at, d, commission_pct=0.01)
    test.begin()
    assert test.runs == [] and test.view()["runs"] == []        # nothing trades in the bar where it was started
    for i in range(at, len(d)):
        if at + 20 < i < at + 26:
            continue                                            # the computer was asleep
        if i == at + 45:                                        # the app was restarted
            test.save_info()
            test = paper.Test(tmp_path, test.info)
            test.begin()
        for part in (0, 2) if i % 10 else (0, 1, 2):
            feed.now, feed.part = i, part
            test.update()
    assert len(test.d) == len(d) and test.start == at
    general, usable = backtest.check({**backtest.GENERAL, "tickers": ["X"]}, asdict(test.base), chosen)
    total = 0
    for st, run in zip(usable, test.runs):
        r = engine.run_strategy(d, st, st["settings"], at, None)
        same(run["trades"], r["trades"], at - 1)
        assert np.allclose(run["equity"], r["equity"]) and run["metrics"]["return"] == pytest.approx(r["metrics"]["return"])
        total += r["metrics"]["trades"]
    assert total > 20
    assert test.runs[-1]["metrics"]["final"] == pytest.approx(engine.buy_and_hold(d, test.base, at)["metrics"]["final"])


def test_past_trades_never_change(tmp_path, monkeypatch):
    d, at = bars(420, 3), 300
    feed = Feed(d, at - 1)
    monkeypatch.setattr(paper, "fetch", feed)
    test = make(tmp_path, [RISKY, TUNED], at, d)
    test.begin()
    tuned, seen = test.info["params"]["Tuned"], 0
    for i in range(at, len(d)):
        before = [[t for t in r["trades"] if t["exit_i"] is not None] for r in test.runs]
        feed.now, feed.part = i, 0
        test.update()
        for old, r in zip(before, test.runs):
            same(old, [t for t in r["trades"]][:len(old)], 0)
            seen += len(old)
        feed.part = 2
        test.update()
    assert seen > 100 and test.info["params"]["Tuned"] == tuned and tuned[0]["fast"] in (5, 10)
    out = test.view("Risky")
    p = out["pick"]
    assert p["name"] == "Risky" and len(p["times"]) == len(p["close"]) == len(p["equity"]) == len(p["hold"]) == len(d) - at
    assert p["times"][0] == d.index[at].timestamp() * 1000 and p["equity"][-1] == pytest.approx(out["runs"][0]["value"])
    first = p["trades"][-1]
    mark = p["marks"][0]
    assert mark["i"] == p["times"].index(first["a"]) and mark["buy"] == (first["side"] > 0)
    assert all(a["t"] >= b["t"] for a, b in zip(out["events"], out["events"][1:]))
    monkeypatch.setattr(paper, "POINTS", 50)                    # long tests are thinned for drawing
    q = test.view("Risky")["pick"]
    assert len(q["times"]) <= 51 and q["equity"][-1] == p["equity"][-1] and all(m["i"] < len(q["times"]) for m in q["marks"])


def test_a_split_stops_the_updates(tmp_path, monkeypatch):
    d = bars(400)
    feed = Feed(d, 350)
    monkeypatch.setattr(paper, "fetch", feed)
    test = make(tmp_path, [RISKY], 340, d)
    test.begin()
    feed.d, feed.now = d / 2, 351
    with pytest.raises(data.DataError, match="split"):
        test.update()


def test_yahoo_bars_are_tidied():
    t = pd.DatetimeIndex(["2026-12-22 10:00", "2026-12-22 10:05", "2026-12-22 10:07:12"], tz="America/New_York")
    d = pd.DataFrame({"Open": [1, 2, 4], "High": [2, 3, 4], "Low": [1, 2, 4], "Close": [2, 3, 4], "Volume": [5, 6, np.nan], "Dividends": 0}, index=t)
    out = paper._tidy(d, "5m")
    assert out.index.name == "date America/New_York" and list(out.close) == [2, 4] and list(out.high) == [2, 4]
    assert list(out.open) == [1, 2] and list(out.volume) == [5, 6]
    assert paper._utc_ms(out.index, "America/New_York")[0] == pd.Timestamp("2026-12-22 15:00", tz="UTC").timestamp() * 1000


def test_markets():
    find = paper.find_market
    assert find("BTCUSD", "1m")["symbol"] == "BTCUSDT" and find("xauusd", "1h")["symbol"] == "XAUUSDT" and find("XAGUSD", "1d")["source"] == "binance"
    assert (find("AAPL", "5m")["source"], find("EURUSD", "5m")["symbol"], find("US500", "5m")["symbol"]) == ("yahoo", "EURUSD=X", "ES=F")
    for bad in ("USOIL", "UKOIL", "prices.csv"):
        with pytest.raises(data.DataError):
            find(bad, "5m")


def test_paper_page(server, monkeypatch, tmp_path):  # noqa: F811
    import json
    d = bars(900, freq="1min")
    now = pd.Timestamp.now("UTC").tz_localize(None).floor("s")
    d.index = pd.date_range(end=now, periods=len(d), freq="1min", name="date UTC").astype("datetime64[s]")

    def feed(market, interval, start):
        got = d if market["source"] == "binance" else d.drop(columns="buy_volume")
        return got[got.index >= start]
    monkeypatch.setattr(paper, "fetch", feed)

    def ask(path, body):
        status, text = server(path, body)
        return status, json.loads(text)
    form = {**{k: v for k, v in BASE.items() if k not in ("tickers", "start", "end")}, "symbol": "BTCUSD", "interval": "1m"}
    assert ask("/paper", {})[1] == {"tests": [], "test": None}
    status, out = ask("/paper_start", {**form, "strategies": ["Mine", RISKY, "Three-part system (all combined)", "VWAP reclaim"]})
    assert status == 200
    one = out["id"]
    status, out = ask("/paper_start", {**form, "symbol": "AAPL", "strategies": ["Mine", "VWAP reclaim"]})
    two = ask("/paper", {"id": out["id"]})[1]
    assert two["test"]["skipped"] == ["VWAP reclaim"] and len(two["tests"]) == 2 and two["test"]["price"] == pytest.approx(d.close.iloc[-1])
    c = ask("/paper", {"id": one})[1]["test"]
    assert c["coin"] == "BTC" and len(c["chart"]["times"]) == len(c["chart"]["net"]) == paper.CANDLES == c["chart"]["began"]
    last = d.iloc[-1]
    assert c["chart"]["close"][-1] == pytest.approx(last.close)
    assert c["chart"]["net"][-1] == pytest.approx((2 * last.buy_volume - last.volume) * last.close)
    assert two["test"]["coin"] is None and two["test"]["chart"]["net"] is None      # no order flow for stocks
    for bad, why in (({"slippage_pct": "100"}, "Slippage"), ({"symbol": "A B"}, "one symbol"), ({"interval": "1wk"}, "bar size"),
                     ({"strategies": [{"name": "s", "buy": 'symbol("SPY") > 1'}]}, "another symbol"),
                     ({"symbol": "AAPL", "strategies": ["VWAP reclaim"]}, "order flow"), ({"symbol": "USOIL"}, "oil")):
        status, out = ask("/paper_start", {**form, "strategies": ["Mine"], **bad})
        assert status == 400 and why in out["error"]
    folder = tmp_path / "paper_trading"
    assert len(list(folder.glob("*.json"))) == 2
    assert not paper.Paper(folder).alone                                    # a second copy leaves the tests to the first
    assert ask("/paper_delete", {"id": one})[0] == 400                      # stop it first
    assert ask("/paper_stop", {"id": one})[0] == 200
    out = ask("/paper", {"id": one})[1]["test"]
    assert not out["running"] and out["stopped"] >= out["started"]
    assert ask("/paper_delete", {"id": one})[0] == 200
    time.sleep(0.2)
    assert not list(folder.glob(one + "*")) and [t["id"] for t in ask("/paper", {})[1]["tests"]] == [two["test"]["id"]]
