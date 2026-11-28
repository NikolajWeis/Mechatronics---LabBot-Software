# CLAUDE.md — Mechatronics robot project (software folder)

## HARD RULE: `Data_from_last_group_maynotbechanged/` is READ-ONLY

`Data_from_last_group_maynotbechanged/` holds the previous group's complete
delivery (code, firmware, guides). It is kept **unchanged as a reference for
comparison**. In every session:

- **Never** edit, write, rename, move, delete, or reformat any file in that folder
  or its subfolders. That includes "small fixes", typo fixes, comment changes,
  adding files (including README/CLAUDE.md files), and deleting `__pycache__`.
- **Never run code from inside that folder.** Side effects would change it:
  - `gui.py` **overwrites `settings.json` on close** (`closeEvent` → `_save_settings`).
  - Running any Python there creates or updates `__pycache__/`.
  - `pio run` in `Software_LabBot-main/` creates a `.pio/` build folder.
- Reading, searching, and diffing against it is fine and encouraged.
- If a task seems to need a change there, stop and tell the user. Do the work in
  a copy instead (see below).

This rule is an instruction only; nothing in the tooling enforces it, so
follow it strictly. Reading from the folder is fine, and so is copying *out*
of it into another folder when asked. Writing *into* it is never allowed.

## Folder layout

| Folder | Purpose |
|---|---|
| `Data_from_last_group_maynotbechanged/` | Read-only reference (see above) |
| `Software_LabBot-main/` | **Our working copy** of the program. All changes to the main program go here |
| `Test_Programs/` | Small standalone scripts that test one subsystem at a time and verify the new PCB. Each test has its own subfolder with a README. Existing: `stepper_test/` (2 independent A4988 steppers + homing endstops on an Arduino Uno: PlatformIO firmware in `firmware/`, tkinter GUI in `gui/`; protocol prefixes every command/reply with the motor number). Working on the bench; open issues are listed in its README section 5. Also `pcb_test/`: bring-up of OUR PCB on the Teensy 4.1 (dropdown selects any of the 10 drivers: TMC2209 X1/X2/Y/Z1/Z2/PUMP = U2–U7 and A4988 M1–M4 = A1–A4; motion and the STEP/DIR pin test go to the selected one; safety pin 32, pin test, I2C scan on Wire2), with a staged procedure in its README. Also `machine_test/`: the paged control program, **in use on the real PCB** (pages for gantry+toolhead, tray carrier+collector, tube shaker, excenter shaker). Axis-prefixed protocol (`X F`, `CARRIER M 400` relative, `CARRIER G 24000` absolute, global `E`/`STOP`/`SAFE?`/`I`/`STATUS`); X1+X2 move together with X2 opposite; homing on MCP23017 endstops (NC); constant speed, no ramp. Per-page sequences: rows with a **step number**, same step = run in parallel; actions `MOVE`/`GOTO`/`HOME`/`WAIT`; CSV header `step,action,axis,steps,speed` (old files without `step` load as one row per step). `SimLink` test mode. GUI settings auto-save to `gui/settings.json` (½ s after a change). The user's own sequences are in `gui/sequences/` (e.g. `tray_collect_v1.csv`, `tray_collect_v2.csv`): don't change their behaviour without asking. The Teensy is on **COM5** |
| `PCB_data/` | Our KiCad project: the source of truth for pins and wiring. Top sheet `PCB_Kicad.kicad_sch` plus the sheets `a4988_motors`, `stepper_motors`, `dc_brush_motors` and `sikkerhed`; board file `PCB_Kicad.kicad_pcb`; custom footprints in `KICAD_LIBS.pretty/`. **Start with `PCB_data/PIN_MAP.md`**: the pin map plus the open questions. Update it whenever something is verified or changes |

**Our PCB has changed a lot compared with the previous group's:** many pins
have moved and new hardware has been added. The pin numbers in the reference
`config.h` are therefore **not** valid for our board. Don't trust a pin number
until it has been checked against our schematic.

### Unresolved: never guess these

The questions below are **not answered yet**. Don't invent an answer in code.
Flag them, ask the user, or leave a clear `TODO` that names the question. The
details are in the status table at the end of `PCB_data/PIN_MAP.md`; keep that
table and the copy in README.md in sync.

1. **Tube-opener servo:** it has no pin or connector on the new board (old pin 24 is now I2C SCL). Never route it to J27 or pin 24.
2. **Microstepping jumpers JP1–JP10:** are they still bridged (1/16)? Not checked on the board.
3. **J36→J37 cable:** built reversed (pin n → 9−n) per the user. M3/M4 run correctly, so pins 4–7 are right; M1/M2 (pins 0–3) aren't confirmed yet.
4. **Endstop switch type:** the user says NC (2026-11-26), so HIGH = triggered. All inputs read "free" when unpressed, which fits NC, but pressing each switch hasn't been checked.
5. **Lid motor direction** (pin 26 CW: open or close?).
6. **What the extra DC motor and mini servos 1/2 drive.** (M1–M4 are answered: tube shaker, excenter shaker, tray carrier, tray collector; see PIN_MAP.md)
7. **Hardware verification is partial.** Verified: safety chain, I2C at 0x20, tray carrier + collector (jog, home, sequences). Not run yet: gantry X/Y/Z, pump, both shakers.
8. **I2C bus lock-up:** the MCP23017 stopped answering when the carrier reached its switch J24, until a Teensy reset. Cause unknown (J24 wiring or motor noise).

## Working with the test programs (lessons learned)

- **The firmware must be uploaded after every change to `main.cpp`.** GUI
  changes only need a GUI restart.
  - Upload: `"$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d <absolute path to firmware> -t upload --upload-port COM4`.
    Use an absolute `-d` path, and pass `--upload-port` if auto-detection fails.
  - The GUI or the Serial Monitor must be closed first, because they hold COM4.
  - After uploading, verify with a short pyserial script that only sends
    queries (`1?`, `2W`), never motion commands.
  - "No reply from Arduino" in the GUI almost always means the matching
    firmware isn't uploaded.
- The bench Arduino is an **Uno R3 on COM4**. Python 3.13 with pyserial is
  installed; use `python -m pip`.
- **Teensy 4.1 (`pcb_test`, `machine_test`) is on COM5.**
  - Upload: `"$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d <absolute path to firmware> -t upload`.
    It uses the Teensy Loader (`teensy-gui`), so don't pass `--upload-port`.
  - "No Teensy boards were found" or no COM port almost always means no USB
    data connection: an unplugged or charge-only cable. A **red LED** on the
    Teensy means the bootloader is waiting for an upload.
  - `pio` reports SUCCESS even when nothing was flashed. Confirm that COM5 is
    back, then send query-only commands: `SAFE?`, `I`, `<axis> ?`,
    `<axis> W`, `STATUS`.
  - `pcb_test` and `machine_test` use **different firmware**. Upload the one
    that matches the GUI being used.
- **Sequence and firmware pitfalls in `machine_test`:**
  - `M` is relative and adds up; use `G` for absolute positions.
  - After homing, the firmware sends `HOMED` and then `DONE`. A runner must
    wait for both, or the late `DONE` ends the next move of that axis.
  - Every motion command must set `a.wasMoving = true`. Otherwise a motion
    that finishes in the first loop pass (homing while already on the switch,
    a 1-step move) sends no `DONE`, and the sequence hangs. `SimLink` doesn't
    show this bug, so test it on the machine.
  - While the MCP23017 is offline, every I2C call can block for 16–50 ms, so
    never poll a dead bus in the motion loop.
- Test GUI changes in test mode with a script, and **back up and restore
  `gui/settings.json`** around it, because the GUI auto-saves.
- Motor directions and labels were set from the user's hardware tests. Don't
  change `*_INVERT_DIR`, `*_HOME_DIR` or the Up/Down labels without asking.
- The user explains hardware behaviour in their own words. When something
  "doesn't work", check first whether it's the firmware upload, the supply or
  the wiring before changing code.

To compare against the reference, use read-only tools, e.g. Grep/Read on both
folders, or have the user run
`git diff --no-index Data_from_last_group_maynotbechanged/Software_LabBot-main Software_LabBot-main`.

## What the reference contains (short version)

DNA-extraction lab gantry: Teensy 4.1 firmware (PlatformIO, AccelStepper) plus a
Python/PyQt6 host (GUI + recipe) that talks to it over a USB serial text protocol.
See [README.md](README.md) for the architecture, file map, and review notes.
The previous group's own docs are `Software_LabBot-main/src/README.md` and
`src/HANDOFF.md`.
