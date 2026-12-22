# Stock backtester

Pick stocks, write buy and sell rules with any indicators, and see how they would have done against simply holding the stock.

## Run it in VS Code

1. **File > Open Folder** and choose this folder. Click "Trust" if asked.
2. Press **Cmd+Shift+B**. The app opens in your browser. It runs only on your computer.
3. Type any stock (or several), choose strategies, and click **Run backtest**.

To stop the app, click in VS Code's terminal and press Ctrl+C. If you change `config.toml` or `my_indicators.py`, stop it and start it again.

Without the shortcut, run `~/.local/bin/uv run app.py` in the terminal. To work from the terminal only, edit `config.toml` and run `~/.local/bin/uv run backtest.py` (add `--library` for the ready-made strategies, `--list` for every indicator).

Common names such as `XAUUSD`, `EURUSD`, `BTCUSD`, `SPX` and `NASDAQ:AAPL` are translated for you. Gold (`XAUUSD`) uses gold futures, because Yahoo has no spot gold price. Otherwise tickers are Yahoo Finance symbols: `AAPL`, `BTC-USD`, `EURUSD=X`, `^GSPC` (S&P 500), `MC.PA` (Paris), `7203.T` (Tokyo).

## Which strategy works in which case

The app labels every bar with the market condition known at the previous close:

| Condition | Meaning |
|---|---|
| Uptrend | Close and 50-bar average both above the 200-bar average |
| Downtrend | Both below it |
| Mixed | They disagree: often a turn or a sideways market |
| Calm / Volatile | 20-bar volatility below / above its own median for the past year |

For each condition it picks the strategy with the best return for its risk on the first 70% of the period, then shows what that strategy did on the last 30%. **Trust the "Did it hold up?" column more than the winner's name.** With about 30 strategies competing, one always looks good in the past.

"Yearly pace" is the average return per bar in that condition, scaled to a year. It's for comparing strategies, not a forecast.

## Scalping and order flow page

Open the **Scalping and order flow** tab. It uses Binance's free public data (no account) for Bitcoin and other large coins, on 1 minute to 1 hour bars. It shows:

- **Live readings:** who is more aggressive, buyers or sellers, price against VWAP, volume, and your trading cost compared with a typical bar.
- **Big buys and sells** on the chart and in a list. A bar counts as big when its net buying or selling beats 99% of the last 1,000 bars. That can be one large trader or many small ones.
- **Do big orders start or stop trends?** After each big order, which came first in the next 24 bars: a move of 2 ATR the expected way, or the other way? The result is compared with ordinary bars in the same situation. The verdict is strict, so it says "No clear effect" unless the gap is hard to explain by luck and appears in both halves of the history.
- **Nine scalping strategies before and after costs.** Enter your real fee plus slippage. "Works if cost is under" tells you what you'd need to pay to break even.

In the Backtest tab, type `BTCUSD` to use order flow in your own rules: `delta()`, `delta_percent()`, `delta_sum(50)`, `cvd()`, `big_buy()`, `big_sell()`, `absorbed_buying()`, `absorbed_selling()`. Your own price CSV works too if it has a `delta` column. For Yahoo's Bitcoin price without order flow, type `BTC-USD`. Short crypto bars are limited to 20 days (1 minute), 90 (5), 270 (15), 540 (30) and 1,080 (1 hour).

## Writing rules

    buy = "rsi(14) < 30 and close > sma(200)"

| You can use | Examples |
|---|---|
| Prices | `open` `high` `low` `close` `volume` |
| Another ticker's close | `symbol("SPY") > sma(symbol("SPY"), 200)` |
| Your own data | any numeric column name from your CSV |
| Moving averages | `sma` `ema` `wma` `smma` `dema` `tema` `hma` `vwma` `vwap` `session_vwap` `vwap_upper` `vwap_lower` `lsma` `alma` `kama` `mcginley` |
| Order flow (crypto) | `delta` `delta_percent` `delta_sum` `cvd` `big_buy` `big_sell` `absorbed_buying` `absorbed_selling` |
| Trend | `supertrend` `supertrend_up` `psar` `ichimoku_conversion` `ichimoku_base` `ichimoku_span_a` `ichimoku_span_b` `adx` `plus_di` `minus_di` `aroon_up` `aroon_down` `vortex_plus` `vortex_minus` `alligator_jaw` `alligator_teeth` `alligator_lips` `linreg_slope` `choppiness` `mass_index` |
| Momentum | `rsi` `macd` `macd_signal` `macd_hist` `stoch_k` `stoch_d` `stoch_rsi_k` `stoch_rsi_d` `cci` `williams_r` `roc` `momentum` `ao` `ac` `cmo` `ppo` `tsi` `tsi_signal` `trix` `kst` `kst_signal` `coppock` `dpo` `fisher` `connors_rsi` `ultimate_osc` `rvgi` `rvgi_signal` `bull_power` `bear_power` `bop` `percent_rank` |
| Volatility and channels | `atr` `stdev` `zscore` `bb_upper` `bb_lower` `bb_percent` `bb_width` `kc_upper` `kc_lower` `dc_upper` `dc_lower` `dc_mid` `hist_vol` `rel_volatility` `chandelier_long` `chandelier_short` |
| Volume | `obv` `mfi` `adl` `cmf` `chaikin_osc` `force_index` `ease_of_movement` `pvt` `volume_osc` `rvol` `klinger` `klinger_signal` |
| Levels | `prev_session_high` `prev_session_low` `svp_poc` `svp_vah` `svp_val` `pivot` `pivot_r1` `pivot_s1` `pivot_r2` `pivot_s2` `fractal_high` `fractal_low` |
| Candle patterns | `doji` `dragonfly_doji` `gravestone_doji` `hammer` `hanging_man` `inverted_hammer` `shooting_star` `bullish_engulfing` `bearish_engulfing` `bullish_harami` `bearish_harami` `piercing_line` `dark_cloud_cover` `morning_star` `evening_star` `three_white_soldiers` `three_black_crows` `marubozu_up` `marubozu_down` `spinning_top` `tweezer_bottom` `tweezer_top` `inside_bar` `gap_up` `gap_down` |
| Helpers | `crosses_above` `crosses_below` `prev` `highest` `lowest` `rising` `falling` `hl2` `hlc3` `ohlc4` `correlation` |

The app has a searchable list that shows what each one does and its settings. Default settings follow TradingView where it has the same indicator. Values that depend on all past prices (EMA, RSI, ATR) can differ slightly from TradingView's in the first few hundred bars.

Averages and momentum use `close` unless you pass something else, e.g. `sma(volume, 20)`.

**Breakouts:** `highest(high, 20)` includes the current bar, so write `close > prev(highest(high, 20))`.

**Orders at a price:** `buy_at = "prev_session_high()"` and `sell_at = "prev_session_low()"` wait at that price and fill when it is touched, instead of at the next open. If one bar touches both, the test assumes you bought first and then sold at a loss.

**SVP HD (Session Volume Profile):** `svp_poc()`, `svp_vah()` and `svp_val()` are the most traded price and the value area edges of the *previous* session. Use 5 to 60 minute bars for real sessions. A daily bar has no detail inside it, so on daily bars they use the previous month. TradingView builds its profile from finer data, so its levels will differ a little.

**Short selling:** add `short = "..."` and `cover = "..."` rules.

**Not included:** ZigZag and automatic trendlines, because they redraw their past, and TradingView community scripts, which are written in another language (Pine).

**New indicators:** add a function to `my_indicators.py`; there is an example in it.

## Adding your own data

Put a CSV in `my_data/` with a date column and one or more number columns:

    date,sentiment
    2024-01-02,0.4
    2024-01-03,-0.1

Then add this to `config.toml` and use `sentiment` in a rule, e.g. `buy = "sentiment > 0.3 and rsi(14) < 50"`:

    [[data]]
    file = "my_data/sentiment.csv"

Each value carries forward until the next one. To use your own prices instead of Yahoo's, put a CSV path in `tickers` (columns: date, open, high, low, close, and optionally volume).

## How the simulation works

- A rule is checked at the close, and the order fills at the **next bar's open**.
- If a stop and a target are both hit in one bar, the stop is assumed to come first.
- After a stop, the strategy buys again as soon as the buy rule is true.
- Long, short and cash only; one position at a time per stock. Each stock is tested with its own account.
- Taxes, short-borrowing fees and interest on cash are not included.

## Reading results without fooling yourself

- Compare with **Buy and hold**. A strategy that made money but trailed it wasn't worth the effort, unless its worst drop was much smaller.
- Under about 30 trades, a good result may just be luck.
- With `params` lists, look at the **unseen** columns. Trying many settings always finds one that looked great in the past.
- Testing only today's well-known winners flatters every strategy, because you already know they did well.
