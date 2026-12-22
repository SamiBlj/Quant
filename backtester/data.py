"""Loads prices (Yahoo Finance or your own CSV) and merges in extra data."""
import logging
import re
import time
from pathlib import Path

import pandas as pd

PRICES = ["open", "high", "low", "close", "volume"]
# History fetched before the start date, so long indicators are ready on day one.
WARMUP_DAYS = {"1d": 500, "1wk": 2200, "1mo": 9000}
CACHE = Path(".cache")
CACHE_SECONDS = 3600


class DataError(Exception):
    pass


def _clean(name):
    return re.sub(r"\W+", "_", str(name).strip().lower()).strip("_")


def _drop_unfinished(d, interval, now=None):
    """Remove the bar still being formed: its 'close' is not a real close yet."""
    if d.empty:
        return d
    last, tz = d.index[-1], d.index.tz
    now = now or pd.Timestamp.now(tz=tz)
    if interval == "1d":
        # 17:00 is after the close on the major exchanges; UTC means a 24h market.
        done_at = last.normalize() + (pd.Timedelta(days=1) if str(tz) == "UTC" else pd.Timedelta(hours=17))
    elif interval == "1wk":
        done_at = last + pd.Timedelta(days=7)
    elif interval == "1mo":
        done_at = last + pd.DateOffset(months=1)
    else:
        done_at = last + pd.Timedelta(interval.replace("m", "min"))
    return d.iloc[:-1] if now < done_at else d


def _download(ticker, start, end, interval):
    import yfinance as yf
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    key = re.sub(r"[^\w.-]+", "_", f"{ticker}_{interval}_{start}_{end or 'now'}")
    file = CACHE / f"{key}.csv"
    if file.exists() and time.time() - file.stat().st_mtime < CACHE_SECONDS:
        return pd.read_csv(file, index_col=0, parse_dates=True)
    problem = "no prices returned"
    try:
        # auto_adjust: prices are corrected for splits and dividends.
        d = yf.Ticker(ticker).history(start=start, end=end or None, interval=interval, auto_adjust=True)
    except Exception as e:
        d, problem = pd.DataFrame(), str(e)
    if d.empty:
        if file.exists():
            print(f"  ! Download of {ticker} failed ({problem}); using saved prices from {time.ctime(file.stat().st_mtime)}")
            return pd.read_csv(file, index_col=0, parse_dates=True)
        hint = " Yahoo keeps only about 60 days of minute bars and 2 years of hourly bars." if interval[-1] in "mh" else ""
        raise DataError(f"Could not get prices for '{ticker}' ({problem}). Check the ticker and dates.{hint}")
    d.columns = [_clean(c) for c in d.columns]
    d = _drop_unfinished(d[PRICES].dropna(), interval)
    d.index = d.index.tz_localize(None)
    d.index.name = "date"
    CACHE.mkdir(exist_ok=True)
    d.to_csv(file)
    return d


def _read_csv(path, date_column=None):
    path = Path(path).expanduser()
    if not path.exists():
        raise DataError(f"File not found: {path}")
    d = pd.read_csv(path)
    d.columns = [_clean(c) for c in d.columns]
    if d.columns.duplicated().any():
        raise DataError(f"{path}: two columns have the same name")
    wanted = [_clean(date_column)] if date_column else ["date", "datetime", "timestamp", "time"]
    col = next((c for c in wanted if c in d.columns), None)
    if col is None:
        raise DataError(f"{path}: no date column. Columns found: {', '.join(d.columns)}. Set date_column in config.toml.")
    try:
        d[col] = pd.to_datetime(d[col], utc=True).dt.tz_localize(None)
    except ValueError as e:
        raise DataError(f"{path}: can't read the dates in '{col}'. Use a format like 2024-01-31. ({e})") from e
    d = d.dropna(subset=[col]).set_index(col).sort_index()
    return d[~d.index.duplicated(keep="last")]


def load_prices(ticker, start, end="", interval="1d"):
    """Return the price table including warm-up bars before `start`."""
    if ticker.lower().endswith(".csv"):
        d = _read_csv(ticker)
        missing = [c for c in PRICES[:4] if c not in d.columns]
        if missing:
            raise DataError(f"{ticker} is missing price columns: {', '.join(missing)}")
        if "volume" not in d.columns:
            d["volume"] = float("nan")
        for c in PRICES:
            d[c] = pd.to_numeric(d[c], errors="coerce")
        d = d.dropna(subset=PRICES[:4])
        if end:
            d = d[d.index < pd.Timestamp(end)]
    else:
        early = (pd.Timestamp(start) - pd.Timedelta(days=WARMUP_DAYS.get(interval, 0))).strftime("%Y-%m-%d")
        d = _download(ticker, early, end, interval)
    if (d[PRICES[:4]] <= 0).any().any():
        raise DataError(f"{ticker}: prices contain zero or negative values")
    if (d.index >= pd.Timestamp(start)).sum() < 30:
        raise DataError(f"{ticker}: fewer than 30 bars between {start} and {end or 'today'}")
    return d


def read_columns(src):
    """Names a [[data]] file adds to the rules."""
    return _read_csv(src["file"], src.get("date_column")).columns


def add_extra(d, ticker, sources):
    """Merge the user's own CSV columns into the price table."""
    d = d.copy()
    for src in sources:
        only = src.get("ticker")
        if only and only.upper() != ticker.upper():
            continue
        extra = _read_csv(src["file"], src.get("date_column"))
        extra.index = (extra.index + pd.Timedelta(days=src.get("delay_days", 1))).astype(d.index.dtype)
        for c in extra.columns:
            if c in d.columns:
                if c in PRICES:
                    raise DataError(f"{src['file']}: rename column '{c}', that name is used for prices")
                raise DataError(f"{src['file']}: column '{c}' is already used by another data file")
            values = pd.to_numeric(extra[c], errors="coerce")
            if values.notna().any():      # skip text columns
                d[c] = values.dropna().reindex(d.index, method="ffill")
    return d


def symbol_loader(start, end, interval):
    """symbol("SPY") inside a rule: another ticker's close, lined up by date."""
    loaded = {}

    def get(index, ticker):
        if ticker not in loaded:
            loaded[ticker] = load_prices(ticker, start, end, interval)["close"]
        s = loaded[ticker]
        return s.reindex(index.astype(s.index.dtype), method="ffill").set_axis(index)
    return get
