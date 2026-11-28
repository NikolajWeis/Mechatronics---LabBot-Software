// ============================================================================
// Gripper.cpp
// ============================================================================
#include "Gripper.h"

Gripper gripper;

void Gripper::begin() {
    pinMode(PIN_ROD_ENDSTOP, INPUT);
    sa_.attach(PIN_SERVO_GRIP_A,750,2250);
    sb_.attach(PIN_SERVO_GRIP_B);
    sa_.write((int)cur_a_);
    sb_.write(SERVO_B_STOP_DEG);   // continuous servo: explicitly stop at startup
    cur_b_ = tgt_b_ = SERVO_B_STOP_DEG;
    last_tick_us_ = micros();
}

void Gripper::setAngleA(float deg) {
    cur_a_ = tgt_a_ = constrain(deg, SERVO_A_MIN_DEG, SERVO_A_MAX_DEG);
    sa_.write((int)lroundf(cur_a_));
}
void Gripper::setAngleB(float deg) {
    cur_b_ = tgt_b_ = constrain(deg, SERVO_B_MIN_DEG, SERVO_B_MAX_DEG);
    sb_.write((int)lroundf(cur_b_));
}

bool Gripper::rodExtended() const {
    return digitalReadFast(PIN_ROD_ENDSTOP) == HIGH;
}

void Gripper::extendRod() {
    sb_.write(SERVO_B_EXTEND_DEG);
    uint32_t t0 = millis();
    while (!rodExtended()) {
        if (millis() - t0 > ROD_EXTEND_TIMEOUT_MS) break;
    }
    sb_.write(SERVO_B_STOP_DEG);
    cur_b_ = tgt_b_ = SERVO_B_STOP_DEG;
}

void Gripper::retractRod() {
    sb_.write(SERVO_B_RETRACT_DEG);
    uint32_t t0 = millis();
    while (millis() - t0 < ROD_RETRACT_TIME_MS) { /* timed run */ }
    sb_.write(SERVO_B_STOP_DEG);
    cur_b_ = tgt_b_ = SERVO_B_STOP_DEG;
}

float Gripper::advance(float cur, float tgt, float max_step_deg) {
    float delta = tgt - cur;
    if (fabsf(delta) <= max_step_deg) return tgt;
    return cur + (delta > 0 ? max_step_deg : -max_step_deg);
}

void Gripper::tick() {
    // Slew-rate limiting temporarily disabled — angles written directly in setAngleA/B.
    // To re-enable: remove the direct writes from setAngleA/B and restore the block below.
    //
    // unsigned long now = micros();
    // float dt_s = (now - last_tick_us_) * 1e-6f;
    // last_tick_us_ = now;
    // if (dt_s > 0.05f) dt_s = 0.05f;
    // float max_step = SERVO_SLEW_DPS * dt_s;
    // float new_a = advance(cur_a_, tgt_a_, max_step);
    // float new_b = advance(cur_b_, tgt_b_, max_step);
    // if (new_a != cur_a_) { cur_a_ = new_a; sa_.write((int)lroundf(cur_a_)); }
    // if (new_b != cur_b_) { cur_b_ = new_b; sb_.write((int)lroundf(cur_b_)); }
}
