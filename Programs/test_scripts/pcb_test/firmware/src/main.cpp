// ============================================================================
// PCB bring-up test firmware: Teensy 4.1 on OUR PCB, all 10 stepper drivers
// ----------------------------------------------------------------------------
// All pins come from PCB_data/PIN_MAP.md (derived from the KiCad board file and
// re-checked pad by pad against PCB_Kicad.kicad_pcb).
//
//   TMC2209 stepsticks U2-U7 (wired directly to the Teensy):
//     X1 = U2, X2 = U3, Y = U4, Z1 = U5, Z2 = U6, PUMP = U7
//   A4988 drivers A1-A4 (through the REVERSED J36 -> J37 cable):
//     M1 = A1, M2 = A2, M3 = A3, M4 = A4
//
// One driver is "selected" at a time and receives all motion commands; the
// others stand still and keep their own position. The loop never blocks, so
// STOP works at any time.
//
// NO ACCELERATION: motors start at full speed and stop instantly (constant
// speed, AccelStepper runSpeed()). At high speeds a motor may stall (skip
// steps) when it starts without a ramp. If that happens, lower the speed.
//
// Commands (one per line, case-insensitive):
//   SEL <name>     select a driver: X1 X2 Y Z1 Z2 PUMP M1 M2 M3 M4
//                  (refused while moving)
//   F / B          run forward / backward continuously
//   S / X          stop instantly (both are the same; X = the GUI's Esc key)
//   M <n>          move n steps (negative = backward); repeated moves add up
//   V <sps>        speed, steps/s (1..MAX_SPEED), all drivers; changes a running
//                  motor at once
//   E <0|1>        drivers off / on (EN pin 13 is SHARED by every driver)
//   ?              report position of the selected driver
//   Y              report safety state
//   I              I2C scan on Wire2 (pins 24/25), expect 0x20 = MCP23017
//   P <pin> <0|1|R> pin test: force an output pin HIGH/LOW for multimeter checks,
//                  R = release (back to LOW). Allowed: any STEP/DIR pin, and 13.
//
// Replies:
//   READY, OK, ERR <why>
//   SEL <name>     selected driver
//   POS <n>        position (steps), every 100 ms while moving + when stopped
//   DONE           motion finished
//   SAFETY <1|0>   1 = safety chain closed (motor power ON), 0 = open (power OFF).
//                  Sent at startup, on Y, and whenever it changes.
//   I2C <addr...>  addresses found, e.g. "I2C 0x20", or "I2C none"
// ============================================================================
#include <Arduino.h>
#include <AccelStepper.h>
#include <Wire.h>

// ---------------------------------------------------------------------------
// Pins (PCB_data/PIN_MAP.md)
// ---------------------------------------------------------------------------
const uint8_t PIN_EN     = 13;  // EN for ALL 10 drivers, active LOW, 10k pull-up R20 (off at boot).
                                // Also the Teensy's orange LED: LED ON = drivers DISABLED.
const uint8_t PIN_SAFETY = 32;  // Sikkerhed_OK: LOW = safe (relay K1 energised, +24V SAFE on).
                                // Hardware pull-down R19 -> plain INPUT.

struct DriverInfo {
    const char* name;   // name used by SEL
    uint8_t     step;
    uint8_t     dir;
};

const uint8_t NUM_DRIVERS = 10;
const DriverInfo DRIVERS[NUM_DRIVERS] = {
    // TMC2209 (net names PWM_xx / DIR_xx)
    {"X1",   23, 21},   // U2, motor J14
    {"X2",   22, 20},   // U3, motor J16
    {"Y",    19, 41},   // U4, motor J18
    {"Z1",   18, 40},   // U5, motor J19
    {"Z2",   15, 39},   // U6, motor J20
    {"PUMP", 14, 38},   // U7, motor J13
    // A4988 via the reversed J36 -> J37 cable
    {"M1",    0,  1},   // A1, motor J32
    {"M2",    2,  3},   // A2, motor J33
    {"M3",    4,  5},   // A3, motor J34
    {"M4",    6,  7},   // A4, motor J35
};

// ---------------------------------------------------------------------------
// Settings
// ---------------------------------------------------------------------------
const uint8_t  DEFAULT_DRIVER     = 9;       // index of M4 (A4, the first driver fitted)
const float    DEFAULT_SPEED      = 400.0;   // steps/s
const float    MAX_SPEED          = 8000.0;  // Teensy 4.1 handles this easily
const uint32_t REPORT_INTERVAL_MS = 100;
const uint8_t  SAFETY_DEBOUNCE    = 5;       // consecutive equal reads before a change counts

AccelStepper motors[NUM_DRIVERS] = {
    AccelStepper(AccelStepper::DRIVER, DRIVERS[0].step, DRIVERS[0].dir),
    AccelStepper(AccelStepper::DRIVER, DRIVERS[1].step, DRIVERS[1].dir),
    AccelStepper(AccelStepper::DRIVER, DRIVERS[2].step, DRIVERS[2].dir),
    AccelStepper(AccelStepper::DRIVER, DRIVERS[3].step, DRIVERS[3].dir),
    AccelStepper(AccelStepper::DRIVER, DRIVERS[4].step, DRIVERS[4].dir),
    AccelStepper(AccelStepper::DRIVER, DRIVERS[5].step, DRIVERS[5].dir),
    AccelStepper(AccelStepper::DRIVER, DRIVERS[6].step, DRIVERS[6].dir),
    AccelStepper(AccelStepper::DRIVER, DRIVERS[7].step, DRIVERS[7].dir),
    AccelStepper(AccelStepper::DRIVER, DRIVERS[8].step, DRIVERS[8].dir),
    AccelStepper(AccelStepper::DRIVER, DRIVERS[9].step, DRIVERS[9].dir),
};

enum Mode { IDLE, RUN, MOVE };       // RUN = continuous, MOVE = to a target
Mode     mode           = IDLE;
float    speed          = DEFAULT_SPEED;    // steps/s, always positive
int8_t   runDir         = 1;                // +1 forward, -1 backward (RUN mode)

uint8_t  sel            = DEFAULT_DRIVER;   // index of the selected driver
bool     driversEnabled = false;
bool     wasRunning     = false;
long     lastReported   = 0;
uint32_t lastReportTime = 0;

bool     safetyOk       = false;
uint8_t  safetyCount    = 0;

char    lineBuf[48];
uint8_t lineLen = 0;

AccelStepper& cur() { return motors[sel]; }

// ---------------------------------------------------------------------------
void setEnabled(bool on) {
    driversEnabled = on;
    digitalWrite(PIN_EN, on ? LOW : HIGH);   // active LOW
}

bool moving() { return mode != IDLE; }

// Stop on the spot (no ramp): target = here, speed = 0.
void hardStop() {
    mode = IDLE;
    cur().moveTo(cur().currentPosition());
    cur().setSpeed(0);
}

// Apply the current speed with the right sign for the active mode.
void applySpeed() {
    if (mode == RUN) {
        cur().setSpeed(runDir * speed);
    } else if (mode == MOVE) {
        cur().setSpeed(cur().distanceToGo() > 0 ? speed : -speed);
    }
}

void reportPosition() {
    lastReported = cur().currentPosition();
    Serial.print(F("POS "));
    Serial.println(lastReported);
}

void reportSafety() {
    Serial.print(F("SAFETY "));
    Serial.println(safetyOk ? 1 : 0);
}

void reportSel() {
    Serial.print(F("SEL "));
    Serial.println(DRIVERS[sel].name);
}

// Is this pin one of the STEP/DIR outputs (or EN)?
bool isTestPin(long pin) {
    if (pin == PIN_EN) return true;
    for (uint8_t i = 0; i < NUM_DRIVERS; i++)
        if (pin == DRIVERS[i].step || pin == DRIVERS[i].dir) return true;
    return false;
}

// Debounced safety input; report changes; stop at once if motor power is cut.
void updateSafety() {
    bool okNow = (digitalRead(PIN_SAFETY) == LOW);
    if (okNow == safetyOk) {
        safetyCount = 0;
        return;
    }
    if (++safetyCount < SAFETY_DEBOUNCE) return;
    safetyCount = 0;
    safetyOk = okNow;
    reportSafety();
    if (!safetyOk && moving()) {
        hardStop();
        Serial.println(F("ERR safety open: motor power cut"));
    }
}

void i2cScan() {
    Serial.print(F("I2C"));
    bool any = false;
    for (uint8_t addr = 1; addr < 127; addr++) {
        Wire2.beginTransmission(addr);
        if (Wire2.endTransmission() == 0) {
            Serial.print(F(" 0x"));
            if (addr < 16) Serial.print('0');
            Serial.print(addr, HEX);
            any = true;
        }
    }
    Serial.println(any ? "" : " none");
}

bool canMove() {
    if (!driversEnabled) { Serial.println(F("ERR drivers disabled")); return false; }
    if (!safetyOk)       { Serial.println(F("ERR safety open (no motor power)")); return false; }
    return true;
}

// ---------------------------------------------------------------------------
void handleCommand(char* line) {
    while (*line == ' ') line++;
    if (*line == '\0') return;
    for (char* p = line; *p; p++) *p = toupper(*p);

    // ---- multi-letter commands first
    if (strncmp(line, "SEL", 3) == 0) {
        char* name = line + 3;
        while (*name == ' ') name++;
        int found = -1;
        for (uint8_t i = 0; i < NUM_DRIVERS; i++)
            if (strcmp(name, DRIVERS[i].name) == 0) found = i;
        if (found < 0) {
            Serial.println(F("ERR SEL needs X1 X2 Y Z1 Z2 PUMP M1 M2 M3 M4"));
            return;
        }
        if (moving()) { Serial.println(F("ERR stop the motor first")); return; }
        sel = found;
        Serial.println(F("OK"));
        reportSel();
        reportPosition();
        return;
    }

    char cmd = line[0];
    char* arg = line + 1;
    while (*arg == ' ') arg++;

    switch (cmd) {
        case 'F':
        case 'B':
            if (!canMove()) return;
            mode = RUN;
            runDir = (cmd == 'F') ? 1 : -1;
            applySpeed();
            Serial.println(F("OK"));
            break;

        case 'S':
        case 'X':
            hardStop();
            Serial.println(F("OK"));
            break;

        case 'M': {
            if (!canMove()) return;
            char* end;
            long n = strtol(arg, &end, 10);
            if (end == arg) { Serial.println(F("ERR M needs a number")); return; }
            // Add to the previous target so quick repeated moves accumulate,
            // unless we're running continuously (then start from here).
            long base = (mode == MOVE) ? cur().targetPosition() : cur().currentPosition();
            cur().moveTo(base + n);
            if (cur().distanceToGo() == 0) {
                hardStop();
            } else {
                mode = MOVE;
                applySpeed();             // after moveTo(), which changes the speed
            }
            Serial.println(F("OK"));
            break;
        }

        case 'V': {
            float v = atof(arg);
            if (v < 1 || v > MAX_SPEED) { Serial.println(F("ERR speed out of range")); return; }
            speed = v;
            applySpeed();                 // a running motor changes speed at once
            Serial.println(F("OK"));
            break;
        }

        case 'E':
            if (*arg != '0' && *arg != '1') { Serial.println(F("ERR E needs 0 or 1")); return; }
            if (*arg == '0') hardStop();
            setEnabled(*arg == '1');
            Serial.println(F("OK"));
            break;

        case '?':
            reportPosition();
            break;

        case 'Y':
            reportSafety();
            break;

        case 'I':
            i2cScan();
            break;

        case 'P': {
            // P <pin> <0|1|R>
            char* end;
            long pin = strtol(arg, &end, 10);
            if (end == arg || !isTestPin(pin)) {
                Serial.println(F("ERR pin must be a STEP/DIR pin or 13"));
                return;
            }
            if (moving()) { Serial.println(F("ERR stop the motor first")); return; }
            while (*end == ' ') end++;
            if (*end != '0' && *end != '1' && *end != 'R') { Serial.println(F("ERR P needs 0, 1 or R")); return; }
            if (pin == PIN_EN) {
                // EN: HIGH = drivers off, LOW = drivers on. R = drivers off (safe default).
                setEnabled(*end == '0');
            } else {
                digitalWrite(pin, (*end == '1') ? HIGH : LOW);   // R -> LOW (idle level)
            }
            Serial.println(F("OK"));
            break;
        }

        default:
            Serial.println(F("ERR unknown command"));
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
            Serial.println(F("ERR line too long"));
        }
    }
}

// ---------------------------------------------------------------------------
void setup() {
    Serial.begin(115200);                  // USB serial; the Teensy does NOT reset on connect
    pinMode(PIN_EN, OUTPUT);
    setEnabled(false);                     // drivers off until the user enables them
    pinMode(PIN_SAFETY, INPUT);            // external pull-down R19

    for (uint8_t i = 0; i < NUM_DRIVERS; i++) {
        pinMode(DRIVERS[i].step, OUTPUT);
        pinMode(DRIVERS[i].dir, OUTPUT);
        digitalWrite(DRIVERS[i].step, LOW);
        digitalWrite(DRIVERS[i].dir, LOW);
        motors[i].setMaxSpeed(MAX_SPEED);   // upper limit for setSpeed()
    }

    Wire2.begin();                         // pins 24 (SCL) / 25 (SDA), MCP23017

    safetyOk = (digitalRead(PIN_SAFETY) == LOW);
    Serial.println(F("READY"));
    reportSel();
    reportSafety();
}

void loop() {
    readSerial();
    updateSafety();
    if (mode == RUN) {
        cur().runSpeed();                     // constant speed, no ramp
    } else if (mode == MOVE) {
        cur().runSpeedToPosition();           // constant speed until the target
        if (cur().distanceToGo() == 0) mode = IDLE;
    }

    bool running = moving();
    if (running && millis() - lastReportTime >= REPORT_INTERVAL_MS) {
        lastReportTime = millis();
        if (cur().currentPosition() != lastReported) reportPosition();
    }
    if (wasRunning && !running) {
        reportPosition();
        Serial.println(F("DONE"));
    }
    wasRunning = running;
}
