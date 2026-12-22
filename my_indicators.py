"""Your own indicators. Anything here with @indicator works in config.toml rules.

First argument:  x = a series (defaults to close)   or   d = the whole price table.
Only use past values: .shift(1) is fine, .shift(-1) would peek at the future.
"""
from backtester.indicators import indicator


@indicator
def volume_spike(d, n=20):
    """Today's volume divided by its n-bar average (example)"""
    return d.volume / d.volume.rolling(n).mean()
