"""
axis_panel.py -- one control panel per axis (generalised from the MotorPanel in
Programs/test_scripts/stepper_test/gui/stepper_gui.py).

Run / stop / step, speed, homing (speed + direction), invert direction,
"stop at switch", position + zero, endstop indicator(s) and a status line.
Direction, homing direction, "stop at switch" and the speeds are saved in
settings.json by the main window.
"""

import tkinter as tk
from tkinter import messagebox, ttk

import units
from axes import (AXES, HOMING_SPEED_PRESETS, HOMING_SPEED_PRESETS_MM, KEY_HINTS, MAX_SPEED,
                  SPEED_PRESETS, SPEED_PRESETS_MM)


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


def read_num(axis, var: tk.StringVar, name: str, minimum, maximum, quiet=False):
    """Like read_int, in the axis' unit (a float for mm axes). None if invalid."""
    value = units.number(axis, var.get())
    if value is None or not minimum - 1e-9 <= value <= maximum + 1e-9:
        if not quiet:
            messagebox.showwarning(
                "Invalid input", f"{name} must be a number between {units.fmt(axis, minimum)} "
                                 f"and {units.fmt(axis, maximum)} ({units.unit(axis)}).")
        return None
    return value


class AxisPanel(ttk.LabelFrame):
    def __init__(self, parent, app, name: str):
        d = AXES[name]
        super().__init__(parent, text=d["title"])
        self.app = app
        self.name = name
        self.d = d
        self.mm = units.is_mm(name)          # gantry axes: mm and mm/s (firmware: steps)
        self.pos_steps = 0                   # last reported position, in steps
        self.homed = None                    # homed since the Teensy started? None = unknown
        lo, hi = units.speed_limits(name)
        speed_presets = ([p for p in SPEED_PRESETS_MM if float(p) <= hi] if self.mm
                         else SPEED_PRESETS)
        home_presets = ([p for p in HOMING_SPEED_PRESETS_MM if float(p) <= hi] if self.mm
                        else HOMING_SPEED_PRESETS)
        s = app.axis_settings(name)
        pad = {"padx": 3, "pady": 2}

        ttk.Label(self, text=f"{d['info']}   ·   keys: {KEY_HINTS[name]}",
                  foreground="#666").grid(row=0, column=0, columnspan=6, sticky="w", **pad)

        # --- row 1: run / stop / position
        self.b_back = ttk.Button(self, text=f"◀ {d['back']}", width=11, command=lambda: self.run("B"))
        self.b_back.grid(row=1, column=0, sticky="ew", **pad)
        self.b_stop = tk.Button(self, text="STOP", command=self.stop, bg="#d9534f", fg="white",
                                font=("Segoe UI", 10, "bold"), activebackground="#c9302c")
        self.b_stop.grid(row=1, column=1, sticky="ew", **pad)
        self.b_fwd = ttk.Button(self, text=f"{d['fwd']} ▶", width=11, command=lambda: self.run("F"))
        self.b_fwd.grid(row=1, column=2, sticky="ew", **pad)
        self.pos_var = tk.StringVar(value="0")
        ttk.Label(self, textvariable=self.pos_var, font=("Consolas", 17, "bold"),
                  width=9, anchor="e").grid(row=1, column=3, columnspan=2, sticky="e", **pad)
        self.b_zero = ttk.Button(self, text="Zero", width=6, command=self.zero)
        self.b_zero.grid(row=1, column=5, sticky="ew", **pad)

        # --- row 2: speed / homing (mm/s on the gantry axes, steps/s otherwise)
        su = " mm/s" if self.mm else ""
        ttk.Label(self, text=f"Speed{su}:").grid(row=2, column=0, sticky="e", **pad)
        self.speed_var = tk.StringVar(value=s["speed"])
        self.speed_box = ttk.Combobox(self, textvariable=self.speed_var, width=7, values=speed_presets)
        self.speed_box.grid(row=2, column=1, sticky="w", **pad)
        ttk.Label(self, text=f"Home{su}:" if self.mm else "Home speed:").grid(
            row=2, column=2, sticky="e", **pad)
        self.home_speed_var = tk.StringVar(value=s["home_speed"])
        self.home_box = ttk.Combobox(self, textvariable=self.home_speed_var, width=6,
                                     values=home_presets)
        self.home_box.grid(row=2, column=3, sticky="w", **pad)
        self.b_home = ttk.Button(self, text="⌂ Home", command=self.home)
        self.b_home.grid(row=2, column=4, columnspan=2, sticky="ew", **pad)
        for box in (self.speed_box, self.home_box):
            box.bind("<<ComboboxSelected>>", lambda e: self.on_speed_changed())
            box.bind("<Return>", lambda e: self.on_speed_changed())
            app.bind_jog_keys(box)

        # --- row 3 (only axes with home_pos): Home + position = home, then move N steps
        self.has_home_pos = bool(d.get("home_pos"))
        # a position name (tube shaker): the extra move is to that position, at the Home speed
        self.home_pos_name = d["home_pos"] if isinstance(d.get("home_pos"), str) else None
        r = 3
        hp_controls = []
        if self.home_pos_name:
            hp = ttk.Frame(self)
            hp.grid(row=r, column=0, columnspan=6, sticky="w", **pad)
            self.hp_text = tk.StringVar()
            ttk.Label(hp, textvariable=self.hp_text).pack(side="left")
            self.b_home_pos = ttk.Button(hp, text="⌂ Home + position", command=self.home_pos)
            self.b_home_pos.pack(side="left", padx=(6, 0))
            hp_controls = [self.b_home_pos]
            app.positions.listeners.append(self._show_home_pos)
            self._show_home_pos()
            r += 1
        elif self.has_home_pos:
            hp = ttk.Frame(self)
            hp.grid(row=r, column=0, columnspan=6, sticky="w", **pad)
            ttk.Label(hp, text="After home:  steps").pack(side="left")
            self.pos_steps_var = tk.StringVar(value=s["pos_steps"])
            e1 = ttk.Entry(hp, textvariable=self.pos_steps_var, width=7)
            e1.pack(side="left", padx=(3, 1))
            ttk.Label(hp, text="(+ fwd / − back)   speed").pack(side="left")
            self.pos_speed_var = tk.StringVar(value=s["pos_speed"])
            e2 = ttk.Combobox(hp, textvariable=self.pos_speed_var, width=6, values=HOMING_SPEED_PRESETS)
            e2.pack(side="left", padx=3)
            self.b_home_pos = ttk.Button(hp, text="⌂ Home + position", command=self.home_pos)
            self.b_home_pos.pack(side="left", padx=(6, 0))
            for var in (self.pos_steps_var, self.pos_speed_var):
                var.trace_add("write", lambda *_: app.schedule_save())
            hp_controls = [e1, e2, self.b_home_pos]
            r += 1

        # --- steps (mm on the gantry axes)
        ttk.Label(self, text="Step mm:" if self.mm else "Steps:").grid(row=r, column=0, sticky="e", **pad)
        self.steps_var = tk.StringVar(value=s["steps"])
        self.steps_entry = ttk.Entry(self, textvariable=self.steps_var, width=9)
        self.steps_entry.grid(row=r, column=1, sticky="w", **pad)
        self.b_sback = ttk.Button(self, text="◀ Step", command=lambda: self.step(-1))
        self.b_sback.grid(row=r, column=2, sticky="ew", **pad)
        self.b_sfwd = ttk.Button(self, text="Step ▶", command=lambda: self.step(+1))
        self.b_sfwd.grid(row=r, column=3, sticky="ew", **pad)
        sw = ttk.Frame(self)
        sw.grid(row=r, column=4, columnspan=2, sticky="e", **pad)
        self.dots = []
        for label in d["switches"]:
            c = tk.Canvas(sw, width=14, height=14, highlightthickness=0)
            c.pack(side="left", padx=(4, 1))
            ttk.Label(sw, text=label).pack(side="left")
            self.dots.append(c)
        self.set_switches(["?"] * len(self.dots))

        # --- direction settings
        opts = ttk.Frame(self)
        opts.grid(row=r + 1, column=0, columnspan=6, sticky="w", **pad)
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

        # --- max travel (linear axes): the firmware refuses / stops moves further than this
        # from home, once the axis is homed (before that the position isn't trusted)
        self.has_max = bool(d["limit"])
        self.max_var = tk.StringVar(value=s.get("max", ""))
        max_controls = []
        if self.has_max:
            mf = ttk.Frame(self)
            mf.grid(row=r + 2, column=0, columnspan=6, sticky="w", **pad)
            ttk.Label(mf, text=f"Max travel from home ({'mm' if self.mm else 'steps'}):").pack(side="left")
            self.max_entry = ttk.Entry(mf, textvariable=self.max_var, width=8)
            self.max_entry.pack(side="left", padx=3)
            ttk.Label(mf, text="Enter · empty = no limit · active after homing",
                      foreground="#666").pack(side="left")
            self.max_entry.bind("<Return>", lambda e: self.on_max())
            self.max_entry.bind("<FocusOut>", lambda e: self.on_max(quiet=True))
            self.max_var.trace_add("write", lambda *_: app.schedule_save())
            max_controls = [self.max_entry]

        # --- status
        self.status_var = tk.StringVar(value="")
        self.status_lbl = ttk.Label(self, textvariable=self.status_var, foreground="#555")
        self.status_lbl.grid(row=r + 3, column=0, columnspan=6, sticky="w", **pad)

        # Save automatically whenever a value is typed or picked (no Enter needed)
        for var in (self.speed_var, self.home_speed_var, self.steps_var):
            var.trace_add("write", lambda *_: app.schedule_save())

        self.controls = [self.b_back, self.b_stop, self.b_fwd, self.b_zero, self.speed_box,
                         self.home_box, self.b_home, self.steps_entry, self.b_sback, self.b_sfwd,
                         self.c_inv, self.r_hb, self.r_hf, self.c_lim] + hp_controls + max_controls

    # ------------------------------------------------------------- settings
    def settings(self) -> dict:
        s = dict(speed=self.speed_var.get(), home_speed=self.home_speed_var.get(),
                 steps=self.steps_var.get(), invert=self.invert_var.get(),
                 home_dir=self.home_dir_var.get(), limit=self.limit_var.get(),
                 max=self.max_var.get().strip())
        if self.mm:
            s["unit"] = "mm"             # speed / home_speed / steps are mm(/s), not steps
        if self.has_home_pos and not self.home_pos_name:
            s.update(pos_steps=self.pos_steps_var.get(), pos_speed=self.pos_speed_var.get())
        return s

    def _home_pos_target(self):
        return self.app.positions.get(self.name, self.home_pos_name)

    def _show_home_pos(self):
        v = self._home_pos_target()
        self.hp_text.set(f"After home: to “{self.home_pos_name}” "
                         f"({'not set' if v is None else v} steps), at the Home speed")

    def home_pos_values(self, quiet=False):
        """(home speed, extra steps, extra speed) from this panel, or None if invalid.
        Used by the button AND by HOMEPOS rows in sequences (they follow this panel)."""
        def get(var, name, lo, hi):
            if not quiet:
                return read_int(var, f"{self.name} {name}", lo, hi)
            try:
                v = int(float(var.get()))
            except ValueError:
                return None
            return v if lo <= v <= hi else None
        hs = self._speed(self.home_speed_var, "homing speed", quiet)   # -> steps/s
        if self.home_pos_name:                  # the named position, at the Home speed
            n = self._home_pos_target()
            if n is None:
                if not quiet:
                    messagebox.showwarning(
                        "Home + position", f"Set the position “{self.home_pos_name}” first "
                        "(Positions tab → Shakers, Pump & TubeOpener).")
                return None
            return None if hs is None else (hs, int(n), hs)
        n = get(self.pos_steps_var, "steps after home", -10_000_000, 10_000_000)
        v = get(self.pos_speed_var, "speed after home", 1, MAX_SPEED)
        return None if None in (hs, n, v) else (hs, n, v)

    def send_settings(self):
        """Bring the firmware in line with the GUI (after connecting)."""
        self.app.send(f"{self.name} INV {1 if self.invert_var.get() else 0}")
        self.app.send(f"{self.name} HD {self.home_dir_var.get()}")
        self.app.send(f"{self.name} LIM {1 if self.limit_var.get() else 0}")
        self.on_max(quiet=True)
        if not self.has_max:
            self.app.send(f"{self.name} MAX")        # ask: homed? (the reply sets self.homed)
        self.apply_speed(quiet=True)

    def set_enabled(self, on: bool):
        for w in self.controls:
            w.configure(state="normal" if on else "disabled")

    # ------------------------------------------------------------- commands
    def _speed(self, var, what, quiet=False):
        """A speed field in the axis' unit -> steps/s, or None if invalid."""
        lo, hi = units.speed_limits(self.name)
        v = read_num(self.name, var, f"{self.name} {what}", lo, hi, quiet=quiet)
        return None if v is None else max(1, units.to_sps(self.name, v))

    def apply_speed(self, quiet=False) -> bool:
        sps = self._speed(self.speed_var, "speed", quiet)
        return sps is not None and self.app.send(f"{self.name} V {sps}")

    def on_speed_changed(self):
        self.apply_speed()
        self._speed(self.home_speed_var, "homing speed")
        self.app.save_settings()
        self.app.root.focus_set()

    def run(self, direction):
        if self.apply_speed():
            self.app.send(f"{self.name} {direction}")

    def stop(self):
        for r in list(self.app.runners):          # e.g. a Home + position in progress
            if self.name in r.pending:
                r.abort(f"Stopped: {self.name} STOP")
        self.app.send(f"{self.name} S")

    def home_pos(self):
        """Home, then move the set number of steps (one HOMEPOS row, run on its own)."""
        if self.home_pos_values() is None:
            return
        from sequence import SequenceRunner          # here: sequence imports axes only
        self.status("Home + position: homing…")
        row = dict(step=1, action="HOMEPOS", axis=self.name, steps="", speed="")
        SequenceRunner(self.app, [row], on_finish=lambda msg, ok: self.status(
            f"Home + position done ✔  (position = {self.pos_var.get()})" if ok else msg,
            error=not ok)).start()

    def step(self, sign):
        n = read_num(self.name, self.steps_var, f"{self.name} step", 1 / units.spm(self.name),
                     units.pos_limit(self.name))
        if n is not None and self.apply_speed():
            self.app.send(f"{self.name} M {sign * max(1, units.to_steps(self.name, n))}")
            self.app.save_settings()

    def home(self):
        hs = self._speed(self.home_speed_var, "homing speed")
        if hs is not None:
            self.status("Homing…")
            self.app.send(f"{self.name} H {hs}")

    def zero(self):
        self.app.send(f"{self.name} Z")
        self.homed = False                           # the firmware: zero by hand = not homed

    def on_invert(self):
        self.app.send(f"{self.name} INV {1 if self.invert_var.get() else 0}")
        self.homed = False                           # direction changed: home again
        self.app.save_settings()

    def on_home_dir(self):
        self.app.send(f"{self.name} HD {self.home_dir_var.get()}")
        self.homed = False
        self.app.save_settings()

    def max_steps(self):
        """The max travel in steps (0 = no limit), or None if the field is invalid."""
        txt = self.max_var.get().strip()
        if not self.has_max or not txt:
            return 0
        try:
            v = float(txt.replace(",", "."))
        except ValueError:
            return None
        if not 0 <= v <= units.pos_limit(self.name):
            return None
        return int(round(units.to_steps(self.name, v))) if self.mm else int(round(v))

    def on_max(self, quiet=False):
        """Send the max travel to the firmware (Enter, leaving the field, connecting)."""
        if not self.has_max:
            return
        n = self.max_steps()
        if n is None:
            if not quiet:
                messagebox.showwarning("Max travel", f"{self.name}: max travel must be a number "
                                       f"≥ 0 ({'mm' if self.mm else 'steps'}), or empty for no limit.")
            self.status("Max travel: invalid value, not sent", error=True)
            return
        if self.app.send(f"{self.name} MAX {n}") and not quiet:
            self.status(f"Max travel: {self.max_text()} from home (active after homing)"
                        if n else "Max travel: no limit")
        self.app.save_settings()
        if not quiet:
            self.app.root.focus_set()

    def max_text(self):
        return f"{self.max_var.get().strip()} {'mm' if self.mm else 'steps'}"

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
            try:
                self.pos_steps = int(words[1])
            except ValueError:
                return
            self.pos_var.set(units.fmt(self.name, units.from_steps(self.name, self.pos_steps)))
        elif kind == "SWITCH":
            self.set_switches(words[1:])
        elif kind == "HOMED":
            self.homed = True
            self.status("Homed ✔  (position = 0)")
        elif kind == "MAX" and len(words) > 2:       # "MAX <n> <homed 0|1>" (firmware)
            self.homed = words[2] == "1"
        elif kind == "ERR":
            text = " ".join(words)
            if "max travel" in text:
                text += f"  (max {self.max_text()} from home; change it below)"
            self.status(text, error=True)
        elif kind == "DONE":
            if self.status_var.get().startswith("Homing"):
                self.status("Homing stopped (not homed)", error=True)
