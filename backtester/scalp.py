"""Scalping tools: the live picture, and strategies tested before and after costs.

A scalp earns a fraction of a percent, so the cost of getting in and out decides
whether it works. Every strategy is therefore run twice: free, and with costs.
"""
import dataclasses

import numpy as np
import pandas as pd
import requests

from .binance import FUTURES, FUTURES_URL
from .engine import LEVELS, RULES, Settings, run_window
from .indicators import atr
from .indicators_flow import _delta
from .indicators_tv import _session, prev_session_high, prev_session_low, session_vwap, svp_poc, svp_vah, svp_val, vwap_lower, vwap_upper
from .library import SCALPING
from .rules import evaluate, level

BOOK_URL = "https://data-api.binance.vision/api/v3/depth"
MIN_TRADES = 30


def test(d, start, cost):
    """Run every scalping strategy. cost = percent paid per side (fee plus slippage)."""
    n, split = len(d), start + int((len(d) - start) * 0.7)
    days = max((d.index[-1] - d.index[start]).total_seconds() / 86400, 1)
    rows = []
    for st in SCALPING:
        sig = {**{k: evaluate(st.get(k), d) for k in RULES}, **{k: level(st.get(k), d, at_close=k == "stop_at") for k in LEVELS}}
        paid = Settings(slippage_pct=cost, max_hold_bars=st.get("max_hold_bars", 0))
        _, trades, free = run_window(d, sig, dataclasses.replace(paid, slippage_pct=0), start, n)
        full, early, late = (run_window(d, sig, paid, a, b)[2] for a, b in ((start, n), (start, split), (split, n)))
        each = [100 * t["pnl"] / (t["shares"] * t["entry"]) for t in trades if t["exit_i"] is not None]
        gross = float(np.mean(each)) if each else None
        if len(each) < MIN_TRADES:
            verdict = "Too few trades to judge"
        elif gross <= 0 or free["return"] <= 0:
            verdict = "Lost money even before costs"
        elif full["return"] <= 0:
            verdict = "Costs ate the profit"
        elif early["return"] > 0 and late["return"] > 0:
            verdict = "Made money in both parts"
        else:
            verdict = "Made money, but not steadily"
        rows.append({"name": st["name"], "about": st["about"],
                     "rules": {k: st[k] for k in (*RULES, *LEVELS, "max_hold_bars") if st.get(k)},
                     "trades": len(each), "per_day": len(each) / days, "gross_each": gross,
                     "break_even": gross / 2 if gross and gross > 0 else None, "free": free["return"],
                     "paid": full["return"], "early": early["return"], "late": late["return"],
                     "win_rate": full["win_rate"], "drawdown": full["drawdown"], "verdict": verdict})
    order = {"Made money in both parts": 0, "Made money, but not steadily": 1, "Costs ate the profit": 2}
    rows.sort(key=lambda r: (order.get(r["verdict"], 3), -(r["gross_each"] or -9)))
    return {"rows": rows, "from": int(d.index[start].timestamp()) * 1000, "split": int(d.index[split].timestamp()) * 1000,
            "hold": 100 * float(d.close.iloc[-1] / d.open.iloc[start] - 1)}


def now(d, cost):
    """Readings on the last finished bar."""
    flow, price = _delta(d), float(d.close.iloc[-1])
    today = _session(d) == _session(d)[-1]
    levels = {"Today's high": d.high[today].max(), "Today's low": d.low[today].min(),
              "Yesterday's high": prev_session_high(d).iloc[-1], "Yesterday's low": prev_session_low(d).iloc[-1],
              "Value area high": svp_vah(d).iloc[-1], "Point of control": svp_poc(d).iloc[-1],
              "Value area low": svp_val(d).iloc[-1], "VWAP": session_vwap(d).iloc[-1],
              "VWAP upper band": vwap_upper(d).iloc[-1], "VWAP lower band": vwap_lower(d).iloc[-1]}
    recent, volume = flow.iloc[-20:].sum(), d.volume.iloc[-20:].sum()
    usual = d.volume.iloc[-1001:-1].median()
    hour = (100 * (d.high - d.low) / d.close).groupby(d.index.hour).mean()
    return {"price": price, "delta": float(flow.iloc[-1]), "delta20": float(recent),
            "buyers20": 50 + 50 * float(recent / volume) if volume else None,
            "rvol": float(d.volume.iloc[-1] / usual) if usual else None,
            "range": 100 * float(atr(d, 14).iloc[-1] / price), "round_trip": 2 * cost,
            "levels": sorted(([k, float(v)] for k, v in levels.items() if pd.notna(v)), key=lambda x: -x[1]),
            "hours": [[int(h), float(v)] for h, v in hour.nlargest(3).items()]}


def order_book(symbol, get=requests.get):
    """Waiting buy and sell orders close to the price right now. None if unavailable."""
    try:
        futures = symbol in FUTURES
        r = get(FUTURES_URL + "depth" if futures else BOOK_URL, params={"symbol": symbol, "limit": 1000 if futures else 5000}, timeout=8)
        r.raise_for_status()
        raw = r.json()
        bids, asks = (np.array(raw[k], float) for k in ("bids", "asks"))
        mid = (bids[0, 0] + asks[0, 0]) / 2
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return None
    # The feed is cut at 5,000 prices a side (1,000 for futures), so compare over a distance both sides cover.
    reach = min(0.1, 100 * (1 - bids[-1, 0] / mid), 100 * (asks[-1, 0] / mid - 1))
    near_b, near_a = bids[bids[:, 0] >= mid * (1 - reach / 100)], asks[asks[:, 0] <= mid * (1 + reach / 100)]

    def wall(side):
        """Heaviest step, with orders grouped into steps of a hundredth of a percent."""
        step = mid / 10_000
        group = np.floor(side[:, 0] / step)
        best = max(np.unique(group), key=lambda g: side[group == g, 1].sum())
        rows = side[group == best]
        return {"price": float(np.average(rows[:, 0], weights=rows[:, 1])), "size": float(rows[:, 1].sum())}
    buy, sell = float(near_b[:, 1].sum()), float(near_a[:, 1].sum())
    return {"mid": float(mid), "spread": 100 * float((asks[0, 0] - bids[0, 0]) / mid), "reach": float(reach),
            "buy": buy, "sell": sell, "buy_wall": wall(near_b), "sell_wall": wall(near_a)}
