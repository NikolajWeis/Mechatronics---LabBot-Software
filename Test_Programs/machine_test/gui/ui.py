"""
ui.py -- shared look: text size and a scrolling column.

FONT_STEP makes every text in the GUI bigger (points). The fixed fonts in the code
(("Segoe UI", 12) etc.) are already written two points bigger; bump_fonts() adds FONT_STEP
to Tk's own fonts (labels, buttons, entries, tables) and sizes the table rows to fit.
"""
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

FONT_STEP = 2          # +2 pt on Tk's own fonts (the user asked twice for bigger text)

NAMED_FONTS = ("TkDefaultFont", "TkTextFont", "TkFixedFont", "TkMenuFont", "TkHeadingFont",
               "TkCaptionFont", "TkSmallCaptionFont", "TkIconFont", "TkTooltipFont")


def bump_fonts(root):
    """Make Tk's named fonts FONT_STEP points bigger and the table rows tall enough."""
    for name in NAMED_FONTS:
        try:
            f = tkfont.nametofont(name, root=root)
        except tk.TclError:
            continue
        size = f.cget("size")
        if size < 0:                       # negative = pixels
            f.configure(size=size - round(FONT_STEP * 4 / 3))
        else:
            f.configure(size=size + FONT_STEP)
    line = tkfont.nametofont("TkDefaultFont", root=root).metrics("linespace")
    ttk.Style(root).configure("Treeview", rowheight=line + 6)


def row_height(font):
    """Treeview row height that fits this font."""
    return tkfont.Font(font=font).metrics("linespace") + 8


def autowrap(label, container, margin=30):
    """Wrap the label's text at the container's width (follows resizing)."""
    container.bind("<Configure>", lambda e: label.configure(wraplength=max(200, e.width - margin)),
                   add="+")


class ScrollColumn(ttk.Frame):
    """A column that scrolls vertically (scrollbar + mouse wheel) when its content is taller
    than the window. Put widgets in .inner. Call fit_width() after filling it."""

    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, height=200)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.sb.grid(row=0, column=1, sticky="ns")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.canvas.bind("<Enter>", lambda e: self._wheel(True))
        self.canvas.bind("<Leave>", lambda e: self._wheel(False))

    def fit_width(self):
        self.inner.update_idletasks()
        self.canvas.configure(width=self.inner.winfo_reqwidth())

    def _wheel(self, on):
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            if on:
                self.canvas.bind_all(seq, self._on_wheel)
            else:
                self.canvas.unbind_all(seq)

    def _on_wheel(self, e):
        if self.inner.winfo_reqheight() <= self.canvas.winfo_height():
            return                                  # everything fits: nothing to scroll
        step = -1 if (getattr(e, "num", 0) == 4 or e.delta > 0) else 1
        self.canvas.yview_scroll(step, "units")
