"""
main_sequence.py -- the Main Control page: a sequence made of SAVED sequences.

Every row belongs to a STEP, like on the other pages:
    - all rows with the same step number start AT THE SAME TIME;
    - the next step starts when EVERY row of the current step has finished.

Row actions:
    RUN       <file.csv>  <repeat>    run a sequence saved in gui/sequences/ or a sub-folder
                                      (e.g. "tray_carrier_collector/subsequences_for_tray_1-4/
                                      tray_1_collect_v1.csv").
                                      The path RELATIVE to gui/sequences/ is stored, so the same
                                      Main Control file works on the laptop and the Pi
    WAIT      -           <ms>        pause
    PAUSE     <message>   -           show the message with Continue / Stop and wait for a person
    HOME_ALL  -           -           home every axis (HOME_EVERYTHING_ORDER in axes.py), one at a
                                      time, at each axis panel's Home speed. Alone in its step

Parallel RUN rows (same step) must not use the same axis or servo: checked before a run.
The subsequence files are read when the run STARTS, and their named positions / auto
speeds are looked up when each of their rows runs (exactly as on their own page).

Saved as CSV in gui/sequences/main_sequences/ with the header:  step,action,file,value,message
"""

import csv
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from axes import AXES, HOME_EVERYTHING_ORDER, LIDS, RODS, SEQ_FOLDERS, SERVOS
from sequence import MAX_STEP, SEQ_DIR, SequenceRunner, group_rows, load_rows, sort_rows

MAIN_ACTIONS = ["RUN", "WAIT", "PAUSE", "HOME_ALL"]
MAIN_FIELDS = ["step", "action", "file", "value", "message"]
MAIN_DIR = os.path.join(SEQ_DIR, SEQ_FOLDERS["main"])    # Main Control files
MAIN_DIRS = (SEQ_FOLDERS["main"], "main")                 # not listed as RUN files ("main" = old)
MAX_REPEAT = 1000


def list_sequence_files():
    """CSV files in gui/sequences/ and its sub-folders (not main_sequences/, which holds
    Main Control files), as paths relative to gui/sequences/ with '/', e.g.
    'tray_carrier_collector/full_sequence/x.csv'."""
    out = []
    for root, dirs, files in os.walk(SEQ_DIR):
        rel = os.path.relpath(root, SEQ_DIR).replace(os.sep, "/")
        if rel == ".":
            dirs[:] = [d for d in dirs if d not in MAIN_DIRS]
            rel = ""
        dirs.sort()
        for f in sorted(files):
            if f.lower().endswith(".csv"):
                out.append(f"{rel}/{f}" if rel else f)
    return out


def resolve_name(name):
    """A RUN file as stored. A bare name from before the sub-folders (e.g.
    'tray_collect_v8_positions.csv') is found in its new folder if it is unique there."""
    if os.path.isfile(os.path.join(SEQ_DIR, name)):
        return name
    base = name.rsplit("/", 1)[-1]
    hits = [f for f in list_sequence_files() if f.rsplit("/", 1)[-1] == base]
    return hits[0] if len(hits) == 1 else name


def check_main_row(row: dict, default_step: int = 1) -> dict:
    """Validate one Main Control row. Returns a clean dict or raises ValueError."""
    action = str(row.get("action", "")).strip().upper().replace(" ", "_")
    step_s = str(row.get("step", "") or "").strip()
    value_s = str(row.get("value", "") or "").strip()
    name = str(row.get("file", "") or "").strip().replace("\\", "/").lstrip("/")
    if ".." in name.split("/") or ":" in name:
        raise ValueError("the sequence file must be inside gui/sequences/")
    message = str(row.get("message", "") or "").strip()
    try:
        step = int(float(step_s)) if step_s else int(default_step)
    except ValueError:
        raise ValueError(f"step must be a whole number, not '{step_s}'") from None
    if not 1 <= step <= MAX_STEP:
        raise ValueError(f"step must be 1-{MAX_STEP}")
    if action not in MAIN_ACTIONS:
        raise ValueError(f"unknown action '{action}' (use {', '.join(MAIN_ACTIONS)})")
    out = dict(step=step, action=action, file="", value="", message="")
    if action == "RUN":
        if not name.lower().endswith(".csv"):
            raise ValueError("RUN needs a sequence file (.csv) from gui/sequences/")
        name = resolve_name(name)
        try:
            rep = int(float(value_s)) if value_s else 1
        except ValueError:
            raise ValueError("repeat must be a whole number") from None
        if not 1 <= rep <= MAX_REPEAT:
            raise ValueError(f"repeat must be 1-{MAX_REPEAT}")
        out.update(file=name, value=rep)
    elif action == "WAIT":
        try:
            ms = int(float(value_s))
        except ValueError:
            raise ValueError("WAIT needs a time in ms") from None
        if not 1 <= ms <= 3_600_000:
            raise ValueError("WAIT needs 1-3600000 ms")
        out.update(value=ms)
    elif action == "PAUSE":
        out.update(message=message or "Continue?")
    return out


def load_sub(app, name):
    """Rows of a saved sequence (any axis / servo allowed). Raises ValueError."""
    path = os.path.join(SEQ_DIR, name)
    if not os.path.isfile(path):
        raise ValueError(f"{name}: file not found in gui/sequences/")
    try:
        rows, _ = load_rows(path, list(AXES), list(SERVOS) + list(RODS) + list(LIDS),
                            getattr(app, "positions", None))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{name}: {exc}") from None
    if not rows:
        raise ValueError(f"{name}: the sequence is empty")
    return rows


def used_names(rows):
    """Axes and servos a sequence uses."""
    return {r["axis"] for r in rows if r.get("axis")}


def check_main_sequence(app, rows):
    """Load every subsequence and check the parallel rule.
    Returns {file name: rows}. Raises ValueError with a readable message."""
    if not rows:
        raise ValueError("The Main Control sequence is empty.")
    subs = {}
    for r in rows:
        if r["action"] == "RUN" and r["file"] not in subs:
            subs[r["file"]] = load_sub(app, r["file"])
    for step, grp in group_rows(rows):
        if any(r["action"] == "HOME_ALL" for r in grp) and len(grp) > 1:
            raise ValueError(f"Step {step}: HOME_ALL must be alone in its step "
                             "(it moves every axis).")
        owner = {}
        for r in grp:
            if r["action"] != "RUN":
                continue
            for name in used_names(subs[r["file"]]):
                if name in owner:
                    raise ValueError(f"Step {step}: {name} is used by both {owner[name]} and "
                                     f"{r['file']}. Sequences in the same step run at the same "
                                     "time, so they must use different axes: put one in "
                                     "another step.")
                owner[name] = r["file"]
    return subs


def describe(r):
    """(what, value) texts for the table."""
    if r["action"] == "RUN":
        return r["file"], f"× {r['value']}"
    if r["action"] == "WAIT":
        return "", f"{r['value']} ms"
    if r["action"] == "PAUSE":
        return f"“{r['message']}”", ""
    return "every axis, Z first", ""


class MasterRunner:
    """Runs the Main Control steps. RUN rows are ordinary SequenceRunners that run in parallel.
    Registered in app.runners like the others, so STOP ALL aborts it."""

    def __init__(self, app, rows, subs, repeat=1, on_step=None, on_child=None, on_finish=None):
        self.app = app
        self.groups = group_rows(rows)
        self.subs = subs
        self.repeat = max(1, repeat)
        self.on_step = on_step or (lambda gi, step, rows, rep: None)
        self.on_child = on_child or (lambda k, text: None)
        self.on_finish = on_finish or (lambda msg, ok: None)
        self.running = False
        self.starting = False
        self.children = {}       # row index in the group -> SequenceRunner still running
        self.waits = {}          # row index -> after() id
        self.dialog = None       # PAUSE window
        self.paused_k = None
        self.gi, self.rep = 0, 1

    # ------------------------------------------------------------- flow
    def start(self):
        self.running = True
        self.gi, self.rep = 0, 1
        self.app.master = self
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
        self.children, self.waits = {}, {}
        self.starting = True
        for k, row in enumerate(rows):
            if not self.running:
                return
            act = row["action"]
            if act == "WAIT":
                self.waits[k] = self.app.root.after(int(row["value"]),
                                                    lambda k=k: self._wait_done(k))
            elif act == "PAUSE":
                self._open_pause(k, row["message"])
            elif act == "RUN":
                self._start_child(k, [dict(r) for r in self.subs[row["file"]]],
                                  int(row["value"]), row["file"])
            elif act == "HOME_ALL":
                home_rows = []
                for ax in HOME_EVERYTHING_ORDER:
                    sp = self.app.home_speed(ax)
                    if sp is None:
                        self._finish(f"Stopped: HOME_ALL needs a valid Home speed for {ax} "
                                     "(its panel)", False)
                        return
                    home_rows.append(dict(action="HOME", axis=ax, steps="", speed=sp))
                self._start_child(k, home_rows, 1, "HOME_ALL")
        self.starting = False
        self._check_group_done()

    def _start_child(self, k, rows, repeat, label):
        child = SequenceRunner(
            self.app, rows, repeat,
            on_step=lambda gi, step, grp, rep, k=k, label=label: self.on_child(
                k, f"{label}: step {step}" + (f" pass {rep}/{repeat}" if repeat > 1 else "")
                + "  (" + ", ".join(f"{r['action']} {r['axis']}".strip() for r in grp) + ")"),
            on_finish=lambda msg, ok, k=k, label=label: self._child_done(k, label, msg, ok))
        self.children[k] = child
        child.start()

    def _child_done(self, k, label, msg, ok):
        if not self.running:
            return
        self.children.pop(k, None)
        if not ok:
            self._finish(f"Stopped in {label}: {msg}", False)
            return
        self.on_child(k, f"{label}: done ✔")
        self._check_group_done()

    def _wait_done(self, k):
        self.waits.pop(k, None)
        self._check_group_done()

    def _check_group_done(self):
        if (self.running and not self.starting and not self.children and not self.waits
                and self.dialog is None):
            self.gi += 1
            self._start_group()

    # ------------------------------------------------------------- PAUSE
    def _open_pause(self, k, message):
        d = tk.Toplevel(self.app.root)
        d.title("Main Control: paused")
        d.transient(self.app.root)
        d.attributes("-topmost", True)
        ttk.Label(d, text=message, font=("Segoe UI", 12, "bold"), wraplength=420,
                  padding=16).pack()
        bf = ttk.Frame(d, padding=(16, 0, 16, 14))
        bf.pack()
        tk.Button(bf, text="▶ Continue", bg="#2e8b57", fg="white", font=("Segoe UI", 11, "bold"),
                  command=self._pause_continue, padx=12).pack(side="left", padx=6)
        tk.Button(bf, text="■ Stop", bg="#d9534f", fg="white", font=("Segoe UI", 11, "bold"),
                  command=lambda: self.app.stop_all(), padx=12).pack(side="left", padx=6)
        d.protocol("WM_DELETE_WINDOW", lambda: self.app.stop_all())
        self.dialog, self.paused_k = d, k
        self.on_child(k, f"PAUSE: waiting for Continue  ({message})")
        self.app.root.bell()

    def _close_pause(self):
        if self.dialog is not None:
            try:
                self.dialog.destroy()
            except tk.TclError:
                pass
        self.dialog, self.paused_k = None, None

    def _pause_continue(self):
        k = self.paused_k
        self._close_pause()
        if k is not None:
            self.on_child(k, "PAUSE: continued ✔")
        self._check_group_done()

    # ------------------------------------------------------------- stop
    def on_reply(self, axis, words):
        """The children get the replies themselves (they are in app.runners)."""

    def abort(self, reason="Stopped"):
        if self.running:
            self._finish(reason, False)

    def _finish(self, msg, ok):
        busy = bool(self.children)
        self.running = False
        for wid in self.waits.values():
            self.app.root.after_cancel(wid)
        self.waits = {}
        self._close_pause()
        for child in list(self.children.values()):
            child.abort(msg)                          # their on_finish returns at once now
        self.children = {}
        if not ok and busy:
            self.app.send("STOP")                     # parallel sequences: stop every axis
        self.app.remove_runner(self)
        if self.app.master is self:
            self.app.master = None
        self.on_finish(msg, ok)


class MainSequencePanel(ttk.LabelFrame):
    def __init__(self, parent, app):
        super().__init__(parent, text="Main Control  (a sequence of saved sequences; "
                                      "same step number = at the same time)")
        self.app = app
        self.runner = None
        self.rows: list[dict] = []
        self.child_text = {}
        self.step_head = ""
        pad = {"padx": 3, "pady": 2}

        # --- table
        cols = ("step", "action", "what", "value")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=14,
                                 selectmode="browse")
        for c, title, w, anchor in [("step", "Step", 50, "center"), ("action", "Action", 90, "center"),
                                    ("what", "Sequence / message", 360, "w"),
                                    ("value", "Repeat / ms", 90, "center")]:
            self.tree.heading(c, text=title)
            self.tree.column(c, width=w, anchor=anchor)
        self.tree.grid(row=0, column=0, columnspan=6, sticky="nsew", **pad)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=6, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("odd", background="#eef3fb")
        self.tree.tag_configure("even", background="#ffffff")
        self.tree.tag_configure("active", background="#ffe08a")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._load_selected_into_editor())
        self.detail_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.detail_var, foreground="#555", wraplength=700).grid(
            row=1, column=0, columnspan=7, sticky="w", **pad)

        # --- editor
        ed = ttk.Frame(self)
        ed.grid(row=2, column=0, columnspan=7, sticky="w", **pad)
        self.step_var = tk.StringVar(value="1")
        self.action_var = tk.StringVar(value="RUN")
        self.file_var = tk.StringVar(value="")
        self.value_var = tk.StringVar(value="1")
        self.msg_var = tk.StringVar(value="")
        for col, text in enumerate(("Step", "Action", "Sequence (gui/sequences/)", "",
                                    "Repeat × / ms", "Message (PAUSE)")):
            ttk.Label(ed, text=text).grid(row=0, column=col, sticky="w")
        self.step_spin = ttk.Spinbox(ed, from_=1, to=MAX_STEP, textvariable=self.step_var, width=5)
        self.step_spin.grid(row=1, column=0, **pad)
        self.action_box = ttk.Combobox(ed, textvariable=self.action_var, values=MAIN_ACTIONS,
                                       state="readonly", width=10)
        self.action_box.grid(row=1, column=1, **pad)
        self.file_box = ttk.Combobox(ed, textvariable=self.file_var, state="readonly", width=52)
        self.file_box.grid(row=1, column=2, **pad)
        self.b_refresh = ttk.Button(ed, text="⟳", width=3, command=self.refresh_files)
        self.b_refresh.grid(row=1, column=3)
        self.value_entry = ttk.Entry(ed, textvariable=self.value_var, width=9)
        self.value_entry.grid(row=1, column=4, **pad)
        self.msg_entry = ttk.Entry(ed, textvariable=self.msg_var, width=30)
        self.msg_entry.grid(row=1, column=5, **pad)
        self.action_box.bind("<<ComboboxSelected>>", lambda e: self._editor_state())
        self.file_box.bind("<<ComboboxSelected>>", lambda e: self._show_file_detail(self.file_var.get()))
        bf = ttk.Frame(ed)
        bf.grid(row=2, column=0, columnspan=6, sticky="w")
        self.b_add = ttk.Button(bf, text="Add to step", command=self.add_row)
        self.b_ins = ttk.Button(bf, text="Insert as new step", command=self.insert_step)
        self.b_upd = ttk.Button(bf, text="Update row", command=self.update_row)
        for b in (self.b_add, self.b_ins, self.b_upd):
            b.pack(side="left", padx=2)

        # --- row buttons
        rb = ttk.Frame(self)
        rb.grid(row=3, column=0, columnspan=7, sticky="w", **pad)
        self.b_rm = ttk.Button(rb, text="Remove", command=self.remove_row)
        self.b_up = ttk.Button(rb, text="▲ Earlier step", command=lambda: self.shift_row(-1))
        self.b_dn = ttk.Button(rb, text="▼ Later step", command=lambda: self.shift_row(1))
        self.b_ren = ttk.Button(rb, text="Renumber", command=self.renumber)
        self.b_clr = ttk.Button(rb, text="Clear", command=self.clear)
        self.b_save = ttk.Button(rb, text="Save CSV…", command=self.save_csv)
        self.b_load = ttk.Button(rb, text="Load CSV…", command=self.load_csv)
        self.b_check = ttk.Button(rb, text="✔ Check", command=self.check)
        for b in (self.b_rm, self.b_up, self.b_dn, self.b_ren, self.b_clr, self.b_save,
                  self.b_load, self.b_check):
            b.pack(side="left", padx=2)

        # --- run
        run = ttk.Frame(self)
        run.grid(row=4, column=0, columnspan=7, sticky="w", **pad)
        ttk.Label(run, text="Repeat ×").pack(side="left")
        self.repeat_var = tk.StringVar(value="1")
        self.repeat_spin = ttk.Spinbox(run, from_=1, to=MAX_REPEAT, textvariable=self.repeat_var,
                                       width=5)
        self.repeat_spin.pack(side="left", padx=2)
        self.repeat_var.trace_add("write", lambda *_: app.schedule_save())
        self.b_run = tk.Button(run, text="▶ Run Main Control", command=self.run, bg="#2e8b57",
                               fg="white", font=("Segoe UI", 10, "bold"), activebackground="#25744a")
        self.b_run.pack(side="left", padx=4)
        self.b_stop = tk.Button(run, text="■ Stop", command=self.stop, bg="#d9534f", fg="white",
                                font=("Segoe UI", 10, "bold"), activebackground="#c9302c")
        self.b_stop.pack(side="left", padx=2)
        self.status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.status_var, foreground="#555", wraplength=760,
                  justify="left").grid(row=5, column=0, columnspan=7, sticky="w", **pad)
        ttk.Label(self, text="RUN = a sequence saved with Save CSV on its page.  Sequences in the "
                             "same step run at the same time and must use different axes.  "
                             "PAUSE waits for Continue.  HOME_ALL homes every axis (Z first).",
                  foreground="#777", wraplength=760, justify="left").grid(
            row=6, column=0, columnspan=7, sticky="w", **pad)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self.edit_controls = [self.step_spin, self.action_box, self.file_box, self.b_refresh,
                              self.value_entry, self.msg_entry, self.b_add, self.b_ins, self.b_upd,
                              self.b_rm, self.b_up, self.b_dn, self.b_ren, self.b_clr, self.b_load,
                              self.b_check, self.repeat_spin]
        self.refresh_files()

    # ------------------------------------------------------------- editor
    def refresh_files(self):
        files = list_sequence_files()
        self.file_box.configure(values=files)
        if self.file_var.get() not in files:
            self.file_var.set(files[0] if files else "")
        self._editor_state()

    def _editor_state(self):
        act = self.action_var.get()
        self.file_box.configure(state="readonly" if act == "RUN" else "disabled")
        self.value_entry.configure(state="normal" if act in ("RUN", "WAIT") else "disabled")
        self.msg_entry.configure(state="normal" if act == "PAUSE" else "disabled")
        if act == "RUN" and not self.value_var.get().strip():
            self.value_var.set("1")
        if act == "RUN":
            self._show_file_detail(self.file_var.get())
        else:
            self.detail_var.set("")

    def _show_file_detail(self, name):
        if not name:
            self.detail_var.set("No saved sequences in gui/sequences/ yet: use Save CSV on a page.")
            return
        try:
            rows = load_sub(self.app, name)
        except ValueError as exc:
            self.detail_var.set(f"⚠ {exc}")
            return
        steps = len(group_rows(rows))
        self.detail_var.set(f"{name}: {len(rows)} rows in {steps} steps, uses "
                            f"{', '.join(sorted(used_names(rows))) or 'no axes (WAIT only)'}")

    def _next_step(self):
        return max((r["step"] for r in self.rows), default=0) + 1

    def _editor_row(self):
        try:
            return check_main_row(dict(step=self.step_var.get(), action=self.action_var.get(),
                                       file=self.file_var.get(), value=self.value_var.get(),
                                       message=self.msg_var.get()))
        except ValueError as exc:
            messagebox.showwarning("Invalid row", str(exc))
            return None

    def _set_rows(self, rows, select_row=None):
        self.rows = sort_rows(rows)
        self._refresh(select=self.rows.index(select_row) if select_row in self.rows else None)

    def _load_selected_into_editor(self):
        i = self._selected_index()
        if i is None or (self.runner and self.runner.running):
            return
        r = self.rows[i]
        self.step_var.set(str(r["step"]))
        self.action_var.set(r["action"])
        if r["action"] == "RUN":
            self.file_var.set(r["file"])
        self.value_var.set(str(r["value"]))
        self.msg_var.set(r["message"])
        self._editor_state()

    def _refresh(self, select=None, active_step=None):
        self.tree.delete(*self.tree.get_children())
        shade, last = 1, None
        for i, r in enumerate(self.rows):
            if r["step"] != last:
                shade, last = 1 - shade, r["step"]
            what, value = describe(r)
            tag = "active" if r["step"] == active_step else ("odd" if shade else "even")
            iid = self.tree.insert("", "end", values=(r["step"], r["action"], what, value),
                                   tags=(tag,))
            if i == select:
                self.tree.selection_set(iid)
                self.tree.see(iid)
        self.app.schedule_save()

    def _selected_index(self):
        sel = self.tree.selection()
        return self.tree.index(sel[0]) if sel else None

    def add_row(self):
        row = self._editor_row()
        if row:
            self._set_rows(self.rows + [row], select_row=row)
            self.step_var.set(str(row["step"]))

    def insert_step(self):
        row = self._editor_row()
        if not row:
            return
        n = row["step"]
        rows = ([dict(r, step=r["step"] + 1) if r["step"] >= n else r for r in self.rows]
                if any(r["step"] == n for r in self.rows) else list(self.rows))
        self._set_rows(rows + [row], select_row=row)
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
            self._set_rows(rows, select_row=row)

    def remove_row(self):
        i = self._selected_index()
        if i is not None:
            del self.rows[i]
            self._refresh(select=min(i, len(self.rows) - 1) if self.rows else None)

    def shift_row(self, d):
        i = self._selected_index()
        if i is None or self.rows[i]["step"] + d < 1:
            return
        moved = dict(self.rows[i], step=self.rows[i]["step"] + d)
        rows = list(self.rows)
        rows[i] = moved
        self._set_rows(rows, select_row=moved)
        self.step_var.set(str(moved["step"]))

    def renumber(self):
        mapping = {s: k + 1 for k, (s, _) in enumerate(group_rows(self.rows))}
        self.rows = [dict(r, step=mapping[r["step"]]) for r in self.rows]
        self._refresh()
        self.step_var.set(str(self._next_step()))

    def clear(self):
        if self.rows and messagebox.askyesno("Clear", "Remove all rows from Main Control?"):
            self.rows.clear()
            self._refresh()
            self.step_var.set("1")

    # ------------------------------------------------------------- check
    def check(self):
        try:
            subs = check_main_sequence(self.app, self.rows)
        except ValueError as exc:
            messagebox.showwarning("Check: problem found", str(exc))
            self.status_var.set(f"✖ {exc}")
            return
        lines = [f"• {n}: {len(r)} rows, uses {', '.join(sorted(used_names(r))) or 'no axes'}"
                 for n, r in subs.items()]
        msg = "Everything is OK: every file loads, and parallel steps use different axes."
        messagebox.showinfo("Check", msg + ("\n\n" + "\n".join(lines) if lines else ""))
        self.status_var.set("✔ " + msg)

    # ------------------------------------------------------------- remember
    def state(self) -> dict:
        return dict(rows=self.rows, repeat=self.repeat_var.get())

    def restore(self, state):
        if not isinstance(state, dict):
            return
        rows = []
        for i, raw in enumerate(state.get("rows", [])):
            try:
                rows.append(check_main_row(raw, default_step=i + 1))
            except (ValueError, AttributeError):
                pass
        self.rows = sort_rows(rows)
        self.repeat_var.set(str(state.get("repeat", "1")))
        self._refresh()
        self.step_var.set(str(self._next_step()))
        if rows:
            self.status_var.set(f"{len(rows)} rows remembered from last time")

    # ------------------------------------------------------------- CSV
    def save_csv(self):
        if not self.rows:
            messagebox.showinfo("Save", "Main Control is empty.")
            return
        os.makedirs(MAIN_DIR, exist_ok=True)
        path = filedialog.asksaveasfilename(
            title="Save Main Control sequence", initialdir=MAIN_DIR, defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("All files", "*.*")])
        if path:
            save_main_rows(path, self.rows)
            self.status_var.set(f"Saved {len(self.rows)} rows to {os.path.basename(path)}")
            self.app.log(f"Main Control saved: {path}")

    def load_csv(self, path=None):
        if path is None:
            os.makedirs(MAIN_DIR, exist_ok=True)
            path = filedialog.askopenfilename(
                title="Load Main Control sequence", initialdir=MAIN_DIR,
                filetypes=[("CSV", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        try:
            rows = load_main_rows(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not load", f"{os.path.basename(path)}:\n{exc}")
            return
        self.rows = sort_rows(rows)
        self._refresh()
        self.step_var.set(str(self._next_step()))
        self.status_var.set(f"Loaded {len(rows)} rows from {os.path.basename(path)}")
        self.app.log(f"Main Control loaded: {path}")

    # ------------------------------------------------------------- run
    def run(self):
        if not self.app.connected():
            messagebox.showwarning("Not connected", "Connect to the Teensy (or start test mode) first.")
            return
        if self.runner and self.runner.running:
            return
        if self.app.runners:
            messagebox.showwarning("Busy", "Another sequence or homing is still running. "
                                           "Wait for it or press STOP ALL first.")
            return
        try:
            subs = check_main_sequence(self.app, self.rows)
        except ValueError as exc:
            messagebox.showwarning("Cannot run", str(exc))
            self.status_var.set(f"✖ {exc}")
            return
        try:
            repeat = int(self.repeat_var.get())
        except ValueError:
            repeat = 1
        self.child_text = {}
        self.runner = MasterRunner(self.app, list(self.rows), subs, repeat,
                                   on_step=self._on_step, on_child=self._on_child,
                                   on_finish=self._on_finish)
        self._set_editing(False)
        self.runner.start()

    def stop(self):
        if self.runner and self.runner.running:
            self.app.stop_all()

    def _on_step(self, gi, step, rows, rep):
        self._refresh(active_step=step)
        self.child_text = {}
        self.step_head = f"Step {step}  ({gi + 1}/{len(self.runner.groups)})"
        if self.runner.repeat > 1:
            self.step_head += f"  pass {rep}/{self.runner.repeat}"
        for k, r in enumerate(rows):
            what, value = describe(r)
            self.child_text[k] = f"{r['action']} {what} {value}".strip()
        self._show_status()

    def _on_child(self, k, text):
        self.child_text[k] = text
        self._show_status()

    def _show_status(self):
        lines = [self.step_head] + [f"   • {t}" for _, t in sorted(self.child_text.items())]
        self.status_var.set("\n".join(lines))

    def _on_finish(self, msg, ok):
        self._refresh()
        self._set_editing(True)
        self.status_var.set(msg)
        self.app.log(f"Main Control: {msg}")

    def _set_editing(self, on):
        for w in self.edit_controls:
            if w in (self.action_box, self.file_box):
                w.configure(state="readonly" if on else "disabled")
            else:
                w.configure(state="normal" if on else "disabled")
        if on:
            self._editor_state()


# ----------------------------------------------------------------- CSV helpers
def save_main_rows(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=MAIN_FIELDS)
        w.writeheader()
        for r in sort_rows(rows):
            w.writerow({k: r.get(k, "") for k in MAIN_FIELDS})


def load_main_rows(path):
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        fields = [c.strip().lower() for c in (reader.fieldnames or [])]
        reader.fieldnames = fields
        if "action" not in fields:
            raise ValueError("not a Main Control file (no 'action' column)")
        if "file" not in fields and "axis" in fields:
            raise ValueError("this is a page sequence, not a Main Control file: load it on its "
                             "page, or add it here as a RUN row")
        for line_no, raw in enumerate(reader, start=2):
            if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
                continue
            try:
                rows.append(check_main_row(raw, default_step=len(rows) + 1))
            except ValueError as exc:
                raise ValueError(f"line {line_no}: {exc}") from exc
    return rows
