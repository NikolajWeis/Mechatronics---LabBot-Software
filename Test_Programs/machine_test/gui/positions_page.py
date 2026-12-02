"""
positions_page.py -- the Positions tab: every named position, one sub-tab per machine page.

  Gantry & toolhead   Points           one name, a value for X / Y / Z1 / Z2 (mm)
                      Numbered groups  a clickable grid (tube 1-36, tip 1-96, final tray 1-96)
                      Servo angles     the gripper jaw
  Tray / Shakers      a list per axis (name, value, speed), incl. the tube-opener angles

Every view has a card on the right for the selected position: the values, the axes' live
position ("now"), Use current / Go to / Save / Add new / Remove. The default speeds of the
page's axes are at the bottom. The jog keys of the matching machine page work here too
(machine_gui._key_target), so you can jog and teach without switching tabs.
"""

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import units
from axes import GANTRY_AXES, PAGES, SERVOS
from positions import SpeedsPanel, _limits, _num, _title, current_value, send_goto
from ui import ScrollColumn, autowrap, row_height

C_UNSET = "#b05000"      # name without a value
C_TAUGHT = "#2e8b57"     # group number that is taught (1, 2, first of row 2)
C_FIX = "#1f5fa8"        # group number corrected by hand
C_CALC = "#dde6f2"       # group number calculated from the taught ones
C_NONE = "#eeeeee"       # group number that can't be calculated yet
FONT = ("Segoe UI", 11)
FONT_B = ("Segoe UI", 11, "bold")
FONT_T = ("Segoe UI", 14, "bold")
FONT_V = ("Segoe UI", 13)


def _style(widget):
    s = ttk.Style(widget)
    s.configure("Pos.Treeview", rowheight=row_height(FONT), font=FONT)
    s.configure("Pos.Treeview.Heading", font=FONT_B)
    s.configure("Card.TLabelframe.Label", font=FONT_B)


def _live(app, axis):
    """The axis' live position as text ('–' when not connected)."""
    if not app.connected():
        return "–"
    v = current_value(app, axis)
    if v is None:
        return "–"
    return f"{v}°" if axis in SERVOS else units.fmt(axis, v)


class PositionsPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=6)
        _style(self)
        self.app = app
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        self.sections = []                      # [(page key, Section)]
        for key, title, axes, _ in PAGES:
            if axes:
                sec = Section(self.nb, app, key, axes)
                self.nb.add(sec, text=f"  {title}  ")
                self.sections.append((key, sec))
        # the jog keys go to the app first (the tab bars would switch tabs with Left/Right)
        for nb in [self.nb] + [s.sub for _, s in self.sections if s.sub]:
            for k in ("Left", "Right", "Up", "Down"):
                nb.bind(f"<KeyPress-{k}>", app.on_key_press)
            nb.bind("<<NotebookTabChanged>>", lambda e: app.root.after_idle(app._focus_window))
        self.after(300, self._tick)

    def current_key(self):
        """The machine page whose positions are shown (its jog keys work here)."""
        try:
            return self.sections[self.nb.index(self.nb.select())][0]
        except (tk.TclError, IndexError):
            return None

    def _tick(self):
        if self.app.current_page() == "positions":
            key = self.current_key()
            for k, sec in self.sections:
                if k == key:
                    sec.update_live()
        self.after(300, self._tick)


class Section(ttk.Frame):
    """One machine page's positions: the views (sub-tabs on the gantry) + default speeds."""

    def __init__(self, parent, app, key, axes):
        super().__init__(parent, padding=4)
        store = app.positions
        servos = [s for s, d in SERVOS.items() if d["page"] == key and s in store.data]
        gantry = [a for a in axes if a in GANTRY_AXES]
        listed = [a for a in axes if a not in GANTRY_AXES and a in store.data]
        self.views = []
        self.sub = None
        # default speeds: on the gantry their own inner tab (three tab rows leave little
        # height); elsewhere at the bottom, packed first so the list shrinks, not these
        speed_axes = [a for a in axes if a in store.defaults or a in store.data]
        if speed_axes and not gantry:
            SpeedsPanel(self, app, speed_axes).pack(side="bottom", fill="x", pady=(8, 0))
        if gantry:
            self.sub = ttk.Notebook(self)
            self.sub.pack(fill="both", expand=True)
            for title, view in (("Points", PointsView(self.sub, app, gantry)),
                                ("Numbered groups", GroupsView(self.sub, app, gantry))):
                self.sub.add(view, text=f"  {title}  ")
                self.views.append(view)
            if listed + servos:
                view = ListView(self.sub, app, listed + servos)
                self.sub.add(view, text="  Servo angles  " if not listed else "  Other  ")
                self.views.append(view)
            if speed_axes:
                sf = ttk.Frame(self.sub, padding=4)
                SpeedsPanel(sf, app, speed_axes).pack(fill="x", anchor="n")
                self.sub.add(sf, text="  Default speeds  ")
        else:
            view = ListView(self, app, listed + servos)
            view.pack(fill="both", expand=True)
            self.views.append(view)

    def update_live(self):
        for v in self.views:
            v.update_live()


# ============================================================================ list
class ListView(ttk.Frame):
    """Named positions of single axes / servos: a grouped list + a card."""

    def __init__(self, parent, app, axes):
        super().__init__(parent, padding=4)
        self.app = app
        self.store = app.positions
        self.axes = axes
        self.columnconfigure(0, weight=3)
        self.columnconfigure(1, weight=2)
        self.rowconfigure(0, weight=1)

        lf = ttk.Frame(self)
        lf.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(lf, columns=("value", "speed"), style="Pos.Treeview",
                                 selectmode="browse")
        self.tree.heading("#0", text="Name", anchor="w")
        self.tree.heading("value", text="Value")
        self.tree.heading("speed", text="Speed")
        self.tree.column("#0", width=230, stretch=True)
        self.tree.column("value", width=110, anchor="e", stretch=False)
        self.tree.column("speed", width=110, anchor="e", stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("axis", font=FONT_B, background="#eef3fb")
        self.tree.tag_configure("unset", foreground=C_UNSET)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._load())

        card = ttk.LabelFrame(self, text="Selected position", style="Card.TLabelframe", padding=10)
        card.grid(row=0, column=1, sticky="nsew")
        card.columnconfigure(3, weight=1)                   # units stay next to their fields
        self.title_var = tk.StringVar(value="Select a position")
        ttk.Label(card, textvariable=self.title_var, font=FONT_T, wraplength=320).grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 2))
        self.axis_var = tk.StringVar(value="")
        ttk.Label(card, textvariable=self.axis_var, foreground="#666").grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(0, 8))
        ttk.Label(card, text="Value", font=FONT_B).grid(row=2, column=0, sticky="w")
        self.val_var = tk.StringVar()
        ttk.Entry(card, textvariable=self.val_var, font=FONT_V, width=10).grid(
            row=2, column=1, sticky="w", padx=6)
        self.unit_var = tk.StringVar()
        ttk.Label(card, textvariable=self.unit_var).grid(row=2, column=2, sticky="w")
        self.now_var = tk.StringVar(value="")
        ttk.Label(card, textvariable=self.now_var, foreground="#2a6099").grid(
            row=3, column=1, columnspan=3, sticky="w", padx=6)
        ttk.Label(card, text="Speed", font=FONT_B).grid(row=4, column=0, sticky="w", pady=(8, 0))
        self.speed_var = tk.StringVar()
        self.speed_entry = ttk.Entry(card, textvariable=self.speed_var, font=FONT_V, width=10)
        self.speed_entry.grid(row=4, column=1, sticky="w", padx=6, pady=(8, 0))
        self.sunit_var = tk.StringVar()
        ttk.Label(card, textvariable=self.sunit_var).grid(row=4, column=2, sticky="w", pady=(8, 0))
        ttk.Label(card, text="Empty speed = the axis' default speed (below).",
                  foreground="#777").grid(row=5, column=0, columnspan=4, sticky="w")
        bf = ttk.Frame(card)
        bf.grid(row=6, column=0, columnspan=4, sticky="w", pady=(12, 0))
        for text, cmd in (("Use current", self.use_current), ("Go to", self.go_to),
                          ("Save", self.save)):
            ttk.Button(bf, text=text, command=cmd).pack(side="left", padx=(0, 4))
        bf2 = ttk.Frame(card)
        bf2.grid(row=7, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Button(bf2, text="Add new…", command=self.add_new).pack(side="left", padx=(0, 4))
        ttk.Button(bf2, text="Remove", command=self.remove).pack(side="left")
        self.status_var = tk.StringVar(value="")
        ttk.Label(card, textvariable=self.status_var, foreground="#555", wraplength=330).grid(
            row=8, column=0, columnspan=4, sticky="w", pady=(10, 0))
        self.sel = None                         # (axis, name)
        self.store.listeners.append(self.refresh)
        self.refresh()

    def refresh(self):
        keep = self.sel
        self.tree.delete(*self.tree.get_children())
        for ax in self.axes:
            parent = self.tree.insert("", "end", iid=f"#{ax}", text=_title(ax), open=True,
                                      tags=("axis",))
            for name, pos, speed in self.store.data.get(ax, []):
                if ax in SERVOS:
                    val, sp = ("not set" if pos is None else f"{pos}°"), ""
                else:
                    val = "not set" if pos is None else f"{units.fmt(ax, pos)} {units.unit(ax)}"
                    d = self.store.get_default(ax, "move_speed")
                    sp = (units.fmt(ax, speed) if speed is not None
                          else f"({units.fmt(ax, d)})" if d else "default")
                self.tree.insert(parent, "end", iid=f"{ax}|{name}", text=name, values=(val, sp),
                                 tags=("unset",) if pos is None else ())
        if keep and self.tree.exists(f"{keep[0]}|{keep[1]}"):
            self.tree.selection_set(f"{keep[0]}|{keep[1]}")

    def _load(self):
        sel = self.tree.selection()
        if not sel or sel[0].startswith("#"):
            return
        ax, name = sel[0].split("|", 1)
        self.sel = (ax, name)
        pos, speed = self.store.get(ax, name), self.store.get_speed(ax, name)
        self.title_var.set(name)
        self.axis_var.set(_title(ax))
        servo = ax in SERVOS
        self.val_var.set("" if pos is None else (str(pos) if servo else units.fmt(ax, pos)))
        self.unit_var.set("°" if servo else units.unit(ax))
        self.speed_var.set("" if speed is None or servo else units.fmt(ax, speed))
        self.sunit_var.set("" if servo else units.speed_unit(ax))
        self.speed_entry.configure(state="disabled" if servo else "normal")
        self.status_var.set("")
        self.update_live()

    def update_live(self):
        if self.sel:
            self.now_var.set(f"now: {_live(self.app, self.sel[0])}")

    def _need(self):
        if not self.sel:
            messagebox.showinfo("Positions", "Select a position in the list first.")
        return self.sel

    def _read(self):
        ax = self.sel[0]
        lo, hi = _limits(ax)
        txt = self.val_var.get().strip()
        pos = None if txt == "" else _num(ax, txt, lo, hi)
        if txt and pos is None:
            messagebox.showwarning("Positions", f"The value must be a number from "
                                                f"{units.fmt(ax, lo)} to {units.fmt(ax, hi)}.")
            return None, None, False
        speed = None
        if ax not in SERVOS and self.speed_var.get().strip():
            speed = units.number(ax, self.speed_var.get())
            if not units.speed_ok(ax, speed):
                messagebox.showwarning("Positions", "The speed is not valid "
                                                    f"({units.speed_unit(ax)}).")
                return None, None, False
        return pos, speed, True

    def save(self):
        if not self._need():
            return
        pos, speed, ok = self._read()
        if ok:
            self.store.set(self.sel[0], self.sel[1], pos, speed)
            self.status_var.set("Saved ✔")

    def use_current(self):
        if not self._need():
            return
        ax, name = self.sel
        v = current_value(self.app, ax)
        if v is None or not self.app.connected():
            messagebox.showwarning("Positions", f"The current position of {ax} isn't known "
                                                "(connect first).")
            return
        self.store.set(ax, name, v, keep_speed=True)
        self.status_var.set(f"Set to the current position ({units.fmt(ax, v) if ax not in SERVOS else v}). "
                            "Home the axis first, so it means the same every time.")
        self._load()

    def go_to(self):
        if not self._need():
            return
        ax, name = self.sel
        pos = self.store.get(ax, name)
        if pos is None:
            messagebox.showwarning("Positions", f"'{name}' has no value yet.")
            return
        if send_goto(self.app, ax, pos, self.store.get_speed(ax, name)):
            self.status_var.set(f"Going to {name}…")

    def add_new(self):
        ax = self.sel[0] if self.sel else self.axes[0]
        sel = self.tree.selection()
        if sel and sel[0].startswith("#"):
            ax = sel[0][1:]
        name = simpledialog.askstring("Add position", f"Name of the new position for "
                                                      f"{_title(ax)}:", parent=self)
        if not name or not name.strip():
            return
        name = name.strip()
        try:
            self.store.add(ax, name, None)
        except ValueError as exc:
            messagebox.showwarning("Positions", str(exc))
            return
        self.sel = (ax, name)
        self.refresh()
        self._load()
        self.status_var.set("Added: give it a value (type it, or jog there and Use current).")

    def remove(self):
        if self._need() and messagebox.askyesno(
                "Remove", f"Remove '{self.sel[1]}'?\n\nSequences that use it stop with an "
                          "error at that row."):
            self.store.remove(*self.sel)
            self.sel = None
            self.title_var.set("Select a position")
            self.refresh()


# ============================================================================ gantry points
class PointsView(ttk.Frame):
    """Gantry points: one name, a value for each of X / Y / Z1 / Z2."""

    def __init__(self, parent, app, axes):
        super().__init__(parent, padding=4)
        self.app = app
        self.store = app.positions
        self.axes = axes
        self.columnconfigure(0, weight=3)
        self.columnconfigure(1, weight=2)
        self.rowconfigure(0, weight=1)

        lf = ttk.Frame(self)
        lf.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(lf, columns=tuple(axes), show="tree headings",
                                 style="Pos.Treeview", selectmode="browse")
        self.tree.heading("#0", text="Name", anchor="w")
        self.tree.column("#0", width=250, stretch=True)
        for ax in axes:
            self.tree.heading(ax, text=f"{ax} (mm)")
            self.tree.column(ax, width=80, anchor="e", stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("unset", foreground=C_UNSET)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._load())
        ttk.Button(lf, text="Fill from previous group…", command=self.import_previous).grid(
            row=1, column=0, sticky="w", pady=(6, 0))

        card = ttk.LabelFrame(self, text="Selected point", style="Card.TLabelframe", padding=10)
        card.grid(row=0, column=1, sticky="nsew")
        self.title_var = tk.StringVar(value="Select a point")
        ttk.Label(card, textvariable=self.title_var, font=FONT_T, wraplength=330).grid(
            row=0, column=0, columnspan=5, sticky="w", pady=(0, 6))
        bf = ttk.Frame(card)                       # buttons first: always visible
        bf.grid(row=1, column=0, columnspan=5, sticky="w", pady=(0, 10))
        for text, cmd in (("Use current (all)", self.use_all), ("Go to", self.go_to),
                          ("Save", self.save), ("Add new…", self.add_new), ("Remove", self.remove)):
            ttk.Button(bf, text=text, command=cmd).pack(side="left", padx=(0, 4))
        for col, text in enumerate(("", "Value (mm)", "", "Now", "")):
            ttk.Label(card, text=text, foreground="#666").grid(row=2, column=col, sticky="w")
        self.vals, self.nows, self.go = {}, {}, {}
        for i, ax in enumerate(axes, start=3):
            ttk.Label(card, text=ax, font=FONT_B, width=3).grid(row=i, column=0, sticky="w")
            v = tk.StringVar()
            ttk.Entry(card, textvariable=v, font=FONT_V, width=9).grid(row=i, column=1, padx=4, pady=2)
            self.vals[ax] = v
            ttk.Button(card, text="← now", width=6,
                       command=lambda a=ax: self.use_one(a)).grid(row=i, column=2, padx=2)
            n = tk.StringVar(value="–")
            ttk.Label(card, textvariable=n, foreground="#2a6099", width=8).grid(row=i, column=3, sticky="w")
            self.nows[ax] = n
            g = tk.BooleanVar(value=ax in ("X", "Y"))
            ttk.Checkbutton(card, text="go", variable=g).grid(row=i, column=4, sticky="w")
            self.go[ax] = g
        r = len(axes) + 3
        self.status_var = tk.StringVar(value="")
        ttk.Label(card, textvariable=self.status_var, foreground="#555", wraplength=420).grid(
            row=r, column=0, columnspan=5, sticky="w", pady=(8, 0))
        ttk.Label(card, text="Empty = this point doesn't use that axis.  'go' = the axes Go to "
                             "moves (X + Y by default: lower Z yourself).",
                  foreground="#777", wraplength=420).grid(row=r + 1, column=0, columnspan=5,
                                                         sticky="w", pady=(4, 0))
        self.sel = None
        self.store.listeners.append(self.refresh)
        self.refresh()

    def _names(self):
        names = []
        for ax in self.axes:
            for n in self.store.names(ax):
                if n not in names:
                    names.append(n)
        return names

    def _value(self, ax, name):
        return self.store.get(ax, name) if self.store.has_simple(ax, name) else None

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for name in self._names():
            vals = [self._value(ax, name) for ax in self.axes]
            self.tree.insert("", "end", iid=name, text=name,
                             values=[units.fmt(ax, v) for ax, v in zip(self.axes, vals)],
                             tags=("unset",) if all(v is None for v in vals) else ())
        if self.sel and self.tree.exists(self.sel):
            self.tree.selection_set(self.sel)

    def _load(self):
        sel = self.tree.selection()
        if not sel:
            return
        self.sel = sel[0]
        self.title_var.set(self.sel)
        for ax in self.axes:
            v = self._value(ax, self.sel)
            self.vals[ax].set("" if v is None else units.fmt(ax, v))
        self.status_var.set("")

    def update_live(self):
        for ax in self.axes:
            self.nows[ax].set(_live(self.app, ax))

    def _need(self):
        if not self.sel:
            messagebox.showinfo("Positions", "Select a point in the list first.")
        return self.sel

    def _read(self):
        out = {}
        for ax in self.axes:
            txt = self.vals[ax].get().strip()
            if txt == "":
                out[ax] = None
                continue
            v = _num(ax, txt, -units.pos_limit(ax), units.pos_limit(ax))
            if v is None:
                messagebox.showwarning("Positions", f"{ax} must be a number (mm).")
                return None
            out[ax] = v
        return out

    def _write(self, name, vals):
        for ax in self.axes:
            e = self.store._entry(ax, name)
            if e is None:
                e = [name, None, None]
                self.store.data.setdefault(ax, []).append(e)
            e[1] = vals.get(ax)
        self.store.changed()

    def save(self):
        if self._need():
            vals = self._read()
            if vals is not None:
                self._write(self.sel, vals)
                self.status_var.set("Saved ✔")

    def use_one(self, ax):
        if not self.app.connected():
            messagebox.showwarning("Positions", "Connect first.")
            return
        v = current_value(self.app, ax)
        if v is not None:
            self.vals[ax].set(units.fmt(ax, v))
            self.status_var.set(f"{ax} = current position. Press Save to keep it.")

    def use_all(self):
        if not self._need():
            return
        if not self.app.connected():
            messagebox.showwarning("Positions", "Connect first.")
            return
        for ax in self.axes:
            self.use_one(ax)
        self.save()
        self.status_var.set("Saved the current X / Y / Z1 / Z2. Clear a value the point "
                            "doesn't need, then Save.")

    def go_to(self):
        if not self._need():
            return
        axes = [ax for ax in self.axes if self.go[ax].get()]
        vals = {ax: self._value(ax, self.sel) for ax in axes}
        missing = [ax for ax in axes if vals[ax] is None]
        if not axes or missing:
            messagebox.showwarning("Go to", "Tick 'go' on at least one axis"
                                   + (f"; no value for {', '.join(missing)}" if missing else "") + ".")
            return
        for ax in axes:
            send_goto(self.app, ax, vals[ax])
        self.status_var.set(f"Going to {self.sel} ({', '.join(axes)})…")

    def add_new(self):
        name = simpledialog.askstring("Add point", "Name of the new gantry point:", parent=self)
        if not name or not name.strip():
            return
        name = name.strip()
        if name in self._names() or self.store.split_group(name) or name in self.store.groups:
            messagebox.showwarning("Positions", f"'{name}' already exists.")
            return
        self._write(name, {})
        self.sel = name
        self.refresh()
        self._load()
        self.status_var.set("Added: jog there and press Use current, or type values and Save.")

    def remove(self):
        if self._need() and messagebox.askyesno(
                "Remove", f"Remove the point '{self.sel}' (all axes)?\n\nSequences that use it "
                          "stop with an error at that row."):
            for ax in self.axes:
                self.store.data[ax] = [e for e in self.store.data.get(ax, []) if e[0] != self.sel]
            self.sel = None
            self.title_var.set("Select a point")
            self.store.changed()

    def import_previous(self):
        if not messagebox.askyesno(
                "Fill from previous group",
                "Fill the EMPTY gantry values with the previous group's calibrated positions "
                "(their settings.json, in mm) and add their other stations as points?\n\n"
                "Values you have already set are not changed. Check every position with Go to, "
                "slowly, from the safe height, before using it."):
            return
        filled, new = self.store.import_previous()
        self.status_var.set(f"Filled {filled} empty value(s)"
                            + (f"; new points: {', '.join(new)}" if new else "")
                            + ". Check each one with Go to before use.")


# ============================================================================ groups
class GroupsView(ttk.Frame):
    """Numbered groups as a clickable grid. Taught numbers (1, 2, first of row 2) are green,
    corrected ones blue, calculated ones light blue."""

    def __init__(self, parent, app, axes):
        super().__init__(parent, padding=4)
        self.app = app
        self.store = app.positions
        self.axes = axes
        self.num = 1
        self.buttons = {}

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Group", font=FONT_B).pack(side="left")
        self.g_var = tk.StringVar(value=next(iter(self.store.groups), ""))
        cb = ttk.Combobox(top, textvariable=self.g_var, values=list(self.store.groups),
                          state="readonly", width=22, font=FONT)
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: (setattr(self, "num", 1), self.refresh()))
        ttk.Label(top, text="per row", font=FONT_B).pack(side="left", padx=(12, 4))
        self.per_row_var = tk.StringVar()
        sp = ttk.Spinbox(top, from_=1, to=96, textvariable=self.per_row_var, width=4,
                         command=self._per_row_changed)
        sp.pack(side="left")
        sp.bind("<Return>", lambda e: self._per_row_changed())
        lg = ttk.Frame(top)
        lg.pack(side="right")
        for color, text in ((C_TAUGHT, "taught"), (C_FIX, "corrected"), (C_CALC, "calculated"),
                            (C_NONE, "not known yet")):
            tk.Label(lg, text="  ", bg=color).pack(side="left", padx=(8, 2))
            ttk.Label(lg, text=text).pack(side="left")

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, pady=(8, 0))
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)
        self.grid_scroll = ScrollColumn(body)          # 96 numbers don't fit: it scrolls
        self.grid_scroll.grid(row=0, column=0, sticky="nsw", padx=(0, 8))
        self.grid_frame = self.grid_scroll.inner

        card = ttk.LabelFrame(body, text="Selected number", style="Card.TLabelframe", padding=10)
        card.grid(row=0, column=1, sticky="nsew")
        self.title_var = tk.StringVar()
        ttk.Label(card, textvariable=self.title_var, font=FONT_T).grid(
            row=0, column=0, columnspan=4, sticky="w")
        self.kind_var = tk.StringVar()
        ttk.Label(card, textvariable=self.kind_var, foreground="#666", wraplength=320).grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(0, 6))
        bf = ttk.Frame(card)                       # buttons first: always visible
        bf.grid(row=2, column=0, columnspan=4, sticky="w", pady=(0, 10))
        ttk.Button(bf, text="Go to", command=self.go_to).pack(side="left", padx=(0, 4))
        self.b_use = ttk.Button(bf, text="Use current", command=self.use_current)
        self.b_use.pack(side="left", padx=(0, 4))
        self.b_clear = ttk.Button(bf, text="Remove correction", command=self.clear)
        self.b_clear.pack(side="left")
        for col, text in enumerate(("", "Value (mm)", "Now", "")):
            ttk.Label(card, text=text, foreground="#666").grid(row=3, column=col, sticky="w")
        self.vals, self.nows, self.go = {}, {}, {}
        for i, ax in enumerate(axes, start=4):
            ttk.Label(card, text=ax, font=FONT_B, width=3).grid(row=i, column=0, sticky="w")
            v = tk.StringVar()
            ttk.Label(card, textvariable=v, font=FONT_V, width=9, anchor="e").grid(
                row=i, column=1, padx=4, pady=2)
            self.vals[ax] = v
            n = tk.StringVar(value="–")
            ttk.Label(card, textvariable=n, foreground="#2a6099", width=8).grid(row=i, column=2, sticky="w")
            self.nows[ax] = n
            g = tk.BooleanVar(value=ax in ("X", "Y"))
            ttk.Checkbutton(card, text="go", variable=g).grid(row=i, column=3, sticky="w")
            self.go[ax] = g
        r = len(axes) + 4
        self.status_var = tk.StringVar(value="")
        ttk.Label(card, textvariable=self.status_var, foreground="#555", wraplength=380).grid(
            row=r + 1, column=0, columnspan=4, sticky="w", pady=(10, 0))
        hl = ttk.Label(self, text="Teach the 3 green numbers (jog there, select, Use current): "
                             "number 1, number 2 and the first of row 2. All others are "
                             "calculated. A number that is off: select it, jog there, Use "
                             "current (it turns blue).",
                  foreground="#666", wraplength=900)
        hl.pack(fill="x", pady=(6, 0), before=body)           # one line above the grid
        autowrap(hl, self)
        self.store.listeners.append(self.refresh)
        self.refresh()

    # ------------------------------------------------------------- helpers
    def _group(self):
        g = self.g_var.get()
        return g if g in self.store.groups else None

    def _teach_key(self, g, n):
        n1, n2, nr = self.store.teach_numbers(g)
        return {n1: "p1", n2: "p2", nr: "row2"}.get(n)

    def _kind(self, g, n):
        if self._teach_key(g, n):
            return "taught"
        if str(n) in self.store.groups[g]["fix"]:
            return "fix"
        if self.store.group_value(g, n, "X") is not None:
            return "calc"
        return "none"

    def _per_row_changed(self):
        g = self._group()
        try:
            v = int(self.per_row_var.get())
        except ValueError:
            return
        if g and 1 <= v <= 96 and v != self.store.groups[g]["per_row"]:
            self.store.set_per_row(g, v)
            self.status_var.set(f"{v} per row: the 3rd green number is now {v + 1}. Teach it again.")

    def refresh(self):
        g = self._group()
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.buttons = {}
        if not g:
            return
        grp = self.store.groups[g]
        self.per_row_var.set(str(grp["per_row"]))
        colors = {"taught": C_TAUGHT, "fix": C_FIX, "calc": C_CALC, "none": C_NONE}
        for n in range(1, grp["count"] + 1):
            kind = self._kind(g, n)
            taught = kind == "taught" and any(grp[self._teach_key(g, n)].get(a) is not None
                                              for a in self.axes)
            bg = colors[kind] if kind != "taught" or taught else "#9fd4b4"
            fg = "white" if kind in ("fix",) or (kind == "taught" and taught) else "#222"
            b = tk.Button(self.grid_frame, text=str(n), width=4, bg=bg, fg=fg, font=FONT,
                          relief="sunken" if n == self.num else "raised",
                          bd=3 if n == self.num else 1,
                          command=lambda n=n: self.select(n))
            row, col = divmod(n - 1, grp["per_row"])
            b.grid(row=row, column=col, padx=1, pady=1)
            self.buttons[n] = b
        self.grid_scroll.fit_width()
        self.select(min(self.num, grp["count"]), redraw=False)

    def select(self, n, redraw=True):
        g = self._group()
        if not g:
            return
        old = self.num
        self.num = n
        if redraw:
            for k in (old, n):
                b = self.buttons.get(k)
                if b:
                    b.configure(relief="sunken" if k == n else "raised", bd=3 if k == n else 1)
        self.title_var.set(f"{g} {n}")
        kind = self._kind(g, n)
        self.kind_var.set({"taught": "taught number (teach it with Use current)",
                           "fix": "corrected by hand",
                           "calc": "calculated from the taught numbers",
                           "none": "not known yet: teach the green numbers first"}[kind])
        for ax in self.axes:
            self.vals[ax].set(units.fmt(ax, self.store.group_value(g, n, ax)))
        self.b_use.configure(text="Use current (teach)" if kind == "taught" else "Use current (correct)")
        self.b_clear.configure(state="normal" if kind in ("fix", "taught") else "disabled",
                               text="Clear taught" if kind == "taught" else "Remove correction")
        self.update_live()

    def update_live(self):
        for ax in self.axes:
            self.nows[ax].set(_live(self.app, ax))

    # ------------------------------------------------------------- buttons
    def _current_all(self):
        if not self.app.connected():
            messagebox.showwarning("Positions", "Connect first.")
            return None
        vals = {ax: current_value(self.app, ax) for ax in self.axes}
        if any(v is None for v in vals.values()):
            messagebox.showwarning("Positions", "The current position isn't known.")
            return None
        return vals

    def use_current(self):
        g = self._group()
        vals = self._current_all() if g else None
        if not vals:
            return
        key = self._teach_key(g, self.num)
        if key:
            self.store.set_teach(g, key, vals)
            self.status_var.set(f"Number {self.num} taught ✔")
        else:
            self.store.set_fix(g, self.num, vals)
            self.status_var.set(f"Number {self.num} corrected to the current position ✔")

    def clear(self):
        g = self._group()
        if not g:
            return
        key = self._teach_key(g, self.num)
        if key:
            self.store.set_teach(g, key, {})
        else:
            self.store.set_fix(g, self.num, None)
        self.status_var.set(f"Number {self.num} cleared")

    def go_to(self):
        g = self._group()
        if not g:
            return
        axes = [ax for ax in self.axes if self.go[ax].get()]
        vals = {ax: self.store.group_value(g, self.num, ax) for ax in axes}
        missing = [ax for ax in axes if vals[ax] is None]
        if not axes or missing:
            messagebox.showwarning("Go to", "Tick 'go' on at least one axis"
                                   + (f"; no value for {', '.join(missing)}" if missing else "") + ".")
            return
        for ax in axes:
            send_goto(self.app, ax, vals[ax])
        self.status_var.set(f"Going to {g} {self.num} ({', '.join(axes)})…")
