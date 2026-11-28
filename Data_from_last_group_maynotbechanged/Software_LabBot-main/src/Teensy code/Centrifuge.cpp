// ============================================================================
// Centrifuge.cpp
// ============================================================================
#include "Centrifuge.h"

Centrifuge centrifuge;

// ---------------------------------------------------------------------------
// Initialisation
// ---------------------------------------------------------------------------

void Centrifuge::begin() {
    // Button output pins (idle HIGH, pulled LOW to simulate a press)
    pinMode(PIN_CENT_SPEED_UP,   OUTPUT);
    pinMode(PIN_CENT_SPEED_DOWN, OUTPUT);
    pinMode(PIN_CENT_SHORT_SPIN, OUTPUT);
    pinMode(PIN_CENT_LID,        OUTPUT);
    digitalWriteFast(PIN_CENT_SPEED_UP,   HIGH);
    digitalWriteFast(PIN_CENT_SPEED_DOWN, HIGH);
    digitalWriteFast(PIN_CENT_SHORT_SPIN, HIGH);
    digitalWriteFast(PIN_CENT_LID,        HIGH);

    // Lid motor H-bridge (both LOW = motor off / coast)
    pinMode(PIN_LID_MOTOR_A, OUTPUT);
    pinMode(PIN_LID_MOTOR_B, OUTPUT);
    motorStop();

    // Limit switches (NC + external pullup → active HIGH; no internal pull-up needed)
    pinMode(PIN_LID_SW_OPEN,   INPUT);
    pinMode(PIN_LID_SW_CLOSED, INPUT);
}

// ---------------------------------------------------------------------------
// Private helpers
// ---------------------------------------------------------------------------

bool Centrifuge::motorTimedOut() {
    bool v = timed_out_;
    timed_out_ = false;
    return v;
}

void Centrifuge::startPress() {
    uint8_t pin = press_up_ ? PIN_CENT_SPEED_UP : PIN_CENT_SPEED_DOWN;
    digitalWriteFast(pin, LOW);
    press_end_ms_ = millis() + CENT_PRESS_DWELL_MS;
    state_ = State::ADJUST_PRESS;
}

void Centrifuge::motorOpen() {
    if (!LID_MOTOR_INVERT) {
        digitalWriteFast(PIN_LID_MOTOR_A, HIGH);
        digitalWriteFast(PIN_LID_MOTOR_B, LOW);
    } else {
        digitalWriteFast(PIN_LID_MOTOR_A, LOW);
        digitalWriteFast(PIN_LID_MOTOR_B, HIGH);
    }
}

void Centrifuge::motorClose() {
    if (!LID_MOTOR_INVERT) {
        digitalWriteFast(PIN_LID_MOTOR_A, LOW);
        digitalWriteFast(PIN_LID_MOTOR_B, HIGH);
    } else {
        digitalWriteFast(PIN_LID_MOTOR_A, HIGH);
        digitalWriteFast(PIN_LID_MOTOR_B, LOW);
    }
}

void Centrifuge::motorStop() {
    digitalWriteFast(PIN_LID_MOTOR_A, LOW);
    digitalWriteFast(PIN_LID_MOTOR_B, LOW);
}

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

void Centrifuge::setRpm(int rpm) {
    rpm = constrain(rpm, CENT_RPM_MIN, CENT_RPM_MAX);
    int delta = rpm - tracked_rpm_;
    if (delta == 0) { Serial.println("done cent"); return; }

    press_up_   = (delta > 0);
    steps_left_ = abs(delta) / CENT_RPM_INCREMENT;
    if (steps_left_ == 0) { Serial.println("done cent"); return; }  // delta smaller than one increment

    startPress();
}

void Centrifuge::spinFor(uint32_t ms) {
    spin_end_ms_ = millis() + ms;
    digitalWriteFast(PIN_CENT_SHORT_SPIN, LOW);
    state_ = State::SPINNING;
}

void Centrifuge::stopSpin() {
    digitalWriteFast(PIN_CENT_SHORT_SPIN, HIGH);
    if (state_ == State::SPINNING) state_ = State::IDLE;
}

void Centrifuge::pulseLid() {
    lid_open_after_ = false;
    digitalWriteFast(PIN_CENT_LID, LOW);
    press_end_ms_ = millis() + CENT_LID_PULSE_MS;
    state_ = State::LID_PRESS;
}

void Centrifuge::openLid() {
    // If already open, nothing to do
    if (digitalReadFast(PIN_LID_SW_OPEN) == HIGH){
        Serial.println("done cent");
        return;
    }
    


    // Unlock the display button first, then the state machine will start the motor
    lid_open_after_ = true;
    digitalWriteFast(PIN_CENT_LID, LOW);
    press_end_ms_ = millis() + CENT_LID_PULSE_MS;
    state_ = State::LID_PRESS;
}

void Centrifuge::closeLid() {
    // If already closed, nothing to do
    if (digitalReadFast(PIN_LID_SW_CLOSED) == HIGH){
        Serial.println("done cent");
        return;
    }
    
    motorClose();
    motor_timeout_ms_ = millis() + CENT_LID_MOTOR_TIMEOUT_MS;
    state_ = State::LID_CLOSING;
}

// ---------------------------------------------------------------------------
// State machine
// ---------------------------------------------------------------------------

void Centrifuge::tick() {
    uint32_t now = millis();

    switch (state_) {
        case State::IDLE:
            break;

        case State::ADJUST_PRESS:
            if (now >= press_end_ms_) {
                uint8_t pin = press_up_ ? PIN_CENT_SPEED_UP : PIN_CENT_SPEED_DOWN;
                digitalWriteFast(pin, HIGH);
                tracked_rpm_ += press_up_ ? CENT_RPM_INCREMENT : -CENT_RPM_INCREMENT;
                --steps_left_;
                release_end_ms_ = now + CENT_PRESS_RELEASE_MS;
                state_ = State::ADJUST_RELEASE;
            }
            break;

        case State::ADJUST_RELEASE:
            if (now >= release_end_ms_) {
                if (steps_left_ > 0) {
                    startPress();
                } else {
                    state_ = State::IDLE;
                }
            }
            break;

        case State::SPINNING:
            if (now >= spin_end_ms_) {
                digitalWriteFast(PIN_CENT_SHORT_SPIN, HIGH);
                state_ = State::IDLE;
            }
            break;

        case State::LID_PRESS:
            if (now >= press_end_ms_) {
                digitalWriteFast(PIN_CENT_LID, HIGH);
                release_end_ms_ = now + CENT_PRESS_RELEASE_MS;
                state_ = State::LID_RELEASE;
            }
            break;

        case State::LID_RELEASE:
            if (now >= release_end_ms_) {
                if (lid_open_after_) {
                    motorOpen();
                    motor_timeout_ms_ = now + CENT_LID_MOTOR_TIMEOUT_MS;
                    state_ = State::LID_OPENING;
                } else {
                    state_ = State::IDLE;
                }
            }
            break;

        case State::LID_OPENING:
            if (digitalReadFast(PIN_LID_SW_OPEN) == HIGH) {
                motorStop();
                state_ = State::IDLE;
            } else if (now >= motor_timeout_ms_) {
                motorStop();
                timed_out_ = true;
                state_ = State::IDLE;
            }
            break;

        case State::LID_CLOSING:
            if (digitalReadFast(PIN_LID_SW_CLOSED) == HIGH) {
                motorStop();
                state_ = State::IDLE;
            } else if (now >= motor_timeout_ms_) {
                motorStop();
                timed_out_ = true;
                state_ = State::IDLE;
            }
            break;
    }
}
