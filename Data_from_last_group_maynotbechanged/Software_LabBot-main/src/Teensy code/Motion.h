// ============================================================================
// Motion.h  --  Coordinated multi-axis motion using AccelStepper
// ----------------------------------------------------------------------------
// Axes: X1, X2 (slaved during normal moves, independent during homing),
//       Y, Z1, Z2, PIP.
//
// Normal moves:        use MultiStepper for linear-interpolated coordinated moves
// Independent Z moves: use the per-axis AccelStepper directly
// Homing:              blocking, per-axis, with two-stage approach + backoff
// ============================================================================
#pragma once
#include <AccelStepper.h>
#include "config.h"

enum class Axis : uint8_t { X, Y, Z1, Z2, PIP };

struct Position {
    float x, y, z1, z2, pip;
};

class Motion {
public:
    void begin();

    // --- Coordinated moves (XYZ only -- pipette moves independently) -------
    // Absolute target in mm. feed_sps == 0 means use default.
    // Returns true if accepted (soft limits OK), false if rejected.
    bool moveXYZAsync(float x_mm, float y_mm, float z1_mm, float z2_mm,
                      float feed_sps_xy = 0, float feed_sps_z = 0);

    // --- Independent single-axis moves -------------------------------------
    bool moveZ1Async(float z1_mm, float feed_sps = 0);
    bool moveZ2Async(float z2_mm, float feed_sps = 0);
    bool movePipetteAsync(float pip_mm, float feed_sps = 0);

    // --- Non-blocking tick: call in main loop ------------------------------
    void tick();
    bool isIdle() const;

    // --- Homing (blocking). Homes listed axes in safe order. ---------------
    // 'axes' is a bitmask; bits match Axis enum values (1<<X, 1<<Y, ...).
    // X homing auto-squares using PIN_ENDSTOP_X1 and PIN_ENDSTOP_X2
    // independently.
    bool home(uint8_t axis_mask);

    // --- State -------------------------------------------------------------
    Position currentPosition();  // in mm
    void stopAll();                    // emergency halt, decelerate quickly
    void enableDrivers(bool on);
    bool driversEnabled() const { return drivers_enabled_; }

private:
    // Steppers -- X uses two independent AccelSteppers so we can home each
    // to its own endstop; during normal moves they're commanded together
    // via MultiStepper.
    AccelStepper x1_{AccelStepper::DRIVER, PIN_X1_STEP, PIN_X1_DIR};
    AccelStepper x2_{AccelStepper::DRIVER, PIN_X2_STEP, PIN_X2_DIR};
    AccelStepper y_ {AccelStepper::DRIVER, PIN_Y_STEP,  PIN_Y_DIR};
    AccelStepper z1_{AccelStepper::DRIVER, PIN_Z1_STEP, PIN_Z1_DIR};
    AccelStepper z2_{AccelStepper::DRIVER, PIN_Z2_STEP, PIN_Z2_DIR};
    AccelStepper pip_{AccelStepper::DRIVER, PIN_PIP_STEP, PIN_PIP_DIR};

    bool drivers_enabled_ = false;
    bool group_active_ = false;
    bool z1_indep_active_ = false;
    bool z2_indep_active_ = false;
    bool pip_active_ = false;

    // Helpers
    bool homeAxisSingle(AccelStepper& s, uint8_t endstop_pin, bool dir_to_endstop,
                        float steps_per_mm);
    bool homeXSquared();  // dual-endstop homing with auto-square

    void applyLimits(float& x, float& y, float& z1, float& z2);
    static bool inRange(float v, float lo, float hi) { return v >= lo && v <= hi; }
};

extern Motion motion;
