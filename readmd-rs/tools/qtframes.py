"""Dump the frame/table tree of the original's QTextDocument with bounding rects.

Usage: py -3.13 -X utf8 qtframes.py <repo_root> <file.md> [width]
"""
import sys
from pathlib import Path

repo = Path(sys.argv[1])
sys.path.insert(0, str(repo))

from PyQt6.QtGui import QTextTable  # noqa: E402
from PyQt6.QtWidgets import QApplication, QTextBrowser  # noqa: E402

app = QApplication(sys.argv)
from app import document, styles  # noqa: E402

text, meta = document.read_text_file(sys.argv[2])
width = float(sys.argv[3]) if len(sys.argv) > 3 else 970.0
browser = QTextBrowser()
from PyQt6.QtGui import QTextDocument
doc = QTextDocument()
font = browser.font()
font.setPointSize(11)
doc.setDefaultFont(font)
doc.setDefaultStyleSheet(styles.build_doc_css("dark", 11, 160, "zh_TW"))
doc.setHtml(document.render_document(text, meta, "dark"))
doc.setDocumentMargin(styles.DOCUMENT_MARGIN)
doc.setTextWidth(width)
doc.size()
lay = doc.documentLayout()


def walk(frame, depth):
    r = lay.frameBoundingRect(frame)
    kind = "table" if isinstance(frame, QTextTable) else "frame"
    ff = frame.frameFormat()
    extra = ""
    if isinstance(frame, QTextTable):
        tf = frame.format()
        extra = f" rows={frame.rows()} cols={frame.columns()} pad={tf.cellPadding():.1f} spacing={tf.cellSpacing():.1f} border={tf.border():.1f}"
    print(f"{'  ' * depth}{kind} y={r.y():7.1f} h={r.height():6.1f} x={r.x():6.1f} w={r.width():6.1f} mt={ff.topMargin():.1f} mb={ff.bottomMargin():.1f} pad={ff.padding():.1f}{extra}")
    it = frame.begin()
    while not it.atEnd():
        child = it.currentFrame()
        if child is not None:
            walk(child, depth + 1)
        else:
            block = it.currentBlock()
            br = lay.blockBoundingRect(block)
            bl = block.layout()
            n = bl.lineCount()
            print(f"{'  ' * (depth + 1)}block y={br.y():7.1f} h={br.height():6.1f} lines={n} {block.text()[:20]!r}")
        it += 1


walk(doc.rootFrame(), 0)
