import json
import time

import numpy as np
import pandas as pd
import pytest
from test_app import BASE, server  # noqa: F401
from test_backtester import flat, random_prices

import backtest
from backtester import binance, data, flow, scalp
from backtester.indicators import INDICATORS as I
from backtester.rules import evaluate


def bars(n=3000, seed=4, freq="5min"):
    d = random_prices(n, seed)
    d.index = pd.date_range("2024-03-01", periods=n, freq=freq, name="date UTC")
    return d


def test_delta_and_big_orders():
    d = flat(*[10] * 300)
    d["volume"], d["buy_volume"] = 100.0, 50.0 + np.arange(300) % 5
    assert I["delta"](d).tolist()[:5] == [0, 2, 4, 6, 8]
    assert I["delta_percent"](d).iloc[4] == 8 and I["cvd"](d).iloc[4] == 20 and I["delta_sum"](d, 2).iloc[4] == 14
    d.loc[d.index[250], "buy_volume"], d.loc[d.index[260], "buy_volume"] = 95, 2
    assert np.flatnonzero(evaluate("big_buy()", d)).tolist() == [250]
    assert np.flatnonzero(evaluate("big_sell()", d)).tolist() == [260]
    own = d.drop(columns="buy_volume").assign(delta=I["delta"](d))
    assert evaluate("big_buy()", own).equals(evaluate("big_buy()", d))


def test_race_against_plain_loop():
    d = bars(400)
    a = I["atr"](d, 14)
    got = flow.race(d, a)
    h, l, c, t = d.high.to_numpy(), d.low.to_numpy(), d.close.to_numpy(), flow.TARGET * a.to_numpy()
    for i in range(20, 400):
        want = None
        for j in range(i + 1, min(i + flow.HORIZON, 399) + 1):
            up, down = h[j] >= c[i] + t[i], l[j] <= c[i] - t[i]
            if up or down:
                want = 0 if up and down else 1 if up else -1
                break
        if want is None:
            want = flow.NEITHER if i + flow.HORIZON <= 399 else flow.PENDING
        assert got[i] == want, i


def test_events_do_not_depend_on_later_bars():
    d = bars()
    full, cut = flow.analyze(d, 98)[0], flow.analyze(d.iloc[:2500], 98)[0]
    strip = lambda ev: [{k: v for k, v in e.items() if k != "outcome"} for e in ev if e["i"] < 2500]
    assert strip(full) == strip(cut) and len(cut) > 20
    settled = [e for e in cut if e["outcome"] != "pending"]
    assert all(e in full for e in settled)


def test_random_data_shows_no_effect_and_planted_effect_is_found():
    d = bars(20000, 11)
    assert all(r["verdict"] in ("No clear effect", "Too few to judge") for r in flow.analyze(d, 98)[1])
    # Plant it: after each big net buy, push the next ten bars up.
    step = np.zeros(len(d))
    for i in np.flatnonzero(evaluate("big_buy(98)", d)):
        step[i + 1:i + 11] += 0.02
    lift = np.exp(np.cumsum(step - step.mean()))
    for c in ("open", "high", "low", "close"):
        d[c] *= lift
    rows = flow.analyze(d, 98)[1]
    assert any(r["side"] > 0 and r["verdict"].startswith("Yes") for r in rows)


def test_scalp_costs_and_break_even():
    d = bars()
    free, paid = scalp.test(d, 1100, 0)["rows"], scalp.test(d, 1100, 0.1)["rows"]
    by = {r["name"]: r for r in paid}
    assert len(free) == 9 and sum(r["trades"] > 0 for r in free) >= 7
    for r in free:
        p = by[r["name"]]
        assert r["free"] == pytest.approx(r["paid"]) and p["free"] == pytest.approx(r["free"])
        if r["trades"]:
            assert p["paid"] < p["free"]


def test_vwap_bands_by_hand():
    d = bars(400)
    day = d[d.index.normalize() == d.index[-1].normalize()]
    tp = (day.high + day.low + day.close) / 3
    vwap = np.average(tp, weights=day.volume)
    sd = np.average((tp - vwap) ** 2, weights=day.volume) ** 0.5
    assert I["vwap_upper"](d, 2).iloc[-1] == pytest.approx(vwap + 2 * sd)
    assert I["vwap_lower"](d, 2).iloc[-1] == pytest.approx(vwap - 2 * sd)


def test_order_book_reading():
    class Reply:
        def raise_for_status(self): pass
        def json(self):
            return {"bids": [["99.99", "2"], ["99.95", "7"], ["90", "500"]], "asks": [["100.01", "1"], ["100.05", "3"], ["110", "900"]]}
    b = scalp.order_book("X", lambda *a, **k: Reply())
    assert (b["buy"], b["sell"], b["mid"]) == (9, 4, 100)
    assert b["buy_wall"] == {"price": pytest.approx(99.95), "size": 7}


def fake_binance(monkeypatch, step=300, bars_total=2500):
    now = int(time.time() * 1000)
    first = (now // (step * 1000) - bars_total) * step * 1000
    calls = []

    def page(symbol, interval, start):
        calls.append(start)
        opens = [t for t in range(first, now, step * 1000) if t >= start][:1000]
        return [[t, "10", "12", "9", "11", "100", t + step * 1000 - 1, "0", 5, "60", "0", "0"] for t in opens]
    monkeypatch.setattr(binance, "_page", page)
    return first, now, calls


def test_binance_download_and_top_up(monkeypatch, tmp_path):
    first, now, calls = fake_binance(monkeypatch)
    start = pd.Timestamp(first, unit="ms")
    d = binance.load("BTCUSDT", "5m", start, tmp_path)
    assert len(d) == 2500 and d.index.is_unique and (d.index.to_series().diff().dropna() == pd.Timedelta("5min")).all()
    assert d.index[-1].timestamp() * 1000 + 300_000 <= now       # the unfinished bar is left out
    assert (d.buy_volume == 60).all()
    file = tmp_path / "binance_BTCUSDT_5m.pkl"
    pd.read_pickle(file).iloc[:-20].to_pickle(file)
    calls.clear()
    again = binance.load("BTCUSDT", "5m", start, tmp_path)
    assert len(calls) == 1 and again.equals(d)


def test_symbols_are_lined_up_by_real_time():
    s = pd.Series([1.0, 2.0], index=pd.DatetimeIndex(["2024-01-10 09:30", "2024-01-10 10:30"], name="date America/New_York"))
    utc = pd.DatetimeIndex(["2024-01-10 14:30"], name="date UTC")
    assert data._same_clock(s, utc).index.tolist() == [pd.Timestamp("2024-01-10 14:30"), pd.Timestamp("2024-01-10 15:30")]


def test_flow_strategies_are_skipped_without_flow_data(tmp_path, monkeypatch):
    random_prices(300).drop(columns="buy_volume").rename_axis("date").to_csv(tmp_path / "p.csv")
    monkeypatch.chdir(tmp_path)
    general, st = backtest.check({**backtest.GENERAL, "tickers": ["p.csv"], "start": "2024-01-01"}, {},
                                 [{"name": "a", "buy": "delta_sum(5) > 0"}, {"name": "b", "buy": "close > sma(5)"}])
    results, errors, notes = backtest.run_all(general, backtest.make_settings({}, "x"), st, [])
    assert [r["name"] for r in results[0][3]] == ["b"] and not errors and "skipped a" in notes[0]


def test_scalping_page_requests(server, monkeypatch):  # noqa: F811
    d = bars(3000)
    monkeypatch.setattr(data, "load_prices", lambda *a, **k: d)
    monkeypatch.setattr(data, "limit_start", lambda *a: ("2024-03-05", None))
    monkeypatch.setattr(scalp, "order_book", lambda s: None)
    ask = {"coin": "BTC", "interval": "5m", "percent": "98", "cost": "0.1", "show": "300"}
    status, text = server("/flow", ask)
    out = json.loads(text)
    assert status == 200 and len(out["close"]) == len(out["vwap"]) == 300 and len(out["rows"]) == 8
    status, text = server("/scalp", ask)
    assert status == 200 and len(json.loads(text)["rows"]) == 9
    assert server("/flow", {**ask, "coin": "../x"})[0] == 400
    books = []
    monkeypatch.setattr(scalp, "order_book", books.append)
    for name, market in (("XAUUSD", "XAUUSDT"), ("XAGUSD", "XAGUSDT")):
        assert server("/flow", {**ask, "coin": name})[0] == 200 and books[-1] == market


def test_long_runs_are_thinned_for_drawing(server, tmp_path):  # noqa: F811
    bars(9000).rename_axis("date").to_csv(tmp_path / "long.csv")
    status, text = server("/run", {**BASE, "tickers": "long.csv", "start": "2024-03-05", "interval": "5m", "strategies": ["MACD cross"]})
    t = json.loads(text)["data"]["tickers"][0]
    n = len(t["dates"])
    assert 2000 < n <= 4000 and len(t["close"]) == len(t["runs"][0]["equity"]) == n
    assert all(0 <= x["a"] < n and (x["b"] is None or x["a"] <= x["b"] < n) for x in t["runs"][0]["trades"])


def test_seconds_for_the_live_panel(server, monkeypatch):  # noqa: F811
    now = int(time.time())
    row = lambda t, n: [t * 1000, "10", "12", "9", "11", "5", t * 1000 + 999, "55", n, "2", "22", "0"]  # noqa: E731
    asked = []

    def page(symbol, interval, start):
        asked.append((symbol, interval, start))
        return [row(now - 10, 4), row(now - 9, 0), row(now + 5, 3)]
    monkeypatch.setattr(binance, "_page", page)
    status, text = server("/seconds", {"coin": "ETH"})
    assert status == 200 and json.loads(text)["rows"] == [[now - 10, 11, 22, 33, 4]]     # empty and unfinished seconds left out
    assert asked[0][:2] == ("ETHUSDT", "1s")
    assert server("/seconds", {"coin": "nope"})[0] == 400
    page_html = server("/")[1]
    assert page_html.index('id="livebox"') < page_html.index('id="livePanel"')
