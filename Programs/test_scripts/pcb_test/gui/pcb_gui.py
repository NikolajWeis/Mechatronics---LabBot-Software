"""
pcb_gui.py  --  Bring-up test GUI for OUR PCB (Teensy 4.1 + all 10 stepper drivers:
TMC2209 U2–U7 and A4988 A1–A4).

Talks to ../firmware (protocol in ../firmware/src/main.cpp) over USB serial.
Pins and connectors are from PCB_data/PIN_MAP.md.

Sections:
  Connection  ·  Safety banner (relay K1 / +24V SAFE)  ·  Driver (select one of
  the 10 drivers, enable, speed, run/step/stop, position)  ·
  PCB checks (I2C scan, STEP/DIR pin test of the selected driver)  ·  Log

The Driver dropdown decides where every signal goes: motion commands AND the
pin test always act on the selected driver.

Keyboard:  Left/Right = run the selected driver backward/forward,
           Esc = stop.

There is NO acceleration: motors start at full speed and stop instantly.

Run:
    python -m pip install -r requirements.txt
    python pcb_gui.py

Close the PlatformIO Serial Monitor first: only one program can use the port.
"""

import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import serial
import serial.tools.list_ports

BAUD = 115200
READY_TIMEOUT_S = 1.5      # the Teensy does NOT reset on connect, so READY may never come
POLL_MS = 50
MAX_SPEED = 8000           # must match MAX_SPEED in the firmware
SPEED_PRESETS = ["50", "100", "200", "400", "800", "1600", "3200", "4800", "6400", "8000"]
DISCONNECTED = "__DISCONNECTED__"

# Driver choices, from PIN_MAP.md (pins re-checked against PCB_Kicad.kicad_pcb).
# (dropdown label, SEL name, STEP pin, DIR pin, where to measure STEP, where to measure DIR)
# TMC2209s are wired straight from the Teensy; A4988s go through the REVERSED J36 -> J37 cable.
DRIVERS = [
    ("X1    U2 TMC2209 · motor J14 · STEP 23 / DIR 21", "X1", 23, 21,
     "U2 socket STEP pin", "U2 socket DIR pin"),
    ("X2    U3 TMC2209 · motor J16 · STEP 22 / DIR 20", "X2", 22, 20,
     "U3 socket STEP pin", "U3 socket DIR pin"),
    ("Y     U4 TMC2209 · motor J18 · STEP 19 / DIR 41", "Y", 19, 41,
     "U4 socket STEP pin", "U4 socket DIR pin"),
    ("Z1    U5 TMC2209 · motor J19 · STEP 18 / DIR 40", "Z1", 18, 40,
     "U5 socket STEP pin", "U5 socket DIR pin"),
    ("Z2    U6 TMC2209 · motor J20 · STEP 15 / DIR 39", "Z2", 15, 39,
     "U6 socket STEP pin", "U6 socket DIR pin"),
    ("Pump  U7 TMC2209 · motor J13 · STEP 14 / DIR 38", "PUMP", 14, 38,
     "U7 socket STEP pin", "U7 socket DIR pin"),
    # A4988 functions per the user (2026-11-25)
    ("Tube shaker       (M1)  A1 A4988 · motor J32 · STEP 0 / DIR 1", "M1", 0, 1,
     "J36 pin 8 → J37 pin 1 → A1 STEP", "J36 pin 7 → J37 pin 2 → A1 DIR"),
    ("Excenter shaker   (M2)  A2 A4988 · motor J33 · STEP 2 / DIR 3", "M2", 2, 3,
     "J36 pin 6 → J37 pin 3 → A2 STEP", "J36 pin 5 → J37 pin 4 → A2 DIR"),
    ("Tray carrier      (M3)  A3 A4988 · motor J34 · STEP 4 / DIR 5", "M3", 4, 5,
     "J36 pin 4 → J37 pin 5 → A3 STEP", "J36 pin 3 → J37 pin 6 → A3 DIR"),
    ("Tray collector    (M4)  A4 A4988 · motor J35 · STEP 6 / DIR 7", "M4", 6, 7,
     "J36 pin 2 → J37 pin 7 → A4 STEP", "J36 pin 1 → J37 pin 8 → A4 DIR"),
]
DEFAULT_DRIVER = 9          # M4 / A4: the first driver fitted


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


def draw_dot(canvas: tk.Canvas, color: str):
    canvas.delete("all")
    canvas.create_oval(2, 2, 14, 14, fill=color, outline="")


class PcbGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("PCB Test - Teensy 4.1 (all stepper drivers)")
        root.resizable(False, False)

        self.ser: serial.Serial | None = None
        self.stop_reader = threading.Event()
        self.lines: queue.Queue[str] = queue.Queue()
        self.got_reply = False
        self.wrong_fw_warned = False   # shown once per connection
        self.reported_pos = 0
        self.zero_offset = 0
        self.keys_held: set[str] = set()
        self.controls = []          # disabled until connected

        pad = {"padx": 6, "pady": 4}
        self._build_connection(pad)
        self._build_safety(pad)
        self._build_driver(pad)
        self._build_checks(pad)
        self._build_log(pad)
        self._set_controls_enabled(False)
        self.refresh_ports()

        # Keyboard: Left/Right = selected driver, Esc = instant stop
        for key, direction in [("Left", "B"), ("Right", "F")]:
            handler = lambda e, d=direction: self.on_run_key(e, d)
            root.bind_all(f"<KeyPress-{key}>", handler)
            root.bind_all(f"<KeyRelease-{key}>", lambda e: self.keys_held.discard(e.keysym))
            for box in self.key_boxes:
                box.bind(f"<KeyPress-{key}>", handler)
        root.bind_all("<Escape>", self.on_escape)

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(POLL_MS, self.poll_serial)

    # ================================================================= layout
    def _build_connection(self, pad):
        f = ttk.LabelFrame(self.root, text="Connection")
        f.grid(row=0, column=0, sticky="ew", **pad)
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(f, textvariable=self.port_var, width=32, state="readonly")
        self.port_box.grid(row=0, column=0, **pad)
        ttk.Button(f, text="Refresh", command=self.refresh_ports).grid(row=0, column=1, **pad)
        self.connect_btn = ttk.Button(f, text="Connect", command=self.toggle_connection)
        self.connect_btn.grid(row=0, column=2, **pad)
        self.status_dot = tk.Canvas(f, width=16, height=16, highlightthickness=0)
        self.status_dot.grid(row=0, column=3, padx=(10, 2))
        self.status_var = tk.StringVar()
        ttk.Label(f, textvariable=self.status_var, width=24).grid(row=0, column=4, sticky="w")
        self._set_status("Disconnected", "grey")

    def _build_safety(self, pad):
        self.safety_label = tk.Label(self.root, text="Safety: unknown (not connected)",
                                     font=("Segoe UI", 12, "bold"), bg="#bbbbbb", fg="white",
                                     pady=6)
        self.safety_label.grid(row=1, column=0, sticky="ew", **pad)

    def _build_driver(self, pad):
        f = ttk.LabelFrame(self.root, text="Driver")
        f.grid(row=2, column=0, sticky="ew", **pad)

        ttk.Label(f, text="Driver:").grid(row=0, column=0, sticky="e", **pad)
        self.driver_var = tk.StringVar(value=DRIVERS[DEFAULT_DRIVER][0])
        self.driver_box = ttk.Combobox(f, textvariable=self.driver_var, state="readonly", width=62,
                                       values=[d[0] for d in DRIVERS])
        self.driver_box.grid(row=0, column=1, columnspan=3, sticky="w", **pad)
        self.driver_box.bind("<<ComboboxSelected>>", lambda e: self.select_driver())
        self.enable_var = tk.BooleanVar(value=False)
        en = ttk.Checkbutton(f, text="Drivers enabled (EN pin 13, shared by ALL drivers)",
                             variable=self.enable_var,
                             command=lambda: self.send(f"E {1 if self.enable_var.get() else 0}"))
        en.grid(row=1, column=1, columnspan=3, sticky="w", **pad)
        self.controls += [self.driver_box, en]

        ttk.Label(f, text="Speed (steps/s):").grid(row=2, column=0, sticky="e", **pad)
        self.speed_var = tk.StringVar(value="400")
        self.speed_box = ttk.Combobox(f, textvariable=self.speed_var, width=8, values=SPEED_PRESETS)
        self.speed_box.grid(row=2, column=1, sticky="w", **pad)
        ttk.Label(f, text="No acceleration: starts and stops instantly",
                  foreground="#555").grid(row=2, column=2, columnspan=2, sticky="w", **pad)
        self.speed_box.bind("<<ComboboxSelected>>", lambda e: self.apply_motion_settings())
        self.speed_box.bind("<Return>", lambda e: self.apply_motion_settings())
        self.controls.append(self.speed_box)
        self.key_boxes = [self.speed_box]

        b1 = ttk.Button(f, text="◀ Backward [←]", command=lambda: self.run("B"))
        b1.grid(row=3, column=0, columnspan=2, sticky="ew", **pad)
        b2 = ttk.Button(f, text="Forward [→] ▶", command=lambda: self.run("F"))
        b2.grid(row=3, column=2, sticky="ew", **pad)
        stop = tk.Button(f, text="STOP [Esc]", command=lambda: self.send("X"),
                         bg="#d9534f", fg="white", font=("Segoe UI", 10, "bold"),
                         activebackground="#c9302c")
        stop.grid(row=3, column=3, sticky="ew", **pad)
        self.controls += [b1, b2, stop]

        ttk.Label(f, text="Steps:").grid(row=4, column=0, sticky="e", **pad)
        self.steps_var = tk.StringVar(value="200")
        e = ttk.Entry(f, textvariable=self.steps_var, width=10)
        e.grid(row=4, column=1, sticky="w", **pad)
        s1 = ttk.Button(f, text="◀ Step backward", command=lambda: self.step(-1))
        s1.grid(row=4, column=2, sticky="ew", **pad)
        s2 = ttk.Button(f, text="Step forward ▶", command=lambda: self.step(+1))
        s2.grid(row=4, column=3, sticky="ew", **pad)
        self.controls += [e, s1, s2]

        ttk.Label(f, text="Position:").grid(row=5, column=0, sticky="e", **pad)
        self.pos_var = tk.StringVar(value="0")
        ttk.Label(f, textvariable=self.pos_var, font=("Consolas", 22, "bold"),
                  width=9, anchor="e").grid(row=5, column=1, columnspan=2, sticky="w", **pad)
        z = ttk.Button(f, text="Zero", command=self.zero)
        z.grid(row=5, column=3, sticky="ew", **pad)
        self.controls.append(z)
        ttk.Label(f, text="Keys: ← / → run the selected driver  ·  Esc = stop",
                  foreground="#555").grid(row=6, column=0, columnspan=4, **pad)

    def _build_checks(self, pad):
        f = ttk.LabelFrame(self.root, text="PCB checks")
        f.grid(row=3, column=0, sticky="ew", **pad)

        b = ttk.Button(f, text="I2C scan (Wire2)", command=lambda: self.send("I"))
        b.grid(row=0, column=0, sticky="ew", **pad)
        self.i2c_var = tk.StringVar(value="Expected: 0x20 = MCP23017 (if fitted in its socket)")
        ttk.Label(f, textvariable=self.i2c_var).grid(row=0, column=1, columnspan=4, sticky="w", **pad)
        self.controls.append(b)

        ttk.Label(f, text="Pin test (selected driver):").grid(row=1, column=0, sticky="e", **pad)
        ttk.Label(f, text="STEP").grid(row=1, column=1, sticky="e", **pad)
        sh = ttk.Button(f, text="HIGH (3.3 V)", command=lambda: self.pin_test("STEP", "1"))
        sh.grid(row=1, column=2, **pad)
        sl = ttk.Button(f, text="LOW (0 V)", command=lambda: self.pin_test("STEP", "0"))
        sl.grid(row=1, column=3, **pad)
        ttk.Label(f, text="DIR").grid(row=2, column=1, sticky="e", **pad)
        dh = ttk.Button(f, text="HIGH (3.3 V)", command=lambda: self.pin_test("DIR", "1"))
        dh.grid(row=2, column=2, **pad)
        dl = ttk.Button(f, text="LOW (0 V)", command=lambda: self.pin_test("DIR", "0"))
        dl.grid(row=2, column=3, **pad)
        rel = ttk.Button(f, text="Release both", command=self.pin_release)
        rel.grid(row=1, column=4, rowspan=2, sticky="ns", **pad)
        self.controls += [sh, sl, dh, dl, rel]
        self.readonly_boxes = [self.driver_box]
        self.pin_hint = tk.StringVar()
        ttk.Label(f, textvariable=self.pin_hint, foreground="#555", justify="left").grid(
            row=3, column=0, columnspan=5, sticky="w", **pad)
        self._update_pin_hint()

    def _build_log(self, pad):
        f = ttk.LabelFrame(self.root, text="Log")
        f.grid(row=4, column=0, sticky="ew", **pad)
        self.log_box = tk.Text(f, height=8, width=78, state="disabled", font=("Consolas", 9))
        self.log_box.grid(row=0, column=0, **pad)

    # ================================================================ helpers
    def _set_status(self, text, color):
        self.status_var.set(text)
        draw_dot(self.status_dot, color)

    def _set_safety(self, state):
        """None = unknown, True = safe (power on), False = open (power off)."""
        if state is None:
            self.safety_label.config(text="Safety: unknown (not connected)", bg="#bbbbbb")
        elif state:
            self.safety_label.config(text="Safety OK – relay closed, motor power (+24V SAFE) ON",
                                     bg="#2e8b57")
        else:
            self.safety_label.config(text="Safety OPEN – E-stop/door chain open, NO motor power "
                                          "(check J21 / J22 / J23)", bg="#d9534f")

    def _set_controls_enabled(self, on):
        for w in self.controls:
            if w in self.readonly_boxes:          # pick-only dropdowns
                w.configure(state="readonly" if on else "disabled")
            else:
                w.configure(state="normal" if on else "disabled")
        self.port_box.configure(state="disabled" if on else "readonly")
        if not on:
            self._set_safety(None)

    def _driver(self):
        """The selected DRIVERS entry."""
        for d in DRIVERS:
            if d[0] == self.driver_var.get():
                return d
        return DRIVERS[DEFAULT_DRIVER]

    def _update_pin_hint(self):
        _, name, step, dir_, step_at, dir_at = self._driver()
        self.pin_hint.set(f"Measure against GND.\n"
                          f"  STEP (Teensy pin {step}): {step_at}\n"
                          f"  DIR  (Teensy pin {dir_}): {dir_at}\n"
                          "  EN (pin 13, all drivers): untick/tick 'Drivers enabled' "
                          "→ 3.3 V / 0 V on every driver's EN pin")

    def log(self, text):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        if int(self.log_box.index("end-1c").split(".")[0]) > 300:
            self.log_box.delete("1.0", "2.0")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _update_position(self):
        self.pos_var.set(str(self.reported_pos - self.zero_offset))

    # ============================================================ connection
    def refresh_ports(self):
        ports = [f"{p.device} - {p.description}" for p in serial.tools.list_ports.comports()]
        self.port_box["values"] = ports
        if ports and self.port_var.get() not in ports:
            self.port_var.set(ports[0])
        elif not ports:
            self.port_var.set("")

    def toggle_connection(self):
        if self.ser:
            self.disconnect("Disconnected")
        else:
            self.connect()

    def connect(self):
        choice = self.port_var.get()
        if not choice:
            messagebox.showwarning("No port", "No COM port found. Plug in the Teensy and press Refresh.")
            return
        port = choice.split(" - ")[0]
        self._set_status("Connecting…", "orange")
        self.root.update_idletasks()
        try:
            self.ser = serial.Serial(port, BAUD, timeout=0.1)
        except serial.SerialException as exc:
            self.ser = None
            self._set_status("Disconnected", "grey")
            messagebox.showerror("Could not open port",
                                 f"Could not open {port}:\n{exc}\n\n"
                                 "Is the PlatformIO Serial Monitor (or another program) using it?")
            return

        # The Teensy doesn't reset on connect; READY only appears if it just booted.
        deadline = time.time() + READY_TIMEOUT_S
        try:
            while time.time() < deadline:
                line = self.ser.readline().decode(errors="replace").strip()
                if line:
                    self.lines.put(line)       # keep it (could be SAFETY/SEL)
                if line == "READY":
                    break
        except serial.SerialException:
            pass
        self.got_reply = False
        self.wrong_fw_warned = False

        self.stop_reader.clear()
        threading.Thread(target=self._reader_loop, daemon=True).start()

        self._set_status(f"Connected ({port})", "green")
        self.connect_btn.configure(text="Disconnect")
        self._set_controls_enabled(True)
        self.log(f"Connected to {port}")
        # Bring the board to a known state (drivers stay OFF until ticked)
        self.enable_var.set(False)
        self.send("E 0")
        self.send(f"SEL {self._driver()[1]}")
        self.apply_motion_settings()
        self.send("Y")
        self.root.after(1500, self._check_reply)

    def _check_reply(self):
        if self.ser and not self.got_reply:
            self._set_status("No reply!", "orange")
            self.log("!! No reply from the Teensy. Is the pcb_test firmware uploaded?")
            messagebox.showwarning("No reply from Teensy",
                                   "The port is open, but the Teensy does not answer.\n\n"
                                   "Most likely the pcb_test firmware is not uploaded. Disconnect, "
                                   "upload Programs/test_scripts/pcb_test/firmware, and connect again.")

    def disconnect(self, status):
        self.stop_reader.set()
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None
        self.connect_btn.configure(text="Connect")
        self._set_controls_enabled(False)
        self._set_status(status, "grey" if status == "Disconnected" else "red")
        self.log(status)

    # ============================================================ serial I/O
    def _reader_loop(self):
        ser = self.ser
        while not self.stop_reader.is_set():
            try:
                raw = ser.readline()
            except (serial.SerialException, OSError, TypeError, AttributeError):
                if not self.stop_reader.is_set():
                    self.lines.put(DISCONNECTED)
                return
            if raw:
                self.lines.put(raw.decode(errors="replace").strip())

    def poll_serial(self):
        try:
            while True:
                line = self.lines.get_nowait()
                if line == DISCONNECTED:
                    if self.ser:
                        self.disconnect("Connection lost")
                        messagebox.showerror("Connection lost", "The Teensy stopped responding (unplugged?).")
                    continue
                if not line:
                    continue
                self.got_reply = True
                self.handle_line(line)
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self.poll_serial)

    def handle_line(self, line):
        if line.startswith("POS "):
            try:
                self.reported_pos = int(line[4:])
                self._update_position()
            except ValueError:
                pass
            return
        if line == "OK":
            return
        if line.startswith("error:") and not self.wrong_fw_warned:
            # Our firmware always answers "ERR ...". Lowercase "error:" comes from the
            # previous group's gantry firmware, which uses a different protocol.
            self.wrong_fw_warned = True
            self._set_status("Wrong firmware!", "orange")
            self.log("!! The Teensy runs OTHER firmware (looks like the previous group's gantry "
                     "firmware). Upload Programs/test_scripts/pcb_test/firmware.")
            messagebox.showwarning(
                "Wrong firmware on the Teensy",
                "The Teensy answers, but with 'error: ...' messages from different firmware "
                "(most likely the previous group's gantry program).\n\n"
                "Close this GUI, upload Programs/test_scripts/pcb_test/firmware with PlatformIO, "
                "and connect again.")
        if line.startswith("SAFETY "):
            self._set_safety(line.endswith("1"))
        elif line.startswith("I2C"):
            found = line[3:].strip()
            if found == "none":
                self.i2c_var.set("Nothing found. MCP23017 missing, or SDA/SCL/pull-up problem")
            elif "0x20" in found:
                self.i2c_var.set(f"Found: {found}  ✔ MCP23017 (0x20) answers")
            else:
                self.i2c_var.set(f"Found: {found}  (but no 0x20: check MCP23017 address pins)")
        elif line.startswith("ERR safety open"):
            messagebox.showwarning("No motor power",
                                   "The safety chain is open, so relay K1 is off and the drivers have "
                                   "no motor power (+24V SAFE).\n\nClose the E-stop (J21) and doors "
                                   "(J22, J23), or fit test jumpers.")
        self.log(f"<< {line}")

    def send(self, cmd) -> bool:
        if not self.ser:
            return False
        try:
            self.ser.write((cmd + "\n").encode())
        except (serial.SerialException, OSError):
            self.disconnect("Connection lost")
            messagebox.showerror("Connection lost", "Could not send to the Teensy (unplugged?).")
            return False
        self.log(f">> {cmd}")
        return True

    # ============================================================== commands
    def select_driver(self):
        self.send(f"SEL {self._driver()[1]}")
        self.zero_offset = 0
        self._update_pin_hint()
        self.root.focus_set()

    def apply_motion_settings(self) -> bool:
        sps = read_int(self.speed_var, "Speed", 1, MAX_SPEED)
        if sps is None:
            return False
        self.send(f"V {sps}")
        self.root.focus_set()
        return True

    def run(self, direction):
        if self.apply_motion_settings():
            self.send(direction)

    def step(self, sign):
        n = read_int(self.steps_var, "Steps", 1, 10_000_000)
        if n is not None and self.apply_motion_settings():
            self.send(f"M {sign * n}")

    def zero(self):
        self.zero_offset = self.reported_pos
        self._update_position()
        self.log("Position zeroed")

    def pin_test(self, which, level):
        _, name, step, dir_, _, _ = self._driver()
        pin = step if which == "STEP" else dir_
        self.send(f"P {pin} {level}")
        self.log(f"   {name} {which} (Teensy pin {pin}) → "
                 f"{'HIGH, expect ≈ 3.3 V' if level == '1' else 'LOW, expect ≈ 0 V'}")

    def pin_release(self):
        _, name, step, dir_, _, _ = self._driver()
        self.send(f"P {step} R")
        self.send(f"P {dir_} R")

    # ============================================================== keyboard
    def on_run_key(self, event, direction):
        if isinstance(event.widget, (tk.Entry, ttk.Entry)) and event.widget not in self.key_boxes:
            return                       # typing in the Steps field: keep normal keys
        if event.widget in self.key_boxes:
            self.root.focus_set()
        if event.keysym in self.keys_held:
            return "break"               # ignore Windows auto-repeat
        self.keys_held.add(event.keysym)
        if self.ser:
            self.run(direction)
        return "break"

    def on_escape(self, event):
        if self.ser:
            self.send("X")               # stop
        return "break"

    def on_close(self):
        if self.ser:
            self.send("X")
            self.send("E 0")             # leave the drivers disabled
            self.disconnect("Disconnected")
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    PcbGUI(root)
    root.mainloop()
