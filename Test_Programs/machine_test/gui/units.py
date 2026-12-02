"""
units.py -- the GUI's units per axis.

Gantry axes (STEPS_PER_MM in axes.py: X, Y, Z1, Z2, PUMP) are shown, typed and stored in
MILLIMETRES (positions, MOVE/GOTO values) and MM/S (speeds). Everything else stays in steps.
The firmware always works in steps: convert with to_steps() / to_sps() right before sending.
"""

from axes import MAX_SPEED, STEPS_PER_MM

LIMIT_STEPS = 10_000_000


def is_mm(axis) -> bool:
    return axis in STEPS_PER_MM


def spm(axis) -> float:
    """steps per user unit (steps/mm, or 1 for a steps axis)."""
    return STEPS_PER_MM.get(axis, 1.0)


def to_steps(axis, value) -> int:
    """A position / distance in the axis' unit -> steps."""
    return int(round(float(value) * spm(axis)))


def from_steps(axis, steps):
    """Steps -> the axis' unit (mm rounded to 0.001, or int steps)."""
    return round(steps / spm(axis), 3) if is_mm(axis) else int(steps)


def to_sps(axis, speed) -> int:
    """A speed in the axis' unit (mm/s or steps/s) -> steps/s."""
    return int(round(float(speed) * spm(axis)))


def speed_limits(axis):
    """(min, max) speed in the axis' unit: 1 step/s .. the firmware's MAX_SPEED."""
    return 1.0 / spm(axis), MAX_SPEED / spm(axis)


def pos_limit(axis) -> float:
    return LIMIT_STEPS / spm(axis)


def unit(axis) -> str:
    return "mm" if is_mm(axis) else "steps"


def speed_unit(axis) -> str:
    return "mm/s" if is_mm(axis) else "steps/s"


def number(axis, text):
    """Parse a typed value: float for mm axes, int for steps axes. None if invalid."""
    try:
        v = float(str(text).strip().replace(",", "."))
    except ValueError:
        return None
    return round(v, 3) if is_mm(axis) else int(round(v))


def fmt(axis, value) -> str:
    """A value for display: '12.5' (mm, no trailing zeros) or '1250' (steps)."""
    if value is None or value == "":
        return "–"
    if is_mm(axis):
        return f"{float(value):.3f}".rstrip("0").rstrip(".")
    return str(int(value))


def fmt_signed(axis, value) -> str:
    s = fmt(axis, value)
    return s if s.startswith("-") or s == "–" else "+" + s


def speed_ok(axis, v) -> bool:
    lo, hi = speed_limits(axis)
    return v is not None and lo - 1e-9 <= float(v) <= hi + 1e-9
