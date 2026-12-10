"""LabBot launcher: choose a GUI, get the newest version, upload Teensy firmware.

Started automatically on the Raspberry Pi (see Machine_gui/RASPBERRY_PI.md,
part 7). Also runs on the laptop.

- Start a program: one GUI at a time (they share the serial port).
- Get newest version from git: git pull --ff-only.
- Upload firmware: flashes firmware/prebuilt/firmware.hex with teensy_loader_cli
  (built and committed on the laptop by copy_hex.py). Without teensy_loader_cli
  (the Windows laptop) it builds and uploads with PlatformIO instead.
"""
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

try:
    import serial
    import serial.tools.list_ports
except ImportError:            # shown in the window instead of crashing at boot
    serial = None

REPO = Path(__file__).resolve().parents[2]
TP = REPO / "Programs"
MG = TP / "Machine_gui"                 # was Test_Programs/machine_test (renamed 2026-12-10)
TESTS = TP / "test_scripts"             # pcb_test, stepper_test

GUIS = [
    ("Machine control", MG / "gui" / "machine_gui.py",
     "The main program: gantry, tray, shakers, tube opener, sequences (Teensy)"),
    ("PCB bring-up", TESTS / "pcb_test" / "gui" / "pcb_gui.py",
     "One driver at a time, pin test, I2C scan (Teensy, pcb_test firmware)"),
    ("Stepper bench test", TESTS / "stepper_test" / "gui" / "stepper_gui.py",
     "Two A4988 steppers on an Arduino Uno/Mega on the bench"),
]

# firmware name -> (query to send, expected start of the reply). Query-only.
FIRMWARES = {
    "Machine_gui": ("X ?", "X POS"),
    "pcb_test": ("?", "POS"),
}
FW_DIRS = {"Machine_gui": MG / "firmware", "pcb_test": TESTS / "pcb_test" / "firmware"}
# "Send sequences to GitHub" may only send these (paths relative to the repository)
SEQ_PATH = "Programs/Machine_gui/gui/sequences/"
POSITIONS_FILE = MG / "gui" / "positions.json"   # local, not in Git
# this machine's launcher choices (the "Start-GUI enabled" tick box); local, not in Git
LAUNCHER_SETTINGS = Path(__file__).resolve().parent / "launcher_settings.json"
MACHINE_GUI = MG / "gui" / "machine_gui.py"

# Before 2026-12-10 the folders were Test_Programs/machine_test, Test_Programs/pcb_test, ...
# Git moves the code on a pull, but NOT this machine's own files (not in Git): they are
# moved over once, at start, when the new place doesn't have them yet.
OLD_TP = REPO / "Test_Programs"
LOCAL_MOVES = [
    (OLD_TP / "machine_test" / "gui", MG / "gui",
     ["settings.json", "positions.json", "positions_history", "camera_images"]),
    (OLD_TP / "launcher", TP / "launcher", ["launcher_settings.json"]),
    (OLD_TP / "pcb_test" / "gui", TESTS / "pcb_test" / "gui", ["settings.json"]),
    (OLD_TP / "stepper_test" / "gui", TESTS / "stepper_test" / "gui", ["settings.json"]),
]


def move_local_files():
    """The one-time move of the local files out of the old folders. Returns what was moved."""
    moved = []
    for old_dir, new_dir, names in LOCAL_MOVES:
        for name in names:
            src, dst = old_dir / name, new_dir / name
            if src.exists() and not dst.exists() and new_dir.is_dir():
                try:
                    shutil.move(str(src), str(dst))
                    moved.append(f"{src.relative_to(REPO)} -> {dst.relative_to(REPO)}")
                except OSError:
                    pass
    return moved


def load_launcher_settings():
    try:
        return json.loads(LAUNCHER_SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def machine_name():
    import socket
    name = "".join(c for c in socket.gethostname() if c.isalnum() or c in "-_")
    return name or "machine"


def pos_copy_name():
    """The tracked copy of this machine's positions, e.g. positions.raspberrypi.json."""
    return f"positions.{machine_name()}.json"


GIT_CHECK_MS = 60_000        # how often the launcher checks GitHub / unsent sequences
TEENSY_VID = 0x16C0
LOADER_WAIT_HINT_S = 8      # then ask for the button
LOADER_TIMEOUT_S = 60
PORT_RETURN_S = 15


def src_hash(src_dir: Path) -> str:
    """Same hash as firmware/copy_hex.py (line endings normalised)."""
    h = hashlib.sha256()
    for root, dirs, files in os.walk(src_dir):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(root, name)
            rel = os.path.relpath(path, src_dir).replace(os.sep, "/")
            with open(path, "rb") as f:
                data = f.read().replace(b"\r\n", b"\n")
            h.update(rel.encode() + b"\0" + data + b"\0")
    return h.hexdigest()


def fw_dir(name: str) -> Path:
    return FW_DIRS[name]


def prebuilt_state(name: str):
    """(ok, text) for the committed hex of one firmware."""
    d = fw_dir(name)
    hexfile, info_file = d / "prebuilt" / "firmware.hex", d / "prebuilt" / "BUILD_INFO.json"
    if not hexfile.exists() or not info_file.exists():
        return False, "no prebuilt firmware: build/upload it on the laptop and push"
    try:
        info = json.loads(info_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, "BUILD_INFO.json is unreadable"
    built = info.get("built", "?").replace("T", " ")
    if info.get("src_sha256") != src_hash(d / "src"):
        return False, (f"built {built}, but the code (src/) changed after that. "
                       "Build/upload it on the laptop and push again")
    return True, f"built {built}, matches the code"


def find_teensy():
    if serial is None:
        return None
    for p in serial.tools.list_ports.comports():
        if p.vid == TEENSY_VID:
            return p.device
    return None


def find_pio():
    for cand in (shutil.which("pio"), shutil.which("platformio"),
                 Path.home() / ".platformio" / "penv" / "Scripts" / "pio.exe",
                 Path.home() / ".platformio" / "penv" / "bin" / "pio"):
        if cand and Path(cand).exists():
            return str(cand)
    return None


class Launcher:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.proc = None            # running GUI
        self.busy = False           # git pull / upload running
        self.msgs = queue.Queue()   # (kind, payload) from worker threads
        root.title("LabBot launcher")
        root.geometry("780x760")
        root.minsize(600, 520)

        style = ttk.Style()
        style.configure("Big.TButton", font=("TkDefaultFont", 13, "bold"), padding=10)
        style.configure("Head.TLabel", font=("TkDefaultFont", 12, "bold"))

        main = ttk.Frame(root, padding=12)
        main.pack(fill="both", expand=True)

        # --- start a program
        ttk.Label(main, text="Start a program", style="Head.TLabel").pack(anchor="w")
        self.gui_buttons = []
        for title, script, desc in GUIS:
            row = ttk.Frame(main)
            row.pack(fill="x", pady=3)
            b = ttk.Button(row, text=title, style="Big.TButton", width=20,
                           command=lambda s=script, t=title: self.start_gui(s, t))
            b.pack(side="left")
            ttk.Label(row, text=desc, wraplength=470).pack(side="left", padx=10)
            self.gui_buttons.append(b)
            if script == MACHINE_GUI:
                # user, 2026-12-07: ticked = Machine control opens on the LabBot login /
                # start screen (machine_gui.py --start-screen), unticked = as before
                self.start_screen_var = tk.BooleanVar(
                    value=bool(load_launcher_settings().get("start_screen", False)))
                ttk.Checkbutton(main, text="Start-GUI enabled  (Machine control opens on the "
                                           "LabBot login and start screen)",
                                variable=self.start_screen_var,
                                command=self.save_launcher_settings).pack(anchor="w", padx=(4, 0))
        self.run_var = tk.StringVar(value="")
        ttk.Label(main, textvariable=self.run_var, foreground="#b06000").pack(anchor="w", pady=(2, 8))

        ttk.Separator(main).pack(fill="x", pady=6)

        # --- update / send
        ttk.Label(main, text="GitHub: get the newest version, or send this machine's sequences",
                  style="Head.TLabel").pack(anchor="w")
        gitrow = ttk.Frame(main)
        gitrow.pack(anchor="w", pady=4, fill="x")
        gitrow.columnconfigure((0, 1), weight=1, uniform="git")
        self.pull_btn = ttk.Button(gitrow, text="Get newest version from git", style="Big.TButton",
                                   command=self.git_pull)
        self.pull_btn.grid(row=0, column=0, sticky="w")
        self.push_btn = ttk.Button(gitrow, text="Send sequences to GitHub", style="Big.TButton",
                                   command=self.send_sequences)
        self.push_btn.grid(row=0, column=1, sticky="w", padx=8)
        # live status under each button (checked at start, every minute, and after each action)
        self.pull_state_var = tk.StringVar(value="Checking GitHub …")
        self.pull_state_lbl = ttk.Label(gitrow, textvariable=self.pull_state_var, wraplength=340,
                                        font=("TkDefaultFont", 10, "bold"), foreground="#777")
        self.pull_state_lbl.grid(row=1, column=0, sticky="nw", pady=(4, 0))
        self.push_state_var = tk.StringVar(value="")
        self.push_state_lbl = ttk.Label(gitrow, textvariable=self.push_state_var, wraplength=340,
                                        font=("TkDefaultFont", 10, "bold"), foreground="#777")
        self.push_state_lbl.grid(row=1, column=1, sticky="nw", padx=8, pady=(4, 0))
        self.git_state = {"behind": None, "ahead": 0, "unsent": [], "pos_changed": False,
                          "online": None, "checked": None}
        self.checking = False
        self.recheck = False

        ttk.Separator(main).pack(fill="x", pady=6)

        # --- upload
        ttk.Label(main, text="Upload firmware to the Teensy", style="Head.TLabel").pack(anchor="w")
        up = ttk.Frame(main)
        up.pack(fill="x", pady=4)
        self.fw_var = tk.StringVar(value="Machine_gui")
        box = ttk.Combobox(up, textvariable=self.fw_var, values=list(FIRMWARES),
                           state="readonly", width=14, font=("TkDefaultFont", 12))
        box.pack(side="left")
        box.bind("<<ComboboxSelected>>", lambda e: self.show_fw_state())
        self.upload_btn = ttk.Button(up, text="Upload", style="Big.TButton", command=self.upload)
        self.upload_btn.pack(side="left", padx=8)
        self.fw_state_var = tk.StringVar()
        self.fw_state_lbl = ttk.Label(main, textvariable=self.fw_state_var, wraplength=700)
        self.fw_state_lbl.pack(anchor="w")

        # --- log
        self.log_box = ScrolledText(main, height=10, state="disabled", font=("TkFixedFont", 9))
        self.log_box.pack(fill="both", expand=True, pady=(10, 0))

        self.show_fw_state()
        if serial is None:
            self.log("pyserial is missing: sudo apt install python3-serial (Pi) or "
                     "python -m pip install pyserial (laptop)")
        self.log(f"Repository: {REPO}")
        root.after(100, self.poll)
        root.after(500, self.check_git_state)
        root.after(GIT_CHECK_MS, self._periodic_check)

    # ------------------------------------------------------------ helpers
    def log(self, text):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text.rstrip() + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def show_fw_state(self):
        name = self.fw_var.get()
        if shutil.which("teensy_loader_cli"):
            ok, text = prebuilt_state(name)
            self.fw_state_var.set(("✔ " if ok else "✖ ") + f"{name}: {text}")
            self.fw_state_lbl.configure(foreground="#207020" if ok else "#c00000")
        elif find_pio():
            self.fw_state_var.set(f"{name}: teensy_loader_cli not found, so PlatformIO builds "
                                  "and uploads from the code (laptop)")
            self.fw_state_lbl.configure(foreground="black")
        else:
            self.fw_state_var.set("teensy_loader_cli is not installed: see RASPBERRY_PI.md part 7")
            self.fw_state_lbl.configure(foreground="#c00000")

    def set_buttons(self):
        state = "disabled" if (self.proc or self.busy) else "normal"
        for b in self.gui_buttons + [self.pull_btn, self.push_btn, self.upload_btn]:
            b.configure(state=state)

    def worker(self, func, *args):
        self.busy = True
        self.set_buttons()

        def run():
            try:
                func(*args)
            except Exception as e:          # report, never kill the launcher
                self.msgs.put(("log", f"ERROR: {e}"))
            self.msgs.put(("done", None))
        threading.Thread(target=run, daemon=True).start()

    def out(self, text):                    # from worker threads
        self.msgs.put(("log", text))

    def poll(self):
        while True:
            try:
                kind, payload = self.msgs.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self.log(payload)
            elif kind == "done":
                self.busy = False
                self.set_buttons()
                self.show_fw_state()
                self.check_git_state()               # pull / send / upload may change it
            elif kind == "gitstate":
                self.checking = False
                self.git_state = payload
                self._show_git_state()
                if self.recheck:
                    self.check_git_state()
            elif kind == "info":
                messagebox.showinfo("LabBot launcher", payload)
        if self.proc and self.proc.poll() is not None:
            self.log(f"{self.run_var.get().replace(' is running', '')} closed "
                     f"(exit code {self.proc.returncode})")
            self.proc = None
            self.run_var.set("")
            self.set_buttons()
            self.root.deiconify()
            self.root.lift()
            self.check_git_state()                   # a sequence may have been saved
        self.root.after(300, self.poll)

    def save_launcher_settings(self):
        data = load_launcher_settings()
        data["start_screen"] = bool(self.start_screen_var.get())
        try:
            LAUNCHER_SETTINGS.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError as e:
            self.log(f"Could not save the launcher setting: {e}")

    # ------------------------------------------------------------ start a GUI
    def start_gui(self, script: Path, title: str):
        if self.proc or self.busy:
            return
        if not script.exists():
            messagebox.showerror("Not found", f"{script} does not exist.")
            return
        behind = self.git_state.get("behind")
        if behind:
            if not messagebox.askyesno(
                    "Not up to date",
                    f"GitHub has {behind} change(s) that this machine hasn't downloaded yet.\n\n"
                    "Press 'No' and then 'Get newest version from git' to update first.\n\n"
                    f"Start {title} anyway, with the older version?", icon="warning"):
                self.log(f"Not started: {behind} change(s) on GitHub not downloaded yet")
                return
            self.log(f"Started although {behind} change(s) on GitHub are not downloaded")
        args = []
        if script == MACHINE_GUI and self.start_screen_var.get():
            args = ["--start-screen"]
            title += " (start screen)"
        self.log(f"Starting {title} ...")
        self.proc = subprocess.Popen([sys.executable, str(script), *args], cwd=str(script.parent))
        self.run_var.set(f"{title} is running")
        self.set_buttons()
        self.root.after(800, self.root.iconify)

    # ------------------------------------------------------------ git pull
    def git_pull(self):
        if not shutil.which("git"):
            messagebox.showerror("git missing", "git is not installed (sudo apt install git).")
            return
        self.worker(self._git_pull)

    def _git(self, *args, timeout=None):
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")     # never wait for a password prompt
        try:
            r = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True,
                               timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            return 1, "timed out"
        return r.returncode, (r.stdout + r.stderr).strip()

    # ------------------------------------------------------------ git status indicators
    def _periodic_check(self):
        if not self.proc:                      # no network traffic while a GUI runs
            self.check_git_state()
        self.root.after(GIT_CHECK_MS, self._periodic_check)

    def check_git_state(self):
        """In the background: fetch from GitHub, then count what's behind / not sent yet."""
        if self.checking:
            self.recheck = True                # asked during a check: run again right after it
            return
        if self.busy or not shutil.which("git"):
            return
        self.checking = True
        self.recheck = False
        threading.Thread(target=lambda: self.msgs.put(("gitstate", self._git_state())),
                         daemon=True).start()

    def _git_state(self):
        st = {"behind": None, "ahead": 0, "unsent": [], "pos_changed": False,
              "online": False, "checked": time.strftime("%H:%M")}
        code, _ = self._git("fetch", "--quiet", timeout=30)
        st["online"] = code == 0
        code, out = self._git("rev-list", "--count", "HEAD..@{u}")
        if code == 0 and out.strip().isdigit():
            st["behind"] = int(out)
        code, out = self._git("rev-list", "--count", "@{u}..HEAD")
        if code == 0 and out.strip().isdigit():
            st["ahead"] = int(out)
        code, out = self._git("status", "--porcelain", "--untracked-files=all", "--", SEQ_PATH)
        if code == 0:
            st["unsent"] = [l[3:].strip().strip('"') for l in out.splitlines() if l.strip()]
        copy = POSITIONS_FILE.with_name(pos_copy_name())
        if POSITIONS_FILE.exists():
            try:
                st["pos_changed"] = (not copy.exists()
                                     or POSITIONS_FILE.read_bytes() != copy.read_bytes())
            except OSError:
                pass
        return st

    def _show_git_state(self):
        st = self.git_state
        green, orange, grey = "#207020", "#c05000", "#777777"
        when = f"(checked {st['checked']})" if st.get("checked") else ""
        if st.get("behind"):
            self.pull_state_var.set(f"⚠ {st['behind']} new change(s) on GitHub are not "
                                    f"downloaded yet: press the button above. {when}")
            self.pull_state_lbl.configure(foreground=orange)
        elif not st.get("online"):
            self.pull_state_var.set(f"? Can't reach GitHub (no network?), so it isn't known "
                                    f"whether this is the newest version. {when}")
            self.pull_state_lbl.configure(foreground=grey)
        else:
            self.pull_state_var.set(f"✔ Up to date with GitHub {when}")
            self.pull_state_lbl.configure(foreground=green)
        parts = []
        if st.get("unsent"):
            parts.append(f"{len(st['unsent'])} sequence file(s) not sent")
        if st.get("pos_changed"):
            parts.append("positions changed")
        if st.get("ahead"):
            parts.append(f"{st['ahead']} commit(s) waiting to be sent")
        if parts:
            self.push_state_var.set("⚠ " + ", ".join(parts) + ": press the button above.")
            self.push_state_lbl.configure(foreground=orange)
        else:
            self.push_state_var.set("✔ All sequences and positions are on GitHub")
            self.push_state_lbl.configure(foreground=green)

    def _git_pull(self):
        self.out("$ git pull --ff-only")
        _, old = self._git("rev-parse", "HEAD")
        code, text = self._git("pull", "--ff-only")
        self.out(text or "(no output)")
        if code != 0:
            self.out("git pull refused. If it mentions local changes: a tracked file was "
                     "changed on this machine. See RASPBERRY_PI.md part 6 "
                     "(git status, copy the file under a new name, git checkout -- <file>).")
            return
        _, new = self._git("rev-parse", "HEAD")
        if new == old:
            self.out("Already the newest version.")
            return
        _, changed = self._git("diff", "--name-only", old, new)
        files = changed.splitlines()
        news = []
        for name in FIRMWARES:
            base = fw_dir(name).relative_to(REPO).as_posix() + "/"
            hex_changed = f"{base}prebuilt/firmware.hex" in files
            src_changed = any(f.startswith(base + "src/") for f in files)
            if hex_changed:
                news.append(f"New firmware for {name}: upload it to the Teensy.")
            elif src_changed:
                news.append(f"The {name} code changed but no new firmware.hex came with it: "
                            "build/upload it on the laptop and push again.")
        gui_changed = any("/gui/" in f for f in files)
        self.out(f"Updated: {len(files)} file(s) changed.")
        for n in news:
            self.out(n)
        msg = "Updated to the newest version."
        if news:
            msg += "\n\n" + "\n".join(news)
        if gui_changed:
            msg += "\n\nThe GUI changed: it takes effect the next time you start it."
        self.msgs.put(("info", msg))

    # ------------------------------------------------------------ send sequences
    def send_sequences(self):
        """Commit + push ONLY the sequence files (and a copy of this machine's positions).
        Changed code is left out (and listed); never forces anything."""
        if not shutil.which("git"):
            messagebox.showerror("git missing", "git is not installed (sudo apt install git).")
            return
        if self.proc:
            messagebox.showwarning("Close the GUI", "Close the GUI first, so every sequence "
                                                    "and position is saved.")
            return
        code, text = self._git("status", "--porcelain", "--untracked-files=all")
        if code != 0:
            messagebox.showerror("git", text)
            return
        send, other = [], []
        pos_copy = f"Programs/Machine_gui/gui/{pos_copy_name()}"
        for line in text.splitlines():
            path = line[3:].strip().strip('"')
            if " -> " in path:
                path = path.split(" -> ")[-1]
            if path.startswith(SEQ_PATH):
                send.append(path)
            elif path == pos_copy:
                pass                        # our own positions copy: sent below
            elif line[:2] != "??":          # a changed TRACKED file outside the sequences
                other.append(path)
        other_note = ""                     # changed code no longer blocks a send (user, 2026-12-04)
        if other:
            other_note = ("\n\nChanged here but NOT sent (code stays on this machine):\n"
                          + "\n".join(f"• {p}" for p in other[:10]))
        positions_note = ""
        if POSITIONS_FILE.exists():
            positions_note = f"\n\nA copy of this machine's positions goes along as {pos_copy_name()}."
        if not send and not POSITIONS_FILE.exists():
            messagebox.showinfo("Nothing to send", "There are no new or changed sequences.")
            return
        listing = "\n".join(f"• {p.replace(SEQ_PATH, '')}" for p in send[:20]) or "(no sequence files)"
        if len(send) > 20:
            listing += f"\n… and {len(send) - 20} more"
        if not messagebox.askokcancel("Send sequences to GitHub",
                                      f"Send these to GitHub?\n\n{listing}{positions_note}"
                                      f"{other_note}"):
            return
        self.worker(self._send_sequences)

    def _send_sequences(self):
        """Commit our sequences FIRST, then put them on top of GitHub's newest version
        (pull --rebase --autostash, so changed code here doesn't block it), then push.
        Stops only on a real conflict (the same lines changed on both machines)."""
        paths = [SEQ_PATH]
        if POSITIONS_FILE.exists():
            copy = POSITIONS_FILE.with_name(pos_copy_name())
            shutil.copyfile(POSITIONS_FILE, copy)
            paths.append(str(copy.relative_to(REPO)).replace(os.sep, "/"))
        self._git("add", "-A", "--", *paths)          # -A: deleted blocks are sent too
        code, staged = self._git("diff", "--cached", "--name-only", "--", *paths)
        msg = f"Sequences from {machine_name()}, {time.strftime('%Y-%m-%d %H:%M')}"
        if staged.strip():
            code, text = self._git("-c", f"user.name=LabBot {machine_name()}",
                                   "-c", "user.email=labbot@localhost",
                                   "commit", "-m", msg, "--", *paths)   # only these paths
            self.out(text)
            if code != 0:
                self.out("✖ Commit failed, nothing was sent.")
                return
        else:
            self._git("fetch", "--quiet")
            _, ahead = self._git("rev-list", "--count", "@{u}..HEAD")
            if ahead.strip() in ("", "0"):
                self.out("Nothing new to send: GitHub already has these files.")
                self.msgs.put(("info", "Nothing new to send: GitHub already has these files."))
                return
            msg = f"{ahead.strip()} waiting commit(s)"
        for attempt in (1, 2):
            self.out("$ git pull --rebase --autostash")
            code, text = self._git("-c", f"user.name=LabBot {machine_name()}",
                                   "-c", "user.email=labbot@localhost",
                                   "pull", "--rebase", "--autostash")
            self.out(text or "(no output)")
            if code != 0:
                _, conflicts = self._git("diff", "--name-only", "--diff-filter=U")
                self._git("rebase", "--abort")
                self.out("✖ Conflict with GitHub, nothing was sent. The same lines were changed "
                         "here and on GitHub in:\n" + (conflicts.strip() or "(see the output above)")
                         + "\nYour commit is kept here (git log). Nothing was forced.")
                return
            self.out("$ git push")
            code, text = self._git("push")
            self.out(text or "(no output)")
            if code == 0:
                self.out(f"✔ Sent: {msg}")
                self.msgs.put(("info", "The sequences are on GitHub.\n\nOn the laptop: pull "
                                       "(VS Code: Sync) to get them."))
                return
            if "read only" in text.lower() or "denied" in text.lower():
                self.out("✖ GitHub refused: this machine's key has no write access. "
                         "See RASPBERRY_PI.md part 8. The commit is kept here and goes along "
                         "with the next send.")
                return
        self.out("✖ Could not send (GitHub kept changing). Nothing was forced. The commit is "
                 "kept here; press Send again.")

    # ------------------------------------------------------------ upload
    def upload(self):
        name = self.fw_var.get()
        loader = shutil.which("teensy_loader_cli")
        pio = find_pio()
        if serial is None:
            messagebox.showerror("pyserial missing", "Install pyserial first.")
            return
        if loader:
            ok, text = prebuilt_state(name)
            if not ok:
                messagebox.showerror("Firmware is out of date", f"{name}: {text}.")
                return
        elif not pio:
            messagebox.showerror("Uploader missing",
                                 "teensy_loader_cli is not installed. See RASPBERRY_PI.md part 7.")
            return
        port = find_teensy()
        if not port:
            messagebox.showerror("Teensy not found",
                                 "No Teensy on USB. Check the cable (it must carry data).")
            return
        if not messagebox.askokcancel(
                "Upload firmware",
                f"Upload {name} to the Teensy on {port}?\n\n"
                "The Teensy restarts and every motor stops. The drivers stay off "
                "until a GUI enables them again."):
            return
        self.worker(self._upload, name, port, loader, pio)

    def _upload(self, name, port, loader, pio):
        if loader:
            ok = self._upload_loader(name, port, loader)
        else:
            ok = self._upload_pio(name, pio)
        if not ok:
            self.out(f"✖ Upload of {name} FAILED.")
            return
        self._verify(name)

    def _upload_loader(self, name, port, loader):
        hexfile = fw_dir(name) / "prebuilt" / "firmware.hex"
        self.out(f"Restarting the Teensy on {port} into its bootloader ...")
        try:
            s = serial.Serial(port, 134)    # PJRC soft reboot: 134 baud = go to the bootloader
            s.close()
        except (serial.SerialException, OSError) as e:
            self.out(f"(soft reboot failed: {e}; press the white button on the Teensy)")
        cmd = [loader, "--mcu=TEENSY41", "-w", "-v", str(hexfile)]
        self.out("$ " + " ".join(cmd))
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        lines = queue.Queue()
        threading.Thread(target=lambda: [lines.put(l) for l in p.stdout], daemon=True).start()
        t0, hinted = time.time(), False
        while p.poll() is None:
            try:
                self.out(lines.get(timeout=0.5))
            except queue.Empty:
                pass
            if not hinted and time.time() - t0 > LOADER_WAIT_HINT_S:
                self.out("Still waiting: press the white button on the Teensy once.")
                hinted = True
            if time.time() - t0 > LOADER_TIMEOUT_S:
                p.kill()
                self.out("Gave up after 60 s: the Teensy never entered its bootloader.")
                return False
        while not lines.empty():
            self.out(lines.get())
        return p.returncode == 0

    def _upload_pio(self, name, pio):
        cmd = [pio, "run", "-d", str(fw_dir(name)), "-t", "upload"]
        self.out("$ " + " ".join(cmd) + "   (builds first, takes a while)")
        r = subprocess.run(cmd, capture_output=True, text=True)
        for line in (r.stdout + r.stderr).splitlines()[-6:]:
            self.out(line)
        return r.returncode == 0

    def _verify(self, name):
        query, expect = FIRMWARES[name]
        self.out("Waiting for the Teensy to come back ...")
        t0, port = time.time(), None
        time.sleep(1.5)
        while time.time() - t0 < PORT_RETURN_S:
            port = find_teensy()
            if port:
                break
            time.sleep(0.5)
        if not port:
            self.out("✖ The Teensy did not come back on USB. Unplug it and plug it in again.")
            return
        time.sleep(1.0)
        reply = ""
        try:
            s = serial.Serial(port, 115200, timeout=0.3)
            time.sleep(0.3)
            s.reset_input_buffer()
            s.write((query + "\n").encode())
            time.sleep(0.5)
            reply = s.read(2000).decode(errors="replace").strip()
            s.close()
        except (serial.SerialException, OSError) as e:
            self.out(f"✖ Could not open {port}: {e}")
            return
        self.out(f"{query!r} -> {reply!r}")
        if any(l.startswith(expect) for l in reply.splitlines()):
            self.out(f"✔ {name} is running on the Teensy ({port}).")
            self.msgs.put(("info", f"{name} was uploaded and answers on {port}."))
        else:
            self.out(f"✖ Uploaded, but {name} does not answer as expected. "
                     "Unplug the Teensy, plug it in again and start the GUI.")


def main():
    moved = move_local_files()                # before anything reads them
    root = tk.Tk()
    app = Launcher(root)
    for m in moved:
        app.out(f"Moved to the new folder: {m}")
    root.mainloop()


if __name__ == "__main__":
    main()
