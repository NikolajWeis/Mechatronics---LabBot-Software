# Mechatronics robot — software folder

## Folder layout

| Folder | Purpose |
|---|---|
| `Programs/` | The programs (renamed 2026-12-10, was `Test_Programs/`): `Machine_gui/` = the main machine program, `launcher/`, and `test_scripts/` (`pcb_test/`, `stepper_test/`). So far: [`stepper_test/`](Programs/test_scripts/stepper_test/README.md) (two independent A4988 steppers with homing endstops; Arduino Uno firmware + Python GUI; **working on the bench**, see its README for status and known issues), and [`pcb_test/`](Programs/test_scripts/pcb_test/README.md) (**bring-up of our PCB**: Teensy 4.1 firmware + GUI that drives any of the 10 stepper drivers (TMC2209 U2–U7, A4988 A1–A4), with a safety indicator, pin test, I2C scan, and a step-by-step verification procedure), and [`Machine_gui/`](Programs/Machine_gui/README.md) (**paged control program, in use on the PCB**: **Main controls** (gantry X1+X2 together in opposite directions, Y, Z1, Z2, pump, and the **tube-opener servo**), tray carrier & collector, tube shaker, excenter shaker. It has hold-to-jog keys, homing via the MCP23017, and direction settings. Each page has a **sequence** with step numbers: rows in the same step run at the same time. The actions are `MOVE` (relative), `GOTO` (absolute, by number or by a **named position** such as "Tray 1 position 1"), `HOME`, `HOMEPOS` (tray collector: home, then push against the walls), `WAIT` and `SERVO` (Main controls only), saved as CSV. Speeds can be "auto": they come from the position or the per-axis default speeds. Positions and default speeds are edited next to the sequence and saved in `gui/positions.json`. A **MOVE → GOTO** button converts old sequences. Settings are saved automatically to `gui/settings.json`, and there's a test mode without a Teensy. Since 2026-12-01 the pages are **Gantry & toolhead**, **Tray carrier & collector**, **Shakers, Pump & TubeOpener**, and **Main Control**, which runs a sequence of the other pages' saved CSVs (`RUN`, `WAIT`, `PAUSE`, `HOME_ALL`; same step = parallel when the axes differ)), and [`launcher/`](Programs/launcher/README.md) (**one window to choose a GUI, git pull, and upload Teensy firmware**. It starts at boot on the Raspberry Pi and flashes the committed `firmware/prebuilt/firmware.hex`, which the laptop writes on every build. Pi setup: `Machine_gui/RASPBERRY_PI.md` part 7) |
| `PCB_data/` | Our KiCad project (schematic and board). **[PIN_MAP.md](PCB_data/PIN_MAP.md)** is the pin reference for our board |

Our PCB differs a lot from the previous group's (pins moved, hardware added),
so the pin numbers in the previous group's `config.h` do **not** match our board.
Always use [PCB_data/PIN_MAP.md](PCB_data/PIN_MAP.md).

## ⚠️ Open questions (not yet verified)

These are unresolved. The full list with details is the status table at the
bottom of [PIN_MAP.md](PCB_data/PIN_MAP.md). Update both places when one is
answered.

| # | Question | Why it matters |
|---|---|---|
| 1 | **Tube-opener servo** (decided 2026-11-28, **not yet tested on the servo**): signal from **J3 pin 1** (pin 30, through the L293D) via a **10k/4.7k divider**; 5 V from a buck converter on **J27** (12 V/GND only, SCL/SDA insulated). Firmware: `TUBE <deg>` in `Machine_gui` | The previous wiring (signal on J27 pin 3 = I2C SCL) made the servo twitch and probably locked up the I2C bus. Next PCB revision: a proper servo connector |
| 2 | **Microstepping:** are all solder jumpers JP1–JP10 still bridged on the physical board? The design defaults are all 1/16. **U2, U3, U5 and U7 now hold modified A4988s** (RESET/SLEEP to VDD, pin 6 bent out). They also need **MS3 wired to MS2** for 1/16: decided 2026-12-01, not yet soldered. See `PCB_data/PIN_MAP.md` section 1 | If one is cut, or the MS3 wire is missing, steps/mm is wrong for that axis. A plain A4988 doesn't work in a U socket at all |
| 3 | **J36→J37 cable** (Teensy → A4988 drivers) is **built reversed** (pin n → pin 9−n). M3/M4 run correctly. The M2 (excenter shaker) DIR line was faulty and has been repaired (2026-11-30). M1 (tube shaker) is intermittent: probably a loose wire at J32 | A wrong cable swaps STEP/DIR and the motors M1–M4. Check M1 with `Machine_gui` or the `pcb_test` pin test |
| 4 | **Endstop switch type:** NC per the user (2026-11-26). All inputs read "free" when not pressed, which fits NC; pressing each switch is not yet checked | Decides which level means "triggered" in firmware (`Machine_gui` assumes NC) |
| 5 | **Lid motor direction:** does pin 26 (CW) open or close the lid? It's implemented in `Machine_gui` (2026-12-02: LID Open/Close, Shakers page), assuming 26 = open with *Swap direction*, and NC lid switches. Not tested yet | The lid could drive the wrong way: test Close first, with a hand on Stop |
| 6 | **What do the new outputs drive?** The steppers are answered (M1 tube shaker, M2 excenter shaker, M3 tray carrier, M4 tray collector); the extra DC motor output **J3 is now the tube-opener signal**. **Mini servos answered (2026-12-01):** J9 = gripper jaw, J11 = gripper rod (continuous, timed: no rod switch input). In `Machine_gui`, not yet tested on the hardware | Test both, then decide whether the next PCB needs a rod-switch input |
| 7 | **Hardware verification is only partly done.** Done (2026-11-26): safety chain (`SAFETY 1`), I2C/MCP23017 at 0x20, and the **tray carrier + collector turn, home and run sequences** in `Machine_gui`. **2026-12-01:** after the repairs (PIN_MAP status item 11), **every motor runs**: X1+X2, Y, Z1, Z2, the pump and the excenter shaker. The tube shaker is intermittent. **Not yet done:** homing the gantry, the tube-opener servo. The pump's endstop (J15) reads "pressed" at rest | Continue per axis with `Machine_gui` (low speed, hand on the E-stop) |
| 8 | **I2C bus lock-up:** when the tray carrier reached its switch J24, the MCP23017 stopped answering until the Teensy was reset. **Likely cause:** the tube-opener servo's signal wire was on J27 pin 3 (I2C SCL). Moved to J3 (2026-11-28); confirm the lock-up is gone | Without the MCP there's no homing and no endstop protection. The firmware now copes with it (retry every 0.5 s, 100 kHz, "ENDSTOPS OFFLINE" in the GUI), but the cause must be found |

## Known firmware changes needed for the new PCB

Summary from [PIN_MAP.md](PCB_data/PIN_MAP.md):
- **Endstops** moved to an MCP23017 I2C expander (Wire2, pins 24/25, address
  0x20). The homing code must be rewritten, because the old code polls the
  endstop pins in a tight loop and I2C reads are too slow for that.
- **Centrifuge buttons** go through transistors now, so **HIGH = press**
  (inverted from the old firmware). The pins are also reshuffled (8–12).
- **Lid motor** now goes through an L293D on pins 26/27, and the lid switches
  moved to the expander.
- **New hardware:** 4 A4988 steppers (pins 0–7), an extra DC motor (pins
  30/31), and 6 new switch inputs.
- **Unchanged:** the 6 main steppers, EN pin 13, servo pins 28/29, and the
  safety input on pin 32 (LOW = safe). The E-stop and doors now also cut the
  24 V motor supply in hardware.

Removed on 2026-12-10 (user): the previous group's delivery (`Data_from_last_group_maynotbechanged/`) and its unchanged copy `Software_LabBot-main/`. Nothing used them; they are still in Git history: `git show 3d4bd02:<path>` or `git checkout 3d4bd02 -- Data_from_last_group_maynotbechanged`.

---

## What the previous group built

An automated **DNA-extraction machine**: a Cartesian gantry that moves Eppendorf
tubes between sample trays, a centrifuge, a vision station, and a tube-opener
station, and pipettes buffer and supernatant.

**Process (per tray, in batches of up to 12 tubes):**
pick tubes → load the centrifuge (the rotor is indexed with a rod on the
gripper) → spin → unload → camera finds the pellet/supernatant phase line →
open the tube → aspirate the supernatant → dispense it into the next tray.
Tray 1 goes to tray 2, then tray 2 goes to tray 3. Buffer is dispensed into
tray 2 while the first batch spins.

### Hardware

| Part | Details |
|---|---|
| Controller | Teensy 4.1, USB serial 115200 |
| Steppers | 6× TMC2209 in STEP/DIR mode, 1/16 microstepping, shared EN pin 13 |
| Axes | X (dual motor, auto-squared at homing), Y, Z1 (pipette), Z2 (gripper), PIP (plunger) |
| Steps/mm | X/Y = 100 (GT2, 16T), Z1/Z2/PIP = 400 (8 mm leadscrew) |
| Travel (mm) | X 0–610, Y 0–340, Z1 0–140, Z2 0–113, PIP 0–60 |
| Servos | A = gripper jaw (pin 28), B = continuous rod for rotor indexing (pin 29), C = tube-opener (pin 24) |
| Centrifuge | Controlled by "pressing" its front-panel buttons (pins 9–12), with an H-bridge lid motor and open/closed lid switches |
| E-stop | Pin 32 |
| Host | Raspberry Pi running the PyQt6 GUI |
| Camera | Trust GXT 1160 USB webcam with LED backlight, opened through V4L2 (Linux only) |

### Architecture in one paragraph

The GUI keeps all calibrated positions and recipe values in `settings.json`.
When START is pressed, `gui._make_handlers()` copies these values into the
module-level globals and config dataclasses of each station module. It then
starts `RecipeRunner` in a `QThread`. Each station method calls the
synchronous methods of `GantryController` (`move`, `grip`, `pipette`, …). These
send one text command each and wait for `ok` / `done move` from the firmware.
All moves follow the same pattern: raise Z to the safe height, travel in XY,
then make a 45° diagonal approach.

---
