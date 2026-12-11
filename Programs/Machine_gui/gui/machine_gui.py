"""
machine_gui.py  --  Machine test GUI for OUR PCB (Teensy 4.1, ../firmware).

Pages (tabs):
  Gantry & toolhead            X (X1 + X2, opposite directions), Y, Z1, Z2
  Tray carrier & collector
  Shakers, Pump & TubeOpener   tube shaker, excenter shaker, pump (plunger),
                               tube opener (servo)
  Main Control                 a sequence of SAVED sequences (main_sequence.py)
Every axis page: run / step / home each axis, change direction, named positions,
and a sequence (queue) that can be saved to / loaded from CSV.

Keys (only on the page that is shown; HOLD a key to jog, release = stop):
  Gantry:  ← / → = X,  ↑ / ↓ = Y,  Q / A = Z1 up / down,  W / S = Z2 up / down
           one press: E / D = gripper jaw open / close,  R / F = gripper rod extend / retract
  Tray:    ← / → = tray carrier,  ↑ / ↓ = tray collector
  Shakers: ← / → = tube shaker,  ↑ / ↓ = excenter shaker,  Q / A = pump suck / blow
           one press: W / S = tube opener open / close,  E / D = centrifuge lid open / close
  Positions tab: the keys of the page of the open sub-tab
  Esc = STOP ALL

Test mode: "Test mode" (or the offer after a failed connect) runs the GUI against
a simulation, without a Teensy.

Run:
    python -m pip install -r requirements.txt
    python machine_gui.py
"""

import json
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import serial
import serial.tools.list_ports

from axes import (AXES, DEFAULT_AXIS_SETTINGS, GANTRY_AXES, OLD_PAGE_KEYS, OLD_SERVO_PRESETS,
                  HOME_ALL_CHECK, KEY_ACTIONS, LIDS, PAGE_HOME_ORDER, PAGES, RODS,
                  SEQ_FOLDERS, SERVOS,
                  home_order_text, home_rows)
import units
from lid_panel import LidPanel
from rod_panel import RodPanel
from axis_panel import AxisPanel
from link import SerialLink, SimLink
from main_sequence import MainSequencePanel, SequenceLibrary
from blocks_page import BlocksPage
from camera_page import CameraPage
from sequence import SequencePanel, SequenceRunner
from servo_panel import ServoPanel
from start_screen import StartScreen
from positions import PositionStore, replace_file
from positions_page import PositionsPage
from ui import ScrollColumn, bump_fonts

POLL_MS = 30
REPLY_TIMEOUT_MS = 1500
DISCONNECTED = "__DISCONNECTED__"
GUI_DIR = os.path.dirname(os.path.abspath(__file__))
# Before 2026-12-10 this folder was Test_Programs/machine_test/gui. A git pull moves the
# code, not this machine's own files (not in Git): they are moved over once, at start.
OLD_GUI_DIR = os.path.join(GUI_DIR, os.pardir, os.pardir, os.pardir, "Test_Programs",
                           "machine_test", "gui")
LOCAL_FILES = ("settings.json", "positions.json", "positions_history", "camera_images")


def move_old_local_files():
    import shutil
    moved = []
    for name in LOCAL_FILES:
        src, dst = os.path.join(OLD_GUI_DIR, name), os.path.join(GUI_DIR, name)
        if os.path.exists(src) and not os.path.exists(dst):
            try:
                shutil.move(src, dst)
                moved.append(name)
            except OSError:
                pass
    return moved


SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
SETTINGS_EXAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.example.json")
# every key used on some page (jog keys + one-press keys), letters in both cases
JOG_KEYS = sorted({k for _, _, _, b in PAGES for k in b}
                  | {k for acts in KEY_ACTIONS.values() for k in acts})
JOG_KEYS += [k.upper() for k in JOG_KEYS if len(k) == 1]
TEENSY_VID = 0x16C0                       # PJRC (Teensy) USB vendor id


def draw_dot(canvas: tk.Canvas, color: str):
    canvas.delete("all")
    canvas.create_oval(2, 2, 14, 14, fill=color, outline="")


class MachineGUI:
    def __init__(self, root: tk.Tk, start_screen=False):
        self.root = root
        root.title("Machine Test - Teensy 4.1")
        bump_fonts(root)                         # text a little bigger (ui.FONT_STEP)

        self.link = None
        self.stop_reader = threading.Event()
        self.lines: queue.Queue[str] = queue.Queue()
        self.got_reply = False
        self.wrong_fw_warned = False
        self.runners: list[SequenceRunner] = []
        self.master = None                       # MasterRunner while Main Control runs
        self.main_panel = None
        self.home_all_buttons: dict[str, ttk.Button] = {}    # page key -> "Home all" button
        self.home_all_vars: dict[str, tk.StringVar] = {}     # page key -> its status text
        self.home_runner = None                  # the running "Home all"
        self.jogging: dict[str, str] = {}        # keysym -> axis being jogged
        self.held: dict = {}                       # one-press keys held down -> pending after id
        self.jog_boxes = []                      # comboboxes where the jog keys still work
        self.panels: dict[str, AxisPanel] = {}
        self.servo_panels: dict[str, ServoPanel] = {}
        self.rod_panels: dict[str, RodPanel] = {}
        self.lid_panels: dict[str, LidPanel] = {}
        self.seq_panels: dict[str, SequencePanel] = {}
        self.save_after_id = None
        self.loading = True                      # don't save while the window is being built
        self.settings = self._load_settings()
        self.positions = PositionStore()         # named positions (gui/positions.json)
        self._seed_servo_positions()
        self.positions.listeners.append(
            lambda: [sp.refresh_positions() for sp in self.seq_panels.values()])
        size = self.settings.get("window_size")
        if isinstance(size, str) and "x" in size:
            try:
                root.geometry(size)
            except tk.TclError:
                pass

        pad = {"padx": 6, "pady": 3}
        self._build_connection(pad)
        self._build_safety(pad)
        self._build_controls(pad)
        self._build_pages(pad)
        self._build_log(pad)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=1)
        self._set_connected_ui(False)
        self.refresh_ports()
        self._restore_page_and_sequences()
        self.loading = False
        if os.path.exists(SETTINGS_FILE):
            self.log(f"Settings loaded from {os.path.basename(SETTINGS_FILE)}")
        else:
            self.log(f"First start on this machine: settings from "
                     f"{os.path.basename(SETTINGS_EXAMPLE) if self.settings else 'defaults'} "
                     f"({os.path.basename(SETTINGS_FILE)} is created when you change something)")

        for key in JOG_KEYS:
            root.bind_all(f"<KeyPress-{key}>", self.on_key_press)
            root.bind_all(f"<KeyRelease-{key}>", self.on_key_release)
        root.bind_all("<Escape>", lambda e: (self.stop_all(), "break")[1])
        root.bind("<FocusOut>", lambda e: root.after(50, self._check_focus))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(POLL_MS, self.poll_serial)
        # the LabBot start screen (launcher tick box "Start-GUI enabled", user 2026-12-07)
        self.start_screen = None
        self.log_listeners = []                  # e.g. the start screen's small log
        # Pause (start screen, user 2026-12-11): the runners finish the step they are in,
        # then wait here (their next step) until Continue; STOP ALL clears it
        self.paused = False
        self.pause_waiting = []
        if start_screen:
            ttk.Button(self.controls_frame, text="Back to start page",
                       command=lambda: self.start_screen.show()).pack(side="right", padx=10)
            self.start_screen = StartScreen(self)

    # ================================================================= layout
    def _build_connection(self, pad):
        f = ttk.LabelFrame(self.root, text="Connection")
        f.grid(row=0, column=0, sticky="ew", **pad)
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(f, textvariable=self.port_var, width=34, state="readonly")
        self.port_box.grid(row=0, column=0, **pad)
        self.b_refresh = ttk.Button(f, text="Refresh", command=self.refresh_ports)
        self.b_refresh.grid(row=0, column=1, **pad)
        self.connect_btn = ttk.Button(f, text="Connect", command=self.toggle_connection)
        self.connect_btn.grid(row=0, column=2, **pad)
        self.test_btn = ttk.Button(f, text="Test mode (no Teensy)", command=self.start_test_mode)
        self.test_btn.grid(row=0, column=3, **pad)
        self.status_dot = tk.Canvas(f, width=16, height=16, highlightthickness=0)
        self.status_dot.grid(row=0, column=4, padx=(10, 2))
        self.status_var = tk.StringVar()
        ttk.Label(f, textvariable=self.status_var, width=30).grid(row=0, column=5, sticky="w")
        self._set_status("Disconnected", "grey")

    def _build_safety(self, pad):
        self.safety_label = tk.Label(self.root, text="", font=("Segoe UI", 12, "bold"),
                                     fg="white", pady=4)
        self.safety_label.grid(row=1, column=0, sticky="ew", **pad)
        self._set_safety(None)

    def _build_controls(self, pad):
        f = ttk.Frame(self.root)
        f.grid(row=2, column=0, sticky="ew", **pad)
        self.controls_frame = f
        self.enable_var = tk.BooleanVar(value=False)
        self.c_enable = ttk.Checkbutton(f, text="Drivers enabled  (EN pin 13: ALL drivers)",
                                        variable=self.enable_var, command=self.on_enable)
        self.c_enable.pack(side="left")
        self.b_stop_all = tk.Button(f, text="■  STOP ALL  [Esc]", command=self.stop_all,
                                    bg="#d9534f", fg="white", font=("Segoe UI", 12, "bold"),
                                    activebackground="#c9302c", padx=14)
        self.b_stop_all.pack(side="left", padx=20)
        self.b_i2c = ttk.Button(f, text="I2C scan", command=lambda: self.send("I"))
        self.b_i2c.pack(side="left")
        self.i2c_var = tk.StringVar(value="")
        self.i2c_lbl = ttk.Label(f, textvariable=self.i2c_var, foreground="#555")
        self.i2c_lbl.pack(side="left", padx=6)
        ttk.Label(f, text="Hold a key to jog, release = stop.  Esc = stop all.",
                  foreground="#555").pack(side="right")

    def _build_pages(self, pad):
        self.nb = ttk.Notebook(self.root)
        self.nb.grid(row=3, column=0, sticky="nsew", **pad)
        self.page_keys = []
        for key, title, axes, _ in PAGES:
            page = ttk.Frame(self.nb)
            self.nb.add(page, text=f"  {title}  ")
            self.page_keys.append(key)
            if not axes:                                  # Main Control: sequence of sequences
                # two halves: the queue (Main Control) | sequence selection (by page)
                top = ttk.Frame(page)
                top.grid(row=0, column=0, sticky="w", padx=4, pady=(4, 0))
                self._home_all_button(top, key)
                self.main_panel = MainSequencePanel(page, self)
                self.main_panel.grid(row=1, column=0, sticky="nsew", padx=4, pady=4)
                self.seq_library = SequenceLibrary(page, self, self.main_panel)
                self.seq_library.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=4, pady=4)
                page.columnconfigure((0, 1), weight=1, uniform="half")
                page.rowconfigure(1, weight=1)
                # the Building Blocks page, right after Main Control (user, 2026-12-03)
                self.blocks_page = BlocksPage(self.nb, self)
                self.nb.add(self.blocks_page, text="  Building Blocks  ")
                self.page_keys.append("blocks")
                self.seq_panels["blocks"] = self.blocks_page.sp      # remembered like a page's
                continue
            # three equal columns: controls | sequence | positions (1/3 of the width each)
            page.columnconfigure((0, 1), weight=1, uniform="half")    # controls | sequence
            page.rowconfigure(0, weight=1)
            scroll = ScrollColumn(page)                 # scrolls if taller than the window
            scroll.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
            left = scroll.inner
            left.columnconfigure(0, weight=1)
            top = ttk.Frame(left)
            top.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
            self._home_all_button(top, key)
            row0 = 1
            cols = 1                    # panels stacked: the controls column is 1/3 wide
            for i, ax in enumerate(axes):
                p = AxisPanel(left, self, ax)
                p.grid(row=row0 + i // cols, column=i % cols, sticky="nsew", padx=3, pady=3)
                self.panels[ax] = p
            # angle servos (TUBE, GRIP) and timed rods (ROD) of this page, after the axes
            servos = [n for n, s in SERVOS.items() if s["page"] == key]
            rods = [n for n, r in RODS.items() if r["page"] == key]
            lids = [n for n, d in LIDS.items() if d["page"] == key]
            for j, name in enumerate(servos + rods + lids):
                i = len(axes) + j
                if name in LIDS:
                    sv = LidPanel(left, self, name)
                    self.lid_panels[name] = sv
                elif name in RODS:
                    sv = RodPanel(left, self, name)
                    self.rod_panels[name] = sv
                else:
                    sv = ServoPanel(left, self, name)
                    self.servo_panels[name] = sv
                sv.grid(row=row0 + i // cols, column=i % cols, sticky="nsew", padx=3, pady=3)
            scroll.fit_width()
            sp = SequencePanel(page, self, title, axes, servos=servos + rods + lids,
                               folder=SEQ_FOLDERS.get(key, ""))
            sp.grid(row=0, column=1, sticky="nsew", padx=4, pady=4)
            self.seq_panels[key] = sp
        # all named positions + default speeds: their own tab (sub-tab per machine page)
        self.positions_page = PositionsPage(self.nb, self)
        self.nb.add(self.positions_page, text="  Positions  ")
        self.page_keys.append("positions")
        # the station camera: line detection + tip analysis (camera_page.py, 2026-12-06)
        self.camera_page = CameraPage(self.nb, self)
        self.nb.add(self.camera_page, text="  Camera  ")
        self.page_keys.append("camera")
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self._on_tab_changed())
        # Clicking a tab gives the TAB BAR the keyboard focus, and its own Left/Right
        # bindings (switch tab) used to swallow the jog keys. The jog keys go to us first,
        # and after a tab change the focus goes back to the window.
        for key in JOG_KEYS:
            self.nb.bind(f"<KeyPress-{key}>", self.on_key_press)

    def _on_tab_changed(self):
        self.stop_jogs()
        self.schedule_save()
        self.root.after_idle(self._focus_window)

    def _focus_window(self):
        """Keyboard focus to the window itself (away from the tab bar or a field on the page
        that was left), so the new page's jog keys work at once."""
        try:
            self.root.focus_set()
        except tk.TclError:
            pass

    def _build_log(self, pad):
        f = ttk.LabelFrame(self.root, text="Log")
        f.grid(row=4, column=0, sticky="ew", **pad)
        self.log_box = tk.Text(f, height=5, state="disabled", font=("Consolas", 10))
        self.log_box.pack(fill="x", padx=4, pady=2)

    # ================================================================ helpers
    def bind_jog_keys(self, box):
        """Jog keys keep working while a speed dropdown has the focus."""
        self.jog_boxes.append(box)
        for key in ("Left", "Right", "Up", "Down"):
            box.bind(f"<KeyPress-{key}>", self.on_key_press)

    def _set_status(self, text, color):
        self.status_var.set(text)
        draw_dot(self.status_dot, color)

    def _set_safety(self, state):
        test = " (TEST MODE – simulated, no Teensy)" if self.link and self.link.is_test else ""
        if state is None:
            self.safety_label.config(text="Safety: unknown (not connected)", bg="#bbbbbb")
        elif state:
            self.safety_label.config(text="Safety OK – motor power (+24V SAFE) ON" + test,
                                     bg="#e69500" if test else "#2e8b57")
        else:
            self.safety_label.config(text="Safety OPEN – E-stop/door chain open, NO motor power "
                                          "(check J21 / J22 / J23)", bg="#d9534f")

    def _set_connected_ui(self, on):
        for p in (list(self.panels.values()) + list(self.servo_panels.values())
                  + list(self.rod_panels.values()) + list(self.lid_panels.values())):
            p.set_enabled(on)
        for w in [self.c_enable, self.b_stop_all, self.b_i2c] + list(self.home_all_buttons.values()):
            w.configure(state="normal" if on else "disabled")
        self.port_box.configure(state="disabled" if on else "readonly")
        self.test_btn.configure(state="disabled" if on else "normal")
        self.b_refresh.configure(state="disabled" if on else "normal")
        if not on:
            self._set_safety(None)

    def log(self, text):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        if int(self.log_box.index("end-1c").split(".")[0]) > 400:
            self.log_box.delete("1.0", "2.0")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")
        for listener in list(getattr(self, "log_listeners", ())):
            try:
                listener(text)
            except tk.TclError:
                pass

    def connected(self):
        return self.link is not None

    def current_page(self):
        try:
            return self.page_keys[self.nb.index(self.nb.select())]
        except (tk.TclError, IndexError):
            return None

    # =============================================================== settings
    def _load_settings(self):
        """settings.json is this machine's own file (not in Git). The first time it doesn't
        exist yet, start from settings.example.json (in Git); saving then creates it."""
        for path in (SETTINGS_FILE, SETTINGS_EXAMPLE):
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        return json.load(f)
                except (OSError, ValueError):
                    pass
        return {}

    def _seed_servo_positions(self):
        """Servo positions that were just created take the angles from the old preset boxes
        (settings.json servos.TUBE.open/close/load), so an edited angle isn't lost."""
        changed = False
        for servo, mapping in OLD_SERVO_PRESETS.items():
            old = self.settings.get("servos", {}).get(servo, {})
            lo, hi = SERVOS[servo]["min"], SERVOS[servo]["max"]
            for key, name in mapping.items():
                if (servo, name) not in self.positions.newly_seeded or key not in old:
                    continue
                try:
                    deg = int(float(old[key]))
                except (TypeError, ValueError):
                    continue
                e = self.positions._entry(servo, name)
                if e is not None and lo <= deg <= hi and e[1] != deg:
                    e[1] = deg
                    changed = True
        if changed or self.positions.newly_seeded or self.positions.renamed:
            self.positions.save()              # also remembers which default names were offered

    def axis_settings(self, name):
        mt = AXES[name].get("max_travel")
        s = dict(DEFAULT_AXIS_SETTINGS, limit=AXES[name]["limit"],
                 max="" if mt is None else str(mt))
        s.update(self.settings.get("axes", {}).get(name, {}))
        if units.is_mm(name) and s.get("unit") != "mm":
            # saved before the gantry used mm (or the step defaults): steps(/s) -> mm(/s), once
            for key in ("speed", "home_speed", "steps"):
                try:
                    v = units.from_steps(name, float(s[key]))
                except (KeyError, TypeError, ValueError):
                    continue
                s[key] = units.fmt(name, max(v, 1 / units.spm(name)))
            s["unit"] = "mm"
        return s

    def _restore_page_and_sequences(self):
        seqs = self.settings.get("sequences", {})
        for key, sp in self.seq_panels.items():
            state = seqs.get(key)
            if state is None:                 # first start after a page was merged/renamed
                for old in OLD_PAGE_KEYS.get(key, []):
                    if isinstance(seqs.get(old), dict) and seqs[old].get("rows"):
                        state = seqs[old]
                        self.log(f"Sequence of the old '{old}' page moved to '{key}'")
                        break
            sp.restore(state)
        if self.main_panel:
            self.main_panel.restore(self.settings.get("main_sequence"))
        page = self.settings.get("page")
        if page in self.page_keys:
            self.nb.select(self.page_keys.index(page))

    def schedule_save(self):
        """Save shortly after the last change (many changes in a row = one write)."""
        if self.loading:
            return
        if self.save_after_id:
            self.root.after_cancel(self.save_after_id)
        self.save_after_id = self.root.after(500, self.save_settings)

    def save_settings(self):
        if self.loading:
            return
        self.save_after_id = None
        self.settings["axes"] = {n: p.settings() for n, p in self.panels.items()}
        self.settings["servos"] = {n: p.settings() for n, p in self.servo_panels.items()}
        self.settings["rods"] = {n: p.settings() for n, p in self.rod_panels.items()}
        self.settings["lids"] = {n: p.settings() for n, p in self.lid_panels.items()}
        self.settings["page"] = self.current_page()
        if getattr(self, "camera_page", None) is not None:
            self.settings["camera"] = self.camera_page.settings()
        self.settings["sequences"] = {k: sp.state() for k, sp in self.seq_panels.items()}
        if self.main_panel:
            self.settings["main_sequence"] = self.main_panel.state()
        try:
            if self.root.state() == "normal":
                self.settings["window_size"] = (f"{self.root.winfo_width()}x"
                                                f"{self.root.winfo_height()}")
        except tk.TclError:
            pass
        # Write to a temp file first, then swap it in: a crash mid-write can't corrupt the file
        tmp = SETTINGS_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, indent=2)
            replace_file(tmp, SETTINGS_FILE)
        except OSError as exc:
            self.log(f"!! Could not save settings: {exc}")

    # ============================================================= connection
    def refresh_ports(self):
        # The Teensy first (USB vendor id 0x16C0, or a USB-ACM port on Linux), so a Pi's
        # own serial ports (/dev/ttyAMA0, /dev/ttyS0 ...) are never picked by mistake.
        def rank(p):
            if p.vid == TEENSY_VID:
                return 0
            if "ACM" in p.device or "usbmodem" in p.device:
                return 1
            return 2 if p.vid else 3                          # other USB, then built-in UARTs
        found = sorted(serial.tools.list_ports.comports(), key=rank)
        ports = [f"{p.device} - {p.description}" for p in found]
        self.port_box["values"] = ports
        if ports and self.port_var.get() not in ports:
            last = self.settings.get("port")                 # the port used last time, if present
            match = [p for p in ports if p.split(" - ")[0] == last]
            self.port_var.set(match[0] if match else ports[0])
        elif not ports:
            self.port_var.set("")

    def toggle_connection(self):
        if self.link:
            self.disconnect("Disconnected")
        else:
            self.connect()

    def connect(self):
        choice = self.port_var.get()
        if not choice:
            if messagebox.askyesno("No port",
                                   "No COM port found (is the Teensy plugged in?).\n\n"
                                   "Start in TEST MODE instead (simulated, no Teensy)?"):
                self.start_test_mode()
            return
        port = choice.split(" - ")[0]
        try:
            link = SerialLink(port)
        except serial.SerialException as exc:
            if messagebox.askyesno("Could not connect",
                                   f"Could not open {port}:\n{exc}\n\n"
                                   "Is another program (Serial Monitor, another GUI) using it?\n\n"
                                   "Start in TEST MODE instead (simulated, no Teensy)?"):
                self.start_test_mode()
            return
        self.settings["port"] = port
        self.schedule_save()
        self._start(link)
        self.root.after(REPLY_TIMEOUT_MS, self._check_reply)

    def start_test_mode(self):
        if self.link:
            return
        self._start(SimLink())

    def _start(self, link):
        self.link = link
        self.got_reply = False
        self.wrong_fw_warned = False
        self.stop_reader.clear()
        threading.Thread(target=self._reader_loop, args=(link,), daemon=True).start()
        test = link.is_test
        self._set_status("TEST MODE (simulated)" if test else f"Connected ({link.port})",
                         "orange" if test else "green")
        self.root.title("Machine Test - " + ("TEST MODE (no Teensy)" if test else "Teensy 4.1"))
        self.connect_btn.configure(text="Disconnect")
        self._set_connected_ui(True)
        self.log("Started TEST MODE (simulation)" if test else f"Connected to {link.port}")
        # Known state: drivers OFF, firmware settings = GUI settings
        self.enable_var.set(False)
        self.send("E 0")
        for p in list(self.panels.values()) + list(self.lid_panels.values()):
            p.send_settings()
        self.send("STATUS")

    def _check_reply(self):
        if self.link and not self.link.is_test and not self.got_reply:
            self._set_status("No reply!", "orange")
            self.log("!! No reply from the Teensy. Is the Machine_gui firmware uploaded?")
            if messagebox.askyesno("No reply from Teensy",
                                   f"The port ({self.link.port}) is open, but the Teensy does not "
                                   "answer.\n\nCheck:\n"
                                   "• Is it the Teensy's port? (Raspberry Pi: /dev/ttyACM0, not "
                                   "/dev/ttyAMA… or /dev/ttyS…; Windows: the COM port of the "
                                   "'USB Serial' device)\n"
                                   "• Is the Machine_gui firmware uploaded?\n\n"
                                   "Disconnect and start in TEST MODE instead?"):
                self.disconnect("Disconnected")
                self.start_test_mode()

    def disconnect(self, status):
        self.stop_reader.set()
        for r in list(self.runners):
            r.abort("Stopped: disconnected")
        self.jogging.clear()
        for p in self.panels.values():
            p.homed = None                            # unknown until connected again
        for arc in list(self.positions.rotor):        # the centrifuge rotor: Index again
            self.positions.set_rotor(arc, None)
        if self.link:
            self.link.close()
        self.link = None
        self.connect_btn.configure(text="Connect")
        self.root.title("Machine Test - Teensy 4.1")
        self._set_connected_ui(False)
        self._set_status(status, "grey" if status == "Disconnected" else "red")
        self.log(status)

    # ============================================================= serial I/O
    def _reader_loop(self, link):
        while not self.stop_reader.is_set():
            try:
                line = link.readline()
            except ConnectionError:
                if not self.stop_reader.is_set():
                    self.lines.put(DISCONNECTED)
                return
            if line:
                self.lines.put(line)

    def poll_serial(self):
        try:
            while True:
                line = self.lines.get_nowait()
                if line == DISCONNECTED:
                    if self.link:
                        self.disconnect("Connection lost")
                        messagebox.showerror("Connection lost", "The Teensy stopped responding (unplugged?).")
                    continue
                self.got_reply = True
                self.handle_line(line)
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self.poll_serial)

    def handle_line(self, line):
        words = line.split()
        if not words:
            return
        head = words[0]
        if head in self.panels:
            self.panels[head].handle(words[1:])
            for r in list(self.runners):
                r.on_reply(head, words[1:])
            if len(words) > 1 and words[1] == "POS":
                return                            # too many to log
        elif head in self.servo_panels or head in self.rod_panels or head in self.lid_panels:
            (self.servo_panels.get(head) or self.rod_panels.get(head)
             or self.lid_panels[head]).handle(words[1:])
            for r in list(self.runners):
                r.on_reply(head, words[1:])
        elif head == "SAFETY":
            self._set_safety(line.endswith("1"))
        elif head == "I2C":
            found = line[3:].strip()
            ok = "0x20" in found
            self.i2c_var.set("MCP23017 (0x20) answers ✔" if ok else f"I2C: {found}  ✖ endstop chip missing")
            self.i2c_lbl.configure(foreground="#555" if ok else "#c9302c")
        elif head == "SYS" and "endstops unavailable" in line:
            self.i2c_var.set("⚠ ENDSTOPS OFFLINE (MCP23017 not answering): no homing, no switch "
                             "protection")
            self.i2c_lbl.configure(foreground="#c9302c")
        elif head == "SYS" and "endstops available" in line:
            self.i2c_var.set("Endstops back online ✔")
            self.i2c_lbl.configure(foreground="#2e8b57")
        elif head in ("OK", "ERR", "SEL", "POS", "DONE") or line.startswith("error:"):
            self._wrong_firmware()
        self.log(f"<< {line}")

    def _wrong_firmware(self):
        if self.wrong_fw_warned:
            return
        self.wrong_fw_warned = True
        self._set_status("Wrong firmware!", "orange")
        self.log("!! The Teensy runs OTHER firmware (e.g. pcb_test). "
                 "Upload Programs/Machine_gui/firmware.")
        messagebox.showwarning("Wrong firmware on the Teensy",
                               "The Teensy answers, but in a different protocol (probably the "
                               "pcb_test firmware or another program).\n\n"
                               "Close this GUI, upload Programs/Machine_gui/firmware, "
                               "and connect again.")

    def send(self, cmd) -> bool:
        if not self.link:
            return False
        try:
            self.link.write(cmd)
        except ConnectionError:
            self.disconnect("Connection lost")
            messagebox.showerror("Connection lost", "Could not send to the Teensy (unplugged?).")
            return False
        self.log(f">> {cmd}")
        return True

    # =============================================================== commands
    def on_enable(self):
        self.send(f"E {1 if self.enable_var.get() else 0}")

    def hold_if_paused(self, resume):
        """A runner's next step: held while paused (True), else False (go on)."""
        if not self.paused:
            return False
        self.pause_waiting.append(resume)
        if len(self.pause_waiting) == 1:
            self.log("Paused: the machine waits (press Continue)")
        return True

    def set_paused(self, on):
        if on == self.paused:
            return
        self.paused = on
        if on:
            self.log("Pause: the current step is finished first")
            return
        waiting, self.pause_waiting = self.pause_waiting, []
        self.log("Continue")
        for resume in waiting:
            resume()                               # a stopped runner does nothing

    def stop_all(self):
        self.paused, self.pause_waiting = False, []
        for r in list(self.runners):
            r.abort("Stopped: STOP ALL")
        self.jogging.clear()
        self.send("STOP")
        for v in self.home_all_vars.values():
            v.set("")

    def add_runner(self, r):
        self.runners.append(r)

    def remove_runner(self, r):
        if r in self.runners:
            self.runners.remove(r)

    def _home_all_button(self, parent, key):
        """The "Home all" button + status of one page (axes from PAGE_HOME_ORDER)."""
        order = PAGE_HOME_ORDER.get(key, [])
        if not order:
            return
        if key == "main":                      # the whole machine: too long to list it all
            label = "⌂ Home ALL  (Z + collector first, then everything else)"
        else:
            label = f"⌂ Home all  ({home_order_text(order)})"
        b = ttk.Button(parent, text=label, command=lambda k=key: self.home_all(k))
        b.pack(side="left", padx=(20 if key == "gantry" else 0, 10))
        var = tk.StringVar(value="")
        ttk.Label(parent, textvariable=var, foreground="#555").pack(side="left")
        self.home_all_buttons[key] = b
        self.home_all_vars[key] = var

    def home_all(self, key="gantry"):
        """Home the page's axes step by step (PAGE_HOME_ORDER: the axes of one step home
        together), each at its panel's Home speed."""
        if self.master:
            messagebox.showwarning("Home all", "Main Control is running. Stop it first.")
            return
        if self.home_runner and self.home_runner.running:
            messagebox.showwarning("Home all", "A Home all is already running.")
            return
        order = PAGE_HOME_ORDER[key]
        rows, bad = home_rows(order, self.home_speed)
        if bad:
            messagebox.showwarning("Home all", f"Check the Home speed of {bad} (its panel).")
            return
        if key == "main" and not messagebox.askokcancel("Home ALL", HOME_ALL_CHECK):
            return                                   # the same check as Main Control's PAUSE
        var = self.home_all_vars[key]
        self.home_runner = SequenceRunner(       # same step = home together
            self, rows,
            on_step=lambda gi, step, grp, rep: var.set(
                f"Homing {' + '.join(r['axis'] for r in grp)}…  ({gi + 1}/{len(order)})"),
            on_finish=lambda msg, ok: var.set("All homed ✔" if ok else msg))
        self.home_runner.start()

    def home_speed(self, ax):
        """The Home speed in that axis' panel, in its unit (mm/s or steps/s), or None."""
        v = units.number(ax, self.panels[ax].home_speed_var.get())
        return v if units.speed_ok(ax, v) else None

    # =============================================================== keyboard
    def _key_page(self):
        page = self.current_page()
        if page == "positions":          # the Positions tab uses the keys of its open sub-tab
            page = self.positions_page.current_key()
        return page

    def _key_target(self, keysym):
        page = self._key_page()
        for key, _, _, bindings in PAGES:
            if key == page and keysym in bindings:
                return bindings[keysym]
        return None

    def _key_action(self, device, action):
        """One-press key: servo to a named position, rod extend/retract, lid open/close."""
        if device in self.servo_panels:
            self.servo_panels[device].go_position(action)
        elif device in self.rod_panels:
            self.rod_panels[device].run(action)
        elif device in self.lid_panels:
            self.lid_panels[device].run(action)

    def _key_elsewhere(self, w):
        """True if the key goes to another window (a Save/Load file dialog, Add new…, a
        message box) or to a widget Tk made itself: then the keys are for typing there.
        (The Linux file dialog's name field is a Tcl-only widget, so it isn't an Entry here.)"""
        if not isinstance(w, tk.Misc):
            return True
        try:
            return w.winfo_toplevel() is not self.root
        except (KeyError, tk.TclError):
            return True

    def _on_positions_tab(self, w):
        """True if the widget is on the Positions tab (its lists: arrows jog, not select)."""
        pp = getattr(self, "positions_page", None)
        return pp is not None and str(w).startswith(str(pp) + ".")

    def on_key_press(self, event):
        keysym = event.keysym.lower() if len(event.keysym) == 1 else event.keysym
        w = event.widget
        if self._key_elsewhere(w):
            return None
        if self.start_screen is not None and self.start_screen.visible:
            return None                               # no jogging from the start screen
        on_pos = self._on_positions_tab(w)
        if isinstance(w, ttk.Treeview) and len(keysym) > 1 and not on_pos:
            return None                               # arrows move the table selection
        if isinstance(w, (tk.Entry, ttk.Entry, ttk.Spinbox)):
            # Positions tab: its fields only take numbers, so a letter key there is a jog /
            # one-press key (clicking a value field must not switch the keys off); the
            # arrows still move the cursor in the field
            if on_pos and len(keysym) == 1:
                pass
            elif w not in self.jog_boxes or len(keysym) == 1:
                return None                           # typing in a field
        if not self.link:
            return None
        action = KEY_ACTIONS.get(self._key_page(), {}).get(keysym)
        target = self._key_target(keysym)
        if action is None and target is None:
            return None
        if w in self.jog_boxes or (on_pos and isinstance(
                w, (tk.Entry, ttk.Entry, ttk.Spinbox, ttk.Treeview))):
            self.root.focus_set()                     # the next keys (arrows too) jog as well
        if action is not None:
            # held key: Windows repeats the press, Linux repeats press + release; only the
            # first press counts, and a release is final after a short pause
            if keysym in self.held:
                if self.held[keysym]:
                    self.root.after_cancel(self.held[keysym])
                    self.held[keysym] = None
                return "break"
            self.held[keysym] = None
            self._key_action(*action)
            return "break"
        if keysym in self.jogging:
            return "break"                            # Windows auto-repeat
        axis, direction = target
        self.panels[axis].run(direction)
        self.jogging[keysym] = axis
        return "break"

    def on_key_release(self, event):
        keysym = event.keysym.lower() if len(event.keysym) == 1 else event.keysym
        if keysym in self.held:
            if self.held[keysym]:
                self.root.after_cancel(self.held[keysym])
            self.held[keysym] = self.root.after(150, lambda k=keysym: self.held.pop(k, None))
        axis = self.jogging.pop(keysym, None)
        if axis:
            self.send(f"{axis} S")

    def stop_jogs(self):
        for axis in set(self.jogging.values()):
            self.send(f"{axis} S")
        self.jogging.clear()

    def _check_focus(self):
        if self.jogging and self.root.focus_get() is None:
            self.stop_jogs()                          # window lost focus while a key was held

    def on_close(self):
        if getattr(self, "camera_page", None) is not None:
            self.camera_page.close()
        if self.link:
            self.send("STOP")
            self.send("E 0")
            self.disconnect("Disconnected")
        if self.save_after_id:
            self.root.after_cancel(self.save_after_id)
        try:
            self.save_settings()
        finally:
            self.root.destroy()


if __name__ == "__main__":
    MOVED = move_old_local_files()          # before the settings / positions are read
    if MOVED:
        print("Moved from the old folder Test_Programs/machine_test/gui:", ", ".join(MOVED))
    root = tk.Tk()
    # --start-screen: open on the LabBot login / start screen (launcher tick box)
    gui = MachineGUI(root, start_screen="--start-screen" in sys.argv[1:])
    root.mainloop()
