"""
positions.py -- named positions and sequence default speeds, per axis.

PositionStore    saved in gui/positions.json (created from DEFAULT_POSITIONS and
                 DEFAULT_SEQ_SPEEDS in axes.py the first time):
                   positions  axis -> [name, position, speed]   ("Tray 1 position", ...)
                              (a servo, e.g. TUBE: the position is an angle in degrees)
                   defaults   axis -> {"home_speed", "move_speed"} (+ "collect_speed" =
                              "Wait -> collect" for COLLECT_SPEED_AXES)
                   groups     gantry grids ("Pipette tip tray 1" 1-96, tray 2 97-192: "start"
                              = the first number): number 1, number 2 and the
                              first of row 2 are taught (p1/p2/row2), optionally also the
                              opposite corner (q1/q2/qrow: last, last - 1, last of the row
                              above); the rest is a best-fit grid through them;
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
import os
import time
import tkinter as tk
from tkinter import messagebox, ttk

import units
from axes import (AXES, APPROACH_KINDS, COLLECT_SPEED_AXES, DEFAULT_GROUPS, DEFAULT_POSITIONS,
                  AXIS_APPROACH, DROPPED_POINTS, OLD_GROUPS, POINT_APPROACH, POSITION_RENAMES,
                  DROPPED_AXIS_POSITIONS, SEED_FROM, canonical_name,
                  DEFAULT_SEQ_SPEEDS, GANTRY_AXES, MAX_SPEED, PREVIOUS_GROUP_POINTS,
                  PREVIOUS_GROUP_TEACH, SERVOS, STEPS_PER_MM)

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
# group teach points. Corner A: number 1, number 2, first of row 2. Corner B (the opposite
# corner, optional, for accuracy over the whole rack): the last number, the one before it,
# and the last of the row above.
TEACH_KEYS = ("p1", "p2", "row2", "q1", "q2", "qrow")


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
        self.listeners = []
        self.load()

    # ---------------------------------------------------------------- file
    def load(self):
        self.data = {ax: [[n, p, s] for n, p, s in lst] for ax, lst in DEFAULT_POSITIONS.items()}
        self.defaults = {ax: dict(d) for ax, d in DEFAULT_SEQ_SPEEDS.items()}
        self.groups = {}
        self.seeded = {}
        self.point_approach = {}
        self.point_on = {}
        self.axis_approach = {}
        file_pa, file_pk, file_aa = {}, {}, {}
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
                    self.groups[name] = self._clean_group(name, g)
                file_pa = raw.get("point_approach", {}) or {}
                file_pk = raw.get("point_kinds", {}) or {}
                file_aa = raw.get("axis_approach", {}) or {}
                # old file without "seeded": the names it has count as offered already
                self.seeded = {ax: list(v) for ax, v in raw.get("seeded", {}).items()}
                if "seeded" not in raw:
                    self.seeded = {ax: self.names(ax) for ax in self.data}
                self._to_mm(raw.get("units", {}))
            except (KeyError, TypeError, AttributeError):
                pass
        # renamed positions (e.g. "Gripper Open" -> "Open"): rename the entry, keep its value
        self.renamed = False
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
                   start=max(1, int(g.get("start", dflt.get("start", 1)))))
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

    def save(self):
        out = {"positions": {ax: [{"name": n, "pos": p, "speed": s} for n, p, s in lst]
                             for ax, lst in self.data.items()},
               "defaults": self.defaults,
               "groups": self.groups,
               "seeded": self.seeded,
               "point_approach": self.point_approach,
               "point_kinds": self.point_on,
               "axis_approach": self.axis_approach,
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
        """'Pipette tip 17' -> ('Pipette tip', 17) if that group and number exist, else None."""
        head, _, num = str(name).rpartition(" ")
        g = self.groups.get(head)
        if g and num.isdigit() and g["start"] <= int(num) < g["start"] + g["count"]:
            return head, int(num)
        return None

    def numbers(self, group):
        """range of a group's numbers (Pipette tip tray 2: 97..192)."""
        g = self.groups[group]
        return range(g["start"], g["start"] + g["count"])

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
        """True if the group HAS that calculated position (ticked)."""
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
        fit = self._group_fit(group, axis)
        if fit is None:
            return None
        a, b, d, cols, rows = fit
        row, col = divmod(n - g["start"], g["per_row"])
        if (b is None and col not in cols) or (d is None and row not in rows):
            return None                            # that direction isn't taught yet
        v = a + (b or 0) * col + (d or 0) * row
        return round(v, 3) if units.is_mm(axis) else int(round(v))

    def _group_points(self, group, axis):
        """[(column, row, value)] of the taught numbers that have a value for this axis."""
        g = self.groups[group]
        pts = []
        for key, num in self.teach_map(group).items():
            v = g[key].get(axis)
            if v is not None:
                row, col = divmod(num - g["start"], g["per_row"])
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
        m = len(use)
        # normal equations (A^T A) x = A^T y, solved with Gaussian elimination
        ata = [[sum(f(p) * h(p) for p in pts) for h in use] for f in use]
        aty = [sum(f(p) * p[2] for p in pts) for f in use]
        for i in range(m):
            piv = max(range(i, m), key=lambda k: abs(ata[k][i]))
            if abs(ata[piv][i]) < 1e-9:
                return None                        # e.g. only points on one diagonal
            ata[i], ata[piv] = ata[piv], ata[i]
            aty[i], aty[piv] = aty[piv], aty[i]
            for k in range(m):
                if k != i:
                    f = ata[k][i] / ata[i][i]
                    ata[k] = [x - f * y for x, y in zip(ata[k], ata[i])]
                    aty[k] -= f * aty[i]
        x = [aty[i] / ata[i][i] for i in range(m)]
        a = x[0]
        b = x[1] if len(cols) > 1 else None
        d = x[-1] if len(rows) > 1 else None
        return a, b, d, cols, rows

    def group_misfit(self, group, axis):
        """How far the taught numbers lie from the best-fit grid (largest, in the axis' unit);
        None with 3 or fewer points (they always fit exactly)."""
        pts = self._group_points(group, axis)
        fit = self._group_fit(group, axis)
        if fit is None or len(pts) <= 3:
            return None
        a, b, d, _, _ = fit
        return max(abs(a + (b or 0) * c + (d or 0) * r - v) for c, r, v in pts)

    def teach_map(self, group):
        """{teach key: number}. Corner A: 1, 2, per_row + 1. Corner B: count, count - 1,
        count - per_row (all + start - 1: tray 2 = 97, 98, 105 ...). A number that is
        already a teach number (a small group) is used once."""
        g = self.groups[group]
        c, n, s0 = g["per_row"], g["count"], g["start"] - 1
        out, used = {}, set()
        for key, num in (("p1", 1), ("p2", 2), ("row2", c + 1),
                         ("q1", n), ("q2", n - 1), ("qrow", n - c)):
            if 1 <= num <= n and num not in used:
                out[key] = num + s0
                used.add(num)
        return out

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
