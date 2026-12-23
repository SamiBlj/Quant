"""Ready-made strategies, using common textbook settings (not tuned to any stock)."""


def _s(style, name, buy, sell, **more):
    return {"style": style, "name": name, "buy": buy, "sell": sell, **more}


def _scalp(name, about, buy, sell, short, cover, hold):
    return _s("Scalping (crypto)", name, buy, sell, short=short, cover=cover, max_hold_bars=hold, about=about)


# Classic scalping setups, each played in both directions. They need order flow data.
SCALPING = [
    _scalp("VWAP reclaim", "Price crosses VWAP with buyers or sellers behind it",
           "crosses_above(close, session_vwap()) and delta_sum(20) > 0", "close < session_vwap()",
           "crosses_below(close, session_vwap()) and delta_sum(20) < 0", "close > session_vwap()", 30),
    _scalp("VWAP band fade", "Price stretches far from VWAP, then order flow turns back",
           "close < vwap_lower(2) and delta() > 0", "close > session_vwap()",
           "close > vwap_upper(2) and delta() < 0", "close < session_vwap()", 30),
    _scalp("EMA 9/21 with delta", "Fast trend change confirmed by order flow",
           "crosses_above(ema(9), ema(21)) and delta_sum(10) > 0", "ema(9) < ema(21)",
           "crosses_below(ema(9), ema(21)) and delta_sum(10) < 0", "ema(9) > ema(21)", 30),
    _scalp("Big order breakout", "A big buy or sell breaks the last 10 bars' range",
           "big_buy(99) and close > prev(highest(high, 10))", "", "big_sell(99) and close < prev(lowest(low, 10))", "", 10),
    _scalp("Absorption reversal", "Heavy selling that can't push price down, or the reverse",
           "absorbed_selling(98)", "", "absorbed_buying(98)", "", 10),
    _scalp("Delta divergence scalp", "New low while buyers are net active, or the reverse",
           "close <= lowest(close, 30) and delta_sum(30) > 0", "",
           "close >= highest(close, 30) and delta_sum(30) < 0", "", 15),
    _scalp("Yesterday's high/low break", "Price breaks yesterday's high or low with strong delta",
           "crosses_above(close, prev_session_high()) and delta_percent() > 10", "close < prev_session_high()",
           "crosses_below(close, prev_session_low()) and delta_percent() < -10", "close > prev_session_low()", 30),
    _scalp("Stop hunt reversal", "Price dips past yesterday's low or high, then closes back inside",
           "low < prev_session_low() and close > prev_session_low() and delta() > 0", "",
           "high > prev_session_high() and close < prev_session_high() and delta() < 0", "", 15),
    _scalp("Value area return", "Price re-enters yesterday's value area and heads for its busiest price",
           "crosses_above(close, svp_val()) and close < svp_poc()", "close > svp_poc()",
           "crosses_below(close, svp_vah()) and close > svp_poc()", "close < svp_poc()", 60),
]

# Three approaches that suit different markets. Long only, textbook settings.
SYSTEM = [
    # Quiet market, then a strong bar to a new 20-bar high. Out when momentum fades.
    _s("Three-part system", "Volatility breakout",
       "prev(percent_rank(bb_width(20, 2), 100)) < 30 and close > prev(dc_upper(20)) and high - low > prev(atr(14))",
       "close < ema(20)", sell_at="prev(chandelier_long(22, 3))"),
    # Sharp dip, only inside a long-term uptrend and only when no strong trend is running.
    _s("Three-part system", "Filtered mean reversion",
       "rsi(2) < 10 and close > sma(200) and adx(14) < 25", "close > sma(5) or close < sma(200)", max_hold_bars=10),
    # Everything must agree before entry; a stop 3 ATR below the recent high decides the exit.
    _s("Three-part system", "Disciplined trend following",
       "ema(20) > ema(50) and close > sma(200) and adx(14) > 20 and close > prev(dc_upper(20))",
       "ema(20) < ema(50)", sell_at="prev(chandelier_long(22, 3))"),
]

# For 5 minute to 1 hour bars. Picked from 27 variations on 2019-2023 crypto prices, then
# checked once on 2024-2026. They trade rarely on purpose: costs sink most short-bar rules.
SHORT_BARS = [
    # In an uptrend, buy when price rises half of yesterday's range above today's open.
    _s("Short timeframes (few trades)", "Day breakout in an uptrend",
       "close > session_open() + 0.5 * (prev_session_high() - prev_session_low()) and close > daily_sma(20) "
       "and not session_end()", "session_end()"),
    _s("Short timeframes (few trades)", "4-week momentum hold", "daily_change(28) > 2", "daily_change(28) < -2"),
]

LIBRARY = [
    *SHORT_BARS,
    {"style": "Three-part system", "name": "Three-part system (all combined)", "parts": SYSTEM},
    *SYSTEM,
    # Follow the trend
    _s("Trend following", "SMA 50/200 cross", "sma(50) > sma(200)", "sma(50) < sma(200)"),
    _s("Trend following", "EMA 9/21 cross", "ema(9) > ema(21)", "ema(9) < ema(21)"),
    _s("Trend following", "Hull average turn", "rising(hma(55))", "falling(hma(55))"),
    _s("Trend following", "Supertrend", "supertrend_up(10, 3)", "not supertrend_up(10, 3)"),
    _s("Trend following", "Parabolic SAR", "close > psar()", "close < psar()"),
    _s("Trend following", "Ichimoku cloud",
       "close > ichimoku_span_a() and close > ichimoku_span_b() and ichimoku_conversion() > ichimoku_base()",
       "close < ichimoku_base()"),
    _s("Trend following", "ADX trend", "plus_di() > minus_di() and adx(14) > 20", "plus_di() < minus_di()"),
    _s("Trend following", "Aroon", "aroon_up(14) > 70 and aroon_down(14) < 30", "aroon_down(14) > 70"),
    # Momentum
    _s("Momentum", "MACD cross", "macd() > macd_signal()", "macd() < macd_signal()"),
    _s("Momentum", "Awesome oscillator", "ao() > 0", "ao() < 0"),
    _s("Momentum", "True strength index", "tsi() > tsi_signal()", "tsi() < tsi_signal()"),
    _s("Momentum", "Know Sure Thing", "kst() > kst_signal()", "kst() < kst_signal()"),
    # Buy dips
    _s("Buy the dip", "RSI oversold", "rsi(14) < 30", "rsi(14) > 55"),
    _s("Buy the dip", "RSI(2) dip in an uptrend", "rsi(2) < 10 and close > sma(200)", "close > sma(5)"),
    _s("Buy the dip", "Bollinger bounce", "close < bb_lower(20, 2)", "close > sma(20)"),
    _s("Buy the dip", "Stochastic oversold", "crosses_above(stoch_k(), stoch_d()) and stoch_k() < 25", "stoch_k() > 80"),
    _s("Buy the dip", "Connors RSI", "connors_rsi() < 15", "connors_rsi() > 70"),
    _s("Buy the dip", "Williams %R", "williams_r(14) < -90", "williams_r(14) > -30"),
    _s("Buy the dip", "CCI reversal", "crosses_above(cci(20), -100)", "cci(20) > 100"),
    # Breakouts
    _s("Breakout", "Donchian 20/10 breakout", "close > prev(dc_upper(20))", "close < prev(dc_lower(10))"),
    _s("Breakout", "Keltner breakout", "close > kc_upper(20, 2)", "close < ema(20)"),
    _s("Breakout", "Bollinger squeeze breakout",
       "prev(percent_rank(bb_width(20, 2), 100)) < 25 and close > bb_upper(20, 2)", "close < sma(20)"),
    # Volume
    _s("Volume", "Chaikin money flow", "cmf(20) > 0.05", "cmf(20) < -0.05"),
    _s("Volume", "Money flow oversold", "mfi(14) < 20", "mfi(14) > 60"),
    _s("Volume", "Volume surge breakout", "rvol(20) > 1.5 and close > prev(highest(close, 20))", "close < sma(20)"),
    # Session levels. buy_at / sell_at are orders waiting at that price.
    _s("Session levels", "Previous session high/low", "", "",
       buy_at="prev_session_high()", sell_at="prev_session_low()"),
    _s("Session levels", "SVP HD value area breakout", "close > svp_vah()", "close < svp_poc()"),
    _s("Session levels", "SVP HD value area bounce", "crosses_above(close, svp_val())", "close > svp_vah()",
       stop_loss_pct=3),
    # Smart money setup, both directions: sweep, break of structure, entry in the gap.
    # Stop beyond the sweep, target twice the risk. Usual textbook settings, not tuned.
    _s("Smart money concepts", "Liquidity sweep + BOS + FVG", "sweep_fvg_buy(5, 20, 20)", "",
       short="sweep_fvg_sell(5, 20, 20)", stop_at="sweep_fvg_stop(5, 20, 20)", target_r=2),
    # Order flow: only runs on symbols that have it, such as BTCUSD
    _s("Order flow", "Order flow trend", "delta_sum(50) > 0 and close > sma(50)", "delta_sum(50) < 0"),
    _s("Order flow", "Big buy follow-through", "big_buy(99) and close > open", "big_sell(99)", max_hold_bars=24),
    _s("Order flow", "Absorbed selling reversal", "absorbed_selling(98)", "absorbed_buying(98)",
       max_hold_bars=24, stop_loss_pct=3),
    _s("Order flow", "Delta divergence", "close <= lowest(close, 50) and delta_sum(50) > 0", "close > sma(50)",
       stop_loss_pct=3),
    # Candles
    _s("Candle patterns", "Bullish reversal candles",
       "(hammer() or bullish_engulfing() or morning_star() or piercing_line()) and close < sma(20)",
       "bearish_engulfing() or evening_star() or shooting_star()", max_hold_bars=10),
    # Strategies that can profit from falling prices
    _s("Long and short", "Supertrend long/short", "supertrend_up(10, 3)", "", short="not supertrend_up(10, 3)"),
    _s("Long and short", "Donchian long/short", "close > prev(dc_upper(20))", "", short="close < prev(dc_lower(20))"),
    _s("Long and short", "Short rallies in a downtrend", "", "",
       short="rsi(2) > 90 and close < sma(200)", cover="close < sma(5)"),
    *SCALPING,
]
