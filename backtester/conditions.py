"""Which strategy worked in which market condition?

Every bar is labelled using only what was known at the previous close, so the
label could have been used to choose a strategy at the time. For each condition
the best strategy is picked on the earlier part of the period and then checked
on the later part. With many strategies competing, something always looks good
in the past; the later part shows whether that carried on.
"""
import math

import numpy as np

CONDITIONS = {
    "Uptrend": "Close and 50-bar average are both above the 200-bar average",
    "Downtrend": "Close and 50-bar average are both below the 200-bar average",
    "Mixed": "The close and the 50-bar average disagree: often a turn or a sideways market",
    "Calm": "20-bar volatility is below its own median for the past year",
    "Volatile": "20-bar volatility is above its own median for the past year",
}
MIN_BARS, MIN_TRADES, MIN_LATER_TRADES = 60, 5, 3


def label(d):
    """Boolean column per condition, describing the state at each close."""
    c, ma50, ma200 = d.close, d.close.rolling(50).mean(), d.close.rolling(200).mean()
    vol = np.log(c / c.shift()).rolling(20).std()
    typical = vol.rolling(252, min_periods=100).median()
    known, vol_known = ma200.notna(), typical.notna()
    up, down = (c > ma200) & (ma50 > ma200), (c < ma200) & (ma50 < ma200)
    return {"Uptrend": up, "Downtrend": down, "Mixed": known & ~up & ~down,
            "Calm": vol_known & (vol <= typical), "Volatile": vol_known & (vol > typical)}


def _bar_returns(run, cash):
    e = run["equity"].to_numpy()
    return e / np.r_[cash, e[:-1]] - 1


def _active(trades, mask, start):
    """How many trades were open during at least one bar of the mask."""
    n = 0
    for t in trades:
        a = t["entry_i"] - start
        b = len(mask) if t["exit_i"] is None else t["exit_i"] - start + 1
        n += bool(mask[a:b].any())
    return n


def _stats(r, trades, mask, start, per_year):
    x = r[mask]
    if not len(x):
        return None
    sd = x.std()
    return {"pace": 100 * x.mean() * per_year, "trades": _active(trades, mask, start),
            "sharpe": x.mean() / sd * math.sqrt(per_year) if sd > 1e-12 else None}


def analyze(d, start, split, runs, hold, cash):
    """split: index in d where the later part begins."""
    n, cut = len(d) - start, split - start
    years = max((d.index[-1] - d.index[start]).days / 365.25, 1 / 365.25)
    per_year = n / years
    state = label(d)
    labels = {k: v.shift(fill_value=False).to_numpy(bool)[start:] for k, v in state.items()}
    returns = [_bar_returns(r, cash) for r in runs]
    hold_r = _bar_returns(hold, cash)
    early, late = np.arange(n) < cut, np.arange(n) >= cut
    rows = []
    for name, mask in labels.items():
        def stats(r, run, part):
            return _stats(r, run["trades"], mask & part, start, per_year)
        row = {"name": name, "about": CONDITIONS[name], "share": 100 * mask.mean(),
               "now": bool(state[name].iloc[-1]), "best": None,
               "all": [_stats(r, run["trades"], mask, start, per_year) for r, run in zip(returns, runs)],
               "hold_all": _stats(hold_r, hold["trades"], mask, start, per_year),
               "hold_early": stats(hold_r, hold, early), "hold_late": stats(hold_r, hold, late)}
        early_n, late_n = (mask & early).sum(), (mask & late).sum()
        ranked = []
        if early_n >= MIN_BARS:
            for i, (r, run) in enumerate(zip(returns, runs)):
                s = stats(r, run, early)
                if s["trades"] >= MIN_TRADES and s["sharpe"] is not None:
                    ranked.append((s["sharpe"], i, s))
        if not ranked:
            row["verdict"] = "Not enough history in this condition"
        else:
            _, i, s = max(ranked)
            if s["pace"] <= 0:
                row["verdict"] = "No strategy made money here; cash did better"
            else:
                after = stats(returns[i], runs[i], late)
                row.update(best=i, early=s, late=after)
                if late_n < MIN_BARS or after["trades"] < MIN_LATER_TRADES:
                    row["verdict"] = "Too little later data to check"
                elif after["pace"] <= 0:
                    row["verdict"] = "Did not hold up: lost money later"
                elif after["pace"] > row["hold_late"]["pace"]:
                    row["verdict"] = "Held up: beat holding later too"
                else:
                    row["verdict"] = "Made money later, but less than holding"
        rows.append(row)
    return {"split": cut, "rows": rows}
