"""
labbot_gui.py -- the simple LabBot program for the user (2026-12-06, for the presentation).

1. Log in: "user" / 1234 or "admin" / 1234 (a demo login, NOT security: the passwords are in
   this file).
2. One screen: what is loaded.
   - Four tube trays. The 2 LEFT columns hold the 12 sample tubes (tubes 25-36, half-filled
     circles); the other 24 are empty tubes (open circles). Sample tube 24+k works with the
     empty tubes k and 12+k (user: 25 -> 13 and 1, 36 -> 24 and 12): same row.
     "Full tray filled" ticked = all 12, unticked = none; click sample tubes off / on at any
     time (the box is ticked only while all 12 are chosen). Only the NUMBER of tubes matters
     (Main Control runs tube 1..n in order), so the ticked tubes are always the first ones:
     clicking tube k makes tubes 1..k-1 (if k was on) or 1..k (if it was off) the ticked ones.
     An unticked sample tube greys out its 2 empty tubes too.
   - Two pipette tip trays, chosen the same way as the tubes (user, 2026-12-06): "Full tray
     filled" = all 96, click tip k = tips 1..k-1 (if k was there) or 1..k (if not), in tip
     number order. Every tube needs TIPS_PER_TUBE tips: the tips that will be used (the
     first ones, tray 1 first) are coloured in with bold numbers, the other ones pale;
     when there are not enough, the places of the missing ones are RED.
   - The final tray: one tick (a whole tray).
   The layout and the numbers come from the machine GUI's own groups (axes.DEFAULT_GROUPS +
   positions.grid_cell): the same as on its Positions tab.
3. Start: checks (at least 1 tube, enough tips, final tray in place, the START_CHECKS boxes
   ticked: machine_gui's Home ALL check, one box per item), then opens Machine
   control (machine_gui.py --main FULL_RUN --tubes n) with the full-run Main Control file
   loaded and its Tubes box = n. The user connects there and presses Run.
4. Admin only: "Admin page" opens Machine control without a run file.
   Only one Machine control at a time (only one program can use the Teensy).
"""

import os
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk

from axes import DEFAULT_GROUPS
from positions import grid_cell, grid_size
from ui import bump_fonts

HERE = os.path.dirname(os.path.abspath(__file__))
MACHINE_GUI = os.path.join(HERE, "machine_gui.py")
# the Main Control file Start opens (not made yet, user 2026-12-06: "will be done eventually")
FULL_RUN = os.path.join(HERE, "sequences", "main_sequences", "Final sequences", "Full_run.csv")

# demo logins (user, 2026-12-06): NOT secure, just who may open the admin page
USERS = {"user": "1234", "admin": "1234"}
ADMINS = {"admin"}

# ticked before Start (user, 2026-12-06): the check machine_gui asks before Home ALL
# (axes.HOME_ALL_CHECK), one box per item; Start unticks them again
START_CHECKS = [
    "No tube in the gripper",
    "No tip on the pipette",
    "No tubes left in the stations",
]

TUBE_TRAYS = 4
SAMPLES = 12                # sample tubes per tray: tubes 25-36 (the 2 left columns)
SAMPLE_FIRST = 25
TIPS_PER_TUBE = 3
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


class FinalTrayCard(TrayCard):
    def __init__(self, parent, on_change):
        super().__init__(parent, "Final tray", "Final tray position", "Final tray in place",
                         on_change)

    def ticked(self):
        self.draw()
        self.on_change()

    def kind(self, n):
        return "well" if self.on else None


class LabBotApp:
    def __init__(self, root):
        self.root = root
        root.title("LabBot")
        bump_fonts(root)
        root.geometry("1280x840")
        root.minsize(900, 600)
        style = ttk.Style(root)
        style.configure("Title.TLabel", font=("TkDefaultFont", 22, "bold"))
        style.configure("Head.TLabel", font=("TkDefaultFont", 13, "bold"))
        style.configure("Big.TButton", font=("TkDefaultFont", 13, "bold"), padding=8)
        self.user = None
        self.machine_proc = None             # the Machine control program (one at a time)
        self.frame = None
        root.protocol("WM_DELETE_WINDOW", root.destroy)
        self.show_login()

    def _swap(self, frame):
        if self.frame is not None:
            self.frame.destroy()
        self.frame = frame

    # ------------------------------------------------------------- login
    def show_login(self):
        self.user = None
        f = ttk.Frame(self.root, padding=30)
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

    # ------------------------------------------------------------- main screen
    def show_main(self):
        f = ttk.Frame(self.root, padding=8)
        self._swap(f)
        f.pack(fill="both", expand=True)
        f.columnconfigure(0, weight=1)

        top = ttk.Frame(f)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="LabBot", style="Title.TLabel").pack(side="left")
        ttk.Button(top, text="Log out", command=self.show_login).pack(side="right", padx=4)
        if self.user in ADMINS:
            ttk.Button(top, text="Admin page", style="Big.TButton",
                       command=self.open_admin).pack(side="right", padx=4)
        ttk.Label(top, text=f"Logged in as {self.user}", foreground="#555").pack(
            side="right", padx=12)

        ttk.Label(f, text="Tick what is loaded. Click sample tubes to choose how many "
                          f"({TIPS_PER_TUBE} pipette tips per tube; click tips the same way).",
                  style="Head.TLabel").grid(row=1, column=0, sticky="w", pady=(10, 2))

        tubes = ttk.Frame(f)
        tubes.grid(row=2, column=0, sticky="nsew")
        f.rowconfigure(2, weight=1)
        self.tube_cards = []
        for k in range(TUBE_TRAYS):
            card = TubeTrayCard(tubes, f"Tube tray {k + 1}", self.update_all)
            card.grid(row=0, column=k, sticky="nsew", padx=4, pady=4)
            tubes.columnconfigure(k, weight=1, uniform="tube")
            self.tube_cards.append(card)
        tubes.rowconfigure(0, weight=1)

        lower = ttk.Frame(f)
        lower.grid(row=3, column=0, sticky="nsew")
        f.rowconfigure(3, weight=2)
        self.tip_cards = []
        for k in range(2):
            card = TipTrayCard(lower, k, self.update_all)
            card.grid(row=0, column=k, sticky="nsew", padx=4, pady=4)
            self.tip_cards.append(card)
        self.final_card = FinalTrayCard(lower, self.update_all)
        self.final_card.grid(row=0, column=2, sticky="nsew", padx=4, pady=4)
        for k in range(3):
            lower.columnconfigure(k, weight=1, uniform="lower")
        lower.rowconfigure(0, weight=1)

        checks = ttk.LabelFrame(f, text="Before you start, check", padding=(8, 2))
        checks.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        self.check_vars = []
        for text in START_CHECKS:
            v = tk.BooleanVar(value=False)
            ttk.Checkbutton(checks, text=text, variable=v).pack(side="left", padx=(0, 24))
            self.check_vars.append(v)

        bottom = ttk.Frame(f)
        bottom.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        self.summary_var = tk.StringVar()
        self.summary_lbl = ttk.Label(bottom, textvariable=self.summary_var, style="Head.TLabel")
        self.summary_lbl.pack(side="left")
        ttk.Button(bottom, text="Start", style="Big.TButton", command=self.start).pack(
            side="right")
        self.update_all()

    # ------------------------------------------------------------- counting
    def tubes(self):
        return sum(c.count for c in self.tube_cards)

    def tips_needed(self):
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
            + ("  NOT ENOUGH" if need > have else "")
            + f"   -   final tray: {'in place' if self.final_card.on else 'not in place'}")
        self.summary_lbl.configure(foreground="#c0392b" if need > have else "")

    # ------------------------------------------------------------- start / admin
    def problems(self):
        out = []
        n = self.tubes()
        if n == 0:
            out.append("No tubes: tick a tube tray and choose the sample tubes.")
        if self.tips_needed() > self.tips_loaded():
            out.append(f"Not enough pipette tips: {n} tube(s) x {TIPS_PER_TUBE} = "
                       f"{self.tips_needed()} needed, {self.tips_loaded()} loaded. "
                       "Tick a filled tip tray.")
        if not self.final_card.on:
            out.append("The final tray is not in place.")
        todo = [t for t, v in zip(START_CHECKS, self.check_vars) if not v.get()]
        if todo:
            out.append("Check and tick first: " + "; ".join(todo) + ".")
        return out

    def _machine_open(self):
        return self.machine_proc is not None and self.machine_proc.poll() is None

    def _start_machine(self, extra=()):
        if self._machine_open():
            messagebox.showinfo("LabBot", "Machine control is already open. Close it first "
                                          "(only one program can use the robot).")
            return False
        try:
            self.machine_proc = subprocess.Popen([sys.executable, MACHINE_GUI, *extra], cwd=HERE)
        except OSError as exc:
            messagebox.showerror("LabBot", f"Could not start machine_gui.py:\n{exc}")
            return False
        return True

    def start(self):
        bad = self.problems()
        if bad:
            messagebox.showwarning("Cannot start", "\n\n".join(bad))
            return
        if not os.path.isfile(FULL_RUN):
            messagebox.showwarning(
                "Cannot start", "The full run is not made yet. In Machine control (Main "
                f"Control), save it as:\n{os.path.relpath(FULL_RUN, HERE)}")
            return
        n = self.tubes()
        if self._start_machine(["--main", FULL_RUN, "--tubes", str(n)]):
            for v in self.check_vars:         # checked again before the next run
                v.set(False)
            messagebox.showinfo("LabBot", f"Machine control opens with the full run for {n} "
                                          "tube(s). Connect to the robot there and press "
                                          "Run Main Control.")

    def open_admin(self):
        if self.user in ADMINS:
            self._start_machine()


if __name__ == "__main__":
    root = tk.Tk()
    LabBotApp(root)
    root.mainloop()
