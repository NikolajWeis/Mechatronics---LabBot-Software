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
from axes import (AXES, APPROACH_KINDS, ARCS, AXIS_APPROACH, GANTRY_AXES, KEY_ACTIONS, KEY_HINTS,
                  LIDS, PAGES, RODS, SERVOS)
from positions import (SpeedsPanel, _limits, grid_cell, _num, _title, current_value, send_goto,
                       send_goto_together)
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


def _val_txt(ax, v):
    if v is None:
        return "empty"
    return f"{v}°" if ax in SERVOS else f"{units.fmt(ax, v)} {units.unit(ax)}"


def sure(parent, what, changes=None, note=""):
    """'Are you sure?' before a position is changed (user, 2026-12-05). `changes` =
    [(axis, old, new)]: shown as old -> new. True = go ahead."""
    lines = []
    for ax, old, new in changes or []:
        if old is None and new is None or (old is not None and new is not None
                                           and abs(old - new) < 1e-9):
            continue
        lines.append(f"   {ax}:  {_val_txt(ax, old)}  ->  {_val_txt(ax, new)}")
    if changes is not None and not lines:
        return True                                    # nothing would change: no question
    text = what + ("\n\n" + "\n".join(lines) if lines else "") + (f"\n\n{note}" if note else "")
    return messagebox.askyesno("Are you sure?", text + "\n\n(Undo is on the Positions tab.)",
                               parent=parent)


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
        # in the free space right of the tabs: earlier versions of all positions
        hb = ttk.Frame(self)
        hb.place(relx=1.0, x=-4, y=0, anchor="ne")
        self.undo_var = tk.StringVar(value="")
        ttk.Label(hb, textvariable=self.undo_var, foreground="#2a6099").pack(side="left", padx=(0, 8))
        # keys: leave a value field, so every jog / one-press key (arrows too) moves the machine
        self.keys_lbl = ttk.Label(hb, text="", font=FONT_B)
        self.keys_lbl.pack(side="left", padx=(0, 6))
        tk.Button(hb, text="Key control", command=self.key_control, takefocus=0,
                  bg="#2e8b57", fg="white", activebackground="#3aa86b",
                  activeforeground="white", font=FONT_B, padx=8).pack(side="left", padx=(0, 12))
        ttk.Button(hb, text="Undo", command=self.undo).pack(side="left", padx=(0, 4))
        ttk.Button(hb, text="History…", command=self.open_history).pack(side="left")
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

    def open_history(self):
        HistoryDialog(self, self.app)

    def undo(self):
        """↶ Undo: all positions back to how they were before the last change."""
        changes = self.app.positions.undo()
        if changes is None:
            self.undo_var.set("Nothing to undo")
        else:
            first = changes[0] if changes else ""
            more = f"  (+{len(changes) - 1} more)" if len(changes) > 1 else ""
            self.undo_var.set(f"Undone: {first}{more}")
        self.after(8000, lambda: self.undo_var.set(""))
        self.app.root.after_idle(self.app._focus_window)

    def current_key(self):
        """The machine page whose positions are shown (its jog keys work here)."""
        try:
            return self.sections[self.nb.index(self.nb.select())][0]
        except (tk.TclError, IndexError):
            return None

    def key_control(self):
        """Out of the value field: the keys control the machine again (arrows too)."""
        self.app._focus_window()
        self._show_keys()

    def _show_keys(self):
        try:
            f = self.app.root.focus_get()
        except (KeyError, tk.TclError):
            f = None
        typing = isinstance(f, (tk.Entry, ttk.Entry, ttk.Spinbox, tk.Text))
        self.keys_lbl.configure(
            text="typing in a field: press Key control" if typing else "keys control the machine",
            foreground="#d9822b" if typing else "#2e8b57")

    def _tick(self):
        if self.app.current_page() == "positions":
            self._show_keys()
            key = self.current_key()
            for k, sec in self.sections:
                if k == key:
                    sec.update_live()
        self.after(300, self._tick)


class HistoryDialog(tk.Toplevel):
    """Earlier versions of positions.json (every save keeps the one before): pick one, see
    what would change, Restore. Restoring keeps the current version too (undo the undo)."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.store = app.positions
        self.title("Positions: history / undo")
        self.geometry("980x560")
        self.transient(app.root)
        top = ttk.Frame(self, padding=8)
        top.pack(fill="both", expand=True)
        ttk.Label(top, text="Earlier versions of all positions, newest first (each one is how "
                            "it was BEFORE a change). Select one to see what restoring it would "
                            "change, then Restore.", foreground="#555", wraplength=940).pack(
            anchor="w")
        body = ttk.Frame(top)
        body.pack(fill="both", expand=True, pady=6)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(body, columns=("when", "n"), show="headings",
                                 selectmode="browse", height=16)
        self.tree.heading("when", text="Saved before")
        self.tree.heading("n", text="Changes")
        self.tree.column("when", width=190)
        self.tree.column("n", width=80, anchor="e")
        self.tree.grid(row=0, column=0, sticky="ns")
        self.text = tk.Text(body, wrap="none", font=("Consolas", 10), height=16)
        self.text.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        sb = ttk.Scrollbar(body, command=self.text.yview)
        sb.grid(row=0, column=2, sticky="ns")
        self.text.configure(yscrollcommand=sb.set)
        bf = ttk.Frame(top)
        bf.pack(fill="x")
        self.b_restore = ttk.Button(bf, text="Restore this version", command=self.restore)
        self.b_restore.pack(side="left")
        ttk.Button(bf, text="Close", command=self.destroy).pack(side="right")
        self.status = tk.StringVar(value="")
        ttk.Label(bf, textvariable=self.status, foreground="#2a6099").pack(side="left", padx=10)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show())
        self.fill()

    def fill(self):
        self.tree.delete(*self.tree.get_children())
        self.items = {}
        for path, when, note in self.store.history():
            try:
                n = len(self.store.changes_to(path))
            except (OSError, ValueError):
                continue
            if n == 0:
                continue                         # the same as now: nothing to go back to
            label = when + {"before-restore": "  (before a restore)",
                            "before-undo": "  (before an undo)"}.get(note, "")
            iid = self.tree.insert("", "end", values=(label, n))
            self.items[iid] = path
        kids = self.tree.get_children()
        if kids:
            self.tree.selection_set(kids[0])
        else:
            self.text.delete("1.0", "end")
            self.text.insert("end", "No earlier versions yet: they are kept from now on, "
                                    "every time a position is saved.")
            self.b_restore.configure(state="disabled")

    def show(self):
        sel = self.tree.selection()
        if not sel:
            return
        changes = self.store.changes_to(self.items[sel[0]])
        self.text.delete("1.0", "end")
        self.text.insert("end", "Restoring this version changes (now → then):\n\n"
                         + "\n".join(changes))

    def restore(self):
        sel = self.tree.selection()
        if not sel:
            return
        path = self.items[sel[0]]
        n = len(self.store.changes_to(path))
        if not messagebox.askyesno("Restore", f"Go back to this version ({n} change(s))?\n\n"
                                   "The current version is kept in the history, so this can be "
                                   "undone the same way.", parent=self):
            return
        self.store.restore(path)
        self.status.set("Restored ✔")
        self.fill()


class JogBar(ttk.LabelFrame):
    """Top of every sub-tab: per axis its jog keys, where it is now, the jog SPEED (the same
    field as on the machine page) and an exact GO TO (type a value, Enter or ▶). The one-press
    keys of the page (servos, rod, lid) are listed on the right."""

    def __init__(self, parent, app, key, axes):
        super().__init__(parent, text="Jog & go to  (the keys of this page work here)",
                         padding=(6, 2))
        self.app = app
        self.axes = [a for a in axes if a in app.panels]
        self.nows, self.gotos, self.homed_lbls = {}, {}, {}
        for col, ax in enumerate(self.axes):
            panel = app.panels[ax]
            f = ttk.Frame(self)
            f.grid(row=0, column=col, sticky="nw", padx=(0, 10))
            head = ttk.Frame(f)
            head.grid(row=0, column=0, columnspan=4, sticky="w")
            ttk.Label(head, text=_short(ax), font=FONT_B).pack(side="left")
            ttk.Label(head, text=f"  {KEY_HINTS.get(ax, '')}", foreground="#2a6099").pack(side="left")
            n = tk.StringVar(value="–")
            ttk.Label(head, textvariable=n, foreground="#555").pack(side="left", padx=(10, 0))
            self.nows[ax] = n
            hl = ttk.Label(head, text="", font=FONT_B)      # homed? (the firmware's own flag)
            hl.pack(side="left", padx=(8, 0))
            self.homed_lbls[ax] = hl
            ttk.Label(f, text="speed").grid(row=1, column=0, sticky="w")
            sb = ttk.Combobox(f, textvariable=panel.speed_var, width=6,
                              values=list(panel.speed_box.cget("values")))
            sb.grid(row=1, column=1, sticky="w", padx=2, pady=1)
            sb.bind("<<ComboboxSelected>>", lambda e, p=panel: p.on_speed_changed())
            sb.bind("<Return>", lambda e, p=panel: p.on_speed_changed())
            ttk.Label(f, text=units.speed_unit(ax), foreground="#666").grid(row=1, column=2,
                                                                          columnspan=2, sticky="w")
            ttk.Label(f, text="go to").grid(row=2, column=0, sticky="w")
            g = tk.StringVar()
            e = ttk.Entry(f, textvariable=g, width=8)
            e.grid(row=2, column=1, sticky="w", padx=2, pady=1)
            e.bind("<Return>", lambda ev, a=ax: self.go(a))
            ttk.Label(f, text=units.unit(ax), foreground="#666").grid(row=2, column=2, sticky="w")
            ttk.Button(f, text="▶", width=3, command=lambda a=ax: self.go(a)).grid(
                row=2, column=3, sticky="w", padx=(2, 0))
            self.gotos[ax] = g
        # one-press keys of this page (servos, rod, lid)
        acts = KEY_ACTIONS.get(key, {})
        devices = []
        for _, (dev, _) in acts.items():
            if dev not in devices:
                devices.append(dev)
        if devices:
            names = {**{k: v["title"] for k, v in SERVOS.items()},
                     **{k: v["title"] for k, v in RODS.items()},
                     **{k: v["title"] for k, v in LIDS.items()}}
            short = {"GRIP": "Jaw", "ROD": "Rod"}       # the gripper's: short, to fit
            txt = "One press:\n" + "\n".join(
                f"{short.get(d) or names.get(d, d).split('  ')[0]}: {KEY_HINTS.get(d, '')}"
                for d in devices)
        else:
            txt = ""
        right = ttk.Frame(self)                 # one-press keys + the go-to status, no extra row
        right.grid(row=0, column=len(self.axes), sticky="nw", padx=(10, 0))
        if txt:
            ttk.Label(right, text=txt, foreground="#2a6099", justify="left").pack(anchor="w")
        self.status_var = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.status_var, foreground="#555").pack(anchor="w")

    def go(self, ax):
        """Drive one axis to the typed position, at the jog speed shown here."""
        lo, hi = _limits(ax)
        v = _num(ax, self.gotos[ax].get().strip(), lo, hi)
        if v is None:
            messagebox.showwarning("Go to", f"{ax}: type a position from {units.fmt(ax, lo)} "
                                            f"to {units.fmt(ax, hi)} {units.unit(ax)}.")
            return
        if not self.app.connected():
            messagebox.showwarning("Go to", "Connect first.")
            return
        panel = self.app.panels[ax]
        if panel.apply_speed() and self.app.send(f"{ax} G {units.to_steps(ax, v)}"):
            self.status_var.set(f"{ax} going to {units.fmt(ax, v)} {units.unit(ax)}…")
        self.app.root.after_idle(self.app._focus_window)    # keys work again at once

    def update_live(self):
        for ax in self.axes:
            live = _live(self.app, ax)
            self.nows[ax].set(f"now {live} {units.unit(ax)}" if live != "–" else "now –")
            h = getattr(self.app.panels[ax], "homed", None)
            self.homed_lbls[ax].configure(
                text={True: "✔ homed", False: "✘ not homed"}.get(h, "homed ?"),
                foreground={True: "#2e8b57", False: "#c9302c"}.get(h, "#888"))


def _short(ax):
    return AXES[ax]["title"].split("  ")[0] if ax in AXES else ax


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
        self.jog = JogBar(self, app, key, axes)
        self.jog.pack(side="top", fill="x", pady=(0, 6))
        self.views.append(self.jog)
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
            row=1, column=0, columnspan=4, sticky="w", pady=(0, 6))
        bf = ttk.Frame(card)                       # buttons first: always visible
        bf.grid(row=2, column=0, columnspan=4, sticky="w", pady=(0, 10))
        for text, cmd in (("Use current", self.use_current), ("Go to", self.go_to),
                          ("Save", self.save), ("Add new…", self.add_new), ("Remove", self.remove)):
            ttk.Button(bf, text=text, command=cmd).pack(side="left", padx=(0, 4))
        ttk.Label(card, text="Value", font=FONT_B).grid(row=12, column=0, sticky="w")
        self.val_var = tk.StringVar()
        ttk.Entry(card, textvariable=self.val_var, font=FONT_V, width=10).grid(
            row=12, column=1, sticky="w", padx=6)
        self.unit_var = tk.StringVar()
        ttk.Label(card, textvariable=self.unit_var).grid(row=12, column=2, sticky="w")
        self.now_var = tk.StringVar(value="")
        ttk.Label(card, textvariable=self.now_var, foreground="#2a6099").grid(
            row=13, column=1, columnspan=3, sticky="w", padx=6)
        ttk.Label(card, text="Speed", font=FONT_B).grid(row=14, column=0, sticky="w", pady=(8, 0))
        self.speed_var = tk.StringVar()
        self.speed_entry = ttk.Entry(card, textvariable=self.speed_var, font=FONT_V, width=10)
        self.speed_entry.grid(row=14, column=1, sticky="w", padx=6, pady=(8, 0))
        self.sunit_var = tk.StringVar()
        ttk.Label(card, textvariable=self.sunit_var).grid(row=14, column=2, sticky="w", pady=(8, 0))
        ttk.Label(card, text="Empty speed = the axis' default speed (below).",
                  foreground="#777").grid(row=15, column=0, columnspan=4, sticky="w")
        # calculated positions of this axis (tray carrier: entry / leave, the same offsets for
        # every tray; AXIS_APPROACH in axes.py), shown only for those positions
        self.ax_box = ttk.LabelFrame(card, text="Entry / leave", padding=6)
        self.ax_box.grid(row=16, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        tf = ttk.Frame(self.ax_box)
        tf.grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(tf, text="Has:", font=FONT_B).pack(side="left", padx=(0, 4))
        self.ax_on, self.ax_off, self.ax_val, self.ax_rows = {}, {}, {}, {}
        for k in ("entry", "leave"):
            v = tk.BooleanVar(value=False)
            ttk.Checkbutton(tf, text=k, variable=v, command=self.toggle_axis_kinds).pack(
                side="left", padx=(0, 6))
            self.ax_on[k] = v
        for i, k in enumerate(("entry", "leave"), start=1):
            lbl = ttk.Label(self.ax_box, text=k, font=FONT_B)
            lbl.grid(row=i, column=0, sticky="w", padx=(0, 6))
            ov = tk.StringVar()
            e = ttk.Entry(self.ax_box, textvariable=ov, width=8, justify="right")
            e.grid(row=i, column=1, sticky="w")
            val = tk.StringVar()
            vl = ttk.Label(self.ax_box, textvariable=val, foreground="#2a6099")
            vl.grid(row=i, column=2, sticky="w", padx=6)
            b = ttk.Button(self.ax_box, text="▶", width=3, command=lambda k=k: self.go_to_kind(k))
            b.grid(row=i, column=3, sticky="w")
            self.ax_off[k], self.ax_val[k], self.ax_rows[k] = ov, val, [lbl, e, vl, b]
        self.ax_note = ttk.Label(self.ax_box, text="", foreground="#777", wraplength=320)
        self.ax_note.grid(row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Button(self.ax_box, text="Save offsets", command=self.save_axis_approach).grid(
            row=4, column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.ax_box.grid_remove()
        self.status_var = tk.StringVar(value="")
        ttk.Label(card, textvariable=self.status_var, foreground="#555", wraplength=330).grid(
            row=18, column=0, columnspan=4, sticky="w", pady=(10, 0))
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
        self._show_axis_approach()
        self.update_live()

    # ---- calculated positions of a single axis (tray carrier: entry / leave)
    def _axis_target(self):
        """(axis, name) if the selected position can have entry / leave, else None."""
        if not self.sel:
            return None
        ax, name = self.sel
        return self.sel if name in AXIS_APPROACH.get(ax, {}).get("names", []) else None

    def _show_axis_approach(self):
        t = self._axis_target()
        if not t:
            self.ax_box.grid_remove()
            return
        ax, name = t
        aa = self.store.axis_approach[ax]
        self.ax_box.configure(text=f"Entry / leave  (the same offsets for all of "
                                   f"{', '.join(AXIS_APPROACH[ax]['names'])}; {units.unit(ax)})")
        for k in ("entry", "leave"):
            on = k in aa["kinds"]
            self.ax_on[k].set(on)
            o = aa["offsets"].get(k)
            self.ax_off[k].set("" if o is None else units.fmt_signed(ax, o))
            v = self.store.get(ax, f"{name} {k}") if on else None
            self.ax_val[k].set(f"→ {units.fmt(ax, v)} {units.unit(ax)}" if v is not None
                               else "→ (position not set)" if on else "")
            for w in self.ax_rows[k]:
                (w.grid() if on else w.grid_remove())
        self.ax_note.configure(text="Offset from the position (+ / −); empty = the same. "
                                    "In sequences: e.g. 'Tray 2 position entry'.")
        self.ax_box.grid()

    def _axis_offsets(self, quiet=False):
        ax = self.sel[0]
        out = {}
        for k in ("entry", "leave"):
            txt = self.ax_off[k].get().strip()
            if txt in ("", "–"):
                out[k] = None
                continue
            v = _num(ax, txt, -units.pos_limit(ax), units.pos_limit(ax))
            if v is None:
                if not quiet:
                    messagebox.showwarning("Positions", f"The {k} offset must be a number "
                                                        f"({units.unit(ax)}), or empty.")
                return None
            out[k] = v
        return out

    def toggle_axis_kinds(self):
        t = self._axis_target()
        if not t:
            return
        offs = self._axis_offsets(quiet=True) or self.store.axis_approach[t[0]]["offsets"]
        self.store.set_axis_approach(t[0], [k for k in ("entry", "leave") if self.ax_on[k].get()],
                                     offs)
        self._show_axis_approach()
        self.app.root.after_idle(self.app._focus_window)

    def save_axis_approach(self):
        t = self._axis_target()
        if not t:
            return
        offs = self._axis_offsets()
        if offs is None:
            return
        if not sure(self, "Save the entry / leave offsets? (all trays use them)"):
            return
        self.store.set_axis_approach(t[0], self.store.axis_approach[t[0]]["kinds"], offs)
        self._show_axis_approach()
        self.status_var.set("Entry / leave offsets saved ✔ (all trays use them)")

    def go_to_kind(self, kind):
        t = self._axis_target()
        if not t:
            return
        ax, name = t
        pos = self.store.get(ax, f"{name} {kind}")
        if pos is None:
            messagebox.showwarning("Positions", f"'{name}' has no value yet.")
            return
        if send_goto(self.app, ax, pos, self.store.get_speed(ax, f"{name} {kind}")):
            self.status_var.set(f"Going to {name} {kind}…")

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
            ax, name = self.sel
            old_sp = self.store.get_speed(ax, name) if ax not in SERVOS else None
            if not sure(self, f"Change '{name}'?", [(ax, self.store.get(ax, name), pos)],
                        "" if speed == old_sp or ax in SERVOS else
                        f"Speed: {old_sp or 'auto'} -> {speed or 'auto'}"):
                return                     # (only the speed changed: no question)
            self.store.set(ax, name, pos, speed)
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
        if not sure(self, f"Set '{name}' to where {ax} is now?", [(ax, self.store.get(ax, name), v)]):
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
    """Gantry points: one name, a value for each of X / Y / Z1 / Z2, + entry / leave."""

    def __init__(self, parent, app, axes):
        super().__init__(parent, padding=4)
        self.app = app
        self.store = app.positions
        self.axes = axes
        self.columnconfigure(0, weight=3)
        self.columnconfigure(1, weight=2)
        self.columnconfigure(2, weight=0)            # the entry / leave box: its own width
        self.rowconfigure(0, weight=1)

        lf = ttk.Frame(self)
        lf.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(lf, columns=tuple(axes) + ("appr",), show="tree headings",
                                 style="Pos.Treeview", selectmode="browse")
        self.tree.heading("#0", text="Name", anchor="w")
        self.tree.column("#0", width=200, stretch=True)
        for ax in axes:
            self.tree.heading(ax, text=f"{ax} (mm)")
            self.tree.column(ax, width=72, anchor="e", stretch=False)
        self.tree.heading("appr", text="In / out")
        self.tree.column("appr", width=150, anchor="w", stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("unset", foreground=C_UNSET)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._load())
        # (the "Fill from previous group" button was removed for the presentation, user
        # 2026-12-07; import_previous is kept but not offered)

        card = ttk.LabelFrame(self, text="Selected point", style="Card.TLabelframe", padding=10)
        card.grid(row=0, column=1, sticky="nsew")
        self.title_var = tk.StringVar(value="Select a point")
        ttk.Label(card, textvariable=self.title_var, font=FONT_T, wraplength=330).grid(
            row=0, column=0, columnspan=5, sticky="w", pady=(0, 6))
        bf = ttk.Frame(card)                       # buttons first: always visible
        bf.grid(row=1, column=0, columnspan=5, sticky="w", pady=(0, 10))
        for i, (text, cmd) in enumerate((("Use current (ticked)", self.use_all),
                                         ("Go to (ticked)", self.go_to), ("Save", self.save),
                                         ("Add new…", self.add_new), ("Remove", self.remove))):
            ttk.Button(bf, text=text, command=cmd).grid(row=i // 3, column=i % 3, sticky="ew",
                                                        padx=(0, 4), pady=(0, 2))
        for col, text in enumerate(("", "Value (mm)", "", "Now", "Ticked")):
            ttk.Label(card, text=text, foreground="#666").grid(row=2, column=col, sticky="w")
        self.vals, self.nows, self.go = {}, {}, {}
        for i, ax in enumerate(axes, start=3):
            ttk.Label(card, text=ax, font=FONT_B, width=3).grid(row=i, column=0, sticky="w")
            v = tk.StringVar()
            ttk.Entry(card, textvariable=v, font=FONT_V, width=9).grid(row=i, column=1, padx=4, pady=2)
            self.vals[ax] = v
            ttk.Button(card, text="← now", width=6,
                       command=lambda a=ax: self.use_one(a, save=True)).grid(row=i, column=2, padx=2)
            n = tk.StringVar(value="–")
            ttk.Label(card, textvariable=n, foreground="#2a6099", width=8).grid(row=i, column=3, sticky="w")
            self.nows[ax] = n
            g = tk.BooleanVar(value=True)           # all axes ticked at the start (user)
            ttk.Checkbutton(card, variable=g).grid(row=i, column=4)
            self.go[ax] = g
        r = len(axes) + 3
        self.status_var = tk.StringVar(value="")
        ttk.Label(card, textvariable=self.status_var, foreground="#555", wraplength=420).grid(
            row=r, column=0, columnspan=5, sticky="w", pady=(8, 0))
        ttk.Label(card, text="Use current / Go to = the ticked axes. ← now = one axis. "
                             "Empty = not used.",
                  foreground="#777", wraplength=420).grid(row=r + 1, column=0, columnspan=5,
                                                         sticky="w", pady=(4, 0))
        # the centrifuge rotor (ARCS): shown only on the card of its centre / index start point
        self.arc_box = ttk.LabelFrame(card, text="Centrifuge rotor (Index / Go to position)",
                                      padding=6)
        self.arc_box.grid(row=r + 2, column=0, columnspan=5, sticky="ew", pady=(8, 0))
        self.arc_cw = tk.BooleanVar(value=True)
        self.arc_hole = tk.StringVar(value="1")
        ttk.Checkbutton(self.arc_box, text="Turn clockwise (untick = counter-clockwise)",
                        variable=self.arc_cw).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(self.arc_box, text="Hole at the window after Index").grid(row=1, column=0,
                                                                         sticky="w")
        ttk.Entry(self.arc_box, textvariable=self.arc_hole, width=4).grid(row=1, column=1, padx=4)
        ttk.Button(self.arc_box, text="Save rotor", command=self.save_arc).grid(row=1, column=2)
        self.arc_info = tk.StringVar(value="")
        ttk.Label(self.arc_box, textvariable=self.arc_info, foreground="#555",
                  wraplength=400).grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.arc_box.grid_remove()
        self.arc = None
        approach_box(self, self, "Calculated positions",
                     "Offset from the point (mm); empty = same").grid(
            row=0, column=2, sticky="nsew", padx=(8, 0))
        self.sel = None
        self.store.listeners.append(self.refresh)
        self.refresh()

    def _show_approach(self):
        if not self.sel:
            return
        name = self.sel
        show_approach(self, self.store.point_approach.get(name, {}),
                      lambda k, ax: self.store.get(ax, f"{name} {k}")
                      if k in self.store.point_kinds(name) else None, "",
                      on=self.store.point_kinds(name))

    def toggle_kinds(self):
        """A 'Has:' tick box: store which calculated positions this point has."""
        if not self.sel:
            show_kinds(self, [])
            return
        self.store.set_point_kinds(self.sel, ticked_kinds(self))
        self._show_approach()
        self.app.root.after_idle(self.app._focus_window)

    def save_approach(self):
        if not self._need():
            return
        new = read_approach(self)
        if new is None:
            return
        if not sure(self, f"Save the entry / leave offsets of '{self.sel}'?"):
            return
        for kind in new:
            self.store.set_point_approach(self.sel, kind, new[kind])
        self._show_approach()
        self.status_var.set(f"Entry / leave offsets of {self.sel} saved ✔")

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
                             values=[units.fmt(ax, v) for ax, v in zip(self.axes, vals)]
                             + ["+".join(self.store.point_kinds(name))],
                             tags=("unset",) if all(v is None for v in vals) else ())
        if self.sel and self.tree.exists(self.sel):
            self.tree.selection_set(self.sel)
            self._show_approach()

    def _load(self):
        sel = self.tree.selection()
        if not sel:
            return
        self.sel = sel[0]
        self.title_var.set(self.sel)
        for ax in self.axes:
            v = self._value(ax, self.sel)
            self.vals[ax].set("" if v is None else units.fmt(ax, v))
        self._show_approach()
        self._show_arc()
        self.status_var.set("")

    # ---------------------------------------------------------------- centrifuge rotor
    def _show_arc(self):
        self.arc = next((n for n, a in ARCS.items() if self.sel in (a["centre"], a["start"])),
                        None)
        if not self.arc:
            self.arc_box.grid_remove()
            return
        self.arc_box.grid()
        self.arc_cw.set(self.store.arc_dir(self.arc) < 0)
        self.arc_hole.set(str(self.store.hole_after_index(self.arc)))
        try:
            cx, cy, r, a0, z2 = self.store.arc_geometry(self.arc)
            geo = (f"Circle: centre X {cx:g} / Y {cy:g}, radius {r:.2f} mm, start angle "
                   f"{a0:.1f} deg, rod height Z2 {z2:g}.")
        except ValueError as e:
            geo = f"Circle not complete: {e}."
        hole = self.store.rotor.get(self.arc)
        self.arc_info.set(geo + (f" Now: hole {hole} at the window." if hole else
                                 " Now: unknown (run the Index block)."))

    def save_arc(self):
        if not self.arc:
            return
        holes = ARCS[self.arc]["holes"]
        try:
            h = int(self.arc_hole.get().strip())
        except ValueError:
            h = 0
        if not 1 <= h <= holes:
            self.status_var.set(f"The hole after Index must be 1-{holes}")
            return
        if not sure(self, f"Save the {self.arc} settings?",
                    note="The remembered rotor position is cleared: run the Index again."):
            return
        self.store.set_arc_settings(self.arc, self.arc_cw.get(), h)
        self._show_arc()
        self.status_var.set(f"{self.arc} saved. The rotor position is now unknown: run the "
                            "Index block again.")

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
                if not sure(self, f"Change '{self.sel}'?",
                            [(ax, self._value(ax, self.sel), vals.get(ax)) for ax in self.axes]):
                    return
                self._write(self.sel, vals)
                self.status_var.set("Saved ✔")

    def _set_one(self, ax, v):
        """Store ONE axis of the selected point; the other axes keep their stored value."""
        e = self.store._entry(ax, self.sel)
        if e is None:
            e = [self.sel, None, None]
            self.store.data.setdefault(ax, []).append(e)
        e[1] = v

    def use_one(self, ax, save=False):
        """← now: this axis = where it is now (saved at once; the other axes are kept)."""
        if save and not self._need():
            return
        if not self.app.connected():
            messagebox.showwarning("Positions", "Connect first.")
            return
        v = current_value(self.app, ax)
        if v is None:
            return
        if save and not sure(self, f"Set {ax} of '{self.sel}' to where it is now?",
                             [(ax, self._value(ax, self.sel), v)]):
            return
        self.vals[ax].set(units.fmt(ax, v))
        if save:
            self._set_one(ax, v)
            self.store.changed()
            self.status_var.set(f"{ax} saved = {units.fmt(ax, v)} mm (the other axes are unchanged) ✔")

    def use_all(self):
        """Use current for the TICKED axes only."""
        if not self._need():
            return
        if not self.app.connected():
            messagebox.showwarning("Positions", "Connect first.")
            return
        axes = [ax for ax in self.axes if self.go[ax].get()]
        if not axes:
            messagebox.showwarning("Use current", "Tick the axes to take first.")
            return
        now = {ax: current_value(self.app, ax) for ax in axes}
        if not sure(self, f"Set '{self.sel}' to where the gantry is now?",
                    [(ax, self._value(ax, self.sel), v) for ax, v in now.items() if v is not None]):
            return
        for ax in axes:
            v = now[ax]
            if v is not None:
                self._set_one(ax, v)
                self.vals[ax].set(units.fmt(ax, v))
        self.store.changed()
        self.status_var.set(f"Saved the current {' / '.join(axes)} ✔ (the other axes are unchanged)")

    def go_to(self, kind=None):
        """Go to the point (or its entry / leave): the TICKED axes."""
        if not self._need():
            return
        if kind and kind not in self.store.point_kinds(self.sel):
            messagebox.showwarning("Go to", f"{self.sel} has no {kind} offsets.")
            return
        axes = [ax for ax in self.axes if self.go[ax].get()]
        vals = {ax: (self.store.get(ax, f"{self.sel} {kind}") if kind
                     else self._value(ax, self.sel)) for ax in axes}
        missing = [ax for ax in axes if vals[ax] is None]
        if not axes or missing:
            messagebox.showwarning("Go to", "Tick 'go' on at least one axis"
                                   + (f"; no value for {', '.join(missing)}" if missing else "") + ".")
            return
        used = send_goto_together(self.app, vals)            # all ticked axes arrive together
        if used is None:
            return
        self.status_var.set(f"Going to {self.sel}{' ' + kind if kind else ''}, arriving together ("
                            + ", ".join(f"{a} {units.fmt(a, v)}" for a, v in used.items())
                            + " mm/s)…")

    def add_new(self):
        name = simpledialog.askstring("Add point", "Name of the new gantry point:", parent=self)
        if not name or not name.strip():
            return
        name = name.strip()
        if name in self._names() or self.store.split_name(name) or name in self.store.groups:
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
            self.store.point_approach.pop(self.sel, None)
            self.store.point_on.pop(self.sel, None)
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


def approach_box(view, parent, title, note):
    """The "Entry / leave" box of a view (points or groups): offset entries per kind and
    axis (view.appr_vars), the resulting point (view.appr_vals), Save offsets and Go to
    entry / leave (they call view.save_approach / view.go_to(kind))."""
    axes = view.axes
    ap = ttk.LabelFrame(parent, text=title, style="Card.TLabelframe", padding=10)
    # which calculated positions it HAS: tick on / off (off = its row is hidden and the name
    # doesn't exist in sequences; the offsets are kept for when it's ticked on again)
    tf = ttk.Frame(ap)
    tf.grid(row=0, column=0, columnspan=len(axes) + 2, sticky="w")
    ttk.Label(tf, text="Has:", font=FONT_B).pack(side="left", padx=(0, 4))
    view.appr_on = {}
    for kind in APPROACH_KINDS:
        v = tk.BooleanVar(value=False)
        ttk.Checkbutton(tf, text=kind, variable=v,
                        command=lambda: view.toggle_kinds()).pack(side="left", padx=(0, 6))
        view.appr_on[kind] = v
    ttk.Label(ap, text=note, foreground="#666").grid(row=1, column=0, columnspan=len(axes) + 2,
                                                     sticky="w")
    view.appr_head = []
    for c, ax in enumerate(axes, start=1):
        lbl = ttk.Label(ap, text=ax, font=FONT_B)
        lbl.grid(row=2, column=c)
        view.appr_head.append(lbl)
    view.appr_vars, view.appr_vals, view.appr_rows = {}, {}, {}
    for i, kind in enumerate(APPROACH_KINDS):
        r0 = 3 + 2 * i
        ws = [ttk.Label(ap, text=kind, font=FONT_B)]
        ws[0].grid(row=r0, column=0, sticky="w", padx=(0, 6))
        for c, ax in enumerate(axes, start=1):
            v = tk.StringVar()
            e = ttk.Entry(ap, textvariable=v, width=5, justify="right")
            e.grid(row=r0, column=c, padx=2, pady=1)
            view.appr_vars[(kind, ax)] = v
            ws.append(e)
        b = ttk.Button(ap, text="▶", width=3, command=lambda k=kind: view.go_to(k))
        b.grid(row=r0, column=len(axes) + 1, padx=(4, 0))       # go to this one (ticked axes)
        val = tk.StringVar()
        vl = ttk.Label(ap, textvariable=val, foreground="#2a6099")
        vl.grid(row=r0 + 1, column=0, columnspan=len(axes) + 2, sticky="w", pady=(0, 2))
        view.appr_vals[kind] = val
        view.appr_rows[kind] = ws + [b, vl]
    view.appr_save = ttk.Button(ap, text="Save", width=6, command=view.save_approach)
    view.appr_save.grid(row=2, column=0, sticky="w")    # top: always visible on a small screen
    return ap


def show_kinds(view, on):
    """Tick boxes = the kinds it has; only those rows are shown."""
    for kind in APPROACH_KINDS:
        view.appr_on[kind].set(kind in on)
        for w in view.appr_rows[kind]:
            (w.grid() if kind in on else w.grid_remove())
    for w in view.appr_head + [view.appr_save]:
        (w.grid() if on else w.grid_remove())


def ticked_kinds(view):
    return [k for k in APPROACH_KINDS if view.appr_on[k].get()]


def read_approach(view):
    """{kind: {axis: offset or None}} from the box, or None (and a warning) if invalid."""
    new = {}
    for kind in ticked_kinds(view):              # only the shown rows (the others are kept)
        new[kind] = {}
        for ax in view.axes:
            txt = view.appr_vars[(kind, ax)].get().strip()
            if txt in ("", "–"):
                new[kind][ax] = None
                continue
            v = _num(ax, txt, -units.pos_limit(ax), units.pos_limit(ax))
            if v is None:
                messagebox.showwarning("Positions", f"{kind} {ax} must be a number (mm), or empty.")
                return None
            new[kind][ax] = v
    return new


def show_approach(view, offsets, value_of, label, on=None):
    """Fill the box: offsets {kind: {axis: off}}; value_of(kind, axis) = the point or None;
    on = the kinds it has (only those are shown)."""
    if on is not None:
        show_kinds(view, on)
    for kind in APPROACH_KINDS:
        offs = offsets.get(kind, {})
        for ax in view.axes:
            o = offs.get(ax)
            view.appr_vars[(kind, ax)].set("" if o is None else units.fmt_signed(ax, o))
        vals = [f"{ax} {units.fmt(ax, value_of(kind, ax))}" for ax in view.axes]
        view.appr_vals[kind].set("   → " + "  ".join(vals)
                                 + ("" if any(v is not None for v in offs.values())
                                    else "   (= the position itself)"))


# ============================================================================ groups
class GroupsView(ttk.Frame):
    """Numbered groups as a clickable grid. Taught numbers (the 4 corners; tip trays: 3 per
    corner) are green,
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
        cb.bind("<<ComboboxSelected>>", lambda e: (setattr(self, "num", 0), self.refresh()))
        ttk.Label(top, text="per row", font=FONT_B).pack(side="left", padx=(12, 4))
        self.per_row_var = tk.StringVar()
        sp = ttk.Spinbox(top, from_=1, to=96, textvariable=self.per_row_var, width=4,
                         command=self._per_row_changed)
        sp.pack(side="left")
        sp.bind("<Return>", lambda e: self._per_row_changed())
        self.fit_var = tk.StringVar(value="")             # how well the taught numbers fit
        ttk.Label(top, textvariable=self.fit_var, foreground="#2a6099").pack(side="left", padx=(16, 0))
        lg = ttk.Frame(top)
        lg.pack(side="right")
        for color, text in ((C_TAUGHT, "taught"), (C_FIX, "corrected"), (C_CALC, "calculated"),
                            (C_NONE, "not known yet")):
            tk.Label(lg, text="  ", bg=color).pack(side="left", padx=(8, 2))
            ttk.Label(lg, text=text).pack(side="left")

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, pady=(8, 0))
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=2)
        body.columnconfigure(2, weight=1)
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
        ttk.Button(bf, text="Go to (ticked)", command=self.go_to).pack(side="left", padx=(0, 4))
        self.b_use = ttk.Button(bf, text="Use current", command=self.use_current)
        self.b_use.pack(side="left", padx=(0, 4))
        ttk.Button(bf, text="Save", command=self.save).pack(side="left", padx=(0, 4))
        self.b_clear = ttk.Button(bf, text="Remove correction", command=self.clear)
        self.b_clear.pack(side="left")
        for col, text in enumerate(("", "Value (mm)", "", "Now", "Ticked")):
            ttk.Label(card, text=text, foreground="#666").grid(row=3, column=col, sticky="w")
        self.vals, self.nows, self.go = {}, {}, {}
        for i, ax in enumerate(axes, start=4):
            ttk.Label(card, text=ax, font=FONT_B, width=3).grid(row=i, column=0, sticky="w")
            v = tk.StringVar()
            ttk.Entry(card, textvariable=v, font=FONT_V, width=9, justify="right").grid(
                row=i, column=1, padx=4, pady=2)
            self.vals[ax] = v
            ttk.Button(card, text="← now", width=6,
                       command=lambda a=ax: self.use_current([a])).grid(row=i, column=2, padx=2)
            n = tk.StringVar(value="–")
            ttk.Label(card, textvariable=n, foreground="#2a6099", width=8).grid(row=i, column=3, sticky="w")
            self.nows[ax] = n
            g = tk.BooleanVar(value=True)           # all axes ticked at the start (user)
            ttk.Checkbutton(card, variable=g).grid(row=i, column=4)
            self.go[ax] = g
        r = len(axes) + 4
        self.status_var = tk.StringVar(value="")
        ttk.Label(card, textvariable=self.status_var, foreground="#555", wraplength=380).grid(
            row=r + 1, column=0, columnspan=5, sticky="w", pady=(10, 0))

        # --- entry / leave: offsets from each number's own (grip) position, for the whole group
        # (own column right of the card: below it, it doesn't fit on a laptop screen)
        approach_box(self, body, "Calculated positions (whole group)",
                     "Offset from each number (mm); empty = same").grid(
            row=0, column=2, sticky="nsew", padx=(8, 0))
        hl = ttk.Label(self, text="Teach the green numbers: select, jog there, Use current. "
                             "With all 4 corners taught, every number is calculated between "
                             "them. The tip trays have 3 green numbers in each corner (the "
                             "corner + its 2 neighbours): the more of them are taught, the "
                             "less one slightly-off teach matters. Still off? Correct that "
                             "number the same way (blue).",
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
        return {num: key for key, num in self.store.teach_map(g).items()}.get(n)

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
            corners = sorted(self.store.teach_map(g).values())
            self.status_var.set(f"{v} per row: the green corners are now "
                                f"{', '.join(map(str, corners))}. Teach them again.")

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
        nums = self.store.numbers(g)
        for n in nums:
            kind = self._kind(g, n)
            taught = kind == "taught" and any(grp[self._teach_key(g, n)].get(a) is not None
                                              for a in self.axes)
            bg = colors[kind] if kind != "taught" or taught else "#9fd4b4"
            fg = "white" if kind in ("fix",) or (kind == "taught" and taught) else "#222"
            b = tk.Button(self.grid_frame, text=str(n), width=4, bg=bg, fg=fg, font=FONT,
                          relief="sunken" if n == self.num else "raised",
                          bd=3 if n == self.num else 1,
                          command=lambda n=n: self.select(n))
            row, col = grid_cell(grp, n)               # the layout stays; only numbers move
            b.grid(row=row, column=col, padx=1, pady=1)
            self.buttons[n] = b
        self.grid_scroll.fit_width()
        self._show_fit(g)
        self.select(self.num if self.num in nums else nums[0], redraw=False)

    def _show_fit(self, g):
        grp = self.store.groups[g]
        tm = self.store.teach_map(g)
        corners = [k for k in ("p1", "c_tr", "c_bl", "q1") if k in tm]
        done = sum(1 for k in corners if any(grp[k].get(a) is not None for a in self.axes))
        txt = f"corners taught {done} of {len(corners)}"
        nbs = [k for k in tm if k not in corners]
        if nbs:
            nb_done = sum(1 for k in nbs if any(grp[k].get(a) is not None for a in self.axes))
            txt += f", neighbours {nb_done} of {len(nbs)}"
        full = [a for a in self.axes if self.store.corners_taught(g, a)]
        if full:
            txt += " · " + "/".join(full) + ": between the 4 corners"
        mis = [(a, self.store.group_misfit(g, a)) for a in self.axes]
        mis = [(a, m) for a, m in mis if m is not None]
        if mis:
            txt += " · best fit, taught points off by up to " + ", ".join(
                f"{a} {m:.2f}" for a, m in mis) + " mm"
        self.fit_var.set(txt)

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
        show_approach(self, self.store.groups[g]["approach"],
                      lambda k, ax: self.store.approach_value(g, n, k, ax), str(n),
                      on=self.store.approach_kinds(g))
        self.b_use.configure(text="Use current (teach)" if kind == "taught" else "Use current (correct)")
        self.b_clear.configure(state="normal" if kind in ("fix", "taught") else "disabled",
                               text="Clear taught" if kind == "taught" else "Remove correction")
        self.update_live()

    def update_live(self):
        for ax in self.axes:
            self.nows[ax].set(_live(self.app, ax))

    # ------------------------------------------------------------- buttons
    def use_current(self, axes=None):
        """The current position of the TICKED axes (or of `axes`, from ← now)."""
        g = self._group()
        if not g:
            return
        axes = axes or [ax for ax in self.axes if self.go[ax].get()]
        if not axes:
            messagebox.showwarning("Use current", "Tick the axes to take first.")
            return
        if not self.app.connected():
            messagebox.showwarning("Positions", "Connect first.")
            return
        vals = {ax: current_value(self.app, ax) for ax in axes}
        if any(v is None for v in vals.values()):
            messagebox.showwarning("Positions", "The current position isn't known.")
            return
        if not sure(self, f"Set {g} {self.num} to where the gantry is now?",
                    [(ax, self.store.group_value(g, self.num, ax), v) for ax, v in vals.items()]):
            return
        what = self._store_axes(g, vals)
        self.select(self.num, redraw=False)
        self.status_var.set(f"Number {self.num}: {' / '.join(axes)} {what} = current position ✔")

    def save(self):
        """Typed values: the axes that changed are stored (as teach or correction)."""
        g = self._group()
        if not g:
            return
        vals = {}
        for ax in self.axes:
            txt = self.vals[ax].get().strip()
            old = self.store.group_value(g, self.num, ax)
            if txt in ("", "–"):
                v = None
            else:
                v = _num(ax, txt, -units.pos_limit(ax), units.pos_limit(ax))
                if v is None:
                    messagebox.showwarning("Positions", f"{ax} must be a number (mm).")
                    return
            if (v is None) != (old is None) or (v is not None and abs(v - old) > 1e-6):
                vals[ax] = v
        if not vals:
            self.status_var.set("Nothing changed.")
            return
        if not sure(self, f"Change {g} {self.num}?",
                    [(ax, self.store.group_value(g, self.num, ax), v) for ax, v in vals.items()]):
            return
        what = self._store_axes(g, vals)
        self.select(self.num, redraw=False)
        self.status_var.set(f"Number {self.num}: {' / '.join(vals)} {what} ✔")

    def _store_axes(self, g, vals):
        """Store some axes of the selected number (teach or correction); the other axes keep
        what they have. A correction stores only the axes that differ from the calculation."""
        key = self._teach_key(g, self.num)
        if key:
            old_fix = self.store.groups[g]["fix"].get(str(self.num))
            if old_fix:                    # a correction on a corner (e.g. after renumbering):
                rest = {ax: (None if ax in vals else v) for ax, v in old_fix.items()}
                self.store.groups[g]["fix"].pop(str(self.num))     # the taught value wins
                if any(v is not None for v in rest.values()):
                    self.store.groups[g]["fix"][str(self.num)] = rest
            self.store.set_teach(g, key, {**self.store.groups[g][key], **vals})
            return "taught"
        fix = dict(self.store.groups[g]["fix"].get(str(self.num), {}))
        for ax, v in vals.items():
            calc = self.store.group_calc(g, self.num, ax)
            fix[ax] = None if calc is not None and v is not None and abs(v - calc) < 1e-6 else v
        self.store.set_fix(g, self.num, fix if any(v is not None for v in fix.values()) else None)
        return "corrected"

    def clear(self):
        g = self._group()
        if not g:
            return
        key = self._teach_key(g, self.num)
        if not sure(self, f"{'Clear the taught' if key else 'Remove the correction of'} "
                          f"{g} {self.num}?"):
            return
        if key:
            self.store.groups[g]["fix"].pop(str(self.num), None)
            self.store.set_teach(g, key, {})
        else:
            self.store.set_fix(g, self.num, None)
        self.status_var.set(f"Number {self.num} cleared")

    def toggle_kinds(self):
        """A 'Has:' tick box: which calculated positions the whole group has."""
        g = self._group()
        if not g:
            return
        self.store.set_group_kinds(g, ticked_kinds(self))
        self.select(self.num, redraw=False)
        self.app.root.after_idle(self.app._focus_window)

    def save_approach(self):
        """The typed entry / leave offsets of the whole group."""
        g = self._group()
        if not g:
            return
        new = read_approach(self)
        if new is None:
            return
        if not sure(self, f"Save the entry / leave offsets of {g}? (all its numbers use them)"):
            return
        for kind in new:
            self.store.set_approach(g, kind, new[kind])
        self.select(self.num, redraw=False)
        self.status_var.set(f"Entry / leave offsets of {g} saved ✔ (all {g} numbers use them)")

    def go_to(self, kind=None):
        """Go to the selected number (or its entry / leave point): the TICKED axes."""
        g = self._group()
        if not g:
            return
        if kind and not self.store.has_approach(g, kind):
            messagebox.showwarning("Go to", f"{g} has no {kind} offsets.")
            return
        axes = [ax for ax in self.axes if self.go[ax].get()]
        vals = {ax: (self.store.approach_value(g, self.num, kind, ax) if kind
                     else self.store.group_value(g, self.num, ax)) for ax in axes}
        missing = [ax for ax in axes if vals[ax] is None]
        if not axes or missing:
            messagebox.showwarning("Go to", "Tick 'go' on at least one axis"
                                   + (f"; no value for {', '.join(missing)}" if missing else "") + ".")
            return
        used = send_goto_together(self.app, vals)            # all ticked axes arrive together
        if used is None:
            return
        self.status_var.set(f"Going to {g} {self.num}{' ' + kind if kind else ''}, arriving "
                            "together (" + ", ".join(f"{a} {units.fmt(a, v)}"
                                                     for a, v in used.items()) + " mm/s)…")
