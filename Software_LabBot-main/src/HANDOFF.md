# Gantry Robot — Handoff Notes

Last updated: 2026-05-24

---

## What this machine does

Automated DNA extraction from Eppendorf tubes across three sample trays (up to 96 tubes per tray):

1. Open centrifuge lid → index rotor
2. Pick tubes from tray 1 → load into centrifuge → close lid → spin
3. While spinning: dispense buffer fluid into tray-2 tubes (first batch only)
4. Open lid → unload tubes → scan each tube at vision station (phase-line depth)
5. Pick each tube → open at tube opener station → aspirate supernatant → dispense into tray 2
6. Repeat for tray 2 → aspirate into tray 3

The recipe is implemented in `recipe.py` (`RecipeRunner._execute_recipe()`). It is a `QObject` that runs in a `QThread` and emits Qt signals so the GUI can display progress without blocking.

---

## System Overview

| Component | Details |
|---|---|
| Controller | Teensy 4.1 |
| Firmware framework | Arduino via PlatformIO |
| Stepper library | AccelStepper (waspinator fork v1.64) |
| USB serial | 115200 baud, USB CDC |
| Python host | Raspberry Pi (or any PC with PyQt6) |
| GUI toolkit | PyQt6 |
| Vision | OpenCV, USB camera at index 0 |

Axes and steps/mm (from `config.h`):

| Axis | Motor | Steps/mm |
|---|---|---|
| X1, X2 | Dual belt — auto-squaring | 100 |
| Y | Belt | 100 |
| Z1 | Leadscrew — pipette carriage | 400 |
| Z2 | Leadscrew — gripper carriage | 400 |
| PIP | Leadscrew — plunger | 400 |

Z origin = top (fully raised). Positive Z = lower.

---

---

## File Map

```
src/
  Teensy code/
    config.h              Pin assignments, steps/mm, soft limits, servo defaults
    Motion.{h,cpp}        Coordinated 6-axis motion planning
    Gripper.{h,cpp}       Servo A (jaw), Servo B (rod/continuous), Servo C (tube opener)
    Centrifuge.{h,cpp}    Button-bridge + lid motor state machine (all non-blocking)
    Protocol.{h,cpp}      Line-oriented serial command parser
    main.cpp              setup() / loop()

  Python code/
    gantry_controller.py  Thread-safe serial client — the core of everything
    gui.py                Full PyQt6 GUI (5 tabs; see GUI Tabs below)
    recipe.py             Full automated recipe (RecipeRunner QObject)
    recipe_old.py         Superseded recipe — kept for reference only
    tube_handler.py       TubeHandler + PipetteHandler
    tube_opener_station.py  TubeOpenerStation (open/close Eppendorf caps)
    tip_manager.py        TipManager + BufferFluidHandler
    centrifuge_loader.py  CentrifugeLoader (index rotor, load/unload)
    vision_station.py     VisionStation (positions gripper at camera, stores depths)
    phase_detector.py     OpenCV phase-line detection
    testing.py            Interactive REPL test script

  udev-rules.md           Linux udev /dev/gantry symlink setup
  README.md               Setup, API reference, command reference
  HANDOFF.md              This file
```

---

## Calibration

All positions are absolute gantry coordinates in mm. The GUI saves positions to `settings.json` and patches module-level globals at runtime when START is pressed — no source code edits needed for routine positional calibration.

Calibration has been done on the current machine. If the machine is physically modified (motor mounts, tray positions, camera mount, etc.), re-measure the affected values:

**Procedure**: home all axes → jog to target with the GUI → read from `g.position()` → update the Positioner tab → save.

### tube_handler.py

| Constant | What it represents |
|---|---|
| `TRAY_ORIGINS[0..2]` | (X, Y, Z2) of tube collar at row=1, col=1 for each tray |
| `TUBE_PITCH_X` | X distance between adjacent columns (negative) |
| `TUBE_PITCH_Y` | Y distance between adjacent rows |
| `Z2_SAFE_TRAVEL` | Z2 clearance height during XY transit |
| `PipetteRackConfig.tray1_x0/y0/z0` | (X, Y, Z1) at tip slot row=1, col=1, tray 1 |
| `PipetteRackConfig.tray2_y_offset` | Y offset from tray 1 origin to tray 2 origin |

### tip_manager.py

| Field | What it represents |
|---|---|
| `TipRackConfig.tray1_x0/y0/z0` | First tip slot position, tray 1 |
| `TipRackConfig.tray2_y_offset` | Y offset tray 1 → tray 2 |
| `EjectorConfig.slot_x/y/z1` | Ejector engaged position |
| `BufferFluidConfig.x/y/z1` | Buffer container engaged position |

### centrifuge_loader.py

| Field | What it represents |
|---|---|
| `centre_x/y` | Rotor centre in gantry coordinates |
| `arc_radius_mm` | Rod tip sweep radius during indexing |
| `z2_rod_arc` | Z2 height during arc sweep |
| `window_x/y/z2` | Hole-1 position at the loading window |
| `arc_start_angle_deg` | Angle (from +X) where the index arc begins |
| `hole_at_window_after_index` | Which hole faces the window after `index_rotor()` completes |
| `invert_arc_direction` | Flip if rotor moves the wrong way during indexing |

### vision_station.py

| Field | What it represents |
|---|---|
| `VisionStationConfig.x/y/z2` | Gripper position at the camera station |
| `safe_z2` | Z2 clearance height during transit to camera |

### phase_detector.py

Pixel coordinates — re-calibrate if the camera is repositioned.

| Constant | Meaning |
|---|---|
| `TUBE_BOTTOM` | Pixel (x, y) of tube bottom in the camera frame |
| `TUBE_TOP` | Pixel (x, y) of tube top in the camera frame |
| `TUBE_LENGTH_MM` | Physical length of the visible tube section |
| `EPPENDORF_LENGTH_MM` | Total tube length (used to convert pixel fraction → depth mm) |
| `MIN_GRADIENT_THRESHOLD` | Minimum lightness gradient to accept a phase line detection |

To re-calibrate: place a tube at the camera station, capture a frame with `get_frame()`, display it, click the bottom and top of the visible tube section, update the constants.

### tube_opener_station.py

| Constant | What it represents |
|---|---|
| `STATION_X/Y` | XY position of tube collar in the opener station |
| `STATION_Z2_OPERATE` | Z2 when gripper jaw closes on tube collar |
| `STATION_PIP_X` | X of tube opening for pipette approach |
| `STATION_Z1_TUBE_LEVEL` | Z1 at the tube opening lip |

---

## CentrifugeLoader — Key Design Decisions

- **Single loading window**: the gripper always goes to one fixed XY position. The rotor rotates to bring each hole to the window.
- **Indexing block**: a physical block is attached at hole 1. `index_rotor()` sweeps the rod in a full 360° arc so the block is dragged to a repeatable reference. `hole_at_window_after_index` must be determined by observation.
- **`_advance_to(target)`**: extends rod once → pushes block by 30° per step (rod stays extended between steps) → retracts rod → raises Z2. Advancing to the current hole is a no-op.
- **`_current_hole`** is updated inside the advance loop, not after — matches the block's physical position.

---

## Recipe — Key Design Decisions

- **Two trays processed sequentially** (tray 1 → tray 2). Tray 3 receives dispensed supernatant.
- **Parallelism**: while the centrifuge spins the first batch, buffer is dispensed into tray-2 tubes. While the centrifuge spins subsequent batches, supernatant is aspirated from the previous batch.
- **Balanced hole assignment** (`_balanced_hole_assignments`): distributes tubes symmetrically in the centrifuge rotor to balance mass. Groups of 12 → 4 per arm; groups of 6 → 3 per arm; odd counts → sequential.
- **Vision failure handling**: tray-1 tubes with no phase-line result are marked `error` and skipped. Tray-2 tubes always proceed (pellet may be very small), defaulting to depth = 38 mm.
- **`aspirate_offset`**: the pipette tip is positioned `aspirate_offset` mm (default 3 mm) above the vision-detected phase line to avoid disturbing the pellet.

---

## Testing Workflow

```powershell
cd "c:\Users\magnu\Documents\PlatformIO\Projects\Teensy motor controller\src\Python code"
python testing.py
```

In the Python session:

```python
# Basic connectivity
g.home()
g.status()

# Centrifuge indexing
g.centrifuge_open_lid()
centrifuge.index_rotor()

# Manual hole advance test
centrifuge._indexed = True
centrifuge._current_hole = 1
centrifuge._advance_to(3)   # should push block twice, raise once

# Override occupancy
centrifuge.mark_occupied(1)
centrifuge.mark_empty(1)
print(centrifuge.holding_state())

# Vision scan (gripper must be holding a tube)
depth = vision.scan_tube(tray=1, tube_nr=1)
print(depth)   # mm from tube top, or None

# Pipette aspirate using stored depth
pipette.aspirate(tray=1, tube_nr=1,
                 depth_mm=vision.get_depth(1, tube_nr=1),
                 plunger_mm=10.0)
```

---

## Known Issues and Watch-outs

- **PyQt6, not PyQt5**: all imports use `PyQt6`. Installing `PyQt5` instead will cause `ImportError`.
- **Camera index**: `phase_detector.py` uses `CAMERA_INDEX = 0`. If another USB camera is present it may capture the wrong device. Change the constant if needed.
- **`phase_detector.init_camera()`** must be called before any `vision.scan_tube()`. Call once at startup; `release_camera()` at shutdown.
- **`PipetteHandler.aspirate` / `dispense`** move the plunger **relative** to its current position (not absolute). Track net displacement if doing multiple aspirates without zeroing.
- **`CentrifugeLoader` does not track gripper state.** Caller must ensure the gripper is holding a tube before `load_tube()` and that it is empty before `unload_tube()`.
- **`BufferFluidHandler.aspirate()`** uses `cur_pip + plunger_mm`. Ensure the plunger is at its zero position before calling if you want a repeatable volume.
- **Centrifuge RPM tracking is software-only**: the Teensy counts how many speed-up/down button presses it has issued since boot. If the centrifuge is operated manually between commands, the tracked RPM will drift. Use `CENT ZERO` / `g.centrifuge_zero_rpm()` to reset.
- **E-stop is firmware-only by default**: wire a physical normally-closed E-stop in series with the driver EN line for hardware-level safety (see `wiring.md`).
- **No absolute position at power-on**: always home before moving. If a stall or collision occurs, home again before continuing.

---

## Firmware Notes

- **Limit switches**: all NC with external pullup → **active HIGH** (triggered = HIGH). `digitalReadFast(pin) == HIGH` means triggered.
- **EN pin**: active LOW (HIGH = drivers disabled).
- **Lid switches** use `INPUT` (not `INPUT_PULLUP`) — external pullup already wired on the PCB.
- `STATUS` / `?` response includes: `es_x1 es_x2 es_y es_z1 es_z2 es_pip es_rod es_lid_open es_lid_closed es_safety`.
- `gantry_controller.py` parses STATUS generically (splits `key=value`), so new firmware fields appear automatically in Python without code changes.
- The `es_safety` field is parsed by the reader thread and stored in `GantryController.safety_ok`. The GUI polls this every 200 ms and shows the safety indicator.
