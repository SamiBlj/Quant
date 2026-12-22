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

- **Live panel:** every trade as it happens, updated each second: net buying and selling, CVD, large single orders, waiting orders, and where trades took place. It opens with the last 15 minutes filled in, and it runs only while that page is open.
- **Live readings:** who is more aggressive, buyers or sellers, price against VWAP, volume, and your trading cost compared with a typical bar.
- **Big buys and sells** on the chart and in a list. A bar counts as big when its net buying or selling beats 99% of the last 1,000 bars. That can be one large trader or many small ones.
- **Do big orders start or stop trends?** After each big order, which came first in the next 24 bars: a move of 2 ATR the expected way, or the other way? The result is compared with ordinary bars in the same situation. The verdict is strict, so it says "No clear effect" unless the gap is hard to explain by luck and appears in both halves of the history.
- **Nine scalping strategies before and after costs.** Enter your real fee plus slippage. "Works if cost is under" tells you what you'd need to pay to break even.

In the Backtest tab, type `BTCUSD` to use order flow in your own rules: `delta()`, `delta_percent()`, `delta_sum(50)`, `cvd()`, `big_buy()`, `big_sell()`, `absorbed_buying()`, `absorbed_selling()`. Your own price CSV works too if it has a `delta` column. For Yahoo's Bitcoin price without order flow, type `BTC-USD`. Short crypto bars are limited to 20 days (1 minute), 90 (5), 270 (15), 540 (30) and 1,080 (1 hour).

## The three-part system

Under "Three-part system" you'll find three strategies and a combined version that gives each a third of the account:

| Part | Buys when | Sells when |
|---|---|---|
| Volatility breakout | A quiet spell ends with a strong bar to a new 20-bar high | It closes below the 20 EMA, or falls 3 ATR from the recent high |
| Filtered mean reversion | RSI(2) is under 10, above the 200 average, with no strong trend (ADX under 25) | It closes above the 5-bar average, closes below the 200 average, or after 10 bars |
| Disciplined trend following | EMA 20 above 50, price above the 200 average, ADX over 20, and a new 20-bar high | EMA 20 falls below 50, or price falls 3 ATR from the recent high |

It only buys. The settings are textbook values in `backtester/library.py`, not tuned to any market.

## Short timeframes

Most rules lose on 1 to 15 minute bars because they trade too often for the size of the moves. Two strategies under "Short timeframes (few trades)" trade less:

- **Day breakout in an uptrend:** buys when price rises half of yesterday's range above today's open, if it is above its 20-day average. Closes the same day.
- **4-week momentum hold:** buys when price is over 2% higher than 28 sessions ago, sells when it is over 2% lower. Holds for days or weeks.

They were picked from 27 variations on 2019-2023 prices of six coins, then checked on 2024-2026. The later results were much weaker, and 4 of the 6 coins made money at 0.05% cost per side on 15 minute bars with the day breakout. It stops working at higher costs, so set your real cost first. Neither trades on 1 minute bars with many strategies ticked, because they need weeks of history.

Tick 5 strategies or fewer to test crypto four times further back (1,080 days on 15 minute bars).

## Patterns page

Open the **Patterns** tab, type one symbol and choose a bar size. It shows:

- **Patterns on the chart:** double tops and bottoms, head and shoulders, triangles, rectangles, wedges, flags, and 13 candle patterns.
- **Still forming:** shapes that will count if price closes past a trigger price.
- **Where price could go next:** what followed the 40 past stretches shaped most like now, with a range that should hold 8 times in 10.
- **How often each pattern works:** measured on the symbol and a group like it, against how often ordinary bars did the same.

Every estimate is scored on past data the app had not seen at that point. So far the price range has held up well, but direction has not: patterns called it about as well as a simple guess.

A swing high or low only counts after price turns back 3 ATR, so patterns appear some bars after their last swing. The settings are at the top of `backtester/patterns.py`.

## More history on short bars

| | 5 minutes | 15 minutes | 1 hour |
|---|---|---|---|
| US stocks, no keys (Yahoo) | 60 days | 60 days | 2 years |
| US stocks, free Alpaca keys | 500 days | 1,500 days | since 2016 |
| Gold (`XAUUSD`) | 90 days | 270 days | 2 years |
| Crypto | 90 days | 270 days | 1,080 days |

With 5 strategies or fewer ticked, Alpaca, gold and crypto go back four times as far, up to where their data starts (stocks 2016, gold April 2025).

Gold on bars under 1 hour uses PAXG, a token worth one ounce of gold. Earlier prices are left out because it traded too little to be reliable.

To add Alpaca keys:

1. Create a free account at [alpaca.markets](https://alpaca.markets). You don't need to deposit money.
2. Open the paper trading page and generate API keys.
3. Paste both into `alpaca_keys.toml` in this folder. The app creates that file when it starts, and git ignores it.

Alpaca's free prices are at least 15 minutes old. Other futures, currencies, indexes and non-US stocks still come from Yahoo with its 60-day limit.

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
