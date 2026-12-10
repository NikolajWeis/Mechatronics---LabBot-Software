"""
tip_section.py -- the right half of the Camera tab: Tip analysis (tip_analyzer.py).

Calibration (on the picture, like the line detection):
  Draw area       click points around the liquid in the tip (inside the tip walls, no air,
                  no background), then Finish area. Stored in image pixels.
  Clear reference Use this picture = the shown picture (a tip with CLEAR liquid, in its
                  place in front of the light) becomes the reference, saved as
                  gui/camera_images/tip_reference.png (this machine's own, not in Git).
Test:
  Analyse now     a new picture (or the opened one) -> clear / not clear + the scores, added
                  to the list (double-click = see it again).
  Show live       the analysis on the live picture.
"""

import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import cv2
import numpy as np

from tip_analyzer import DEFAULTS, TipConfig, analyze_tip, draw_tip, roi_problem, zoom_box
from ui import ScrollColumn

MAX_RESULTS = 200
REF_NAME = "tip_reference.png"


class TipSection(ttk.LabelFrame):
    def __init__(self, parent, page, image_view_cls, read_image, write_image, image_dir,
                 gui_dir):
        super().__init__(parent, text="Tip analysis  (liquid in the pipette tip)", padding=6)
        self.page = page
        self.read_image, self.write_image = read_image, write_image
        self.image_dir, self.gui_dir = image_dir, gui_dir
        st = (page.app.settings.get("camera") or {}).get("tip") or {}
        self.raw = {**DEFAULTS, "roi": [], "resolution": None, "reference": "", "live": True,
                    **{k: v for k, v in st.items() if v is not None}}
        self.reference = None
        self.ref_error = ""
        self.drawing = None                      # points while drawing the area
        self.results = {}
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=3)
        self.rowconfigure(2, weight=2)

        self.view = image_view_cls(self, on_click=self._click)
        self.view.grid(row=0, column=0, sticky="nsew")

        bar = ttk.Frame(self)
        bar.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.b_an = ttk.Button(bar, text="Analyse now", command=self.analyse_now)
        self.b_an.pack(side="left")
        self.live_var = tk.BooleanVar(value=bool(self.raw.get("live", True)))
        ttk.Checkbutton(bar, text="Show live", variable=self.live_var,
                        command=self._changed).pack(side="left", padx=8)
        # the tip is small in the picture: show only the part around the area
        self.zoom_var = tk.BooleanVar(value=bool(self.raw.get("zoom", False)))
        ttk.Checkbutton(bar, text="Zoom to area", variable=self.zoom_var,
                        command=lambda: (self._changed(), self.page._redraw_still(),
                                         self._redraw())).pack(side="left")
        self.result_var = tk.StringVar(value="")
        self.result_lbl = tk.Label(bar, textvariable=self.result_var,
                                   font=("Segoe UI", 12, "bold"))
        self.result_lbl.pack(side="left", padx=8)

        scroll = ScrollColumn(self)
        scroll.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        c = scroll.inner
        c.columnconfigure(0, weight=1)

        cal = ttk.LabelFrame(c, text="Calibration", padding=6)
        cal.grid(row=0, column=0, sticky="ew")
        ttk.Label(cal, foreground="#666", wraplength=560, justify="left", text=(
            "1. Hold a tip with CLEAR liquid in front of the light (where the gantry will hold "
            "it). 2. Draw area: click points around the liquid inside the tip (not the tip "
            "wall, air or background), then Finish area. 3. Use this picture as the clear "
            "reference. Then test with clear and not-clear tips and set the limits.")).grid(
            row=0, column=0, columnspan=4, sticky="w")
        af = ttk.Frame(cal)
        af.grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))
        self.b_draw = ttk.Button(af, text="Draw area", command=self.start_draw)
        self.b_draw.pack(side="left")
        self.b_fin = ttk.Button(af, text="Finish area", command=self.finish_draw,
                                state="disabled")
        self.b_fin.pack(side="left", padx=4)
        ttk.Button(af, text="Clear area", command=self.clear_area).pack(side="left")
        self.area_var = tk.StringVar(value="")
        self.area_lbl = ttk.Label(af, textvariable=self.area_var, foreground="#666")
        self.area_lbl.pack(side="left", padx=8)
        rf = ttk.Frame(cal)
        rf.grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Button(rf, text="Use this picture as clear reference",
                   command=self.take_reference).pack(side="left")
        ttk.Button(rf, text="Load reference...", command=self.load_reference).pack(
            side="left", padx=4)
        ttk.Button(rf, text="No reference", command=self.drop_reference).pack(side="left")
        self.ref_var = tk.StringVar(value="")
        self.ref_lbl = ttk.Label(cal, textvariable=self.ref_var, foreground="#666",
                                 wraplength=560, justify="left")
        self.ref_lbl.grid(row=3, column=0, columnspan=4, sticky="w", pady=(2, 0))

        lim = ttk.LabelFrame(c, text="Limits", padding=6)
        lim.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.vars = {}
        fields = (("max_changed_pct", "Changed from clear: max %"),
                  ("pixel_threshold", "Pixel counts as changed at (0-255)"),
                  ("max_dark_pct", "Dark spots: max %"),
                  ("dark_drop", "Pixel is dark when this much below bright (0-255)"),
                  ("blur", "Noise filter (odd: 1 = off, 3, 5)"))
        for i, (key, label) in enumerate(fields):
            ttk.Label(lim, text=label).grid(row=i, column=0, sticky="w", pady=1)
            v = tk.StringVar(value=f"{float(self.raw[key]):g}")
            e = ttk.Entry(lim, textvariable=v, width=7)
            e.grid(row=i, column=1, sticky="w", padx=6)
            e.bind("<FocusOut>", lambda ev: self._fields_changed())
            e.bind("<Return>", lambda ev: self._fields_changed())
            self.vars[key] = v
        ttk.Button(lim, text="Default limits", command=self.default_limits).grid(
            row=len(fields), column=0, sticky="w", pady=(6, 0))
        ttk.Label(lim, foreground="#666", wraplength=560, justify="left", text=(
            "Red in the picture = changed from the clear reference, blue = dark spots (light "
            "blocked). CLEAR = both at most their limit (without a reference: dark spots "
            "only).")).grid(row=len(fields) + 1, column=0, columnspan=2, sticky="w",
                            pady=(4, 0))

        res = ttk.LabelFrame(c, text="Analyses (double-click one to see its picture again)",
                             padding=6)
        res.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        res.columnconfigure(0, weight=1)
        cols = ("time", "source", "verdict", "changed", "dark", "light")
        self.tree = ttk.Treeview(res, columns=cols, show="headings", height=5)
        for col, text, w in (("time", "Time", 80), ("source", "Picture", 140),
                             ("verdict", "Result", 90), ("changed", "Changed %", 90),
                             ("dark", "Dark %", 70), ("light", "Light", 60)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=w, anchor="w")
        self.tree.grid(row=0, column=0, sticky="ew")
        sb = ttk.Scrollbar(res, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("bad", foreground="#c0392b")
        self.tree.bind("<Double-1>", lambda e: self.show_result())
        ttk.Button(res, text="Clear list", command=self.clear_results).grid(
            row=1, column=0, sticky="w", pady=(4, 0))
        scroll.fit_width()

        self._load_reference_file()
        self._area_note()

    # ------------------------------------------------------------------ settings
    def settings(self):
        out = {k: self.raw[k] for k in ("roi", "resolution", "reference", *DEFAULTS)}
        out["live"] = bool(self.live_var.get())
        out["zoom"] = bool(self.zoom_var.get())
        return out

    def _changed(self):
        self.page.app.schedule_save()

    def cfg(self):
        r = self.raw
        return TipConfig(roi=[tuple(int(v) for v in p) for p in r["roi"]],
                         pixel_threshold=float(r["pixel_threshold"]),
                         max_changed_pct=float(r["max_changed_pct"]), blur=int(r["blur"]),
                         dark_drop=float(r["dark_drop"]), max_dark_pct=float(r["max_dark_pct"]))

    def _fields_changed(self):
        new = dict(self.raw)
        try:
            for key, v in self.vars.items():
                new[key] = float(v.get().replace(",", "."))
            new["blur"] = int(new["blur"])
            ok = (new["blur"] >= 1 and new["blur"] % 2 == 1
                  and all(new[k] >= 0 for k in DEFAULTS)
                  and new["max_changed_pct"] <= 100 and new["max_dark_pct"] <= 100)
        except ValueError:
            ok = False
        if not ok:
            self._show_fields()                  # not valid: back to the saved values
            return
        if new != self.raw:
            self.raw = new
            self._show_fields()
            self.page._redraw_still()
            self._changed()

    def _show_fields(self):
        for key, v in self.vars.items():
            v.set(f"{float(self.raw[key]):g}")

    def default_limits(self):
        self.raw.update(DEFAULTS)
        self._show_fields()
        self.page._redraw_still()
        self._changed()

    # ------------------------------------------------------------------ area
    def start_draw(self):
        if self.page.last_frame is None:
            messagebox.showinfo("Camera", "No picture yet: Start camera or Open image first.",
                                parent=self)
            return
        self.drawing = []
        self.b_fin.configure(state="normal")
        self.page.status_var.set("Tip area: click points around the liquid in the tip (in the "
                                 "right picture), then Finish area.")
        self._redraw()

    def _click(self, x, y):
        if self.drawing is None:
            return
        self.drawing.append([x, y])
        self.area_var.set(f"{len(self.drawing)} points")
        self._redraw()

    def finish_draw(self):
        if self.drawing is None:
            return
        if len(self.drawing) < 3:
            messagebox.showinfo("Tip area", "Click at least 3 points first.", parent=self)
            return
        self.raw["roi"] = self.drawing
        h, w = self.page.last_frame.shape[:2]
        self.raw["resolution"] = [w, h]
        self.drawing = None
        self.b_fin.configure(state="disabled")
        self._area_note()
        self.page.status_var.set("Tip area saved.")
        self._changed()
        self._redraw()

    def clear_area(self):
        self.drawing = None
        self.b_fin.configure(state="disabled")
        self.raw["roi"], self.raw["resolution"] = [], None
        self._area_note()
        self._changed()
        self._redraw()

    def _area_note(self, frame=None):
        roi, res = self.raw["roi"], self.raw.get("resolution")
        txt, col = "No area yet.", "#c06000"
        if roi:
            txt, col = f"Area: {len(roi)} points" + (f", on a {res[0]} x {res[1]} picture"
                                                     if res else "") + ".", "#666"
            if frame is not None:
                why = roi_problem(frame, roi)
                fh, fw = frame.shape[:2]
                if why or (res and [fw, fh] != list(res)):
                    txt, col = (f"The area is for a {res[0]} x {res[1]} picture, this one is "
                                f"{fw} x {fh}: draw it again." if res else why), "#c06000"
        if self.drawing is None:
            self.area_var.set(txt)
            self.area_lbl.configure(foreground=col)

    # ------------------------------------------------------------------ reference
    def _ref_path(self):
        p = self.raw.get("reference") or ""
        if not p:
            return ""
        return p if os.path.isabs(p) else os.path.join(self.gui_dir, p)

    def _load_reference_file(self):
        self.reference, self.ref_error = None, ""
        path = self._ref_path()
        if path:
            try:
                self.reference = self.read_image(path)
            except (OSError, ValueError) as exc:
                self.ref_error = f"Can't read the reference {path}: {exc}"
        self._ref_note()

    def _ref_note(self, frame=None):
        if self.ref_error:
            txt, col = self.ref_error, "#c0392b"
        elif self.reference is None:
            txt, col = ("No clear reference: only the dark-spot score is used. Take one with a "
                        "clear tip in place."), "#c06000"
        else:
            h, w = self.reference.shape[:2]
            txt, col = f"Clear reference: {os.path.basename(self._ref_path())} ({w} x {h}).", \
                "#666"
            if frame is not None and frame.shape[:2] != self.reference.shape[:2]:
                txt, col = (f"The reference is {w} x {h}, this picture is {frame.shape[1]} x "
                            f"{frame.shape[0]}: take a new reference."), "#c06000"
        self.ref_var.set(txt)
        self.ref_lbl.configure(foreground=col)

    def take_reference(self):
        frame = self.page.last_frame
        if frame is None:
            messagebox.showinfo("Camera", "No picture yet.", parent=self)
            return
        if not messagebox.askyesno(
                "Clear reference", "Use the picture shown now as the CLEAR tip reference?\n\n"
                "The tip must hold clear liquid and be exactly where the gantry will hold it."
                + ("\n\n(It replaces the current reference.)" if self.reference is not None
                   else ""), parent=self):
            return
        os.makedirs(self.image_dir, exist_ok=True)
        path = os.path.join(self.image_dir, REF_NAME)
        try:
            self.write_image(path, frame)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Camera", f"Can't save the reference:\n{exc}", parent=self)
            return
        self.raw["reference"] = os.path.relpath(path, self.gui_dir).replace(os.sep, "/")
        self._load_reference_file()
        self._changed()
        self.page.status_var.set(f"Clear reference saved ({REF_NAME}).")
        self.page._redraw_still()

    def load_reference(self):
        path = filedialog.askopenfilename(
            parent=self, title="Clear tip reference",
            initialdir=self.image_dir if os.path.isdir(self.image_dir) else self.gui_dir,
            filetypes=[("Pictures", "*.png *.jpg *.jpeg *.bmp"), ("All files", "*.*")])
        if not path:
            return
        try:
            rel = os.path.relpath(path, self.gui_dir)
            path = rel.replace(os.sep, "/") if not rel.startswith("..") else path
        except ValueError:                       # another drive (Windows)
            pass
        self.raw["reference"] = path
        self._load_reference_file()
        self._changed()
        self.page._redraw_still()

    def drop_reference(self):
        self.raw["reference"] = ""
        self._load_reference_file()
        self._changed()
        self.page._redraw_still()

    # ------------------------------------------------------------------ show / analyse
    def analyse(self, frame):
        """(result or None, error text)."""
        try:
            return analyze_tip(frame, self.cfg(), self.reference), ""
        except ValueError as exc:
            return None, str(exc)

    def show(self, frame, analyse=True):
        """Show a picture: with the analysis (if analyse) or only the area."""
        self._area_note(frame)
        self._ref_note(frame)
        if self.drawing is not None:
            self._redraw(frame)
            return None
        res, err = (self.analyse(frame) if analyse else (None, ""))
        crop = self._crop(frame)
        if analyse:
            self.view.show(draw_tip(frame, res, self.cfg(), err, crop=crop))
            self.view.crop0 = crop[:2] if crop else (0, 0)
        else:
            self.view.show(self._with_area(frame), crop=crop)
        if analyse:
            self._result_text(res, err)
        return res

    def _with_area(self, frame):
        out = frame.copy()
        pts = self.drawing if self.drawing is not None else self.raw["roi"]
        if pts:
            arr = np.asarray(pts, np.int32).reshape(-1, 1, 2)
            cv2.polylines(out, [arr], self.drawing is None and len(pts) >= 3,
                          (0, 200, 255) if self.drawing is not None else (0, 200, 0), 2)
            for p in pts:
                cv2.circle(out, tuple(int(v) for v in p), 4, (0, 200, 255), -1)
        return out

    def _crop(self, frame):
        """The zoom box (area + a margin), or None = the whole picture. While a NEW area is
        being drawn, the zoom stays where the old area was."""
        if not self.zoom_var.get():
            return None
        return zoom_box(frame, self.raw["roi"])

    def _redraw(self, frame=None):
        frame = self.page.last_frame if frame is None else frame
        if frame is not None:
            self.view.show(self._with_area(frame), crop=self._crop(frame))

    def _result_text(self, res, err=""):
        if res is None:
            self.result_var.set(err[:90] if err else "")
            self.result_lbl.configure(fg="#c06000")
            return
        parts = []
        if res.changed_pct is not None:
            parts.append(f"changed {res.changed_pct:.1f}%")
        parts.append(f"dark {res.dark_pct:.1f}%")
        self.result_var.set(("CLEAR" if res.clear else "NOT CLEAR") + "  (" + ", ".join(parts)
                            + ")")
        self.result_lbl.configure(fg="#1d7a2e" if res.clear else "#c0392b")

    def analyse_now(self):
        page = self.page
        if page.source == "live" and page.camera.is_open:
            self.b_an.configure(state="disabled")

            def work():
                frame = page.camera.fresh_frame()
                page.done.put(lambda: self._analysed(frame, f"camera {page.camera.index}"))
            threading.Thread(target=work, daemon=True).start()
        elif page.still is not None:
            self._analysed(page.still, page.still_name)
        else:
            messagebox.showinfo("Camera", "No picture: Start camera or Open image first.",
                                parent=self)

    def _analysed(self, frame, source):
        self.b_an.configure(state="normal")
        if frame is None:
            self.page.status_var.set("Tip analysis: no new picture from the camera.")
            return
        if self.page.source != "live":
            self.page._show(frame)
        res, err = self.analyse(frame)
        self._result_text(res, err)
        if res is None:
            messagebox.showwarning("Tip analysis", err, parent=self)
            return
        self.record(frame, source, res)

    def record(self, frame, source, res):
        """A result into this list + the log (also used by a CAMERA TIP row in a run)."""
        iid = self.tree.insert("", 0, values=(
            time.strftime("%H:%M:%S"), source, "clear" if res.clear else "NOT CLEAR",
            f"{res.changed_pct:.2f}" if res.changed_pct is not None else "-",
            f"{res.dark_pct:.2f}", f"{res.light:.0f}"),
            tags=(() if res.clear else ("bad",)))
        self.results[iid] = (frame, source)
        for old in self.tree.get_children()[MAX_RESULTS:]:
            self.tree.delete(old)
            self.results.pop(old, None)
        self.page.app.log(
            f"Tip analysis ({source}): {'clear' if res.clear else 'NOT CLEAR'}, "
            + (f"changed {res.changed_pct:.2f}%, " if res.changed_pct is not None else "")
            + f"dark {res.dark_pct:.2f}%, light {res.light:.0f}"
            + (f" ({res.note})" if res.note else ""))

    def show_result(self):
        sel = self.tree.selection()
        if not sel or sel[0] not in self.results:
            return
        frame, source = self.results[sel[0]]
        self.page.show_still(frame, source)

    def clear_results(self):
        self.tree.delete(*self.tree.get_children())
        self.results.clear()
