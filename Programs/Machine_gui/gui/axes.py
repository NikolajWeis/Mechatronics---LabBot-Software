"""
axes.py -- the axes and pages of the machine test GUI.

Names must match the firmware (../firmware/src/main.cpp). Pins, drivers and
endstop connectors are from PCB_data/PIN_MAP.md.
"""

SPEED_PRESETS = ["50", "100", "200", "400", "800", "1200", "1600", "2400", "3200", "4800", "6400", "8000"]
HOMING_SPEED_PRESETS = ["10", "20", "50", "100", "200", "400", "800"]
MAX_SPEED = 8000              # must match MAX_SPEED in the firmware (steps/s)

# Axes that the GUI shows and takes in MILLIMETRES (and mm/s); the firmware still works in
# steps. steps/mm at 1/16 microstepping, the same as the previous group's config.h:
# GT2 belt on a 16-tooth pulley for X/Y (3200 / 32 mm), 8 mm leadscrew for Z1/Z2/pump.
# The other axes (tray carrier/collector, shakers) stay in steps.
STEPS_PER_MM = {"X": 100.0, "Y": 100.0, "Z1": 400.0, "Z2": 400.0, "PUMP": 400.0}
SPEED_PRESETS_MM = ["0.5", "1", "2", "5", "10", "20", "40", "60", "80"]       # mm/s
HOMING_SPEED_PRESETS_MM = ["0.5", "1", "2", "5", "10", "20"]                    # mm/s

# name -> settings for one logical axis
#   title     panel title
#   info      driver / connectors, shown under the title
#   switches  endstop labels (X has two)
#   back/fwd  button names for the two directions
#   limit     default for "Stop at endstop" (off for rotating shakers with an index switch)
#   max_travel default "Max travel" (axis unit, away from home; the panel can change it).
#             The firmware refuses / stops moves beyond it once the axis is homed.
#   home_pos  True = has "Home + position": home, then move a set number of steps
#             (e.g. to push the tray against its walls). Panel + sequence action HOMEPOS.
#             A position NAME instead (tube shaker): home, then go to that named position
#             of the axis, at the panel's Home speed (no values on the page)
AXES = {
    "X": dict(title="X  (X1 + X2, opposite directions)",
              info="U2 J14 + U3 J16 · endstops X1 J4, X2 J10",
              switches=["X1", "X2"], back="Left", fwd="Right", limit=True),
    # Y skips steps beyond 342 mm from home (user, 2026-12-02), so it stops there.
    "Y": dict(title="Y", info="U4 J18 · endstop J6",
              switches=["Y"], back="Back", fwd="Forward", limit=True, max_travel=342),
    "Z1": dict(title="Z1  (pipette)", info="U5 J19 · endstop J12",
               switches=["Z1"], back="Up", fwd="Down", limit=True),
    "Z2": dict(title="Z2  (gripper)", info="U6 J20 · endstop J8",
               switches=["Z2"], back="Up", fwd="Down", limit=True),
    # Suck = forward (+, away from home), like the previous group (aspirate = +mm PIP).
    # Not checked on our pump: if it's the wrong way, tick "Invert direction" on the panel.
    "PUMP": dict(title="Pump  (plunger)", info="U7 J13 · endstop J15",
                 switches=["Pump"], back="Blow", fwd="Suck", limit=True),
    "CARRIER": dict(title="Tray carrier", info="A3 A4988 J34 · endstop J24 (chain home)",
                    switches=["Carrier"], back="Backward", fwd="Forward", limit=True),
    "COLLECTOR": dict(title="Tray collector", info="A4 A4988 J35 · endstop J29 (inside)",
                      switches=["Collector"], back="Backward", fwd="Forward", limit=True,
                      home_pos=True),
    # Home + position: home on the index, then to "TubeShaker tube in and out" (the angle
    # where it stands straight, so a tube can go in / out) (user, 2026-12-03)
    "TUBESHAKER": dict(title="Tube shaker", info="A1 A4988 J32 · index switch J28",
                       switches=["Index"], back="Backward", fwd="Forward", limit=False,
                       home_pos="TubeShaker tube in and out"),
    "EXSHAKER": dict(title="Excenter shaker", info="A2 A4988 J33 · index switch J31 (MagBeads)",
                     switches=["Index"], back="Backward", fwd="Forward", limit=False),
}

# Pages: (key, tab title, axes, jog keys {keysym: (axis, direction)}): hold = run, release
# = stop. Direction "F" = forward, "B" = backward. Letter keys are lower case (Caps Lock works too).
# A page with NO axes is the Main Control page (a sequence of saved sequences).
# Keys are what settings.json uses: keep them when renaming a tab.
PAGES = [
    ("main", "Main Control", [], {}),
    ("gantry", "Gantry & toolhead", ["X", "Y", "Z1", "Z2"],
     {"Left": ("X", "B"), "Right": ("X", "F"),
      "Up": ("Y", "F"), "Down": ("Y", "B"),
      "q": ("Z1", "B"), "a": ("Z1", "F"),          # Z1 up / down
      "w": ("Z2", "B"), "s": ("Z2", "F")}),        # Z2 up / down
    ("tray", "Tray carrier & collector", ["CARRIER", "COLLECTOR"],
     {"Left": ("CARRIER", "B"), "Right": ("CARRIER", "F"),
      "Down": ("COLLECTOR", "B"), "Up": ("COLLECTOR", "F")}),
    ("shakers", "Shakers, Pump & TubeOpener", ["TUBESHAKER", "EXSHAKER", "PUMP"],
     {"Left": ("TUBESHAKER", "B"), "Right": ("TUBESHAKER", "F"),
      "Down": ("EXSHAKER", "B"), "Up": ("EXSHAKER", "F"),
      "q": ("PUMP", "F"), "a": ("PUMP", "B")}),    # pump suck / blow
]

# One-press keys for the servos, the rod and the lid: {page: {keysym: (device, action)}}.
# Servo action = a named position; ROD = EXT/RET (panel time + speed); LID = OPEN/CLOSE.
# Holding the key does NOT repeat the command.
KEY_ACTIONS = {
    # gripper: E = Closed, D = Open, C = Wide open (user, 2026-12-03)
    "gantry": {"e": ("GRIP", "Closed"), "d": ("GRIP", "Open"), "c": ("GRIP", "Wide open"),
               "r": ("ROD", "EXT"), "f": ("ROD", "RET")},
    "shakers": {"w": ("TUBE", "TubeOpener Open"), "s": ("TUBE", "TubeOpener Closed"),
                "e": ("LID", "OPEN"), "d": ("LID", "CLOSE")},
}

# The gantry axes: their named positions are POINTS (one value per axis, same name) and
# they have numbered GROUPS (grids). Shown as one table on the Gantry & toolhead page.
GANTRY_AXES = ["X", "Y", "Z1", "Z2"]

# Sub-folder of gui/sequences/ that each page's Save CSV / Load CSV opens by default
SEQ_FOLDERS = {
    "main": "main_sequences",
    "blocks": "building_blocks",          # the Building Blocks page (one job per block)
    "gantry": "gantry_toolhead",
    "tray": "tray_carrier_collector",
    "shakers": "shakers_pump_tubeopener",
}

# Old page keys whose remembered sequence moves to a new page the first time
# (settings.json from before 2026-12-01 had separate tube / excenter pages).
OLD_PAGE_KEYS = {"shakers": ["exc", "tube"]}

# Key hints shown on each panel
KEY_HINTS = {
    "X": "← / →", "Y": "↑ / ↓", "Z1": "Q up / A down", "Z2": "W up / S down",
    "PUMP": "Q suck / A blow", "CARRIER": "← / →", "COLLECTOR": "↓ / ↑",
    "TUBESHAKER": "← / →", "EXSHAKER": "↓ / ↑",
    "GRIP": "E closed / D open / C wide open", "ROD": "R extend / F retract",
    "TUBE": "W open / S close", "LID": "E open / D close",
}

# Home orders are lists of STEPS; the axes in one step home at the same time, and the next
# step starts when all of them are homed.
# "Home all" on the Gantry & toolhead page: Z1 + Z2 up first (together), then X + Y
# (together) (user, 2026-12-02).
HOME_ALL_ORDER = [["Z1", "Z2"], ["X", "Y"]]

# HOME_ALL action on the Main Control page (and its "Home ALL" button): the whole machine
# in two steps (user, 2026-12-03, building-block plan job 1). An item is an axis to home, or
# ("HOMEPOS", axis) = Home + position, ("SERVO", servo, position name), ("ROD", rod, way).
#   step 1: Z1 + Z2 up, the tray collector home (it must be out of the chain's way before the
#           carrier moves), the gripper Open and the gripper rod retracted (it is timed, so
#           this gives it a known state);
#   step 2: X + Y, pump, tube shaker Home + position (straight, ready to load), excenter
#           shaker, tray carrier.
# Before it, Main Control asks for the check in HOME_ALL_CHECK.
HOME_EVERYTHING_ORDER = [
    ["Z1", "Z2", "COLLECTOR", ("SERVO", "GRIP", "Open"), ("ROD", "ROD", "RET")],
    ["X", "Y", "PUMP", ("HOMEPOS", "TUBESHAKER"), "EXSHAKER", "CARRIER"],
]
HOME_ALL_CHECK = ("Before homing, check: the toolhead is empty (no tube in the gripper, no "
                  "tip on the pipette) and there are no tubes left in the stations.")

# "Home all" button on each page
PAGE_HOME_ORDER = {
    "main": HOME_EVERYTHING_ORDER,
    "gantry": HOME_ALL_ORDER,
    "tray": [["COLLECTOR"], ["CARRIER"]],     # collector first: out of the chain's way (user)
    "shakers": [["TUBESHAKER"], ["EXSHAKER"], ["PUMP"]],
}


def home_rows(order, speed_of):
    """Sequence rows for a home order (step = its step number), or (None, axis) if
    speed_of(axis) gives None for an axis to home (an invalid Home speed). Items: an axis
    (HOME at its panel's Home speed), ("HOMEPOS", axis) (its panel's Home + position),
    ("SERVO", servo, position name), ("ROD", rod, "EXT"/"RET") (its panel's time / speed).
    Returns (rows, None) when all is well."""
    rows = []
    for i, step in enumerate(order, 1):
        for item in step:
            if isinstance(item, tuple):
                kind, name = item[0], item[1]
                if kind == "HOMEPOS":
                    rows.append(dict(step=i, action="HOMEPOS", axis=name, steps="", speed="",
                                     position=""))
                elif kind == "SERVO":
                    rows.append(dict(step=i, action="SERVO", axis=name, steps="", speed="",
                                     position=item[2]))
                elif kind == "ROD":
                    rows.append(dict(step=i, action="ROD", axis=name, steps=item[2], speed="",
                                     position=""))
                continue
            sp = speed_of(item)
            if sp is None:
                return None, item
            rows.append(dict(step=i, action="HOME", axis=item, steps="", speed=sp, position=""))
    return rows, None


def home_item_text(item):
    if isinstance(item, tuple):
        return {"HOMEPOS": f"{item[1]} (home + pos.)", "SERVO": f"{item[1]} {item[2]}",
                "ROD": f"rod {'in' if item[2] == 'RET' else 'out'}"}.get(item[0], str(item))
    return item


def home_order_text(order):
    """[["Z1", "Z2"], ["X", "Y"]] -> "Z1+Z2, X+Y"."""
    return ", ".join("+".join(home_item_text(i) for i in step) for step in order)

# Named positions (absolute steps from home) that GOTO rows can pick instead of a number.
# These are only the DEFAULTS for gui/positions.json; edit them in the GUI (Positions on
# the page), not here. None = not set yet (a GOTO to it is refused).
# A default name that an existing positions.json has never seen is added to it once
# ("seeded" in the file), so new names appear on every machine but a removed one stays gone.
# Tray 1 values taken from tray_collect_v6_goto.csv (2026-11-28).
# (name, position, speed); speed None = the axis' default move speed below.
# Gantry points and shaker/pump/opener names from the user (2026-12-01); values not set yet.
GANTRY_POINTS = [
    "TubeShaker tube position", "TubeOpener tube position",
    "ExcenterShaker pipette position",   # (no tube position there: user, 2026-12-03)
    "Pipette dismount position",   # ONE point + its relative "dismount" (user, 2026-12-03)
    "Buffer (CD2) solution pipette position",
    "Camera tube mounting position", "Camera pipetting position",
    "Camera pipette analysis position",
    # the pipette tip right at the entrance of the tube in the camera holder (user, 2026-12-07):
    # the camera's line depth is measured from here, along the tube (its entry -> it)
    "Camera pipetting zero",
    # where the gripper puts the tube in the rotor (user, 2026-12-05); replaces the old
    # "Centrifuge mounting position" (no longer offered: entry / leave / release are relative)
    "Centrifuge tube position",
    "Safe travel height",          # Z1 / Z2 while X / Y travel (previous group: Z1 0, Z2 28 mm)
    # an OPEN tube can't go up to Safe travel height (user, 2026-12-06): only Z2 is used, lower
    # than safe; open tubes travel only tube opener <-> camera, inside the two open_tube_ blocks
    "Open tube travel height",
    # by the camera station: the gripper drops used tubes here, they slide away to the side
    # (user, 2026-12-06; block gripper/pick_tube_and_throw_out_camera)
    "Tube Trash-chute",
    # building-block plan (2026-12-03): the pipette in the open tube in the tube opener
    # (jobs 13 / 14), and a place away from the centrifuge lid (jobs 16 / 17)
    "TubeOpener pipette position", "Park",
    # centrifuge blocks (2026-12-05): the lid's XY danger zone (a rectangle between two
    # corners; inside it the lid may not move) + where to go when inside, and the rotor
    # circle for indexing (centre + where the rod starts, at rod height Z2)
    "Centrifuge danger zone corner 1", "Centrifuge danger zone corner 2",
    "Centrifuge danger zone exit", "Centrifuge rotor centre", "Centrifuge index start",
]
DEFAULT_POSITIONS = {
    "COLLECTOR": [("Collect", 24200, 5600), ("Wait for carrier", 23750, 5600)],
    # the tray carrier rework (user, 2026-12-03): ONE absolute position per tray (where the
    # collector is right under the tray) + entry / leave (relative, see AXIS_APPROACH). They
    # start from the old "position 1" values; the old names are dropped (DROPPED_AXIS_POSITIONS).
    "CARRIER": [("Tray 1 position", None, None), ("Tray 2 position", None, None),
                ("Tray 3 position", None, None), ("Tray 4 position", None, None)],
    **{ax: [(n, None, None) for n in GANTRY_POINTS] for ax in GANTRY_AXES},
    "TUBESHAKER": [("TubeShaker tube in and out", None, None),
                   ("TubeShaker Inner", None, None), ("TubeShaker Outer", None, None)],
    "EXSHAKER": [("ExcenterShaker Inner", None, None), ("ExcenterShaker Outer", None, None)],
    "PUMP": [("Pump Neutral", None, None), ("Pump fill 5 ml", None, None),
             # amounts for the building blocks (plunger positions measured like Neutral)
             ("Pump MagBeads volume", None, None), ("Pump buffer volume", None, None),
             ("Pump tube liquid volume", None, None),
             # mixing in the tip, plunger inner <-> outer (user, 2026-12-06:
             # block pipette/magbeads_pipette_shake)
             ("Pipette shake inner", None, None), ("Pipette shake outer", None, None)],
    # servo positions are ANGLES; they are also the buttons on the tube-opener panel
    "TUBE": [("TubeOpener Open", 120, None), ("TubeOpener Closed", 5, None),
             ("TubeOpener Load / unload", 15, None)],
    # gripper jaw angles from the previous group (tube_handler.py: open 60, closed 66)
    # gripper jaw: Closed / Open / Wide open (the release position) (user, 2026-12-03). Wide
    # open has no angle yet: set it in Positions -> Servo angles.
    "GRIP": [("Closed", 66, None), ("Open", 60, None), ("Wide open", None, None)],
}
# Calculated positions of a SINGLE axis (in its own unit, steps for the tray axes), shared by
# a set of names: "<name> entry" = <name> + the entry offset. Ticked / set in the Positions tab.
# Tray carrier (user, 2026-12-03): the same entry and leave offset for all four trays.
AXIS_APPROACH = {
    "CARRIER": dict(names=[f"Tray {k} position" for k in (1, 2, 3, 4)],
                    kinds=["entry", "leave"], offsets={"entry": None, "leave": None}),
}
# the new tray positions start from these old ones (once, when they're first added)
SEED_FROM = {("CARRIER", f"Tray {k} position"): f"Tray {k} position 1" for k in (1, 2, 3, 4)}
# the centrifuge tube position (2026-12-05) starts from the centrifuge mounting position
SEED_FROM.update({(ax, "Centrifuge tube position"): "Centrifuge mounting position"
                  for ax in GANTRY_AXES})
# old positions that are REMOVED from every positions.json (after SEED_FROM has used them):
# the carrier only has "Tray k position" + entry / leave now (user, 2026-12-04)
DROPPED_AXIS_POSITIONS = {"CARRIER": [f"Tray {k} position {p}" for k in (1, 2, 3, 4)
                                      for p in (1, 2)]}

# renamed positions: old name -> new. positions.json entries are renamed once (keeping their
# values), and sequences that still use an old name keep working (it's read as the new one)
POSITION_RENAMES = {"GRIP": {"Gripper Open": "Open", "Gripper Closed": "Closed"},
                    # the two pipette dismount points became one (2026-12-03): 1 is kept
                    **{ax: {"Pipette dismount position 1": "Pipette dismount position"}
                       for ax in GANTRY_AXES}}
# gantry points that were dropped: removed from positions.json once, but only when they
# have no value on any axis (a taught one stays)
DROPPED_POINTS = ["Pipette dismount position 2",
                  "ExcenterShaker tube position"]    # the excenter shaker has no tube position


def canonical_name(axis, name):
    """An old (renamed) position name -> its new name, also with an entry / leave / ...
    suffix ("Pipette dismount position 1 dismount" -> "Pipette dismount position dismount")."""
    ren = POSITION_RENAMES.get(axis, {})
    if name in ren:
        return ren[name]
    head, _, last = str(name).rpartition(" ")
    if last in APPROACH_KINDS and head in ren:
        return f"{ren[head]} {last}"
    return name
# The first time TUBE positions are created, the angles come from the old preset
# boxes in settings.json (servos.TUBE.open / close / load) if they exist.
OLD_SERVO_PRESETS = {"TUBE": {"open": "TubeOpener Open", "close": "TubeOpener Closed",
                              "load": "TubeOpener Load / unload"}}

# Numbered position GROUPS on the gantry (a grid: "Pipette tip tray 1 17"). The grid has
# per_row columns and count / per_row rows (the layout as shown in the Positions tab). The
# 4 CORNERS are taught (2026-12-04; older files: number 1, 2 and the first of row 2), every
# other number is calculated, and single numbers can be corrected by hand.
# numbering (user, 2026-12-04): "rows" = 1, 2, ... along the first row, then the next row;
# "columns" = 1-12 down the LAST column (the old 8 -> 1, old 96 -> 12), then the column
# before it, ... (old 89 -> 96). Only the numbers change, not where they are.
# "rows_rtl" (user, 2026-12-06, the tip trays): 1 top right, 8 top left (right to left along
# a row), then the next row down: 9 under 1. (Before: columns, 1-12 down the right column.)
# The previous group's calibrated positions (their src/Python code/settings.json, in mm;
# both systems zero every axis on its home switch). "Griber" = gripper (Z2), "Pumpe" =
# pipette head (Z1). Loaded with "Fill from previous group" in the Gantry positions panel:
# only EMPTY values are filled, so taught values are never overwritten. Check each one.
PREVIOUS_GROUP_POINTS = {
    "Centrifuge tube position": {"X": 539.0, "Y": 81.0, "Z2": 107.5},   # = their loading window
    "Camera tube mounting position": {"X": 528.0, "Y": 279.5, "Z2": 95.0},
    "Pipette dismount position": {"X": 92.0, "Y": 335.5, "Z1": 96.0},
    "Buffer (CD2) solution pipette position": {"X": 576.0, "Y": 228.0, "Z1": 129.0},
    "Safe travel height": {"Z1": 0.0, "Z2": 28.0},        # their z1/z2_safe_travel_mm
    "Park": {"X": 300.0, "Y": 300.0},
    # their centrifuge_loader.py (all "TODO: measure"): centre 485 / 81, radius 17 mm at 0 deg,
    # rod height Z2 61 -> the index start = centre + 17 mm in X
    "Centrifuge rotor centre": {"X": 485.0, "Y": 81.0},
    "Centrifuge index start": {"X": 502.0, "Y": 81.0, "Z2": 61.0},
    "Tube opener (gripper)": {"X": 416.0, "Y": 326.0, "Z2": 104.0},
    "Tube opener (pipette)": {"X": 538.0, "Y": 326.0, "Z1": 69.0},
    "Old sample tray 1 (gripper)": {"X": 349.5, "Y": 234.5, "Z2": 110.0},
    "Old sample tray 2 (gripper)": {"X": 349.5, "Y": 118.5, "Z2": 110.0},
    "Old sample tray 3 (gripper)": {"X": 349.5, "Y": 3.5, "Z2": 110.0},
    "Old sample tray 1 (pipette)": {"X": 470.5, "Y": 236.0, "Z1": 77.5},
    "Old sample tray 2 (pipette)": {"X": 470.5, "Y": 120.0, "Z1": 77.5},
    "Old sample tray 3 (pipette)": {"X": 470.5, "Y": 5.0, "Z1": 77.5},
    "Pipette tip tray 2, first tip": {"X": 52.5, "Y": 342.5, "Z1": 125.5},
}
# Their tip rack (tip_manager.py): first tip of tray 1, tips 10 mm apart in Y, each tip
# deeper in the 45° rack +7.14 mm X / -6.86 mm Z1  ->  our "Pipette tip" group teach points.
PREVIOUS_GROUP_TEACH = {
    "Pipette tip tray 1": {"p1": {"X": 52.5, "Y": 184.5, "Z1": 124.5},
                    "p2": {"X": 52.5, "Y": 194.5, "Z1": 124.5},
                    "row2": {"X": 59.64, "Y": 184.5, "Z1": 117.64}},
}

# approach: points calculated from each number's own position (= where the gripper grips),
# as an OFFSET per axis in mm. Their names: "Tray tube position 17 entry" / "... leave".
# A tube comes out of the tray only at 45° (else the toolhead hits something), so (user,
# 2026-12-02): entry = 30 mm right (X +30) and 30 mm up (Z2 -30) of the grip point, leave =
# 30 mm left (X -30) and 30 mm up. The offsets are edited in Positions -> Numbered groups.
# release (tray tube, centrifuge) and dismount (pipette dismount) added 2026-12-03 (user)
# collect (user, 2026-12-07): where the pipette sucks liquid up, deeper than where it ejects
APPROACH_KINDS = ("entry", "leave", "release", "dismount", "collect")

# The 45° offsets (user, 2026-12-03): the gripper (Z2) comes in from the right (X +30) and
# above, and leaves to the left; the pipette (Z1) is 45° the other way (X -30 and above).
GRIP_ENTRY_45 = {"X": 30.0, "Z2": -30.0}
GRIP_LEAVE_45 = {"X": -30.0, "Z2": -30.0}
PIPETTE_ENTRY_45 = {"X": -30.0, "Z1": -30.0}
# release / dismount: no distance given yet -> +0 (= the position itself) until set in the GUI
GRIP_RELEASE_0 = {"Z2": 0.0}
PIPETTE_DISMOUNT_0 = {"Z1": 0.0}

# start = the first number (Pipette tip tray 2 is numbered 97-192: two 8 x 12 plates)
DEFAULT_GROUPS = {
    # numbering "columns" (user, 2026-12-06): 1 top right, down to 6 bottom right, then the
    # column to its left (7-12), ... 36 bottom left; the same for the pipette's group
    "Tray tube position": dict(count=36, per_row=6, numbering="columns",
                               approach={"entry": GRIP_ENTRY_45, "leave": GRIP_LEAVE_45,
                                         "release": GRIP_RELEASE_0}),
    # the PIPETTE over tube n in the tube tray (user, 2026-12-06: eject_into_tray_tube_n):
    # the same 36 tubes and numbering, but the pipette (Z1) sits at another X/Y than the
    # gripper, so it has its own 4 corners; entry 45 degrees like the other pipette points
    # collect (user, 2026-12-07): 10 mm deeper along the 45 degree line, tuned on the Pi
    "Tray tube pipette position": dict(count=36, per_row=6, numbering="columns",
                                       approach={"entry": PIPETTE_ENTRY_45,
                                                 "collect": {"X": 10.0, "Z1": 10.0}}),
    # neighbours=True (user, 2026-12-06): 3 teach points in every corner (the corner tip +
    # the tip next to it along the row and along the column) = 12; every tip = best fit
    "Pipette tip tray 1": dict(count=96, per_row=8, start=1, numbering="rows_rtl",
                               approach={"entry": PIPETTE_ENTRY_45}, neighbours=True),
    "Pipette tip tray 2": dict(count=96, per_row=8, start=97, numbering="rows_rtl",
                               approach={"entry": PIPETTE_ENTRY_45}, neighbours=True),
    # entry + release (the dispense point above the well) for job 20, fill final tray
    "Final tray position": dict(count=96, per_row=8, numbering="columns",
                                approach={"entry": PIPETTE_ENTRY_45,
                                          "release": {"X": -10.0, "Z1": -10.0}}),
}
# new kinds ticked ONCE in an existing positions.json (unticked later = stays unticked)
NEW_GROUP_KINDS = {"Tray tube pipette position": ["collect"]}
# replaced groups: dropped from positions.json when nothing in them was taught
OLD_GROUPS = ["Pipette tip"]
# one name for several groups that number on from each other (2026-12-05): "Pipette tip 105"
# = Pipette tip tray 2 105, so ONE block (pick_tip_n, "Pipette tip {n}") covers tips 1-192
GROUP_ALIASES = {"Pipette tip": ["Pipette tip tray 1", "Pipette tip tray 2"]}

# The camera's liquid line (user, 2026-12-07): a CAMERA row takes the picture; the calculated
# gantry point CAMERA_DEPTH (X / Y / Z1) = CAMERA_ZERO + (line depth - margin) along the tube,
# or CAMERA_DEFAULT when there is no clear line. Not saved: every tube gets its own picture.
CAMERA_ZERO = "Camera pipetting zero"
CAMERA_DEFAULT = "Camera pipetting position"
CAMERA_DEPTH = "Camera pipetting depth"
CAMERA_DEPTH_AXES = ("X", "Y", "Z1")
# Stepwise sips (user, 2026-12-07, the pipette tip analysis show): a CAMERA SURFACE row finds
# the liquid's TOP line; "Camera sip N" = N x SIP_STEP_MM below it, along the tube from the
# zero (like the depth), N = 1..MAX_SIPS; deeper than the Camera tab's max depth = not there
CAMERA_SIP = "Camera sip"
SIP_STEP_MM = 5.0
MAX_SIPS = 20

# Entry / leave points of gantry POINTS: "<point> entry" = the point + these offsets (mm),
# like the groups' (edited in Positions -> Points). Offered once per name.
POINT_APPROACH = {
    "TubeShaker tube position": {"entry": GRIP_ENTRY_45},
    "TubeOpener tube position": {"entry": GRIP_ENTRY_45},
    "Camera tube mounting position": {"entry": GRIP_ENTRY_45},
    "Camera pipetting position": {"entry": PIPETTE_ENTRY_45},      # the default (no line)
    "Camera pipetting zero": {"entry": PIPETTE_ENTRY_45},          # entry -> zero = the tube line
    "Centrifuge tube position": {"entry": GRIP_ENTRY_45, "leave": GRIP_LEAVE_45,
                                 "release": GRIP_RELEASE_0},
    "Pipette dismount position": {"dismount": PIPETTE_DISMOUNT_0},    # only dismount (user)
    "ExcenterShaker pipette position": {"entry": PIPETTE_ENTRY_45},
    "Buffer (CD2) solution pipette position": {"entry": PIPETTE_ENTRY_45},
    # jobs 13 / 14: in at 45°; release = the dispense point above the liquid
    "TubeOpener pipette position": {"entry": PIPETTE_ENTRY_45,
                                    "release": {"X": -15.0, "Z1": -15.0}},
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


# Centrifuge (2026-12-05). The lid's XY DANGER ZONE: the rectangle between two taught gantry
# points. While X/Y are inside it (or unknown: not homed), the GUI refuses every lid move
# (panel, keys, sequence LID rows). Sequence action CLEARZONE: inside -> X+Y to the exit point.
DANGER_ZONES = {
    "Centrifuge danger zone": dict(corners=("Centrifuge danger zone corner 1",
                                            "Centrifuge danger zone corner 2"),
                                   exit="Centrifuge danger zone exit", lid="LID"),
}
# The rotor CIRCLE for the sequence action ARC (like the previous group's index_rotor): the
# extended gripper rod is dragged around the rotor in short straight pieces (segments per
# 360 deg), slowly (speed mm/s along the path; the rod is fragile). Radius and start angle
# come from the two points. "catch" = a calculated gantry position: where the rotor's catch
# is now (index start + the holes turned since the last index), Z2 = rod height.
ARCS = {
    "Centrifuge rotor": dict(centre="Centrifuge rotor centre", start="Centrifuge index start",
                             catch="Centrifuge rotor catch", segments=36, holes=12, speed=7.5),
}
