// ============================================================================
// Gripper.h / Gripper.cpp  --  Two-servo gripper with slew-rate limiting
// ----------------------------------------------------------------------------
// Uses PWMServo (bundled with Teensyduino). PWMServo uses hardware PWM so it
// is not disturbed by stepper step-pulse generation, unlike the stock Servo
// library which can jitter under heavy ISR load.
// ============================================================================
#pragma once
#include <PWMServo.h>
#include "config.h"

class Gripper {
public:
    void begin();

    // Servo A: jaw control (180-degree servo, slew-rate limited).
    void setAngleA(float deg);

    // Servo B: direct angle command (use for manual override only;
    // prefer extendRod() / retractRod() for rod control).
    void setAngleB(float deg);

    // Rod control (Servo B = continuous rotation, rack-and-pinion).
    // extendRod: drives until PIN_ROD_ENDSTOP triggers (or timeout).
    // retractRod: drives for ROD_RETRACT_TIME_MS then stops.
    void extendRod();
    void retractRod();
    bool rodExtended() const;  // true if endstop is currently active

    // Call from main loop. Advances Servo A (and B if not in rod command)
    // toward their targets at SERVO_SLEW_DPS deg/sec.
    void tick();

    float currentA() const { return cur_a_; }
    float currentB() const { return cur_b_; }

private:
    PWMServo sa_, sb_;
    float cur_a_ = SERVO_A_DEFAULT_DEG, cur_b_ = SERVO_B_DEFAULT_DEG;
    float tgt_a_ = SERVO_A_DEFAULT_DEG, tgt_b_ = SERVO_B_DEFAULT_DEG;
    unsigned long last_tick_us_ = 0;

    static float advance(float cur, float tgt, float max_step_deg);
};

extern Gripper gripper;
