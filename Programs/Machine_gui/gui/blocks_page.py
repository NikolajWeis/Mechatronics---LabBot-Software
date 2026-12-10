"""
blocks_page.py -- the Building Blocks page (user, 2026-12-03).

Building blocks are small sequences, one job each ("pick tube 1 from the tray", "collect
MagBeads solution", ...), that Main Control strings together. They live in
gui/sequences/building_blocks/ (sub-folders per kind of job) as ordinary sequence CSVs.

Left:  the blocks (a tree of that folder) and a description of the selected one (what it
       expects and what it leaves; saved in building_blocks/descriptions.json).
Right: the normal sequence editor, but with EVERY axis, servo, rod and the lid, so a block
       can e.g. move Z1 and the pump together. Save CSV / Load CSV work in the blocks folder.

The rules for every block are in the building-block plan (README, "Building blocks"):
no homing, gantry blocks start and end at Safe travel height, entry -> position -> action ->
leave, station hand-offs end / start at the station's entry.
"""

import copy
import json
import os
import tkinter as tk
from tkinter import messagebox, ttk

from axes import AXES, LIDS, RODS, SEQ_FOLDERS, SERVOS
from positions import replace_file, uses_n
from sequence import SEQ_DIR, SequencePanel, folder_order, group_rows, load_rows

BLOCKS_FOLDER = SEQ_FOLDERS["blocks"]
BLOCKS_DIR = os.path.join(SEQ_DIR, BLOCKS_FOLDER)
DESC_FILE = os.path.join(BLOCKS_DIR, "descriptions.json")


def load_descriptions():
    try:
        with open(DESC_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_descriptions(d):
    os.makedirs(BLOCKS_DIR, exist_ok=True)
    tmp = DESC_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2, sort_keys=True)
        f.write("\n")
    replace_file(tmp, DESC_FILE)


class BlocksPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.desc = load_descriptions()
        self.columnconfigure((0, 1), weight=1, uniform="half")
        self.rowconfigure(0, weight=1)

        # ---- left: the blocks + description
        left = ttk.LabelFrame(self, text="Building blocks  (gui/sequences/building_blocks/)",
                              padding=6)
        left.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        ttk.Label(left, text="One job per block. Select one: it opens in the editor on the "
                             "right, where you change it and Save CSV. Main Control adds "
                             "blocks from its 'Building Blocks' tab.", foreground="#666", wraplength=600, justify="left").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse")
        self.tree.grid(row=1, column=0, sticky="nsew")
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        sb.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._on_select())
        bf = ttk.Frame(left)
        bf.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Button(bf, text="New block", command=self.new_block).pack(side="left", padx=(0, 4))
        ttk.Button(bf, text="Refresh", command=self.refresh).pack(side="left")
        self.info_var = tk.StringVar(value="")
        ttk.Label(left, textvariable=self.info_var, foreground="#2a6099", wraplength=600,
                  justify="left").grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 2))
        ttk.Label(left, text="Description (what it expects, what it leaves, notes):").grid(
            row=4, column=0, columnspan=2, sticky="w")
        self.desc_text = tk.Text(left, height=6, wrap="word", font=("Segoe UI", 10))
        self.desc_text.grid(row=5, column=0, columnspan=2, sticky="ew")
        self.b_desc = ttk.Button(left, text="Save description", command=self.save_description)
        self.b_desc.grid(row=6, column=0, sticky="w", pady=(4, 0))

        # ---- right: the editor with every axis / servo / rod / lid
        self.sp = SequencePanel(self, app, "Building Blocks", list(AXES),
                                servos=list(SERVOS) + list(RODS) + list(LIDS),
                                folder=BLOCKS_FOLDER)
        self.sp.grid(row=0, column=1, sticky="nsew", padx=4, pady=4)
        self.sp.on_saved = self._saved           # a new block shows up in the list at once
        self.loaded = None                       # the block now in the editor (selection)
        self.snapshot = []                       # its rows as loaded / saved: unsaved changes?
        self.bind("<Map>", lambda e: self.refresh())
        self.refresh()

    # ------------------------------------------------------------- list
    def refresh(self):
        sel = self.tree.selection()
        keep = sel[0] if sel else None
        opened = {i for i in self._all_items() if self.tree.item(i, "open")}
        self.tree.delete(*self.tree.get_children())
        os.makedirs(BLOCKS_DIR, exist_ok=True)
        nodes = {"": ""}
        for root, dirs, files in os.walk(BLOCKS_DIR):
            dirs.sort(key=folder_order)
            rel = os.path.relpath(root, BLOCKS_DIR).replace(os.sep, "/")
            rel = "" if rel == "." else rel
            parent = nodes[rel]
            for d in dirs:
                sub = f"{rel}/{d}" if rel else d
                iid = f"dir:{sub}"
                nodes[sub] = self.tree.insert(parent, "end", iid=iid, text=d + "/",
                                              open=(iid in opened or not opened))
            for f in sorted(files):
                if f.lower().endswith(".csv"):
                    name = f"{rel}/{f}" if rel else f
                    self.tree.insert(parent, "end", iid=name, text=f[:-4])
        if keep and self.tree.exists(keep):
            self.tree.selection_set(keep)
            self.tree.see(keep)
        self._selected()

    def _all_items(self, parent=""):
        out = []
        for i in self.tree.get_children(parent):
            out.append(i)
            out += self._all_items(i)
        return out

    def _picked(self):
        sel = self.tree.selection()
        return sel[0] if sel and not sel[0].startswith("dir:") else None

    def _selected(self):
        name = self._picked()
        self.b_desc.configure(state="normal" if name else "disabled")
        self.desc_text.delete("1.0", "end")
        if not name:
            self.info_var.set("Select a block." if self.tree.get_children() else
                              "No blocks yet: make one on the right and Save CSV.")
            return
        self.desc_text.insert("end", self.desc.get(name, ""))
        try:
            rows, _ = load_rows(os.path.join(BLOCKS_DIR, name), list(AXES),
                                list(SERVOS) + list(RODS) + list(LIDS),
                                getattr(self.app, "positions", None))
            used = sorted({r["axis"] for r in rows if r.get("axis")})
            self.info_var.set(f"{name}: {len(rows)} rows in {len(group_rows(rows))} steps, "
                              f"uses {', '.join(used) or 'nothing'}"
                              + (".  Uses {n}: set N next to Run (Main Control: N on the row)"
                                 if uses_n(rows) else ""))
        except (OSError, ValueError) as exc:
            self.info_var.set(f"{name}: can't be used yet: {exc}")

    # ------------------------------------------------------------- actions
    def _unsaved(self):
        return bool(self.sp.rows) and self.sp.rows != self.snapshot

    def _on_select(self):
        """A block was clicked: show its info and open it in the editor at once (user,
        2026-12-05), unless the editor holds unsaved changes the user wants to keep."""
        self._selected()
        name = self._picked()
        if not name or name == self.loaded:
            return
        if self.sp.runner and self.sp.runner.running:
            self.info_var.set(self.info_var.get() + "   (not opened: a block is running)")
            return
        if self.info_var.get().startswith(f"{name}: can't be used yet"):
            return                               # the info line says why
        if self._unsaved() and not messagebox.askyesno(
                "Building Blocks", "The editor has unsaved changes"
                + (f" ({self.loaded})" if self.loaded else "") + ".\n\nOpen "
                f"{name} anyway and lose them?"):
            return
        self.open_selected()

    def open_selected(self):
        name = self._picked()
        if not name:
            return
        if self.sp.runner and self.sp.runner.running:
            messagebox.showwarning("Building Blocks", "A block is running: wait or Stop.")
            return
        self.sp.load_csv(os.path.join(BLOCKS_DIR, name))
        self.loaded = name
        self.snapshot = copy.deepcopy(self.sp.rows)

    def _saved(self):
        self.snapshot = copy.deepcopy(self.sp.rows)
        self.refresh()

    def new_block(self):
        if self.sp.runner and self.sp.runner.running:
            return
        if self.sp.rows and not messagebox.askyesno(
                "New block", "Clear the editor for a new block? (Save CSV first if you "
                             "want to keep what's in it.)"):
            return
        self.sp.rows = []
        self.loaded, self.snapshot = None, []
        self.tree.selection_set(())
        self.sp._refresh()
        self.sp.step_var.set("1")
        self.sp.status_var.set("New block: add rows, then Save CSV (into building_blocks/).")

    def save_description(self):
        name = self._picked()
        if not name:
            return
        text = self.desc_text.get("1.0", "end").strip()
        if text:
            self.desc[name] = text
        else:
            self.desc.pop(name, None)
        save_descriptions(self.desc)
        self.info_var.set(f"Description of {name} saved ✔")
