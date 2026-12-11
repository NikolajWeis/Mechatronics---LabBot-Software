"""
camera_page.py -- the Camera tab (user, 2026-12-06): calibration and test runs of the
station camera, in two halves:

  Line detection (left)   the line between the liquid and the pellet in a tube, with the
                          previous group's method (line_detector.py). Calibrated by clicking
                          the tube axis (bottom + top point) in the camera image: the tube
                          sits on a fixed seat, which we moved a bit in +X (room for the
                          pipette tip in the picture), so the tube is elsewhere in the image
                          than in their phase_detector.py. Scan now = one measurement.
  Tip analysis (right)    is the liquid in the pipette tip clear, or is there pellet in it
                          (tip_section.py / tip_analyzer.py: changed from a clear reference
                          picture, the buddy's grums.py method, + dark spots in the light).

In a run (user, 2026-12-07): a CAMERA row calls take_line(): a fresh picture (the camera
is opened if needed; without a camera: the picture opened here, for test mode), the line,
and 'Camera pipetting depth' = 'Camera pipetting zero' + (line depth - "Aspirate above the
line") along the tube (at most "Max depth"); no clear line = 'Camera pipetting position'
(the default). A pop-up shows the picture, a live view and the values (it does not wait).

The top bar is shared: camera on / off, Open image (test with a saved picture), Save image.
Settings (camera number, calibration) are saved in settings.json under "camera".

Needs OpenCV, NumPy and Pillow. Without them the GUI still starts and this tab says what
to install. Raspberry Pi:
    sudo apt install python3-opencv python3-numpy python3-pil python3-pil.imagetk
Laptop:
    python -m pip install opencv-python numpy pillow
"""

import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from axes import CAMERA_DEFAULT, CAMERA_SIP, CAMERA_ZERO, SIP_STEP_MM
from ui import ScrollColumn

try:
    import cv2
    import numpy as np
    from PIL import Image, ImageTk

    from camera import Camera
    from line_detector import PREVIOUS_GROUP, LineConfig, depth_from_top, draw_overlay, find_line
    from tip_section import TipSection
    from tip_analyzer import draw_tip, zoom_box
    MISSING = ""
except ImportError as _exc:                     # the GUI must start without them
    MISSING = str(_exc)

HERE = os.path.dirname(os.path.abspath(__file__))
IMAGE_DIR = os.path.join(HERE, "camera_images")      # Save image / Open image start here
LIVE_MS = 100                                         # live view: about 10 pictures a second
MAX_RESULTS = 200
DEFAULT_ASPIRATE_OFFSET = 3.0                         # theirs: vision_z_offset_mm (recipe)
DEFAULT_MAX_DEPTH = 35.0      # mm into the tube at most (40 mm tube - 5; theirs: 38 max)
UL_PER_MM = 17.5              # plunger: ul per mm (the previous group's ul_per_mm, unverified)
PUMP_VOLUME = "Pump tube liquid volume"
# a run's picture (user, 2026-12-07: the first picture after opening was too dark): the
# camera's auto exposure needs time after opening; no clear line = a new picture, up to
# LINE_ATTEMPTS pictures in all
OPEN_SETTLE_S = 1.5
LINE_ATTEMPTS = 3
RETRY_MS = 500
# the CAMERA TIP pop-up says what the real run would do (user, 2026-12-07; the show goes on)
TIP_OK_TEXT = "Liquid OK (will be moved on)"
TIP_BAD_TEXT = "The liquid will be discarded in the real scenario"               # the plunger travel: fixed (user)

DEFAULT_SETTINGS = {
    "index": 0,
    "detect_live": True,
    "line": {"bottom": list(PREVIOUS_GROUP["bottom"]) if not MISSING else [384, 438],
             "top": list(PREVIOUS_GROUP["top"]) if not MISSING else [199, 253],
             "scan_length_mm": 20.0, "tube_length_mm": 40.0, "threshold": 3.0,
             "aspirate_offset_mm": DEFAULT_ASPIRATE_OFFSET,
             "max_depth_mm": DEFAULT_MAX_DEPTH, "resolution": None},
}


def read_image(path):
    """cv2.imread that also works with non-ASCII paths on Windows (e.g. 'område')."""
    data = np.fromfile(path, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("not an image OpenCV can read")
    return img


def write_image(path, img):
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise ValueError(f"can't save as {ext}")
    buf.tofile(path)


class ImageView(ttk.Frame):
    """A canvas showing an OpenCV image scaled to fit. Clicks are reported in IMAGE pixels."""

    def __init__(self, parent, on_click=None):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, bg="#202020", highlightthickness=0, height=240,
                                cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.item = None
        self.text = self.canvas.create_text(10, 10, anchor="nw", fill="#bbb", text="")
        self.photo = None
        self.scale, self.ox, self.oy = 1.0, 0, 0
        self.size = None                         # (w, h) of the image shown
        self.crop0 = (0, 0)                      # top-left of the part shown (zoom)
        self.on_click = on_click
        self.canvas.bind("<Button-1>", self._click)

    def message(self, text):
        self.canvas.itemconfigure(self.text, text=text)
        self.canvas.tag_raise(self.text)

    def show(self, img, crop=None):
        """crop = (x0, y0, x1, y1): show only that part (clicks still in full-image pixels)."""
        self.crop0 = (0, 0)
        if crop is not None:
            x0, y0, x1, y1 = crop
            img = img[y0:y1, x0:x1]
            self.crop0 = (x0, y0)
        cw, ch = max(10, self.canvas.winfo_width()), max(10, self.canvas.winfo_height())
        h, w = img.shape[:2]
        s = min(cw / w, ch / h)
        nw, nh = max(1, int(w * s)), max(1, int(h * s))
        small = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if s < 1
                           else cv2.INTER_LINEAR)
        self.photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)))
        self.scale, self.ox, self.oy, self.size = s, (cw - nw) // 2, (ch - nh) // 2, (w, h)
        if self.item is None:
            self.item = self.canvas.create_image(self.ox, self.oy, anchor="nw", image=self.photo)
        else:
            self.canvas.coords(self.item, self.ox, self.oy)
            self.canvas.itemconfigure(self.item, image=self.photo)
        self.canvas.itemconfigure(self.text, text="")

    def clear(self):
        if self.item is not None:
            self.canvas.delete(self.item)
            self.item, self.photo, self.size = None, None, None

    def _click(self, e):
        if self.size is None or self.on_click is None:
            return
        x = round((e.x - self.ox) / self.scale)
        y = round((e.y - self.oy) / self.scale)
        w, h = self.size
        if 0 <= x < w and 0 <= y < h:
            self.on_click(x + self.crop0[0], y + self.crop0[1])


class CameraPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        st = app.settings.get("camera")
        # the last picture of a run (LINE / SURFACE / TIP) with its drawing, for the start
        # screen (user, 2026-12-11): (image, caption); shot_id counts up at every new one
        self.last_shot, self.shot_id = None, 0
        st = st if isinstance(st, dict) else {}
        self.cfg_raw = {**DEFAULT_SETTINGS["line"], **(st.get("line") or {})}
        self.columnconfigure((0, 1), weight=1, uniform="half")
        self.rowconfigure(1, weight=1)
        if MISSING:
            self._build_missing()
            return
        self.camera = Camera()
        self.opening = False
        self.source = "none"                    # "live" | "file" | "result" | "none"
        self.still = None                       # the image shown when not live
        self.still_name = ""
        self.last_frame = None                  # the last picture shown (raw)
        self.last_result = None
        self.results = {}                       # tree iid -> (frame, result, cfg)
        self.picking = None                     # "bottom" | "top" while waiting for a click
        self.done = queue.Queue()               # worker threads -> Tk (Tk isn't thread-safe)
        self._build_top(st)
        self._build_line()
        self._build_tip()
        self._show_cfg()
        self.after(LIVE_MS, self._tick)

    # ------------------------------------------------------------------ layout
    def _build_missing(self):
        f = ttk.Frame(self, padding=20)
        f.grid(row=0, column=0, columnspan=2, sticky="nw")
        ttk.Label(f, text="The Camera tab needs OpenCV, NumPy and Pillow.",
                  font=("Segoe UI", 13, "bold")).pack(anchor="w")
        ttk.Label(f, text=f"Missing: {MISSING}", foreground="#b00").pack(anchor="w", pady=4)
        ttk.Label(f, justify="left", text=(
            "Raspberry Pi (in a terminal, then restart the GUI):\n"
            "    sudo apt install python3-opencv python3-numpy python3-pil python3-pil.imagetk\n\n"
            "Laptop:\n"
            "    python -m pip install opencv-python numpy pillow")).pack(anchor="w", pady=6)

    def _build_top(self, st):
        f = ttk.Frame(self)
        f.grid(row=0, column=0, columnspan=2, sticky="ew", padx=4, pady=(4, 0))
        ttk.Label(f, text="Camera no.").pack(side="left")
        self.index_var = tk.StringVar(value=str(st.get("index", 0)))
        sb = ttk.Spinbox(f, from_=0, to=9, width=3, textvariable=self.index_var,
                         command=self.app.schedule_save)
        sb.pack(side="left", padx=(2, 6))
        self.b_cam = ttk.Button(f, text="Start camera", command=self.toggle_camera)
        self.b_cam.pack(side="left")
        self.b_live = ttk.Button(f, text="Back to live", command=self.back_to_live)
        self.b_live.pack(side="left", padx=(6, 0))
        ttk.Button(f, text="Open image...", command=self.open_image).pack(side="left", padx=6)
        ttk.Button(f, text="Save image...", command=self.save_image).pack(side="left")
        self.status_var = tk.StringVar(value="Camera off. Start camera, or Open image to test "
                                             "with a saved picture.")
        ttk.Label(f, textvariable=self.status_var, foreground="#2a6099").pack(
            side="left", padx=10)

    def _build_line(self):
        lf = ttk.LabelFrame(self, text="Line detection  (liquid / pellet line in the tube)",
                            padding=6)
        lf.grid(row=1, column=0, sticky="nsew", padx=4, pady=4)
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(0, weight=3)
        lf.rowconfigure(3, weight=2)
        self.view = ImageView(lf, on_click=self._image_click)
        self.view.grid(row=0, column=0, sticky="nsew")

        bar = ttk.Frame(lf)
        bar.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.b_scan = ttk.Button(bar, text="Scan now", command=self.scan_now)
        self.b_scan.pack(side="left")
        self.live_var = tk.BooleanVar(value=bool(
            (self.app.settings.get("camera") or {}).get("detect_live", True)))
        ttk.Checkbutton(bar, text="Show the line live", variable=self.live_var,
                        command=self._changed).pack(side="left", padx=8)
        self.result_var = tk.StringVar(value="")
        self.result_lbl = tk.Label(bar, textvariable=self.result_var, font=("Segoe UI", 12, "bold"))
        self.result_lbl.pack(side="left", padx=8)

        # the jump along the tube axis (left = bottom point, right = top point), with the
        # threshold: helps choosing the threshold
        self.plot = tk.Canvas(lf, height=70, bg="white", highlightthickness=1,
                              highlightbackground="#ccc")
        self.plot.grid(row=2, column=0, sticky="ew", pady=(4, 0))

        scroll = ScrollColumn(lf)
        scroll.grid(row=3, column=0, sticky="nsew", pady=(6, 0))
        c = scroll.inner
        c.columnconfigure(0, weight=1)

        cal = ttk.LabelFrame(c, text="Calibration (pixels in the camera image)", padding=6)
        cal.grid(row=0, column=0, sticky="ew")
        ttk.Label(cal, foreground="#666", wraplength=560, justify="left", text=(
            "Put a tube with a clear line on the seat. Click 'Pick in image', then click the "
            "tube's centre line at the BOTTOM of the scanned part, then the same for the TOP. "
            "The green line must follow the tube's middle. The scanned part is 'Scan length' "
            "mm long and its top is 'Tube length - Scan length' mm below the tube's top "
            "(e.g. 20 of 40 mm).")).grid(row=0, column=0, columnspan=6, sticky="w")
        self.pt_vars = {}
        for r, (key, label) in enumerate((("bottom", "Bottom point"), ("top", "Top point")),
                                         start=1):
            ttk.Label(cal, text=label).grid(row=r, column=0, sticky="w", pady=2)
            vx, vy = tk.StringVar(), tk.StringVar()
            for col, (t, v) in enumerate((("x", vx), ("y", vy))):
                ttk.Label(cal, text=t).grid(row=r, column=1 + 2 * col, sticky="e", padx=(6, 2))
                e = ttk.Spinbox(cal, from_=0, to=9999, increment=1, width=6, textvariable=v,
                                command=self._fields_changed)
                e.grid(row=r, column=2 + 2 * col, sticky="w")
                e.bind("<FocusOut>", lambda ev: self._fields_changed())
                e.bind("<Return>", lambda ev: self._fields_changed())
            ttk.Button(cal, text="Pick in image",
                       command=lambda k=key: self.start_pick(k)).grid(row=r, column=5, padx=6)
            self.pt_vars[key] = (vx, vy)
        self.num_vars = {}
        nums = (("scan_length_mm", "Scan length (mm)"), ("tube_length_mm", "Tube length (mm)"),
                ("threshold", "Threshold (signal)"),
                ("aspirate_offset_mm", "Aspirate above the line (mm)"),
                ("max_depth_mm", "Max depth into the tube (mm)"))
        nf = ttk.Frame(cal)
        nf.grid(row=3, column=0, columnspan=6, sticky="w", pady=(4, 0))
        for i, (key, label) in enumerate(nums):
            ttk.Label(nf, text=label).grid(row=i // 2, column=(i % 2) * 2, sticky="w",
                                           padx=(0 if i % 2 == 0 else 14, 4), pady=2)
            v = tk.StringVar()
            e = ttk.Entry(nf, textvariable=v, width=7)
            e.grid(row=i // 2, column=(i % 2) * 2 + 1, sticky="w")
            e.bind("<FocusOut>", lambda ev: self._fields_changed())
            e.bind("<Return>", lambda ev: self._fields_changed())
            self.num_vars[key] = v
        bf = ttk.Frame(cal)
        bf.grid(row=4, column=0, columnspan=6, sticky="w", pady=(6, 0))
        # (the "Previous group's values" button was removed for the presentation, user
        # 2026-12-07; previous_values is kept but not offered)
        self.cal_var = tk.StringVar(value="")
        self.cal_lbl = ttk.Label(bf, textvariable=self.cal_var, foreground="#666")
        self.cal_lbl.pack(side="left", padx=8)

        rf = ttk.LabelFrame(c, text="Scans (double-click one to see its picture again)",
                            padding=6)
        rf.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        rf.columnconfigure(0, weight=1)
        cols = ("time", "source", "line", "aspirate", "strength")
        self.tree = ttk.Treeview(rf, columns=cols, show="headings", height=5)
        for col, text, w in (("time", "Time", 80), ("source", "Picture", 150),
                             ("line", "Line (mm from top)", 140),
                             ("aspirate", "Aspirate at (mm from top)", 170),
                             ("strength", "Strength", 80)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=w, anchor="w")
        self.tree.grid(row=0, column=0, sticky="ew")
        tsb = ttk.Scrollbar(rf, orient="vertical", command=self.tree.yview)
        tsb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=tsb.set)
        self.tree.bind("<Double-1>", lambda e: self.show_result())
        ttk.Button(rf, text="Clear list", command=self.clear_results).grid(
            row=1, column=0, sticky="w", pady=(4, 0))
        scroll.fit_width()

    def _build_tip(self):
        self.tip = TipSection(self, self, ImageView, read_image, write_image, IMAGE_DIR, HERE)
        self.tip.grid(row=1, column=1, sticky="nsew", padx=4, pady=4)

    # ------------------------------------------------------------------ settings
    def settings(self):
        if MISSING:                              # keep what the file had
            return {**(self.app.settings.get("camera") or {}), "line": self.cfg_raw}
        try:
            idx = int(self.index_var.get())
        except ValueError:
            idx = 0
        return {"index": idx, "detect_live": bool(self.live_var.get()), "line": self.cfg_raw,
                "tip": self.tip.settings()}

    def _changed(self):
        self.app.schedule_save()

    def cfg(self):
        c = self.cfg_raw
        return LineConfig(bottom=tuple(int(v) for v in c["bottom"]),
                          top=tuple(int(v) for v in c["top"]),
                          scan_length_mm=float(c["scan_length_mm"]),
                          tube_length_mm=float(c["tube_length_mm"]),
                          threshold=float(c["threshold"]))

    def _show_cfg(self):
        c = self.cfg_raw
        for key in ("bottom", "top"):
            vx, vy = self.pt_vars[key]
            vx.set(str(int(c[key][0])))
            vy.set(str(int(c[key][1])))
        for key, v in self.num_vars.items():
            v.set(f"{float(c[key]):g}")
        self._cal_note()

    def _cal_note(self, frame_size=None):
        res = self.cfg_raw.get("resolution")
        txt, colour = "", "#666"
        if res:
            txt = f"Calibrated on a {res[0]} x {res[1]} picture."
            if frame_size and tuple(frame_size) != tuple(res):
                txt = (f"This picture is {frame_size[0]} x {frame_size[1]}, the calibration "
                       f"is for {res[0]} x {res[1]}: calibrate again.")
                colour = "#c06000"
        self.cal_var.set(txt)
        self.cal_lbl.configure(foreground=colour)

    def _fields_changed(self):
        c = dict(self.cfg_raw)
        try:
            for key in ("bottom", "top"):
                vx, vy = self.pt_vars[key]
                c[key] = [int(float(vx.get())), int(float(vy.get()))]
            for key, v in self.num_vars.items():
                c[key] = float(v.get().replace(",", "."))
        except ValueError:
            self._show_cfg()                         # not a number: back to the saved value
            return
        if c["scan_length_mm"] <= 0 or c["tube_length_mm"] <= 0 or c["threshold"] < 0:
            self._show_cfg()
            return
        if c["bottom"] == c["top"]:
            self._show_cfg()
            return
        if c != self.cfg_raw:
            if (c["bottom"], c["top"]) != (self.cfg_raw["bottom"], self.cfg_raw["top"]) \
                    and self.last_frame is not None:
                h, w = self.last_frame.shape[:2]
                c["resolution"] = [w, h]
            self.cfg_raw = c
            self._show_cfg()
            self._redraw_still()
            self._changed()

    def previous_values(self):
        if not messagebox.askyesno("Camera", "Put back the previous group's values?\n\n"
                                   "Bottom (384, 438), top (199, 253), scan 20 mm of a 40 mm "
                                   "tube, threshold 3.0, aspirate 3 mm above the line.\n\n"
                                   "(Our seat is moved, so the points will need a new "
                                   "calibration.)", parent=self):
            return
        self.cfg_raw = {**DEFAULT_SETTINGS["line"], "resolution": None}
        self._show_cfg()
        self._redraw_still()
        self._changed()

    # ------------------------------------------------------------------ calibration
    def start_pick(self, key):
        if self.last_frame is None:
            messagebox.showinfo("Camera", "No picture yet: Start camera or Open image first.",
                                parent=self)
            return
        self.picking = key
        self.status_var.set(f"Click the tube's centre line at the {key.upper()} of the scanned "
                            f"part (in the picture).")

    def _image_click(self, x, y):
        if not self.picking:
            return
        key, self.picking = self.picking, None
        vx, vy = self.pt_vars[key]
        vx.set(str(x))
        vy.set(str(y))
        self._fields_changed()
        self.status_var.set(f"{key.capitalize()} point = ({x}, {y}).")

    # ------------------------------------------------------------------ camera
    def toggle_camera(self):
        if self.opening:
            return
        if self.camera.is_open:
            self.camera.close()
            self.b_cam.configure(text="Start camera")
            if self.source == "live":
                self.source = "none"
            self.status_var.set("Camera off.")
            return
        try:
            idx = int(self.index_var.get())
        except ValueError:
            idx = 0
        self.opening = True
        self.b_cam.configure(text="Opening...", state="disabled")
        self.status_var.set(f"Opening camera {idx}...")

        def work():
            try:
                self.camera.open(idx)
                err = ""
            except Exception as exc:              # noqa: BLE001 (shown to the user)
                err = str(exc)
            self.done.put(lambda: self._opened(err))
        threading.Thread(target=work, daemon=True).start()

    def _opened(self, err):
        self.opening = False
        self.b_cam.configure(state="normal",
                             text="Stop camera" if not err else "Start camera")
        if err:
            self.status_var.set(err)
            return
        self.source = "live"
        f = self.camera.latest()
        size = f"{f.shape[1]} x {f.shape[0]}" if f is not None else "?"
        self.status_var.set(f"Camera {self.camera.index} on ({size}).")
        self.app.log(f"Camera {self.camera.index} on ({size})")

    def back_to_live(self):
        if not self.camera.is_open:
            self.status_var.set("The camera is off: Start camera first.")
            return
        self.source = "live"
        self.status_var.set(f"Live (camera {self.camera.index}).")

    def close(self):
        """Called when the GUI closes."""
        if not MISSING:
            self.camera.close()

    # ------------------------------------------------------------------ in a run: CAMERA LINE
    def take_line(self, callback, surface=False):
        """A CAMERA LINE row (sequence.py): picture -> line -> 'Camera pipetting depth' ->
        pop-up. callback(ok, error): called once the place is worked out (ok) or can't be
        (error). Never blocks Tk. The pop-up stays open while the pipette works (user,
        2026-12-07)."""
        self._destroy_line_dialog()                       # the previous tube's, if still open
        if surface:
            self._destroy_surface_dialog()                # the previous tube's reference
        self.line_cb = callback
        self.app.positions.set_camera_line(None)          # never the previous tube's value
        self.line_surface = surface       # CAMERA SURFACE: the TOP line -> the sips
        if surface:
            self.app.positions.set_camera_surface(None)
        self.line_try = 1
        self._grab(self._line_frame)

    def take_tip(self, callback):
        """A CAMERA TIP row (the show, user 2026-12-07): picture of the tip -> the tip analysis
        (area + reference from this tab) -> pop-up with a CLEAR / NOT CLEAR flag. Never
        waits: callback(True, "") at once, also when it can't analyse (the show goes on)."""
        self._destroy_line_dialog()
        self.line_cb = callback
        self.last_tip = None            # Main Control IF CLEAR / DIRTY: set by the result
        self._grab(self._tip_frame)

    def _grab(self, handler):
        """A fresh picture for a run -> handler(frame or None, source, error) on the Tk side:
        the open camera, else (test) the picture opened here, else open the camera."""
        if MISSING:
            handler(None, "", f"no camera software ({MISSING})")
            return
        if self.camera.is_open:
            def work():
                frame = self.camera.fresh_frame()
                self.done.put(lambda: handler(
                    frame, f"camera {self.camera.index}",
                    "" if frame is not None else "no new picture from the camera"))
            threading.Thread(target=work, daemon=True).start()
        elif self.source in ("file", "result") and self.still is not None:
            handler(self.still, self.still_name, "")      # test: the picture opened here
        else:
            try:
                idx = int(self.index_var.get())
            except ValueError:
                idx = 0

            def work():
                frame, err = None, ""
                try:
                    self.camera.open(idx)
                    time.sleep(OPEN_SETTLE_S)          # auto exposure: the first ones are dark
                    frame = self.camera.fresh_frame()
                    if frame is None:
                        err = "no picture from the camera"
                except Exception as exc:              # noqa: BLE001 (shown to the user)
                    err = f"camera {idx} did not open: {exc}"
                self.done.put(lambda: self._line_opened(frame, idx, err, handler))
            threading.Thread(target=work, daemon=True).start()

    def _line_opened(self, frame, idx, err, handler):
        if self.camera.is_open:
            self.source = "live"
            self.b_cam.configure(text="Stop camera")
        handler(frame, f"camera {idx}", err)

    def _line_frame(self, frame, source, err):
        """Tk side: work out the place, remember it, show the pop-up."""
        if getattr(self, "line_cb", None) is None:
            return                                         # stopped meanwhile
        store = self.app.positions
        c = self.cfg_raw
        margin = float(c.get("aspirate_offset_mm", DEFAULT_ASPIRATE_OFFSET))
        max_depth = float(c.get("max_depth_mm", DEFAULT_MAX_DEPTH))
        surface = getattr(self, "line_surface", False)
        res = (find_line(frame, self.cfg(), pick="top" if surface else "deepest")
               if frame is not None and not MISSING else None)
        tries = getattr(self, "line_try", LINE_ATTEMPTS)
        if not (res and res.found) and tries < LINE_ATTEMPTS and self.camera.is_open:
            # no clear line (or no picture): a new picture (not in test mode: the same still)
            if res is not None:
                self._add_result(frame, f"{source} (try {tries})", res,
                                 float(c.get("aspirate_offset_mm", DEFAULT_ASPIRATE_OFFSET)))
            self.line_try = tries + 1
            self.app.log(f"Camera line: no clear line on picture {tries} of {LINE_ATTEMPTS} "
                         f"({err or f'strength {res.strength:.1f}'}): a new picture")
            self.after(RETRY_MS, lambda: self._grab(self._line_frame)
                       if getattr(self, "line_cb", None) is not None else None)
            return
        if tries > 1:
            source = f"{source} (picture {tries})"
        if surface:
            self._surface_frame(frame, res, source, err, max_depth)
            return
        out = dict(found=bool(res and res.found), depth_mm=res.depth_mm if res else None,
                   strength=res.strength if res else None, source=source)
        error = ""
        try:
            if out["found"]:
                out.update(store.camera_target(res.depth_mm, margin, max_depth), default=False)
            else:
                out.update(store.camera_default(), default=True, d_mm=None)
                out["reason"] = err or (f"strength {res.strength:.1f}, needs "
                                        f"{float(c['threshold']):g}")
        except ValueError as exc:
            error = str(exc)
        if not error:
            store.set_camera_line(out)
        if frame is not None and not MISSING:
            self._add_result(frame, source, res, margin)
        self.app.log("Camera line: " + (
            error if error else
            f"line {out['depth_mm']} mm from the top -> {out['d_mm']} mm into the tube, "
            f"X {out['X']:.2f} / Z1 {out['Z1']:.2f}" if out["found"] else
            f"no clear line ({out['reason']}): default '{CAMERA_DEFAULT}' X {out['X']:.2f} / Z1 {out['Z1']:.2f}"))
        self._line_popup(frame, res, out, margin, max_depth, error)

    def _surface_frame(self, frame, res, source, err, max_depth):
        """CAMERA SURFACE: the liquid's top line = where the sips start; sip k = k x 5 mm
        below it (no line: from the tube entrance). Pop-up with the sips marked; no waiting."""
        store = self.app.positions
        found = bool(res and res.found)
        top = float(res.depth_mm) if found else 0.0
        top = max(0.0, min(top, max_depth))
        error = ""
        try:
            store.camera_target(0.0, 0.0, 0.0)              # the zero + entry are taught
        except ValueError as exc:
            error = str(exc)
        store.set_camera_surface(None if error else dict(
            surface_mm=top, max_depth=max_depth, found=found, source=source))
        sips = [k for k in range(1, 100) if top + SIP_STEP_MM * k <= max_depth + 1e-9]
        if frame is not None and not MISSING and res is not None:
            self._add_result(frame, source + " (surface)", res, 0.0)
        reason = err or (f"strength {res.strength:.1f}" if res is not None else "no picture")
        self.app.log("Camera surface: " + (error if error else (
            f"top line {top:g} mm from the top" if found else
            f"no line ({reason}): the sips start at the tube entrance")
            + f"; sips every {SIP_STEP_MM:g} mm: {len(sips)} down to {max_depth:g} mm"))
        d, still, big = self._popup("Camera: liquid surface (reference)",
                                    "Picture: the surface and the sips", reference=True)
        if still is not None:
            if frame is not None:
                shown = draw_overlay(frame, res, self.cfg())
                for k in sips:
                    self._mark_pipette(shown, top + SIP_STEP_MM * k, str(k))
                self._show_later(still, shown)
                self._remember_shot(shown, (f"Liquid surface {top:g} mm" if found
                                            else "Liquid surface: no line"))
            else:
                still.message("no picture")
        if error:
            lines = [("Cannot work out the sips: the run is stopped", big), (error, None)]
        else:
            lines = [((f"Liquid surface: {top:g} mm from the top of the tube" if found else
                       f"No line found ({reason}): the sips start at the tube entrance"), big),
                     (f"Sips every {SIP_STEP_MM:g} mm below it along the tube (cyan): "
                      + (", ".join(f"{k}: {top + SIP_STEP_MM * k:g} mm" for k in sips)
                         or "none") + f"   (max depth {max_depth:g} mm)", None)]
        self._popup_bottom(d, lines, big, error, reference=True)
        self._go_on(error)

    def _add_result(self, frame, source, res, margin):
        """The picture also goes in this tab's result list (like Scan now)."""
        asp = round(res.depth_mm - margin, 1) if res.found else None
        iid = self.tree.insert("", 0, values=(
            time.strftime("%H:%M:%S"), f"run: {source}",
            f"{res.depth_mm}" if res.found else "no clear line",
            f"{asp}" if asp is not None else "-", f"{res.strength:.1f}"),
            tags=("ok" if res.found else "bad",))
        self.tree.tag_configure("bad", foreground="#c0392b")
        self.results[iid] = (frame, source)
        for old in self.tree.get_children()[MAX_RESULTS:]:
            self.tree.delete(old)
            self.results.pop(old, None)

    # ------------------------------------------------------------------ the run's pop-up
    def _popup(self, title, left_title, reference=False):
        """The run's camera pop-up: (window, the picture's ImageView or None, big font). The
        right half is a live view (fed in _tick while the camera is open).
        reference=True (CAMERA SURFACE, user 2026-12-07): its own window on the LEFT, only the
        picture; it stays next to the tip pop-ups (those go on the right) until CAMERA CLOSE,
        Stop, the next SURFACE / LINE picture or its own Close."""
        d = tk.Toplevel(self.app.root)
        if reference:
            self.surface_dialog = d
            d.protocol("WM_DELETE_WINDOW", self._destroy_surface_dialog)
            d.geometry("+0+0")
        else:
            self.line_dialog, self.line_error, self.line_live = d, False, None
            d.protocol("WM_DELETE_WINDOW", self._destroy_line_dialog)
            if getattr(self, "surface_dialog", None) is not None:
                d.geometry("-0+0")                     # right edge: the reference is on the left
        d.title(title)
        d.transient(self.app.root)
        d.attributes("-topmost", True)
        big = ("TkDefaultFont", 13, "bold")
        still = None
        if not MISSING:
            pics = ttk.Frame(d)
            pics.pack(padx=10, pady=(10, 4))
            for col, text in enumerate((left_title,) if reference else (left_title, "Live")):
                ttk.Label(pics, text=text, font=big).grid(row=0, column=col, sticky="w", padx=4)
            still = ImageView(pics)
            still.canvas.configure(width=400 if reference else 480,
                                   height=300 if reference else 360, cursor="arrow")
            still.grid(row=1, column=0, padx=4)
            if reference:
                return d, still, big
            live = ImageView(pics)
            live.canvas.configure(width=480, height=360, cursor="arrow")
            live.grid(row=1, column=1, padx=4)
            self.line_live = live
            if not self.camera.is_open:
                live.message("no live camera (test mode: the picture opened on the Camera tab)")
        return d, still, big

    @staticmethod
    def _show_later(view, img):
        """Drawn when the window has its real size (before that the canvas is 1 pixel)."""
        view.canvas.bind("<Configure>", lambda e: view.show(img))

    def _popup_bottom(self, d, lines, big, error, busy="Pipetting...", reference=False):
        for text, font, *colour in lines:
            ttk.Label(d, text=text, font=font, wraplength=400 if reference else 980,
                      justify="left", foreground=colour[0] if colour else "").pack(
                anchor="w", padx=12, pady=1)
        bf = ttk.Frame(d, padding=(12, 8, 12, 12))
        bf.pack()
        if reference:
            tk.Button(bf, text="Close", font=("TkDefaultFont", 12, "bold"), padx=14,
                      command=self._destroy_surface_dialog).pack(side="left", padx=6)
        elif error:
            tk.Button(bf, text="Close", font=("TkDefaultFont", 12, "bold"), padx=14,
                      command=self._destroy_line_dialog).pack(side="left", padx=6)
        else:
            ttk.Label(bf, text=busy, font=big, foreground="#2e8b57").pack(side="left", padx=6)
            tk.Button(bf, text="Stop", bg="#d9534f", fg="white",
                      font=("TkDefaultFont", 12, "bold"), padx=14,
                      command=self._line_stop).pack(side="left", padx=6)

    def _go_on(self, error=""):
        """Tell the runner: go on (or stop with the reason), once this call has returned."""
        cb, self.line_cb = self.line_cb, None
        if cb is not None:
            self.after(0, lambda: cb(not error, error))

    def _line_popup(self, frame, res, out, margin, max_depth, error):
        """Shows the picture (line + where it will pipette), a live view and the values. It
        does NOT wait (user, 2026-12-07): the run goes on at once; a CAMERA CLOSE row, the
        end of the sequence or a STOP closes it. Error (a point not taught): the run stops
        and the pop-up stays open with the reason."""
        d, still, big = self._popup("Camera: liquid line", "Picture: the line and where it pipettes")
        self.line_error = bool(error)
        if still is not None:
            if frame is not None:
                shown = draw_overlay(frame, res, self.cfg())
                if out.get("found") and out.get("d_mm") is not None:
                    self._mark_pipette(shown, out["d_mm"])
                self._show_later(still, shown)
                self._remember_shot(shown, (f"Liquid line {out['depth_mm']} mm" if out.get("found")
                                            else "Liquid line: none found (default used)"))
            else:
                still.message("no picture")
        if error:
            lines = [("Cannot work out where to pipette: the run is stopped", big), (error, None),
                     ("Teach it on the Positions tab, then run again.", None)]
        else:
            if out["found"]:
                head = (f"Line: {out['depth_mm']} mm from the top of the tube  (strength "
                        f"{out['strength']:.1f})", big)
                where = (f"Pipettes {out['d_mm']} mm into the tube from '{CAMERA_ZERO}' "
                         f"(line - {margin:g} mm, at most {max_depth:g} mm): the cyan mark", None)
            else:
                head = (f"No clear line: {out['reason']}", big)
                where = (f"The default is used: '{CAMERA_DEFAULT}'", None)
            store = self.app.positions
            vol, neutral = store.get("PUMP", PUMP_VOLUME), store.get("PUMP", "Pump Neutral")
            if vol is None:
                plunger = f"Plunger: '{PUMP_VOLUME}' is not set"
            else:
                mm = vol - (neutral or 0)
                plunger = (f"Plunger: {PUMP_VOLUME} = {vol:g} mm ({mm:g} mm from Neutral, about "
                           f"{mm * UL_PER_MM:.0f} ul at {UL_PER_MM:g} ul/mm)")
            lines = [head, where,
                     (f"Gantry: X {out['X']:.2f}   Y {out['Y']:.2f}   Z1 {out['Z1']:.2f} mm", big),
                     (plunger, None)]
        self._popup_bottom(d, lines, big, error)
        self._go_on(error)

    def _tip_frame(self, frame, source, err):
        """Tk side of a CAMERA TIP: analyse, remember in the tip list, show the flag."""
        if getattr(self, "line_cb", None) is None:
            return                                         # stopped meanwhile
        res = None
        if frame is not None and not MISSING:
            res, err = self.tip.analyse(frame)
            if res is not None:
                self.tip.record(frame, f"run: {source}", res)
        err = err or "no picture"
        self.last_tip = None if res is None else bool(res.clear)
        if res is None:
            self.app.log(f"Tip analysis ({source or 'run'}): no analysis: {err}")
        d, still, big = self._popup("Camera: pipette tip", "Picture: the tip")
        if still is not None:
            if frame is not None:
                cfg = self.tip.cfg()
                shown = draw_tip(frame, res, cfg, "" if res else err,
                                 crop=zoom_box(frame, cfg.roi))
                self._show_later(still, shown)
                self._remember_shot(shown, "Pipette tip: " + (
                    "NO ANALYSIS" if res is None else "CLEAR" if res.clear else "NOT CLEAR"))
            else:
                still.message("no picture")
        # what it would do in the real run (user, 2026-12-07: a message only, the show goes on)
        if res is None:
            flag, colour, bg = "NO ANALYSIS", "white", "#e08e0b"
            meaning = ""
            lines = [(err, None), ("Set the tip area and the clear reference on the Camera tab.",
                                   None)]
        else:
            flag, colour, bg = (("CLEAR", "white", "#2e8b57") if res.clear
                                else ("NOT CLEAR", "white", "#c0392b"))
            meaning = (TIP_OK_TEXT if res.clear else TIP_BAD_TEXT)
            cfg = self.tip.cfg()
            parts = []
            if res.changed_pct is not None:
                parts.append(f"changed from the clear tip {res.changed_pct:.1f}% "
                             f"(limit {cfg.max_changed_pct:g}%)")
            parts.append(f"dark spots {res.dark_pct:.1f}% (limit {cfg.max_dark_pct:g}%)")
            lines = [(",   ".join(parts), big)]
            if res.note:
                lines.append((res.note, None, "#c06000"))
        tk.Label(d, text=flag, bg=bg, fg=colour, font=("TkDefaultFont", 28, "bold"),
                 padx=30, pady=6).pack(fill="x", padx=12, pady=(4, 6))
        if meaning:
            tk.Label(d, text=meaning, fg=bg, font=("TkDefaultFont", 18, "bold")).pack(
                padx=12, pady=(0, 6))
            self.app.log(f"Tip analysis: {meaning}")
        self._popup_bottom(d, lines, big, "", busy="Running...")
        self.app.root.bell()
        self._go_on()

    def _remember_shot(self, img, caption):
        self.last_shot = (img, f"{time.strftime('%H:%M:%S')}  {caption}")
        self.shot_id += 1

    def _mark_pipette(self, img, d_mm, label="pipette"):
        """A cyan ring on the tube axis at d_mm below the tube's top (the same scale as the
        line: depth = tube length - fraction * scan length)."""
        cfg = self.cfg()
        if not cfg.scan_length_mm:
            return
        f = (cfg.tube_length_mm - d_mm) / cfg.scan_length_mm
        (bx, by), (tx, ty) = cfg.bottom, cfg.top
        p = (int(round(bx + f * (tx - bx))), int(round(by + f * (ty - by))))
        cv2.circle(img, p, 9, (255, 255, 0), 2)
        cv2.putText(img, label, (p[0] + 12, p[1] + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    (255, 255, 0), 2)

    def _line_stop(self):
        """Stop in the pop-up = STOP ALL (closes it too)."""
        self._destroy_line_dialog()
        self._destroy_surface_dialog()
        self.app.stop_all()

    def close_line_popup(self):
        """A CAMERA CLOSE row: the pipette is done, close the pop-up and the surface
        reference (none open = nothing)."""
        self._destroy_line_dialog()
        self._destroy_surface_dialog()

    def _destroy_surface_dialog(self):
        d, self.surface_dialog = getattr(self, "surface_dialog", None), None
        if d is not None:
            try:
                d.destroy()
            except tk.TclError:
                pass

    def _destroy_line_dialog(self):
        d, self.line_dialog = getattr(self, "line_dialog", None), None
        self.line_live = None
        if d is not None:
            try:
                d.destroy()
            except tk.TclError:
                pass

    def cancel_line(self):
        """The run stopped (STOP ALL) or that sequence ended: close the pop-up, except an
        error pop-up (it says why the run stopped)."""
        self.line_cb = None
        if not getattr(self, "line_error", False):
            self._destroy_line_dialog()

    def _tick(self):
        try:
            while not self.done.empty():
                self.done.get_nowait()()
            if self.camera.error and self.camera.cap is not None and not self.camera.is_open:
                self.status_var.set(self.camera.error)
                self.camera.close()
                self.b_cam.configure(text="Start camera")
                if self.source == "live":
                    self.source = "none"
            live = getattr(self, "line_live", None)
            if live is not None and self.camera.is_open:      # the pop-up's live view
                frame = self.camera.latest()
                if frame is not None:
                    try:
                        live.show(frame)
                    except tk.TclError:
                        self.line_live = None
            if self.source == "live" and self.app.current_page() == "camera":
                frame = self.camera.latest()
                if frame is not None:
                    self._show(frame, detect=self.live_var.get(), keep=False,
                               tip=self.tip.live_var.get())
        finally:
            self.after(LIVE_MS, self._tick)

    # ------------------------------------------------------------------ show / scan
    def _show(self, frame, detect=True, keep=True, tip=True):
        """Show a picture in both halves: the line (if detect) and the tip analysis (if tip).
        keep = also put the line result in the result line."""
        self.last_frame = frame
        self.tip.show(frame, analyse=tip)
        cfg = self.cfg()
        h, w = frame.shape[:2]
        self._cal_note((w, h))
        if detect:
            res = find_line(frame, cfg)
            self.view.show(draw_overlay(frame, res, cfg))
            self._plot(res, cfg)
            if keep or self.source == "live":
                self._result_text(res)
            return res
        shown = frame.copy()
        cv2.line(shown, cfg.bottom, cfg.top, (0, 220, 80), 2)
        self.view.show(shown)
        return None

    def _redraw_still(self):
        if self.source in ("file", "result") and self.still is not None:
            self._show(self.still, detect=True)

    def _result_text(self, res):
        if res.found:
            asp = round(res.depth_mm - float(self.cfg_raw["aspirate_offset_mm"]), 1)
            self.result_var.set(f"Line {res.depth_mm} mm from top, aspirate at {asp} mm "
                                f"(strength {res.strength:.1f})")
            self.result_lbl.configure(fg="#1d7a2e")
        else:
            self.result_var.set(f"No clear line (strength {res.strength:.1f} < "
                                f"{float(self.cfg_raw['threshold']):g})")
            self.result_lbl.configure(fg="#c0392b")

    def _plot(self, res, cfg):
        c = self.plot
        c.delete("all")
        w, h = max(50, c.winfo_width()), max(30, c.winfo_height())
        if res.jumps is None or len(res.jumps) < 2:
            return
        top = max(float(np.max(res.jumps)), cfg.threshold * 1.5, 1.0)
        n = len(res.jumps)

        def y(v):
            return h - 4 - (h - 16) * min(v, top) / top
        pts = []
        for i, v in enumerate(res.jumps):
            pts += [4 + (w - 8) * i / (n - 1), y(float(v))]
        c.create_line(*pts, fill="#2a6099")
        ty = y(cfg.threshold)
        c.create_line(4, ty, w - 4, ty, fill="#c0392b", dash=(4, 3))
        c.create_text(w - 6, ty - 2, anchor="se", fill="#c0392b", text="threshold",
                      font=("Segoe UI", 8))
        c.create_text(6, 2, anchor="nw", fill="#666", font=("Segoe UI", 8),
                      text="jump along the tube: bottom point (left) -> top point (right)")
        if res.found:
            i = int(round(res.fraction * (n - 1)))
            x = 4 + (w - 8) * i / (n - 1)
            c.create_line(x, 12, x, h - 2, fill="#1d7a2e", width=2)

    def scan_now(self):
        cfg_copy = dict(self.cfg_raw)
        if self.source == "live" and self.camera.is_open:
            self.b_scan.configure(state="disabled")

            def work():
                frame = self.camera.fresh_frame()
                self.done.put(lambda: self._scanned(frame, f"camera {self.camera.index}",
                                                    cfg_copy))
            threading.Thread(target=work, daemon=True).start()
        elif self.still is not None:
            self._scanned(self.still, self.still_name, cfg_copy)
        else:
            messagebox.showinfo("Camera", "No picture: Start camera or Open image first.",
                                parent=self)

    def _scanned(self, frame, source, cfg_raw):
        self.b_scan.configure(state="normal")
        if frame is None:
            self.status_var.set("Scan: no new picture from the camera.")
            return
        cfg = self.cfg()
        res = find_line(frame, cfg)
        if self.source != "live":
            self._show(frame, detect=True)
        self._result_text(res)
        asp = (round(res.depth_mm - float(cfg_raw["aspirate_offset_mm"]), 1)
               if res.found else None)
        iid = self.tree.insert("", 0, values=(
            time.strftime("%H:%M:%S"), source,
            f"{res.depth_mm}" if res.found else "no clear line",
            f"{asp}" if asp is not None else "-", f"{res.strength:.1f}"),
            tags=("ok" if res.found else "bad",))
        self.tree.tag_configure("bad", foreground="#c0392b")
        self.results[iid] = (frame, source)
        kids = self.tree.get_children()
        for old in kids[MAX_RESULTS:]:
            self.tree.delete(old)
            self.results.pop(old, None)
        self.app.log(f"Camera scan ({source}): " + (
            f"line {res.depth_mm} mm from top, strength {res.strength:.1f}" if res.found
            else f"no clear line, strength {res.strength:.1f}"))

    def show_result(self):
        sel = self.tree.selection()
        if not sel or sel[0] not in self.results:
            return
        frame, source = self.results[sel[0]]
        self.show_still(frame, source)

    def show_still(self, frame, source):
        """Show an earlier picture (a scan / an analysis) in both halves."""
        self.source, self.still, self.still_name = "result", frame, source
        self._show(frame, detect=True)
        self.status_var.set(f"Showing the picture ({source}), with today's calibration. "
                            "Back to live to see the camera again.")

    def clear_results(self):
        self.tree.delete(*self.tree.get_children())
        self.results.clear()

    # ------------------------------------------------------------------ files
    def open_image(self):
        path = filedialog.askopenfilename(
            parent=self, title="Open a picture",
            initialdir=IMAGE_DIR if os.path.isdir(IMAGE_DIR) else HERE,
            filetypes=[("Pictures", "*.png *.jpg *.jpeg *.bmp"), ("All files", "*.*")])
        if not path:
            return
        try:
            img = read_image(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Camera", f"Can't open {os.path.basename(path)}:\n{exc}",
                                 parent=self)
            return
        self.source, self.still, self.still_name = "file", img, os.path.basename(path)
        self._show(img, detect=True)
        self.status_var.set(f"Picture {self.still_name} ({img.shape[1]} x {img.shape[0]}). "
                            "Scan now measures it; Back to live for the camera.")

    def save_image(self):
        frame = self.last_frame
        if frame is None:
            messagebox.showinfo("Camera", "No picture to save.", parent=self)
            return
        os.makedirs(IMAGE_DIR, exist_ok=True)
        path = filedialog.asksaveasfilename(
            parent=self, title="Save the picture (without the drawing)", initialdir=IMAGE_DIR,
            initialfile=time.strftime("camera_%Y-%m-%d_%H%M%S.png"), defaultextension=".png",
            filetypes=[("PNG (exact)", "*.png"), ("JPEG", "*.jpg")])
        if not path:
            return
        try:
            write_image(path, frame)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Camera", f"Can't save:\n{exc}", parent=self)
            return
        self.status_var.set(f"Saved {os.path.basename(path)}")
        self.app.log(f"Camera picture saved: {path}")
