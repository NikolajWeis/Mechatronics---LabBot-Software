"""
tip_analyzer.py -- is the liquid in the pipette tip clear, or is there pellet in it?

Used when the line in the tube can't be found: the liquid is pipetted anyway and the tip is
held in front of the camera (backlit by the same light as the tubes). Two measurements, both
inside an AREA of the picture (a polygon on the liquid in the tip, clicked on the Camera page):

1. Changed from a clear tip (the buddy's grums.py method, "Camera - Python code/"):
   every pixel is compared with the same pixel of a REFERENCE picture of a tip with clear
   liquid (same camera, light and position). A pixel counts as changed when its average
   B/G/R difference is at least `pixel_threshold` (after a small blur against camera noise,
   and a median filter on the result). Score = changed pixels in % of the area.
   Needs the reference (taken on the Camera page); without it this score is skipped.

2. Dark spots (from the light, needs no reference): clear liquid lets the backlight through,
   pellet / particles block it. The lightness (LAB L, 0-255) of every pixel is compared with
   the bright level: the reference area's median lightness, or without a reference the
   area's own 90th percentile. A pixel is dark when it is more than `dark_drop` below that.
   Score = dark pixels in % of the area. Also shown: the average light in the area (and in %
   of the reference's).

The tip is CLEAR when every score that could be measured is at most its limit.
These are image scores, not a mass or volume: tune the limits on real clear and not-clear
tips (Save image... on the Camera page collects pictures for that).
"""

from dataclasses import dataclass, field

import cv2
import numpy as np

DEFAULTS = dict(pixel_threshold=25.0, max_changed_pct=2.0, blur=3, dark_drop=40.0,
                max_dark_pct=1.0)


@dataclass
class TipConfig:
    roi: list = field(default_factory=list)          # [(x, y), ...] at least 3 points
    pixel_threshold: float = DEFAULTS["pixel_threshold"]
    max_changed_pct: float = DEFAULTS["max_changed_pct"]
    blur: int = DEFAULTS["blur"]                      # odd, 1 = off
    dark_drop: float = DEFAULTS["dark_drop"]
    max_dark_pct: float = DEFAULTS["max_dark_pct"]


@dataclass
class TipResult:
    clear: bool
    changed_pct: float | None        # None = no reference (or another size)
    dark_pct: float
    light: float                     # mean L in the area
    ref_light: float | None          # mean L of the reference's area
    bright_level: float              # what "dark" is measured from
    pixels: int                      # pixels in the area
    note: str                        # e.g. why the reference wasn't used
    changed_mask: object = None      # full-size masks (uint8, 255 = yes)
    dark_mask: object = None


def roi_problem(frame, roi):
    """None if the area can be used on this picture, else a readable reason."""
    if not roi or len(roi) < 3:
        return "no area yet: click Draw area and click at least 3 points around the liquid"
    h, w = frame.shape[:2]
    for x, y in roi:
        if not (0 <= x < w and 0 <= y < h):
            return (f"the area has a point ({x}, {y}) outside this {w} x {h} picture: "
                    "draw it again")
    return None


def _area_mask(shape, roi):
    m = np.zeros(shape[:2], np.uint8)
    cv2.fillPoly(m, [np.asarray(roi, np.int32)], 255)
    return m


def analyze_tip(frame, cfg: TipConfig, reference=None) -> TipResult:
    """Raises ValueError (readable) when the area can't be used."""
    why = roi_problem(frame, cfg.roi)
    if why:
        raise ValueError(why)
    k = int(cfg.blur)
    if k < 1 or k % 2 == 0:
        raise ValueError("blur must be an odd number (1, 3, 5, ...)")
    area = _area_mask(frame.shape, cfg.roi)
    x, y, w, h = cv2.boundingRect(np.asarray(cfg.roi, np.int32))
    sub = (slice(y, y + h), slice(x, x + w))
    a = area[sub]
    n_px = int(cv2.countNonZero(a))
    if n_px == 0:
        raise ValueError("the area is empty (all points on a line?)")
    live = frame[sub]
    if k > 1:
        live = cv2.GaussianBlur(live, (k, k), 0)
    L = cv2.cvtColor(live, cv2.COLOR_BGR2LAB)[:, :, 0].astype(np.float32)
    inside = a > 0
    light = float(L[inside].mean())

    note = ""
    changed_pct, ref_light = None, None
    changed_full = np.zeros(frame.shape[:2], np.uint8)
    ref_L = None
    if reference is not None:
        if reference.shape[:2] != frame.shape[:2]:
            note = (f"reference is {reference.shape[1]} x {reference.shape[0]}, the picture "
                    f"{frame.shape[1]} x {frame.shape[0]}: take a new reference")
        else:
            ref = reference[sub]
            if k > 1:
                ref = cv2.GaussianBlur(ref, (k, k), 0)
            diff = cv2.absdiff(live, ref).astype(np.float32).mean(axis=2)
            m = ((diff >= cfg.pixel_threshold) & inside).astype(np.uint8) * 255
            if k > 1:
                m = cv2.medianBlur(m, k)
                m[~inside] = 0
            changed_pct = 100.0 * cv2.countNonZero(m) / n_px
            changed_full[sub] = m
            ref_L = cv2.cvtColor(ref, cv2.COLOR_BGR2LAB)[:, :, 0].astype(np.float32)
            ref_light = float(ref_L[inside].mean())

    bright = float(np.median(ref_L[inside])) if ref_L is not None else \
        float(np.percentile(L[inside], 90))
    d = ((L < bright - cfg.dark_drop) & inside).astype(np.uint8) * 255
    if k > 1:
        d = cv2.medianBlur(d, k)
        d[~inside] = 0
    dark_pct = 100.0 * cv2.countNonZero(d) / n_px
    dark_full = np.zeros(frame.shape[:2], np.uint8)
    dark_full[sub] = d

    clear = dark_pct <= cfg.max_dark_pct and (changed_pct is None
                                             or changed_pct <= cfg.max_changed_pct)
    return TipResult(clear, changed_pct, dark_pct, light, ref_light, bright, n_px, note,
                     changed_full, dark_full)


def zoom_box(frame, roi, margin=1.0):
    """(x0, y0, x1, y1) around the area with `margin` x its size on every side, or None."""
    if roi_problem(frame, roi):
        return None
    h, w = frame.shape[:2]
    x, y, bw, bh = cv2.boundingRect(np.asarray(roi, np.int32))
    m = int(max(bw, bh) * margin) + 10
    return max(0, x - m), max(0, y - m), min(w, x + bw + m), min(h, y + bh + m)


def text_bar(img, text, col):
    """A black bar with the text on top of the picture (sized to the picture)."""
    bar = max(24, img.shape[0] // 14)
    scale = bar / 50
    cv2.rectangle(img, (0, 0), (img.shape[1], bar), (0, 0, 0), -1)
    cv2.putText(img, text, (8, int(bar * 0.72)), cv2.FONT_HERSHEY_SIMPLEX, scale, col,
                max(1, int(scale * 2)))
    return img


def draw_tip(frame, res: TipResult | None, cfg: TipConfig, error="", crop=None):
    """The area (green = clear, red = not), changed pixels red, dark pixels blue, a text bar.
    crop = (x0, y0, x1, y1): returns only that part (the text bar on top of it)."""
    out = frame.copy()
    if res is not None:
        tint = out.copy()
        tint[res.changed_mask > 0] = (0, 0, 255)
        tint[res.dark_mask > 0] = (255, 80, 0)
        out = cv2.addWeighted(tint, 0.6, out, 0.4, 0)
    if cfg.roi and len(cfg.roi) >= 2:
        col = (0, 200, 0) if res is None or res.clear else (0, 0, 255)
        cv2.polylines(out, [np.asarray(cfg.roi, np.int32).reshape(-1, 1, 2)],
                      len(cfg.roi) >= 3, col, 2)
    if crop is not None:
        x0, y0, x1, y1 = crop
        out = out[y0:y1, x0:x1].copy()
    if res is None:
        text, col = (error or "no analysis"), (0, 180, 255)
    else:
        parts = [f"dark {res.dark_pct:.1f}%"]
        if res.changed_pct is not None:
            parts.insert(0, f"changed {res.changed_pct:.1f}%")
        text = ("CLEAR" if res.clear else "NOT CLEAR") + "  |  " + "  ".join(parts) + \
            f"  |  light {res.light:.0f}"
        col = (0, 230, 100) if res.clear else (0, 60, 255)
    return text_bar(out, text, col)
