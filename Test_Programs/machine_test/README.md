# Machine test: paged control program for OUR PCB

A control program for the whole machine on our PCB (Teensy 4.1). It has one
page per subsystem:

| Page | Axes | Keys (hold to jog, release = stop) |
|---|---|---|
| **Gantry & toolhead** | X (X1 + X2), Y, Z1 (pipette), Z2 (gripper), pump | ← / → = X, ↑ / ↓ = Y, **U / D** = the Z picked with the Z1/Z2 selector |
| **Tray carrier & collector** | tray carrier, tray collector | ← / → = carrier, ↑ / ↓ = collector |
| **Tube shaker** | tube shaker | ← / → |
| **Excenter shaker** | excenter shaker | ← / → |

**Esc = STOP ALL** on every page.

Each page has:
- run / step / stop for each axis;
- **homing** on that axis's own endstop, like `stepper_test`;
- **Invert direction** and **Home toward**, saved between sessions;
- a **sequence** (queue) that can be saved as CSV.

**X1 and X2 always move together, in opposite directions.**

> The previous tool, [`pcb_test`](../pcb_test/README.md), is unchanged. Use it
> to bring up single drivers. The two tools use **different firmware**: upload
> the one that matches the GUI you start.

---

## Hardware (from [PIN_MAP.md](../../PCB_data/PIN_MAP.md))

| Axis | Driver | Motor | STEP / DIR | Endstop (MCP23017) |
|---|---|---|---|---|
| X (X1) | U2 TMC2209 | J14 | 23 / 21 | GPA5 · J4 |
| X (X2, opposite) | U3 TMC2209 | J16 | 22 / 20 | GPA6 · J10 |
| Y | U4 TMC2209 | J18 | 19 / 41 | GPA7 · J6 |
| Z1 (pipette) | U5 TMC2209 | J19 | 18 / 40 | GPA3 · J12 |
| Z2 (gripper) | U6 TMC2209 | J20 | 15 / 39 | GPA4 · J8 |
| Pump | U7 TMC2209 | J13 | 14 / 38 | GPA0 · J15 |
| Tray carrier | A3 A4988 | J34 | 4 / 5 | GPB4 · J24 "chain home" |
| Tray collector | A4 A4988 | J35 | 6 / 7 | GPB0 · J29 "inside" |
| Excenter shaker | A2 A4988 | J33 | 2 / 3 | GPB2 · J31 "MagBeads index" |
| Tube shaker | A1 A4988 | J32 | 0 / 1 | GPB5 · J28 |

**Endstops**
- They are all read through the **MCP23017** at **0x20** on Wire2 (pins 24/25).
- The switches are **NC to GND** (user, 2026-11-26), so **HIGH = triggered**.
  A broken cable also reads "triggered".
- This is not yet verified on the board. Press each switch and watch its dot
  in the GUI: green = free, red = triggered, grey = unknown.

**Motion and power**
- **No acceleration.** Every axis starts at full speed and stops instantly. At
  high speeds a motor can stall (buzz, skip steps); then lower the speed.
- **EN (pin 13) is shared:** "Drivers enabled" switches on *all* drivers.
  Every connected motor then holds its position and draws current. Unplug the
  motors you don't need (power off!) if the supply goes into current limit.

## Firmware: upload

Close the GUI first, because it holds the COM port.

```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d "<absolute path>\Test_Programs\machine_test\firmware" -t upload
```

The Teensy Loader may ask you to press the **white program button** on the
Teensy.

## GUI: start

```powershell
python -m pip install -r Test_Programs/machine_test/gui/requirements.txt
python Test_Programs/machine_test/gui/machine_gui.py
```

### Connecting
1. Choose the port (the Teensy was on **COM5**) and press **Connect**.
2. Check the safety banner: **green** = motor power on.
3. Tick **Drivers enabled**. It's always off after connecting.

**Test mode (no Teensy):** **Test mode** (or the offer you get when Connect
fails, or when the Teensy doesn't answer) starts a **simulation**. You can try
all pages, keys, homing and sequences without hardware. The banner and title
then say **TEST MODE**. In the simulation, every switch sits 500–3000 steps
away in the homing direction.

### An axis panel

| Control | What it does |
|---|---|
| **◀ / ▶** buttons | Run continuously until STOP |
| **STOP** | Stop this axis instantly. Also aborts homing; the position is kept |
| **Speed** | Steps/s, editable dropdown. The keys still work while it has focus |
| **Steps + ◀ Step / Step ▶** | Move a fixed number of steps. Quick presses add up |
| **⌂ Home** + **Home speed** | Run slowly toward the switch, stop on it, position = 0 |
| **Invert direction** | Swap forward/backward (homing follows). On X, X2 stays opposite to X1 |
| **Home toward** | Which way homing runs |
| **Stop at switch** | Refuse/stop moves **toward home** while the switch is pressed. **On** for linear axes, **off** for the shakers (their switch is an index that passes every turn) |
| **Zero** | Set position to 0 without homing |
| Dots | Endstop state (X has two: X1 and X2) |

**Homing X squares the gantry.** X1 and X2 run toward home together, and each
stops on **its own** switch. When both are on their switches, both are zeroed.

**Home all** (gantry page) homes in a safe order: **Z1 → Z2 → X → Y → pump**.

**Remembered between sessions** (`gui/settings.json`, loaded at start):
- per axis: speed, home speed, steps, **Invert direction**, **Home toward**,
  "Stop at switch";
- the U/D selector, the last COM port, the open page and the window size;
- each page's **sequence table** and Repeat value. CSV files are still the way
  to keep several sequences.

The file is saved automatically **½ s after every change**. You don't need to
press Enter or close the window, so nothing is lost if the GUI crashes. On
every connect, the direction and speed settings are resent to the Teensy.

To get the defaults back, close the GUI and delete `settings.json`.

## Sequences

Each page has its own sequence, using only that page's axes. Every row has a
**step number**:
- **Rows with the same step number start at the same time.** For example, both
  tray axes can home together in step 1.
- **The next step starts when every row of the current step has finished**
  (`DONE`, or `HOMED` followed by `DONE`).
- An axis can be used **only once per step**. The GUI refuses a second row for
  the same axis in the same step.
- A `WAIT` in a step with moves makes that step last *at least* that long.

| Action | Axis | Steps / ms | Speed |
|---|---|---|---|
| `MOVE` | an axis on the page | steps **from where it is now** (relative), **+ forward / − backward** | steps/s |
| `GOTO` | an axis on the page | **absolute position** (0 = home); if it's already there, it holds | steps/s |
| `HOME` | an axis on the page | – | homing speed |
| `WAIT` | – | pause in **ms** | – |

**Building a sequence**
- Set **Step**, fill in the row, then press:
  - **Add to step** to add the row to that step. If the step already exists,
    the row joins it and runs in parallel.
  - **Insert as new step** to make a new step at that number. Later steps move
    down by one.
- Select a row to load it into the editor, then press **Update row** to replace
  it.
- **▲ Earlier step / ▼ Later step** change the selected row's step number by
  one. Use them to join a row to the step before or after.
- **Renumber** closes gaps, so the steps become 1, 2, 3…
- **Remove** and **Clear** edit the list.
- The table shades each step in its own band.

**Running a sequence**
- Set **Repeat ×n**, then press **▶ Run**. The rows of the running step are
  highlighted.
- **■ Stop**, Esc, STOP ALL or any `ERR` (endstop, safety, drivers disabled)
  ends the run. On an `ERR`, the other axes in that step are stopped too.

**Save CSV… / Load CSV…** use `gui/sequences/` by default. Files are checked
on load (step number, action, axis on this page, number ranges, one axis per
step).

Older files without a `step` column still load: each row gets its own step, so
they run one after another as before.

The tray example (`sequences/tray_example.csv`):

```csv
step,action,axis,steps,speed
1,HOME,CARRIER,,100
1,HOME,COLLECTOR,,100
2,MOVE,CARRIER,4000,800
3,MOVE,COLLECTOR,2000,800
4,MOVE,CARRIER,-1000,800
4,WAIT,,500,
```

Step 1 homes both axes together. Steps 2 and 3 each move one axis. Step 4
moves the carrier back and lasts at least 0.5 s.

## Serial protocol (also usable in the Serial Monitor)

Axis names: `X Y Z1 Z2 PUMP CARRIER COLLECTOR EXSHAKER TUBESHAKER`.

| Command | Meaning |
|---|---|
| `<axis> F` / `B` | run forward / backward |
| `<axis> S` | instant stop (also aborts homing) |
| `<axis> M <n>` | move n steps (repeats add up) |
| `<axis> G <pos>` | go to absolute position (already there = `DONE` at once) |
| `<axis> V <sps>` | speed 1–8000 |
| `<axis> H [sps]` | home (default 100 steps/s) |
| `<axis> INV 0\|1` · `HD -1\|1` · `LIM 0\|1` | invert · homing direction · stop at switch |
| `<axis> Z` · `?` · `W` | zero · report position · report switch |
| `E 0\|1` | drivers off / on (all) |
| `STOP` | stop all axes |
| `SAFE?` · `I` · `STATUS` | safety · I2C scan · everything |

**Replies**
- `<axis> OK`, `<axis> ERR …`, `<axis> POS n`, `<axis> DONE`, `<axis> HOMED`;
- `<axis> SWITCH s [s2]` (1 triggered, 0 free, ? unknown);
- `SYS OK|ERR …`, `SAFETY 1|0`, `I2C …`, `READY`.

**Safety:**
- if the safety chain opens, every moving axis stops and reports `ERR safety open`;
- homing is refused if the MCP23017 doesn't answer.

## Status
- ✅ Builds; tested in **test mode** (keys, jog, Home all, parallel steps,
  `GOTO`, CSV save/load, auto-saved settings).
- ✅ **On the machine (2026-11-26):** tray carrier and tray collector jog,
  home and run sequences (`tray_collect_v1/v2.csv`). Safety and I2C work.
- ⬜ Not run yet: gantry X/Y/Z1/Z2, pump, tube shaker, excenter shaker.

**Seen on the bench (2026-11-26):** the I2C bus to the MCP23017 locked up when
the tray carrier reached its switch J24. All switches then read `?`, and the
I2C scan hung. A Teensy reset (upload) brought it back. The cause isn't known
yet; it could be the switch wiring or motor noise on the I2C bus.
- The firmware now retries the chip only every 0.5 s while it's offline, so
  the motors keep running.
- The GUI shows a red **ENDSTOPS OFFLINE** warning.
- I2C now runs at 100 kHz.

First checks on the board:
1. switch dots per axis;
2. X1/X2 really turn in opposite directions;
3. homing directions, at a low speed with a hand on the E-stop.
