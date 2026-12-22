"""Record where Qt's text layout allows a line break between two characters.

For every context c and pair (a, b) from CHARS, "zz " + c + a + b is laid out at a width
that holds everything up to a but not b. The line can always end after "zz ", so the
second line starts at b only if Qt allows a break between a and b when c comes before a.

Output: the first line lists CHARS as hex code points. Each following line is
`c a bits`, where bits is a hex number whose bit i (counting from the lowest) says whether
a break is allowed before CHARS[i].

Usage: py -3.13 -X utf8 tools/qtbreaks.py <out.txt>
"""
import sys

from PyQt6.QtGui import QFont, QFontMetricsF, QTextLayout, QTextOption
from PyQt6.QtWidgets import QApplication

app = QApplication(sys.argv)
CHARS = (
    list("aZ09.,:;!?()[]{}\"'-/\\$%+#&*=<>@_|~`")
    + list("中文あアー々ッっ、。，．：；！？（）「」『』【】〔〕《》“”‘’…—–")
    + ["\u00a0", "\u3000", " "]
)
font = QFont("Segoe UI", 11)
metrics = QFontMetricsF(font)
option = QTextOption()
option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)


def second_line_start(text, width):
    layout = QTextLayout(text, font)
    layout.setTextOption(option)
    layout.beginLayout()
    starts = []
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        starts.append(line.textStart())
    layout.endLayout()
    return starts[1] if len(starts) > 1 else len(text)


def allowed(context, a, b):
    prefix = "zz " + context + a
    # The line must hold the prefix (trailing spaces never count) but not b.
    width = metrics.horizontalAdvance(prefix.rstrip(" ")) + max(metrics.horizontalAdvance(b), 2.0) * 0.5
    return second_line_start(prefix + b, width) == len(prefix)


out = [" ".join(format(ord(c), "x") for c in CHARS)]
for context in CHARS:
    for a in CHARS:
        bits = sum(1 << i for i, b in enumerate(CHARS) if allowed(context, a, b))
        out.append(f"{ord(context):x} {ord(a):x} {bits:x}")
with open(sys.argv[1], "w", encoding="utf-8", newline="\n") as f:
    f.write("\n".join(out) + "\n")
print(len(out) - 1, "lines")
