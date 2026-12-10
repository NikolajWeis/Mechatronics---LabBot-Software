# Stepper test: 2 × A4988 + NEMA 17, with homing

A bench test for **two independent stepper motors**, each with its own homing
endstop. It has two parts:
- **`firmware/`**: a PlatformIO project for an Arduino Uno R3, with commands over USB serial;
- **`gui/`**: a Python/tkinter window with two identical panels, **Motor setup 1**
  (left) and **Motor setup 2** (right).

Use it to check that motors, drivers and switches work, and to measure how many
steps lie between two positions, e.g. for calibrating steps/mm.

---

## 1. Wiring and pins

The pin constants are at the top of [firmware/src/main.cpp](firmware/src/main.cpp):

| | STEP | DIR | ENABLE | Endstop | Homing direction |
|---|---|---|---|---|---|
| **Motor 1** | 12 | 11 | 13 | 10 | `M1_HOME_DIR = -1` (backward = **up**) |
| **Motor 2** | 8 | 7 | 9 | 6 | `M2_HOME_DIR = -1` (backward) |

To swap a motor's direction completely (forward ⇄ backward **and** the homing
direction), set `M1_INVERT_DIR` / `M2_INVERT_DIR` to `true`. Motor 2 is
already set to `true`, because it turned the wrong way.

ENABLE is active LOW on the A4988. Pin 13 is also the Uno's onboard "L" LED,
so that LED is off while motor 1's driver is on, and it blinks briefly on
every reset.

A4988 checklist, for each driver:
- **Logic:** VDD to 5 V (Arduino) and GND to GND. GND is shared by the Arduino,
  both drivers and the motor supply.
- **Motor supply:** VMOT 8–35 V, with a 100 µF capacitor close to the driver.
- **RESET and SLEEP:** tie them together (or both to VDD), otherwise the driver stays asleep.
- **Current limit:** set it with the VREF potentiometer *before* running the motor.
- **Microstepping:** MS1/MS2/MS3 set it. All open = full step, all high = 1/16.
  The step counter counts **microsteps**.
- **Never** unplug a motor while VMOT is on.

### Endstops (homing switches)
- Wire each switch's **NC (normally closed)** and **C** terminals between its
  pin (10 for motor 1, 6 for motor 2) and **GND**. No resistor is needed,
  because the firmware uses the Arduino's internal pull-up.
- **Logic:** not pressed = contact closed = LOW. Pressed = contact open = HIGH = "triggered".
- A broken wire also reads "triggered", which is fail-safe: the motor won't
  drive further toward the switch.
- **Check the wiring with the indicator in each panel** under "Homing":
  - **green "open"** when nobody touches the switch;
  - **red "TRIGGERED"** while you press it;
  - **red while untouched** means a broken wire, or the switch is wired to NO
    instead of NC.

Also check that switch 1 only changes panel 1, and switch 2 only changes
panel 2. If they're swapped, swap the wires or the pin numbers.

## 2. Build and upload the firmware (VS Code + PlatformIO)

1. In VS Code, open the **PlatformIO Home** tab, choose **Open Project**, and
   select `Programs/test_scripts/stepper_test/firmware`.
2. Plug in the Arduino.
3. In the blue status bar, click **✓ (Build)**, then **→ (Upload)**.

From a terminal in the project folder, the same steps are:
```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d Programs/test_scripts/stepper_test/firmware -t upload
```

> Changes to the **firmware** only take effect after an **upload**. Changes to
> the **GUI** take effect as soon as you restart it. Close the GUI before
> uploading, because it holds the COM port.

## 3. Install and run the GUI

```powershell
python -m pip install -r Programs/test_scripts/stepper_test/gui/requirements.txt
python Programs/test_scripts/stepper_test/gui/stepper_gui.py
```

> ⚠️ **Close the PlatformIO Serial Monitor before you press Connect in the GUI.**
> Only one program can have the COM port open at a time. If the monitor is
> open, the GUI shows "Could not open port".

### Using the GUI
The two panels are identical and **completely independent**. Everything below
applies to each motor separately.

1. **Connect** (shared, at the top): choose the COM port, press **Connect**,
   and wait for the dot to turn green. The Uno restarts on connect, which
   takes about 2 s. If the Arduino doesn't answer, a warning tells you the
   firmware is probably not uploaded.
2. **Speed:** an editable dropdown, in steps per second.
   - **Pick a value** from the list, or **type your own** and press **Enter**.
     Either way it's applied immediately, also to a motor that is already running.
   - It's also sent automatically before every move, so the buttons and keys
     always use the speed shown. There is no "Set" button any more.
   - The keyboard shortcuts work even while the cursor is in the speed field.
3. **Continuous:** runs until **STOP**, which decelerates smoothly. Motor 1's
   buttons are labelled **Up / Down**; motor 2's are **Backward / Forward**.
4. **Move X steps:** type a number, then press **Step up / Step down** (motor 1)
   or **Step backward / Step forward** (motor 2).
5. **Homing:**
   - set the **Homing speed** (steps/s, default 100; lower = gentler and more
     repeatable). It's an editable dropdown: pick 10–800 from the list, or type
     your own value. Then press **⌂ Home**;
   - the motor creeps toward its switch at that constant speed, stops the
     moment the switch triggers, and the **position is reset to 0**;
   - **STOP / Esc** aborts homing, and the position is then *not* reset;
   - **first test:** have Esc ready. If a motor runs **away** from its switch,
     press Esc, flip `M1_HOME_DIR` or `M2_HOME_DIR` to `+1` in `main.cpp`, and
     upload again;
   - **safety stops:**
     - if the switch isn't found within 200 000 steps, homing stops with
       "Homing failed";
     - in normal moves, a motor stops automatically if it runs **into** its
       switch ("Endstop hit"), but it can still move **away** from it.
6. **Position:** the steps that motor actually took (+ forward, − backward),
   updated live.
   - **Zero** sets the display to 0, so you can read the steps between two
     positions: move to A, press Zero, move to B, and read the number.
7. **Motor enabled:** untick it to make that motor go limp (and silent), so
   you can turn it by hand.
8. **Log:** each panel shows the commands sent to and replies from that motor.

### Keyboard
| Key | Action |
|---|---|
| **↑** / **↓** | motor 1 **up / down** (continuous) |
| **←** / **→** | motor 2 backward / forward (continuous) |
| **Esc** | **stop BOTH motors** |

- One key press starts continuous running; you don't need to hold the key.
- The keys also work while the cursor is in a **speed** or **homing speed**
  dropdown.
- In the **steps** field, the keys keep their normal meaning (moving the
  cursor, typing), so typing never moves a motor. Click outside the field to
  use the keys again.
- Esc works everywhere.
- There is deliberately no shortcut for Home.

### Speed when both motors run together
The Uno calculates every step for both motors in software. It manages roughly
**4000 steps/s in total**. One motor alone can run at up to 6000. With both
motors running fast at the same time, each one gets slower or uneven, so keep
the combined speed around 4000 or below.

## 4. Serial protocol

You can also type these commands in the Serial Monitor (115200 baud, newline).
**Every command starts with the motor number, 1 or 2**; the space after it is
optional.

| Command | Meaning | Example |
|---|---|---|
| `<m>F` / `<m>B` | run forward / backward continuously | `1F` |
| `<m>S` | stop (with deceleration; aborts homing at once) | `2S` |
| `<m>M <n>` | move n steps (negative = backward) | `2M -200` |
| `<m>V <sps>` | set speed, 1–6000 steps/s | `1V 800` |
| `<m>E <0\|1>` | driver off / on | `2E 0` |
| `<m>H [sps]` | home at the given speed (default 100 steps/s) | `1H 50` |
| `<m>W` | report the endstop state | `2W` |
| `<m>?` | report the position | `1?` |

Replies carry the motor number too, except `READY` and prefix errors:

| Reply | Meaning |
|---|---|
| `READY` | sent once at startup, followed by `1 SWITCH n` and `2 SWITCH n` |
| `<m> OK` | command accepted |
| `<m> ERR <reason>` | rejected or a problem: `endstop hit`, `homing failed: switch not found`, `homing in progress`, `driver disabled`, … |
| `<m> POS <n>` | steps taken; sent every 100 ms while moving and when the motor stops |
| `<m> SWITCH <0\|1>` | endstop state (1 = triggered); at startup, on `W`, and on every change |
| `<m> HOMED` | homing finished, position = 0 |
| `<m> DONE` | that motor has stopped |
| `ERR need motor number 1 or 2` | the command had no valid motor number |

The shared settings (`ACCEL` = 800 steps/s², the speed limit,
`HOMING_SPEED_DEFAULT`, `HOMING_MAX_STEPS`, debounce) are constants at the top
of `main.cpp`.

## 5. Status and known issues (as of 2026-11-21)

**Working on the bench (Uno R3, two A4988 + NEMA 17):**
- Both motors run, stop and step independently.
- Both NC endstops read correctly.
- The two-motor firmware is uploaded and answers.
- Motor 2's direction was inverted (`M2_INVERT_DIR = true`), and motor 1 is
  labelled Up/Down. Motor 1 homes up.

**Hardware lessons:**
- **Power supply (Aim-TTi EL302RD):** with both drivers connected, the voltage
  collapsed to about 7 V at 0.9 A. The supply was in current limit (CC): the
  A4988 draws *more* supply current as the voltage drops, so it locks up there.
  **Set the current limit to at least 1.5 A** (max 2 A per channel). If you use
  both channels, connect both "−" terminals and the Arduino GND together.
- **VREF** measured 0.4 V. That's about 0.5–1 A per coil, depending on the
  sense resistor marking (R100 / R068 / R050). Fine for testing; leave it.
- **Whine while holding** is normal for the A4988: its current chopping is
  audible. Lower VREF or untick "Motor enabled" to silence it. The TMC2209s on
  our PCB are much quieter.

**Open / not yet changed. Decide before relying on the numbers:**

| Issue | Cause | Possible fix (not implemented) |
|---|---|---|
| STOP brakes slowly at high speed (2.5 s from 2000 steps/s) | STOP decelerates along `ACCEL = 800` steps/s², the same gentle ramp used for starting | Steeper `ACCEL`; Esc as an instant emergency stop; acceleration dropdown in the GUI |
| 10 × "Step 100" can end up less than 1 × "Step 1000" | `move(n)` is relative to the **current** position, so pressing Step again before the previous move ends discards its remaining steps | Use `moveTo(targetPosition() + n)` so moves add up |
| If the counter shows the right number but the physical position differs | Lost steps (mechanics, speed, VREF, supply) | Check VREF, speed and load |
| Combined speed limit | The Uno manages about 4000 steps/s in total for both motors | Use a faster board (e.g. Teensy) for high speeds |
| "Steps" field is still a plain text field | Deliberate: arrow keys move the cursor there | Could become a dropdown if wanted |

## 6. Testing on our own PCB (Teensy 4.1): ⚠️ not verified

Our PCB drives four A4988 drivers from the Teensy (see
[PCB_data/PIN_MAP.md](../../../PCB_data/PIN_MAP.md)). Moving motors there is
possible, but **homing as written here is not**:

1. Add this to `platformio.ini`:
   ```ini
   [env:teensy41]
   platform = teensy
   board = teensy41
   framework = arduino
   monitor_speed = 115200
   lib_deps = waspinator/AccelStepper@^1.64
   ```
2. Use motor **M1** = STEP 0 / DIR 1 (connector J32) and **M2** = STEP 2 /
   DIR 3 (J33).
   - **ENABLE is pin 13 for both**, shared by every driver on the board, so
     "Motor enabled" in one panel affects both motors.
3. **The endstops on our PCB are not on Teensy pins.** They sit on the MCP23017
   I2C expander, so the endstop and homing code here would need I2C reads
   instead of `digitalRead`.

This also only holds if the **J36→J37 cable is built reversed** (pin n → pin
9−n), which is still an open question in PIN_MAP.md. The Teensy doesn't reset
when the port opens; the GUI handles that.
