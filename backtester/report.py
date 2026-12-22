"""Builds the HTML report, CSV files and terminal summary."""
import json
import re
from pathlib import Path

import pandas as pd

from .indicators import adx, atr, rsi, sma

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


def _trade_rows(d, trades):
    names = _dates(d.index)
    return [{
        "side": "Long" if t["side"] > 0 else "Short",
        "entry_date": names[t["entry_i"]], "entry": _num(t["entry"]),
        "exit_date": names[t["exit_i"]] if t["exit_i"] is not None else None, "exit": _num(t["exit"]),
        "shares": _num(t["shares"]), "pnl": _num(t["pnl"], 2),
        "pct": _num(100 * t["pnl"] / (t["shares"] * t["entry"]), 2), "reason": t["reason"],
    } for t in trades]


def build(results, settings_text, out_dir, stamp):
    """results: list of (ticker, price table, start index, [strategy results], buy-and-hold result)"""
    payload = {"settings": settings_text, "created": stamp, "tickers": []}
    trades_out, equity_out = [], []
    for ticker, d, start, runs, hold in results:
        view = d.iloc[start:]
        entry = {"ticker": ticker, "dates": _dates(view.index), "close": [_num(v) for v in view.close],
                 "snapshot": snapshot(d), "runs": []}
        for r in [*runs, hold]:
            rows = _trade_rows(d, r["trades"])
            tuning = r["tuning"] and {**r["tuning"], "split": r["tuning"]["split"] - start}
            entry["runs"].append({
                "name": r["name"], "params": r["params"], "metrics": {k: _num(v) for k, v in r["metrics"].items()},
                "equity": [_num(v, 2) for v in r["equity"]], "trades": rows, "tuning": tuning,
                "warnings": r["warnings"], "status": r["status"], "rules": r.get("rules", {})})
            trades_out += [{"ticker": ticker, "strategy": r["name"], **row} for row in rows]
            equity_out.append(r["equity"].rename("equity").rename_axis("date").reset_index()
                              .assign(ticker=ticker, strategy=r["name"]))
        payload["tickers"].append(entry)

    names = "-".join(re.sub(r"[^\w.-]+", "_", Path(r[0]).stem if r[0].lower().endswith(".csv") else r[0]) for r in results[:4])
    folder = Path(out_dir) / f"{re.sub(r'[: ]', '-', stamp)}_{names}"
    folder.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(trades_out).to_csv(folder / "trades.csv", index=False)
    pd.concat(equity_out).to_csv(folder / "equity.csv", index=False)
    blob = json.dumps(payload, default=float).replace("<", "\\u003c")
    page = folder / "report.html"
    page.write_text(TEMPLATE.read_text(encoding="utf-8").replace("/*DATA*/null", blob), encoding="utf-8")
    return page


def print_summary(ticker, d, start, runs, hold):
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
