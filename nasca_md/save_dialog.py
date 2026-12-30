"""Resolve Markdown names on the Tk thread before starting a conversion."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from tkinter import simpledialog, ttk

from .files import WriteTarget, numbered_path, split_number
from .md_jobs import SavePlan
from .model import Stop
from .theme import BG, BLUE, ERROR, FONT, MUTED, PANEL


@dataclass
class BatchChoices:
    """Remember 'apply to remaining conflicts' only for this click of Convert."""

    reserved: set[Path]
    remaining: int
    repeat: str = ""


def _markdown_name(text: str) -> str:
    name = text.strip()
    stem = name[:-3] if name.lower().endswith(".md") else name
    if not stem or stem.endswith((".", " ")) or stem.startswith("~$") or re.search(r'[<>:"/\\|?*\x00-\x1f]', stem):
        raise ValueError("폴더 경로와 특수 문자를 제외한 파일 이름을 입력하세요.")
    name = stem + ".md"
    reserved = os.path.isreserved(name) if hasattr(os.path, "isreserved") else PureWindowsPath(name).is_reserved()
    if reserved or len(name.encode("utf-16-le")) > 510:
        raise ValueError("Windows에서 사용할 수 있는 더 짧은 파일 이름을 입력하세요.")
    return name


def _renamed(plan: SavePlan, name: str, reserved: set[Path]) -> SavePlan | None:
    def rename(item):
        return WriteTarget(item.path.with_name(name)) if item else None

    candidate = SavePlan(rename(plan.raw), rename(plan.final))
    if any(p in reserved or p.exists() or p.is_symlink() for p in candidate.paths):
        return None
    return candidate


def _suggest(plan: SavePlan, reserved: set[Path]) -> SavePlan:
    base, number = split_number(plan.paths[0])
    while True:
        number += 1
        name = numbered_path(base, number).name
        if candidate := _renamed(plan, name, reserved):
            return candidate


def choose_outputs(
    parent, source: Path, *, raw: Path | None = None, final: Path | None = None,
    batch: BatchChoices | None = None, history: str = "",
) -> SavePlan | None:
    """None cancels the whole action. An empty plan skips one batch item."""
    reserved = batch.reserved if batch else set()
    blocked = ""

    def inspect(path):
        nonlocal blocked
        if path is None:
            return None
        if path in reserved:
            blocked = "이번 작업에서 다른 문서가 사용할 이름입니다. 새 이름을 지정하세요."
        elif path == source:
            blocked = "정리할 원문을 보호하려면 다른 이름으로 저장하세요."
        try:
            return WriteTarget.inspect(path)
        except (OSError, Stop):
            blocked = "대상 경로나 파일 상태를 확인할 수 없어 덮어쓸 수 없습니다."
            return WriteTarget(path)

    plan = SavePlan(inspect(raw), inspect(final))
    exists = any(item and item.version for item in (plan.raw, plan.final))
    if not blocked and not history and not exists:
        return plan
    if batch and batch.repeat:
        if batch.repeat == "skip":
            return SavePlan()
        if batch.repeat == "overwrite" and exists and not blocked:
            return plan
        if batch.repeat == "rename":
            return _suggest(plan, reserved)
    return _NameDialog(parent, source, plan, blocked, batch, history).result


class _NameDialog(simpledialog.Dialog):
    def __init__(self, parent, source, plan, blocked, batch, history):
        self.source, self.plan = source, plan
        self.reserved = batch.reserved if batch else set()
        self.blocked, self.batch, self.history = blocked, batch, history
        self.exists = any(item and item.version for item in (plan.raw, plan.final))
        self.apply_all = None
        super().__init__(parent, "파일 이름 중복" if self.exists or blocked else "재변환 확인")

    def body(self, master):
        self.configure(background=BG)
        master.configure(background=BG, padx=10, pady=4)
        master.columnconfigure(0, weight=1)
        title = "같은 이름의 파일이 있습니다." if self.exists or self.blocked else "기존 변환 이력이 있습니다."
        ttk.Label(master, text=title, foreground=BLUE, font=(FONT, 12, "bold")).grid(sticky="w", pady=(6, 8))
        width = min(540, self.winfo_screenwidth() - 80)
        master.columnconfigure(0, minsize=width)
        ttk.Label(master, text=f"입력 문서    {self.source}", wraplength=width).grid(sticky="w")
        if self.history:
            ttk.Label(master, text=self.history, foreground=MUTED, wraplength=width).grid(sticky="w")
        panel = ttk.Frame(master, style="Panel.TFrame", padding=(10, 8))
        panel.grid(sticky="ew", pady=(10, 8))
        for item in (self.plan.raw, self.plan.final):
            if item:
                note = "기존 파일" if item.version else "새 파일"
                if self.plan.raw and self.plan.final:
                    role = "변환 원문" if item == self.plan.raw else "정리본"
                    note = f"{role} · {note}"
                ttk.Label(panel, text=note, background=PANEL, foreground=MUTED).pack(anchor="w")
                ttk.Label(panel, text=str(item.path), background=PANEL, wraplength=width - 20).pack(anchor="w")
        if self.blocked:
            ttk.Label(master, text=self.blocked, wraplength=width, foreground=ERROR).grid(sticky="w")
        else:
            self.overwrite = ttk.Button(
                master, text="대상 파일 덮어쓰기" if self.exists else "다시 변환",
                style="Choice.TButton", command=lambda: self.finish("overwrite", self.plan),
            )
            self.overwrite.grid(sticky="ew", pady=3)
        row = ttk.Frame(master)
        row.grid(sticky="ew", pady=3)
        name = _suggest(self.plan, self.reserved).paths[0].name
        self.rename_button = ttk.Button(row, text="파일 이름 변경", style="Choice.TButton", command=self.rename)
        self.rename_button.pack(side="left")
        self.entry = ttk.Entry(row, width=30)
        self.entry.pack(side="left", expand=True, fill="x", padx=(6, 0))
        self.entry.insert(0, name)
        self.entry.xview_moveto(1.0)
        if self.batch:
            self.skip = ttk.Button(master, text="이 파일 건너뛰기", style="Choice.TButton",
                                   command=lambda: self.finish("skip", SavePlan()))
            self.skip.grid(sticky="ew", pady=3)
        self.error = ttk.Label(master, foreground=ERROR, wraplength=width)
        return self.rename_button

    def buttonbox(self):
        row = ttk.Frame(self)
        row.pack(fill="x", padx=15, pady=(4, 14))
        if self.batch and self.batch.remaining:
            self.apply_all = ttk.Checkbutton(row, text="나머지 중복 파일에도 같은 작업 적용")
            self.apply_all.state(["!alternate", "!selected"])
            self.apply_all.pack(side="left")
        ttk.Button(row, text="취소", width=9, command=self.cancel).pack(side="right")
        self.entry.bind("<Return>", self.rename)
        self.rename_button.bind("<Return>", self.rename)
        self.bind("<Escape>", self.cancel)

    def rename(self, _event=None):
        try:
            candidate = _renamed(self.plan, _markdown_name(self.entry.get()), self.reserved)
            if not candidate:
                raise ValueError("이미 사용 중인 이름입니다. 다른 이름을 입력하세요.")
        except (ValueError, OSError) as exc:
            self.error.configure(text=str(exc) if isinstance(exc, ValueError) else "저장 경로를 확인하세요.")
            self.error.grid(sticky="w", pady=(2, 0))
            self.entry.focus_set()
            return
        self.finish("rename", candidate)

    def finish(self, action, plan):
        if self.apply_all and self.apply_all.instate(["selected"]):
            self.batch.repeat = action
        self.result = plan
        self.cancel()
