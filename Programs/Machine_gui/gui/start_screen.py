"""
start_screen.py -- the LabBot start screen INSIDE Machine control (machine_gui.py), 2026-12-07.

Shown when Machine control is started with --start-screen (the launcher's tick box
"Start-GUI enabled"); without it Machine control opens as before. Same program, same Teensy
connection: Start runs the full run itself in Main Control.

1. Log in: "user" / 1234 or "admin" / 1234 (a demo login, NOT security: the passwords are in
   this file). "user" only sees this screen; "admin" can open the normal tabs (button
   "Admin control", user 2026-12-11; was "Machine control"); from there the button
   "Back to start page" comes back here.
2. One screen: what is loaded.
   - Four tube trays. The 2 LEFT columns hold the 12 sample tubes (tubes 25-36, half-filled
     circles); the other 24 are empty tubes (open circles). Sample tube 24+k works with the
     empty tubes k and 12+k (user: 25 -> 13 and 1, 36 -> 24 and 12): same row.
     "Full tray filled" ticked = all 12, unticked = none; click sample tubes off / on at any
     time (the box is ticked only while all 12 are chosen). Only the NUMBER of tubes matters
     (Main Control runs tube 1..n in order), so the ticked tubes are always the first ones:
     clicking tube k makes tubes 1..k-1 (if k was on) or 1..k (if it was off) the ticked ones.
     An unticked sample tube greys out its 2 empty tubes too.
   - Two pipette tip trays, chosen the same way: "Full tray filled" = all 96, click tip k =
     tips 1..k-1 (if k was there) or 1..k (if not). Every tube needs TIPS_PER_TUBE tips: the
     tips that will be used (the first ones, tray 1 first) are coloured in with bold numbers,
     the other ones pale; when there are not enough, the places of the missing ones are RED.
   - The final tray: a box in "Before you start, check" (user, 2026-12-11: no tray card).
   - Right: the camera (user, 2026-12-11): a live view and the last picture of the run (the
     liquid line / surface / tip analysis, with its drawing; CameraPage.last_shot).
   The layout and the numbers come from axes.DEFAULT_GROUPS + positions.grid_cell: the same
   as on the Positions tab.
3. Start: checks (at least 1 tube, enough tips, the START_CHECKS boxes ticked), the FULL_RUN
   files must exist; then: connect (if not connected yet), drivers on,
   Main Control gets one RUN row per FULL_RUN file (Step_4, 5, 6, 7 in that order, user
   2026-12-07) with Tubes = n, and Main Control's Run (its own Check, PAUSE dialogs,
   centrifuge balance question). The files are only NAMED: Main Control reads them when it
   runs, so a change in e.g. Step_5 is always used. The screen shows Main Control's
   progress and has a STOP button (= STOP ALL). The jog keys are off while this screen is
   shown. Pause (user, 2026-12-11): the moves going on are finished, then the machine waits
   before its next step until Continue (MachineGUI.set_paused / hold_if_paused).
   Start always runs all of Step 4-7 (user, 2026-12-11: the step tick boxes and the
   Show buttons were removed; the show files can still be run from Main Control).
"""

import os
import time
import tkinter as tk
from tkinter import messagebox, ttk

from axes import DEFAULT_GROUPS
from camera_page import MISSING as CAMERA_MISSING
from camera_page import ImageView
from positions import grid_cell, grid_size

HERE = os.path.dirname(os.path.abspath(__file__))
SEQ = os.path.join(HERE, "sequences")
# what Start runs (user, 2026-12-07): these Main Control files, one after the other. Names
# relative to sequences/; found without caring about upper / lower case (step_6.csv)
STEPS = ("Step_4", "Step_5", "Step_6", "Step_7")
FULL_RUN = [f"main_sequences/Final sequences/{n}.csv" for n in STEPS]
LIVE_MS = 150               # the start screen's live camera view
LOG_LINES = 5               # the small log: lines shown / kept
LOG_KEEP = 300


def find_file(rel):
    """The file as it is on disk (its own upper / lower case), relative to sequences/, or
    None. Linux (the Pi) cares about case: Step_6 vs step_6."""
    if os.path.isfile(os.path.join(SEQ, rel)):
        return rel
    folder, name = os.path.split(rel)
    try:
        for f in os.listdir(os.path.join(SEQ, folder)):
            if f.lower() == name.lower():
                return f"{folder}/{f}"
    except OSError:
        pass
    return None

# demo logins (user, 2026-12-06): NOT secure, just who may open the normal tabs
USERS = {"user": "1234", "admin": "1234"}
ADMINS = {"admin"}

# ticked before Start (user, 2026-12-06): the check asked before Home ALL
# (axes.HOME_ALL_CHECK), one box per item; Start unticks them again
START_CHECKS = [
    "No tube in the gripper",
    "No tip on the pipette",
    "No tubes left in the stations",
    "Final tray in place",
]

TUBE_TRAYS = 4
SAMPLES = 12                # sample tubes per tray: tubes 25-36 (the 2 left columns)
SAMPLE_FIRST = 25
TIPS_PER_TUBE = 4           # user, 2026-12-07 (Step_5 + Step_7: 2 + 2)
TIPS_PER_TRAY = 96

GREY = "#c8c8c8"
GREY_TEXT = "#b0b0b0"
COLOURS = {                 # kind -> (outline, fill)
    "sample": ("#1f5fa8", "#8cbcec"),
    "empty": ("#555555", ""),
    "tip": ("#8a6d00", "#f3d36b"),          # will be used
    "spare": ("#b9a24a", "#fbf3d5"),        # there, not needed
    "short": ("#c0392b", "#f5b7b1"),        # needed but not there (red)
    "well": ("#555555", ""),
}


def group(name):
    g = dict(DEFAULT_GROUPS[name])
    g.setdefault("start", 1)
    return g


def sample_of(n):
    """Tube number -> its sample index k (1-12): sample 24+k, empties k and 12+k."""
    if n >= SAMPLE_FIRST:
        return n - (SAMPLE_FIRST - 1)
    return n if n <= SAMPLES else n - SAMPLES


class TrayCard(ttk.LabelFrame):
    """A tray: a tick box and a canvas with numbered circles (grey while unticked).
    kind(n) -> the colour kind of number n, or None = greyed out."""

    def __init__(self, parent, title, group_name, tick_text, on_change):
        super().__init__(parent, text=title, padding=4)
        self.g = group(group_name)
        self.on_change = on_change
        self.var = tk.BooleanVar(value=False)
        ttk.Checkbutton(self, text=tick_text, variable=self.var,
                        command=self.ticked).pack(anchor="w")
        self.canvas = tk.Canvas(self, bg="white", highlightthickness=0, width=160, height=160)
        self.canvas.pack(fill="both", expand=True, pady=(4, 0))
        self.canvas.bind("<Configure>", lambda e: self.draw())
        self.geo = None

    @property
    def on(self):
        return bool(self.var.get())

    def numbers(self):
        return range(self.g["start"], self.g["start"] + self.g["count"])

    def ticked(self):
        self.on_change()

    def kind(self, n):
        return None

    def _geometry(self):
        c = self.canvas
        w, h = max(c.winfo_width(), 20), max(c.winfo_height(), 20)
        rows, cols = grid_size(self.g)
        cell = min(w / cols, h / rows)
        return cell, (w - cell * cols) / 2, (h - cell * rows) / 2

    def number_at(self, x, y):
        cell, x0, y0 = self._geometry()
        for n in self.numbers():
            row, col = grid_cell(self.g, n)
            cx, cy = x0 + (col + 0.5) * cell, y0 + (row + 0.5) * cell
            if (x - cx) ** 2 + (y - cy) ** 2 <= (cell * 0.45) ** 2:
                return n
        return None

    def draw(self):
        c = self.canvas
        c.delete("all")
        cell, x0, y0 = self._geometry()
        r = cell * 0.42
        size = int(cell * 0.32)
        for n in self.numbers():
            row, col = grid_cell(self.g, n)
            cx, cy = x0 + (col + 0.5) * cell, y0 + (row + 0.5) * cell
            box = (cx - r, cy - r, cx + r, cy + r)
            kind = self.kind(n)
            line, fill = COLOURS[kind] if kind else (GREY, "")
            if kind == "sample":                     # half filled: the liquid
                c.create_arc(*box, start=180, extent=180, style="chord", fill=fill,
                             outline="")
                c.create_oval(*box, outline=line, width=2)
            else:
                c.create_oval(*box, outline=line, fill=fill, width=2 if cell > 20 else 1)
            fs = max(6, int(size * 0.8)) if n >= 100 else size   # 3 digits: a bit smaller
            if fs >= 6:
                font = (("TkDefaultFont", fs, "bold") if kind in ("tip", "short")
                        else ("TkDefaultFont", fs))
                c.create_text(cx, cy, text=str(n), font=font,
                              fill="#202020" if kind else GREY_TEXT)


class TubeTrayCard(TrayCard):
    """Tube tray: tick = all 12 sample tubes; click a sample tube to change how many."""

    def __init__(self, parent, title, on_change):
        super().__init__(parent, title, "Tray tube position", "Full tray filled", on_change)
        self.count = 0                       # sample tubes ticked: always tubes 25..24+count
        self.canvas.bind("<Button-1>", self.click)

    def ticked(self):
        self.count = SAMPLES if self.on else 0
        self.draw()
        self.on_change()

    def click(self, event):
        n = self.number_at(event.x, event.y)
        if n is None or n < SAMPLE_FIRST:
            return                           # only the sample tubes can be clicked
        k = sample_of(n)
        self.count = k - 1 if k <= self.count else k
        self.var.set(self.count == SAMPLES)  # the box = "all of them" (user, 2026-12-06)
        self.draw()
        self.on_change()

    def kind(self, n):
        if sample_of(n) > self.count:
            return None
        return "sample" if n >= SAMPLE_FIRST else "empty"


class TipTrayCard(TrayCard):
    """Tip tray: a tick = a full tray; click a tip to take it out / put it back. The tips
    the run will use are coloured in (bold number), the others that are there are pale."""

    def __init__(self, parent, k, on_change):
        start = 1 + TIPS_PER_TRAY * k
        super().__init__(parent, f"Pipette tips {k + 1}  ({start}-{start + TIPS_PER_TRAY - 1})",
                         f"Pipette tip tray {k + 1}", "Full tray filled", on_change)
        self.count = 0                       # tips there: always the first `count` numbers
        self.used = set()
        self.short = set()                   # needed but not there: red
        self.canvas.bind("<Button-1>", self.click)

    @property
    def present(self):
        return set(range(self.g["start"], self.g["start"] + self.count))

    def ticked(self):
        self.count = self.g["count"] if self.on else 0
        self.on_change()                     # the app works out the used tips and redraws

    def click(self, event):
        n = self.number_at(event.x, event.y)
        if n is None:
            return
        k = n - self.g["start"] + 1          # like the tubes: only how many counts
        self.count = k - 1 if k <= self.count else k
        self.var.set(self.count == self.g["count"])     # the box = "all of them"
        self.on_change()

    def kind(self, n):
        if n in self.short:
            return "short"
        if n not in self.present:
            return None
        return "tip" if n in self.used else "spare"


class StartScreen(ttk.Frame):
    """Lies over the whole Machine control window (place); app = the MachineGUI."""

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.root = app.root
        style = ttk.Style(self.root)
        style.configure("Title.TLabel", font=("TkDefaultFont", 22, "bold"))
        style.configure("Head.TLabel", font=("TkDefaultFont", 13, "bold"))
        style.configure("Big.TButton", font=("TkDefaultFont", 13, "bold"), padding=8)
        self.user = None
        self.frame = None
        self.check_vars = []
        self.live_view = self.shot_view = None
        self.shot_seen = -1
        self.cam_state = None
        self.show()
        self.show_login()
        self._tick()
        self._live_tick()

    # ------------------------------------------------------------- shown / hidden
    @property
    def visible(self):
        return bool(self.place_info())

    def show(self):
        self.app.stop_jogs()
        self.place(x=0, y=0, relwidth=1, relheight=1)
        self.lift()
        self.root.title("LabBot")

    def hide(self):
        """Admin: to the normal Machine control tabs."""
        self.place_forget()
        self.root.title("Machine Test - " + ("TEST MODE (no Teensy)" if self.app.link
                                             and self.app.link.is_test else "Teensy 4.1"))
        self.root.focus_set()

    def _swap(self, frame):
        if self.frame is not None:
            self.frame.destroy()
        self.frame = frame

    # ------------------------------------------------------------- login
    def show_login(self):
        self.user = None
        f = ttk.Frame(self, padding=30)
        self._swap(f)
        f.pack(expand=True)
        ttk.Label(f, text="LabBot", style="Title.TLabel").grid(row=0, column=0, columnspan=2,
                                                               pady=(0, 4))
        ttk.Label(f, text="DNA extraction robot - please log in").grid(
            row=1, column=0, columnspan=2, pady=(0, 18))
        self.user_var = tk.StringVar()
        self.pass_var = tk.StringVar()
        ttk.Label(f, text="User name").grid(row=2, column=0, sticky="e", padx=6, pady=6)
        self.user_entry = ttk.Entry(f, textvariable=self.user_var, width=24)
        self.user_entry.grid(row=2, column=1, pady=6)
        ttk.Label(f, text="Password").grid(row=3, column=0, sticky="e", padx=6, pady=6)
        pw = ttk.Entry(f, textvariable=self.pass_var, show="*", width=24)
        pw.grid(row=3, column=1, pady=6)
        ttk.Button(f, text="Log in", style="Big.TButton", command=self.login).grid(
            row=4, column=0, columnspan=2, pady=(14, 4))
        self.login_msg = tk.StringVar()
        ttk.Label(f, textvariable=self.login_msg, foreground="#c0392b").grid(
            row=5, column=0, columnspan=2)
        for w in (self.user_entry, pw):
            w.bind("<Return>", lambda e: self.login())
        self.user_entry.focus_set()

    def login(self):
        name = self.user_var.get().strip().lower()
        if USERS.get(name) != self.pass_var.get():
            self.login_msg.set("Wrong user name or password")
            self.pass_var.set("")
            return
        self.user = name
        self.show_main()

    def log_out(self):
        if self.running():
            messagebox.showwarning("LabBot", "The run is still going. Press STOP first.")
            return
        self.show_login()

    # ------------------------------------------------------------- main screen
    def show_main(self):
        f = ttk.Frame(self, padding=8)
        self._swap(f)
        f.pack(fill="both", expand=True)
        f.columnconfigure(0, weight=1)

        top = ttk.Frame(f)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="LabBot", style="Title.TLabel").pack(side="left")
        self.conn_var = tk.StringVar()
        self.conn_lbl = tk.Label(top, textvariable=self.conn_var, font=("TkDefaultFont", 11, "bold"),
                                 fg="white", padx=8, pady=2)
        self.conn_lbl.pack(side="left", padx=16)
        ttk.Button(top, text="Log out", command=self.log_out).pack(side="right", padx=4)
        if self.user in ADMINS:
            ttk.Button(top, text="Admin control", style="Big.TButton",
                       command=self.hide).pack(side="right", padx=4)
        ttk.Label(top, text=f"Logged in as {self.user}", foreground="#555").pack(
            side="right", padx=12)

        ttk.Label(f, text="Tick what is loaded. Click sample tubes to choose how many "
                          f"({TIPS_PER_TUBE} pipette tips per tube; click tips the same way).",
                  style="Head.TLabel").grid(row=1, column=0, sticky="w", pady=(10, 2))

        # left: the trays (tube trays over the tip trays) | right: the camera (user, 2026-12-11)
        body = ttk.Frame(f)
        body.grid(row=2, column=0, sticky="nsew")
        f.rowconfigure(2, weight=1)
        body.columnconfigure(0, weight=3, uniform="body")
        body.columnconfigure(1, weight=2, uniform="body")
        body.rowconfigure(0, weight=1)
        trays = ttk.Frame(body)
        trays.grid(row=0, column=0, sticky="nsew")
        trays.columnconfigure(0, weight=1)
        trays.rowconfigure(0, weight=2)
        trays.rowconfigure(1, weight=3)

        tubes = ttk.Frame(trays)
        tubes.grid(row=0, column=0, sticky="nsew")
        self.tube_cards = []
        for k in range(TUBE_TRAYS):
            card = TubeTrayCard(tubes, f"Tube tray {k + 1}", self.update_all)
            card.grid(row=0, column=k, sticky="nsew", padx=3, pady=3)
            tubes.columnconfigure(k, weight=1, uniform="tube")
            self.tube_cards.append(card)
        tubes.rowconfigure(0, weight=1)

        lower = ttk.Frame(trays)
        lower.grid(row=1, column=0, sticky="nsew")
        self.tip_cards = []
        for k in range(2):
            card = TipTrayCard(lower, k, self.update_all)
            card.grid(row=0, column=k, sticky="nsew", padx=3, pady=3)
            lower.columnconfigure(k, weight=1, uniform="lower")
            self.tip_cards.append(card)
        lower.rowconfigure(0, weight=1)

        self._build_camera(body)

        checks = ttk.LabelFrame(f, text="Before you start, check", padding=(8, 2))
        checks.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        self.check_vars = []
        for text in START_CHECKS:
            v = tk.BooleanVar(value=False)
            ttk.Checkbutton(checks, text=text, variable=v).pack(side="left", padx=(0, 24))
            self.check_vars.append(v)

        bottom = ttk.Frame(f)
        bottom.grid(row=6, column=0, sticky="ew", pady=(6, 0))
        self.summary_var = tk.StringVar()
        self.summary_lbl = ttk.Label(bottom, textvariable=self.summary_var, style="Head.TLabel")
        self.summary_lbl.pack(side="left")
        self.stop_btn = tk.Button(bottom, text="STOP", command=self.app.stop_all, bg="#d9534f",
                                  fg="white", font=("TkDefaultFont", 14, "bold"), padx=24,
                                  activebackground="#c9302c")
        self.stop_btn.pack(side="right", padx=(8, 0))
        self.pause_btn = ttk.Button(bottom, text="Pause", style="Big.TButton",
                                    command=self.toggle_pause, state="disabled")
        self.pause_btn.pack(side="right", padx=(8, 0))
        self.start_btn = ttk.Button(bottom, text="Start", style="Big.TButton", command=self.start)
        self.start_btn.pack(side="right")

        # what the machine is doing: Main Control's current step | a small log (user,
        # 2026-12-11): Machine control's log without the serial traffic (<< / >>)
        info = ttk.Frame(f)
        info.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        info.columnconfigure(0, weight=1, uniform="info")
        info.columnconfigure(1, weight=1, uniform="info")
        run = ttk.LabelFrame(info, text="Now", padding=(8, 2))
        run.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.now_lbl = ttk.Label(run, textvariable=self.app.main_panel.status_var,
                                 justify="left", wraplength=560)
        self.now_lbl.pack(anchor="w", fill="x")
        run.bind("<Configure>", lambda e: self.now_lbl.configure(
            wraplength=max(200, e.width - 20)))
        logf = ttk.LabelFrame(info, text="Log", padding=(4, 2))
        logf.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.log_box = tk.Text(logf, height=LOG_LINES, wrap="word", state="disabled",
                               font=("TkDefaultFont", 9), relief="flat", bg="#f7f7f7")
        sb = ttk.Scrollbar(logf, command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_box.pack(side="left", fill="both", expand=True)
        if self.add_log not in self.app.log_listeners:
            self.app.log_listeners.append(self.add_log)
        self.update_all()

    def add_log(self, text):
        """A line of Machine control's log (not the serial traffic) -> the small log."""
        if text.startswith(("<<", ">>")):
            return
        box = getattr(self, "log_box", None)
        if box is None or not box.winfo_exists():
            return
        box.configure(state="normal")
        box.insert("end", time.strftime("%H:%M:%S  ") + text + "\n")
        if int(box.index("end-1c").split(".")[0]) > LOG_KEEP:
            box.delete("1.0", "2.0")
        box.see("end")
        box.configure(state="disabled")

    # ------------------------------------------------------------- camera (right side)
    def _build_camera(self, parent):
        """The live view and the last picture of the run (user, 2026-12-11)."""
        cam = ttk.LabelFrame(parent, text="Camera", padding=4)
        cam.grid(row=0, column=1, sticky="nsew", padx=(6, 3), pady=3)
        cam.columnconfigure(0, weight=1)
        self.shot_seen = -1
        self.cam_state = None
        if CAMERA_MISSING or getattr(self.app, "camera_page", None) is None:
            ttk.Label(cam, text="No camera software on this computer"
                      + (f" ({CAMERA_MISSING})" if CAMERA_MISSING else ""),
                      wraplength=400).grid(row=0, column=0, sticky="w")
            self.live_view = self.shot_view = None
            return
        head = ttk.Frame(cam)
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text="Live", style="Head.TLabel").pack(side="left")
        self.cam_btn = ttk.Button(head, text="Start camera",
                                  command=self.app.camera_page.toggle_camera)
        self.cam_btn.pack(side="right")
        self.live_view = ImageView(cam)
        self.live_view.canvas.configure(cursor="arrow", height=150)
        self.live_view.grid(row=1, column=0, sticky="nsew", pady=(2, 6))
        cam.rowconfigure(1, weight=1)
        self.shot_var = tk.StringVar(value="Last picture: none yet")
        ttk.Label(cam, textvariable=self.shot_var, style="Head.TLabel").grid(
            row=2, column=0, sticky="w")
        self.shot_view = ImageView(cam)
        self.shot_view.canvas.configure(cursor="arrow", height=150)
        self.shot_view.grid(row=3, column=0, sticky="nsew", pady=(2, 0))
        cam.rowconfigure(3, weight=1)
        self.shot_view.message("The pictures of the run come here.")
        self.shot_img = None
        self.shot_view.canvas.bind("<Configure>", lambda e: self._redraw_shot(), add="+")

    def _redraw_shot(self):
        if self.shot_view is not None and self.shot_img is not None:
            try:
                self.shot_view.show(self.shot_img)
            except tk.TclError:
                pass

    def _live_tick(self):
        """Feeds the live view and shows a new run picture (about 7 times a second)."""
        try:
            cp = getattr(self.app, "camera_page", None)
            if (self.live_view is not None and cp is not None and self.user
                    and self.visible and self.live_view.winfo_exists()):
                cam = getattr(cp, "camera", None)
                if cam is not None and cam.is_open:
                    frame = cam.latest()
                    if frame is not None:
                        self.live_view.show(frame)
                        self.live_view.message("")
                    self.cam_state = "on"
                elif self.cam_state != "off":
                    self.cam_state = "off"
                    if self.live_view.item is not None:
                        self.live_view.canvas.delete(self.live_view.item)
                        self.live_view.item = None
                    self.live_view.message("Camera off. It starts by itself at the run's "
                                           "first picture, or press Start camera.")
                if cp.shot_id != self.shot_seen and cp.last_shot is not None:
                    self.shot_seen = cp.shot_id
                    self.shot_img, caption = cp.last_shot
                    self.shot_var.set("Last picture: " + caption)
                    self.shot_view.message("")
                    self._redraw_shot()
        except tk.TclError:
            pass
        self.live_id = self.after(LIVE_MS, self._live_tick)

    # ------------------------------------------------------------- counting
    def tubes(self):
        return sum(c.count for c in self.tube_cards)

    def tips_needed(self):
        """Step_5 uses tips 1..2n, Step_7 tips 2n+1..4n: 4 per tube."""
        return TIPS_PER_TUBE * self.tubes()

    def tips_loaded(self):
        return sum(c.count for c in self.tip_cards)

    def update_all(self):
        """Work out which tips are used (in order, tray 1 first), redraw the tip trays and
        the summary line."""
        left = self.tips_needed()
        for c in self.tip_cards:
            nums = sorted(c.present)
            c.used = set(nums[:left])
            left -= len(c.used)
        # not enough: the places the missing tips should go, in order (tray 1 first) = red
        for c in self.tip_cards:
            gaps = [n for n in c.numbers() if n not in c.present]
            c.short = set(gaps[:left])
            left -= len(c.short)
            c.draw()
        need, have = self.tips_needed(), self.tips_loaded()
        n = self.tubes()
        trays = [str(k + 1) for k, c in enumerate(self.tube_cards) if c.count]
        tray_txt = f" (tray{'s' if len(trays) > 1 else ''} {', '.join(trays)})" if trays else ""
        tips_txt = f"pipette tips: {need} needed, {have} loaded"
        self.summary_var.set(
            f"Tubes: {n}{tray_txt}   -   {tips_txt}"
            + ("  NOT ENOUGH" if need > have else ""))
        self.summary_lbl.configure(foreground="#c0392b" if need > have else "")

    # ------------------------------------------------------------- start
    def problems(self):
        out = []
        n = self.tubes()
        if n == 0:
            out.append("No tubes: tick a tube tray and choose the sample tubes.")
        if self.tips_needed() > self.tips_loaded():
            out.append(f"Not enough pipette tips: {n} tube(s) x {self.tips_needed() // n} = "
                       f"{self.tips_needed()} needed, {self.tips_loaded()} loaded. "
                       "Tick a filled tip tray.")
        todo = [t for t, v in zip(START_CHECKS, self.check_vars) if not v.get()]
        if todo:
            out.append("Check and tick first: " + "; ".join(todo) + ".")
        return out

    def running(self):
        r = self.app.main_panel.runner
        return bool(r and r.running)

    def toggle_pause(self):
        """Pause (user, 2026-12-11): the moves going on now are finished, then the machine
        waits before its next step; Continue goes on from there. STOP still stops."""
        if self.running():
            self.app.set_paused(not self.app.paused)
            self._tick_buttons()

    def _tick_buttons(self):
        run = self.running()
        if not run and self.app.paused:              # the run ended / was stopped
            self.app.set_paused(False)
        self.start_btn.configure(state="disabled" if run else "normal")
        if self.app.paused:
            text = "Continue" if self.app.pause_waiting else "Pausing..."
        else:
            text = "Pause"
        self.pause_btn.configure(text=text, state="normal" if run else "disabled")

    def start(self):
        if self.running():
            return
        bad = self.problems()
        if bad:
            messagebox.showwarning("Cannot start", "\n\n".join(bad))
            return
        if self._run_files("Full run (Step 4 - 7)", FULL_RUN, self.tubes()):
            for v in self.check_vars:        # checked again before the next run
                v.set(False)

    def _run_files(self, title, files, tubes):
        """Main Control runs these files one after the other (one RUN row each). True if
        it started."""
        found = [find_file(r) for r in files]
        missing = [r for r, f in zip(files, found) if f is None]
        if missing:
            messagebox.showwarning("Cannot start", f"{title}: missing file(s) in "
                                   "sequences/:\n" + "\n".join(missing))
            return False
        app = self.app
        if not app.connected():
            app.connect()                    # asks for test mode itself if there's no Teensy
            if not app.connected():
                return False
        app.enable_var.set(True)             # this screen has no Drivers box
        app.on_enable()
        panel = app.main_panel
        panel.set_rows([dict(step=i + 1, action="RUN", file=f, value="1", message="", n="")
                        for i, f in enumerate(found)], title)
        panel.tubes_var.set(str(tubes))
        panel.run()                          # its own Check / balance question / errors
        return self.running()

    # ------------------------------------------------------------- status (every 300 ms)
    def _tick(self):
        if self.user and self.frame is not None and hasattr(self, "conn_var"):
            try:
                app = self.app
                if not app.connected():
                    text, bg = "Not connected (Start connects)", "#999999"
                else:
                    text = app.safety_label.cget("text").split(" – ")[0]
                    bg = app.safety_label.cget("bg")
                    if app.link.is_test:
                        text = "TEST MODE - " + text
                self.conn_var.set(text)
                self.conn_lbl.configure(bg=bg)
                self._tick_buttons()
                cp = getattr(app, "camera_page", None)
                if getattr(self, "cam_btn", None) is not None and hasattr(cp, "b_cam"):
                    self.cam_btn.configure(text=cp.b_cam.cget("text"),
                                           state=cp.b_cam.cget("state"))
            except tk.TclError:
                pass
        self.tick_id = self.after(300, self._tick)

    def destroy(self):
        for name in ("tick_id", "live_id"):
            if getattr(self, name, None):
                self.after_cancel(getattr(self, name))
                setattr(self, name, None)
        super().destroy()
