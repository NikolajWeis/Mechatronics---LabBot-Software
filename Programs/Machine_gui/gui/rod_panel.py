"""
rod_panel.py -- control panel for a continuous-rotation servo that runs for a set TIME
(the gripper rod: rack and pinion on mini servo 2, J11).

Our board has no rod switch, so Extend / Retract run for the time in the panel, at the
speed in the panel, then stop. A sequence row "ROD Extend/Retract" uses the panel's values
when it runs (like HOMEPOS uses its axis panel), so changing them changes every sequence.

"Swap direction": tick it if Extend makes the rod go in. It only swaps what the GUI sends
(EXT <-> RET), so the firmware stays the same.

Firmware: ROD EXT|RET <ms> <pct>, ROD S, ROD ?  ->  ROD OK | ROD POS STOP|EXT|RET |
ROD DONE | ROD ERR <why>
"""

import tkinter as tk
from tkinter import ttk

from axes import KEY_HINTS, RODS

MAX_MS = 20000


def _int_in(var, lo, hi):
    try:
        v = int(float(var.get()))
    except ValueError:
        return None
    return v if lo <= v <= hi else None


class RodPanel(ttk.LabelFrame):
    def __init__(self, parent, app, name: str):
        d = RODS[name]
        super().__init__(parent, text=d["title"])
        self.app = app
        self.name = name
        self.d = d
        saved = app.settings.get("rods", {}).get(name, {})
        pad = {"padx": 3, "pady": 2}
        ttk.Label(self, text=f"{d['info']}   ·   keys: {KEY_HINTS[name]}", foreground="#666").grid(
            row=0, column=0, columnspan=6, sticky="w", **pad)

        self.ext_var = tk.StringVar(value=str(saved.get("ext_ms", d["ext_ms"])))
        self.ret_var = tk.StringVar(value=str(saved.get("ret_ms", d["ret_ms"])))
        self.speed_var = tk.StringVar(value=str(saved.get("speed", d["speed"])))
        self.swap_var = tk.BooleanVar(value=bool(saved.get("swap", False)))
        for v in (self.ext_var, self.ret_var, self.speed_var, self.swap_var):
            v.trace_add("write", lambda *_: app.schedule_save())

        self.b_ext = ttk.Button(self, text="⇥ Extend", command=lambda: self.run("EXT"))
        self.b_ext.grid(row=1, column=0, sticky="ew", **pad)
        self.e_ext = ttk.Entry(self, textvariable=self.ext_var, width=6)
        self.e_ext.grid(row=1, column=1, sticky="w", **pad)
        ttk.Label(self, text="ms").grid(row=1, column=2, sticky="w")
        self.b_ret = ttk.Button(self, text="⇤ Retract", command=lambda: self.run("RET"))
        self.b_ret.grid(row=2, column=0, sticky="ew", **pad)
        self.e_ret = ttk.Entry(self, textvariable=self.ret_var, width=6)
        self.e_ret.grid(row=2, column=1, sticky="w", **pad)
        ttk.Label(self, text="ms").grid(row=2, column=2, sticky="w")

        ttk.Label(self, text="Speed").grid(row=1, column=3, sticky="e", **pad)
        sf = ttk.Frame(self)
        sf.grid(row=1, column=4, sticky="w", **pad)
        self.e_speed = ttk.Entry(sf, textvariable=self.speed_var, width=4)
        self.e_speed.pack(side="left")
        ttk.Label(sf, text="%").pack(side="left")
        self.c_swap = ttk.Checkbutton(self, text="Swap direction", variable=self.swap_var)
        self.c_swap.grid(row=2, column=3, columnspan=2, sticky="w", **pad)
        self.b_stop = ttk.Button(self, text="■ Stop", command=lambda: self.app.send(f"{name} S"))
        self.b_stop.grid(row=1, column=5, rowspan=2, sticky="ns", **pad)

        self.state_var = tk.StringVar(value="–")
        ttk.Label(self, textvariable=self.state_var, font=("Consolas", 13, "bold")).grid(
            row=3, column=0, sticky="w", **pad)
        self.status_var = tk.StringVar(value=f"Timed: no rod switch. Max {MAX_MS} ms.")
        self.status_lbl = ttk.Label(self, textvariable=self.status_var, foreground="#555",
                                    wraplength=380)
        self.status_lbl.grid(row=3, column=1, columnspan=5, sticky="w", **pad)
        self.controls = [self.b_ext, self.b_ret, self.e_ext, self.e_ret, self.e_speed,
                         self.c_swap, self.b_stop]

    # ------------------------------------------------------------- settings
    def settings(self) -> dict:
        return {"ext_ms": self.ext_var.get(), "ret_ms": self.ret_var.get(),
                "speed": self.speed_var.get(), "swap": self.swap_var.get()}

    def set_enabled(self, on: bool):
        for w in self.controls:
            w.configure(state="normal" if on else "disabled")

    # ------------------------------------------------------------- commands
    def run_values(self, which, quiet=False):
        """'EXT' / 'RET' -> (firmware direction, ms, pct), or None if a value is invalid."""
        ms = _int_in(self.ext_var if which == "EXT" else self.ret_var, 1, MAX_MS)
        pct = _int_in(self.speed_var, 1, 100)
        if ms is None or pct is None:
            if not quiet:
                self.status(f"Time must be 1-{MAX_MS} ms and speed 1-100 %", error=True)
            return None
        fw = which
        if self.swap_var.get():
            fw = "RET" if which == "EXT" else "EXT"
        return fw, ms, pct

    def run(self, which):
        vals = self.run_values(which)
        if vals and self.app.send(f"{self.name} {vals[0]} {vals[1]} {vals[2]}"):
            self.status(f"{'Extending' if which == 'EXT' else 'Retracting'} for {vals[1]} ms "
                        f"at {vals[2]} %…")

    # ------------------------------------------------------------- replies
    def status(self, text, error=False):
        self.status_var.set(text)
        self.status_lbl.configure(foreground="#c9302c" if error else "#555")

    def handle(self, words):
        """words = the reply after "ROD", e.g. ['POS', 'EXT']."""
        kind = words[0] if words else ""
        if kind == "POS" and len(words) > 1:
            fw = words[1]
            if self.swap_var.get() and fw in ("EXT", "RET"):
                fw = "RET" if fw == "EXT" else "EXT"
            self.state_var.set({"EXT": "⇥ extending", "RET": "⇤ retracting"}.get(fw, "stopped"))
        elif kind == "DONE":
            self.status("Done (time is up)")
        elif kind == "ERR":
            self.status(" ".join(words), error=True)
