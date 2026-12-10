# PCB test: bring-up of OUR PCB (Teensy 4.1 + all 10 stepper drivers)

A tool and a step-by-step procedure for checking that our PCB works, one
driver at a time. It started with **driver A4** (motor M4, connector **J35**)
and covers every stepper driver on the board. It has two parts:
- **`firmware/`**: a PlatformIO project for the **Teensy 4.1** on the PCB;
- **`gui/pcb_gui.py`**: a window to drive any one driver and run PCB checks.

The **Driver dropdown decides where the signals go**: motion commands *and* the
STEP/DIR pin test always act on the selected driver.

| Dropdown | Driver | Type | Motor connector | STEP | DIR |
|---|---|---|---|---|---|
| X1 | U2 | TMC2209 | J14 | 23 | 21 |
| X2 | U3 | TMC2209 | J16 | 22 | 20 |
| Y | U4 | TMC2209 | J18 | 19 | 41 |
| Z1 | U5 | TMC2209 | J19 | 18 | 40 |
| Z2 | U6 | TMC2209 | J20 | 15 | 39 |
| Pump | U7 | TMC2209 | J13 | 14 | 38 |
| M1 Tube shaker | A1 | A4988 | J32 | 0 | 1 |
| M2 Excenter shaker | A2 | A4988 | J33 | 2 | 3 |
| M3 Tray carrier | A3 | A4988 | J34 | 4 | 5 |
| M4 Tray collector | A4 | A4988 | J35 | 6 | 7 |

All drivers share **EN (pin 13)**. The TMC2209s are wired straight from the
Teensy; the A4988s go through the reversed J36 → J37 cable.

### Motor cable: which wire goes where
On **every** motor connector, **pins 1+2 = one coil, pins 3+4 = the other
coil** (checked in the KiCad board file; details in
[PIN_MAP.md section 4](../../../PCB_data/PIN_MAP.md)).
1. Find the coil pairs with a multimeter in Ω mode: two wires of the same coil
   read a few Ω (typically 1–5 Ω); wires from different coils read open.
2. Put one pair on pins 1–2 and the other pair on pins 3–4.
3. If the motor turns the wrong way, swap the two wires of **one** pair
   (or change the direction in software later). Nothing else changes.
4. If it buzzes/shakes but doesn't turn, a pair is split (e.g. on pins 2–3):
   re-check the pairs.
5. **Only plug or unplug a motor with the power off.** Disconnecting a motor
   while the driver is powered can destroy the driver.

All pins come from [PCB_data/PIN_MAP.md](../../../PCB_data/PIN_MAP.md), **not**
from the previous group's `config.h`.

---

## Why not just plug in the motor?

A motor that doesn't turn could be caused by a dozen things: no motor power,
the safety relay, the cable, EN, VREF, the coil wiring, and so on. Checking
the board **in stages** tells you exactly *where* a problem is, and protects
the Teensy and the drivers. Do the steps in order and tick them off.

### Things on this board that will surprise you if you don't know them
- **Motor power goes through the safety relay K1.** The drivers' VMOT is
  **"+24V SAFE"**, which is only on when the whole safety chain is closed:
  5 V → **J21** E-stop (pin 1–2) → **J22** door 1 → **J23** door 2 → relay
  coil → **J21** (pin 3–4) → GND.
  - **No E-stop or door switches connected = no motor power.**
  - For bench testing, fit jumpers instead: **J21 pin 1–2, J21 pin 3–4,
    J22 pin 1–2, J23 pin 1–2**.
- **EN (Teensy pin 13) is shared by all 10 drivers** and has a pull-up, so all
  drivers are **off** until the software enables them. Pin 13 is also the
  Teensy's orange LED: **LED on = drivers disabled**.
- **A4 is driven by Teensy pin 6 (STEP) and pin 7 (DIR)** through the
  **reversed** J36 → J37 cable.

---

## Bring-up procedure

Set the **EL302RD** to **24 V** with a **current limit of 0.3–0.5 A** for
steps 1–5 (that limits the damage if something is shorted). Raise it to
**1.5 A** for step 7.

| # | Step | How | Expected |
|---|---|---|---|
| 1 | **No shorts** (power off) | Multimeter in Ω/beep mode between GND and +24 V, +24V SAFE, 5V_Power, +12 V, +3V3. Check fuses F1 (8 A) and F2 (3 A) for continuity | No beep / not ~0 Ω on any rail (capacitors charging briefly is fine). Fuses beep |
| 2 | **Power rails** (24 V on, Teensy unplugged) | Measure against GND: PS1 output, U8 output, the supply current | 5V_Power ≈ **5 V**, +12 V ≈ **12 V**, only a few mA drawn |
| 3 | **Safety relay** | Fit the jumpers (or close the real switches), then remove one | Jumpers in: relay **clicks**, VMOT on A4 ≈ **24 V**. One jumper out: VMOT = **0 V** |
| 4 | **Teensy + software** | Plug the Teensy into USB, upload the firmware (below), start the GUI, Connect | Safety banner **green** with the jumpers in and **red** with one out. **I2C scan** → `0x20` if the MCP23017 is in its socket |
| 5 | **Signals + cable** (no motor) | Select the driver in the dropdown. **Pin test:** STEP HIGH → measure, STEP LOW → measure, then the same for DIR. The GUI shows where to measure. Untick/tick **Drivers enabled** to check EN | HIGH ≈ **3.3 V**, LOW ≈ **0 V** at the point shown. For M4: J36 pin 2 / J37 pin 7 / A4 STEP (DIR: J36 pin 1 / J37 pin 8): this proves the reversed cable. For a TMC2209: directly at the STEP/DIR pin of its socket. EN: 3.3 V unticked, 0 V ticked |
| 6 | **VREF** (motor unplugged, VMOT on) | Multimeter from the driver's potentiometer to GND, then turn the potentiometer | **A4988:** about **0.4 V** (≈ 0.5–1 A per coil; see the stepper test). **TMC2209:** different formula, see the BTT TMC2209 hardware guide (in Git history, commit 3d4bd02: `Data_from_last_group_maynotbechanged/Hardware guides/`) and the motor's rated current |
| 7 | **Motor** on the driver's connector (power off when plugging in!) | Current limit 1.5 A. In the GUI: tick **Drivers enabled**, speed 200, **Step forward 200** | The motor turns smoothly; Position = 200. Then try Forward/Backward, STOP, and Esc |
| 8 | **Write it down** | Update the status table in `PCB_data/PIN_MAP.md` | |

Repeat steps 5–7 for each driver as you fit it. Fitting a driver: **power off**,
check the orientation (the EN pin of the module goes to the EN pin of the socket),
then power on and check VREF before plugging in its motor.

**If step 7 fails but steps 1–6 passed,** check:
- the **motor coil pairs** on J35;
- VREF too low;
- microstepping: the jumpers (JP1–JP10) should be bridged = 1/16, so 200
  steps is only 1/16 of a turn. Try 3200 steps for one full revolution.

---

## Firmware: build and upload

1. In VS Code, open the **PlatformIO Home** tab, choose **Open Project**, and
   select `Programs/test_scripts/pcb_test/firmware`.
2. Connect the Teensy via USB, then click **→ Upload**.
   - The first build downloads the Teensy toolchain, so it takes a while.
   - **The first time**, the Teensy Loader may ask you to **press the white
     program button** on the Teensy.

From a terminal:
```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d "<absolute path>\Programs\pcb_test\firmware" -t upload
```

## GUI

```powershell
python -m pip install -r Programs/test_scripts/pcb_test/gui/requirements.txt
python Programs/test_scripts/pcb_test/gui/pcb_gui.py
```

> ⚠️ Close the PlatformIO Serial Monitor before connecting. The Teensy does
> **not** restart when the GUI connects, and that's fine. If nothing answers,
> the GUI warns that the firmware is probably not uploaded.

- **Safety banner:**
  - green = relay closed, motor power on;
  - red = chain open, no motor power; moves are then refused.
- **Driver:**
  - choose any of the 10 drivers (default **M4 = A4**). The selection
    decides where motion and the pin test go. Each driver keeps its own
    position; only the selected one moves;
  - **Drivers enabled** controls EN for *all* drivers. It's off after every
    connect, for safety;
  - **Speed** is an editable dropdown. There is **no acceleration**: the motor
    starts at full speed and **STOP stops it instantly**. Without a ramp a
    motor can stall (buzz, skip steps) if the speed is too high for it or its
    load; then lower the speed.
- **Moves:**
  - Backward / Forward run continuously;
  - **Step** buttons move a fixed number of steps. Pressing them quickly
    **adds up**: 10 × 100 = 1000;
  - Position and Zero work as in the stepper test.
- **Keys:** **← / →** run the selected driver; **Esc = stop**.
- **PCB checks:**
  - **I2C scan:** checks the I2C bus (Teensy pins 24/25) and the MCP23017 at 0x20;
  - **Pin test:** forces the **selected driver's** STEP or DIR pin HIGH or LOW
    so you can measure it, and shows where to measure. **Release both**
    returns them to LOW. EN is tested with the **Drivers enabled** checkbox.

## Serial protocol (also usable in the Serial Monitor)

| Command | Meaning |
|---|---|
| `SEL <name>` | select a driver: `X1 X2 Y Z1 Z2 PUMP M1 M2 M3 M4` |
| `F` / `B` | run forward / backward continuously (constant speed, no ramp) |
| `S` / `X` | stop instantly (both the same) |
| `M <n>` | move n steps (repeated moves add up) |
| `V <sps>` | speed, 1–8000 (also changes a running motor at once) |
| `E <0\|1>` | EN for all drivers off / on |
| `?` / `Y` | report position / safety |
| `I` | I2C scan → `I2C 0x20` or `I2C none` |
| `P <pin> <0\|1\|R>` | pin test (any STEP/DIR pin in the table above, or 13) |

Replies: `READY`, `OK`, `ERR …`, `SEL <name>`, `POS n`, `DONE`, `SAFETY 1|0`
(1 = OK), `I2C …`.
