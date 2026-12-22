"""Years of short bars for US stocks from Alpaca's free data plan.

Needs a free account: put the two keys in alpaca_keys.toml (that file is never committed).
Bars cover all US exchanges and are at least 15 minutes old. Only regular trading hours
are kept, in New York time, and prices are corrected for splits and dividends.
"""
import re
import time
import tomllib
from pathlib import Path

import pandas as pd
import requests

URL = "https://data.alpaca.markets/v2/stocks/bars"
KEYS = Path("alpaca_keys.toml")
TEMPLATE = '''# Free stock history from Alpaca. Create a free account at https://alpaca.markets,
# open the paper trading page, generate API keys, and paste them between the quotes.
# Keep this file private. It is never committed to git.
key = ""
secret = ""
'''
ZONE = "America/New_York"
FIRST = pd.Timestamp("2016-01-04")
MINUTES = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60}
DELAY = pd.Timedelta(minutes=16)        # the free plan holds back the latest 15 minutes
COLUMNS = ["open", "high", "low", "close", "volume"]


class AlpacaError(Exception):
    pass


def keys():
    """(key, secret), or None if the user hasn't filled them in."""
    try:
        k = tomllib.loads(KEYS.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise AlpacaError(f"{KEYS} can't be read. Keep each key between straight quotes.") from e
    pair = str(k.get("key", "")).strip(), str(k.get("secret", "")).strip()
    return pair if all(pair) else None


def covers(symbol, interval):
    """US stocks and funds on short bars. Yahoo handles everything else."""
    return interval in MINUTES and bool(re.fullmatch(r"[A-Z]{1,5}(-[A-Z])?", symbol))


def _pages(symbol, minutes, start, end, pair):
    params = {"symbols": symbol, "timeframe": f"{minutes}Min", "start": start.isoformat(), "end": end.isoformat(),
              "limit": 10_000, "adjustment": "all", "feed": "sip"}
    headers = {"APCA-API-KEY-ID": pair[0], "APCA-API-SECRET-KEY": pair[1]}
    waits = [2, 10, 30]
    while True:
        try:
            r = requests.get(URL, params=params, headers=headers, timeout=30)
            code = r.status_code
        except requests.RequestException:
            code = 0
        if code == 200:
            out = r.json()
            yield from (out.get("bars") or {}).get(symbol, [])
            if not out.get("next_page_token"):
                return
            params["page_token"] = out["next_page_token"]
        elif code in (401, 403):
            raise AlpacaError(f"Alpaca didn't accept your keys. Check both values in {KEYS}.")
        elif code in (0, 429) or code >= 500:
            if not waits:
                raise AlpacaError("Alpaca isn't answering right now. Try again in a minute.")
            time.sleep(waits.pop(0))
        else:
            raise AlpacaError(f"Alpaca refused the request for {symbol} (error {code}).")


def _early_close(day):
    """Days the US market shuts at 13:00: before July 4 and Christmas, and after Thanksgiving."""
    return ((day.month == 7 and day.day == 3 and day.day_of_week < 4)
            or (day.month == 12 and day.day == 24 and day.day_of_week < 4)
            or (day.month == 11 and day.day_of_week == 4 and 23 <= day.day <= 29))


def _fetch(symbol, interval, start, pair):
    """Finished regular-hours bars since `start` (New York time)."""
    size = MINUTES[interval]
    asked = min(size, 30)               # hours are built from half hours so they start at 9:30
    end = pd.Timestamp.now(tz="UTC") - DELAY
    rows = [(b["t"], b["o"], b["h"], b["l"], b["c"], b["v"])
            for b in _pages(symbol.replace("-", "."), asked, start.tz_localize(ZONE).tz_convert("UTC"), end, pair)]
    d = pd.DataFrame(rows, columns=["date", *COLUMNS]).set_index("date").astype(float)
    if d.empty:
        return d
    d.index = pd.to_datetime(d.index, utc=True)
    d = d[d.index + pd.Timedelta(minutes=asked) <= end]
    d.index = d.index.tz_convert(ZONE).tz_localize(None).astype("datetime64[s]")
    minute = d.index.hour * 60 + d.index.minute
    closes = d.index.normalize().map({k: 780 if _early_close(k) else 960 for k in d.index.normalize().unique()})
    d = d[(minute >= 570) & (minute < closes)]
    if size == 60 and len(d):
        now = end.tz_convert(ZONE).tz_localize(None)
        d = d.resample("60min", offset="30min").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
        ends = d.index + pd.Timedelta(minutes=60)
        d = d[(ends <= now) | (d.index.normalize() < now.normalize())]
    return d


def load(symbol, interval, start, cache):
    """Bars since `start`. Keeps a copy on disk and only downloads what is new."""
    pair = keys()
    if not pair:
        raise AlpacaError(f"Fill in {KEYS} first.")
    start = max(pd.Timestamp(start).normalize(), FIRST)
    file = Path(cache) / f"alpaca_{symbol}_{interval}.csv"
    since = file.with_suffix(".since")          # a stock may have listed later than we asked for
    have = None
    if file.exists() and since.exists() and pd.Timestamp(since.read_text()) <= start:
        have = pd.read_csv(file, index_col=0, parse_dates=True).astype(float)
        have.index = have.index.astype("datetime64[s]")
        if time.time() - file.stat().st_mtime < 60 * min(MINUTES[interval], 15):
            return have[have.index >= start]
    if have is not None and len(have):
        first = have.index[-1].normalize()
        new = _fetch(symbol, interval, first, pair)
        both = have.index.intersection(new.index)
        # A split or dividend since the last visit changes all older prices, so start over.
        if len(both) and ((have.close[both] / new.close[both] - 1).abs() < 1e-4).all():
            d = pd.concat([have[have.index < first], new])
        else:
            d = _fetch(symbol, interval, start, pair)
            since.write_text(str(start))
    else:
        d = _fetch(symbol, interval, start, pair)
        file.parent.mkdir(exist_ok=True)
        since.write_text(str(start))
    d.rename_axis("date").to_csv(file)
    return d[d.index >= start]
