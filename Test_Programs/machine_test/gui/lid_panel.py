"""
lid_panel.py -- the centrifuge lid: Open / Close / Stop, like the previous group's
Centrifuge.cpp.

Open  = press the centrifuge's own Open button (150 ms, unlocks the lid), then run the lid
        motor until the lid's "open" switch (or the timeout).
Close = run the lid motor until the "closed" switch (or the timeout).
The two dots show the lid switches (J17). Which motor direction opens the lid has not been
checked on our board: tick "Swap direction" if Open drives the lid shut.

Max time (s): the motor stops with an error if the switch isn't reached in that time
(a safety net, e.g. a broken switch wire). A slower lid needs a longer max time; after
every move the status shows how long it took, so set it a few seconds above that.
A sequence row "LID Open/Close" uses this panel's max time when it runs.
Firmware: LID OPEN|CLOSE <ms>, LID S, LID INV 0|1, LID ?  ->  LID OK | LID POS ... |
LID SW <open> <closed> | LID DONE | LID ERR <why>

Lock (2026-12-05): Open and Close are refused while the gantry is inside the centrifuge's
DANGER ZONE (two taught corners, axes.py DANGER_ZONES) or X / Y aren't homed. The last line
shows which rotor hole is at the loading window (remembered by the GUI after Index / Go to
position N; unknown after a restart, a STOP during a turn or a disconnect).
"""

import time
import tkinter as tk
from tkinter import messagebox, ttk

from axes import ARCS, KEY_HINTS, LIDS
from positions import lid_move_refused

MAX_MS = 60000          # firmware LID_TIMEOUT_MAX


def _dot(canvas, color):
    canvas.delete("all")
    canvas.create_oval(2, 2, 14, 14, fill=color, outline="")


class LidPanel(ttk.LabelFrame):
    def __init__(self, parent, app, name: str):
        d = LIDS[name]
        super().__init__(parent, text=d["title"])
        self.app = app
        self.name = name
        saved = app.settings.get("lids", {}).get(name, {})
        pad = {"padx": 3, "pady": 2}
        ttk.Label(self, text=f"{d['info']}   ·   keys: {KEY_HINTS[name]}", foreground="#666",
                  wraplength=440).grid(
            row=0, column=0, columnspan=6, sticky="w", **pad)

        self.b_open = ttk.Button(self, text="▲ Open lid", command=lambda: self.run("OPEN"))
        self.b_open.grid(row=1, column=0, sticky="ew", **pad)
        self.b_close = ttk.Button(self, text="▼ Close lid", command=lambda: self.run("CLOSE"))
        self.b_close.grid(row=1, column=1, sticky="ew", **pad)
        self.b_stop = ttk.Button(self, text="■ Stop", command=lambda: app.send(f"{name} S"))
        self.b_stop.grid(row=1, column=2, sticky="ew", **pad)

        # max time in SECONDS in the panel (settings: timeout_s; older files had timeout_ms)
        if "timeout_s" in saved:
            t = saved["timeout_s"]
        else:
            try:
                t = f"{float(saved.get('timeout_ms', d['timeout_ms'])) / 1000:g}"
            except ValueError:
                t = f"{d['timeout_ms'] / 1000:g}"
        self.timeout_var = tk.StringVar(value=str(t))
        self.t_start = None                    # when the last Open / Close was sent
        self.swap_var = tk.BooleanVar(value=bool(saved.get("swap", False)))
        self.timeout_var.trace_add("write", lambda *_: app.schedule_save())
        self.swap_var.trace_add("write", lambda *_: (app.schedule_save(), self.send_settings()))
        tf = ttk.Frame(self)
        tf.grid(row=2, column=0, columnspan=2, sticky="w", **pad)
        ttk.Label(tf, text="Max time").pack(side="left")
        self.e_timeout = ttk.Entry(tf, textvariable=self.timeout_var, width=5)
        self.e_timeout.pack(side="left", padx=2)
        ttk.Label(tf, text=f"s  (1–{MAX_MS // 1000})").pack(side="left")
        self.c_swap = ttk.Checkbutton(self, text="Swap direction", variable=self.swap_var)
        self.c_swap.grid(row=2, column=2, sticky="w", **pad)

        sf = ttk.Frame(self)
        sf.grid(row=3, column=0, columnspan=3, sticky="w", **pad)
        self.dots = {}
        for key, text in (("open", "Open switch"), ("closed", "Closed switch")):
            c = tk.Canvas(sf, width=16, height=16, highlightthickness=0)
            c.pack(side="left")
            ttk.Label(sf, text=text).pack(side="left", padx=(0, 12))
            _dot(c, "#bbbbbb")
            self.dots[key] = c
        self.state_var = tk.StringVar(value="–")
        ttk.Label(sf, textvariable=self.state_var, font=("Consolas", 12, "bold")).pack(side="left")

        self.status_var = tk.StringVar(value="Direction not verified yet: try Close first with "
                                             "a hand on Stop.")
        self.status_lbl = ttk.Label(self, textvariable=self.status_var, foreground="#555",
                                    wraplength=440)
        self.status_lbl.grid(row=4, column=0, columnspan=6, sticky="w", **pad)
        self.rotor_var = tk.StringVar(value="")          # which hole is at the loading window
        ttk.Label(self, textvariable=self.rotor_var, foreground="#2a6099").grid(
            row=5, column=0, columnspan=6, sticky="w", **pad)
        store = getattr(app, "positions", None)
        if store is not None:
            store.rotor_listeners.append(self.show_rotor)
        self.show_rotor()
        self.controls = [self.b_open, self.b_close, self.b_stop, self.e_timeout, self.c_swap]

    # ------------------------------------------------------------- settings
    def settings(self) -> dict:
        return {"timeout_s": self.timeout_var.get(), "swap": self.swap_var.get()}

    def send_settings(self):
        """Direction swap -> firmware (also on every connect)."""
        if self.app.connected():
            self.app.send(f"{self.name} INV {1 if self.swap_var.get() else 0}")
            self.app.send(f"{self.name} ?")

    def set_enabled(self, on: bool):
        for w in self.controls:
            w.configure(state="normal" if on else "disabled")

    # ------------------------------------------------------------- commands
    def timeout_ms(self, quiet=False):
        """The panel's max time in ms (what the firmware gets), or None if invalid."""
        try:
            v = int(round(float(self.timeout_var.get().replace(",", ".")) * 1000))
        except ValueError:
            v = 0
        if not 1000 <= v <= MAX_MS:
            if not quiet:
                self.status(f"Max time must be 1-{MAX_MS // 1000} s", error=True)
            return None
        return v

    def started(self):
        """An Open / Close was sent (from the panel, a key or a sequence row)."""
        self.t_start = time.time()

    def show_rotor(self):
        store = getattr(self.app, "positions", None)
        parts = []
        for arc in ARCS:
            hole = store.rotor.get(arc) if store is not None else None
            parts.append(f"{arc}: hole {hole} at the window" if hole else
                         f"{arc}: position unknown (run the Index block)")
        self.rotor_var.set("  ·  ".join(parts))

    def run(self, which):
        why = lid_move_refused(self.app, self.name)
        if why:                                  # the lid could hit the toolhead
            self.status(f"Not moved: {why}", error=True)
            messagebox.showwarning("Centrifuge lid", f"The lid was not moved:\n\n{why}.")
            return
        ms = self.timeout_ms()
        if ms and self.app.send(f"{self.name} {which} {ms}"):
            self.started()
            self.status(("Unlocking, then opening" if which == "OPEN" else "Closing")
                        + f"… (stops at the switch, or after {ms / 1000:g} s)")

    # ------------------------------------------------------------- replies
    def status(self, text, error=False):
        self.status_var.set(text)
        self.status_lbl.configure(foreground="#c9302c" if error else "#555")

    def handle(self, words):
        """words = the reply after "LID", e.g. ['SW', '1', '0']."""
        kind = words[0] if words else ""
        if kind == "SW" and len(words) > 2:
            for key, v in (("open", words[1]), ("closed", words[2])):
                _dot(self.dots[key], {"1": "#2e8b57", "0": "#bbbbbb"}.get(v, "#e69500"))
        elif kind == "POS" and len(words) > 1:
            self.state_var.set({"OPEN": "open", "CLOSED": "closed", "MOVING": "moving…",
                                "MID": "in between", "?": "unknown"}.get(words[1], words[1]))
        elif kind == "DONE":
            took = f" after {time.time() - self.t_start:.1f} s" if self.t_start else ""
            self.status(f"Done: switch reached{took}")
            self.t_start = None
        elif kind == "ERR":
            msg = " ".join(words)
            if "timeout" in msg:
                msg += (f" in {self.timeout_var.get()} s. If the lid was still moving, raise "
                        "Max time; if it stood still, check the motor / switch.")
            self.status(msg, error=True)
            self.t_start = None
