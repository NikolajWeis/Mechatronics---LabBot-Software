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
PositionsPanel        the editable list of positions (+ speed) on a page (axes and servos).
GantryPositionsPanel  gantry page: POINTS (X/Y/Z1/Z2 per name) and numbered GROUPS.
SpeedsPanel           the default home / move speed per axis, under the positions.
"""

import json
import os
import tkinter as tk
from tkinter import messagebox, ttk

from axes import (AXES, COLLECT_SPEED_AXES, DEFAULT_GROUPS, DEFAULT_POSITIONS,
                  DEFAULT_SEQ_SPEEDS, GANTRY_AXES, MAX_SPEED, SERVOS)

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
               "seeded": self.seeded}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
        os.replace(tmp, self.path)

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
        return int(round(p1 + col * ((p2 or p1) - p1) + row * ((r2 or p1) - p1)))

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
    """Allowed values: steps for an axis, degrees for a servo."""
    if axis in SERVOS:
        return SERVOS[axis]["min"], SERVOS[axis]["max"]
    return -LIMIT, LIMIT


def current_value(app, axis):
    """Where an axis (steps) or servo (degrees) is now, or None."""
    if axis in SERVOS:
        p = app.servo_panels.get(axis)
        txt = p.pos_var.get().rstrip("°") if p else ""
    else:
        p = _find_panel(app, axis)
        txt = p.pos_var.get() if p else ""
    try:
        return int(float(txt))
    except ValueError:
        return None


def send_goto(app, axis, pos, speed=None):
    """Drive an axis (at speed / its default move speed / its panel speed) or a servo there."""
    if axis in SERVOS:
        return app.send(f"{axis} {pos}")
    speed = speed or app.positions.get_default(axis, "move_speed")
    if speed:
        app.send(f"{axis} V {speed}")
    elif not app.panels[axis].apply_speed():
        return False
    return app.send(f"{axis} G {pos}")


class PositionsPanel(ttk.LabelFrame):
    """Editable list of the named positions (+ speed) of the given axes."""

    def __init__(self, parent, app, axes, height=10):
        only_servos = all(a in SERVOS for a in axes)
        super().__init__(parent, text="Servo positions  (angles; used by SERVO rows and the "
                                      "panel buttons)" if only_servos else
                         "Positions  (used by GOTO rows; steps from home)")
        self.app = app
        self.store = app.positions
        self.axes = [a for a in axes if a in self.store.data]
        pad = {"padx": 3, "pady": 2}

        self.tree = ttk.Treeview(self, columns=("axis", "name", "pos", "speed"), show="headings",
                                 height=height, selectmode="browse")
        for c, title, w, anchor in [("axis", "Axis", 90, "w"), ("name", "Name", 140, "w"),
                                    ("pos", "Position", 70, "e"), ("speed", "Speed", 70, "e")]:
            self.tree.heading(c, text=title)
            self.tree.column(c, width=w, anchor=anchor)
        self.tree.grid(row=0, column=0, columnspan=6, sticky="nsew", **pad)
        self.columnconfigure(0, weight=1)                          # the table fills the width
        sb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=6, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("unset", foreground="#b05000")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._load_selected())

        ed = ttk.Frame(self)
        ed.grid(row=1, column=0, columnspan=7, sticky="w", **pad)
        self.axis_var = tk.StringVar(value=self.axes[0] if self.axes else "")
        self.name_var = tk.StringVar()
        self.pos_var = tk.StringVar()
        self.speed_var = tk.StringVar()
        for col, text in enumerate(("Axis", "Name", "Position", "Speed")):
            ttk.Label(ed, text=text, foreground="#666").grid(row=0, column=col, sticky="w", padx=2)
        ttk.Combobox(ed, textvariable=self.axis_var, values=self.axes, state="readonly",
                     width=11).grid(row=1, column=0, padx=2)
        # (a servo's position is an angle in degrees and has no speed)
        ttk.Entry(ed, textvariable=self.name_var, width=18).grid(row=1, column=1, padx=2)
        ttk.Entry(ed, textvariable=self.pos_var, width=9).grid(row=1, column=2, padx=2)
        ttk.Entry(ed, textvariable=self.speed_var, width=6).grid(row=1, column=3, padx=2)

        bf = ttk.Frame(self)
        bf.grid(row=2, column=0, columnspan=7, sticky="w", **pad)
        for text, cmd in (("Set", self.set_value), ("Use current", self.use_current),
                          ("Go to", self.go_to), ("Add new", self.add_new), ("Remove", self.remove)):
            ttk.Button(bf, text=text, command=cmd).pack(side="left", padx=2)
        self.status_var = tk.StringVar(value="Select a row, type position + speed and press Set, "
                                             "or jog there and press Use current. Empty speed = "
                                             "the axis' default move speed (below).")
        ttk.Label(self, textvariable=self.status_var, foreground="#555", wraplength=380).grid(
            row=3, column=0, columnspan=7, sticky="w", **pad)
        self.store.listeners.append(self.refresh)
        self.refresh()

    # ------------------------------------------------------------- helpers
    def refresh(self, select=None):
        self.tree.delete(*self.tree.get_children())
        for ax in self.axes:
            for name, pos, speed in self.store.data.get(ax, []):
                d = self.store.get_default(ax, "move_speed")
                sp = speed if speed is not None else (f"({d})" if d else "–")
                if ax in SERVOS:
                    sp, pos = "–", (None if pos is None else f"{pos}°")
                iid = self.tree.insert("", "end", values=(_title(ax), name,
                                                          "not set" if pos is None else pos, sp),
                                       tags=("unset",) if pos is None else ())
                if select == (ax, name):
                    self.tree.selection_set(iid)
                    self.tree.see(iid)

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            return None
        i = self.tree.index(sel[0])
        rows = [(ax, n) for ax in self.axes for n in self.store.names(ax)]
        return rows[i] if i < len(rows) else None

    def _load_selected(self):
        s = self._selected()
        if s:
            ax, name = s
            pos, speed = self.store.get(ax, name), self.store.get_speed(ax, name)
            self.axis_var.set(ax)
            self.name_var.set(name)
            self.pos_var.set("" if pos is None else str(pos))
            self.speed_var.set("" if speed is None else str(speed))

    def _read(self):
        """(pos, speed, ok). Empty = None (not set / use the default speed)."""
        out = []
        lo_p, hi_p = _limits(self.axis_var.get())
        for var, lo, hi, what in ((self.pos_var, lo_p, hi_p, "position"),
                                  (self.speed_var, 1, MAX_SPEED, "speed")):
            txt = var.get().strip()
            if txt == "":
                out.append(None)
                continue
            v = _int_or_none(txt, lo, hi)
            if v is None:
                messagebox.showwarning("Positions", f"The {what} must be a whole number "
                                                    f"from {lo} to {hi}.")
                return None, None, False
            out.append(v)
        return out[0], out[1], True

    def _need_selection(self):
        s = self._selected()
        if not s:
            messagebox.showinfo("Positions", "Select a position in the list first.")
        return s

    # ------------------------------------------------------------- buttons
    def set_value(self):
        s = self._need_selection()
        if not s:
            return
        ax, name = s
        pos, speed, ok = self._read()
        if not ok:
            return
        if self.name_var.get().strip() not in ("", name):
            messagebox.showinfo("Positions", "Renaming isn't possible (sequences use the name).\n"
                                "Use Add new for a new name.")
            self.name_var.set(name)
        self.store.set(ax, name, pos, speed)
        self.refresh(select=(ax, name))
        self.status_var.set(f"{name} = {'not set' if pos is None else pos}"
                            f"{'' if speed is None else f' @ {speed} steps/s'}")

    def use_current(self):
        s = self._need_selection()
        if not s:
            return
        ax, name = s
        v = current_value(self.app, ax)
        if v is None:
            messagebox.showwarning("Positions", f"The current position of {ax} is not known.")
            return
        self.pos_var.set(str(v))
        self.store.set(ax, name, v, keep_speed=True)
        self.refresh(select=(ax, name))
        self.status_var.set(f"{name} = {v}  (current position of {ax}). Home the axis before "
                            "using this, so the number means the same every time.")

    def go_to(self):
        s = self._need_selection()
        if not s:
            return
        ax, name = s
        pos = self.store.get(ax, name)
        if pos is None:
            messagebox.showwarning("Positions", f"'{name}' has no value yet.")
            return
        if send_goto(self.app, ax, pos, self.store.get_speed(ax, name)):
            self.status_var.set(f"{ax} going to {name} ({pos})")

    def add_new(self):
        ax, name = self.axis_var.get(), self.name_var.get().strip()
        if not ax or not name:
            messagebox.showinfo("Positions", "Choose the axis and type a name first.")
            return
        if name.lower() == "manual" or "," in name:
            messagebox.showwarning("Positions", "That name can't be used.")
            return
        pos, speed, ok = self._read()
        if not ok:
            return
        try:
            self.store.add(ax, name, pos, speed)
        except ValueError as exc:
            messagebox.showwarning("Positions", str(exc))
            return
        self.refresh(select=(ax, name))
        self.status_var.set(f"Added {name} for {ax}")

    def remove(self):
        s = self._selected()
        if s and messagebox.askyesno("Remove", f"Remove '{s[1]}' ({s[0]})?\n\nSequences that "
                                     "use it will stop with an error at that row."):
            self.store.remove(*s)
            self.refresh()


class GantryPositionsPanel(ttk.LabelFrame):
    """Gantry positions: POINTS (one name, a value per axis X/Y/Z1/Z2) and numbered GROUPS
    (grids such as 'Pipette tip 1-96', calculated from 3 taught numbers)."""

    def __init__(self, parent, app):
        super().__init__(parent, text="Gantry positions  (used by GOTO rows; steps from home)")
        self.app = app
        self.store = app.positions
        pad = {"padx": 3, "pady": 2}
        nb = ttk.Notebook(self)
        nb.grid(row=0, column=0, columnspan=2, sticky="nsew", **pad)
        self.columnconfigure(0, weight=1)
        self._build_points(nb)
        self._build_groups(nb)

        # axes that "Go to" moves (both tabs). X + Y by default: lower Z yourself after.
        gf = ttk.Frame(self)
        gf.grid(row=1, column=0, sticky="w", **pad)
        ttk.Label(gf, text="Go to moves:").pack(side="left")
        self.go_vars = {}
        for ax in GANTRY_AXES:
            v = tk.BooleanVar(value=ax in ("X", "Y"))
            ttk.Checkbutton(gf, text=ax, variable=v).pack(side="left", padx=2)
            self.go_vars[ax] = v
        self.status_var = tk.StringVar(value="Points: select, then Use current (after homing) or "
                                             "type values and press Set.")
        ttk.Label(self, textvariable=self.status_var, foreground="#555", wraplength=420).grid(
            row=2, column=0, columnspan=2, sticky="w", **pad)
        self.store.listeners.append(self.refresh)
        self.refresh()

    # ============================================================== points
    def _build_points(self, nb):
        f = ttk.Frame(nb)
        nb.add(f, text=" Points ")
        f.columnconfigure(0, weight=1)
        cols = ("name",) + tuple(GANTRY_AXES)
        self.p_tree = ttk.Treeview(f, columns=cols, show="headings", height=9, selectmode="browse")
        self.p_tree.heading("name", text="Name")
        self.p_tree.column("name", width=210, anchor="w")
        for ax in GANTRY_AXES:
            self.p_tree.heading(ax, text=ax)
            self.p_tree.column(ax, width=58, anchor="e")
        self.p_tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(f, orient="vertical", command=self.p_tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.p_tree.configure(yscrollcommand=sb.set)
        self.p_tree.tag_configure("unset", foreground="#b05000")
        self.p_tree.bind("<<TreeviewSelect>>", lambda e: self._load_point())

        ed = ttk.Frame(f)
        ed.grid(row=1, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Label(ed, text="Name", foreground="#666").grid(row=0, column=0, sticky="w")
        self.p_name = tk.StringVar()
        ttk.Entry(ed, textvariable=self.p_name, width=26).grid(row=1, column=0, padx=2)
        self.p_vals = {}
        for i, ax in enumerate(GANTRY_AXES, start=1):
            ttk.Label(ed, text=ax, foreground="#666").grid(row=0, column=i, sticky="w")
            v = tk.StringVar()
            ttk.Entry(ed, textvariable=v, width=7).grid(row=1, column=i, padx=1)
            self.p_vals[ax] = v
        bf = ttk.Frame(f)
        bf.grid(row=2, column=0, columnspan=2, sticky="w")
        for text, cmd in (("Set", self.p_set), ("Use current", self.p_use_current),
                          ("Go to", self.p_go), ("Add new", self.p_add), ("Remove", self.p_remove)):
            ttk.Button(bf, text=text, command=cmd).pack(side="left", padx=2)
        ttk.Label(f, text="Empty value = that axis isn't used by the point. Speed = each axis' "
                          "default move speed (below).", foreground="#777", wraplength=420).grid(
            row=3, column=0, columnspan=2, sticky="w")

    def _point_names(self):
        names = []
        for ax in GANTRY_AXES:
            for n in self.store.names(ax):
                if n not in names:
                    names.append(n)
        return names

    def _selected_point(self):
        sel = self.p_tree.selection()
        return self.p_tree.item(sel[0], "values")[0] if sel else None

    def _load_point(self):
        name = self._selected_point()
        if name:
            self.p_name.set(name)
            for ax in GANTRY_AXES:
                v = self.store.get(ax, name) if self.store.has_simple(ax, name) else None
                self.p_vals[ax].set("" if v is None else str(v))

    def _read_vals(self, vars_):
        out = {}
        for ax, var in vars_.items():
            txt = var.get().strip()
            if txt == "":
                out[ax] = None
                continue
            v = _int_or_none(txt, -LIMIT, LIMIT)
            if v is None:
                messagebox.showwarning("Positions", f"{ax} must be a whole number of steps.")
                return None
            out[ax] = v
        return out

    def _current_all(self):
        vals = {ax: current_value(self.app, ax) for ax in GANTRY_AXES}
        missing = [ax for ax, v in vals.items() if v is None]
        if missing:
            messagebox.showwarning("Positions", f"The current position of {', '.join(missing)} "
                                                "is not known (connect first).")
            return None
        return vals

    def _write_point(self, name, vals):
        for ax in GANTRY_AXES:
            if not self.store.has_simple(ax, name):
                self.store.data.setdefault(ax, []).append([name, None, None])
            self.store._entry(ax, name)[1] = vals.get(ax)
        self.store.changed()

    def p_set(self):
        name = self._selected_point()
        if not name:
            messagebox.showinfo("Positions", "Select a point in the list first.")
            return
        vals = self._read_vals(self.p_vals)
        if vals is not None:
            self._write_point(name, vals)
            self.status_var.set(f"{name} set")

    def p_use_current(self):
        name = self._selected_point()
        if not name:
            messagebox.showinfo("Positions", "Select a point in the list first.")
            return
        vals = self._current_all()
        if vals:
            self._write_point(name, vals)
            self.status_var.set(f"{name} = current X/Y/Z1/Z2. Home the axes first, so the "
                                "numbers mean the same every time. Clear a value you don't need.")

    def p_go(self):
        name = self._selected_point()
        if not name:
            messagebox.showinfo("Positions", "Select a point in the list first.")
            return
        self._go({ax: self.store.get(ax, name) if self.store.has_simple(ax, name) else None
                  for ax in GANTRY_AXES}, name)

    def p_add(self):
        name = self.p_name.get().strip()
        if not name or name.lower() == "manual" or "," in name:
            messagebox.showwarning("Positions", "Type a usable name first.")
            return
        if name in self._point_names() or name in self.store.groups or self.store.split_group(name):
            messagebox.showwarning("Positions", f"'{name}' already exists.")
            return
        vals = self._read_vals(self.p_vals)
        if vals is not None:
            self._write_point(name, vals)
            self.status_var.set(f"Added {name}")

    def p_remove(self):
        name = self._selected_point()
        if name and messagebox.askyesno("Remove", f"Remove the point '{name}' (all axes)?\n\n"
                                        "Sequences that use it stop with an error at that row."):
            for ax in GANTRY_AXES:
                self.store.data[ax] = [e for e in self.store.data.get(ax, []) if e[0] != name]
            self.store.changed()

    # ============================================================== groups
    def _build_groups(self, nb):
        f = ttk.Frame(nb)
        nb.add(f, text=" Numbered groups ")
        f.columnconfigure(0, weight=1)
        top = ttk.Frame(f)
        top.grid(row=0, column=0, sticky="w", pady=2)
        self.g_var = tk.StringVar(value=next(iter(self.store.groups), ""))
        cb = ttk.Combobox(top, textvariable=self.g_var, values=list(self.store.groups),
                          state="readonly", width=20)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.g_count_var = tk.StringVar()
        ttk.Label(top, textvariable=self.g_count_var).pack(side="left", padx=6)
        ttk.Label(top, text="per row:").pack(side="left")
        self.g_per_row = tk.StringVar()
        sp = ttk.Spinbox(top, from_=1, to=96, textvariable=self.g_per_row, width=4,
                         command=self._per_row_changed)
        sp.pack(side="left", padx=2)
        sp.bind("<Return>", lambda e: self._per_row_changed())
        sp.bind("<FocusOut>", lambda e: self._per_row_changed())

        cols = ("what",) + tuple(GANTRY_AXES)
        self.g_tree = ttk.Treeview(f, columns=cols, show="headings", height=5, selectmode="browse")
        self.g_tree.heading("what", text="Taught / corrected")
        self.g_tree.column("what", width=170, anchor="w")
        for ax in GANTRY_AXES:
            self.g_tree.heading(ax, text=ax)
            self.g_tree.column(ax, width=58, anchor="e")
        self.g_tree.grid(row=1, column=0, sticky="nsew")
        self.g_tree.tag_configure("unset", foreground="#b05000")
        self.g_tree.tag_configure("fix", foreground="#1f5fa8")
        bf = ttk.Frame(f)
        bf.grid(row=2, column=0, sticky="w", pady=2)
        ttk.Button(bf, text="Use current for selected", command=self.g_teach_current).pack(
            side="left", padx=2)
        ttk.Button(bf, text="Clear selected", command=self.g_clear).pack(side="left", padx=2)

        tf = ttk.LabelFrame(f, text="Check / correct one number")
        tf.grid(row=3, column=0, sticky="ew", pady=4)
        ttk.Label(tf, text="Number").grid(row=0, column=0, padx=2)
        self.g_num = tk.StringVar(value="1")
        nsp = ttk.Spinbox(tf, from_=1, to=96, textvariable=self.g_num, width=5,
                          command=self._show_number)
        nsp.grid(row=0, column=1, padx=2)
        nsp.bind("<Return>", lambda e: self._show_number())
        self.g_num_vals = tk.StringVar(value="")
        ttk.Label(tf, textvariable=self.g_num_vals, font=("Consolas", 9)).grid(
            row=0, column=2, columnspan=3, sticky="w", padx=4)
        ttk.Button(tf, text="Go to", command=self.g_go).grid(row=1, column=0, padx=2, pady=2)
        ttk.Button(tf, text="Correct = current", command=self.g_fix_current).grid(
            row=1, column=1, columnspan=2, sticky="w", padx=2)
        ttk.Button(tf, text="Remove correction", command=self.g_unfix).grid(
            row=1, column=3, sticky="w", padx=2)
        ttk.Label(f, text="Teach 3 numbers (jog there after homing, select the row, Use current): "
                          "number 1, number 2, and the first number of row 2. All other numbers "
                          "are calculated, also for a tilted rack. Check a few with Go to; a "
                          "number that is off can be corrected on its own.",
                  foreground="#777", wraplength=420).grid(row=4, column=0, sticky="w")

    def _group(self):
        return self.g_var.get() if self.g_var.get() in self.store.groups else None

    def _group_rows(self, g):
        """[(label, kind, key)] shown in the group table: kind 'teach' (key p1/p2/row2) or
        'fix' (key = number)."""
        n1, n2, nr = self.store.teach_numbers(g)
        rows = [(f"No. {n1}  (first)", "teach", "p1"), (f"No. {n2}  (next in the row)", "teach", "p2"),
                (f"No. {nr}  (first of row 2)", "teach", "row2")]
        for k in sorted(self.store.groups[g]["fix"], key=int):
            rows.append((f"No. {k}  (corrected)", "fix", k))
        return rows

    def _selected_group_row(self):
        g = self._group()
        sel = self.g_tree.selection()
        if not g or not sel:
            return None
        i = self.g_tree.index(sel[0])
        rows = self._group_rows(g)
        return rows[i] if i < len(rows) else None

    def _per_row_changed(self):
        g = self._group()
        v = _int_or_none(self.g_per_row.get(), 1, 96)
        if g and v and v != self.store.groups[g]["per_row"]:
            self.store.set_per_row(g, v)
            self.status_var.set(f"{g}: {v} per row. The 3rd taught number is now No. {v + 1}: "
                                "teach it again.")

    def g_teach_current(self):
        g, r = self._group(), self._selected_group_row()
        if not g or not r:
            messagebox.showinfo("Positions", "Select a row in the group table first.")
            return
        vals = self._current_all()
        if not vals:
            return
        label, kind, key = r
        if kind == "teach":
            self.store.set_teach(g, key, vals)
        else:
            self.store.set_fix(g, int(key), vals)
        self.status_var.set(f"{g} {label.split('(')[0].strip()} = current position")

    def g_clear(self):
        g, r = self._group(), self._selected_group_row()
        if not g or not r:
            return
        label, kind, key = r
        if kind == "teach":
            self.store.set_teach(g, key, {})
        else:
            self.store.set_fix(g, int(key), None)

    def _number(self):
        g = self._group()
        n = _int_or_none(self.g_num.get(), 1, self.store.groups[g]["count"]) if g else None
        if g and n is None:
            messagebox.showwarning("Positions", f"Number must be 1-{self.store.groups[g]['count']}.")
        return g, n

    def _show_number(self):
        g = self._group()
        n = _int_or_none(self.g_num.get(), 1, self.store.groups[g]["count"]) if g else None
        if g and n:
            vals = [self.store.group_value(g, n, ax) for ax in GANTRY_AXES]
            fixed = str(n) in self.store.groups[g]["fix"]
            self.g_num_vals.set("  ".join(f"{ax} {'–' if v is None else v}"
                                          for ax, v in zip(GANTRY_AXES, vals))
                                + ("  (corrected)" if fixed else ""))
        else:
            self.g_num_vals.set("")

    def g_go(self):
        g, n = self._number()
        if g and n:
            self._go({ax: self.store.group_value(g, n, ax) for ax in GANTRY_AXES}, f"{g} {n}")

    def g_fix_current(self):
        g, n = self._number()
        if g and n:
            vals = self._current_all()
            if vals:
                self.store.set_fix(g, n, vals)
                self.status_var.set(f"{g} {n} corrected to the current position")

    def g_unfix(self):
        g, n = self._number()
        if g and n and str(n) in self.store.groups[g]["fix"]:
            self.store.set_fix(g, n, None)
            self.status_var.set(f"{g} {n}: correction removed (calculated again)")

    # ============================================================== shared
    def _go(self, vals, label):
        axes = [ax for ax in GANTRY_AXES if self.go_vars[ax].get()]
        if not axes:
            messagebox.showinfo("Go to", "Tick at least one axis under 'Go to moves'.")
            return
        missing = [ax for ax in axes if vals.get(ax) is None]
        if missing:
            messagebox.showwarning("Go to", f"{label}: no value for {', '.join(missing)}.")
            return
        for ax in axes:
            send_goto(self.app, ax, vals[ax])
        self.status_var.set(f"Going to {label}: " + ", ".join(f"{ax} {vals[ax]}" for ax in axes))

    def refresh(self):
        # points
        sel = self._selected_point()
        self.p_tree.delete(*self.p_tree.get_children())
        for name in self._point_names():
            vals = [self.store.get(ax, name) if self.store.has_simple(ax, name) else None
                    for ax in GANTRY_AXES]
            iid = self.p_tree.insert("", "end", values=[name] + ["–" if v is None else v
                                                                for v in vals],
                                     tags=("unset",) if all(v is None for v in vals) else ())
            if name == sel:
                self.p_tree.selection_set(iid)
        # groups
        g = self._group()
        gsel = self.g_tree.selection()
        gi = self.g_tree.index(gsel[0]) if gsel else None
        self.g_tree.delete(*self.g_tree.get_children())
        if g:
            grp = self.store.groups[g]
            self.g_count_var.set(f"numbers 1-{grp['count']},")
            self.g_per_row.set(str(grp["per_row"]))
            for i, (label, kind, key) in enumerate(self._group_rows(g)):
                src = grp[key] if kind == "teach" else grp["fix"][key]
                vals = [src.get(ax) for ax in GANTRY_AXES]
                tag = "fix" if kind == "fix" else ("unset" if all(v is None for v in vals) else "")
                iid = self.g_tree.insert("", "end", values=[label] + ["–" if v is None else v
                                                                     for v in vals], tags=(tag,))
                if i == gi:
                    self.g_tree.selection_set(iid)
        self._show_number()


class SpeedsPanel(ttk.LabelFrame):
    """Default speeds per axis for sequence rows whose speed is 'auto'."""

    def __init__(self, parent, app, axes):
        super().__init__(parent, text="Sequence default speeds  (rows with speed 'auto')")
        self.app = app
        self.store = app.positions
        pad = {"padx": 3, "pady": 2}
        # the third column ("Wait -> collect") only on pages with such an axis
        kinds = [k for k in SPEED_KINDS
                 if k != "collect_speed" or any(a in COLLECT_SPEED_AXES for a in axes)]
        heads = {"home_speed": ("Home speed", "HOME rows"),
                 "move_speed": ("Move speed", "MOVE / GOTO, auto"),
                 "collect_speed": ("Wait → collect speed", "rows set to 'wait→collect'")}
        for col, kind in enumerate(kinds, start=1):
            ttk.Label(self, text=heads[kind][0], foreground="#444").grid(row=0, column=col, **pad)
            ttk.Label(self, text=f"({heads[kind][1]})", foreground="#888").grid(
                row=1, column=col, **pad)
        self.vars = {}
        for i, ax in enumerate(axes, start=2):
            ttk.Label(self, text=AXES[ax]["title"]).grid(row=i, column=0, sticky="w", **pad)
            for col, kind in enumerate(kinds, start=1):
                if kind == "collect_speed" and ax not in COLLECT_SPEED_AXES:
                    continue
                v = self.store.get_default(ax, kind)
                var = tk.StringVar(value="" if v is None else str(v))
                var.trace_add("write", lambda *_, a=ax, k=kind, vr=var: self._changed(a, k, vr))
                ttk.Entry(self, textvariable=var, width=7).grid(row=i, column=col, **pad)
                self.vars[(ax, kind)] = var
        note = "Empty = the axis panel's Speed / Home speed."
        if "collect_speed" in kinds:
            note += "  Empty wait→collect = the normal auto speed."
        ttk.Label(self, text=note, foreground="#555", wraplength=420).grid(
            row=len(axes) + 2, column=0, columnspan=len(kinds) + 1, sticky="w", **pad)

    def _changed(self, axis, kind, var):
        txt = var.get().strip()
        v = None if txt == "" else _int_or_none(txt, 1, MAX_SPEED)
        if txt == "" or v is not None:              # ignore half-typed / invalid input
            self.store.set_default(axis, kind, v)
