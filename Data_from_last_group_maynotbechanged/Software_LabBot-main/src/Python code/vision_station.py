"""
vision_station.py  --  Camera-based phase line detection for Eppendorf tubes.

Workflow
--------
1. Gripper picks a tube from the tray (tube_handler.TubeHandler.pick_tube).
2. Call scan_tube(tray, tube_nr) — the gripper moves to the camera station,
   get_phase_distance() is called, and the result is stored.
3. Gripper places the tube back (tube_handler.TubeHandler.place_tube).
4. Later, retrieve the stored depth with get_depth(tray, tube_nr) and pass
   it as depth_mm to tube_handler.PipetteHandler.aspirate().

Camera lifecycle
----------------
init_camera() is called automatically when VisionStation is constructed.
Call release() on the instance (or release_camera() directly) at shutdown.

Calibration
-----------
Jog the gripper (holding a tube) until the tube is centred in the camera
image. Record (X, Y, Z2) → VisionStationConfig.x / y / z2.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from phase_detector import get_phase_distance, init_camera, release_camera
from tube_handler import TubeHandler

if TYPE_CHECKING:
    from gantry_controller import GantryController

TRAYS = 3
ROWS  = 8
COLS  = 12


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass
class VisionStationConfig:
    """
    Calibration: jog the gripper (holding a tube) to the camera field of view
    and record (X, Y, Z2).  The tube should be centred in the camera image.
    """
    x:  float = 527.0   # gripper X at camera station  TODO: measure
    y:  float = 279   # gripper Y at camera station  TODO: measure
    z2: float = 96.0   # gripper Z2 at camera station TODO: measure

    safe_z2: float = 0.0   # Z2 for XY transit (clear of all obstacles)
    safe_z1: float = 0.0   # Z1 throughout (pipette stays clear)

    feed_xy_travel: float = 8000.0   # steps/sec
    feed_z_travel:  float = 8000.0   # steps/sec

    rest_s: float = 0.5   # seconds to wait before and after capturing the image

    gripper_open_a:   float = 60.0   # servo A angle when jaws are open
    gripper_closed_a: float = 66.0   # servo A angle when jaws are closed


# ---------------------------------------------------------------------------
# VisionStation
# ---------------------------------------------------------------------------

class VisionStation:
    """
    Moves the gripper to the camera station and stores phase line depths
    per tube for later use by the pipette handler.

    Example
    -------
        from vision_station import VisionStation, VisionStationConfig

        station = VisionStation(gantry, VisionStationConfig())   # camera opens here

        tube_handler.pick_tube(tray=1, tube_nr=1)
        depth = station.scan_tube(tray=1, tube_nr=1)
        tube_handler.place_tube(tray=1, tube_nr=1)

        if station.has_result(1, tube_nr=1):
            pipette_handler.aspirate(tray=1, tube_nr=1,
                                     depth_mm=station.get_depth(1, tube_nr=1),
                                     plunger_mm=10.0)
        station.release()   # camera closes here
    """

    def __init__(self, gantry: "GantryController", config: VisionStationConfig) -> None:
        self._g = gantry
        self._cfg = config
        # Keyed by (tray, row, col) → depth_mm (float) or None (detection failed)
        self._results: dict[tuple[int, int, int], float | None] = {}
        init_camera()

    # ------------------------------------------------------------------ public

    def scan_tube(
        self,
        tray: int,
        tube_nr: int | None = None,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> float | None:
        """
        Move the gripper to the camera station and measure the phase line depth.

        The gripper must already be holding the tube before calling this.
        After this call the gripper remains at the camera station — the caller
        is responsible for moving it next (typically back to place the tube).

        Primary usage:
            scan_tube(tray, tube_nr)

        Debug/testing:
            scan_tube(tray, row=r, col=c)

        Returns
        -------
        float   — phase line distance from top of tube in mm, or
        None    — if detection failed (no confident line found).

        The result is also stored internally and retrievable via get_depth().
        """
        row, col = self._resolve_row_col(tube_nr, row, col)
        self._validate(tray, row, col)
        cfg = self._cfg

        cur = self._g.position()
        # 1 – raise to safe heights at current XY
        self._g.move(
            x=cur.x, y=cur.y, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )
        # 2 – travel XY to camera station at safe Z2
        self._g.move(
            x=cfg.x, y=cfg.y, z1=cfg.safe_z1, z2=cfg.safe_z2,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )
        # 3 – lower Z2 to imaging height
        self._g.move(
            x=cfg.x, y=cfg.y, z1=cfg.safe_z1, z2=cfg.z2,
            feed_sps_xy=cfg.feed_xy_travel, feed_sps_z=cfg.feed_z_travel,
        )

        # 4 – open gripper, capture phase line depth, close gripper
        self._g.grip(a=cfg.gripper_open_a)
        time.sleep(cfg.rest_s)
        depth = get_phase_distance()
        time.sleep(cfg.rest_s)
        self._g.grip(a=cfg.gripper_closed_a)

        # 5 – store and return
        self._results[(tray, row, col)] = depth
        return depth

    def get_depth(
        self,
        tray: int,
        tube_nr: int | None = None,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> float | None:
        """
        Return the stored phase line depth for the given tube.

        Returns None if the tube has not been scanned yet or if the last
        scan failed to detect a line confidently.
        """
        row, col = self._resolve_row_col(tube_nr, row, col)
        self._validate(tray, row, col)
        return self._results.get((tray, row, col), None)

    def has_result(
        self,
        tray: int,
        tube_nr: int | None = None,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> bool:
        """Return True if a successful (non-None) depth is stored for this tube."""
        row, col = self._resolve_row_col(tube_nr, row, col)
        self._validate(tray, row, col)
        return self._results.get((tray, row, col)) is not None

    def results(self) -> dict[tuple[int, int, int], float | None]:
        """Return a copy of all stored scan results as {(tray, row, col): depth_mm}."""
        return dict(self._results)

    def release(self) -> None:
        """Release the camera. Call once at shutdown."""
        release_camera()

    def clear(
        self,
        tray: int | None = None,
        tube_nr: int | None = None,
        *,
        row: int | None = None,
        col: int | None = None,
    ) -> None:
        """
        Clear stored results.

        With no arguments: clear everything.
        With tray + tube_nr (or row/col): clear only that tube's result.
        """
        if tray is None and tube_nr is None and row is None and col is None:
            self._results.clear()
        else:
            if tray is None:
                raise ValueError("tray is required when clearing a specific slot.")
            row, col = self._resolve_row_col(tube_nr, row, col)
            self._validate(tray, row, col)
            self._results.pop((tray, row, col), None)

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

    def _validate(self, tray: int, row: int, col: int) -> None:
        if not (1 <= tray <= TRAYS):
            raise ValueError(f"tray must be 1–{TRAYS}, got {tray!r}")
        if not (1 <= row <= ROWS):
            raise ValueError(f"row must be 1–{ROWS}, got {row!r}")
        if not (1 <= col <= COLS):
            raise ValueError(f"col must be 1–{COLS}, got {col!r}")
