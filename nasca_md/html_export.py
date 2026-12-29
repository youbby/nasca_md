"""Render the viewed Markdown as a single portable HTML page without remote resources."""

from __future__ import annotations

import re
from html import escape
from pathlib import Path

from .md_view import Block, ListItem, Table, inline, literal
from .model import Stop
from .service import write_new

_CSS = """\
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; background: #fff; }
.markdown-body {
  max-width: 1012px;
  margin: 32px auto;
  padding: 32px;
  color: #1f2328;
  background: #fff;
  border: 1px solid #d1d9e0;
  border-radius: 6px;
  font: 16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", "Malgun Gothic", sans-serif;
  word-break: keep-all;
  overflow-wrap: anywhere;
}
.markdown-body > :first-child { margin-top: 0; }
.markdown-body > :last-child { margin-bottom: 0; }
p, pre, blockquote, ul, ol, table { margin: 0 0 16px; }
h1, h2, h3, h4, h5, h6 { margin: 24px 0 16px; font-weight: 600; line-height: 1.25; }
h1, h2 { padding-bottom: .3em; border-bottom: 1px solid #d1d9e0; }
h1 { font-size: 2em; }
h2 { font-size: 1.5em; }
h3 { font-size: 1.25em; }
h4 { font-size: 1em; }
h5, h6 { font-size: .875em; }
h6 { color: #59636e; }
strong, th { font-weight: 600; }
a, .link { color: #0969da; text-decoration: underline; text-underline-offset: 2px; }
.image, blockquote { color: #59636e; }
blockquote { border-left: .25em solid #d1d9e0; padding: 0 1em; }
hr { height: .25em; margin: 24px 0; background-color: #d1d9e0; border: 0; }
ul, ol { padding-left: 2em; }
li + li { margin-top: .25em; }
li ul, li ol { margin: .25em 0 0; }
li.task { list-style: none; }
.task input { margin: 0 .45em 0 -1.4em; vertical-align: middle; }
code, pre { font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; }
code { padding: .2em .4em; background: #eff1f3; border-radius: 6px; font-size: 85%; }
pre { padding: 16px; background: #f6f8fa; border-radius: 6px; line-height: 1.45; overflow: auto; }
pre code { background: transparent; padding: 0; white-space: pre; overflow-wrap: normal; }
table { border-collapse: collapse; display: block; width: max-content; max-width: 100%; overflow: auto; }
tr { background: #fff; }
tbody tr:nth-child(odd) { background: #f6f8fa; }
th, td { border: 1px solid #d1d9e0; padding: 6px 13px; vertical-align: top; overflow-wrap: normal; }
th { text-align: left; }
.left { text-align: left; }
.center { text-align: center; }
.right { text-align: right; }
:is(th, td) table { margin: .4em 0; }
@media (max-width: 1030px) {
  .markdown-body { padding: 20px; margin: 0 auto; border: 0; }
}
@media (max-width: 600px) {
  .markdown-body { padding: 16px; }
  th, td { padding: 5px 8px; }
}
@media print {
  .markdown-body { margin: 0; padding: 0; border: 0; max-width: none; }
  pre code { white-space: pre-wrap; overflow-wrap: anywhere; }
  table { display: table; width: 100%; table-layout: fixed; overflow: visible; }
  th, td { padding: 4px 6px; overflow-wrap: anywhere; }
  tr, pre { break-inside: avoid; }
  h1, h2, h3 { break-after: avoid; }
}"""

_TAGS = {"bold": "strong", "italic": "em", "mono": "code", "strike": "del"}


def _inline_html(text: str) -> str:
    parts = []
    for span in inline(text):
        value = escape(span.text, quote=False).replace("\n", "<br>")
        if tag := _TAGS.get(span.style):
            parts.append(f"<{tag}>{value}</{tag}>")
        elif span.style == "link" and span.target.startswith("#"):
            parts.append(f'<a href="{escape(span.target)}">{value}</a>')
        elif span.style in ("link", "image"):
            # The target is a tooltip, never an external href or a resource to fetch.
            parts.append(f'<span class="{span.style}" title="{escape(span.target)}">{value}</span>')
        else:
            parts.append(value)
    return "".join(parts)


def _table_html(table: Table) -> str:
    lines = ["<table>", "<thead>"]
    for i, row in enumerate(table.rows):
        if i == 1:
            lines.extend(("</thead>", "<tbody>"))
        tag = "td" if i else "th"
        lines.append("<tr>")
        for j, cell in enumerate(row):
            alignment = table.align[j] if j < len(table.align) else ""
            attrs = f' class="{alignment}"' if alignment in ("left", "center", "right") else ""
            if (i, j) in table.markup:
                content = _inline_html(table.markup[i, j])
            else:
                content = "".join(
                    _table_html(part) if isinstance(part, Table) else escape(part, quote=False).replace("\n", "<br>")
                    for part in cell
                )
            lines.append(f"  <{tag}{attrs}>{content}</{tag}>")
        lines.append("</tr>")
    lines.append("</tbody>" if len(table.rows) > 1 else "</thead>")
    lines.append("</table>")
    return "\n".join(lines)


def _list_html(items: list[ListItem]) -> str:
    lines = []
    levels: list[tuple[int, str]] = []

    def end_list():
        _, tag = levels.pop()
        lines.append(f"</li></{tag}>")

    for item in items:
        tag = "ol" if item.ordered else "ul"
        while levels and levels[-1][0] > item.indent:
            end_list()
        if levels and levels[-1][0] == item.indent and levels[-1][1] != tag:
            end_list()
        if not levels or levels[-1][0] < item.indent:
            start = int(item.marker[:-1]) if item.ordered else 1
            attr = f' start="{start}"' if start != 1 else ""
            lines.append(f"<{tag}{attr}>")
            levels.append((item.indent, tag))
        else:
            lines.append("</li>")
        if item.checked is None:
            prefix = "<li>"
        else:
            checked = " checked" if item.checked else ""
            prefix = f'<li class="task"><input type="checkbox" disabled{checked}>'
        lines.append(prefix + _inline_html(item.body))
    while levels:
        end_list()
    return "\n".join(lines)


def _body(blocks: list[Block]) -> str:
    parts = []
    anchors = {}
    i = 0
    while i < len(blocks):
        block = blocks[i]
        i += 1
        if isinstance(block, Table):
            parts.append(_table_html(block))
        elif isinstance(block, ListItem):
            start = i - 1
            while i < len(blocks) and isinstance(blocks[i], ListItem):
                i += 1
            parts.append(_list_html(blocks[start:i]))
        elif block.kind == "pre":
            lang = block.language
            attr = f' class="language-{lang}"' if re.fullmatch(r"[a-zA-Z0-9_+.-]+", lang) else ""
            parts.append(f"<pre><code{attr}>{escape(block.text, quote=False)}</code></pre>")
        elif block.kind == "rule":
            parts.append("<hr>")
        elif re.fullmatch(r"h[1-6]", block.kind):
            slug = re.sub(r"[^\w -]", "", literal(block.text).lower()).strip().replace(" ", "-") or "section"
            anchor = slug
            n = anchors.get(slug, 0)
            while anchor in anchors:
                n += 1
                anchor = f"{slug}-{n}"
            anchors[slug] = n
            anchors.setdefault(anchor, 0)
            parts.append(f'<{block.kind} id="{anchor}">{_inline_html(block.text)}</{block.kind}>')
        elif block.kind == "quote":
            parts.append(f"<blockquote>{_inline_html(block.text)}</blockquote>")
        else:
            parts.append(f"<p>{_inline_html(block.text)}</p>")
    return "\n".join(parts)


def render_html(blocks: list[Block], title: str) -> str:
    """Render only recognized structures. Never pass arbitrary source markup through."""
    if not blocks:
        raise Stop("NO_HTML", "읽기 화면에서 표시할 수 있는 문서를 선택하세요.")
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{escape(title)}</title>
<style>
{_CSS}
</style>
</head>
<body>
<article class="markdown-body">
{_body(blocks)}
</article>
</body>
</html>
"""


def save_html(path: Path, markup: str) -> None:
    """Use the same exclusive creation and UTF-8 byte check as Markdown output."""
    if not markup:
        raise Stop("NO_HTML", "저장할 HTML이 없습니다.")
    write_new(path, markup, ".html")
    expected = markup.encode("utf-8")
    try:
        with path.open("rb") as stream:
            if stream.read(len(expected) + 1) == expected:
                return
    except OSError:
        pass
    raise Stop("MISMATCH", "HTML 저장 후 파일을 확인하지 못했습니다. 저장한 파일과 권한을 확인하세요.")
