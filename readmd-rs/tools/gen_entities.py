"""用原版的 Qt 量出 HTML 具名實體的解碼結果，產生 src/html_entities.rs。

原版的 Markdown 裡如果有 HTML 區塊（例如 `<p align="center">… &copy; …</p>`），
原樣交給 Qt 的 HTML 剖析器，實體由 Qt 解。Qt 認得的是 HTML 4 的 252 個名稱，
加上 `apos`、`AMP`、`GT`、`LT`、`QUOT`、`percnt`，而且有幾個解出來的字和標準不同
（`&and;` 是 U+22A5、`&or;` 是 U+22A6）。
這裡逐一試過 HTML5 的全部名稱，只收 Qt 真的會解的，值照 Qt 的結果。

執行（要能 import PyQt6，用原版的環境）：py -3.13 -X utf8 readmd-rs/tools/gen_entities.py，再跑一次 cargo fmt。
"""

from __future__ import annotations

import sys
from html.entities import html5, name2codepoint
from pathlib import Path

from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import QApplication

OUT = Path(__file__).resolve().parent.parent / "src" / "html_entities.rs"


def qt_decodes() -> dict[str, str]:
    names = set(name2codepoint) | {k.rstrip(";") for k in html5 if k.endswith(";")}
    decoded: dict[str, str] = {}
    for name in sorted(names):
        # 一個名稱一份文件：解出換行之類的名稱不會把後面的結果錯開
        doc = QTextDocument()
        # pre-wrap：不然 &emsp; 這類解出來之後會被縮成半形空白
        doc.setHtml(f'<p style="white-space:pre-wrap">x&{name};x</p>')
        text = doc.begin().text()
        if text != f"x&{name};x":
            assert text.startswith("x") and text.endswith("x"), (name, text)
            decoded[name] = text[1:-1]
    return decoded


def rust_char(value: str) -> str:
    assert len(value) == 1, value
    c = ord(value)
    if value in "'\\":
        return f"'\\{value}'"
    if 0x20 < c < 0x7F:
        return f"'{value}'"
    return f"'\\u{{{c:x}}}'"


def main() -> int:
    _app = QApplication(sys.argv)
    decoded = qt_decodes()
    # 原版至少要認得 HTML 4 全部的名稱，否則就是量錯了
    missing = set(name2codepoint) - set(decoded)
    assert not missing, missing
    entries = sorted(decoded.items())  # 依位元組排序，Rust 端用二分搜尋
    lines = [
        "// 由 tools/gen_entities.py 產生，不要手改。",
        "// 原版的 Qt 會解的具名實體與它解出來的字（含 Qt 自己的怪值，見產生器說明）。",
        "",
        f"pub const ENTITIES: [(&str, char); {len(entries)}] = [",
    ]
    row: list[str] = []
    for name, value in entries:
        row.append(f'("{name}", {rust_char(value)})')
        if len(row) == 4:
            lines.append("    " + ", ".join(row) + ",")
            row = []
    if row:
        lines.append("    " + ", ".join(row) + ",")
    lines.append("];")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{OUT}: {len(entries)} 個名稱")
    return 0


if __name__ == "__main__":
    sys.exit(main())
