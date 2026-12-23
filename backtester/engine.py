"""Simulates trades bar by bar.

Timing: a rule is checked at a bar's close and the order fills at the NEXT bar's
open, so no trade uses information it could not have had. Stops and targets fill
during the bar, or at the open if the price gaps past them. If a stop and a
target are both touched in the same bar, the stop is assumed to come first.

buy_at and sell_at are orders waiting at a price: they fill at that price when it is
touched, or at the open if the bar opens past it. If one bar touches both, the
strategy is assumed to buy first and then sell, which is the worse outcome.

stop_at is a stop price read at the close that gives the signal and then kept for the whole
trade, long or short. If the trade would open beyond it, there is no trade. target_r takes
profit at that many times the distance from entry to stop_at.
"""
import itertools
import math
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from .rules import RuleError, evaluate, level, peeks_ahead

RULES = ("buy", "sell", "short", "cover")
LEVELS = ("buy_at", "sell_at", "stop_at")
RISK = ("position_pct", "stop_loss_pct", "take_profit_pct", "trailing_stop_pct", "max_hold_bars", "target_r")
MAX_COMBOS = 500
FEW = "Only {} completed trades. Under about 30, luck can easily explain the result."


@dataclass
class Settings:
    cash: float = 10_000
    position_pct: float = 100      # share of the account put into each trade
    commission_pct: float = 0.0    # per side, percent of trade value
    commission_flat: float = 0.0   # per side, in dollars
    slippage_pct: float = 0.05     # per side, how much worse than the quoted price you fill
    stop_loss_pct: float = 0
    take_profit_pct: float = 0
    trailing_stop_pct: float = 0
    max_hold_bars: int = 0
    target_r: float = 0            # needs stop_at: 2 means a target twice as far as the stop


def simulate(d, signals, s, start=0, end=None):
    """Trade d[start:end]. Returns (equity series, list of trades)."""
    end = len(d) if end is None else end
    # Plain lists are much quicker than arrays to read one value at a time.
    o, h, l, c = (d[k].to_numpy(float)[:end].tolist() for k in ("open", "high", "low", "close"))
    flags = [np.asarray(signals[k], bool)[:end] for k in RULES]
    buy_at, sell_at, stop_at = (None if signals.get(k) is None else np.asarray(signals[k], float)[:end].tolist() for k in LEVELS)
    b_, s_, sh_, c_ = flags
    entries = np.flatnonzero((b_ & ~s_ & ~sh_) | (sh_ & ~c_ & ~b_)) + 1     # bars whose open may start a trade
    buy, sell, short, cover = (f.tolist() for f in flags)
    slip, comm = s.slippage_pct / 100, s.commission_pct / 100
    cash, pos = float(s.cash), 0.0
    equity, trades, t = np.empty(end - start), [], None

    def close_trade(i, price, reason):
        nonlocal cash, pos, t
        fill = price * (1 - slip if pos > 0 else 1 + slip)
        cash += pos * fill - abs(pos) * fill * comm - s.commission_flat
        t.update(exit_i=i, exit=fill, reason=reason, pnl=cash - t["cash_before"])
        trades.append(t)
        pos, t = 0.0, None

    def open_trade(i, side, price):
        nonlocal cash, pos, t
        limit = stop_at[i - 1] if stop_at is not None else None
        if limit is not None and not side * (price - limit) > 0:       # also when there is no stop price yet
            return
        budget = cash * s.position_pct / 100 - s.commission_flat
        if budget <= 0:
            return
        fill = price * (1 + side * slip)
        shares = budget / (fill * (1 + comm))
        t = dict(side=side, entry_i=i, entry=fill, shares=shares, cash_before=cash, best=fill)
        if limit is not None:
            t["stop_price"] = limit
            if s.target_r:
                t["target_price"] = fill + s.target_r * (fill - limit)
        pos = side * shares
        cash -= pos * fill + shares * fill * comm + s.commission_flat

    i = start - 1
    while (i := i + 1) < end:
        if not pos and buy_at is None:          # nothing can happen before the next entry signal
            k = np.searchsorted(entries, i)
            j = min(int(entries[k]), end) if k < len(entries) else end
            if j > i:
                equity[i - start:j - start] = cash
                i = j
                if i == end:
                    break
        during = None       # price of an entry made during this bar rather than at its open
        # 1. At the open: act on the previous bar's signals.
        if i > 0:
            p = i - 1
            if pos > 0 and (sell[p] or short[p]):
                close_trade(i, o[i], "rule")
            elif pos < 0 and (cover[p] or buy[p]):
                close_trade(i, o[i], "rule")
            elif pos and s.max_hold_bars and i - t["entry_i"] >= s.max_hold_bars:
                close_trade(i, o[i], "max hold")
            if not pos:
                go_long = buy[p] and not sell[p] and not short[p]
                go_short = short[p] and not cover[p] and not buy[p]
                if go_long or go_short:
                    open_trade(i, 1 if go_long else -1, o[i])
            if not pos and buy_at is not None and h[i] >= buy_at[i] and not sell[p]:
                if o[i] < buy_at[i]:
                    during = buy_at[i]
                open_trade(i, 1, max(o[i], buy_at[i]))
        # 2. During the bar: stops and targets. Working in "side" terms covers longs and shorts.
        if pos:
            side, e = t["side"], t["entry"]
            stops = []
            if s.stop_loss_pct:
                stops.append((e * (1 - side * s.stop_loss_pct / 100), "stop loss"))
            if "stop_price" in t:
                stops.append((t["stop_price"], "stop loss"))
            if s.trailing_stop_pct:
                stops.append((t["best"] * (1 - side * s.trailing_stop_pct / 100), "trailing stop"))
            if side > 0 and sell_at is not None and not math.isnan(sell_at[i]):
                stops.append((sell_at[i], "sell price"))
            stop, why = max(stops, key=lambda v: side * v[0]) if stops else (None, "")
            target = e * (1 + side * s.take_profit_pct / 100) if s.take_profit_pct else None
            if "target_price" in t:
                target = t["target_price"] if target is None else side * min(side * target, side * t["target_price"])
            worst, best = (l[i], h[i]) if side > 0 else (h[i], l[i])
            if during is None and stop is not None and side * o[i] <= side * stop:
                close_trade(i, o[i], why)
            elif during is None and target is not None and side * o[i] >= side * target:
                close_trade(i, o[i], "target")
            elif stop is not None and side * worst <= side * stop:
                close_trade(i, stop if during is None else min(stop, during), why)
            elif target is not None and side * best >= side * target:
                close_trade(i, target, "target")
            else:
                t["best"] = max(t["best"], best) if side > 0 else min(t["best"], best)
        # 3. At the close: value the account.
        equity[i - start] = cash + pos * c[i]
        if pos and equity[i - start] <= 0:      # a short can lose more than the account
            close_trade(i, c[i], "wiped out")
            equity[i - start] = cash

    if t:
        t.update(exit_i=None, exit=c[end - 1], reason="still open", pnl=equity[-1] - t["cash_before"])
        trades.append(t)
    return pd.Series(equity, index=d.index[start:end]), trades


def metrics(equity, trades, cash):
    n = len(equity)
    years = max((equity.index[-1] - equity.index[0]).days / 365.25, 1 / 365.25)
    r = equity.pct_change(fill_method=None)
    r.iloc[0] = equity.iloc[0] / cash - 1
    total = equity.iloc[-1] / cash
    peak = equity.cummax().clip(lower=cash)
    closed = [t for t in trades if t["exit_i"] is not None]
    wins = [t["pnl"] for t in closed if t["pnl"] > 0]
    losses = [t["pnl"] for t in closed if t["pnl"] <= 0]
    # Exits at the open don't hold that bar; exits during the bar do.
    held = sum((t["start_i"] + n if t["exit_i"] is None
                else t["exit_i"] + (t["reason"] not in ("rule", "max hold"))) - t["entry_i"] for t in trades)
    sd = r.std()
    return {
        "final": float(equity.iloc[-1]),
        "return": 100 * (total - 1),
        "cagr": 100 * (total ** (1 / years) - 1) if total > 0 and years >= 1 else None,
        "drawdown": 100 * float((equity / peak - 1).min()),
        "sharpe": float(r.mean() / sd * math.sqrt(n / years)) if sd > 1e-12 else None,
        "trades": len(closed),
        "win_rate": 100 * len(wins) / len(closed) if closed else None,
        "profit_factor": sum(wins) / -sum(losses) if losses and sum(losses) < 0 else None,
        "exposure": 100 * held / n,
    }


def run_window(d, signals, s, start, end):
    equity, trades = simulate(d, signals, s, start, end)
    for t in trades:
        t["start_i"] = start
    return equity, trades, metrics(equity, trades, s.cash)


def _combos(params):
    lists = {k: v if isinstance(v, list) else [v] for k, v in params.items()}
    count = math.prod(len(v) for v in lists.values())
    if count > MAX_COMBOS:
        raise RuleError(f"{count} parameter combinations is too many (limit {MAX_COMBOS})")
    return [dict(zip(lists, combo)) for combo in itertools.product(*lists.values())]


def run_strategy(d, strat, s, start, symbol, train_pct=70):
    """Backtest one strategy. If params contain lists, pick values on the first
    part of the period and check them on the part they never saw."""
    if strat.get("parts"):
        return _run_parts(d, strat, s, start, symbol)

    def signals(params):
        return {**{k: evaluate(strat.get(k), d, params, symbol) for k in RULES},
                **{k: level(strat.get(k), d, params, symbol, k == "stop_at") for k in LEVELS}}

    combos = _combos(strat.get("params", {}))
    end, tuning, params = len(d), None, combos[0]
    if len(combos) > 1:
        split = start + int((end - start) * train_pct / 100)
        rows = []
        for p in combos:
            sig = signals(p)
            train = run_window(d, sig, s, start, split)[2]
            test = run_window(d, sig, s, split, end)[2]
            rows.append({"params": p, "train": train, "test": test})
        # Ranked on the tuning period only. Combinations with under 5 trades go last.
        rows.sort(key=lambda r: (r["train"]["trades"] >= 5,
                                 r["train"]["sharpe"] if r["train"]["sharpe"] is not None else -99), reverse=True)
        params = rows[0]["params"]
        tuning = {"split": split, "tested": len(rows), "rows": rows[:10]}
        hold = {**{k: np.zeros(end, bool) for k in RULES}, "buy": np.ones(end, bool)}
        tuning["hold_test"] = run_window(d, hold, buy_hold_settings(s), split, end)[2]

    sig = signals(params)
    equity, trades, m = run_window(d, sig, s, start, end)
    warnings = []
    for k in RULES:
        if strat.get(k) and peeks_ahead(strat[k], d, params, symbol, sig[k]):
            warnings.append(f"The {k} rule uses future prices, so these results are not real. "
                            "Check any indicator you wrote yourself.")
    if m["trades"] < 30:
        warnings.append(FEW.format(m["trades"]))
    last = {k: bool(sig[k].iloc[-1]) for k in RULES}
    held = trades[-1]["side"] if trades and trades[-1]["exit_i"] is None else 0
    return dict(name=strat["name"], params=params, equity=equity, trades=trades, metrics=m,
                tuning=tuning, warnings=warnings, status=_status(held, last))


def _run_parts(d, strat, s, start, symbol):
    """Several strategies side by side, each trading its own equal share of the account."""
    parts = strat["parts"]
    share = replace(s, cash=s.cash / len(parts))
    runs = [run_strategy(d, p, replace(share, **{k: p[k] for k in RISK if k in p}), start, symbol) for p in parts]
    equity = sum(r["equity"] for r in runs)
    trades = sorted(({**t, "part": r["name"]} for r in runs for t in r["trades"]), key=lambda t: t["entry_i"])
    m = metrics(equity, trades, s.cash)
    m["exposure"] /= len(parts)         # share of the money at work, not of the time
    warnings = [w for r in runs for w in r["warnings"] if "future prices" in w]
    if m["trades"] < 30:
        warnings.append(FEW.format(m["trades"]))
    status = "; ".join(f"{r['name']}: {r['status'][0].lower() + r['status'][1:]}" for r in runs)
    return dict(name=strat["name"], params={}, equity=equity, trades=trades, metrics=m, tuning=None,
                warnings=warnings, status=status)


def buy_hold_settings(s):
    return Settings(cash=s.cash, commission_pct=s.commission_pct, commission_flat=s.commission_flat,
                    slippage_pct=s.slippage_pct)


def buy_and_hold(d, s, start):
    n = len(d)
    sig = {**{k: np.zeros(n, bool) for k in RULES}, "buy": np.ones(n, bool)}
    equity, trades, m = run_window(d, sig, buy_hold_settings(s), start, n)
    return dict(name="Buy and hold", params={}, equity=equity, trades=trades, metrics=m,
                tuning=None, warnings=[], status="")


def _status(held, last):
    now = {1: "Holding long", -1: "Holding short", 0: "In cash"}[held]
    if held > 0 and (last["sell"] or last["short"]) or held < 0 and (last["cover"] or last["buy"]):
        return now + "; exit rule is true on the last bar"
    if not held and last["buy"] and not last["sell"] and not last["short"]:
        return now + "; buy rule is true on the last bar"
    if not held and last["short"] and not last["cover"] and not last["buy"]:
        return now + "; short rule is true on the last bar"
    return now
