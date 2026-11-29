"""
positions.py -- named positions and sequence default speeds, per axis.

PositionStore    saved in gui/positions.json (created from DEFAULT_POSITIONS and
                 DEFAULT_SEQ_SPEEDS in axes.py the first time):
                   positions  axis -> [name, position, speed]   ("Tray 1 position 1", ...)
                   defaults   axis -> {"home_speed", "move_speed"}
                 Sequence rows look these up when they RUN: a GOTO to a name, and any
                 MOVE / GOTO / HOME row whose speed is "auto" (empty).
PositionsPanel   the editable list of positions (+ speed) on a page.
SpeedsPanel      the default home / move speed per axis, under the positions.
"""

import json
import os
import tkinter as tk
from tkinter import messagebox, ttk

from axes import AXES, DEFAULT_POSITIONS, DEFAULT_SEQ_SPEEDS, MAX_SPEED

POSITIONS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "positions.json")
# positions.json is this machine's own file (not in Git). The first time it doesn't exist,
# positions.example.json (in Git) is the starting point; saving then creates positions.json.
POSITIONS_EXAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "positions.example.json")
LIMIT = 10_000_000
SPEED_KINDS = ("home_speed", "move_speed")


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
        self.listeners = []
        self.load()

    # ---------------------------------------------------------------- file
    def load(self):
        self.data = {ax: [[n, p, s] for n, p, s in lst] for ax, lst in DEFAULT_POSITIONS.items()}
        self.defaults = {ax: dict(d) for ax, d in DEFAULT_SEQ_SPEEDS.items()}
        src = self.path if os.path.exists(self.path) else self.example
        try:
            with open(src, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError, TypeError):
            return                                     # neither file: the defaults in axes.py
        try:
            pos = raw.get("positions", raw if "defaults" not in raw else {})  # old file: no keys
            default_speed = {(ax, n): s for ax, lst in DEFAULT_POSITIONS.items() for n, _, s in lst}
            self.data = {ax.upper(): [[str(e["name"]), e.get("pos"),
                                       e["speed"] if "speed" in e        # old file: no speed yet
                                       else default_speed.get((ax.upper(), str(e["name"])))]
                                      for e in lst]
                         for ax, lst in pos.items()}
            for ax, d in raw.get("defaults", {}).items():
                self.defaults.setdefault(ax.upper(), {}).update(
                    {k: d.get(k) for k in SPEED_KINDS if k in d})
        except (KeyError, TypeError, AttributeError):
            pass

    def save(self):
        out = {"positions": {ax: [{"name": n, "pos": p, "speed": s} for n, p, s in lst]
                             for ax, lst in self.data.items()},
               "defaults": self.defaults}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
        os.replace(tmp, self.path)

    def changed(self):
        self.save()
        for fn in list(self.listeners):
            fn()

    # ---------------------------------------------------------------- positions
    def names(self, axis):
        return [e[0] for e in self.data.get(axis, [])]

    def has(self, axis, name):
        return name in self.names(axis)

    def _entry(self, axis, name):
        for e in self.data.get(axis, []):
            if e[0] == name:
                return e
        return None

    def get(self, axis, name):
        """The position in steps, or None if the name is unknown or not set."""
        e = self._entry(axis, name)
        return e[1] if e else None

    def get_speed(self, axis, name):
        e = self._entry(axis, name)
        return e[2] if e else None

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
        self.data.setdefault(axis, []).append([name, pos, speed])
        self.changed()

    def remove(self, axis, name):
        self.data[axis] = [e for e in self.data.get(axis, []) if e[0] != name]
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


class PositionsPanel(ttk.LabelFrame):
    """Editable list of the named positions (+ speed) of the given axes."""

    def __init__(self, parent, app, axes):
        super().__init__(parent, text="Positions  (used by GOTO rows; steps from home)")
        self.app = app
        self.store = app.positions
        self.axes = [a for a in axes if a in self.store.data]
        pad = {"padx": 3, "pady": 2}

        self.tree = ttk.Treeview(self, columns=("axis", "name", "pos", "speed"), show="headings",
                                 height=10, selectmode="browse")
        for c, title, w, anchor in [("axis", "Axis", 90, "w"), ("name", "Name", 140, "w"),
                                    ("pos", "Position", 70, "e"), ("speed", "Speed", 70, "e")]:
            self.tree.heading(c, text=title)
            self.tree.column(c, width=w, anchor=anchor)
        self.tree.grid(row=0, column=0, columnspan=6, sticky="nsew", **pad)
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
                iid = self.tree.insert("", "end", values=(AXES[ax]["title"], name,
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
        for var, lo, hi, what in ((self.pos_var, -LIMIT, LIMIT, "position"),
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
        panel = _find_panel(self.app, ax)
        try:
            v = int(panel.pos_var.get())
        except (AttributeError, ValueError):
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
        speed = self.store.get_speed(ax, name) or self.store.get_default(ax, "move_speed")
        if speed:
            self.app.send(f"{ax} V {speed}")
        elif not self.app.panels[ax].apply_speed():
            return
        self.app.send(f"{ax} G {pos}")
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


class SpeedsPanel(ttk.LabelFrame):
    """Default speeds per axis for sequence rows whose speed is 'auto'."""

    def __init__(self, parent, app, axes):
        super().__init__(parent, text="Sequence default speeds  (rows with speed 'auto')")
        self.app = app
        self.store = app.positions
        pad = {"padx": 3, "pady": 2}
        ttk.Label(self, text="Home speed", foreground="#666").grid(row=0, column=1, **pad)
        ttk.Label(self, text="Move speed", foreground="#666").grid(row=0, column=2, **pad)
        ttk.Label(self, text="(HOME rows)        (MOVE / GOTO rows)", foreground="#888").grid(
            row=0, column=3, sticky="w", **pad)
        self.vars = {}
        for i, ax in enumerate(axes, start=1):
            ttk.Label(self, text=AXES[ax]["title"]).grid(row=i, column=0, sticky="w", **pad)
            for col, kind in enumerate(SPEED_KINDS, start=1):
                v = self.store.get_default(ax, kind)
                var = tk.StringVar(value="" if v is None else str(v))
                var.trace_add("write", lambda *_, a=ax, k=kind, vr=var: self._changed(a, k, vr))
                ttk.Entry(self, textvariable=var, width=7).grid(row=i, column=col, **pad)
                self.vars[(ax, kind)] = var
        ttk.Label(self, text="Empty = the axis panel's Speed / Home speed.", foreground="#555").grid(
            row=len(axes) + 1, column=0, columnspan=4, sticky="w", **pad)

    def _changed(self, axis, kind, var):
        txt = var.get().strip()
        v = None if txt == "" else _int_or_none(txt, 1, MAX_SPEED)
        if txt == "" or v is not None:              # ignore half-typed / invalid input
            self.store.set_default(axis, kind, v)
