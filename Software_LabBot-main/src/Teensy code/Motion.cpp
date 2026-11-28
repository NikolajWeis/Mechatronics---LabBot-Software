// ============================================================================
// Motion.cpp  --  Implementation of the coordinated motion module
// ============================================================================
#include "Motion.h"

Motion motion;  // the one true instance

// ---------------------------------------------------------------------------
void Motion::begin() {
    pinMode(PIN_EN_ALL, OUTPUT);
    enableDrivers(false);  // start disabled; host must enable explicitly

    // Endstops
    pinMode(PIN_ENDSTOP_X1,  INPUT_PULLUP);
    pinMode(PIN_ENDSTOP_X2,  INPUT_PULLUP);
    pinMode(PIN_ENDSTOP_Y,   INPUT_PULLUP);
    pinMode(PIN_ENDSTOP_Z1,  INPUT_PULLUP);
    pinMode(PIN_ENDSTOP_Z2,  INPUT_PULLUP);
    pinMode(PIN_ENDSTOP_PIP, INPUT_PULLUP);

    // Speed / accel
    x1_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_XY);
    x1_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_XY);
    x1_.setPinsInverted(INVERT_DIR_X1, false, false);
    x2_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_XY);
    x2_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_XY);
    x2_.setPinsInverted(INVERT_DIR_X2, false, false);
    y_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_XY);
    y_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_XY);
    y_.setPinsInverted(INVERT_DIR_Y, false, false);
    z1_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_Z);
    z1_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_Z);
    z1_.setPinsInverted(INVERT_DIR_Z1, false, false);
    z2_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_Z);
    z2_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_Z);
    z2_.setPinsInverted(INVERT_DIR_Z2, false, false);
    pip_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_PIP);
    pip_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_PIP);
    pip_.setPinsInverted(INVERT_DIR_PIP, false, false);

}

// ---------------------------------------------------------------------------
void Motion::enableDrivers(bool on) {
    // TMC2209 EN is active low
    digitalWriteFast(PIN_EN_ALL, on ? LOW : HIGH);
    drivers_enabled_ = on;
}

// ---------------------------------------------------------------------------
Position Motion::currentPosition() {
    return {
        x1_.currentPosition() / STEPS_PER_MM_X,   // use X1 as canonical X
        y_.currentPosition()  / STEPS_PER_MM_Y,
        z1_.currentPosition() / STEPS_PER_MM_Z1,
        z2_.currentPosition() / STEPS_PER_MM_Z2,
        pip_.currentPosition()/ STEPS_PER_MM_PIP
    };
}

// ---------------------------------------------------------------------------
void Motion::applyLimits(float& x, float& y, float& z1, float& z2) {
    x  = constrain(x,  X_MIN_MM,  X_MAX_MM);
    y  = constrain(y,  Y_MIN_MM,  Y_MAX_MM);
    z1 = constrain(z1, Z1_MIN_MM, Z1_MAX_MM);
    z2 = constrain(z2, Z2_MIN_MM, Z2_MAX_MM);
}

// ---------------------------------------------------------------------------
bool Motion::moveXYZAsync(float x_mm, float y_mm, float z1_mm, float z2_mm,
                          float feed_sps_xy, float feed_sps_z) {
    // Reject moves outside soft limits outright rather than clamping silently.
    if (!inRange(x_mm,  X_MIN_MM,  X_MAX_MM))  return false;
    if (!inRange(y_mm,  Y_MIN_MM,  Y_MAX_MM))  return false;
    if (!inRange(z1_mm, Z1_MIN_MM, Z1_MAX_MM)) return false;
    if (!inRange(z2_mm, Z2_MIN_MM, Z2_MAX_MM)) return false;

    long tx  = (long)lroundf(x_mm  * STEPS_PER_MM_X);
    long ty  = (long)lroundf(y_mm  * STEPS_PER_MM_Y);
    long tz1 = (long)lroundf(z1_mm * STEPS_PER_MM_Z1);
    long tz2 = (long)lroundf(z2_mm * STEPS_PER_MM_Z2);

    long dx  = abs(tx  - x1_.currentPosition());
    long dy  = abs(ty  - y_.currentPosition());
    long dz1 = abs(tz1 - z1_.currentPosition());
    long dz2 = abs(tz2 - z2_.currentPosition());

    float spd_xy = (feed_sps_xy > 0) ? feed_sps_xy : DEFAULT_SPEED_STEPS_PER_SEC_XY;
    float spd_z  = (feed_sps_z  > 0) ? feed_sps_z  : DEFAULT_SPEED_STEPS_PER_SEC_Z;
    float acc_xy = DEFAULT_ACCEL_STEPS_PER_SEC2_XY;
    float acc_z  = DEFAULT_ACCEL_STEPS_PER_SEC2_Z;

    // Compute the true trapezoidal move time for each axis at its native speed.
    // For dist >= speed^2/accel (trapezoid): T = dist/speed + speed/accel
    // For dist <  speed^2/accel (triangle):  T = 2*sqrt(dist/accel)
    // The ramp contribution (speed/accel) is constant when both speed and accel
    // are scaled by the same r, so the approximation T≈dist/speed causes the
    // residual timing error seen with cross-axis (XY vs Z) moves.
    auto naturalTime = [](long dist, float speed, float accel) -> float {
        if (dist == 0) return 0.0f;
        float accel_dist = speed * speed / accel;   // steps to reach full speed (one ramp)
        if ((float)dist >= accel_dist)
            return (float)dist / speed + speed / accel;   // trapezoid
        else
            return 2.0f * sqrtf((float)dist / accel);     // triangle (short move)
    };

    float T = max(max(naturalTime(dx,  spd_xy, acc_xy),
                      naturalTime(dy,  spd_xy, acc_xy)),
                  max(naturalTime(dz1, spd_z,  acc_z),
                      naturalTime(dz2, spd_z,  acc_z)));

    // For a scaled axis (speed'=speed*r, accel'=accel*r), the ramp phase
    // duration speed'/accel' = speed/accel is unchanged by r.  Solving
    // dist/(speed*r) + speed/accel = T  →  r = (dist/speed)/(T - speed/accel).
    // For very short T (triangle regime) use r = 4*dist/(accel*T^2).
    auto configure = [&](AccelStepper& s, long dist, long target,
                         float speed, float accel) {
        if (dist > 0 && T > 0.0f) {
            float ramp_t = speed / accel;
            float ratio;
            if (T > ramp_t)
                ratio = ((float)dist / speed) / (T - ramp_t);   // trapezoid
            else
                ratio = 4.0f * (float)dist / (accel * T * T);   // triangle
            s.setMaxSpeed(speed * ratio);
            s.setAcceleration(accel * ratio);
        }
        s.moveTo(target);
    };

    configure(x1_, dx,  tx,  spd_xy, acc_xy);
    configure(x2_, dx,  tx,  spd_xy, acc_xy);  // X2 always slaved to X1
    configure(y_,  dy,  ty,  spd_xy, acc_xy);
    configure(z1_, dz1, tz1, spd_z,  acc_z);
    configure(z2_, dz2, tz2, spd_z,  acc_z);

    // Only activate the group when there is actually something to move.
    // If T == 0 all targets already equal current positions; leaving
    // group_active_ false lets the main loop's busy→idle edge-detector
    // work correctly (it would never see the transition otherwise, causing
    // the host to wait forever for "done move").
    if (T > 0.0f) group_active_ = true;
    return true;
}

// ---------------------------------------------------------------------------
bool Motion::moveZ1Async(float z1_mm, float feed_sps) {
    if (!inRange(z1_mm, Z1_MIN_MM, Z1_MAX_MM)) return false;
    z1_.setMaxSpeed(feed_sps > 0 ? feed_sps : DEFAULT_SPEED_STEPS_PER_SEC_Z);
    z1_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_Z);
    z1_.moveTo((long)lroundf(z1_mm * STEPS_PER_MM_Z1));
    z1_indep_active_ = true;
    return true;
}

bool Motion::moveZ2Async(float z2_mm, float feed_sps) {
    if (!inRange(z2_mm, Z2_MIN_MM, Z2_MAX_MM)) return false;
    z2_.setMaxSpeed(feed_sps > 0 ? feed_sps : DEFAULT_SPEED_STEPS_PER_SEC_Z);
    z2_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_Z);
    z2_.moveTo((long)lroundf(z2_mm * STEPS_PER_MM_Z2));
    z2_indep_active_ = true;
    return true;
}

bool Motion::movePipetteAsync(float pip_mm, float feed_sps) {
    if (!inRange(pip_mm, PIP_MIN_MM, PIP_MAX_MM)) return false;
    pip_.setMaxSpeed(feed_sps > 0 ? feed_sps : DEFAULT_SPEED_STEPS_PER_SEC_PIP);
    pip_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_PIP);
    pip_.moveTo((long)lroundf(pip_mm * STEPS_PER_MM_PIP));
    pip_active_ = true;
    return true;
}

// ---------------------------------------------------------------------------
void Motion::tick() {
    if (group_active_) {
        // Bitwise OR: all axes run every tick (no short-circuit), so each
        // gets a step opportunity even when some are already at their target.
        bool any = x1_.run() | x2_.run() | y_.run() | z1_.run() | z2_.run();
        if (!any) {
            group_active_ = false;
            // Restore defaults so independent moves that follow get full speed/accel.
            x1_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_XY);
            x1_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_XY);
            x2_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_XY);
            x2_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_XY);
            y_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_XY);
            y_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_XY);
            z1_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_Z);
            z1_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_Z);
            z2_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_Z);
            z2_.setAcceleration(DEFAULT_ACCEL_STEPS_PER_SEC2_Z);
        }
    }
    // Independent axes always had their own accel profile; unchanged.
    if (z1_indep_active_) { if (!z1_.run()) z1_indep_active_ = false; }
    if (z2_indep_active_) { if (!z2_.run()) z2_indep_active_ = false; }
    if (pip_active_)      { if (!pip_.run()) pip_active_ = false; }
}

bool Motion::isIdle() const {
    return !(group_active_ || z1_indep_active_ || z2_indep_active_ || pip_active_);
}

// ---------------------------------------------------------------------------
void Motion::stopAll() {
    // Cancel pending moves by setting the target to the current position and
    // then calling stop() to allow AccelStepper's deceleration ramp.
    x1_.stop(); x2_.stop(); y_.stop();
    z1_.stop(); z2_.stop(); pip_.stop();
    group_active_ = z1_indep_active_ = z2_indep_active_ = pip_active_ = false;
    // Caller decides whether to also disable drivers.
}

// ---------------------------------------------------------------------------
// Homing: classic two-pass. Move fast toward endstop, back off, move slow.
// Endstops are NC with external pullup (active HIGH); digitalRead == HIGH means triggered.
// ---------------------------------------------------------------------------
bool Motion::homeAxisSingle(AccelStepper& s, uint8_t endstop_pin,
                            bool dir_to_endstop, float steps_per_mm) {
    // Fast approach
    s.setMaxSpeed(HOMING_SPEED_FAST_STEPS_PER_SEC);
    s.setSpeed(dir_to_endstop ? -HOMING_SPEED_FAST_STEPS_PER_SEC
                              :  HOMING_SPEED_FAST_STEPS_PER_SEC);
    // Use runSpeed() and poll the endstop manually so we can stop the instant
    // it triggers rather than overshooting to a precomputed target.
    unsigned long deadline = millis() + 30000;  // 30 s hard timeout
    while (digitalReadFast(endstop_pin) == LOW) {
        s.runSpeed();
        if ((long)(millis() - deadline) > 0) return false;
    }
    s.setCurrentPosition(s.currentPosition());  // freeze

    // Back off
    long backoff_steps = (long)lroundf(HOMING_BACKOFF_MM * steps_per_mm);
    s.move(dir_to_endstop ? backoff_steps : -backoff_steps);
    s.setMaxSpeed(HOMING_SPEED_FAST_STEPS_PER_SEC);
    while (s.distanceToGo() != 0) s.run();

    // Slow approach
    s.setMaxSpeed(HOMING_SPEED_SLOW_STEPS_PER_SEC);
    s.setSpeed(dir_to_endstop ? -HOMING_SPEED_SLOW_STEPS_PER_SEC
                              :  HOMING_SPEED_SLOW_STEPS_PER_SEC);
    deadline = millis() + 10000;
    while (digitalReadFast(endstop_pin) == LOW) {
        s.runSpeed();
        if ((long)(millis() - deadline) > 0) return false;
    }
    s.setCurrentPosition(0);   // this axis is now zeroed
    return true;
}

// ---------------------------------------------------------------------------
// X auto-square: both motors drive toward their endstops; each stops
// independently when its endstop fires, correcting any gantry skew.
// ---------------------------------------------------------------------------
bool Motion::homeXSquared() {
    // Assume "toward endstop" is negative direction. Flip INVERT_DIR_X{1,2}
    // in config.h if that's wrong for your wiring.
    x1_.setMaxSpeed(HOMING_SPEED_FAST_STEPS_PER_SEC);
    x2_.setMaxSpeed(HOMING_SPEED_FAST_STEPS_PER_SEC);
    x1_.setSpeed(-HOMING_SPEED_FAST_STEPS_PER_SEC);
    x2_.setSpeed(-HOMING_SPEED_FAST_STEPS_PER_SEC);

    bool x1_done = false, x2_done = false;
    unsigned long deadline = millis() + 30000;
    while (!(x1_done && x2_done)) {
        if (!x1_done) {
            if (digitalReadFast(PIN_ENDSTOP_X1) == HIGH) x1_done = true;
            else x1_.runSpeed();
        }
        if (!x2_done) {
            if (digitalReadFast(PIN_ENDSTOP_X2) == HIGH) x2_done = true;
            else x2_.runSpeed();
        }
        if ((long)(millis() - deadline) > 0) return false;
    }

    // Back off both
    long backoff = (long)lroundf(HOMING_BACKOFF_MM * STEPS_PER_MM_X);
    x1_.move(backoff); x2_.move(backoff);
    while (x1_.distanceToGo() != 0 || x2_.distanceToGo() != 0) {
        x1_.run(); x2_.run();
    }

    // Slow re-approach, again independently
    x1_.setMaxSpeed(HOMING_SPEED_SLOW_STEPS_PER_SEC);
    x2_.setMaxSpeed(HOMING_SPEED_SLOW_STEPS_PER_SEC);
    x1_.setSpeed(-HOMING_SPEED_SLOW_STEPS_PER_SEC);
    x2_.setSpeed(-HOMING_SPEED_SLOW_STEPS_PER_SEC);
    x1_done = x2_done = false;
    deadline = millis() + 10000;
    while (!(x1_done && x2_done)) {
        if (!x1_done) {
            if (digitalReadFast(PIN_ENDSTOP_X1) == HIGH) x1_done = true;
            else x1_.runSpeed();
        }
        if (!x2_done) {
            if (digitalReadFast(PIN_ENDSTOP_X2) == HIGH) x2_done = true;
            else x2_.runSpeed();
        }
        if ((long)(millis() - deadline) > 0) return false;
    }

    // Both endstops hit -> gantry squared.
    x1_.setCurrentPosition(0);
    x2_.setCurrentPosition(0);

    // Restore normal speeds
    x1_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_XY);
    x2_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_XY);
    return true;
}

// ---------------------------------------------------------------------------
bool Motion::home(uint8_t axis_mask) {
    // Safe order: Z axes first (lift tools out of the way), then X, then Y.
    // Pipette last since it's the least safety-critical.
    if (axis_mask & (1 << (uint8_t)Axis::Z1)) {
        if (!homeAxisSingle(z1_, PIN_ENDSTOP_Z1, true, STEPS_PER_MM_Z1)) return false;
        z1_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_Z);
    }
    if (axis_mask & (1 << (uint8_t)Axis::Z2)) {
        if (!homeAxisSingle(z2_, PIN_ENDSTOP_Z2, true, STEPS_PER_MM_Z2)) return false;
        z2_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_Z);
    }
    if (axis_mask & (1 << (uint8_t)Axis::X)) {
        if (!homeXSquared()) return false;
    }
    if (axis_mask & (1 << (uint8_t)Axis::Y)) {
        if (!homeAxisSingle(y_, PIN_ENDSTOP_Y, true, STEPS_PER_MM_Y)) return false;
        y_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_XY);
    }
    if (axis_mask & (1 << (uint8_t)Axis::PIP)) {
        if (!homeAxisSingle(pip_, PIN_ENDSTOP_PIP, true, STEPS_PER_MM_PIP)) return false;
        pip_.setMaxSpeed(DEFAULT_SPEED_STEPS_PER_SEC_PIP);
    }
    return true;
}
