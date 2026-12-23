"""用原版的 Pygments 標出 tests/data/powershell.ps1 每個字的類別，產生 tests/data/powershell.txt。

`src/powershell.rs` 的測試拿這份當期望值。每個字一個字母（見 LETTERS），空白照留。

執行（要能 import pygments，用原版的環境）：py -3.13 -X utf8 readmd-rs/tools/gen_powershell.py
"""

from __future__ import annotations

from pathlib import Path

from pygments.lexers.shell import PowerShellLexer
from pygments.token import Comment, Keyword, Name, Operator, String

DATA = Path(__file__).resolve().parent.parent / "tests" / "data"

# 由細到粗，第一個符合的算；都不符合是 `.`（不上色）
LETTERS = [
    (String.Doc, "d"),
    (String.Escape, "e"),
    (Comment, "c"),
    (String, "s"),
    (Name.Variable, "v"),
    (Name.Builtin, "f"),
    (Name.Constant, "t"),
    (Keyword, "k"),
    (Operator, "o"),
]


def main() -> None:
    code = (DATA / "powershell.ps1").read_text(encoding="utf-8")
    lexer = PowerShellLexer(stripnl=False, ensurenl=False)
    marked = "".join(
        c if c.isspace() else next((x for kind, x in LETTERS if token in kind), ".")
        for token, text in lexer.get_tokens(code)
        for c in text
    )
    (DATA / "powershell.txt").write_text(marked, encoding="utf-8", newline="\n")
    print(f"{len(marked)} 個字")


if __name__ == "__main__":
    main()
