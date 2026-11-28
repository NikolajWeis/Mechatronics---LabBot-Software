"""
servo_panel.py -- control panel for a servo (the tube opener).

Preset buttons (Open / Close / Load-unload, angles editable and remembered),
a free angle + Set, Release (stop the pulses, servo goes limp), the current
angle and a status line. Talks to the firmware with  TUBE <deg> | TUBE OFF | TUBE ?

A servo gives no feedback: the firmware reports DONE after an estimated travel
time. Under load (a tight cap) it can take longer, so add a WAIT in sequences if
the next step needs the cap fully open.
"""

import tkinter as tk
from tkinter import ttk

from axes import SERVOS
from axis_panel import read_int


class ServoPanel(ttk.LabelFrame):
    def __init__(self, parent, app, name: str):
        d = SERVOS[name]
        super().__init__(parent, text=d["title"])
        self.app = app
        self.name = name
        self.d = d
        saved = app.settings.get("servos", {}).get(name, {})
        pad = {"padx": 3, "pady": 2}

        ttk.Label(self, text=d["info"], foreground="#666").grid(
            row=0, column=0, columnspan=6, sticky="w", **pad)

        # --- presets: [button] [angle]°  x3
        self.preset_vars = {}
        self.buttons = []
        self.entries = []
        for col, (key, text, default) in enumerate(d["presets"]):
            var = tk.StringVar(value=str(saved.get(key, default)))
            var.trace_add("write", lambda *_: app.schedule_save())
            self.preset_vars[key] = var
            b = ttk.Button(self, text=text, command=lambda k=key: self.go_preset(k))
            b.grid(row=1, column=col * 2, sticky="ew", **pad)
            f = ttk.Frame(self)
            f.grid(row=1, column=col * 2 + 1, sticky="w", **pad)
            e = ttk.Entry(f, textvariable=var, width=4)
            e.pack(side="left")
            ttk.Label(f, text="°").pack(side="left")
            self.buttons.append(b)
            self.entries.append(e)

        # --- free angle, release, current angle
        ttk.Label(self, text="Angle:").grid(row=2, column=0, sticky="e", **pad)
        self.angle_var = tk.StringVar(value=str(saved.get("angle", 60)))
        self.angle_var.trace_add("write", lambda *_: app.schedule_save())
        self.angle_entry = ttk.Entry(self, textvariable=self.angle_var, width=5)
        self.angle_entry.grid(row=2, column=1, sticky="w", **pad)
        self.angle_entry.bind("<Return>", lambda e: self.set_angle())
        self.b_set = ttk.Button(self, text="Set", command=self.set_angle)
        self.b_set.grid(row=2, column=2, sticky="ew", **pad)
        self.b_off = ttk.Button(self, text="Release (off)", command=self.release)
        self.b_off.grid(row=2, column=3, sticky="ew", **pad)
        self.pos_var = tk.StringVar(value="–")
        ttk.Label(self, textvariable=self.pos_var, font=("Consolas", 16, "bold"),
                  width=6, anchor="e").grid(row=2, column=4, columnspan=2, sticky="e", **pad)

        # --- status
        self.status_var = tk.StringVar(value=f"{d['min']}–{d['max']}°.  Servo is off until the "
                                             "first command.")
        self.status_lbl = ttk.Label(self, textvariable=self.status_var, foreground="#555")
        self.status_lbl.grid(row=3, column=0, columnspan=6, sticky="w", **pad)

        self.controls = self.buttons + self.entries + [self.angle_entry, self.b_set, self.b_off]

    # ------------------------------------------------------------- settings
    def settings(self) -> dict:
        s = {k: v.get() for k, v in self.preset_vars.items()}
        s["angle"] = self.angle_var.get()
        return s

    def set_enabled(self, on: bool):
        for w in self.controls:
            w.configure(state="normal" if on else "disabled")

    # ------------------------------------------------------------- commands
    def _go(self, var, label):
        deg = read_int(var, f"{label} angle", self.d["min"], self.d["max"])
        if deg is not None and self.app.send(f"{self.name} {deg}"):
            self.status(f"Moving to {deg}°…")

    def go_preset(self, key):
        text = next(t for k, t, _ in self.d["presets"] if k == key)
        self._go(self.preset_vars[key], text)

    def set_angle(self):
        self._go(self.angle_var, "Servo")

    def release(self):
        self.app.send(f"{self.name} OFF")

    # ------------------------------------------------------------- replies
    def status(self, text, error=False):
        self.status_var.set(text)
        self.status_lbl.configure(foreground="#c9302c" if error else "#555")

    def handle(self, words):
        """words = the reply after "TUBE", e.g. ['POS', '120']."""
        kind = words[0] if words else ""
        if kind == "POS" and len(words) > 1:
            off = words[1] == "OFF"
            self.pos_var.set("off" if off else f"{words[1]}°")
            if off:
                self.status("Off: no pulses, the servo is limp")
        elif kind == "DONE":
            self.status(f"At {self.pos_var.get()}  (estimated, a servo gives no feedback)")
        elif kind == "ERR":
            self.status(" ".join(words), error=True)
