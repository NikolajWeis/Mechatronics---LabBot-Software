"""
link.py -- connections to the firmware.

SerialLink : the real Teensy over USB serial.
SimLink    : TEST MODE. A small simulation of ../firmware/src/main.cpp so the GUI,
             the keys and the sequences can be tried without a Teensy.

Both have the same interface:
    write(line)      send one command (no newline needed)
    readline()       next reply line, "" if nothing arrived within ~0.1 s.
                     Raises ConnectionError when the link is gone.
    close()
"""

import queue
import random
import threading
import time

import serial

from axes import AXES, MAX_SPEED

BAUD = 115200


class SerialLink:
    is_test = False

    def __init__(self, port: str):
        self.port = port
        self.ser = serial.Serial(port, BAUD, timeout=0.1)

    def write(self, line: str):
        try:
            self.ser.write((line + "\n").encode())
        except (serial.SerialException, OSError) as exc:
            raise ConnectionError(str(exc)) from exc

    def readline(self) -> str:
        try:
            raw = self.ser.readline()
        except (serial.SerialException, OSError, TypeError, AttributeError) as exc:
            raise ConnectionError(str(exc)) from exc
        return raw.decode(errors="replace").strip()

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass


# =============================================================================
# Test mode
# =============================================================================
class _SimAxis:
    def __init__(self, name):
        self.name = name
        self.n = len(AXES[name]["switches"])
        self.limit = AXES[name]["limit"]
        self.pos = 0.0
        self.target = 0.0
        self.mode = "IDLE"          # IDLE / RUN / MOVE / HOME
        self.speed = 400.0
        self.run_dir = 1
        self.home_dir = -1
        self.home_speed = 100.0
        self.home_start = 0.0
        self.sw_pos = self._new_switch_pos()
        self.hit = self._hit()
        self.last_report = 0.0
        self.last_pos = 0

    def _new_switch_pos(self):
        """Somewhere 500-3000 steps away in the homing direction."""
        return self.pos + self.home_dir * random.randint(500, 3000)

    def _hit(self):
        return (self.pos - self.sw_pos) * self.home_dir >= 0


class SimLink:
    """Behaves like the firmware: same commands, same replies."""
    is_test = True
    port = "TEST MODE"
    TICK = 0.01
    HOMING_MAX_STEPS = 200000

    def __init__(self):
        self.out: queue.Queue[str] = queue.Queue()
        self.lock = threading.Lock()
        self.axes = {name: _SimAxis(name) for name in AXES}
        self.enabled = False
        self.closed = False
        self.tube_angle = None          # None = off (no pulses), like the firmware
        self.tube_done_at = None
        self._say("READY")
        self._say("SAFETY 1")
        threading.Thread(target=self._tick_loop, daemon=True).start()

    # ---------------------------------------------------------------- interface
    def write(self, line: str):
        if self.closed:
            raise ConnectionError("test link closed")
        with self.lock:
            self._handle(line.strip().upper())

    def readline(self) -> str:
        if self.closed:
            raise ConnectionError("test link closed")
        try:
            return self.out.get(timeout=0.1)
        except queue.Empty:
            return ""

    def close(self):
        self.closed = True

    # ---------------------------------------------------------------- helpers
    def _say(self, text):
        self.out.put(text)

    def _reply(self, a, text):
        self._say(f"{a.name} {text}")

    def _switch(self, a):
        s = "1" if a.hit else "0"
        self._reply(a, "SWITCH " + " ".join([s] * a.n))

    def _pos(self, a):
        a.last_pos = int(round(a.pos))
        self._reply(a, f"POS {a.last_pos}")

    def _stop(self, a):
        if a.mode != "IDLE":
            a.mode = "IDLE"
            a.target = a.pos
            self._pos(a)
            self._reply(a, "DONE")

    def _can_move(self, a):
        if not self.enabled:
            self._reply(a, "ERR drivers disabled")
            return False
        return True

    # ---------------------------------------------------------------- commands
    def _handle(self, line):
        tok = line.split()
        if not tok:
            return
        if tok[0] == "TUBE":
            self._tube(tok[1] if len(tok) > 1 else "?")
            return
        a = self.axes.get(tok[0])
        if a is None:
            self._global(tok)
            return
        if len(tok) < 2:
            self._reply(a, "ERR missing command")
            return
        cmd, arg = tok[1], (tok[2] if len(tok) > 2 else None)

        if cmd in ("F", "B"):
            if not self._can_move(a):
                return
            if a.mode == "HOME":
                self._reply(a, "ERR homing in progress")
                return
            d = 1 if cmd == "F" else -1
            if a.limit and a.hit and d == a.home_dir:
                self._reply(a, "ERR endstop hit")
                return
            a.mode, a.run_dir = "RUN", d
            self._reply(a, "OK")
        elif cmd == "S":
            self._reply(a, "OK")
            self._stop(a)
        elif cmd == "M":
            try:
                n = int(arg)
            except (TypeError, ValueError):
                self._reply(a, "ERR M needs a number")
                return
            if not self._can_move(a):
                return
            if a.mode == "HOME":
                self._reply(a, "ERR homing in progress")
                return
            if n == 0:
                self._reply(a, "OK")
                return
            if a.limit and a.hit and (1 if n > 0 else -1) == a.home_dir:
                self._reply(a, "ERR endstop hit")
                return
            base = a.target if a.mode == "MOVE" else a.pos
            a.target = round(base) + n
            a.mode = "MOVE"
            self._reply(a, "OK")
        elif cmd == "G":
            try:
                target = int(arg)
            except (TypeError, ValueError):
                self._reply(a, "ERR G needs a position")
                return
            if not self._can_move(a):
                return
            if a.mode != "IDLE":
                self._reply(a, "ERR stop the axis first")
                return
            cur = int(round(a.pos))
            if target == cur:
                self._reply(a, "OK")
                self._pos(a)
                self._reply(a, "DONE")
                return
            if a.limit and a.hit and (1 if target > cur else -1) == a.home_dir:
                self._reply(a, "ERR endstop hit")
                return
            a.target = float(target)
            a.mode = "MOVE"
            self._reply(a, "OK")
        elif cmd == "V":
            try:
                v = float(arg)
            except (TypeError, ValueError):
                v = 0
            if not 1 <= v <= MAX_SPEED:
                self._reply(a, "ERR speed out of range")
                return
            a.speed = v
            self._reply(a, "OK")
        elif cmd == "H":
            if not self._can_move(a):
                return
            if a.mode != "IDLE":
                self._reply(a, "ERR stop the axis first")
                return
            try:
                a.home_speed = float(arg) if arg else 100.0
            except ValueError:
                a.home_speed = 100.0
            a.home_start = a.pos
            a.mode = "HOME"
            self._reply(a, "OK")
        elif cmd in ("INV", "HD", "LIM"):
            if a.mode != "IDLE":
                self._reply(a, "ERR stop the axis first")
                return
            try:
                v = int(arg)
            except (TypeError, ValueError):
                self._reply(a, "ERR missing value")
                return
            if cmd == "HD":
                if v not in (-1, 1):
                    self._reply(a, "ERR HD needs -1 or 1")
                    return
                if v != a.home_dir:
                    a.home_dir = v
                    a.sw_pos = a._new_switch_pos()      # pretend the switch is that way
                    hit = a._hit()
                    if hit != a.hit:
                        a.hit = hit
                        self._switch(a)
            elif cmd == "LIM":
                a.limit = (v == 1)
            self._reply(a, "OK")                       # INV: no visible effect in the sim
        elif cmd == "Z":
            if a.mode != "IDLE":
                self._reply(a, "ERR stop the axis first")
                return
            a.sw_pos -= a.pos
            a.pos = a.target = 0.0
            self._reply(a, "OK")
            self._pos(a)
        elif cmd == "?":
            self._pos(a)
        elif cmd == "W":
            self._switch(a)
        else:
            self._reply(a, "ERR unknown command")

    # ---------------------------------------------------------------- tube servo
    def _tube_pos(self):
        self._say(f"TUBE POS {'OFF' if self.tube_angle is None else self.tube_angle}")

    def _tube(self, arg):
        if arg == "?":
            self._tube_pos()
            return
        if arg in ("OFF", "S"):
            busy = self.tube_done_at is not None
            if arg == "OFF" or busy:
                self.tube_angle, self.tube_done_at = None, None
            self._say("TUBE OK")
            if arg == "OFF" or busy:
                self._tube_pos()
            return
        try:
            deg = int(float(arg))
        except ValueError:
            self._say("TUBE ERR unknown command")
            return
        if not 0 <= deg <= 120:
            self._say("TUBE ERR angle must be 0-120")
            return
        travel = 120 if self.tube_angle is None else abs(deg - self.tube_angle)
        self.tube_angle = deg
        self.tube_done_at = time.time() + (300 + 8 * travel) / 1000
        self._say("TUBE OK")

    def _global(self, tok):
        cmd = tok[0]
        if cmd == "E":
            if len(tok) < 2 or tok[1] not in ("0", "1"):
                self._say("SYS ERR E needs 0 or 1")
                return
            if tok[1] == "0":
                for a in self.axes.values():
                    self._stop(a)
            self.enabled = tok[1] == "1"
            self._say("SYS OK")
        elif cmd == "STOP":
            for a in self.axes.values():
                self._stop(a)
            if self.tube_done_at is not None:
                self.tube_angle, self.tube_done_at = None, None
                self._tube_pos()
            self._say("SYS OK")
        elif cmd == "SAFE?":
            self._say("SAFETY 1")
        elif cmd == "I":
            self._say("I2C 0x20")
        elif cmd == "STATUS":
            self._say("SAFETY 1")
            for a in self.axes.values():
                self._pos(a)
                self._switch(a)
            self._tube_pos()
            self._say("SYS OK")
        else:
            self._say("SYS ERR unknown command")

    # ---------------------------------------------------------------- motion
    def _tick_loop(self):
        last = time.time()
        while not self.closed:
            time.sleep(self.TICK)
            now = time.time()
            dt, last = now - last, now
            with self.lock:
                for a in self.axes.values():
                    self._tick(a, dt, now)
                if self.tube_done_at is not None and now >= self.tube_done_at:
                    self.tube_done_at = None
                    self._tube_pos()
                    self._say("TUBE DONE")

    def _tick(self, a, dt, now):
        if a.mode == "IDLE":
            return
        if a.mode == "RUN":
            a.pos += a.run_dir * a.speed * dt
            moving_dir = a.run_dir
        elif a.mode == "MOVE":
            step = a.speed * dt
            diff = a.target - a.pos
            moving_dir = 1 if diff > 0 else -1
            if abs(diff) <= step:
                a.pos = a.target
            else:
                a.pos += moving_dir * step
        else:  # HOME
            a.pos += a.home_dir * a.home_speed * dt
            moving_dir = a.home_dir

        hit = a._hit()
        if hit != a.hit:
            a.hit = hit
            self._switch(a)

        if a.mode == "HOME":
            if a.hit:
                a.sw_pos -= a.pos          # the switch is now at position 0
                a.pos = a.target = 0.0
                a.mode = "IDLE"
                self._reply(a, "HOMED")
                self._pos(a)
                self._reply(a, "DONE")
                return
            if abs(a.pos - a.home_start) > self.HOMING_MAX_STEPS:
                self._reply(a, "ERR homing failed: switch not found")
                self._stop(a)
                return
        elif a.limit and a.hit and moving_dir == a.home_dir:
            self._reply(a, "ERR endstop hit")
            self._stop(a)
            return

        if a.mode == "MOVE" and a.pos == a.target:
            a.mode = "IDLE"
            self._pos(a)
            self._reply(a, "DONE")
            return
        if now - a.last_report >= 0.1 and int(round(a.pos)) != a.last_pos:
            a.last_report = now
            self._pos(a)
