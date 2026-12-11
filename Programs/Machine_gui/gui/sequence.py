"""
sequence.py -- sequences (queues of steps) for one page.

A sequence is a list of rows. Every row belongs to a STEP (1, 2, 3 ...):
    - all rows with the same step number start AT THE SAME TIME;
    - the next step starts when EVERY row of the current step has finished.

Row actions:
    MOVE  <axis>  <steps>  <speed>     move steps RELATIVE to where it is (+ fwd, - back)
    GOTO  <axis>  <pos>    <speed>     go to ABSOLUTE position pos (0 = home); already there = hold.
                                       Or a NAMED position (column "position", e.g.
                                       "Tray 1 position"): looked up in positions.json
                                       when the row runs
    HOME  <axis>  -        <speed>     home at that speed, done at HOMED
    HOMEPOS <axis> -       -           home, then move the "After home" steps at the "After home"
                                       speed. Uses the values in that axis' PANEL at run time,
                                       so changing the panel changes every sequence (axes with
                                       home_pos in axes.py, e.g. the tray collector)
    WAIT  -       <ms>     -           pause (in a step with moves: the step lasts at least this long)
    SERVO <servo> <deg>    -           turn a servo (e.g. TUBE) to an angle; done after the
                                       firmware's estimated travel time (pages with a servo).
                                       Or a NAMED servo position ("TubeOpener Open")
    ROD   <rod>   EXT|RET  -           run a continuous servo (the gripper rod) the extend /
                                       retract way for the TIME and speed in its PANEL (read
                                       when the row runs, like HOMEPOS); done at ROD DONE
    LID   <lid>   OPEN|CLOSE -         centrifuge lid: open (press Open, then motor to the open
                                       switch) / close (motor to the closed switch); timeout
                                       from the lid PANEL; done at LID DONE. Refused while the
                                       gantry is in the lid's danger zone (or X / Y unknown)
    CLEARZONE -   -        <speed>     position column = a DANGER_ZONES name: if X / Y are
                                       inside that rectangle, X + Y go to its exit point
                                       (arriving together); outside = nothing. Uses X and Y
    ARC   -       <deg> | hole N  <mm/s>  position column = an ARCS name (the centrifuge rotor):
                                       drag around the circle in short X + Y pieces, slowly
                                       ("360" = the index; "hole 5" = turn the rotor until hole
                                       5 is at the window, from the hole the GUI remembers).
                                       Must be alone in its step; uses X and Y

Named positions can also be a NUMBER in a gantry group: "Pipette tip 17" (positions.py
calculates it from 3 taught numbers). On the gantry page, ticking X/Y/Z1/Z2 adds one GOTO
row per ticked axis to the same step.

One axis can appear only once per step.

Saved / loaded as CSV with the header:  step,action,axis,steps,speed,position
(files without "position" load fine: every GOTO is then a manual number)
Older files without a "step" column still load: every row then gets its own step,
so they run exactly as before (one row after another).
"""

import csv
import math
import os
import re
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import units

from axes import (AXES, APPROACH_KINDS, ARCS, COLLECT_SPEED_AXES, DANGER_ZONES, GANTRY_AXES,
                  LIDS, MAX_SPEED, POSITION_RENAMES, RODS, SERVOS, canonical_name)
from positions import N_TOKEN, apply_n, lid_move_refused, uses_n, zone_state

COLLECT = "collect"          # row speed = the axis' "Wait -> collect" default speed (tray axes)
DEFAULT = "default"          # row speed = the axis' default move / home speed (NOT the position's)
SYNC = "sync"                # row speed = calculated: all sync rows of the step ARRIVE TOGETHER
# The speed choices next to "auto" in the editor -> what the row stores as its speed.
# "" (position speed) is the original auto: the position's own speed, else the default.
AUTO_KINDS = {"default speed": DEFAULT, "arrive together": SYNC, "position speed": "",
              "wait→collect": COLLECT}
AUTO_LABELS = {DEFAULT: "dflt", "": "auto", COLLECT: "w→c", SYNC: "sync"}   # table labels


# "sync <speed>" (typed in the Speed field, e.g. "sync 16"): arrive together like "sync", but
# with that speed instead of the default: the axis with the longest move runs at it, the
# others are slowed down to arrive at the same moment.
def sync_number(speed):
    """'sync 16' -> 16.0; anything else (also plain 'sync') -> None."""
    if isinstance(speed, str) and speed.lower().startswith(SYNC + " "):
        try:
            return float(speed.split()[1])
        except (IndexError, ValueError):
            return None
    return None


# "sync lead": the step's LEAD at the "auto" speed: the named position's own speed if it has
# one (e.g. the tray positions), else the axis' DEFAULT move speed. Looked up when it runs, so
# changing it changes every sequence; no new file version needed (2026-12-03)
SYNC_LEAD = "sync lead"


def is_lead(speed):
    """A lead of an arrive-together step: 'sync 16' (fixed speed) or 'sync lead' (default)."""
    return speed == SYNC_LEAD or sync_number(speed) is not None


def is_sync(speed):
    return speed == SYNC or is_lead(speed)


def plan_sync(items):
    """Arrive together. items: [{"dist": steps, "lead": steps/s or None, "dflt": steps/s or
    None}] for the sync rows of one step. Returns [steps/s or None] (None = doesn't move).
    - Rows WITH a speed ('sync 16') LEAD: the time is the longest of their dist / speed.
    - Rows WITHOUT one ('sync') FOLLOW: their speed is calculated (their own default doesn't
      count). With no lead in the step, every row's default speed counts (the old rule).
    - Nobody may go faster than MAX_SPEED: then the whole step is slowed down instead."""
    moving = [i for i in items if i["dist"]]
    if not moving:
        return [None] * len(items)
    leads = [i for i in moving if i["lead"]]
    times = [i["dist"] / (i["lead"] or i["dflt"]) for i in (leads or moving)
             if (i["lead"] or i["dflt"])]
    t = max(times + [i["dist"] / MAX_SPEED for i in moving])
    return [max(1, int(round(i["dist"] / t))) if i["dist"] else None for i in items]

ALL_ACTIONS = ["MOVE", "GOTO", "HOME", "HOMEPOS", "WAIT", "SERVO", "ROD", "LID", "CLEARZONE",
               "ARC", "CAMERA"]
# CAMERA LINE (user, 2026-12-07): a picture of the tube at the camera, its liquid line, and
# 'Camera pipetting depth' worked out from it; a pop-up shows it (no waiting) until CAMERA CLOSE
CAMERA_WHAT = "LINE"
# CAMERA CLOSE (user, 2026-12-07): the pop-up stays open while the pipette works and this row
# closes it (e.g. once the pipette is back at the tube entry); it can share a step
CAMERA_CLOSE = "CLOSE"
# CAMERA TIP (user, 2026-12-07, for the show): a picture of the pipette tip -> the Camera
# tab's tip analysis -> a CLEAR (green) / NOT CLEAR (red) flag in the pop-up, no waiting
CAMERA_TIP = "TIP"
# CAMERA SURFACE (user, 2026-12-07, the show): a picture -> the liquid's TOP line -> the sips
# 'Camera sip N' (N x 5 mm below it); its pop-up stays like TIP's
CAMERA_SURFACE = "SURFACE"
CAMERA_WHATS = (CAMERA_WHAT, CAMERA_TIP, CAMERA_SURFACE, CAMERA_CLOSE)
CAMERA_TEXT = {CAMERA_WHAT: "picture -> liquid line -> Camera pipetting depth",
               CAMERA_TIP: "picture of the tip -> tip analysis (CLEAR / NOT CLEAR)",
               CAMERA_SURFACE: "picture -> the liquid's top line -> Camera sip 1, 2, ...",
               CAMERA_CLOSE: "close the camera pop-up"}


def _camera_what(r):
    return (r.get("position") or CAMERA_WHAT).upper()


def _is_picture(r):
    """A CAMERA row that takes a picture (LINE / TIP; not CLOSE): alone in its step."""
    return r["action"] == "CAMERA" and _camera_what(r) != CAMERA_CLOSE


def folder_order(name):
    """Sort key for folder trees: A-Z (any case), a folder named '...outdated...' last
    (user, 2026-12-07: 'Outdated building blocks' at the bottom)."""
    return ("outdated" in name.lower(), name.lower())


XY_ACTIONS = ("CLEARZONE", "ARC")    # no axis column: they drive X and Y (centrifuge, 2026-12-05)
MANUAL = "Manual"            # GOTO with a typed number instead of a named position
ROD_WAYS = {"EXT": "Extend", "RET": "Retract"}     # ROD rows: steps column -> editor text
LID_WAYS = {"OPEN": "Open", "CLOSE": "Close"}      # LID rows (centrifuge lid)
WAYS = {"ROD": ROD_WAYS, "LID": LID_WAYS}          # actions whose "steps" is a word
DEVICES = {"ROD": RODS, "LID": LIDS}               # ... and the devices they drive


def page_actions(axes, servos):
    """The actions offered on a page: HOMEPOS only with a home_pos axis, SERVO only with an
    angle servo, ROD / LID only with a rod / lid. `servos` = the page's servos, rods, lids."""
    return [a for a in ALL_ACTIONS
            if (a != "HOMEPOS" or homepos_axes(axes))
            and (a != "SERVO" or any(s in SERVOS for s in servos))
            and (a not in DEVICES or any(s in DEVICES[a] for s in servos))
            and (a not in XY_ACTIONS or ("X" in axes and "Y" in axes))
            and (a != "CAMERA" or ("X" in axes and "Z1" in axes))]


def row_axes(r):
    """The axes / devices a row uses (CLEARZONE and ARC: X and Y)."""
    if r.get("action") in XY_ACTIONS:
        return ("X", "Y")
    return (r["axis"],) if r.get("axis") else ()


def homepos_axes(axes):
    return [a for a in axes if AXES[a].get("home_pos")]
CSV_FIELDS = ["step", "action", "axis", "steps", "speed", "position"]
REQUIRED_FIELDS = ["action", "axis", "steps", "speed"]     # "step", "position": optional
SEQ_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sequences")
MAX_STEP = 9999


def check_row(row: dict, allowed_axes, default_step: int = 1, allowed_servos=(),
              positions=None) -> dict:
    """Validate one row (strings or numbers). Returns a clean dict or raises ValueError.

    A GOTO row can name a position ("position" column, e.g. "Tray 1 position")
    instead of a number; "" or "Manual" = the number in "steps". With a
    PositionStore in `positions`, the name must exist for that axis."""
    name = str(row.get("position", "") or "").strip()
    if name.lower() == "manual":
        name = ""
    action = str(row.get("action", "")).strip().upper()
    if action in XY_ACTIONS:
        return _check_xy_row(row, allowed_axes, default_step)
    if action == "CAMERA":                         # no axis: the camera's liquid line
        what = (name or CAMERA_WHAT).upper()
        if what not in CAMERA_WHATS:
            raise ValueError(f"CAMERA needs {', '.join(CAMERA_WHATS)} in the position column")
        return dict(step=_row_step(row, default_step), action="CAMERA", axis="", steps="",
                    speed="", position=what)
    if name and action in ("GOTO", "SERVO"):
        axis = str(row.get("axis", "") or "").strip().upper()
        name = canonical_name(axis, name)          # "Gripper Open" -> "Open" (renamed names)
        dummy = str(SERVOS[axis]["min"]) if action == "SERVO" and axis in SERVOS else "0"
        base = _check_row(dict(row, steps=dummy), allowed_axes, default_step, allowed_servos)
        if positions is not None and N_TOKEN in name:
            nums = positions.n_numbers(name)
            if not nums or not positions.has(axis, name.replace(N_TOKEN, str(nums[0]))):
                raise ValueError(f"position '{name}': {N_TOKEN} needs a numbered group "
                                 "(e.g. 'Tray tube position {n} entry')")
        elif positions is not None and not positions.has(axis, name):
            raise ValueError(f"position '{name}' is not in the {axis} position list "
                             "(add it in Positions first)")
        # a named GOTO may carry an OFFSET in the steps column (mm / steps): position + offset
        offset = ""
        off_s = str(row.get("steps", "") or "").strip()
        if action == "GOTO" and off_s not in ("", "0", "0.0"):
            offset = units.number(axis, off_s)
            if offset is None or abs(offset) > units.pos_limit(axis):
                raise ValueError(f"the offset must be a number ({units.unit(axis)})")
        return dict(base, steps=offset, position=name)
    if name:
        raise ValueError(f"only GOTO and SERVO rows can use a named position ('{name}')")
    return dict(_check_row(row, allowed_axes, default_step, allowed_servos), position="")


def _row_step(row, default_step):
    step_s = str(row.get("step", "") or "").strip()
    try:
        step = int(float(step_s)) if step_s else int(default_step)
    except ValueError:
        raise ValueError(f"step must be a whole number, not '{step_s}'") from None
    if not 1 <= step <= MAX_STEP:
        raise ValueError(f"step must be 1-{MAX_STEP}")
    return step


def _check_xy_row(row: dict, allowed_axes, default_step: int = 1) -> dict:
    """CLEARZONE / ARC rows: no axis, the position column names the zone / the circle."""
    action = str(row.get("action", "")).strip().upper()
    step = _row_step(row, default_step)
    if "X" not in allowed_axes or "Y" not in allowed_axes:
        raise ValueError(f"{action} needs X and Y on this page")
    name = str(row.get("position", "") or "").strip()
    steps_s = str(row.get("steps", "") or "").strip()
    speed_s = str(row.get("speed", "") or "").strip()
    lo, hi = units.speed_limits("X")
    if action == "CLEARZONE":
        if name not in DANGER_ZONES:
            raise ValueError(f"CLEARZONE needs a danger zone in the position column "
                             f"({', '.join(DANGER_ZONES)})")
        if speed_s == "" or speed_s.lower() in ("auto", DEFAULT, "dflt"):
            speed = DEFAULT
        else:
            speed = units.number("X", speed_s)
            if not units.speed_ok("X", speed):
                raise ValueError(f"CLEARZONE speed must be {units.fmt('X', lo)}-"
                                 f"{units.fmt('X', hi)} mm/s (or default)")
        return dict(step=step, action=action, axis="", steps="", speed=speed, position=name)
    if name not in ARCS:
        raise ValueError(f"ARC needs a circle in the position column ({', '.join(ARCS)})")
    holes = ARCS[name]["holes"]
    low = steps_s.lower()
    if low.startswith("hole") and low[4:].strip(" :#") in ("n", N_TOKEN):
        steps = f"hole {N_TOKEN}"                     # the hole = N, chosen at run time
    elif low.startswith("hole"):
        try:
            n = int(low[4:].strip(" :#"))
        except ValueError:
            n = 0
        if not 1 <= n <= holes:
            raise ValueError(f"ARC 'hole N' needs N = 1-{holes} (or hole n)")
        steps = f"hole {n}"
    else:
        try:
            deg = float(steps_s.replace(",", "."))
        except ValueError:
            raise ValueError("ARC needs degrees (e.g. 360) or 'hole N' in the value column") from None
        if not 0 < deg <= 3600:
            raise ValueError("ARC needs 1-3600 degrees")
        steps = int(deg) if deg == int(deg) else deg
    if speed_s == "" or speed_s.lower() in ("auto", DEFAULT, "dflt"):
        speed = ""                                    # the circle's own speed (ARCS)
    else:
        speed = units.number("X", speed_s)
        if not units.speed_ok("X", speed):
            raise ValueError(f"ARC speed must be {units.fmt('X', lo)}-{units.fmt('X', hi)} mm/s "
                             "along the circle (empty = the circle's own)")
    return dict(step=step, action="ARC", axis="", steps=steps, speed=speed, position=name)


def _check_row(row: dict, allowed_axes, default_step: int = 1, allowed_servos=()) -> dict:
    """check_row without named positions."""
    action = str(row.get("action", "")).strip().upper()
    axis = str(row.get("axis", "") or "").strip().upper()
    steps_s = str(row.get("steps", "") or "").strip()
    speed_s = str(row.get("speed", "") or "").strip()
    step_s = str(row.get("step", "") or "").strip()
    try:
        step = int(float(step_s)) if step_s else int(default_step)
    except ValueError:
        raise ValueError(f"step must be a whole number, not '{step_s}'") from None
    if not 1 <= step <= MAX_STEP:
        raise ValueError(f"step must be 1-{MAX_STEP}")
    if action not in ALL_ACTIONS:
        raise ValueError(f"unknown action '{action}' (use {', '.join(ALL_ACTIONS)})")
    if action == "HOMEPOS":
        ok = homepos_axes([a for a in allowed_axes if a in AXES])
        if axis not in ok:
            raise ValueError(f"HOMEPOS needs an axis with 'Home + position' on this page "
                             f"({', '.join(ok) or 'none'})")
        # steps / speed stay empty: they come from the axis panel when the row runs
        return dict(step=step, action="HOMEPOS", axis=axis, steps="", speed="")
    if action in WAYS:                                    # ROD / LID: a word, not a number
        if axis not in allowed_servos or axis not in DEVICES[action]:
            have = [s for s in allowed_servos if s in DEVICES[action]]
            raise ValueError(f"{action} needs a {action.lower()} on this page "
                             f"({', '.join(have) or 'none'})")
        word = steps_s.upper()
        word = {v.upper(): k for k, v in WAYS[action].items()}.get(word, word)  # "Open" -> OPEN
        if word not in WAYS[action]:
            raise ValueError(f"{action} needs {' or '.join(WAYS[action])} in the steps column")
        # time / speed / timeout come from the device's panel when the row runs
        return dict(step=step, action=action, axis=axis, steps=word, speed="")
    try:
        if action == "SERVO":
            if axis not in allowed_servos or axis not in SERVOS:
                where = ", ".join(allowed_servos) if allowed_servos else "none on this page"
                raise ValueError(f"servo '{axis}' is not on this page ({where})")
            lo, hi = SERVOS[axis]["min"], SERVOS[axis]["max"]
            deg = int(float(steps_s))
            if not lo <= deg <= hi:
                raise ValueError(f"SERVO {axis} needs an angle {lo}-{hi} in the steps column")
            return dict(step=step, action="SERVO", axis=axis, steps=deg, speed="")
        if action == "WAIT":
            ms = int(float(steps_s or 0))
            if not 1 <= ms <= 3_600_000:
                raise ValueError("WAIT needs 1-3600000 ms in the steps column")
            return dict(step=step, action="WAIT", axis="", steps=ms, speed="")
        if axis not in allowed_axes:
            raise ValueError(f"axis '{axis}' is not on this page ({', '.join(allowed_axes)})")
        if speed_s == "" or speed_s.lower() == "auto":
            speed = ""                      # auto: position speed / default speed, at run time
        elif speed_s.lower() in (DEFAULT, "dflt"):
            if action not in SPEED_ACTIONS:
                raise ValueError("speed 'default' is only for MOVE / GOTO / HOME rows")
            speed = DEFAULT                 # the axis' default speed, at run time
        elif speed_s.lower() in (COLLECT, "wait->collect", "wait→collect"):
            if action not in ("MOVE", "GOTO") or axis not in COLLECT_SPEED_AXES:
                raise ValueError("speed 'collect' (wait → collect) is only for MOVE / GOTO rows of "
                                 f"{', '.join(COLLECT_SPEED_AXES)}")
            speed = COLLECT                 # the axis' "Wait -> collect" default, at run time
        elif speed_s.lower() in (SYNC_LEAD, "sync default", "sync dflt"):
            if action not in ("MOVE", "GOTO"):
                raise ValueError("speed 'sync' (arrive together) is only for MOVE / GOTO rows")
            speed = SYNC_LEAD                   # lead at the axis' default speed (run time)
        elif speed_s.lower().startswith(SYNC) and speed_s.lower() != SYNC:
            if action not in ("MOVE", "GOTO"):
                raise ValueError("speed 'sync' (arrive together) is only for MOVE / GOTO rows")
            v = units.number(axis, speed_s[len(SYNC):].strip(" :"))
            if v is None or not units.speed_ok(axis, v):
                lo, hi = units.speed_limits(axis)
                raise ValueError(f"'sync <speed>': the speed must be {units.fmt(axis, lo)}-"
                                 f"{units.fmt(axis, hi)} {units.speed_unit(axis)}, e.g. 'sync 16'")
            speed = f"{SYNC} {units.fmt(axis, v)}"   # arrive together, longest move at v
        elif speed_s.lower() == SYNC:
            if action not in ("MOVE", "GOTO"):
                raise ValueError("speed 'sync' (arrive together) is only for MOVE / GOTO rows")
            speed = SYNC                    # calculated so the step's sync rows end together
        else:
            speed = units.number(axis, speed_s)        # mm/s on the gantry, steps/s otherwise
            if not units.speed_ok(axis, speed):
                lo, hi = units.speed_limits(axis)
                raise ValueError(f"speed must be {units.fmt(axis, lo)}-{units.fmt(axis, hi)} "
                                 f"{units.speed_unit(axis)} (or empty = auto)")
        if action == "HOME":
            return dict(step=step, action="HOME", axis=axis, steps="", speed=speed)
        steps = units.number(axis, steps_s or 0)       # mm on the gantry, steps otherwise
        if steps is None:
            raise ValueError("could not convert")
    except ValueError as exc:
        if "could not convert" in str(exc) or "invalid literal" in str(exc):
            raise ValueError("steps and speed must be numbers") from None
        raise
    lim = units.pos_limit(axis)
    if action == "GOTO":
        if abs(steps) > lim:
            raise ValueError(f"GOTO needs a position between -{units.fmt(axis, lim)} and "
                             f"{units.fmt(axis, lim)} {units.unit(axis)}")
        return dict(step=step, action="GOTO", axis=axis, steps=steps, speed=speed)
    if steps == 0 or abs(steps) > lim:
        raise ValueError(f"MOVE needs a distance between -{units.fmt(axis, lim)} and "
                         f"{units.fmt(axis, lim)} {units.unit(axis)} (not 0)")
    return dict(step=step, action="MOVE", axis=axis, steps=steps, speed=speed)


SPEED_ACTIONS = ("MOVE", "GOTO", "HOME")       # actions whose speed can be "auto"


def resolve_speed(app, row):
    """The speed a MOVE / GOTO / HOME row runs at: its own number, or 'auto' =
    the named position's speed -> the sequence default (home / move speed) -> the axis
    panel's Speed / Home speed. Returns (speed or None, where it came from), in the axis'
    unit (mm/s on the gantry). 'sync' returns the default speed: the runner then slows the
    shorter moves down so that all sync rows of the step arrive together."""
    ax, store = row["axis"], getattr(app, "positions", None)
    speed = row.get("speed")
    if sync_number(speed) is not None:      # "sync 16": that speed (the runner syncs it)
        return sync_number(speed), "row"
    if speed == SYNC:
        speed = DEFAULT
    if speed == SYNC_LEAD:                  # the lead: like "auto" = the position's own speed
        speed = ""                          # (tray positions have one), else the default
    if speed == COLLECT:                    # "wait -> collect": its own default, else default
        s = store.get_default(ax, "collect_speed") if store else None
        if s:
            return s, "collect"
        speed = DEFAULT
    if speed not in ("", None, DEFAULT):
        return speed, "row"
    if speed == "" and store and row["action"] == "GOTO" and row.get("position"):
        s = store.get_speed(ax, row["position"])   # only the original auto uses this
        if s:
            return s, "position"
    kind = "home_speed" if row["action"] == "HOME" else "move_speed"
    if store:
        s = store.get_default(ax, kind)
        if s:
            return s, "default"
    panel = app.panels.get(ax)
    if panel:
        var = panel.home_speed_var if row["action"] == "HOME" else panel.speed_var
        s = units.number(ax, var.get())
        if units.speed_ok(ax, s):
            return s, "panel"
    return None, ""


def check_sequence(rows):
    """Whole-sequence rule: an axis can only be used once in the same step."""
    seen = {}
    for r in rows:
        for ax in row_axes(r):
            key = (r["step"], ax)
            if key in seen:
                xy = " (CLEARZONE and ARC use X and Y)" if r["action"] in XY_ACTIONS or \
                    seen[key] in XY_ACTIONS else ""
                raise ValueError(f"{ax} is used twice in step {r['step']}{xy}. One axis can do "
                                 "only one thing per step: put the second one in another step.")
            seen[key] = r["action"]
    for st, grp in group_rows(rows):
        if any(r["action"] == "ARC" for r in grp) and len(grp) > 1:
            raise ValueError(f"step {st}: an ARC must be alone in its step")
        if any(_is_picture(r) for r in grp) and len(grp) > 1:
            raise ValueError(f"step {st}: a CAMERA LINE / TIP row must be alone in its step")


def moves_to_gotos(rows):
    """Turn relative MOVE rows into absolute GOTO rows with the same motion.

    The absolute position of an axis is known from its last HOME (= 0) or GOTO in
    the sequence. A MOVE before the axis is homed in the sequence has no known
    start, so it stays a MOVE. Returns (new_rows, converted_count, unknown_axes).
    """
    pos, out, n, unknown = {}, [], 0, set()
    for r in sort_rows(rows):                 # one axis per step, so step order is enough
        r = dict(r)
        ax, act = r["axis"], r["action"]
        if act == "HOME":
            pos[ax] = 0
        elif act == "HOMEPOS":
            pos.pop(ax, None)       # ends at the panel's "after home" steps: may change later
        elif act == "GOTO" and r.get("position"):
            pos.pop(ax, None)       # named: its value can be changed later in Positions
        elif act == "GOTO":
            pos[ax] = r["steps"]
        elif act == "MOVE":
            if ax in pos:
                pos[ax] += r["steps"]
                r["action"], r["steps"] = "GOTO", pos[ax]
                n += 1
            else:
                unknown.add(ax)
        out.append(r)
    return out, n, sorted(unknown)


def sort_rows(rows):
    """Rows ordered by step (stable: the order inside a step is kept)."""
    return sorted(rows, key=lambda r: r["step"])


def group_rows(rows):
    """[(step_number, [rows...]), ...] in step order."""
    groups = []
    for r in sort_rows(rows):
        if groups and groups[-1][0] == r["step"]:
            groups[-1][1].append(r)
        else:
            groups.append((r["step"], [r]))
    return groups


class SequenceRunner:
    """Runs one step at a time; all rows of a step run together.
    The main window feeds it the axis replies (on_reply)."""

    def __init__(self, app, rows, repeat=1, on_step=None, on_finish=None):
        self.app = app
        # rows without a "step" (e.g. Home all) run one after another
        rows = [dict(r, step=r.get("step") or i + 1) for i, r in enumerate(rows)]
        self.rows = rows
        self.groups = group_rows(rows)
        self.repeat = max(1, repeat)
        self.on_step = on_step or (lambda gi, step, rows, rep: None)
        self.on_finish = on_finish or (lambda msg, ok: None)
        self.running = False
        self.pending = {}            # axis -> "DONE" | "HOMED"   (still busy in this step)
        self.followups = {}          # axis -> (steps, speed): HOMEPOS move after the homing
        self.waits = {}              # row index -> after() id of WAIT rows still counting
        self.gi = 0                  # index of the current step group
        self.rep = 1
        self.arc = None              # an ARC being driven: {name, chords, end_hole}
        self.camera_busy = False     # a CAMERA row: picture + pop-up still open
        self.camera_shown = False    # this runner opened the camera pop-up (closed at its end)

    def start(self):
        if not self.groups:
            self.on_finish("Nothing to run", False)
            return
        self.running = True
        self.gi, self.rep = 0, 1
        self.app.add_runner(self)
        skip = self.already_there()
        if skip:                                  # finished at once (after this call returns)
            self.app.root.after(0, lambda: self.running and self._finish(skip, True))
            return
        self._start_group()

    def already_there(self):
        """A 'go to hole N' sequence (ONE ARC row 'hole N') while hole N is already at the
        window: the whole sequence is skipped, no lift, no rod (user, 2026-12-06).
        Returns the message, or None. Unknown rotor = not skipped (the ARC stops as before)."""
        store = getattr(self.app, "positions", None)
        arcs = [r for r in self.rows if r.get("action") == "ARC"]
        if store is None or len(arcs) != 1:
            return None
        m = re.fullmatch(r"hole\s*(\d+)", str(arcs[0].get("steps", "")).strip())
        if not m:
            return None
        if store.rotor.get(arcs[0].get("position")) != int(m.group(1)):
            return None
        return f"Skipped: hole {m.group(1)} is already at the window (nothing moved)"

    def _start_group(self):
        if not self.running:
            return
        if self.gi >= len(self.groups):
            self.rep += 1
            if self.rep > self.repeat:
                self._finish("Finished ✔", True)
                return
            self.gi = 0
        step, rows = self.groups[self.gi]
        self.on_step(self.gi, step, rows, self.rep)
        self.pending, self.waits, self.followups = {}, {}, {}
        rows = list(rows)
        for row in [r for r in rows if r["action"] == "CLEARZONE"]:   # where is the gantry NOW
            state, why = zone_state(self.app, row["position"])
            if state not in ("inside", "outside"):
                self._finish(f"Stopped: CLEARZONE: {why}", False)
                return
            rows.remove(row)
            if state == "inside":                    # -> the exit point, arriving together
                ex = DANGER_ZONES[row["position"]]["exit"]
                lead = SYNC_LEAD if row["speed"] in ("", DEFAULT) else \
                    f"{SYNC} {units.fmt('X', row['speed'])}"
                rows += [dict(step=row["step"], action="GOTO", axis="X", steps="", speed=lead,
                              position=ex),
                         dict(step=row["step"], action="GOTO", axis="Y", steps="", speed=SYNC,
                              position=ex)]
        arcs = [r for r in rows if r["action"] == "ARC"]
        if arcs:                                     # alone in its step: chord after chord
            try:
                self.arc = self._plan_arc(arcs[0])
            except ValueError as exc:
                self._finish(f"Stopped: ARC {arcs[0]['position']}: {exc}", False)
                return
            self._next_chord()
            return
        if any(r["action"] == "CAMERA" and not _is_picture(r) for r in rows):   # CAMERA CLOSE
            cp = getattr(self.app, "camera_page", None)
            if cp is not None:
                cp.close_line_popup()
            rows = [r for r in rows if r["action"] != "CAMERA"]
            if not rows:
                self.app.root.after(0, self._check_group_done)
                return
        pics = [r for r in rows if _is_picture(r)]
        if pics:                            # alone in its step: picture + pop-up
            cp = getattr(self.app, "camera_page", None)
            if cp is None:
                self._finish("Stopped: CAMERA: there is no Camera tab", False)
                return
            self.camera_busy = True
            # a LINE pop-up closes at the end of this sequence; a TIP pop-up stays open until
            # a CAMERA CLOSE row (user, 2026-12-07: the show talks from it until the tip is
            # dismounted, in another block), the next picture or its X
            self.camera_shown = _camera_what(pics[0]) not in (CAMERA_TIP, CAMERA_SURFACE)
            if _camera_what(pics[0]) == CAMERA_TIP:
                cp.take_tip(self._camera_done)
            elif _camera_what(pics[0]) == CAMERA_SURFACE:
                cp.take_line(self._camera_done, surface=True)
            else:
                cp.take_line(self._camera_done)
            return
        for row in rows:                                  # HOMEPOS: read the panel values now
            if row["action"] == "HOMEPOS":
                panel = self.app.panels.get(row["axis"])
                vals = panel.home_pos_values(quiet=True) if panel else None
                if vals is None:
                    hp = AXES.get(row["axis"], {}).get("home_pos")
                    self._finish(f"Stopped: {row['axis']} 'Home + position': "
                                 + (f"position '{hp}' or the Home speed is not set"
                                    if isinstance(hp, str) else "the panel values are not valid"),
                                 False)
                    return
                row["_vals"] = vals
            elif row["action"] == "ROD":                  # time / speed from the rod panel now
                panel = getattr(self.app, "rod_panels", {}).get(row["axis"])
                vals = panel.run_values(row["steps"], quiet=True) if panel else None
                if vals is None:
                    self._finish(f"Stopped: {row['axis']} time / speed in its panel are not "
                                 "valid", False)
                    return
                row["_rod"] = vals
            elif row["action"] == "LID":                  # timeout from the lid panel now
                why = lid_move_refused(self.app, row["axis"])
                if why:
                    self._finish(f"Stopped: lid {row['steps'].lower()} refused: {why}", False)
                    return
                panel = getattr(self.app, "lid_panels", {}).get(row["axis"])
                ms = panel.timeout_ms(quiet=True) if panel else None
                if ms is None:
                    self._finish(f"Stopped: {row['axis']} timeout in its panel is not valid", False)
                    return
                row["_ms"] = ms
            elif row["action"] in ("GOTO", "SERVO") and row.get("position"):   # named: look up now
                if N_TOKEN in row["position"]:
                    self._finish(f"Stopped: '{row['position']}' needs N (the number to use)",
                                 False)
                    return
                store = getattr(self.app, "positions", None)
                target = store.get(row["axis"], row["position"]) if store else None
                if target is None:
                    why = ("is not set" if store and store.has(row["axis"], row["position"])
                           else "is not in the position list")
                    if store and store.catch_arc(row["position"]):
                        why = ("is not known: run the centrifuge Index block first (or the "
                               "rotor centre / index start are not taught)")
                    elif store and store.is_calculated(row["position"]):
                        why = ("is not known: a CAMERA row (block stations/camera_liquid_line) "
                               "takes the picture first")
                    self._finish(f"Stopped: {row['axis']} position '{row['position']}' {why}",
                                 False)
                    return
                row["_target"] = target
        has_lead = any(is_lead(r.get("speed")) for r in rows)
        for row in rows:                                  # "auto" speeds: look them up now
            if row["action"] in SPEED_ACTIONS:
                sp, _ = resolve_speed(self.app, row)
                if sp is None and has_lead and row.get("speed") == SYNC:
                    sp = 1                                # a follower: calculated below
                if sp is None:
                    self._finish(f"Stopped: no valid speed for {row['action']} {row['axis']}", False)
                    return
                row["_speed"] = max(1, units.to_sps(row["axis"], sp))      # -> steps/s
            ax = row.get("axis")
            if row["action"] == "GOTO":                   # -> absolute target in steps
                base = row.pop("_target", None) if row.get("position") else row["steps"]
                off = row["steps"] if row.get("position") and row["steps"] != "" else 0
                row["_goto"] = units.to_steps(ax, base + off)
            elif row["action"] == "MOVE":
                row["_move"] = units.to_steps(ax, row["steps"]) or (1 if row["steps"] > 0 else -1)
        self._arrive_together([r for r in rows if is_sync(r.get("speed"))])
        for k, row in enumerate(rows):                    # everything in this step starts now
            if row["action"] == "WAIT":
                self.waits[k] = self.app.root.after(int(row["steps"]),
                                                    lambda k=k: self._wait_done(k))
            elif row["action"] == "HOME":
                self.pending[row["axis"]] = "HOMED"
                self.app.send(f"{row['axis']} H {row.pop('_speed')}")
            elif row["action"] == "HOMEPOS":              # home, then (on DONE) the extra move
                hs, n, v = row.pop("_vals")
                self.pending[row["axis"]] = "HOMED"
                if n:
                    self.followups[row["axis"]] = (n, v)
                self.app.send(f"{row['axis']} H {hs}")
            elif row["action"] == "SERVO":                # e.g. "TUBE 120" -> "TUBE DONE"
                self.pending[row["axis"]] = "DONE"
                deg = row.pop("_target", None)
                self.app.send(f"{row['axis']} {row['steps'] if deg is None else deg}")
            elif row["action"] == "ROD":                  # "ROD EXT 3000 100" -> "ROD DONE"
                way, ms, pct = row.pop("_rod")
                self.pending[row["axis"]] = "DONE"
                self.app.send(f"{row['axis']} {way} {ms} {pct}")
            elif row["action"] == "LID":                  # "LID OPEN 5000" -> "LID DONE"
                self.pending[row["axis"]] = "DONE"
                self.app.send(f"{row['axis']} {row['steps']} {row.pop('_ms')}")
                lp = getattr(self.app, "lid_panels", {}).get(row["axis"])
                if lp:
                    lp.started()                          # the panel shows how long it took
            else:                                         # MOVE (relative) / GOTO (absolute)
                self.pending[row["axis"]] = "DONE"
                self.app.send(f"{row['axis']} V {row.pop('_speed')}")
                if row["action"] == "GOTO":
                    self.app.send(f"{row['axis']} G {row.pop('_goto')}")
                else:
                    self.app.send(f"{row['axis']} M {row.pop('_move')}")
        if not self.pending and not self.waits:          # nothing to wait for (e.g. CLEARZONE
            self.app.root.after(0, self._check_group_done)   # while outside the zone)

    # ------------------------------------------------------------- ARC (centrifuge rotor)
    def _plan_arc(self, row):
        """The chords of an ARC row: [(x steps, y steps, x speed, y speed)], from where X / Y
        are now. Raises ValueError with a readable reason."""
        store = self.app.positions
        name = row["position"]
        a = ARCS[name]
        cx, cy, r, a0, _ = store.arc_geometry(name)
        d = store.arc_dir(name)
        holes = a["holes"]
        pos = []
        for ax in ("X", "Y"):
            p = self.app.panels.get(ax)
            if p is None or not getattr(p, "homed", False):
                raise ValueError(f"{ax} is not homed")
            pos.append(units.from_steps(ax, p.pos_steps))
        x, y = pos
        tol = 0.5                                       # mm
        if N_TOKEN in str(row["steps"]):
            raise ValueError("'hole {n}' needs N (the hole to turn to)")
        if str(row["steps"]).startswith("hole"):
            n = int(str(row["steps"])[4:])
            hole = store.rotor.get(name)
            if hole is None:
                raise ValueError("the rotor position is unknown: run the Index block first")
            start = store.catch_angle(name, hole)
            deg = ((n - hole) % holes) * 360.0 / holes
            end_hole = n
            sx, sy = cx + r * math.cos(math.radians(start)), cy + r * math.sin(math.radians(start))
            if math.hypot(x - sx, y - sy) > tol:
                raise ValueError(f"X / Y are not at the rotor's catch ({sx:.2f}, {sy:.2f}): go "
                                 f"to '{a['catch']}' first")
        else:
            deg = float(row["steps"])
            if abs(math.hypot(x - cx, y - cy) - r) > tol:
                raise ValueError(f"X / Y ({x:.2f}, {y:.2f}) are not on the circle (r {r:.2f} "
                                 f"around {cx:.2f}, {cy:.2f}): go to '{a['start']}' first")
            start = math.degrees(math.atan2(y - cy, x - cx))
            ix, iy = cx + r * math.cos(math.radians(a0)), cy + r * math.sin(math.radians(a0))
            at_index = math.hypot(x - ix, y - iy) <= tol
            end_hole = store.hole_after_index(name) if at_index and deg >= 360 - 1e-6 else None
        speed = row["speed"] or a["speed"]               # mm/s along the circle
        seg = 360.0 / a["segments"]
        chords, px, py, i = [], x, y, 1
        while deg > 1e-9 and (i - 1) * seg < deg - 1e-9:
            ang = math.radians(start + d * min(i * seg, deg))
            tx, ty = cx + r * math.cos(ang), cy + r * math.sin(ang)
            t = max(math.hypot(tx - px, ty - py) / speed, 1e-6)
            chords.append((units.to_steps("X", tx), units.to_steps("Y", ty),
                           max(1, int(round(units.to_sps("X", abs(tx - px) / t)))),
                           max(1, int(round(units.to_sps("Y", abs(ty - py) / t))))))
            px, py, i = tx, ty, i + 1
        store.set_rotor(name, None)                      # turning: unknown until it's done
        return dict(name=name, chords=chords, end_hole=end_hole, total=len(chords))

    def _next_chord(self):
        """Drive the next straight piece of the ARC (X and Y arrive together)."""
        tx, ty, vx, vy = self.arc["chords"].pop(0) if self.arc["chords"] else (None,) * 4
        if tx is not None:
            for ax, tgt, v in (("X", tx, vx), ("Y", ty, vy)):
                p = self.app.panels.get(ax)
                if p is not None and p.pos_steps == tgt:
                    continue
                self.pending[ax] = "DONE"
                self.app.send(f"{ax} V {v}")
                self.app.send(f"{ax} G {tgt}")
        if not self.pending:
            self.app.root.after(0, self._check_group_done)

    def _arrive_together(self, rows):
        """'sync' rows of one step: every axis starts now and ARRIVES at the same moment, so
        the tool moves in a straight line (e.g. the 45° tube approach in X + Z2). The axis
        rows with a speed ('sync N') lead, rows without ('sync') follow: see plan_sync. Our firmware runs at constant speed, so this is exact."""
        dist = {}
        for r in rows:
            panel = self.app.panels.get(r["axis"])
            cur = panel.pos_steps if panel else 0
            dist[id(r)] = abs(r["_goto"] - cur) if r["action"] == "GOTO" else abs(r["_move"])
        items = [dict(dist=dist[id(r)],
                      lead=r["_speed"] if is_lead(r.get("speed")) else None,
                      dflt=r["_speed"]) for r in rows]
        for r, sps in zip(rows, plan_sync(items)):
            if sps:
                r["_speed"] = sps

    def _wait_done(self, k):
        self.waits.pop(k, None)
        self._check_group_done()

    def _camera_done(self, ok, error=""):
        """The CAMERA picture is worked out (ok: go on) or can't be (error: stop)."""
        if not self.running or not self.camera_busy:
            return
        self.camera_busy = False
        if not ok:
            self._finish(f"Stopped: CAMERA: {error or 'no pipetting position'}", False)
            return
        self._check_group_done()

    def _check_group_done(self):
        if self.running and not self.pending and not self.waits and not self.camera_busy:
            if self.arc is not None:                     # an ARC: the next piece, or done
                if self.arc["chords"]:
                    self._next_chord()
                    return
                self.app.positions.set_rotor(self.arc["name"], self.arc["end_hole"])
                self.arc = None
            self.gi += 1
            hold = getattr(self.app, "hold_if_paused", None)
            if hold is None or not hold(self._start_group):   # Pause: wait for Continue
                self._start_group()

    def on_reply(self, axis, words):
        if not self.running or axis not in self.pending or not words:
            return
        kind, want = words[0], self.pending[axis]
        if kind == "ERR":
            self._finish(f"Stopped: {axis} {' '.join(words)}", False, stop_others=True)
        elif want == "HOMED" and kind == "HOMED":
            # the firmware sends "HOMED" and then "DONE": wait for that DONE too, otherwise it
            # would be taken as the end of the NEXT move of this axis
            self.pending[axis] = "DONE"
        elif want == "HOMED" and kind == "DONE":
            self._finish(f"Stopped: {axis} homing did not finish", False, stop_others=True)
        elif want == "DONE" and kind == "DONE":
            if axis in self.followups:                    # HOMEPOS: homed, now the extra steps
                n, v = self.followups.pop(axis)
                self.app.send(f"{axis} V {v}")
                self.app.send(f"{axis} M {n}")            # stays pending until its DONE
                return
            del self.pending[axis]
            self._check_group_done()

    def abort(self, reason="Stopped"):
        if self.running:
            self._finish(reason, False)

    def _finish(self, msg, ok, stop_others=False):
        busy = list(self.pending)
        self.running = False
        self.arc = None                     # an unfinished ARC: the rotor stays unknown
        cp = getattr(self.app, "camera_page", None)
        if cp is not None and (self.camera_busy or self.camera_shown):
            cp.cancel_line()                # stopped, or the sequence ended without CLOSE
        self.camera_busy = self.camera_shown = False
        self.pending = {}
        for wid in self.waits.values():
            self.app.root.after_cancel(wid)
        self.waits = {}
        if stop_others:                     # one axis failed: stop the rest of this step too
            for ax in busy:
                self.app.send(f"{ax} S")
        self.app.remove_runner(self)
        self.on_finish(msg, ok)


class SequencePanel(ttk.LabelFrame):
    def __init__(self, parent, app, page_title, axes, servos=(), folder=""):
        super().__init__(parent, text="Sequence  (same step number = at the same time)")
        self.app = app
        self.page_title = page_title
        self.axes = axes
        self.servos = list(servos)
        # Save / Load open this page's folder in gui/sequences/ (or the last folder used in
        # it this session, e.g. a sub-folder such as subsequences_for_tray_1-4/)
        self.seq_folder = os.path.join(SEQ_DIR, folder) if folder else SEQ_DIR
        self.last_dir = self.seq_folder
        self.on_saved = None             # called after Save CSV (the Building Blocks list)
        self.actions = page_actions(axes, self.servos)
        self.runner = None
        pad = {"padx": 3, "pady": 2}

        # --- table
        cols = ("step", "action", "axis", "steps", "speed")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=5, selectmode="browse")
        for c, title, w in [("step", "Step", 45), ("action", "Action", 60), ("axis", "Axis", 95),
                            ("steps", "Value", 80), ("speed", "Speed", 120)]:
            self.tree.heading(c, text=title)
            self.tree.column(c, width=w, anchor="center")
        self.tree.grid(row=0, column=0, columnspan=6, sticky="nsew", **pad)
        self.columnconfigure(0, weight=1)                          # the table fills the width
        self.rowconfigure(0, weight=1)        # and the height: grows on a big screen, shrinks on a small one
        sb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=6, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("odd", background="#eef3fb")       # alternate shading per step
        self.tree.tag_configure("even", background="#ffffff")
        self.tree.tag_configure("active", background="#ffe08a")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._load_selected_into_editor())
        self.rows: list[dict] = []

        # --- editor
        ed = ttk.Frame(self)
        ed.grid(row=1, column=0, columnspan=7, sticky="w", **pad)
        self.step_var = tk.StringVar(value="1")
        self.action_var = tk.StringVar(value="MOVE")
        self.axis_var = tk.StringVar(value=axes[0])
        self.steps_var = tk.StringVar(value="10" if units.is_mm(axes[0]) else "1000")   # mm / steps
        self.speed_var = tk.StringVar(value="400")
        self.pos_name_var = tk.StringVar(value=MANUAL)
        self.num_var = tk.StringVar(value="1")         # number in a group ("Pipette tip #")
        # two rows, so the panel fits in a third of the screen:
        #   Step | Action | Axis | Position | No.
        #   Steps/pos/ms/° | Speed | auto | move speed / wait→collect
        for col, text in enumerate(("Step", "Action", "Axis", "Position (GOTO / SERVO)", "No.")):
            ttk.Label(ed, text=text).grid(row=0, column=col)
        for col, text in enumerate(("Value / offset", "Speed")):
            ttk.Label(ed, text=text).grid(row=2, column=col)
        # a named GOTO: what the position is now (the value box is then an offset)
        self.named_var = tk.StringVar(value="")
        ttk.Label(ed, textvariable=self.named_var, foreground="#2a6099").grid(
            row=2, column=2, columnspan=4, sticky="w")
        self.step_spin = ttk.Spinbox(ed, from_=1, to=MAX_STEP, textvariable=self.step_var, width=5)
        self.step_spin.grid(row=1, column=0, **pad)
        self.action_box = ttk.Combobox(ed, textvariable=self.action_var, values=self.actions,
                                       state="readonly", width=7)
        self.action_box.grid(row=1, column=1, **pad)
        self.axis_box = ttk.Combobox(ed, textvariable=self.axis_var, values=axes,
                                     state="readonly", width=12)
        self.axis_box.grid(row=1, column=2, **pad)
        self.pos_box = ttk.Combobox(ed, textvariable=self.pos_name_var, state="readonly", width=30)
        self.pos_box.grid(row=1, column=3, **pad)
        self.num_spin = ttk.Spinbox(ed, from_=1, to=96, textvariable=self.num_var, width=4,
                                    command=self._fill_default_speed)
        self.num_spin.grid(row=1, column=4, **pad)
        self.num_spin.bind("<Return>", lambda e: self._fill_default_speed())
        self.num_spin.bind("<FocusOut>", lambda e: self._fill_default_speed())
        self.steps_entry = ttk.Entry(ed, textvariable=self.steps_var, width=14)
        self.steps_entry.grid(row=3, column=0, **pad)
        self.speed_entry = ttk.Entry(ed, textvariable=self.speed_var, width=7)
        self.speed_entry.grid(row=3, column=1, sticky="w", **pad)
        # auto = speed from the position / the sequence defaults, looked up when the row runs
        self.auto_speed_var = tk.BooleanVar(value=True)
        self.auto_chk = ttk.Checkbutton(ed, text="auto", variable=self.auto_speed_var,
                                        command=self._fill_default_speed)
        self.auto_chk.grid(row=3, column=2, sticky="w")
        # which default an auto row uses: the move speed, or "wait -> collect" (tray axes)
        self.auto_kind_var = tk.StringVar(value="default speed")     # the rule for new rows
        self.auto_kind_box = ttk.Combobox(ed, textvariable=self.auto_kind_var,
                                          values=list(AUTO_KINDS), state="readonly", width=13)
        self.auto_kind_box.grid(row=3, column=3, sticky="w", **pad)
        # gantry page: "arrive together" = the step's ticked rows end at the same moment. A
        # typed speed makes that row LEAD; empty = its speed is calculated from the leaders
        self.sync_var = tk.BooleanVar(value=False)
        self.sync_chk = None
        # every page with two or more motor axes (the tray page too, in steps: user 2026-12-03)
        if sum(1 for a in axes if a in AXES) >= 2:
            sf = ttk.Frame(ed)
            sf.grid(row=6, column=0, columnspan=8, sticky="w")   # own line under the buttons: fits half a screen
            self.sync_chk = ttk.Checkbutton(sf, text="arrive together", variable=self.sync_var,
                                            command=self._sync_toggled)
            self.sync_chk.pack(side="left")
            self.lead_var = tk.BooleanVar(value=False)
            self.lead_chk = ttk.Checkbutton(sf, text="lead", variable=self.lead_var,
                                            command=self._fill_default_speed)
            self.lead_chk.pack(side="left", padx=(6, 0))
            self.sync_hint = ttk.Label(sf, text="", foreground="#2a6099")
            self.sync_hint.pack(side="left", padx=(4, 0))
        for box in (self.action_box, self.axis_box, self.auto_kind_box):
            box.bind("<<ComboboxSelected>>", lambda e: self._fill_default_speed())
        # picking a position starts with no offset
        self.pos_box.bind("<<ComboboxSelected>>", lambda e: (
            self.steps_var.set("") if self.action_var.get() == "GOTO"
            and self.pos_name_var.get() != MANUAL else None, self._fill_default_speed()))
        # gantry page: one GOTO to a named point adds a row for every ticked axis (same step)
        self.multi_axes = [a for a in GANTRY_AXES if a in axes]
        self.multi_vars = {}
        self.multi_checks = []
        if len(self.multi_axes) > 1:
            mf = ttk.Frame(ed)
            mf.grid(row=4, column=0, columnspan=8, sticky="w")
            ttk.Label(mf, text="GOTO position on:").pack(side="left")
            for a in self.multi_axes:
                v = tk.BooleanVar(value=False)
                c = ttk.Checkbutton(mf, text=a, variable=v, command=self._fill_default_speed)
                c.pack(side="left", padx=2)
                self.multi_vars[a] = v
                self.multi_checks.append(c)
            ttk.Label(mf, text="(1 row per ticked axis)", foreground="#777").pack(side="left", padx=4)
        bf = ttk.Frame(ed)
        bf.grid(row=5, column=0, columnspan=8, sticky="w")
        self.b_add = ttk.Button(bf, text="Add to step", command=self.add_row)
        self.b_ins = ttk.Button(bf, text="Insert as new step", command=self.insert_step)
        self.b_upd = ttk.Button(bf, text="Update row", command=self.update_row)
        for b in (self.b_add, self.b_ins, self.b_upd):
            b.pack(side="left", padx=2)
        self._fill_default_speed()

        # --- row buttons
        rb = ttk.Frame(self)
        rb.grid(row=2, column=0, columnspan=7, sticky="w", **pad)
        self.b_rm = ttk.Button(rb, text="Remove", command=self.remove_row)
        self.b_up = ttk.Button(rb, text="▲ Earlier step", command=lambda: self.shift_row(-1))
        self.b_dn = ttk.Button(rb, text="▼ Later step", command=lambda: self.shift_row(1))
        self.b_ren = ttk.Button(rb, text="Renumber", command=self.renumber)
        self.b_clr = ttk.Button(rb, text="Clear", command=self.clear)
        self.b_conv = ttk.Button(rb, text="MOVE → GOTO", command=self.convert_to_goto)
        for b in (self.b_rm, self.b_up, self.b_dn, self.b_ren, self.b_clr, self.b_conv):
            b.pack(side="left", padx=2)
        fb = ttk.Frame(self)
        fb.grid(row=3, column=0, columnspan=7, sticky="w", **pad)
        self.b_save = ttk.Button(fb, text="Save CSV…", command=self.save_csv)
        self.b_load = ttk.Button(fb, text="Load CSV…", command=self.load_csv)
        for b in (self.b_save, self.b_load):
            b.pack(side="left", padx=2)

        # --- run
        run = ttk.Frame(self)
        run.grid(row=4, column=0, columnspan=7, sticky="w", **pad)
        ttk.Label(run, text="Repeat ×").pack(side="left")
        self.repeat_var = tk.StringVar(value="1")
        self.repeat_spin = ttk.Spinbox(run, from_=1, to=1000, textvariable=self.repeat_var, width=5)
        self.repeat_spin.pack(side="left", padx=2)
        self.repeat_var.trace_add("write", lambda *_: app.schedule_save())
        ttk.Label(run, text="N").pack(side="left", padx=(8, 0))
        self.n_var = tk.StringVar(value="1")          # the number for {n} (tube / tip / well)
        self.n_entry = ttk.Entry(run, textvariable=self.n_var, width=5)
        self.n_entry.pack(side="left", padx=2)
        self.b_run = tk.Button(run, text="▶ Run sequence", command=self.run, bg="#2e8b57", fg="white",
                               font=("Segoe UI", 10, "bold"), activebackground="#25744a")
        self.b_run.pack(side="left", padx=4)
        self.b_stop = tk.Button(run, text="■ Stop", command=self.stop, bg="#d9534f", fg="white",
                                font=("Segoe UI", 10, "bold"), activebackground="#c9302c")
        self.b_stop.pack(side="left", padx=2)
        self.status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.status_var, foreground="#555").grid(
            row=5, column=0, columnspan=7, sticky="w", **pad)

        self.edit_controls = [self.step_spin, self.action_box, self.axis_box, self.pos_box,
                              self.num_spin, self.steps_entry, self.auto_chk,
                              self.auto_kind_box] + self.multi_checks + [
                              self.speed_entry, self.b_add, self.b_ins, self.b_upd, self.b_rm,
                              self.b_up, self.b_dn, self.b_ren, self.b_clr, self.b_conv, self.b_load,
                              self.repeat_spin, self.n_entry]

    # ------------------------------------------------------------- editor
    def _next_step(self):
        return max((r["step"] for r in self.rows), default=0) + 1

    def _fill_xy_editor(self, action):
        """The editor for CLEARZONE / ARC: no axis, the Position box = the zone / circle."""
        opts = list(DANGER_ZONES) if action == "CLEARZONE" else list(ARCS)
        self.axis_box.configure(state="disabled")
        self.pos_box.configure(values=opts, state="readonly")
        if self.pos_name_var.get() not in opts:
            self.pos_name_var.set(opts[0])
        name = self.pos_name_var.get()
        self.num_spin.configure(state="disabled")
        self.auto_kind_box.configure(state="disabled")
        if self.sync_chk is not None:
            self.sync_var.set(False)
            self.sync_chk.configure(state="disabled")
            self.lead_chk.configure(state="disabled")
            self.sync_hint.configure(text="")
        if action == "CLEARZONE":
            self.steps_var.set("")
            self.steps_entry.configure(state="disabled")
            self.auto_chk.configure(state="normal")
            if self.auto_speed_var.get():
                sp, _ = resolve_speed(self.app, dict(action="GOTO", axis="X", speed=DEFAULT))
                self.speed_var.set("" if sp is None else units.fmt("X", sp))
                self.speed_entry.configure(state="disabled")
            else:
                self.speed_entry.configure(state="normal")
            self.named_var.set(f"inside the zone: X + Y to '{DANGER_ZONES[name]['exit']}' "
                               "(together); outside: nothing")
            return
        self.steps_entry.configure(state="normal")
        try:
            _check_xy_row(dict(action="ARC", steps=self.steps_var.get(), position=name),
                          ["X", "Y"])
        except ValueError:
            self.steps_var.set("360")
        self.auto_chk.configure(state="disabled")
        self.speed_entry.configure(state="normal")
        if not self.speed_var.get().strip():
            self.speed_var.set(units.fmt("X", ARCS[name]["speed"]))
        self.named_var.set("value: degrees (360 = index), 'hole N' or 'hole n';  speed: mm/s along the "
                           "circle")

    def _fill_camera_editor(self):
        """CAMERA LINE: nothing to fill in (the Camera tab has its settings)."""
        self.axis_box.configure(state="disabled")
        self.pos_box.configure(values=list(CAMERA_WHATS), state="readonly")
        if self.pos_name_var.get() not in CAMERA_WHATS:
            self.pos_name_var.set(CAMERA_WHAT)
        self.num_spin.configure(state="disabled")
        self.auto_kind_box.configure(state="disabled")
        self.auto_chk.configure(state="disabled")
        if self.sync_chk is not None:
            self.sync_var.set(False)
            self.sync_chk.configure(state="disabled")
            self.lead_chk.configure(state="disabled")
            self.sync_hint.configure(text="")
        self.steps_var.set("")
        self.steps_entry.configure(state="disabled")
        self.speed_var.set("")
        self.speed_entry.configure(state="disabled")
        self.named_var.set("TIP: a picture of the pipette tip -> CLEAR / NOT CLEAR;  "
                           "LINE: a picture of the tube at the camera -> 'Camera pipetting "
                           "depth' (a pop-up shows it, the run goes on);  CLOSE: closes "
                           "the pop-up")

    def _fill_default_speed(self):
        action = self.action_var.get()
        store = getattr(self.app, "positions", None)
        if action in XY_ACTIONS:
            self._fill_xy_editor(action)
            return
        if action == "CAMERA":
            self._fill_camera_editor()
            return
        # SERVO picks from the page's angle servos, ROD / LID from its rods / lids, the rest
        # from the axes
        names = ([s for s in self.servos if s in SERVOS] if action == "SERVO"
                 else [s for s in self.servos if s in DEVICES[action]] if action in DEVICES
                 else homepos_axes(self.axes) if action == "HOMEPOS" else self.axes)
        self.axis_box.configure(values=names)
        if self.axis_var.get() not in names:
            self.axis_var.set(names[0])
            if action == "SERVO":
                self.steps_var.set(str(SERVOS[names[0]]["min"]))
        axis = self.axis_var.get()
        panel = self.app.panels.get(axis)
        multi = self._ticked_axes()
        self.axis_box.configure(state="disabled" if action == "WAIT" or multi else "readonly")
        self.speed_entry.configure(state="disabled" if action in ("WAIT", "SERVO", "HOMEPOS")
                                   or action in WAYS else "normal")
        self.steps_entry.configure(state="disabled" if action in ("HOME", "HOMEPOS")
                                   or action in WAYS else "normal")
        if action in ("SERVO", "HOMEPOS") or action in WAYS:
            self.speed_var.set("")
        if action == "HOMEPOS":                  # values come from the axis panel at run time
            self.steps_var.set("")
        if action in WAYS:                       # ROD Extend/Retract, LID Open/Close: the panel
            words = list(WAYS[action].values())  # gives the time / speed / timeout at run time
            self.pos_box.configure(values=words, state="readonly")
            if self.pos_name_var.get() not in words:
                self.pos_name_var.set(words[0])
            self.num_spin.configure(state="disabled")
            self.auto_chk.configure(state="disabled")
            self.auto_kind_box.configure(state="disabled")
            word = {v: k for k, v in WAYS[action].items()}[self.pos_name_var.get()]
            if action == "ROD":
                rp = getattr(self.app, "rod_panels", {}).get(axis)
                vals = rp.run_values(word, quiet=True) if rp else None
                self.steps_var.set(f"{vals[1]} ms (panel)" if vals else "panel")
            else:
                lp = getattr(self.app, "lid_panels", {}).get(axis)
                ms = lp.timeout_ms(quiet=True) if lp else None
                self.steps_var.set(f"max {ms / 1000:g} s (panel)" if ms else "panel")
            return
        # Position list (GOTO / SERVO): plain names + numbered groups ("Pipette tip #")
        names = self._position_names(multi[0] if multi else axis) \
            if action in ("GOTO", "SERVO") else []
        self.pos_box.configure(values=[MANUAL] + names)
        if self.pos_name_var.get() not in [MANUAL] + names:
            self.pos_name_var.set(MANUAL)
        self.pos_box.configure(state="readonly" if names else "disabled")
        group = self._group_of_box()
        if group and store:
            nums = store.numbers(group)
            self.num_spin.configure(state="normal", from_=nums[0], to=nums[-1])
            try:
                ok = int(float(self.num_var.get())) in nums
            except ValueError:
                ok = self.num_var.get().strip().lower() in ("n", N_TOKEN)   # chosen at run time
            if not ok:
                self.num_var.set(str(nums[0]))           # tray 2 starts at 97
        else:
            self.num_spin.configure(state="disabled")
        name = self._position_from_editor()
        self.named_var.set("")
        if name:
            show = multi or [axis]
            vals = [store.get(a, name) if store else None for a in show]
            if action == "SERVO":                # the angle comes from the list
                self.steps_var.set("not set" if vals[0] is None else str(vals[0]))
                self.steps_entry.configure(state="disabled")
            else:                                # GOTO: the value box is an OFFSET (+/-)
                self.named_var.set("= " + ", ".join(
                    f"{a} {units.fmt(a, v) if v is not None else 'not set'}"
                    for a, v in zip(show, vals)) + "   (+ offset in the box)")
                if units.number(axis, self.steps_var.get()) is None:
                    self.steps_var.set("")
        # Speed: "auto" shows what the row would use now (greyed); unticked = type your own
        # which default an auto MOVE / GOTO row uses: default / position / wait->collect
        kinds = list(AUTO_KINDS)
        if not all(a in COLLECT_SPEED_AXES for a in (multi or [axis])):
            kinds.remove("wait→collect")
        if self.sync_chk is not None:            # gantry: the "arrive together" checkbox instead
            kinds.remove("arrive together")
            sync_ok = action in ("MOVE", "GOTO")
            self.sync_chk.configure(state="normal" if sync_ok else "disabled")
            if not sync_ok:
                self.sync_var.set(False)
            on = self.sync_var.get()
            self.lead_chk.configure(state="normal" if on else "disabled")
            lead = on and (self.lead_var.get() or bool(multi))
            self.sync_hint.configure(
                text="" if not on else
                ("lead: empty = the default speed" + (f" ({multi[0]} leads)" if multi else ""))
                if lead else "follows: speed calculated")
            if on:
                self.auto_speed_var.set(False)
                self.auto_chk.configure(state="disabled")
                self.auto_kind_box.configure(values=kinds, state="disabled")
                self.speed_entry.configure(state="normal" if lead else "disabled")
                if not lead:
                    self.speed_var.set("")
                return
        choose = action in ("MOVE", "GOTO") and self.auto_speed_var.get()
        self.auto_kind_box.configure(values=kinds)
        if self.auto_kind_var.get() not in kinds or (action == "HOME"):
            self.auto_kind_var.set("default speed")
        self.auto_kind_box.configure(state="readonly" if choose else "disabled")
        if action in SPEED_ACTIONS:
            self.auto_chk.configure(state="normal")
            if self.auto_speed_var.get():
                sp, _ = resolve_speed(self.app, dict(action=action, axis=multi[0] if multi else axis,
                                                     speed=self._auto_speed_value(),
                                                     position=name or ""))
                self.speed_var.set("" if sp is None else units.fmt(multi[0] if multi else axis, sp))
                self.speed_entry.configure(state="disabled")
            elif not self.speed_var.get().strip() and panel:
                self.speed_var.set(panel.home_speed_var.get() if action == "HOME"
                                   else panel.speed_var.get())
        else:
            self.auto_chk.configure(state="disabled")

    def _row_speed(self, auto, multi, k):
        """Speed of editor row k: with several ticked axes arriving together, the FIRST one
        leads (the typed speed, or the default) and the others follow."""
        if (multi and self.sync_chk is not None and self.sync_var.get()
                and self.action_var.get() in ("MOVE", "GOTO")):
            return self._speed_for_row(auto, lead=True) if k == 0 else SYNC
        return self._speed_for_row(auto)

    def _sync_toggled(self):
        if self.sync_var.get():
            self.speed_var.set("")                   # empty: the default speed (if it leads)
            self.lead_var.set(False)                 # a lead is chosen automatically
        else:
            self.auto_speed_var.set(True)
        self._fill_default_speed()

    def _speed_for_row(self, auto, lead=False):
        """What the editor's row gets as speed."""
        if self.sync_chk is not None and self.sync_var.get() \
                and self.action_var.get() in ("MOVE", "GOTO"):
            if not (lead or self.lead_var.get()):
                return SYNC                          # a follower: calculated
            txt = self.speed_var.get().strip()
            return f"{SYNC} {txt}" if txt else SYNC_LEAD
        return self._auto_speed_value() if auto else self.speed_var.get()

    def _fix_leads(self, rows, new):
        """Gantry page: each touched step with arrive-together rows gets exactly ONE lead.
        A new / updated row that leads wins (the step's other leads follow); a step without
        a lead gets one automatically (an existing row first, else the first new one)."""
        if self.sync_chk is None:
            return rows
        new_ids = {id(r) for r in new}
        out = list(rows)
        for st in {r["step"] for r in new}:
            idx = [i for i, r in enumerate(out) if r["step"] == st
                   and r["action"] in ("MOVE", "GOTO") and is_sync(r.get("speed"))]
            if not idx:
                continue
            leads = [i for i in idx if is_lead(out[i]["speed"])]
            new_leads = [i for i in leads if id(out[i]) in new_ids]
            if new_leads:
                for i in leads:
                    if i != new_leads[0]:
                        if id(out[i]) in new_ids:
                            out[i]["speed"] = SYNC
                        else:
                            out[i] = dict(out[i], speed=SYNC)
            elif not leads:
                i = next((i for i in idx if id(out[i]) not in new_ids), idx[0])
                if id(out[i]) in new_ids:
                    out[i]["speed"] = SYNC_LEAD
                else:
                    out[i] = dict(out[i], speed=SYNC_LEAD)
        return out

    def _auto_speed_value(self):
        """What an auto row stores as speed: 'default', '' (position speed) or 'collect'."""
        return AUTO_KINDS.get(self.auto_kind_var.get(), DEFAULT)

    def _position_names(self, axis):
        store = getattr(self.app, "positions", None)
        if not store:
            return []
        out = []
        for n in store.names(axis):                  # points + their entry / leave
            out.append(n)
            if axis in GANTRY_AXES:
                out += [f"{n} {k}" for k in store.point_kinds(n)]
            else:                                    # e.g. Tray 2 position entry (carrier)
                out += [f"{n} {k}" for k in store.axis_kinds(axis, n)]
        for g in store.group_names(axis) + store.alias_names(axis):
            out.append(f"{g} #")
            out += [f"{g} # {k}" for k in store.approach_kinds(g)]   # "Tray tube position # entry"
        return out

    def _group_kind_of_box(self):
        """'Pipette tip #' -> ('Pipette tip', None); 'Tray tube position # entry' ->
        ('Tray tube position', 'entry'); else (None, None)."""
        txt = self.pos_name_var.get()
        store = getattr(self.app, "positions", None)
        head, kind = txt, None
        for k in APPROACH_KINDS:
            if txt.endswith(f" # {k}"):
                head, kind = txt[:-len(k) - 1], k
        if head.endswith(" #") and store and store.is_group(head[:-2]):
            return head[:-2], kind
        return None, None

    def _group_of_box(self):
        """'Pipette tip #' (or '... # entry') in the Position box -> 'Pipette tip', else None."""
        return self._group_kind_of_box()[0]

    def _position_from_editor(self):
        """The position name a row gets ('Pipette tip 17'), or '' for Manual / no position."""
        if self.action_var.get() not in ("GOTO", "SERVO") or self.pos_name_var.get() == MANUAL:
            return ""
        group, kind = self._group_kind_of_box()
        if group:
            try:
                n = int(float(self.num_var.get()))
            except ValueError:
                n = N_TOKEN if self.num_var.get().strip().lower() in ("n", N_TOKEN) else 1
            return f"{group} {n}" + (f" {kind}" if kind else "")
        return self.pos_name_var.get()

    def _ticked_axes(self):
        """Ticked gantry axes: only for a GOTO (it adds one row per ticked axis)."""
        if self.action_var.get() != "GOTO":
            return []
        return [a for a, v in self.multi_vars.items() if v.get()]

    def refresh_positions(self):
        """Called when the Positions list changes: update the table and the dropdown."""
        self._refresh()
        if not (self.runner and self.runner.running):
            self._fill_default_speed()

    def _editor_rows(self):
        """The row(s) the editor describes: one per ticked axis, else one for the Axis box."""
        act = self.action_var.get()
        if act == "CAMERA":
            return [check_row(dict(step=self.step_var.get(), action="CAMERA", axis="", steps="",
                                   speed="", position=self.pos_name_var.get() or CAMERA_WHAT),
                             self.axes)]
        if act in XY_ACTIONS:                               # CLEARZONE / ARC: one row, no axis
            if act == "CLEARZONE":
                speed = DEFAULT if self.auto_speed_var.get() else self.speed_var.get()
            else:
                speed = self.speed_var.get()
            try:
                return [check_row(dict(step=self.step_var.get(), action=act, axis="",
                                       steps=self.steps_var.get() if act == "ARC" else "",
                                       speed=speed, position=self.pos_name_var.get()),
                                  self.axes, allowed_servos=self.servos)]
            except ValueError as exc:
                messagebox.showwarning("Invalid row", str(exc))
                return None
        name = self._position_from_editor()
        multi = self._ticked_axes()
        if multi and not name:
            messagebox.showwarning("Invalid row", "Ticked axes need a named position (choose one "
                                                  "in the Position box), or untick them.")
            return None
        auto = self.action_var.get() in SPEED_ACTIONS and self.auto_speed_var.get()
        act = self.action_var.get()
        if act in WAYS:                                     # Extend/Retract, Open/Close
            way = {v: k for k, v in WAYS[act].items()}.get(self.pos_name_var.get(),
                                                           next(iter(WAYS[act])))
        rows = []
        try:
            for k, axis in enumerate(multi or [self.axis_var.get()]):
                rows.append(check_row(dict(step=self.step_var.get(), action=self.action_var.get(),
                                           axis=axis,
                                           steps=way if act in WAYS
                                           else (self.steps_var.get() if act == "GOTO" else "")
                                           if name else self.steps_var.get(),
                                           speed=self._row_speed(auto, multi, k),
                                           position=name),
                                      self.axes, allowed_servos=self.servos,
                                      positions=getattr(self.app, "positions", None)))
        except ValueError as exc:
            messagebox.showwarning("Invalid row", str(exc))
            return None
        return rows

    def _try_set_rows(self, rows, select_row=None) -> bool:
        """Apply new rows if they are valid (no axis twice in a step)."""
        try:
            check_sequence(rows)
        except ValueError as exc:
            messagebox.showwarning("Not possible", str(exc))
            return False
        self.rows = sort_rows(rows)
        self._refresh(select=self.rows.index(select_row) if select_row in self.rows else None)
        return True

    def _load_selected_into_editor(self):
        i = self._selected_index()
        if i is None or (self.runner and self.runner.running):
            return
        r = self.rows[i]
        self.step_var.set(str(r["step"]))
        self.action_var.set(r["action"])
        for v in self.multi_vars.values():
            v.set(False)
        if r["axis"]:
            self.axis_var.set(r["axis"])
        pos = r.get("position") or ""
        store = getattr(self.app, "positions", None)
        sg = store.split_name(pos) if (pos and store and not store.has_simple(r["axis"], pos)) \
            else None
        if r["action"] in XY_ACTIONS:
            self.pos_name_var.set(pos)
            if r["action"] == "CLEARZONE":
                self.auto_speed_var.set(r["speed"] in ("", DEFAULT))
        elif r["action"] in WAYS:
            self.pos_name_var.set(WAYS[r["action"]].get(r["steps"],
                                                        next(iter(WAYS[r["action"]].values()))))
        elif store and N_TOKEN in (pos or "") and store.n_group(pos)[0]:
            g, kind = store.n_group(pos)                 # 'Pipette tip {n}' -> box + "n"
            self.pos_name_var.set(f"{g} #" + (f" {kind}" if kind else ""))
            self.num_var.set("n")
        elif sg:
            self.pos_name_var.set(f"{sg[0]} #" + (f" {sg[2]}" if sg[2] else ""))
            self.num_var.set(str(sg[1]))
        else:
            self.pos_name_var.set(pos or MANUAL)
        self.steps_var.set("" if r["steps"] in ("", None) else
                           units.fmt(r["axis"], r["steps"]) if r["action"] in ("MOVE", "GOTO")
                           else str(r["steps"]))
        sync_row = self.sync_chk is not None and is_sync(r["speed"])
        self.sync_var.set(sync_row)
        if self.sync_chk is not None:
            self.lead_var.set(sync_row and is_lead(r["speed"]))
        if sync_row:
            self.auto_speed_var.set(False)
        elif r["action"] in SPEED_ACTIONS:
            self.auto_speed_var.set(r["speed"] in AUTO_LABELS)
            if r["speed"] in AUTO_LABELS:
                self.auto_kind_var.set(next(k for k, v in AUTO_KINDS.items() if v == r["speed"]))
        self._fill_default_speed()
        if sync_row:
            n = sync_number(r["speed"])
            self.speed_var.set("" if n is None else units.fmt(r["axis"], n))
        elif sync_number(r["speed"]) is not None:
            self.speed_var.set(r["speed"])                # "sync 16": edit it as typed
        elif r["action"] in XY_ACTIONS:
            if r["speed"] not in ("", DEFAULT):
                self.speed_var.set(units.fmt("X", r["speed"]))
            elif r["action"] == "ARC":
                self.speed_var.set(units.fmt("X", ARCS[r["position"]]["speed"]))
        elif r["speed"] not in AUTO_LABELS:
            self.speed_var.set(units.fmt(r["axis"], r["speed"]) if r["axis"] in AXES
                               else str(r["speed"]))

    def _sync_estimates(self):
        """{id(row): speed in the axis' unit} for the 'arrive together' rows, as they will
        run: where each axis is when its step starts is worked out by walking through the
        sequence from the panels' positions now (HOME = 0; unknown after HOMEPOS)."""
        store = getattr(self.app, "positions", None)
        pos = {ax: getattr(self.app.panels.get(ax), "pos_steps", 0) for ax in self.axes}
        out = {}
        for _, grp in group_rows(self.rows):
            new, items, rows = {}, [], []
            for r in grp:
                ax, act = r.get("axis"), r["action"]
                if act in XY_ACTIONS:                    # where X / Y end: known at run time
                    new.update({a: None for a in ("X", "Y") if a in pos})
                    continue
                if act not in ("MOVE", "GOTO", "HOME", "HOMEPOS") or ax not in pos:
                    continue
                tgt = None
                if act == "HOME":
                    tgt = 0
                elif act == "GOTO" and r.get("position"):
                    v = store.get(ax, r["position"]) if store else None
                    if v is not None:
                        tgt = units.to_steps(ax, v + (r["steps"] or 0))
                elif act == "GOTO":
                    tgt = units.to_steps(ax, r["steps"])
                elif act == "MOVE" and pos[ax] is not None:
                    tgt = pos[ax] + units.to_steps(ax, r["steps"])
                new[ax] = tgt
                if act in ("MOVE", "GOTO") and is_sync(r.get("speed")):
                    if act == "MOVE":
                        dist = abs(units.to_steps(ax, r["steps"]))
                    else:
                        dist = None if tgt is None or pos[ax] is None else abs(tgt - pos[ax])
                    n = sync_number(r["speed"])
                    if r["speed"] == SYNC_LEAD:
                        n, _ = resolve_speed(self.app, r)      # the default speed
                    dflt = None
                    if n is None:
                        sp, _ = resolve_speed(self.app, dict(r, speed=SYNC))
                        dflt = units.to_sps(ax, sp) if sp else None
                    items.append(dict(dist=dist, lead=units.to_sps(ax, n) if n else None,
                                      dflt=dflt))
                    rows.append(r)
            if items and all(i["dist"] is not None for i in items):
                for r, sps in zip(rows, plan_sync(items)):
                    if sps:
                        out[id(r)] = sps / units.spm(r["axis"])
            pos.update(new)
        return out

    def _refresh(self, select=None, active_step=None):
        self.tree.delete(*self.tree.get_children())
        store = getattr(self.app, "positions", None)
        est = self._sync_estimates()
        shade, last = 1, None
        for i, r in enumerate(self.rows):
            if r["step"] != last:
                shade, last = 1 - shade, r["step"]
            if r["action"] == "WAIT":
                steps = f"{r['steps']} ms"
            elif r["action"] == "CAMERA":
                steps = CAMERA_TEXT.get(_camera_what(r), "")
            elif r["action"] == "HOME":
                steps = ""
            elif r["action"] == "SERVO" and r.get("position"):
                v = store.get(r["axis"], r["position"]) if store else None
                steps = f"∠ {r['position']} ({'not set' if v is None else f'{v}°'})"
            elif r["action"] == "GOTO" and r.get("position"):
                v = store.get(r["axis"], r["position"]) if store else None
                off = r["steps"] if r["steps"] not in ("", None) else 0
                txt = f" {units.fmt_signed(r['axis'], off)}" if off else ""
                val = "not set" if v is None else units.fmt(r["axis"], v + off)
                steps = f"→ {r['position']}{txt} ({val})"
            elif r["action"] == "GOTO":
                steps = f"→ {units.fmt(r['axis'], r['steps'])}"
            elif r["action"] == "SERVO":
                steps = f"∠ {r['steps']}°"
            elif r["action"] == "HOMEPOS":
                hp = AXES.get(r["axis"], {}).get("home_pos")
                steps = f"→ {hp}" if isinstance(hp, str) else "panel"
            elif r["action"] == "ROD":
                steps = f"{'⇥ extend' if r['steps'] == 'EXT' else '⇤ retract'} (panel time)"
            elif r["action"] == "LID":
                steps = f"{'▲ open' if r['steps'] == 'OPEN' else '▼ close'} (to the switch)"
            elif r["action"] == "CLEARZONE":
                steps = f"out of {r['position']} if inside"
            elif r["action"] == "ARC":
                what = (f"to {r['steps']}" if str(r["steps"]).startswith("hole")
                        else f"{r['steps']}°")
                steps = f"⟳ {r['position']} {what}"
            else:
                steps = units.fmt_signed(r["axis"], r["steps"])
            speed = r["speed"]
            if r["action"] in ("MOVE", "GOTO") and is_sync(speed) and self.sync_chk is not None:
                n, calc = sync_number(speed), est.get(id(r))
                if speed == SYNC_LEAD:
                    d, _ = resolve_speed(self.app, r)
                    shown = calc if calc is not None else d
                    speed = (f"⇉ {units.fmt(r['axis'], shown)} lead (auto)" if shown is not None
                             else "⇉ lead (auto)")
                elif calc is None:
                    speed = f"⇉ {units.fmt(r['axis'], n)} lead" if n is not None else "⇉ ?"
                elif n is None:
                    speed = f"⇉ {units.fmt(r['axis'], calc)} calc"
                elif abs(calc - n) < 0.01:
                    speed = f"⇉ {units.fmt(r['axis'], n)} lead"
                else:                                # slower: another leader is longer
                    speed = f"⇉ {units.fmt(r['axis'], calc)} (lead {units.fmt(r['axis'], n)})"
            elif r["action"] in SPEED_ACTIONS and speed in AUTO_LABELS:
                sp, _ = resolve_speed(self.app, r)
                label = AUTO_LABELS[speed]
                speed = f"{label} {units.fmt(r['axis'], sp) if sp is not None else '?'}"
            elif r["action"] in SPEED_ACTIONS and sync_number(speed) is not None:
                pass                                       # "sync 16" as it is
            elif r["action"] in SPEED_ACTIONS and speed not in ("", None):
                speed = units.fmt(r["axis"], speed)
            if r["action"] == "CLEARZONE":
                speed = "dflt" if speed in ("", DEFAULT) else units.fmt("X", speed)
            elif r["action"] == "ARC":
                speed = (f"{units.fmt('X', ARCS[r['position']]['speed'])} (circle)"
                         if speed in ("", None) else units.fmt("X", speed))
            tag = "active" if r["step"] == active_step else ("odd" if shade else "even")
            iid = self.tree.insert("", "end", values=(r["step"], r["action"],
                                                      "X+Y" if r["action"] in XY_ACTIONS
                                                      else "camera" if r["action"] == "CAMERA"
                                                      else r["axis"] or "–",
                                                      steps, speed), tags=(tag,))
            if i == select:
                self.tree.selection_set(iid)
                self.tree.see(iid)
        self.app.schedule_save()                      # the table is remembered in settings.json

    def _selected_index(self):
        sel = self.tree.selection()
        return self.tree.index(sel[0]) if sel else None

    def add_row(self):
        """Add the editor row(s) to the step in the Step field (joins it if that step exists)."""
        new = self._editor_rows()
        if new and self._try_set_rows(self._fix_leads(self.rows + new, new), select_row=new[-1]):
            self.step_var.set(str(new[0]["step"]))   # next Add goes to the same step

    def insert_step(self):
        """Make the editor row(s) a NEW step at that number; later steps move down by one."""
        new = self._editor_rows()
        if not new:
            return
        n = new[0]["step"]
        if any(r["step"] == n for r in self.rows):
            shifted = [dict(r, step=r["step"] + 1) if r["step"] >= n else r for r in self.rows]
        else:
            shifted = list(self.rows)
        if self._try_set_rows(self._fix_leads(shifted + new, new), select_row=new[-1]):
            self.step_var.set(str(n + 1))

    def update_row(self):
        """Replace the selected row by the editor row(s)."""
        i = self._selected_index()
        if i is None:
            messagebox.showinfo("Update", "Select a row in the table first.")
            return
        new = self._editor_rows()
        if new:
            rows = list(self.rows)
            rows[i:i + 1] = new
            self._try_set_rows(self._fix_leads(rows, new), select_row=new[-1])

    def remove_row(self):
        i = self._selected_index()
        if i is not None:
            del self.rows[i]
            self._refresh(select=min(i, len(self.rows) - 1) if self.rows else None)

    def shift_row(self, d):
        """Move the selected row to the previous / next step number."""
        i = self._selected_index()
        if i is None:
            return
        r = self.rows[i]
        if r["step"] + d < 1:
            return
        moved = dict(r, step=r["step"] + d)
        rows = list(self.rows)
        rows[i] = moved
        if self._try_set_rows(rows, select_row=moved):
            self.step_var.set(str(moved["step"]))

    def renumber(self):
        """Close gaps: steps become 1, 2, 3 ... (rows that ran together still do)."""
        mapping = {s: k + 1 for k, (s, _) in enumerate(group_rows(self.rows))}
        self.rows = [dict(r, step=mapping[r["step"]]) for r in self.rows]
        self._refresh()
        self.step_var.set(str(self._next_step()))

    def convert_to_goto(self):
        """Replace relative MOVE rows by absolute GOTO rows (same motion)."""
        rows, n, unknown = moves_to_gotos(self.rows)
        if not n:
            msg = "There are no MOVE rows that can be converted."
            if unknown:
                msg += (f"\n\n{', '.join(unknown)}: MOVE before the axis is homed in this "
                        "sequence (or follows a HOMEPOS), so its absolute position is unknown. Add a HOME first.")
            messagebox.showinfo("MOVE → GOTO", msg)
            return
        msg = (f"Convert {n} MOVE row(s) to GOTO?\n\nPositions are counted from each axis' "
               "HOME in this sequence, so the motion stays the same. Save CSV afterwards "
               "(e.g. as a new version) to keep it.")
        if unknown:
            msg += (f"\n\nKept as MOVE (no HOME before them, or they follow a HOMEPOS whose end position comes from the panel): {', '.join(unknown)}")
        if messagebox.askyesno("MOVE → GOTO", msg):
            self.rows = rows
            self._refresh()
            self.status_var.set(f"Converted {n} MOVE row(s) to GOTO. Not saved yet: Save CSV…")

    def clear(self):
        if self.rows and messagebox.askyesno("Clear", "Remove all rows from this sequence?"):
            self.rows.clear()
            self._refresh()
            self.step_var.set("1")

    # ------------------------------------------------------------- remember
    def state(self) -> dict:
        """What settings.json remembers for this page's sequence."""
        return dict(rows=self.rows, repeat=self.repeat_var.get())

    def restore(self, state):
        """Put back a remembered sequence (rows that no longer validate are skipped)."""
        if not isinstance(state, dict):
            return
        rows, skipped = [], 0
        for i, raw in enumerate(state.get("rows", [])):
            try:
                rows.append(check_row(raw, self.axes, default_step=i + 1,    # old: no step
                                      allowed_servos=self.servos))
            except (ValueError, AttributeError):
                skipped += 1
        try:
            check_sequence(rows)
        except ValueError:
            rows = [dict(r, step=i + 1) for i, r in enumerate(rows)]       # fall back: in order
        self.rows = sort_rows(rows)
        self.repeat_var.set(str(state.get("repeat", "1")))
        self._refresh()
        self.step_var.set(str(self._next_step()))
        msg = f"{len(rows)} rows remembered from last time" if rows else ""
        if skipped:
            msg += (f"{'.  ' if msg else ''}{skipped} remembered row(s) skipped: their axis or "
                    "servo is now on another page")
        self.status_var.set(msg)

    # ------------------------------------------------------------- CSV
    def _start_dir(self):
        os.makedirs(self.seq_folder, exist_ok=True)
        return self.last_dir if os.path.isdir(self.last_dir) else self.seq_folder

    def _remember_dir(self, path):
        """Next time, open the folder used now, if it's inside this page's folder."""
        d = os.path.dirname(os.path.abspath(path))
        root = os.path.abspath(self.seq_folder)
        self.last_dir = d if (d + os.sep).startswith(root + os.sep) else self.seq_folder

    def save_csv(self):
        if not self.rows:
            messagebox.showinfo("Save", "The sequence is empty.")
            return
        path = filedialog.asksaveasfilename(
            title=f"Save sequence ({self.page_title})", initialdir=self._start_dir(),
            defaultextension=".csv", filetypes=[("CSV", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        self._remember_dir(path)
        save_rows(path, self.rows)
        self.status_var.set(f"Saved {len(self.rows)} rows to {os.path.basename(path)}")
        self.app.log(f"Sequence saved: {path}")
        if self.on_saved:
            self.on_saved()

    def load_csv(self, path=None):
        if path is None:
            path = filedialog.askopenfilename(
                title=f"Load sequence ({self.page_title})", initialdir=self._start_dir(),
                filetypes=[("CSV", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        self._remember_dir(path)
        try:
            rows, old = load_rows(path, self.axes, self.servos,
                                  getattr(self.app, "positions", None))
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not load sequence", f"{os.path.basename(path)}:\n{exc}")
            return
        self.rows = sort_rows(rows)
        self._refresh()
        self.step_var.set(str(self._next_step()))
        note = " (old format: one row per step)" if old else ""
        self.status_var.set(f"Loaded {len(rows)} rows from {os.path.basename(path)}{note}")
        self.app.log(f"Sequence loaded: {path}{note}")

    # ------------------------------------------------------------- run
    def run(self):
        if not self.app.connected():
            messagebox.showwarning("Not connected", "Connect to the Teensy (or start test mode) first.")
            return
        if self.runner and self.runner.running:
            return
        if getattr(self.app, "master", None):
            messagebox.showwarning("Main Control is running",
                                   "Main Control is running. Stop it first (■ Stop or Esc).")
            return
        try:
            repeat = int(self.repeat_var.get())
        except ValueError:
            repeat = 1
        try:                                          # {n} -> the N box (tube / tip / well)
            rows = apply_n(self.rows, self.n_var.get().strip(), getattr(self.app, "positions", None))
        except ValueError as exc:
            messagebox.showwarning("Run", str(exc))
            return
        self.runner = SequenceRunner(self.app, rows, repeat,
                                     on_step=self._on_step, on_finish=self._on_finish)
        self._set_editing(False)
        self.runner.start()

    def stop(self):
        if self.runner and self.runner.running:
            self.runner.abort("Stopped by user")
            for ax in self.axes + self.servos:
                self.app.send(f"{ax} S")

    def _on_step(self, gi, step, rows, rep):
        self._refresh(active_step=step)
        what = ",  ".join(f"{r['action']} {r['axis']} {r['steps']}".strip() for r in rows)
        txt = f"Running step {step}  ({gi + 1}/{len(self.runner.groups)})"
        if self.runner.repeat > 1:
            txt += f"  pass {rep}/{self.runner.repeat}"
        self.status_var.set(f"{txt}:  {what}")

    def _on_finish(self, msg, ok):
        self._refresh()
        self._set_editing(True)
        self.status_var.set(msg)
        self.app.log(f"Sequence ({self.page_title}): {msg}")

    def _set_editing(self, on):
        for w in self.edit_controls:
            w.configure(state=("readonly" if w in (self.action_box, self.axis_box) else "normal")
                        if on else "disabled")
        if on:
            self._fill_default_speed()


# ----------------------------------------------------------------- CSV helpers
def save_rows(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        for r in sort_rows(rows):
            w.writerow({k: r.get(k, "") for k in CSV_FIELDS})


def load_rows(path, allowed_axes, allowed_servos=(), positions=None):
    """Returns (rows, old_format). Raises ValueError with the line number on bad data."""
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        fields = [c.strip().lower() for c in (reader.fieldnames or [])]
        reader.fieldnames = fields
        missing = [c for c in REQUIRED_FIELDS if c not in fields]
        if missing:
            raise ValueError(f"missing column(s): {', '.join(missing)}")
        old = "step" not in fields
        for line_no, raw in enumerate(reader, start=2):
            if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
                continue                                         # skip empty lines
            try:
                # old files: each row is its own step, so they run exactly as before
                rows.append(check_row(raw, allowed_axes, default_step=len(rows) + 1,
                                      allowed_servos=allowed_servos, positions=positions))
            except ValueError as exc:
                raise ValueError(f"line {line_no}: {exc}") from exc
    check_sequence(rows)
    return rows, old
