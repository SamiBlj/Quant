"""Loads prices (Yahoo Finance or your own CSV) and merges in extra data."""
import logging
import re
import time
from pathlib import Path

import pandas as pd

from . import binance

PRICES = ["open", "high", "low", "close", "volume"]
# History fetched before the start date, so long indicators are ready on day one.
WARMUP_DAYS = {"1d": 500, "1wk": 2200, "1mo": 9000}
CACHE = Path(".cache")
CACHE_SECONDS = 3600


# How far back Yahoo keeps short bars.
MAX_DAYS = {"1m": 6, "5m": 59, "15m": 59, "30m": 59, "1h": 729}
# Binance keeps everything; this keeps a run of all strategies to about a minute.
MAX_CRYPTO_DAYS = {"1m": 20, "5m": 90, "15m": 270, "30m": 540, "1h": 1080}
CRYPTO_WARMUP_BARS = 1100

# Names used on TradingView and trading platforms -> Yahoo's symbol.
ALIASES = {
    "XAUUSD": ("GC=F", "gold futures"), "XAGUSD": ("SI=F", "silver futures"),
    "XPTUSD": ("PL=F", "platinum futures"), "USOIL": ("CL=F", "US crude oil futures"),
    "UKOIL": ("BZ=F", "Brent crude oil futures"), "SPX": ("^GSPC", "S&P 500"), "US500": ("^GSPC", "S&P 500"),
    "NDX": ("^NDX", "Nasdaq 100"), "NAS100": ("^NDX", "Nasdaq 100"), "US100": ("^NDX", "Nasdaq 100"),
    "DJI": ("^DJI", "Dow Jones"), "US30": ("^DJI", "Dow Jones"), "VIX": ("^VIX", "VIX"),
    "DXY": ("DX-Y.NYB", "US dollar index"),
}
CURRENCIES = "USD EUR GBP JPY CHF AUD NZD CAD CNY HKD SGD SEK NOK DKK ZAR TRY MXN INR PLN AED".split()
COINS = "BTC ETH SOL XRP DOGE ADA BNB LTC DOT AVAX LINK".split()
VENUES = "NASDAQ NYSE AMEX OANDA TVC FX FX_IDC FOREXCOM CAPITALCOM SP DJ CBOE BINANCE COINBASE BITSTAMP KRAKEN".split()


class DataError(Exception):
    pass


def resolve(ticker):
    """Translate common names to Yahoo symbols. Returns (symbol, note or None)."""
    if ticker.lower().endswith(".csv"):
        return ticker, None
    name = ticker.upper()
    venue, _, rest = name.partition(":")
    if rest and venue in VENUES:
        name = rest
    bare = name.replace("/", "")
    if bare in ALIASES:
        symbol, what = ALIASES[bare]
        return symbol, f"{ticker.upper()}: using Yahoo's {symbol} ({what})."
    if len(bare) == 6 and bare[:3] in CURRENCIES and bare[3:] in CURRENCIES:
        return f"{bare}=X", None
    for coin in COINS:
        if bare in (f"{coin}USD", f"{coin}USDT"):
            return f"{coin}USDT", None                # from Binance, which has order flow
    return re.sub(r"^([A-Z]+)\.([AB])$", r"\1-\2", name), None       # BRK.B -> BRK-B


def is_crypto(symbol):
    return symbol.endswith("USDT") and symbol[:-4] in COINS


def limit_start(start, interval, symbol=""):
    """Yahoo refuses the whole request if short bars start too early, so move the start."""
    limits = MAX_CRYPTO_DAYS if is_crypto(symbol) else MAX_DAYS
    if interval not in limits or symbol.lower().endswith(".csv"):
        return start, None
    earliest = (pd.Timestamp.now() - pd.Timedelta(days=limits[interval])).strftime("%Y-%m-%d")
    if start >= earliest:
        return start, None
    if is_crypto(symbol):
        return earliest, f"{symbol}: {interval} bars are limited to {limits[interval]} days to keep runs quick, so it starts on {earliest}."
    return earliest, f"Yahoo only keeps {limits[interval] + 1} days of {interval} bars, so this run starts on {earliest}."


def _suggest(ticker):
    """Look the text up on Yahoo, so 'Apple' leads to AAPL."""
    import yfinance as yf
    try:
        found = yf.Search(ticker, max_results=4, news_count=0).quotes
        names = [f"{q['symbol']} ({q.get('shortname') or q.get('longname') or q.get('exchDisp', '')})"
                 for q in found if q.get("symbol")]
    except Exception:
        return ""
    return f" Did you mean: {', '.join(names)}?" if names else ""


def _clean(name):
    return re.sub(r"\W+", "_", str(name).strip().lower()).strip("_")


def _drop_unfinished(d, interval, now=None, all_day=False):
    """Remove the bar still being formed: its 'close' is not a real close yet."""
    if d.empty:
        return d
    last, tz = d.index[-1], d.index.tz
    now = now or pd.Timestamp.now(tz=tz)
    if interval == "1d":
        # 17:00 is after the close on the major exchanges; UTC means a 24h market.
        done_at = last.normalize() + (pd.Timedelta(days=1) if all_day or str(tz) == "UTC" else pd.Timedelta(hours=17))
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
    for wait in (0, 1.5):           # Yahoo sometimes returns nothing once; try again
        time.sleep(wait)
        problem = ""
        try:
            # auto_adjust: prices are corrected for splits and dividends.
            d = yf.Ticker(ticker).history(start=start, end=end or None, interval=interval, auto_adjust=True)
        except Exception as e:
            d, problem = pd.DataFrame(), str(e)
        if not d.empty:
            break
    if d.empty:
        if file.exists():
            print(f"  ! Download of {ticker} failed; using saved prices from {time.ctime(file.stat().st_mtime)}")
            return pd.read_csv(file, index_col=0, parse_dates=True)
        if problem:
            raise DataError(f"The price download failed: {problem}")
        if _reachable(yf):
            raise DataError(f"Yahoo has no prices for this symbol and these dates.{_suggest(ticker)}")
        raise DataError("Yahoo isn't answering at all right now, so no stock will load. "
                        "Check your internet connection or VPN, then try again in a few minutes.")
    d.columns = [_clean(c) for c in d.columns]
    d = _drop_unfinished(d[PRICES].dropna(), interval, all_day=ticker.endswith("=X"))
    clock = str(d.index.tz)
    d.index = d.index.tz_localize(None)
    d.index.name = f"date {clock}"         # remembered so symbols can be lined up
    CACHE.mkdir(exist_ok=True)
    d.to_csv(file)
    return d


def _reachable(yf):
    """Can Yahoo return a stock that certainly exists?"""
    try:
        return not yf.Ticker("AAPL").history(period="5d").empty
    except Exception:
        return False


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
    elif is_crypto(ticker):
        step = pd.Timedelta(seconds=binance.STEP[interval])
        early = pd.Timestamp(start) - (pd.Timedelta(days=WARMUP_DAYS[interval]) if interval in WARMUP_DAYS
                                       else CRYPTO_WARMUP_BARS * step)
        try:
            d = binance.load(ticker, interval, early, CACHE)
        except binance.BinanceError as e:
            raise DataError(f"{e} For prices without order flow, use {ticker[:-4]}-USD instead.") from e
        d.index.name = "date UTC"
        if end:
            d = d[d.index < pd.Timestamp(end)]
    else:
        early = (pd.Timestamp(start) - pd.Timedelta(days=WARMUP_DAYS.get(interval, 0))).strftime("%Y-%m-%d")
        d = _download(ticker, early, end, interval)
    bad = d.index[(d[PRICES[:4]] <= 0).any(axis=1)]
    if len(bad):
        raise DataError(f"The price was zero or negative on {bad[-1]:%Y-%m-%d}, which can't be backtested. "
                        f"Choose a start date after {bad[-1] + pd.Timedelta(days=WARMUP_DAYS.get(interval, 0) + 1):%Y-%m-%d}.")
    if (d.index >= pd.Timestamp(start)).sum() < 30:
        raise DataError(f"There are fewer than 30 bars between {start} and {end or 'today'}")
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


def _same_clock(s, index):
    """Convert times to the other symbol's time zone, e.g. New York stocks next to UTC crypto."""
    zones = [(i.name or "").partition(" ")[2] for i in (s.index, index)]
    if not all(zones) or zones[0] == zones[1]:
        return s
    s = s.set_axis(s.index.tz_localize(zones[0], ambiguous="NaT", nonexistent="NaT").tz_convert(zones[1]).tz_localize(None))
    return s[s.index.notna()].loc[lambda x: ~x.index.duplicated(keep="last")].sort_index()


def symbol_loader(start, end, interval):
    """symbol("SPY") inside a rule: another ticker's close, lined up by date."""
    loaded = {}

    def get(index, ticker):
        if ticker not in loaded:
            name = resolve(ticker)[0]
            loaded[ticker] = load_prices(name, limit_start(start, interval, name)[0], end, interval)["close"]
        s = _same_clock(loaded[ticker], index) if interval[-1] in "mh" else loaded[ticker]
        return s.reindex(index.astype(s.index.dtype), method="ffill").set_axis(index)
    return get
