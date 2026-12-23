import io
import zipfile

import numpy as np
import pandas as pd
import pytest
from test_flow import fake_binance

from backtester import alpaca, binance, data, histdata


@pytest.fixture
def keys(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(data, "CACHE", tmp_path / "cache")
    alpaca.KEYS.write_text('key = "test-id"\nsecret = "test-secret"\n')
    return tmp_path


class Reply:
    def __init__(self, code, body=None):
        self.status_code, self.body = code, body

    def json(self):
        return self.body


def fake_alpaca(monkeypatch, days, scale=lambda: 1.0, per_page=500):
    """Serves half-hour or shorter bars around the clock, in pages."""
    calls = []

    def get(url, params, headers, timeout):
        calls.append((dict(params), headers))
        size = pd.Timedelta(minutes=int(params["timeframe"][:-3]))
        start, end = pd.Timestamp(params["start"]), pd.Timestamp(params["end"])
        times = [t for day in days for t in pd.date_range(f"{day} 08:00", f"{day} 18:00", freq=size, tz="America/New_York").tz_convert("UTC")
                 if start <= t <= end]
        at = int(params.get("page_token", 0))
        bars = [{"t": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "o": 10 * scale(), "h": 12 * scale(), "l": 9 * scale(),
                 "c": 11 * scale(), "v": 100} for t in times[at:at + per_page]]
        more = str(at + per_page) if at + per_page < len(times) else None
        return Reply(200, {"bars": {params["symbols"]: bars} if bars else {}, "next_page_token": more})
    monkeypatch.setattr(alpaca.requests, "get", get)
    return calls


def test_regular_hours_pages_and_half_days(keys, monkeypatch):
    calls = fake_alpaca(monkeypatch, ["2024-07-02", "2024-07-03", "2024-07-05", "2024-11-29"], per_page=37)
    d = alpaca.load("BRK-B", "15m", "2024-07-01", data.CACHE)
    count = d.groupby(d.index.date).size().tolist()
    assert count == [26, 14, 26, 14] and d.index.is_unique and d.index.is_monotonic_increasing
    assert str(d.index[0]) == "2024-07-02 09:30:00" and str(d.index[25]) == "2024-07-02 15:45:00"
    params, headers = calls[0]
    assert params["symbols"] == "BRK.B" and params["adjustment"] == "all" and params["feed"] == "sip" and len(calls) > 3
    assert headers == {"APCA-API-KEY-ID": "test-id", "APCA-API-SECRET-KEY": "test-secret"}


def test_hours_start_at_half_past_like_yahoo(keys, monkeypatch):
    fake_alpaca(monkeypatch, ["2024-01-03", "2024-07-04"])
    d = alpaca.load("AAPL", "1h", "2024-01-01", data.CACHE)
    d = d[d.index < "2024-02-01"]
    assert [str(t.time()) for t in d.index] == [f"{h:02}:30:00" for h in range(9, 16)]
    assert d.volume.tolist() == [200] * 6 + [100]


def test_top_up_and_restart_after_a_split(keys, monkeypatch):
    now = pd.Timestamp.now(tz="America/New_York").normalize()
    days = [str((now - pd.Timedelta(days=k)).date()) for k in (6, 5, 4, 3)]
    size = [1.0]
    calls = fake_alpaca(monkeypatch, days, lambda: size[0], per_page=10_000)
    start = now.tz_localize(None) - pd.Timedelta(days=30)
    first = alpaca.load("AAPL", "15m", start, data.CACHE)
    alpaca.load("AAPL", "15m", start, data.CACHE)
    assert len(calls) == 1                              # fresh copy, nothing downloaded
    file = data.CACHE / "alpaca_AAPL_15m.csv"

    def age():
        import os
        os.utime(file, (0, 0))
    age()
    assert alpaca.load("AAPL", "15m", start, data.CACHE).equals(first)
    assert len(calls) == 2 and calls[1][0]["start"] > calls[0][0]["start"]
    age()
    size[0] = 0.5                                       # two-for-one split
    after = alpaca.load("AAPL", "15m", start, data.CACHE)
    assert (after.close == 5.5).all() and len(after) == len(first)


def test_bad_keys_and_missing_keys(keys, monkeypatch):
    monkeypatch.setattr(alpaca.requests, "get", lambda *a, **k: Reply(403))
    with pytest.raises(data.DataError, match="didn't accept your keys"):
        data.load_prices("AAPL", "2024-01-01", "", "15m")
    assert "test-secret" not in alpaca.AlpacaError("").__str__()
    alpaca.KEYS.write_text(alpaca.TEMPLATE)
    assert alpaca.keys() is None
    alpaca.KEYS.write_text("key = “oops”")
    with pytest.raises(data.DataError, match="straight quotes"):
        data.limit_start("2015-01-01", "15m", "AAPL")


def test_history_limits_with_and_without_keys(keys):
    age = lambda *a: (pd.Timestamp.now() - pd.Timestamp(data.limit_start("2010-01-01", *a)[0])).days  # noqa: E731
    assert age("15m", "AAPL") == 2190 and age("15m", "AAPL", 5) == 4000 and age("15m", "GC=F") == 59
    alpaca.KEYS.unlink()
    assert age("15m", "AAPL") == 59 and "alpaca_keys.toml" in data.limit_start("2010-01-01", "15m", "AAPL")[1]
    assert "alpaca" not in data.limit_start("2010-01-01", "15m", "GC=F")[1].lower()
    assert not alpaca.covers("AAPL", "1d") and not alpaca.covers("^GSPC", "15m") and not alpaca.covers("VOD.L", "15m")


def test_gold_uses_spot_history_on_short_bars_only():
    assert data.resolve("XAUUSD", "15m")[0] == data.resolve("OANDA:XAUUSD", "5m")[0] == "XAUUSD" and data.resolve("PAXGUSD", "5m")[0] == "PAXGUSDT"
    assert data.resolve("XAUUSD")[0] == data.resolve("GC=F", "1h")[0] == "GC=F" and data.resolve("XAUUSD", "1h")[0] == "XAUUSD" and data.resolve("GC=F", "15m")[0] == "GC=F"
    assert data.is_crypto("PAXGUSDT") and "PAXG" not in data.COINS
    assert data.limit_start("2015-01-01", "15m", "PAXGUSDT", 1)[0] == data.GOLD_FROM


def test_gold_token_skips_closed_hours_and_unreliable_years(monkeypatch):
    idx = pd.date_range("2025-03-25", "2025-04-15", freq="15min")
    raw = pd.DataFrame(1.0, index=idx, columns=binance.COLUMNS)
    monkeypatch.setattr(binance, "load", lambda *a: raw.copy())
    t = data.load_prices("PAXGUSDT", "2025-04-01", "", "15m").index
    assert str(t[0]) == "2025-04-01 00:00:00"
    gap = t.to_series().diff().idxmax()                 # Friday 17:00 to Sunday 18:00 in New York is 21:00 to 22:00 UTC
    assert str(gap) == "2025-04-06 22:00:00" and str(t[t < gap][-1]) == "2025-04-04 20:45:00"


def test_late_listed_coin_is_not_downloaded_again(monkeypatch, tmp_path):
    first, _, calls = fake_binance(monkeypatch)
    asked = pd.Timestamp(first, unit="ms") - pd.Timedelta(days=20)
    d = binance.load("BTCUSDT", "5m", asked, tmp_path)
    calls.clear()
    assert binance.load("BTCUSDT", "5m", asked, tmp_path).equals(d) and not calls


def hist_zip(rows):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("notes.txt", "x")
        z.writestr("DAT.csv", "\n".join(f"{t};{o};{h};{l};{c};0" for t, o, h, l, c in rows))
    return raw.getvalue()


def test_histdata_clock_follows_europe():
    file = ["20250328 165900", "20250330 185900", "20250330 200000", "20250701 093000",       # winter, winter, summer, summer
            "20251026 185900", "20251026 193000", "20251026 193000", "20251027 093000"]       # summer, summer, winter, winter
    t = histdata._utc(pd.DatetimeIndex(pd.to_datetime(file, format="%Y%m%d %H%M%S")))
    assert [str(x)[5:16] for x in t] == ["03-28 21:59", "03-30 23:59", "03-31 00:00", "07-01 13:30",
                                         "10-26 22:59", "10-26 23:30", "10-27 00:30", "10-27 14:30"]


def test_histdata_repeated_minutes_become_one_bar():
    d = histdata._parse(hist_zip([("20260105 100000", 5, 6, 5, 6), ("20260105 100100", 6, 6, 6, 6),
                                  ("20260105 100000", 6, 9, 4, 7), ("20260105 100500", 7, 8, 7, 8)]))
    assert d.index.is_unique and d.iloc[0].tolist() == [5, 9, 4, 7]
    five = histdata.bars(d, "5m")
    assert [str(t) for t in five.index] == ["2026-01-05 15:00:00", "2026-01-05 15:05:00"] and five.iloc[0].tolist() == [5, 9, 4, 6]


def test_histdata_months_fill_a_missing_year_and_holes_cut_history(monkeypatch, tmp_path):
    now, asked = pd.Timestamp.now(), []

    def get(pair, period):
        asked.append(period)
        y, _, m = period.partition("/")
        if not m and int(y) == now.year - 1:
            return None                                     # last year has no yearly file, only months
        days = pd.date_range(f"{y}-{int(m or 1):02}-01", periods=28 if m else 365, freq="D")
        return pd.DataFrame(1.0, index=days.astype("datetime64[s]"), columns=histdata.PRICES)
    monkeypatch.setattr(histdata, "_get", get)
    d = histdata.minutes("EURUSD", tmp_path)
    assert d.index[0].year == histdata.FIRST and d.index.is_unique and f"{now.year - 1}/7" in asked
    asked.clear()
    assert histdata.minutes("EURUSD", tmp_path).equals(d) and not asked        # all from disk
    for f in tmp_path.glob(f"*_{now.year - 1}-7.pkl"):
        pd.DataFrame(columns=histdata.PRICES, index=pd.DatetimeIndex([], dtype="datetime64[s]"), dtype=float).to_pickle(f)
    assert histdata.minutes("EURUSD", tmp_path).index[0] == pd.Timestamp(now.year - 1, 8, 1)


def test_latest_weeks_are_joined_at_the_same_level(monkeypatch, tmp_path):
    t = pd.date_range("2026-10-01", periods=4000, freq="min")
    walk = pd.Series(100 + np.random.default_rng(3).normal(size=4000).cumsum() / 20, index=t.astype("datetime64[s]"))
    spot = pd.DataFrame({k: walk for k in histdata.PRICES})
    monkeypatch.setattr(histdata, "minutes", lambda *a: spot[:3000])
    future = histdata.bars(spot, "5m") * 1.01
    future["volume"], future.index.name = 7.0, "date America/New_York"
    future.index = future.index.tz_localize("UTC").tz_convert("America/New_York").tz_localize(None)
    monkeypatch.setattr(data, "_download", lambda *a: future.rename_axis("date America/New_York"))
    d = data._load_spot("US500", "5m")
    assert np.allclose(d.close, histdata.bars(spot, "5m").close) and len(d) == 800 and d.volume.sum() == 0
    unrelated = future.copy()
    unrelated[histdata.PRICES] = unrelated[histdata.PRICES].to_numpy()[::-1]
    monkeypatch.setattr(data, "_download", lambda *a: unrelated.rename_axis("date America/New_York"))
    assert len(data._load_spot("US500", "5m")) == 600          # doesn't move together, so not joined


def test_gold_gets_order_flow_from_the_futures(monkeypatch):
    t = pd.date_range("2026-01-05", "2026-01-20", freq="5min").astype("datetime64[s]")
    spot = pd.DataFrame(100.0, index=t, columns=histdata.PRICES)
    asked = []

    def load(symbol, interval, start, cache):
        asked.append((symbol, start))
        return pd.DataFrame(101.0, index=t[t >= start], columns=binance.COLUMNS)
    monkeypatch.setattr(histdata, "minutes", lambda *a: spot)
    monkeypatch.setattr(binance, "load", load)
    for name, market in (("XAUUSD", "XAUUSDT"), ("XAGUSD", "XAGUSDT")):
        d = data.load_prices(name, "2026-01-06", "", "5m")
        old, new = d[d.index < data.FLOW_FROM], d[d.index >= data.FLOW_FROM]
        assert asked[-1] == (market, data.FLOW_FROM) and d.index.is_unique and d.index.is_monotonic_increasing
        assert (old.close == 100).all() and old.buy_volume.isna().all() and (old.volume == 0).all()
        assert (new.close == 101).all() and new.buy_volume.notna().all()
        assert not (new.index.day_of_week == 5).any()                   # the gold market is closed on Saturdays

    def fail(*a):
        raise binance.BinanceError("down")
    monkeypatch.setattr(binance, "load", fail)
    monkeypatch.setattr(data, "_download", lambda *a: (_ for _ in ()).throw(data.DataError("down")))
    assert "buy_volume" not in data.load_prices("XAUUSD", "2026-01-06", "", "5m")       # prices still load


def test_futures_requests_and_slowing_down(monkeypatch, tmp_path):
    seen, naps, codes = [], [], [429, 200]

    class R:
        def __init__(self, code):
            self.status_code = code

        def json(self):
            return []
    monkeypatch.setattr(binance.time, "sleep", naps.append)
    monkeypatch.setattr(binance.requests, "get", lambda url, params, timeout: (seen.append((url, params)), R(codes.pop(0)))[1])
    assert binance._page("XAUUSDT", "5m", 0) == [] and naps == [15]
    assert seen[0][0].startswith("https://fapi.") and seen[0][1]["limit"] == 499
    codes[:] = [500, 500, 500]
    with pytest.raises(binance.BinanceError, match="500"):
        binance._page("BTCUSDT", "5m", 0)
    assert naps[1:] == [1, 3] and seen[-1][0] == binance.URL and seen[-1][1]["limit"] == 1000


def test_gold_seconds_are_added_up_from_trades(monkeypatch):
    import time as clock
    sec = int(clock.time()) - 50
    trades = [{"a": i, "p": "10", "q": "2", "f": 2 * i, "l": 2 * i + 1, "T": (sec + i // 4) * 1000 + i, "m": i % 4 == 0} for i in range(40)]

    def get(url, params):
        if "fromId" not in params:
            return trades[-1:]
        return [t for t in trades if t["a"] >= params["fromId"]][:params["limit"]]
    monkeypatch.setattr(binance, "_get", get)
    rows = binance.last_seconds("XAUUSDT")
    assert [r[0] for r in rows] == list(range(sec + 1, sec + 10)) and all(r[1:] == [10, 60, 20, 8] for r in rows)
