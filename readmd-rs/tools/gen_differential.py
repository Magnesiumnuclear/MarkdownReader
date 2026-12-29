"""用原版（app/）對同一批輸入算出答案，寫成 Rust 測試資料 tests/data/differential_cases.rs。

比對三件事：
1. 編碼偵測 `document._decode(raw)` -> (文字, 編碼名稱)
2. front matter `document.split_front_matter(text)` -> (屬性表的鍵值, 剝掉之後的內文)
3. Markdown `document.markdown_to_html(text)` -> 標題 id、連結目標、圖片（src, alt）

執行（在 repo 根目錄或任何地方都可以）：
    py -3.13 -X utf8 readmd-rs/tools/gen_differential.py
只讀原版程式、不改它；輸出檔是產生的，不要手改。
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRATE = HERE.parent
REPO = CRATE.parent
sys.path.insert(0, str(REPO))

from app import document, language  # noqa: E402

OUT = CRATE / "tests" / "data" / "differential_cases.rs"


def rs_str(text: str) -> str:
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif " " <= ch <= "~":
            out.append(ch)
        else:
            out.append("\\u{%x}" % ord(ch))
    return '"' + "".join(out) + '"'


def rs_bytes(raw: bytes) -> str:
    out = []
    for b in raw:
        if 0x20 <= b < 0x7F and b not in (0x22, 0x5C):
            out.append(chr(b))
        else:
            out.append("\\x%02x" % b)
    return 'b"' + "".join(out) + '"'


def rs_str_list(items: list[str]) -> str:
    return "&[" + ", ".join(rs_str(s) for s in items) + "]"


# ---------------------------------------------------------------- 編碼
DECODE_INPUTS: list[bytes] = [
    b"",
    b"hello\nworld",
    "中文 Markdown".encode("utf-8"),
    b"\xef\xbb\xbf" + "有 BOM 的中文".encode("utf-8"),
    "UTF-16 小端".encode("utf-16"),
    b"\xfe\xff" + "UTF-16 大端".encode("utf-16-be"),
    "UTF-32".encode("utf-32"),
    b"\x00\x00\xfe\xff" + "x".encode("utf-32-be"),
    "繁體中文測試，標點符號。".encode("cp950"),
    "简体中文的文件内容".encode("gbk"),
    "€ 符號與碁".encode("cp950"),
    "日本語のテキスト".encode("shift_jis"),
    b"caf\xe9 xy",
    b"caf\xe9 x",
    b"\xff\xfe\x00",
    b"\xef\xbb\xbf\xff\xfe",
    b"\x00\xd8a\x00",
    bytes(range(256)),
    "a\r\nb\r\n".encode("utf-8"),
    "# 標題\n\n內文".encode("utf-8-sig"),
]

# ---------------------------------------------------------------- front matter
FRONT_MATTER_INPUTS: list[str] = [
    "---\ntitle: 筆記\ntags: [a, b]\n---\n# 內文\n",
    "---\ntitle: \"引號\"\nauthor: 'Sam'\n---\nbody",
    "---\ntags:\n  - one\n  - two\n---\n",
    "---\ntags:\n- one\n-\n- three\n---\nx",
    "---\nmeta:\n  a: 1\n  b: 2\n---\nx",
    "---\nkey: |\n  多行\n  內容\n---\nx",
    "---\nempty:\n---\nx",
    "---\n---\nx",
    "---\n# 只有註解\n---\nx",
    "---\nnot yaml line\n---\nx",
    "\n---\ntitle: x\n---\n",
    "  ---\ntitle: x\n---\n",
    "---\ntitle: x\n",
    "---\ntitle: x\n...\nafter dots",
    "---\r\ntitle: crlf\r\n---\r\nbody\r\n",
    "+++\ntitle = \"toml\"\n+++\n",
    "---\ntitle: a # 註解\nlist: [a, , b]\n---\n",
    "---\nq: [\"a, b\", c]\n---\n",
    "---\ndup: 1\ndup: 2\n---\n",
    "---\nurl: http://example.com/a:b\n---\n",
    "---\n- 只有清單\n- 沒有鍵\n---\nx",
    "---\nhtml: <b>粗</b> & 'x'\n---\n",
    "# 普通文件\n---\n第二段",
    "---\n\n水平線之間\n\n---\n",
]

# ---------------------------------------------------------------- Markdown
MARKDOWN_INPUTS: list[str] = [
    "# 表格\n\n## 表格\n\n### 表格\n",
    "# Hello World\n\n## hello-world\n\n## Hello  World!\n",
    "# !!!\n\n# ???\n\n# !!!\n",
    "# v\n\n# v_1\n\n# v\n",
    "# 中文 English 混合\n\n## API 參考（v2）\n\n### `code` 標題\n",
    "# 第 1 章：開始\n\n## 1.2 安裝 & 設定\n",
    "Setext 標題\n=====\n\n第二層\n-----\n",
    "# 結尾的井號 ##\n\n#沒有空白\n\n####### 七個\n",
    "# **粗體** 與 *斜體* 與 ~~刪除~~\n",
    "# [連結標題](https://example.com)\n",
    "# 😀 emoji 標題\n\n## Ünïcödé Ťitle\n",
    "# under_score and-dash\n\n## 全形　空白\n",
    "看 [文件](other.md#節) 與 [外部](https://example.com/a?b=1&c=2)。\n",
    "裸網址 https://example.com/path，還有 www.example.org/x. 結尾。\n",
    "信箱 user.name+tag@example.co.uk 與 a@b.c 與 x@y.com。\n",
    "(見 https://example.com/a_(b)) 與 https://example.com/c)\n",
    "HTTP://UPPER.example.com 與 Https://Mixed.example.com\n",
    "`https://in.code` 與 <https://angle.example.com> 與 [https://inside.link](https://real.example.com)\n",
    "| 欄 | 連結 |\n|---|---|\n| a | https://table.example.com |\n| b | [x](y.md) |\n",
    "註腳一[^1]與註腳二[^note]，再一次[^1]。\n\n[^1]: 第一個\n[^note]: 第二個 https://fn.example.com\n",
    "只有定義沒引用[^x]\n\n[^y]: 沒人引用\n",
    "![圖片](images/a.png)\n\n![](b.jpg)\n\n[![連結圖](c.png)](https://img.example.com)\n",
    "段落中 ![行內圖](d.gif) 的圖\n",
    "<a href=\"raw.html\">HTML 連結</a> 與 <b>粗</b><br>換行\n",
    "- [ ] 未完成 https://task.example.com\n- [x] 完成\n",
    "1. 第一\n2. 第二 [項](#表格)\n\n> 引言 www.quote.example.com\n",
    "```python\nprint('https://not.linked')\n```\n\n    縮排 https://also.not.linked\n",
    "詞\n: 定義 https://def.example.com\n",
    "# 重複\n\n- # 清單裡的標題\n\n> # 引言裡的標題\n\n# 重複\n",
    "連結[參考][ref] 與 [另一個][]。\n\n[ref]: https://ref.example.com \"標題\"\n[另一個]: ./local%20file.md\n",
    "跳脫 \\*不是斜體\\* 與 &amp; 實體 &copy; 與 https://example.com/&amp;x\n",
    "很長的網址 https://example.com/" + "a" * 120 + "/end.html 結束\n",
    "## 標題裡的 https://heading.example.com 網址\n",
    "mailto:me@example.com 與 ftp://files.example.com/x\n",
    "<!-- 註解 https://comment.example.com -->\n\n正文\n",
    "https://example.com/?a=1&b=2 與 https://example.com/a\\_b 與 https://x.com/a*b* 結束\n",
    "Tom &amp; Jerry https://after.entity.com 與 \\*星號\\* www.after.escape.com\n",
    "先引用 a[^a] 再引用 b[^b] 再 a[^a]\n\n[^b]: 定義 B\n[^c]: 沒人引用 C\n[^a]: 定義 A\n",
    "三次[^1][^1][^1]\n\n[^1]: one\n",
]


def decode_cases() -> str:
    rows = []
    for raw in DECODE_INPUTS:
        text, encoding, uncertain = document._decode(raw)
        if uncertain:
            encoding = language.t("encoding.latin1Uncertain")
        rows.append(f"    ({rs_bytes(raw)}, {rs_str(text)}, {rs_str(encoding)}),")
    return "pub const DECODE_CASES: &[(&[u8], &str, &str)] = &[\n" + "\n".join(rows) + "\n];\n"


def front_matter_cases() -> str:
    original_table = document._frontmatter_table
    document._frontmatter_table = lambda pairs: json.dumps(pairs, ensure_ascii=False)
    try:
        rows = []
        for text in FRONT_MATTER_INPUTS:
            table, body = document.split_front_matter(text)
            if table:
                pairs = [
                    (key, html.unescape(value.replace("<br>", "\n")))
                    for key, value in json.loads(table)
                ]
                rendered = "Some(&[" + ", ".join(f"({rs_str(k)}, {rs_str(v)})" for k, v in pairs) + "])"
            else:
                rendered = "None"
            rows.append(f"    ({rs_str(text)}, {rendered}, {rs_str(body)}),")
    finally:
        document._frontmatter_table = original_table
    return (
        "pub const FRONT_MATTER_CASES: &[FrontMatterCase] = &[\n"
        + "\n".join(rows)
        + "\n];\n"
    )


HEADING_ID = re.compile(r'<h[1-6] id="([^"]*)"')
HREF = re.compile(r'<a [^>]*?href="([^"]*)"')
IMG = re.compile(r"<img ([^>]*?)/?>")
ATTR = re.compile(r'(\w+)="([^"]*)"')


def markdown_cases() -> str:
    rows = []
    for text in MARKDOWN_INPUTS:
        out = document.markdown_to_html(text, "light")
        ids = [html.unescape(m) for m in HEADING_ID.findall(out)]
        # 勾選框的內部操作和下方的 mdres: 圖示一樣，不是原文裡的連結。
        hrefs = [html.unescape(m) for m in HREF.findall(out) if not m.startswith("mdtask:")]
        images = []
        for attrs in IMG.findall(out):
            parsed = {k: html.unescape(v) for k, v in ATTR.findall(attrs)}
            src = parsed.get("src", "")
            if src.startswith("mdres:"):
                continue  # 任務清單的核取方塊圖，不是文件裡的圖
            images.append((src, parsed.get("alt", "")))
        image_list = "&[" + ", ".join(f"({rs_str(s)}, {rs_str(a)})" for s, a in images) + "]"
        rows.append(
            "    MdCase {\n"
            f"        input: {rs_str(text)},\n"
            f"        heading_ids: {rs_str_list(ids)},\n"
            f"        hrefs: {rs_str_list(hrefs)},\n"
            f"        images: {image_list},\n"
            "    },"
        )
    return "pub const MARKDOWN_CASES: &[MdCase] = &[\n" + "\n".join(rows) + "\n];\n"


def main() -> None:
    language.set_current("zh_TW")  # 與 Rust 解碼器的保底標籤一致
    header = (
        "// 由 tools/gen_differential.py 用原版（app/）產生，不要手改。\n"
        f"// 輸入：編碼 {len(DECODE_INPUTS)} 筆、front matter {len(FRONT_MATTER_INPUTS)} 筆、"
        f"Markdown {len(MARKDOWN_INPUTS)} 筆。\n\n"
    )
    OUT.write_text(
        header + decode_cases() + "\n" + front_matter_cases() + "\n" + markdown_cases(),
        encoding="utf-8", newline="\n",
    )
    print(f"寫入 {OUT}（{len(DECODE_INPUTS) + len(FRONT_MATTER_INPUTS) + len(MARKDOWN_INPUTS)} 筆）")


if __name__ == "__main__":
    main()
