"""在原版（PyQt6）的行程裡量一個項目，結果以一行 JSON 印到 stdout。由 compare.py 以新行程呼叫。

    py -3.13 -X utf8 py_probe.py <原版 repo> md|sethtml|viewer <檔案.md> <次數> [搜尋詞,以逗號分隔]

- md：讀檔（document.read_text_file）與 Markdown -> HTML（document.markdown_to_html）。
- sethtml：獨立的 QTextDocument 上 setHtml 加整份版面計算，量法同原版 tools/benchmark_render.py
  的 _probe_qt；設定改成和閱讀器一次渲染時相同（閱讀區的字型、帶語言的 CSS、文件邊距 30、
  內文欄寬 900、深色、字級 11、行高 160%），排出來的高度才能和 Rust 版、和閱讀器對照。
- viewer：真的 MarkdownViewer（WA_DontShowOnScreen，不出現在畫面上），量開檔、字級 +1、換主題，
  各分「首屏」（呼叫返回並把版面排到閱讀區底部）與「整份」（補完分段、整份版面算完）；
  再量搜尋列從輸入到算出命中清單（FindBar._recompute：比對、建清單、跳到命中處、刷新高亮與狀態列），附命中數；
  另外只量其中的比對迴圈（和 _recompute 一樣的 document.find 呼叫），對應 Rust 的 search::find_in_units。

設定位置由呼叫端用 MDREADER_PORTABLE_ROOT 指到暫存資料夾，不會碰到使用者的設定。
每項先丟兩次暖機（原版基準測試的做法），每次取樣前 gc.collect()。
"""
from __future__ import annotations

import gc
import json
import sys
import time
from pathlib import Path

WARMUP = 2
FONT_PT = 11
LINE_HEIGHT = 160
TEXT_WIDTH = 900
THEME = "dark"
LANGUAGE = "zh_TW"
WINDOW = (1280, 900)


def timed(action, runs: int) -> list[float]:
    samples = []
    for index in range(WARMUP + runs):
        gc.collect()
        start = time.perf_counter()
        action()
        elapsed = (time.perf_counter() - start) * 1000
        if index >= WARMUP:
            samples.append(round(elapsed, 3))
    return samples


def probe_md(path: Path, runs: int) -> dict:
    from app import document

    read = timed(lambda: document.read_text_file(str(path)), runs)
    text = document.read_text_file(str(path))[0]
    convert = timed(lambda: document.markdown_to_html(text, THEME), runs)
    return {"read": read, "md": convert}


def probe_sethtml(path: Path, runs: int) -> dict:
    from PyQt6.QtGui import QTextDocument
    from PyQt6.QtWidgets import QApplication

    from app import document, styles
    from app.browser import MarkdownBrowser

    app = QApplication.instance() or QApplication([])
    text, meta = document.read_text_file(str(path))
    html = document.render_document(text, meta, THEME)
    css = styles.build_doc_css(THEME, FONT_PT, LINE_HEIGHT, LANGUAGE)
    font = MarkdownBrowser().font()
    font.setPointSize(FONT_PT)
    margin = styles.DOCUMENT_MARGIN
    heights = []

    def action():
        doc = QTextDocument()
        doc.setDefaultStyleSheet(css)
        doc.setDefaultFont(font)
        doc.setDocumentMargin(margin)
        doc.setTextWidth(TEXT_WIDTH + 2 * margin)
        doc.setHtml(html)
        heights.append(doc.documentLayout().documentSize().height())

    samples = timed(action, runs)
    del app
    return {"sethtml": samples, "height": round(heights[-1], 1)}


def probe_viewer(path: Path, runs: int, words: list[str]) -> dict:
    from PyQt6.QtCore import QElapsedTimer, QPointF, Qt
    from PyQt6.QtGui import QTextCursor
    from PyQt6.QtWidgets import QApplication

    from app import language, resources
    from app.viewer import MarkdownViewer

    app = QApplication.instance() or QApplication([])
    language.init_from_settings(resources.make_settings())
    app.setApplicationDisplayName(language.t("app.displayName"))

    def pump(ms: int) -> None:
        clock = QElapsedTimer()
        clock.start()
        while clock.elapsed() < ms:
            app.processEvents()

    viewer = MarkdownViewer(None, restore_session=False)
    viewer.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    viewer.resize(*WINDOW)
    viewer.show()
    pump(300)

    def first_screen() -> None:
        # Qt 的版面是延後算的；hitTest 會把版面排到那個高度為止，相當於畫首屏要做的排版
        browser = viewer.browser
        bottom = browser.verticalScrollBar().value() + browser.viewport().height()
        browser.document().documentLayout().hitTest(QPointF(10, bottom), Qt.HitTestAccuracy.FuzzyHit)

    def full() -> None:
        viewer.flush_pending_chunks()
        viewer.browser.document().documentLayout().documentSize()

    def measure(step) -> tuple[list[float], list[float]]:
        """step 做一次動作；回傳（首屏, 整份）兩組樣本。每次之間把事件迴圈清空。"""
        firsts, fulls = [], []
        for index in range(WARMUP + runs):
            pump(50)
            gc.collect()
            start = time.perf_counter()
            step(index)
            first_screen()
            first = (time.perf_counter() - start) * 1000
            full()
            whole = (time.perf_counter() - start) * 1000
            if index >= WARMUP:
                firsts.append(round(first, 3))
                fulls.append(round(whole, 3))
        return firsts, fulls

    result = {}
    result["open_first"], result["open_full"] = measure(lambda _i: viewer.open_path(str(path)))
    # 字級與主題都來回切：+1 / 還原、深 / 淺，每一次都是一次完整的重新渲染
    result["font_first"], result["font_full"] = measure(
        lambda i: viewer.zoom_in() if i % 2 == 0 else viewer.zoom_out())
    result["theme_first"], result["theme_full"] = measure(lambda _i: viewer.toggle_theme())
    result["height"] = round(viewer.browser.document().documentLayout().documentSize().height(), 1)

    bar = viewer.find_bar
    viewer.show_find()
    pump(100)
    hits = {}
    document = viewer.browser.document()

    def find_all(word):
        # 和 FindBar._recompute 的比對迴圈一樣（測試文件沒有 Mermaid 圖表）
        found, cursor, flags = [], QTextCursor(document), bar._find_flags()
        while True:
            cursor = document.find(word, cursor, flags)
            if cursor.isNull():
                return found
            found.append(cursor.selectionStart())

    for word in words:
        bar.input.setText(word)
        pump(50)
        result[f"search_{word}"] = timed(bar._recompute, runs)
        hits[word] = len(bar._matches)
        result[f"searchcore_{word}"] = timed(lambda: find_all(word), runs)
        assert len(find_all(word)) == hits[word], (word, len(find_all(word)), hits[word])
    result["hits"] = hits
    viewer.close()
    pump(100)
    return result


def main() -> int:
    repo, metric, doc, runs = sys.argv[1], sys.argv[2], Path(sys.argv[3]), int(sys.argv[4])
    words = [w for w in sys.argv[5].split(",") if w] if len(sys.argv) > 5 else []
    sys.path.insert(0, repo)
    if metric == "md":
        result = probe_md(doc, runs)
    elif metric == "sethtml":
        result = probe_sethtml(doc, runs)
    elif metric == "viewer":
        result = probe_viewer(doc, runs, words)
    else:
        raise SystemExit(f"不認得的項目：{metric}")
    result["doc"] = doc.stem
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
