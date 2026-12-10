"""
stepper_gui.py  --  Test GUI for the two-motor stepper test firmware.

Two identical, independent panels side by side: "Motor setup 1" (left) and
"Motor setup 2" (right), each with its own speed, run/stop, step moves,
homing + endstop indicator, position counter and log.

Talks to the Arduino over USB serial (115200 baud) using the protocol in
../firmware/src/main.cpp: every command and reply carries the motor number,
e.g. "1F" -> "1 OK", "2 POS 150".

Keyboard:  Left/Right = motor 1,  A/D = motor 2,  Esc = stop BOTH motors.

Run:
    pip install -r requirements.txt
    python stepper_gui.py

Remember: close the PlatformIO Serial Monitor first. Only one program can
have the COM port open at a time.
"""

import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import serial
import serial.tools.list_ports

BAUD = 115200
READY_TIMEOUT_S = 3.0      # the Uno resets when the port opens, so wait for "READY"
POLL_MS = 50               # how often the GUI checks for new serial lines
MAX_SPEED = 6000           # must match MAX_SPEED_LIMIT in the firmware
SPEED_PRESETS = ["50", "100", "200", "400", "800", "1200", "1600", "2000", "3000", "4000", "6000"]
HOMING_SPEED_PRESETS = ["10", "20", "50", "100", "200", "400", "800"]
DISCONNECTED = "__DISCONNECTED__"   # marker the reader thread sends if the port dies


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


# =============================================================================
# One motor + endstop: all controls, state and log for that motor
# =============================================================================
class MotorPanel(ttk.LabelFrame):
    def __init__(self, parent, app: "StepperGUI", motor: int, key_back: str, key_fwd: str,
                 name_back: str = "Backward", name_fwd: str = "Forward"):
        super().__init__(parent, text=f"Motor setup {motor}")
        self.app = app
        self.motor = motor
        self.reported_pos = 0      # last POS value from the Arduino
        self.zero_offset = 0       # "Zero" button: display = reported - offset
        self.controls = []         # disabled until connected
        self._build(key_back, key_fwd, name_back, name_fwd)

    # ------------------------------------------------------------------ layout
    def _build(self, key_back: str, key_fwd: str, name_back: str, name_fwd: str):
        pad = {"padx": 5, "pady": 3}

        # --- Speed: editable dropdown. The value is applied automatically: on
        # selecting from the list, on Enter, and before every move (so the
        # keyboard shortcuts always use the speed shown here).
        spd = ttk.LabelFrame(self, text="Speed")
        spd.grid(row=0, column=0, sticky="ew", **pad)
        ttk.Label(spd, text="Steps per second:").grid(row=0, column=0, **pad)
        self.speed_var = tk.StringVar(value="400")
        self.speed_box = ttk.Combobox(spd, textvariable=self.speed_var, width=8,
                                      values=SPEED_PRESETS)
        self.speed_box.grid(row=0, column=1, **pad)
        self.speed_box.bind("<<ComboboxSelected>>", lambda e: self.apply_speed())
        self.speed_box.bind("<Return>", lambda e: self.apply_speed())
        ttk.Label(spd, text="(pick from the list or type + Enter)",
                  foreground="#666").grid(row=0, column=2, sticky="w", **pad)
        self.controls += [self.speed_box]

        # --- Continuous
        run = ttk.LabelFrame(self, text="Continuous")
        run.grid(row=1, column=0, sticky="ew", **pad)
        b1 = ttk.Button(run, text=f"◀ {name_back} [{key_back}]", command=lambda: self.run("B"), width=15)
        b1.grid(row=0, column=0, **pad)
        b2 = ttk.Button(run, text=f"{name_fwd} [{key_fwd}] ▶", command=lambda: self.run("F"), width=15)
        b2.grid(row=0, column=1, **pad)
        stop = tk.Button(run, text="STOP [Esc]", command=lambda: self.send("S"),
                         bg="#d9534f", fg="white", font=("Segoe UI", 10, "bold"),
                         width=10, activebackground="#c9302c")
        stop.grid(row=0, column=2, **pad)
        self.controls += [b1, b2, stop]

        # --- Move X steps
        step = ttk.LabelFrame(self, text="Move X steps")
        step.grid(row=2, column=0, sticky="ew", **pad)
        ttk.Label(step, text="Steps:").grid(row=0, column=0, **pad)
        self.steps_var = tk.StringVar(value="200")
        e = ttk.Entry(step, textvariable=self.steps_var, width=8)
        e.grid(row=0, column=1, **pad)
        b1 = ttk.Button(step, text=f"◀ Step {name_back.lower()}", command=lambda: self.step(-1))
        b1.grid(row=0, column=2, **pad)
        b2 = ttk.Button(step, text=f"Step {name_fwd.lower()} ▶", command=lambda: self.step(+1))
        b2.grid(row=0, column=3, **pad)
        self.controls += [e, b1, b2]

        # --- Homing
        home = ttk.LabelFrame(self, text="Homing")
        home.grid(row=3, column=0, sticky="ew", **pad)
        ttk.Label(home, text="Homing speed (steps/s):").grid(row=0, column=0, **pad)
        # Editable dropdown: pick a preset or type your own value. It is read
        # when Home is pressed; selecting / Enter just leaves the field so the
        # keyboard shortcuts work again.
        self.home_speed_var = tk.StringVar(value="100")
        self.home_speed_box = ttk.Combobox(home, textvariable=self.home_speed_var, width=7,
                                           values=HOMING_SPEED_PRESETS)
        self.home_speed_box.grid(row=0, column=1, **pad)
        self.home_speed_box.bind("<<ComboboxSelected>>", lambda e: self.app.root.focus_set())
        self.home_speed_box.bind("<Return>", lambda e: self.app.root.focus_set())
        b = ttk.Button(home, text="⌂ Home", command=self.home)
        b.grid(row=0, column=2, **pad)
        self.controls += [self.home_speed_box, b]
        self.switch_dot = tk.Canvas(home, width=16, height=16, highlightthickness=0)
        self.switch_dot.grid(row=1, column=0, sticky="e", padx=(5, 2))
        self.switch_var = tk.StringVar()
        ttk.Label(home, textvariable=self.switch_var).grid(row=1, column=1, columnspan=2, sticky="w")
        self.set_switch(None)

        # --- Position
        pos = ttk.LabelFrame(self, text="Position (steps)")
        pos.grid(row=4, column=0, sticky="ew", **pad)
        self.pos_var = tk.StringVar(value="0")
        ttk.Label(pos, textvariable=self.pos_var, font=("Consolas", 24, "bold"),
                  width=9, anchor="e").grid(row=0, column=0, **pad)
        b = ttk.Button(pos, text="Zero", command=self.zero)
        b.grid(row=0, column=1, **pad)
        self.enable_var = tk.BooleanVar(value=True)
        c = ttk.Checkbutton(pos, text="Motor enabled", variable=self.enable_var,
                            command=lambda: self.send(f"E {1 if self.enable_var.get() else 0}"))
        c.grid(row=0, column=2, **pad)
        self.controls += [b, c]

        # --- Log
        logf = ttk.LabelFrame(self, text="Log")
        logf.grid(row=5, column=0, sticky="ew", **pad)
        self.log_box = tk.Text(logf, height=8, width=50, state="disabled", font=("Consolas", 9))
        self.log_box.grid(row=0, column=0, **pad)

    # ----------------------------------------------------------------- helpers
    def set_switch(self, state):
        """Endstop indicator: None = unknown, False = open, True = triggered."""
        text, color = {None: ("Endstop: unknown", "grey"),
                       False: ("Endstop: open", "green"),
                       True: ("Endstop: TRIGGERED", "red")}[state]
        self.switch_var.set(text)
        draw_dot(self.switch_dot, color)

    def set_enabled(self, on: bool):
        for w in self.controls:
            w.configure(state="normal" if on else "disabled")
        if not on:
            self.set_switch(None)

    def log(self, text: str):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        if int(self.log_box.index("end-1c").split(".")[0]) > 200:   # keep the last 200 lines
            self.log_box.delete("1.0", "2.0")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _update_position(self):
        self.pos_var.set(str(self.reported_pos - self.zero_offset))

    # ---------------------------------------------------------------- commands
    def send(self, cmd: str):
        """Send a command to THIS motor (the motor number is added in front)."""
        if self.app.send(f"{self.motor}{cmd}"):
            self.log(f">> {cmd}")

    def send_speed(self) -> bool:
        sps = read_int(self.speed_var, f"Motor {self.motor} speed", 1, MAX_SPEED)
        if sps is None:
            return False
        self.send(f"V {sps}")
        return True

    def apply_speed(self):
        """Speed picked from the list or typed + Enter: apply it right away
        (also changes the speed of a motor that is already running)."""
        if self.app.ser:
            self.send_speed()
        self.app.root.focus_set()     # leave the field so the keyboard shortcuts work
        return "break"

    def run(self, direction: str):
        if self.send_speed():
            self.send(direction)

    def step(self, sign: int):
        n = read_int(self.steps_var, f"Motor {self.motor} steps", 1, 10_000_000)
        if n is None or not self.send_speed():
            return
        self.send(f"M {sign * n}")

    def home(self):
        """Start homing at the speed in the 'Homing speed' field. Esc / STOP aborts."""
        sps = read_int(self.home_speed_var, f"Motor {self.motor} homing speed", 1, MAX_SPEED)
        if sps is not None:
            self.send(f"H {sps}")

    def zero(self):
        self.zero_offset = self.reported_pos
        self._update_position()
        self.log("Position zeroed")

    def on_connect(self):
        """Initial commands after connecting."""
        self.enable_var.set(True)
        self.send_speed()
        self.send("E 1")
        self.send("?")
        self.send("W")

    # ------------------------------------------------------------- replies
    def handle_line(self, text: str):
        """A reply for this motor, with the motor-number prefix already removed."""
        if text.startswith("POS "):
            try:
                self.reported_pos = int(text[4:])
                self._update_position()
            except ValueError:
                pass
            return                                  # don't flood the log with POS lines
        if text == "OK":
            return
        if text.startswith("SWITCH "):
            self.set_switch(text.endswith("1"))
        elif text == "HOMED":
            self.zero_offset = 0                    # the firmware set position 0 at the switch
            self._update_position()
            self.log("Homing complete: position = 0")
            return
        elif text.startswith("ERR homing failed"):
            messagebox.showerror(f"Motor {self.motor}: Homing failed",
                                 "The endstop was not found within the maximum distance.\n"
                                 "Check the switch wiring and the HOME_DIR constant in the firmware.")
        elif text == "ERR endstop hit":
            messagebox.showwarning(f"Motor {self.motor}: Endstop hit",
                                   "The motor ran into its endstop and was stopped.\n"
                                   "You can still move away from the switch.")
        self.log(f"<< {text}")


# =============================================================================
# The application: shared connection + serial handling, two motor panels
# =============================================================================
class StepperGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Stepper Test - 2 motors")
        root.resizable(False, False)

        self.ser: serial.Serial | None = None
        self.reader: threading.Thread | None = None
        self.stop_reader = threading.Event()
        self.lines: queue.Queue[str] = queue.Queue()
        self.got_reply = False     # has the board answered since connecting?

        self._build_connection_row()
        self.panels = {
            # Motor 1: "backward" physically moves UP (and homes up), "forward" moves down
            1: MotorPanel(root, self, 1, "↑", "↓", name_back="Up", name_fwd="Down"),
            2: MotorPanel(root, self, 2, "←", "→"),
        }
        self.panels[1].grid(row=1, column=0, sticky="n", padx=6, pady=4)
        self.panels[2].grid(row=1, column=1, sticky="n", padx=6, pady=4)
        for p in self.panels.values():
            p.set_enabled(False)
        self.refresh_ports()

        # Keyboard: Up/Down arrows = motor 1 up/down, Left/Right arrows = motor 2
        # backward/forward, Esc = stop both
        self.keys_held: set[str] = set()   # used to ignore Windows key auto-repeat
        speed_boxes = [b for p in self.panels.values() for b in (p.speed_box, p.home_speed_box)]
        for key, motor, direction in [("Up", 1, "B"), ("Down", 1, "F"),
                                      ("Left", 2, "B"), ("Right", 2, "F")]:
            handler = lambda e, m=motor, d=direction: self.on_run_key(e, m, d)
            root.bind_all(f"<KeyPress-{key}>", handler)
            root.bind_all(f"<KeyRelease-{key}>", self.on_key_release)
            # The speed dropdowns have their own arrow-key behaviour (Down opens
            # the list). Bind directly on them so the shortcut wins there too.
            for box in speed_boxes:
                box.bind(f"<KeyPress-{key}>", handler)
        root.bind_all("<Escape>", self.on_escape)

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(POLL_MS, self.poll_serial)

    # ------------------------------------------------------------------ layout
    def _build_connection_row(self):
        pad = {"padx": 6, "pady": 4}
        conn = ttk.LabelFrame(self.root, text="Connection")
        conn.grid(row=0, column=0, columnspan=2, sticky="ew", **pad)
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(conn, textvariable=self.port_var, width=30, state="readonly")
        self.port_box.grid(row=0, column=0, **pad)
        ttk.Button(conn, text="Refresh", command=self.refresh_ports).grid(row=0, column=1, **pad)
        self.connect_btn = ttk.Button(conn, text="Connect", command=self.toggle_connection)
        self.connect_btn.grid(row=0, column=2, **pad)
        self.status_dot = tk.Canvas(conn, width=16, height=16, highlightthickness=0)
        self.status_dot.grid(row=0, column=3, padx=(10, 2))
        self.status_var = tk.StringVar()
        ttk.Label(conn, textvariable=self.status_var, width=22).grid(row=0, column=4, sticky="w")
        ttk.Label(conn, text="Keys:  ↑ up / ↓ down = motor 1   ·   ← backward / → forward = motor 2   ·   Esc stops both",
                  foreground="#555").grid(row=0, column=5, padx=(20, 6))
        self._set_status("Disconnected", "grey")

    def _set_status(self, text: str, color: str):
        self.status_var.set(text)
        draw_dot(self.status_dot, color)

    def log_all(self, text: str):
        for p in self.panels.values():
            p.log(text)

    # -------------------------------------------------------------- connection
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
            messagebox.showwarning("No port", "No COM port selected. Plug in the Arduino and press Refresh.")
            return
        port = choice.split(" - ")[0]
        self._set_status("Connecting…", "orange")
        self.root.update_idletasks()
        try:
            self.ser = serial.Serial(port, BAUD, timeout=0.1)
        except serial.SerialException as exc:
            self.ser = None
            self._set_status("Disconnected", "grey")
            messagebox.showerror(
                "Could not open port",
                f"Could not open {port}:\n{exc}\n\n"
                "Is the PlatformIO Serial Monitor (or another program) still using the port?")
            return

        # Wait for READY (the Uno reboots when the port opens). Not fatal if missing:
        # boards that don't reset (e.g. Teensy) may have printed it long ago.
        deadline = time.time() + READY_TIMEOUT_S
        got_ready = False
        try:
            while time.time() < deadline:
                line = self.ser.readline().decode(errors="replace").strip()
                if line == "READY":
                    got_ready = True
                    break
        except serial.SerialException:
            pass
        self.got_reply = got_ready

        self.stop_reader.clear()
        self.reader = threading.Thread(target=self._reader_loop, daemon=True)
        self.reader.start()

        self._set_status(f"Connected ({port})", "green")
        self.connect_btn.configure(text="Disconnect")
        self.port_box.configure(state="disabled")
        self.log_all(f"Connected to {port}" + ("  << READY" if got_ready else ""))
        for p in self.panels.values():
            p.set_enabled(True)
            p.on_connect()
        self.root.after(1500, self._check_reply)   # warn if the board stays silent

    def _check_reply(self):
        """Called shortly after connecting: no answer usually means wrong firmware."""
        if self.ser and not self.got_reply:
            self._set_status("No reply!", "orange")
            self.log_all("!! No reply from the Arduino. Is the stepper test firmware uploaded?")
            messagebox.showwarning(
                "No reply from Arduino",
                "The port is open, but the Arduino does not answer any commands.\n\n"
                "Most likely the two-motor stepper test firmware is not uploaded (an old "
                "sketch is still running). Disconnect, upload firmware/ with PlatformIO, "
                "and connect again.")

    def disconnect(self, status: str):
        self.stop_reader.set()
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None
        self.connect_btn.configure(text="Connect")
        self.port_box.configure(state="readonly")
        for p in self.panels.values():
            p.set_enabled(False)
        self._set_status(status, "grey" if status == "Disconnected" else "red")
        self.log_all(status)

    # -------------------------------------------------------------- serial I/O
    def _reader_loop(self):
        """Background thread: read lines and hand them to the GUI via the queue."""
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
        """Main thread: route every received line to the right motor panel."""
        try:
            while True:
                line = self.lines.get_nowait()
                if line == DISCONNECTED:
                    if self.ser:
                        self.disconnect("Connection lost")
                        messagebox.showerror("Connection lost",
                                             "The Arduino stopped responding (unplugged?).")
                    continue
                if not line:
                    continue
                self.got_reply = True
                # "1 POS 200" -> motor 1, text "POS 200"
                if line[0] in "12" and len(line) > 2 and line[1] == " ":
                    self.panels[int(line[0])].handle_line(line[2:])
                else:
                    self.log_all(f"<< {line}")      # READY, prefix errors, ...
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self.poll_serial)

    def send(self, cmd: str) -> bool:
        """Send one raw command line. Returns True if it was sent."""
        if not self.ser:
            return False
        try:
            self.ser.write((cmd + "\n").encode())
            return True
        except (serial.SerialException, OSError):
            self.disconnect("Connection lost")
            messagebox.showerror("Connection lost", "Could not send to the Arduino (unplugged?).")
            return False

    # --------------------------------------------------------- keyboard keys
    def on_run_key(self, event, motor: int, direction: str):
        """Run key pressed: start continuous running of that motor."""
        # In the steps / homing-speed fields the keys keep their normal meaning
        # (cursor movement, typing). The speed dropdowns are the exception: the
        # shortcuts work there too, using the speed shown in the field.
        speed_boxes = [b for p in self.panels.values() for b in (p.speed_box, p.home_speed_box)]
        if isinstance(event.widget, (tk.Entry, ttk.Entry)) and event.widget not in speed_boxes:
            return
        if event.widget in speed_boxes:
            self.root.focus_set()             # leave the field so the key doesn't edit the text
        key = event.keysym.lower()
        # Holding a key makes Windows repeat KeyPress events: only act on the first one.
        if key in self.keys_held:
            return "break"
        self.keys_held.add(key)
        if self.ser:
            self.panels[motor].run(direction)
        return "break"

    def on_key_release(self, event):
        self.keys_held.discard(event.keysym.lower())

    def on_escape(self, event):
        """Esc: stop BOTH motors. Works everywhere, also inside the number fields."""
        if self.ser:
            for p in self.panels.values():
                p.send("S")
        return "break"

    def on_close(self):
        if self.ser:
            self.send("1S")
            self.send("2S")
            self.disconnect("Disconnected")
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    StepperGUI(root)
    root.mainloop()
