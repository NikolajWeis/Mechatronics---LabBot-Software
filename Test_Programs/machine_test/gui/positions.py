"""
positions.py -- named positions and sequence default speeds, per axis.

PositionStore    saved in gui/positions.json (created from DEFAULT_POSITIONS and
                 DEFAULT_SEQ_SPEEDS in axes.py the first time):
                   positions  axis -> [name, position, speed]   ("Tray 1 position 1", ...)
                              (a servo, e.g. TUBE: the position is an angle in degrees)
                   defaults   axis -> {"home_speed", "move_speed"} (+ "collect_speed" =
                              "Wait -> collect" for COLLECT_SPEED_AXES)
                   groups     gantry grids ("Pipette tip" 1-96): number 1, number 2 and the
                              first of row 2 are taught (p1/p2/row2), the rest is calculated;
                              "fix" = numbers corrected by hand
                   seeded     default names already offered (a removed one stays removed)
                 Sequence rows look these up when they RUN: a GOTO / SERVO to a name
                 ("Pipette tip 17" for a group), and any MOVE / GOTO / HOME row whose speed
                 is "auto" (empty).
SpeedsPanel           the default home / move speed per axis.
The Positions tab that edits all of this is positions_page.py.
"""

import json
import os
import time
import tkinter as tk
from tkinter import messagebox, ttk

import units
from axes import (AXES, COLLECT_SPEED_AXES, DEFAULT_GROUPS, DEFAULT_POSITIONS,
                  DEFAULT_SEQ_SPEEDS, GANTRY_AXES, MAX_SPEED, PREVIOUS_GROUP_POINTS,
                  PREVIOUS_GROUP_TEACH, SERVOS, STEPS_PER_MM)

POSITIONS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "positions.json")
# positions.json is this machine's own file (not in Git). The first time it doesn't exist,
# positions.example.json (in Git) is the starting point; saving then creates positions.json.
POSITIONS_EXAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "positions.example.json")
LIMIT = 10_000_000
SPEED_KINDS = ("home_speed", "move_speed", "collect_speed")   # collect: COLLECT_SPEED_AXES only
TEACH_KEYS = ("p1", "p2", "row2")    # group: number 1, number 2, first of row 2


def _int_or_none(v, lo, hi):
    try:
        v = int(float(v))
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def replace_file(tmp, path, tries=10):
    """os.replace, retried for ~1 s: OneDrive / a virus scanner can hold the file briefly."""
    for i in range(tries):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.1)


class PositionStore:
    def __init__(self, path=POSITIONS_FILE, example=POSITIONS_EXAMPLE):
        self.path = path
        self.example = example
        self.data: dict[str, list[list]] = {}          # axis -> [[name, pos, speed], ...]
        self.defaults: dict[str, dict] = {}            # axis -> {"home_speed", "move_speed"}
        self.groups: dict[str, dict] = {}              # gantry grids, see DEFAULT_GROUPS
        self.seeded: dict[str, list] = {}              # default names already offered per axis
        self.newly_seeded: set = set()                 # (axis, name) added in this load
        self.listeners = []
        self.load()

    # ---------------------------------------------------------------- file
    def load(self):
        self.data = {ax: [[n, p, s] for n, p, s in lst] for ax, lst in DEFAULT_POSITIONS.items()}
        self.defaults = {ax: dict(d) for ax, d in DEFAULT_SEQ_SPEEDS.items()}
        self.groups = {}
        self.seeded = {}
        src = self.path if os.path.exists(self.path) else self.example
        raw = None
        try:
            with open(src, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError, TypeError):
            pass                                       # neither file: the defaults in axes.py
        if isinstance(raw, dict):
            try:
                pos = raw.get("positions", raw if "defaults" not in raw else {})  # old file: no keys
                default_speed = {(ax, n): s for ax, lst in DEFAULT_POSITIONS.items()
                                 for n, _, s in lst}
                self.data = {ax.upper(): [[str(e["name"]), e.get("pos"),
                                           e["speed"] if "speed" in e    # old file: no speed yet
                                           else default_speed.get((ax.upper(), str(e["name"])))]
                                          for e in lst]
                             for ax, lst in pos.items()}
                for ax, d in raw.get("defaults", {}).items():
                    self.defaults.setdefault(ax.upper(), {}).update(
                        {k: d.get(k) for k in SPEED_KINDS if k in d})
                for name, g in raw.get("groups", {}).items():
                    self.groups[name] = self._clean_group(name, g)
                # old file without "seeded": the names it has count as offered already
                self.seeded = {ax: list(v) for ax, v in raw.get("seeded", {}).items()}
                if "seeded" not in raw:
                    self.seeded = {ax: self.names(ax) for ax in self.data}
                self._to_mm(raw.get("units", {}))
            except (KeyError, TypeError, AttributeError):
                pass
        # default names this file has never offered are added once (a removed one stays gone)
        self.newly_seeded = set()
        for ax, lst in DEFAULT_POSITIONS.items():
            offered = self.seeded.setdefault(ax, [])
            for n, p, s in lst:
                if n not in offered:
                    offered.append(n)
                    if not self.has_simple(ax, n):
                        self.data.setdefault(ax, []).append([n, p, s])
                        self.newly_seeded.add((ax, n))
        for name, g in DEFAULT_GROUPS.items():
            if name not in self.groups:
                self.groups[name] = self._clean_group(name, g)

    def _to_mm(self, file_units):
        """Gantry axes are stored in mm (and mm/s) since 2026-12-02. Values from a file that
        doesn't say so yet were steps: convert them once."""
        def conv(ax, v):
            return None if v is None else units.from_steps(ax, float(v))
        for ax in STEPS_PER_MM:
            if file_units.get(ax) == "mm":
                continue
            for e in self.data.get(ax, []):
                e[1], e[2] = conv(ax, e[1]), conv(ax, e[2])
            for k, v in list(self.defaults.get(ax, {}).items()):
                self.defaults[ax][k] = conv(ax, v)
            for g in self.groups.values():
                for key in TEACH_KEYS:
                    if g[key].get(ax) is not None:
                        g[key][ax] = conv(ax, g[key][ax])
                for fix in g["fix"].values():
                    if fix.get(ax) is not None:
                        fix[ax] = conv(ax, fix[ax])

    @staticmethod
    def _clean_group(name, g):
        dflt = DEFAULT_GROUPS.get(name, {})
        out = dict(count=int(g.get("count", dflt.get("count", 1))),
                   per_row=max(1, int(g.get("per_row", dflt.get("per_row", 1)))))
        for key in TEACH_KEYS:
            out[key] = {ax: g.get(key, {}).get(ax) for ax in GANTRY_AXES}
        out["fix"] = {str(k): {ax: v.get(ax) for ax in GANTRY_AXES}
                      for k, v in g.get("fix", {}).items()}
        return out

    def save(self):
        out = {"positions": {ax: [{"name": n, "pos": p, "speed": s} for n, p, s in lst]
                             for ax, lst in self.data.items()},
               "defaults": self.defaults,
               "groups": self.groups,
               "seeded": self.seeded,
               "units": {ax: "mm" for ax in STEPS_PER_MM}}      # gantry values are mm(/s)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
        replace_file(tmp, self.path)

    def changed(self):
        self.save()
        for fn in list(self.listeners):
            fn()

    # ---------------------------------------------------------------- names
    def names(self, axis):
        """The plain named positions of an axis (not the numbered groups)."""
        return [e[0] for e in self.data.get(axis, [])]

    def has_simple(self, axis, name):
        return name in self.names(axis)

    def group_names(self, axis):
        """Numbered groups that give this axis a value (the gantry axes)."""
        return list(self.groups) if axis in GANTRY_AXES else []

    def split_group(self, name):
        """'Pipette tip 17' -> ('Pipette tip', 17) if that group and number exist, else None."""
        head, _, num = str(name).rpartition(" ")
        g = self.groups.get(head)
        if g and num.isdigit() and 1 <= int(num) <= g["count"]:
            return head, int(num)
        return None

    def has(self, axis, name):
        if self.has_simple(axis, name):
            return True
        return axis in GANTRY_AXES and self.split_group(name) is not None

    def _entry(self, axis, name):
        for e in self.data.get(axis, []):
            if e[0] == name:
                return e
        return None

    def get(self, axis, name):
        """The position in steps (servo: degrees), or None if unknown or not set."""
        e = self._entry(axis, name)
        if e:
            return e[1]
        sg = self.split_group(name) if axis in GANTRY_AXES else None
        return self.group_value(sg[0], sg[1], axis) if sg else None

    def get_speed(self, axis, name):
        e = self._entry(axis, name)
        return e[2] if e else None                     # groups: the axis' default move speed

    def set(self, axis, name, pos, speed=None, keep_speed=False):
        e = self._entry(axis, name)
        if e is None:
            raise KeyError(name)
        e[1] = pos
        if not keep_speed:
            e[2] = speed
        self.changed()

    def add(self, axis, name, pos, speed=None):
        if self.has(axis, name):
            raise ValueError(f"'{name}' already exists for {axis}")
        if self.split_group(name) or name in self.groups:
            raise ValueError(f"'{name}' clashes with a numbered group name")
        self.data.setdefault(axis, []).append([name, pos, speed])
        self.changed()

    def remove(self, axis, name):
        self.data[axis] = [e for e in self.data.get(axis, []) if e[0] != name]
        self.changed()

    # ---------------------------------------------------------------- groups (grids)
    def group_value(self, group, n, axis):
        """Value of number n of a group for one axis: the hand correction if there is one,
        else number 1 + column * (number 2 - number 1) + row * (row 2 start - number 1)."""
        g = self.groups[group]
        fixed = g["fix"].get(str(n), {}).get(axis)
        if fixed is not None:
            return fixed
        c = g["per_row"]
        row, col = divmod(n - 1, c)
        p1, p2, r2 = (g[k].get(axis) for k in TEACH_KEYS)
        if p1 is None or (col and p2 is None) or (row and r2 is None):
            return None
        v = p1 + col * ((p2 or p1) - p1) + row * ((r2 or p1) - p1)
        return round(v, 3) if units.is_mm(axis) else int(round(v))

    def teach_numbers(self, group):
        """The numbers that are taught for a group: (1, 2, per_row + 1)."""
        return 1, 2, self.groups[group]["per_row"] + 1

    def set_teach(self, group, key, values: dict):
        self.groups[group][key] = {ax: values.get(ax) for ax in GANTRY_AXES}
        self.changed()

    def set_fix(self, group, n, values):
        """values None = remove the correction of number n."""
        if values is None:
            self.groups[group]["fix"].pop(str(n), None)
        else:
            self.groups[group]["fix"][str(n)] = {ax: values.get(ax) for ax in GANTRY_AXES}
        self.changed()

    def set_per_row(self, group, per_row):
        self.groups[group]["per_row"] = max(1, int(per_row))
        self.changed()

    def import_previous(self):
        """Fill EMPTY gantry values from the previous group's calibration (PREVIOUS_GROUP_* in
        axes.py). A value that is already set is never changed. Returns (filled, new_points)."""
        filled, new_points = 0, []
        for name, vals in PREVIOUS_GROUP_POINTS.items():
            if not any(self.has_simple(ax, name) for ax in GANTRY_AXES):
                new_points.append(name)
            for ax in GANTRY_AXES:                       # a point exists on all four axes
                e = self._entry(ax, name)
                if e is None:
                    e = [name, None, None]
                    self.data.setdefault(ax, []).append(e)
                if e[1] is None and vals.get(ax) is not None:
                    e[1] = vals[ax]
                    filled += 1
        for group, teach in PREVIOUS_GROUP_TEACH.items():
            g = self.groups.get(group)
            if not g:
                continue
            for key, vals in teach.items():
                for ax, v in vals.items():
                    if g[key].get(ax) is None:
                        g[key][ax] = v
                        filled += 1
        self.changed()
        return filled, new_points

    # ---------------------------------------------------------------- default speeds
    def get_default(self, axis, kind):
        return self.defaults.get(axis, {}).get(kind)

    def set_default(self, axis, kind, value):
        if self.get_default(axis, kind) != value:
            self.defaults.setdefault(axis, {})[kind] = value
            self.changed()


def _find_panel(app, axis):
    return app.panels.get(axis)


def _title(axis):
    return (AXES.get(axis) or SERVOS.get(axis) or {"title": axis})["title"]


def _limits(axis):
    """Allowed values: mm or steps for an axis, degrees for a servo."""
    if axis in SERVOS:
        return SERVOS[axis]["min"], SERVOS[axis]["max"]
    return -units.pos_limit(axis), units.pos_limit(axis)


def _num(axis, text, lo, hi):
    """A typed number in the axis' unit (float for mm axes), or None if invalid."""
    v = units.number(axis, text) if axis not in SERVOS else _int_or_none(text, lo, hi)
    return v if v is not None and lo - 1e-9 <= v <= hi + 1e-9 else None


def current_value(app, axis):
    """Where an axis (mm / steps) or servo (degrees) is now, or None."""
    if axis in SERVOS:
        p = app.servo_panels.get(axis)
        txt = p.pos_var.get().rstrip("°") if p else ""
        try:
            return int(float(txt))
        except ValueError:
            return None
    p = _find_panel(app, axis)
    return units.from_steps(axis, p.pos_steps) if p else None


def send_goto(app, axis, pos, speed=None):
    """Drive an axis (at speed / its default move speed / its panel speed) or a servo there.
    pos and speed are in the axis' unit (mm, mm/s for the gantry)."""
    if axis in SERVOS:
        return app.send(f"{axis} {pos}")
    speed = speed or app.positions.get_default(axis, "move_speed")
    if speed:
        app.send(f"{axis} V {max(1, units.to_sps(axis, speed))}")
    elif not app.panels[axis].apply_speed():
        return False
    return app.send(f"{axis} G {units.to_steps(axis, pos)}")


class SpeedsPanel(ttk.LabelFrame):
    """Default speeds per axis for sequence rows whose speed is 'auto'."""

    def __init__(self, parent, app, axes):
        super().__init__(parent, text="Default speeds  (sequence rows with 'default speed' / "
                                      "auto, and Go to)", padding=6)
        self.app = app
        self.store = app.positions
        pad = {"padx": 4, "pady": 2}
        # axes as COLUMNS, kinds as rows: a compact table that never gets cut off.
        # The "Wait -> collect" row only on pages with such an axis.
        kinds = [k for k in SPEED_KINDS
                 if k != "collect_speed" or any(a in COLLECT_SPEED_AXES for a in axes)]
        heads = {"home_speed": "Home (HOME rows)", "move_speed": "Move (MOVE / GOTO)",
                 "collect_speed": "Wait → collect"}
        for col, ax in enumerate(axes, start=1):
            short = AXES[ax]["title"].split("  ")[0]
            ttk.Label(self, text=f"{short} ({units.speed_unit(ax)})", font=("Segoe UI", 10, "bold"),
                      justify="center").grid(row=0, column=col, **pad)
        self.vars = {}
        for r, kind in enumerate(kinds, start=1):
            ttk.Label(self, text=heads[kind]).grid(row=r, column=0, sticky="w", **pad)
            for col, ax in enumerate(axes, start=1):
                if kind == "collect_speed" and ax not in COLLECT_SPEED_AXES:
                    continue
                v = self.store.get_default(ax, kind)
                var = tk.StringVar(value="" if v is None else units.fmt(ax, v))
                var.trace_add("write", lambda *_, a=ax, k=kind, vr=var: self._changed(a, k, vr))
                ttk.Entry(self, textvariable=var, width=8, justify="right").grid(
                    row=r, column=col, **pad)
                self.vars[(ax, kind)] = var
        note = "Empty = the axis panel's Speed / Home speed."
        if "collect_speed" in kinds:
            note += "  Empty wait→collect = the default move speed."
        ttk.Label(self, text=note, foreground="#666", wraplength=420).grid(      # beside the table
            row=1, column=len(axes) + 1, rowspan=len(kinds), sticky="nw", padx=(24, 4), pady=2)

    def _changed(self, axis, kind, var):
        txt = var.get().strip()
        v = None if txt == "" else units.number(axis, txt)
        if txt == "" or units.speed_ok(axis, v):     # ignore half-typed / invalid input
            self.store.set_default(axis, kind, v)
