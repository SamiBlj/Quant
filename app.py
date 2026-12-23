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
from backtester import alpaca, binance, data, engine, flow, paper, patterns, report, scalp
from backtester.indicators import INDICATORS
from backtester.indicators_tv import GROUPS
from backtester.library import LIBRARY
from backtester.rules import RuleError, evaluate, level

PATTERNS_FROM = "2012-01-01"
# Days of history for readings that refresh often or combine several symbols.
RECENT = {"1m": 20, "5m": 90, "15m": 270, "1h": 1080}
# The patterns page measures a symbol together with others of its kind, to get enough cases.
PATTERN_GROUPS = [
    (lambda s: s == data.GOLD, ["SI=F", "HG=F", "PL=F"]),
    (lambda s: s in ("XAUUSD", "XAGUSD"), ["XAUUSD", "XAGUSD"]),
    (lambda s: s in ("US500", "US100"), ["US500", "US100"]),
    (lambda s: s in data.SPOT and s not in ("USOIL", "UKOIL"), ["EURUSD", "GBPUSD", "USDJPY"]),
    (lambda s: s in data.SPOT, []),
    (data.is_crypto, ["BTCUSDT", "ETHUSDT", "BNBUSDT", "XRPUSDT", "SOLUSDT", "LTCUSDT"]),
    (lambda s: s.endswith(("=F", "=X")), ["GC=F", "SI=F", "PL=F", "HG=F", "ES=F", "NQ=F", "YM=F"]),
    (lambda s: True, ["AAPL", "MSFT", "NVDA", "AMZN", "TSLA", "JPM", "XOM", "JNJ", "KO", "WMT", "SPY", "QQQ"]),
]
INTERVAL_NAMES = {"1m": "1 minute", "5m": "5 minutes", "15m": "15 minutes", "30m": "30 minutes", "1h": "1 hour",
                  "1d": "1 day", "1wk": "1 week", "1mo": "1 month"}
ACCOUNT = ("cash", "position_pct", "slippage_pct", "commission_pct", "commission_flat")
MAX_BODY = 1_000_000
FLOW_COINS = [*data.COINS, *data.FLOW_MARKET]
MAX_TRADES = 1000       # listed and marked on the page per strategy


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
        self.studies = {}
        args = argparse.Namespace(config=config, start=None, end=None, interval=None, ticker=None,
                                  buy=None, short=None, library=True)
        self.general, self.base, strategies, self.sources = backtest.load_config(args)
        self.strategies = {}
        for st in strategies:
            st.pop("settings")
            st.setdefault("style", "From config.toml")
            self.strategies[st["name"]] = st
        self.latest, self.lock = None, threading.Lock()
        self.papers = paper.Paper(sources=self.sources)

    def info(self):
        defaults = {k: getattr(self.base, k) for k in ACCOUNT}
        defaults |= {k: self.general[k] for k in ("start", "end", "interval")}
        defaults["tickers"] = " ".join(self.general["tickers"])
        order = {"From config.toml": 0}
        return {"defaults": defaults, "intervals": list(INTERVAL_NAMES.items()), "indicators": indicator_list(), "coins": FLOW_COINS,
                "strategies": sorted(self.strategies.values(), key=lambda s: order.get(s["style"], 1))}

    def _setup(self, req, tickers, **general):
        """Checked settings and strategies from the page's form."""
        numbers = {}
        for k in ACCOUNT:
            try:
                numbers[k] = float(req[k])
            except (KeyError, TypeError, ValueError):
                raise backtest.ConfigError(f"{k.replace('_', ' ')} needs a number")
        base = backtest.make_settings({**dataclasses.asdict(self.base), **numbers}, "Account and costs")
        chosen = [self.strategies[s] if isinstance(s, str) else s for s in req["strategies"]]
        # Account-level values from the page apply unless a strategy sets its own.
        general, strategies = backtest.check({**self.general, **general, "interval": req["interval"], "tickers": tickers},
                                             dataclasses.asdict(base), chosen)
        return base, general, strategies

    def run(self, req):
        base, general, strategies = self._setup(req, list(dict.fromkeys(str(req["tickers"]).replace(",", " ").split())),
                                                start=req["start"], end=req["end"])
        with self.lock:
            results, errors, notes = backtest.run_all(general, base, strategies, self.sources)
            if results:
                self.latest = (results, backtest.describe(general, base))
            return {"data": report.payload(*self.latest, latest=MAX_TRADES) if results else None, "errors": errors, "notes": notes}

    def paper_start(self, req):
        names = str(req["symbol"]).split()
        if len(names) != 1:
            raise backtest.ConfigError("Enter one symbol, for example BTCUSD")
        if req["interval"] not in paper.INTERVALS:
            raise backtest.ConfigError("Unknown bar size")
        base, _, strategies = self._setup(req, names)
        other = [st["name"] for st in strategies if backtest._uses_symbol(st)]
        if other:
            raise backtest.ConfigError(f"{', '.join(other)}: rules that read another symbol don't work in paper trading yet.")
        has_flow = paper.find_market(names[0], req["interval"])["source"] == "binance"
        skipped = [st["name"] for st in strategies if not has_flow and backtest.uses_flow(st)]
        usable = [{k: v for k, v in st.items() if k != "settings"} for st in strategies if st["name"] not in skipped]
        for st in usable:
            st["parts"] = [{k: v for k, v in p.items() if k != "settings"} for p in st.get("parts") or []]
        if not usable:
            raise backtest.ConfigError("These strategies need order flow, which stocks and currencies don't have here. Try BTCUSD or XAUUSD.")
        return {"id": self.papers.start(names[0], req["interval"], base, usable, skipped)}

    def paper_stop(self, req):
        self.papers.stop(req["id"])
        return {"ok": True}

    def paper_delete(self, req):
        self.papers.delete(req["id"])
        return {"ok": True}

    def paper_view(self, req):
        return report._clean(self.papers.view(str(req.get("id") or ""), str(req.get("pick") or "")), digits=8)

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
            level(st.get(rule), d, st.get("params"), other, rule == "stop_at")
        return {"ok": True}

    def _crypto(self, req, recent=True):
        coin, interval = req["coin"], req["interval"]
        symbol = coin if coin in data.FLOW_MARKET else f"{coin}USDT"
        percent, cost = float(req["percent"]), float(req["cost"])
        if coin not in FLOW_COINS or interval not in ("1m", "5m", "15m", "1h"):
            raise backtest.ConfigError("Unknown market or bar size")
        if not 90 <= percent < 100 or not 0 <= cost <= 2:
            raise backtest.ConfigError("Cost per side must be between 0 and 2 percent")
        begin = data.days_ago(RECENT[interval]) if recent else "2017-01-01"
        if coin in data.FLOW_MARKET:
            begin = max(begin, data.FLOW_FROM)
        start, _ = data.limit_start(begin, interval, symbol)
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
        return report._clean({**out, "vwap": vwap.tolist(), "now": scalp.now(d, cost), "book": scalp.order_book(data.FLOW_MARKET.get(symbol, symbol))})

    def scalp(self, req):
        _, d, start, _, cost = self._crypto(req, recent=False)        # one longer test, not repeated on refresh
        return report._clean(scalp.test(d, start, cost))

    def seconds(self, req):
        """The last 15 minutes, second by second, to start the live panel with."""
        if req["coin"] not in FLOW_COINS:
            raise backtest.ConfigError("Unknown coin")
        try:
            return {"rows": binance.last_seconds(data.FLOW_MARKET.get(req["coin"], f"{req['coin']}USDT"))}
        except binance.BinanceError as e:
            raise data.DataError(str(e)) from e

    def _prices(self, symbol, interval, recent=False):
        begin = data.days_ago(RECENT[interval]) if recent and data.is_crypto(symbol) and interval in RECENT else PATTERNS_FROM
        start, note = data.limit_start(begin, interval, symbol)
        with self.lock:
            d = data.load_prices(symbol, start, "", interval)
        return d, int(d.index.searchsorted(pd.Timestamp(start))), note

    def _pattern_symbol(self, req):
        if req["interval"] not in ("5m", "15m", "1h", "1d"):
            raise backtest.ConfigError("Unknown bar size")
        names = req["symbol"].split()
        if len(names) != 1:
            raise backtest.ConfigError("Enter one symbol, for example AAPL")
        return data.resolve(names[0], req["interval"])

    def patterns(self, req):
        """The patterns page: what is on the chart now, and the range ahead."""
        symbol, note = self._pattern_symbol(req)
        d, start, _ = self._prices(symbol, req["interval"])
        out = patterns.view(d, start, min(max(int(req["show"]), 100), 1000))
        return report._clean({**out, "symbol": symbol, "interval": req["interval"], "note": " ".join(x for x in (note, data.price_warning(symbol, req["interval"])) if x),
                              "crypto": data.is_crypto(symbol)})

    def pattern_study(self, req):
        """How often each pattern worked, on this symbol and a group like it."""
        symbol, _ = self._pattern_symbol(req)
        group = next(g for test, g in PATTERN_GROUPS if test(symbol))
        names, key = list(dict.fromkeys([symbol, *group])), (symbol, req["interval"], pd.Timestamp.now().date())
        if key not in self.studies:
            tables = {}
            for k in names:
                try:
                    tables[k] = self._prices(k, req["interval"], recent=k != symbol)[:2]
                except data.DataError:
                    if k == symbol:
                        raise           # the others only add evidence, so one missing is fine
            self.studies[key] = report._clean(patterns.study(tables))
        return self.studies[key]

    def save(self, _):
        if not self.latest:
            raise backtest.ConfigError("Run a backtest first")
        return {"folder": str(report.save(*self.latest, "reports").parent)}


def make_handler(backend, hosts):
    routes = {"/run": backend.run, "/check": backend.check_strategy, "/save": backend.save,
              "/flow": backend.flow, "/scalp": backend.scalp, "/seconds": backend.seconds,
              "/patterns": backend.patterns, "/pattern_study": backend.pattern_study,
              "/paper": backend.paper_view, "/paper_start": backend.paper_start, "/paper_stop": backend.paper_stop,
              "/paper_delete": backend.paper_delete}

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
    if not alpaca.KEYS.exists():
        alpaca.KEYS.write_text(alpaca.TEMPLATE, encoding="utf-8")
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
