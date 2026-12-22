"""Do big buys and sells start or stop trends?

Each big order-flow bar is sorted by what the trend was doing just before it:

  Trend starter   no trend beforehand            -> does price take off in its direction?
  Trend pusher    same direction as the trend    -> does the trend carry on?
  Trend stopper   against the trend              -> does the trend turn?
  Absorbed        price closed the other way     -> does price turn against the big side?

What happened next is a race: from the bar's close, which came first within HORIZON
bars, a move of TARGET x ATR in the expected direction, or the same move against it?
The score is compared with ordinary bars in the same situation, because price often
moves that far anyway.
"""
import math

import numpy as np

from .indicators import atr
from .indicators_flow import _big, _delta

TREND_BARS, TREND_LIMIT = 50, 0.5
HORIZON, TARGET = 24, 2.0
MIN_EVENTS = 30
CONFIDENT = 2.7         # standard errors; strict because eight rows are judged at once
UP, DOWN, NEITHER, PENDING = 1, -1, 0, 9

KINDS = {
    "starter": ("Trend starter", "No trend before it", ("Started a move", "Went the other way", "No clear move")),
    "pusher": ("Trend pusher", "Same direction as the trend", ("Trend carried on", "Trend turned", "No clear move")),
    "stopper": ("Trend stopper", "Against the trend", ("Stopped the trend", "Trend carried on", "No clear move")),
    "absorbed": ("Absorbed", "Price closed the other way", ("Price turned", "Did not turn", "No clear move")),
}


def trend_before(d, a):
    """+1 / -1 / 0 for the 50 bars that ended just before each bar."""
    move = d.close.diff(TREND_BARS) / (a * math.sqrt(TREND_BARS))
    state = np.where(move > TREND_LIMIT, 1, np.where(move < -TREND_LIMIT, -1, 0)).astype(float)
    state[move.isna()] = np.nan
    return np.r_[np.nan, state[:-1]]


def race(d, a):
    """Which side was reached first after each bar: UP, DOWN, NEITHER, or PENDING (not enough bars yet)."""
    h, l, c = (d[k].to_numpy(float) for k in ("high", "low", "close"))
    step, n = TARGET * a.to_numpy(float), len(d)
    out, open_ = np.zeros(n, int), np.ones(n, bool)
    for k in range(1, HORIZON + 1):
        i = np.flatnonzero(open_[:max(n - k, 0)])
        up, down = h[i + k] >= c[i] + step[i], l[i + k] <= c[i] - step[i]
        out[i[up & ~down]], out[i[down & ~up]] = UP, DOWN
        open_[i[up | down]] = False     # both inside one bar: order unknown, counts as neither
    late = np.arange(n) > n - 1 - HORIZON
    out[late & open_] = PENDING
    return out


def _score(result, expected):
    settled = np.isin(result, (UP, DOWN))
    return int((settled & (result == expected)).sum()), int(settled.sum())


def analyze(d, percent=99, n=1000, start=0):
    """Returns (events, table rows). Only bars from index `start` count."""
    a, flow = atr(d, 14), _delta(d).to_numpy(float)
    big, _ = _big(d, percent, n)
    big = big.to_numpy(bool) & (flow != 0)
    size = np.abs(flow)
    normal = _delta(d).abs().rolling(n, min_periods=min(n, 200)).median().shift().to_numpy()
    side, body = np.sign(flow).astype(int), np.sign(d.close - d.open).to_numpy(int)
    trend, result = trend_before(d, a), race(d, a)
    usable = ~np.isnan(trend) & a.notna().to_numpy() & (np.arange(len(d)) >= start)
    events = []
    for i in np.flatnonzero(big & usable):
        absorbed = body[i] == -side[i]
        kind = ("absorbed" if absorbed else "starter" if trend[i] == 0
                else "pusher" if trend[i] == side[i] else "stopper")
        expected = -side[i] if absorbed else side[i]
        r = result[i]
        events.append({"i": int(i), "side": int(side[i]), "kind": kind, "expected": int(expected),
                       "size": float(size[i]), "times": float(size[i] / normal[i]) if normal[i] > 0 else None,
                       "trend": int(trend[i]),
                       "outcome": "pending" if r == PENDING else "none" if r == NEITHER
                       else "hit" if r == expected else "miss"})

    # How often ordinary bars won the same race, by trend and direction.
    usual, ordinary = {}, usable & ~big
    for state in (-1, 0, 1):
        for want in (UP, DOWN):
            hits, total = _score(result[ordinary & (trend == state)], want)
            usual[state, want] = hits / total if total else math.nan

    rows, middle = [], start + (len(d) - start) // 2
    for kind, (name, about, _) in KINDS.items():
        for s in (1, -1):
            # Events close together share the same aftermath, so count one per HORIZON bars.
            used, last = [], -HORIZON
            for e in events:
                if e["kind"] == kind and e["side"] == s and e["outcome"] in ("hit", "miss") and e["i"] - last >= HORIZON:
                    used.append(e)
                    last = e["i"]
            row = {"name": name, "about": about, "side": s, "count": len(used), "rate": None, "usual": None}
            if used:
                def edge(part):
                    if not part:
                        return 0.0, 0.0, 0.0
                    p = sum(e["outcome"] == "hit" for e in part) / len(part)
                    b = sum(usual[e["trend"], e["expected"]] for e in part) / len(part)
                    return p, b, p - b
                p, b, diff = edge(used)
                row.update(rate=100 * p, usual=100 * b)
                halves = [edge([e for e in used if (e["i"] < middle) == first])[2] for first in (True, False)]
                z = diff / math.sqrt(b * (1 - b) / len(used)) if 0 < b < 1 else 0
                steady = all(np.sign(x) == np.sign(diff) for x in halves)
                if len(used) < MIN_EVENTS:
                    row["verdict"] = "Too few to judge"
                elif abs(z) >= CONFIDENT and steady:
                    row["verdict"] = "Yes, more often than usual" if diff > 0 else "The opposite: less often than usual"
                else:
                    row["verdict"] = "No clear effect"
            else:
                row["verdict"] = "Too few to judge"
            rows.append(row)
    return events, rows


def view(d, percent, start, show):
    """Everything the page draws: the last `show` bars, their events and the table."""
    events, rows = analyze(d, percent, start=start)
    first = max(len(d) - show, start)
    part, change = d.iloc[first:], _delta(d).iloc[first:]
    shown = []
    for e in events:
        if e["i"] < first:
            continue
        name, _, words = KINDS[e["kind"]]
        said = {"hit": words[0], "miss": words[1], "none": words[2], "pending": "Too soon to tell"}[e["outcome"]]
        price = float(d.close.iloc[e["i"]])
        shown.append({"i": e["i"] - first, "buy": e["side"] > 0, "absorbed": e["kind"] == "absorbed", "kind": name,
                      "size": round(e["size"], 1), "value": round(e["size"] * price),
                      "times": round(e["times"], 1) if e["times"] else None, "price": price, "said": said})
    return {"times": [int(t.timestamp()) * 1000 for t in part.index], "close": [float(v) for v in part.close],
            "cvd": [round(float(v), 1) for v in change.cumsum()], "events": shown, "rows": rows, "total": len(events),
            "since": int(d.index[start].timestamp()) * 1000, "horizon": HORIZON}
