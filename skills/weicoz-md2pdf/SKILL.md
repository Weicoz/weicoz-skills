---
name: weicoz-md2pdf
version: 1.0.0
description: 把 Markdown 转成固定 A4 排版的 PDF。用户说“转成 PDF”“转 PDF 发我”“这份 md 出个 PDF”“把所有 md 都转 PDF”“格式要统一”时用这个 skill。一条命令出成品，中文不会变方块，表格不塌列，代码块保留 ASCII 对齐。
---

# weicoz-md2pdf

Markdown 进，PDF 出。**所有 md 走同一套样式**，不许每次临时改字号、改边距、改字体——否则同一批交付物会长得不一样。

## 一条命令

```bash
scripts/build_pdf.sh <input.md> [output.pdf]
```

- 省略 `output.pdf` 时输出到 md 同目录同名文件。
- `--keep-html` 保留中间 HTML 便于排查；`--css PATH` 换样式（默认 `references/style.css`）。
- Chrome 路径自动找（macOS 的 Chrome / Chromium / Edge / Brave，以及 PATH 里的 google-chrome、chromium）。找不到时用 `CHROME_BIN=/path/to/chrome` 指定。

批量：

```bash
for f in *.md; do scripts/build_pdf.sh "$f"; done
```

## 固定格式（改之前先想清楚为什么）

| 项 | 值 |
| --- | --- |
| 纸张 | A4，页边距 18mm / 16mm / 16mm |
| 正文 | 11pt，行高 1.75，两端对齐 |
| 中文字体 | `Heiti SC` 主、`Songti SC` 兜底（**必须**，见下方坑） |
| 标题 | h1 19pt 居中；h2 14pt 带左侧竖线；h3 12pt；h4 11pt |
| 表格 | 9.5pt，全宽，表头灰底 `#f0f0f0`，边框 `#bbb`，跨页重复表头，行不跨页断开 |
| 代码块 | Menlo 9pt，灰底，`white-space: pre`（ASCII 图不能折行） |
| 短表头 | ≤4 字的表头加 `nowrap`，避免「序号」「位置」被挤成一字一行 |

样式全在 `references/style.css`，要改就改这里，别在 md 里塞 HTML。

## 转换器做了什么

`scripts/md2html.py` 只用 Python 标准库，覆盖技术文档常见语法：

- 标题 h1–h6、段落、粗体、斜体、行内代码、删除线、链接、图片（相对路径自动转成 `file://` 绝对路径）
- 有序与无序列表，按缩进识别嵌套
- 表格，含 `:---:` 对齐标记
- 代码块 ```` ``` ```` 与 `~~~`，保留原始缩进
- 引用块、分隔线
- 段内换行合并：中文之间不加空格，西文之间补一个空格
- 自动剥离 YAML frontmatter

## 必须校验（出成品前）

1. `pdfinfo out.pdf | grep Pages` —— 页数合理，不是 1 页也不是 40 页。
2. `pdffonts out.pdf` —— 必须看到 `emb yes sub yes` 的 CID TrueType（`STHeitiSC`）。**看不到就是中文会变方块**，脚本会以 exit 5 报错。
3. `pdftoppm -f 1 -l 1 -r 100 -png out.pdf /tmp/chk` 看首页；再挑一个含宽表的页看有没有塌列。

## 坑（踩过的，别再踩）

- **字体**：headless Chrome 里 `PingFang SC`、`Hiragino Sans GB`、裸 `sans-serif` 不嵌字，导出的 PDF 中文全变豆腐块，`pdffonts` 只剩 Menlo。必须用 `Heiti SC` 或 `Songti SC`。
- **不要用 `sips` 校验 PDF**：对新生成的 PDF 渲染不可信，会显示空白或豆腐。用 `pdftoppm`；`qlmanage -t` 只出第一页。
- **没有 pandoc / weasyprint / wkhtmltopdf** 也不要装，Chrome headless 已经够用且中文字体可控。
- **表格窄列**：Chrome 会自动压缩短列表头，把「序号」压成竖排。转换器已对 ≤4 字表头加 `nowrap`；手工加宽列宽这类事不要做。
- **代码块里的中文**：ASCII 图含中文时按两列宽计算再对齐，等宽字体不会帮你补位。

## 交付

- 生成后覆盖同名 PDF，保持链接不变（飞书云文档用 `lark-cli drive +upload --file-token` 原位覆盖）。
- 客户版文档不写版本号、用途、免责、签字区；日期可以写在标题里。

## 相关 skill

- 客户玩法规则正文 → `weicoz-gameplay-rules`（先出 md，再来这里转 PDF）
- 功能清单 xlsx → `weicoz-custom-feature-checklist`（xlsx 不走本 skill）
