"""Compact desktop controls using the GXW viewer's palette and sizing."""

from __future__ import annotations

import tkinter as tk
from tkinter import font, ttk

BG = "#eceff5"
HEADER = "#c5cfe7"
TAB = "#ffdb90"
PANEL = "#ffffff"
SURFACE = "#eeecdf"
EDGE = "#b4bdd1"
GRID = "#cececa"
BORDER = "#a7aec0"
TEXT = "#15191f"
MUTED = "#46536b"
BLUE = "#1750ac"
ERROR = "#bb2028"
FONT = "맑은 고딕"
DOCUMENT_FONT_SIZE = 11
SELECTION = "#c9e0ff"


def styles(root):
    root.option_add("*Font", (FONT, 9))
    root.option_add("*TCombobox*Listbox.background", SURFACE)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    style = ttk.Style(root)
    style.theme_use("clam")
    face = (FONT, 9)
    line = font.Font(root=root, font=face).metrics("linespace")
    style.configure(".", font=face, foreground=TEXT, background=BG, selectbackground=SELECTION,
                    selectforeground=TEXT, bordercolor=BORDER, focuscolor=BLUE)
    style.configure("Panel.TFrame", background=PANEL)
    style.configure("Panel.TLabel", background=PANEL)
    style.configure("Band.TFrame", background=HEADER)
    style.configure("Band.TLabel", background=HEADER, padding=(5, 3), font=(FONT, 9, "bold"))
    style.configure("Count.TLabel", background=HEADER, padding=(6, 2))
    style.configure("Note.TLabel", foreground=MUTED, padding=(5, 2))
    style.configure("Empty.TLabel", background=PANEL, foreground=MUTED, padding=6)
    style.configure("Status.TLabel", padding=(6, 2))
    style.configure("Tools.TFrame", relief="raised", borderwidth=1, padding=(4, 3))
    style.configure("Status.TFrame", relief="sunken", borderwidth=1)
    style.configure("TSeparator", background=EDGE)
    for name in ("TButton", "TMenubutton", "Toolbutton"):
        style.configure(name, font=face, padding=(6, 2), width=0, foreground=TEXT, background=BG,
                        lightcolor=PANEL, darkcolor=PANEL, bordercolor=BORDER, arrowcolor=MUTED)
        style.map(name, background=[("disabled", SURFACE), ("selected", TAB), ("pressed", "#c8dee6"),
                                    ("active", "#e7f2f5")],
                  foreground=[("disabled", "#75858f"), ("selected", TEXT)],
                  bordercolor=[("focus", BLUE), ("active", BLUE)])
    style.configure("Main.TButton", background=TAB, bordercolor="#bf8332",
                    lightcolor="#fffad7", darkcolor="#d19c4f")
    style.map("Main.TButton", background=[("disabled", BG), ("pressed", "#ffcb72"), ("active", "#ffe8ad")],
              foreground=[("disabled", MUTED)])
    style.configure("Choice.TButton", background=PANEL, foreground=BLUE, anchor="w",
                    padding=(12, 8), font=(FONT, 10, "bold"))
    style.map("Choice.TButton", background=[("pressed", SELECTION), ("active", "#e7f2f5")])
    style.configure("Toolbutton", padding=(10, 3), relief="raised")
    style.map("Toolbutton", relief=[("selected", "raised"), ("active", "raised")],
              lightcolor=[("selected", "#fffad7")], darkcolor=[("selected", "#d19c4f")])
    style.configure("TCheckbutton", background=BG, padding=(3, 1))
    style.map("TCheckbutton", background=[("active", SELECTION)], foreground=[("disabled", MUTED)])
    for name in ("TEntry", "TCombobox"):
        style.configure(name, fieldbackground=PANEL, background=PANEL, bordercolor=BORDER, arrowcolor=MUTED,
                        lightcolor=PANEL, darkcolor=PANEL, padding=(5, 3))
        style.map(name, fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)],
                  bordercolor=[("focus", BLUE)])
    style.configure("TNotebook", background=HEADER, tabmargins=(2, 2, 0, 0), borderwidth=0)
    style.configure("TNotebook.Tab", padding=(11, 3), background=BG, font=face, bordercolor=BORDER)
    style.map("TNotebook.Tab", background=[("selected", TAB), ("active", SELECTION)],
              foreground=[("disabled", MUTED), ("selected", TEXT)], expand=[("selected", (0, 0, 0, 0))])
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                    font=face, rowheight=max(22, line + 4), bordercolor=BORDER)
    style.configure("Nav.Treeview", rowheight=max(21, line + 3), indent=16)
    style.configure("Treeview.Heading", background=SURFACE, font=face, padding=(4, 2), relief="raised",
                    lightcolor=SURFACE, darkcolor=SURFACE, bordercolor=BORDER)
    style.map("Treeview", background=[("selected", SELECTION)], foreground=[("selected", TEXT)])
    for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(name, background=BORDER, troughcolor=SURFACE, bordercolor=SURFACE, arrowcolor=MUTED,
                        lightcolor=BORDER, darkcolor=BORDER, arrowsize=12, gripcount=0)
        style.map(name, background=[("active", "#a6bdc8")])
    style.configure("TProgressbar", background=BLUE, troughcolor=SURFACE, thickness=5, borderwidth=0)


def icon(parent, kind):
    """Draw the 16px toolbar and tree symbols locally, without an icon package."""
    image = tk.PhotoImage(master=parent, width=16, height=16)

    def box(color, *coords):
        image.put(color, to=coords)

    if kind == "folder":
        box("#ad7723", 1, 3, 8, 7)
        box("#ffe496", 2, 4, 7, 6)
        box("#ad7723", 1, 5, 15, 14)
        box("#f6ca5c", 2, 6, 14, 13)
        box("#fff1bb", 2, 6, 14, 8)
    elif kind == "windows":
        for x, y, ink in ((1, 1, "#b45526"), (4, 5, "#3368ac")):
            box(ink, x, y, x + 11, y + 10)
            box(PANEL, x + 1, y + 3, x + 10, y + 9)
        box("#88abdf", 6, 9, 13, 10)
        box("#88abdf", 6, 11, 11, 12)
    else:
        ink = {"md": "#5c72a8", "inspect": "#38875d", "html": "#a3491a"}[kind]
        box(ink, 2, 1, 14, 15)
        box(PANEL, 3, 2, 13, 14)
        for y in (4, 7, 10):
            box(ink, 5, y, 11, y + 1)
        if kind == "inspect":
            box(ink, 8, 7, 14, 13)
            box("#d6f5e4", 9, 8, 13, 12)
            box(ink, 13, 12, 16, 15)
        elif kind == "html":
            box("#fff3df", 3, 2, 13, 14)
            for step in range(3):
                for y in (8 - step, 8 + step):
                    box(ink, 4 + step, y, 6 + step, y + 1)
                    box(ink, 10 - step, y, 12 - step, y + 1)
    return image


def status_bar(parent, variable, *fields):
    bar = ttk.Frame(parent, style="Status.TFrame")
    bar.pack(side="bottom", fill="x")
    ttk.Label(bar, textvariable=variable, style="Status.TLabel", width=12).pack(side="left", expand=True, fill="x")
    for value in fields:
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", pady=2)
        content = {"textvariable": value} if isinstance(value, tk.Variable) else {"text": value}
        ttk.Label(bar, style="Status.TLabel", **content).pack(side="left")


def pack_scrolled(widget, *, horizontal=True, on_scroll=None):
    """Pack a tree or text area together with the scrollbars it needs."""
    def scrollbar(side, axis, orient, view):
        bar = ttk.Scrollbar(widget.master, orient=orient, command=view)
        bar.pack(side=side, fill=axis)
        if on_scroll is None:
            return bar.set

        def update(first, last):
            bar.set(first, last)
            on_scroll()

        return update

    if horizontal:
        widget.configure(xscrollcommand=scrollbar("bottom", "x", "horizontal", widget.xview))
    widget.configure(yscrollcommand=scrollbar("right", "y", "vertical", widget.yview))
    widget.pack(fill="both", expand=True)


class GridTree(ttk.Treeview):
    """Draw cell dividers only across the visible rows of a flat document list."""

    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self._redraw = None
        self._rules = []
        for event in ("<Configure>", "<Map>", "<ButtonRelease-1>", "<B1-Motion>"):
            self.bind(event, self._schedule, add="+")

    def pack_table(self):
        pack_scrolled(self, on_scroll=self._schedule)

    def _schedule(self, _event=None):
        if self._redraw is None:
            self._redraw = self.after_idle(self._draw)

    def _draw(self):
        self._redraw = None
        width, height = self.winfo_width() - 1, self.winfo_height() - 1
        segments = []
        y = 2
        while y < height and not (item := self.identify_row(y)):
            y += 5
        if y < height and (bounds := self.bbox(item)):
            left, top, total, step = bounds
            right, start = min(width, left + total), max(1, left)
            bottom = top
            while bottom < height and self.identify_row(bottom + 1):
                bottom += step
                if bottom <= height:
                    segments.append((start, bottom - 1, right - start, 1))
            for column in self["columns"]:
                left += self.column(column, "width")
                if 1 < left <= width:
                    segments.append((left - 1, top, 1, min(bottom, height) - top))
        while len(self._rules) < len(segments):
            rule = tk.Frame(self, bg=GRID, bd=0, highlightthickness=0)
            rule.bind("<Button-1>", lambda e: self.event_generate(
                "<Button-1>", x=e.widget.winfo_x() + e.x, y=e.widget.winfo_y() + e.y
            ))
            self._rules.append(rule)
        for rule, (x, y, w, h) in zip(self._rules, segments, strict=False):
            rule.place(x=x, y=y, width=w, height=h)
        for rule in self._rules[len(segments):]:
            rule.place_forget()

    def destroy(self):
        if self._redraw is not None:
            self.after_cancel(self._redraw)
        super().destroy()
