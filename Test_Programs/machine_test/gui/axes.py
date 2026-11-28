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
                      switches=["Collector"], back="Backward", fwd="Forward", limit=True),
    "TUBESHAKER": dict(title="Tube shaker", info="A1 A4988 J32 · index switch J28",
                       switches=["Index"], back="Backward", fwd="Forward", limit=False),
    "EXSHAKER": dict(title="Excenter shaker", info="A2 A4988 J33 · index switch J31 (MagBeads)",
                     switches=["Index"], back="Backward", fwd="Forward", limit=False),
}

# Pages: (key, tab title, axes, key bindings {keysym: (axis or "ZSEL", direction)})
# Direction "F" = forward, "B" = backward. "ZSEL" = the Z chosen with the Z1/Z2 selector.
PAGES = [
    ("gantry", "Gantry & toolhead", ["X", "Y", "Z1", "Z2", "PUMP"],
     {"Left": ("X", "B"), "Right": ("X", "F"),
      "Up": ("Y", "F"), "Down": ("Y", "B"),
      "u": ("ZSEL", "B"), "d": ("ZSEL", "F")}),
    ("tray", "Tray carrier & collector", ["CARRIER", "COLLECTOR"],
     {"Left": ("CARRIER", "B"), "Right": ("CARRIER", "F"),
      "Down": ("COLLECTOR", "B"), "Up": ("COLLECTOR", "F")}),
    ("tube", "Tube shaker", ["TUBESHAKER"],
     {"Left": ("TUBESHAKER", "B"), "Right": ("TUBESHAKER", "F")}),
    ("exc", "Excenter shaker", ["EXSHAKER"],
     {"Left": ("EXSHAKER", "B"), "Right": ("EXSHAKER", "F")}),
]

# Key hints shown on each panel
KEY_HINTS = {
    "X": "← / →", "Y": "↑ / ↓", "Z1": "U / D (when selected)", "Z2": "U / D (when selected)",
    "PUMP": "buttons only", "CARRIER": "← / →", "COLLECTOR": "↓ / ↑",
    "TUBESHAKER": "← / →", "EXSHAKER": "← / →",
}

# "Home all" order on the gantry page: Z up first, then X / Y, then the pump
HOME_ALL_ORDER = ["Z1", "Z2", "X", "Y", "PUMP"]

DEFAULT_AXIS_SETTINGS = dict(speed="400", home_speed="100", steps="200",
                             invert=False, home_dir=-1)
