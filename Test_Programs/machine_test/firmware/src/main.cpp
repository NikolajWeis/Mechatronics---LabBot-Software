// ============================================================================
// Machine test firmware: Teensy 4.1 on OUR PCB, all axes + homing
// ----------------------------------------------------------------------------
// Pins: PCB_data/PIN_MAP.md (checked pad by pad against PCB_Kicad.kicad_pcb).
// Endstops: MCP23017 (U10) at 0x20 on Wire2 (pins 24/25), all NC switches to
// GND with pull-ups -> HIGH = triggered (user, 2026-11-26; not yet verified).
//
// Logical axes (all can move AT THE SAME TIME, constant speed, NO ramp):
//   X           X1 (U2, 23/21) + X2 (U3, 22/20), driven together; X2 turns in
//               the OPPOSITE direction. Endstops X1 = GPA5 (J4), X2 = GPA6 (J10).
//               Homing squares the gantry: each motor stops on its own switch.
//   Y           U4 19/41, endstop GPA7 (J6)
//   Z1          U5 18/40, endstop GPA3 (J12)      (pipette)
//   Z2          U6 15/39, endstop GPA4 (J8)       (gripper)
//   PUMP        U7 14/38, endstop GPA0 (J15)
//   CARRIER     A3  4/5,  endstop GPB4 "Chain home" (J24)      tray carrier
//   COLLECTOR   A4  6/7,  endstop GPB0 "inside" (J29)          tray collector
//   EXSHAKER    A2  2/3,  endstop GPB2 "MagBeads index" (J31)  excenter shaker
//   TUBESHAKER  A1  0/1,  endstop GPB5 (J28)                   tube shaker
//
// Commands (one per line, case-insensitive):
//   <axis> F | B        run forward / backward continuously
//   <axis> S            stop instantly (also aborts homing; position kept)
//   <axis> M <n>        move n steps (negative = backward); quick repeats add up
//   <axis> G <pos>      go to absolute position pos (0 = home); already there = DONE at once
//   <axis> V <sps>      speed, 1..8000 steps/s (changes a running axis at once)
//   <axis> H [sps]      home: run toward the switch, stop on it, position = 0
//   <axis> INV <0|1>    invert direction (homing follows)
//   <axis> HD <-1|1>    homing direction (-1 = backward, 1 = forward)
//   <axis> LIM <0|1>    1 = refuse/stop moves toward home while the switch is
//                       pressed (linear axes); 0 = ignore (rotating shakers)
//   <axis> Z            set position to 0
//   <axis> ?            report position
//   <axis> W            report switch state
//   E <0|1>             drivers off / on (EN pin 13 is SHARED by all drivers)
//   STOP                stop all axes
//   SAFE?               report safety state
//   I                   I2C scan on Wire2
//   STATUS              SAFETY + every axis' POS and SWITCH (+ TUBE POS)
//
// Tube-opener servo (on the extra-DC-motor output J3, see PIN_MAP.md):
//   Teensy pin 30 -> L293D (U1) 3A -> J3 pin 1 (~0/10.5 V) -> 10k/4.7k divider in the
//   cable -> servo signal. Servo power: 5 V buck converter on J27 (12 V / GND).
//   J3 pin 2 (pin 31) is kept LOW and must be left unconnected.
//   TUBE <deg>          turn the servo to 0..120 deg (refused while safety is open)
//   TUBE OFF            stop the pulses (servo goes limp)
//   TUBE S              stop: like OFF if the servo is still moving
//   TUBE ?              report the angle
//   Replies: TUBE OK | TUBE ERR <why> | TUBE POS <deg>|OFF | TUBE DONE (after the
//   estimated travel time; a servo gives no feedback)
//
// Replies:
//   READY
//   <axis> OK | ERR <why> | POS <n> | DONE | HOMED | SWITCH <s> [<s2>]
//          (s = 1 triggered, 0 free, ? = endstops unavailable; X has two)
//   SYS OK | SYS ERR <why>       replies to global commands
//   SAFETY <1|0>                 1 = chain closed (motor power on)
//   I2C <addr...> | I2C none
// ============================================================================
#include <Arduino.h>
#include <AccelStepper.h>
#include <Wire.h>
#include <Servo.h>      // Teensy 4: timer-based, works on any pin (30 has no hardware PWM)

// ---------------------------------------------------------------------------
// Pins and constants
// ---------------------------------------------------------------------------
const uint8_t PIN_EN     = 13;   // EN for ALL drivers, active LOW, pull-up R20. LED on = disabled
const uint8_t PIN_SAFETY = 32;   // LOW = safe (relay K1 on, +24V SAFE on). Pull-down R19
// Tube opener servo on the extra-DC-motor H-bridge channel (J3). Same pulse range as
// the previous group's PWMServo (544-2400 us), so their angles (5 / 15 / 120) still apply.
const uint8_t PIN_TUBE_SERVO = 30;   // L293D 3A -> J3 pin 1
const uint8_t PIN_J3_OTHER   = 31;   // L293D 4A -> J3 pin 2: always LOW, leave unconnected
const int     TUBE_MIN_DEG   = 0;
const int     TUBE_MAX_DEG   = 120;
const int     TUBE_PULSE_MIN = 544;
const int     TUBE_PULSE_MAX = 2400;
const uint32_t TUBE_SETTLE_BASE_MS   = 300;   // estimated travel time = base + per degree
const uint32_t TUBE_SETTLE_PER_DEG_MS = 8;
// Outputs this program doesn't use, held at their "off / not pressed" level so that a
// floating Teensy pin can't run the lid motor or press a centrifuge button:
const uint8_t IDLE_LOW_PINS[] = {26, 27,              // lid motor (L293D 1A/2A, J2)
                                 8, 9, 10, 11, 12};   // centrifuge buttons (HIGH = press)
const uint8_t MCP_ADDR   = 0x20;
const uint8_t MCP_IODIRA = 0x00;
const uint8_t MCP_GPIOA  = 0x12;

// Endstop bit numbers in the 16-bit MCP23017 word: 0-7 = GPA0-7, 8-15 = GPB0-7
enum { GPA0 = 0, GPA1, GPA2, GPA3, GPA4, GPA5, GPA6, GPA7,
       GPB0, GPB1, GPB2, GPB3, GPB4, GPB5, GPB6, GPB7 };

const float    DEFAULT_SPEED        = 400.0;
const float    MAX_SPEED            = 8000.0;
const float    HOMING_SPEED_DEFAULT = 100.0;
const long     HOMING_MAX_STEPS     = 200000L;   // give up if no switch within this
const uint32_t REPORT_INTERVAL_MS   = 100;
const uint32_t POLL_FAST_US         = 1000;      // endstop poll while anything moves
const uint32_t POLL_SLOW_US         = 20000;     // endstop poll when idle
// While the MCP23017 doesn't answer, every I2C try can block the loop for 16-50 ms
// (Teensy Wire timeouts) and the motors would get almost no steps. So retry rarely.
const uint32_t POLL_DEAD_US         = 500000;
const uint32_t I2C_CLOCK            = 100000;    // 100 kHz: more margin against motor noise
const uint8_t  ENDSTOP_DEBOUNCE     = 3;
const uint8_t  SAFETY_DEBOUNCE      = 5;

// ---------------------------------------------------------------------------
// Motors and axes
// ---------------------------------------------------------------------------
struct Motor {
    AccelStepper st;
    uint8_t      esBit;      // endstop bit in the MCP23017 word
    bool         hit;        // debounced: true = switch triggered
    uint8_t      cnt;        // consecutive "triggered" reads
    bool         homeDone;   // this motor reached its switch (homing)
    long         homeStart;
    Motor(uint8_t step, uint8_t dir, uint8_t bit)
        : st(AccelStepper::DRIVER, step, dir), esBit(bit), hit(false), cnt(0),
          homeDone(false), homeStart(0) {}
};

Motor motors[] = {
    Motor(23, 21, GPA5),   // 0 X1        U2, motor J14, endstop J4
    Motor(22, 20, GPA6),   // 1 X2        U3, motor J16, endstop J10
    Motor(19, 41, GPA7),   // 2 Y         U4, motor J18, endstop J6
    Motor(18, 40, GPA3),   // 3 Z1        U5, motor J19, endstop J12
    Motor(15, 39, GPA4),   // 4 Z2        U6, motor J20, endstop J8
    Motor(14, 38, GPA0),   // 5 PUMP      U7, motor J13, endstop J15
    Motor( 4,  5, GPB4),   // 6 CARRIER   A3, motor J34, endstop J24
    Motor( 6,  7, GPB0),   // 7 COLLECTOR A4, motor J35, endstop J29
    Motor( 2,  3, GPB2),   // 8 EXSHAKER  A2, motor J33, endstop J31
    Motor( 0,  1, GPB5),   // 9 TUBESHAKER A1, motor J32, endstop J28
};
const uint8_t NUM_MOTORS = sizeof(motors) / sizeof(motors[0]);

enum Mode { IDLE, RUN, MOVE, HOME };

struct Axis {
    const char* name;
    uint8_t     m[2];        // motor indices
    uint8_t     n;           // number of motors (X = 2)
    bool        opposite;    // 2nd motor turns the opposite way (X2)
    bool        limit;       // endstop protection (see LIM)
    Mode        mode;
    float       speed;
    int8_t      runDir;
    bool        invert;
    int8_t      homeDir;
    bool        wasMoving;
    long        lastReported;
    uint32_t    lastReportTime;
};

Axis axes[] = {
    //  name          motors  n  opposite limit
    {"X",          {0, 1}, 2, true,  true,  IDLE, DEFAULT_SPEED, 1, false, -1, false, 0, 0},
    {"Y",          {2, 0}, 1, false, true,  IDLE, DEFAULT_SPEED, 1, false, -1, false, 0, 0},
    {"Z1",         {3, 0}, 1, false, true,  IDLE, DEFAULT_SPEED, 1, false, -1, false, 0, 0},
    {"Z2",         {4, 0}, 1, false, true,  IDLE, DEFAULT_SPEED, 1, false, -1, false, 0, 0},
    {"PUMP",       {5, 0}, 1, false, true,  IDLE, DEFAULT_SPEED, 1, false, -1, false, 0, 0},
    {"CARRIER",    {6, 0}, 1, false, true,  IDLE, DEFAULT_SPEED, 1, false, -1, false, 0, 0},
    {"COLLECTOR",  {7, 0}, 1, false, true,  IDLE, DEFAULT_SPEED, 1, false, -1, false, 0, 0},
    {"EXSHAKER",   {8, 0}, 1, false, false, IDLE, DEFAULT_SPEED, 1, false, -1, false, 0, 0},
    {"TUBESHAKER", {9, 0}, 1, false, false, IDLE, DEFAULT_SPEED, 1, false, -1, false, 0, 0},
};
const uint8_t NUM_AXES = sizeof(axes) / sizeof(axes[0]);

bool     driversEnabled = false;
bool     safetyOk       = false;
uint8_t  safetyCount    = 0;
bool     mcpOk          = false;
uint32_t lastPollUs     = 0;

Servo    tubeServo;
int      tubeAngle      = -1;      // -1 = off (no pulses)
bool     tubeBusy       = false;   // moving: DONE follows at tubeDoneAt
uint32_t tubeDoneAt     = 0;

char    lineBuf[64];
uint8_t lineLen = 0;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
inline Motor& mot(Axis& a, uint8_t i) { return motors[a.m[i]]; }

void reply(Axis& a, const char* msg) {
    Serial.print(a.name);
    Serial.print(' ');
    Serial.println(msg);
}

void reportPos(Axis& a) {
    a.lastReported = mot(a, 0).st.currentPosition();
    Serial.print(a.name);
    Serial.print(" POS ");
    Serial.println(a.lastReported);
}

void reportSwitch(Axis& a) {
    Serial.print(a.name);
    Serial.print(" SWITCH");
    for (uint8_t i = 0; i < a.n; i++) {
        Serial.print(' ');
        if (!mcpOk) Serial.print('?');
        else        Serial.print(mot(a, i).hit ? '1' : '0');
    }
    Serial.println();
}

void reportSafety() {
    Serial.print("SAFETY ");
    Serial.println(safetyOk ? 1 : 0);
}

bool anyHit(Axis& a) {
    for (uint8_t i = 0; i < a.n; i++)
        if (mot(a, i).hit) return true;
    return false;
}

void applyDirInvert(Axis& a) {
    for (uint8_t i = 0; i < a.n; i++) {
        bool inv = a.invert ^ (a.opposite && i == 1);   // X2 always opposite of X1
        mot(a, i).st.setPinsInverted(inv, false, false);
    }
}

void stopAxis(Axis& a) {
    a.mode = IDLE;
    for (uint8_t i = 0; i < a.n; i++) {
        AccelStepper& s = mot(a, i).st;
        s.moveTo(s.currentPosition());
        s.setSpeed(0);
    }
}

void stopAll() {
    for (auto& a : axes) if (a.mode != IDLE) stopAxis(a);
}

void applySpeed(Axis& a) {
    for (uint8_t i = 0; i < a.n; i++) {
        AccelStepper& s = mot(a, i).st;
        if (a.mode == RUN)       s.setSpeed(a.runDir * a.speed);
        else if (a.mode == MOVE) s.setSpeed(s.distanceToGo() > 0 ? a.speed : -a.speed);
    }
}

void setEnabled(bool on) {
    driversEnabled = on;
    digitalWrite(PIN_EN, on ? LOW : HIGH);   // active LOW
}

bool canMove(Axis& a) {
    if (!driversEnabled) { reply(a, "ERR drivers disabled"); return false; }
    if (!safetyOk)       { reply(a, "ERR safety open (no motor power)"); return false; }
    return true;
}

// ---------------------------------------------------------------------------
// MCP23017 endstops
// ---------------------------------------------------------------------------
bool initMcp() {
    Wire2.beginTransmission(MCP_ADDR);
    Wire2.write(MCP_IODIRA);
    Wire2.write(0xFF);                 // IODIRA: all inputs
    Wire2.write(0xFF);                 // IODIRB: all inputs (sequential addressing)
    return Wire2.endTransmission() == 0;
}

bool readMcp(uint16_t& bits) {
    Wire2.beginTransmission(MCP_ADDR);
    Wire2.write(MCP_GPIOA);
    if (Wire2.endTransmission(false) != 0) return false;
    if (Wire2.requestFrom(MCP_ADDR, (uint8_t)2) != 2) return false;
    uint8_t a = Wire2.read();
    uint8_t b = Wire2.read();
    bits = a | (uint16_t(b) << 8);
    return true;
}

void pollEndstops() {
    bool fast = false;
    for (auto& a : axes) if (a.mode != IDLE) fast = true;
    uint32_t now = micros();
    uint32_t interval = !mcpOk ? POLL_DEAD_US : (fast ? POLL_FAST_US : POLL_SLOW_US);
    if (now - lastPollUs < interval) return;
    lastPollUs = now;

    if (!mcpOk) {                       // try to free a stuck bus (begin() clocks it out)
        Wire2.begin();
        Wire2.setClock(I2C_CLOCK);
    }
    uint16_t bits = 0;
    bool ok = readMcp(bits);
    if (ok != mcpOk) {
        mcpOk = ok;
        if (ok) {
            initMcp();
            Serial.println("SYS OK endstops available");
        } else {
            Serial.println("SYS ERR endstops unavailable (MCP23017 not answering)");
            for (auto& m : motors) { m.hit = false; m.cnt = 0; }
            for (auto& a : axes) {
                if (a.mode == HOME) { stopAxis(a); reply(a, "ERR homing aborted: endstops unavailable"); }
            }
        }
        for (auto& a : axes) reportSwitch(a);
    }
    if (!ok) return;

    for (auto& a : axes) {
        bool changed = false;
        for (uint8_t i = 0; i < a.n; i++) {
            Motor& m = mot(a, i);
            bool raw = (bits >> m.esBit) & 1;    // NC + pull-up: HIGH = triggered
            if (raw) { if (m.cnt < ENDSTOP_DEBOUNCE) m.cnt++; }
            else     m.cnt = 0;
            bool hit = (m.cnt >= ENDSTOP_DEBOUNCE);
            if (hit != m.hit) { m.hit = hit; changed = true; }
        }
        if (changed) reportSwitch(a);
    }
}

// ---------------------------------------------------------------------------
// Tube-opener servo
// ---------------------------------------------------------------------------
void reportTube() {
    Serial.print("TUBE POS ");
    if (tubeAngle < 0) Serial.println("OFF");
    else               Serial.println(tubeAngle);
}

void tubeOff() {
    if (tubeServo.attached()) tubeServo.detach();
    pinMode(PIN_TUBE_SERVO, OUTPUT);
    digitalWrite(PIN_TUBE_SERVO, LOW);
    tubeAngle = -1;
    tubeBusy = false;
}

void handleTube(const char* arg) {
    if (!arg || strcmp(arg, "?") == 0) { reportTube(); return; }
    if (strcmp(arg, "OFF") == 0) {
        tubeOff();
        Serial.println("TUBE OK");
        reportTube();
        return;
    }
    if (strcmp(arg, "S") == 0) {           // stop: a servo can only stop by going limp
        bool wasBusy = tubeBusy;
        if (wasBusy) tubeOff();
        Serial.println("TUBE OK");
        if (wasBusy) reportTube();
        return;
    }
    char* end;
    long deg = strtol(arg, &end, 10);
    if (end == arg || (*end && *end != '.')) { Serial.println("TUBE ERR unknown command"); return; }
    if (deg < TUBE_MIN_DEG || deg > TUBE_MAX_DEG) { Serial.println("TUBE ERR angle must be 0-120"); return; }
    if (!safetyOk) { Serial.println("TUBE ERR safety open"); return; }
    int from = (tubeAngle < 0) ? -1 : tubeAngle;
    if (!tubeServo.attached()) tubeServo.attach(PIN_TUBE_SERVO, TUBE_PULSE_MIN, TUBE_PULSE_MAX);
    tubeServo.write((int)deg);
    // Unknown start (servo was off): assume the longest possible travel.
    uint32_t travel = (from < 0) ? (TUBE_MAX_DEG - TUBE_MIN_DEG) : (uint32_t)abs((int)deg - from);
    tubeAngle = (int)deg;
    tubeBusy = true;
    tubeDoneAt = millis() + TUBE_SETTLE_BASE_MS + travel * TUBE_SETTLE_PER_DEG_MS;
    Serial.println("TUBE OK");
}

void serviceTube() {
    if (tubeBusy && (int32_t)(millis() - tubeDoneAt) >= 0) {
        tubeBusy = false;
        reportTube();
        Serial.println("TUBE DONE");
    }
}

// ---------------------------------------------------------------------------
// Safety
// ---------------------------------------------------------------------------
void updateSafety() {
    bool okNow = (digitalRead(PIN_SAFETY) == LOW);
    if (okNow == safetyOk) { safetyCount = 0; return; }
    if (++safetyCount < SAFETY_DEBOUNCE) return;
    safetyCount = 0;
    safetyOk = okNow;
    reportSafety();
    if (!safetyOk) {
        for (auto& a : axes) {
            if (a.mode != IDLE) { stopAxis(a); reply(a, "ERR safety open: motor power cut"); }
        }
        // The servo's 5 V (buck on J27, from +12 V) is NOT cut by the E-stop: release it.
        if (tubeServo.attached()) {
            tubeOff();
            Serial.println("TUBE ERR safety open: servo released");
            reportTube();
        }
    }
}

// ---------------------------------------------------------------------------
// Motion, called every loop for every axis
// ---------------------------------------------------------------------------
void service(Axis& a) {
    if (a.mode == RUN || a.mode == MOVE) {
        // Endstop protection: never drive further into a pressed switch.
        for (uint8_t i = 0; i < a.n; i++) {
            Motor& m = mot(a, i);
            long dtg = m.st.distanceToGo();
            int dir = (a.mode == RUN) ? a.runDir : (dtg > 0 ? 1 : (dtg < 0 ? -1 : 0));
            if (a.limit && m.hit && dir == a.homeDir) {
                stopAxis(a);
                reply(a, "ERR endstop hit");
                break;
            }
        }
    }

    if (a.mode == RUN) {
        for (uint8_t i = 0; i < a.n; i++) mot(a, i).st.runSpeed();
    } else if (a.mode == MOVE) {
        bool done = true;
        for (uint8_t i = 0; i < a.n; i++) {
            AccelStepper& s = mot(a, i).st;
            s.runSpeedToPosition();
            if (s.distanceToGo() != 0) done = false;
        }
        if (done) a.mode = IDLE;
    } else if (a.mode == HOME) {
        bool all = true;
        for (uint8_t i = 0; i < a.n; i++) {
            Motor& m = mot(a, i);
            if (m.homeDone) continue;
            if (m.hit) {                       // this motor is on its switch: hold it
                m.homeDone = true;
                m.st.setSpeed(0);
                continue;
            }
            all = false;
            m.st.runSpeed();
            if (labs(m.st.currentPosition() - m.homeStart) > HOMING_MAX_STEPS) {
                stopAxis(a);
                reply(a, "ERR homing failed: switch not found");
                all = false;
                break;
            }
        }
        if (a.mode == HOME && all) {
            for (uint8_t i = 0; i < a.n; i++) mot(a, i).st.setCurrentPosition(0);
            stopAxis(a);
            reply(a, "HOMED");
        }
    }

    bool moving = (a.mode != IDLE);
    if (moving && millis() - a.lastReportTime >= REPORT_INTERVAL_MS) {
        a.lastReportTime = millis();
        if (mot(a, 0).st.currentPosition() != a.lastReported) reportPos(a);
    }
    if (a.wasMoving && !moving) {
        reportPos(a);
        reply(a, "DONE");
    }
    a.wasMoving = moving;
}

// ---------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------
Axis* findAxis(const char* name) {
    for (auto& a : axes) if (strcmp(name, a.name) == 0) return &a;
    return nullptr;
}

void handleAxis(Axis& a, const char* cmd, const char* arg) {
    bool hasArg = (arg && *arg);

    if (strcmp(cmd, "F") == 0 || strcmp(cmd, "B") == 0) {
        if (!canMove(a)) return;
        if (a.mode == HOME) { reply(a, "ERR homing in progress"); return; }
        int8_t d = (cmd[0] == 'F') ? 1 : -1;
        if (a.limit && anyHit(a) && d == a.homeDir) { reply(a, "ERR endstop hit"); return; }
        a.mode = RUN;
        a.wasMoving = true;
        a.runDir = d;
        applySpeed(a);
        reply(a, "OK");
    } else if (strcmp(cmd, "S") == 0) {
        stopAxis(a);
        reply(a, "OK");
    } else if (strcmp(cmd, "M") == 0) {
        if (!hasArg) { reply(a, "ERR M needs a number"); return; }
        if (!canMove(a)) return;
        if (a.mode == HOME) { reply(a, "ERR homing in progress"); return; }
        long n = atol(arg);
        if (n == 0) { reply(a, "OK"); return; }
        int8_t d = (n > 0) ? 1 : -1;
        if (a.limit && anyHit(a) && d == a.homeDir) { reply(a, "ERR endstop hit"); return; }
        for (uint8_t i = 0; i < a.n; i++) {
            AccelStepper& s = mot(a, i).st;
            long base = (a.mode == MOVE) ? s.targetPosition() : s.currentPosition();
            s.moveTo(base + n);
        }
        a.mode = MOVE;
        a.wasMoving = true;     // guarantees a DONE even if it finishes in the first loop pass
        applySpeed(a);                         // after moveTo(), which changes the speed
        reply(a, "OK");
    } else if (strcmp(cmd, "G") == 0) {
        // Go to an ABSOLUTE position (0 = home / zero). Already there = hold + DONE.
        if (!hasArg) { reply(a, "ERR G needs a position"); return; }
        if (!canMove(a)) return;
        if (a.mode != IDLE) { reply(a, "ERR stop the axis first"); return; }
        long target = atol(arg);
        long cur = mot(a, 0).st.currentPosition();
        if (target == cur) { reply(a, "OK"); reportPos(a); reply(a, "DONE"); return; }
        int8_t d = (target > cur) ? 1 : -1;
        if (a.limit && anyHit(a) && d == a.homeDir) { reply(a, "ERR endstop hit"); return; }
        for (uint8_t i = 0; i < a.n; i++) {     // X: both motors move by the same amount
            AccelStepper& s = mot(a, i).st;
            s.moveTo(s.currentPosition() + (target - cur));
        }
        a.mode = MOVE;
        a.wasMoving = true;     // guarantees a DONE even if it finishes in the first loop pass
        applySpeed(a);
        reply(a, "OK");
    } else if (strcmp(cmd, "V") == 0) {
        float v = hasArg ? atof(arg) : 0;
        if (v < 1 || v > MAX_SPEED) { reply(a, "ERR speed out of range"); return; }
        a.speed = v;
        applySpeed(a);
        reply(a, "OK");
    } else if (strcmp(cmd, "H") == 0) {
        if (!mcpOk) { reply(a, "ERR endstops unavailable (MCP23017)"); return; }
        if (!canMove(a)) return;
        if (a.mode != IDLE) { reply(a, "ERR stop the axis first"); return; }
        float hs = hasArg ? atof(arg) : HOMING_SPEED_DEFAULT;
        if (hs < 1 || hs > MAX_SPEED) { reply(a, "ERR homing speed out of range"); return; }
        for (uint8_t i = 0; i < a.n; i++) {
            Motor& m = mot(a, i);
            m.homeDone  = m.hit;               // already on the switch
            m.homeStart = m.st.currentPosition();
            m.st.setSpeed(a.homeDir * hs);
        }
        a.mode = HOME;
        a.wasMoving = true;     // already on the switch -> HOMED at once, and DONE must follow
        reply(a, "OK");
    } else if (strcmp(cmd, "INV") == 0 || strcmp(cmd, "HD") == 0 || strcmp(cmd, "LIM") == 0) {
        if (a.mode != IDLE) { reply(a, "ERR stop the axis first"); return; }
        if (!hasArg) { reply(a, "ERR missing value"); return; }
        int v = atoi(arg);
        if (cmd[0] == 'I') {
            if (v != 0 && v != 1) { reply(a, "ERR INV needs 0 or 1"); return; }
            a.invert = (v == 1);
            applyDirInvert(a);
        } else if (cmd[0] == 'H') {
            if (v != -1 && v != 1) { reply(a, "ERR HD needs -1 or 1"); return; }
            a.homeDir = v;
        } else {
            if (v != 0 && v != 1) { reply(a, "ERR LIM needs 0 or 1"); return; }
            a.limit = (v == 1);
        }
        reply(a, "OK");
    } else if (strcmp(cmd, "Z") == 0) {
        if (a.mode != IDLE) { reply(a, "ERR stop the axis first"); return; }
        for (uint8_t i = 0; i < a.n; i++) mot(a, i).st.setCurrentPosition(0);
        reply(a, "OK");
        reportPos(a);
    } else if (strcmp(cmd, "?") == 0) {
        reportPos(a);
    } else if (strcmp(cmd, "W") == 0) {
        reportSwitch(a);
    } else {
        reply(a, "ERR unknown command");
    }
}

void i2cScan() {
    Serial.print("I2C");
    bool any = false;
    for (uint8_t addr = 1; addr < 127; addr++) {
        Wire2.beginTransmission(addr);
        if (Wire2.endTransmission() == 0) {
            Serial.print(" 0x");
            if (addr < 16) Serial.print('0');
            Serial.print(addr, HEX);
            any = true;
        }
    }
    Serial.println(any ? "" : " none");
}

void handleCommand(char* line) {
    for (char* p = line; *p; p++) *p = toupper(*p);
    char* t0 = strtok(line, " ");
    if (!t0) return;
    char* t1 = strtok(nullptr, " ");
    char* t2 = strtok(nullptr, " ");

    if (strcmp(t0, "TUBE") == 0) { handleTube(t1); return; }

    Axis* a = findAxis(t0);
    if (a) {
        if (!t1) { reply(*a, "ERR missing command"); return; }
        handleAxis(*a, t1, t2);
        return;
    }

    if (strcmp(t0, "E") == 0) {
        if (!t1 || (strcmp(t1, "0") != 0 && strcmp(t1, "1") != 0)) {
            Serial.println("SYS ERR E needs 0 or 1");
            return;
        }
        if (t1[0] == '0') stopAll();
        setEnabled(t1[0] == '1');
        Serial.println("SYS OK");
    } else if (strcmp(t0, "STOP") == 0) {
        stopAll();
        if (tubeBusy) { tubeOff(); reportTube(); }   // a moving servo stops by going limp
        Serial.println("SYS OK");
    } else if (strcmp(t0, "SAFE?") == 0) {
        reportSafety();
    } else if (strcmp(t0, "I") == 0) {
        // On a dead bus the scan can block for seconds, so nothing may be moving meanwhile
        stopAll();
        i2cScan();
    } else if (strcmp(t0, "STATUS") == 0) {
        reportSafety();
        if (!mcpOk) Serial.println("SYS ERR endstops unavailable (MCP23017 not answering)");
        for (auto& ax : axes) { reportPos(ax); reportSwitch(ax); }
        reportTube();
        Serial.println("SYS OK");
    } else {
        Serial.println("SYS ERR unknown command");
    }
}

void readSerial() {
    while (Serial.available()) {
        char c = Serial.read();
        if (c == '\r') continue;
        if (c == '\n') {
            lineBuf[lineLen] = '\0';
            handleCommand(lineBuf);
            lineLen = 0;
        } else if (lineLen < sizeof(lineBuf) - 1) {
            lineBuf[lineLen++] = c;
        } else {
            lineLen = 0;
            Serial.println("SYS ERR line too long");
        }
    }
}

// ---------------------------------------------------------------------------
void setup() {
    Serial.begin(115200);                  // USB serial; the Teensy does NOT reset on connect
    pinMode(PIN_EN, OUTPUT);
    setEnabled(false);                     // drivers off until the user enables them
    pinMode(PIN_SAFETY, INPUT);            // external pull-down R19
    for (uint8_t p : IDLE_LOW_PINS) { pinMode(p, OUTPUT); digitalWrite(p, LOW); }
    pinMode(PIN_J3_OTHER, OUTPUT);
    digitalWrite(PIN_J3_OTHER, LOW);
    tubeOff();                             // no servo pulses until the first TUBE command

    for (auto& m : motors) m.st.setMaxSpeed(MAX_SPEED);   // upper limit for setSpeed()
    for (auto& a : axes) applyDirInvert(a);

    Wire2.begin();                         // pins 24 (SCL) / 25 (SDA)
    Wire2.setClock(I2C_CLOCK);
    initMcp();
    uint16_t bits = 0;
    mcpOk = readMcp(bits);
    if (mcpOk) {
        for (auto& m : motors) {
            bool raw = (bits >> m.esBit) & 1;
            m.cnt = raw ? ENDSTOP_DEBOUNCE : 0;
            m.hit = raw;
        }
    }

    safetyOk = (digitalRead(PIN_SAFETY) == LOW);
    Serial.println("READY");
    reportSafety();
    if (!mcpOk) Serial.println("SYS ERR endstops unavailable (MCP23017 not answering)");
}

void loop() {
    readSerial();
    updateSafety();
    pollEndstops();
    serviceTube();
    for (auto& a : axes) service(a);
}
