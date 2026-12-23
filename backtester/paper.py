"""Paper trading: strategies trade live prices with pretend money. No order is ever sent anywhere.

Each test keeps the bars it has seen and runs them through the same simulation as the
backtests, with the bar still being formed at the end. A rule is therefore checked when a
bar closes and fills at the next bar's open, and stops fill as soon as the price touches them.
Finished bars are saved and never changed, so a trade that has happened stays as it was.
"""
import json
import math
import re
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pandas as pd

from . import binance, data, engine
from .rules import evaluate, level, peeks_ahead

INTERVALS = ("1m", "5m", "15m", "30m", "1h", "1d")
MAX_RUNNING = 6
# Days of history loaded before a test starts, so long indicators are ready from the first bar.
WARMUP = {"binance": {"1m": 31, "5m": 31, "15m": 31, "30m": 31, "1h": 60, "1d": 800},
          "yahoo": {"1m": 6, "5m": 58, "15m": 58, "30m": 58, "1h": 180, "1d": 800}}
EVERY = {"binance": 3, "yahoo": 15}     # seconds between price checks while the page is open
EVERY_UNWATCHED = 20
POINTS = 1500               # most points drawn per chart
CANDLES = 240               # bars sent for the live chart
SHOWN = 300                 # most trades listed


def find_market(typed, interval):
    """Where live prices for this name come from."""
    if typed.lower().endswith(".csv"):
        raise data.DataError("A price file has no live prices. Type a symbol, for example BTCUSD or AAPL.")
    symbol, _ = data.resolve(typed, interval)
    name = typed.upper().rpartition(":")[2].replace("/", "")
    if name in data.FLOW_MARKET:
        return dict(source="binance", symbol=data.FLOW_MARKET[name], note="Live prices from Binance's futures market.")
    if data.is_crypto(symbol):
        return dict(source="binance", symbol=symbol, note="Live prices from Binance.")
    if name in ("USOIL", "UKOIL") or symbol in ("CL=F", "BZ=F"):
        raise data.DataError("There is no reliable free live price for oil: Yahoo's jumps between contracts, which would make false trades.")
    if symbol in data.SPOT:
        symbol = data.SPOT[symbol][1]
    late = " Futures prices from Yahoo arrive about 10 minutes late." if symbol.endswith("=F") else ""
    return dict(source="yahoo", symbol=symbol, note=f"Prices from Yahoo ({symbol}), checked every {EVERY['yahoo']} seconds. "
                f"US stocks are close to live; some other exchanges are 15 minutes late or more.{late}")


def fetch(market, interval, start):
    """Bars since `start`, on the market's own clock. The last one is still being formed."""
    if market["source"] == "binance":
        try:
            d = binance._fetch(market["symbol"], interval, start, unfinished=True)
        except binance.BinanceError as e:
            raise data.DataError(str(e)) from e
        if market["symbol"] in binance.FUTURES:         # only while the gold market is open, as in the backtests
            d = d[d.index.day_of_week < 5 if interval == "1d" else data._gold_open(d.index)]
        d.index.name = "date UTC"
        return d
    return _tidy(_yahoo(market["symbol"], interval, start), interval)


def _yahoo(symbol, interval, start):
    import yfinance as yf
    try:
        return yf.Ticker(symbol).history(start=start.strftime("%Y-%m-%d"), interval=interval, auto_adjust=True)
    except Exception as e:
        raise data.DataError(f"Yahoo isn't answering ({type(e).__name__}).") from e


def _tidy(d, interval):
    if d.empty:
        return pd.DataFrame(columns=data.PRICES, dtype=float)
    d.columns = [data._clean(c) for c in d.columns]
    d = d[data.PRICES].dropna(subset=data.PRICES[:4]).fillna({"volume": 0.0}).astype(float)
    zone, t = str(d.index.tz), d.index.tz_localize(None).astype("datetime64[s]")
    if interval == "1d":
        t = t.normalize()
    elif len(t) > 1 and t[-1] - t[-2] < pd.Timedelta(interval.replace("m", "min")):
        t = t[:-1].append(t[-2:-1])         # Yahoo sometimes adds the latest price as a row of its own
    d = d.groupby(t).agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    d.index.name = f"date {zone}"
    return d


def _zone(d):
    return (d.index.name or "date UTC").partition(" ")[2]


def _utc_ms(index, zone):
    t = index.tz_localize(zone, ambiguous=np.zeros(len(index), bool), nonexistent="shift_forward")
    return [int(v.timestamp() * 1000) for v in t]


def _parts(st, base):
    """[(strategy, settings)]: one, or several that share the account equally."""
    own = lambda p, s: replace(s, **{k: p[k] for k in engine.RISK if k in p})  # noqa: E731
    s = own(st, base)
    if not st.get("parts"):
        return [(st, s)]
    return [(p, own(p, replace(s, cash=s.cash / len(st["parts"])))) for p in st["parts"]]


def _signals(st, d, params):
    return {**{k: evaluate(st.get(k), d, params).to_numpy(bool) for k in engine.RULES},
            **{k: None if (v := level(st.get(k), d, params, at_close=k == "stop_at")) is None else np.asarray(v, float) for k in engine.LEVELS}}


def _pick_params(st, s, d):
    """Values for a strategy with lists of settings: the best on the history before the test."""
    combos = engine._combos(st.get("params", {}))
    if len(combos) == 1:
        return combos[0]

    def score(p):
        m = engine.run_window(d, _signals(st, d, p), s, len(d) // 5, len(d))[2]
        return m["trades"] >= 5, m["sharpe"] if m["sharpe"] is not None else -99
    return max(combos, key=score)


class Test:
    """One market with one or more strategies, each trading its own pretend account."""

    def __init__(self, folder, info, sources=()):
        self.folder, self.info, self.sources = Path(folder), info, sources
        self.base = engine.Settings(**info["base"])
        self.d = self.signals = None
        self.runs, self.start, self.error, self.checked, self.seen = [], None, "", 0.0, 0.0
        self.lock, self.files, self.wake = threading.Lock(), threading.Lock(), threading.Event()

    # ---- files
    def file(self, kind):
        return self.folder / f"{self.info['id']}.{kind}"

    def _write(self, kind, save):
        with self.files:
            if self.info.get("deleted"):
                return
            part = self.file(kind + ".part")
            save(part)
            part.replace(self.file(kind))       # never leaves a half-written file behind

    def save_info(self):
        self._write("json", lambda f: f.write_text(json.dumps(self.info), encoding="utf-8"))

    # ---- prices
    def begin(self):
        """Load the history before the test. Raises DataError if there is none."""
        if self.file("pkl").exists():
            d = pd.read_pickle(self.file("pkl"))
        else:
            days = WARMUP[self.info["source"]][self.info["interval"]]
            d = fetch(self.info, self.info["interval"], pd.Timestamp(self.info["started"]) - pd.Timedelta(days=days))
        if len(d) < 30:
            raise data.DataError(f"There are no live prices for {self.info['typed']} right now.{data._suggest(self.info['typed'])}")
        self._use(d)

    def _use(self, d):
        """Work out the rules again when a new bar has begun, then the trades."""
        new_bar = self.d is None or len(d) != len(self.d)
        if new_bar:
            full = data.add_extra(d, self.info["symbol"], self.sources)
            if "params" not in self.info:
                self.info["params"] = {st["name"]: [_pick_params(p, s, full.iloc[:-1]) for p, s in _parts(st, self.base)]
                                       for st in self.info["strategies"]}
            signals = {st["name"]: [_signals(p, full, params) for (p, _), params in
                                    zip(_parts(st, self.base), self.info["params"][st["name"]])] for st in self.info["strategies"]}
            started = pd.Timestamp(self.info["started"], tz="UTC").tz_convert(_zone(d)).tz_localize(None)
            start = int(d.index.searchsorted(started, side="right"))
        else:
            signals, start = self.signals, self.start
        runs = self._simulate(d, signals, start)
        with self.lock:
            if self.info.get("stopped") and self.d is not None:
                return                          # stopped while this was being worked out
            self.d, self.signals, self.start, self.runs = d, signals, start, runs
        if new_bar:
            self._write("pkl", d.to_pickle)

    def _simulate(self, d, signals, start):
        if start >= len(d):
            return []                           # waiting for the first bar
        a = start - 1                           # one bar earlier, because its rules decide the first trade
        w, cut, runs = d.iloc[a:], lambda sig: {k: None if v is None else v[a:] for k, v in sig.items()}, []
        for st in self.info["strategies"]:
            equity, trades = 0, []
            for (p, s), sig in zip(_parts(st, self.base), signals[st["name"]]):
                e, t = engine.simulate(w, cut(sig), s, 1)
                equity = equity + e
                trades += [{**x, "start_i": 1, "stop": s.stop_loss_pct, "target": s.take_profit_pct,
                            "part": p["name"] if st.get("parts") else ""} for x in t]
            trades.sort(key=lambda t: t["entry_i"])
            runs.append(dict(name=st["name"], style=st.get("style", "Your strategies"), equity=equity, trades=trades))
        runs.append({**engine.buy_and_hold(w, self.base, 1), "style": ""})
        for r in runs:
            r["metrics"] = engine.metrics(r["equity"], r["trades"], self.base.cash)
        return runs

    def update(self):
        """Fetch what is new since the last bar we hold."""
        d = self.d
        new = fetch(self.info, self.info["interval"], d.index[-2])
        self.checked = time.time()
        if new.empty:
            return
        if d.index[-2] in new.index and abs(new.close[d.index[-2]] / d.close.iloc[-2] - 1) > 0.2:
            raise data.DataError("The price history changed, probably because of a stock split. Stop this test and start a new one.")
        new = new[new.index >= d.index[-1]]
        if len(new):
            name = d.index.name
            d = pd.concat([d.iloc[:-1], new])
            d.index.name = name
            self._use(d)

    # ---- running
    def run(self):
        if self.info.get("stopped"):
            return self.begin()                 # a finished test that was opened again: only show it
        waits = 0
        while not self.info.get("stopped"):
            pause = EVERY[self.info["source"]] if time.time() - self.seen < 15 else EVERY_UNWATCHED
            try:
                if self.d is None:
                    self.begin()
                self.update()
                self.error, waits = "", 0
            except data.DataError as e:
                self.error, waits = str(e), waits + 1
            except Exception as e:              # keep trying: one bad reply shouldn't end a long test
                self.error, waits = f"Something went wrong: {e}", waits + 1
            self.wake.wait(max(pause, min(15 * waits, 120)))
            self.wake.clear()

    def stop(self):
        if not self.info.get("stopped"):
            self.info["stopped"] = str(pd.Timestamp.now("UTC").tz_localize(None))
            self.wake.set()
            self.save_info()
            if self.d is not None:
                self._write("pkl", self.d.to_pickle)

    # ---- what the page shows
    def summary(self):
        return dict(id=self.info["id"], symbol=self.info["typed"], interval=self.info["interval"], running=not self.info.get("stopped"))

    def view(self, pick=""):
        """Everything the page needs. `pick` is the strategy to show in detail."""
        if time.time() - self.seen > 15:
            self.wake.set()                     # someone has just opened the page
        self.seen = time.time()
        with self.lock:
            d, start, runs = self.d, self.start, self.runs
        info, base = self.info, self.base
        out = dict(self.summary(), note=info["note"], error=self.error, checked=self.checked * 1000, skipped=info.get("skipped", []),
                   started=pd.Timestamp(info["started"], tz="UTC").timestamp() * 1000, cash=base.cash,
                   stopped=pd.Timestamp(info["stopped"], tz="UTC").timestamp() * 1000 if info.get("stopped") else None,
                   coin=self._coin(), settings=f"{base.position_pct:g}% of balance per trade, {base.slippage_pct:g}% slippage and {base.commission_pct:g}% + ${base.commission_flat:g} commission per side",
                   zone="UTC", price=None, runs=[])
        if d is None:
            return out
        zone = _zone(d)
        out |= dict(zone=zone, price=float(d.close.iloc[-1]), bar=_utc_ms(d.index[-1:], zone)[0])
        c = d.iloc[-CANDLES:]
        # Net buying in dollars. Only Binance tells buyers from sellers.
        net = ((2 * c.buy_volume - c.volume) * c.close).tolist() if "buy_volume" in c else None
        out["chart"] = dict(times=_utc_ms(c.index, zone), net=net, began=max(start - (len(d) - len(c)), 0),
                            **{k: c[k].tolist() for k in data.PRICES[:4]})
        if not runs:
            return out
        w = d.iloc[start - 1:]
        times = _utc_ms(w.index, zone)

        def trade(t, name):
            side, e = t["side"], t["entry"]
            return dict(name=name, part=t.get("part", ""), side=side, a=times[t["entry_i"]], entry=e, put=t["shares"] * e, pnl=t["pnl"],
                        pct=100 * t["pnl"] / (t["shares"] * e), b=None if t["exit_i"] is None else times[t["exit_i"]],
                        exit=None if t["exit_i"] is None else t["exit"], reason=t["reason"],
                        stop=t.get("stop_price") or (e * (1 - side * t["stop"] / 100) if t.get("stop") else None),
                        target=t.get("target_price") or (e * (1 + side * t["target"] / 100) if t.get("target") else None))
        for r in runs:
            m, held = r["metrics"], [trade(t, r["name"]) for t in r["trades"] if t["exit_i"] is None]
            out["runs"].append(dict(name=r["name"], style=r["style"], value=m["final"], ret=m["return"], drop=m["drawdown"],
                                    trades=m["trades"], win=m["win_rate"], held=held))
        events = []
        for r in runs[:-1]:
            for t in r["trades"]:
                events.append((times[t["entry_i"]], r["name"], t["side"] > 0, "Opened long" if t["side"] > 0 else "Opened short", t["entry"], None))
                if t["exit_i"] is not None:
                    events.append((times[t["exit_i"]], r["name"], t["side"] < 0, f"Closed ({t['reason']})", t["exit"], t["pnl"]))
        events.sort(key=lambda e: e[0], reverse=True)
        out["events"] = [dict(zip(("t", "name", "buy", "what", "price", "pnl"), e)) for e in events[:60]]
        r = next((r for r in runs if r["name"] == pick), None) or max(runs[:-1], key=lambda r: (bool(r["trades"]), r["metrics"]["return"]))
        step = math.ceil((len(w) - 1) / POINTS)
        keep = sorted({*range(0, len(w) - 1, step), len(w) - 2})       # places in the equity series, always with the latest
        place = {k: i for i, k in enumerate(keep)}
        out["pick"] = dict(
            name=r["name"], rules=self._rules(r["name"]), times=[times[k + 1] for k in keep],
            close=[float(w.close.iloc[k + 1]) for k in keep], equity=[float(r["equity"].iloc[k]) for k in keep],
            hold=[float(runs[-1]["equity"].iloc[k]) for k in keep], trades=[trade(t, r["name"]) for t in r["trades"][-SHOWN:]][::-1],
            marks=[dict(i=place.get((i - 1) // step * step, len(keep) - 1), buy=buy, price=p) for t in r["trades"][-SHOWN:]
                   for i, buy, p in [(t["entry_i"], t["side"] > 0, t["entry"]), (t["exit_i"], t["side"] < 0, t["exit"])] if i is not None])
        return out

    def _coin(self):
        """The name the live order flow panel uses for this market, if it has one."""
        symbol = self.info["symbol"]
        names = {**{f"{k}USDT": k for k in data.COINS}, **{v: k for k, v in data.FLOW_MARKET.items()}}
        return names.get(symbol) if self.info["source"] == "binance" else None

    def _rules(self, name):
        st = next((s for s in self.info["strategies"] if s["name"] == name), None)
        if st is None:
            return {}
        shown = (*engine.RULES, *engine.LEVELS, *engine.RISK)
        rules = {p["name"]: "; ".join(f"{k.replace('_', ' ')}: {p[k]}" for k in shown if p.get(k)) for p in st["parts"]} if st.get("parts") \
            else {k: str(st[k]) for k in shown if st.get(k)}
        used = self.info.get("params", {}).get(name, [{}])[0]
        return {**rules, **({"settings used": ", ".join(f"{k} = {v}" for k, v in used.items())} if used else {})}


class Paper:
    """All paper tests. They are kept in a folder, so they carry on after a restart."""

    def __init__(self, folder="paper_trading", sources=()):
        self.folder, self.sources, self.tests, self.lock = Path(folder).resolve(), sources, {}, threading.Lock()
        self.folder.mkdir(exist_ok=True)
        self.alone = self._claim()
        if self.alone:
            for f in sorted(self.folder.glob("*.json")):
                try:
                    test = Test(self.folder, json.loads(f.read_text(encoding="utf-8")), sources)
                    self._go(test)
                    self.tests[test.info["id"]] = test
                except Exception as e:
                    print(f"  ! Could not open the paper test {f.name}: {e}")

    def _claim(self):
        """Only one copy of the app may run the tests, or both would write the same files."""
        try:
            import fcntl
        except ImportError:                     # Windows
            return True
        self.claim = open(self.folder / "in_use", "w")
        try:
            fcntl.flock(self.claim, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.claim.close()
            return False

    def _go(self, test):
        threading.Thread(target=test.run, daemon=True).start()

    def _check_alone(self):
        if not self.alone:
            raise data.DataError("Another copy of this app is already open and runs your paper tests. Use that one, or close it and restart this one.")

    def start(self, typed, interval, base, strategies, skipped=()):
        self._check_alone()
        with self.lock:
            if sum(not t.info.get("stopped") for t in self.tests.values()) >= MAX_RUNNING:
                raise data.DataError(f"{MAX_RUNNING} paper tests are running already. Stop one first.")
            now = pd.Timestamp.now("UTC").tz_localize(None).floor("s")
            key = f"{now:%Y%m%d-%H%M%S}-{len(self.tests)}-{re.sub(r'[^A-Za-z0-9]+', '', typed)[:12]}"
            info = dict(id=key, typed=typed.upper(), interval=interval, base=asdict(base), strategies=strategies, skipped=list(skipped),
                        started=str(now), **find_market(typed, interval))
            test = Test(self.folder, info, self.sources)
            try:
                test.begin()
                for st in strategies:
                    for (p, _), params, sig in zip(_parts(st, test.base), info["params"][st["name"]], test.signals[st["name"]]):
                        if any(p.get(k) and peeks_ahead(p[k], test.d, params, None, pd.Series(sig[k], test.d.index)) for k in engine.RULES):
                            raise data.DataError(f"{st['name']} uses future prices, so it can't trade live. Check the indicator you wrote.")
                test.save_info()
            except Exception:
                test.file("pkl").unlink(missing_ok=True)
                raise
            test.seen = time.time()
            self.tests[key] = test
            self._go(test)
        return key

    def _get(self, key):
        if key not in self.tests:
            raise data.DataError("That paper test no longer exists.")
        return self.tests[key]

    def stop(self, key):
        self._get(key).stop()

    def delete(self, key):
        """Remove a stopped test and its files."""
        test = self._get(key)
        if not test.info.get("stopped"):
            raise data.DataError("Stop the test before deleting it.")
        del self.tests[key]
        with test.files:
            test.info["deleted"] = True
            for kind in ("json", "pkl"):
                test.file(kind).unlink(missing_ok=True)

    def view(self, key="", pick=""):
        self._check_alone()
        tests = list(self.tests.values())[::-1]
        test = self.tests.get(key) or (tests[0] if tests else None)
        return dict(tests=[t.summary() for t in tests], test=test.view(pick) if test else None)
