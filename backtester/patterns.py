"""Finds chart and candle patterns, and measures what followed them.

Swings: a high or low counts once price has turned back SWING x ATR from it, so a swing
is only known some bars after it happened. Shapes are built from known swings, and a
pattern counts from the bar that closes through its trigger line. Nothing uses later bars.

What followed is the same race as on the order flow page: which came first in the next
HORIZON bars, a move of 2 ATR the expected way or 2 ATR the other way? Results are
compared with ordinary bars in the same trend.
"""
import math

import numpy as np
import pandas as pd

from .flow import HORIZON, NEITHER, PENDING, race, trend_before
from .indicators import INDICATORS, atr

SWING = 3.0             # ATRs price must turn back to confirm a high or low
FLAT = 0.75             # highs (or lows) within this many ATRs count as level
MIN_CASES, MIN_PERIODS = 30, 20
CONFIDENT = 3.1         # standard errors; strict because 29 rows are judged at once
PRIOR = 50              # small samples are pulled toward the usual rate by this many cases
WINDOW, MATCHES = 40, 40

ABOUT = {
    "Double top": "Two highs at about the same price, then a break below the low between them",
    "Double bottom": "Two lows at about the same price, then a break above the high between them",
    "Head and shoulders": "A high with a lower high on each side, then a break of the neckline",
    "Inverse head and shoulders": "A low with a higher low on each side, then a break of the neckline",
    "Ascending triangle": "Level highs and rising lows, then a break upward",
    "Descending triangle": "Level lows and falling highs, then a break downward",
    "Symmetrical triangle": "Falling highs and rising lows, then a break either way",
    "Rectangle": "Level highs and level lows, then a break either way",
    "Rising wedge": "Both rise but squeeze together, then a break downward",
    "Falling wedge": "Both fall but squeeze together, then a break upward",
    "Bull flag": "A strong rise and a small pullback, then a new high",
    "Bear flag": "A strong fall and a small bounce, then a new low",
}
CANDLES = {"hammer": 1, "bullish_engulfing": 1, "morning_star": 1, "piercing_line": 1, "bullish_harami": 1,
           "three_white_soldiers": 1, "hanging_man": -1, "shooting_star": -1, "bearish_engulfing": -1,
           "evening_star": -1, "dark_cloud_cover": -1, "bearish_harami": -1, "three_black_crows": -1}
ROWS = [(k, s, "Chart") for k, sides in
        [("Double top", [-1]), ("Double bottom", [1]), ("Head and shoulders", [-1]), ("Inverse head and shoulders", [1]),
         ("Ascending triangle", [1]), ("Descending triangle", [-1]), ("Symmetrical triangle", [1, -1]),
         ("Rectangle", [1, -1]), ("Rising wedge", [-1]), ("Falling wedge", [1]), ("Bull flag", [1]), ("Bear flag", [-1])]
        for s in sides] + [(k.replace("_", " ").capitalize(), s, "Candle") for k, s in CANDLES.items()]


def _line(p, q):
    """Straight line through two swings, as (bar, price, slope)."""
    return p[0], p[1], (q[1] - p[1]) / (q[0] - p[0])


def _at(line, i):
    return line[1] + line[2] * (i - line[0])


def _shapes(swings, a):
    """Patterns completed by the newest swing. up / down are lines that trigger; end_up / end_down cancel."""
    out, kind = [], swings[-1][2]       # kind +1: the newest swing is a high

    def add(name, points, up=None, down=None, end_up=None, end_down=None):
        out.append({"name": name, "points": [(p[0], p[1]) for p in points], "up": up, "down": down,
                    "end_up": end_up, "end_down": end_down, "width": swings[-1][0] - points[0][0]})

    level = lambda p: (p[0], p[1], 0.0)  # noqa: E731
    if len(swings) >= 2:
        p, q = swings[-2:]
        pole = q[1] - p[1]
        if abs(pole) >= 2 * SWING * a:
            half = (q[0], q[1] - pole / 2, 0.0)
            if kind > 0:
                add("Bull flag", (p, q), up=level(q), end_down=half)
            else:
                add("Bear flag", (p, q), down=level(q), end_up=half)
    if len(swings) >= 4:
        w, x, y, z = swings[-4:]
        if abs(z[1] - x[1]) <= FLAT * a and (y[1] - w[1]) * kind > FLAT * a:
            far = (z[0], max(x[1], z[1]) + a / 2 if kind > 0 else min(x[1], z[1]) - a / 2, 0.0)
            if kind > 0:
                add("Double top", (w, x, y, z), down=level(y), end_up=far)
            else:
                add("Double bottom", (w, x, y, z), up=level(y), end_down=far)
        highs, lows = ((x, z), (w, y)) if kind > 0 else ((w, y), (x, z))
        top, bottom = _line(*highs), _line(*lows)
        dh, dl = ((s[1][1] - s[0][1]) / a for s in (highs, lows))
        points = (w, x, y, z)
        if _at(top, z[0]) - _at(bottom, z[0]) > a:
            if abs(dh) <= FLAT and dl > FLAT:
                add("Ascending triangle", points, up=top, end_down=bottom)
            elif abs(dl) <= FLAT and dh < -FLAT:
                add("Descending triangle", points, down=bottom, end_up=top)
            elif dh < -FLAT and dl > FLAT:
                add("Symmetrical triangle", points, up=top, down=bottom)
            elif abs(dh) <= FLAT and abs(dl) <= FLAT:
                add("Rectangle", points, up=top, down=bottom)
            elif dh > FLAT and dl > FLAT and bottom[2] > 1.3 * top[2]:
                add("Rising wedge", points, down=bottom, end_up=top)
            elif dh < -FLAT and dl < -FLAT and top[2] < 1.3 * bottom[2]:
                add("Falling wedge", points, up=top, end_down=bottom)
    if len(swings) >= 5:
        s1, n1, head, n2, s2 = swings[-5:]
        if (head[1] - max(s1[1] * kind, s2[1] * kind) * kind) * kind > FLAT * a and abs(s1[1] - s2[1]) <= 2 * FLAT * a \
                and abs(n1[1] - n2[1]) <= 2 * FLAT * a:
            if kind > 0:
                add("Head and shoulders", swings[-5:], down=_line(n1, n2), end_up=level(head))
            else:
                add("Inverse head and shoulders", swings[-5:], up=_line(n1, n2), end_down=level(head))
    return out


def find(d, a=None):
    """Returns (completed chart patterns, patterns still forming on the last bar)."""
    a = (atr(d, 14) if a is None else a).to_numpy(float)
    h, l, c = (d[k].to_numpy(float) for k in ("high", "low", "close"))
    swings, live, done = [], {}, []
    way, hi, lo = 0, None, None         # way +1: looking for a high
    for i in range(len(d)):
        if not a[i] > 0:
            continue
        if hi is None or h[i] >= h[hi]:
            hi = i
        if lo is None or l[i] <= l[lo]:
            lo = i
        new = None
        if way >= 0 and hi < i and h[hi] - c[i] >= SWING * a[i]:
            new, way = (hi, h[hi], 1), -1
            lo = hi + 1 + int(np.argmin(l[hi + 1:i + 1]))
        elif way <= 0 and lo < i and c[i] - l[lo] >= SWING * a[i]:
            new, way = (lo, l[lo], -1), 1
            hi = lo + 1 + int(np.argmax(h[lo + 1:i + 1]))
        if new:
            swings.append(new)
            for s in _shapes(swings[-5:], a[i]):
                s["until"] = i + min(max(s["width"], 10), 60)
                live[s["name"]] = s     # a newer pattern of the same kind replaces the old one
        for name, s in list(live.items()):
            up, down = (s[k] is not None and side * (c[i] - _at(s[k], i)) > 0 for k, side in (("up", 1), ("down", -1)))
            if up or down:
                done.append({"i": i, "name": name, "side": 1 if up else -1, "group": "Chart", "points": s["points"],
                             "line": s["up" if up else "down"]})
                del live[name]
            elif i >= s["until"] or s["end_up"] and c[i] > _at(s["end_up"], i) \
                    or s["end_down"] and c[i] < _at(s["end_down"], i):
                del live[name]
    n = len(d) - 1
    forming = [{"name": k, "points": s["points"], "up": s["up"] and _at(s["up"], n), "down": s["down"] and _at(s["down"], n),
                "left": s["until"] - n} for k, s in live.items()]
    return done, forming


def events(d, start=0):
    """All completed patterns from bar `start`, each with its outcome and the usual rate for that situation."""
    a = atr(d, 14)
    trend, result = trend_before(d, a), race(d, a)
    found, forming = find(d, a)
    for k, side in CANDLES.items():
        hit = INDICATORS[k](d).fillna(False).to_numpy(bool)
        found += [{"i": int(i), "name": k.replace("_", " ").capitalize(), "side": side, "group": "Candle"}
                  for i in np.flatnonzero(hit)]
    usable = ~np.isnan(trend) & a.notna().to_numpy() & (np.arange(len(d)) >= start)
    usual = {}
    for state in (-1, 0, 1):
        r = result[usable & (trend == state)]
        ups, downs = int((r == 1).sum()), int((r == -1).sum())
        for side, k in ((1, ups), (-1, downs)):
            usual[state, side] = k / (ups + downs) if ups + downs else 0.5
    out = []
    for e in sorted(found, key=lambda e: e["i"]):
        if usable[e["i"]]:
            r = result[e["i"]]
            out.append({**e, "usual": usual[int(trend[e["i"]]), e["side"]],
                        "outcome": "pending" if r == PENDING else "none" if r == NEITHER
                        else "hit" if r == e["side"] else "miss"})
    return out, forming


def _settled(tables):
    """Decided cases from several symbols, one per pattern, symbol and HORIZON bars."""
    rows = []
    for symbol, (d, start) in tables.items():
        last, step = {}, pd.Series(d.index).diff().median() * HORIZON
        for e in events(d, start)[0]:
            key = e["name"], e["side"]
            if e["outcome"] in ("hit", "miss") and e["i"] - last.get(key, -HORIZON) >= HORIZON:
                last[key] = e["i"]
                when = d.index[e["i"]]
                rows.append((symbol, *key, when, when.value // step.value, float(e["outcome"] == "hit"), e["usual"]))
    return pd.DataFrame(rows, columns=["symbol", "name", "side", "when", "period", "hit", "usual"])


def _estimate(g):
    """Chance of the expected move, pulled toward the usual rate when there are few cases."""
    return (g.hit.sum() + PRIOR * g.usual.mean()) / (len(g) + PRIOR)


def study(tables):
    """tables: {symbol: (prices, first bar to count)}. Pools the symbols and judges every pattern."""
    all_, rows = _settled(tables), []
    charts = all_.name.isin(ABOUT)
    for name, side, group in [("All chart patterns together", 0, "Chart"), ("All candle patterns together", 0, "Candle"), *ROWS]:
        g = all_[(all_.name == name) & (all_.side == side)] if side else all_[charts == (group == "Chart")]
        row = {"name": name, "side": side, "group": group, "about": ABOUT.get(name, ""), "count": len(g),
               "rate": None, "usual": None, "estimate": None, "verdict": "Too few to judge"}
        if len(g):
            gap = g.hit - g.usual
            # Symbols often move together, so cases from the same stretch of time count as one piece of evidence.
            periods = gap.groupby(g.period).sum()
            z = gap.sum() / math.sqrt((periods ** 2).sum()) if (periods ** 2).sum() > 0 else 0
            first = g.when <= g.when.median()
            steady = gap[first].mean() * gap[~first].mean() > 0
            row.update(rate=100 * g.hit.mean(), usual=100 * g.usual.mean(), estimate=100 * _estimate(g))
            if len(g) >= MIN_CASES and len(periods) >= MIN_PERIODS:
                row["verdict"] = ("No clear effect" if abs(z) < CONFIDENT or not steady
                                  else "Works more than usual" if z > 0 else "Works less than usual")
        rows.append(row)
    return {"rows": rows, "score": _score(all_), "symbols": list(tables), "horizon": HORIZON,
            "since": int(min(d.index[s] for d, s in tables.values()).timestamp()) * 1000}


def _score(all_):
    """Learn from the first 70% of the time, then call the direction of every later pattern."""
    if len(all_) < 100:
        return None
    split = all_.when.quantile(0.7)
    early, late = all_[all_.when <= split], all_[all_.when > split]
    learned = {k: _estimate(g) for k, g in early.groupby(["name", "side"])}
    late = late[[k in learned for k in zip(late.name, late.side)]]
    if not len(late):
        return None
    said = np.array([side if learned[name, side] >= 0.5 else -side for name, side in zip(late.name, late.side)])
    went = np.where(late.hit == 1, late.side, -late.side)
    ups = (np.where(early.hit == 1, early.side, -early.side) == 1).mean()
    simple = 1 if ups >= 0.5 else -1

    def beats(other):
        """Standard errors by which the calls beat another score, period by period."""
        gap = pd.Series((said == went).astype(float) - other)
        periods = gap.groupby(late.period.to_numpy()).sum()
        return gap.sum() / math.sqrt((periods ** 2).sum()) if (periods ** 2).sum() > 0 else 0

    return {"count": len(late), "right": 100 * float((said == went).mean()), "simple": 100 * float((went == simple).mean()),
            "always": "up" if simple > 0 else "down", "better": bool(beats((went == simple).astype(float)) > 2 and beats(0.5) > 2), "since": int(split.timestamp()) * 1000}


def similar(d, start=0, tests=300):
    """Finds the past stretches shaped most like the last WINDOW bars, and what came after them."""
    a, c = atr(d, 14).to_numpy(float), d.close.to_numpy(float)
    ends = np.arange(max(WINDOW - 1, 14, start), len(d))
    ends = ends[a[ends] > 0]
    if len(ends) < 12 * WINDOW:
        return None
    shape = np.lib.stride_tricks.sliding_window_view(np.log(c), WINDOW)[ends - WINDOW + 1]
    shape = shape - shape.mean(axis=1, keepdims=True)
    size = np.linalg.norm(shape, axis=1, keepdims=True)
    shape = shape / np.where(size > 1e-12, size, 1)

    def matches(k):
        """Best matches for window k whose aftermath was already known by then, none overlapping much."""
        known = int(np.searchsorted(ends, ends[k] - HORIZON, "right"))
        like, picked = shape[:known] @ shape[k], []
        for j in np.argsort(-like)[:MATCHES * 30]:
            if all(abs(ends[j] - ends[p]) >= WINDOW // 2 for p in picked):
                picked.append(j)
                if len(picked) == MATCHES:
                    break
        return np.array(picked), like, known

    def after(js, bars):
        e = ends[js]
        return (c[e[:, None] + np.asarray(bars)] - c[e][:, None]) / a[e][:, None]

    # Score the method on the past: at each test bar it sees only what came before.
    first = np.searchsorted(ends, ends[0] + 6 * WINDOW + HORIZON)
    anchors = np.arange(len(ends) - 1 - HORIZON, first, -HORIZON)[:tests]
    right, simple, inside = [], [], []
    for k in anchors:
        js, _, known = matches(k)
        if len(js) < 10:
            continue
        moves, went = after(js, [HORIZON])[:, 0], after(np.array([k]), [HORIZON])[0, 0]
        base = np.median(after(np.arange(known), [HORIZON])[:, 0])
        low, high = np.quantile(moves, [0.1, 0.9])
        right.append((np.median(moves) >= 0) == (went >= 0))
        simple.append((base >= 0) == (went >= 0))
        inside.append(low <= went <= high)
    js, like, known = matches(len(ends) - 1)
    if len(js) < 10 or len(right) < 20:
        return None
    paths = c[-1] + a[-1] * after(js, range(1, HORIZON + 1))
    gap = np.array(right, float) - np.array(simple, float)
    z = gap.sum() / math.sqrt((gap ** 2).sum()) if gap.any() else 0
    coin = (np.mean(right) - 0.5) * 2 * math.sqrt(len(right))      # must beat a coin flip as well
    ups = after(np.arange(known), [HORIZON])[:, 0] > 0
    return {"low": np.quantile(paths, 0.1, axis=0).tolist(), "middle": np.median(paths, axis=0).tolist(),
            "high": np.quantile(paths, 0.9, axis=0).tolist(), "up": 100 * float((paths[:, -1] > c[-1]).mean()),
            "usual": 100 * float(ups.mean()), "count": len(js), "bars": HORIZON, "window": WINDOW,
            "best": [{"when": int(d.index[ends[j]].timestamp()) * 1000, "like": 100 * float(like[j]),
                      "move": 100 * float(c[ends[j] + HORIZON] / c[ends[j]] - 1)} for j in js[:5]],
            "score": {"count": len(right), "right": 100 * float(np.mean(right)), "simple": 100 * float(np.mean(simple)),
                      "inside": 100 * float(np.mean(inside)), "better": bool(z > 2 and coin > 2)}}


def view(d, start, show):
    """Everything the page draws for one symbol."""
    first = max(len(d) - show, start)
    done, forming = events(d, start)
    part, move = d.iloc[first:], lambda ps: [[p[0] - first, float(p[1])] for p in ps]
    shown = []
    for e in done:
        if e["i"] < first or e["group"] == "Candle" and e["i"] < len(d) - 10:
            continue
        x = {"i": e["i"] - first, "name": e["name"], "side": e["side"], "group": e["group"], "outcome": e["outcome"],
             "price": float(d.close.iloc[e["i"]])}
        if e["group"] == "Chart":
            x.update(points=move(e["points"]), line=[[e["line"][0] - first, float(e["line"][1])],
                                                     [e["i"] - first, float(_at(e["line"], e["i"]))]])
        shown.append(x)
    trend = trend_before(d, atr(d, 14))[-1]
    return {"times": [int(t.timestamp()) * 1000 for t in part.index],
            **{k: part[k].astype(float).tolist() for k in ("open", "high", "low", "close")},
            "events": shown, "forming": [{**f, "points": move(f["points"])} for f in forming],
            "trend": None if np.isnan(trend) else int(trend), "atr": float(atr(d, 14).iloc[-1]),
            "similar": similar(d, start), "horizon": HORIZON}
