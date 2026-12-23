"""Years of 1 minute prices for currencies, metals, oil and indexes from HistData.com.

Free, no account, no volume. One file per past year and one per month this year, so each
symbol is downloaded once and then topped up about monthly. Times are returned in UTC.
"""
import io
import re
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

SITE = "https://www.histdata.com"
FIRST = 2024                # 2023 has many missing hours
PRICES = ["open", "high", "low", "close"]
PAIRS = set("""AUDCAD AUDCHF AUDJPY AUDNZD AUDUSD CADCHF CADJPY CHFJPY EURAUD EURCAD EURCHF EURCZK EURDKK EURGBP EURHUF
EURJPY EURNOK EURNZD EURPLN EURSEK EURTRY EURUSD GBPAUD GBPCAD GBPCHF GBPJPY GBPNZD GBPUSD NZDCAD NZDCHF NZDJPY NZDUSD
SGDJPY USDCAD USDCHF USDCZK USDDKK USDHKD USDHUF USDJPY USDMXN USDNOK USDPLN USDSEK USDSGD USDTRY USDZAR ZARJPY""".split())


class HistDataError(Exception):
    pass


def _utc(index):
    """The files claim to be New York winter time all year. In fact they follow Europe's clock
    changes: 5 hours behind UTC in winter, 4 from the last Sunday of March to that of October
    (switching at midnight UTC). Checked against gold futures and PAXG for 2024-2026."""
    def last_sunday(year, month):
        t = pd.Timestamp(year, month, 31)
        return t - pd.Timedelta(days=(t.day_of_week + 1) % 7)
    out = index + pd.Timedelta(hours=5)
    for year in index.year.unique():
        begin = last_sunday(year, 3) + pd.Timedelta(hours=19, minutes=30)
        end = last_sunday(year, 10) + pd.Timedelta(hours=20)
        # The hour before the October change appears twice: the second time is already winter.
        repeat = (index >= end - pd.Timedelta(hours=1)) & index.duplicated()
        out = out.where(~((index >= begin) & (index < end) & ~repeat), index + pd.Timedelta(hours=4))
    return out


def _parse(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        d = pd.read_csv(z.open(name), sep=";", header=None, names=["date", *PRICES, "volume"], usecols=[0, 1, 2, 3, 4])
    d.index = _utc(pd.DatetimeIndex(pd.to_datetime(d.pop("date"), format="%Y%m%d %H%M%S"))).astype("datetime64[s]")
    if d.index.has_duplicates:              # recent months hold some minutes in pieces
        d = d.groupby(level=0).agg({"open": "first", "high": "max", "low": "min", "close": "last"})
    return d.sort_index().astype(float)


def _get(pair, period):
    """One file, or None if it isn't published."""
    page = f"{SITE}/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes/{pair.lower()}/{period}"
    for wait in (2, 6, None):
        try:
            with requests.Session() as web:
                text = web.get(page, timeout=30).text
                if 'id="file_down"' not in text:
                    return None
                form = text.split('id="file_down"')[1].split("</form>")[0]
                fields = dict(re.findall(r'name="(\w+)" id="\w+" value="([^"]*)"', form))
                r = web.post(f"{SITE}/get.php", data=fields, headers={"Referer": page}, timeout=120)
            if r.status_code == 200:
                return _parse(r.content) if r.content[:2] == b"PK" else None
        except (requests.RequestException, zipfile.BadZipFile):
            pass
        if wait:
            time.sleep(wait)
    raise HistDataError("HistData.com isn't answering. Try again in a few minutes.")


def _period(pair, period, final, cache):
    """A file from disk if it can't have changed, else downloaded, at most once a day."""
    file = Path(cache) / f"histdata_{pair}_{period.replace('/', '-')}.pkl"
    if file.exists() and (time.time() - file.stat().st_mtime < 86400 or final(file.stat().st_mtime)):
        d = pd.read_pickle(file)
        if len(d) or time.time() - file.stat().st_mtime < 86400:
            return d
    d = _get(pair, period)
    d = pd.DataFrame(columns=PRICES, index=pd.DatetimeIndex([], dtype="datetime64[s]"), dtype=float) if d is None else d
    file.parent.mkdir(exist_ok=True)
    d.to_pickle(file)
    return d


def minutes(pair, cache):
    """All 1 minute bars since FIRST."""
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)

    def settled(after):         # files are finished some days after the period ends
        return lambda saved: pd.Timestamp(saved, unit="s") > after + pd.Timedelta(days=20)

    def year(y):
        return _period(pair, str(y), settled(pd.Timestamp(y + 1, 1, 1)), cache)

    def month(y, m):
        return _period(pair, f"{y}/{m}", settled(pd.Timestamp(y, m, 1) + pd.DateOffset(months=1)), cache)
    with ThreadPoolExecutor(3) as pool:
        past = list(pool.map(year, range(FIRST, now.year)))
        by_month = [now.year] + [y for y, d in zip(range(FIRST, now.year), past) if d.empty]
        jobs = [(y, m) for y in by_month for m in range(1, 13) if (y, m) <= (now.year, now.month)]
        parts = [d for d in [*past, *pool.map(lambda j: month(*j), jobs)] if len(d)]
    if not parts:
        raise HistDataError(f"HistData.com has no prices for {pair}.")
    d = pd.concat(parts).sort_index()
    d = d[~d.index.duplicated(keep="last")]
    holes = d.index[1:][(d.index[1:] - d.index[:-1]) > pd.Timedelta(days=10)]
    return d[d.index >= holes[-1]] if len(holes) else d      # never trade across a missing month


def bars(d, interval):
    if interval == "1m":
        return d
    return d.resample(interval.replace("m", "min")).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
