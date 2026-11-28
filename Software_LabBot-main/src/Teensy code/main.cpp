// ============================================================================
// firmware.ino  --  XYZ gantry motion controller for Teensy 4.1
// ----------------------------------------------------------------------------
// Top-level sketch. Keep this file small: hardware setup lives in the
// modules, not here. The main loop is a cooperative scheduler that pumps
// each module's tick() as fast as possible.
//
// IMPORTANT:
//   - AccelStepper's run() must be called very frequently while a move is in
//     progress; at ~8000 steps/sec on XY, the loop needs to tick at
//     >8000 Hz. The Teensy 4.1 at 600 MHz easily exceeds that as long as we
//     don't call any blocking functions here. Keep tick()s non-blocking!
//   - Homing IS blocking by design (it's a synchronous safety operation).
//     During homing the servo and protocol ticks are paused; that's fine
//     because the host issues HOME and waits.
//
// Library dependencies (install via Teensyduino Library Manager):
//   - AccelStepper   (mike-mcauley/AccelStepper)   v1.64+
//   - PWMServo       (built in with Teensyduino)
// ============================================================================
#include <Arduino.h>
#include <PWMServo.h>
#include "config.h"
#include "Motion.h"
#include "Gripper.h"
#include "Centrifuge.h"
#include "Protocol.h"

PWMServo tubeServo;

void setup() {
    protocol.begin();
    motion.begin();
    gripper.begin();
    centrifuge.begin();
    tubeServo.attach(PIN_SERVO_TUBE);

    // Small greeting so the host can detect a reboot.
    Serial.println("ready gantry_fw v1");
}

void loop() {
    protocol.tick();    // read serial, dispatch commands
    motion.tick();      // advance active motion (non-blocking)
    gripper.tick();     // slew-limited servo update
    centrifuge.tick();  // centrifuge button state machine

    // Emit "done" events when a motion completes so the host can wait.
    // A tiny static flag pattern avoids spamming.
    static bool was_busy = false;
    bool busy_now = !motion.isIdle();
    if (was_busy && !busy_now) {
        Serial.println("done move");
    }
    was_busy = busy_now;

    static bool last_safety = HIGH;
    bool safety_now = digitalReadFast(32);
    if (safety_now != last_safety) {
        Serial.print("es_safety=");
        Serial.println(safety_now == LOW ? 1 : 0);
        last_safety = safety_now;
    }

    static bool cent_was_busy = false;
    bool cent_busy_now = centrifuge.isBusy();
    if (cent_was_busy && !cent_busy_now) {
        if (centrifuge.motorTimedOut()) {
            Serial.println("error: lid motor timeout");
        } else {
            Serial.println("done cent");
        }
    }
    cent_was_busy = cent_busy_now;
}
