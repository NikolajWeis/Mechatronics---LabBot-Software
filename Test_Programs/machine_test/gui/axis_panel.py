"""
axis_panel.py -- one control panel per axis (generalised from the MotorPanel in
Test_Programs/stepper_test/gui/stepper_gui.py).

Run / stop / step, speed, homing (speed + direction), invert direction,
"stop at switch", position + zero, endstop indicator(s) and a status line.
Direction, homing direction, "stop at switch" and the speeds are saved in
settings.json by the main window.
"""

import tkinter as tk
from tkinter import messagebox, ttk

from axes import AXES, HOMING_SPEED_PRESETS, KEY_HINTS, MAX_SPEED, SPEED_PRESETS


def read_int(var: tk.StringVar, name: str, minimum: int, maximum: int):
    """Return the entry value as an int, or None (with a warning) if invalid."""
    try:
        value = int(float(var.get()))
    except ValueError:
        messagebox.showwarning("Invalid input", f"{name} must be a number.")
        return None
    if not minimum <= value <= maximum:
        messagebox.showwarning("Invalid input", f"{name} must be between {minimum} and {maximum}.")
        return None
    return value


class AxisPanel(ttk.LabelFrame):
    def __init__(self, parent, app, name: str):
        d = AXES[name]
        super().__init__(parent, text=d["title"])
        self.app = app
        self.name = name
        self.d = d
        s = app.axis_settings(name)
        pad = {"padx": 3, "pady": 2}

        ttk.Label(self, text=f"{d['info']}   ·   keys: {KEY_HINTS[name]}",
                  foreground="#666").grid(row=0, column=0, columnspan=6, sticky="w", **pad)

        # --- row 1: run / stop / position
        self.b_back = ttk.Button(self, text=f"◀ {d['back']}", width=11, command=lambda: self.run("B"))
        self.b_back.grid(row=1, column=0, sticky="ew", **pad)
        self.b_stop = tk.Button(self, text="STOP", command=self.stop, bg="#d9534f", fg="white",
                                font=("Segoe UI", 9, "bold"), activebackground="#c9302c")
        self.b_stop.grid(row=1, column=1, sticky="ew", **pad)
        self.b_fwd = ttk.Button(self, text=f"{d['fwd']} ▶", width=11, command=lambda: self.run("F"))
        self.b_fwd.grid(row=1, column=2, sticky="ew", **pad)
        self.pos_var = tk.StringVar(value="0")
        ttk.Label(self, textvariable=self.pos_var, font=("Consolas", 16, "bold"),
                  width=9, anchor="e").grid(row=1, column=3, columnspan=2, sticky="e", **pad)
        self.b_zero = ttk.Button(self, text="Zero", width=6, command=self.zero)
        self.b_zero.grid(row=1, column=5, sticky="ew", **pad)

        # --- row 2: speed / homing
        ttk.Label(self, text="Speed:").grid(row=2, column=0, sticky="e", **pad)
        self.speed_var = tk.StringVar(value=s["speed"])
        self.speed_box = ttk.Combobox(self, textvariable=self.speed_var, width=7, values=SPEED_PRESETS)
        self.speed_box.grid(row=2, column=1, sticky="w", **pad)
        ttk.Label(self, text="Home speed:").grid(row=2, column=2, sticky="e", **pad)
        self.home_speed_var = tk.StringVar(value=s["home_speed"])
        self.home_box = ttk.Combobox(self, textvariable=self.home_speed_var, width=6,
                                     values=HOMING_SPEED_PRESETS)
        self.home_box.grid(row=2, column=3, sticky="w", **pad)
        self.b_home = ttk.Button(self, text="⌂ Home", command=self.home)
        self.b_home.grid(row=2, column=4, columnspan=2, sticky="ew", **pad)
        for box in (self.speed_box, self.home_box):
            box.bind("<<ComboboxSelected>>", lambda e: self.on_speed_changed())
            box.bind("<Return>", lambda e: self.on_speed_changed())
            app.bind_jog_keys(box)

        # --- row 3: steps
        ttk.Label(self, text="Steps:").grid(row=3, column=0, sticky="e", **pad)
        self.steps_var = tk.StringVar(value=s["steps"])
        self.steps_entry = ttk.Entry(self, textvariable=self.steps_var, width=9)
        self.steps_entry.grid(row=3, column=1, sticky="w", **pad)
        self.b_sback = ttk.Button(self, text="◀ Step", command=lambda: self.step(-1))
        self.b_sback.grid(row=3, column=2, sticky="ew", **pad)
        self.b_sfwd = ttk.Button(self, text="Step ▶", command=lambda: self.step(+1))
        self.b_sfwd.grid(row=3, column=3, sticky="ew", **pad)
        sw = ttk.Frame(self)
        sw.grid(row=3, column=4, columnspan=2, sticky="e", **pad)
        self.dots = []
        for label in d["switches"]:
            c = tk.Canvas(sw, width=14, height=14, highlightthickness=0)
            c.pack(side="left", padx=(4, 1))
            ttk.Label(sw, text=label).pack(side="left")
            self.dots.append(c)
        self.set_switches(["?"] * len(self.dots))

        # --- row 4: direction settings
        opts = ttk.Frame(self)
        opts.grid(row=4, column=0, columnspan=6, sticky="w", **pad)
        self.invert_var = tk.BooleanVar(value=s["invert"])
        self.c_inv = ttk.Checkbutton(opts, text="Invert direction", variable=self.invert_var,
                                     command=self.on_invert)
        self.c_inv.pack(side="left")
        ttk.Label(opts, text="   Home toward:").pack(side="left")
        self.home_dir_var = tk.IntVar(value=s["home_dir"])
        self.r_hb = ttk.Radiobutton(opts, text=d["back"], value=-1, variable=self.home_dir_var,
                                    command=self.on_home_dir)
        self.r_hb.pack(side="left")
        self.r_hf = ttk.Radiobutton(opts, text=d["fwd"], value=1, variable=self.home_dir_var,
                                    command=self.on_home_dir)
        self.r_hf.pack(side="left")
        self.limit_var = tk.BooleanVar(value=s.get("limit", d["limit"]))
        self.c_lim = ttk.Checkbutton(opts, text="Stop at switch", variable=self.limit_var,
                                     command=self.on_limit)
        self.c_lim.pack(side="left", padx=(8, 0))

        # --- row 5: status
        self.status_var = tk.StringVar(value="")
        self.status_lbl = ttk.Label(self, textvariable=self.status_var, foreground="#555")
        self.status_lbl.grid(row=5, column=0, columnspan=6, sticky="w", **pad)

        # Save automatically whenever a value is typed or picked (no Enter needed)
        for var in (self.speed_var, self.home_speed_var, self.steps_var):
            var.trace_add("write", lambda *_: app.schedule_save())

        self.controls = [self.b_back, self.b_stop, self.b_fwd, self.b_zero, self.speed_box,
                         self.home_box, self.b_home, self.steps_entry, self.b_sback, self.b_sfwd,
                         self.c_inv, self.r_hb, self.r_hf, self.c_lim]

    # ------------------------------------------------------------- settings
    def settings(self) -> dict:
        return dict(speed=self.speed_var.get(), home_speed=self.home_speed_var.get(),
                    steps=self.steps_var.get(), invert=self.invert_var.get(),
                    home_dir=self.home_dir_var.get(), limit=self.limit_var.get())

    def send_settings(self):
        """Bring the firmware in line with the GUI (after connecting)."""
        self.app.send(f"{self.name} INV {1 if self.invert_var.get() else 0}")
        self.app.send(f"{self.name} HD {self.home_dir_var.get()}")
        self.app.send(f"{self.name} LIM {1 if self.limit_var.get() else 0}")
        self.apply_speed(quiet=True)

    def set_enabled(self, on: bool):
        for w in self.controls:
            w.configure(state="normal" if on else "disabled")

    # ------------------------------------------------------------- commands
    def apply_speed(self, quiet=False) -> bool:
        if quiet:
            try:
                sps = int(float(self.speed_var.get()))
            except ValueError:
                return False
            if not 1 <= sps <= MAX_SPEED:
                return False
        else:
            sps = read_int(self.speed_var, f"{self.name} speed", 1, MAX_SPEED)
            if sps is None:
                return False
        return self.app.send(f"{self.name} V {sps}")

    def on_speed_changed(self):
        self.apply_speed()
        read_int(self.home_speed_var, f"{self.name} homing speed", 1, MAX_SPEED)
        self.app.save_settings()
        self.app.root.focus_set()

    def run(self, direction):
        if self.apply_speed():
            self.app.send(f"{self.name} {direction}")

    def stop(self):
        self.app.send(f"{self.name} S")

    def step(self, sign):
        n = read_int(self.steps_var, f"{self.name} steps", 1, 10_000_000)
        if n is not None and self.apply_speed():
            self.app.send(f"{self.name} M {sign * n}")
            self.app.save_settings()

    def home(self):
        hs = read_int(self.home_speed_var, f"{self.name} homing speed", 1, MAX_SPEED)
        if hs is not None:
            self.status("Homing…")
            self.app.send(f"{self.name} H {hs}")

    def zero(self):
        self.app.send(f"{self.name} Z")

    def on_invert(self):
        self.app.send(f"{self.name} INV {1 if self.invert_var.get() else 0}")
        self.app.save_settings()

    def on_home_dir(self):
        self.app.send(f"{self.name} HD {self.home_dir_var.get()}")
        self.app.save_settings()

    def on_limit(self):
        self.app.send(f"{self.name} LIM {1 if self.limit_var.get() else 0}")
        self.app.save_settings()

    # ------------------------------------------------------------- replies
    def status(self, text, error=False):
        self.status_var.set(text)
        self.status_lbl.configure(foreground="#c9302c" if error else "#555")

    def set_switches(self, states):
        for c, s in zip(self.dots, states):
            c.delete("all")
            color = {"1": "#d9534f", "0": "#2e8b57"}.get(s, "#bbbbbb")
            c.create_oval(2, 2, 13, 13, fill=color, outline="")

    def handle(self, words):
        """words = the reply after the axis name, e.g. ['POS', '120']."""
        kind = words[0] if words else ""
        if kind == "POS" and len(words) > 1:
            self.pos_var.set(words[1])
        elif kind == "SWITCH":
            self.set_switches(words[1:])
        elif kind == "HOMED":
            self.status("Homed ✔  (position = 0)")
        elif kind == "ERR":
            self.status(" ".join(words), error=True)
        elif kind == "DONE":
            if self.status_var.get().startswith("Homing"):
                self.status("Homing stopped (not homed)", error=True)
