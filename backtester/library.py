"""Ready-made strategies, using common textbook settings (not tuned to any stock)."""


def _s(style, name, buy, sell, **more):
    return {"style": style, "name": name, "buy": buy, "sell": sell, **more}


LIBRARY = [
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
    # Candles
    _s("Candle patterns", "Bullish reversal candles",
       "(hammer() or bullish_engulfing() or morning_star() or piercing_line()) and close < sma(20)",
       "bearish_engulfing() or evening_star() or shooting_star()", max_hold_bars=10),
    # Strategies that can profit from falling prices
    _s("Long and short", "Supertrend long/short", "supertrend_up(10, 3)", "", short="not supertrend_up(10, 3)"),
    _s("Long and short", "Donchian long/short", "close > prev(dc_upper(20))", "", short="close < prev(dc_lower(20))"),
    _s("Long and short", "Short rallies in a downtrend", "", "",
       short="rsi(2) > 90 and close < sma(200)", cover="close < sma(5)"),
]
