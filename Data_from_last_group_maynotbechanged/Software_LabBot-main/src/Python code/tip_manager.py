"""
tip_manager.py  --  Pipette tip pickup for the XY+Z gantry.

Geometry
--------
The two tip trays are mounted on a 45° inclined plane. Tips point
diagonally: to push the pipette nozzle into a tip you drive in the
+X and +Z1 directions simultaneously (X moves right, Z1 moves down).

Grid layout per tray
  - 12 positions along the Y axis    (y_idx  = 0 … 11)
  -  8 positions along the 45° axis  (depth  = 0 …  7)
    depth=0 is the outermost / closest-to-front-of-machine tip.

Tray numbering: tray 1 and tray 2 sit next to each other along Y.

Tip numbering (linear index 0 … 95)
    tip_number = y_idx * TIPS_45 + depth
    (tip 0 = front row, outermost  — recommended first pick)

Pickup sequence
    1. Raise Z1 to safe height           (pure Z1 move, no XY)
    2. Move XY to approach position       (Z1 stays at safe height, approach_clearance_mm back)
    3. Lower Z1 to approach depth         (X stays at approach position)
    4. Dive in at 45° (+X, +Z1)          (push nozzle into tip)
    5. Retract at 45° (-X, -Z1)          (pull tip out; retract_clearance_mm back — larger than approach)
    6. Raise Z1 back to safe height       (ready to travel)

Calibration
-----------
All positions in mm, matching the gantry coordinate frame.
Edit TipRackConfig defaults below, or pass values at construction time.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from gantry_controller import GantryController, Position


# ---------------------------------------------------------------------------
# Grid constants
# ---------------------------------------------------------------------------
TIPS_Y  = 12   # tips along Y axis per tray
TIPS_45 = 8    # tips along 45° axis (depth) per tray
TOTAL_TIPS = TIPS_Y * TIPS_45   # 96 per tray


# ---------------------------------------------------------------------------
# Buffer tip position — one per off-grid slot
# ---------------------------------------------------------------------------
@dataclass
class BufferTipPos:
    """
    Engaged position of one buffer-fluid tip slot (not on the regular 45° grid).
    Jog the pipette nozzle to the fully-inserted depth and record (X, Y, Z1).
    """
    x:  float = 0.0   # TODO: measure
    y:  float = 0.0   # TODO: measure
    z1: float = 0.0   # TODO: measure


# ---------------------------------------------------------------------------
# Configuration dataclass — fill in measured values during commissioning
# ---------------------------------------------------------------------------
@dataclass
class TipRackConfig:
    """
    All lengths in mm, all positions in the gantry's absolute coordinate frame.

    Calibration procedure (recommended order):
      1.  Home all axes.
      2.  Jog to the centre of tip [tray=1, y_idx=0, depth=0] with the
          pipette barely touching the tip opening. Record (X, Y, Z1).
          → tray1_x0, tray1_y0, tray1_z0
      3.  Move to [tray=1, y_idx=1, depth=0] (one step in +Y).
          Difference in Y → y_spacing.
      4.  Move to [tray=1, y_idx=0, depth=1] (one step deeper).
          Differences in X and Z1 → x_step, z_step  (should be equal for 45°).
      5.  Move to the first tip of tray 2.
          Difference from tray1_y0 → tray2_y_offset.
      6.  Set approach_clearance_mm large enough to clear the tray lip.
      7.  Set safe_z1_mm to a Z1 value that clears all structure during XY travel.
    """

    # Origin of tray 1 (tip at y_idx=0, depth=0, fully engaged)
    tray1_x0: float = 52.5     
    tray1_y0: float = 184.5     
    tray1_z0: float = 125.5     

    # Y offset to the origin of tray 2 (positive = tray 2 is further in +Y)
    tray2_y_offset: float = 158.0   # TODO: measure - this value is a guess based on the CAD model and may need adjustment

    # Spacing between adjacent tips along Y axis
    y_spacing: float = 10.0    

    # Increment per depth step along the 45° axis
    # For a true 45°: x_step == z_step == (centre-to-centre pitch) / sqrt(2)
    x_step: float = 7.14       
    z_step: float = -6.86

    # Diagonal back-off distances along the 45° axis.
    # approach_clearance_mm: how far back to start the dive-in (smaller = faster approach).
    # retract_clearance_mm:  how far back to pull after grabbing the tip (must clear tray housing).
    approach_clearance_mm: float = 25.0   # mm
    retract_clearance_mm:  float = 73.0   # mm

    # Z1 height used when travelling between positions (fully retracted or
    # a known-safe height above all obstacles).
    safe_z1_mm: float = 0.0   # mm — typically 0 (homed) or a small positive value

    # Feed rates (steps/sec) — travel speeds for transit moves, approach speeds
    # for the slow dive-in and retract moves that engage/disengage the tip.
    feed_xy_travel:   float = 8000.0
    feed_z_travel:    float = 8000.0
    feed_xy_approach: float = 4000.0
    feed_z_approach:  float = 4000.0

    # Off-grid buffer tip slots: [tray1-slot1, tray1-slot2, tray2-slot1, tray2-slot2]
    # Access via pickup_buffer(tray=1, slot=1) etc.
    # Calibration: jog to each slot's engaged depth and record (X, Y, Z1).
    buffer_tips: list = field(default_factory=lambda: [
        BufferTipPos(x=73.92, y=162.0, z1=103.92),  # tray 1, slot 1
        BufferTipPos(x=81.56, y=162.0, z1=97.56),  # tray 1, slot 2
        BufferTipPos(x=73.92, y=4.0, z1=104.92),  # tray 2, slot 1
        BufferTipPos(x=81.56, y=4.0, z1=97.56),  # tray 2, slot 2
    ])


# ---------------------------------------------------------------------------
# Ejector configuration
# ---------------------------------------------------------------------------
@dataclass
class EjectorConfig:
    """
    Calibration parameters for the V-slot tip ejector plate.

    The ejector is a fixed metal plate with a V-shaped slot. To strip a tip:
      - Dive phase:  move -X and +Z1 (left and down) into the slot at 45°
      - Strip phase: move -X and -Z1 (left and up) to pull the nozzle free

    Reference point: (slot_x, slot_y, slot_z1) is the engagement point —
    the deepest position the pipette reaches at the end of the dive.

    Calibration: jog the pipette (with a tip attached) until the tip collar
    sits firmly in the bottom of the V-slot. Record that (X, Y, Z1).
    """

    slot_x:  float = 92.0   # TODO: measure — X of engagement point
    slot_y:  float = 335.5   # TODO: measure — Y of slot (fixed)
    slot_z1: float = 96.0   # TODO: measure — Z1 at deepest point of dive

    # Diagonal travel distance for each phase (at 45°, X == Z1 increment == dist/√2)
    dive_dist_mm:  float = 35.0   # mm — dive into slot
    strip_dist_mm: float = 20.0   # mm — retract after engaging slot

    # Z1 height for XY travel before and after ejection
    safe_z1_mm: float = 0.0   # mm

    # Feed rates (steps/sec)
    feed_xy_travel:   float = 8000.0
    feed_z_travel:    float = 8000.0
    feed_xy_approach: float = 4000.0
    feed_z_approach:  float = 4000.0


# ---------------------------------------------------------------------------
# Buffer fluid container configuration
# ---------------------------------------------------------------------------
@dataclass
class BufferFluidConfig:
    """
    Calibration parameters for the fixed buffer fluid container.

    The container is entered at 45° (+X/+Z1) and exited at 45° (-X/-Z1),
    the same geometry as tip pickup.

    Calibration: jog the pipette nozzle to the centre of the container
    opening (the fully-engaged depth) and record (X, Y, Z1).
    """

    x:  float = 576.0   # engaged X position of container opening  TODO: measure
    y:  float = 228.0   # engaged Y position                       TODO: measure
    z1: float = 129.0   # engaged Z1 position                      TODO: measure

    approach_clearance_mm: float = 80.0   # diagonal back-off before dive
    safe_z1_mm: float = 0.0              # Z1 for XY transit

    # Feed rates (steps/sec)
    feed_xy_travel:   float = 8000.0
    feed_z_travel:    float = 8000.0
    feed_xy_approach: float = 6000.0
    feed_z_approach:  float = 6000.0
    feed_pip:         float = 8000.0  # steps/sec for PIP plunger moves


# ---------------------------------------------------------------------------
# TipManager
# ---------------------------------------------------------------------------
class TipManager:
    """
    Tracks and dispenses pipette tips from two 45°-inclined tip trays.

    Example
    -------
        cfg = TipRackConfig(
            tray1_x0=120.0, tray1_y0=30.0, tray1_z0=45.0,
            tray2_y_offset=115.0,
            y_spacing=9.0, x_step=9.0, z_step=9.0,
            approach_clearance_mm=30.0, safe_z1_mm=5.0,
        )
        ejector = EjectorConfig(slot_x=50.0, slot_y=20.0, slot_z1=35.0)
        tips = TipManager(gantry, cfg, ejector)
        tips.pickup(tip=0, tray=1)    # pick up tip 0 from tray 1
        # ... use tip ...
        tips.eject()                  # strip tip in the V-slot ejector
    """

    def __init__(
        self,
        gantry: GantryController,
        config: TipRackConfig,
        ejector: Optional[EjectorConfig] = None,
    ) -> None:
        self._g = gantry
        self._cfg = config
        self._ejector = ejector
        self._has_tip: bool = False

        # Availability grid: [tray_idx 0/1][y_idx 0-11][depth 0-7]
        self._available: list[list[list[bool]]] = [
            [[True] * TIPS_45 for _ in range(TIPS_Y)]
            for _ in range(2)
        ]
        # Buffer tip slots: [t1s1, t1s2, t2s1, t2s2]
        self._buffer_available: list[bool] = [True, True, True, True]

    # ------------------------------------------------------------------ public

    def pickup(self, tip: int, tray: int) -> None:
        """
        Pick up a tip by linear index.

        Parameters
        ----------
        tip : int
            Linear tip index 0 … 95.
            Converts to:  y_idx = tip // 8,  depth = tip % 8
        tray : int
            Tray number, 1 or 2.

        Raises
        ------
        RuntimeError  — a tip is already attached, or the slot is empty.
        ValueError    — out-of-range arguments.
        """
        self._validate_pickup(tip, tray)
        y_idx, depth = divmod(tip, TIPS_45)
        self._do_pickup(tray - 1, y_idx, depth)

    def pickup_rc(self, y_idx: int, depth: int, tray: int) -> None:
        """
        Pick up a tip by explicit row / depth indices.

        Parameters
        ----------
        y_idx : int   — 0 … 11 (Y axis, 0 = front row)
        depth : int   — 0 … 7  (45° axis, 0 = outermost)
        tray  : int   — 1 or 2
        """
        tip = y_idx * TIPS_45 + depth
        self._validate_pickup(tip, tray)
        self._do_pickup(tray - 1, y_idx, depth)

    def pickup_buffer(self, tray: int, slot: int) -> None:
        """
        Pick up a buffer-fluid tip from an off-grid fixed slot.

        Parameters
        ----------
        tray : int  — 1 or 2
        slot : int  — 1 or 2  (two slots per tray)

        Buffer tips are reusable within a run: pick up once, dispense to all
        tubes, then eject with the normal eject() method when finished.

        Raises
        ------
        RuntimeError  — a tip is already attached, or the slot has been used.
        ValueError    — tray or slot out of range.
        """
        if self._has_tip:
            raise RuntimeError(
                "A tip is already attached — call eject() before picking up another."
            )
        if tray not in (1, 2) or slot not in (1, 2):
            raise ValueError("tray and slot must each be 1 or 2")
        idx = (tray - 1) * 2 + (slot - 1)
        if not self._buffer_available[idx]:
            raise RuntimeError(
                f"Buffer tip tray={tray} slot={slot} has already been used."
            )
        pos = self._cfg.buffer_tips[idx]
        self._do_pickup_motion(pos.x, pos.y, pos.z1)
        self._buffer_available[idx] = False
        self._has_tip = True

    def eject(self) -> None:
        """
        Strip the current tip using the V-slot ejector plate.

        Motion sequence (all moves at 45°, X == Z1 increments):
          1. Raise Z1 to safe height
          2. Move XY to approach position (right of and above slot)
          3. Lower Z1 to approach depth
          4. Dive -X / +Z1 into the V-slot (tip collar engages slot edges)
          5. Strip -X / -Z1 (slot holds tip, nozzle pulls free)
          6. Raise Z1 to safe height

        Raises
        ------
        RuntimeError  — no tip attached, or no EjectorConfig provided.
        """
        if not self._has_tip:
            raise RuntimeError("No tip is attached — nothing to eject.")
        if self._ejector is None:
            raise RuntimeError(
                "No EjectorConfig provided — pass ejector= to TipManager()."
            )
        self._do_eject()

    def mark_ejected(self) -> None:
        """
        Manually clear the has-tip flag.
        Called automatically by eject(); use this only when a tip was removed
        by other means (e.g. physically pulled off during testing).
        """
        self._has_tip = False

    def has_tip(self) -> bool:
        """Return True if the pipette currently holds a tip."""
        return self._has_tip

    def remaining(self, tray: int) -> int:
        """Return number of unused tips remaining on a given tray (1 or 2)."""
        ti = tray - 1
        return sum(
            self._available[ti][y][d]
            for y in range(TIPS_Y)
            for d in range(TIPS_45)
        )

    def next_available(self, tray: int) -> Optional[int]:
        """
        Return the linear index of the next available tip on `tray`,
        or None if the tray is empty.
        Picks front-to-back (y_idx=0 first), outermost depth first.
        """
        ti = tray - 1
        for y in range(TIPS_Y):
            for d in range(TIPS_45):
                if self._available[ti][y][d]:
                    return y * TIPS_45 + d
        return None

    def status(self) -> dict:
        """Return a summary dict suitable for printing or GUI display."""
        return {
            "has_tip": self._has_tip,
            "tray1_remaining": self.remaining(1),
            "tray2_remaining": self.remaining(2),
            "buffer_available": {
                f"t{t}s{s}": self._buffer_available[(t - 1) * 2 + (s - 1)]
                for t in (1, 2) for s in (1, 2)
            },
        }

    # ----------------------------------------------------------------- private

    def _validate_pickup(self, tip: int, tray: int) -> None:
        if self._has_tip:
            raise RuntimeError(
                "A tip is already attached — call eject() before picking up a new one."
            )
        if tray not in (1, 2):
            raise ValueError(f"tray must be 1 or 2, got {tray!r}")
        if not (0 <= tip < TOTAL_TIPS):
            raise ValueError(f"tip must be 0 … {TOTAL_TIPS - 1}, got {tip!r}")
        y_idx, depth = divmod(tip, TIPS_45)
        if not self._available[tray - 1][y_idx][depth]:
            raise RuntimeError(
                f"Tip {tip} (y={y_idx}, depth={depth}) on tray {tray} is already used."
            )

    def _do_pickup_motion(self, tip_x: float, tip_y: float, tip_z1: float) -> None:
        """Execute the 6-move 45° pickup sequence for a tip at (tip_x, tip_y, tip_z1)."""
        cfg = self._cfg

        length = math.hypot(cfg.x_step, cfg.z_step)
        ux = cfg.x_step / length
        uz = cfg.z_step / length

        sq2 = math.sqrt(2)
        approach_x  = tip_x  - cfg.approach_clearance_mm / sq2
        approach_z1 = tip_z1 - cfg.approach_clearance_mm / sq2
        retract_x   = tip_x  - cfg.retract_clearance_mm  / sq2
        retract_z1  = tip_z1 - cfg.retract_clearance_mm  / sq2

        cur = self._g.position()
        self._g.move(x=cur.x,      y=cur.y,   z1=cfg.safe_z1_mm, z2=cur.z2, feed_sps_z=cfg.feed_z_travel)
        self._g.move(x=approach_x, y=tip_y,   z1=cfg.safe_z1_mm, z2=cur.z2, feed_sps_xy=cfg.feed_xy_travel)
        self._g.move(x=approach_x, y=tip_y,   z1=approach_z1,    z2=cur.z2, feed_sps_z=cfg.feed_z_travel)
        self._g.move(x=tip_x,      y=tip_y,   z1=tip_z1,         z2=cur.z2, feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_approach)
        self._g.move(x=retract_x,  y=tip_y,   z1=retract_z1,     z2=cur.z2, feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_approach)
        self._g.move(x=retract_x,  y=tip_y,   z1=cfg.safe_z1_mm, z2=cur.z2, feed_sps_z=cfg.feed_z_travel)

    def _do_pickup(self, tray_idx: int, y_idx: int, depth: int) -> None:
        tip_x, tip_y, tip_z1 = self._tip_coords(tray_idx, y_idx, depth)
        self._do_pickup_motion(tip_x, tip_y, tip_z1)
        self._available[tray_idx][y_idx][depth] = False
        self._has_tip = True

    def _do_eject(self) -> None:
        cfg = self._ejector  # type: EjectorConfig  (validated not None by caller)

        # 45° means X increment == Z1 increment == diagonal_dist / sqrt(2)
        d = cfg.dive_dist_mm  / math.sqrt(2)   # per-axis increment for dive
        s = cfg.strip_dist_mm / math.sqrt(2)   # per-axis increment for strip

        # Approach: back along the +X / -Z1 direction from the engagement point
        approach_x  = cfg.slot_x + d
        approach_z1 = cfg.slot_z1 - d

        # Strip exit: forward along the -X / -Z1 direction from engagement point
        strip_x  = cfg.slot_x - s
        strip_z1 = cfg.slot_z1 - s

        cur = self._g.position()

        # 1. Raise Z1 to safe height
        self._g.move(x=cur.x, y=cur.y, z1=cfg.safe_z1_mm, z2=cur.z2, feed_sps_z=cfg.feed_z_travel)

        # 2. Move XY to approach position (Z1 stays at safe height)
        self._g.move(x=approach_x, y=cfg.slot_y, z1=cfg.safe_z1_mm, z2=cur.z2, feed_sps_xy=cfg.feed_xy_travel)

        # 3. Lower Z1 to approach depth (X stays at approach_x)
        self._g.move(x=approach_x, y=cfg.slot_y, z1=approach_z1, z2=cur.z2, feed_sps_z=cfg.feed_z_travel)

        # 4. Dive -X / +Z1 into the V-slot
        self._g.move(x=cfg.slot_x, y=cfg.slot_y, z1=cfg.slot_z1, z2=cur.z2, feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_approach)

        # 5. Strip -X / -Z1 — slot grips tip collar, nozzle pulls free
        self._g.move(x=strip_x, y=cfg.slot_y, z1=strip_z1, z2=cur.z2, feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_approach)

        # 6. Raise Z1 to safe height
        self._g.move(x=strip_x, y=cfg.slot_y, z1=cfg.safe_z1_mm, z2=cur.z2, feed_sps_z=cfg.feed_z_travel)

        self.mark_ejected()

    def _tip_coords(self, tray_idx: int, y_idx: int, depth: int) -> tuple[float, float, float]:
        """Return (x, y, z1) of the tip slot centre in the engaged position."""
        cfg = self._cfg
        if tray_idx == 0:
            x0, y0, z0 = cfg.tray1_x0, cfg.tray1_y0, cfg.tray1_z0
        else:
            x0 = cfg.tray1_x0
            y0 = cfg.tray1_y0 + cfg.tray2_y_offset
            z0 = cfg.tray1_z0

        x  = x0 + depth * cfg.x_step
        y  = y0 + y_idx * cfg.y_spacing
        z1 = z0 + depth * cfg.z_step
        return x, y, z1


# ---------------------------------------------------------------------------
# BufferFluidHandler
# ---------------------------------------------------------------------------
class BufferFluidHandler:
    """
    Aspirates buffer fluid from a single fixed container using the pipette (Z1).

    The container is entered at 45° (+X/+Z1) and exited at 45° (-X/-Z1).

    Example
    -------
        cfg = BufferFluidConfig(x=150.0, y=20.0, z1=60.0,
                                approach_clearance_mm=25.0, safe_z1_mm=0.0)
        buf = BufferFluidHandler(gantry, cfg)
        buf.aspirate(plunger_mm=10.0)   # draw up 10 mm worth of fluid
    """

    def __init__(self, gantry: "GantryController", config: BufferFluidConfig) -> None:
        self._g = gantry
        self._cfg = config
        self._in_container: bool = False
        self._exit_x: float = 0.0
        self._exit_z1: float = 0.0

    # ------------------------------------------------------------------ public

    def enter(self) -> None:
        """
        Move the pipette into the buffer fluid container along the 45° axis.
        Call exit_container() when done aspirating.

        Raises
        ------
        RuntimeError  — pipette is already inside the container.
        """
        if self._in_container:
            raise RuntimeError(
                "Pipette is already inside the buffer container — call exit_container() first."
            )
        cfg = self._cfg
        c = cfg.approach_clearance_mm / math.sqrt(2)
        approach_x  = cfg.x  - c
        approach_z1 = cfg.z1 - c

        cur = self._g.position()
        # 1 – raise Z1 to safe height
        self._g.move(x=cur.x,      y=cur.y,   z1=cfg.safe_z1_mm, z2=cur.z2, feed_sps_z=cfg.feed_z_travel)
        # 2 – travel XY to approach position
        self._g.move(x=approach_x, y=cfg.y,   z1=cfg.safe_z1_mm, z2=cur.z2, feed_sps_xy=cfg.feed_xy_travel)
        # 3 – lower Z1 to approach depth
        self._g.move(x=approach_x, y=cfg.y,   z1=approach_z1,    z2=cur.z2, feed_sps_z=cfg.feed_z_travel)
        # 4 – 45° dive to engagement point (+X/+Z1)
        self._g.move(x=cfg.x,      y=cfg.y,   z1=cfg.z1,         z2=cur.z2, feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_approach)

        self._exit_x  = approach_x
        self._exit_z1 = approach_z1
        self._in_container = True

    def exit_container(self) -> None:
        """
        Retract the pipette from the container along the 45° axis (-X/-Z1),
        then raise to safe Z1 height.

        Raises
        ------
        RuntimeError  — pipette is not currently inside the container.
        """
        if not self._in_container:
            raise RuntimeError("Pipette is not inside the container — nothing to exit.")
        cfg = self._cfg
        cur = self._g.position()
        # 1 – retract along 45° to approach position
        self._g.move(x=self._exit_x, y=cfg.y, z1=self._exit_z1,    z2=cur.z2, feed_sps_xy=cfg.feed_xy_approach, feed_sps_z=cfg.feed_z_approach)
        # 2 – raise to safe Z1
        self._g.move(x=self._exit_x, y=cfg.y, z1=cfg.safe_z1_mm,   z2=cur.z2, feed_sps_z=cfg.feed_z_travel)
        self._in_container = False

    def aspirate(self, plunger_mm: float) -> None:
        """
        Full one-call aspirate sequence: enter container → pull plunger → exit.

        Parameters
        ----------
        plunger_mm : float
            mm of plunger travel to draw up (added to the current PIP position).
        """
        cur_pip = self._g.position().pip
        self._g.pipette(cur_pip+2, feed_sps=self._cfg.feed_pip)    #slight pre pull to draw air before liqiud, which helps push out any small droplets clinging to the tip
        self.enter()
        cur_pip = self._g.position().pip
        self._g.pipette(cur_pip + plunger_mm, feed_sps=self._cfg.feed_pip)
        self.exit_container()
        cur_pip = self._g.position().pip
        self._g.pipette(cur_pip+2, feed_sps=self._cfg.feed_pip)    # slight post pull to avoid any droplets clinging to the tip

    def in_container(self) -> bool:
        """Return True if the pipette is currently inside the buffer container."""
        return self._in_container
