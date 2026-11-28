// ============================================================================
// Protocol.cpp
// ============================================================================
#include "Protocol.h"
#include "Motion.h"
#include "Gripper.h"
#include "Centrifuge.h"
#include <string.h>
#include <stdlib.h>

extern PWMServo tubeServo;

Protocol protocol;

void Protocol::begin() {
    Serial.begin(SERIAL_BAUD);
    // On Teensy 4.1, Serial is USB CDC and is ready essentially immediately;
    // no need to wait for !Serial which would block if the USB host is absent.
    pinMode(32, INPUT_PULLDOWN); // E-stop button (NC to VCC): HIGH = safe, LOW = pressed
}

void Protocol::ack()                                 { Serial.println("ok"); }
void Protocol::err(const __FlashStringHelper* r)     { Serial.print("error: "); Serial.println(r); }
void Protocol::err(const char* r)                    { Serial.print("error: "); Serial.println(r); }

// ---------------------------------------------------------------------------
// Tiny helper: find a parameter like "X123.4" or "F500" in a line and return
// its float value via out-param. Returns true if found.
// Case-insensitive match on the key.
// ---------------------------------------------------------------------------
static bool findParam(const char* line, const char* key, float& out) {
    size_t klen = strlen(key);
    const char* p = line;
    while (*p) {
        // match key case-insensitively
        if (strncasecmp(p, key, klen) == 0) {
            // ensure this is a word boundary on the left (start of line or space)
            if (p == line || *(p-1) == ' ' || *(p-1) == '\t') {
                char* endp;
                float v = strtof(p + klen, &endp);
                if (endp != p + klen) { out = v; return true; }
            }
        }
        ++p;
    }
    return false;
}

// ---------------------------------------------------------------------------
void Protocol::tick() {
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\r') continue;
        if (c == '\n') {
            buf_[len_] = 0;
            if (len_ > 0) handleLine(buf_);
            len_ = 0;
            continue;
        }
        if (len_ < CMD_BUFFER_SIZE - 1) {
            buf_[len_++] = c;
        } else {
            // Overflow: drop the line.
            len_ = 0;
            err(F("line too long"));
        }
    }
}

// ---------------------------------------------------------------------------
// upper-case the command token in place (first word)
static void upperFirstWord(char* s) {
    for (; *s && *s != ' ' && *s != '\t'; ++s) {
        if (*s >= 'a' && *s <= 'z') *s -= 32;
    }
}

void Protocol::handleLine(char* line) {
    // Strip leading spaces
    while (*line == ' ' || *line == '\t') ++line;
    if (!*line) return;

    // Identify command token (first word)
    upperFirstWord(line);

    // -------- STATUS / ? ---------------------------------------------------
    if (strncmp(line, "STATUS", 6) == 0 || line[0] == '?') {
        Position p = motion.currentPosition();
        Serial.print("status idle=");     Serial.print(motion.isIdle() ? 1 : 0);
        Serial.print(" x=");  Serial.print(p.x, 3);
        Serial.print(" y=");  Serial.print(p.y, 3);
        Serial.print(" z1="); Serial.print(p.z1, 3);
        Serial.print(" z2="); Serial.print(p.z2, 3);
        Serial.print(" pip=");Serial.print(p.pip, 3);
        Serial.print(" es_x1=");  Serial.print(digitalReadFast(PIN_ENDSTOP_X1)  == HIGH ? 1 : 0);
        Serial.print(" es_x2=");  Serial.print(digitalReadFast(PIN_ENDSTOP_X2)  == HIGH ? 1 : 0);
        Serial.print(" es_y=");   Serial.print(digitalReadFast(PIN_ENDSTOP_Y)   == HIGH ? 1 : 0);
        Serial.print(" es_z1=");  Serial.print(digitalReadFast(PIN_ENDSTOP_Z1)  == HIGH ? 1 : 0);
        Serial.print(" es_z2=");  Serial.print(digitalReadFast(PIN_ENDSTOP_Z2)  == HIGH ? 1 : 0);
        Serial.print(" es_pip="); Serial.print(digitalReadFast(PIN_ENDSTOP_PIP) == HIGH ? 1 : 0);
        Serial.print(" es_rod=");        Serial.print(digitalReadFast(PIN_ROD_ENDSTOP)  == HIGH ? 1 : 0);
        Serial.print(" es_lid_open=");   Serial.print(digitalReadFast(PIN_LID_SW_OPEN)   == HIGH ? 1 : 0);
        Serial.print(" es_lid_closed="); Serial.print(digitalReadFast(PIN_LID_SW_CLOSED) == HIGH ? 1 : 0);
        Serial.print(" es_safety=");     Serial.print(digitalReadFast(32) == LOW ? 1 : 0);
        Serial.println();
        return;
    }

    // -------- POS ----------------------------------------------------------
    if (strncmp(line, "POS", 3) == 0 && (line[3] == 0 || line[3] == ' ')) {
        Position p = motion.currentPosition();
        Serial.print("pos x="); Serial.print(p.x, 3);
        Serial.print(" y=");    Serial.print(p.y, 3);
        Serial.print(" z1=");   Serial.print(p.z1, 3);
        Serial.print(" z2=");   Serial.print(p.z2, 3);
        Serial.print(" pip=");  Serial.println(p.pip, 3);
        return;
    }

    // -------- STOP ---------------------------------------------------------
    if (strncmp(line, "STOP", 4) == 0) {
        motion.stopAll();
        ack();
        return;
    }

    // -------- EN <0|1> -----------------------------------------------------
    if (strncmp(line, "EN", 2) == 0 && (line[2] == ' ' || line[2] == '\t')) {
        char* p = line + 2;
        while (*p == ' ' || *p == '\t') ++p;
        if (*p == '0' || *p == '1') {
            motion.enableDrivers(*p == '1');
            ack();
        } else {
            err(F("EN expects 0 or 1"));
        }
        return;
    }

    // -------- HOME ---------------------------------------------------------
    if (strncmp(line, "HOME", 4) == 0) {
        if (!motion.driversEnabled()) { err(F("steppers not enabled")); return; }
        if (!motion.isIdle()) { err(F("busy")); return; }
        uint8_t mask = 0;
        // Accept "HOME" alone = home everything, or "HOME XYZ1Z2P" etc.
        const char* rest = line + 4;
        while (*rest == ' ' || *rest == '\t') ++rest;
        if (!*rest) {
            mask = (1 << (uint8_t)Axis::X) | (1 << (uint8_t)Axis::Y)
                 | (1 << (uint8_t)Axis::Z1)| (1 << (uint8_t)Axis::Z2)
                 | (1 << (uint8_t)Axis::PIP);
        } else {
            // Parse letter tokens. 'Z' without a trailing digit = both Zs.
            while (*rest) {
                char c = *rest++;
                if (c == ' ' || c == '\t') continue;
                if (c == 'X') mask |= (1 << (uint8_t)Axis::X);
                else if (c == 'Y') mask |= (1 << (uint8_t)Axis::Y);
                else if (c == 'P') mask |= (1 << (uint8_t)Axis::PIP);
                else if (c == 'Z') {
                    if (*rest == '1')      { mask |= (1 << (uint8_t)Axis::Z1); ++rest; }
                    else if (*rest == '2') { mask |= (1 << (uint8_t)Axis::Z2); ++rest; }
                    else                    { mask |= (1 << (uint8_t)Axis::Z1)
                                                    |  (1 << (uint8_t)Axis::Z2); }
                } else { err(F("HOME bad axis letter")); return; }
            }
        }
        Serial.println("start home");
        bool ok = motion.home(mask);
        if (ok) { Serial.println("done home"); ack(); }
        else    { err(F("home failed (timeout?)")); }
        return;
    }

    // -------- M (coordinated move) ----------------------------------------
    // Check for "M " or "M\0" first, but NOT "MZ1"/"MZ2".
    if (line[0] == 'M' && (line[1] == ' ' || line[1] == 0)) {
        if (!motion.driversEnabled()) { err(F("steppers not enabled")); return; }
        if (!motion.isIdle()) { err(F("busy")); return; }
        // All four position params are required -- makes intent explicit and
        // prevents "I forgot to set Z" bugs. Host can query POS first if it
        // wants to hold an axis steady.
        float x, y, z1, z2;
        if (!findParam(line, "X",  x) ||
            !findParam(line, "Y",  y) ||
            !findParam(line, "Z1", z1)||
            !findParam(line, "Z2", z2)) {
            err(F("M needs X, Y, Z1, Z2"));
            return;
        }
        float fxy = 0, fz = 0;
        findParam(line, "FXY", fxy);
        findParam(line, "FZ",  fz);
        if (!motion.moveXYZAsync(x, y, z1, z2, fxy, fz)) {
            err(F("M out of soft limits"));
            return;
        }
        Serial.println("start m");
        ack();
        // Zero-distance move: group_active_ was not set, so the main-loop
        // busy→idle edge detector never fires.  Emit done move now so the
        // host is not left waiting indefinitely.
        if (motion.isIdle()) Serial.println("done move");
        return;
    }

    // -------- MZ1 / MZ2 ---------------------------------------------------
    if (strncmp(line, "MZ1", 3) == 0) {
        if (!motion.driversEnabled()) { err(F("steppers not enabled")); return; }
        if (!motion.isIdle()) { err(F("busy")); return; }
        float z; if (!findParam(line, "MZ1", z)) { err(F("MZ1 needs value")); return; }
        float f = 0; findParam(line, "F", f);
        if (!motion.moveZ1Async(z, f)) { err(F("MZ1 out of range")); return; }
        Serial.println("start mz1");
        ack(); return;
    }
    if (strncmp(line, "MZ2", 3) == 0) {
        if (!motion.driversEnabled()) { err(F("steppers not enabled")); return; }
        if (!motion.isIdle()) { err(F("busy")); return; }
        float z; if (!findParam(line, "MZ2", z)) { err(F("MZ2 needs value")); return; }
        float f = 0; findParam(line, "F", f);
        if (!motion.moveZ2Async(z, f)) { err(F("MZ2 out of range")); return; }
        Serial.println("start mz2");
        ack(); return;
    }

    // -------- PIP ----------------------------------------------------------
    if (strncmp(line, "PIP", 3) == 0 && (line[3] == ' ' || line[3] == '\t' || line[3] == 0)) {
        if (!motion.driversEnabled()) { err(F("steppers not enabled")); return; }
        // Parse first number after "PIP"
        char* p = line + 3;
        while (*p == ' ' || *p == '\t') ++p;
        char* endp;
        float v = strtof(p, &endp);
        if (endp == p) { err(F("PIP needs value")); return; }
        float f = 0; findParam(line, "F", f);
        if (!motion.movePipetteAsync(v, f)) { err(F("PIP out of range")); return; }
        Serial.println("start pip");
        ack(); return;
    }

    // -------- GRIP ---------------------------------------------------------
    if (strncmp(line, "GRIP", 4) == 0) {
        float a, b;
        bool has_a = findParam(line, "A", a);
        bool has_b = findParam(line, "B", b);
        if (!has_a && !has_b) { err(F("GRIP needs A and/or B")); return; }
        if (has_a) gripper.setAngleA(a);
        if (has_b) gripper.setAngleB(b);
        ack();
        return;
    }

    // -------- ROD ----------------------------------------------------------
    // ROD EXT   drive Servo B until rod endstop triggers (or timeout)
    // ROD RET   drive Servo B for ROD_RETRACT_TIME_MS then stop
    if (strncmp(line, "ROD", 3) == 0 && (line[3] == ' ' || line[3] == '\t')) {
        const char* rest = line + 3;
        while (*rest == ' ' || *rest == '\t') ++rest;
        if (strncmp(rest, "EXT", 3) == 0) {
            gripper.extendRod();
            ack();
        } else if (strncmp(rest, "RET", 3) == 0) {
            gripper.retractRod();
            ack();
        } else {
            err(F("ROD expects EXT or RET"));
        }
        return;
    }

    // -------- CENT ---------------------------------------------------------
    // CENT STATUS      query state — replies "cent busy=<0|1> rpm=<n>" then ok (never errors)
    // CENT RPM<n>      adjust centrifuge to target RPM (async, emits "done cent")
    // CENT TIME<s>     hold short-spin for <s> seconds — non-blocking, emits ok immediately;
    //                  host polls CENT STATUS to detect completion
    // CENT OPEN        unlock button + motor to open limit switch (async, emits "done cent")
    // CENT CLOSE       motor to closed limit switch (async, emits "done cent")
    // CENT LID         raw button pulse only — toggle lock on display (async, emits "done cent")
    // CENT STOP        release short-spin immediately
    // CENT ZERO        reset software RPM counter to 0
    if (strncmp(line, "CENT", 4) == 0) {
        if (strstr(line + 4, "STATUS")) {
            Serial.print("cent busy="); Serial.print(centrifuge.isBusy() ? 1 : 0);
            Serial.print(" rpm=");      Serial.println(centrifuge.trackedRpm());
            ack();
            return;
        }
        if (centrifuge.isBusy()) { err(F("centrifuge busy")); return; }
        float val;
        if (findParam(line, "RPM", val)) {
            centrifuge.setRpm((int)val);
            ack();
        } else if (findParam(line, "TIME", val)) {
            centrifuge.spinFor((uint32_t)(val * 1000.0f));
            ack();
        } else if (strstr(line + 4, "OPEN")) {
            centrifuge.openLid();
            ack();
        } else if (strstr(line + 4, "CLOSE")) {
            centrifuge.closeLid();
            ack();
        } else if (strstr(line + 4, "LID")) {
            centrifuge.pulseLid();
            ack();
        } else if (strstr(line + 4, "STOP")) {
            centrifuge.stopSpin();
            ack();
        } else if (strstr(line + 4, "ZERO")) {
            centrifuge.zeroRpm();
            ack();
        } else {
            err(F("CENT needs RPM<n>, TIME<s>, OPEN, CLOSE, LID, STOP, ZERO, or STATUS"));
        }
        return;
    }

    // -------- TUBE -----------------------------------------------------------
    // TUBE <deg>   set tube-opener servo (pin 24) to the given angle (0–120°)
    if (strncmp(line, "TUBE", 4) == 0 && (line[4] == ' ' || line[4] == '\t' || line[4] == 0)) {
        char* p = line + 4;
        while (*p == ' ' || *p == '\t') ++p;
        char* endp;
        float deg = strtof(p, &endp);
        if (endp == p) { err(F("TUBE needs angle")); return; }
        deg = constrain(deg, SERVO_TUBE_MIN_DEG, SERVO_TUBE_MAX_DEG);
        tubeServo.write((int)lroundf(deg));
        ack();
        return;
    }

    err(F("unknown command"));
}
