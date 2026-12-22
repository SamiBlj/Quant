import json

import numpy as np
import pandas as pd
import pytest
from test_app import server  # noqa: F401
from test_backtester import random_prices

import app
from backtester import data, patterns


def path(*points, bars=8, start="2024-01-01"):
    """Prices that walk in straight lines between the given turning points."""
    c = np.concatenate([np.linspace(a, b, bars, endpoint=False) for a, b in zip(points, points[1:])] + [[points[-1]]])
    d = pd.DataFrame({"open": c, "high": c + .5, "low": c - .5, "close": c, "volume": 1000.0},
                     index=pd.bdate_range(start, periods=len(c)))
    return d, pd.Series(1.0, index=d.index)      # typical range fixed at 1 so shapes are easy to reason about


SHAPES = {
    ("Double top", -1): (80, 100, 90, 100, 85),
    ("Double bottom", 1): (120, 100, 110, 100, 115),
    ("Head and shoulders", -1): (80, 100, 92, 108, 92, 100, 84),
    ("Inverse head and shoulders", 1): (120, 100, 108, 92, 108, 100, 116),
    ("Ascending triangle", 1): (85, 100, 90, 100, 95, 108),
    ("Descending triangle", -1): (115, 100, 110, 100, 105, 92),
    ("Symmetrical triangle", 1): (86, 104, 88, 101, 92, 108),
    ("Symmetrical triangle", -1): (114, 96, 112, 99, 108, 92),
    ("Rectangle", 1): (90, 100, 90, 100, 90, 108),
    ("Rising wedge", -1): (80, 95, 85, 97, 91, 99, 85),
    ("Falling wedge", 1): (120, 105, 115, 103, 109, 101, 115),
    ("Bull flag", 1): (80, 100, 95, 110),
    ("Bear flag", -1): (120, 100, 105, 90),
}


@pytest.mark.parametrize("want", SHAPES, ids=lambda w: f"{w[0]} {w[1]}")
def test_textbook_shapes_are_found(want):
    done, _ = patterns.find(*path(*SHAPES[want]))
    assert want in [(e["name"], e["side"]) for e in done]


def test_double_top_details_and_forming_state():
    d, a = path(*SHAPES["Double top", -1])
    [e] = [e for e in patterns.find(d, a)[0] if e["name"] == "Double top"]
    assert d.close.iloc[e["i"]] < 89.5 <= d.close.iloc[e["i"] - 1]        # breaks the low between the tops
    assert [p[1] for p in e["points"]][1:] == [100.5, 89.5, 100.5]
    early = d.iloc[:e["i"]]
    done, forming = patterns.find(early, a.iloc[:e["i"]])
    assert "Double top" not in [x["name"] for x in done]
    [f] = [f for f in forming if f["name"] == "Double top"]
    assert f["down"] == 89.5 and f["up"] is None


def test_failed_shape_is_dropped():
    done, forming = patterns.find(*path(80, 100, 90, 100, 95, 112))
    assert "Double top" not in [e["name"] for e in done + forming]


def test_no_hindsight():
    d = random_prices(1500, 8)
    full = patterns.events(d)[0]
    for cut in (700, 1000, 1301):
        part = patterns.events(d.iloc[:cut])[0]
        same = lambda ev: [(e["i"], e["name"], e["side"], e.get("points")) for e in ev if e["i"] < cut]  # noqa: E731,B023
        assert same(part) == same(full) and len(part) > 50


def test_similar_charts_use_only_known_outcomes():
    d = random_prices(1500, 9)
    base = patterns.similar(d.iloc[:1200])
    assert base == patterns.similar(d.iloc[:1200].copy())
    # The forecast scored at the last test date must not move when later prices change.
    changed = d.iloc[:1200].copy()
    changed.iloc[-10:, :4] *= 1.5
    assert patterns.similar(changed)["score"]["count"] == base["score"]["count"]
    assert 60 < base["score"]["inside"] < 95 and len(base["middle"]) == patterns.HORIZON
    assert all(lo <= m <= h for lo, m, h in zip(base["low"], base["middle"], base["high"]))
    assert patterns.similar(d.iloc[:200]) is None


def test_random_prices_show_no_edge_and_planted_edge_is_found():
    tables = {str(k): (random_prices(3000, k), 100) for k in range(6)}
    out = patterns.study(tables)
    assert not any(r["verdict"].startswith("Works") for r in out["rows"]) and not out["score"]["better"]
    # Plant it: every hammer is followed by a rise.
    planted = {}
    for k, (d, start) in tables.items():
        push = np.zeros(len(d))
        for i in np.flatnonzero(patterns.INDICATORS["bullish_engulfing"](d)):
            push[i + 1:i + 6] += 0.01
        lift = np.exp(np.cumsum(push - push.mean()))
        planted[k] = (d.assign(**{c: d[c] * lift for c in ("open", "high", "low", "close")}), start)
    row = next(r for r in patterns.study(planted)["rows"] if r["name"] == "Bullish engulfing")
    assert row["verdict"] == "Works more than usual" and row["usual"] < row["estimate"] < row["rate"]


def test_pages_and_requests(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(data, "load_prices", lambda s, *a, **k: random_prices(1500, len(s)))
    monkeypatch.setattr(data, "limit_start", lambda *a: ("2024-03-01", None))
    page = server("/")[1]
    assert 'id="patPage"' in page and 'id="flowPage"' in page and page.rstrip().endswith("startPages()</script></body></html>")
    ask = {"symbol": "aapl", "interval": "1d", "show": "300"}
    status, text = server("/patterns", ask)
    out = json.loads(text)
    assert status == 200 and out["symbol"] == "AAPL" and len(out["close"]) == len(out["open"]) == 300
    assert all(0 <= e["i"] < 300 for e in out["events"])
    status, text = server("/pattern_study", ask)
    assert status == 200 and len(json.loads(text)["rows"]) == len(patterns.ROWS) + 2
    assert server("/patterns", {**ask, "symbol": "AAPL MSFT"})[0] == 400
    assert server("/patterns", {**ask, "interval": "2d"})[0] == 400


def test_every_symbol_has_a_group():
    pick = lambda s: next(g for test, g in app.PATTERN_GROUPS if test(s))[0]  # noqa: E731
    assert [pick(s) for s in ("ETHUSDT", "GC=F", "NFLX")] == ["BTCUSDT", "GC=F", "AAPL"]


def test_faulty_daily_currency_prices_are_flagged():
    assert "1 hour" in data.price_warning("EURUSD=X", "1d")
    assert not data.price_warning("EURUSD=X", "1h") and not data.price_warning("GC=F", "1d")
    assert not any(s.endswith("=X") for _, g in app.PATTERN_GROUPS for s in g)
