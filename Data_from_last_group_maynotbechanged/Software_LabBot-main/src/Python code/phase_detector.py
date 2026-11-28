import os
import tempfile
import threading

import cv2
import numpy as np

# ── SETTINGS ───────────────────────────────────────────────────
TUBE_BOTTOM    = (384, 438)
TUBE_TOP       = (199, 253)
TUBE_LENGTH_MM = 20
EPPENDORF_LENGTH_MM = 40
CAMERA_INDEX   = 0
MIN_GRADIENT_THRESHOLD = 3.0
# ───────────────────────────────────────────────────────────────

_cap:  cv2.VideoCapture | None = None
_lock: threading.Lock = threading.Lock()
_last_scan_path: str | None = None


def init_camera():
    """Open and warm up the camera. Call once at program startup."""
    global _cap
    if _cap is not None and _cap.isOpened():
        return
    _cap = cv2.VideoCapture(CAMERA_INDEX, cv2.CAP_V4L2)
    if not _cap.isOpened():
        _cap = None
        raise RuntimeError(f"Camera not found (index {CAMERA_INDEX})")
    for _ in range(10):
        _cap.read()
    print("Camera ready.")


def release_camera():
    """Release the camera. Call once at program shutdown."""
    global _cap
    if _cap is not None:
        _cap.release()
        _cap = None


def get_phase_distance() -> float | None:
    """
    Captures a single frame and returns the distance from the TOP of the
    tube to the phase line (i.e. 40mm - distance from bottom).
    Returns None if no clear phase boundary is found (faulty sample).
    Call init_camera() before using this.
    """
    global _last_scan_path

    if _cap is None or not _cap.isOpened():
        raise RuntimeError("Camera not initialised — call init_camera() first")

    with _lock:
        ret, frame = _cap.read()
    if not ret:
        raise RuntimeError("Failed to grab frame from camera")

    line_x, line_y, fraction, strength = _find_phase_line(frame)

    # Save annotated image so the GUI can display it as a scan still
    annotated = _draw_overlay(frame, line_x, line_y, fraction, strength)
    fd, path = tempfile.mkstemp(suffix=".jpg")
    os.close(fd)
    cv2.imwrite(path, annotated)
    _last_scan_path = path

    if line_x is None:
        return None  # Faulty sample

    distance_from_bottom = fraction * TUBE_LENGTH_MM
    return round(EPPENDORF_LENGTH_MM - distance_from_bottom, 1)


def get_frame() -> np.ndarray | None:
    """
    Grab a raw frame for the live feed without running detection.
    Returns None if the camera is unavailable or a scan is in progress.
    """
    if _cap is None:
        return None
    acquired = _lock.acquire(blocking=False)
    if not acquired:
        return None  # scan in progress — drop this live frame
    try:
        ret, frame = _cap.read()
        return frame if ret else None
    finally:
        _lock.release()


def get_last_scan_image_path() -> str | None:
    """Return the file path of the last annotated scan image, or None."""
    return _last_scan_path


# ── Internal helpers ───────────────────────────────────────────

def _find_phase_line(frame):
    """Detect pellet/fluid boundary along the tube axis."""
    N = 300
    xs = np.linspace(TUBE_BOTTOM[0], TUBE_TOP[0], N).astype(int)
    ys = np.linspace(TUBE_BOTTOM[1], TUBE_TOP[1], N).astype(int)

    h, w = frame.shape[:2]
    xs = np.clip(xs, 0, w - 1)
    ys = np.clip(ys, 0, h - 1)

    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    lightness = lab[ys, xs, 0].astype(float)

    kernel = np.ones(25) / 25
    smoothed = np.convolve(lightness, kernel, mode='same')
    gradient = np.abs(np.gradient(smoothed))

    margin = int(N * 0.10)
    gradient[:margin]  = 0
    gradient[-margin:] = 0

    peak_strength = float(np.max(gradient))

    if peak_strength < MIN_GRADIENT_THRESHOLD:
        return None, None, None, peak_strength

    phase_index = int(np.argmax(gradient))
    return xs[phase_index], ys[phase_index], phase_index / N, peak_strength


def _draw_overlay(frame, line_x, line_y, fraction, strength):
    """Draw the phase-line overlay on a copy of frame and return it."""
    overlay = frame.copy()

    # Tube axis
    cv2.line(overlay, TUBE_BOTTOM, TUBE_TOP, (0, 220, 80), 2)

    if line_x is None:
        cv2.rectangle(overlay, (0, 0), (overlay.shape[1], 50), (0, 0, 0), -1)
        cv2.putText(overlay, "FAULTY SAMPLE — no clear phase boundary",
                    (12, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 60, 255), 2)
    else:
        position_from_top = round(EPPENDORF_LENGTH_MM - fraction * TUBE_LENGTH_MM, 1)

        dx = TUBE_TOP[0] - TUBE_BOTTOM[0]
        dy = TUBE_TOP[1] - TUBE_BOTTOM[1]
        L  = np.sqrt(dx**2 + dy**2)
        px = int(-dy / L * 22)
        py = int( dx / L * 22)
        cv2.line(overlay, (line_x - px, line_y - py), (line_x + px, line_y + py),
                 (0, 60, 255), 3)
        cv2.circle(overlay, (line_x, line_y), 5, (255, 255, 255), -1)
        cv2.circle(overlay, (line_x, line_y), 5, (0, 60, 255), 2)

        cv2.rectangle(overlay, (0, 0), (overlay.shape[1], 50), (0, 0, 0), -1)
        cv2.putText(overlay,
                    f"Phase line: {position_from_top} mm from top  |  strength: {strength:.1f}",
                    (12, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 230, 100), 2)

    # Gradient strength bar (top-right)
    bar_max = 20.0
    bar_h, bar_w, margin = 12, 120, 8
    x0 = overlay.shape[1] - bar_w - margin
    y0 = 60
    filled = int(min(strength, bar_max) / bar_max * bar_w)
    colour = (0, 200, 80) if strength >= MIN_GRADIENT_THRESHOLD else (0, 60, 255)
    cv2.rectangle(overlay, (x0, y0), (x0 + bar_w, y0 + bar_h), (40, 40, 40), -1)
    cv2.rectangle(overlay, (x0, y0), (x0 + filled, y0 + bar_h), colour, -1)
    cv2.putText(overlay, "signal", (x0, y0 + bar_h + 14),
                cv2.FONT_HERSHEY_SIMPLEX, 0.42, (160, 160, 160), 1)

    return cv2.addWeighted(overlay, 0.92, frame, 0.08, 0)
