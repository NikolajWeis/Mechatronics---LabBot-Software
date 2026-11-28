"""
centrifuge_loader.py  --  Load and unload Eppendorf tubes into the centrifuge.

Geometry
--------
The centrifuge rotor has 12 holes evenly spaced at 30° intervals.  All loading
and unloading happens through a single fixed "loading window" position in the
gantry frame.  To reach a specific hole the rotor must be advanced the required
number of 30° steps using the gripper's Servo B rod.

Hole insert direction: +X / +Z2  (same 45° convention as TubeHandler.place_tube)
Hole extract direction: -X / -Z2  (same as TubeHandler.pick_tube)

Indexing
--------
Since the rotor spins to a random angle after centrifugation, the rotor must be
indexed before loading or unloading.  index_rotor() moves the gripper in a full
360° arc at the rotor surface with the rod extended.  The rod drags the rotor's
block/edge around until the block reaches the arc reference position, leaving the
rotor in a known orientation.

Calibration
-----------
Edit CentrifugeConfig defaults below, or pass values at construction time.
Values marked TODO must be measured on the real machine.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gantry_controller import GantryController
    from tube_handler import TubeHandler

SQRT2 = math.sqrt(2)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass
class CentrifugeConfig:
    """
    All lengths in mm, all positions in the gantry's absolute coordinate frame.

    Calibration procedure (recommended order):
      1.  Home all axes.
      2.  Open the centrifuge lid (call g.centrifuge_open_lid()).
      3.  Jog the gripper to the centre of hole 1 at the loading window with
          the tube collar just touching the hole opening.
          Record (X, Y, Z2) → window_x, window_y, window_z2.
      4.  Measure the rotor centre (X, Y) visually or by jogging to the centre.
          → centre_x, centre_y
      5.  Jog to the rotor circumference where the rod will graze the surface.
          Distance from centre → arc_radius_mm.  Z2 at that height → z2_rod_arc.
      6.  Set arc_start_angle_deg to the angle (0 = +X from centre) at which
          the indexing arc starts.
      7.  After running index_rotor() once, note which hole number is at the
          loading window.  Set hole_at_window_after_index to that number.
      8.  Verify advance_one() moves the correct hole to the window.
    """

    # ── Loading window ───────────────────────────────────────────────────────
    window_x:  float = 540.0   # X of tube collar at loading window  TODO: measure
    window_y:  float = 81.0   # Y of tube collar at loading window  TODO: measure
    window_z2: float = 108.5   # Z2 at tube collar depth             TODO: measure

    # ── Rotor centre and arc radius ──────────────────────────────────────────
    centre_x:      float = 485.0   # X of rotor centre                TODO: measure
    centre_y:      float = 81   # Y of rotor centre                TODO: measure
    arc_radius_mm: float = 17   # Radius of gripper arc for rod    TODO: measure
    z2_rod_arc:    float = 61.0   # Z2 during rod arc (rod tip grazes rotor)  TODO: measure

    # ── Post-index calibration ───────────────────────────────────────────────
    # After a full 360° index arc ending at arc_start_angle_deg, which hole
    # number (1–12) is at the loading window?
    hole_at_window_after_index: int = 1   # TODO: calibrate
    # Start angle for the arc in degrees (0 = +X direction from centre).
    # The arc advances 360° from this angle back to this angle.
    arc_start_angle_deg: float = 0.0     # TODO: calibrate

    # ── 45° approach geometry ────────────────────────────────────────────────
    approach_mm: float = 30.0   # diagonal clearance before insert / after extract
    extract_mm:  float = 30.0   # diagonal clearance after extract / before insert

    # ── Safe travel heights ──────────────────────────────────────────────────
    safe_z2: float = 30.0   # Z2 for all XY transit moves
    safe_z1: float = 0.0   # Z1 throughout centrifuge operations

    # ── Arc motion ───────────────────────────────────────────────────────────
    index_steps: int = 36   # arc segments for full 360° (10° each)
    # Flip to True if the rotor spins the wrong way during indexing / advancing.
    # False = counterclockwise (increasing angle); True = clockwise (decreasing angle).
    invert_arc_direction: bool = True

    # ── Feed rates (steps/sec) ───────────────────────────────────────────────
    feed_xy_travel:   float = 8000.0
    feed_z_travel:    float = 8000.0
    feed_xy_approach: float = 4000.0
    feed_z_approach:  float = 4000.0
    feed_xy_index:    float = 750.0   # slow — rod dragging arc

    # ── Gripper servo angles ─────────────────────────────────────────────────
    gripper_open_a:   float = 60.0
    gripper_closed_a: float = 66.0


# ---------------------------------------------------------------------------
# CentrifugeLoader
# ---------------------------------------------------------------------------

class CentrifugeLoader:
    """
    Load and unload Eppendorf tubes into the centrifuge rotor.

    Usage
    -----
        cfg = CentrifugeConfig(
            window_x=..., window_y=..., window_z2=...,
            centre_x=..., centre_y=..., arc_radius_mm=..., z2_rod_arc=...,
            hole_at_window_after_index=3,
        )
        loader = CentrifugeLoader(gantry, cfg)

        g.centrifuge_open_lid()
        loader.index_rotor()                   # find rotor reference

        # gripper already holds a tube from tube_handler.pick_tube()
        loader.load_tube(hole=1)
        loader.load_tube(hole=2)
        # ... fill all 12 holes ...

        g.centrifuge_close_lid()
        g.centrifuge_spin(seconds=300)
        g.centrifuge_open_lid()

        loader.index_rotor()                   # re-index after spin
        tube_handler.place_tube(...)           # put a tube somewhere first
        loader.unload_tube(hole=1)             # gripper now holds the tube
        tube_handler.place_tube(tray=1, row=1, col=1)

    Notes
    -----
    - CentrifugeLoader does NOT track whether the gripper holds a tube.  It is
      the caller's responsibility to pick up a tube before load_tube() and to
      place a tube after unload_tube().
    - All 12 holes start marked as empty.  Use mark_occupied() / mark_empty()
      to override if the centrifuge already has tubes at startup.
    """

    HOLES = 12
    HOLE_STEP_DEG = 360.0 / HOLES   # 30° per hole

    def __init__(self, gantry: "GantryController", config: CentrifugeConfig, tube_handler: "TubeHandler | None" = None) -> None:
        self._g = gantry
        self._cfg = config
        self._tube_handler = tube_handler
        self._indexed: bool = False
        self._current_hole: int = 1   # hole currently at the loading window
        self._occupied: list[bool] = [False] * self.HOLES   # index 0 = hole 1

    # ------------------------------------------------------------------ public

    def index_rotor(self) -> None:
        """
        Rotate the rotor to a known reference position by dragging the rod in a
        full 360° arc.  Must be called before load_tube() or unload_tube().

        The lid must be open before calling this method.
        """
        self._check_lid_open()
        cfg = self._cfg

        start_x, start_y = self._arc_xy(cfg.arc_start_angle_deg)
        deg_per_step = 360.0 / cfg.index_steps

        # 1 – travel to arc start at safe Z2
        cur = self._g.position()
        self._g.move(
            x=cur.x, y=cur.y, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )
        self._g.move(
            x=start_x, y=start_y, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )

        # 2 – lower to rod engagement height
        self._g.move(
            x=start_x, y=start_y, z1=cfg.safe_z1, z2=cfg.z2_rod_arc,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )

        # 3 – extend rod
        self._g.rod_extend()

        # 4 – full 360° arc (index_steps equal segments)
        direction = -1 if cfg.invert_arc_direction else 1
        for i in range(1, cfg.index_steps + 1):
            angle = cfg.arc_start_angle_deg + direction * i * deg_per_step
            ax, ay = self._arc_xy(angle)
            self._g.move(
                x=ax, y=ay, z1=cfg.safe_z1, z2=cfg.z2_rod_arc,
                feed_sps_xy=cfg.feed_xy_index, feed_sps_z=cfg.feed_z_travel,
            )

        # 5 – retract rod and raise
        self._g.rod_retract()
        self._g.move(
            x=start_x, y=start_y, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_travel,
        )

        self._indexed = True
        self._current_hole = cfg.hole_at_window_after_index

    def load_tube(self, hole: int) -> None:
        """
        Insert the tube currently held by the gripper into the given rotor hole.

        The rotor is advanced as needed to bring the target hole to the loading
        window before the insert move.

        Parameters
        ----------
        hole : int — 1 … 12

        Raises
        ------
        RuntimeError  — lid closed, rotor not indexed, or hole already occupied.
        ValueError    — hole out of range.
        """
        self._check_lid_open()
        self._require_indexed()
        self._validate_hole(hole)
        if self._occupied[hole - 1]:
            raise RuntimeError(f"Centrifuge hole {hole} is already occupied.")

        self._advance_to(hole)
        self._do_place()
        self._occupied[hole - 1] = True
        if self._tube_handler:
            self._tube_handler._holding = False

    def unload_tube(self, hole: int) -> None:
        """
        Pick the tube from the given rotor hole and leave it in the gripper.

        After this call the gripper holds the tube.  Call tube_handler.place_tube()
        (or similar) to put it somewhere.

        Parameters
        ----------
        hole : int — 1 … 12

        Raises
        ------
        RuntimeError  — lid closed, rotor not indexed, or hole is empty.
        ValueError    — hole out of range.
        """
        self._check_lid_open()
        self._require_indexed()
        self._validate_hole(hole)
        if not self._occupied[hole - 1]:
            raise RuntimeError(f"Centrifuge hole {hole} is empty.")

        self._advance_to(hole)
        self._do_pick()
        self._occupied[hole - 1] = False
        if self._tube_handler:
            self._tube_handler._holding = True

    def is_indexed(self) -> bool:
        """Return True if the rotor has been indexed since the last construction."""
        return self._indexed

    def current_hole(self) -> int:
        """Return the hole number currently at the loading window (only valid after indexing)."""
        return self._current_hole

    def holding_state(self) -> dict[int, bool]:
        """Return occupancy of all holes as {hole_number: is_occupied}."""
        return {i + 1: occupied for i, occupied in enumerate(self._occupied)}

    def mark_occupied(self, hole: int) -> None:
        """Manually mark a hole as occupied (e.g. loaded by hand at startup)."""
        self._validate_hole(hole)
        self._occupied[hole - 1] = True

    def mark_empty(self, hole: int) -> None:
        """Manually mark a hole as empty (e.g. tube removed by hand)."""
        self._validate_hole(hole)
        self._occupied[hole - 1] = False

    # ----------------------------------------------------------------- private

    def _advance_to(self, target_hole: int) -> None:
        """Advance the rotor until target_hole is at the loading window."""
        steps = (target_hole - self._current_hole) % self.HOLES
        if steps == 0:
            return

        cfg = self._cfg
        direction = -1 if cfg.invert_arc_direction else 1
        window_angle = math.degrees(
            math.atan2(cfg.window_y - cfg.centre_y, cfg.window_x - cfg.centre_x)
        )

        # Travel to first block position and lower once
        block_angle = window_angle + (self._current_hole - 1) * direction * self.HOLE_STEP_DEG
        bx, by = self._arc_xy(block_angle)
        cur = self._g.position()
        self._g.move(
            x=cur.x, y=cur.y, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )
        self._g.move(
            x=bx, y=by, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )
        self._g.move(
            x=bx, y=by, z1=cfg.safe_z1, z2=cfg.z2_rod_arc,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )

        self._g.rod_extend()

        for _ in range(steps):
            # Recompute block angle from updated _current_hole
            block_angle = window_angle + (self._current_hole - 1) * direction * self.HOLE_STEP_DEG
            end_x, end_y = self._arc_xy(block_angle + direction * self.HOLE_STEP_DEG)

            self._g.move(
                x=end_x, y=end_y, z1=cfg.safe_z1, z2=cfg.z2_rod_arc,
                feed_sps_xy=cfg.feed_xy_index, feed_sps_z=cfg.feed_z_travel,
            )
            # Update hole tracking — gripper is now at the new block position
            self._current_hole = (self._current_hole % self.HOLES) + 1

        # Retract and raise once after all advances are done
        self._g.rod_retract()
        self._g.move(
            x=end_x, y=end_y, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_travel,
        )

    def _do_place(self) -> None:
        """45° insert sequence at the loading window (+X/+Z2 direction)."""
        cfg = self._cfg
        d_app  = cfg.approach_mm / SQRT2
        d_away = cfg.extract_mm  / SQRT2

        xc, yc, z2c = cfg.window_x, cfg.window_y, cfg.window_z2

        # Pre-approach: -X / -Z2 from collar
        x_pre  = xc - d_app
        z2_pre = z2c - d_app

        # Away after release: +X / -Z2 from collar
        x_away  = xc + d_away
        z2_away = z2c - d_away

        # 1 – travel to pre-approach XY at safe Z2
        self._g.move(
            x=x_pre, y=yc, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )
        # 2 – lower to pre-approach Z2
        self._g.move(
            x=x_pre, y=yc, z1=cfg.safe_z1, z2=z2_pre,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )
        # 3 – insert: +X / +Z2 to collar
        self._g.move(
            x=xc, y=yc, z1=cfg.safe_z1, z2=z2c,
            feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_approach,
        )
        # 4 – open gripper
        self._g.grip(a=cfg.gripper_open_a)
        # 5 – away: +X / -Z2
        self._g.move(
            x=x_away, y=yc, z1=cfg.safe_z1, z2=z2_away,
            feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_approach,
        )
        # 6 – raise to safe Z2
        self._g.move(
            x=x_away, y=yc, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_travel,
        )

    def _do_pick(self) -> None:
        """45° extract sequence at the loading window (-X/+Z2 approach, -X/-Z2 extract)."""
        cfg = self._cfg
        d_app = cfg.approach_mm / SQRT2
        d_ext = cfg.extract_mm  / SQRT2

        xc, yc, z2c = cfg.window_x, cfg.window_y, cfg.window_z2

        # Pre-approach: +X / -Z2 from collar
        x_pre  = xc + d_app
        z2_pre = z2c - d_app

        # Post-extract: -X / -Z2 from collar
        x_post  = xc - d_ext
        z2_post = z2c - d_ext

        # 1 – open gripper
        self._g.grip(a=cfg.gripper_open_a)
        # 2 – travel to pre-approach XY at safe Z2
        self._g.move(
            x=x_pre, y=yc, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )
        # 3 – lower to pre-approach Z2
        self._g.move(
            x=x_pre, y=yc, z1=cfg.safe_z1, z2=z2_pre,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )
        # 4 – approach: -X / +Z2 to collar
        self._g.move(
            x=xc, y=yc, z1=cfg.safe_z1, z2=z2c,
            feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_approach,
        )
        # 5 – close gripper
        self._g.grip(a=cfg.gripper_closed_a)
        # 6 – extract: -X / -Z2
        self._g.move(
            x=x_post, y=yc, z1=cfg.safe_z1, z2=z2_post,
            feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_approach,
        )
        # 7 – raise to safe Z2
        self._g.move(
            x=x_post, y=yc, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_travel,
        )

    def _arc_xy(self, angle_deg: float) -> tuple[float, float]:
        """Return (X, Y) of the arc position at the given angle from centre."""
        r = math.radians(angle_deg)
        return (
            self._cfg.centre_x + self._cfg.arc_radius_mm * math.cos(r),
            self._cfg.centre_y + self._cfg.arc_radius_mm * math.sin(r),
        )

    def _check_lid_open(self) -> None:
        st = self._g.status()
        if not st.get("es_lid_open", 0):
            raise RuntimeError(
                "Centrifuge lid is not open — call g.centrifuge_open_lid() first."
            )

    def _require_indexed(self) -> None:
        if not self._indexed:
            raise RuntimeError(
                "Rotor not indexed — call index_rotor() first."
            )

    def _validate_hole(self, hole: int) -> None:
        if not (1 <= hole <= self.HOLES):
            raise ValueError(f"hole must be 1–{self.HOLES}, got {hole!r}")
