import pandas as pd
import pytest
from test_flow import fake_binance

from backtester import alpaca, binance, data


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
    assert age("15m", "AAPL") == 1500 and age("15m", "AAPL", 5) == 6000 and age("15m", "GC=F") == 59
    alpaca.KEYS.unlink()
    assert age("15m", "AAPL") == 59 and "alpaca_keys.toml" in data.limit_start("2010-01-01", "15m", "AAPL")[1]
    assert "alpaca" not in data.limit_start("2010-01-01", "15m", "GC=F")[1].lower()
    assert not alpaca.covers("AAPL", "1d") and not alpaca.covers("^GSPC", "15m") and not alpaca.covers("VOD.L", "15m")


def test_gold_uses_the_token_on_short_bars_only():
    assert data.resolve("XAUUSD", "15m")[0] == data.resolve("OANDA:XAUUSD", "5m")[0] == "PAXGUSDT"
    assert data.resolve("XAUUSD")[0] == data.resolve("XAUUSD", "1h")[0] == "GC=F" and data.resolve("GC=F", "15m")[0] == "GC=F"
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
