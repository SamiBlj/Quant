"""Crypto prices with order flow from Binance's free public data feed (no account needed).

Every bar comes with buy_volume: the part of the volume where the buyer accepted the
asking price. The rest was sellers accepting the bid. Times are UTC.
"""
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

URL = "https://data-api.binance.vision/api/v3/klines"
INTERVALS = {"1s": "1s", "1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1h", "1d": "1d", "1wk": "1w", "1mo": "1M"}
STEP = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "1d": 86400, "1wk": 7 * 86400, "1mo": 28 * 86400}
FIRST = pd.Timestamp("2017-08-17")      # Binance's first day
PAGE = 1000
COLUMNS = ["open", "high", "low", "close", "volume", "buy_volume"]


class BinanceError(Exception):
    pass


def _page(symbol, interval, start_ms):
    params = {"symbol": symbol, "interval": INTERVALS[interval], "startTime": start_ms, "limit": PAGE}
    for wait in (1, 3, None):
        try:
            r = requests.get(URL, params=params, timeout=20)
        except requests.RequestException as e:
            problem = f"Binance isn't answering ({type(e).__name__}). Check your internet connection."
        else:
            if r.status_code == 200:
                return r.json()
            if r.status_code in (403, 451):
                raise BinanceError("Binance doesn't serve your location.")
            if r.status_code == 400:
                raise BinanceError(f"Binance doesn't list {symbol}.")
            problem = f"Binance returned error {r.status_code}. Try again in a few minutes."
        if wait:
            time.sleep(wait)
    raise BinanceError(problem)


def _fetch(symbol, interval, start):
    """All finished bars from `start` to now."""
    now = int(time.time() * 1000)
    first, jump = int(start.timestamp() * 1000), PAGE * STEP[interval] * 1000
    with ThreadPoolExecutor(5) as pool:
        pages = list(pool.map(lambda ms: _page(symbol, interval, ms), range(first, now, jump)))
    # A bar's row: open time, open, high, low, close, volume, close time, ..., taker buy volume (9)
    rows = {k[0]: [k[1], k[2], k[3], k[4], k[5], k[9]] for page in pages for k in page if k[6] < now}
    d = pd.DataFrame.from_dict(rows, orient="index", columns=COLUMNS, dtype=float).sort_index()
    d.index = pd.to_datetime(d.index, unit="ms").astype("datetime64[s]")
    return d


def last_seconds(symbol, count=900):
    """[second, last price, dollars bought, dollars sold, trades] for each recent finished second."""
    now = int(time.time() * 1000)
    # Row fields: 0 open time, 4 close, 6 close time, 7 dollar volume, 8 trades, 10 dollars bought by aggressive buyers
    return [[k[0] // 1000, float(k[4]), float(k[10]), float(k[7]) - float(k[10]), int(k[8])]
            for k in _page(symbol, "1s", now - count * 1000) if k[6] < now and k[8]]


def load(symbol, interval, start, cache):
    """Bars since `start`. Keeps a copy on disk and only downloads what is new."""
    start = max(pd.Timestamp(start), FIRST)
    file = Path(cache) / f"binance_{symbol}_{interval}.csv"
    since = file.with_suffix(".since")          # a coin may have listed later than we asked for
    have = pd.read_csv(file, index_col=0, parse_dates=True).astype(float) if file.exists() else None
    if have is not None and len(have):
        have.index = have.index.astype("datetime64[s]")
        asked = pd.Timestamp(since.read_text()) if since.exists() else have.index[0]
        if asked > start + pd.Timedelta(seconds=2 * STEP[interval]):
            have = None                 # need older bars than we kept
    try:
        if have is None or not len(have):
            d = _fetch(symbol, interval, start)
            file.parent.mkdir(exist_ok=True)
            since.write_text(str(start))
        elif time.time() - have.index[-1].timestamp() < 2 * STEP[interval]:
            d = have                    # nothing newer has finished
        else:
            new = _fetch(symbol, interval, have.index[-1])
            d = pd.concat([have, new])
            d = d[~d.index.duplicated(keep="last")]
    except BinanceError as e:
        if have is None or not len(have):
            raise
        print(f"  ! {e} Using saved {symbol} data up to {have.index[-1]} UTC.")
        d = have
    if d is not have:
        file.parent.mkdir(exist_ok=True)
        d.rename_axis("date").to_csv(file)
    return d[d.index >= start]
