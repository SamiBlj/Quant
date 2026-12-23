"""Builds the HTML report, CSV files and terminal summary."""
import json
import math
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .indicators import adx, atr, rsi, sma

MAX_POINTS = 4000
VIEWS = [Path(__file__).with_name(f"{k}_view.html") for k in ("flow", "live", "patterns", "paper")]
TEMPLATE = Path(__file__).with_name("report_template.html")


def _num(v, digits=4):
    return None if v is None or pd.isna(v) else round(float(v), digits)


def snapshot(d):
    """Where the stock stands on the last bar."""
    c, last = d.close, d.close.iloc[-1]

    def since(days):
        cutoff = d.index[-1] - pd.Timedelta(days=days)
        past = c[c.index <= cutoff]
        return _num(100 * (last / past.iloc[-1] - 1), 1) if len(past) else None

    year = d[d.index > d.index[-1] - pd.Timedelta(days=365)]
    pct = lambda v: _num(100 * (last / v - 1), 1)
    return {
        "Last close": _num(last, 2),
        "1 month %": since(30), "6 months %": since(182), "1 year %": since(365),
        "vs 50-bar average %": pct(sma(c, 50).iloc[-1]), "vs 200-bar average %": pct(sma(c, 200).iloc[-1]),
        "vs 1-year high %": pct(year.high.max()),
        "RSI (14)": _num(rsi(c, 14).iloc[-1], 1), "ADX (14)": _num(adx(d, 14).iloc[-1], 1),
        "Typical daily range (ATR) %" if _daily(d) else "Typical bar range (ATR) %": _num(100 * atr(d, 14).iloc[-1] / last, 1),
    }


def _daily(d):
    return pd.Series(d.index).diff().median() == pd.Timedelta(days=1)


def _dates(index):
    fmt = "%Y-%m-%d" if (index == index.normalize()).all() else "%Y-%m-%d %H:%M"
    return list(index.strftime(fmt))


def _trade_rows(names, trades, start, step):
    return [{
        "side": "Long" if t["side"] > 0 else "Short",
        "a": (t["entry_i"] - start) // step, "b": None if t["exit_i"] is None else (t["exit_i"] - start) // step,
        "entry_date": names[t["entry_i"]], "entry": _num(t["entry"]),
        "exit_date": names[t["exit_i"]] if t["exit_i"] is not None else None, "exit": _num(t["exit"]),
        "shares": _num(t["shares"]), "pnl": _num(t["pnl"], 2),
        "pct": _num(100 * t["pnl"] / (t["shares"] * t["entry"]), 2), "reason": t["reason"] + (f" ({t['part']})" if t.get("part") else ""),
    } for t in trades]


def _clean(v, digits=4):
    """Round numbers and turn NaN into null, all the way down."""
    if isinstance(v, dict):
        return {k: _clean(x, digits) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x, digits) for x in v]
    if isinstance(v, (bool, str)) or v is None:
        return v
    if isinstance(v, (int, np.integer)):
        return int(v)
    return _num(v, digits)


def payload(results, settings_text, latest=0):
    """Everything the page needs, as plain JSON-ready data. `latest` lists only that many
    trades per strategy; the numbers always use all of them."""
    out = {"settings": settings_text, "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "tickers": []}
    for ticker, d, start, runs, hold, cases in results:
        # Long intraday runs are thinned for drawing; every number is worked out on all bars.
        step = math.ceil((len(d) - start) / MAX_POINTS)
        view, names = d.iloc[start::step], _dates(d.index)
        entry = {"ticker": ticker, "dates": _dates(view.index), "close": [_num(v) for v in view.close],
                 "snapshot": snapshot(d), "cases": _clean({**cases, "split": cases["split"] // step}), "runs": []}
        for r in [*runs, hold]:
            tuning = r["tuning"] and {**r["tuning"], "split": (r["tuning"]["split"] - start) // step}
            entry["runs"].append({
                "name": r["name"], "style": r.get("style", ""), "params": r["params"], "metrics": _clean(r["metrics"]),
                "equity": [_num(v, 2) for v in r["equity"].iloc[::step]], "trades": _trade_rows(names, r["trades"][-latest:], start, step),
                "tuning": _clean(tuning), "warnings": r["warnings"], "status": r["status"], "rules": r.get("rules", {})})
        out["tickers"].append(entry)
    return out


def page(data=None, app=None):
    """The HTML page. `app` is only given when served by app.py."""
    def js(v):
        return json.dumps(v, allow_nan=False).replace("<", "\\u003c")
    html = TEMPLATE.read_text(encoding="utf-8")
    views = [f.read_text(encoding="utf-8").split("<script>", 1) for f in VIEWS] if app else []
    code = "".join("<script>" + v[1] for v in views) + ("<script>startPages()</script>" if app else "")
    html = html.replace("<!--FLOWHTML-->", "".join(v[0] for v in views)).replace("<!--FLOWJS-->", code)
    return html.replace("/*DATA*/null", js(data)).replace("/*APP*/null", js(app))


def save(results, settings_text, out_dir):
    """Write report.html, trades.csv and equity.csv to a new folder."""
    content = payload(results, settings_text)
    trades, equity = [], []
    for entry, (ticker, _, _, runs, hold, _) in zip(content["tickers"], results):
        for shown, r in zip(entry["runs"], [*runs, hold]):
            trades += [{"ticker": ticker, "strategy": r["name"], **row} for row in shown["trades"]]
            equity.append(r["equity"].rename("equity").rename_axis("date").reset_index()
                          .assign(ticker=ticker, strategy=r["name"]))
    names = "-".join(re.sub(r"[^\w.-]+", "_", Path(r[0]).stem if r[0].lower().endswith(".csv") else r[0]) for r in results[:4])
    folder = Path(out_dir) / f"{re.sub(r'[: ]', '-', content['created'])}_{names}"
    folder.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(trades).to_csv(folder / "trades.csv", index=False)
    pd.concat(equity).to_csv(folder / "equity.csv", index=False)
    file = folder / "report.html"
    file.write_text(page(content), encoding="utf-8")
    return file


def print_summary(ticker, d, start, runs, hold, cases):
    f = lambda v, spec=".1f", unit="": "-" if v is None else format(v, spec) + unit
    print(f"\n{ticker}   {_dates(d.index[[start]])[0]} to {_dates(d.index[[-1]])[0]}")
    print(f"  {'Strategy':<30}{'Return':>10}{'Per year':>10}{'Worst drop':>12}{'Sharpe':>8}{'Trades':>8}{'Win rate':>10}")
    for r in [*runs, hold]:
        m = r["metrics"]
        print(f"  {r['name'][:29]:<30}{f(m['return'], ',.1f', '%'):>10}{f(m['cagr'], '.1f', '%'):>10}"
              f"{f(m['drawdown'], '.1f', '%'):>12}{f(m['sharpe'], '.2f'):>8}{m['trades']:>8}{f(m['win_rate'], '.0f', '%'):>10}")
    for r in runs:
        if r["tuning"]:
            best, h = r["tuning"]["rows"][0], r["tuning"]["hold_test"]
            print(f"  * {r['name']}: best of {r['tuning']['tested']} settings was {r['params']}. On the later, unseen data it "
                  f"returned {best['test']['return']:.1f}% (buy and hold: {h['return']:.1f}%).")
        for w in r["warnings"]:
            print(f"  ! {r['name']}: {w}")
    print(f"\n  Best in each market condition (picked before {_dates(d.index[[start + cases['split']]])[0]}, checked after):")
    for c in cases["rows"]:
        now = " (now)" if c["now"] else ""
        best = runs[c["best"]]["name"] if c["best"] is not None else "-"
        print(f"    {c['name'] + now:<18}{best[:29]:<30}{c['verdict']}")
