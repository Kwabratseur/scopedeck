# SPDX-License-Identifier: GPL-3.0-or-later
"""Measuring blocks for repeating signals, switching contacts, charge and serial lines.

They use the same calculations as the scope view (meters.py) and the decoders (decode.py). Importing
this module adds them to MEASURE_OPS.
"""

import numpy as np

from . import decode, meters
from .dsp import AnalysisError, _levels, measure_op
from .meters import Shape

# -- repeating signals ----------------------------------------------------------


@measure_op(unit="%", spread="")
def duty(of):
    """Time above the middle as part of the period."""
    return meters.duty(Shape(of))


@measure_op(unit="s", spread="")
def high_time(of):
    return meters.high_time(Shape(of))


@measure_op(unit="s", spread="")
def low_time(of):
    return meters.low_time(Shape(of))


@measure_op(unit="s", spread="")
def jitter(of):
    """Standard deviation of the periods."""
    return meters.jitter(Shape(of))


@measure_op(unit="Hz", spread="")
def repeat_rate(of):
    """Average frequency over all full periods, with edge times worked out between samples."""
    return 1 / Shape(of).period


@measure_op(unit="Hz", spread="")
def burst_rate(of):
    """Frequency within bursts: pauses do not count."""
    edges = Shape(of).rising.middle
    if edges.size < 4:
        raise AnalysisError("There are too few edges for a frequency.")
    return 1 / np.median(np.diff(edges))


@measure_op()
def top_level(of):
    """The level the signal rests at when high, without overshoot."""
    return Shape(of).levels[1]


@measure_op()
def base_level(of):
    """The level the signal rests at when low, without undershoot."""
    return Shape(of).levels[0]


@measure_op(unit="%", spread="")
def pulse_overshoot(of):
    return meters.overshoot(Shape(of))


@measure_op(unit="%", spread="")
def pulse_undershoot(of):
    return meters.undershoot(Shape(of))


@measure_op(unit="s", spread="")
def edge_rise(of, *, part=0.1):
    """Mean duration of all rising edges, from `part` to 1 - `part` of the amplitude."""
    return meters.rise_time(Shape(of, part))


@measure_op(unit="s", spread="")
def edge_fall(of, *, part=0.1):
    return meters.fall_time(Shape(of, part))


# -- single events ----------------------------------------------------------------


def _passes(of, level):
    """Times at which the signal passes a level; without one, halfway between its begin and end."""
    if level is None:
        level = sum(_levels(of)) / 2
    return decode.Logic(of, level).edges


@measure_op(unit="s", spread="")
def first_crossing(of, *, level=None):
    times = _passes(of, level)
    if not times.size:
        raise AnalysisError("The signal does not switch in this recording.")
    return times[0]


@measure_op(unit="s", spread="")
def last_crossing(of, *, level=None):
    times = _passes(of, level)
    if not times.size:
        raise AnalysisError("The signal does not switch in this recording.")
    return times[-1]


@measure_op(unit="", spread="")
def crossings(of, *, level=None):
    """How often the signal passes a level. Noise does not count."""
    return _passes(of, level).size


@measure_op(unit="s", spread="")
def longest_below(of, *, level):
    """Longest uninterrupted time below a level."""
    edge = np.diff(np.concatenate(([0], (of.y < level).astype(np.int8), [0])))
    runs = np.flatnonzero(edge == -1) - np.flatnonzero(edge == 1)
    return (runs.max() if runs.size else 0) * of.dt


@measure_op(unit="s", spread="")
def recovery_time(of, *, band):
    """Time from the trigger until the signal stays within ± band (in V or A) of its end level."""
    after = of.cut(0, None)
    end = after.y[-max(2, after.y.size // 10):].mean()
    out = np.flatnonzero(np.abs(after.y - end) > band)
    return (out[-1] + 1) * after.dt if out.size else 0.0


@measure_op(unit="times second", spread="gain only")
def integral(of):
    """Area under the signal. For a current in A this is the charge in As."""
    return of.y.sum() * of.dt


# -- serial lines -------------------------------------------------------------------


@measure_op(unit="baud", spread="")
def bit_rate(of):
    """Real bit rate of a serial line, from the distances between its edges."""
    return 1 / decode.bit_time(decode.Logic(of))
