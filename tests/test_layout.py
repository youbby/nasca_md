import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from nasca_md.layout import Box, reading_order
from nasca_md.markdown import Builder, NestedCell
from nasca_md.model import Report, Stop
from nasca_md.powerpoint import _content_box, _group_tables, _Item, _table_rows
from nasca_md.readers import _word_table


class Collection(list):
    @property
    def Count(self):
        return len(self)


class Range:
    def __init__(self, start, end, text):
        self.Start, self.End = start, end
        self.text = text
        self.TextRetrievalMode = SimpleNamespace(IncludeHiddenText=True, IncludeFieldCodes=True)

    @property
    def Duplicate(self):
        return Range(self.Start, self.End, self.text)

    def SetRange(self, start, end):
        self.Start, self.End = start, end

    @property
    def Text(self):
        if self.TextRetrievalMode.IncludeHiddenText or self.TextRetrievalMode.IncludeFieldCodes:
            raise AssertionError("hidden fields requested")
        return self.text[(self.Start, self.End)]


def word_table(depth, start, end, text, *children):
    cell = SimpleNamespace(
        Range=Range(start, end, text), RowIndex=1, ColumnIndex=1,
        NestingLevel=depth, Tables=Collection(children),
    )
    return SimpleNamespace(
        Range=SimpleNamespace(Start=start, End=end, Cells=Collection([cell])),
        NestingLevel=depth, Tables=Collection(children), Uniform=True,
    )


class NestedTableTests(unittest.TestCase):
    def test_recursive_offsets_siblings_and_html_escaping(self):
        fragments = {
            (0, 12): "앞 <img> & 1|2",
            (12, 20): "1차",
            (20, 26): "세부 45%",
            (26, 35): "1차 후",
            (35, 44): "중간",
            (44, 60): "두 번째 표",
            (60, 72): "표 뒤\r\x07",
        }
        inside = word_table(3, 20, 26, fragments)
        first = word_table(2, 12, 35, fragments, inside)
        second = word_table(2, 44, 60, fragments)
        outer = word_table(1, 0, 72, fragments, second, first)
        out = Builder(Report("preview"), True)
        _word_table(outer, out)
        md, plain = out.render()
        self.assertIn("앞 &lt;img&gt; &amp; 1|2<table>", md)
        self.assertNotIn("<img>", md)
        self.assertNotIn("\x07", md)
        self.assertEqual(md.count("<table>"), 4)
        self.assertEqual(md.count("</table>"), 4)
        self.assertEqual(plain.splitlines(), [s.strip("\r\x07") for s in fragments.values()])
        self.assertEqual(md.count("45%"), 1)
        self.assertLess(md.index("중간"), md.index("두 번째 표"))
        self.assertLess(md.index("두 번째 표"), md.index("표 뒤"))
        probe = Builder(Report("probe"), False)
        _word_table(outer, probe)
        self.assertEqual(probe.report.counts, out.report.counts)
        self.assertEqual(probe.report.counts["nested_tables"], 3)
        self.assertEqual(probe.report.counts["cells"], 4)
        self.assertEqual(probe._blocks, [])
        self.assertNotIn("세부", json.dumps(probe.report.public(), ensure_ascii=False))

    def test_total_budget_applies_to_children(self):
        rows = [[NestedCell(["start", [["a", "b"]]])]]
        with patch("nasca_md.markdown.MAX_CELLS", 2), self.assertRaises(Stop):
            Builder(Report("convert"), True).table(rows)
        with patch("nasca_md.markdown.MAX_TABLE_DEPTH", 1), self.assertRaises(Stop):
            Builder(Report("convert"), True).table(rows)

    def test_invalid_ranges_are_not_flattened_or_duplicated(self):
        bad = word_table(2, 5, 40, {})
        with self.assertRaises(Stop) as exc:
            _word_table(word_table(1, 0, 20, {}, bad), Builder(Report("preview"), True))
        self.assertEqual(exc.exception.code, "TABLE_LAYOUT")

    def test_powerpoint_only_groups_table_inside_one_cell(self):
        def table(box, text):
            cell = SimpleNamespace(
                Left=box.left, Top=box.top, Width=box.right - box.left, Height=box.bottom - box.top,
                TextFrame=SimpleNamespace(TextRange=SimpleNamespace(Text=text)),
            )
            obj = SimpleNamespace(
                Rows=SimpleNamespace(Count=1), Columns=SimpleNamespace(Count=1),
                Cell=lambda r, c: SimpleNamespace(Shape=cell),
            )
            return _Item(SimpleNamespace(Table=obj), box, True)

        outer = table(Box(0, 0, 0.6, 1), "외부")
        child = table(Box(0.2, 0.3, 0.5, 0.6), "내부")
        overlap = table(Box(0.55, 0.3, 0.9, 0.7), "독립")
        self.assertEqual(_group_tables([outer, overlap, child], 1, 1), [outer, overlap])
        out = Builder(Report("preview"), True)
        out.table(_table_rows(outer))
        self.assertEqual(out.render()[0].count("<table>"), 2)
        self.assertEqual(out.render()[1].splitlines(), ["외부", "내부"])


class SlideOrderTests(unittest.TestCase):
    def test_touching_tables_stay_under_their_own_headings(self):
        for edge in (0.5, 0.474, 0.628):
            boxes = [
                Box(.04, .08, .32, .15), Box(.64, .08, .95, .15),
                Box(.04, .24, edge, .8), Box(edge, .24, .96, .8),
            ]
            for words in (None, [Box(.08, .28, .31, .34), Box(.65, .28, .83, .34)]):
                plan = reading_order(boxes, words)
                self.assertEqual(plan.sections, [("왼쪽", [0, 2]), ("오른쪽", [1, 3])])
                self.assertEqual(plan.confirmed, bool(words))

    def test_ocr_can_resolve_small_frame_overlap_only_with_a_clear_gutter(self):
        boxes = [Box(.03, .2, .51, .6), Box(.49, .2, .97, .6)]
        words = [Box(.12, .24, .34, .3), Box(.64, .24, .9, .3)]
        self.assertFalse(reading_order(boxes).split)
        self.assertTrue(reading_order(boxes, words).confirmed)
        self.assertFalse(reading_order(boxes, words + [Box(.42, .24, .56, .3)]).split)

    def test_full_width_bands_and_columns(self):
        boxes = [
            Box(.03, .10, .97, .17),
            Box(.54, .21, .95, .26), Box(.04, .22, .46, .27),
            Box(.54, .41, .95, .51), Box(.03, .42, .46, .49),
            Box(.03, .9, .95, .95),
        ]
        result = reading_order(boxes, [Box(.1, .22, .3, .25), Box(.55, .22, .72, .25)])
        self.assertTrue(result.confirmed)
        self.assertEqual(
            result.sections, [("", [0]), ("왼쪽", [2, 4]), ("오른쪽", [1, 3]), ("공통", [5])],
        )

    def test_single_column_diagonal_and_irregular_order(self):
        for boxes in (
            [], [Box(.02, .2, .98, .4)],
            [Box(.6, .7, .9, .8), Box(.05, .3, .4, .5)],
            [Box(.03, .2, .8, .35), Box(.1, .5, .95, .8)],
        ):
            result = reading_order(boxes)
            self.assertFalse(result.split)
            self.assertEqual(sorted(result.sections[0][1]), list(range(len(boxes))))

    def test_ocr_never_creates_or_removes_source_shapes(self):
        boxes = [Box(.01, .2, .36, .4), Box(.39, .2, .89, .5)]
        for words in (None, [], [Box(.1, .21, .89, .25)]):
            plan = reading_order(boxes, words)
            self.assertTrue(plan.split)
            self.assertFalse(plan.confirmed)
            self.assertEqual([i for _, values in plan.sections for i in values], [0, 1])

    def test_overlapping_frames_use_real_text_bounds(self):
        shaped = []
        for left, right, ink in ((.03, .65, .04), (.5, .98, .55)):
            text = SimpleNamespace(BoundLeft=ink, BoundWidth=0.22)
            shape = SimpleNamespace(TextFrame=SimpleNamespace(TextRange=text))
            shaped.append(_Item(shape, Box(left, .2, right, .5), False))
        self.assertFalse(reading_order([i.box for i in shaped]).split)
        self.assertTrue(reading_order([_content_box(i, 1) for i in shaped]).split)
