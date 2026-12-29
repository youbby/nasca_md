"""Tests for the shared Markdown structure and explicit offline HTML export."""

import tempfile
import unittest
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from nasca_md.html_export import render_html, save_html
from nasca_md.markdown import Builder, NestedCell
from nasca_md.md_view import literal, parse, table_lines
from nasca_md.model import Report, Stop


class DocumentCheck(HTMLParser):
    """Check that generated tags balance and keep untrusted attributes out."""

    def __init__(self, markup):
        super().__init__()
        self.elements = []
        self.stack = []
        self.feed(markup)
        self.close()
        if self.stack:
            raise AssertionError(f"unclosed elements {self.stack}")

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))
        if tag not in ("input", "meta", "br", "hr"):
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if self.stack.pop() != tag:
            raise AssertionError(f"unexpected closing tag {tag}")


class HtmlExportTests(unittest.TestCase):
    def test_hard_breaks_from_office_and_soft_breaks_in_markdown(self):
        builder = Builder(Report("preview"), True)
        builder.text("기준 2~8℃\v조건 50% 이하")
        md, plain = builder.render()
        self.assertEqual(md, "기준 2~8℃  \n조건 50% 이하\n")
        self.assertEqual(plain, "기준 2~8℃\n조건 50% 이하\n")
        source = md + "\n원본\n문단\n\n다음\\\n줄\n\n> 확인  \n> 완료"
        html = render_html(parse(source), "줄바꿈")
        self.assertIn("<p>기준 2~8℃<br>조건 50% 이하</p>", html)
        self.assertIn("<p>원본 문단</p>", html)
        self.assertIn("<p>다음<br>줄</p>", html)
        self.assertIn("<blockquote>확인<br>완료</blockquote>", html)

    def test_github_styles_and_semantic_markup(self):
        source = (
            "# 업무 계획\n\n[이동](#진행-사항)\n\n## 진행 사항\n\n"
            "**굵게** *강조* ~~기존~~ `R&D`\n\n> 중요 &lt; 4\n\n---\n\n"
            "```python\nprint('3 < 4')\n```\n\n## 진행 사항\n\n## 진행 사항-1"
        )
        html = render_html(parse(source), "업무 & 계획")
        DocumentCheck(html)
        for token in (
            "<!doctype html>", '<meta charset="utf-8">', "<title>업무 &amp; 계획</title>",
            '<article class="markdown-body">', "<style>", '<h1 id="업무-계획">업무 계획</h1>',
            '<a href="#진행-사항">이동</a>', '<h2 id="진행-사항">', '<h2 id="진행-사항-1">',
            '<h2 id="진행-사항-1-1">', "<strong>굵게</strong>", "<em>강조</em>",
            "<del>기존</del>", "<code>R&amp;D</code>", "<blockquote>중요 &lt; 4</blockquote>", "<hr>",
            """<pre><code class="language-python">print('3 &lt; 4')</code></pre>""",
        ):
            self.assertIn(token, html)
        self.assertEqual(literal("A_01, ~~보류~~ 2~8℃"), "A_01, 보류 2~8℃")

    def test_lists_keep_indent_numbering_and_disabled_task_states(self):
        blocks = parse("3. 항목\n   - [x] 완료\n   - [ ] 대기\n     속행\n4. 다음\n- 끝")
        self.assertEqual(blocks[1].text.strip(), "☑  완료")
        self.assertEqual(blocks[2].text.strip(), "☐  대기\n속행")
        html = render_html(blocks, "점검")
        parsed = DocumentCheck(html)
        tasks = [attrs for tag, attrs in parsed.elements if tag == "input"]
        self.assertEqual(len(tasks), 2)
        self.assertTrue(all("disabled" in t for t in tasks))
        self.assertIn("checked", tasks[0])
        self.assertNotIn("checked", tasks[1])
        self.assertIn('<ol start="3">', html)
        self.assertIn("대기<br>속행", html)
        self.assertLess(html.index("<ol "), html.index("<ul>"))
        self.assertLess(html.index("</ul>"), html.index("</ol>"))

    def test_aligned_pipe_table_preserves_format_and_escaped_text(self):
        source = "| 품목 | 수량 | 비고 |\n| :--- | ---: | :-: |\n| **볼트** | 10 | A\\|B<br>`C` |\n| 제품 | 2 | 3 < 4 |"
        table = parse(source)[0]
        self.assertEqual(table.align, ("left", "right", "center"))
        _, lines = table_lines(table, lambda s: len(s) * 12)
        self.assertGreater(lines[-1][1][1][0], lines[1][1][1][0])
        html = render_html([table], "표")
        DocumentCheck(html)
        self.assertIn('<th class="right">수량</th>', html)
        self.assertIn('<td class="left"><strong>볼트</strong></td>', html)
        self.assertIn('<td class="center">A|B<br><code>C</code></td>', html)
        self.assertIn("3 &lt; 4", html)

    def test_nested_office_table_keeps_cell_order_and_literal_data(self):
        builder = Builder(Report("preview"), True)
        inner = NestedCell(["셀 앞", [["구분", "범위"], ["A_01", "2~8℃\n습도 < 70%"]], "셀 뒤"])
        builder.table([["항목", "조건"], ["R&D", inner]])
        md, _ = builder.render()
        self.assertIn("<th>조건</th>", md)
        html = render_html(parse(md), "검사")
        DocumentCheck(html)
        self.assertEqual(html.count("<table>"), 2)
        self.assertEqual(html.count("2~8℃"), 1)
        self.assertIn("R&amp;D", html)
        self.assertNotIn("&amp;amp;", html)
        self.assertIn("2~8℃<br>습도 &lt; 70%", html)
        expected = ["셀 앞", "구분", "A_01", "2~8℃", "셀 뒤"]
        self.assertEqual(sorted(expected, key=html.index), expected)

    def test_no_execution_or_resources_from_markdown(self):
        source = (
            '<script src="file:///x"></script>\n\n'
            '<iframe src="https://invalid.test/"></iframe>\n\n'
            '[테스트](javascript:bad) ![사진](https://invalid.test/p.png)\n\n'
            '[외부](https://invalid.test/a) [로컬](file:///test)\n\n'
            '<table style="background:url(x)"><tr><td onclick="run()">&lt;img src=x&gt;</td></tr></table>\n\n'
            '```js"onload="oops\n</code><script>alert(1)</script>\n```'
        )
        with patch("socket.create_connection", side_effect=AssertionError("network")):
            html = render_html(parse(source), '"><script>bad()</script>')
        parsed = DocumentCheck(html)
        for tag, attrs in parsed.elements:
            self.assertNotIn(tag, {"script", "img", "iframe", "link", "base", "object", "embed", "form"})
            self.assertNotIn("src", attrs)
            self.assertNotIn("href", attrs)
            self.assertNotIn("style", attrs)
            self.assertFalse(any(k.startswith("on") for k in attrs))
        self.assertIn("default-src 'none'", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("[그림] 사진", html)

    def test_save_only_new_html_and_verify_utf8(self):
        markup = render_html(parse("# 제목\n\n🎯"), "검수")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "결과.html"
            save_html(path, markup)
            self.assertEqual(path.read_bytes(), markup.encode())
            with self.assertRaises(FileExistsError):
                save_html(path, "overwrite")
            self.assertEqual(path.read_bytes(), markup.encode())
            with self.assertRaises(Stop):
                save_html(path.with_suffix(".md"), markup)
            with self.assertRaises(Stop):
                save_html(path.with_name("empty.html"), "")
            self.assertEqual(list(path.parent.iterdir()), [path])
            with (
                patch("nasca_md.html_export.write_new"),
                patch.object(Path, "open", return_value=BytesIO(b"changed")),
                self.assertRaises(Stop) as exc,
            ):
                save_html(path, markup)
            self.assertEqual(exc.exception.code, "MISMATCH")
        with self.assertRaises(Stop):
            render_html([], "빈 파일")
