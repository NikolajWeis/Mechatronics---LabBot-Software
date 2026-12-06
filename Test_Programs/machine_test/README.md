# Machine test: paged control program for OUR PCB

A control program for the whole machine on our PCB (Teensy 4.1). It has one
page per subsystem:

| Page | Axes | Keys (hold to jog, release = stop) |
|---|---|---|
| **Main Control** (first tab) | none: it runs a **sequence of the other pages' saved sequences** | – |
| **Gantry & toolhead** | X (X1 + X2), Y, Z1 (pipette), Z2 (gripper), gripper jaw + rod | ← / → = X, ↑ / ↓ = Y, **Q / A** = Z1 up / down, **W / S** = Z2 up / down. One press: **E / D / C** = gripper jaw Closed / Open / Wide open, **R / F** = gripper rod extend / retract |
| **Tray carrier & collector** | tray carrier, tray collector | ← / → = carrier, ↑ / ↓ = collector |
| **Shakers, Pump & TubeOpener** | tube shaker, excenter shaker, pump (plunger), **tube opener (servo)**, centrifuge lid | ← / → = tube shaker, ↑ / ↓ = excenter shaker, **Q / A** = pump suck / blow. One press: **W / S** = tube opener open / close, **E / D** = centrifuge lid open / close |

**One-press keys** (servos, rod, lid) send their command once per press. Holding
the key doesn't repeat it. The servo keys go to the named positions *Gripper
Open/Closed* and *TubeOpener Open/Closed*, so editing those angles changes what
the key does. The rod uses the panel's time and speed, and the lid the panel's
timeout. Keys don't act while you type in a field. On the **Positions** tab, the
keys of the open sub-tab's page work.

**Pump: Suck / Blow.** The pump buttons are **◀ Blow** and **Suck ▶**. Suck =
forward (away from the home switch), the same as the previous group's aspirate
(+mm). **Not yet checked on our pump:** if Suck pushes, tick *Invert direction*
on the pump panel.

**Esc = STOP ALL** on every page.

**Units (since 2026-12-02).** The gantry axes **X, Y, Z1, Z2 and the pump** use
**mm** and **mm/s** everywhere in the GUI: the panels, positions, sequences and
speeds. The tray carrier, tray collector and shakers stay in **steps**.
- The firmware still works in steps. The GUI converts with `STEPS_PER_MM` in
  `gui/axes.py`: X/Y 100, Z1/Z2/pump 400 at 1/16 step, the same as the previous
  group.
- Old saved speeds and positions of these axes are **converted once**, the first
  time the new GUI starts on a machine.
- Sequence files written before this with gantry or pump rows in steps would now
  be read as mm. There were none.

Each axis page is split into **two equal halves**: the axis controls (stacked,
they scroll when taller than the window) and the sequence.

Each axis page has:
- run / step / stop for each axis;
- **homing** on that axis's own endstop, like `stepper_test`;
- **Invert direction** and **Home toward**, saved between sessions;
- a **sequence** (queue) that can be saved as CSV.

All named positions and default speeds are on their own **Positions** tab (the
last tab), with one sub-tab per page. See [Named positions](#named-positions-the-positions-tab).

**Text size.** All text is one point bigger than Tk's default, for the big
screen. The sequence tables grow with the window. Change `FONT_STEP` in `gui/ui.py` to adjust it.

The **Main Control** page chains those saved sequences into a full run. See
[Main Control](#main-control-a-sequence-of-sequences).

> Until 2026-12-01 the pages were *Main controls* (gantry + pump + tube opener),
> *Tray*, *Tube shaker* and *Excenter shaker*. An old `settings.json` still
> loads:
> - the remembered excenter sequence moves to the Shakers page;
> - gantry rows for the pump or servo are skipped, with a message.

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

**Tube opener (servo).** It uses the extra-DC-motor output **J3**, plus a buck
converter on **J27**:

```
J27 pin 1 (+12 V) ──── buck IN+          J27 pins 3 + 4 (I2C SCL/SDA): NOT connected, insulated
J27 pin 2 (GND)   ──── buck IN− / OUT− ── servo GND (brown/black)
buck OUT+ (5–6 V) ──────────────────────── servo + (red)
J3 pin 1 ──[10 kΩ]──┬───────────────────── servo SIGNAL (orange/yellow)
                    └─[4.7 kΩ]── GND       J3 pin 2: NOT connected, insulated
```

- **J3 pin 1** is Teensy **pin 30**, driven through the L293D. It switches about
  0 / 10.5 V, and the divider brings that down to about 3.4 V. **Never leave out
  the divider.**
- **Pin 31** (J3 pin 2) is held LOW.
- Measure the buck converter's output **before** you connect the servo: it must
  be 5–6 V.
- The servo is **off at startup** (no pulses) until the first command.
- The **E-stop doesn't cut the servo's power** (the 12 V isn't switched by the
  relay). So the firmware releases the servo when the safety chain opens, and
  refuses new angles until it closes again.
- **Pin 30 has no hardware PWM**, so the pulses come from Teensy's timer-based
  `Servo` library. Its 544–2400 µs range is the same as the previous group's
  `PWMServo`, so their angles still apply: **open 120°, close 5°, load/unload
  15°**.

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

> **On the Raspberry Pi:** see [RASPBERRY_PI.md](RASPBERRY_PI.md) (connect the
> Pi, give it read-only GitHub access, pull new versions).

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
| **Max travel from home** | Linear axes. The furthest the axis may go from home (mm on the gantry, steps otherwise); type it and press Enter. Empty = no limit. **Y = 342 mm** by default: further than that it skips steps. The firmware enforces it **only after homing** (before that the position isn't trusted): a go-to / step / sequence row beyond it is refused (`ERR max travel: refused`, a sequence stops), and jogging stops there (`ERR max travel reached`). Moving back toward home is always allowed. Zero, Invert direction and Home toward cancel "homed", so home again |
| **Zero** | Set position to 0 without homing (the max travel is off until the next homing) |
| Dots | Endstop state (X has two: X1 and X2) |

**Home + position (tube shaker).** The tube shaker has a **⌂ Home + position**
button too (user, 2026-12-03): it homes on the index switch, then turns to the
position **TubeShaker tube in and out** (where it stands straight, so a tube can go
in and out), at the panel's **Home speed**. There's nothing to type on the page:
the row shows the position's value, and you set it on the Positions tab (Shakers,
Pump & TubeOpener → TubeShaker tube in and out). In a sequence (Shakers page):
`HOMEPOS TUBESHAKER` does the same and follows the position when it runs.

**Home + position (tray collector).** There's an extra row under the homing:
**After home: steps** (+ forward / − backward) and **speed**, plus a
**⌂ Home + position** button.
- It homes on the switch, then moves that many steps, e.g. to push the tray
  against its walls so it always ends up in exactly the same place.
- Positions still count from the switch (0), so after it the position shows
  the step count you set.
- If the extra steps go **toward the switch side**, turn off **Stop at switch**
  for the collector. Otherwise the firmware refuses the move while the switch
  is pressed.
- Which axes have this row is set with `home_pos=True` in `gui/axes.py`.

**Homing X squares the gantry.** X1 and X2 run toward home together, and each
stops on **its own** switch. When both are on their switches, both are zeroed.

**Home all** is at the top of **every page**. It homes that page's axes step by
step, each at its panel's Home speed. Axes joined with **+** home **at the same
time**; the next step starts when all of them are homed:

| Page | Order |
|---|---|
| Main Control (**Home ALL**) | asks the check first (toolhead empty, no tubes in the stations), then **step 1:** Z1+Z2, tray collector, gripper → Open, gripper rod → retract; **step 2:** X+Y, pump, tube shaker **Home + position** (straight), excenter shaker, tray carrier. The collector is always home before the carrier moves (the same as the `HOME_ALL` action) |
| Gantry & toolhead | Z1+Z2 → X+Y (both Z up first, then X and Y together) |
| Tray carrier & collector | collector → carrier (the collector first, out of the chain's way) |
| Shakers, Pump & TubeOpener | tube shaker → excenter shaker → pump |

Only one Home all runs at a time, and none while Main Control runs. STOP ALL /
Esc stops it. The orders are in `PAGE_HOME_ORDER` in `gui/axes.py`.

### Tube-opener panel (Shakers, Pump & TubeOpener page)

| Control | What it does |
|---|---|
| **Open / Closed / Load / unload** | One button per **named position** of the servo (`TubeOpener Open`, `TubeOpener Closed`, `TubeOpener Load / unload`). Each button shows its angle. Edit the angles on the **Positions** tab (Shakers sub-tab); a `SERVO` row that names the position uses the same angle. The first time, the angles are taken from the old preset boxes |
| **Angle + Set** (or Enter) | Turn the servo to any angle from 0 to 120° |
| **Release (off)** | Stop the pulses, so the servo goes limp |
| Angle display | The last commanded angle, or "off" |

A servo gives **no feedback**. The firmware reports "done" after an estimated
travel time (0.3 s + 8 ms per degree, so about 1.3 s for 120°). Under load,
for example a tight cap, it can take longer.

STOP ALL / Esc releases the servo only if it's still moving. A servo that is
holding a position keeps holding it.

### Centrifuge lid (Shakers, Pump & TubeOpener page)

This works like the previous group's `Centrifuge.cpp`.
- **▲ Open lid:** presses the centrifuge's own **Open** button for 150 ms (pin 8 →
  Q5 → J5 pin 5), which **unlocks** the lid. It then runs the **lid motor** (J2) the
  open way until the lid's **open switch** (J17, GPA1) is reached.
- **▼ Close lid:** runs the motor the close way until the **closed switch** (J17,
  GPA2) is reached.
- **■ Stop** stops at once. So do STOP ALL / Esc and an open safety chain. The lid
  motor runs on +12 V, which the E-stop does **not** cut, so the firmware stops it.
- **Max time** (seconds, default 5, max 60): a safety net. If the switch isn't
  reached in that time, the motor stops with `LID ERR timeout`. The motor has **no
  speed setting** (pins 26/27 are on/off), so a slower lid just needs a longer max
  time. After every Open / Close the status shows how long it took ("Done: switch
  reached after 6.2 s"): set the max time a few seconds above that.
- The **two dots** show the lid switches (green = reached). Already open or closed
  means it's done at once.
- **Swap direction:** which motor direction opens the lid **has not been checked
  on our board** (open question 5). The default is the previous group's: pin 26 =
  open.
- **First test:** use **Close** with a hand on **Stop**. If the lid tries to open,
  press Stop and tick *Swap direction*.
- The switch polarity (NC, HIGH = reached) is assumed, like the endstops. Check
  that the dots change when you press the switches by hand.
- In sequences: `LID` with **Open** or **Close** (`OPEN` / `CLOSE` in the CSV). The
  max time comes from the panel when the row runs.
- **Lock (2026-12-05):** Open and Close are refused while the gantry is inside the
  centrifuge's danger zone, or while X / Y aren't homed (see *Centrifuge blocks*). The
  bottom line shows which rotor hole is at the loading window.

### Gripper (Gantry & toolhead page)

**Jaw** (mini servo 1, **J9**, Teensy pin 28, 5 V from the board):
- It works like the tube opener: one button per named position: **Closed** (66°),
  **Open** (60°) and **Wide open** (the release position; no angle yet, set it).
  Closed / Open are the previous group's values. (Renamed 2026-12-03 from "Gripper
  Closed" / "Gripper Open": the old names in sequences still work and are read as
  the new ones.)
- Edit the angles on the **Positions** tab → Gantry & toolhead → **Servo angles**.
- There's also a free angle box (0–90°) and **Release (off)**.
- In sequences, use `SERVO GRIP` with an angle or a named position.

**Rod** (mini servo 2, **J11**, pin 29): a **continuous-rotation** servo on a
rack.
- Our board has **no rod switch**, so **⇥ Extend** and **⇤ Retract** run for the
  time in the panel (ms, max 20000), at **Speed %**, and then stop. **■ Stop**
  stops at once.
- Tick **Swap direction** if Extend moves the rod in.
- In sequences, use `ROD` with **Extend** or **Retract**. The time and speed come
  from the panel **when the row runs**, like `HOMEPOS`.
- **First test:** short times (e.g. 300 ms) and a low speed, to find out which
  way is out and how long a full stroke takes. Running against the end of the
  rack can strip the gears.

The controls column **scrolls** (wheel or scrollbar) when it's taller than the
window.

**Remembered between sessions** (`gui/settings.json`, loaded at start):
- per axis: speed, home speed, steps, **Invert direction**, **Home toward**,
  "Stop at switch";
- the last COM port, the open page and the window size;
- each page's **sequence table** and Repeat value, and the **Main Control**
  table. CSV files are still the way to keep several sequences.

The file is saved automatically **½ s after every change**. You don't need to
press Enter or close the window, so nothing is lost if the GUI crashes. On
every connect, the direction and speed settings are resent to the Teensy.

To get the defaults back, close the GUI and delete `settings.json`.

`settings.json` and `positions.json` are **not in Git**: every machine (laptop,
Pi) keeps its own. On a fresh clone, the GUI starts from
`settings.example.json` / `positions.example.json`.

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
| `HOMEPOS` | tray collector | – (shows "panel") | – |
| `WAIT` | – | pause in **ms** | – |
| `SERVO` | `TUBE` (Shakers page), `GRIP` (Gantry page) | **angle** (0–120° / 0–90°), or a named position such as `TubeOpener Open` / `Closed` | – |
| `ROD` | `ROD` (Gantry page) | **Extend** or **Retract** (`EXT` / `RET` in the CSV); time and speed from the rod panel | – |
| `LID` | `LID` (Shakers page) | **Open** or **Close** (`OPEN` / `CLOSE` in the CSV); runs to the lid switch, with the max time from the lid panel | – |

A `HOMEPOS` row is **Home + position**. Its homing speed, steps and speed are
**read from the collector's panel when the row runs**, so changing the panel
changes every sequence that uses it. In the CSV the row is just
`1,HOMEPOS,COLLECTOR,,`. **MOVE → GOTO** keeps a `MOVE` after a `HOMEPOS` as a
`MOVE`, because the end position depends on the panel.

A `SERVO` row finishes after the estimated travel time. If the next step needs
the cap fully open, put a `WAIT` in the same step, e.g. `SERVO TUBE 120` +
`WAIT 1500`. The previous group waited 1.5 s after opening and 2 s after
closing.

### Named positions: the Positions tab

The **Positions** tab holds every named position and the default speeds, saved in
`gui/positions.json`. It has one sub-tab per machine page:
- **Gantry & toolhead:** three inner tabs, **Points**, **Numbered groups** and
  **Servo angles** (the gripper).
- **Tray carrier & collector** and **Shakers, Pump & TubeOpener:** one list,
  grouped by axis.

Every view is a **list on the left** and a **card on the right** for the selected
entry. The card shows the stored value, the axis's live position (**now**) and
the buttons. A name without a value is shown in **orange**. The **Default
speeds** table is at the bottom of each sub-tab (on the Gantry sub-tab it's
its own inner tab, **Default speeds**).

**Key control, Undo, History…** (top right of the Positions tab).

**Key control:** after you click in a value field, the arrow keys move the cursor in
that field. Press **Key control** to leave the field: then every key controls the
machine again. The text next to it shows which it is (green "keys control the
machine" / orange "typing in a field").

**Undo / History:** Every save of the
positions keeps the version before it (in `gui/positions_history/`, per machine, not
in Git, the newest 100):
- **Undo** puts ALL positions back to how they were before the last change; press
  again to go one more change back. The line next to it shows what was undone.
- **History…** lists the earlier versions, newest first, and shows exactly what
  restoring one would change (e.g. `Tray tube position: taught p1 (X): 133.5 →
  134.68`). **Restore this version** brings it back. Undo and Restore keep the
  version they replace ("before an undo" / "before a restore"), so you can go
  forward again from History.

**Jog & go to bar** (top of every sub-tab). For each axis of that page:
- its **keys** (they work on the Positions tab, for the page of the sub-tab you're
  on), where it is **now**, and **✔ homed / ✘ not homed** (the Teensy's own flag:
  homed since it started; Zero, Invert direction and Home toward clear it; "homed ?"
  while not connected);
- **speed**: the jog speed. It's the same field as on the machine page, so a
  change here changes it there too;
- **go to**: type an exact position (mm or steps) and press Enter or ▶. The axis
  drives there at that speed. Nothing is saved; it's for getting to a spot.

The one-press keys of the page (gripper, rod, tube opener, lid) are listed on the
right. So you can jog to a spot and press **Use current** without changing tabs.

The default names:
- **Tray page:**
  - the collector has **Collect** and **Wait for carrier**;
  - the carrier has **Tray 1–4 position 1/2**.
- **Shakers, Pump & TubeOpener page:**
  - **TubeShaker tube in and out** (used by its Home + position), **TubeShaker
    Inner/Outer** and **ExcenterShaker Inner/Outer**;
  - **Pump Neutral** and **Pump fill 5 ml**;
  - **TubeOpener Open/Closed/Load / unload**. These are angles, and they are also
    the servo panel's buttons.
- **Gantry & toolhead page:** see *Gantry positions* below.

New default names are added to an existing `positions.json` once. The file
remembers them under `seeded`, so a name you remove stays removed. Your own
entries and values are never changed.

**Gantry positions.**
- **Points:** a table with one name per row and a value for **X, Y, Z1 and Z2**
  (mm). The defaults are:
  - TubeShaker tube position, TubeOpener tube position;
  - ExcenterShaker pipette position (the excenter shaker has no tube position);
  - Pipette dismount position (one point; it was 1 and 2 until 2026-12-03);
  - Buffer (CD2) solution pipette position;
  - Camera tube mounting position, Camera pipetting position, Camera pipette
    analysis position;
  - Centrifuge mounting position.

  Select a point, jog there **after homing**, and press **Use current (ticked)**:
  it takes only the **ticked** axes, so you can update one coordinate and keep the
  others. **← now** next to an axis takes (and saves) just that axis. Or type the
  values and press **Save**. Leave a value empty if the point doesn't use that axis.

  **Calculated positions of a point** (the box right of the card, and the *In / out*
  column of the list): like the tray tubes (below), a point can have an **entry**,
  **leave**, **release** and **dismount** point = the point + an offset per axis. Defaults (user,
  2026-12-03): the 45° approach, the gripper from the right, the pipette from the
  left:
  - **entry X +30, Z2 −30:** TubeShaker tube position, TubeOpener tube position,
    Camera tube mounting position, Centrifuge mounting position (that one also
    has **leave X −30, Z2 −30** and **release Z2 +0**);
  - **entry X −30, Z1 −30:** ExcenterShaker pipette position, Buffer (CD2)
    solution pipette position;
  - **Pipette dismount position** (ONE point, user 2026-12-03): only **dismount**
    (Z1 +0 at the start), no entry. The old "Pipette dismount position 1" became
    this point (its values kept; old names in sequences still work); an empty
    "position 2" is removed (a taught one would stay).

  **Has: entry / leave / release / dismount** (tick boxes at the top of the box,
  2026-12-03): only the ticked ones have input boxes and exist as names in
  sequences. Unticking one keeps its numbers, so ticking it again brings them
  back. They start ticked as listed above (groups: Tray tube = entry + leave +
  release, pipette tip trays = entry, Final tray = none).

  **release** and **dismount** start at **+0** (= the point itself): no distance was
  given yet, so set it. Change the values and press **Save** (top of the box);
  ▶ next to a row goes there. Empty all of a row = that one doesn't exist. Any point
  can get any of them. Names: `Centrifuge mounting position release`,
  `Pipette dismount position dismount`, ...
- **Numbered groups:** **Tray tube position 1–36**, **Pipette tip tray 1**
  (tips **1–96**), **Pipette tip tray 2** (tips **97–192**; two 8 × 12 plates) and
  **Final tray position 1–96**. Each group has **per row** (how many numbers in a
  row: 6 / 8 / 8 / 8; the tips are 8 per row, user 2026-12-03). You teach the
  **green numbers**:
  - **Tube tray, final tray:** the **4 corners**. With all 4 taught, every number
    is calculated between them (bilinear, including Z, so a skewed or tilted rack
    works too), exact at the corners.
  - **Tip trays (2026-12-06): 3 in each corner** = the corner tip + the tip next
    to it along the row + the tip next to it along the column, 12 per tray (tray 1:
    1, 2, 9 · 8, 7, 16 · 89, 90, 81 · 96, 95, 88; tray 2 the same + 96). With
    the 4 corners taught, every tip is the **best fit** (least squares) of the same
    bilinear surface through ALL taught tips, so one slightly-off teach matters
    less (a corner 0.4 mm off: the worst other tip is 0.13 mm off instead of
    0.36 mm). The neighbours are optional: with only the 4 corners it is exactly
    the 4-corner calculation.
  - Before all 4 corners are taught, the numbers come from a straight grid through
    whatever is taught.
  - **Tube tray numbering (user, 2026-12-06):** *Tray tube position* and *Tray tube
    pipette position*: tube 1 is top right, down the right column to 6, then the column
    to its left (7-12), ... 36 bottom left (like the final tray). Before it was 1 top left
    along the row. Only the numbers changed (old 1 = new 31, old 2 = 25, old 7 = 32); the
    tube tests in `gantry_toolhead/` and the centrifuge Main Control files were changed to
    the new numbers, so they still go to the same tubes.
  - **Tip numbering (user, 2026-12-06):** tip 1 is top right, 8 top left (right to
    left along a row), then the next row down (9 under 1, 96 bottom left); tray 2 the
    same from 97. Before it was 1-12 down the right column. Only the numbers changed:
    every tip is where it was, and a correction moves with its tip (the Pi's tip 2
    became 9). `pippete_tip_collect_sequence` uses tip 16 (was 86, the same tip).
  - **Main Control:** the N box (library and row editor) is greyed out unless the
    selected sequence uses `{n}`.

  The line next to *per row* shows how many are taught and how far the taught
  numbers lie from the calculated surface. A large value (more than a few tenths
  of a mm) means one of them was taught wrong.

  The group is shown as a **grid of numbered buttons**, laid out like the rack
  (per row). The colours: **green** = taught (light green = still to teach; the
  second corner is optional),
  **blue** = corrected by hand, **light blue** = calculated, **grey** = not known
  yet. Click a number to see its values in the card. To teach a green one, jog
  there and press **Use current (teach)**.

  Check a few numbers with **Go to**. If one is off, jog to it and press **Use
  current (correct)**; it turns blue and then uses its own values. A correction is
  stored **per axis**: correcting only Z2 keeps X and Y calculated. The values in
  the card can also be typed and saved with **Save**. **Remove correction** goes
  back to the calculation.
- **Calculated positions** (box right of the card: entry / leave / release /
  dismount). A tube can only go into and out
  of the tray at **45°**, otherwise the toolhead hits something. So each group can
  have an **entry** and a **leave** point, calculated from every number's own
  position (the grip point) plus an **offset per axis**, the same for the whole
  group:
  - **Tray tube position** (default): **entry** = X **+30**, Z2 **−30** (30 mm to
    the right and 30 mm up); **leave** = X **−30**, Z2 **−30** (left and up);
    **release** = Z2 **+0** (the grip point until you set it).
  - **Pipette tip tray 1 / 2** (default): **entry** = X **−30**, Z1 **−30** (the
    pipette's 45°, the other way).
  - Change the offsets and press **Save** (empty = the same as the number). The
    line under each row shows the point of the selected number.
  - **▶** next to a row moves the ticked axes there, to check it.
  - The names are `Tray tube position 17 entry` and `Tray tube position 17 leave`.
    They follow the number: re-teach the tube and its entry / leave move with it.
  - Groups whose offsets are all empty (Final tray) have no entry / leave names.
- **Go to always arrives together** (Points and Numbered groups, also Go to entry /
  leave): the ticked axes start together and **stop at the same moment** (a straight
  line). Each axis' own speed (its default move speed, else its panel speed) is the
  most it gets; the axis that needs longest sets the time and the others are slowed
  down. The status line shows the speeds used.
- **Ticked axes:** *Go to (ticked)* moves only the ticked axes, and *Use current*
  takes only the ticked axes. All axes start ticked: untick Z if it shouldn't move.
  **← now** next to an axis takes just that axis.
- Gantry points and groups use each axis's **default move speed** (Sequence
  default speeds).

**In the sequence editor (Gantry page):**
1. Choose `GOTO`, then a point or a group in **Position**. Groups show as
   `Pipette tip #`, with the number in **No.** (and `Tray tube position # entry` /
   `# leave` for the entry / leave points)
2. **Tick the axes** (for example X and Y).
3. **Add to step** adds one `GOTO` row **per ticked axis** in the same step, so
   they move together. Lower Z in the next step with another row.

In the CSV the position is the full name, for example `Pipette tip tray 2 105` or
`Pipette tip tray 2 105 entry`. (The old empty group "Pipette tip" is removed when
the file is loaded; if anything was taught in it, it stays.)

**Keys on the Positions tab** work everywhere on it: in the lists the arrows jog
(they don't move the selection), and in a value field the letter keys jog / act
(the fields only take numbers; the arrows still move the cursor there).

**Picking a tube** (`gantry_toolhead/pick_tube_1_test_v3.csv`): home Z1+Z2 and
open the gripper → home X+Y → X+Y to *tube 1 entry* (`sync 16`) → Z2 down to
*tube 1 entry* → X+Z2 to *tube 1* (`sync 6`, 45°) → close the gripper → X+Z2 to
*tube 1 leave* (`sync 6`, 45° up). For another tube, change the number. `v4` is the
same with one lead per step (Y 16, X 6) and the other axis following.

A `GOTO` row can pick one of these in the **Position (GOTO)** dropdown instead
of a number. Choose **Manual** to type a number as before.
- **The value is looked up when the row runs**, so changing a position in the
  list changes every sequence that uses it.
- A name that is **not set** stops the run with a message.
- In the CSV the name goes in the `position` column, with `steps` left empty.
  Files without that column still load.

Buttons in the card (tray and shaker lists):
- **Save**: store the value and speed typed in the card.
- **Use current**: take the axis's position right now. Jog there **after
  homing**, then press it.
- **Go to**: drive the axis there, to check the position.
- **Add new** / **Remove**: add or delete a name. Names can't be renamed,
  because sequences refer to them.

**Speeds.** Every position has a **speed**. The **Default speeds** table on the
Positions tab sets a **home speed** and a **move speed** per axis
(tray axes also **Wait → collect**).

In the sequence editor, the speed has an **auto** tick box, which is ticked by
default. An auto row (empty speed in the CSV) runs at:
1. the position's speed, for a named GOTO;
2. otherwise the axis's default: home speed for HOME, move speed for MOVE/GOTO;
3. otherwise the axis panel's Speed / Home speed.

Untick **auto** to type a speed for that one row. Like the positions, auto
speeds are looked up when the row runs. The table shows e.g. `auto 775`.
`positions.json` also stores the defaults.

**Exact speeds (firmware, 2026-12-03).** Before, every axis ran a bit slower than
its set speed, and the fast-stepping axes (Z1, Z2, pump: 400 steps/mm) lost more
than X / Y (100 steps/mm): the firmware reads the endstops over I2C every 1 ms
while moving (~0.5 ms), and the stepper library never made up a late step. So in an
"arrive together" move X arrived before Z. The firmware now has its own copy of
the library (`firmware/lib/AccelStepper/`) that times each step from when it was due,
so the speeds are exact. Needs the new firmware on the Teensy (Upload firmware).

**Tray carrier positions (2026-12-03):** each tray has ONE absolute position, **Tray 1–4
position** (where the collector is right under the tray; they started from the old
"position 1" values; the old "Tray k position 1 / 2" were REMOVED on 2026-12-04), plus **entry** and **leave**
(relative, in steps, the SAME offsets for all four trays). Tick and set them in the card of a
Tray k position on the Positions tab (Tray carrier & collector). In sequences: e.g. *Tray 2
position entry*. They use the tray position's own speed. The collector keeps *Collect* and
*Wait for carrier*.

**Arrive together on every page with two or more motor axes** (tray page, shakers page too),
also in steps: e.g. carrier 12500 steps leading at 800 steps/s, collector 23800 steps → the
collector gets 1523 steps/s and both stop together. An empty lead speed = **auto**: the
position's own speed, else the default.

**Arrive together (sync).** All "arrive together" rows of one step **start and
finish at the same moment**, so the tool moves in a **straight line** (e.g. the
45° tube approach, X and Z2 together). Our firmware runs at constant speed, so
it's exact.
- **Gantry page:** tick **arrive together** next to the speed (MOVE / GOTO). Each
  step has ONE **lead**; the others **follow** (their speed is calculated so they
  arrive at the same moment).
  - **The lead is chosen automatically** (2026-12-03): GOTO with several ticked
    axes → the first ticked axis leads; a step without a lead gets one.
  - **Lead speed:** empty = the axis' **default speed** (CSV `sync lead`, looked up
    when it runs: change the default speed and the sequence follows, no new file
    version), or type a number for a fixed speed (CSV `sync 16`).
  - **Change the lead:** select another row of the step, tick **lead**, Update row:
    the old lead becomes a follower. Unticking lead on the lead row makes another
    row of the step the lead.
  - **Followers can be faster than their own default** when the lead has the
    shorter move (the table shows the calculated speed): then make the axis with
    the longest move the lead.
  - The table shows it: `⇉ 16 lead`, `⇉ 8.175 calc`. The calculated values
    assume the sequence runs from where the axes are now (HOME = 0).
  - Several leads in one step: the one that needs longest sets the time, and the
    others are slowed down (`⇉ 7.75 (lead 16)`).
  - If a follower would go faster than the axis can (8000 steps/s), the whole
    step is slowed down instead.
  - No lead in the step: each row's default speed counts, as before.
- Other pages: **arrive together** in the box next to **auto** (the default
  speeds; no lead).
- CSV speed: `sync` (follow / default) or `sync 16` (lead at 16 mm/s).
  Example: `gantry_toolhead/pick_tube_1_test_v4.csv`.

**Offset on a named position.** For a `GOTO` to a named position, the value box
is an **offset**, e.g. *Tray tube position 1* **+14.142** mm.
- The editor shows the position's value above the box.
- The table shows e.g. `→ Tray tube position 1 +14.142 (314.142)`.
- The offset is in the CSV's `steps` column.

**Which default an auto row uses** (the box next to **auto**, since 2026-12-01):

| Choice | CSV speed | Table | Runs at |
|---|---|---|---|
| **default speed** (pre-selected for new rows) | `default` | `dflt 1600` | the axis's default move speed (HOME: default home speed). **A position's own speed is ignored.** Change the default and every such row follows |
| **position speed** | empty | `auto 800` | the original auto: the position's own speed, otherwise the default. Older files use this and keep behaving as before |
| **wait→collect** (carrier / collector) | `collect` | `w→c 4000` | the axis's **Wait → collect speed** (third column in the speeds table). If that's empty: the default speed |

(The old tray files that used this were deleted on 2026-12-04.)
- Every row follows the defaults, apart from **tray 1 step 2**, which keeps its
  custom 775 / 5600 so the two axes arrive together.
- The homing rows use the default home speeds.
- The collector's moves from **Wait for carrier → Collect** use **wait→collect**.
- The `v1` files are unchanged.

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
- **MOVE → GOTO** turns relative `MOVE` rows into absolute `GOTO` rows with the
  same motion, counting from each axis's `HOME` in the sequence. A `MOVE`
  before the axis is homed stays a `MOVE`. Save CSV afterwards.
- **Remove** and **Clear** edit the list.
- The table shades each step in its own band.

**Running a sequence**
- Set **Repeat ×n**, then press **▶ Run**. The rows of the running step are
  highlighted.
- **■ Stop**, Esc, STOP ALL or any `ERR` (endstop, safety, drivers disabled)
  ends the run. On an `ERR`, the other axes in that step are stopped too.

**Save CSV… / Load CSV…** open **the folder of the page you're on**.
- After you load or save in one of its sub-folders, the next dialog opens there
  (until the GUI is restarted).
- Files are checked on load: step number, action, axis on this page, number
  ranges, one axis per step.

**Folders in `gui/sequences/`** (one per page since 2026-12-01; `SEQ_FOLDERS` in
`gui/axes.py`):

| Folder | Page | Contents |
|---|---|---|
| `main_sequences/` | Main Control | Main Control files |
| `gantry_toolhead/` | Gantry & toolhead | `pick_tube_v1`, `place_tube_v1` (see *Building blocks*) |
| `tray_carrier_collector/` | Tray carrier & collector | empty (2026-12-04: the old tray tests were deleted, they used the removed carrier positions; they're in the Git history). The tray blocks are in `building_blocks/tray/` |
| `shakers_pump_tubeopener/` | Shakers, Pump & TubeOpener | `first_tests/excenterShaker_v1` |

(The old split tray files `subsequences_for_tray_1-4/` were deleted on 2026-12-04.)

Save new sequences in the folder they belong to, under a new name.

Older files without a `step` column still load: each row gets its own step, so
they run one after another as before.

The tray example (`sequences/tray_carrier_collector/first_tests/tray_example.csv`):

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

## Previous group's positions and building blocks

**Fill from previous group** (button under the Points table on the Positions tab) loads the
previous group's calibrated positions.
- **Source:** their `src/Python code/settings.json` (in mm). Both systems zero each
  axis on its home switch.
- **It fills only empty values**, so a value you've taught is never changed. The
  values are in `PREVIOUS_GROUP_POINTS` / `PREVIOUS_GROUP_TEACH` in `gui/axes.py`.
- **What it fills:**
  - Centrifuge mounting, Camera tube mounting, Pipette dismount 1, Buffer (CD2),
    and **Safe travel height** (Z1 0, Z2 28 mm);
  - the **Pipette tip tray 1** group: first tip, +10 mm in Y, and +7.14 X / −6.86 Z1 per row
    of the 45° rack.
- **New points it adds:** Park, Tube opener (gripper / pipette), Old sample tray 1–3
  (gripper / pipette), Pipette tip tray 2.
- **Check every position** with **Go to**, slowly and from the safe height, before
  you use it.

**Building blocks** (`sequences/gantry_toolhead/`), built from their `tube_handler.py`:

| File | What it does (on *Tray tube position 1*) |
|---|---|
| `pick_tube_v1` | open the jaw · Z1/Z2 to the safe height · X/Y to the tube **+14.142 mm X** (sync) · Z2 to the tube **−14.142** · **diagonal in** to the tube (X + Z2, sync) · close the jaw · **diagonal out** (−21.213 X, −21.213 Z2, sync) · Z2 to the safe height |
| `place_tube_v1` | Z1/Z2 to the safe height · X/Y to the tube **−14.142 mm X** · Z2 **−14.142** · **diagonal in** · open the jaw · **diagonal away** (+21.213 X, −21.213 Z2) · Z2 to the safe height |

The 14.142 / 21.213 mm are their 20 / 30 mm at 45°. They assume the same
directions as their machine (+X away from X home, +Z2 down). **Before the first
run:**
- teach *Tray tube position 1* and *Safe travel height*;
- run it with **low default speeds** and a hand on the E-stop.

Later, `{n}` will replace the "1" so one file works for every tube.

## Building Blocks page (2026-12-03)

The second tab. A **building block** is a small sequence that does ONE job ("pick tube 1
from the tray", "collect MagBeads solution", "tube opener: place & open", ...); Main Control
strings them together. They are ordinary sequence CSVs in
`gui/sequences/building_blocks/` (sub-folders `tray/`, `gripper/`, `stations/`,
`pipette/`) and are sent to GitHub with the other sequences.

- **Click a block** and it opens in the editor on the right (if the editor has unsaved
  changes, it asks first).
- **Left:** the blocks (a tree), what the selected one does (rows, steps, axes) and its
  **description** (what it expects, what it leaves, what to teach first; **Save
  description** keeps it in `building_blocks/descriptions.json`). **New block**, **Refresh**.
- **Right:** the normal sequence editor, but with **every** axis, servo, rod and the lid, so a
  block can e.g. move Z1 and the pump together. **Save CSV / Load CSV** work in the blocks
  folder; a saved block shows up in the list at once. **Run sequence** tries a block alone.
- Main Control's sequence selection has a **Building Blocks** tab (first).

**The rules every block follows** (agreed job by job; the plan is in the project notes):
1. no homing inside a block (Home ALL does it, once, at the start);
2. gantry blocks start AND end at **Safe travel height** (Z1 + Z2 up together), and move X + Y
   (arriving together) only up there;
3. then: entry → the position (45°, arrive together, slow: 6 mm/s gripper, 5 mm/s pipette)
   → the action (grip, release, pump, ...) → leave / back to the entry;
4. exception, **station hand-off**: *place tube in the tube shaker / at the camera* ends with
   the gripper waiting at that station's entry, and the next gantry block is *pick tube from
   the same station*, which starts there;
5. positions are named (they follow the Positions tab), speeds follow the defaults unless the
   job needs a slow approach.

The blocks (one tube): tray = 5 blocks (collect tray 1, switch 1→2, 2→3, 3→4, deliver tray 4
back), pick / place tube N in
the tray, tube shaker (place, shake, ready, pick), excenter shake, tube opener (place & open,
close & take out, place-close-take out), camera (place, simulated look, pick; pipette tip
look), pick tip N, dismount tip, collect MagBeads / buffer / from the tube opener, eject into
the tube opener / final tray well N, and the centrifuge (see below).
`main_sequences/tubeshake_test_blocks_v1.csv` is the tube-shaker test rebuilt from blocks.

### Numbered blocks: N (2026-12-05)

`pick_tube_n_from_tray`, `place_tube_n_in_tray`, `pick_tip_n`, `eject_into_final_tray_n`
and `eject_into_tray_tube_n` work for any number. Their positions say `{n}` (e.g. `Tray tube position {n} entry`), and the
number is chosen when the block runs:
- **Main Control:** the **N** box next to Repeat (Sequence selection) when you add the block,
  or the **N** field of the selected row (then Update row). The queue shows "× 1, N 5". Saved
  in the `n` column. A block with `{n}` and no N, or an N that isn't in that tray, is refused
  (Check / Run).
- **Building Blocks page (running a block alone):** the **N** box next to Run sequence.
- **Pipette tips:** `Pipette tip {n}` covers BOTH tip trays: 1-96 = tray 1, 97-192 = tray 2.
  `Pipette tip 105` works anywhere a position name does.
- **In the editor:** pick e.g. `Tray tube position # entry` and type **n** in the number box.
- Old Main Control files that name `pick_tube_1_from_tray`, `place_tube_1_in_tray`,
  `pick_tip_1` or `eject_into_final_tray_1` still work: they are read as the N block with N 1
  (the files themselves are not changed).
- **Eject into tube n in the tube tray (2026-12-06):** `pipette/eject_into_tray_tube_n`
  (N = 1-36), like `eject_into_final_tray_n`. It uses its own group **Tray tube pipette
  position** (the PIPETTE over the tubes; the gripper's *Tray tube position* is at another
  X/Y): teach its 4 corners (tubes 1, 6, 31, 36, at dispensing height) on the Positions tab;
  entry 45 degrees (X -30 / Z1 -30) like the other pipette points.
- **Centrifuge holes (2026-12-06):** `centrifuge_go_to_position_n` (N = the hole, 1-12)
  replaces the 12 files `centrifuge_go_to_position_1` … `_12`; its ARC row says `hole {n}`
  (type `hole n` in the editor). Old Main Control files naming `..._position_5` are read as
  the N block with N 5. In a loop: `LOOP 1..TUBES` → `centrifuge_go_to_position_n` (N = n)
  → `place_tube_in_centrifuge` puts tube n in hole n. An N outside 1-12 is refused at Check.

### Centrifuge blocks (2026-12-05)

| Block | What it does |
|---|---|
| `stations/centrifuge_open_lid` / `centrifuge_close_lid` | Z1+Z2 to safe height, `CLEARZONE` (only if X/Y are inside the danger zone: X+Y to the zone's exit point), then `LID OPEN` / `CLOSE` |
| `stations/centrifuge_run` | the spin, simulated: `WAIT 1000` |
| `stations/centrifuge_index` | rod extended at *Centrifuge index start*, `ARC` 360° (36 chords of 10°, 7.5 mm/s), rod retracted, safe height. Afterwards the GUI knows which hole is at the window |
| `stations/centrifuge_go_to_position_n` (N = the hole, 1-12; was `_1` … `_12`) | rod extended at the calculated *Centrifuge rotor catch*, `ARC hole {n}` (30° per hole), rod retracted. Already there = no turn |
| `gripper/place_tube_in_centrifuge` / `pick_tube_from_centrifuge` | like the tray place / pick, at *Centrifuge tube position* (its entry / leave / release; the point started from the *Centrifuge mounting position* values) |

`main_sequences/centrifuge_test_v1.csv` strings them together (one tube in, spin, out again).

- **Danger zone:** a rectangle from two taught points (*Centrifuge danger zone corner 1 / 2*,
  X/Y only) plus *Centrifuge danger zone exit*. While X/Y are inside it, or X/Y aren't homed,
  the lid does NOT move: the lid panel's Open / Close (and keys E / D) show a warning and LID
  rows stop the sequence. While the corners aren't taught there is no lock, but `CLEARZONE`
  stops with "not taught".
- **Rotor circle:** *Centrifuge rotor centre* (X/Y) and *Centrifuge index start* (X/Y/Z2 = the
  rod height). Radius and start angle come from these two points. They hold the previous
  group's values (centre 485 / 81, start 502 / 81, Z2 61 = radius 17 mm at 0°), all marked
  "TODO: measure" by them: fine-tune on the machine.
- **Settings** (Positions tab, the card of either rotor point): *Turn clockwise* (the previous
  group's default) and *Hole at the window after Index* (default 1). Saving resets the
  remembered hole.
- **Remembered hole:** shown in the lid panel. Unknown at start, after a STOP during a turn and
  after a disconnect: run the Index block again. It isn't saved.
- **Sequence actions** (pages with X and Y): `CLEARZONE` (position = the zone, speed =
  default or mm/s) and `ARC` (position = the circle, value = degrees or `hole N`, speed empty
  = 7.5 mm/s). Both use X and Y (Main Control's parallel check counts them) and an ARC must be
  alone in its step.
- **First machine run:** teach the zone corners + exit, check the rotor points, run the Index
  with the rod **retracted** first (a dry run of the circle), then extended, hand on Stop. If
  the rotor is pushed the wrong way, untick *Turn clockwise*.
Blocks whose positions aren't taught yet load fine but stop at that row with "not set";
their description says what to teach.

## Camera tab (2026-12-06)

The last tab calibrates and tests the station camera (the same USB camera and light as the
previous group's). Two halves:

- **Line detection** (left): the line between the liquid and the pellet in a tube, with the
  previous group's method, copied unchanged into `gui/line_detector.py` (checked: the same
  result as their `phase_detector.py` on 200 test pictures). 300 points along the tube axis,
  their lightness, smoothed; the biggest jump is the line if it is at least the
  *Threshold* (theirs 3.0), else "no clear line" (they threw the tube out; we will pipette it
  and check the tip). Depth = *Tube length* - fraction x *Scan length* mm from the top
  (theirs 40 and 20 mm); aspirate at depth - *Aspirate above the line* (theirs 3 mm).
- **Tip analysis** (right, 2026-12-06): is the liquid in the pipette tip clear, or
  is there pellet in it? Used when no line is found: the liquid is pipetted anyway
  and the tip is held in front of the light. See below.

**Calibration = pixels in the camera image, not the gantry:** the tube stands on a fixed
seat, which we moved a bit in +X (room for the pipette tip in the picture). Put a tube with
a clear line on the seat, Start camera, *Pick in image* for the bottom point and click the
tube's centre line, the same for the top point (or type x / y). The green line must follow
the tube's middle; the picture size is stored with it (a warning shows when the camera gives
another size). *Previous group's values* puts theirs back. The graph under the picture
shows the jump along the axis with the threshold line, to choose the threshold.

*Scan now* takes a NEW picture (not an old one from the camera's buffer) and adds it to the
list (double-click = see its picture again). *Open image...* tests with a saved picture,
*Save image...* saves the raw picture (in `gui/camera_images/`, not in Git). The settings are
in `settings.json` under `camera`. Files: `camera.py` (the camera; V4L2 on Linux like theirs,
DirectShow on Windows; a thread keeps the newest frame), `line_detector.py`, `camera_page.py`.

**Tip analysis** (`tip_analyzer.py`, `tip_section.py`), inside an **area** drawn on
the picture (Draw area: click points around the liquid inside the tip, Finish area;
*Zoom to area* shows only the part around it, for precise clicks):
1. **Changed from clear** (the buddy's `grums.py` method, checked: the same % as his
   code): every pixel compared with a **clear reference** picture (a tip with clear
   liquid in the same place). *Use this picture as clear reference* saves it as
   `gui/camera_images/tip_reference.png` (this machine's own). Changed when the
   average B/G/R difference is at least 25; limit 2 % of the area.
2. **Dark spots** (from the light, works without a reference too): pellet blocks the
   backlight. A pixel is dark when it is more than 40 (lightness, 0-255) below the
   bright level (the reference's median, else the area's own 90th percentile);
   limit 1 % of the area.

**CLEAR** = every score that could be measured is at most its limit. In the picture:
red = changed, blue = dark. *Analyse now* takes a new picture (or uses the opened one)
and adds it to the list. The limits are starting values: tune them with real clear and
not-clear tips (Save image... collects pictures). A reference or area made on a picture
of another size is not used (the page says to make it again), e.g. the buddy's
2078 x 1386 phone picture vs the camera's 640 x 480.

Needs OpenCV, NumPy and Pillow; without them the GUI still starts and the tab says what to
install. Pi: `sudo apt install -y python3-opencv python3-numpy python3-pil python3-pil.imagetk`
(not pip). Laptop: `python -m pip install opencv-python numpy pillow`.

## Main Control: a sequence of sequences

The **Main Control** page builds the full run from the sequences you saved on
the other pages (**Save CSV…** there, into `gui/sequences/`). It uses the same
step rules:
- rows with the **same step number start at the same time**;
- the next step starts when every row of the current step has finished.

**Layout (2026-12-03): two halves.**
- **Left: the queue** (the Main Control sequence): the table, Remove / Earlier step
  / Later step / Renumber / Clear / Save CSV / Load CSV / Check, the editor of the
  selected row (step, repeat) and WAIT / PAUSE / HOME_ALL, then Repeat × and Run /
  Stop.
- **Right: Sequence selection**, one tab per page (Gantry & toolhead, Tray carrier
  & collector, Shakers, Pump & TubeOpener) like the Positions tab, each a tree of
  that page's folder with its sub-folders. Select a sequence: it shows its steps
  and the axes it uses. Then:
  - **Add to queue** (or double-click): a new step at the end, with **Repeat ×**;
  - **Add to selected step**: into the step of the row selected in the queue, so
    it runs at the same time (refused if both use the same axis).
  - The tab **Saved Main Control** lists the saved queues: **Open in queue**
    replaces the queue (it asks first).
- **Undo** (2026-12-06, or Ctrl+Z in the queue): takes back the last change of the queue
  (add, remove, move, renumber, loop, clear, load, ...), up to 50 steps. Not while it runs.
- Selecting a sequence also puts it in the editor, so **Update row** swaps the
  sequence of the selected row. The lists refresh when the page is shown (a CSV
  just saved on a page is there), or with **Refresh**.

| Action | Sequence / message | Repeat / ms | What it does |
|---|---|---|---|
| `RUN` | a file from `gui/sequences/` or one of its folders (picked on the right) | repeat ×n (default 1) | runs that saved sequence, exactly as on its page |
| `WAIT` | – | ms | pause |
| `PAUSE` | the message, e.g. *Load the tubes* | – | shows the message with **▶ Continue** and **■ Stop**, and waits for a person |
| `HOME_ALL` | – | – | first a PAUSE with the check (toolhead empty, no tubes in the stations), then the whole machine in two steps: Z1+Z2, collector, gripper Open, rod retract; then X+Y, pump, tube shaker Home + position, excenter shaker, carrier (2026-12-03, building-block plan job 1). Home speeds from the panels. It must be **alone in its step** |

**Rules and checks**
- **Parallel `RUN` rows must use different axes.** For example, a tray sequence
  and a shaker sequence can run together in step 1, but two sequences that both
  move the carrier can't. **✔ Check** (and ▶ Run) refuses that, naming the axis
  and both files. It also checks that every file exists and loads, giving the
  line number of a bad row.
- The files are read when the run **starts**. Their named positions and auto
  speeds are looked up when each row runs. So editing a position, a speed or a
  page's saved CSV changes the Main Control run too.
- **The path inside `gui/sequences/` is stored** (e.g.
  `tray_carrier_collector/subsequences_for_tray_1-4/tray_1_collect_v1.csv`), so the same Main Control
  file works on the laptop and the Pi, as long as both have the sub-sequence
  files. An old row with only a file name finds the file in its folder by
  itself. Save new versions under new names (`_v2`, `_v3`, …).
- While Main Control runs, the pages' **▶ Run** and the **Home all** buttons are refused.
  **■ Stop**, Esc, STOP ALL or any `ERR` stops everything: all running
  sub-sequences, then `STOP`.

**While it runs,** the status shows the step, and for each sub-sequence which of
its steps it's on.

**Save CSV… / Load CSV…** use `gui/sequences/main_sequences/`. The header is
`step,action,file,value,message`, for example:

```csv
step,action,file,value,message
1,HOME_ALL,,,
2,PAUSE,,,Load the tubes and close the lid
3,RUN,tray_carrier_collector/subsequences_for_tray_1-4/tray_1_collect_v1.csv,1,
3,RUN,shakers_pump_tubeopener/first_tests/excenterShaker_v1.csv,2,
4,RUN,tray_carrier_collector/subsequences_for_tray_1-4/tray_2_collect_v1.csv,1,
5,WAIT,,1000,
```

Step 3 runs tray 1 and the excenter shaker (twice) at the same time, then step 4
does tray 2.
The table is also remembered in `settings.json` (`main_sequence`).

### Loops: LOOP ... END_LOOP, n and Tubes (2026-12-06)

Repeat a part of the run with a counter **n**:

```
1  HOME_ALL
2  LOOP      n = 1 to 8
3    RUN     building_blocks/pipette/pick_tip_n.csv     N = n
4    RUN     building_blocks/pipette/dismount_tip.csv
5  END_LOOP
```

(saved as `main_sequences/tip_test_pick_and_dismount_1_8.csv`).

- **LOOP / END_LOOP** rows, each alone in its step. The LOOP's range goes in the
  *Repeat × / ms / loop* field: `1..8`, or `1..TUBES`. **Loop steps...** puts a
  loop around steps From..To in one go (the steps move down by one).
- **N of a RUN row:** a number, or a formula with `n` and `TUBES`: `n`, `n+1`,
  `n+96` (tray 2), `2*n-1`. Empty inside a loop = `n`. Outside a loop, `n` is refused.
- **Tubes** (next to Repeat ×): how many tubes go through. With loops written as
  `1..TUBES`, going from 1 tube to 12 is this one box (remembered in settings.json).
- **A saved Main Control file can be RUN** (Saved Main Control tab, Add to queue):
  its steps run there, alone in that step, with its own n = the row's N (empty =
  the n of the loop around it). So the process of ONE tube can be its own file
  (`process_one_tube`, every block with N = n, tested alone with N = 1), and the
  full run is `LOOP 1..TUBES: RUN process_one_tube`.
- **No loop inside a loop** (there is one counter): put the inner part in its own
  Main Control file and RUN that file inside the loop.
- Stations that take several tubes at once (the centrifuge) fit between loops:
  `LOOP: pick tube n, ..., place in centrifuge hole n` / `RUN centrifuge` /
  `LOOP: pick from hole n, ...`.
- **Check / Run unroll the program first** (every loop pass, every file run inline,
  every N worked out). Every `{n}` position is checked for each pass: in its group
  AND taught, so e.g. `1..100` over the tips stops at Check with "Pipette tip 97
  entry is not set" instead of halfway through the run. While it runs, the status
  shows the pass (`Step 3 · loop n = 2 (1-8)`), and the queue row of that step is
  highlighted.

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
| `<axis> MAX <n>` · `<axis> MAX` | max travel, n steps from home (0 = off; active once homed) · report `MAX <n> <homed 0\|1>` |
| `<axis> Z` · `?` · `W` | zero · report position · report switch |
| `TUBE <deg>` · `TUBE OFF` · `TUBE S` · `TUBE ?` | tube-opener servo: angle 0–120 · release · stop (release if still moving) · report. Replies `TUBE OK`, `TUBE POS <deg>\|OFF`, `TUBE DONE`, `TUBE ERR …` |
| `GRIP <deg>` · `GRIP OFF` · `GRIP S` · `GRIP ?` | gripper jaw (J9, pin 28): the same as `TUBE`, angle 0–90 |
| `LID OPEN [ms]` · `LID CLOSE [ms]` · `LID S` · `LID INV 0\|1` · `LID ?` | centrifuge lid: open (press the Open button, then the motor to the open switch) · close (the motor to the closed switch) · stop · swap the motor direction · report. Timeout default 5000, max 60000 ms. Replies `LID OK`, `LID POS OPEN\|CLOSED\|MOVING\|MID\|?`, `LID SW <open> <closed>`, `LID DONE`, `LID ERR …` |
| `ROD EXT <ms> [pct]` · `ROD RET <ms> [pct]` · `ROD S` · `ROD ?` | gripper rod (J11, pin 29, continuous servo): run out / in for ms (1–20000) at pct % (1–100, default 100) · stop · report. Replies `ROD OK`, `ROD POS STOP\|EXT\|RET`, `ROD DONE`, `ROD ERR …`. STOP and an open safety chain stop it |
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
- ⬜ **Tube opener** (2026-11-28): firmware uploaded (`TUBE ?` answers `TUBE POS
  OFF`), GUI and sequences tested in test mode. Not yet tested on the servo: it
  waits for the J3 + divider + J27 buck wiring.
- ⬜ **Gripper jaw + rod** (2026-12-01): firmware builds, GUI and sequences tested
  in test mode. **The firmware must be uploaded** before it works on the machine.
  Not yet tested on the servos.
- ⬜ **Centrifuge lid** (2026-12-02): firmware builds, GUI and sequences tested in
  test mode. **Upload the firmware.** Not yet tested on the machine: the motor
  direction and the lid-switch polarity are unverified.

Also new at startup: pins 26/27 (lid motor) and 8–12 (centrifuge buttons) are
driven **LOW** (off / not pressed). Before, they were left floating.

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
