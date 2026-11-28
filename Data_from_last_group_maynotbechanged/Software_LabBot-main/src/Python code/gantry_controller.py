"""
gantry_controller.py  --  Raspberry Pi client for the Teensy gantry firmware.

Wraps the line-oriented serial protocol into a clean Python API.
Most methods are synchronous: the call returns only when the Teensy has
finished the action ("done" acknowledgment), with a timeout.

Exception: centrifuge_spin() is non-blocking — it returns as soon as the
firmware acknowledges the command. Use centrifuge_is_spinning() to poll
whether the spin is still in progress.

Usage:
    from gantry_controller import GantryController

    g = GantryController()              # auto-opens /dev/gantry
    g.enable(True)
    g.home()                            # home everything
    g.move(x=100, y=50, z1=10, z2=5)    # coordinated XYZ move
    g.move_z1(25, feed_sps=2000)        # independent Z1 move
    g.pipette(10)                       # aspirate 10 mm of plunger travel
    g.grip(a=65, b=0)                  # close gripper
    g.centrifuge_spin(30)              # non-blocking — returns immediately
    g.move(x=0, y=0)                   # runs while centrifuge spins
    while g.centrifuge_is_spinning():  # poll until done
        time.sleep(1)
    print(g.position())
    g.close()

Requirements:
    pip install pyserial
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Optional

import serial  # type: ignore
import serial.tools.list_ports  # type: ignore

log = logging.getLogger(__name__)


class GantryError(RuntimeError):
    """Raised when the firmware returns `error: ...` or a timeout elapses."""


@dataclass
class Position:
    x: float
    y: float
    z1: float
    z2: float
    pip: float


class GantryController:
    """
    Thread-safe synchronous client for the Teensy gantry firmware.

    The serial port has a single reader thread that accumulates lines into
    a list; request methods push commands and wait for the expected response
    markers ("ok", "done ...", "error ...") under a lock so concurrent
    callers can't interleave.
    """

    # Default timeouts (seconds) -- bump for very long moves.
    _ACK_TIMEOUT = 2.0
    _MOVE_TIMEOUT = 120.0
    _HOME_TIMEOUT = 90.0

    def __init__(
        self,
        port: Optional[str] = None,
        baud: int = 115200,
        auto_reconnect: bool = False,
    ) -> None:
        self._port_name = port or self._find_port()
        self._baud = baud
        self._lock = threading.Lock()          # serializes commands
        self._inbox_cv = threading.Condition() # protects _inbox
        self._inbox: list[str] = []
        self._stop = threading.Event()
        self._safety_ok: bool = True           # updated by reader thread, readable without lock
        self._ser = serial.Serial(self._port_name, baud, timeout=0.1)
        # Give the Teensy a moment to finish USB enumeration on reconnect.
        time.sleep(0.2)
        self._reader = threading.Thread(target=self._reader_loop, daemon=True)
        self._reader.start()
        # Drain the "ready" greeting (best-effort; don't fail if absent).
        self._wait_for_prefix("ready", timeout=2.0, required=False)

    # ------------------------------------------------------------------ port
    @staticmethod
    def _find_port() -> str:
        """
        Prefer a stable symlink /dev/gantry if the user has set up the udev
        rule (see docs/udev-rules.md). Otherwise scan for a Teensy by USB
        VID:PID (16C0:0483 is the Teensyduino Serial).
        """
        import os
        if os.path.exists("/dev/gantry"):
            return "/dev/gantry"
        for p in serial.tools.list_ports.comports():
            if p.vid == 0x16C0 and p.pid in (0x0483, 0x0487, 0x04D0):
                return p.device
        raise GantryError(
            "No gantry found. Set up /dev/gantry via udev, or pass port= explicitly."
        )

    # -------------------------------------------------------------- lifecycle
    def close(self) -> None:
        self._stop.set()
        try:
            self._ser.close()
        except Exception:
            pass

    @property
    def safety_ok(self) -> bool:
        """Last known safety state. Updated by the reader thread without needing the lock."""
        return self._safety_ok

    def request_safety_stop(self) -> None:
        """
        Interrupt any in-progress command immediately without acquiring _lock.
        Injects an error into the inbox (waking _wait_for_prefix within 200ms)
        and writes STOP directly to the serial port.
        """
        with self._inbox_cv:
            self._inbox.append("error: safety stop")
            self._inbox_cv.notify_all()
        try:
            self._ser.write(b"STOP\n")
            self._ser.flush()
        except Exception:
            pass

    def __enter__(self) -> "GantryController":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ----------------------------------------------------------- reader thread
    def _reader_loop(self) -> None:
        buf = b""
        while not self._stop.is_set():
            try:
                chunk = self._ser.read(128)
            except Exception as e:
                if not self._stop.is_set():
                    log.warning("serial read failed: %s", e)
                time.sleep(0.2)
                continue
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                line, _, buf = buf.partition(b"\n")
                decoded = line.decode("ascii", errors="replace").strip()
                if not decoded:
                    continue
                log.debug("<< %s", decoded)
                for tok in decoded.split():
                    if tok.startswith("es_safety="):
                        try:
                            self._safety_ok = bool(int(tok.split("=", 1)[1]))
                        except (ValueError, IndexError):
                            pass
                        break
                with self._inbox_cv:
                    self._inbox.append(decoded)
                    self._inbox_cv.notify_all()

    # ---------------------------------------------------------- low-level I/O
    def _send(self, cmd: str) -> None:
        log.debug(">> %s", cmd)
        self._ser.write((cmd + "\n").encode("ascii"))
        self._ser.flush()

    def _wait_for_prefix(
        self, prefix: str, timeout: float, required: bool = True
    ) -> Optional[str]:
        """Wait for any inbox line starting with `prefix`. Returns the line."""
        deadline = time.monotonic() + timeout
        with self._inbox_cv:
            while True:
                for i, line in enumerate(self._inbox):
                    if line.startswith(prefix):
                        return self._inbox.pop(i)
                    if line.startswith("error:"):
                        self._inbox.pop(i)
                        raise GantryError(line)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if required:
                        raise GantryError(
                            f"Timed out waiting for '{prefix}' "
                            f"(inbox: {self._inbox!r})"
                        )
                    return None
                self._inbox_cv.wait(timeout=min(remaining, 0.2))

    def _command(self, cmd: str, ack_timeout: float = _ACK_TIMEOUT) -> None:
        """Send a simple command that completes with 'ok'. Raises on error."""
        with self._lock:
            # Drop any stale lines before sending to avoid matching old output.
            with self._inbox_cv:
                self._inbox.clear()
            self._send(cmd)
            self._wait_for_prefix("ok", timeout=ack_timeout)

    def _async_command(self, cmd: str, done_prefix: str, timeout: float) -> None:
        """Send a command that replies 'ok' immediately then emits a done line later."""
        with self._lock:
            with self._inbox_cv:
                self._inbox.clear()
            self._send(cmd)
            self._wait_for_prefix("ok", timeout=self._ACK_TIMEOUT)
            self._wait_for_prefix(done_prefix, timeout=timeout)

    def _motion_command(
        self, cmd: str, start_prefix: str, timeout: float
    ) -> None:
        """
        Send a motion command that emits `start <x>`, then `ok`, then
        eventually `done move`. Wait for the `done move`.
        """
        with self._lock:
            with self._inbox_cv:
                self._inbox.clear()
            self._send(cmd)
            # firmware emits "start <x>" *before* "ok"
            self._wait_for_prefix("start " + start_prefix, timeout=self._ACK_TIMEOUT)
            self._wait_for_prefix("ok", timeout=self._ACK_TIMEOUT)
            self._wait_for_prefix("done move", timeout=timeout)

    # -------------------------------------------------------------- public API
    def enable(self, on: bool) -> None:
        """Enable/disable all stepper driver outputs."""
        self._command(f"EN {1 if on else 0}")

    def stop(self) -> None:
        """Decelerate all active motion and abort in-progress moves."""
        self._command("STOP")

    def home(self, axes: str = "") -> None:
        """
        Home axes. `axes` is an uppercase string like 'XYZ1' or '' for all.
        Characters: X, Y, Z1, Z2, P (pipette), or bare Z for both Z axes.
        """
        cmd = "HOME" + (" " + axes if axes else "")
        with self._lock:
            with self._inbox_cv:
                self._inbox.clear()
            self._send(cmd)
            self._wait_for_prefix("start home", timeout=self._ACK_TIMEOUT)
            # firmware prints "done home" BEFORE its "ok"
            self._wait_for_prefix("done home", timeout=self._HOME_TIMEOUT)
            self._wait_for_prefix("ok", timeout=self._ACK_TIMEOUT)

    def move(
        self,
        *,
        x: float,
        y: float,
        z1: float,
        z2: float,
        feed_sps_xy: Optional[float] = None,
        feed_sps_z: Optional[float] = None,
        timeout: float = _MOVE_TIMEOUT,
    ) -> None:
        """Coordinated absolute XYZ move (linearly interpolated)."""
        parts = [f"M X{x:.4f} Y{y:.4f} Z1{z1:.4f} Z2{z2:.4f}"]
        if feed_sps_xy is not None:
            parts.append(f"FXY{feed_sps_xy:.1f}")
        if feed_sps_z is not None:
            parts.append(f"FZ{feed_sps_z:.1f}")
        self._motion_command(" ".join(parts), start_prefix="m", timeout=timeout)

    def move_z1(self, z1: float, feed_sps: Optional[float] = None,
                timeout: float = _MOVE_TIMEOUT) -> None:
        cmd = f"MZ1 {z1:.4f}"
        if feed_sps is not None:
            cmd += f" F{feed_sps:.1f}"
        self._motion_command(cmd, start_prefix="mz1", timeout=timeout)

    def move_z2(self, z2: float, feed_sps: Optional[float] = None,
                timeout: float = _MOVE_TIMEOUT) -> None:
        cmd = f"MZ2 {z2:.4f}"
        if feed_sps is not None:
            cmd += f" F{feed_sps:.1f}"
        self._motion_command(cmd, start_prefix="mz2", timeout=timeout)

    def pipette(self, mm: float, feed_sps: Optional[float] = None,
                timeout: float = _MOVE_TIMEOUT) -> None:
        """Move the pipette plunger to an absolute position (mm)."""
        cmd = f"PIP {mm:.4f}"
        if feed_sps is not None:
            cmd += f" F{feed_sps:.1f}"
        self._motion_command(cmd, start_prefix="pip", timeout=timeout)

    def rod_extend(self, timeout: float = 10.0) -> None:
        """Drive the centrifuge-engagement rod to the extended position (blocks until endstop)."""
        self._command("ROD EXT", ack_timeout=timeout)

    def rod_retract(self, timeout: float = 10.0) -> None:
        """Retract the centrifuge-engagement rod (blocks for the configured retract duration)."""
        self._command("ROD RET", ack_timeout=timeout)

    def grip(self, a: Optional[float] = None, b: Optional[float] = None) -> None:
        """Set gripper servo angles (degrees). Either or both may be given."""
        if a is None and b is None:
            raise ValueError("grip() needs at least one of a= or b=")
        parts = ["GRIP"]
        if a is not None:
            parts.append(f"A{a:.1f}")
        if b is not None:
            parts.append(f"B{b:.1f}")
        self._command(" ".join(parts))

    def tube_servo(self, angle: float) -> None:
        """Set tube-opener servo angle (0–120°). Non-blocking on firmware side."""
        if not 0.0 <= angle <= 120.0:
            raise ValueError(f"tube_servo angle {angle!r} out of range 0–120")
        self._command(f"TUBE {angle:.1f}")

    # --------------------------------------------------------- centrifuge

    def centrifuge_rpm(self, rpm: int, timeout: float = 30.0) -> None:
        """Adjust centrifuge to target RPM by pressing speed buttons. Blocks until done."""
        self._async_command(f"CENT RPM{rpm}", done_prefix="done cent", timeout=timeout)

    def centrifuge_spin(self, seconds: float) -> None:
        """Start centrifuge spin and return immediately after the firmware acks.
        Poll centrifuge_is_spinning() to check completion."""
        self._command(f"CENT TIME{seconds:.2f}")

    def centrifuge_open_lid(self) -> None:
        """Unlock lid via display button then drive motor to open limit switch.
        Raises GantryError if the motor times out (limit switch never triggered)."""
        self._async_command("CENT OPEN", done_prefix="done cent", timeout=30.0)

    def centrifuge_close_lid(self) -> None:
        """Drive lid motor to closed limit switch.
        Raises GantryError if the motor times out (limit switch never triggered)."""
        self._async_command("CENT CLOSE", done_prefix="done cent", timeout=30.0)

    def centrifuge_lid(self) -> None:
        """Raw lid button pulse — toggle lock/unlock on display panel only."""
        self._async_command("CENT LID", done_prefix="done cent", timeout=2.0)

    def centrifuge_stop(self) -> None:
        """Release the short-spin button immediately."""
        self._command("CENT STOP")

    def centrifuge_zero_rpm(self) -> None:
        """Reset the Teensy's software RPM counter to 0 (use after manual operation)."""
        self._command("CENT ZERO")

    _CENT_STATUS_RE = re.compile(r"cent busy=(?P<busy>\d+) rpm=(?P<rpm>-?\d+)")

    def centrifuge_is_spinning(self) -> bool:
        """Return True if the centrifuge state machine is currently busy (spinning or adjusting)."""
        with self._lock:
            with self._inbox_cv:
                self._inbox.clear()
            self._send("CENT STATUS")
            line = self._wait_for_prefix("cent ", timeout=self._ACK_TIMEOUT)
            self._wait_for_prefix("ok", timeout=self._ACK_TIMEOUT)
        m = self._CENT_STATUS_RE.match(line)  # type: ignore[arg-type]
        if not m:
            raise GantryError(f"Could not parse cent status line: {line!r}")
        return bool(int(m["busy"]))

    # ------------------------------------------------------------ queries
    _POS_RE = re.compile(
        r"pos x=(?P<x>\S+) y=(?P<y>\S+) z1=(?P<z1>\S+) z2=(?P<z2>\S+) pip=(?P<pip>\S+)"
    )

    def position(self) -> Position:
        with self._lock:
            with self._inbox_cv:
                self._inbox.clear()
            self._send("POS")
            line = self._wait_for_prefix("pos ", timeout=self._ACK_TIMEOUT)
        m = self._POS_RE.match(line)  # type: ignore[arg-type]
        if not m:
            raise GantryError(f"Could not parse position line: {line!r}")
        return Position(
            x=float(m["x"]), y=float(m["y"]),
            z1=float(m["z1"]), z2=float(m["z2"]),
            pip=float(m["pip"]),
        )

    def status(self) -> dict:
        """Return a dict with idle flag, positions, and endstop states."""
        with self._lock:
            with self._inbox_cv:
                self._inbox.clear()
            self._send("?")
            line = self._wait_for_prefix("status ", timeout=self._ACK_TIMEOUT)
        # Parse "status idle=0 x=... es_x1=0 ..."
        out: dict = {}
        for tok in line.split()[1:]:  # skip "status"
            if "=" in tok:
                k, v = tok.split("=", 1)
                try:
                    out[k] = float(v) if "." in v else int(v)
                except ValueError:
                    out[k] = v
        return out


# --------------------------------------------------------- convenience script
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with GantryController() as g:
        print("status:", g.status())
        g.enable(True)
        print("homing...")
        g.home()
        print("position after home:", g.position())
        g.move(x=50, y=50, z1=10, z2=10)
        print("position after move:", g.position())
        g.grip(a=45, b=45)
        g.enable(False)
