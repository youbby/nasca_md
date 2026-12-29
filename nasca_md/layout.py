"""Reading order for PowerPoint. Coordinates are fractions of the whole slide."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Box:
    left: float
    top: float
    right: float
    bottom: float

    def contains(self, inner: Box, tolerance: float = 0.0) -> bool:
        return (
            self.left - tolerance <= inner.left
            and self.top - tolerance <= inner.top
            and self.right + tolerance >= inner.right
            and self.bottom + tolerance >= inner.bottom
        )


@dataclass
class ReadingOrder:
    # Sections hold indexes, never OCR text or duplicated Office objects.
    sections: list[tuple[str, list[int]]]
    split: bool = False
    confirmed: bool = False


def _span(boxes, indexes):
    return min(boxes[i].top for i in indexes), max(boxes[i].bottom for i in indexes)


def _columns(boxes, indexes, cut, tolerance, words):
    left = [i for i in indexes if boxes[i].right <= cut + tolerance]
    right = [i for i in indexes if boxes[i].right > cut + tolerance]
    if not left or not right:
        return None
    lt, lb = _span(boxes, left)
    rt, rb = _span(boxes, right)
    # A diagonal sequence of paragraphs is not two parallel columns.
    if min(lb, rb) <= max(lt, rt):
        return None
    lc = sum(boxes[i].left + boxes[i].right for i in left) / (2 * len(left))
    rc = sum(boxes[i].left + boxes[i].right for i in right) / (2 * len(right))
    if not lc < 0.50 < rc or rc - lc < 0.23:
        return None
    # Two tables can touch exactly at a shared edge. A true overlap, even a
    # small one, requires an OCR gap before we treat the frames as columns.
    gap = min(boxes[i].left for i in right) - max(boxes[i].right for i in left)
    confirmed = False
    score = len(indexes) + min(len(left), len(right))
    if words:
        y0, y1 = min(lt, rt), max(lb, rb)
        active = [w for w in words if y0 <= (w.top + w.bottom) / 2 <= y1]
        n_left = sum(w.right <= cut - 0.006 for w in active)
        n_right = sum(w.left >= cut + 0.006 for w in active)
        crossing = len(active) - n_left - n_right
        if min(n_left, n_right) and not crossing:
            confirmed = True
            score += len(indexes)
        elif crossing and min(n_left, n_right):
            score -= min(len(indexes), crossing * 2)
    if gap < -0.00001 and not confirmed:
        return None
    return left, right, score, confirmed


def reading_order(boxes: list[Box], words: list[Box] | None = None) -> ReadingOrder:
    """Find a gutter between 28% and 72%, respecting full-width separators.

    Content that spans a candidate cut divides the slide into independent
    horizontal bands. Only a band with text on BOTH sides can be rearranged.
    """
    order = sorted(range(len(boxes)), key=lambda i: (boxes[i].top, boxes[i].left))
    best = ReadingOrder([("", order)])
    if len(boxes) < 2:
        return best
    best_score = 0
    # Allow half the 1% scan step for edges between sample points, plus up
    # to 1% of frame padding on each side when word positions are available.
    tolerance = 0.01501 if words else 0.00501
    for pct in range(28, 73):
        cut = pct / 100
        sections = []
        pending = []
        band = []
        score = 0
        confirmed = False
        for index in [*order, None]:
            if index is not None and (
                boxes[index].right <= cut + tolerance or boxes[index].left >= cut - tolerance
            ):
                band.append(index)
                continue
            cols = _columns(boxes, band, cut, tolerance, words)
            if cols:
                left, right, band_score, checked = cols
                if pending:
                    sections.append(("공통" if sections else "", pending))
                    pending = []
                sections.extend((("왼쪽", left), ("오른쪽", right)))
                confirmed |= checked
                score += band_score
            else:
                pending.extend(band)
            band = []
            if index is not None:
                pending.append(index)
        if pending:
            sections.append(("공통" if sections else "", pending))
        score -= abs(cut - 0.5)
        if score > best_score:
            best = ReadingOrder(sections, split=True, confirmed=confirmed)
            best_score = score
    return best
