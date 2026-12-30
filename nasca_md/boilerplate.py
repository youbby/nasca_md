"""Recognize page furniture across a full Markdown document before Qwen sees individual chunks."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import pairwise

_FENCE = re.compile(r"^ {0,3}(```+|~{3,})")
_HTML = re.compile(r"<(/?)(?:table|pre|code)\b[^>]*>", re.IGNORECASE)
_SLIDE = re.compile(r"^# (?:슬라이드|Slide) +([0-9]{1,5})(?: +· +.*)?$", re.IGNORECASE)
_FIXED = re.compile(r"^(?:\s|[|<>#=]|[-*_]{3,}\s*$|[-*+]\s|[0-9]+[.)]\s|\[[^]]+]:|!\[)")
_NUMBER = r"[0-9]{1,5}"
_UNIT = r"(?:페이지|쪽|pages?|slides?|슬라이드)"
_PAGE = re.compile(
    rf"(?:{_UNIT}\s*(?:번호|no\.?)?|p(?:g?\.|\s))\s*[:#-]?\s*{_NUMBER}"
    rf"(?:\s*(?:/|of)\s*(?:총\s*)?{_NUMBER}\s*{_UNIT}?)?"
    rf"|(?:제\s*)?{_NUMBER}\s*{_UNIT}(?:\s*/\s*(?:총\s*)?{_NUMBER}\s*{_UNIT}?)?"
    rf"|{_NUMBER}\s*(?:/|of)\s*{_NUMBER}\s*{_UNIT}"
    rf"|[-–—]\s*{_NUMBER}(?:\s*/\s*{_NUMBER})?\s*[-–—]", re.IGNORECASE,
)
_FRACTION = re.compile(rf"({_NUMBER})\s*(?:/|of)\s*({_NUMBER})", re.IGNORECASE)
_DIVIDER = re.compile(r"\s*[|｜·•│]\s*|\s+[-–—]\s+")
_FIELD = re.compile(
    r"작성자명?|작성인|발표자명?|작성|발표|보고자|검토자|"
    r"(?:작성|발표|담당|소속)?부서명?|소속|팀명|회사명|작성일자?|발표일자?|보안등급|문서등급|"
    r"author|presenter|presentedby|preparedby|department|dept\.?|company|team", re.IGNORECASE,
)
_STAMP = re.compile(
    r"(?:대\s*외\s*비|사내\s*(?:한|전용|한정)|외부\s*(?:유출|배포)\s*금지|"
    r"(?:strictly )?confidential|internal use only|(?:©|copyright\b).{0,120})", re.IGNORECASE,
)
_GROUP = re.compile(
    r"(?:[\w&·() /-]{1,36}(?:팀|부서|본부|사업부|부문|센터|연구소|그룹|지사|사업장)"
    r"|[\w&·() /-]{0,24}(?:영업|구매|물류|생산|인사|기획|관리|품질|개발|재무|지원|전략|운영|기술|연구)(?:부|실))"
    r"(?:\s*[/·]\s*[가-힣]{2,4}| [가-힣]{2,4} (?:사원|대리|과장|차장|부장|팀장|책임|매니저))?"
)
_NAME = re.compile(r"[가-힣]{2,5}(?: (?:사원|대리|과장|차장|부장|팀장|책임|매니저))?|[A-Za-z.'-]+(?: [A-Za-z.'-]+){1,3}")


@dataclass
class Cleanup:
    protected: set[int] = field(default_factory=set)
    omitted: set[int] = field(default_factory=set)
    pages: int = 0
    repeats: int = 0


def is_fixed(line: str) -> bool:
    return bool(_FIXED.match(line))


def _verbatim(lines: list[str]) -> set[int]:
    """Share Markdown block boundaries with the classifier, including nested HTML tables."""
    protected = set()
    fence = ""
    depth = 0
    front = bool(lines and lines[0] == "---")
    table = False
    for i, line in enumerate(lines):
        if front:
            if i and line in ("---", "..."):
                front = False
        elif fence:
            if line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                fence = ""
        elif not depth and (marker := _FENCE.match(line)):
            fence = marker[1]
        elif depth or _HTML.search(line):
            for tag in _HTML.finditer(line):
                depth = max(0, depth + (-1 if tag[1] else 1))
        else:
            if "|" not in line:
                table = False
            elif not table and i + 1 < len(lines):
                rule = lines[i + 1]
                table = "|" in rule and "-" in rule and bool(re.fullmatch(r"[\s|:-]+", rule))
            if not table and not line.startswith(("    ", "\t", ">")):
                continue
        protected.add(i)
    return protected


def _plain(line: str) -> str:
    text = unicodedata.normalize("NFKC", line)
    text = re.sub(r"\\([-*\[\]])", r"\1", text).replace("**", "")
    return " ".join(text.split())


def _page_part(line: str) -> tuple[int, int, str] | None:
    """Return current, total and any original caption. Zero/zero is an explicit page label."""
    parts = [(line, "")]
    dividers = list(_DIVIDER.finditer(line))
    if dividers:
        first, last = dividers[0], dividers[-1]
        parts.extend(((line[:first.start()], line[first.end():]), (line[last.end():], line[:last.start()])))
    for part, caption in parts:
        text = _plain(part).strip("[]() ")
        if _PAGE.fullmatch(text):
            return 0, 0, caption
        if pair := _FRACTION.fullmatch(text):
            current, total = map(int, pair.groups())
            if 0 < current <= total:
                return current, total, caption
        if re.fullmatch(_NUMBER, text) and int(text):
            return int(text), 0, caption
    return None


def _metadata(text: str) -> tuple[str, str] | None:
    """Only compare the value within the same field, ignoring label spacing and punctuation."""
    if _STAMP.fullmatch(text.strip("[] ")):
        return "stamp", text
    key, colon, value = text.partition(":")
    if not colon:
        match = re.fullmatch(r"(prepared by|presented by|\S+?)\s+(?:[-=]\s*)?(.+)", text, re.IGNORECASE)
        if match and match[1] not in ("발표", "작성"):
            key, value = match.groups()
    key, value = key.replace(" ", "").casefold(), value.strip()
    if value and not value.endswith(("니다", "세요", "다.", "요.", "!", "?")) and all(
        _FIELD.fullmatch(part) for part in key.split("/")
    ):
        return key, value
    return ("group", text) if _GROUP.fullmatch(text) else None


def _attribution(lines, visible, pos, result):
    """PPT can store a caption and its value in separate text boxes."""
    i = visible[pos]
    text = _plain(lines[i])
    key = _metadata(text)
    if key:
        return key, (i,)
    label = text.rstrip(": ").replace(" ", "").casefold()
    if not _FIELD.fullmatch(label) or pos + 1 == len(visible):
        return None, ()
    j = visible[pos + 1]
    if j - i > 2 or j in result.protected or j in result.omitted or len(lines[j]) > 60 or is_fixed(lines[j]):
        return None, ()
    value = _plain(lines[j])
    if not _FIELD.fullmatch(value) and (_NAME.fullmatch(value) or _GROUP.fullmatch(value)):
        return (label, value), (i, j)
    return None, ()


def _edges(visible: list[int], markers: dict[int, int]):
    """First and last visible line of each slide or page, never an arbitrary interior occurrence."""
    edge = {}
    current = 0
    start = 0
    for pos in range(len(visible) + 1):
        if pos < len(visible) and visible[pos] not in markers:
            continue
        # A single line may be the entire content of a slide.
        if pos - start >= 2:
            edge[visible[start]] = ("start", current)
            edge[visible[pos - 1]] = ("end", current)
        if pos < len(visible):
            current = markers[visible[pos]]
            start = pos + 1
    return edge


def _page_numbers(lines: list[str], visible: list[int], result: Cleanup):
    slides = {}
    candidates = {}
    for i in visible:
        line = lines[i]
        if i in result.protected:
            continue
        if slide := _SLIDE.fullmatch(line):
            slides[i] = int(slide[1])
        elif len(line) <= 200 and re.search(r"\d", line) and (
            not is_fixed(line) or _PAGE.fullmatch(line)
        ) and (part := _page_part(line)):
            candidates[i] = part

    # A repeated caption beside an explicit page label is also a footer, even
    # when the company name or slogan has no recognizable metadata label.
    captions = Counter(text for number, _, text in candidates.values() if text and not number)
    edges = _edges(visible, slides)
    groups = defaultdict(list)
    pages = set()
    positions = {index: pos for pos, index in enumerate(visible) if index in candidates}
    for i, (number, total, caption) in candidates.items():
        if caption and not _metadata(_plain(caption)) and captions[caption] < 2:
            continue
        if not number:
            pages.add(i)
            continue
        if total and not slides:
            groups[("ratio", total)].append(i)
        elif i in edges and edges[i][1] == number:
            groups[edges[i][0], total].append(i)
        elif not slides and positions[i]:
            # Without slide boundaries accept bare numbers only in a repeated
            # footer, starting at 1. A numerical series in the body is data.
            before = visible[positions[i] - 1]
            if caption:
                groups["footer", caption].append(i)
            elif before not in result.protected and len(lines[before]) <= 120 and _metadata(_plain(lines[before])):
                groups["footer", lines[before]].append(i)
    for (kind, _), group in groups.items():
        if kind == "footer" and any(candidates[i][0] != n for n, i in enumerate(group, 1)):
            continue
        if len(group) >= 2 and all(
            positions[b] - positions[a] > 1 and candidates[a][0] < candidates[b][0] for a, b in pairwise(group)
        ):
            pages.update(group)
    for i in pages:
        caption = candidates[i][2]
        if caption:
            lines[i] = caption
        else:
            result.omitted.add(i)
    result.pages = len(pages)
    return slides, pages


def _repetitions(lines: list[str], visible: list[int], result: Cleanup, slides: dict[int, int], pages: set[int]):
    # Preserve each distinct attribution once, including when it recurs across Qwen chunks.
    markers = slides or {i: n for n, i in enumerate(sorted(pages), 1)}
    edges = _edges([i for i in visible if i not in pages or i in markers], markers)
    seen = set()
    margins = defaultdict(list)
    for pos, i in enumerate(visible):
        line = lines[i]
        if i in result.omitted or i in result.protected or len(line) > 200 or is_fixed(line):
            continue
        key, indices = _attribution(lines, visible, pos, result)
        if not key and i in pages:
            key, indices = ("caption", line), (i,)
        if key:
            if key in seen:
                result.omitted.update(indices)
                result.repeats += 1
            seen.add(key)
            result.protected.update(indices)
        elif i in edges:
            text = _plain(line)
            if (
                3 <= len(text) <= 64 and not text.endswith(("니다", "세요", "한다"))
                and re.fullmatch(r"[^\W\d_][^\d.!?;:|]*", text)
            ):
                margins[edges[i][0], text].append(i)
    for group in margins.values():
        if len(group) >= 3 and len(group) * 2 >= len(markers):
            result.protected.update(group)
            result.omitted.update(group[1:])
            result.repeats += len(group) - 1


def clean_repetitions(lines: list[str]) -> Cleanup:
    """Modify only the working copy. Keep uncertain numbers and repeated body text."""
    result = Cleanup(protected=_verbatim(lines))
    visible = [i for i, line in enumerate(lines) if line.strip()]
    slides, pages = _page_numbers(lines, visible, result)
    _repetitions(lines, visible, result, slides, pages)

    # PowerPoint emits a separate common section for some footers.
    if slides and result.omitted:
        empty, removed = True, False
        for i in reversed(visible):
            if i in result.omitted:
                removed = True
            elif i not in result.protected and lines[i] == "## 공통" and empty and removed:
                result.omitted.add(i)
            else:
                empty, removed = i in slides, False
    result.protected.update(result.omitted)
    return result
