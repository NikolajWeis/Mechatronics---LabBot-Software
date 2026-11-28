"""
tube_handler.py  --  High-level tube-picking logic for the Eppendorf tray gantry.

Each tray holds 96 tubes in a 12 (X) × 8 (Y) grid.  Tubes sit at 45° in the
XZ2-plane.  The gripper (Z2 axis) approaches from the +X/-Z2 side.

Pick geometry:
    pre-approach (+X, -Z2 from collar)  →  slide -X/+Z2  →  collar  →  grip
    →  extract -X/-Z2  →  raise Z2

Place geometry (exact reverse):
    pre-approach (-X, -Z2 from collar)  →  insert +X/+Z2  →  collar  →  release
    →  move away +X/-Z2  →  raise Z2

Usage:
    from gantry_controller import GantryController
    from tube_handler import TubeHandler

    with GantryController() as g:
        g.enable(True)
        g.home()
        handler = TubeHandler(g)
        handler.pick_tube(tray=1, tube_nr=1)       # main use case (tube 1–96)
        handler.place_tube(tray=2, tube_nr=1)
        # debug/testing — specify position explicitly:
        handler.pick_tube(tray=1, row=1, col=1)
        handler.place_tube(tray=2, row=1, col=1)

All physical constants are marked ← TUNE ME and must be calibrated against the
real machine before use.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gantry_controller import GantryController

SQRT2 = math.sqrt(2)

# ── Tray geometry ──────────────────────────────────────────────────────────────
# Origin = collar centre of tube (row=1, col=1) in gantry coordinates (mm).
# Measure with the gripper positioned at the collar of the first tube in each tray.
TRAY_ORIGINS: list[tuple[float, float, float]] = [
    (349.5, 234.5, 110),   # Tray 1               ← TUNE ME
    (349.5, 118.5, 110),   # Tray 2               ← TUNE ME
    (349.5,   3.5, 110),   # Tray 3               ← TUNE ME
]

TUBE_PITCH_X = -27.5   # mm between tube centres in X (column direction)  ← TUNE ME
TUBE_PITCH_Y = 14.36   # mm between tube centres in Y (row direction)      ← TUNE ME

# ── 45-degree approach geometry ────────────────────────────────────────────────
# Pick:  pre-approach at (+X, -Z2) from collar → slide -X/+Z2 → grip → extract -X/-Z2
# Place: pre-approach at (-X, -Z2) from collar → insert +X/+Z2 → release → away +X/-Z2
#
# APPROACH_MM: diagonal distance from pre-approach to collar  ← TUNE ME
# EXTRACT_MM : diagonal distance from collar to clear of rack ← TUNE ME
#
# Each diagonal move splits equally: Δx = Δz2 = dist / √2
APPROACH_MM = 20.0
EXTRACT_MM  = 30.0

# ── Safe travel heights ────────────────────────────────────────────────────────
Z2_SAFE_TRAVEL = 30.0   # Z2 position during XY transit (clear of all trays)  ← TUNE ME
Z1_SAFE_TRAVEL = 0.0   # Z1 (pipette carriage) stays here throughout          ← TUNE ME

# ── Gripper servo angles ───────────────────────────────────────────────────────
GRIPPER_OPEN_A   = 60.0   # servo A when jaws open    ← TUNE ME
GRIPPER_OPEN_B   =  90.0   # servo B when jaws open    ← TUNE ME
GRIPPER_CLOSED_A = 66.0   # servo A when gripping     ← TUNE ME
GRIPPER_CLOSED_B = 90.0   # servo B when gripping     ← TUNE ME

# ── Motion feed rates (steps/sec) ─────────────────────────────────────────────
# Conversion reminder: sps = mm/s × steps_per_mm  (X: ×80, Z2: ×400)
FEED_XY_TRAVEL   = 8000.0   # fast XY transit between tubes
FEED_Z_TRAVEL    = 8000.0   # fast Z2 lift to safe height
FEED_XY_APPROACH = 4000.0   # slow XY during diagonal approach / extract
FEED_Z_APPROACH  = 4000.0   # slow Z2 during diagonal approach / extract


class TubeHandler:
    """
    High-level tube-picking and placing sequences for the 3-tray Eppendorf gantry.

    Tracks gripper state and slot occupancy to prevent double-picks and
    placing into occupied slots.  All trays start fully occupied.
    """

    TRAYS = 3
    ROWS  = 8
    COLS  = 12

    def __init__(self, gantry: "GantryController") -> None:
        self.g = gantry
        self._holding: bool = False
        # Occupancy grid [tray_idx][row_idx][col_idx] — True = tube present
        self._occupied: list = [
            [[True] * self.COLS for _ in range(self.ROWS)]
            for _ in range(self.TRAYS)
        ]

    # ------------------------------------------------------------------ public

    def pick_tube(
        self,
        tray: int,
        tube_nr: int | None = None,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> None:
        """
        Pick the tube at the given position and hold it with the gripper.

        Primary usage:
            pick_tube(tray, tube_nr)   tube_nr 1–96, numbered left-to-right
                                       then top-to-bottom (col changes fastest)

        Debug/testing:
            pick_tube(tray, row=r, col=c)

        tray: 1–3
        Raises RuntimeError if already holding a tube or the slot is empty.
        """
        row, col = self._resolve_row_col(tube_nr, row, col)
        self._validate(tray, row, col)
        if self._holding:
            raise RuntimeError("Already holding a tube — place it before picking another.")
        if not self._occupied[tray - 1][row - 1][col - 1]:
            raise RuntimeError(f"Slot tray={tray} row={row} col={col} is empty.")

        xc, yc, z2c = self._collar_pos(tray, row, col)
        d_app = APPROACH_MM / SQRT2
        d_ext = EXTRACT_MM  / SQRT2

        # Pre-approach: +X / -Z2 from collar
        x_pre  = xc  + d_app
        z2_pre = z2c - d_app

        # Post-extract: -X / -Z2 from collar
        x_post  = xc  - d_ext
        z2_post = z2c - d_ext

        # 1 – open gripper
        self.g.grip(a=GRIPPER_OPEN_A, b=GRIPPER_OPEN_B)

        # 2 – raise Z2 to safe height at current XY, then travel XY
        cur = self.g.position()
        self.g.move(
            x=cur.x, y=cur.y, z1=Z1_SAFE_TRAVEL, z2=Z2_SAFE_TRAVEL,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )
        self.g.move(
            x=x_pre, y=yc, z1=Z1_SAFE_TRAVEL, z2=Z2_SAFE_TRAVEL,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        # 3 – lower to pre-approach Z2
        self.g.move(
            x=x_pre, y=yc, z1=Z1_SAFE_TRAVEL, z2=z2_pre,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        # 4 – slide to collar: -X / +Z2
        self.g.move(
            x=xc, y=yc, z1=Z1_SAFE_TRAVEL, z2=z2c,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_APPROACH,
        )

        # 5 – close gripper
        self.g.grip(a=GRIPPER_CLOSED_A, b=GRIPPER_CLOSED_B)

        # 6 – extract: -X / -Z2
        self.g.move(
            x=x_post, y=yc, z1=Z1_SAFE_TRAVEL, z2=z2_post,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_APPROACH,
        )

        # 7 – raise to safe Z2 for transit
        self.g.move(
            x=x_post, y=yc, z1=Z1_SAFE_TRAVEL, z2=Z2_SAFE_TRAVEL,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_TRAVEL,
        )

        self._holding = True
        self._occupied[tray - 1][row - 1][col - 1] = False

    def place_tube(
        self,
        tray: int,
        tube_nr: int | None = None,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> None:
        """
        Insert the held tube into the given slot and release the gripper.

        Primary usage:
            place_tube(tray, tube_nr)   tube_nr 1–96

        Debug/testing:
            place_tube(tray, row=r, col=c)

        Raises RuntimeError if not holding a tube or the slot is already occupied.
        """
        row, col = self._resolve_row_col(tube_nr, row, col)
        self._validate(tray, row, col)
        if not self._holding:
            raise RuntimeError("Not holding a tube — pick one before placing.")
        if self._occupied[tray - 1][row - 1][col - 1]:
            raise RuntimeError(f"Slot tray={tray} row={row} col={col} is already occupied.")

        xc, yc, z2c = self._collar_pos(tray, row, col)
        d_app  = APPROACH_MM / SQRT2
        d_away = EXTRACT_MM  / SQRT2

        # Pre-approach for insert: -X / -Z2 from collar
        x_pre  = xc  - d_app
        z2_pre = z2c - d_app

        # Away position after release: +X / -Z2 from collar
        x_away  = xc  + d_away
        z2_away = z2c - d_away

        # 1 – raise Z2 to safe height at current XY, then travel XY
        cur = self.g.position()
        self.g.move(
            x=cur.x, y=cur.y, z1=Z1_SAFE_TRAVEL, z2=Z2_SAFE_TRAVEL,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )
        self.g.move(
            x=x_pre, y=yc, z1=Z1_SAFE_TRAVEL, z2=Z2_SAFE_TRAVEL,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        # 2 – lower to pre-approach Z2
        self.g.move(
            x=x_pre, y=yc, z1=Z1_SAFE_TRAVEL, z2=z2_pre,
            feed_sps_xy=FEED_XY_TRAVEL, feed_sps_z=FEED_Z_TRAVEL,
        )

        # 3 – insert tube into hole: +X / +Z2
        self.g.move(
            x=xc, y=yc, z1=Z1_SAFE_TRAVEL, z2=z2c,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_APPROACH,
        )

        # 4 – open gripper
        self.g.grip(a=GRIPPER_OPEN_A, b=GRIPPER_OPEN_B)

        # 5 – move gripper away from tube: +X / -Z2
        self.g.move(
            x=x_away, y=yc, z1=Z1_SAFE_TRAVEL, z2=z2_away,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_APPROACH,
        )

        # 6 – raise to safe Z2 for transit
        self.g.move(
            x=x_away, y=yc, z1=Z1_SAFE_TRAVEL, z2=Z2_SAFE_TRAVEL,
            feed_sps_xy=FEED_XY_APPROACH, feed_sps_z=FEED_Z_TRAVEL,
        )

        self._holding = False
        self._occupied[tray - 1][row - 1][col - 1] = True

    def holding(self) -> bool:
        """Return True if the gripper is currently holding a tube."""
        return self._holding

    def is_occupied(
        self,
        tray: int,
        tube_nr: int | None = None,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> bool:
        """Return True if a tube is present in the given slot."""
        row, col = self._resolve_row_col(tube_nr, row, col)
        self._validate(tray, row, col)
        return self._occupied[tray - 1][row - 1][col - 1]

    def mark_empty(
        self,
        tray: int,
        tube_nr: int | None = None,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> None:
        """Manually mark a slot as empty (e.g. if a tube was removed by hand)."""
        row, col = self._resolve_row_col(tube_nr, row, col)
        self._validate(tray, row, col)
        self._occupied[tray - 1][row - 1][col - 1] = False

    def mark_occupied(
        self,
        tray: int,
        tube_nr: int | None = None,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> None:
        """Manually mark a slot as occupied (e.g. after manually placing a tube)."""
        row, col = self._resolve_row_col(tube_nr, row, col)
        self._validate(tray, row, col)
        self._occupied[tray - 1][row - 1][col - 1] = True

    # ----------------------------------------------------------------- helpers

    @staticmethod
    def tube_nr_to_row_col(tube_nr: int) -> tuple[int, int]:
        """Convert a tube number (1–96) to (row, col). Columns change fastest."""
        if not (1 <= tube_nr <= 96):
            raise ValueError(f"tube_nr must be 1–96, got {tube_nr}")
        row = (tube_nr - 1) // 12 + 1
        col = (tube_nr - 1) % 12 + 1
        return row, col

    def _resolve_row_col(
        self,
        tube_nr: int | None,
        row: int | None,
        col: int | None,
    ) -> tuple[int, int]:
        if tube_nr is not None and (row is not None or col is not None):
            raise ValueError("Specify either tube_nr or row/col, not both.")
        if tube_nr is not None:
            return self.tube_nr_to_row_col(tube_nr)
        if row is not None and col is not None:
            return row, col
        raise ValueError("Specify tube_nr, or both row= and col=.")

    def _collar_pos(self, tray: int, row: int, col: int) -> tuple[float, float, float]:
        """Return (x, y, z2) of the tube collar in gantry coordinates."""
        ox, oy, oz2 = TRAY_ORIGINS[tray - 1]
        x  = ox + (col - 1) * TUBE_PITCH_X
        y  = oy + (row - 1) * TUBE_PITCH_Y
        return x, y, oz2

    def _validate(self, tray: int, row: int, col: int) -> None:
        if not (1 <= tray <= self.TRAYS):
            raise ValueError(f"tray must be 1–{self.TRAYS}, got {tray}")
        if not (1 <= row <= self.ROWS):
            raise ValueError(f"row must be 1–{self.ROWS}, got {row}")
        if not (1 <= col <= self.COLS):
            raise ValueError(f"col must be 1–{self.COLS}, got {col}")


# ─────────────────────────────────────────────────────────────────────────────
# Pipette-into-tube handler (Z1 axis)
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class PipetteRackConfig:
    """
    Calibration parameters for pipette (Z1) access to the three Eppendorf racks.

    The pipette approaches each tube opening along the +X/+Z1 diagonal at 45°,
    the same incline as the tip trays.

    Calibration procedure:
      1. Home all axes.
      2. For each tray, jog the pipette nozzle to the centre of the tube
         opening at row=1, col=1.  Record (X, Y, Z1) → tray_origins entry.
      3. Move to col=2 row=1; X difference → col_pitch.
      4. Move to col=1 row=2; Y difference → row_pitch.
      5. Set approach_clearance_mm large enough to clear the rack lip.
      6. Set safe_z1_mm to a height that clears all structure during XY travel.
    """
    tray_origins: list = field(default_factory=lambda: [
        (470.5, 236.0, 77.5),# tray 1 — (x, y, z1) of tube opening row=1, col=1 
        (470.5, 120.0, 77.5),# tray 2   
        (470.5, 5.0, 77.5),  # tray 3                          
    ])
    col_pitch: float = -27.5               # mm between columns in X 
    row_pitch: float = 14.36               # mm between rows in Y
    approach_clearance_mm: float = 20.0  # diagonal back-off from tube opening
    safe_z1_mm: float = 0.0             # Z1 height during XY transit
    feed_pip: float = 8000.0            # steps/sec for PIP plunger moves


class PipetteHandler:
    """
    Moves the pipette (Z1 axis) into and out of Eppendorf tubes for
    aspirating supernatant or dispensing buffer fluid.

    Two usage styles
    ----------------
    Low-level (multi-step):
        handler.enter(tray=1, col=3, row=2, depth_mm=12.5)
        # ... optional intermediate steps ...
        handler.exit_tube()

    High-level (single call):
        handler.aspirate(tray=1, col=3, row=2, depth_mm=12.5, plunger_mm=50.0)
        handler.dispense(tray=2, col=1, row=4, depth_mm=8.0,  plunger_mm=50.0)

    The `depth_mm` parameter is mm below the tube opening along the tube axis
    (camera vision provides this value; pass 0 to stop at the tube opening).
    `plunger_mm` is the absolute PIP displacement in mm (aspirate adds,
    dispense subtracts from the current plunger position).
    """

    TRAYS = 3
    ROWS  = 8
    COLS  = 12

    def __init__(
        self,
        gantry: "GantryController",
        config: PipetteRackConfig,
    ) -> None:
        self._g = gantry
        self._cfg = config
        self._in_tube: bool = False
        self._exit_x: float = 0.0
        self._exit_z1: float = 0.0
        self._exit_y: float = 0.0

    # ------------------------------------------------------------------ public

    def enter(
        self,
        tray: int,
        tube_nr: int | None = None,
        depth_mm: float = 0.0,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> None:
        """
        Move the pipette to `depth_mm` below the tube opening along the 45° axis.
        Call exit_tube() when done.

        Primary usage:
            enter(tray, tube_nr, depth_mm)

        Debug/testing:
            enter(tray, depth_mm=d, row=r, col=c)

        Raises
        ------
        RuntimeError  — pipette is already inside a tube.
        ValueError    — out-of-range position, or depth_mm negative.
        """
        if self._in_tube:
            raise RuntimeError(
                "Pipette is already inside a tube — call exit_tube() first."
            )
        if depth_mm < 0.0:
            raise ValueError(f"depth_mm must be ≥ 0, got {depth_mm!r}")
        row, col = self._resolve_row_col(tube_nr, row, col)
        self._validate(tray, col, row)

        ox, oy, oz1 = self._tube_opening(tray, col, row)
        cfg = self._cfg
        c = cfg.approach_clearance_mm / math.sqrt(2)
        d = depth_mm / math.sqrt(2)

        approach_x  = ox - c
        approach_z1 = oz1 - c
        target_x    = ox + d
        target_z1   = oz1 + d

        cur = self._g.position()
        self._g.move(x=cur.x,      y=cur.y, z1=cfg.safe_z1_mm, z2=cur.z2)
        self._g.move(x=approach_x, y=oy,    z1=cfg.safe_z1_mm, z2=cur.z2)
        self._g.move(x=approach_x, y=oy,    z1=approach_z1,    z2=cur.z2)
        self._g.move(x=target_x,   y=oy,    z1=target_z1,      z2=cur.z2)

        self._exit_x  = approach_x
        self._exit_z1 = approach_z1
        self._exit_y  = oy
        self._in_tube = True

    def exit_tube(self) -> None:
        """
        Retract the pipette along the 45° axis back to the approach position,
        then raise to safe Z1 height.

        Raises
        ------
        RuntimeError  — pipette is not currently inside a tube.
        """
        if not self._in_tube:
            raise RuntimeError("Pipette is not inside a tube — nothing to exit.")
        cur = self._g.position()
        self._g.move(x=self._exit_x, y=self._exit_y, z1=self._exit_z1,          z2=cur.z2)
        self._g.move(x=self._exit_x, y=self._exit_y, z1=self._cfg.safe_z1_mm,   z2=cur.z2)
        self._in_tube = False

    def aspirate(
        self,
        tray: int,
        tube_nr: int | None = None,
        depth_mm: float = 0.0,
        plunger_mm: float = 0.0,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> None:
        """
        Full aspirate sequence: enter tube → pull plunger → exit tube.

        Primary usage:
            aspirate(tray, tube_nr, depth_mm, plunger_mm)

        Debug/testing:
            aspirate(tray, depth_mm=d, plunger_mm=p, row=r, col=c)

        Parameters
        ----------
        depth_mm   : mm below tube opening to position the pipette tip.
        plunger_mm : mm of plunger travel to draw up (added to current position).
        """
        self.enter(tray, tube_nr, depth_mm, row=row, col=col)
        cur_pip = self._g.position().pip
        self._g.pipette(cur_pip + plunger_mm, feed_sps=self._cfg.feed_pip)
        self.exit_tube()

    def dispense(
        self,
        tray: int,
        tube_nr: int | None = None,
        depth_mm: float = 0.0,
        plunger_mm: float = 0.0,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> None:
        """
        Full dispense sequence: enter tube → push plunger → exit tube.

        Primary usage:
            dispense(tray, tube_nr, depth_mm, plunger_mm)

        Debug/testing:
            dispense(tray, depth_mm=d, plunger_mm=p, row=r, col=c)

        Parameters
        ----------
        depth_mm   : mm below tube opening to position the pipette tip.
        plunger_mm : mm of plunger travel to push out (subtracted from current position).
        """
        self.enter(tray, tube_nr, depth_mm, row=row, col=col)
        cur_pip = self._g.position().pip
        self._g.pipette(cur_pip - plunger_mm, feed_sps=self._cfg.feed_pip)
        self.exit_tube()

    def in_tube(self) -> bool:
        """Return True if the pipette is currently inside a tube."""
        return self._in_tube

    # ----------------------------------------------------------------- private

    def _resolve_row_col(
        self,
        tube_nr: int | None,
        row: int | None,
        col: int | None,
    ) -> tuple[int, int]:
        if tube_nr is not None and (row is not None or col is not None):
            raise ValueError("Specify either tube_nr or row/col, not both.")
        if tube_nr is not None:
            return TubeHandler.tube_nr_to_row_col(tube_nr)
        if row is not None and col is not None:
            return row, col
        raise ValueError("Specify tube_nr, or both row= and col=.")

    def _tube_opening(self, tray: int, col: int, row: int) -> tuple[float, float, float]:
        """Return (x, y, z1) of the tube opening centre in gantry coordinates."""
        ox, oy, oz1 = self._cfg.tray_origins[tray - 1]
        return (
            ox + (col - 1) * self._cfg.col_pitch,
            oy + (row - 1) * self._cfg.row_pitch,
            oz1,
        )

    def _validate(self, tray: int, col: int, row: int) -> None:
        if not (1 <= tray <= self.TRAYS):
            raise ValueError(f"tray must be 1–{self.TRAYS}, got {tray!r}")
        if not (1 <= col <= self.COLS):
            raise ValueError(f"col must be 1–{self.COLS}, got {col!r}")
        if not (1 <= row <= self.ROWS):
            raise ValueError(f"row must be 1–{self.ROWS}, got {row!r}")
