# PIN MAP: our PCB (KiCad project `PCB_Kicad`)

The reference for what is wired to what on **our** board. It was derived from
`PCB_Kicad.kicad_pcb` (pad → net → part), so it reflects the routed board,
not just the schematic.

> **Keep this file up to date.** When something is verified on the real
> hardware, or the board or cables change, update the table and the
> [Status / open questions](#status--open-questions) section.
> Firmware (`Software_LabBot-main/src/Teensy code/config.h`) and test scripts
> (`Test_Programs/`) must follow this file, **not** the previous group's `config.h`.

Legend in the "Old" column: `=` same pin as the previous group's firmware;
`MOVED` = same function, different pin; `NEW` = didn't exist before.

---

## 1. Teensy 4.1 (U9) pin map

### Main steppers: stepstick sockets U2–U7 (designed for TMC2209), STEP/DIR mode

> ⚠ **What's fitted now (2026-12-01): U4 and U6 are TMC2209s. U2, U3, U5 and
> U7 are MODIFIED A4988s.** There weren't enough TMC2209s, so A4988s were used.
>
> **A plain A4988 does not work in these sockets** (found 2026-11-30). The
> socket was laid out for a TMC2209:
>
> | Socket pin | TMC2209 | A4988 | On our board | Effect on a plain A4988 |
> |---|---|---|---|---|
> | 4 | PDN | MS3 | not connected | MS3 LOW → 1/8 step instead of 1/16 |
> | 5 | PDN | RESET | not connected | RESET floats |
> | 6 | CLK | SLEEP | **GND** | **the driver sleeps**: no holding, no movement, although the Teensy counts steps |
>
> **The modification done on every A4988 in U2/U3/U5/U7**, on the module's pins
> above its PCB:
> 1. **Pin 6 (SLEEP) bent out** so it doesn't touch the socket's GND.
> 2. **RESET (pin 5) and SLEEP (pin 6) wired together and to VDD** (+3.3 V,
>    power row, 2nd from the bottom). **Never to VMOT (24 V).** The modules had
>    no usable SLEEP pull-up (it measured about 100 kΩ, not 10 kΩ).
> 3. **MS3 (pin 4) wired to MS2 (pin 3)**, so MS1 = MS2 = MS3 = HIGH through
>    the socket's solder jumper. That gives **1/16 step**, like the TMC2209s.
>    Without this wire they run at 1/8.
>    - **Soldered (user, 2026-12-02): X1, X2, Z1 and the pump run at 1/16**, like the
>      TMC2209 axes.
>    - If it's undone, these axes run at 1/8 again, and their steps/mm halves.
>
> **Checks for a modified module:**
> - **Before fitting (power off):**
>   - MS3 ↔ MS2 about 0 Ω;
>   - VMOT ↔ VDD **OL**;
>   - no solder on STEP.
> - **After power-on:** SLEEP, MS1, MS2 and MS3 all read about 3.3 V.
>
> **Replacing a driver in U2–U7:** use a TMC2209, or an A4988 with all three
> changes. Never use a plain A4988. Note that the A4988s are louder than the
> TMC2209s, because they have no quiet (StealthChop) mode.

| Function | STEP pin | DIR pin | Driver (fitted 2026-12-01) | Motor connector | Old |
|---|---|---|---|---|---|
| X1 | 23 | 21 | U2 (modified A4988) | J14 | = |
| X2 | 22 | 20 | U3 (modified A4988) | J16 | = |
| Y | 19 | 41 | U4 (TMC2209) | J18 | = |
| Z1 (pipette) | 18 | 40 | U5 (modified A4988) | J19 | = |
| Z2 (gripper) | 15 | 39 | U6 (TMC2209) | J20 | = |
| Pump / PIP (plunger) | 14 | 38 | U7 (modified A4988) | J13 | = |
| **EN (all drivers, incl. A4988)** | 13 | | all | | = (now with 10k pull-up R20 → drivers OFF at boot) |

Net names on the board use `PWM_xx` for the STEP signals.

### Extra steppers: A4988 (A1–A4) via cable J36 → J37 (NEW)

The Teensy signals go out on header **J36**. The A4988 STEP/DIR inputs come in
on header **J37**. A user-made cable connects the two.
**The cable must be REVERSED** (J36 pin n → J37 pin 9−n) so that the net
names are true:

| Motor | STEP pin | DIR pin | Driver | Motor connector | J36 pin → J37 pin |
|---|---|---|---|---|---|
| M1 Tube shaker | 0 | 1 | A1 | J32 | 8→1 (STEP), 7→2 (DIR) |
| M2 Excenter shaker | 2 | 3 | A2 | J33 | 6→3, 5→4 |
| M3 Tray carrier | 4 | 5 | A3 | J34 | 4→5, 3→6 |
| M4 Tray collector | 6 | 7 | A4 | J35 | 2→7, 1→8 |

Pins 0–7 were the previous group's endstop inputs. Those moved to the
MCP23017 (section 2).

### Centrifuge front-panel buttons: through BC547 transistors Q1–Q5 to J5 (MOVED, POLARITY INVERTED)

**Teensy output HIGH = button pressed.** The previous group's firmware pulled
the pins LOW to press, so it must be inverted (idle = LOW).

| Button | Pin | Transistor | J5 pin | Old |
|---|---|---|---|---|
| Open (lid) | 8 | Q5 (R17) | 5 | MOVED (was "Lid" on 12) |
| SpeedDown | 9 | Q4 (R14) | 4 | MOVED (was 11) |
| SpeedUp | 10 | Q3 (R13) | 3 | = |
| ShortSpin | 11 | Q2 (R12) | 2 | MOVED (was 9) |
| Start/Stop | 12 | Q1 (R11) | 1 | NEW |

J5 pin 8 = GND; pins 6–7 unused.

### DC motors: L293D H-bridge (U1), logic 5 V, motor supply 12 V (CHANGED DRIVER)

Both L293D enable pins are tied to 3.3 V (always enabled), so the motors are
controlled only by these direction pins: both LOW = off, one HIGH = run.

| Function | Pin | Connector | Old |
|---|---|---|---|
| Lid motor CW | 26 | J2 "Låg åbner" | = (was H-bridge A) |
| Lid motor CCW | 27 | J2 | = (was H-bridge B) |
| Extra DC motor CW | 30 | J3 "Ekstra DC Motor" | NEW |
| Extra DC motor CCW | 31 | J3 | NEW |

Which direction (CW or CCW) opens the lid has **not** been verified.

**J3 is used as the tube-opener servo signal** (user, 2026-11-28), because
there's no free servo connector.
- **J3 pin 1** (pin 30 → L293D 3A → 3Y) switches about **0 / 10.5 V**. Never
  connect it to a servo directly.
- A **10 kΩ / 4.7 kΩ divider** in the cable gives about 3.4 V on the servo's
  signal input.
- **J3 pin 2** (pin 31) is held LOW and left unconnected. It is **not GND**:
  the L293D's low output sits about 1 V above ground.
- The servo's power and GND come from a buck converter on **J27** (see I2C
  below).
- Pin 30 has no hardware PWM, so the firmware uses Teensy's timer-based
  `Servo` library.

### Servos (5 V from PS1)

| Function | Pin | Connector | Old |
|---|---|---|---|
| Mini servo 1 | 28 | J9 | = **gripper jaw** (user, 2026-12-01). `GRIP <deg>` in `machine_test`, 0–90°, 750–2250 µs like before (open 60°, closed 66°) |
| Mini servo 2 | 29 | J11 | = **gripper rod**, continuous rotation, rack and pinion (user, 2026-12-01). `ROD EXT/RET <ms> [pct]` in `machine_test`. **Timed**: the old rod switch (their pin 16) has no input on our board |
| ~~Tube-opener servo~~ | ~~24~~ | — | **REMOVED.** Pin 24 is now I2C SCL. See open questions |

### I2C bus (Wire2) (NEW)

| Signal | Pin | Pull-up | Goes to |
|---|---|---|---|
| SCL | 24 | 4.7k (R22) | MCP23017 U10, J27 |
| SDA | 25 | 4.7k (R21) | MCP23017 U10, J27 |

In Arduino code, pins 24/25 are the **`Wire2`** bus on the Teensy 4.1.
J27 brings out 12 V, GND, SCL and SDA for off-board I2C devices.

| J27 pin | Signal |
|---|---|
| 1 | +12 V |
| 2 | GND |
| 3 | I2C SCL (Teensy 24) |
| 4 | I2C SDA (Teensy 25) |

**Not on the schematic:** a **buck converter** hangs off J27. It takes 12 V
from pin 1 and GND from pin 2, and powers the tube-opener servo at 5–6 V.
**Pins 3 and 4 must stay unconnected and insulated.**

The servo's signal used to be on pin 3 (SCL: the old servo pin 24). That made
the servo twitch with the I2C traffic, and it was a likely cause of the I2C
lock-ups (status item 9). From 2026-11-28 the signal goes to J3 instead (see
the DC motors section).

### Safety

| Function | Pin | Logic | Old |
|---|---|---|---|
| Sikkerhed_OK | 32 | **LOW = safe**, HIGH = E-stop pressed or door open | = (same pin and logic) |

Circuit: 5 V → E-stop (J21) → door 1 (J22) → door 2 (J23) → coil of relay K1
(flyback diode D1).

**E-stop cable on J21** (4 wires; colours checked by the user on 2026-12-02). The E-stop
has **two NC contacts**: one on the 5 V side of the coil and one on the GND side.

| J21 pin | Wire | Net | E-stop contact |
|---|---|---|---|
| 1 | yellow | 5V_Power | NC block A |
| 2 | white | → J22 → J23 → K1 coil A1 | NC block A |
| 3 | blue | K1 coil A2 (D1 anode) | NC block B |
| 4 | green | GND | NC block B |

**Never put yellow (5 V) and green (GND) on the same contact**: that shorts 5 V to GND
when the button is released.

**Check before power:** released, 1↔2 and 3↔4 read 0 Ω, and 1↔4 reads open; pressed,
all read open. When everything is closed, the coil is energised and:
- the NC contact (3.3 V → pin 32) opens, so R19 pulls pin 32 LOW = safe;
- the NO contact connects **+24 V → "+24V SAFE"**, which powers VMOT on all
  six TMC2209 and all four A4988 drivers.

So an E-stop or an open door **cuts motor power in hardware**. The firmware
pin is only for reporting.

### Free Teensy pins (not connected on the PCB)

16, 17, 33, 34, 35, 36, 37. These could be bodged in for extra I/O, e.g. the
tube-opener servo; 33, 36 and 37 can do PWM.

---

## 2. MCP23017 I/O expander (U10), I2C on Wire2

- Address: **0x20** (A0, A1, A2 all tied to GND).
- RESET is pulled up via R23. INTA/INTB are **not connected**, so the
  firmware has to poll the chip.
- All endstops now live here. Reads go over I2C (tens of µs each), so the old
  "poll the pin in a tight loop while stepping" homing code must be redesigned.

| Port pin | Signal | Connector | Wiring / logic | Old Teensy pin |
|---|---|---|---|---|
| GPA0 | Pump home | J15 | pull-up, switch to GND | 5 |
| GPA1 | Centrifuge lid OPEN switch ("Åben") | J17 pin 2 | pull-up (R16), switch to GND | 6 |
| GPA2 | Centrifuge lid CLOSED switch ("Lukket") | J17 pin 1 | pull-up (R15), switch to GND | 7 |
| GPA3 | Z1 home | J12 | pull-up (R4), switch to GND | 3 |
| GPA4 | Z2 home | J8 | pull-up (R3), switch to GND | 4 |
| GPA5 | X1 home | J4 | pull-up (R1), switch to GND | 0 |
| GPA6 | X2 home | J10 | pull-up (R6), switch to GND | 1 |
| GPA7 | Y home | J6 | pull-up (R2), switch to GND | 2 |
| GPB0 | Tray collector home, inside | J29 | pull-up (R26), switch to GND | NEW |
| GPB1 | Tray collector home, outside | J30 | pull-up (R27), switch to GND | NEW |
| GPB2 | MagBeads shaker index | J31 | pull-up (R28), switch to GND | NEW |
| GPB3 | Rod endstop | J7 | **pull-DOWN (R18), switch to 3.3 V** | 16 |
| GPB4 | Chain home | J24 | pull-up (R24), switch to GND | NEW |
| GPB5 | Tube shaker index | J28 | pull-up (R25), switch to GND | NEW |
| GPB6, GPB7 | free | — | — | — |

Logic for the pull-up switches: with an **NC** switch (as the previous group
used), the input reads HIGH when triggered, which is also what you get from a
broken cable (fail-safe). With an NO switch it's the other way round.
**The user says all switches are NC (2026-11-26)**, so HIGH = triggered. This
is what `Test_Programs/machine_test` uses. Not yet verified on the board.

**Which axis homes on which input** (user, 2026-11-26):
- tray carrier → GPB4 "Chain home" (J24);
- tray collector → GPB0 "inside" (J29);
- excenter shaker → GPB2 "MagBeads shaker index" (J31);
- tube shaker → GPB5 (J28).

The gantry, Z and pump inputs are as named in the table.

---

## 3. Power

| Rail | Source | Feeds |
|---|---|---|
| +24 V | J1 "Power IND", fuse F1 8 A slow | relay K1 COM, PS1, U8 |
| +24V SAFE | +24 V through relay K1 (only when safety OK) | VMOT on all stepper drivers |
| 5V_Power | PS1 TSR-2-2450 (24 V → 5 V) | servos J9/J11, L293D logic, safety chain J21 |
| +12 V | U8 TSR-3-24120 (24 V → 12 V), fuse F2 3 A slow | L293D motor supply, J25 blower, J26 LED, J27 |
| +3V3 | Teensy 3.3 V pin | driver logic, pull-ups, MCP23017, MS jumpers |

J25 (12 V blower) and J26 (12 V LED) are **always on**. There's no switching
transistor.

## 4. Stepper motor connectors (4-pin, all 10 the same pattern)

Checked pad by pad in `PCB_Kicad.kicad_pcb`. On **every** motor connector,
**pins 1+2 are one coil and pins 3+4 are the other coil**:

| Connector pin | TMC2209 (J13, J14, J16, J18, J19, J20) | A4988 (J32–J35) |
|---|---|---|
| 1 | A2 | 2B |
| 2 | A1 | 2A |
| 3 | B1 | 1A |
| 4 | B2 | 1B |

So a motor cable is: coil A on pins 1–2, coil B on pins 3–4. Swapping the
two wires of one coil (or swapping the coils) only reverses the direction.
A wire pair split across pins 2–3 gives a motor that buzzes but doesn't turn.

## 5. Microstepping (solder jumpers)

Every jumper is the "SolderJumper_2_**Bridged**" type, which is closed by
default as manufactured, connecting the MS pins to 3.3 V.

| Jumper | Driver | Bridged (default) | Cut |
|---|---|---|---|
| JP1 | U2 X1 (modified A4988, MS3 wired to MS2 on the module) | MS1=MS2=MS3=HIGH → **1/16** | all LOW → **full step** |
| JP2 | U3 X2 (modified A4988) | same as JP1 | same as JP1 |
| JP3 | U4 Y (TMC2209, MS1+MS2 tied) | MS1=MS2=HIGH → **1/16** | LOW/LOW → 1/8 |
| JP5 | U5 Z1 (modified A4988) | same as JP1 | same as JP1 |
| JP6 | U6 Z2 (TMC2209) | same as JP3 | same as JP3 |
| JP4 | U7 Pump (modified A4988) | same as JP1 | same as JP1 |
| JP7–JP10 | A1–A4 (A4988, MS1+MS2+MS3 tied) | all HIGH → **1/16** | all LOW → full step |

The jumper numbers don't follow the socket order: **U5 uses JP5, and U7 uses
JP4.** Check a jumper with USB on and 24 V off: MS1/MS2 on the module about
3.3 V means bridged, 0 V means cut.

At 1/16 the previous group's steps/mm still hold: X/Y = 100 and Z1/Z2/PIP = 400,
assuming the same pulleys and leadscrews.

---

## Status / open questions

| # | Item | Status |
|---|---|---|
| 1 | J36→J37 cable built **reversed** as described above | **Built reversed** (user, 2026-11-23). **Confirmed (2026-11-26):** the tray carrier (M3, pins 4/5) and tray collector (M4, pins 6/7) run correctly. **2026-11-30:** the excenter shaker (M2) always turned the same way. The DIR line in J36→J37 was at fault and has been repaired by the user. **2026-12-01:** the tube shaker (M1) starts and then stops, probably a loose wire at J32 or in its cable. Not solved yet |
| 2 | Tube-opener servo: no output on the new board (old pin 24 is now I2C). Where does it go? | **Decided (user, 2026-11-28):** the signal comes from **J3 pin 1** (pin 30, through the L293D) via a 10k/4.7k divider. Power comes from the buck converter on J27 (12 V/GND; SCL/SDA unconnected). Firmware: `TUBE <deg>` in `machine_test`. **Not yet tested on the servo.** Next PCB revision: add a proper servo connector on a free PWM pin (33/36/37) |
| 3 | Microstepping: are all JP1–JP10 still bridged on the physical board? | **OPEN.** Check the board (section 5). With the A4988s in U2/U3/U5/U7, 1/16 also needs the MS3→MS2 wire on each module (section 1): **soldered 2026-12-02**, so all gantry axes are at 1/16 |
| 4 | Endstop switch type (NC or NO) → active level per input | **NC** per the user (2026-11-26): HIGH = triggered. Not yet verified on the board (check the switch dots in `machine_test`) |
| 5 | Lid motor: does CW (pin 26) open or close? | **OPEN.** Implemented in `machine_test` (2026-12-02, `LID OPEN/CLOSE`, Shakers page). It assumes pin 26 = open, like the previous group, with **Swap direction** in the GUI. The lid switches (J17, GPA1 open / GPA2 closed) are assumed NC (HIGH = reached). Check both on the machine: try Close first, with a hand on Stop |
| 6 | What do M1–M4 and the extra DC motor drive? | **M1–M4 answered** (user, 2026-11-25): A1/M1 = tube shaker, A2/M2 = excenter shaker, A3/M3 = tray carrier, A4/M4 = tray collector. **Extra DC motor output J3:** used as the tube-opener servo signal (2026-11-28), see item 2 |
| 7 | What are mini servo 1 and 2 used for now? (old: gripper jaw and rod) | **Answered (user, 2026-12-01):** J9 = gripper jaw, J11 = gripper rod (continuous). Both are in `machine_test` (Gantry & toolhead page). **Not yet tested on the hardware.** The rod runs for a set time, because our board has no rod switch input. Next PCB revision: add one |
| 8 | Verified on hardware | **In progress** (2026-11-23): only driver A4 fitted. Follow the bring-up procedure in `Test_Programs/pcb_test/README.md` and record results here. ✅ Teensy runs `pcb_test` firmware over USB (COM5). ✅ **I2C on Wire2 (pins 24/25) works: MCP23017 answers at 0x20.** Safety pin 32 read `SAFETY 0` with the chain open. 2026-11-25: all parts fitted; with the chain closed it reads **`SAFETY 1`** ✅ (pin 32 follows the chain; it flickered 0/1 a few times while connecting, so check for a loose contact). +24V SAFE at VMOT not yet measured. **2026-11-26: the first motors turn on the PCB** ✅: tray carrier and tray collector jog, run sequences and home with `machine_test` (COM5). All 10 endstop inputs read 0 (free) with the switches connected and not pressed, which fits NC. Pressing each switch is still to be checked. **2026-12-01:** after the repairs (item 11) **every motor runs** in `machine_test`: X1+X2, Y, Z1, Z2, the pump, carrier, collector and excenter shaker. The tube shaker is intermittent (item 1). X is loud on the A4988s. The pump's endstop (J15) read "pressed" at rest, so check its wiring. Not done yet: homing the gantry, the tube-opener servo |
| 10 | **Damage on 2026-11-29** | A probe slipped and shorted **+24 V to GND** near U2. It destroyed the **Teensy** (it no longer showed up on USB, even on its own) and the TMC2209s **U2 and U3**. **U3 shorted EN (pin 13, shared by all drivers) to GND**: the EN line read 1 Ω to GND, and the Teensy's orange LED stayed off. **Replaced** with a new Teensy (COM6 on the laptop) and new U2/U3 (VREF set, in range). **Checked after the repair (2026-11-30):**
- the EN line is OK (orange LED on);
- the MCP23017 answers at 0x20;
- the E-stop cuts +24V SAFE in hardware (a motor turned freely when pressed), so K1 isn't welded;
- the safety signal follows the E-stop.

During the checks pin 32 once stuck at "1" even with the E-stop pressed, and read correctly after the pin was pushed into the socket. That's a weak contact at pin 32 (see also the flicker noted on 2026-11-25): **press the Teensy firmly into its socket**. When the E-stop opens, the relay contact bounces for a few ms (0/1 several times). Lessons: **VIN on the Teensy is not connected** (the Teensy is powered only from USB), and the **whole board's +3V3 rail comes from the Teensy's 3.3V pin**. So a driver that leaks 24 V into its logic side kills the Teensy. Before fitting a Teensy, check with the power off: pin 13 ↔ GND not a few Ω; 3.3V ↔ +24V SAFE and 13 ↔ +24V SAFE very high |
| 11 | **Incidents on 2026-11-30, and what they teach** | **The X2 A4988 was fitted backwards and one row off.** That Teensy was assumed damaged and was replaced with another Teensy (**now COM8** on the laptop). The driver was discarded. **An Arduino Uno stopped answering** after a breadboard driver test: the upload failed even with every wire removed, so its ATmega328P is probably dead. The bench now uses an **Arduino Mega 2560** (stepper_test, `-e mega`). **U5 pulled the shared EN line to 1.7 V / 0.7 V** instead of 3.3 V / 0 V, so the motors held while "disabled". U5 was replaced. **A screw shorted the STEP lines of Z2 and the pump** (pins 15/14), so both moved together; it was removed. **Rules from this:** (1) before 24 V after any driver change: same orientation as the neighbours, 8+8 pins, VMOT ↔ +24V 0 Ω, VMOT ↔ VDD OL; (2) USB first, then 24 V; off in reverse; (3) a driver that runs on a breadboard can still short EN; check that EN reads 3.3 V when disabled; (4) no metal screws or standoffs touching traces on the bottom (the STEP/DIR traces run at 0.2–0.5 mm spacing). The supply is a fixed 24 V with no current limit, so use a 24 V bulb in series for the first power-up after a repair |
| 9 | **I2C bus lock-up** | **Likely cause found (2026-11-28):** the tube-opener servo's signal wire was on J27 pin 3 (SCL). Moved to J3; confirm that the lock-up doesn't come back. **OPEN** (seen 2026-11-26). When the tray carrier reached its switch J24, the MCP23017 stopped answering: all switches read `?`, and the I2C scan hung even with the motors still. A Teensy reset brought it back. The cause isn't known: the switch/cable at J24 or motor noise. Isolate it: press J24 by hand with the drivers off, then run the carrier with J24 unplugged. The `machine_test` firmware now copes with it: it retries every 0.5 s, I2C runs at 100 kHz, and the GUI shows "ENDSTOPS OFFLINE" |

When an item is resolved, update the table above **and** the copies in
`README.md` ("Open questions") and `CLAUDE.md` ("Unresolved").
