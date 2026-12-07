"""
positions.py -- named positions and sequence default speeds, per axis.

PositionStore    saved in gui/positions.json (created from DEFAULT_POSITIONS and
                 DEFAULT_SEQ_SPEEDS in axes.py the first time):
                   positions  axis -> [name, position, speed]   ("Tray 1 position", ...)
                              (a servo, e.g. TUBE: the position is an angle in degrees)
                   defaults   axis -> {"home_speed", "move_speed"} (+ "collect_speed" =
                              "Wait -> collect" for COLLECT_SPEED_AXES)
                   groups     gantry grids ("Pipette tip tray 1" 1-96, tray 2 97-192: "start"
                              = the first number). The teach points are grid CELLS (not
                              numbers): the 4 corners p1 / c_tr / c_bl / q1 (2026-12-04),
                              plus the older p2 / row2 / q2 / qrow when they have a value.
                              All 4 corners of an axis taught = bilinear through them, else
                              a best-fit grid; "numbering" rows / columns (grid_cell);
                              "fix" = numbers corrected by hand (per axis)
                   seeded     default names already offered (a removed one stays removed)
                   point_approach  gantry point -> {"entry"/"leave": {axis: offset mm}}:
                              "<point> entry" = the point + the offsets (groups: "approach")
                 Sequence rows look these up when they RUN: a GOTO / SERVO to a name
                 ("Pipette tip 17" for a group), and any MOVE / GOTO / HOME row whose speed
                 is "auto" (empty).
SpeedsPanel           the default home / move speed per axis.
The Positions tab that edits all of this is positions_page.py.
"""

import json
import math
import os
import time
import tkinter as tk
from tkinter import messagebox, ttk

import units
from axes import (AXES, APPROACH_KINDS, ARCS, DANGER_ZONES, COLLECT_SPEED_AXES, DEFAULT_GROUPS,
                  DEFAULT_POSITIONS, CAMERA_DEFAULT, CAMERA_DEPTH, CAMERA_DEPTH_AXES, CAMERA_ZERO,
                  AXIS_APPROACH, DROPPED_POINTS, GROUP_ALIASES, OLD_GROUPS, POINT_APPROACH, POSITION_RENAMES,
                  DROPPED_AXIS_POSITIONS, SEED_FROM, canonical_name,
                  DEFAULT_SEQ_SPEEDS, GANTRY_AXES, MAX_SPEED, PREVIOUS_GROUP_POINTS,
                  PREVIOUS_GROUP_TEACH, SERVOS, STEPS_PER_MM, NEW_GROUP_KINDS,
                  CAMERA_SIP, MAX_SIPS, SIP_STEP_MM)

KINDS_SEEDED = "group kinds"      # key in "seeded": new group kinds already ticked once

POSITIONS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "positions.json")
# positions.json is this machine's own file (not in Git). The first time it doesn't exist,
# positions.example.json (in Git) is the starting point; saving then creates positions.json.
POSITIONS_EXAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "positions.example.json")
# Earlier versions of positions.json (every save keeps the one before it), for "History /
# undo" on the Positions tab. Per machine, not in Git. The newest HISTORY_KEEP are kept.
HISTORY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "positions_history")
HISTORY_KEEP = 100
LIMIT = 10_000_000
SPEED_KINDS = ("home_speed", "move_speed", "collect_speed")   # collect: COLLECT_SPEED_AXES only
# group teach points = grid cells. The 4 corners (2026-12-04): p1 = row 1 / column 1,
# c_tr = row 1 / last column, c_bl = last row / column 1, q1 = last row / last column.
# Older extra points (shown only while they hold a value): p2 = row 1 / column 2, row2 =
# row 2 / column 1, q2 = last row / column before last, qrow = row before last / last column.
TEACH_KEYS = ("p1", "p2", "row2", "q1", "q2", "qrow", "c_tr", "c_bl",
              "tr_h", "tr_v", "bl_h", "bl_v")
CORNER_KEYS = ("p1", "c_tr", "c_bl", "q1")
# the corners' neighbours (groups with neighbours=True in DEFAULT_GROUPS: the tip trays):
# p1 -> p2 (along the row) + row2 (along the column), q1 -> q2 + qrow (the older keys, same
# cells), top-right -> tr_h + tr_v, bottom-left -> bl_h + bl_v
NEIGHBOUR_KEYS = ("p2", "row2", "tr_h", "tr_v", "bl_h", "bl_v", "q2", "qrow")
NUMBERINGS = ("rows", "columns", "rows_rtl")


def grid_size(g):
    """(rows, columns) of a group."""
    c = g["per_row"]
    return -(-g["count"] // c), c


def grid_cell(g, n):
    """Number n -> (row, column), 0-based, in the layout shown on the Positions tab.
    rows: 1, 2, ... along row 1. columns: 1, 2, ... down the LAST column, then the one before.
    rows_rtl: 1, 2, ... along row 1 from the RIGHT (1 top right), then row 2 from the right."""
    i = n - g["start"]
    rows, cols = grid_size(g)
    if g.get("numbering") == "columns":
        back, row = divmod(i, rows)
        return row, cols - 1 - back
    if g.get("numbering") == "rows_rtl":
        row, c = divmod(i, cols)
        return row, cols - 1 - c
    return divmod(i, cols)


def grid_number(g, row, col):
    """(row, column) -> its number, or None outside the group."""
    rows, cols = grid_size(g)
    if not (0 <= row < rows and 0 <= col < cols):
        return None
    numbering = g.get("numbering")
    if numbering == "columns":
        i = (cols - 1 - col) * rows + row
    elif numbering == "rows_rtl":
        i = row * cols + (cols - 1 - col)
    else:
        i = row * cols + col
    return i + g["start"] if 0 <= i < g["count"] else None


def _int_or_none(v, lo, hi):
    try:
        v = int(float(v))
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def replace_file(tmp, path, tries=10):
    """os.replace, retried for ~1 s: OneDrive / a virus scanner can hold the file briefly."""
    for i in range(tries):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.1)



def _lsq(pts, funcs):
    """Least squares: the x minimising sum (sum_j x_j * f_j(p) - p[2])^2 over the points
    p = (column, row, value). Normal equations, Gaussian elimination. None when the points
    can't decide it (e.g. all in one line)."""
    m = len(funcs)
    if len(pts) < m:
        return None
    ata = [[sum(f(p) * h(p) for p in pts) for h in funcs] for f in funcs]
    aty = [sum(f(p) * p[2] for p in pts) for f in funcs]
    for i in range(m):
        piv = max(range(i, m), key=lambda k: abs(ata[k][i]))
        if abs(ata[piv][i]) < 1e-9:
            return None
        ata[i], ata[piv] = ata[piv], ata[i]
        aty[i], aty[piv] = aty[piv], aty[i]
        for k in range(m):
            if k != i:
                f = ata[k][i] / ata[i][i]
                ata[k] = [x - f * y for x, y in zip(ata[k], ata[i])]
                aty[k] -= f * aty[i]
    return [aty[i] / ata[i][i] for i in range(m)]


N_TOKEN = "{n}"          # in a position name: the number chosen when the block runs


def _arc_n(r):
    """An ARC row 'hole {n}' (centrifuge_go_to_position_n): the hole chosen at run time."""
    return r.get("action") == "ARC" and N_TOKEN in str(r.get("steps") or "")


def uses_n(rows):
    """True if a sequence has a position with {n} (pick tube n, pick tip n, ...) or an ARC
    to 'hole {n}' (the centrifuge hole, user 2026-12-06)."""
    return any(N_TOKEN in str(r.get("position") or "") or _arc_n(r) for r in rows)


def apply_n(rows, n, store):
    """The rows with {n} replaced by the number n. Raises ValueError (readable) when n is
    missing or isn't a number of that group."""
    if not uses_n(rows):
        return [dict(r) for r in rows]
    if n in (None, ""):
        raise ValueError("this sequence uses {n} (a tube / tip / well number): choose N")
    try:
        n = int(n)
    except (TypeError, ValueError):
        raise ValueError(f"N must be a whole number, not '{n}'") from None
    for r in rows:
        if _arc_n(r):                                  # a centrifuge hole: 1..holes
            holes = ARCS.get(r.get("position"), {}).get("holes", 0)
            if not 1 <= n <= holes:
                raise ValueError(f"N = {n} is not a hole of '{r.get('position')}' (1-{holes})")
            continue
        name = str(r.get("position") or "")
        if N_TOKEN in name and store is not None:
            nums = store.n_numbers(name)
            if n not in nums:
                g, _ = store.n_group(name)
                raise ValueError(f"N = {n} is not a number of '{g or name}'"
                                 + (f" ({nums[0]}-{nums[-1]})" if nums else ""))
    return [dict(r, steps=str(r["steps"]).replace(N_TOKEN, str(n))) if _arc_n(r) else
            dict(r, position=str(r["position"]).replace(N_TOKEN, str(n)))
            if N_TOKEN in str(r.get("position") or "") else dict(r) for r in rows]

class PositionStore:
    def __init__(self, path=POSITIONS_FILE, example=POSITIONS_EXAMPLE):
        self.path = path
        self.example = example
        self.history_dir = os.path.join(os.path.dirname(os.path.abspath(path)), "positions_history")
        self.data: dict[str, list[list]] = {}          # axis -> [[name, pos, speed], ...]
        self.defaults: dict[str, dict] = {}            # axis -> {"home_speed", "move_speed"}
        self.groups: dict[str, dict] = {}              # gantry grids, see DEFAULT_GROUPS
        self.seeded: dict[str, list] = {}              # default names already offered per axis
        self.point_approach: dict[str, dict] = {}      # gantry point -> entry / leave offsets
        self.point_on: dict[str, list] = {}            # gantry point -> the kinds it HAS (ticked)
        self.axis_approach: dict[str, dict] = {}       # single axis -> {kinds, offsets} (AXIS_APPROACH)
        self.newly_seeded: set = set()                 # (axis, name) added in this load
        self.arcs: dict[str, dict] = {}                # ARCS name -> {clockwise, hole_after_index}
        # which hole is at the centrifuge's loading window (ARCS name -> 1..12 / None). NOT
        # saved: unknown at start, after a STOP during an ARC and after a disconnect
        self.rotor: dict = {}
        self.rotor_listeners = []
        self.camera_line = None     # the last CAMERA picture's result (not saved), see camera_target
        self.camera_surface = None  # the last CAMERA SURFACE: dict(surface_mm, max_depth, found)
        self.listeners = []
        self.load()

    # ---------------------------------------------------------------- file
    def load(self):
        self.data = {ax: [[n, p, s] for n, p, s in lst] for ax, lst in DEFAULT_POSITIONS.items()}
        self.defaults = {ax: dict(d) for ax, d in DEFAULT_SEQ_SPEEDS.items()}
        self.groups = {}
        self.arcs = {n: dict(clockwise=True, hole_after_index=1) for n in ARCS}
        self.seeded = {}
        self.point_approach = {}
        self.point_on = {}
        self.axis_approach = {}
        file_pa, file_pk, file_aa = {}, {}, {}
        renumbered = False
        src = self.path if os.path.exists(self.path) else self.example
        raw = None
        try:
            with open(src, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError, TypeError):
            pass                                       # neither file: the defaults in axes.py
        if isinstance(raw, dict):
            try:
                pos = raw.get("positions", raw if "defaults" not in raw else {})  # old file: no keys
                default_speed = {(ax, n): s for ax, lst in DEFAULT_POSITIONS.items()
                                 for n, _, s in lst}
                self.data = {ax.upper(): [[str(e["name"]), e.get("pos"),
                                           e["speed"] if "speed" in e    # old file: no speed yet
                                           else default_speed.get((ax.upper(), str(e["name"])))]
                                          for e in lst]
                             for ax, lst in pos.items()}
                for ax, d in raw.get("defaults", {}).items():
                    self.defaults.setdefault(ax.upper(), {}).update(
                        {k: d.get(k) for k in SPEED_KINDS if k in d})
                for name, g in raw.get("groups", {}).items():
                    self.groups[name] = cg = self._clean_group(name, g)
                    # the numbering is set in axes.py (DEFAULT_GROUPS): a file with another
                    # one is renumbered once (2026-12-04 columns, 2026-12-06 tip trays rows_rtl)
                    want = DEFAULT_GROUPS.get(name, {}).get("numbering", "rows")
                    if (isinstance(g, dict) and name in DEFAULT_GROUPS
                            and want != cg["numbering"]):
                        self._renumber(cg, want)
                        renumbered = True
                file_pa = raw.get("point_approach", {}) or {}
                file_pk = raw.get("point_kinds", {}) or {}
                file_aa = raw.get("axis_approach", {}) or {}
                for n, a in (raw.get("arcs") or {}).items():
                    if n in self.arcs and isinstance(a, dict):
                        self.arcs[n] = dict(clockwise=bool(a.get("clockwise", True)),
                                            hole_after_index=_int_or_none(
                                                a.get("hole_after_index"), 1,
                                                ARCS[n]["holes"]) or 1)
                # old file without "seeded": the names it has count as offered already
                self.seeded = {ax: list(v) for ax, v in raw.get("seeded", {}).items()}
                if "seeded" not in raw:
                    self.seeded = {ax: self.names(ax) for ax in self.data}
                self._to_mm(raw.get("units", {}))
            except (KeyError, TypeError, AttributeError):
                pass
        # renamed positions (e.g. "Gripper Open" -> "Open"): rename the entry, keep its value
        self.renamed = renumbered                      # renumbered groups: saved once
        for ax, ren in POSITION_RENAMES.items():
            for e in self.data.get(ax, []):
                if e[0] in ren and not self.has_simple(ax, ren[e[0]]):
                    e[0] = ren[e[0]]
                    self.renamed = True
            if ax in self.seeded:
                self.seeded[ax] = [ren.get(n, n) for n in self.seeded[ax]]
        # dropped gantry points: removed when empty on every axis (a taught one stays)
        for name in DROPPED_POINTS:
            if all(e[1] is None for ax in GANTRY_AXES for e in self.data.get(ax, [])
                   if e[0] == name):
                for ax in GANTRY_AXES:
                    if any(e[0] == name for e in self.data.get(ax, [])):
                        self.data[ax] = [e for e in self.data[ax] if e[0] != name]
                        self.renamed = True
                file_pa.pop(name, None)
                file_pk.pop(name, None)
        # the renamed points' entry / leave offsets go with them; the merged pipette
        # dismount point keeps only its "dismount" (user, 2026-12-03)
        point_ren = {o: n for ren in POSITION_RENAMES.values() for o, n in ren.items()}
        for old, new in point_ren.items():
            if old in file_pa and new not in file_pa:
                pa = dict(file_pa.pop(old))
                if new == "Pipette dismount position":
                    pa = {k: (v if k == "dismount" else {}) for k, v in pa.items()}
                file_pa[new] = pa
                self.renamed = True
            if old in file_pk and new not in file_pk:
                file_pk[new] = (["dismount"] if new == "Pipette dismount position"
                                else file_pk.pop(old))
                file_pk.pop(old, None)
        # default names this file has never offered are added once (a removed one stays gone)
        self.newly_seeded = set()
        for ax, lst in DEFAULT_POSITIONS.items():
            offered = self.seeded.setdefault(ax, [])
            for n, p, s in lst:
                if n not in offered:
                    offered.append(n)
                    if not self.has_simple(ax, n):
                        self.data.setdefault(ax, []).append([n, p, s])
                        self.newly_seeded.add((ax, n))
        for ax in POSITION_RENAMES:                    # renamed lists: the default order
            order = [n for n, _, _ in DEFAULT_POSITIONS.get(ax, [])]
            self.data[ax] = sorted(self.data.get(ax, []),
                                   key=lambda e: order.index(e[0]) if e[0] in order else len(order))
        for name, g in DEFAULT_GROUPS.items():
            if name not in self.groups:
                self.groups[name] = self._clean_group(name, g)
        # new kinds (NEW_GROUP_KINDS) are ticked once; "seeded" remembers it
        offered = self.seeded.setdefault(KINDS_SEEDED, [])
        for gname, kinds in NEW_GROUP_KINDS.items():
            g = self.groups.get(gname)
            for k in kinds:
                tag = f"{gname} | {k}"
                if g is None or tag in offered:
                    continue
                offered.append(tag)
                if k not in g["kinds"]:
                    g["kinds"] = [x for x in APPROACH_KINDS if x in g["kinds"] or x == k]
                    self.newly_seeded.add((KINDS_SEEDED, tag))
        for name in OLD_GROUPS:                        # replaced: drop it if nothing was taught
            g = self.groups.get(name)
            if g and name not in DEFAULT_GROUPS and not g["fix"] and not any(
                    v is not None for k in TEACH_KEYS for v in g[k].values()):
                del self.groups[name]
        # entry / leave offsets of points: the file's, else the defaults (a point whose
        # offsets were all cleared keeps them cleared)
        for name in {**POINT_APPROACH, **file_pa}:
            f = file_pa.get(name) if isinstance(file_pa.get(name), dict) else {}
            d = POINT_APPROACH.get(name, {})
            self.point_approach[name] = {k: {ax: ((f[k] if k in f else d.get(k)) or {}).get(ax)
                                             for ax in GANTRY_AXES} for k in APPROACH_KINDS}
        # which kinds each point HAS (ticked in the GUI). A file from before the tick boxes:
        # the kinds that have an offset (+0 counts), i.e. what it had then
        for name, pa in self.point_approach.items():
            if isinstance(file_pk.get(name), list):
                self.point_on[name] = [k for k in APPROACH_KINDS if k in file_pk[name]]
            else:
                self.point_on[name] = [k for k in APPROACH_KINDS
                                       if any(v is not None for v in pa[k].values())]
        # single-axis calculated positions (tray carrier): the file's, else the defaults
        for ax, d in AXIS_APPROACH.items():
            f = file_aa.get(ax) if isinstance(file_aa.get(ax), dict) else {}
            kinds = f["kinds"] if isinstance(f.get("kinds"), list) else d["kinds"]
            offs = f.get("offsets") if isinstance(f.get("offsets"), dict) else d["offsets"]
            self.axis_approach[ax] = dict(kinds=[k for k in APPROACH_KINDS if k in kinds],
                                          offsets={k: offs.get(k) for k in APPROACH_KINDS})
        # new positions that start from an old one's value + speed (tray carrier rework)
        for (ax, new), old in SEED_FROM.items():
            e, o = self._entry(ax, new), self._entry(ax, old)
            if (ax, new) in self.newly_seeded and e and o and e[1] is None:
                e[1], e[2] = o[1], o[2]
        # old positions that are gone for good (e.g. the carrier's "Tray k position 1 / 2")
        for ax, names in DROPPED_AXIS_POSITIONS.items():
            before = len(self.data.get(ax, []))
            self.data[ax] = [e for e in self.data.get(ax, []) if e[0] not in names]
            if len(self.data[ax]) != before:
                self.renamed = True              # -> saved once in the new form

    def _to_mm(self, file_units):
        """Gantry axes are stored in mm (and mm/s) since 2026-12-02. Values from a file that
        doesn't say so yet were steps: convert them once."""
        def conv(ax, v):
            return None if v is None else units.from_steps(ax, float(v))
        for ax in STEPS_PER_MM:
            if file_units.get(ax) == "mm":
                continue
            for e in self.data.get(ax, []):
                e[1], e[2] = conv(ax, e[1]), conv(ax, e[2])
            for k, v in list(self.defaults.get(ax, {}).items()):
                self.defaults[ax][k] = conv(ax, v)
            for g in self.groups.values():
                for key in TEACH_KEYS:
                    if g[key].get(ax) is not None:
                        g[key][ax] = conv(ax, g[key][ax])
                for fix in g["fix"].values():
                    if fix.get(ax) is not None:
                        fix[ax] = conv(ax, fix[ax])

    @staticmethod
    def _clean_group(name, g):
        dflt = DEFAULT_GROUPS.get(name, {})
        out = dict(count=int(g.get("count", dflt.get("count", 1))),
                   per_row=max(1, int(g.get("per_row", dflt.get("per_row", 1)))),
                   start=max(1, int(g.get("start", dflt.get("start", 1)))),
                   numbering=g.get("numbering") if g.get("numbering") in NUMBERINGS else "rows")
        for key in TEACH_KEYS:
            out[key] = {ax: g.get(key, {}).get(ax) for ax in GANTRY_AXES}
        out["fix"] = {str(k): {ax: v.get(ax) for ax in GANTRY_AXES}
                      for k, v in g.get("fix", {}).items()}
        # entry / leave offsets (mm); a file without them gets the defaults of axes.py
        # per kind: the file's if it has that kind, else the default (a new kind, e.g.
        # "release", reaches an existing file; a kind cleared in the GUI stays cleared)
        fa, da = g.get("approach") or {}, dflt.get("approach", {})
        # a group that never had any calculated position (nothing ticked, no offset) gets the
        # defaults of axes.py, e.g. the final tray's entry / release (2026-12-03)
        if (da and not g.get("kinds") and
                not any(v is not None for d in fa.values() if isinstance(d, dict)
                        for v in d.values())):
            fa, g = {}, {k: v for k, v in g.items() if k != "kinds"}
        out["approach"] = {kind: {ax: (fa[kind] if kind in fa else da.get(kind, {}) or {}).get(ax)
                                  for ax in GANTRY_AXES} for kind in APPROACH_KINDS}
        # the kinds the group HAS (ticked); old files: the ones with an offset
        if isinstance(g.get("kinds"), list):
            out["kinds"] = [k for k in APPROACH_KINDS if k in g["kinds"]]
        else:
            out["kinds"] = [k for k in APPROACH_KINDS
                            if any(v is not None for v in out["approach"][k].values())]
        return out

    @staticmethod
    def _renumber(g, numbering):
        """Switch a group to another numbering: the corrections ("fix", stored by number) move
        to the new number of the same cell. Teach points are cells: they stay as they are."""
        cells = {grid_cell(g, int(n)): v for n, v in g["fix"].items() if str(n).isdigit()}
        g["numbering"] = numbering
        g["fix"] = {str(grid_number(g, *rc)): v for rc, v in cells.items()
                    if grid_number(g, *rc) is not None}

    def save(self):
        out = {"positions": {ax: [{"name": n, "pos": p, "speed": s} for n, p, s in lst]
                             for ax, lst in self.data.items()},
               "defaults": self.defaults,
               "groups": self.groups,
               "seeded": self.seeded,
               "point_approach": self.point_approach,
               "point_kinds": self.point_on,
               "axis_approach": self.axis_approach,
               "arcs": self.arcs,
               "units": {ax: "mm" for ax in STEPS_PER_MM}}      # gantry values are mm(/s)
        self._write_text(json.dumps(out, indent=2))

    # ---------------------------------------------------------------- history / undo
    def _write_text(self, text, note=""):
        """Write positions.json; the version it replaces goes to the history first. Nothing
        happens when the content is the same."""
        old = None
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    old = f.read()
            except OSError:
                old = None
        if old == text:
            return
        if old:
            self._archive(old, note)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        replace_file(tmp, self.path)

    def _archive(self, text, note=""):
        try:
            os.makedirs(self.history_dir, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
            name = f"positions_{stamp}{'_' + note if note else ''}.json"
            with open(os.path.join(self.history_dir, name), "w", encoding="utf-8") as f:
                f.write(text)
            old = self.history()
            for path, _, _ in old[HISTORY_KEEP:]:
                os.remove(path)
        except OSError:
            pass                                       # history is a help, never a blocker

    def history(self):
        """[(path, time text, note)] of the saved earlier versions, newest first."""
        if not os.path.isdir(self.history_dir):
            return []
        out = []
        for name in sorted(os.listdir(self.history_dir), reverse=True):
            if name.startswith("positions_") and name.endswith(".json"):
                stem = name[len("positions_"):-len(".json")]
                parts = stem.split("_", 1)
                d, t = parts[0].split("-")[:2]
                when = f"{d[6:8]}-{d[4:6]}-{d[:4]} {t[:2]}:{t[2:4]}:{t[4:6]}"
                out.append((os.path.join(self.history_dir, name), when,
                            parts[1] if len(parts) > 1 else ""))
        return out

    def changes_to(self, path):
        """What restoring that version would change: ["name (axis): now -> then", ...]."""
        with open(path, encoding="utf-8") as f:
            then = _flatten(json.load(f))
        with open(self.path, encoding="utf-8") as f:
            now = _flatten(json.load(f))
        out = []
        for k in sorted(set(now) | set(then)):
            a, b = now.get(k), then.get(k)
            if a != b:
                out.append(f"{k}:  {_v(a)} → {_v(b)}")
        return out

    def undo(self):
        """Go back ONE change: the newest saved version from a normal change (not one kept by
        an undo / restore). It's then removed, so the next undo goes one further back; the
        version from before the undo is kept (History can bring it back = redo).
        Returns the list of changes, or None when there is nothing to undo."""
        for path, _, note in self.history():
            if note:
                continue
            changes = self.changes_to(path)
            if not changes:                            # the same as now: skip it
                os.remove(path)
                continue
            self.restore(path, note="before-undo")
            try:
                os.remove(path)
            except OSError:
                pass
            return changes
        return None

    def restore(self, path, note="before-restore"):
        """Make that earlier version the current one (the current one goes to the history,
        so a restore can be undone the same way)."""
        with open(path, encoding="utf-8") as f:
            text = f.read()
        json.loads(text)                               # a broken file is refused here
        self._write_text(text, note=note)
        self.load()
        if self.newly_seeded or self.renamed:
            self.save()
        for fn in list(self.listeners):
            fn()

    def changed(self):
        self.save()
        for fn in list(self.listeners):
            fn()

    # ---------------------------------------------------------------- names
    def names(self, axis):
        """The plain named positions of an axis (not the numbered groups)."""
        return [e[0] for e in self.data.get(axis, [])]

    def has_simple(self, axis, name):
        return name in self.names(axis)

    def group_names(self, axis):
        """Numbered groups that give this axis a value (the gantry axes)."""
        return list(self.groups) if axis in GANTRY_AXES else []

    def split_group(self, name):
        """'Tray tube position 17' -> ('Tray tube position', 17) if that group and number
        exist, else None. An alias (GROUP_ALIASES) gives the real group: 'Pipette tip 105' ->
        ('Pipette tip tray 2', 105)."""
        head, _, num = str(name).rpartition(" ")
        if not num.isdigit():
            return None
        for gname in ([head] if head in self.groups else GROUP_ALIASES.get(head, [])):
            g = self.groups.get(gname)
            if g and g["start"] <= int(num) < g["start"] + g["count"]:
                return gname, int(num)
        return None

    def is_group(self, name):
        """A numbered group or an alias of several (GROUP_ALIASES)."""
        return name in self.groups or bool(self._alias(name))

    def _alias(self, name):
        """The real groups of an alias (only those that exist), else []."""
        if name in self.groups:
            return []
        return [g for g in GROUP_ALIASES.get(name, []) if g in self.groups]

    def alias_names(self, axis):
        """Aliases that give this axis a value (the gantry axes)."""
        return [a for a in GROUP_ALIASES if axis in GANTRY_AXES and self._alias(a)]

    def numbers(self, group):
        """The numbers of a group (Pipette tip tray 2: 97..192), or of an alias (all of its
        groups: Pipette tip = 1..192)."""
        if group not in self.groups and self._alias(group):
            return [n for g in self._alias(group) for n in self.numbers(g)]
        g = self.groups[group]
        return range(g["start"], g["start"] + g["count"])

    # ---- {n}: the number is chosen when the block runs (Main Control row / the N box)
    def n_group(self, name):
        """'Tray tube position {n} entry' -> ('Tray tube position', 'entry'); no {n} or not a
        group -> (None, None)."""
        head, sep, tail = str(name).partition(" " + N_TOKEN)
        if not sep or not self.is_group(head) or tail not in [""] + [f" {k}" for k in APPROACH_KINDS]:
            return None, None
        return head, (tail.strip() or None)

    def n_numbers(self, name):
        """The numbers N can be for a {n} name (empty: not a usable {n} name)."""
        if name == f"{CAMERA_SIP} {N_TOKEN}":
            return list(range(1, MAX_SIPS + 1))
        g, _ = self.n_group(name)
        return list(self.numbers(g)) if g else []

    # ---- entry / leave of gantry POINTS
    # ---- calculated positions of a single axis (tray carrier: Tray k position entry / leave)
    def axis_kinds(self, axis, name):
        """The entry / leave kinds a single-axis position has (only names in AXIS_APPROACH)."""
        aa = self.axis_approach.get(axis)
        if not aa or name not in AXIS_APPROACH[axis]["names"]:
            return []
        return list(aa["kinds"])

    def set_axis_approach(self, axis, kinds, offsets):
        self.axis_approach[axis] = dict(kinds=[k for k in APPROACH_KINDS if k in kinds],
                                        offsets={k: offsets.get(k) for k in APPROACH_KINDS})
        self.changed()

    def _split_axis(self, axis, name):
        """'Tray 2 position entry' -> ('Tray 2 position', 'entry') if that kind is ticked."""
        head, _, last = str(name).rpartition(" ")
        if last in APPROACH_KINDS and last in self.axis_kinds(axis, head) \
                and self.has_simple(axis, head):
            return head, last
        return None

    def point_kinds(self, name):
        """The calculated positions (entry / leave / release / dismount) a point HAS."""
        return list(self.point_on.get(name, []))

    def set_point_kinds(self, name, kinds):
        """Tick a point's kinds on / off (their offsets are kept for when it's on again)."""
        self.point_approach.setdefault(name, {k: {ax: None for ax in GANTRY_AXES}
                                              for k in APPROACH_KINDS})
        self.point_on[name] = [k for k in APPROACH_KINDS if k in kinds]
        self.changed()

    def set_point_approach(self, name, kind, values: dict):
        self.point_approach.setdefault(name, {k: {ax: None for ax in GANTRY_AXES}
                                              for k in APPROACH_KINDS})
        self.point_approach[name][kind] = {ax: values.get(ax) for ax in GANTRY_AXES}
        self.changed()

    def _split_point(self, axis, name):
        """'Centrifuge mounting position entry' -> ('Centrifuge mounting position', 'entry')
        if that gantry point has that kind, else None."""
        head, _, last = str(name).rpartition(" ")
        if last in APPROACH_KINDS and axis in GANTRY_AXES and self.has_simple(axis, head) \
                and last in self.point_kinds(head):
            return head, last
        return None

    def split_name(self, name):
        """'Tray tube position 17 entry' -> ('Tray tube position', 17, 'entry'); a plain
        group number -> (group, n, None); not a group name (or an approach the group doesn't
        have) -> None."""
        head, _, last = str(name).rpartition(" ")
        if last in APPROACH_KINDS:
            sg = self.split_group(head)
            return (sg[0], sg[1], last) if sg and self.has_approach(sg[0], last) else None
        sg = self.split_group(name)
        return (sg[0], sg[1], None) if sg else None

    def has_approach(self, group, kind):
        """True if the group HAS that calculated position (ticked); an alias: all of its
        groups have it."""
        if group not in self.groups and self._alias(group):
            return all(self.has_approach(g, kind) for g in self._alias(group))
        return kind in self.groups.get(group, {}).get("kinds", [])

    def set_group_kinds(self, group, kinds):
        self.groups[group]["kinds"] = [k for k in APPROACH_KINDS if k in kinds]
        self.changed()

    def approach_kinds(self, group):
        return [k for k in APPROACH_KINDS if self.has_approach(group, k)]

    def set_approach(self, group, kind, values: dict):
        """values: {axis: offset mm or None}."""
        self.groups[group]["approach"][kind] = {ax: values.get(ax) for ax in GANTRY_AXES}
        self.changed()

    def approach_value(self, group, n, kind, axis):
        """Number n's entry / leave point for one axis: its own value + the offset (none =
        the same as the number). None if the number isn't known yet."""
        base = self.group_value(group, n, axis)
        if base is None:
            return None
        off = self.groups[group]["approach"][kind].get(axis)
        return base if off is None else round(base + off, 3)

    @staticmethod
    def canonical(axis, name):
        """An old (renamed) position name -> its new name ("Gripper Open" -> "Open")."""
        return canonical_name(axis, name)

    def has(self, axis, name):
        name = self.canonical(axis, name)
        if self.has_simple(axis, name) or self._split_point(axis, name) \
                or self._split_axis(axis, name):
            return True
        if self.catch_arc(name) and axis in ("X", "Y", "Z2"):
            return True
        if name == CAMERA_DEPTH and axis in CAMERA_DEPTH_AXES:
            return True
        if self.sip_number(name) is not None and axis in CAMERA_DEPTH_AXES:
            return True
        return axis in GANTRY_AXES and self.split_name(name) is not None

    def _entry(self, axis, name):
        for e in self.data.get(axis, []):
            if e[0] == name:
                return e
        return None

    def get(self, axis, name):
        """The position in steps (servo: degrees), or None if unknown or not set."""
        name = self.canonical(axis, name)
        e = self._entry(axis, name)
        if e:
            return e[1]
        sa = self._split_axis(axis, name)
        if sa:                                         # a single axis' entry / leave
            base = self._entry(axis, sa[0])[1]
            off = self.axis_approach[axis]["offsets"].get(sa[1])
            if base is None:
                return None
            v = base if off is None else base + off
            return round(v, 3) if units.is_mm(axis) else int(round(v))
        sp = self._split_point(axis, name)
        if sp:                                         # a point's entry / leave
            base = self._entry(axis, sp[0])[1]
            off = self.point_approach[sp[0]][sp[1]].get(axis)
            return None if base is None else (base if off is None else round(base + off, 3))
        if name == CAMERA_DEPTH:                        # from the last camera picture
            c = self.camera_line
            return None if c is None else c.get(axis)
        k = self.sip_number(name)
        if k is not None:                               # a sip below the liquid's surface
            t = self.sip_target(k)
            return None if t is None else t.get(axis)
        arc = self.catch_arc(name)
        if arc:
            p = self.catch_point(arc)
            return None if p is None else p.get(axis)
        sg = self.split_name(name) if axis in GANTRY_AXES else None
        if not sg:
            return None
        g, n, kind = sg
        return self.approach_value(g, n, kind, axis) if kind else self.group_value(g, n, axis)

    def get_speed(self, axis, name):
        name = self.canonical(axis, name)
        sa = self._split_axis(axis, name)
        if sa:                                         # entry / leave: the position's speed
            name = sa[0]
        e = self._entry(axis, name)
        return e[2] if e else None                     # groups: the axis' default move speed

    def set(self, axis, name, pos, speed=None, keep_speed=False):
        e = self._entry(axis, name)
        if e is None:
            raise KeyError(name)
        e[1] = pos
        if not keep_speed:
            e[2] = speed
        self.changed()

    def add(self, axis, name, pos, speed=None):
        if self.has(axis, name):
            raise ValueError(f"'{name}' already exists for {axis}")
        if self.split_name(name) or name in self.groups or self._split_point(axis, name):
            raise ValueError(f"'{name}' clashes with a numbered group name")
        self.data.setdefault(axis, []).append([name, pos, speed])
        self.changed()

    def remove(self, axis, name):
        self.data[axis] = [e for e in self.data.get(axis, []) if e[0] != name]
        self.changed()

    def is_calculated(self, name):
        """Calculated when a row runs (not taught): the rotor catch, the camera depth."""
        return (bool(self.catch_arc(name)) or name == CAMERA_DEPTH
                or self.sip_number(name) is not None)

    # ---------------------------------------------------------------- the camera's liquid line
    def camera_target(self, depth_mm, margin_mm, max_depth_mm):
        """Where the pipette goes for a line `depth_mm` from the top of the tube (user,
        2026-12-07): from 'Camera pipetting zero' (the tip at the tube entrance) along the
        tube, the direction = from the zero's entry to the zero (the 45 degree line), by
        d = depth - margin, kept within 0..max depth. Returns dict(X, Y, Z1, d_mm).
        Raises ValueError (readable) when the zero or its entry isn't taught."""
        zero = {ax: self.get(ax, CAMERA_ZERO) for ax in CAMERA_DEPTH_AXES}
        ent = {ax: self.get(ax, f"{CAMERA_ZERO} entry") for ax in ("X", "Z1")}
        if None in zero.values():
            raise ValueError(f"'{CAMERA_ZERO}' X / Y / Z1 is not set (Positions tab)")
        if None in ent.values():
            raise ValueError(f"'{CAMERA_ZERO} entry' is not set (tick entry, give its "
                             "offsets on the Positions tab)")
        dx, dz = zero["X"] - ent["X"], zero["Z1"] - ent["Z1"]
        length = math.hypot(dx, dz)
        if length < 1:
            raise ValueError(f"'{CAMERA_ZERO}' and its entry are at the same place: no "
                             "direction into the tube")
        d = min(max(depth_mm - margin_mm, 0.0), max_depth_mm)
        return {"X": round(zero["X"] + d * dx / length, 3), "Y": zero["Y"],
                "Z1": round(zero["Z1"] + d * dz / length, 3), "d_mm": round(d, 2)}

    # ---- stepwise sips (the pipette tip analysis show, user 2026-12-07)
    @staticmethod
    def sip_number(name):
        """'Camera sip 3' -> 3 (1..MAX_SIPS), else None."""
        head, _, num = str(name).rpartition(" ")
        if head != CAMERA_SIP or not num.isdigit():
            return None
        k = int(num)
        return k if 1 <= k <= MAX_SIPS else None

    def sip_depth(self, k):
        """mm into the tube (from the zero) of sip k, or None: no CAMERA SURFACE yet, or
        deeper than the max depth."""
        s = self.camera_surface
        if not s:
            return None
        d = s["surface_mm"] + SIP_STEP_MM * k
        return d if d <= s["max_depth"] + 1e-9 else None

    def sip_target(self, k):
        d = self.sip_depth(k)
        if d is None:
            return None
        try:
            return self.camera_target(d, 0.0, d)
        except ValueError:
            return None

    def sip_too_deep(self, k):
        """IF TOO_DEEP in Main Control: sip k can't be done (deeper than max / no surface)."""
        return self.sip_depth(k) is None

    def set_camera_surface(self, result):
        self.camera_surface = result

    def camera_default(self):
        """The default pipetting place (no clear line): 'Camera pipetting position'."""
        out = {ax: self.get(ax, CAMERA_DEFAULT) for ax in CAMERA_DEPTH_AXES}
        if None in out.values():
            raise ValueError(f"'{CAMERA_DEFAULT}' X / Y / Z1 is not set (Positions tab)")
        return out

    def set_camera_line(self, result):
        self.camera_line = result

    # ---------------------------------------------------------------- arcs (centrifuge rotor)
    def catch_arc(self, name):
        """'Centrifuge rotor catch' -> 'Centrifuge rotor' (its ARCS name), else None."""
        return next((n for n, a in ARCS.items() if a["catch"] == name), None)

    def arc_geometry(self, arc):
        """(centre x, centre y, radius, start angle in degrees, rod Z2) in mm from the two
        taught points. Raises ValueError with a readable reason."""
        a = ARCS[arc]
        cx, cy = (self.get(ax, a["centre"]) for ax in ("X", "Y"))
        sx, sy, z2 = (self.get(ax, a["start"]) for ax in ("X", "Y", "Z2"))
        if None in (cx, cy):
            raise ValueError(f"'{a['centre']}' X / Y is not set (Positions tab)")
        if None in (sx, sy, z2):
            raise ValueError(f"'{a['start']}' X / Y / Z2 is not set (Positions tab)")
        r = math.hypot(sx - cx, sy - cy)
        if r < 1:
            raise ValueError(f"'{a['start']}' is on the centre: no circle")
        return cx, cy, r, math.degrees(math.atan2(sy - cy, sx - cx)), z2

    def arc_dir(self, arc):
        """-1 = clockwise (the previous group's default), +1 = counter-clockwise."""
        return -1 if self.arcs.get(arc, {}).get("clockwise", True) else 1

    def hole_after_index(self, arc):
        return self.arcs.get(arc, {}).get("hole_after_index", 1)

    def set_arc_settings(self, arc, clockwise, hole_after_index):
        self.arcs[arc] = dict(clockwise=bool(clockwise), hole_after_index=int(hole_after_index))
        self.set_rotor(arc, None)               # the meaning of the hole numbers changed
        self.changed()

    def catch_angle(self, arc, hole):
        """Where the rotor's catch is (degrees) while `hole` is at the window."""
        _, _, _, a0, _ = self.arc_geometry(arc)
        holes = ARCS[arc]["holes"]
        turned = (hole - self.hole_after_index(arc)) % holes
        return a0 + self.arc_dir(arc) * turned * 360.0 / holes

    def catch_point(self, arc):
        """{X, Y, Z2} of the catch now (mm), or None (rotor unknown / circle not taught)."""
        hole = self.rotor.get(arc)
        if hole is None:
            return None
        try:
            cx, cy, r, _, z2 = self.arc_geometry(arc)
            ang = math.radians(self.catch_angle(arc, hole))
        except ValueError:
            return None
        return {"X": round(cx + r * math.cos(ang), 3), "Y": round(cy + r * math.sin(ang), 3),
                "Z2": z2}

    def set_rotor(self, arc, hole):
        """Which hole is at the window now (None = unknown); tells the rotor listeners."""
        if self.rotor.get(arc) != hole:
            self.rotor[arc] = hole
            for fn in list(self.rotor_listeners):
                fn()

    # ---------------------------------------------------------------- groups (grids)
    def group_value(self, group, n, axis):
        """Value of number n of a group for one axis: the hand correction if there is one,
        else its taught value (a teach number), else calculated (group_calc)."""
        fixed = self.groups[group]["fix"].get(str(n), {}).get(axis)
        return fixed if fixed is not None else self.group_calc(group, n, axis)

    def group_calc(self, group, n, axis):
        """Number n without its hand correction: the taught value if n is a teach number,
        else the best-fit straight grid through the taught numbers:
            value = a + column * b + row * d          (least squares, per axis)
        With only the 3 numbers of corner A that is exactly number 1 + column * (number 2 -
        number 1) + row * (row 2 start - number 1). With corner B taught too, the column /
        row steps come from the whole rack, so small teaching errors don't add up."""
        g = self.groups[group]
        for key, num in self.teach_map(group).items():
            if num == n and g[key].get(axis) is not None:
                return g[key][axis]
        row, col = grid_cell(g, n)
        v = self._bilinear(group, row, col, axis)
        if v is not None:
            return round(v, 3) if units.is_mm(axis) else int(round(v))
        fit = self._group_fit(group, axis)
        if fit is None:
            return None
        a, b, d, cols, rows = fit
        if (b is None and col not in cols) or (d is None and row not in rows):
            return None                            # that direction isn't taught yet
        v = a + (b or 0) * col + (d or 0) * row
        return round(v, 3) if units.is_mm(axis) else int(round(v))

    def corners_taught(self, group, axis):
        """True when all 4 corners have a value for this axis (and the grid is a full
        rectangle of at least 2 x 2): then the grid is bilinear through the corners."""
        g = self.groups[group]
        rows, cols = grid_size(g)
        return (rows >= 2 and cols >= 2 and rows * cols == g["count"]
                and all(g[k].get(axis) is not None for k in CORNER_KEYS))

    def _bilinear(self, group, row, col, axis):
        """With all 4 corners taught: the value at (row, col) on the bilinear surface
        a + b*col + c*row + d*col*row (a skewed or tilted rack fits too). Through the 4
        corners only it is exact at every corner; with more taught points (the tip trays'
        corner neighbours) it is the least-squares surface through all of them, so one
        slightly-off teach matters less. Else None."""
        coef = self._bilinear_fit(group, axis)
        if coef is None:
            return None
        a, b, c, d = coef
        return a + b * col + c * row + d * col * row

    def _bilinear_fit(self, group, axis):
        """(a, b, c, d) of the bilinear surface (see _bilinear), or None."""
        if not self.corners_taught(group, axis):
            return None
        return _lsq(self._group_points(group, axis),
                    [lambda p: 1.0, lambda p: p[0], lambda p: p[1], lambda p: p[0] * p[1]])

    def _teach_cells(self, group):
        """{teach key: (row, column)}: the 4 corners, then the older extra points that hold
        a value. A cell is used once (a small group: the corner wins)."""
        g = self.groups[group]
        rows, cols = grid_size(g)
        n = g["count"]
        nb = bool(DEFAULT_GROUPS.get(group, {}).get("neighbours"))
        # in row order (1-based) -> cell, the same cells as before the new numbering
        order = (("p1", 1), ("c_tr", cols), ("c_bl", (rows - 1) * cols + 1), ("q1", n),
                 ("p2", 2), ("row2", cols + 1), ("q2", n - 1), ("qrow", n - cols),
                 ("tr_h", cols - 1), ("tr_v", 2 * cols),
                 ("bl_h", (rows - 1) * cols + 2), ("bl_v", (rows - 2) * cols + 1))
        out, used = {}, set()
        for key, idx in order:
            shown = key in CORNER_KEYS or (nb and key in NEIGHBOUR_KEYS)
            if not shown and not any(v is not None for v in g[key].values()):
                continue
            if 1 <= idx <= n and idx not in used:
                out[key] = divmod(idx - 1, cols)
                used.add(idx)
        return out

    def _group_points(self, group, axis):
        """[(column, row, value)] of the taught cells that have a value for this axis."""
        g = self.groups[group]
        pts = []
        for key, (row, col) in self._teach_cells(group).items():
            v = g[key].get(axis)
            if v is not None:
                pts.append((col, row, float(v)))
        return pts

    def _group_fit(self, group, axis):
        """Least-squares a + b*col + d*row through the taught points, or None. b / d are None
        when all taught points share one column / one row (that step can't be known)."""
        pts = self._group_points(group, axis)
        if not pts:
            return None
        cols = {p[0] for p in pts}
        rows = {p[1] for p in pts}
        use = [lambda p: 1.0]
        if len(cols) > 1:
            use.append(lambda p: float(p[0]))
        if len(rows) > 1:
            use.append(lambda p: float(p[1]))
        x = _lsq(pts, use)
        if x is None:
            return None                            # e.g. only points on one diagonal
        a = x[0]
        b = x[1] if len(cols) > 1 else None
        d = x[-1] if len(rows) > 1 else None
        return a, b, d, cols, rows

    def group_misfit(self, group, axis):
        """How far the taught numbers lie from the best-fit grid (largest, in the axis' unit);
        None with 3 or fewer points (they always fit exactly)."""
        pts = self._group_points(group, axis)
        if self.corners_taught(group, axis):          # the bilinear surface
            coef = self._bilinear_fit(group, axis)
            if coef is None or len(pts) <= 4:
                return None                           # 4 corners: exact
            a, b, c, d = coef
            return max(abs(a + b * x + c * y + d * x * y - v) for x, y, v in pts)
        fit = self._group_fit(group, axis)
        if fit is None or len(pts) <= 3:
            return None
        a, b, d, _, _ = fit
        return max(abs(a + (b or 0) * c + (d or 0) * r - v) for c, r, v in pts)

    def teach_map(self, group):
        """{teach key: its number in the group's numbering} (the 4 corners + older extra
        points that hold a value)."""
        g = self.groups[group]
        return {key: grid_number(g, *rc) for key, rc in self._teach_cells(group).items()}

    def set_teach(self, group, key, values: dict):
        self.groups[group][key] = {ax: values.get(ax) for ax in GANTRY_AXES}
        self.changed()

    def set_fix(self, group, n, values):
        """values None = remove the correction of number n."""
        if values is None:
            self.groups[group]["fix"].pop(str(n), None)
        else:
            self.groups[group]["fix"][str(n)] = {ax: values.get(ax) for ax in GANTRY_AXES}
        self.changed()

    def set_per_row(self, group, per_row):
        self.groups[group]["per_row"] = max(1, int(per_row))
        self.changed()

    def import_previous(self):
        """Fill EMPTY gantry values from the previous group's calibration (PREVIOUS_GROUP_* in
        axes.py). A value that is already set is never changed. Returns (filled, new_points)."""
        filled, new_points = 0, []
        for name, vals in PREVIOUS_GROUP_POINTS.items():
            if not any(self.has_simple(ax, name) for ax in GANTRY_AXES):
                new_points.append(name)
            for ax in GANTRY_AXES:                       # a point exists on all four axes
                e = self._entry(ax, name)
                if e is None:
                    e = [name, None, None]
                    self.data.setdefault(ax, []).append(e)
                if e[1] is None and vals.get(ax) is not None:
                    e[1] = vals[ax]
                    filled += 1
        for group, teach in PREVIOUS_GROUP_TEACH.items():
            g = self.groups.get(group)
            if not g:
                continue
            for key, vals in teach.items():
                for ax, v in vals.items():
                    if g[key].get(ax) is None:
                        g[key][ax] = v
                        filled += 1
        self.changed()
        return filled, new_points

    # ---------------------------------------------------------------- default speeds
    def get_default(self, axis, kind):
        return self.defaults.get(axis, {}).get(kind)

    def set_default(self, axis, kind, value):
        if self.get_default(axis, kind) != value:
            self.defaults.setdefault(axis, {})[kind] = value
            self.changed()


def _v(v):
    return "–" if v is None else (f"{v:g}" if isinstance(v, float) else str(v))


def _flatten(d):
    """positions.json -> {readable name: value}, to show what differs between versions."""
    out = {}
    for ax, lst in (d.get("positions") or {}).items():
        for e in lst:
            out[f"{e.get('name')} ({ax})"] = e.get("pos")
            if e.get("speed") is not None:
                out[f"{e.get('name')} ({ax}) speed"] = e.get("speed")
    for ax, kinds in (d.get("defaults") or {}).items():
        for k, v in (kinds or {}).items():
            out[f"default {k.replace('_', ' ')} ({ax})"] = v
    for g, gd in (d.get("groups") or {}).items():
        out[f"{g}: per row"] = gd.get("per_row")
        out[f"{g}: numbering"] = gd.get("numbering", "rows")
        for key in TEACH_KEYS:
            for ax, v in (gd.get(key) or {}).items():
                out[f"{g}: taught {key} ({ax})"] = v
        for n, fix in (gd.get("fix") or {}).items():
            for ax, v in (fix or {}).items():
                out[f"{g} {n}: correction ({ax})"] = v
        for kind, offs in (gd.get("approach") or {}).items():
            for ax, v in (offs or {}).items():
                out[f"{g}: {kind} offset ({ax})"] = v
    for g, gd in (d.get("groups") or {}).items():
        if isinstance(gd.get("kinds"), list):
            out[f"{g}: has"] = " + ".join(gd["kinds"]) or "nothing"
    for ax, aa in (d.get("axis_approach") or {}).items():
        out[f"{ax}: has"] = " + ".join(aa.get("kinds") or []) or "nothing"
        for k, v in (aa.get("offsets") or {}).items():
            if v is not None:
                out[f"{ax}: {k} offset"] = v
    for name, kinds in (d.get("point_kinds") or {}).items():
        out[f"{name}: has"] = " + ".join(kinds) or "nothing"
    for name, kinds in (d.get("point_approach") or {}).items():
        for kind, offs in (kinds or {}).items():
            for ax, v in (offs or {}).items():
                out[f"{name}: {kind} offset ({ax})"] = v
    return {k: v for k, v in out.items() if v is not None}


def _find_panel(app, axis):
    return app.panels.get(axis)


def _title(axis):
    return (AXES.get(axis) or SERVOS.get(axis) or {"title": axis})["title"]


def _limits(axis):
    """Allowed values: mm or steps for an axis, degrees for a servo."""
    if axis in SERVOS:
        return SERVOS[axis]["min"], SERVOS[axis]["max"]
    return -units.pos_limit(axis), units.pos_limit(axis)


def _num(axis, text, lo, hi):
    """A typed number in the axis' unit (float for mm axes), or None if invalid."""
    v = units.number(axis, text) if axis not in SERVOS else _int_or_none(text, lo, hi)
    return v if v is not None and lo - 1e-9 <= v <= hi + 1e-9 else None


def current_value(app, axis):
    """Where an axis (mm / steps) or servo (degrees) is now, or None."""
    if axis in SERVOS:
        p = app.servo_panels.get(axis)
        txt = p.pos_var.get().rstrip("°") if p else ""
        try:
            return int(float(txt))
        except ValueError:
            return None
    p = _find_panel(app, axis)
    return units.from_steps(axis, p.pos_steps) if p else None


def send_goto(app, axis, pos, speed=None):
    """Drive an axis (at speed / its default move speed / its panel speed) or a servo there.
    pos and speed are in the axis' unit (mm, mm/s for the gantry)."""
    if axis in SERVOS:
        return app.send(f"{axis} {pos}")
    speed = speed or app.positions.get_default(axis, "move_speed")
    if speed:
        app.send(f"{axis} V {max(1, units.to_sps(axis, speed))}")
    elif not app.panels[axis].apply_speed():
        return False
    return app.send(f"{axis} G {units.to_steps(axis, pos)}")


def send_goto_together(app, targets):
    """Positions tab "Go to": drive several gantry axes so they ARRIVE AT THE SAME TIME
    (a straight line). Each axis' own speed (default move speed, else its panel speed) is
    its limit: the axis that needs longest sets the time, the others are slowed down.
    targets: {axis: position in the axis' unit}. Returns the speeds used (unit/s)."""
    from sequence import plan_sync              # here: sequence imports axes / units only
    items, axes = [], []
    for ax, pos in targets.items():
        sp = app.positions.get_default(ax, "move_speed") or units.number(
            ax, app.panels[ax].speed_var.get())
        if not units.speed_ok(ax, sp):
            messagebox.showwarning("Go to", f"Check the speed of {ax} (its panel).")
            return None
        dist = abs(units.to_steps(ax, pos) - app.panels[ax].pos_steps)
        items.append(dict(dist=dist, lead=units.to_sps(ax, sp), dflt=None))
        axes.append(ax)
    used = {}
    for ax, it, sps in zip(axes, items, plan_sync(items)):
        sps = sps or it["lead"]                  # already there: its own speed (no move)
        app.send(f"{ax} V {max(1, sps)}")
        app.send(f"{ax} G {units.to_steps(ax, targets[ax])}")
        used[ax] = sps / units.spm(ax)
    return used


class SpeedsPanel(ttk.LabelFrame):
    """Default speeds per axis for sequence rows whose speed is 'auto'."""

    def __init__(self, parent, app, axes):
        super().__init__(parent, text="Default speeds  (sequence rows with 'default speed' / "
                                      "auto, and Go to)", padding=6)
        self.app = app
        self.store = app.positions
        pad = {"padx": 4, "pady": 2}
        # axes as COLUMNS, kinds as rows: a compact table that never gets cut off.
        # The "Wait -> collect" row only on pages with such an axis.
        kinds = [k for k in SPEED_KINDS
                 if k != "collect_speed" or any(a in COLLECT_SPEED_AXES for a in axes)]
        heads = {"home_speed": "Home (HOME rows)", "move_speed": "Move (MOVE / GOTO)",
                 "collect_speed": "Wait → collect"}
        for col, ax in enumerate(axes, start=1):
            short = AXES[ax]["title"].split("  ")[0]
            ttk.Label(self, text=f"{short} ({units.speed_unit(ax)})", font=("Segoe UI", 10, "bold"),
                      justify="center").grid(row=0, column=col, **pad)
        self.vars = {}
        for r, kind in enumerate(kinds, start=1):
            ttk.Label(self, text=heads[kind]).grid(row=r, column=0, sticky="w", **pad)
            for col, ax in enumerate(axes, start=1):
                if kind == "collect_speed" and ax not in COLLECT_SPEED_AXES:
                    continue
                v = self.store.get_default(ax, kind)
                var = tk.StringVar(value="" if v is None else units.fmt(ax, v))
                var.trace_add("write", lambda *_, a=ax, k=kind, vr=var: self._changed(a, k, vr))
                ttk.Entry(self, textvariable=var, width=8, justify="right").grid(
                    row=r, column=col, **pad)
                self.vars[(ax, kind)] = var
        note = "Empty = the axis panel's Speed / Home speed."
        if "collect_speed" in kinds:
            note += "  Empty wait→collect = the default move speed."
        ttk.Label(self, text=note, foreground="#666", wraplength=420).grid(      # beside the table
            row=1, column=len(axes) + 1, rowspan=len(kinds), sticky="nw", padx=(24, 4), pady=2)

    def _changed(self, axis, kind, var):
        txt = var.get().strip()
        v = None if txt == "" else units.number(axis, txt)
        if txt == "" or units.speed_ok(axis, v):     # ignore half-typed / invalid input
            self.store.set_default(axis, kind, v)


# --------------------------------------------------------------------- centrifuge lid zone
def zone_state(app, zone):
    """('inside' | 'outside', None) or ('unknown' | 'untaught', reason) for a DANGER_ZONES
    rectangle and where X / Y are now (they must be homed: before that it isn't known)."""
    z = DANGER_ZONES[zone]
    store = app.positions
    corners = [(store.get("X", c), store.get("Y", c)) for c in z["corners"]]
    if any(v is None for c in corners for v in c):
        return "untaught", f"the corners of the {zone} are not taught (Positions tab)"
    xy = []
    for ax in ("X", "Y"):
        p = app.panels.get(ax)
        if p is None or not app.connected() or not getattr(p, "homed", False):
            return "unknown", f"{ax} is not homed, so the gantry might be in the {zone}: home X and Y first"
        xy.append(units.from_steps(ax, p.pos_steps))
    (x1, y1), (x2, y2) = corners
    inside = min(x1, x2) <= xy[0] <= max(x1, x2) and min(y1, y2) <= xy[1] <= max(y1, y2)
    return ("inside" if inside else "outside"), None


def lid_move_refused(app, lid="LID"):
    """Why the centrifuge lid may not move now (the gantry is in its danger zone, or X / Y
    are unknown), or None. A zone whose corners aren't taught doesn't lock (yet)."""
    for zone, z in DANGER_ZONES.items():
        if z.get("lid") != lid:
            continue
        state, why = zone_state(app, zone)
        if state == "inside":
            return (f"the gantry is inside the {zone}: move X / Y out first (the lid could "
                    "hit the toolhead)")
        if state == "unknown":
            return why
    return None
