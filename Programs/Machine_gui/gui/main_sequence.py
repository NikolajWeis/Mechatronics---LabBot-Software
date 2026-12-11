"""
main_sequence.py -- the Main Control page: a sequence made of SAVED sequences.

Every row belongs to a STEP, like on the other pages:
    - all rows with the same step number start AT THE SAME TIME;
    - the next step starts when EVERY row of the current step has finished.

Row actions:
    RUN       <file.csv>  <repeat>    run a sequence saved in gui/sequences/ or a sub-folder
                                      (e.g. "tray_carrier_collector/subsequences_for_tray_1-4/
                                      tray_1_collect_v1.csv").
                                      The path RELATIVE to gui/sequences/ is stored, so the same
                                      Main Control file works on the laptop and the Pi
    WAIT      -           <ms>        pause
    PAUSE     <message>   -           show the message with Continue / Stop and wait for a person
    HOME_ALL  -           -           home every axis (HOME_EVERYTHING_ORDER in axes.py: Z1+Z2,
                                      then X+Y, then the rest one at a time), at each axis
                                      panel's Home speed. Alone in its step
    LOOP      -           <a>..<b>    (user, 2026-12-06) the steps up to the next END_LOOP run
    END_LOOP                          once for every n = a, a+1, ..., b. a / b: numbers or
                                      TUBES (the "Tubes" box of the panel), e.g. 1..TUBES.
                                      Each alone in its step; no loop inside a loop (put the
                                      inner part in its own Main Control file and RUN it)

    IF        -           <cond>      (user, 2026-12-07) the steps up to ELSE / END_IF run only
    ELSE                              when the condition holds WHEN THE IF IS REACHED in the
    END_IF                            run; the ELSE part otherwise. Conditions: CLEAR / DIRTY =
                                      the last tip analysis (CAMERA TIP; no analysis = DIRTY),
                                      TOO_DEEP = 'Camera sip n' is past the max depth (or no
                                      CAMERA SURFACE yet). Each alone in its step
    BREAK                             leave the loop around it now (the rest of it is skipped)
    MESSAGE   <message>   -           show the message (a window that stays, no waiting)

N column of a RUN row: a number, or a formula with n (the loop counter) and TUBES: n, n+1,
n+96, 2*n-1. Empty inside a loop = n.
HOLE (user, 2026-12-06) = the balanced centrifuge hole for tube n when TUBES tubes go in
(balanced_holes: 2 -> 1, 7; 3 -> 1, 5, 9; 4 -> 1, 4, 7, 10; ...; more than 12 = batches of 12,
each balanced on its own). Written as the N of centrifuge_go_to_position_n inside the loop. A RUN of a Main Control FILE (main_sequences/...) runs
that file's steps there (alone in its step); its n = the row's N (empty = the n around it).

Before a run (and on Check) the program is UNROLLED into plain steps (expand_program): every
loop pass and every Main Control file inline, every N worked out, and every {n} position
checked (in the group, and taught). So a run never stops halfway on a wrong number.

Parallel RUN rows (same step) must not use the same axis or servo: checked before a run.
The subsequence files are read when the run STARTS, and their named positions / auto
speeds are looked up when each of their rows runs (exactly as on their own page).

Saved as CSV in gui/sequences/main_sequences/ with the header:  step,action,file,value,message,n
(n = the number for a sequence whose positions use {n}, e.g. pick_tube_n_from_tray: which
tube. Older files have no n column.)
"""

import ast
import copy
import functools
import itertools
import math
import csv
import os
import re
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from axes import (ARCS, AXES, CAMERA_DEPTH, HOME_ALL_CHECK, HOME_EVERYTHING_ORDER, LIDS, PAGES, RODS, SEQ_FOLDERS,
                  SERVOS, home_rows)
from positions import N_TOKEN, apply_n, uses_n
from sequence import MAX_STEP, SEQ_DIR, SequenceRunner, folder_order, group_rows, load_rows, sort_rows, row_axes

MAIN_ACTIONS = ["RUN", "WAIT", "PAUSE", "HOME_ALL", "LOOP", "END_LOOP", "IF", "ELSE", "END_IF",
                "BREAK", "MESSAGE"]
IF_CONDS = ("CLEAR", "DIRTY", "TOO_DEEP")
CONTROL = ("LOOP", "END_LOOP", "IF", "ELSE", "END_IF", "BREAK")     # alone in their step
MAX_TUBES = 96
MAX_UNDO = 50                   # Main Control: Undo steps kept
MAX_DEPTH = 5                   # Main Control files running Main Control files
MAX_FLAT_STEPS = 20000          # the unrolled program (a mistake like 1..99999 is refused)
MAIN_FIELDS = ["step", "action", "file", "value", "message", "n"]
MAX_N = 999
# blocks that became "n" blocks (2026-12-05): old Main Control files still name the old file;
# it is read as the new one with that number
_B = "building_blocks/"
BLOCK_RENAMES = {
    _B + "gripper/pick_tube_1_from_tray.csv": (_B + "gripper/pick_tube_n_from_tray.csv", 1),
    _B + "gripper/place_tube_1_in_tray.csv": (_B + "gripper/place_tube_n_in_tray.csv", 1),
    _B + "pipette/pick_tip_1.csv": (_B + "pipette/pick_tip_n.csv", 1),
    _B + "pipette/eject_into_final_tray_1.csv": (_B + "pipette/eject_into_final_tray_n.csv", 1),
}
# centrifuge_go_to_position_1..12 -> one block with 'hole {n}' (user, 2026-12-06)
BLOCK_RENAMES.update({
    _B + f"stations/centrifuge_go_to_position_{k}.csv":
        (_B + "stations/centrifuge_go_to_position_n.csv", k) for k in range(1, 13)})
# plain renames, N unchanged (user, 2026-12-06)
BLOCK_RENAMES[_B + "gripper/Tube_thrown_out.csv"] = (
    _B + "gripper/pick_tube_and_throw_out_camera.csv", None)
MAIN_DIR = os.path.join(SEQ_DIR, SEQ_FOLDERS["main"])    # Main Control files
MAIN_DIRS = (SEQ_FOLDERS["main"], "main")                 # not listed as RUN files ("main" = old)
MAX_REPEAT = 1000


# ----------------------------------------------------------------- centrifuge holes
ROTOR_HOLES = ARCS["Centrifuge rotor"]["holes"]


@functools.lru_cache(maxsize=None)
def balanced_holes(k, holes=ROTOR_HOLES):
    """(hole numbers ascending, off_centre) for k tubes in a rotor with `holes` holes.
    Every set of k holes that contains hole 1 is tried: the one whose weight is closest to
    the centre wins (off_centre = |sum of the unit vectors|, 0 = balanced), then the most
    even spread (biggest smallest gap, then smallest biggest gap), then the lowest numbers.
    2 -> 1, 7; 3 -> 1, 5, 9; 4 -> 1, 4, 7, 10. 1 and 11 tubes can't be balanced."""
    if not 1 <= k <= holes:
        raise ValueError(f"{k} tubes don't fit in {holes} holes")
    best = None
    for c in itertools.combinations(range(holes), k):
        if c[0] != 0:
            break                                   # combinations are sorted: hole 1 first
        x = sum(math.cos(2 * math.pi * h / holes) for h in c)
        y = sum(math.sin(2 * math.pi * h / holes) for h in c)
        gaps = [(c[(i + 1) % k] - c[i]) % holes or holes for i in range(k)]
        key = (round(math.hypot(x, y), 6), -min(gaps), max(gaps))
        if best is None or key < best[0]:
            best = (key, c)
    return tuple(h + 1 for h in best[1]), best[0][0]


def centrifuge_batches(tubes, holes=ROTOR_HOLES):
    """[(first tube, last tube, hole numbers, off_centre)]: batches of `holes` tubes."""
    out = []
    for first in range(1, tubes + 1, holes):
        last = min(tubes, first + holes - 1)
        hs, off = balanced_holes(last - first + 1, holes)
        out.append((first, last, hs, off))
    return out


def hole_for(n, tubes, holes=ROTOR_HOLES):
    """The centrifuge hole of tube n (1..tubes) when `tubes` tubes go through."""
    if not 1 <= n <= tubes:
        raise ValueError(f"HOLE: tube n = {n} is not one of the {tubes} tubes (Tubes box)")
    for first, last, hs, _ in centrifuge_batches(tubes, holes):
        if first <= n <= last:
            return hs[n - first]


def holes_text(tubes):
    """'holes 1, 5, 9' / 'tubes 1-12: holes 1-12; tubes 13-14: holes 1, 7' (+ NOT balanced)."""
    parts = []
    bs = centrifuge_batches(tubes)
    for first, last, hs, off in bs:
        h = ", ".join(map(str, hs)) if len(hs) < ROTOR_HOLES else f"1-{ROTOR_HOLES}"
        t = "" if len(bs) == 1 else f"tubes {first}-{last}: "
        parts.append(f"{t}holes {h}" + (" (NOT balanced)" if off > 0 else ""))
    return "; ".join(parts)


def unbalanced_batches(tubes):
    """[(first tube, last tube, holes)] of the batches that can't be balanced (1 / 11 tubes)."""
    return [(f, l, hs) for f, l, hs, off in centrifuge_batches(tubes) if off > 0]


# ----------------------------------------------------------------- n formulas
_ALLOWED_OPS = (ast.Add, ast.Sub, ast.Mult)


def _norm_expr(text):
    """'N + 1' -> 'n + 1', 'tubes' -> 'TUBES' (written the same way every time)."""
    s = re.sub(r"\s+", "", str(text))
    s = re.sub(r"(?i)\btubes\b", "TUBES", s)
    s = re.sub(r"(?i)\bhole\b", "HOLE", s)
    return re.sub(r"\bN\b", "n", s)


def _check_tree(node, names):
    if isinstance(node, ast.Expression):
        return _check_tree(node.body, names)
    if isinstance(node, ast.BinOp) and isinstance(node.op, _ALLOWED_OPS):
        return _check_tree(node.left, names) and _check_tree(node.right, names)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return _check_tree(node.operand, names)
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return True
    if isinstance(node, ast.Name) and node.id in names:
        return True
    return False


def parse_expr(text, names=("n", "TUBES", "HOLE")):
    """A whole number or a formula with + - * and the names (n, TUBES). Returns it written
    the normal way ('n+1'). Raises ValueError (readable)."""
    s = _norm_expr(text)
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError:
        tree = None
    if not s or tree is None or not _check_tree(tree, names):
        raise ValueError(f"'{text}' isn't a number or a formula with "
                         f"{' / '.join(names)} and + - * (e.g. n+1, 2*n-1)")
    return s


def expr_uses(text, name):
    return re.search(rf"\b{name}\b", str(text)) is not None


def eval_expr(text, n, tubes):
    """The value of a formula. n None = not inside a loop: a formula with n is refused."""
    s = parse_expr(text)
    if (expr_uses(s, "n") or expr_uses(s, "HOLE")) and n is None:
        raise ValueError(f"N = {s} uses n, but n is only known inside a LOOP (or in a Main "
                         "Control file run with an N)")

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.BinOp):
            a, b = ev(node.left), ev(node.right)
            return a + b if isinstance(node.op, ast.Add) else a - b if isinstance(
                node.op, ast.Sub) else a * b
        if isinstance(node, ast.UnaryOp):
            return -ev(node.operand) if isinstance(node.op, ast.USub) else ev(node.operand)
        if isinstance(node, ast.Constant):
            return node.value
        if node.id == "HOLE":
            return hole_for(n, tubes)
        return n if node.id == "n" else tubes
    return int(ev(ast.parse(s, mode="eval")))


def parse_range(text):
    """'1..8', '1 to TUBES', '' (= 1..TUBES) -> '1..TUBES'. Raises ValueError."""
    s = str(text or "").strip() or "1..TUBES"
    parts = re.split(r"\.\.|(?i:\s+to\s+)", s)
    if len(parts) != 2:
        raise ValueError(f"LOOP needs a range like 1..8 or 1..TUBES, not '{text}'")
    a, b = (parse_expr(p, names=("TUBES",)) for p in parts)
    return f"{a}..{b}"


def loop_range(value, tubes):
    a, b = (eval_expr(p, None, tubes) for p in parse_range(value).split(".."))
    return a, b


def uses_hole(rows, depth=0):
    """True if a RUN row's N uses HOLE, here or in a Main Control file this program runs."""
    for r in rows:
        if r.get("action") != "RUN":
            continue
        if expr_uses(r.get("n") or "", "HOLE"):
            return True
        if is_main_file(r.get("file", "")) and depth < MAX_DEPTH:
            try:
                if uses_hole(load_main_rows(os.path.join(SEQ_DIR, r["file"])), depth + 1):
                    return True
            except (OSError, ValueError):
                pass
    return False


def balance_warning(tubes):
    """The text of the 'not balanced' warning, or '' (2 and more = balanced, except 11)."""
    bad = unbalanced_batches(tubes)
    if not bad:
        return ""
    lines = [f"tube {f}" + (f"-{l}" if l > f else "") + f" in hole{'s' if len(hs) > 1 else ''} "
             + ", ".join(map(str, hs)) for f, l, hs in bad]
    return ("The centrifuge will NOT be balanced: " + "; ".join(lines) + ". "
            f"Every number of tubes from 2 to {ROTOR_HOLES} balances, except {ROTOR_HOLES - 1}.")


def is_main_file(name):
    """A Main Control file (main_sequences/...): RUN runs its steps."""
    return str(name).split("/", 1)[0] in MAIN_DIRS


def list_sequence_files():
    """CSV files in gui/sequences/ and its sub-folders (not main_sequences/, which holds
    Main Control files), as paths relative to gui/sequences/ with '/', e.g.
    'tray_carrier_collector/full_sequence/x.csv'."""
    out = []
    for root, dirs, files in os.walk(SEQ_DIR):
        rel = os.path.relpath(root, SEQ_DIR).replace(os.sep, "/")
        if rel == ".":
            dirs[:] = [d for d in dirs if d not in MAIN_DIRS]
            rel = ""
        dirs.sort()
        for f in sorted(files):
            if f.lower().endswith(".csv"):
                out.append(f"{rel}/{f}" if rel else f)
    return out


def resolve_name(name):
    """A RUN file as stored. A bare name from before the sub-folders (e.g.
    'tray_collect_v8_positions.csv') is found in its new folder if it is unique there."""
    if os.path.isfile(os.path.join(SEQ_DIR, name)):
        return name
    base = name.rsplit("/", 1)[-1]
    hits = [f for f in list_sequence_files() if f.rsplit("/", 1)[-1] == base]
    return hits[0] if len(hits) == 1 else name


def check_main_row(row: dict, default_step: int = 1) -> dict:
    """Validate one Main Control row. Returns a clean dict or raises ValueError."""
    action = str(row.get("action", "")).strip().upper().replace(" ", "_")
    step_s = str(row.get("step", "") or "").strip()
    value_s = str(row.get("value", "") or "").strip()
    name = str(row.get("file", "") or "").strip().replace("\\", "/").lstrip("/")
    if ".." in name.split("/") or ":" in name:
        raise ValueError("the sequence file must be inside gui/sequences/")
    message = str(row.get("message", "") or "").strip()
    n_s = str(row.get("n", "") or "").strip()
    try:
        step = int(float(step_s)) if step_s else int(default_step)
    except ValueError:
        raise ValueError(f"step must be a whole number, not '{step_s}'") from None
    if not 1 <= step <= MAX_STEP:
        raise ValueError(f"step must be 1-{MAX_STEP}")
    if action == "ENDLOOP":
        action = "END_LOOP"
    if action == "ENDIF":
        action = "END_IF"
    if action not in MAIN_ACTIONS:
        raise ValueError(f"unknown action '{action}' (use {', '.join(MAIN_ACTIONS)})")
    out = dict(step=step, action=action, file="", value="", message="", n="")
    if action == "LOOP":
        out.update(value=parse_range(value_s))
    elif action == "RUN":
        if not name.lower().endswith(".csv"):
            raise ValueError("RUN needs a sequence file (.csv) from gui/sequences/")
        if name in BLOCK_RENAMES and not os.path.isfile(os.path.join(SEQ_DIR, name)):
            name, n_old = BLOCK_RENAMES[name]           # e.g. pick_tube_1 -> pick_tube_n, N 1
            if n_old is not None:
                n_s = n_s or str(n_old)
        name = resolve_name(name)
        if n_s:
            if re.fullmatch(r"\d+(\.0*)?", n_s):
                n = int(float(n_s))
                if not 1 <= n <= MAX_N:
                    raise ValueError(f"N must be 1-{MAX_N}")
                out.update(n=n)
            else:                                      # a formula: n+1, 2*n-1, TUBES, ...
                out.update(n=parse_expr(n_s))
        try:
            rep = int(float(value_s)) if value_s else 1
        except ValueError:
            raise ValueError("repeat must be a whole number") from None
        if not 1 <= rep <= MAX_REPEAT:
            raise ValueError(f"repeat must be 1-{MAX_REPEAT}")
        out.update(file=name, value=rep)
    elif action == "WAIT":
        try:
            ms = int(float(value_s))
        except ValueError:
            raise ValueError("WAIT needs a time in ms") from None
        if not 1 <= ms <= 3_600_000:
            raise ValueError("WAIT needs 1-3600000 ms")
        out.update(value=ms)
    elif action == "PAUSE":
        out.update(message=message or "Continue?")
    elif action == "MESSAGE":
        if not message:
            raise ValueError("MESSAGE needs a text")
        out.update(message=message)
    elif action == "IF":
        cond = value_s.upper().replace(" ", "_")
        if cond not in IF_CONDS:
            raise ValueError(f"IF needs one of {', '.join(IF_CONDS)} as its value")
        out.update(value=cond)
    return out


def load_sub(app, name):
    """Rows of a saved sequence (any axis / servo allowed). Raises ValueError."""
    path = os.path.join(SEQ_DIR, name)
    if not os.path.isfile(path):
        raise ValueError(f"{name}: file not found in gui/sequences/")
    try:
        rows, _ = load_rows(path, list(AXES), list(SERVOS) + list(RODS) + list(LIDS),
                            getattr(app, "positions", None))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{name}: {exc}") from None
    if not rows:
        raise ValueError(f"{name}: the sequence is empty")
    return rows


def used_names(rows):
    """Axes and servos a sequence uses (CLEARZONE / ARC rows: X and Y)."""
    return {ax for r in rows for ax in row_axes(r)}


def check_main_sequence(app, rows, tubes=1):
    """Unroll the program (expand_program) and check it: every file loads, every N is a
    number of its group and taught, parallel steps use different axes, loops are closed.
    Returns (subs, flat): {file: rows} and the unrolled steps. Raises ValueError."""
    if not rows:
        raise ValueError("The Main Control sequence is empty.")
    return expand_program(app, rows, tubes)


def expand_program(app, rows, tubes):
    """The program as plain steps: [dict(step, top_step, rows, where)], where rows are
    copies with a concrete N, top_step = the step of the queue it belongs to (highlighted
    while it runs) and where = 'loop n = 3 (1-8)' / 'in file (N 3)'."""
    subs, out = {}, []
    _expand(app, group_rows(rows), None, tubes, subs, out, [], None, "", "",
            dict(need=(), loops=(), ids=[0]))
    return subs, out


def _match_end(groups, i, here):
    """IF at groups[i]: the index of its ELSE (or None) and of its END_IF (nested IFs
    skipped)."""
    depth, els = 0, None
    for j in range(i + 1, len(groups)):
        act = groups[j][1][0]["action"]
        if act == "IF":
            depth += 1
        elif act == "END_IF":
            if depth == 0:
                return els, j
            depth -= 1
        elif act == "ELSE" and depth == 0:
            if els is not None:
                raise ValueError(f"{here}: two ELSE rows for one IF.")
            els = j
    raise ValueError(f"{here}: IF without an END_IF after it.")


def _taught_check(app, sub_raw, resolved, where):
    """Every {n} position of a block, after N is put in: in the group AND taught."""
    store = getattr(app, "positions", None)
    if store is None:
        return
    for raw, r in zip(sub_raw, resolved):
        if N_TOKEN in str(raw.get("position") or "") and r.get("axis"):
            if store.is_calculated(r["position"]):       # a sip: worked out in the run
                continue
            if store.get(r["axis"], r["position"]) is None:
                raise ValueError(f"{where}: '{r['position']}' ({r['axis']}) is not set: teach "
                                 "it on the Positions tab (or use other numbers)")


def _set_check(app, rows, where):
    """Every named GOTO / SERVO position of a block has a value (2026-12-06): a run stops
    before it starts, not halfway (e.g. an open tube already out when 'Open tube travel
    height' isn't taught). Calculated at run time (rotor catch) = not checked here."""
    store = getattr(app, "positions", None)
    if store is None:
        return
    for r in rows:
        name = str(r.get("position") or "")
        if name == CAMERA_DEPTH or store.sip_number(name) is not None:   # from the picture:
            try:                                 # + entry and the default must be taught
                store.camera_target(0.0, 0.0, 0.0)
                store.camera_default()
            except ValueError as exc:
                raise ValueError(f"{where}: {exc}") from None
        if (r.get("action") in ("GOTO", "SERVO") and name and r.get("axis")
                and N_TOKEN not in name and not store.is_calculated(name)
                and store.has(r["axis"], name) and store.get(r["axis"], name) is None):
            raise ValueError(f"{where}: '{name}' ({r['axis']}) is not set: teach it on the "
                             "Positions tab first")


def _expand(app, groups, n, tubes, subs, out, stack, top_step, where, fname, ctx):
    """ctx: need = ((if id, True/False), ...) the IFs a step is inside (run time), loops =
    the ids of the loops it is inside (BREAK), ids = a counter for new ids."""
    here_file = f"{fname}, " if fname else ""
    i = 0
    while i < len(groups):
        step, grp = groups[i]
        ts = step if top_step is None else top_step
        here = f"{here_file}step {step}" + (f" ({where})" if where else "")
        acts = [r["action"] for r in grp]
        if any(a in CONTROL for a in acts) and len(grp) > 1:
            raise ValueError(f"{here}: a {'/'.join(a for a in acts if a in CONTROL)} row must "
                             "be alone in its step.")
        if acts[0] == "END_LOOP":
            raise ValueError(f"{here}: END_LOOP without a LOOP before it.")
        if acts[0] in ("ELSE", "END_IF"):
            raise ValueError(f"{here}: {acts[0]} without an IF before it.")
        if acts[0] == "BREAK":
            if not ctx["loops"]:
                raise ValueError(f"{here}: BREAK is only possible inside a loop.")
            out.append(dict(step=step, top_step=ts, rows=[], where=where, kind="BREAK",
                            loop=ctx["loops"][-1], need=ctx["need"], loops=ctx["loops"]))
            i += 1
            continue
        if acts[0] == "IF":
            els, end = _match_end(groups, i, here)
            ctx["ids"][0] += 1
            iid = ctx["ids"][0]
            cond = grp[0]["value"]
            if cond == "TOO_DEEP" and n is None:
                raise ValueError(f"{here}: IF TOO_DEEP needs the loop's n (put it in a loop).")
            out.append(dict(step=step, top_step=ts, rows=[], where=where, kind="IF", cond=cond,
                            n=n, if_id=iid, need=ctx["need"], loops=ctx["loops"]))
            then_end = els if els is not None else end
            _expand(app, groups[i + 1:then_end], n, tubes, subs, out, stack, top_step, where,
                    fname, dict(ctx, need=ctx["need"] + ((iid, True),)))
            if els is not None:
                _expand(app, groups[els + 1:end], n, tubes, subs, out, stack, top_step, where,
                        fname, dict(ctx, need=ctx["need"] + ((iid, False),)))
            i = end + 1
            continue
        if acts[0] == "LOOP":
            j = i + 1
            while j < len(groups) and groups[j][1][0]["action"] != "END_LOOP":
                if any(r["action"] == "LOOP" for r in groups[j][1]):
                    raise ValueError(
                        f"{here_file}step {groups[j][0]}: a loop inside a loop isn't possible "
                        "(there is one counter, n). Put the inner part in its own Main Control "
                        "file and RUN that file inside the loop.")
                j += 1
            if j >= len(groups):
                raise ValueError(f"{here}: LOOP without an END_LOOP after it.")
            try:
                a, b = loop_range(grp[0]["value"], tubes)
            except ValueError as exc:
                raise ValueError(f"{here}: {exc}") from None
            if a > b:
                raise ValueError(f"{here}: LOOP {grp[0]['value']} = {a} to {b} runs nothing "
                                 "(the first number is bigger than the last)")
            body = groups[i + 1:j]
            ctx["ids"][0] += 1
            inner = dict(ctx, loops=ctx["loops"] + (ctx["ids"][0],))
            for k in range(a, b + 1):
                w = f"loop n = {k} ({a}-{b})"
                _expand(app, body, k, tubes, subs, out, stack, top_step,
                        f"{where}, {w}" if where else w, fname, inner)
            i = j + 1
            continue
        mains = [r for r in grp if r["action"] == "RUN" and is_main_file(r["file"])]
        if mains:
            if len(grp) > 1:
                raise ValueError(f"{here}: a Main Control file ({mains[0]['file']}) must be "
                                 "alone in its step.")
            r = mains[0]
            if r["file"] in stack or len(stack) >= MAX_DEPTH:
                raise ValueError(f"{here}: {r['file']} runs itself (or files run each other "
                                 f"more than {MAX_DEPTH} deep).")
            try:
                sub_rows = load_main_rows(os.path.join(SEQ_DIR, r["file"]))
            except (OSError, ValueError) as exc:
                raise ValueError(f"{here}: {r['file']}: {exc}") from None
            try:
                nn = n if r.get("n") in ("", None) else eval_expr(r["n"], n, tubes)
            except ValueError as exc:
                raise ValueError(f"{here}: {exc}") from None
            short = os.path.basename(r["file"])[:-4]
            for rep in range(int(r["value"] or 1)):
                w = short + (f" (N {nn})" if nn is not None else "") + (
                    f" pass {rep + 1}" if int(r["value"] or 1) > 1 else "")
                _expand(app, group_rows(sub_rows), nn, tubes, subs, out, stack + [r["file"]],
                        ts, f"{where}, {w}" if where else w, short, ctx)
            i += 1
            continue
        res = []
        for r in grp:
            r2 = dict(r)
            if r["action"] == "RUN":
                if r["file"] not in subs:
                    try:
                        subs[r["file"]] = load_sub(app, r["file"])
                    except ValueError as exc:
                        raise ValueError(f"{here}: {exc}") from None
                sub = subs[r["file"]]
                if uses_n(sub):
                    try:
                        if r.get("n") in ("", None):
                            if n is None:
                                raise ValueError("this sequence uses {n} (a tube / tip / well "
                                                 "number): choose N")
                            val = n                       # empty inside a loop = n
                        else:
                            val = eval_expr(r["n"], n, tubes)
                        resolved = apply_n(sub, val, getattr(app, "positions", None))
                    except ValueError as exc:
                        raise ValueError(f"{here}, {r['file']}: {exc}") from None
                    _taught_check(app, sub, resolved, f"{here}, {r['file']} (N {val})")
                    _set_check(app, resolved, f"{here}, {r['file']} (N {val})")
                    r2["n"] = val
                else:
                    _set_check(app, sub, f"{here}, {r['file']}")
                    r2["n"] = ""
            res.append(r2)
        if any(r["action"] == "HOME_ALL" for r in res) and len(res) > 1:
            raise ValueError(f"{here}: HOME_ALL must be alone in its step "
                             "(it moves every axis).")
        owner = {}
        for r in res:
            if r["action"] != "RUN":
                continue
            for name in used_names(subs[r["file"]]):
                if name in owner:
                    raise ValueError(f"{here}: {name} is used by both {owner[name]} and "
                                     f"{r['file']}. Sequences in the same step run at the same "
                                     "time, so they must use different axes: put one in "
                                     "another step.")
                owner[name] = r["file"]
        out.append(dict(step=step, top_step=ts, rows=res, where=where, need=ctx["need"],
                        loops=ctx["loops"]))
        if len(out) > MAX_FLAT_STEPS:
            raise ValueError(f"The program unrolls to more than {MAX_FLAT_STEPS} steps: check "
                             "the loop ranges.")
        i += 1


def describe(r):
    """(what, value) texts for the table."""
    if r["action"] == "RUN":
        return r["file"], f"× {r['value']}" + (f", N {r['n']}" if r.get("n") not in ("", None) else "")
    if r["action"] == "LOOP":
        a, b = r["value"].split("..")
        return f"for n = {a} to {b}", ""
    if r["action"] == "END_LOOP":
        return "end of the loop", ""
    if r["action"] == "WAIT":
        return "", f"{r['value']} ms"
    if r["action"] == "PAUSE":
        return f"“{r['message']}”", ""
    if r["action"] == "MESSAGE":
        return f"show: “{r['message']}”", ""
    if r["action"] == "IF":
        return f"if {r['value']}", ""
    if r["action"] == "ELSE":
        return "else", ""
    if r["action"] == "END_IF":
        return "end of the if", ""
    if r["action"] == "BREAK":
        return "leave the loop", ""
    return "every axis, Z first", ""


class SequenceLibrary(ttk.LabelFrame):
    """Right half of Main Control: the saved sequences, one tab per page (like the Positions
    tab), each a tree of its folder. Select one to see its steps, then add it to the queue."""

    def __init__(self, parent, app, panel):
        super().__init__(parent, text="Sequence selection", padding=6)
        self.app = app
        self.panel = panel
        panel.library = self
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        self.trees = {}                            # tab key -> Treeview
        self._tab("blocks", "Building Blocks")     # first: the blocks are what Main Control uses
        for key, title, axes, _ in PAGES:
            if axes and key in SEQ_FOLDERS:
                self._tab(key, title)
        self._tab("main", "Saved Main Control")
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self._selected())
        # preview + add
        self.info_var = tk.StringVar(value="Select a sequence.")
        ttk.Label(self, textvariable=self.info_var, foreground="#2a6099", wraplength=640,
                  justify="left").pack(anchor="w", pady=(6, 2))
        self.preview = tk.Text(self, height=8, wrap="none", font=("Consolas", 10),
                               background="#f6f6f6", relief="flat")
        self.preview.pack(fill="x")
        bf = ttk.Frame(self)
        bf.pack(fill="x", pady=(6, 0))
        ttk.Label(bf, text="Repeat ×").pack(side="left")
        self.rep_var = tk.StringVar(value="1")
        ttk.Spinbox(bf, from_=1, to=MAX_REPEAT, textvariable=self.rep_var, width=5).pack(
            side="left", padx=(2, 8))
        ttk.Label(bf, text="N").pack(side="left")
        self.n_var = tk.StringVar(value="1")          # for {n} blocks: which tube / tip / well
        self.n_entry = ttk.Entry(bf, textvariable=self.n_var, width=5)
        self.n_entry.pack(side="left", padx=(2, 8))   # greyed out unless the block uses {n}
        self.b_add = ttk.Button(bf, text="Add to queue", command=lambda: self.add(False))
        self.b_add.pack(side="left", padx=2)
        self.b_par = ttk.Button(bf, text="Add to selected step", command=lambda: self.add(True))
        self.b_par.pack(side="left", padx=2)
        self.b_open = ttk.Button(bf, text="Open in queue", command=self.open_main)
        self.b_open.pack(side="left", padx=2)
        ttk.Button(bf, text="Refresh", command=self.refresh).pack(side="right")
        self.bind("<Map>", lambda e: self.refresh())     # files saved on a page show up
        self.refresh()

    def _tab(self, key, title):
        f = ttk.Frame(self.nb, padding=2)
        self.nb.add(f, text=f"  {title}  ")
        t = ttk.Treeview(f, show="tree", selectmode="browse", height=10)
        t.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(f, orient="vertical", command=t.yview)
        sb.pack(side="right", fill="y")
        t.configure(yscrollcommand=sb.set)
        t.bind("<<TreeviewSelect>>", lambda e: self._selected())
        t.bind("<Double-1>", lambda e, k=key: self.open_main() if k == "main" else self.add(False))
        t.key = key
        self.trees[key] = t

    def _current(self):
        try:
            return list(self.trees.values())[self.nb.index(self.nb.select())]
        except (tk.TclError, IndexError):
            return None

    def refresh(self):
        """Fill every tab from its folder (sub-folders as branches), keeping the selection."""
        for key, t in self.trees.items():
            sel = t.selection()
            keep = sel[0] if sel else None
            opened = {i for i in t.get_children() if t.item(i, "open")}
            t.delete(*t.get_children())
            folder = SEQ_FOLDERS[key]
            base = os.path.join(SEQ_DIR, folder)
            nodes = {"": ""}
            if os.path.isdir(base):
                for root, dirs, files in os.walk(base):
                    dirs.sort(key=folder_order)
                    rel = os.path.relpath(root, base).replace(os.sep, "/")
                    rel = "" if rel == "." else rel
                    parent = nodes[rel]
                    for d in dirs:
                        sub = f"{rel}/{d}" if rel else d
                        iid = f"dir:{folder}/{sub}"
                        nodes[sub] = t.insert(parent, "end", iid=iid, text=d + "/",
                                              open=(iid in opened or not opened))
                    for f in sorted(files):
                        if f.lower().endswith(".csv"):
                            name = f"{folder}/{rel}/{f}" if rel else f"{folder}/{f}"
                            t.insert(parent, "end", iid=name, text=f[:-4])
            if keep and t.exists(keep):
                t.selection_set(keep)
                t.see(keep)
        self._selected()

    def _selected(self):
        t = self._current()
        sel = t.selection() if t else ()
        name = sel[0] if sel and not sel[0].startswith("dir:") else None
        is_main = bool(t) and t.key == "main"
        # a saved Main Control file can be added too: RUN runs its steps (e.g. the process
        # of one tube inside a LOOP); never in parallel with something else
        self.b_add.configure(state="normal" if name else "disabled")
        self.b_par.configure(state="normal" if name and not is_main else "disabled")
        self.b_open.configure(state="normal" if name and is_main else "disabled")
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.n_entry.configure(state="disabled")      # on again below for a block with {n}
        if not name:
            self.info_var.set("Select a sequence." if t and t.get_children() else
                              "No saved sequences here yet: use Save CSV on that page.")
            self.preview.configure(state="disabled")
            return
        if not (self.panel.runner and self.panel.runner.running):
            self.panel.file_var.set(name)      # the editor's RUN file (Add / Update row)
            self.panel._editor_state()
        try:
            if is_main:
                rows = load_main_rows(os.path.join(SEQ_DIR, name))
                self.info_var.set(f"{name}: {len(rows)} rows (a Main Control file: Open in queue "
                                  "replaces the queue; Add to queue runs it as one step, with "
                                  "its n = N, empty = the n of the loop around it)")
                self.n_entry.configure(state="normal")
                lines = [f"{r['step']:>3}  {r['action']:<8} {' '.join(describe(r)).strip()}"
                         for r in rows]
            else:
                rows = load_sub(self.app, name)
                self.info_var.set(f"{name}: {len(rows)} rows in {len(group_rows(rows))} steps, "
                                  f"uses {', '.join(sorted(used_names(rows))) or 'no axes'}"
                                  + (".  Uses {n}: choose N (the tube / tip / well number)"
                                     if uses_n(rows) else ""))
                if uses_n(rows):
                    self.n_entry.configure(state="normal")
                lines = [f"{r['step']:>3}  {r['action']:<7} {r.get('axis', ''):<10} "
                         f"{r.get('position') or r.get('steps', '')}"
                         + (f"   speed {r['speed']}" if r.get('speed') not in ('', None) else "")
                         for r in rows]
        except (OSError, ValueError) as exc:
            self.info_var.set(f"Can't use {name}: {exc}")
            lines = []
        self.preview.insert("end", "\n".join(lines))
        self.preview.configure(state="disabled")

    def _picked(self):
        t = self._current()
        sel = t.selection() if t else ()
        return sel[0] if sel and not sel[0].startswith("dir:") else None

    def add(self, parallel):
        name = self._picked()
        if not name or (parallel and self._current().key == "main"):
            return
        self.panel.add_file(name, self.rep_var.get() or "1", parallel, self.n_var.get().strip())

    def open_main(self):
        name = self._picked()
        if name and self._current().key == "main":
            self.panel.open_file(os.path.join(SEQ_DIR, name))


class MasterRunner:
    """Runs the Main Control steps. RUN rows are ordinary SequenceRunners that run in parallel.
    Registered in app.runners like the others, so STOP ALL aborts it."""

    def __init__(self, app, flat, subs, repeat=1, on_step=None, on_child=None, on_finish=None):
        """flat = the unrolled program (expand_program): every RUN row has its own N."""
        self.app = app
        self.flat = flat
        self.groups = [(g["step"], g["rows"]) for g in flat]
        self.subs = subs
        self.repeat = max(1, repeat)
        self.on_step = on_step or (lambda gi, g, rep: None)
        self.on_child = on_child or (lambda k, text: None)
        self.on_finish = on_finish or (lambda msg, ok: None)
        self.running = False
        self.starting = False
        self.children = {}       # row index in the group -> SequenceRunner still running
        self.waits = {}          # row index -> after() id
        self.dialog = None       # PAUSE window
        self.paused_k = None
        self.pause_then = None   # what Continue starts (HOME_ALL: the homing after its check)
        self.gi, self.rep = 0, 1
        self.ifs = {}            # IF id -> True / False (worked out when the IF was reached)
        self.broken = set()      # loop ids left by BREAK

    # ------------------------------------------------------------- flow
    def start(self):
        self.running = True
        self.gi, self.rep = 0, 1
        self.ifs, self.broken = {}, set()
        self.app.master = self
        self.app.add_runner(self)
        self._start_group()

    def _start_group(self):
        if not self.running:
            return
        while True:
            if self.gi >= len(self.groups):
                self.rep += 1
                if self.rep > self.repeat:
                    self._finish("Finished ✔", True)
                    return
                self.gi = 0
                self.ifs, self.broken = {}, set()
            g = self.flat[self.gi]
            if (any(self.ifs.get(iid) is not want for iid, want in g.get("need", ()))
                    or any(lp in self.broken for lp in g.get("loops", ()))):
                self.gi += 1                          # inside an IF that didn't hold / a left loop
                continue
            if g.get("kind") == "IF":
                self.ifs[g["if_id"]] = ok = self._condition(g["cond"], g.get("n"))
                self.app.log(f"Main Control: IF {g['cond']}" + (f" (n = {g['n']})" if g.get("n")
                             is not None else "") + f": {'yes' if ok else 'no'}")
                self.gi += 1
                continue
            if g.get("kind") == "BREAK":
                self.broken.add(g["loop"])
                self.app.log("Main Control: BREAK: the loop is left")
                self.gi += 1
                continue
            break
        step, rows = self.groups[self.gi]
        self.on_step(self.gi, self.flat[self.gi], self.rep)
        self.children, self.waits = {}, {}
        self.starting = True
        for k, row in enumerate(rows):
            if not self.running:
                return
            act = row["action"]
            if act == "WAIT":
                self.waits[k] = self.app.root.after(int(row["value"]),
                                                    lambda k=k: self._wait_done(k))
            elif act == "PAUSE":
                self._open_pause(k, row["message"])
            elif act == "MESSAGE":
                self._show_message(row["message"])
            elif act == "RUN":
                label = row["file"] + (f" (N {row['n']})" if row.get("n") not in ("", None) else "")
                try:
                    sub = apply_n(self.subs[row["file"]], row.get("n"),
                                  getattr(self.app, "positions", None))
                except ValueError as exc:
                    self._finish(f"Stopped in {row['file']}: {exc}", False)
                    return
                self._start_child(k, sub, int(row["value"]), label)
            elif act == "HOME_ALL":
                hrows, bad = home_rows(HOME_EVERYTHING_ORDER, self.app.home_speed)
                if bad:
                    self._finish(f"Stopped: HOME_ALL needs a valid Home speed for {bad} "
                                 "(its panel)", False)
                    return
                # first the check (a PAUSE), then the homing (job 1 of the block plan)
                self._open_pause(k, HOME_ALL_CHECK,
                                 then=lambda k=k, hrows=hrows: self._start_child(
                                     k, hrows, 1, "HOME_ALL"))
        self.starting = False
        self._check_group_done()

    def _start_child(self, k, rows, repeat, label):
        child = SequenceRunner(
            self.app, rows, repeat,
            on_step=lambda gi, step, grp, rep, k=k, label=label: self.on_child(
                k, f"{label}: step {step}" + (f" pass {rep}/{repeat}" if repeat > 1 else "")
                + "  (" + ", ".join(f"{r['action']} {r['axis']}".strip() for r in grp) + ")"),
            on_finish=lambda msg, ok, k=k, label=label: self._child_done(k, label, msg, ok))
        self.children[k] = child
        child.start()

    def _child_done(self, k, label, msg, ok):
        if not self.running:
            return
        self.children.pop(k, None)
        if not ok:
            self._finish(f"Stopped in {label}: {msg}", False)
            return
        self.on_child(k, f"{label}: done ✔")
        self._check_group_done()

    def _wait_done(self, k):
        self.waits.pop(k, None)
        self._check_group_done()

    def _check_group_done(self):
        if (self.running and not self.starting and not self.children and not self.waits
                and self.dialog is None):
            self.gi += 1
            hold = getattr(self.app, "hold_if_paused", None)
            if hold is None or not hold(self._start_group):   # Pause: wait for Continue
                self._start_group()

    def _condition(self, cond, n):
        if cond in ("CLEAR", "DIRTY"):
            cp = getattr(self.app, "camera_page", None)
            clear = getattr(cp, "last_tip", None) is True
            return clear if cond == "CLEAR" else not clear
        if cond == "TOO_DEEP":
            store = getattr(self.app, "positions", None)
            return store is None or n is None or store.sip_too_deep(int(n))
        return False

    def _show_message(self, text):
        """MESSAGE: a window with the text that stays (no waiting); the next one replaces it."""
        self.app.log(f"Main Control MESSAGE: {text}")
        old = getattr(self.app, "main_message", None)
        if old is not None:
            try:
                old.destroy()
            except tk.TclError:
                pass
        d = tk.Toplevel(self.app.root)
        self.app.main_message = d
        d.title("Main Control: message")
        d.transient(self.app.root)
        d.attributes("-topmost", True)
        tk.Label(d, text=text, font=("TkDefaultFont", 18, "bold"), fg="#c0392b",
                 wraplength=640, justify="center", padx=24, pady=18).pack()
        tk.Button(d, text="Close", font=("TkDefaultFont", 12, "bold"), padx=14,
                  command=d.destroy).pack(pady=(0, 14))
        self.app.root.bell()

    # ------------------------------------------------------------- PAUSE
    def _open_pause(self, k, message, then=None):
        d = tk.Toplevel(self.app.root)
        d.title("Main Control: paused")
        d.transient(self.app.root)
        d.attributes("-topmost", True)
        ttk.Label(d, text=message, font=("Segoe UI", 13, "bold"), wraplength=420,
                  padding=16).pack()
        bf = ttk.Frame(d, padding=(16, 0, 16, 14))
        bf.pack()
        tk.Button(bf, text="▶ Continue", bg="#2e8b57", fg="white", font=("Segoe UI", 12, "bold"),
                  command=self._pause_continue, padx=12).pack(side="left", padx=6)
        tk.Button(bf, text="■ Stop", bg="#d9534f", fg="white", font=("Segoe UI", 12, "bold"),
                  command=lambda: self.app.stop_all(), padx=12).pack(side="left", padx=6)
        d.protocol("WM_DELETE_WINDOW", lambda: self.app.stop_all())
        self.dialog, self.paused_k, self.pause_then = d, k, then
        self.on_child(k, f"PAUSE: waiting for Continue  ({message})")
        self.app.root.bell()

    def _close_pause(self):
        if self.dialog is not None:
            try:
                self.dialog.destroy()
            except tk.TclError:
                pass
        self.dialog, self.paused_k = None, None

    def _pause_continue(self):
        k, then = self.paused_k, getattr(self, "pause_then", None)
        self._close_pause()
        self.pause_then = None
        if k is not None:
            self.on_child(k, "PAUSE: continued ✔")
        if then is not None:                 # e.g. HOME_ALL: the homing starts now
            then()
            return
        self._check_group_done()

    # ------------------------------------------------------------- stop
    def on_reply(self, axis, words):
        """The children get the replies themselves (they are in app.runners)."""

    def abort(self, reason="Stopped"):
        if self.running:
            self._finish(reason, False)

    def _finish(self, msg, ok):
        busy = bool(self.children)
        self.running = False
        for wid in self.waits.values():
            self.app.root.after_cancel(wid)
        self.waits = {}
        self._close_pause()
        for child in list(self.children.values()):
            child.abort(msg)                          # their on_finish returns at once now
        self.children = {}
        if not ok and busy:
            self.app.send("STOP")                     # parallel sequences: stop every axis
        self.app.remove_runner(self)
        if self.app.master is self:
            self.app.master = None
        self.on_finish(msg, ok)


class MainSequencePanel(ttk.LabelFrame):
    def __init__(self, parent, app):
        super().__init__(parent, text="Main Control  (a sequence of saved sequences; "
                                      "same step number = at the same time)")
        self.app = app
        self.runner = None
        self.rows: list[dict] = []
        # Undo (user, 2026-12-06): the queue before each change, newest last
        self.undo_stack: list[list[dict]] = []
        self._last_rows: list[dict] = []
        self.child_text = {}
        self.step_head = ""
        pad = {"padx": 3, "pady": 2}

        # --- table (the queue)
        cols = ("step", "action", "what", "value")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=8,
                                 selectmode="browse")
        for c, title, w, anchor in [("step", "Step", 50, "center"), ("action", "Action", 90, "center"),
                                    ("what", "Sequence / message", 330, "w"),
                                    ("value", "Repeat / ms", 90, "center")]:
            self.tree.heading(c, text=title)
            self.tree.column(c, width=w, anchor=anchor, stretch=(c == "what"))
        self.tree.grid(row=0, column=0, columnspan=6, sticky="nsew", **pad)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=6, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("odd", background="#eef3fb")
        self.tree.tag_configure("even", background="#ffffff")
        self.tree.tag_configure("active", background="#ffe08a")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._load_selected_into_editor())
        self.detail_var = tk.StringVar(value="")
        self.detail_lbl = ttk.Label(self, textvariable=self.detail_var, foreground="#555",
                                    wraplength=600)
        self.detail_lbl.grid(row=1, column=0, columnspan=7, sticky="w", **pad)

        # --- row buttons (two rows: they fit in half the screen)
        rb = ttk.Frame(self)
        rb.grid(row=2, column=0, columnspan=7, sticky="w", **pad)
        self.b_rm = ttk.Button(rb, text="Remove", command=self.remove_row)
        self.b_up = ttk.Button(rb, text="Earlier step", command=lambda: self.shift_row(-1))
        self.b_dn = ttk.Button(rb, text="Later step", command=lambda: self.shift_row(1))
        self.b_ren = ttk.Button(rb, text="Renumber", command=self.renumber)
        self.b_clr = ttk.Button(rb, text="Clear", command=self.clear)
        self.b_save = ttk.Button(rb, text="Save CSV…", command=self.save_csv)
        self.b_load = ttk.Button(rb, text="Load CSV…", command=self.load_csv)
        self.b_check = ttk.Button(rb, text="Check", command=self.check)
        self.b_loop = ttk.Button(rb, text="Loop steps...", command=self.loop_dialog)
        self.b_undo = ttk.Button(rb, text="Undo", command=self.undo)
        self.tree.bind("<Control-z>", lambda e: (self.undo(), "break")[1])
        self.tree.bind("<Control-Z>", lambda e: (self.undo(), "break")[1])
        for i, b in enumerate((self.b_rm, self.b_up, self.b_dn, self.b_ren, self.b_clr,
                               self.b_save, self.b_load, self.b_check, self.b_loop,
                               self.b_undo)):
            b.grid(row=i // 5, column=i % 5, sticky="ew", padx=2, pady=1)

        # --- editor of the selected row, and WAIT / PAUSE / HOME_ALL
        ed = ttk.LabelFrame(self, text="Selected row  ·  WAIT / PAUSE / HOME_ALL", padding=4)
        ed.grid(row=3, column=0, columnspan=7, sticky="ew", **pad)
        self.step_var = tk.StringVar(value="1")
        self.action_var = tk.StringVar(value="RUN")
        self.file_var = tk.StringVar(value="")
        self.value_var = tk.StringVar(value="1")
        self.msg_var = tk.StringVar(value="")
        self.n_var = tk.StringVar(value="")
        for col, text in enumerate(("Step", "Action", "Repeat × / ms / loop", "Message (PAUSE)",
                                    "N")):
            ttk.Label(ed, text=text).grid(row=0, column=col, sticky="w")
        self.step_spin = ttk.Spinbox(ed, from_=1, to=MAX_STEP, textvariable=self.step_var, width=5)
        self.step_spin.grid(row=1, column=0, **pad)
        self.action_box = ttk.Combobox(ed, textvariable=self.action_var, values=MAIN_ACTIONS,
                                       state="readonly", width=10)
        self.action_box.grid(row=1, column=1, **pad)
        self.value_entry = ttk.Entry(ed, textvariable=self.value_var, width=9)
        self.value_entry.grid(row=1, column=2, **pad)
        self.msg_entry = ttk.Entry(ed, textvariable=self.msg_var, width=26)
        self.msg_entry.grid(row=1, column=3, **pad)
        self.n_entry = ttk.Entry(ed, textvariable=self.n_var, width=5)   # {n} blocks
        self.n_entry.grid(row=1, column=4, **pad)
        self.file_lbl = ttk.Label(ed, text="", foreground="#2a6099")
        self.file_lbl.grid(row=2, column=0, columnspan=4, sticky="w", padx=3)
        self.action_box.bind("<<ComboboxSelected>>", lambda e: self._editor_state())
        bf = ttk.Frame(ed)
        bf.grid(row=3, column=0, columnspan=4, sticky="w")
        self.b_add = ttk.Button(bf, text="Add to step", command=self.add_row)
        self.b_ins = ttk.Button(bf, text="Insert as new step", command=self.insert_step)
        self.b_upd = ttk.Button(bf, text="Update row", command=self.update_row)
        for b in (self.b_add, self.b_ins, self.b_upd):
            b.pack(side="left", padx=2)

        # --- run
        run = ttk.Frame(self)
        run.grid(row=4, column=0, columnspan=7, sticky="w", **pad)
        ttk.Label(run, text="Repeat ×").pack(side="left")
        self.repeat_var = tk.StringVar(value="1")
        self.repeat_spin = ttk.Spinbox(run, from_=1, to=MAX_REPEAT, textvariable=self.repeat_var,
                                       width=5)
        self.repeat_spin.pack(side="left", padx=2)
        self.repeat_var.trace_add("write", lambda *_: app.schedule_save())
        # TUBES (user, 2026-12-06): how many tubes go through; loops say e.g. 1..TUBES, so
        # 1 tube or 12 tubes is this one box
        ttk.Label(run, text="Tubes").pack(side="left", padx=(8, 0))
        self.tubes_var = tk.StringVar(value="1")
        self.tubes_spin = ttk.Spinbox(run, from_=1, to=MAX_TUBES, textvariable=self.tubes_var,
                                      width=4)
        self.tubes_spin.pack(side="left", padx=2)
        # the centrifuge holes HOLE gives for this number of tubes (shown when HOLE is used)
        self.holes_var = tk.StringVar(value="")
        self.holes_label = ttk.Label(run, textvariable=self.holes_var, foreground="#555")
        self.holes_label.pack(side="left", padx=(2, 6))
        self.tubes_var.trace_add("write", lambda *_: (app.schedule_save(), self._refresh()))
        self.b_run = tk.Button(run, text="▶ Run Main Control", command=self.run, bg="#2e8b57",
                               fg="white", font=("Segoe UI", 11, "bold"), activebackground="#25744a")
        self.b_run.pack(side="left", padx=4)
        self.b_stop = tk.Button(run, text="■ Stop", command=self.stop, bg="#d9534f", fg="white",
                                font=("Segoe UI", 11, "bold"), activebackground="#c9302c")
        self.b_stop.pack(side="left", padx=2)
        self.status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.status_var, foreground="#555", wraplength=600,
                  justify="left").grid(row=5, column=0, columnspan=7, sticky="w", **pad)
        ttk.Label(self, text="Choose sequences on the right (Sequence selection). Same step = "
                             "at the same time (different axes only). PAUSE waits for Continue; "
                             "HOME_ALL homes every axis. LOOP 1..TUBES ... END_LOOP repeats the "
                             "steps between them for n = 1, 2, ...; N can be n, n+1, 2*n-1. N = HOLE (in "
                             "centrifuge_go_to_position_n) = the balanced centrifuge hole of "
                             "tube n for the Tubes box (2 tubes: 1, 7; 3: 1, 5, 9; ...).",
                  foreground="#777", wraplength=600, justify="left").grid(
            row=6, column=0, columnspan=7, sticky="w", **pad)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self.edit_controls = [self.step_spin, self.action_box, self.value_entry, self.msg_entry,
                              self.n_entry,
                              self.b_add, self.b_ins, self.b_upd, self.b_rm, self.b_up, self.b_dn,
                              self.b_ren, self.b_clr, self.b_load, self.b_check, self.repeat_spin,
                              self.b_loop, self.tubes_spin, self.b_undo]
        self.library = None                      # SequenceLibrary (right half), set by the page
        self._editor_state()

    # ------------------------------------------------------------- from the library
    def add_file(self, name, repeat, parallel=False, n=""):
        """Add a saved sequence to the queue: a new step at the end, or (parallel) into the
        step of the selected row, if it uses other axes than what runs there."""
        if self.runner and self.runner.running:
            messagebox.showwarning("Main Control", "Main Control is running: wait or Stop.")
            return False
        try:
            row = check_main_row(dict(step=1, action="RUN", file=name, value=repeat, n=n))
            if is_main_file(row["file"]):
                load_main_rows(os.path.join(SEQ_DIR, row["file"]))   # loads?
                sub = []
            else:
                sub = load_sub(self.app, row["file"])
                if not uses_n(sub):
                    row["n"] = ""                      # N means nothing to this sequence
                elif isinstance(row["n"], int):        # a formula (n+1) is checked on Run
                    apply_n(sub, row["n"], getattr(self.app, "positions", None))
        except OSError as exc:
            messagebox.showwarning("Add to queue", str(exc))
            return False
        except ValueError as exc:
            messagebox.showwarning("Add to queue", str(exc))
            return False
        if parallel:
            i = self._selected_index()
            if i is None:
                messagebox.showinfo("Add to selected step", "Select a row in the queue (left) "
                                                            "first: the sequence joins its step.")
                return False
            step = self.rows[i]["step"]
            mine = used_names(sub)
            for r in self.rows:
                if r["step"] != step:
                    continue
                if r["action"] == "HOME_ALL":
                    messagebox.showwarning("Add to selected step", f"Step {step} is HOME_ALL: "
                                           "it must be alone in its step.")
                    return False
                if r["action"] == "RUN":
                    try:
                        both = mine & used_names(load_sub(self.app, r["file"]))
                    except ValueError:
                        both = set()
                    if both:
                        messagebox.showwarning(
                            "Add to selected step",
                            f"Not at the same time: {', '.join(sorted(both))} is used by "
                            f"{r['file']} too (step {step}). Add it as a new step instead.")
                        return False
            row["step"] = step
        else:
            row["step"] = self._next_step()
        self._set_rows(self.rows + [row], select_row=row)
        self.status_var.set(f"Added {name} × {row['value']}"
                            + (f", N {row['n']}" if row["n"] != "" else "") + f" as step {row['step']}"
                            + (" (at the same time)" if parallel else ""))
        return True

    def open_file(self, path):
        """Replace the queue by a saved Main Control file (asks first if it isn't empty)."""
        if self.rows and not messagebox.askyesno(
                "Open in queue", f"Replace the {len(self.rows)} rows in the queue by "
                                 f"{os.path.basename(path)}?"):
            return
        self.load_csv(path)

    # ------------------------------------------------------------- editor
    def refresh_files(self):
        if self.library:
            self.library.refresh()

    def _editor_state(self):
        act = self.action_var.get()
        self.file_lbl.configure(text=f"Sequence: {self.file_var.get()}" if act == "RUN"
                                and self.file_var.get() else
                                "RUN: pick the sequence on the right" if act == "RUN" else "")
        self.value_entry.configure(state="normal" if act in ("RUN", "WAIT", "LOOP", "IF")
                                   else "disabled")
        if act == "LOOP" and ".." not in self.value_var.get():
            self.value_var.set("1..TUBES")
        if act == "IF" and self.value_var.get().strip().upper() not in IF_CONDS:
            self.value_var.set("CLEAR")
        self.msg_entry.configure(state="normal" if act in ("PAUSE", "MESSAGE") else "disabled")
        if act == "RUN" and not self.value_var.get().strip():
            self.value_var.set("1")
        with_n = False
        if act == "RUN":
            with_n = self._show_file_detail(self.file_var.get())
        else:
            self.detail_var.set("")
        # N only for a sequence that uses {n} (user, 2026-12-06); otherwise greyed out
        self.n_entry.configure(state="normal" if with_n else "disabled")

    def _show_file_detail(self, name):
        """Shows what the RUN file does; True if it uses {n}."""
        if not name:
            self.detail_var.set("No saved sequences in gui/sequences/ yet: use Save CSV on a page.")
            return False
        if is_main_file(name):
            try:
                rows = load_main_rows(os.path.join(SEQ_DIR, name))
            except (OSError, ValueError) as exc:
                self.detail_var.set(f"⚠ {exc}")
                return False
            self.detail_var.set(f"{name}: a Main Control file, {len(rows)} rows, run as one "
                                "step. N = its n (empty = the n of the loop around it)")
            return True
        try:
            rows = load_sub(self.app, name)
        except ValueError as exc:
            self.detail_var.set(f"⚠ {exc}")
            return False
        steps = len(group_rows(rows))
        self.detail_var.set(f"{name}: {len(rows)} rows in {steps} steps, uses "
                            f"{', '.join(sorted(used_names(rows))) or 'no axes (WAIT only)'}"
                            + (".  Uses {n}: set N" if uses_n(rows) else ""))
        return uses_n(rows)

    def _next_step(self):
        return max((r["step"] for r in self.rows), default=0) + 1

    def _editor_row(self):
        try:
            return check_main_row(dict(step=self.step_var.get(), action=self.action_var.get(),
                                       file=self.file_var.get(), value=self.value_var.get(),
                                       message=self.msg_var.get(), n=self.n_var.get()))
        except ValueError as exc:
            messagebox.showwarning("Invalid row", str(exc))
            return None

    def _set_rows(self, rows, select_row=None):
        self.rows = sort_rows(rows)
        self._refresh(select=self.rows.index(select_row) if select_row in self.rows else None)

    def _load_selected_into_editor(self):
        i = self._selected_index()
        if i is None or (self.runner and self.runner.running):
            return
        r = self.rows[i]
        self.step_var.set(str(r["step"]))
        self.action_var.set(r["action"])
        if r["action"] == "RUN":
            self.file_var.set(r["file"])
        self.value_var.set(str(r["value"]))
        self.msg_var.set(r["message"])
        self.n_var.set(str(r.get("n", "")))
        self._editor_state()

    def _remember(self):
        """Called on every refresh: if the queue changed since last time, keep the old one
        for Undo."""
        if self.rows != self._last_rows:
            self.undo_stack.append(self._last_rows)
            del self.undo_stack[:-MAX_UNDO]
            self._last_rows = copy.deepcopy(self.rows)

    def undo(self):
        if self.runner and self.runner.running:
            return
        if not self.undo_stack:
            self.status_var.set("Nothing to undo.")
            return
        before = len(self.rows)
        self.rows = self.undo_stack.pop()
        self._last_rows = copy.deepcopy(self.rows)    # not a new change
        self._refresh()
        self.step_var.set(str(self._next_step()))
        self.status_var.set(f"Undone: the queue is back to {len(self.rows)} rows (was {before})."
                            + (f"  {len(self.undo_stack)} more undo steps."
                               if self.undo_stack else ""))

    def _refresh(self, select=None, active_step=None):
        self._remember()
        if hasattr(self, "holes_var"):
            t = self.tubes()
            self.holes_var.set(f"Centrifuge: {holes_text(t)}" if uses_hole(self.rows) else "")
            self.holes_label.configure(
                foreground="#c0392b" if unbalanced_batches(t) else "#555")
        self.tree.delete(*self.tree.get_children())
        shade, last = 1, None
        depth = 0
        for i, r in enumerate(self.rows):
            if r["step"] != last:
                shade, last = 1 - shade, r["step"]
            what, value = describe(r)
            if r["action"] in ("END_LOOP", "END_IF", "ELSE"):
                depth = max(0, depth - 1)
            what = "      " * depth + what               # inside a loop / an IF: indented
            if r["action"] in ("LOOP", "IF", "ELSE"):
                depth += 1
            if r["action"] == "LOOP":
                if "TUBES" in r["value"]:
                    try:
                        a, b = loop_range(r["value"], self.tubes())
                        what += f"   (now {a} to {b})"
                    except ValueError:
                        pass
            tag = "active" if r["step"] == active_step else ("odd" if shade else "even")
            iid = self.tree.insert("", "end", values=(r["step"], r["action"], what, value),
                                   tags=(tag,))
            if i == select:
                self.tree.selection_set(iid)
                self.tree.see(iid)
        self.app.schedule_save()

    def _selected_index(self):
        sel = self.tree.selection()
        return self.tree.index(sel[0]) if sel else None

    def add_row(self):
        row = self._editor_row()
        if row:
            self._set_rows(self.rows + [row], select_row=row)
            self.step_var.set(str(row["step"]))

    def insert_step(self):
        row = self._editor_row()
        if not row:
            return
        n = row["step"]
        rows = ([dict(r, step=r["step"] + 1) if r["step"] >= n else r for r in self.rows]
                if any(r["step"] == n for r in self.rows) else list(self.rows))
        self._set_rows(rows + [row], select_row=row)
        self.step_var.set(str(n + 1))

    def update_row(self):
        i = self._selected_index()
        if i is None:
            messagebox.showinfo("Update", "Select a row in the table first.")
            return
        row = self._editor_row()
        if row:
            rows = list(self.rows)
            rows[i] = row
            self._set_rows(rows, select_row=row)

    def remove_row(self):
        i = self._selected_index()
        if i is not None:
            del self.rows[i]
            self._refresh(select=min(i, len(self.rows) - 1) if self.rows else None)

    def shift_row(self, d):
        i = self._selected_index()
        if i is None or self.rows[i]["step"] + d < 1:
            return
        moved = dict(self.rows[i], step=self.rows[i]["step"] + d)
        rows = list(self.rows)
        rows[i] = moved
        self._set_rows(rows, select_row=moved)
        self.step_var.set(str(moved["step"]))

    def renumber(self):
        mapping = {s: k + 1 for k, (s, _) in enumerate(group_rows(self.rows))}
        self.rows = [dict(r, step=mapping[r["step"]]) for r in self.rows]
        self._refresh()
        self.step_var.set(str(self._next_step()))

    def clear(self):
        if self.rows and messagebox.askyesno("Clear", "Remove all rows from Main Control?"):
            self.rows.clear()
            self._refresh()
            self.step_var.set("1")

    # ------------------------------------------------------------- check
    def check(self):
        try:
            subs, flat = check_main_sequence(self.app, self.rows, self.tubes())
        except ValueError as exc:
            messagebox.showwarning("Check: problem found", str(exc))
            self.status_var.set(f"✖ {exc}")
            return
        lines = [f"• {n}: {len(r)} rows, uses {', '.join(sorted(used_names(r))) or 'no axes'}"
                 for n, r in subs.items()]
        loops = any(r["action"] in ("LOOP",) or (r["action"] == "RUN" and is_main_file(r["file"]))
                    for r in self.rows)
        msg = ("Everything is OK: every file loads, parallel steps use different axes"
               + (f", and every loop pass was checked (Tubes = {self.tubes()}: {len(flat)} "
                  "steps in all, every N in its group and taught)." if loops else "."))
        if uses_hole(self.rows):
            warn = balance_warning(self.tubes())
            msg += f"\n\nCentrifuge (HOLE): {holes_text(self.tubes())}." + (
                f"\nWARNING: {warn}" if warn else "")
        messagebox.showinfo("Check", msg + ("\n\n" + "\n".join(lines) if lines else ""))
        self.status_var.set("✔ " + msg)

    def tubes(self):
        try:
            return max(1, min(MAX_TUBES, int(float(self.tubes_var.get()))))
        except (ValueError, AttributeError):
            return 1

    # ------------------------------------------------------------- loop around steps
    def loop_dialog(self):
        """Put a LOOP before one step and an END_LOOP after another (the steps between move
        down by one)."""
        if not self.rows:
            messagebox.showinfo("Loop steps", "The queue is empty.")
            return
        i = self._selected_index()
        s = self.rows[i]["step"] if i is not None else self.rows[0]["step"]
        d = tk.Toplevel(self)
        d.title("Loop steps")
        d.transient(self.winfo_toplevel())
        f = ttk.Frame(d, padding=12)
        f.pack()
        v_from, v_to, v_rng = tk.StringVar(value=str(s)), tk.StringVar(value=str(s)), \
            tk.StringVar(value="1..TUBES")
        for r, (t, v) in enumerate((("From step", v_from), ("To step", v_to),
                                    ("n runs over", v_rng))):
            ttk.Label(f, text=t).grid(row=r, column=0, sticky="w", pady=2)
            ttk.Entry(f, textvariable=v, width=12).grid(row=r, column=1, sticky="w", padx=6)
        ttk.Label(f, text="e.g. 1..8 or 1..TUBES. In the loop, N = n (or n+1, ...).",
                  foreground="#666").grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 8))

        def ok():
            if self.wrap_loop(v_from.get(), v_to.get(), v_rng.get()):
                d.destroy()
        bf = ttk.Frame(f)
        bf.grid(row=4, column=0, columnspan=2, sticky="w")
        ttk.Button(bf, text="Make the loop", command=ok).pack(side="left", padx=(0, 6))
        ttk.Button(bf, text="Cancel", command=d.destroy).pack(side="left")

    def wrap_loop(self, a, b, rng):
        try:
            a, b = int(a), int(b)
            rng = parse_range(rng)
        except ValueError as exc:
            messagebox.showwarning("Loop steps", str(exc) if "LOOP" in str(exc) or "'" in
                                   str(exc) else "From / To must be step numbers.")
            return False
        steps = {r["step"] for r in self.rows}
        if a > b or a not in steps or b not in steps:
            messagebox.showwarning("Loop steps", "From and To must be steps in the queue, "
                                                 "From not after To.")
            return False
        rows = [dict(r, step=r["step"] + (2 if r["step"] > b else 1 if r["step"] >= a else 0))
                for r in self.rows]
        loop = dict(step=a, action="LOOP", file="", value=rng, message="", n="")
        end = dict(step=b + 2, action="END_LOOP", file="", value="", message="", n="")
        self._set_rows(rows + [loop, end], select_row=loop)
        self.status_var.set(f"Loop n = {rng.replace('..', ' to ')} around steps {a + 1}-{b + 1}. "
                            "Set N = n on the rows that should use it (empty = n).")
        return True

    # ------------------------------------------------------------- remember
    def state(self) -> dict:
        return dict(rows=self.rows, repeat=self.repeat_var.get(), tubes=self.tubes_var.get())

    def restore(self, state):
        if not isinstance(state, dict):
            return
        rows = []
        for i, raw in enumerate(state.get("rows", [])):
            try:
                rows.append(check_main_row(raw, default_step=i + 1))
            except (ValueError, AttributeError):
                pass
        self.rows = sort_rows(rows)
        self.repeat_var.set(str(state.get("repeat", "1")))
        self.tubes_var.set(str(state.get("tubes", "1")))
        self._last_rows = copy.deepcopy(self.rows)     # the start: nothing to undo yet
        self.undo_stack.clear()
        self._refresh()
        self.step_var.set(str(self._next_step()))
        if rows:
            self.status_var.set(f"{len(rows)} rows remembered from last time")

    # ------------------------------------------------------------- CSV
    def save_csv(self):
        if not self.rows:
            messagebox.showinfo("Save", "Main Control is empty.")
            return
        os.makedirs(MAIN_DIR, exist_ok=True)
        path = filedialog.asksaveasfilename(
            title="Save Main Control sequence", initialdir=MAIN_DIR, defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("All files", "*.*")])
        if path:
            save_main_rows(path, self.rows)
            self.status_var.set(f"Saved {len(self.rows)} rows to {os.path.basename(path)}")
            self.app.log(f"Main Control saved: {path}")

    def load_csv(self, path=None):
        if path is None:
            os.makedirs(MAIN_DIR, exist_ok=True)
            path = filedialog.askopenfilename(
                title="Load Main Control sequence", initialdir=MAIN_DIR,
                filetypes=[("CSV", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        try:
            rows = load_main_rows(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not load", f"{os.path.basename(path)}:\n{exc}")
            return
        self.rows = sort_rows(rows)
        self._refresh()
        self.step_var.set(str(self._next_step()))
        self.status_var.set(f"Loaded {len(rows)} rows from {os.path.basename(path)}")
        self.app.log(f"Main Control loaded: {path}")

    def set_rows(self, raw_rows, title):
        """Fill the queue from code (the start screen): rows like a CSV's."""
        self.rows = sort_rows([check_main_row(r, default_step=i + 1)
                               for i, r in enumerate(raw_rows)])
        self._refresh()
        self.step_var.set(str(self._next_step()))
        self.status_var.set(f"{title}: {len(self.rows)} rows")
        self.app.log(f"Main Control: {title}")

    # ------------------------------------------------------------- run
    def run(self):
        if not self.app.connected():
            messagebox.showwarning("Not connected", "Connect to the Teensy (or start test mode) first.")
            return
        if self.runner and self.runner.running:
            return
        if self.app.runners:
            messagebox.showwarning("Busy", "Another sequence or homing is still running. "
                                           "Wait for it or press STOP ALL first.")
            return
        try:
            subs, flat = check_main_sequence(self.app, self.rows, self.tubes())
        except ValueError as exc:
            messagebox.showwarning("Cannot run", str(exc))
            self.status_var.set(f"✖ {exc}")
            return
        warn = balance_warning(self.tubes()) if uses_hole(self.rows) else ""
        if warn and not messagebox.askokcancel(
                "Centrifuge not balanced", warn + "\n\nRun anyway?", icon="warning"):
            self.status_var.set("Not started: the centrifuge would not be balanced.")
            return
        try:
            repeat = int(self.repeat_var.get())
        except ValueError:
            repeat = 1
        self.child_text = {}
        self.runner = MasterRunner(self.app, flat, subs, repeat,
                                   on_step=self._on_step, on_child=self._on_child,
                                   on_finish=self._on_finish)
        self._set_editing(False)
        self.runner.start()

    def stop(self):
        if self.runner and self.runner.running:
            self.app.stop_all()

    def _on_step(self, gi, g, rep):
        rows = g["rows"]
        self._refresh(active_step=g["top_step"])
        self.child_text = {}
        self.step_head = (f"Step {g['top_step']}" + (f"  ·  {g['where']}" if g["where"] else "")
                          + f"  ({gi + 1}/{len(self.runner.groups)})")
        if self.runner.repeat > 1:
            self.step_head += f"  pass {rep}/{self.runner.repeat}"
        for k, r in enumerate(rows):
            what, value = describe(r)
            self.child_text[k] = f"{r['action']} {what} {value}".strip()
        self.app.log(f"Main Control: {self.step_head}: "
                     + "; ".join(t for _, t in sorted(self.child_text.items())))
        self._show_status()

    def _on_child(self, k, text):
        self.child_text[k] = text
        self._show_status()

    def _show_status(self):
        lines = [self.step_head] + [f"   • {t}" for _, t in sorted(self.child_text.items())]
        self.status_var.set("\n".join(lines))

    def _on_finish(self, msg, ok):
        self._refresh()
        self._set_editing(True)
        self.status_var.set(msg)
        self.app.log(f"Main Control: {msg}")

    def _set_editing(self, on):
        for w in self.edit_controls:
            if w is self.action_box:
                w.configure(state="readonly" if on else "disabled")
            else:
                w.configure(state="normal" if on else "disabled")
        if on:
            self._editor_state()


# ----------------------------------------------------------------- CSV helpers
def save_main_rows(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=MAIN_FIELDS)
        w.writeheader()
        for r in sort_rows(rows):
            w.writerow({k: r.get(k, "") for k in MAIN_FIELDS})


def load_main_rows(path):
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        fields = [c.strip().lower() for c in (reader.fieldnames or [])]
        reader.fieldnames = fields
        if "action" not in fields:
            raise ValueError("not a Main Control file (no 'action' column)")
        if "file" not in fields and "axis" in fields:
            raise ValueError("this is a page sequence, not a Main Control file: load it on its "
                             "page, or add it here as a RUN row")
        for line_no, raw in enumerate(reader, start=2):
            if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
                continue
            try:
                rows.append(check_main_row(raw, default_step=len(rows) + 1))
            except ValueError as exc:
                raise ValueError(f"line {line_no}: {exc}") from exc
    return rows
