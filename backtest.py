"""Run backtests from the terminal:  uv run backtest.py   (for the app: uv run app.py)

Everything is set in config.toml. Add --library to include the ready-made strategies. For a quick one-off test:
  uv run backtest.py --ticker TSLA --buy "rsi(14) < 30" --sell "rsi(14) > 60"
"""
import argparse
import dataclasses
import multiprocessing
import os
import re
import sys
import tomllib
import webbrowser
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

import my_indicators  # noqa: F401  (registers your own indicators)
from backtester import conditions, data, engine, report
from backtester.indicators import INDICATORS
from backtester.indicators_flow import FLOW
from backtester.library import LIBRARY
from backtester.rules import RuleError

GENERAL = {"tickers": [], "start": "2015-01-01", "end": "", "interval": "1d", "train_pct": 70}
RISK = set(engine.RISK)
MAX_COST = 10            # highest slippage or commission allowed, percent per side
BIG = 3_000_000          # bars times strategies; above this, use several processor cores
INTERVALS = ("1m", "5m", "15m", "30m", "1h", "1d", "1wk", "1mo")


class ConfigError(Exception):
    pass


def check_keys(given, allowed, where):
    unknown = set(given) - set(allowed)
    if unknown:
        raise ConfigError(f"{where}: unknown setting {', '.join(sorted(unknown))}. Allowed: {', '.join(sorted(allowed))}")


def make_settings(values, where):
    s = engine.Settings(**values)
    for k, v in dataclasses.asdict(s).items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            raise ConfigError(f"{where}: {k} must be a number of 0 or more")
    if not 0 < s.position_pct <= 100:
        raise ConfigError(f"{where}: position_pct must be between 0 and 100")
    if s.cash <= 0 or s.stop_loss_pct >= 100 or s.trailing_stop_pct >= 100:
        raise ConfigError(f"{where}: cash must be above 0, and stops below 100")
    for k, name in (("slippage_pct", "Slippage"), ("commission_pct", "Commission")):
        if getattr(s, k) > MAX_COST:
            raise ConfigError(f"{where}: {name} is set to {getattr(s, k):g}% per side. That is a cost you pay on every "
                              f"trade, so it can't be above {MAX_COST}%. A typical value is 0.05. "
                              "How much you put into each trade is a separate setting, % of balance per trade.")
    return s


def check(general, base, strategies):
    """Validate settings and strategies from config.toml or the app. Returns clean copies."""
    general, strategies = dict(general), [dict(st) for st in strategies]
    if not general["tickers"] or not strategies:
        raise ConfigError("Add at least one ticker and one strategy")
    if general["interval"] not in INTERVALS:
        raise ConfigError(f"interval must be one of {', '.join(INTERVALS)}")
    if not 10 <= general["train_pct"] <= 90:
        raise ConfigError("train_pct must be between 10 and 90")
    for k in ("start", "end"):
        try:
            general[k] = pd.Timestamp(general[k]).strftime("%Y-%m-%d") if general[k] else ""
        except ValueError:
            raise ConfigError(f"{k} must be a date like 2020-01-31")
    if not general["start"]:
        raise ConfigError("start needs a date like 2015-01-01")

    names = set()
    for i, st in enumerate(strategies, 1):
        st.setdefault("name", f"Strategy {i}")
        where = f"strategy '{st['name']}'"
        check_keys(st, {"name", "style", "about", "parts", "params", *engine.RULES, *engine.LEVELS, *RISK}, where)
        if st["name"] in names:
            raise ConfigError(f"Two strategies are called '{st['name']}'")
        names.add(st["name"])
        if st.get("parts"):
            # Checks each part too; their own limits are applied when they run.
            check(general, base, st["parts"])
        elif not (st.get("buy") or st.get("short") or st.get("buy_at")):
            raise ConfigError(f"{where} needs a buy rule, a buy_at price or a short rule")
        if st.get("short") and (st.get("buy_at") or st.get("sell_at")):
            raise ConfigError(f"{where}: buy_at and sell_at can't be combined with short")
        if st.get("target_r") and not st.get("stop_at"):
            raise ConfigError(f"{where}: target_r is a multiple of the distance to stop_at, so set stop_at too")
        risk = {k: v for k, v in st.items() if k in RISK}
        st["settings"] = make_settings({**base, **risk}, where)
    return general, strategies


def load_config(args):
    try:
        cfg = tomllib.loads(Path(args.config).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{args.config} not found")
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{args.config} has a typo: {e}")
    check_keys(cfg, {"settings", "data", "strategy"}, args.config)
    raw = cfg.get("settings", {})
    account = {f.name for f in dataclasses.fields(engine.Settings)}
    check_keys(raw, account | set(GENERAL), "[settings]")
    general = {**GENERAL, **{k: v for k, v in raw.items() if k in GENERAL}}
    base = {k: v for k, v in raw.items() if k in account}

    for name in ("start", "end", "interval"):
        if getattr(args, name):
            general[name] = getattr(args, name)
    if args.ticker:
        general["tickers"] = args.ticker.replace(",", " ").split()
    strategies = cfg.get("strategy", [])
    if args.buy or args.short:
        strategies = [{"name": "Quick test", **{k: getattr(args, k) for k in engine.RULES if getattr(args, k)}}]
    if args.library:
        mine = {st.get("name") for st in strategies}
        strategies = strategies + [st for st in LIBRARY if st["name"] not in mine]
    general, strategies = check(general, base, strategies)
    for src in cfg.get("data", []):
        check_keys(src, {"file", "date_column", "ticker", "delay_days"}, "[[data]]")
        if "file" not in src:
            raise ConfigError("[[data]] needs a file")
        if src.get("delay_days", 1) < 0:
            raise ConfigError("delay_days can't be negative: that would use future data")
    return general, make_settings(base, "[settings]"), strategies, cfg.get("data", [])


def uses_flow(strategy):
    text = " ".join(str(strategy.get(k) or "") for k in (*engine.RULES, *engine.LEVELS)).lower()
    return strategy.get("style") == "Scalping (crypto)" or any(re.search(rf"\b{name}\s*\(", text) for name in FLOW)


def _worker(*shared):
    _worker.shared = shared


def _run_one(st):
    d, start, train_pct = _worker.shared
    return engine.run_strategy(d, st, st["settings"], start, None, train_pct)


def _uses_symbol(st):
    return any("symbol" in str(p.get(k) or "").lower() for p in [st, *st.get("parts", [])] for k in (*engine.RULES, *engine.LEVELS))


def run_strategies(d, strategies, start, symbol, train_pct):
    """Results in the order given. Long runs are shared between processor cores."""
    here = lambda st: engine.run_strategy(d, st, st["settings"], start, symbol, train_pct)  # noqa: E731
    # Rules that load another symbol stay here, so two processes never download the same file.
    away = [st for st in strategies if not _uses_symbol(st)]
    cores = min(4, (os.cpu_count() or 2) // 2, len(away))
    if len(d) * len(away) < BIG or cores < 2:
        return [here(st) for st in strategies]
    with ProcessPoolExecutor(cores, multiprocessing.get_context("spawn"), _worker, (d, start, train_pct)) as pool:
        jobs = {id(st): pool.submit(_run_one, st) for st in away}
        return [jobs[id(st)].result() if id(st) in jobs else here(st) for st in strategies]


def run_all(general, base, strategies, sources):
    """Test every strategy on every ticker. Returns (results, errors, notes)."""
    notes = []
    symbol = data.symbol_loader(general["start"], general["end"], general["interval"])
    results, errors = [], []
    for typed in general["tickers"]:
        ticker, note = data.resolve(typed, general["interval"])
        notes += [note] if note else []
        if any(ticker == r[0] for r in results):
            continue
        try:
            begin, note = data.limit_start(general["start"], general["interval"], ticker, len(strategies))
            notes += [note] if note and note not in notes else []
            d = data.load_prices(ticker, begin, general["end"], general["interval"])
            d = data.add_extra(d, ticker, sources)
            warning = data.price_warning(ticker, general["interval"])
            notes += [f"{ticker}: {warning}"] if warning else []
            if not d["volume"].sum() > 0:
                notes.append(f"{ticker}: there is no volume data, so volume strategies (including SVP HD) make no trades.")
            start = int(d.index.searchsorted(pd.Timestamp(begin)))
            late = d.index[start] - pd.Timestamp(begin)
            if late > pd.Timedelta(days=30):
                notes.append(f"{ticker}: the first usable price is from {d.index[start]:%Y-%m-%d}, so the test starts there.")
            split = start + int((len(d) - start) * general["train_pct"] / 100)
            runs, shown = [], (*engine.RULES, *engine.LEVELS, *engine.RISK)
            has_flow = "buy_volume" in d or "delta" in d
            skipped = [st["name"] for st in strategies if not has_flow and uses_flow(st)]
            usable = [st for st in strategies if st["name"] not in skipped]
            for st, r in zip(usable, run_strategies(d, usable, start, symbol, general["train_pct"])):
                r["rules"] = {p["name"]: "; ".join(f"{k.replace('_', ' ')}: {p[k]}" for k in shown if p.get(k))
                              for p in st["parts"]} if st.get("parts") else {k: v for k, v in st.items() if k in (*engine.RULES, *engine.LEVELS, *RISK) and v}
                r["style"] = st.get("style", "Your strategies")
                runs.append(r)
            if skipped:
                notes.append(f"{ticker}: skipped {', '.join(skipped)} (no order flow data; try BTCUSD).")
            if not runs:
                continue
            hold = engine.buy_and_hold(d, base, start)
            cases = conditions.analyze(d, start, split, runs, hold, base.cash)
            results.append((ticker, d, start, runs, hold, cases))
        except (data.DataError, RuleError) as e:
            errors.append(f"{typed}: {e}")
    return results, errors, notes


def describe(general, base):
    return (f"${base.cash:,.0f} start, {base.slippage_pct:g}% slippage and {base.commission_pct:g}% + "
            f"${base.commission_flat:g} commission per side, {general['interval']} bars")


def main():
    ap = argparse.ArgumentParser(description="Backtest indicator strategies. Settings live in config.toml.")
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--ticker", help="override tickers, e.g. AAPL or 'AAPL MSFT'")
    for rule in engine.RULES:
        ap.add_argument(f"--{rule}", help=f"{rule} rule for a quick test")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--interval", choices=INTERVALS)
    ap.add_argument("--no-open", action="store_true", help="don't open the report in the browser")
    ap.add_argument("--library", action="store_true", help="also test the ready-made strategies")
    ap.add_argument("--list", action="store_true", help="list every indicator")
    args = ap.parse_args()

    if args.list:
        for name, fn in sorted(INDICATORS.items()):
            print(f"  {name:<20}{(fn.__doc__ or '').strip().splitlines()[0] if fn.__doc__ else ''}")
        return 0

    try:
        general, base, strategies, sources = load_config(args)
    except ConfigError as e:
        print(f"Config problem: {e}")
        return 1

    results, errors, notes = run_all(general, base, strategies, sources)
    for n in notes:
        print(n)
    for r in results:
        report.print_summary(*r)
    for e in errors:
        print(f"\n{e}")
    if not results:
        return 1
    page = report.save(results, describe(general, base), "reports")
    print(f"\nReport: {page}")
    if not args.no_open:
        webbrowser.open(page.resolve().as_uri())
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
