// ============================================================================
// Stepper test firmware: TWO A4988 drivers + NEMA 17 motors + homing endstops
// ----------------------------------------------------------------------------
// Controlled over USB serial (115200 baud), one text command per line.
// The loop never blocks, so STOP is handled immediately, and both motors can
// move, home and stop completely independently of each other.
//
// Every command starts with the motor number (1 or 2); spaces are optional:
//   <m>F          run forward continuously (until S)          e.g. 1F
//   <m>B          run backward continuously (until S)         e.g. 2B
//   <m>S          stop (decelerates; aborts homing instantly) e.g. 1S
//   <m>M <n>      move n steps (negative = backward)          e.g. 2M -200
//   <m>V <sps>    set speed in steps/s (also while running)   e.g. 1V 800
//   <m>E <0|1>    disable / enable that motor's driver        e.g. 2E 0
//   <m>H [sps]    home: creep toward the endstop, stop on it, position = 0
//   <m>W          report that motor's endstop state
//   <m>?          report that motor's position
//
// Replies (all prefixed with the motor number except READY / prefix errors):
//   READY            sent once at startup
//   <m> OK           command accepted
//   <m> ERR <why>    rejected or a problem (e.g. "2 ERR endstop hit")
//   <m> POS <n>      signed steps actually taken (+ fwd, - back); every 100 ms
//                    while moving and once when the motor stops
//   <m> SWITCH <n>   endstop state, 1 = triggered. At startup, on W, and on change
//   <m> HOMED        homing finished: on the switch, position = 0
//   <m> DONE         a move, stop or homing has finished
//   ERR need motor number 1 or 2
//
// Performance: the Uno computes the steps for both motors in one loop. It
// manages roughly 4000 steps/s IN TOTAL; with both motors at high speed at
// the same time each gets slower / uneven. One motor alone can go higher.
// ============================================================================
#include <Arduino.h>
#include <AccelStepper.h>

// ---------------------------------------------------------------------------
// Pin configuration: change these to match your wiring
// Endstops: NC contact between the pin and GND. Internal pull-up ->
// not pressed = LOW, pressed = HIGH. A broken wire also reads "triggered".
// ---------------------------------------------------------------------------
// Motor 1
const uint8_t M1_PIN_STEP    = 12;
const uint8_t M1_PIN_DIR     = 11;
const uint8_t M1_PIN_ENABLE  = 13;  // active LOW. On the Uno pin 13 is also the "L" LED
const uint8_t M1_PIN_ENDSTOP = 10;
const int     M1_HOME_DIR    = -1;  // -1 = switch is "backward", +1 = "forward". FLIP if wrong
const bool    M1_INVERT_DIR  = false; // true = swap forward/backward (incl. homing direction)

// Motor 2
const uint8_t M2_PIN_STEP    = 8;
const uint8_t M2_PIN_DIR     = 7;
const uint8_t M2_PIN_ENABLE  = 9;   // active LOW
const uint8_t M2_PIN_ENDSTOP = 6;
const int     M2_HOME_DIR    = -1;  // -1 = switch is "backward", +1 = "forward". FLIP if wrong
const bool    M2_INVERT_DIR  = true;  // motor 2 turned the wrong way: forward/backward and
                                      // homing are all swapped by inverting the DIR signal

// ---------------------------------------------------------------------------
// Settings shared by both motors
// ---------------------------------------------------------------------------
const float    DEFAULT_SPEED          = 400.0;   // steps/s at startup
const float    ACCEL                  = 800.0;   // steps/s^2: gentle ramp, no jerk at start
const float    MAX_SPEED_LIMIT        = 6000.0;  // highest speed accepted (see performance note)
const uint32_t REPORT_INTERVAL_MS     = 100;     // how often POS is sent while moving
const float    HOMING_SPEED_DEFAULT   = 100.0;   // steps/s for H without a speed
const long     HOMING_MAX_STEPS       = 200000L; // give up if the switch isn't found within this
const uint8_t  ENDSTOP_DEBOUNCE_READS = 3;       // consecutive "pressed" reads needed

// Target far away used for "run continuously": with run() this keeps the
// acceleration ramp (runSpeed() would start at full speed with a jerk).
const long FAR_AWAY = 1000000000L;

// ---------------------------------------------------------------------------
// Everything that belongs to one motor + its endstop
// ---------------------------------------------------------------------------
struct Axis {
    uint8_t      id;            // 1 or 2 (used as reply prefix)
    uint8_t      pinEnable;
    uint8_t      pinEndstop;
    int          homeDir;
    bool         invertDir;
    AccelStepper stepper;

    bool     driverEnabled;
    bool     wasRunning;
    long     lastReported;
    uint32_t lastReportTime;
    bool     homing;            // a homing move is in progress
    long     homingStart;       // position where homing started
    bool     endstopHit;        // debounced endstop state (true = pressed)
    uint8_t  endstopCount;      // consecutive "pressed" reads

    Axis(uint8_t id_, uint8_t step, uint8_t dir, uint8_t en, uint8_t es, int hd, bool inv)
        : id(id_), pinEnable(en), pinEndstop(es), homeDir(hd), invertDir(inv),
          stepper(AccelStepper::DRIVER, step, dir),
          driverEnabled(true), wasRunning(false), lastReported(0), lastReportTime(0),
          homing(false), homingStart(0), endstopHit(false), endstopCount(0) {}
};

Axis axes[2] = {
    Axis(1, M1_PIN_STEP, M1_PIN_DIR, M1_PIN_ENABLE, M1_PIN_ENDSTOP, M1_HOME_DIR, M1_INVERT_DIR),
    Axis(2, M2_PIN_STEP, M2_PIN_DIR, M2_PIN_ENABLE, M2_PIN_ENDSTOP, M2_HOME_DIR, M2_INVERT_DIR),
};

char    lineBuf[32];
uint8_t lineLen = 0;

// ---------------------------------------------------------------------------
// Output helpers: every per-motor line starts with "<id> "
// ---------------------------------------------------------------------------
void prefix(Axis& a) {
    Serial.print(a.id);
    Serial.print(' ');
}

void reply(Axis& a, const __FlashStringHelper* text) {
    prefix(a);
    Serial.println(text);
}

void reportPosition(Axis& a) {
    a.lastReported = a.stepper.currentPosition();
    prefix(a);
    Serial.print(F("POS "));
    Serial.println(a.lastReported);
}

void reportSwitch(Axis& a) {
    prefix(a);
    Serial.print(F("SWITCH "));
    Serial.println(a.endstopHit ? 1 : 0);
}

// ---------------------------------------------------------------------------
// Per-motor helpers
// ---------------------------------------------------------------------------
void setDriverEnabled(Axis& a, bool on) {
    a.driverEnabled = on;
    digitalWrite(a.pinEnable, on ? LOW : HIGH);  // active LOW
}

// Stop immediately, without a deceleration ramp (target = where we are now).
void hardStop(Axis& a) {
    a.stepper.setCurrentPosition(a.stepper.currentPosition());
}

// Read the endstop with a simple debounce; report it whenever the state changes.
void updateEndstop(Axis& a) {
    bool pressedNow = (digitalRead(a.pinEndstop) == HIGH);  // NC + pull-up: HIGH = pressed
    if (pressedNow) {
        if (a.endstopCount < ENDSTOP_DEBOUNCE_READS) a.endstopCount++;
    } else {
        a.endstopCount = 0;
    }
    bool hit = (a.endstopCount >= ENDSTOP_DEBOUNCE_READS);
    if (hit != a.endstopHit) {
        a.endstopHit = hit;
        reportSwitch(a);
    }
}

void finishHoming(Axis& a) {
    a.homing = false;
    a.stepper.setCurrentPosition(0);    // this is the reset of the step count
    reportPosition(a);
    reply(a, F("HOMED"));
}

void startHoming(Axis& a, float sps) {
    if (a.endstopHit) {                 // already sitting on the switch: just zero
        reply(a, F("OK"));
        finishHoming(a);
        reply(a, F("DONE"));
        return;
    }
    hardStop(a);                        // cancel any move in progress
    a.homing = true;
    a.homingStart = a.stepper.currentPosition();
    a.stepper.setSpeed(a.homeDir * sps);  // constant speed, used with runSpeed()
    reply(a, F("OK"));
}

// Called every loop for each motor: homing / normal motion / reports.
void serviceAxis(Axis& a) {
    if (a.homing) {
        // ---- Homing: constant slow speed until the switch is hit
        if (a.endstopHit) {
            finishHoming(a);
        } else if (labs(a.stepper.currentPosition() - a.homingStart) > HOMING_MAX_STEPS) {
            a.homing = false;
            hardStop(a);
            reply(a, F("ERR homing failed: switch not found"));
        } else {
            a.stepper.runSpeed();
        }
    } else {
        // ---- Normal moves. Endstop protection: never drive further INTO a pressed switch.
        if (a.endstopHit && a.stepper.distanceToGo() * a.homeDir > 0) {
            hardStop(a);
            reply(a, F("ERR endstop hit"));
        }
        a.stepper.run();                // at most one step per call; never blocks
    }

    bool running = a.stepper.isRunning();

    // Periodic position report while moving (also during homing)
    if (running && millis() - a.lastReportTime >= REPORT_INTERVAL_MS) {
        a.lastReportTime = millis();
        if (a.stepper.currentPosition() != a.lastReported) reportPosition(a);
    }

    // Motor just stopped: send the final exact position + DONE
    if (a.wasRunning && !running) {
        reportPosition(a);
        reply(a, F("DONE"));
    }
    a.wasRunning = running;
}

// ---------------------------------------------------------------------------
// Handle one complete command line: "<motor><command> [argument]"
// ---------------------------------------------------------------------------
void handleCommand(char* line) {
    while (*line == ' ') line++;
    if (*line == '\0') return;                  // empty line

    if (*line != '1' && *line != '2') {
        Serial.println(F("ERR need motor number 1 or 2"));
        return;
    }
    Axis& a = axes[*line - '1'];
    line++;
    while (*line == ' ') line++;

    char cmd = toupper(*line);
    char* arg = (*line == '\0') ? line : line + 1;  // the rest is the argument (if any)

    switch (cmd) {
        case 'F':
        case 'B':
            if (!a.driverEnabled) { reply(a, F("ERR driver disabled")); return; }
            if (a.homing)         { reply(a, F("ERR homing in progress")); return; }
            a.stepper.moveTo(a.stepper.currentPosition() + (cmd == 'F' ? FAR_AWAY : -FAR_AWAY));
            reply(a, F("OK"));
            break;

        case 'S':
            if (a.homing) {
                a.homing = false;               // abort homing: stop at once, position NOT zeroed
                hardStop(a);
            } else {
                a.stepper.stop();               // shortest stop within the ramp
            }
            reply(a, F("OK"));
            break;

        case 'M': {
            if (!a.driverEnabled) { reply(a, F("ERR driver disabled")); return; }
            if (a.homing)         { reply(a, F("ERR homing in progress")); return; }
            char* end;
            long n = strtol(arg, &end, 10);
            if (end == arg) { reply(a, F("ERR M needs a number")); return; }
            a.stepper.move(n);                  // relative to the current position
            reply(a, F("OK"));
            break;
        }

        case 'V': {
            float sps = atof(arg);
            if (sps < 1 || sps > MAX_SPEED_LIMIT) { reply(a, F("ERR speed out of range")); return; }
            a.stepper.setMaxSpeed(sps);
            reply(a, F("OK"));
            break;
        }

        case 'E': {
            while (*arg == ' ') arg++;
            if (*arg != '0' && *arg != '1') { reply(a, F("ERR E needs 0 or 1")); return; }
            if (*arg == '0') {
                a.homing = false;               // disabling also aborts homing
                hardStop(a);
            }
            setDriverEnabled(a, *arg == '1');
            reply(a, F("OK"));
            break;
        }

        case 'H': {
            if (!a.driverEnabled) { reply(a, F("ERR driver disabled")); return; }
            while (*arg == ' ') arg++;
            float sps = (*arg == '\0') ? HOMING_SPEED_DEFAULT : atof(arg);
            if (sps < 1 || sps > MAX_SPEED_LIMIT) { reply(a, F("ERR speed out of range")); return; }
            startHoming(a, sps);
            break;
        }

        case 'W':
            reportSwitch(a);
            break;

        case '?':
            reportPosition(a);
            break;

        default:
            reply(a, F("ERR unknown command"));
    }
}

// ---------------------------------------------------------------------------
// Read serial characters without blocking; run a command at end of line
// ---------------------------------------------------------------------------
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
            lineLen = 0;                        // line too long: drop it
            Serial.println(F("ERR line too long"));
        }
    }
}

// ---------------------------------------------------------------------------
void setup() {
    Serial.begin(115200);
    for (Axis& a : axes) {
        pinMode(a.pinEnable, OUTPUT);
        pinMode(a.pinEndstop, INPUT_PULLUP);
        setDriverEnabled(a, true);
        a.stepper.setPinsInverted(a.invertDir, false, false);  // swap the motor's direction
        a.stepper.setMaxSpeed(DEFAULT_SPEED);
        a.stepper.setAcceleration(ACCEL);
        // Initial endstop state (fill the debounce counter straight away)
        a.endstopCount = (digitalRead(a.pinEndstop) == HIGH) ? ENDSTOP_DEBOUNCE_READS : 0;
        a.endstopHit   = (a.endstopCount >= ENDSTOP_DEBOUNCE_READS);
    }

    Serial.println(F("READY"));
    for (Axis& a : axes) reportSwitch(a);
}

void loop() {
    readSerial();
    for (Axis& a : axes) {
        updateEndstop(a);
        serviceAxis(a);
    }
}
