"""把原版的 assets/icons/app.svg 畫成 64×64 的 PNG（src/icons/app.png），給標題列和工作列用。

用法：py -3.13 -X utf8 tools/gen_app_icon.py
egui 只會填滿凸多邊形，這個圖示的箭頭是凹的，所以用原版的 SVG 繪圖器（Qt）先畫好。
"""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QGuiApplication, QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer

SIZE = 64
CRATE = Path(__file__).resolve().parent.parent
SVG = CRATE.parent / "assets" / "icons" / "app.svg"
OUT = CRATE / "src" / "icons" / "app.png"

app = QGuiApplication([])
renderer = QSvgRenderer(str(SVG))
assert renderer.isValid(), SVG
image = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32_Premultiplied)
image.fill(Qt.GlobalColor.transparent)
painter = QPainter(image)
painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
renderer.render(painter, QRectF(0, 0, SIZE, SIZE))
painter.end()
OUT.parent.mkdir(parents=True, exist_ok=True)
assert image.convertToFormat(QImage.Format.Format_RGBA8888).save(str(OUT), "PNG")
print(OUT, OUT.stat().st_size, "bytes")
