"""The backtester app:  uv run app.py

Opens a page in your browser where you can type any stock, choose strategies and
build your own. It runs only on this computer. Press Ctrl+C here to stop it.
"""
import argparse
import dataclasses
import inspect
import json
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pandas as pd

import backtest
from backtester import data, engine, flow, report, scalp
from backtester.indicators import INDICATORS
from backtester.indicators_tv import GROUPS
from backtester.library import LIBRARY
from backtester.rules import RuleError, evaluate, level

INTERVAL_NAMES = {"1m": "1 minute", "5m": "5 minutes", "15m": "15 minutes", "30m": "30 minutes", "1h": "1 hour",
                  "1d": "1 day", "1wk": "1 week", "1mo": "1 month"}
ACCOUNT = ("cash", "position_pct", "slippage_pct", "commission_pct", "commission_flat")
MAX_BODY = 1_000_000


def example_use(name, fn):
    """How to write the indicator in a rule, with its default settings."""
    args = []
    for i, p in enumerate(inspect.signature(fn).parameters.values()):
        if i == 0 and p.name in ("d", "x") and p.default is p.empty:
            if name in ("prev", "highest", "lowest", "rising", "falling"):
                args.append("close")
        elif p.default is p.empty:
            args.append("close" if p.name == "a" else "sma(20)" if p.name == "b" else p.name)
        else:
            args.append(repr(p.default))
    return f"{name}({', '.join(args)})"


def indicator_list():
    known = {n for names in GROUPS.values() for n in names.split()}
    groups = {**GROUPS, "Your indicators": " ".join(n for n in INDICATORS if n not in known)}
    return [[g, [{"name": n, "use": example_use(n, INDICATORS[n]),
                  "about": (INDICATORS[n].__doc__ or "").strip().split("\n")[0]} for n in names.split()]]
            for g, names in groups.items() if names]


class Backend:
    """Holds config.toml's settings and the latest results."""

    def __init__(self, config="config.toml"):
        args = argparse.Namespace(config=config, start=None, end=None, interval=None, ticker=None,
                                  buy=None, short=None, library=True)
        self.general, self.base, strategies, self.sources = backtest.load_config(args)
        self.strategies = {}
        for st in strategies:
            st.pop("settings")
            st.setdefault("style", "From config.toml")
            self.strategies[st["name"]] = st
        self.latest, self.lock = None, threading.Lock()

    def info(self):
        defaults = {k: getattr(self.base, k) for k in ACCOUNT}
        defaults |= {k: self.general[k] for k in ("start", "end", "interval")}
        defaults["tickers"] = " ".join(self.general["tickers"])
        order = {"From config.toml": 0}
        return {"defaults": defaults, "intervals": list(INTERVAL_NAMES.items()), "indicators": indicator_list(), "coins": data.COINS,
                "strategies": sorted(self.strategies.values(), key=lambda s: order.get(s["style"], 1))}

    def run(self, req):
        numbers = {}
        for k in ACCOUNT:
            try:
                numbers[k] = float(req[k])
            except (KeyError, TypeError, ValueError):
                raise backtest.ConfigError(f"{k.replace('_', ' ')} needs a number")
        base = backtest.make_settings({**dataclasses.asdict(self.base), **numbers}, "Account and costs")
        chosen = [self.strategies[s] if isinstance(s, str) else s for s in req["strategies"]]
        general = {**self.general, "start": req["start"], "end": req["end"], "interval": req["interval"],
                   "tickers": list(dict.fromkeys(str(req["tickers"]).replace(",", " ").split()))}
        # Account-level values from the page apply unless a strategy sets its own.
        general, strategies = backtest.check(general, dataclasses.asdict(base), chosen)
        with self.lock:
            results, errors, notes = backtest.run_all(general, base, strategies, self.sources)
            if results:
                self.latest = (results, backtest.describe(general, base))
            return {"data": report.payload(*self.latest) if results else None, "errors": errors, "notes": notes}

    def check_strategy(self, req):
        """Catch typos in a new strategy straight away, using made-up prices."""
        _, [st] = backtest.check({**self.general, "tickers": ["X"]}, {}, [req["strategy"]])
        price = pd.Series(range(100, 400), index=pd.bdate_range("2024-01-01", periods=300), dtype=float)
        d = pd.DataFrame({k: price for k in ("open", "high", "low", "close", "volume")})
        d["buy_volume"] = d.volume / 2
        for src in self.sources:        # your own data columns are allowed names too
            for c in data.read_columns(src):
                d[c] = 1.0
        other = lambda index, ticker: price.reindex(index)  # noqa: E731
        for rule in engine.RULES:
            evaluate(st.get(rule), d, st.get("params"), other)
        for rule in engine.LEVELS:
            level(st.get(rule), d, st.get("params"), other)
        return {"ok": True}

    def _crypto(self, req):
        symbol, interval = f"{req['coin']}USDT", req["interval"]
        percent, cost = float(req["percent"]), float(req["cost"])
        if req["coin"] not in data.COINS or interval not in ("1m", "5m", "15m", "1h"):
            raise backtest.ConfigError("Unknown coin or bar size")
        if not 90 <= percent < 100 or not 0 <= cost <= 2:
            raise backtest.ConfigError("Cost per side must be between 0 and 2 percent")
        start, _ = data.limit_start("2017-01-01", interval, symbol)
        with self.lock:
            d = data.load_prices(symbol, start, "", interval)
        return symbol, d, int(d.index.searchsorted(pd.Timestamp(start))), percent, cost

    def flow(self, req):
        """The scalping page: live readings, order book, big buys and sells."""
        symbol, d, start, percent, cost = self._crypto(req)
        show = min(max(int(req["show"]), 100), 3000)
        out = flow.view(d, percent, start, show)
        first = len(d) - len(out["close"])
        vwap = scalp.session_vwap(d).iloc[first:]
        return report._clean({**out, "vwap": vwap.tolist(), "now": scalp.now(d, cost), "book": scalp.order_book(symbol)})

    def scalp(self, req):
        _, d, start, _, cost = self._crypto(req)
        return report._clean(scalp.test(d, start, cost))

    def save(self, _):
        if not self.latest:
            raise backtest.ConfigError("Run a backtest first")
        return {"folder": str(report.save(*self.latest, "reports").parent)}


def make_handler(backend, hosts):
    routes = {"/run": backend.run, "/check": backend.check_strategy, "/save": backend.save,
              "/flow": backend.flow, "/scalp": backend.scalp}

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body, kind):
            body = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            # Stops other websites open in the browser from talking to this app.
            if self.headers.get("Host") in hosts:
                return True
            self.reply(403, '{"error": "Not allowed"}', "application/json")
            return False

        def do_GET(self):
            if not self.allowed():
                return
            if self.path != "/":
                return self.reply(404, "Not found", "text/plain")
            self.reply(200, report.page(app=backend.info()), "text/html")

        def do_POST(self):
            if not self.allowed():
                return
            size = int(self.headers.get("Content-Length") or 0)
            if self.path not in routes or self.headers.get("Content-Type") != "application/json" or size > MAX_BODY:
                return self.reply(400, '{"error": "Bad request"}', "application/json")
            try:
                status, out = 200, routes[self.path](json.loads(self.rfile.read(size)))
            except (backtest.ConfigError, data.DataError, RuleError) as e:
                status, out = 400, {"error": str(e)}
            except Exception as e:
                traceback.print_exc()
                status, out = 500, {"error": f"Something went wrong: {e}. Details are in the terminal."}
            self.reply(status, json.dumps(out, allow_nan=False), "application/json")

        def log_message(self, *args):
            pass

    return Handler


def serve(backend, port):
    hosts = set()
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(backend, hosts))
    hosts |= {f"{h}:{server.server_port}" for h in ("127.0.0.1", "localhost")}
    return server


def main():
    ap = argparse.ArgumentParser(description="Backtester app")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()
    try:
        backend = Backend()
    except backtest.ConfigError as e:
        print(f"Config problem: {e}")
        return 1
    try:
        server = serve(backend, args.port)
    except OSError:                     # port in use, probably by an earlier copy
        server = serve(backend, 0)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Backtester is running at {url}\nPress Ctrl+C to stop it.", flush=True)
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
