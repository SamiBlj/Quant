"""Turns a rule such as  "rsi(14) < 30 and close > sma(200)"  into signals.

Rules are parsed, not eval()'d, so only prices, your data columns, parameters
and registered indicators can be used.
"""
import ast
import difflib
import inspect
import operator as op

import numpy as np
import pandas as pd

from .indicators import INDICATORS, _tri


class RuleError(Exception):
    pass


MATH = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv, ast.Pow: op.pow}
COMPARE = {ast.Lt: op.lt, ast.LtE: op.le, ast.Gt: op.gt, ast.GtE: op.ge, ast.Eq: op.eq, ast.NotEq: op.ne}


def _suggest(name, options):
    close = difflib.get_close_matches(name, list(options), 1)
    return f" Did you mean '{close[0]}'?" if close else ""


class _Evaluator:
    def __init__(self, d, params, symbol):
        self.d, self.params, self.symbol = d, params, symbol

    def boolean(self, node):
        v = self.visit(node)
        if isinstance(v, pd.Series) and str(v.dtype) in ("bool", "boolean"):
            return v.astype("boolean")
        if isinstance(v, bool):
            return pd.Series(v, index=self.d.index, dtype="boolean")
        raise RuleError(f"'{ast.unparse(node)}' is a number, not a yes/no condition. "
                        "Compare it with something, e.g. '> 0'.")

    def visit(self, n):
        if isinstance(n, ast.BoolOp):
            out = self.boolean(n.values[0])
            for v in n.values[1:]:
                out = out & self.boolean(v) if isinstance(n.op, ast.And) else out | self.boolean(v)
            return out
        if isinstance(n, ast.UnaryOp):
            if isinstance(n.op, ast.Not):
                return ~self.boolean(n.operand)
            if isinstance(n.op, ast.USub):
                return -self.visit(n.operand)
        if isinstance(n, ast.BinOp) and type(n.op) in MATH:
            return MATH[type(n.op)](self.visit(n.left), self.visit(n.right))
        if isinstance(n, ast.Compare):
            left, out = self.visit(n.left), None
            for o, right_node in zip(n.ops, n.comparators):
                if type(o) not in COMPARE:
                    break
                right = self.visit(right_node)
                r = COMPARE[type(o)](left, right)
                if isinstance(r, pd.Series):
                    r = _tri(r, left, right)
                out = r if out is None else out & r
                left = right
            else:
                return out
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float, bool)):
            return n.value
        if isinstance(n, ast.Name):
            return self.name(n.id.lower())
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            return self.call(n)
        raise RuleError(f"'{ast.unparse(n)}' is not allowed in a rule. Combine conditions with and / or / not.")

    def name(self, name):
        if name in self.params:
            return self.params[name]
        if name in self.d.columns:
            return self.d[name]
        if name in INDICATORS:
            raise RuleError(f"'{name}' is an indicator, so it needs brackets, e.g. {name}() or {name}(14).")
        raise RuleError(f"Unknown name '{name}'.{_suggest(name, [*self.d.columns, *self.params])} "
                        f"Available: {', '.join([*self.d.columns, *self.params])}")

    def call(self, n):
        name = n.func.id.lower()
        if name == "symbol":
            if len(n.args) != 1 or not isinstance(n.args[0], ast.Constant) or not isinstance(n.args[0].value, str):
                raise RuleError('symbol() needs a ticker in quotes, e.g. symbol("SPY")')
            return self.symbol(self.d.index, n.args[0].value)
        if name not in INDICATORS:
            raise RuleError(f"Unknown indicator '{name}'.{_suggest(name, INDICATORS)}")
        fn = INDICATORS[name]
        args = [self.visit(a) for a in n.args]
        kwargs = {k.arg: self.visit(k.value) for k in n.keywords}
        first = next(iter(inspect.signature(fn).parameters), None)
        if first == "d":
            args.insert(0, self.d)
        elif first == "x" and "x" not in kwargs and not (args and isinstance(args[0], pd.Series)):
            args.insert(0, self.d["close"])
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            raise RuleError(f"Problem in '{ast.unparse(n)}': {e}") from e


def evaluate(rule, d, params=None, symbol=None):
    """Return a True/False series. Bars where an indicator has no value yet are False."""
    if not rule:
        return pd.Series(False, index=d.index)
    try:
        tree = ast.parse(rule.strip(), mode="eval").body
    except SyntaxError as e:
        raise RuleError(f"Can't read the rule \"{rule}\": {e.msg}") from e
    params = {k.lower(): v for k, v in (params or {}).items()}
    try:
        return _Evaluator(d, params, symbol).boolean(tree).fillna(False).astype(bool)
    except RuleError as e:
        raise RuleError(f'{e}\n    in rule: "{rule}"') from e


def _built_in(rule):
    names = {n.func.id.lower() for n in ast.walk(ast.parse(rule.strip(), mode="eval"))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    return all(n == "symbol" or INDICATORS[n].__module__.startswith("backtester.") for n in names)


def peeks_ahead(rule, d, params, symbol, full):
    """Re-run the rule with later bars hidden. If earlier signals change, it used the future.
    Built-in indicators are covered by the test suite, so only your own are checked here."""
    if _built_in(rule):
        return False
    for frac in (0.6, 0.85):
        k = int(len(d) * frac)
        if k > 2 and not evaluate(rule, d.iloc[:k], params, symbol).equals(full.iloc[:k]):
            return True
    return False


def level(rule, d, params=None, symbol=None, at_close=False):
    """Price for a buy_at / sell_at order. It has to be known before the bar trades.
    With at_close (stop_at) it is read when a bar closes, so it may use that bar but none after it."""
    if not rule:
        return None
    params = {k.lower(): v for k, v in (params or {}).items()}
    earlier = symbol if at_close or not symbol else lambda index, ticker: symbol(index, ticker).shift()

    def run(data):
        try:
            v = _Evaluator(data, params, earlier).visit(ast.parse(rule.strip(), mode="eval").body)
        except SyntaxError as e:
            raise RuleError(f"Can't read the price \"{rule}\": {e.msg}") from e
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = pd.Series(float(v), index=data.index)
        if not isinstance(v, pd.Series) or str(v.dtype) in ("bool", "boolean"):
            raise RuleError(f"\"{rule}\" must be a price, such as prev_session_high()")
        return v.astype(float)

    out = run(d)
    if at_close:
        for k in () if _built_in(rule) else (int(len(d) * 0.6), int(len(d) * 0.85)):
            if k > 2 and not np.allclose(run(d.iloc[:k]), out.iloc[:k], equal_nan=True):
                raise RuleError(f"\"{rule}\" uses future prices, so it can't be a stop.")
        return out
    # Give a few bars a wildly different outcome after the open. If the level moves, it relied on the bar itself.
    for k in np.unique(np.linspace(len(d) * 0.3, len(d) - 1, 6).astype(int)):
        cut = d.iloc[:k + 1].astype({c: float for c in ("high", "low", "close", "volume")})
        for c, factor in (("high", 10), ("low", 0.1), ("close", 7)):
            cut.iloc[-1, cut.columns.get_loc(c)] = cut["open"].iloc[-1] * factor
        cut.iloc[-1, cut.columns.get_loc("volume")] = cut["volume"].iloc[-1] * 10 + 1
        if not np.isclose(run(cut).iloc[-1], out.iloc[k], equal_nan=True):
            raise RuleError(f"\"{rule}\" isn't known until the bar closes, so an order can't wait there. "
                            f"Use the earlier value: prev({rule})")
    return out
