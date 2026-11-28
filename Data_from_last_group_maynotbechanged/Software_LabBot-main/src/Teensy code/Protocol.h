// ============================================================================
// Protocol.h / Protocol.cpp  --  Line-oriented text command parser
// ----------------------------------------------------------------------------
// Reads characters from USB serial into a line buffer, dispatches on newline.
// Every command either acknowledges with "ok" or rejects with
// "error: <reason>". Long-running operations (moves, homing) also print
// "start <cmd>" when accepted and "done <cmd>" when complete, so the Pi can
// choose between fire-and-forget and wait-for-done behaviour.
//
// Command reference:
//   M X<mm> Y<mm> Z1<mm> Z2<mm> [Fxy<sps>] [Fz<sps>]
//                                    -- coordinated absolute move
//   MZ1 <mm> [F<sps>]                -- independent Z1 move
//   MZ2 <mm> [F<sps>]                -- independent Z2 move
//   PIP <mm> [F<sps>]                -- pipette plunger move (mm)
//   GRIP A<deg> B<deg>               -- set gripper servo targets
//   HOME [X][Y][Z1][Z2][P]           -- home listed axes (e.g. HOME XYZ1)
//   STOP                             -- decelerate all motion to a halt
//   EN <0|1>                         -- disable/enable driver outputs
//   POS                              -- report current position
//   STATUS                           -- report idle/busy state + endstops
//   ?                                -- same as STATUS
// ============================================================================
#pragma once
#include "config.h"

class Protocol {
public:
    void begin();
    void tick();   // poll serial, dispatch complete lines
private:
    char buf_[CMD_BUFFER_SIZE];
    size_t len_ = 0;

    void handleLine(char* line);
    void ack();
    void err(const __FlashStringHelper* reason);
    void err(const char* reason);
};

extern Protocol protocol;
