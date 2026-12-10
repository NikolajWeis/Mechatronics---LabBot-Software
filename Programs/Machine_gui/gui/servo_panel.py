"""
servo_panel.py -- control panel for a servo (the tube opener).

One button per NAMED POSITION of the servo (positions.json, e.g. "TubeOpener Open";
the angles are edited in the page's Positions list, so a sequence and the button use
the same angle), a free angle + Set, Release (stop the pulses, servo goes limp), the
current angle and a status line. Talks to the firmware with  TUBE <deg> | TUBE OFF | TUBE ?

A servo gives no feedback: the firmware reports DONE after an estimated travel
time. Under load (a tight cap) it can take longer, so add a WAIT in sequences if
the next step needs the cap fully open.
"""

import tkinter as tk
from tkinter import ttk

from axes import KEY_HINTS, SERVOS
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

        ttk.Label(self, text=f"{d['info']}   ·   keys: {KEY_HINTS[name]}", foreground="#666").grid(
            row=0, column=0, columnspan=6, sticky="w", **pad)

        # --- one button per named position (rebuilt when the Positions list changes)
        self.enabled = False
        self.buttons = []
        self.preset_frame = ttk.Frame(self)
        self.preset_frame.grid(row=1, column=0, columnspan=6, sticky="w", **pad)
        app.positions.listeners.append(self._build_presets)
        self._build_presets()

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
        ttk.Label(self, textvariable=self.pos_var, font=("Consolas", 17, "bold"),
                  width=6, anchor="e").grid(row=2, column=4, columnspan=2, sticky="e", **pad)

        # --- status
        self.status_var = tk.StringVar(value=f"{d['min']}–{d['max']}°.  Servo is off until the "
                                             "first command.")
        self.status_lbl = ttk.Label(self, textvariable=self.status_var, foreground="#555")
        self.status_lbl.grid(row=3, column=0, columnspan=6, sticky="w", **pad)

        self.controls = [self.angle_entry, self.b_set, self.b_off]

    def _build_presets(self):
        for b in self.buttons:
            b.destroy()
        self.buttons = []
        store = self.app.positions
        for i, name in enumerate(store.names(self.name)):
            deg = store.get(self.name, name)
            prefix = self.d.get("prefix", "")
            short = name[len(prefix):] if prefix and name.startswith(prefix) else name
            b = ttk.Button(self.preset_frame, text=f"{short}  ({'–' if deg is None else f'{deg}°'})",
                           command=lambda n=name: self.go_position(n))
            b.grid(row=i // 3, column=i % 3, sticky="ew", padx=2, pady=1)
            b.configure(state="normal" if self.enabled else "disabled")
            self.buttons.append(b)
        if not self.buttons:
            b = ttk.Label(self.preset_frame, text="No named positions: add them in the Positions list.",
                          foreground="#777")
            b.grid(row=0, column=0)
            self.buttons.append(b)

    # ------------------------------------------------------------- settings
    def settings(self) -> dict:
        return {"angle": self.angle_var.get()}

    def set_enabled(self, on: bool):
        self.enabled = on
        for w in self.controls + [b for b in self.buttons if isinstance(b, ttk.Button)]:
            w.configure(state="normal" if on else "disabled")

    # ------------------------------------------------------------- commands
    def _go(self, var, label):
        deg = read_int(var, f"{label} angle", self.d["min"], self.d["max"])
        if deg is not None and self.app.send(f"{self.name} {deg}"):
            self.status(f"Moving to {deg}°…")

    def go_position(self, name):
        deg = self.app.positions.get(self.name, name)
        if deg is None:
            self.status(f"'{name}' has no angle yet (Positions list)", error=True)
        elif self.app.send(f"{self.name} {deg}"):
            self.status(f"{name}: moving to {deg}°…")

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
