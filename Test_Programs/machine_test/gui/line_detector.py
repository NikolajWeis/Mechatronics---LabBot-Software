"""
line_detector.py -- finds the line between the liquid and the pellet in a tube.

The method is the previous group's (Data_from_last_group_maynotbechanged/.../phase_detector.py,
_find_phase_line and _draw_overlay), copied with the SAME math. Only the fixed values are
now parameters (LineConfig), so they can be calibrated on the Camera page:

  bottom, top      pixel points (x, y) of the tube axis in the camera image, at the bottom
                   and the top of the part that is scanned. Our tube seat was moved a bit in
                   +X, so the tube sits elsewhere in the image: these are what we calibrate.
  scan_length_mm   how many mm of the tube the bottom -> top line covers (theirs: 20)
  tube_length_mm   the whole tube (Eppendorf), for "mm from the top" (theirs: 40)
  threshold        smallest lightness jump that counts as a line (theirs: 3.0); weaker =
                   "no clear line" (their "faulty sample": they threw the tube out, we will
                   pipette it and check the tip instead)

How it works: 300 points along bottom -> top; the LAB lightness of each; smoothed (25-point
average); the jump (abs of the gradient) at each point, 10 % at both ends ignored; the
strongest jump is the line, if it is at least the threshold. Its place along the line
(fraction 0 = bottom, 1 = top) gives the depth.
ONE CHANGE from theirs (user, 2026-12-07): when there are several peaks (separate stretches
of the jump curve at or above the threshold), e.g. the pellet / clear liquid line AND the
liquid's top surface, the DEEPEST one is the line (the one furthest from the tube's top, the
zero point); the others are in LineResult.others and drawn as small yellow ticks. With one
peak it is the same as theirs.
    
    mm from the top = tube_length_mm - fraction * scan_length_mm

Needs OpenCV (cv2) and NumPy. On the Raspberry Pi:
    sudo apt install python3-opencv python3-numpy
"""

from dataclasses import dataclass

import cv2
import numpy as np

N_POINTS = 300          # samples along the tube axis (theirs)
SMOOTH = 25             # moving-average length (theirs)
END_MARGIN = 0.10       # ignored at both ends (theirs)
BAR_MAX = 20.0          # signal bar full scale (theirs)

# the previous group's values (phase_detector.py)
PREVIOUS_GROUP = dict(bottom=(384, 438), top=(199, 253), scan_length_mm=20.0,
                      tube_length_mm=40.0, threshold=3.0)


@dataclass
class LineConfig:
    bottom: tuple = PREVIOUS_GROUP["bottom"]
    top: tuple = PREVIOUS_GROUP["top"]
    scan_length_mm: float = PREVIOUS_GROUP["scan_length_mm"]
    tube_length_mm: float = PREVIOUS_GROUP["tube_length_mm"]
    threshold: float = PREVIOUS_GROUP["threshold"]


@dataclass
class LineResult:
    found: bool
    x: int | None             # pixel of the line on the tube axis (None = not found)
    y: int | None
    fraction: float | None    # 0 = bottom point, 1 = top point
    strength: float           # the chosen peak's jump (found when >= threshold)
    depth_mm: float | None    # mm from the top of the tube (None = not found)
    profile: object = None    # the smoothed lightness along the axis (numpy array)
    jumps: object = None      # the jump at each point (numpy array, ends zeroed)
    others: list = None       # the peaks NOT chosen: [(x, y, fraction, strength), ...]


def find_line(frame, cfg: LineConfig, pick="deepest") -> LineResult:
    """The previous group's _find_phase_line, with cfg instead of their constants.
    pick: "deepest" = the lowest peak (the pellet line, default); "top" = the highest peak
    (the liquid's top surface: CAMERA SURFACE, user 2026-12-07)."""
    xs = np.linspace(cfg.bottom[0], cfg.top[0], N_POINTS).astype(int)
    ys = np.linspace(cfg.bottom[1], cfg.top[1], N_POINTS).astype(int)

    h, w = frame.shape[:2]
    xs = np.clip(xs, 0, w - 1)
    ys = np.clip(ys, 0, h - 1)

    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    lightness = lab[ys, xs, 0].astype(float)

    kernel = np.ones(SMOOTH) / SMOOTH
    smoothed = np.convolve(lightness, kernel, mode="same")
    gradient = np.abs(np.gradient(smoothed))

    margin = int(N_POINTS * END_MARGIN)
    gradient[:margin] = 0
    gradient[-margin:] = 0

    strength = float(np.max(gradient))
    if strength < cfg.threshold:
        return LineResult(False, None, None, None, strength, None, smoothed, gradient)

    peaks = find_peaks(gradient, cfg.threshold)
    i = peaks[-1] if pick == "top" else peaks[0]     # index 0 = bottom
    fraction = i / N_POINTS
    others = [(int(xs[k]), int(ys[k]), k / N_POINTS, float(gradient[k])) for k in peaks
              if k != i]
    return LineResult(True, int(xs[i]), int(ys[i]), fraction, float(gradient[i]),
                      depth_from_top(fraction, cfg), smoothed, gradient, others)


def find_peaks(gradient, threshold):
    """The peaks: one per stretch of points at or above the threshold (its highest point),
    bottom first."""
    above = gradient >= threshold
    peaks, k, n = [], 0, len(gradient)
    while k < n:
        if above[k]:
            j = k
            while j < n and above[j]:
                j += 1
            peaks.append(k + int(np.argmax(gradient[k:j])))
            k = j
        else:
            k += 1
    return peaks


def depth_from_top(fraction, cfg: LineConfig):
    """mm from the top of the tube (their formula)."""
    return round(cfg.tube_length_mm - fraction * cfg.scan_length_mm, 1)


def draw_overlay(frame, res: LineResult, cfg: LineConfig):
    """The previous group's _draw_overlay: tube axis (green), the line (red tick + dot),
    a text bar on top and the signal bar top-right. Returns a new image."""
    overlay = frame.copy()
    bottom = tuple(int(v) for v in cfg.bottom)
    top = tuple(int(v) for v in cfg.top)

    cv2.line(overlay, bottom, top, (0, 220, 80), 2)
    # the calibration points (not in theirs): small rings so they are easy to see
    cv2.circle(overlay, bottom, 6, (0, 220, 80), 1)
    cv2.circle(overlay, top, 6, (0, 220, 80), 1)

    if not res.found:
        cv2.rectangle(overlay, (0, 0), (overlay.shape[1], 50), (0, 0, 0), -1)
        cv2.putText(overlay, "NO CLEAR LINE - pipette it and check the tip",
                    (12, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 60, 255), 2)
    else:
        dx = top[0] - bottom[0]
        dy = top[1] - bottom[1]
        length = max(1e-9, float(np.sqrt(dx ** 2 + dy ** 2)))
        px = int(-dy / length * 22)
        py = int(dx / length * 22)
        for ox, oy, _, _ in res.others or []:          # peaks not chosen (yellow)
            cv2.line(overlay, (ox - px // 2, oy - py // 2), (ox + px // 2, oy + py // 2),
                     (0, 220, 255), 2)
        x, y = res.x, res.y
        cv2.line(overlay, (x - px, y - py), (x + px, y + py), (0, 60, 255), 3)
        cv2.circle(overlay, (x, y), 5, (255, 255, 255), -1)
        cv2.circle(overlay, (x, y), 5, (0, 60, 255), 2)

        cv2.rectangle(overlay, (0, 0), (overlay.shape[1], 50), (0, 0, 0), -1)
        cv2.putText(overlay,
                    f"Line: {res.depth_mm} mm from top  |  strength: {res.strength:.1f}"
                    + (f"  |  +{len(res.others)} (yellow)" if res.others else ""),
                    (12, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 230, 100), 2)

    bar_h, bar_w, margin = 12, 120, 8
    x0 = overlay.shape[1] - bar_w - margin
    y0 = 60
    filled = int(min(res.strength, BAR_MAX) / BAR_MAX * bar_w)
    colour = (0, 200, 80) if res.strength >= cfg.threshold else (0, 60, 255)
    cv2.rectangle(overlay, (x0, y0), (x0 + bar_w, y0 + bar_h), (40, 40, 40), -1)
    cv2.rectangle(overlay, (x0, y0), (x0 + filled, y0 + bar_h), colour, -1)
    cv2.putText(overlay, "signal", (x0, y0 + bar_h + 14),
                cv2.FONT_HERSHEY_SIMPLEX, 0.42, (160, 160, 160), 1)

    return cv2.addWeighted(overlay, 0.92, frame, 0.08, 0)
