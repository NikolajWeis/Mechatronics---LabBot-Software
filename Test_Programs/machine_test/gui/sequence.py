"""
sequence.py -- sequences (queues of steps) for one page.

A sequence is a list of rows. Every row belongs to a STEP (1, 2, 3 ...):
    - all rows with the same step number start AT THE SAME TIME;
    - the next step starts when EVERY row of the current step has finished.

Row actions:
    MOVE  <axis>  <steps>  <speed>     move steps RELATIVE to where it is (+ fwd, - back)
    GOTO  <axis>  <pos>    <speed>     go to ABSOLUTE position pos (0 = home); already there = hold
    HOME  <axis>  -        <speed>     home at that speed, done at HOMED
    WAIT  -       <ms>     -           pause (in a step with moves: the step lasts at least this long)

One axis can appear only once per step.

Saved / loaded as CSV with the header:  step,action,axis,steps,speed
Older files without a "step" column still load: every row then gets its own step,
so they run exactly as before (one row after another).
"""

import csv
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from axes import AXES, MAX_SPEED

ACTIONS = ["MOVE", "GOTO", "HOME", "WAIT"]
CSV_FIELDS = ["step", "action", "axis", "steps", "speed"]
REQUIRED_FIELDS = ["action", "axis", "steps", "speed"]     # "step" is optional (old files)
SEQ_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sequences")
MAX_STEP = 9999


def check_row(row: dict, allowed_axes, default_step: int = 1) -> dict:
    """Validate one row (strings or numbers). Returns a clean dict or raises ValueError."""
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
    if action not in ACTIONS:
        raise ValueError(f"unknown action '{action}' (use MOVE, GOTO, HOME or WAIT)")
    try:
        if action == "WAIT":
            ms = int(float(steps_s or 0))
            if not 1 <= ms <= 3_600_000:
                raise ValueError("WAIT needs 1-3600000 ms in the steps column")
            return dict(step=step, action="WAIT", axis="", steps=ms, speed="")
        if axis not in allowed_axes:
            raise ValueError(f"axis '{axis}' is not on this page ({', '.join(allowed_axes)})")
        speed = int(float(speed_s or 0))
        if not 1 <= speed <= MAX_SPEED:
            raise ValueError(f"speed must be 1-{MAX_SPEED}")
        if action == "HOME":
            return dict(step=step, action="HOME", axis=axis, steps="", speed=speed)
        steps = int(float(steps_s or 0))
    except ValueError as exc:
        if "could not convert" in str(exc) or "invalid literal" in str(exc):
            raise ValueError("steps and speed must be numbers") from None
        raise
    if action == "GOTO":
        if abs(steps) > 10_000_000:
            raise ValueError("GOTO needs a position between -10000000 and 10000000")
        return dict(step=step, action="GOTO", axis=axis, steps=steps, speed=speed)
    if steps == 0 or abs(steps) > 10_000_000:
        raise ValueError("MOVE needs steps between -10000000 and 10000000 (not 0)")
    return dict(step=step, action="MOVE", axis=axis, steps=steps, speed=speed)


def check_sequence(rows):
    """Whole-sequence rule: an axis can only be used once in the same step."""
    seen = {}
    for r in rows:
        if not r["axis"]:
            continue
        key = (r["step"], r["axis"])
        if key in seen:
            raise ValueError(f"{r['axis']} is used twice in step {r['step']}. One axis can do only "
                             "one thing per step: put the second one in another step.")
        seen[key] = True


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
        self.groups = group_rows(rows)
        self.repeat = max(1, repeat)
        self.on_step = on_step or (lambda gi, step, rows, rep: None)
        self.on_finish = on_finish or (lambda msg, ok: None)
        self.running = False
        self.pending = {}            # axis -> "DONE" | "HOMED"   (still busy in this step)
        self.waits = {}              # row index -> after() id of WAIT rows still counting
        self.gi = 0                  # index of the current step group
        self.rep = 1

    def start(self):
        if not self.groups:
            self.on_finish("Nothing to run", False)
            return
        self.running = True
        self.gi, self.rep = 0, 1
        self.app.add_runner(self)
        self._start_group()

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
        self.pending, self.waits = {}, {}
        for k, row in enumerate(rows):                    # everything in this step starts now
            if row["action"] == "WAIT":
                self.waits[k] = self.app.root.after(int(row["steps"]),
                                                    lambda k=k: self._wait_done(k))
            elif row["action"] == "HOME":
                self.pending[row["axis"]] = "HOMED"
                self.app.send(f"{row['axis']} H {row['speed']}")
            else:                                         # MOVE (relative) / GOTO (absolute)
                self.pending[row["axis"]] = "DONE"
                self.app.send(f"{row['axis']} V {row['speed']}")
                cmd = "G" if row["action"] == "GOTO" else "M"
                self.app.send(f"{row['axis']} {cmd} {row['steps']}")

    def _wait_done(self, k):
        self.waits.pop(k, None)
        self._check_group_done()

    def _check_group_done(self):
        if self.running and not self.pending and not self.waits:
            self.gi += 1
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
            del self.pending[axis]
            self._check_group_done()

    def abort(self, reason="Stopped"):
        if self.running:
            self._finish(reason, False)

    def _finish(self, msg, ok, stop_others=False):
        busy = list(self.pending)
        self.running = False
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
    def __init__(self, parent, app, page_title, axes):
        super().__init__(parent, text="Sequence  (same step number = at the same time)")
        self.app = app
        self.page_title = page_title
        self.axes = axes
        self.runner = None
        pad = {"padx": 3, "pady": 2}

        # --- table
        cols = ("step", "action", "axis", "steps", "speed")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=10, selectmode="browse")
        for c, title, w in [("step", "Step", 45), ("action", "Action", 60), ("axis", "Axis", 95),
                            ("steps", "Steps / ms", 80), ("speed", "Speed", 60)]:
            self.tree.heading(c, text=title)
            self.tree.column(c, width=w, anchor="center")
        self.tree.grid(row=0, column=0, columnspan=6, sticky="nsew", **pad)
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
        self.steps_var = tk.StringVar(value="1000")
        self.speed_var = tk.StringVar(value="400")
        for col, text in enumerate(("Step", "Action", "Axis", "Steps / pos / ms", "Speed")):
            ttk.Label(ed, text=text).grid(row=0, column=col)
        self.step_spin = ttk.Spinbox(ed, from_=1, to=MAX_STEP, textvariable=self.step_var, width=5)
        self.step_spin.grid(row=1, column=0, **pad)
        self.action_box = ttk.Combobox(ed, textvariable=self.action_var, values=ACTIONS,
                                       state="readonly", width=7)
        self.action_box.grid(row=1, column=1, **pad)
        self.axis_box = ttk.Combobox(ed, textvariable=self.axis_var, values=axes,
                                     state="readonly", width=12)
        self.axis_box.grid(row=1, column=2, **pad)
        self.steps_entry = ttk.Entry(ed, textvariable=self.steps_var, width=9)
        self.steps_entry.grid(row=1, column=3, **pad)
        self.speed_entry = ttk.Entry(ed, textvariable=self.speed_var, width=6)
        self.speed_entry.grid(row=1, column=4, **pad)
        for box in (self.action_box, self.axis_box):
            box.bind("<<ComboboxSelected>>", lambda e: self._fill_default_speed())
        bf = ttk.Frame(ed)
        bf.grid(row=2, column=0, columnspan=5, sticky="w")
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
        for b in (self.b_rm, self.b_up, self.b_dn, self.b_ren, self.b_clr):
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
        self.b_run = tk.Button(run, text="▶ Run sequence", command=self.run, bg="#2e8b57", fg="white",
                               font=("Segoe UI", 9, "bold"), activebackground="#25744a")
        self.b_run.pack(side="left", padx=4)
        self.b_stop = tk.Button(run, text="■ Stop", command=self.stop, bg="#d9534f", fg="white",
                                font=("Segoe UI", 9, "bold"), activebackground="#c9302c")
        self.b_stop.pack(side="left", padx=2)
        self.status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.status_var, foreground="#555").grid(
            row=5, column=0, columnspan=7, sticky="w", **pad)

        self.edit_controls = [self.step_spin, self.action_box, self.axis_box, self.steps_entry,
                              self.speed_entry, self.b_add, self.b_ins, self.b_upd, self.b_rm,
                              self.b_up, self.b_dn, self.b_ren, self.b_clr, self.b_load,
                              self.repeat_spin]

    # ------------------------------------------------------------- editor
    def _next_step(self):
        return max((r["step"] for r in self.rows), default=0) + 1

    def _fill_default_speed(self):
        action = self.action_var.get()
        panel = self.app.panels.get(self.axis_var.get())
        self.axis_box.configure(state="disabled" if action == "WAIT" else "readonly")
        self.speed_entry.configure(state="disabled" if action == "WAIT" else "normal")
        self.steps_entry.configure(state="disabled" if action == "HOME" else "normal")
        if panel and action in ("MOVE", "GOTO"):
            self.speed_var.set(panel.speed_var.get())
        elif panel and action == "HOME":
            self.speed_var.set(panel.home_speed_var.get())

    def _editor_row(self):
        try:
            return check_row(dict(step=self.step_var.get(), action=self.action_var.get(),
                                  axis=self.axis_var.get(), steps=self.steps_var.get(),
                                  speed=self.speed_var.get()), self.axes)
        except ValueError as exc:
            messagebox.showwarning("Invalid row", str(exc))
            return None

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
        if r["axis"]:
            self.axis_var.set(r["axis"])
        self.steps_var.set(str(r["steps"]))
        self._fill_default_speed()
        if r["speed"] != "":
            self.speed_var.set(str(r["speed"]))

    def _refresh(self, select=None, active_step=None):
        self.tree.delete(*self.tree.get_children())
        shade, last = 1, None
        for i, r in enumerate(self.rows):
            if r["step"] != last:
                shade, last = 1 - shade, r["step"]
            if r["action"] == "WAIT":
                steps = f"{r['steps']} ms"
            elif r["action"] == "HOME":
                steps = ""
            elif r["action"] == "GOTO":
                steps = f"→ {r['steps']}"
            else:
                steps = f"{r['steps']:+d}"
            tag = "active" if r["step"] == active_step else ("odd" if shade else "even")
            iid = self.tree.insert("", "end", values=(r["step"], r["action"], r["axis"] or "–",
                                                      steps, r["speed"]), tags=(tag,))
            if i == select:
                self.tree.selection_set(iid)
                self.tree.see(iid)
        self.app.schedule_save()                      # the table is remembered in settings.json

    def _selected_index(self):
        sel = self.tree.selection()
        return self.tree.index(sel[0]) if sel else None

    def add_row(self):
        """Add the editor row to the step in the Step field (joins it if that step exists)."""
        row = self._editor_row()
        if row and self._try_set_rows(self.rows + [row], select_row=row):
            self.step_var.set(str(row["step"]))      # next Add goes to the same step

    def insert_step(self):
        """Make the editor row a NEW step at that number; later steps move down by one."""
        row = self._editor_row()
        if not row:
            return
        n = row["step"]
        if any(r["step"] == n for r in self.rows):
            shifted = [dict(r, step=r["step"] + 1) if r["step"] >= n else r for r in self.rows]
        else:
            shifted = list(self.rows)
        if self._try_set_rows(shifted + [row], select_row=row):
            self.step_var.set(str(n + 1))

    def update_row(self):
        i = self._selected_index()
        if i is None:
            messagebox.showinfo("Update", "Select a row in the table first.")
            return
        row = self._editor_row()
        if row:
            rows = list(self.rows)
            rows[i] = row
            self._try_set_rows(rows, select_row=row)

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
        rows = []
        for i, raw in enumerate(state.get("rows", [])):
            try:
                rows.append(check_row(raw, self.axes, default_step=i + 1))   # old: no step
            except (ValueError, AttributeError):
                pass
        try:
            check_sequence(rows)
        except ValueError:
            rows = [dict(r, step=i + 1) for i, r in enumerate(rows)]       # fall back: in order
        self.rows = sort_rows(rows)
        self.repeat_var.set(str(state.get("repeat", "1")))
        self._refresh()
        self.step_var.set(str(self._next_step()))
        if rows:
            self.status_var.set(f"{len(rows)} rows remembered from last time")

    # ------------------------------------------------------------- CSV
    def save_csv(self):
        if not self.rows:
            messagebox.showinfo("Save", "The sequence is empty.")
            return
        os.makedirs(SEQ_DIR, exist_ok=True)
        path = filedialog.asksaveasfilename(
            title=f"Save sequence ({self.page_title})", initialdir=SEQ_DIR,
            defaultextension=".csv", filetypes=[("CSV", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        save_rows(path, self.rows)
        self.status_var.set(f"Saved {len(self.rows)} rows to {os.path.basename(path)}")
        self.app.log(f"Sequence saved: {path}")

    def load_csv(self, path=None):
        if path is None:
            os.makedirs(SEQ_DIR, exist_ok=True)
            path = filedialog.askopenfilename(
                title=f"Load sequence ({self.page_title})", initialdir=SEQ_DIR,
                filetypes=[("CSV", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        try:
            rows, old = load_rows(path, self.axes)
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
        try:
            repeat = int(self.repeat_var.get())
        except ValueError:
            repeat = 1
        self.runner = SequenceRunner(self.app, list(self.rows), repeat,
                                     on_step=self._on_step, on_finish=self._on_finish)
        self._set_editing(False)
        self.runner.start()

    def stop(self):
        if self.runner and self.runner.running:
            self.runner.abort("Stopped by user")
            for ax in self.axes:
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
            w.writerow({k: r[k] for k in CSV_FIELDS})


def load_rows(path, allowed_axes):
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
                rows.append(check_row(raw, allowed_axes, default_step=len(rows) + 1))
            except ValueError as exc:
                raise ValueError(f"line {line_no}: {exc}") from exc
    check_sequence(rows)
    return rows, old
