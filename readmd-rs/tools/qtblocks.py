"""Lay out a Markdown file with the original app's own CSS/HTML pipeline and dump line metrics.

Usage: py -3.13 -X utf8 qtblocks.py <repo_root> <file.md> [width] [font_pt] [line_height_percent]

The document is laid out inside the original viewer widget (app/browser.py MarkdownBrowser),
set up the way app/viewer.py does, so images go through the original resource loading:
wide images are scaled down, missing ones become the broken-image box, Mermaid diagrams
are drawn.
"""
import sys
from pathlib import Path

repo = Path(sys.argv[1])
sys.path.insert(0, str(repo))

from PyQt6.QtCore import Qt, QUrl  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)
from app import document, styles  # noqa: E402
from app.browser import MarkdownBrowser  # noqa: E402

path = Path(sys.argv[2]).resolve()
width = float(sys.argv[3]) if len(sys.argv) > 3 else 970.0
font_pt = int(sys.argv[4]) if len(sys.argv) > 4 else 11
line_height = int(sys.argv[5]) if len(sys.argv) > 5 else 160
loaded = document.read_text_file(str(path))
text, meta = (loaded.text, loaded.meta) if hasattr(loaded, "text") else loaded
html = document.render_document(text, meta, "dark")

browser = MarkdownBrowser()
browser.set_theme("dark")
# The viewport is the text width: no scroll bars, no frame (the viewer uses NoFrame too).
browser.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
browser.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
browser.resize(int(width), 800)
# A hidden widget never applies its size to the viewport, and the original scales images to
# the viewport width. Show it off screen so the size takes effect without a window appearing.
browser.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
browser.show()
app.processEvents()
browser.set_content_column_width(width - 2 * styles.DOCUMENT_MARGIN - 8)
doc = browser.document()
font = browser.font()
font.setPointSize(font_pt)
doc.setDefaultFont(font)
doc.setDefaultStyleSheet(styles.build_doc_css("dark", font_pt, line_height, "zh_TW"))
folder = str(path.parent)
browser.setSearchPaths([folder])
doc.setBaseUrl(QUrl.fromLocalFile(folder + "/"))
browser.set_image_alts(document.image_alts(html))
browser.setHtml(html)
doc.setDocumentMargin(styles.DOCUMENT_MARGIN)
doc.setTextWidth(width)
size = doc.size()
print(f"doc size {size.width():.1f} x {size.height():.1f}")
layout = doc.documentLayout()
block = doc.begin()
while block.isValid():
    rect = layout.blockBoundingRect(block)
    lay = block.layout()
    lines = [(round(lay.lineAt(i).y(), 1), round(lay.lineAt(i).height(), 1)) for i in range(lay.lineCount())]
    # Inline objects (images, check boxes) as (left, bottom); they sit on the baseline.
    objects = [
        (round(rect.x() + line.cursorToX(at)[0], 1), round(rect.y() + line.y() + line.ascent(), 1))
        for line in (lay.lineAt(i) for i in range(lay.lineCount()))
        for at in range(line.textStart(), line.textStart() + line.textLength())
        if block.text()[at] == "\ufffc"
    ]
    snippet = block.text()[:24].replace("\n", " ")
    bf = block.blockFormat()
    cf = block.charFormat()
    print(f"{block.blockNumber():3d} y={rect.y():7.1f} h={rect.height():6.1f} mt={bf.topMargin():5.1f} mb={bf.bottomMargin():5.1f} lh={bf.lineHeight():5.1f}/{bf.lineHeightType()} fs={cf.fontPointSize():4.1f} lines={lines[:3]}{f' objects={objects}' if objects else ''} {snippet!r}")
    block = block.next()
