// ============================================================================
// config.h  --  Hardware configuration for the XYZ gantry controller
// ----------------------------------------------------------------------------
// All pin assignments, mechanical parameters, and tunable limits live here.
// Edit this file to match your wiring; no other source file should contain
// magic numbers.
// ============================================================================
#pragma once
#include <Arduino.h>

// ---------------------------------------------------------------------------
// Stepper step/dir pins (TMC2209 in step/dir mode, not UART)
// ---------------------------------------------------------------------------
// NOTE: ENABLE is shared across all drivers to simplify the e-stop path.
// ---------------------------------------------------------------------------
constexpr uint8_t PIN_EN_ALL        = 13;   // LOW = drivers enabled

// X axis: two independent steppers for auto-squaring on homing
constexpr uint8_t PIN_X1_STEP       = 23;
constexpr uint8_t PIN_X1_DIR        = 21;
constexpr uint8_t PIN_X2_STEP       = 22;
constexpr uint8_t PIN_X2_DIR        = 20;

// Y axis: single stepper
constexpr uint8_t PIN_Y_STEP        = 19;
constexpr uint8_t PIN_Y_DIR         = 41;

// Z1 axis: single stepper (carries the pipette)
constexpr uint8_t PIN_Z1_STEP       = 18;
constexpr uint8_t PIN_Z1_DIR        = 40;

// Z2 axis: single stepper (carries the gripper)
constexpr uint8_t PIN_Z2_STEP       = 15;
constexpr uint8_t PIN_Z2_DIR        = 39;

// Pipette plunger stepper (mounted on Z1 carriage)
constexpr uint8_t PIN_PIP_STEP      = 14;
constexpr uint8_t PIN_PIP_DIR       = 38;

// ---------------------------------------------------------------------------
// Endstop pins (active HIGH: NC switch + external pullup, reads HIGH when triggered)
// ---------------------------------------------------------------------------
// X uses two endstops to support auto-squaring.
constexpr uint8_t PIN_ENDSTOP_X1    = 0;
constexpr uint8_t PIN_ENDSTOP_X2    = 1;
constexpr uint8_t PIN_ENDSTOP_Y     = 2;
constexpr uint8_t PIN_ENDSTOP_Z1    = 3;
constexpr uint8_t PIN_ENDSTOP_Z2    = 4;
constexpr uint8_t PIN_ENDSTOP_PIP   = 5;  // pipette home

// ---------------------------------------------------------------------------
// Centrifuge button output pins (Teensy pulls LOW to simulate a button press)
// ---------------------------------------------------------------------------
constexpr uint8_t PIN_CENT_SPEED_UP   = 10;
constexpr uint8_t PIN_CENT_SPEED_DOWN = 11;
constexpr uint8_t PIN_CENT_SHORT_SPIN = 9;
constexpr uint8_t PIN_CENT_LID        = 12;

// Lid motor H-bridge and limit switches
constexpr uint8_t PIN_LID_MOTOR_A       = 26;   // H-bridge input A
constexpr uint8_t PIN_LID_MOTOR_B       = 27;   // H-bridge input B
constexpr uint8_t PIN_LID_SW_OPEN       =  6;   // limit switch: lid fully open   (NC + external pullup → active HIGH)
constexpr uint8_t PIN_LID_SW_CLOSED     =  7;   // limit switch: lid fully closed (NC + external pullup → active HIGH)
// Flip to true if the motor drives the wrong way (open ↔ closed reversed)
constexpr bool    LID_MOTOR_INVERT      = false;
constexpr uint32_t CENT_LID_MOTOR_TIMEOUT_MS = 5000;  // safety cut-off if limit switch never triggers

// Centrifuge tuning
constexpr int      CENT_RPM_INCREMENT    = 100;   // RPM per speed-button press
constexpr int      CENT_RPM_MIN          =   0;
constexpr int      CENT_RPM_MAX          = 3000;  // TODO: set to actual centrifuge max RPM
constexpr uint32_t CENT_PRESS_DWELL_MS   = 100;   // how long to hold a button LOW (ms)
constexpr uint32_t CENT_PRESS_RELEASE_MS = 100;   // gap between consecutive presses (ms)
constexpr uint32_t CENT_LID_PULSE_MS     = 150;   // lid button pulse duration (ms)

// ---------------------------------------------------------------------------
// Gripper servos (mounted on Z2 carriage)
// ---------------------------------------------------------------------------
constexpr uint8_t PIN_SERVO_GRIP_A  = 28;
constexpr uint8_t PIN_SERVO_GRIP_B  = 29;

// Servo A: 180-degree jaw servo
constexpr float SERVO_A_MIN_DEG     =   0.0f;
constexpr float SERVO_A_MAX_DEG     = 90.0f;
constexpr float SERVO_A_DEFAULT_DEG =  64.0f;

// Servo B: continuous rotation servo — drives rack-and-pinion rod
// For PWMServo: write(90) = stopped, write(0) = full speed one way,
//               write(180) = full speed other way.
// Flip EXTEND/RETRACT if the rod moves the wrong direction.
constexpr float   SERVO_B_MIN_DEG     =   0.0f;
constexpr float   SERVO_B_MAX_DEG     = 180.0f;
constexpr float   SERVO_B_DEFAULT_DEG =  90.0f;  // stopped at startup
constexpr uint8_t SERVO_B_STOP_DEG    =  90;      // stopped
constexpr uint8_t SERVO_B_EXTEND_DEG  = 180;      // TODO: flip to 180 if backwards
constexpr uint8_t SERVO_B_RETRACT_DEG =  0;      // TODO: flip to 0 if backwards

// Rod endstop (active HIGH, same convention as axis endstops)
constexpr uint8_t PIN_ROD_ENDSTOP          =  16;     // Switch triggered when rod is fully extended
constexpr uint32_t ROD_EXTEND_TIMEOUT_MS   = 5000;    // safety cut-off if endstop never triggers
constexpr uint32_t ROD_RETRACT_TIME_MS     = 3000;    // duration to run servo on retract

// Servo C: tube-opener at fixed station (pin 24)
constexpr uint8_t PIN_SERVO_TUBE     = 24;
constexpr float   SERVO_TUBE_MIN_DEG =   0.0f;
constexpr float   SERVO_TUBE_MAX_DEG = 120.0f;

// Slew rate for Servo A (continuous Servo B bypasses slew for rod commands).
constexpr float SERVO_SLEW_DPS      = 180.0f;

// ---------------------------------------------------------------------------
// Mechanical parameters  --  steps per millimeter
// ---------------------------------------------------------------------------
// These MUST be calibrated for your specific hardware (leadscrew pitch,
// pulley tooth count, microstep setting on TMC2209 jumpers, motor step angle).
// The values below assume common defaults:
//   - 1.8 deg motors (200 full-steps/rev)
//   - 16x microstepping (TMC2209 default with both MS jumpers open = 1/16)
//   - GT2 belt on 16-tooth pulley for X/Y (2mm pitch * 16T = 32mm/rev)
//   - 8mm-pitch leadscrew for Z and pipette (8mm/rev)
// ---------------------------------------------------------------------------
constexpr float STEPS_PER_MM_X      = (200.0f * 16.0f) / (2.0f*16.0f);   
constexpr float STEPS_PER_MM_Y      = (200.0f * 16.0f) / (2.0f*16.0f);   
constexpr float STEPS_PER_MM_Z1     = (200.0f * 16.0f) / (8.0f);    
constexpr float STEPS_PER_MM_Z2     = (200.0f * 16.0f) / (8.0f);    
constexpr float STEPS_PER_MM_PIP    = (200.0f * 16.0f) / (8.0f);    

// ---------------------------------------------------------------------------
// Travel limits (mm). Soft limits enforced by firmware; do not depend on them
// for safety, they exist to catch programming mistakes.
// ---------------------------------------------------------------------------
constexpr float X_MIN_MM = 0.0f, X_MAX_MM = 610.0f; 
constexpr float Y_MIN_MM = 0.0f, Y_MAX_MM = 340.0f; //340mm is max, but set lower for testing to avoid crashes
constexpr float Z1_MIN_MM = 0.0f, Z1_MAX_MM = 140.0f;   //140mm is max, but set lower for testing to avoid crashes
constexpr float Z2_MIN_MM = 0.0f, Z2_MAX_MM = 113.0f;   //113mm is max, but set lower for testing to avoid crashes
constexpr float PIP_MIN_MM = 0.0f, PIP_MAX_MM = 60.0f;  //69mm is max, but set lower for testing to avoid crashes

// ---------------------------------------------------------------------------
// Motion profile defaults (steps/sec and steps/sec^2)
// ---------------------------------------------------------------------------
constexpr float DEFAULT_SPEED_STEPS_PER_SEC_XY   = 8000.0f;   
constexpr float DEFAULT_ACCEL_STEPS_PER_SEC2_XY  = 40000.0f;
constexpr float DEFAULT_SPEED_STEPS_PER_SEC_Z    = 8000.0f;   
constexpr float DEFAULT_ACCEL_STEPS_PER_SEC2_Z   = 20000.0f;
constexpr float DEFAULT_SPEED_STEPS_PER_SEC_PIP  = 8000.0f;
constexpr float DEFAULT_ACCEL_STEPS_PER_SEC2_PIP = 8000.0f;

// Homing feed rates (slower than rapids for accuracy)
constexpr float HOMING_SPEED_FAST_STEPS_PER_SEC  = 4000.0f;
constexpr float HOMING_SPEED_SLOW_STEPS_PER_SEC  = 800.0f;
constexpr float HOMING_BACKOFF_MM                = 3.0f;

// ---------------------------------------------------------------------------
// Protocol / serial
// ---------------------------------------------------------------------------
constexpr uint32_t SERIAL_BAUD      = 115200;  // USB CDC ignores this, but harmless
constexpr size_t   CMD_BUFFER_SIZE  = 128;

// ---------------------------------------------------------------------------
// Direction inversions. Flip any of these if an axis moves the wrong way
// relative to the endstop during homing. Do NOT rewire to fix this.
// ---------------------------------------------------------------------------
constexpr bool INVERT_DIR_X1  = true;
constexpr bool INVERT_DIR_X2  = false;
constexpr bool INVERT_DIR_Y   = false;
constexpr bool INVERT_DIR_Z1  = true;
constexpr bool INVERT_DIR_Z2  = true;
constexpr bool INVERT_DIR_PIP = true;
