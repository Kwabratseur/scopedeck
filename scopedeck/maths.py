# SPDX-License-Identifier: GPL-3.0-or-later
"""Maths channels: a formula over channels, such as `ch1 * ch2` or `rms(ch1, 20m)`."""

import ast
import re
from dataclasses import replace

import numpy as np

from . import dsp
from .dsp import AnalysisError, Signal

PREFIX = {"G": 1e9, "M": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "µ": 1e-6, "n": 1e-9}
_NUMBER = re.compile(r"(?<![\w.])(\d+\.?\d*(?:[eE][-+]?\d+)?)([GMkmuµn])\b")
SOURCE = re.compile(r"(ch[1-4]|m[1-4]|r[1-4])\Z")


def _t(sig):
    return sig.t0 + np.arange(sig.y.size) * sig.dt


def _integrate(x):
    y = np.concatenate(([0.0], np.cumsum((x.y[1:] + x.y[:-1]) / 2))) * x.dt
    return replace(x, y=y, unit=x.unit + "s", step=0.0)


def _derivative(x):
    return replace(x, y=np.gradient(x.y, x.dt), unit=x.unit + "/s", step=0.0)


def _delay(x, seconds):
    return replace(x, t0=x.t0 + seconds)


# name: (function, number of extra numbers, label, formula to start from)
FUNCTIONS = {
    "abs": (dsp.absolute, 0, "Absolute value", "abs(ch1)"),
    "lowpass": (lambda x, f: dsp.lowpass(x, cutoff=f), 1, "Low-pass filter", "lowpass(ch1, 1k)"),
    "highpass": (lambda x, f: dsp.highpass(x, cutoff=f), 1, "High-pass filter", "highpass(ch1, 1k)"),
    "rms": (lambda x, w: dsp.rolling_rms(x, window=w), 1, "RMS over a moving window", "rms(ch1, 20m)"),
    "average": (lambda x, w: dsp.rolling_mean(x, window=w), 1, "Average over a moving window", "average(ch1, 20m)"),
    "integrate": (_integrate, 0, "Integral", "integrate(ch1)"),
    "derivative": (_derivative, 0, "Derivative", "derivative(ch1)"),
    "zero": (lambda x: dsp.zero(x, method="mean"), 0, "Remove the constant part", "zero(ch1)"),
    "delay": (_delay, 1, "Shift in time", "delay(ch1, 1m)"),
    "sqrt": (lambda x: replace(x, y=np.sqrt(np.clip(x.y, 0, None)), unit=f"√{x.unit}", step=0.0), 0, "Square root", "sqrt(ch1)"),
}
PRESETS = [("Sum", "ch1 + ch2"), ("Difference", "ch1 - ch2"), ("Product", "ch1 * ch2"), ("Ratio", "ch1 / ch2"),
           *((label, start) for _, _, label, start in FUNCTIONS.values())]


def parse(text):
    """Check a formula. Returns (syntax tree, names of the signals it uses)."""
    text = _NUMBER.sub(lambda m: repr(float(m[1]) * PREFIX[m[2]]), str(text).strip())
    if not text or len(text) > 300:
        raise ValueError("Type a formula, for example ch1 - ch2.")
    try:
        tree = ast.parse(text, mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise ValueError(f"This formula cannot be read: {text}") from None
    used = set()

    def number(node):
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return number(node.operand)
        return isinstance(node, ast.Constant) and type(node.value) in (int, float)

    def check(node):
        if number(node):
            return
        if isinstance(node, ast.Name):
            if not SOURCE.match(node.id):
                raise ValueError(f"{node.id} is not a signal. Use ch1 to ch4, m1 to m4 or r1 to r4.")
            used.add(node.id)
        elif isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            check(node.left)
            check(node.right)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            check(node.operand)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            if node.func.id not in FUNCTIONS:
                raise ValueError(f"There is no function {node.func.id}. Available: {', '.join(FUNCTIONS)}.")
            _, extra, _, start = FUNCTIONS[node.func.id]
            if len(node.args) != 1 + extra or not all(number(a) for a in node.args[1:]):
                raise ValueError(f"Write {node.func.id} like this: {start}")
            check(node.args[0])
        else:
            raise ValueError("A formula can use + - * /, brackets, numbers and the listed functions.")

    check(tree)
    if not used:
        raise ValueError("The formula does not use any signal.")
    return tree, used


def _pair(a, b):
    if a.dt == b.dt and a.t0 == b.t0 and a.y.size == b.y.size:
        return a.t0, a.dt, a.y, b.y
    return dsp._aligned(a, b)


def _unit(kind, a, b):
    if kind is ast.Mult:
        if not a or not b:
            return a or b
        return "W" if {a, b} == {"V", "A"} else a + "²" if a == b else f"{a}·{b}"
    if kind is ast.Div:
        if a == b:
            return ""
        return {("V", "A"): "Ω", ("W", "V"): "A", ("W", "A"): "V"}.get((a, b), f"{a or 1}/{b}" if b else a)
    return a if a == b or not b else b if not a else a


_OPS = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide}


def evaluate(tree, signals):
    """The formula as a Signal. Raises AnalysisError when a source is missing."""

    def ev(node):
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in signals:
                raise AnalysisError(f"{node.id.upper()} is not shown.")
            return signals[node.id]
        if isinstance(node, ast.UnaryOp):
            value = ev(node.operand)
            if isinstance(node.op, ast.UAdd):
                return value
            return replace(value, y=-value.y) if isinstance(value, Signal) else -value
        if isinstance(node, ast.Call):
            first = ev(node.args[0])
            if not isinstance(first, Signal):
                raise AnalysisError(f"{node.func.id} needs a signal.")
            return FUNCTIONS[node.func.id][0](first, *(ev(a) for a in node.args[1:]))
        a, b, func = ev(node.left), ev(node.right), _OPS[type(node.op)]
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            if isinstance(a, Signal) and isinstance(b, Signal):
                t0, dt, ya, yb = _pair(a, b)
                return Signal(t0, dt, _finite(func(ya, yb)), _unit(type(node.op), a.unit, b.unit))
            if isinstance(a, Signal):
                return replace(a, y=_finite(func(a.y, b)), step=0.0)
            if isinstance(b, Signal):
                unit = f"1/{b.unit}" if isinstance(node.op, ast.Div) and b.unit else b.unit
                return replace(b, y=_finite(func(a, b.y)), unit=unit, step=0.0)
            return float(_finite(np.array(func(a, b))))

    return ev(tree)


def _finite(y):
    """A division by zero leaves a gap at zero instead of an endless peak."""
    return np.where(np.isfinite(y), y, 0.0)
