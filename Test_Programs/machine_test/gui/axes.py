"""
axes.py -- the axes and pages of the machine test GUI.

Names must match the firmware (../firmware/src/main.cpp). Pins, drivers and
endstop connectors are from PCB_data/PIN_MAP.md.
"""

SPEED_PRESETS = ["50", "100", "200", "400", "800", "1200", "1600", "2400", "3200", "4800", "6400", "8000"]
HOMING_SPEED_PRESETS = ["10", "20", "50", "100", "200", "400", "800"]
MAX_SPEED = 8000              # must match MAX_SPEED in the firmware

# name -> settings for one logical axis
#   title     panel title
#   info      driver / connectors, shown under the title
#   switches  endstop labels (X has two)
#   back/fwd  button names for the two directions
#   limit     default for "Stop at endstop" (off for rotating shakers with an index switch)
#   home_pos  True = has "Home + position": home, then move a set number of steps
#             (e.g. to push the tray against its walls). Panel + sequence action HOMEPOS
AXES = {
    "X": dict(title="X  (X1 + X2, opposite directions)",
              info="U2 J14 + U3 J16 · endstops X1 J4, X2 J10",
              switches=["X1", "X2"], back="Left", fwd="Right", limit=True),
    "Y": dict(title="Y", info="U4 J18 · endstop J6",
              switches=["Y"], back="Back", fwd="Forward", limit=True),
    "Z1": dict(title="Z1  (pipette)", info="U5 J19 · endstop J12",
               switches=["Z1"], back="Up", fwd="Down", limit=True),
    "Z2": dict(title="Z2  (gripper)", info="U6 J20 · endstop J8",
               switches=["Z2"], back="Up", fwd="Down", limit=True),
    "PUMP": dict(title="Pump  (plunger)", info="U7 J13 · endstop J15",
                 switches=["Pump"], back="Backward", fwd="Forward", limit=True),
    "CARRIER": dict(title="Tray carrier", info="A3 A4988 J34 · endstop J24 (chain home)",
                    switches=["Carrier"], back="Backward", fwd="Forward", limit=True),
    "COLLECTOR": dict(title="Tray collector", info="A4 A4988 J35 · endstop J29 (inside)",
                      switches=["Collector"], back="Backward", fwd="Forward", limit=True,
                      home_pos=True),
    "TUBESHAKER": dict(title="Tube shaker", info="A1 A4988 J32 · index switch J28",
                       switches=["Index"], back="Backward", fwd="Forward", limit=False),
    "EXSHAKER": dict(title="Excenter shaker", info="A2 A4988 J33 · index switch J31 (MagBeads)",
                     switches=["Index"], back="Backward", fwd="Forward", limit=False),
}

# Pages: (key, tab title, axes, key bindings {keysym: (axis or "ZSEL", direction)})
# Direction "F" = forward, "B" = backward. "ZSEL" = the Z chosen with the Z1/Z2 selector.
# A page with NO axes is the Main Control page (a sequence of saved sequences).
# Keys are what settings.json uses: keep them when renaming a tab.
PAGES = [
    ("main", "Main Control", [], {}),
    ("gantry", "Gantry & toolhead", ["X", "Y", "Z1", "Z2"],
     {"Left": ("X", "B"), "Right": ("X", "F"),
      "Up": ("Y", "F"), "Down": ("Y", "B"),
      "u": ("ZSEL", "B"), "d": ("ZSEL", "F")}),
    ("tray", "Tray carrier & collector", ["CARRIER", "COLLECTOR"],
     {"Left": ("CARRIER", "B"), "Right": ("CARRIER", "F"),
      "Down": ("COLLECTOR", "B"), "Up": ("COLLECTOR", "F")}),
    ("shakers", "Shakers, Pump & TubeOpener", ["TUBESHAKER", "EXSHAKER", "PUMP"],
     {"Left": ("TUBESHAKER", "B"), "Right": ("TUBESHAKER", "F"),
      "Down": ("EXSHAKER", "B"), "Up": ("EXSHAKER", "F")}),
]

# The gantry axes: their named positions are POINTS (one value per axis, same name) and
# they have numbered GROUPS (grids). Shown as one table on the Gantry & toolhead page.
GANTRY_AXES = ["X", "Y", "Z1", "Z2"]

# Sub-folder of gui/sequences/ that each page's Save CSV / Load CSV opens by default
SEQ_FOLDERS = {
    "main": "main_sequences",
    "gantry": "gantry_toolhead",
    "tray": "tray_carrier_collector",
    "shakers": "shakers_pump_tubeopener",
}

# Old page keys whose remembered sequence moves to a new page the first time
# (settings.json from before 2026-12-01 had separate tube / excenter pages).
OLD_PAGE_KEYS = {"shakers": ["exc", "tube"]}

# Key hints shown on each panel
KEY_HINTS = {
    "X": "← / →", "Y": "↑ / ↓", "Z1": "U / D (when selected)", "Z2": "U / D (when selected)",
    "PUMP": "buttons only", "CARRIER": "← / →", "COLLECTOR": "↓ / ↑",
    "TUBESHAKER": "← / →", "EXSHAKER": "↓ / ↑",
}

# "Home all" button on the Gantry & toolhead page: Z up first, then X / Y
HOME_ALL_ORDER = ["Z1", "Z2", "X", "Y"]

# HOME_ALL action on the Main Control page: every axis, one at a time, Z up first
HOME_EVERYTHING_ORDER = ["Z1", "Z2", "X", "Y", "PUMP", "CARRIER", "COLLECTOR",
                         "TUBESHAKER", "EXSHAKER"]

# "Home all" button on each page: these axes, one at a time, in this order
PAGE_HOME_ORDER = {
    "main": HOME_EVERYTHING_ORDER,
    "gantry": HOME_ALL_ORDER,
    "tray": ["CARRIER", "COLLECTOR"],
    "shakers": ["TUBESHAKER", "EXSHAKER", "PUMP"],
}

# Named positions (absolute steps from home) that GOTO rows can pick instead of a number.
# These are only the DEFAULTS for gui/positions.json; edit them in the GUI (Positions on
# the page), not here. None = not set yet (a GOTO to it is refused).
# A default name that an existing positions.json has never seen is added to it once
# ("seeded" in the file), so new names appear on every machine but a removed one stays gone.
# Tray 1 values taken from tray_collect_v6_goto.csv (2026-11-28).
# (name, position, speed); speed None = the axis' default move speed below.
# Gantry points and shaker/pump/opener names from the user (2026-12-01); values not set yet.
GANTRY_POINTS = [
    "TubeShaker tube position", "ExcenterShaker tube position",
    "Pipette dismount position 1", "Pipette dismount position 2",
    "Buffer (CD2) solution pipette position",
    "Camera tube mounting position", "Camera pipetting position",
    "Camera pipette analysis position", "Centrifuge mounting position",
]
DEFAULT_POSITIONS = {
    "COLLECTOR": [("Collect", 24200, 5600), ("Wait for carrier", 23750, 5600)],
    "CARRIER": [("Tray 1 position 1", 7150, 775), ("Tray 1 position 2", 5150, 1600),
                ("Tray 2 position 1", None, None), ("Tray 2 position 2", None, None),
                ("Tray 3 position 1", None, None), ("Tray 3 position 2", None, None),
                ("Tray 4 position 1", None, None), ("Tray 4 position 2", None, None)],
    **{ax: [(n, None, None) for n in GANTRY_POINTS] for ax in GANTRY_AXES},
    "TUBESHAKER": [("TubeShaker Inner", None, None), ("TubeShaker Outer", None, None)],
    "EXSHAKER": [("ExcenterShaker Inner", None, None), ("ExcenterShaker Outer", None, None)],
    "PUMP": [("Pump Neutral", None, None), ("Pump fill 5 ml", None, None)],
    # servo positions are ANGLES; they are also the buttons on the tube-opener panel
    "TUBE": [("TubeOpener Open", 120, None), ("TubeOpener Closed", 5, None),
             ("TubeOpener Load / unload", 15, None)],
    # gripper jaw angles from the previous group (tube_handler.py: open 60, closed 66)
    "GRIP": [("Gripper Open", 60, None), ("Gripper Closed", 66, None)],
}
# The first time TUBE positions are created, the angles come from the old preset
# boxes in settings.json (servos.TUBE.open / close / load) if they exist.
OLD_SERVO_PRESETS = {"TUBE": {"open": "TubeOpener Open", "close": "TubeOpener Closed",
                              "load": "TubeOpener Load / unload"}}

# Numbered position GROUPS on the gantry (a grid: "Pipette tip 17"). Only 3 points are
# taught per group: number 1, number 2 and the first number of row 2 (per_row + 1);
# every other number is calculated (works for a tilted rack too), and single numbers can
# be corrected by hand. per_row = how many numbers in a row: CHECK on the machine.
DEFAULT_GROUPS = {
    "Tray tube position": dict(count=36, per_row=6),
    "Pipette tip": dict(count=96, per_row=8),
    "Final tray position": dict(count=96, per_row=8),
}

# Default speeds for sequence rows whose speed is "auto" (empty). None = the axis panel's
# Speed / Home speed. Edited in the GUI (Sequence default speeds); these seed positions.json.
DEFAULT_SEQ_SPEEDS = {
    "CARRIER": {"home_speed": 2400, "move_speed": 1600, "collect_speed": None},
    "COLLECTOR": {"home_speed": 3200, "move_speed": 5600, "collect_speed": None},
    **{ax: {"home_speed": None, "move_speed": None}
       for ax in ("X", "Y", "Z1", "Z2", "PUMP", "TUBESHAKER", "EXSHAKER")},
}

# Axes with a third default speed, "Wait -> collect" (SpeedsPanel column; a MOVE/GOTO row
# whose speed is "collect" uses it, picked next to "auto" in the sequence editor)
COLLECT_SPEED_AXES = ["CARRIER", "COLLECTOR"]

# Servos (no steps, no endstop): name -> settings. Must match the firmware ("TUBE ...").
#   page     the page whose panel and sequence can use it
#   Its preset buttons are its named positions (DEFAULT_POSITIONS["TUBE"]), edited in the
#   Positions list. Defaults = the previous group's tube_opener_station.py.
#   prefix   left out of the button text ("TubeOpener Open" -> "Open")
SERVOS = {
    "TUBE": dict(title="Tube opener  (servo)",
                 info="signal: J3 pin 1 (Teensy 30) via 10k/4.7k divider · 5 V: buck on J27",
                 page="shakers", min=0, max=120, prefix="TubeOpener "),
    # previous group: 0-90 deg, open 60, hold/closed 66 (tube_handler.py)
    "GRIP": dict(title="Gripper jaw  (servo)",
                 info="mini servo 1: J9 · Teensy 28 · 5 V from PS1 on the board",
                 page="gantry", min=0, max=90, prefix="Gripper "),
}

# Continuous-rotation servos that run for a set TIME (no position, no switch on our board).
# Firmware: ROD EXT|RET <ms> [pct], ROD S, ROD ?. The panel's times/speed are used by the
# sequence action ROD when the row runs (like HOMEPOS uses its panel).
RODS = {
    "ROD": dict(title="Gripper rod  (continuous servo)",
                info="mini servo 2: J11 · Teensy 29 · no rod switch: timed",
                page="gantry", ext_ms=3000, ret_ms=3000, speed=100),
}

# Centrifuge lid (firmware: LID OPEN|CLOSE [ms], LID S, LID INV 0|1, LID ?). Open = press
# the centrifuge's own Open button (unlock), then the lid motor until the "open" switch;
# Close = motor until the "closed" switch. timeout_ms = stop if the switch isn't reached.
# Which motor direction opens is NOT verified (PIN_MAP open question 5): "Swap direction".
LIDS = {
    "LID": dict(title="Centrifuge lid",
                info="motor J2 (26/27) · switches J17 (open GPA1, closed GPA2) · Open button J5",
                page="shakers", timeout_ms=5000),
}

DEFAULT_AXIS_SETTINGS = dict(speed="400", home_speed="100", steps="200",
                             invert=False, home_dir=-1,
                             pos_steps="0", pos_speed="100")    # Home + position
