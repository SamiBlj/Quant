import http.client
import json
import threading

import numpy as np
import pandas as pd
import pytest
from test_backtester import random_prices

import app
from backtester import conditions, engine


def run_of(d, signals, start=0):
    e, t, m = engine.run_window(d, signals, engine.Settings(slippage_pct=0), start, len(d))
    return {"equity": e, "trades": t, "metrics": m}


def test_labels_partition_and_ignore_the_future():
    d = random_prices(900)
    lab = conditions.label(d)
    known = d.close.rolling(200).mean().notna()
    assert ((lab["Uptrend"].astype(int) + lab["Downtrend"] + lab["Mixed"]) == known).all()
    assert not (lab["Calm"] & lab["Volatile"]).any()
    for k, v in conditions.label(d.iloc[:600]).items():
        assert v.equals(lab[k].iloc[:600])


def test_condition_returns_add_up():
    """Bar returns split across trend conditions must rebuild the whole account."""
    d = random_prices(900, 5)
    start = 250
    r = np.random.default_rng(1)
    run = run_of(d, {k: r.random(900) < 0.1 for k in engine.RULES}, start)
    out = conditions.analyze(d, start, 650, [run], run, 10_000)
    n, years = 650, (d.index[-1] - d.index[start]).days / 365.25
    trend = [c for c in out["rows"] if c["name"] in ("Uptrend", "Downtrend", "Mixed")]
    assert sum(c["share"] for c in trend) == pytest.approx(100)
    total = sum(c["all"][0]["pace"] * c["share"] for c in trend) / 100 / 100 * years
    e = run["equity"].to_numpy()
    assert total == pytest.approx((e / np.r_[10_000, e[:-1]] - 1).sum())


def test_winner_is_chosen_without_later_data():
    d = random_prices(1200, 7)
    r = np.random.default_rng(2)
    sigs = [{k: r.random(1200) < 0.08 for k in engine.RULES} for _ in range(6)]
    runs = [run_of(d, s, 250) for s in sigs]
    a = conditions.analyze(d, 250, 900, runs, runs[0], 10_000)
    changed = [{**q, "equity": q["equity"].copy()} for q in runs]
    for i, q in enumerate(changed):
        q["equity"].iloc[650:] *= np.linspace(1, 3 + i, 300)
    b = conditions.analyze(d, 250, 900, changed, runs[0], 10_000)
    assert [c["best"] for c in a["rows"]] == [c["best"] for c in b["rows"]]
    assert any(c["best"] is not None for c in a["rows"])


@pytest.fixture
def server(tmp_path, monkeypatch):
    random_prices(700).rename_axis("Date").to_csv(tmp_path / "p.csv")
    (tmp_path / "config.toml").write_text(
        '[settings]\ntickers=["p.csv"]\nstart="2025-01-01"\n[[strategy]]\nname="Mine"\nbuy="rsi(14)<40"\nsell="rsi(14)>60"\n')
    monkeypatch.chdir(tmp_path)
    s = app.serve(app.Backend(), 0)
    threading.Thread(target=s.serve_forever, daemon=True).start()

    def call(path, body=None, host=None, kind="application/json"):
        c = http.client.HTTPConnection("127.0.0.1", s.server_port, timeout=60)
        headers = {"Host": host or f"127.0.0.1:{s.server_port}", "Content-Type": kind}
        c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), headers)
        r = c.getresponse()
        return r.status, r.read().decode()
    yield call
    s.shutdown()


BASE = dict(tickers="p.csv", start="2025-01-01", end="", interval="1d", cash="5000", position_pct="50",
            slippage_pct="0", commission_pct="0", commission_flat="0")


def test_app_runs_library_and_custom_strategies(server, tmp_path):
    status, html = server("/")
    assert status == 200 and "/*APP*/" not in html
    own = {"name": "Own", "buy": "supertrend_up()", "sell": "not supertrend_up()", "stop_loss_pct": 5}
    status, text = server("/run", {**BASE, "strategies": ["Mine", "MACD cross", own]})
    out = json.loads(text)
    assert status == 200 and out["errors"] == []
    t = out["data"]["tickers"][0]
    assert [r["name"] for r in t["runs"]] == ["Mine", "MACD cross", "Own", "Buy and hold"]
    assert t["runs"][3]["equity"][0] == pytest.approx(5000, rel=0.05) and len(t["cases"]["rows"]) == 5
    status, text = server("/save", {})
    assert status == 200 and (tmp_path / json.loads(text)["folder"] / "report.html").exists()


def test_app_explains_mistakes(server):
    status, text = server("/check", {"strategy": {"name": "x", "buy": "rsii(14) < 30"}})
    assert status == 400 and "rsi" in text
    assert server("/check", {"strategy": {"name": "x", "buy": 'symbol("SPY") > sma(symbol("SPY"), 50)'}})[0] == 200
    status, text = server("/run", {**BASE, "tickers": "nope.csv", "strategies": ["Mine"]})
    assert status == 200 and "not found" in text
    assert server("/run", {**BASE, "cash": "", "strategies": ["Mine"]})[0] == 400
    short = {"name": "Short", "short": "close > 0", "cover": "close < 0"}       # at 100% slippage it would sell at a price of zero
    for k, name in (("slippage_pct", "Slippage"), ("commission_pct", "Commission")):
        status, text = server("/run", {**BASE, k: "100", "strategies": [short]})
        assert status == 400 and f"{name} is set to 100% per side" in text
        assert server("/run", {**BASE, k: "10", "strategies": [short]})[0] == 200


def test_app_refuses_other_websites(server):
    assert server("/", host="evil.example")[0] == 403
    assert server("/run", {}, host="evil.example")[0] == 403
    assert server("/run", {}, kind="text/plain")[0] == 400
