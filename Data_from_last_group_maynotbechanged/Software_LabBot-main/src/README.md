# XYZ Gantry Controller (Teensy 4.1)

Motion-control firmware and Python host library for a 6-stepper lab gantry with gripper, pipette, and centrifuge interface.  
The machine automates DNA extraction from Eppendorf tubes: centrifugation → vision phase detection → supernatant aspiration → dispensing.

**Axes**: X (dual-motor, auto-squaring) · Y · Z1 (pipette) · Z2 (gripper) · PIP (plunger)  
**Gripper**: Servo A (jaw) · Servo B (continuous, drives rod for centrifuge indexing) · Servo C (tube-opener at fixed station, pin 24)

---

## File Map

```
src/
  Teensy code/
    config.h              Pin assignments, steps/mm, soft limits — edit this first
    Motion.{h,cpp}        Coordinated 6-axis motion (AccelStepper)
    Gripper.{h,cpp}       Jaw servo + rod control (Servo A jaw · Servo B rod · Servo C tube-opener)
    Centrifuge.{h,cpp}    Non-blocking centrifuge button-bridge + lid motor
    Protocol.{h,cpp}      Serial command parser
    main.cpp              setup() / loop()

  Python code/
    gantry_controller.py  Core serial API (synchronous, thread-safe)
    gui.py                Full automation GUI (operator + recipe + positioner tabs)
    tube_handler.py       TubeHandler (pick/place) · PipetteHandler (aspirate/dispense)
    tube_opener_station.py  TubeOpenerStation — open/close Eppendorf caps at the fixed opener station
    tip_manager.py        TipManager · BufferFluidHandler
    centrifuge_loader.py  CentrifugeLoader (index rotor, load/unload holes)
    vision_station.py     VisionStation (camera phase-line scan, stores depth per tube)
    phase_detector.py     Camera driver — init/release/get_frame/get_phase_distance
    recipe.py             RecipeRunner — full automated cycle as a Qt worker thread
    recipe_old.py         Previous recipe version — kept for reference
    testing.py            Interactive test session (run manually from the REPL)

  udev-rules.md           Linux udev rule for a stable /dev/gantry symlink
  README.md               This file
  HANDOFF.md              Calibration TODOs, known issues, design decisions
```

---

## Setup

### 1. Firmware (PlatformIO)

```
pio run -t upload
```

All hardware constants live in `Teensy code/config.h` (pin numbers, motor directions, steps/mm, default feed rates, soft limits). Edit that file before flashing on new hardware.

### 2. Python dependencies

```bash
pip install pyserial PyQt6 opencv-python numpy
```

> **Note:** the code uses **PyQt6**, not PyQt5. Installing PyQt5 will cause import errors.

### 3. Serial port (Linux only)

Follow `udev-rules.md` to create a `/dev/gantry` symlink so `GantryController()` finds the Teensy without specifying a port.  
On Windows the port is auto-detected by USB VID:PID (16C0:0483).

### 4. Run the automation GUI

```powershell
cd "src/Python code"
python gui.py
```

**GUI login**: username `admin`, password `1234` (administrator tabs are locked until login).

---

## GUI Tabs

| Tab | Access | Purpose |
|---|---|---|
| Automatisk Kørsel | Operator | Start/stop/pause recipe, live tray status, camera feed |
| Manuel Kørsel | Admin | Jog axes, absolute moves, homing, gripper/rod control |
| Recepter | Admin | Recipe parameters (volumes, centrifuge RPM/time, speeds) |
| Positioner | Admin | Named positions for every station — saved to `settings.json` |
| Quick Kommandoer | Admin | One-click station actions (pick tube, index rotor, scan…) |

Settings (recipe parameters + named positions) are persisted in `settings.json` in the same folder as `gui.py`.

---

## Serial Command Reference

Every command replies `ok` or `error: <reason>`. Motion commands also emit `start <cmd>` and `done <cmd>` when complete.

| Command | Description |
|---|---|
| `STATUS` / `?` | Position, idle flag, all endstop states |
| `POS` | Current position only |
| `HOME [X Y Z1 Z2 P]` | Home listed axes, or all if omitted |
| `M X.. Y.. Z1.. Z2.. [FXY..] [FZ..]` | Coordinated absolute move (mm) |
| `MZ1 <mm> [F<sps>]` | Z1-only move |
| `MZ2 <mm> [F<sps>]` | Z2-only move |
| `PIP <mm> [F<sps>]` | Pipette plunger move |
| `EN 0\|1` | Disable / enable stepper drivers |
| `STOP` | Decelerate all axes |
| `GRIP A<deg>` | Jaw servo angle (0–180°) |
| `GRIP B<deg>` | Servo B angle override |
| `TUBE <deg>` | Tube-opener servo angle (0–120°, pin 24) |
| `ROD EXT` | Extend rod to endstop |
| `ROD RET` | Retract rod (timed) |
| `CENT STATUS` | Query state — replies `cent busy=<0\|1> rpm=<n>` then `ok` (usable while busy) |
| `CENT RPM<n>` | Set centrifuge RPM (button presses) |
| `CENT TIME<s>` | Start short-spin for N seconds — returns `ok` immediately, use `CENT STATUS` to poll completion |
| `CENT OPEN` | Pulse lid button + run motor to open switch |
| `CENT CLOSE` | Run motor to closed switch |
| `CENT LID` | Pulse lid button only |
| `CENT STOP` | Release short-spin |
| `CENT ZERO` | Reset software RPM counter |

Feed rates are in **steps/sec**. All positions in **mm** from home.

---

## Python API

### GantryController

```python
g = GantryController()          # auto-detects Teensy COM port
g.home()                        # home all axes
g.enable(True)

g.move(x, y, z1, z2)           # coordinated move
g.move(x, y, z1, z2, feed_sps_xy=8000, feed_sps_z=4000)
g.move_z1(mm)                   # Z1 only
g.move_z2(mm)                   # Z2 only
g.pipette(mm)                   # plunger absolute position (mm)
g.pipette(mm, feed_sps=2000)    # with explicit plunger speed (steps/sec)
g.grip(a=deg)                   # jaw angle
g.tube_servo(deg)               # tube-opener servo (0–120°)
g.rod_extend()                  # extend rod to endstop
g.rod_retract()                 # retract rod

g.centrifuge_open_lid()
g.centrifuge_close_lid()
g.centrifuge_rpm(rpm)
g.centrifuge_spin(seconds)      # non-blocking — returns immediately after ok
g.centrifuge_is_spinning()      # poll: True while centrifuge state machine is busy

p = g.position()                # p.x, p.y, p.z1, p.z2, p.pip
st = g.status()                 # dict: idle, positions, es_* endstop states
```

### TubeHandler

```python
tube = TubeHandler(g)

# Primary usage — tube number 1–96 (columns change fastest: 1=row1/col1, 12=row1/col12, 13=row2/col1)
tube.pick_tube(tray, tube_nr)        # gripper picks tube from tray 1–3
tube.place_tube(tray, tube_nr)       # gripper places tube back

# Debug / testing — explicit row (1–8) and column (1–12)
tube.pick_tube(tray, row=r, col=c)
tube.place_tube(tray, row=r, col=c)

# Occupancy helpers accept the same tube_nr / row+col interface
tube.is_occupied(tray, tube_nr)
tube.mark_empty(tray, tube_nr)
tube.mark_occupied(tray, tube_nr)

# Conversion utility
row, col = TubeHandler.tube_nr_to_row_col(tube_nr)
```

Module-level globals patched at runtime by `gui.start_simulation()`:
`TRAY_ORIGINS`, `TUBE_PITCH_X/Y`, `APPROACH_MM`, `EXTRACT_MM`, `Z2_SAFE_TRAVEL`, `Z1_SAFE_TRAVEL`, `FEED_XY_TRAVEL`, `FEED_Z_TRAVEL`, `FEED_XY_APPROACH`, `FEED_Z_APPROACH`

### PipetteHandler

```python
from tube_handler import PipetteHandler, PipetteRackConfig

cfg = PipetteRackConfig()
# Key fields: tray_origins, col_pitch, row_pitch,
#             approach_clearance_mm, safe_z1_mm,
#             feed_pip  (steps/sec for plunger, default 8000)
pipette = PipetteHandler(g, cfg)

# Primary usage — tube_nr 1–96
# plunger_mm is distance in mm (= µL / ul_per_mm ratio, e.g. 60 µL / 17.5 = 3.43 mm)
pipette.aspirate(tray, tube_nr, depth_mm, plunger_mm)   # enter → pull plunger → exit
pipette.dispense(tray, tube_nr, depth_mm, plunger_mm)   # enter → push plunger → exit

# Low-level
pipette.enter(tray, tube_nr, depth_mm)
pipette.exit_tube()

# Debug/testing — explicit row/col
pipette.enter(tray, depth_mm=d, row=r, col=c)
pipette.aspirate(tray, depth_mm=d, plunger_mm=p, row=r, col=c)
```

### TipManager

```python
tips = TipManager(g, TipRackConfig(), EjectorConfig())
tips.pickup(tray, tip)           # pick tip by 1-based index
tips.pickup_buffer(tray, slot)   # pick buffer tip (tray 1–2, slot 1–2)
tips.eject()                     # strip tip in ejector
tips.has_tip()                   # bool
tips.next_available(tray)        # next unused tip index or None
tips.remaining(tray)             # int
tips.status()                    # dict
```

### BufferFluidHandler

```python
from tip_manager import BufferFluidHandler, BufferFluidConfig

cfg = BufferFluidConfig()
# Key fields: x, y, z1, approach_clearance_mm, safe_z1_mm,
#             feed_xy_travel, feed_z_travel, feed_xy_approach, feed_z_approach,
#             feed_pip  (steps/sec for plunger, default 2000)
buffer = BufferFluidHandler(g, cfg)
buffer.enter()                   # 45° dive into buffer container
buffer.exit_container()          # 45° retract
buffer.aspirate(plunger_mm)      # full sequence (plunger_mm in mm, not µL)
```

### CentrifugeLoader

```python
loader = CentrifugeLoader(g, CentrifugeConfig())
g.centrifuge_open_lid()
loader.index_rotor()             # 360° arc to find reference position
loader.load_tube(hole)           # insert tube held by gripper into hole 1–12
loader.unload_tube(hole)         # pick tube from hole into gripper
loader.holding_state()           # {1: bool, ..., 12: bool}
loader.mark_occupied(hole)       # manual override
loader.mark_empty(hole)
loader.is_indexed()              # bool
```

### VisionStation

```python
vision = VisionStation(g, VisionStationConfig())   # opens camera in __init__

# Primary usage — tube_nr 1–96; gripper must already be holding the tube
depth = vision.scan_tube(tray, tube_nr)      # moves to camera, returns mm or None
vision.get_depth(tray, tube_nr)              # recall stored result
vision.has_result(tray, tube_nr)             # True if non-None result stored

# Debug/testing — explicit row/col
depth = vision.scan_tube(tray, row=r, col=c)
vision.get_depth(tray, row=r, col=c)

vision.clear()                               # clear all results
vision.clear(tray, tube_nr)                  # clear one tube's result
vision.release()                             # close camera
```

### TubeOpenerStation

```python
from tube_opener_station import TubeOpenerStation

station = TubeOpenerStation(g)

# Servo angles and geometry are module-level constants at the top of
# tube_opener_station.py — edit them there after calibration.
#   SERVO_OPEN = 120°   SERVO_CLOSE = 5°   SERVO_LOAD_UNLOAD = 15°
#   STATION_X/Y/Z2_OPERATE, STATION_PIP_X, STATION_Z1_TUBE_LEVEL  ← TUNE ME

# Load tube into station, twist cap open, retract gripper (+X/-Z2)
station.load_and_open()             # precondition: Z2 gripper holds tube at safe height

# Insert gripper (-X/+Z2), twist cap closed, slide tube out (-Y)
station.insert_close_and_unload()   # precondition: gripper retracted, tube in station

# Low-level pipette access (45° approach, same convention as PipetteHandler)
# depth_mm = mm below the tube opening lip to position the tip (0 = at lip)
station.enter_tube(depth_mm=12.0)   # Z1 dives into open tube
station.exit_tube()                 # Z1 retracts (no depth argument needed)

# Full pipette sequences — depth_mm controls how deep the tip sits in the tube
station.aspirate(plunger_mm, depth_mm=12.0)   # enter → pull plunger → exit
station.dispense(plunger_mm, depth_mm=12.0)   # enter → push plunger → exit

station.in_tube()                   # bool — True if Z1 is currently inside the tube
```

Key calibration constants in `tube_opener_station.py`:

| Constant | Meaning | Default |
|---|---|---|
| `SERVO_OPEN` | Cap fully open | 120° |
| `SERVO_CLOSE` | Cap fully closed | 5° |
| `SERVO_LOAD_UNLOAD` | Safe resting angle during tube transit | 15° |
| `STATION_X/Y` | XY position of tube collar in station | 0 (TUNE ME) |
| `STATION_Z2_OPERATE` | Z2 when gripper jaw is at tube collar | 0 (TUNE ME) |
| `STATION_APPROACH_Y_MM` | Y back-off from station centre | 20 (TUNE ME) |
| `STATION_DIAGONAL_MM` | Gripper retract/insert diagonal distance | 20 (TUNE ME) |
| `STATION_PIP_X` | X of tube opening for pipette approach | 0 (TUNE ME) |
| `STATION_Z1_TUBE_LEVEL` | Z1 at the tube opening lip | 0 (TUNE ME) |
| `STATION_PIP_DEPTH_MM` | Reference depth (pass as `depth_mm=`) | 12 (TUNE ME) |
| `STATION_PIP_DIAG_MM` | Pipette pre-approach back-off distance | 15 (TUNE ME) |

### phase_detector (module-level functions)

```python
from phase_detector import (
    init_camera,              # open camera and warm up (called by VisionStation.__init__)
    release_camera,           # close camera
    get_phase_distance,       # capture frame, run detection → float mm or None
    get_frame,                # grab raw frame for live feed (non-blocking, returns None if scan in progress)
    get_last_scan_image_path, # path to last annotated scan JPEG (written by get_phase_distance)
)
```

Phase line detection uses the LAB lightness channel, smoothed with a 25-sample moving average, then picks the peak gradient.  
If the gradient peak is below `MIN_GRADIENT_THRESHOLD` (default 3.0) the function returns `None` (faulty/no pellet sample).

### RecipeRunner

```python
from recipe import RecipeRunner
from PyQt6.QtCore import QThread

runner = RecipeRunner(
    gantry, tube_handler, pipette_handler, tip_manager,
    buffer_handler, centrifuge, vision_station,
    tube_opener=tube_opener_station,  # optional, reserved for recipe use
    recipe_order_size=12,        # number of tubes to process per tray
    centrifuge1_rpm=3000,        # tray-1 spin
    centrifuge1_time=10.0,       # seconds
    centrifuge2_rpm=4000,        # tray-2 spin
    centrifuge2_time=60.0,
    buffer_vol=60.0,             # µL of buffer to dispense into each tube
    pipette_vol=60.0,            # µL to aspirate from each tube
    pipette_ul_per_mm=17.5,      # syringe ratio — converts µL → plunger mm
    aspirate_offset=3.0,         # mm above vision depth to position pipette tip
    park_x=500.0,                # gantry park position (used on Stop only)
    park_y=280.0,
    park_z=10.0,
)

thread = QThread()
runner.moveToThread(thread)
thread.started.connect(runner.run)
runner.finished.connect(thread.quit)
thread.start()

runner.stop()   # request clean abort at next checkpoint
runner.pause()  # pause at next checkpoint
runner.resume() # resume

# Signals emitted by RecipeRunner:
#   step_changed(str)          — current step description
#   progress(int, int)         — (current, total)
#   log_message(str)           — timestamped log line
#   finished()                 — recipe done or stopped cleanly
#   error(str)                 — unhandled exception message
#   vision_scanned(str)        — path to annotated scan JPEG
#   tube_status_changed(int, int, str)  — (tray, tube_nr, "processing"|"done"|"error")
#   tip_used(int, int)         — (tip_tray, tip_nr) when a tip is picked up
#   paused(bool)               — True = paused, False = resumed
```

---

## Motion Conventions

- Z origin = **top** (fully raised). Positive Z = lower.
- **Tube insert (gripper)**: +X/+Z2 at 45°
- **Tube extract (gripper)**: −X/−Z2 at 45°
- **Pipette / tip entry**: +X/+Z1 at 45°
- **Safe travel rule**: always raise Z at current XY first, then move XY.
- Limit switches: NC with external pullup → **active HIGH** (triggered = HIGH).
- Steps/mm: X/Y = 100, Z1/Z2/PIP = 400 (from `config.h`)

---

## Calibration

All position values and speeds are editable from the **Positioner** and **Recepter** tabs in `gui.py` and take effect at the next START. No code changes required for routine calibration. Values are persisted in `settings.json`.

Key parameters and where they live:

- `config.h` — `STEPS_PER_MM_*`, `INVERT_DIR_*`, soft limits, default feed rates
- `tube_handler.py` — `TRAY_ORIGINS`, `TUBE_PITCH_X/Y`, `APPROACH_MM`, `EXTRACT_MM`, `Z2_SAFE_TRAVEL`
- `tip_manager.py` — `TipRackConfig` origins and pitches, `EjectorConfig`, `BufferFluidConfig` position
- `centrifuge_loader.py` — `CentrifugeConfig` window/centre/arc fields
- `vision_station.py` — `VisionStationConfig` x/y/z2 (camera station position)
- `phase_detector.py` — `TUBE_BOTTOM`, `TUBE_TOP`, `TUBE_LENGTH_MM` (image pixel-crop calibration — must match actual camera framing)

---

## Safety

- Home before every session — no absolute position at power-on.
- Wire a physical E-stop in series with the driver EN line (see `wiring.md`).
- Soft limits are a guardrail only — home after any stall or collision.
- NC endstops: a cut cable reads as triggered (fail-safe).

---

## Serial Command Reference

Every command replies `ok` or `error: <reason>`. Motion commands also emit `start <cmd>` and `done <cmd>` when complete.

| Command | Description |
|---|---|
| `STATUS` / `?` | Position, idle flag, all endstop states |
| `POS` | Current position only |
| `HOME [X Y Z1 Z2 P]` | Home listed axes, or all if omitted |
| `M X.. Y.. Z1.. Z2.. [FXY..] [FZ..]` | Coordinated absolute move (mm) |
| `MZ1 <mm> [F<sps>]` | Z1-only move |
| `MZ2 <mm> [F<sps>]` | Z2-only move |
| `PIP <mm> [F<sps>]` | Pipette plunger move |
| `EN 0\|1` | Disable / enable stepper drivers |
| `STOP` | Decelerate all axes |
| `GRIP A<deg>` | Jaw servo angle (0–180°) |
| `GRIP B<deg>` | Servo B angle override |
| `TUBE <deg>` | Tube-opener servo angle (0–120°, pin 24) |
| `ROD EXT` | Extend rod to endstop |
| `ROD RET` | Retract rod (timed) |
| `CENT STATUS` | Query state — replies `cent busy=<0\|1> rpm=<n>` then `ok` (usable while busy) |
| `CENT RPM<n>` | Set centrifuge RPM (button presses) |
| `CENT TIME<s>` | Start short-spin for N seconds — returns `ok` immediately, use `CENT STATUS` to poll completion |
| `CENT OPEN` | Pulse lid button + run motor to open switch |
| `CENT CLOSE` | Run motor to closed switch |
| `CENT LID` | Pulse lid button only |
| `CENT STOP` | Release short-spin |
| `CENT ZERO` | Reset software RPM counter |

Feed rates are in **steps/sec**. All positions in **mm** from home.

---

## Python API

### GantryController

```python
g = GantryController()          # auto-detects Teensy COM port
g.home()                        # home all axes
g.enable(True)

g.move(x, y, z1, z2)           # coordinated move
g.move(x, y, z1, z2, feed_sps_xy=8000, feed_sps_z=4000)
g.move_z1(mm)                   # Z1 only
g.move_z2(mm)                   # Z2 only
g.pipette(mm)                   # plunger absolute position (mm)
g.pipette(mm, feed_sps=2000)    # with explicit plunger speed (steps/sec)
g.grip(a=deg)                   # jaw angle
g.tube_servo(deg)               # tube-opener servo (0–120°)
g.rod_extend()                  # extend rod to endstop
g.rod_retract()                 # retract rod

g.centrifuge_open_lid()
g.centrifuge_close_lid()
g.centrifuge_rpm(rpm)
g.centrifuge_spin(seconds)      # non-blocking — returns immediately after ok
g.centrifuge_is_spinning()      # poll: True while centrifuge state machine is busy

p = g.position()                # p.x, p.y, p.z1, p.z2, p.pip
st = g.status()                 # dict: idle, positions, es_* endstop states
```

### TubeHandler

```python
tube = TubeHandler(g)

# Primary usage — tube number 1–96 (columns change fastest: 1=row1/col1, 12=row1/col12, 13=row2/col1)
tube.pick_tube(tray, tube_nr)        # gripper picks tube from tray 1–3
tube.place_tube(tray, tube_nr)       # gripper places tube back

# Debug / testing — explicit row (1–8) and column (1–12)
tube.pick_tube(tray, row=r, col=c)
tube.place_tube(tray, row=r, col=c)

# Occupancy helpers accept the same tube_nr / row+col interface
tube.is_occupied(tray, tube_nr)
tube.mark_empty(tray, tube_nr)
tube.mark_occupied(tray, tube_nr)

# Conversion utility
row, col = TubeHandler.tube_nr_to_row_col(tube_nr)
```

Module-level globals patched at runtime by `gui.start_simulation()`:
`TRAY_ORIGINS`, `TUBE_PITCH_X/Y`, `APPROACH_MM`, `EXTRACT_MM`, `Z2_SAFE_TRAVEL`, `Z1_SAFE_TRAVEL`, `FEED_XY_TRAVEL`, `FEED_Z_TRAVEL`, `FEED_XY_APPROACH`, `FEED_Z_APPROACH`

### PipetteHandler

```python
from tube_handler import PipetteHandler, PipetteRackConfig

cfg = PipetteRackConfig()
# Key fields: tray_origins, col_pitch, row_pitch,
#             approach_clearance_mm, safe_z1_mm,
#             feed_pip  (steps/sec for plunger, default 8000)
pipette = PipetteHandler(g, cfg)

# Primary usage — tube_nr 1–96
# plunger_mm is distance in mm (= µL / ul_per_mm ratio, e.g. 60 µL / 17.5 = 3.43 mm)
pipette.aspirate(tray, tube_nr, depth_mm, plunger_mm)   # enter → pull plunger → exit
pipette.dispense(tray, tube_nr, depth_mm, plunger_mm)   # enter → push plunger → exit

# Low-level
pipette.enter(tray, tube_nr, depth_mm)
pipette.exit_tube()

# Debug/testing — explicit row/col
pipette.enter(tray, depth_mm=d, row=r, col=c)
pipette.aspirate(tray, depth_mm=d, plunger_mm=p, row=r, col=c)
```

### TipManager

```python
tips = TipManager(g, TipRackConfig(), EjectorConfig())
tips.pickup(tray, tip)           # pick tip by 1-based index
tips.pickup_buffer(tray, slot)   # pick buffer tip (tray 1–2, slot 1–2)
tips.eject()                     # strip tip in ejector
tips.has_tip()                   # bool
tips.next_available(tray)        # next unused tip index or None
tips.remaining(tray)             # int
tips.status()                    # dict
```

### BufferFluidHandler

```python
from tip_manager import BufferFluidHandler, BufferFluidConfig

cfg = BufferFluidConfig()
# Key fields: x, y, z1, approach_clearance_mm, safe_z1_mm,
#             feed_xy_travel, feed_z_travel, feed_xy_approach, feed_z_approach,
#             feed_pip  (steps/sec for plunger, default 2000)
buffer = BufferFluidHandler(g, cfg)
buffer.enter()                   # 45° dive into buffer container
buffer.exit_container()          # 45° retract
buffer.aspirate(plunger_mm)      # full sequence (plunger_mm in mm, not µL)
```

### CentrifugeLoader

```python
loader = CentrifugeLoader(g, CentrifugeConfig())
g.centrifuge_open_lid()
loader.index_rotor()             # 360° arc to find reference position
loader.load_tube(hole)           # insert tube held by gripper into hole 1–12
loader.unload_tube(hole)         # pick tube from hole into gripper
loader.holding_state()           # {1: bool, ..., 12: bool}
loader.mark_occupied(hole)       # manual override
loader.mark_empty(hole)
loader.is_indexed()              # bool
```

### VisionStation

```python
vision = VisionStation(g, VisionStationConfig())   # opens camera in __init__

# Primary usage — tube_nr 1–96; gripper must already be holding the tube
depth = vision.scan_tube(tray, tube_nr)      # moves to camera, returns mm or None
vision.get_depth(tray, tube_nr)              # recall stored result
vision.has_result(tray, tube_nr)             # True if non-None result stored

# Debug/testing — explicit row/col
depth = vision.scan_tube(tray, row=r, col=c)
vision.get_depth(tray, row=r, col=c)

vision.clear()                               # clear all results
vision.clear(tray, tube_nr)                  # clear one tube's result
vision.release()                             # close camera
```

### TubeOpenerStation

```python
from tube_opener_station import TubeOpenerStation

station = TubeOpenerStation(g)

# Servo angles and geometry are module-level constants at the top of
# tube_opener_station.py — edit them there after calibration.
#   SERVO_OPEN = 120°   SERVO_CLOSE = 5°   SERVO_LOAD_UNLOAD = 15°
#   STATION_X/Y/Z2_OPERATE, STATION_PIP_X, STATION_Z1_TUBE_LEVEL  ← TUNE ME

# Load tube into station, twist cap open, retract gripper (+X/-Z2)
station.load_and_open()             # precondition: Z2 gripper holds tube at safe height

# Insert gripper (-X/+Z2), twist cap closed, slide tube out (-Y)
station.insert_close_and_unload()   # precondition: gripper retracted, tube in station

# Low-level pipette access (45° approach, same convention as PipetteHandler)
# depth_mm = mm below the tube opening lip to position the tip (0 = at lip)
station.enter_tube(depth_mm=12.0)   # Z1 dives into open tube
station.exit_tube()                 # Z1 retracts (no depth argument needed)

# Full pipette sequences — depth_mm controls how deep the tip sits in the tube
station.aspirate(plunger_mm, depth_mm=12.0)   # enter → pull plunger → exit
station.dispense(plunger_mm, depth_mm=12.0)   # enter → push plunger → exit

station.in_tube()                   # bool — True if Z1 is currently inside the tube
```

Key calibration constants in `tube_opener_station.py`:

| Constant | Meaning | Default |
|---|---|---|
| `SERVO_OPEN` | Cap fully open | 120° |
| `SERVO_CLOSE` | Cap fully closed | 5° |
| `SERVO_LOAD_UNLOAD` | Safe resting angle during tube transit | 15° |
| `STATION_X/Y` | XY position of tube collar in station | 0 (TUNE ME) |
| `STATION_Z2_OPERATE` | Z2 when gripper jaw is at tube collar | 0 (TUNE ME) |
| `STATION_APPROACH_Y_MM` | Y back-off from station centre | 20 (TUNE ME) |
| `STATION_DIAGONAL_MM` | Gripper retract/insert diagonal distance | 20 (TUNE ME) |
| `STATION_PIP_X` | X of tube opening for pipette approach | 0 (TUNE ME) |
| `STATION_Z1_TUBE_LEVEL` | Z1 at the tube opening lip | 0 (TUNE ME) |
| `STATION_PIP_DEPTH_MM` | Reference depth (pass as `depth_mm=`) | 12 (TUNE ME) |
| `STATION_PIP_DIAG_MM` | Pipette pre-approach back-off distance | 15 (TUNE ME) |

### phase_detector (module-level functions)

```python
from phase_detector import (
    init_camera,              # open camera and warm up (called by VisionStation.__init__)
    release_camera,           # close camera
    get_phase_distance,       # capture frame, run detection → float mm or None
    get_frame,                # grab raw frame for live feed (non-blocking, returns None if scan in progress)
    get_last_scan_image_path, # path to last annotated scan JPEG (written by get_phase_distance)
)
```

### RecipeRunner

```python
from recipe import RecipeRunner
from PyQt5.QtCore import QThread

runner = RecipeRunner(
    gantry, tube_handler, pipette_handler, tip_manager,
    buffer_handler, centrifuge, vision_station,
    tube_opener=tube_opener_station,  # optional, reserved for recipe use
    recipe_order_size=12,        # number of tubes to process per tray
    centrifuge1_rpm=3000,        # tray-1 spin
    centrifuge1_time=10.0,       # seconds
    centrifuge2_rpm=4000,        # tray-2 spin
    centrifuge2_time=60.0,
    buffer_vol=60.0,             # µL of buffer to dispense into each tube
    pipette_vol=60.0,            # µL to aspirate from each tube
    pipette_ul_per_mm=17.5,      # syringe ratio — converts µL → plunger mm
    aspirate_offset=3.0,         # mm above vision depth to position pipette tip
    park_x=500.0,                # gantry park position (used on Stop only)
    park_y=280.0,
    park_z=10.0,
)

thread = QThread()
runner.moveToThread(thread)
thread.started.connect(runner.run)
runner.finished.connect(thread.quit)
thread.start()

runner.stop()   # request clean abort at next checkpoint

# Signals emitted by RecipeRunner:
#   step_changed(str)          — current step description
#   progress(int, int)         — (current, total)
#   log_message(str)           — timestamped log line
#   finished()                 — recipe done or stopped cleanly
#   error(str)                 — unhandled exception message
#   vision_scanned(str)        — path to annotated scan JPEG
#   tube_status_changed(int, int, str)  — (tray, tube_nr, "processing"|"done"|"error")
#   tip_used(int, int)         — (tip_tray, tip_nr) when a tip is picked up
```

---

## Motion Conventions

- Z origin = **top** (fully raised). Positive Z = lower.
- **Tube insert (gripper)**: +X/+Z2 at 45°
- **Tube extract (gripper)**: −X/−Z2 at 45°
- **Pipette / tip entry**: +X/+Z1 at 45°
- **Safe travel rule**: always raise Z at current XY first, then move XY.
- Limit switches: NC with external pullup → **active HIGH** (triggered = HIGH).
- Steps/mm: X/Y = 100, Z1/Z2/PIP = 400 (from `config.h`)

---

## Calibration

All position values and speeds are editable from the **Positioner** and **Recepter** tabs in `gui.py` and take effect at the next START. No code changes required for routine calibration.

Key parameters and where they live:

- `config.h` — `STEPS_PER_MM_*`, `INVERT_DIR_*`, soft limits, default feed rates
- `tube_handler.py` — `TRAY_ORIGINS`, `TUBE_PITCH_X/Y`, `APPROACH_MM`, `EXTRACT_MM`, `Z2_SAFE_TRAVEL`
- `tip_manager.py` — `TipRackConfig` origins and pitches, `EjectorConfig`, `BufferFluidConfig` position
- `centrifuge_loader.py` — `CentrifugeConfig` window/centre/arc fields
- `vision_station.py` — `VisionStationConfig` x/y/z2 (camera station position)
- `phase_detector.py` — `TUBE_BOTTOM`, `TUBE_TOP`, `TUBE_LENGTH_MM` (image crop calibration)

---

## Safety

- Home before every session — no absolute position at power-on.
- Wire a physical E-stop in series with the driver EN line.
- Soft limits are a guardrail only — home after any stall or collision.
- NC endstops: a cut cable reads as triggered (fail-safe).
