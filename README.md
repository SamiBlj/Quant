# Stock backtester

Pick stocks, write buy and sell rules with any indicators, and see how they would have done against simply holding the stock.

## Run it in VS Code

1. **File > Open Folder** and choose this folder. Click "Trust" if asked.
2. Edit `config.toml`.
3. Press **Cmd+Shift+B**. Results print in the terminal and a report opens in your browser.

To test one idea without editing anything: **Terminal > Run Task > Quick test**. It asks for a ticker, a buy rule and a sell rule.

Each run is saved in `reports/`, with every trade in `trades.csv`.

## Writing rules

    buy = "rsi(14) < 30 and close > sma(200)"

| You can use | Examples |
|---|---|
| Prices | `open` `high` `low` `close` `volume` |
| Averages | `sma(50)` `ema(20)` `wma(20)` `vwap(20)` |
| Momentum | `rsi(14)` `macd()` `macd_signal()` `macd_hist()` `stoch_k()` `stoch_d()` `roc(10)` `cci(20)` `williams_r(14)` `mfi(14)` |
| Trend and volatility | `adx(14)` `plus_di()` `minus_di()` `atr(14)` `bb_upper(20, 2)` `bb_lower(20, 2)` `zscore(20)` `stdev(20)` |
| Candle patterns | `bullish_engulfing()` `bearish_engulfing()` `hammer()` `shooting_star()` `doji()` `morning_star()` `evening_star()` `inside_bar()` `gap_up(1)` `gap_down(1)` |
| Helpers | `crosses_above(a, b)` `crosses_below(a, b)` `prev(x, 1)` `highest(high, 20)` `lowest(low, 20)` `rising(x, 3)` `falling(x, 3)` |
| Another ticker's close | `symbol("SPY") > sma(symbol("SPY"), 200)` |
| Your own data | any numeric column name from your CSV |

Averages and momentum use `close` unless you pass something else, e.g. `sma(volume, 20)`.

**Breakouts:** `highest(high, 20)` includes the current bar, so write `close > prev(highest(high, 20))`.

**Short selling:** add `short = "..."` and `cover = "..."` rules.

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
