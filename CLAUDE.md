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
| `Test_Programs/` | Small standalone scripts that test one subsystem at a time and verify the new PCB. Each test has its own subfolder with a README. Existing: `stepper_test/` (2 independent A4988 steppers + homing endstops on an Arduino Uno: PlatformIO firmware in `firmware/`, tkinter GUI in `gui/`; protocol prefixes every command/reply with the motor number). Working on the bench; open issues are listed in its README section 5. Also `pcb_test/`: bring-up of OUR PCB on the Teensy 4.1 (dropdown selects any of the 10 drivers: TMC2209 X1/X2/Y/Z1/Z2/PUMP = U2–U7 and A4988 M1–M4 = A1–A4; motion and the STEP/DIR pin test go to the selected one; safety pin 32, pin test, I2C scan on Wire2), with a staged procedure in its README. Also `machine_test/`: the paged control program, **in use on the real PCB** (pages (2026-12-01): **Gantry & toolhead** (key `gantry`: X, Y, Z1, Z2), **Tray carrier & collector** (`tray`), **Shakers, Pump & TubeOpener** (`shakers`: tube shaker, excenter shaker, pump, tube-opener servo; the old `exc`/`tube` sequences migrate there via `OLD_PAGE_KEYS`), **Main Control** (`main`, `main_sequence.py`). Main Control holds a sequence of **saved page CSVs**: actions `RUN <file> ×n`, `WAIT ms`, `PAUSE <message>` (a Continue dialog), and `HOME_ALL` (`HOME_EVERYTHING_ORDER`, panel Home speeds, alone in its step). The same step = parallel, which is only allowed when the axes are disjoint (checked). Files are stored by name, in `gui/sequences/main/`, and remembered as `settings["main_sequence"]`. While it runs, `app.master` is set and the page Run / Home all buttons are refused. Every page has a **Home all** button (`PAGE_HOME_ORDER` in `axes.py`; Main Control = every axis), which homes at the panel Home speeds. Home orders are lists of steps (same step = together): gantry Z1+Z2, then X+Y (user, 2026-12-02); `home_rows()` builds the runner rows. Keys are ignored when the focus is in another window (`_key_elsewhere`: the Pi's Tk file dialog has Tcl-only entry widgets). Only one runs at a time (`app.home_runner`). Page keys are what `settings.json` uses: keep them when renaming tabs. Tube opener: `TUBE <deg>`/`OFF`/`S`/`?`, pin 30 via J3, `Servo` library, 0–120°, sequence action `SERVO` (Shakers page). The firmware has a generic angle-servo table (`servos[]`: TUBE, GRIP), so `GRIP` works the same way. The gripper is on the Gantry page: jaw `GRIP` (J9, pin 28, 0–90°) and rod `ROD` (J11, pin 29, continuous, timed, `RodPanel` with Extend/Retract ms, speed %, swap; sequence action `ROD` EXT/RET uses the panel values at run time). The angle servos' named positions (`TUBE`/`GRIP` in positions.json) are their panel buttons. The controls column is a `ScrollColumn`, so it scrolls when it's taller than the window. **Units (2026-12-02):** the gantry axes X/Y/Z1/Z2/PUMP are in **mm** and **mm/s** in the whole GUI (`STEPS_PER_MM` in `axes.py`: 100 / 400; `units.py` converts right before sending; the firmware stays in steps). Tray and shaker axes stay in steps. Old settings and positions.json values are converted once (the axis setting `"unit": "mm"`, the positions.json `"units"` marker). Speed `sync` = "arrive together": the runner scales the speeds of a step's sync rows from their distances (`_arrive_together`, uses the panels' `pos_steps`). `sync N` = a LEAD at speed N, plain `sync` = a FOLLOWER (calculated) when the step has a lead, else its default counts (`plan_sync` in sequence.py; max speed clamps the step). Gantry editor: checkbox "arrive together" + "lead"; ONE lead per step, set automatically (`_fix_leads`, first ticked axis for multi rows; existing rows first when the lead is unticked), `sync lead` = lead at the axis default speed (run time); loaded files are never changed; the table shows estimated speeds (`_sync_estimates`) (user, 2026-12-03). A named GOTO's steps column is an **offset**. "Fill from previous group" fills EMPTY gantry values from `PREVIOUS_GROUP_POINTS/TEACH` (their settings.json). Building blocks `gantry_toolhead/pick_tube_v1`, `place_tube_v1` are built from their tube_handler (45° approach). **Tray carrier rework (2026-12-03):** `Tray 1–4 position` (absolute, seeded once from the old `Tray k position 1` via `SEED_FROM`; the old `Tray k position 1/2` are REMOVED from every positions.json via `DROPPED_AXIS_POSITIONS`, user 2026-12-04; the old tray sequences in `tray_carrier_collector/` were deleted; tray blocks = collect_tray_1, switch_tray_1_to_2 / 2_to_3 / 3_to_4, deliver_tray_4_back) + single-axis calculated positions `AXIS_APPROACH` (CARRIER: entry/leave, ONE offset in steps shared by the four trays; store `axis_approach`, `_split_axis`, `axis_kinds`; card box in ListView). Arrive together on every page with ≥2 motor axes; `sync lead` with an empty speed = auto (position speed → default). **Building Blocks page (2026-12-03, `blocks_page.py`):** the 2nd tab (key `blocks`, `SEQ_FOLDERS["blocks"]` = `building_blocks/`, sub-folders tray/gripper/stations/pipette, `descriptions.json`); left = tree + description, right = a `SequencePanel` with ALL axes/servos/rods/lid (`app.seq_panels["blocks"]`, `on_saved` refreshes the list). Block rules: no HOME, gantry blocks start+end at Safe travel height, entry→position→action→leave, station hand-off (tube shaker / camera) ends/starts at the entry. **Centrifuge (2026-12-05, user's 7 blocks):** `stations/centrifuge_open_lid` / `close_lid` (safe → `CLEARZONE` → LID), `centrifuge_run` (WAIT 1000, simulated), `centrifuge_index` (rod EXT, `ARC` 360, rod RET), `centrifuge_go_to_position_1..12` (`ARC hole N`), `gripper/place_tube_in_centrifuge` / `pick_tube_from_centrifuge` (at the point *Centrifuge tube position*, entry/leave/release like the mounting position, seeded once from it via `SEED_FROM`; the mounting position is no longer a default point and the user removes it: entry/leave/release are the relative ones); test `main_sequences/centrifuge_test_v1`. `DANGER_ZONES` / `ARCS` in `axes.py`: zone = 2 taught corners + exit point; lid Open AND Close (panel, keys, LID rows) refused while X/Y are inside or not homed (`lid_move_refused`; untaught = no lock); rotor circle = points *Centrifuge rotor centre* + *Centrifuge index start* (previous group's values 485/81, 502/81/Z2 61, to fine-tune), 36 chords of 10° at 7.5 mm/s (the rod is fragile: slow, small steps), direction + "hole after Index" in positions.json `arcs` (Positions tab card of the rotor points). The hole at the window is `store.rotor` (NOT saved; None at start / STOP mid-ARC / disconnect); *Centrifuge rotor catch* is calculated from it. CLEARZONE / ARC count as X+Y (`row_axes`), ARC alone in its step. Plan: `~/.claude/plans/pasted-content-id-9a12-i-need-keen-crab.md`. **Home ALL (job 1):** `HOME_EVERYTHING_ORDER` items = axis / ("HOMEPOS", ax) / ("SERVO", s, pos) / ("ROD", r, way) via `home_rows()`; step 1 Z1+Z2+collector+GRIP Open+ROD RET, step 2 X+Y+pump+tubeshaker HOMEPOS+excenter+carrier; `HOME_ALL_CHECK` shown first (MasterRunner PAUSE `then=`, button askokcancel). Main Control is the first tab; it is two halves (2026-12-03): the queue (`MainSequencePanel`) | `SequenceLibrary` (tabs per page = tree of its `SEQ_FOLDERS` folder + Saved Main Control; Add to queue / Add to selected step (axis clash refused) / Open in queue). Don't name a tkinter widget method `_name` (it's tkinter's own attribute). The GUI opens with a start screen over the window (`_show_start_screen`: "WELCOME MR GEEK" + "Start the program", user 2026-12-03). Axis pages are two equal halves (`uniform="half"`): controls (stacked, `ScrollColumn`) | sequence (editor in two rows). **Positions tab (2026-12-02, `positions_page.py`):** the last tab (key `positions`) holds every named position and the default speeds, one sub-tab per machine page; gantry = inner tabs Points (table X/Y/Z1/Z2 + card) / Numbered groups (clickable grid, colours taught/corrected/calculated) / Servo angles; other pages = a list grouped by axis + card. Card buttons are under the title so they stay visible on small screens. Every sub-tab starts with a `JogBar` (keys, now, jog speed = the panel's own `speed_var`, exact go-to). Points/groups: Use current / Go to = the TICKED axes, `← now` = one axis; group corrections are per axis. Groups (2026-12-04): teach points are grid CELLS, not numbers: the 4 corners p1 / c_tr / c_bl / q1 (green), plus the older p2 / row2 / q2 / qrow only while they hold a value; `group_calc` = taught value, else bilinear through the 4 corners when all 4 have that axis (`corners_taught`, `_bilinear`), else a least-squares grid a + b*col + d*row; `group_misfit` shows the fit. Tip trays (`neighbours=True` in DEFAULT_GROUPS, user 2026-12-06): 3 teach cells per corner = corner + its row / column neighbour (p2/row2, tr_h/tr_v, bl_h/bl_v, q2/qrow = `NEIGHBOUR_KEYS`), 12 in all; with the 4 corners taught the bilinear surface is a least-squares fit through every taught cell (`_bilinear_fit`, `_lsq`; only 4 = exact as before). Numbering (user, 2026-12-04): group key `numbering` rows / columns (`grid_cell`, `grid_number` in positions.py); tip trays + final tray = columns: 1-12 down the LAST column (old 8 -> 1, old 96 -> 12, old 89 -> 96, old 1 -> 85; tray 2 the same from 97), tube tray stays rows. Only the numbers changed, not the layout. Old files are renumbered once on load (`_renumber`: corrections move to the new number of the same cell); teaching a corner that holds a correction replaces it. pick_tip_8 -> pick_tip_1, pippete_tip_collect_sequence tip 9 -> 86 (same places). **Entry / leave (2026-12-02):** a group's `approach` = per-axis mm offsets `entry` / `leave` from each number's own (grip) position, edited in the Numbered groups card; names `<group> <n> entry|leave` (`split_name`, `approach_value`); default only Tray tube position: entry X+30/Z2-30, leave X-30/Z2-30 (the user: a tube goes in and out of the tray only at 45°, or the toolhead hits something). Example `pick_tube_1_test_v3.csv`. Jog keys work there for the sub-tab's page (`_key_target` → `positions_page.current_key()`). Text is `FONT_STEP` (+1 pt, `ui.py` `bump_fonts`) bigger, the user's choice for the big screen (+2 was too big); fixed font tuples in the code are already +1. **Keys (2026-12-02, user's choice):** gantry Q/A = Z1 up/down, W/S = Z2 up/down (the U/D Z selector is gone), one-press E/D/C = GRIP Closed/Open/Wide open (2026-12-03), R/F = ROD EXT/RET; shakers Q/A = pump suck/blow (pump buttons Blow/Suck, Suck = forward like the previous group's aspirate, unverified), one-press W/S = TubeOpener Open/Closed, E/D = LID OPEN/CLOSE. Jog keys in `PAGES`, one-press keys in `KEY_ACTIONS` (`axes.py`); one-press ignores auto-repeat (`app.held`, 150 ms release grace for Linux). `ui.py` also holds `ScrollColumn`. Saves use `replace_file` (retries: OneDrive can lock the file). **Max travel (2026-12-02):** `<axis> MAX <steps>` (0 = off), enforced by the firmware only after a HOMED (Z/INV/HD clear it); panel field "Max travel from home" (settings key `max`, default `max_travel` in `AXES`: Y = 342 mm, the user's limit: Y skips steps beyond it). Tray axes have a third default speed, `collect_speed` ("Wait → collect", `COLLECT_SPEED_AXES`). Row speed values:
- `default` = the axis default move/home speed, ignoring the position's speed; this is the editor's choice for new rows (the user's rule: "always the default unless chosen otherwise");
- empty = the original auto (position speed → default); old files keep it, so don't reinterpret it;
- `collect` = the wait→collect speed, falling back to `default`;
- a number = custom.

`tray_N_collect_v2` = v1 with `default` everywhere, except tray 1 step 2 (custom 775/5600), and `collect` on the collector's Wait→Collect moves. Positions (2026-12-01, names from the user):
- **Gantry:**
  - **points** = the same name on X/Y/Z1/Z2 (`GANTRY_POINTS`);
  - **numbered groups** (`DEFAULT_GROUPS`: Tray tube 1–36, Pipette tip tray 1 = 1–96 and tray 2 = 97–192 (group key `start`; 8 per row, user 2026-12-03; the old empty `Pipette tip` is dropped via `OLD_GROUPS`), Final tray 1–96) are calculated from the 4 taught corners (older files: 1, 2, per_row+1), with per-number corrections ("fix");
  - names are like `Pipette tip tray 2 105`;
  - **points can have entry / leave too** (`POINT_APPROACH` defaults, `point_approach` in positions.json, `_split_point`): gripper points entry X+30/Z2−30 (centrifuge also leave X−30/Z2−30), pipette points (ExcenterShaker pipette, Buffer) and the tip trays entry X−30/Z1−30 (user 2026-12-03). New points TubeOpener tube position, ExcenterShaker pipette position;
  - Positions tab keys: lists = arrows jog; value fields = letter keys jog (`_on_positions_tab`);
  - kinds `APPROACH_KINDS` = entry, leave, release, dismount (2026-12-03): release Z2 +0 on Tray tube + Centrifuge, ONE point "Pipette dismount position" (was 1 and 2; `POSITION_RENAMES` + `DROPPED_POINTS` + `canonical_name` in axes.py, migrated once) with only dismount Z1 +0 (+0 = no distance given yet); a kind missing in a file gets its default, a cleared one stays cleared; which kinds a point / group HAS = tick boxes ("Has:"), stored as `point_kinds` / group `kinds` (old files: the kinds with an offset); unticked = hidden + no name, offsets kept;
  - Positions tab: all axes start ticked; the JogBar shows homed per axis (`panel.homed`: HOMED reply / `MAX` query reply `MAX n homed`, cleared by Z/INV/HD, None when disconnected) (user 2026-12-03);
  - gripper GRIP positions = Closed 66 / Open 60 / Wide open (not set; the release) (user 2026-12-03); old names via `POSITION_RENAMES` (renamed in positions.json once, read as the new name in check_row / has / get);
  - Positions undo (2026-12-03): every `PositionStore` write keeps the previous positions.json in `gui/positions_history/` (gitignored, newest 100; `_write_text`/`history`/`changes_to`/`undo`/`restore`); Undo + History… on the Positions tab, plus a "Key control" button (focus out of a field; label shows the state; no emoji/symbols in button text, user 2026-12-03); undo/restore archive the replaced version as before-undo/before-restore. Every position change on the Positions tab (Save, Use current, ← now, group teach / correct / clear, offset saves, rotor settings) first asks "Are you sure?" with old -> new values (`sure()` in positions_page.py; no change = no question; user 2026-12-05). Building Blocks page: clicking a block opens it in the editor at once (asks first if the editor has unsaved changes; no Open in editor button). **N blocks (user, 2026-12-05):** `{n}` in a position name (`N_TOKEN`, `uses_n` / `apply_n` in positions.py) = the number chosen at run time: Main Control row column `n` (library N box, row editor N field; `check_main_sequence` refuses a missing / out-of-range N), the SequencePanel's N box next to Run. Blocks `pick_tube_n_from_tray`, `place_tube_n_in_tray`, `pick_tip_n` (`Pipette tip {n}`: alias `GROUP_ALIASES` in axes.py, 1-96 tray 1, 97-192 tray 2), `eject_into_final_tray_n`; old Main Control files naming the `_1` blocks are read as the N block with N 1 (`BLOCK_RENAMES` in main_sequence.py, files not edited). Editor: number box accepts `n`. Tests: use `PositionStore(path=<scratch copy>)` (its history goes next to that file) or remove the new history files afterwards;
  - Positions tab Go to (points, groups, entry/leave) = `send_goto_together` in positions.py: the ticked axes arrive together, each limited to its own speed (user 2026-12-03);
  - in the editor, the ticked axes give one GOTO row each in the same step.
- **Shakers page:** TubeShaker tube in and out, TubeShaker/ExcenterShaker Inner/Outer, Pump Neutral / fill 5 ml. The tube shaker's Home + position (`home_pos="TubeShaker tube in and out"` in `AXES`: a position NAME) = home, then to that position at the panel Home speed; HOMEPOS rows follow it (user 2026-12-03).
- **Servo positions** are angles under `TUBE` (Open/Closed/Load); they are the servo panel's buttons, and SERVO rows can name them. They were seeded from the old `settings.servos.TUBE` presets.
- `positions.json` keeps `groups` and `seeded`: new default names are added once, and a removed one stays removed. Axis-prefixed protocol (`X F`, `CARRIER M 400` relative, `CARRIER G 24000` absolute, global `E`/`STOP`/`SAFE?`/`I`/`STATUS`); X1+X2 move together with X2 opposite; homing on MCP23017 endstops (NC); constant speed, no ramp. Per-page sequences: rows with a **step number**, same step = run in parallel; actions `MOVE`/`GOTO`/`HOME`/`HOMEPOS`/`WAIT`/`SERVO`; CSV header `step,action,axis,steps,speed,position` (old files without `step` load as one row per step, without `position` = manual GOTO numbers). **Values that are looked up when a row runs:**
- a named GOTO (`position` column) uses `gui/positions.json`;
- an empty speed means "auto": the position's speed, then the axis default home/move speed (also in `positions.json`), then the axis panel's speed;
- `HOMEPOS` uses the axis panel's "After home" steps and speed (collector only, `home_pos=True` in `axes.py`).

So editing a position or a speed changes every sequence that uses it.

**`settings.json` and `positions.json` are NOT in Git** (`.gitignore`). Every machine (laptop, Raspberry Pi) keeps its own. The repository has `settings.example.json` and `positions.example.json`, which the GUI reads only when that machine has no file of its own yet. They are the user's machine data: don't overwrite them, and back them up in tests. The Pi never changes code. It pulls, and it pushes **only** `gui/sequences/**` plus a copy `gui/positions.<hostname>.json`, through the launcher's "Send sequences to GitHub" button. The button commits only those paths FIRST (changed code is listed and stays local, user 2026-12-04), then `pull --rebase --autostash`, then push; it stops only on a real conflict (names the file, aborts the rebase) and never forces. This needs the deploy key with write access (Pi guide part 8). The launcher shows GitHub status under both buttons (fetch every 60 s: behind / unsent sequences / positions copy changed / unpushed commits), and asks before starting a GUI while behind. Its setup guide is `Test_Programs/machine_test/RASPBERRY_PI.md`. Also `launcher/`: `launcher.py` is one window that starts a GUI, runs `git pull`, and uploads Teensy firmware. On the Pi it autostarts from `~/.config/labwc/autostart` (part 7 of the Pi guide). It flashes `firmware/prebuilt/firmware.hex` with `teensy_loader_cli`. On the laptop, without that tool, it uses `pio` upload. Files: `positions.py` (store + default-speeds table), `positions_page.py` (Positions tab), `ui.py` (font size, ScrollColumn), `units.py`, `servo_panel.py`, `sequence.py` (runner, editor, CSV, MOVE → GOTO). `SimLink` test mode. GUI settings auto-save to `gui/settings.json` (½ s after a change). The user's own sequences are in `gui/sequences/`, in one folder per page (2026-12-01, `SEQ_FOLDERS` in `axes.py`): `main_sequences/` (Main Control), `gantry_toolhead/`, `tray_carrier_collector/` (holding `first_tests/`, `full_sequence/`, `subsequences_for_tray_1-4/` = `full_sequence_tray_collect_v2` split after each HOMEPOS, only tray 1 homes) and `shakers_pump_tubeopener/` (`first_tests/excenterShaker_v1`). Each page's Save/Load opens its own folder. Don't change their behaviour without asking; edit copies under new names. Main Control RUN stores the path relative to `gui/sequences/`, and old bare names are resolved by `resolve_name`. The Teensy is on **COM8** (since the swap on 2026-11-30; the GUI finds it automatically) |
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

1. **Tube-opener servo:** decided by the user (2026-11-28): signal from J3 pin 1 (pin 30 through the L293D, about 10.5 V) via a 10k/4.7k divider; 5 V from a buck converter on J27 (12 V/GND; pins 3/4 = I2C must stay unconnected). Implemented in `machine_test`, **not yet tested on the servo**. Never put a servo signal on J27 or pin 24.
2. **Microstepping jumpers JP1–JP10:** are they still bridged (1/16)? Not checked on the board. **U2, U3, U5 and U7 hold modified A4988s** (pin 6 bent out, RESET+SLEEP to VDD; see PIN_MAP.md section 1). MS3 is wired to MS2 (**soldered 2026-12-02**), so X, Z1 and the pump run at 1/16 like the TMC2209 axes: 100 steps/mm X/Y, 400 steps/mm Z1/Z2/pump, the same as the previous group's config.h. Never suggest a plain A4988 for a U socket.
3. **J36→J37 cable:** built reversed (pin n → 9−n) per the user. M3/M4 run correctly; the M2 DIR line was repaired (2026-11-30). M1 (tube shaker) is intermittent, probably a loose wire at J32.
4. **Endstop switch type:** the user says NC (2026-11-26), so HIGH = triggered. All inputs read "free" when unpressed, which fits NC, but pressing each switch hasn't been checked.
5. **Lid motor direction** (pin 26 CW: open or close?). Implemented in `machine_test` (2026-12-02) as `LID OPEN|CLOSE [ms]`, `LID S`, `LID INV 0|1`, like the previous group's Centrifuge.cpp:
   - Open = press the centrifuge's Open button (pin 8 HIGH, 150 ms), then the motor until the lid "open" switch (J17 GPA1);
   - Close = the motor until the "closed" switch (GPA2);
   - "Max time" in the panel, in seconds: 5 s by default, max 60 s (firmware `LID_TIMEOUT_MAX`); the status shows how long a move took. No speed control (pins 26/27 aren't PWM);
   - stopped on STOP / safety open (the 12 V motor isn't cut by the E-stop).

   The direction (pin 26 = open assumed, swap in the GUI) and the switch polarity (NC assumed) are **unverified**. `LidPanel` is on the Shakers page, with sequence action `LID` Open/Close.
6. **Mini servos 1/2 — answered (user, 2026-12-01):** J9 (pin 28) = gripper jaw (`GRIP`, 0–90°, 750–2250 µs), J11 (pin 29) = gripper rod, continuous rotation (`ROD EXT/RET <ms> [pct]`, **timed**: there's no rod switch input on our board). Both are on the Gantry & toolhead page and **not yet tested on hardware**. (Also answered: M1–M4 = tube shaker, excenter shaker, tray carrier, tray collector; J3 = tube-opener signal.)
7. **Hardware verification is partial.** Verified: safety chain, I2C at 0x20, tray carrier + collector (jog, home, sequences). 2026-12-01: every motor runs; the tube shaker is intermittent. Not done yet: homing the gantry, the tube-opener servo. The pump's endstop J15 reads "pressed" at rest. The incident log and its rules are PIN_MAP.md status item 11.
8. **I2C bus lock-up:** the MCP23017 stopped answering when the carrier reached its switch J24, until a Teensy reset. Likely cause: the tube-opener servo signal wire on J27 pin 3 (SCL); now moved to J3. Not yet confirmed that it's gone.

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
- **Teensy 4.1 (`pcb_test`, `machine_test`) is on COM8** (it was COM5, then COM6).
  - Upload: `"$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d <absolute path to firmware> -t upload`.
    It uses the Teensy Loader (`teensy-gui`), so don't pass `--upload-port`.
  - "No Teensy boards were found" or no COM port almost always means no USB
    data connection: an unplugged or charge-only cable. A **red LED** on the
    Teensy means the bootloader is waiting for an upload.
  - `pio` reports SUCCESS even when nothing was flashed. Confirm that the COM port is
    back, then send query-only commands: `SAFE?`, `I`, `<axis> ?`,
    `<axis> W`, `STATUS`.
  - `pcb_test` and `machine_test` use **different firmware**. Upload the one
    that matches the GUI being used.
  - Every build of `pcb_test` or `machine_test` rewrites
    `firmware/prebuilt/firmware.hex` and `BUILD_INFO.json`. This is done by
    `copy_hex.py`, set in `extra_scripts`. **Commit `prebuilt/` together with
    every `src/` change.** The Pi launcher flashes that file, and it refuses to
    when the hash of `src/` doesn't match.
  - The Teensy's COM port changes when the Teensy is swapped (COM5, COM6, COM8
    so far). Check it with `python -m serial.tools.list_ports`.
- **Sequence and firmware pitfalls in `machine_test`:**
  - **Step timing (2026-12-03):** the firmware uses `firmware/lib/AccelStepper/` (a copy of 1.64, not `lib_deps`) with ONE patch in `runSpeed()`: the next step is timed from when the step was due (`_lastStepTime += _stepInterval`, catch-up up to max(3 steps, 1 ms)). The original lost every late step (the ~0.5 ms MCP23017 read every 1 ms while moving), so axes ran slower than set and Z1/Z2/pump (400 steps/mm) lost more than X/Y: "arrive together" moves didn't. Don't switch back to the registry library.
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
  `gui/settings.json` and `gui/positions.json`** around it, because the GUI
  auto-saves both. Read positions with `pos_var` only after the motion has
  finished: `SimLink` reports POS every 100 ms.
- When converting the user's sequences (MOVE → GOTO, named positions, auto
  speeds), save a **new file** (`_v6`, `_v7`, …) and check in test mode that it
  sends the same commands as the original.
- PowerShell 5.1 mangles `"` inside `python -c "…"`, and `Set-Content -Encoding
  utf8` adds a BOM. Use the Edit tool or a script file in the scratchpad instead.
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
