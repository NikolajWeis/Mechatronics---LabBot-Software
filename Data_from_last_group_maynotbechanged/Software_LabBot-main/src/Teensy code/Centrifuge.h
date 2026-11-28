// ============================================================================
// Centrifuge.h / Centrifuge.cpp  --  Button-bridge centrifuge controller
// ----------------------------------------------------------------------------
// The Teensy simulates the centrifuge's front-panel buttons by briefly pulling
// output pins LOW. All public methods are non-blocking; tick() advances the
// internal state machine and must be called from the main loop every iteration.
//
// RPM tracking is software-only: the Teensy counts how many speed-up/down
// presses it has issued since boot (starting from 0). If the centrifuge is
// operated manually between commands the tracked value will drift — power-
// cycle or use CENT ZERO to reset.
//
// Lid operations:
//   pulseLid()  — raw button pulse only (toggle lock/unlock on display)
//   openLid()   — pulse unlock button, then run motor until open limit switch
//   closeLid()  — run motor until closed limit switch
// Motor direction is set by LID_MOTOR_INVERT in config.h.
// ============================================================================
#pragma once
#include <Arduino.h>
#include "config.h"

class Centrifuge {
public:
    void begin();
    void tick();

    // Adjust centrifuge to target RPM by pressing the speed buttons.
    // Clamped to [CENT_RPM_MIN, CENT_RPM_MAX]. Async — isBusy() until done.
    void setRpm(int rpm);

    // Hold the short-spin button LOW for the given duration (milliseconds).
    // Async — isBusy() until done.
    void spinFor(uint32_t ms);

    // Release the short-spin button immediately (cancels spinFor).
    void stopSpin();

    // Pulse the lid button once to toggle lock/unlock on the display panel.
    // Async — isBusy() until done.
    void pulseLid();

    // Pulse the unlock button then drive the lid motor to the open limit switch.
    // Async — isBusy() until done.
    void openLid();

    // Drive the lid motor to the closed limit switch.
    // Async — isBusy() until done.
    void closeLid();

    // Reset the software RPM counter without touching any buttons.
    void zeroRpm() { tracked_rpm_ = 0; }

    bool isBusy()       const { return state_ != State::IDLE; }
    int  trackedRpm()   const { return tracked_rpm_; }
    // Returns true (and clears the flag) if the lid motor stopped due to timeout
    // rather than a limit switch. main.cpp uses this to emit "error:" instead of "done cent".
    bool motorTimedOut();

private:
    enum class State : uint8_t {
        IDLE,
        ADJUST_PRESS,    // speed button held LOW
        ADJUST_RELEASE,  // speed button HIGH, inter-press gap
        SPINNING,        // short-spin held LOW for timed spin
        LID_PRESS,       // lid button held LOW
        LID_RELEASE,     // lid button HIGH, settling gap
        LID_OPENING,     // motor running toward open limit switch
        LID_CLOSING,     // motor running toward closed limit switch
    };

    State    state_            = State::IDLE;
    int      tracked_rpm_      = 0;
    int      steps_left_       = 0;    // button presses remaining
    bool     press_up_         = false;
    bool     lid_open_after_   = false; // if true, LID_RELEASE transitions to LID_OPENING
    bool     timed_out_        = false; // set when motor stops due to timeout, not limit switch

    uint32_t press_end_ms_     = 0;
    uint32_t release_end_ms_   = 0;
    uint32_t spin_end_ms_      = 0;
    uint32_t motor_timeout_ms_ = 0;

    void startPress();
    void motorOpen();
    void motorClose();
    void motorStop();
};

extern Centrifuge centrifuge;
