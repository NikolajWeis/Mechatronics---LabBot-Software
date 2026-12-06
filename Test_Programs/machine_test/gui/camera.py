"""
camera.py -- the station camera (the same USB camera and light as the previous group's).

A background thread reads frames all the time and keeps only the newest, so:
  - the live view never waits for the camera,
  - a scan never uses an old frame from the camera's buffer (fresh_frame() waits for a
    frame read AFTER it was called; the previous group read straight from the buffer).

Linux (the Pi): opened with V4L2 like theirs (cv2.CAP_V4L2, index 0 = /dev/video0).
Windows (laptop): DirectShow. Other: OpenCV's default.
"""

import sys
import threading
import time

import cv2

WARMUP_FRAMES = 10          # thrown away after opening (theirs: 10, exposure settles)


def _backend():
    if sys.platform.startswith("linux"):
        return cv2.CAP_V4L2
    if sys.platform.startswith("win"):
        return cv2.CAP_DSHOW
    return cv2.CAP_ANY


class Camera:
    def __init__(self):
        self.cap = None
        self.index = None
        self.lock = threading.Lock()
        self.frame = None              # the newest frame (BGR numpy array)
        self.count = 0                 # frames read since opening
        self.error = ""                # last problem (shown on the page)
        self._stop = threading.Event()
        self._thread = None

    @property
    def is_open(self):
        return self.cap is not None and self._thread is not None and self._thread.is_alive()

    def open(self, index=0):
        """Open the camera (blocks for up to a few seconds: call it from a thread).
        Raises RuntimeError with a readable message."""
        self.close()
        cap = cv2.VideoCapture(int(index), _backend())
        if not cap.isOpened():
            cap.release()
            raise RuntimeError(f"Camera {index} not found"
                               + (" (is it /dev/video%d? ls /dev/video*)" % int(index)
                                  if sys.platform.startswith("linux") else ""))
        for _ in range(WARMUP_FRAMES):
            cap.read()
        ok, frame = cap.read()
        if not ok or frame is None:
            cap.release()
            raise RuntimeError(f"Camera {index} opened but gives no picture")
        self.cap, self.index, self.error = cap, int(index), ""
        with self.lock:
            self.frame, self.count = frame, 1
        self._stop.clear()
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self):
        fails = 0
        while not self._stop.is_set():
            ok, frame = self.cap.read()
            if ok and frame is not None:
                fails = 0
                with self.lock:
                    self.frame = frame
                    self.count += 1
            else:
                fails += 1
                if fails >= 50:
                    self.error = "The camera stopped giving pictures (unplugged?)"
                    break
                time.sleep(0.02)

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._thread = None
        if self.cap is not None:
            self.cap.release()
        self.cap = None
        with self.lock:
            self.frame = None
            self.count = 0

    def latest(self):
        """The newest frame (a copy) or None. Never waits."""
        with self.lock:
            return None if self.frame is None else self.frame.copy()

    def fresh_frame(self, timeout=2.0, skip=2):
        """A frame read after this call (skips `skip` more, so the picture is really new),
        or None after `timeout` seconds."""
        with self.lock:
            start = self.count
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                if self.count > start + skip and self.frame is not None:
                    return self.frame.copy()
            if not self.is_open:
                return None
            time.sleep(0.01)
        return None
