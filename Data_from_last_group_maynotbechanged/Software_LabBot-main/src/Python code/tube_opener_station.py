"""
tube_opener_station.py  --  High-level sequences for the Eppendorf tube-opener station.

A fixed station holds an Eppendorf tube; a servo on pin 24 twists the cap
open or closed.  The Z2 gripper holds the tube body throughout so the tube
does not rotate with the cap.

Station workflow
----------------
Load tube into station, open cap, retract gripper:
    station.load_and_open()          # Z2 gripper must hold tube at safe height

Insert gripper, close cap, unload tube from station:
    station.insert_close_and_unload()

Pipette into / out of the opened tube (Z1 axis):
    station.enter_tube()             # low-level: Z1 dives in via 45° approach
    station.exit_tube()              # low-level: Z1 retracts via 45° retract
    station.aspirate(plunger_mm)     # full: enter → pull plunger → exit
    station.dispense(plunger_mm)     # full: enter → push plunger → exit

All geometric constants are marked ← TUNE ME and must be calibrated against
the real machine before use.
"""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gantry_controller import GantryController
    from tube_handler import TubeHandler

SQRT2 = math.sqrt(2)

# ── Tube-opener servo angles (pin 24) ─────────────────────────────────────────
SERVO_OPEN        = 120.0   # cap fully open
SERVO_CLOSE       =   5.0   # cap fully closed
SERVO_LOAD_UNLOAD =  15.0   # safe resting angle during tube load / unload

# ── Gripper jaw angles ────────────────────────────────────────────────────────
GRIPPER_HOLD_A    =  66.0   # ← TUNE ME  (must hold tube without crushing)
GRIPPER_OPEN_A    =   60.0   # ← TUNE ME  (open enough to clear tube)

# ── Station geometry ──────────────────────────────────────────────────────────
# Calibrate by jogging the Z2 gripper to the tube collar while the tube is
# seated in the station clamping fixture.
STATION_X          =   418.0  # ← TUNE ME  X of tube collar in station (mm)
STATION_Y          =   326.0  # ← TUNE ME  Y of tube collar in station (mm)
STATION_Z2_OPERATE =   105.0  # ← TUNE ME  Z2 when gripper jaw is at tube collar (mm)

STATION_Z2_SAFE    =  30.0  # Z2 safe transit height (clear of station)       ← TUNE ME
STATION_Z1_SAFE    =   0.0  # Z1 during all gripper operations (fully raised)  ← TUNE ME

# Tube insertion / extraction travels in the Y direction:
#   insert (+Y): approach from  (x, y - APPROACH_Y_MM) → slide to (x, y)
#   unload (-Y): slide from     (x, y)                 → move to (x, y - APPROACH_Y_MM)
STATION_APPROACH_Y_MM = 30.0   # ← TUNE ME  Y back-off from station centre (mm)

# Gripper retract / insert: 45° diagonal in the +X / -Z2 plane
#   retract: (+X, -Z2) by DIAGONAL_MM / √2 each axis from collar
#   insert : reverse — (-X, +Z2) back to collar
STATION_DIAGONAL_MM   = 30.0   # ← TUNE ME  total diagonal distance (mm)

# ── Pipette approach geometry ─────────────────────────────────────────────────
# The Z1 pipette accesses the open tube along the same -X/+Z1 45° convention
# used by PipetteHandler.  Calibrate by jogging Z1 to the tube opening lip.
#
# STATION_PIP_X:         X of the tube opening centre (mm) — may equal STATION_X
# STATION_Z1_TUBE_LEVEL: Z1 at the tube opening lip (mm)
# STATION_PIP_DEPTH_MM:  mm below the lip to position the pipette tip
# STATION_PIP_DIAG_MM:   diagonal back-off distance for the pre-approach position
STATION_PIP_X          =   538.0  # ← TUNE ME
STATION_Z1_TUBE_LEVEL  =   69.0  # ← TUNE ME
STATION_PIP_DEPTH_MM   =  12.0  # ← TUNE ME
STATION_PIP_DIAG_MM    =  15.0  # ← TUNE ME

# ── Motion feed rates (steps/sec) ─────────────────────────────────────────────
FEED_XY_TRAVEL   = 8000.0   # fast XY transit
FEED_Z_TRAVEL    = 8000.0   # fast Z lift to safe height
FEED_XY_APPROACH = 4000.0   # slow XY during station entry / diagonal moves
FEED_Z_APPROACH  = 4000.0   # slow Z during station entry / diagonal moves
FEED_PIP         = 8000.0   # pipette plunger feed rate (steps/sec)

# ── Timing delays (seconds) ───────────────────────────────────────────────────
DELAY_BEFORE_OPEN   = 0.5   # pause after tube is seated, before twisting cap open
DELAY_AFTER_OPEN    = 1.5   # wait for servo to finish opening before retracting gripper
DELAY_BEFORE_CLOSE  = 0.5   # pause after gripper is re-inserted, before twisting cap closed
DELAY_AFTER_CLOSE   = 2.0   # wait for servo to finish closing before moving tube out


class TubeOpenerStation:
    """
    High-level motion sequences for the Eppendorf tube-opener station.

    The station holds a tube by its body; the servo on pin 24 twists the cap.
    The Z2 gripper jaw must be closed (holding the tube body) throughout
    open/close operations so the tube does not spin with the cap.
    """

    def __init__(self, g: "GantryController", tube_handler: "TubeHandler | None" = None) -> None:
        self.g = g
        self._tube_handler = tube_handler
        self._in_tube: bool = False

    # ────────────────────────────────────────────────────────── gripper sequences

    def load_and_open(self) -> None:
        """
        Slide tube into station (+Y), open cap, retract gripper (+X/-Z2).

        Precondition: Z2 gripper is closed around the tube body and at safe
        travel height (STATION_Z2_SAFE).
        """
        d = STATION_DIAGONAL_MM / SQRT2

        # 1 – set station servo to load/unload angle before entering
        self.g.tube_servo(SERVO_LOAD_UNLOAD)

        # 2 – travel XY to pre-approach position in front of station opening
        cur = self.g.position()
        self.g.move(
            x=cur.x, y=cur.y,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_SAFE,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )
        self.g.move(
            x=STATION_X, y=STATION_Y - STATION_APPROACH_Y_MM,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_SAFE,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        # 3 – lower Z2 to operating height
        self.g.move(
            x=STATION_X, y=STATION_Y - STATION_APPROACH_Y_MM,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_OPERATE,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        # 4 – slide +Y into station: gripper jaw holds tube body throughout
        self.g.move(
            x=STATION_X, y=STATION_Y,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_OPERATE,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_APPROACH,
        )
        time.sleep(DELAY_BEFORE_OPEN)

        # 5 – open cap (jaw remains closed, holding tube body)
        self.g.tube_servo(SERVO_OPEN)
        time.sleep(DELAY_AFTER_OPEN)

        # 5a – open gripper jaw so it clears the tube on retract
        self.g.grip(a=GRIPPER_OPEN_A)

        # 6 – retract gripper: +X / -Z2 diagonal (45°)
        self.g.move(
            x=STATION_X + d, y=STATION_Y,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_OPERATE - d,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_APPROACH,
        )

        # 7 – raise to safe transit height
        self.g.move(
            x=STATION_X + d, y=STATION_Y,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_SAFE,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_TRAVEL,
        )

        if self._tube_handler:
            self._tube_handler._holding = False

    def insert_close_and_unload(self) -> None:
        """
        Insert gripper (-X/+Z2), close cap, slide tube out of station (-Y).

        Precondition: gripper was retracted via load_and_open() and is at safe
        travel height.  The tube must still be seated in the station.
        """
        d = STATION_DIAGONAL_MM / SQRT2

        # 1 – travel to the retracted XY position at safe Z2
        cur = self.g.position()
        self.g.move(
            x=cur.x, y=cur.y,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_SAFE,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )
        self.g.move(
            x=STATION_X + d, y=STATION_Y,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_SAFE,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        # 2 – lower Z2 to the retracted operating height
        self.g.move(
            x=STATION_X + d, y=STATION_Y,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_OPERATE - d,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        # 2a – open gripper jaw so it slides around the tube without catching
        self.g.grip(a=GRIPPER_OPEN_A)

        # 3 – insert gripper: -X / +Z2 diagonal back to tube collar
        self.g.move(
            x=STATION_X, y=STATION_Y,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_OPERATE,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_APPROACH,
        )
        time.sleep(DELAY_BEFORE_CLOSE)

        # 3a – close gripper jaw to hold tube body before cap is twisted
        self.g.grip(a=GRIPPER_HOLD_A)

        # 4 – close cap (jaw holds tube body throughout)
        self.g.tube_servo(SERVO_CLOSE)
        time.sleep(DELAY_AFTER_CLOSE)

        # 4a – return servo to load/unload angle before pulling tube out
        self.g.tube_servo(SERVO_LOAD_UNLOAD)
        time.sleep(0.5)

        #4b - open gripper to make the tube straight during pull-out
        self.g.grip(a=GRIPPER_OPEN_A)
        time.sleep(0.5)

        #4c - close gripper again to hold the tube during pull-out
        self.g.grip(a=GRIPPER_HOLD_A)
        time.sleep(0.5)

        #4d - move opener sligtly up to help avoid collision with bottom screws of station during pull-out
        self.g.tube_servo(SERVO_LOAD_UNLOAD+1)
        time.sleep(0.5)

        

        # 5 – slide -Y: pull tube out of station
        self.g.move(
            x=STATION_X, y=STATION_Y - STATION_APPROACH_Y_MM,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_OPERATE,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_APPROACH,
        )

        # 6 – raise to safe transit height
        self.g.move(
            x=STATION_X, y=STATION_Y - STATION_APPROACH_Y_MM,
            z1=STATION_Z1_SAFE, z2=STATION_Z2_SAFE,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_TRAVEL,
        )

        if self._tube_handler:
            self._tube_handler._holding = True

    # ────────────────────────────────────────────────────────── pipette sequences

    def enter_tube(self, depth_mm: float = 0.0) -> None:
        """
        Move the Z1 pipette into the open tube via 45° approach (-X/+Z1).

        Uses the same diagonal convention as PipetteHandler.enter().
        Precondition: tube cap is open, Z2 gripper is at safe height.

        Parameters
        ----------
        depth_mm : mm below the tube opening lip to position the tip.
                   0 = stop at the lip; positive = deeper into the tube.

        Raises RuntimeError if already inside the tube.
        """
        if self._in_tube:
            raise RuntimeError(
                "Pipette is already inside the station tube — call exit_tube() first."
            )
        if depth_mm < 0.0:
            raise ValueError(f"depth_mm must be ≥ 0, got {depth_mm!r}")

        c = STATION_PIP_DIAG_MM / SQRT2
        d = depth_mm / SQRT2

        # Pre-approach: back off -X and raised -Z1 from tube opening
        approach_x  = STATION_PIP_X - c
        approach_z1 = STATION_Z1_TUBE_LEVEL - c

        # Target inside tube: further +X, lower +Z1
        target_x  = STATION_PIP_X + d
        target_z1 = STATION_Z1_TUBE_LEVEL + d

        cur = self.g.position()

        # Raise Z1 to safe, then travel XY to approach position
        self.g.move(
            x=cur.x, y=cur.y,
            z1=STATION_Z1_SAFE, z2=cur.z2,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )
        self.g.move(
            x=approach_x, y=STATION_Y,
            z1=STATION_Z1_SAFE, z2=cur.z2,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        # Lower Z1 to approach height (still offset in -X)
        self.g.move(
            x=approach_x, y=STATION_Y,
            z1=approach_z1, z2=cur.z2,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        # Dive +X / +Z1 into tube at 45°
        self.g.move(
            x=target_x, y=STATION_Y,
            z1=target_z1, z2=cur.z2,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_APPROACH,
        )

        self._in_tube = True

    def exit_tube(self) -> None:
        """
        Retract the Z1 pipette from the station tube via the 45° axis (+X/-Z1 → safe).

        Raises RuntimeError if not currently inside the tube.
        """
        if not self._in_tube:
            raise RuntimeError(
                "Pipette is not inside the station tube — nothing to exit."
            )

        c = STATION_PIP_DIAG_MM / SQRT2

        approach_x  = STATION_PIP_X - c
        approach_z1 = STATION_Z1_TUBE_LEVEL - c

        cur = self.g.position()

        # Retract -X / -Z1 back to the pre-approach position
        self.g.move(
            x=approach_x, y=STATION_Y,
            z1=approach_z1, z2=cur.z2,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_APPROACH,
        )

        # Raise Z1 to safe height
        self.g.move(
            x=approach_x, y=STATION_Y,
            z1=STATION_Z1_SAFE, z2=cur.z2,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        self._in_tube = False

    def aspirate(self, plunger_mm: float, depth_mm: float = 0.0) -> None:
        """
        Full aspirate sequence: enter tube → pull plunger up by plunger_mm → exit tube.

        Parameters
        ----------
        plunger_mm : mm of plunger travel to draw up (added to current position).
        depth_mm   : mm below the tube opening lip to position the tip.
        """
        cur_pip = self.g.position().pip
        self.g.pipette(cur_pip+2, feed_sps=FEED_PIP)    #slight pre pull to draw air before liqiud, which helps push out any small droplets clinging to the tip
        self.enter_tube(depth_mm=depth_mm)
        cur_pip = self.g.position().pip
        self.g.pipette(cur_pip + plunger_mm, feed_sps=FEED_PIP)
        self.exit_tube()
        cur_pip = self.g.position().pip
        self.g.pipette(cur_pip+2, feed_sps=FEED_PIP)  #slight extra pull to ensure liquid is drawn further into the tip and doesn't leak out

    def dispense(self, plunger_mm: float, depth_mm: float = 0.0) -> None:
        """
        Full dispense sequence: enter tube → push plunger down by plunger_mm → exit tube.

        Parameters
        ----------
        plunger_mm : mm of plunger travel to push out (subtracted from current position).
        depth_mm   : mm below the tube opening lip to position the tip.
        """
        self.enter_tube(depth_mm=depth_mm)
        cur_pip = self.g.position().pip
        self.g.pipette((cur_pip - (plunger_mm+4)), feed_sps=FEED_PIP)
        self.exit_tube()

    def in_tube(self) -> bool:
        """Return True if the Z1 pipette is currently inside the station tube."""
        return self._in_tube
