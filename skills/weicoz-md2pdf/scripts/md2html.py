#!/usr/bin/env python3
"""Markdown → HTML（固定 A4 排版），输出给 build_pdf.sh 打印成 PDF。

用法：
    md2html.py <input.md> [output.html] [--css PATH] [--title TITLE]

- 不传 output.html 时输出到 stdout。
- 样式默认读同目录上一级的 references/style.css，可用 --css 覆盖。
- 只用标准库，不装依赖。
"""

import html
import os
import re
import sys
from urllib.parse import quote

CJK = r"\u2e80-\u9fff\u3000-\u303f\uff00-\uffef\u2018-\u201d\u2026\u2014"


def esc(text):
    return html.escape(text, quote=False)


def resolve_image(src, base_dir):
    if re.match(r"^[a-z]+://", src, re.I):
        return src
    path = src if os.path.isabs(src) else os.path.join(base_dir, src)
    return "file://" + quote(os.path.abspath(path))


def inline(text, base_dir=""):
    out = []
    for idx, seg in enumerate(re.split(r"`([^`]*)`", text)):
        if idx % 2 == 1:
            out.append("<code>" + esc(seg) + "</code>")
            continue
        s = esc(seg)
        s = re.sub(
            r"!\[([^\]]*)\]\(([^)\s]+)\)",
            lambda m: '<img src="%s" alt="%s"/>'
            % (esc(resolve_image(m.group(2), base_dir)), m.group(1)),
            s,
        )
        s = re.sub(
            r"\[([^\]]+)\]\(([^)\s]+)\)",
            lambda m: '<a href="%s">%s</a>' % (m.group(2), m.group(1)),
            s,
        )
        s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", s)
        s = re.sub(r"~~([^~]+)~~", r"<del>\1</del>", s)
        out.append(s)
    return "".join(out)


def join_lines(lines):
    """段内换行合并：中文之间不加空格，西文之间加一个空格。"""
    text = ""
    for line in lines:
        chunk = line.strip()
        if not text:
            text = chunk
            continue
        if re.search(r"[%s]$" % CJK, text) or re.match(r"[%s]" % CJK, chunk):
            text += chunk
        else:
            text += " " + chunk
    return text


def is_table_start(lines, i):
    if i + 1 >= len(lines):
        return False
    if not lines[i].strip().startswith("|"):
        return False
    sep = lines[i + 1].strip()
    return bool(re.match(r"^\|?[\s:|-]+\|[\s:|-]*$", sep)) and "-" in sep


def split_row(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def aligns_of(sep):
    out = []
    for cell in split_row(sep):
        left = cell.startswith(":")
        right = cell.endswith(":")
        out.append("center" if left and right else "right" if right else "left")
    return out


def strip_frontmatter(lines):
    if not lines or lines[0].strip() != "---":
        return lines
    for j in range(1, min(len(lines), 60)):
        if lines[j].strip() in ("---", "..."):
            return lines[j + 1 :]
    return lines


def convert(src_text, base_dir=""):
    lines = strip_frontmatter(src_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"))
    out = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence = stripped[:3]
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith(fence):
                buf.append(esc(lines[i]))
                i += 1
            i += 1
            out.append("<pre>" + "\n".join(buf) + "</pre>")
            continue

        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            level = len(m.group(1))
            out.append("<h%d>%s</h%d>" % (level, inline(m.group(2), base_dir), level))
            i += 1
            continue

        if re.match(r"^\s*([-*_])(\s*\1){2,}\s*$", line):
            out.append("<hr/>")
            i += 1
            continue

        if is_table_start(lines, i):
            head = split_row(lines[i])
            aligns = aligns_of(lines[i + 1])
            i += 2
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            t = ['<table><thead><tr>']
            for idx, cell in enumerate(head):
                cls = ' class="narrow"' if len(cell) <= 4 else ""
                align = ' style="text-align:%s"' % aligns[idx] if idx < len(aligns) else ""
                t.append("<th%s%s>%s</th>" % (cls, align, inline(cell, base_dir)))
            t.append("</tr></thead><tbody>")
            for row in rows:
                t.append("<tr>")
                for idx, cell in enumerate(row):
                    align = ' style="text-align:%s"' % aligns[idx] if idx < len(aligns) else ""
                    t.append("<td%s>%s</td>" % (align, inline(cell, base_dir)))
                t.append("</tr>")
            t.append("</tbody></table>")
            out.append("".join(t))
            continue

        m = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", line)
        if m:
            items = []
            while i < n:
                mm = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", lines[i])
                if not mm:
                    break
                indent = len(mm.group(1).replace("\t", "  "))
                ordered = bool(re.match(r"\d", mm.group(2)))
                items.append((indent, ordered, mm.group(3)))
                i += 1
            html_list = []
            stack = []
            for indent, ordered, text in items:
                tag = "ol" if ordered else "ul"
                while stack and indent < stack[-1][0]:
                    html_list.append("</li></%s>" % stack.pop()[1])
                if not stack or indent > stack[-1][0]:
                    html_list.append("<%s>" % tag)
                    stack.append((indent, tag))
                elif stack[-1][1] != tag:
                    html_list.append("</li></%s><%s>" % (stack.pop()[1], tag))
                    stack.append((indent, tag))
                else:
                    html_list.append("</li>")
                html_list.append("<li>" + inline(text, base_dir))
            while stack:
                html_list.append("</li></%s>" % stack.pop()[1])
            out.append("".join(html_list))
            continue

        if stripped.startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            out.append("<blockquote>%s</blockquote>" % inline(join_lines(buf), base_dir))
            continue

        if stripped == "":
            i += 1
            continue

        buf = []
        while i < n and lines[i].strip() and not re.match(
            r"^\s*(#{1,6}\s|```|~~~|\||>|[-*+]\s|\d+[.)]\s)", lines[i]
        ) and not re.match(r"^\s*([-*_])(\s*\1){2,}\s*$", lines[i]):
            buf.append(lines[i])
            i += 1
        out.append("<p>%s</p>" % inline(join_lines(buf), base_dir))
    return "\n".join(out)


def main(argv):
    args = [a for a in argv[1:]]
    css_path = None
    title = None
    rest = []
    k = 0
    while k < len(args):
        if args[k] == "--css" and k + 1 < len(args):
            css_path = args[k + 1]
            k += 2
        elif args[k] == "--title" and k + 1 < len(args):
            title = args[k + 1]
            k += 2
        else:
            rest.append(args[k])
            k += 1
    if not rest:
        sys.stderr.write(__doc__)
        return 2
    src_path = os.path.abspath(rest[0])
    with open(src_path, encoding="utf-8-sig") as fh:
        src = fh.read()
    if css_path is None:
        css_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "references",
            "style.css",
        )
    with open(css_path, encoding="utf-8") as fh:
        css = fh.read()
    if title is None:
        m = re.search(r"^#\s+(.*)$", src, re.M)
        title = m.group(1).strip() if m else os.path.basename(src_path)[:-3]
    body = convert(src, os.path.dirname(src_path))
    doc = (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<title>%s</title>\n<style>\n%s\n</style>\n</head>\n<body>\n%s\n</body>\n</html>\n"
        % (esc(title), css, body)
    )
    if len(rest) > 1:
        with open(rest[1], "w", encoding="utf-8") as fh:
            fh.write(doc)
        sys.stderr.write("html ok: %s\n" % rest[1])
    else:
        sys.stdout.write(doc)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
