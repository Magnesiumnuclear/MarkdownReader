"""功能回歸測試。

    py -3.13 tools/smoke_test.py                 全部跑一遍
    py -3.13 tools/smoke_test.py --only 分頁     只跑名稱含「分頁」的區塊
    py -3.13 tools/smoke_test.py --list          列出所有區塊
    py -3.13 tools/smoke_test.py --runs 15       提高穩定度測試的次數

全部通過回傳 0，有任何一項失敗回傳 1。

【為什麼要有這個檔案】
一開始每次改動都用臨時腳本驗，跑完就丟。結果分頁功能引進的幾個當機——
「上次最大化就再也打不開」「關掉分頁後滑鼠一動就中止」——全都逃過了，
因為臨時腳本剛好沒踩到那些組合。這裡把每一條驗證固定下來，
每一項都對應一個真的發生過的問題。

【為什麼有些項目要開子行程】
PyQt6 對「虛擬函式裡的未攔截例外」是致命的：不會拋出 Python 例外，而是直接
以 0xC0000409 中止行程。這種問題在同一個行程裡 try/except 不到，只能開子行程
看結束碼。resizeEvent 與 eventFilter 的測試因此都走子行程。

【為什麼要備份 QSettings】
測試會寫入程式真正使用的登錄檔位置（不能改，否則測不到「還原上次狀態」這類
邏輯）。開頭先快照、結束後還原，不會動到使用者自己的設定。

【已知問題：低頻的建構期存取違規（僅測試環境）】
約每四、五次完整跑會有一個區塊以 0xC0000005 死在「視窗建構」期
（faulthandler 疊停在 MarkdownViewer 建構或 showEvent 的 refresh_targets）。
已知事實：
  - 單獨跑任一區塊從未發生（各 10+ 次）；純建毀 120 輪、還原殼建毀 90 輪
    的定向實驗也從未重現——需要完整區段序列＋系統負載。
  - 真實程式路徑乾淨：打包端到端、WM_CLOSE 連測 15/15、從無 error.log。
  - 特徵是「先前某次釋放造成的堆積損壞在無辜行號引爆」，要 PageHeap 級
    工具才能抓到真兇。
處置：區塊已各自隔離成子行程（一個崩不影響其他），stderr 會轉印崩潰疊。
遇到單一區塊紅燈時先重跑該區塊確認；若「單獨跑」也能重現，那就是真回歸。
"""

from __future__ import annotations

# 原生層崩潰（0xC0000005 等）時把 Python 呼叫疊印到 stderr。
# 沒有它，區段以存取違規死掉時連死在哪一行都看不到。
import faulthandler

faulthandler.enable()

import argparse
import re
import os
import subprocess
import sys
import tempfile
import textwrap

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 【測試環境隔離】一開跑就把「設定存哪裡」與「單一實例的管道名稱」導到專屬位置：
#   MDREADER_PORTABLE_ROOT → app/resources.make_settings 回暫存目錄裡的 settings.ini，
#                            測試寫的每一個設定都落在那裡，真正的登錄檔一個鍵都不碰；
#   MDREADER_PIPE_NAME     → app/config.IPC_SERVER_NAME 與 C++ 轉交器都改連專屬管道，
#                            測試自己開的本體不會和你正在用的閱讀器互相轉交。
# 以前測試直接讀寫真正的 QSettings、佔真正的管道，所以開跑前要擋「還有別的實例
# 在跑」，開著閱讀器就不能跑測試。兩個變數在 import app.config 之前就要設好——
# 它在 import 時就把管道名稱算好了。setdefault：完整跑時每個區塊各開一個子行程，
# 子行程繼承同一組值，不會各自再開一個暫存目錄。
_ISOLATION_ROOT = os.environ.setdefault(
    "MDREADER_PORTABLE_ROOT", tempfile.mkdtemp(prefix="mdreader-smoke-"))
os.environ.setdefault("MDREADER_PIPE_NAME", f"MarkdownReaderSmokeTest.{os.getpid()}")

from app import config, resources  # noqa: E402

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(PROJECT_ROOT, "sample.md")
README = os.path.join(PROJECT_ROOT, "README.md")


def _write_big_doc(folder: str, name: str = "big.md", target_bytes: int = 1_200_000) -> str:
    """產生一份夠大的 Markdown 素材（標題、段落、表格、程式碼混合）。

    以前拿 tools/CHANGELOG.md 當大檔——那是別的專案留下的未追蹤檔案，乾淨 clone
    沒有它：忙碌回饋那組檢查會整個被跳過、HTML 快取那組退回 145 行的 README，
    「大檔」測試等於沒測。素材要超過 config.BUSY_FEEDBACK_BYTES 才會觸發忙碌回饋。
    """
    path = os.path.join(folder, name)
    block = (
        "## 小節\n\n這是一段內文，用來把文件撐到有意義的大小，混合中文與 English words。\n\n"
        "| 欄一 | 欄二 | 欄三 |\n|---|---|---|\n| a | b | c |\n| 1 | 2 | 3 |\n\n"
        "```python\ndef f(x):\n    return x + 1\n```\n\n- 清單一\n- 清單二\n\n"
    )
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("# 大檔素材\n\n")
        written = 0
        index = 0
        while written < target_bytes:
            chunk = block.replace("小節", f"小節 {index}")
            handle.write(chunk)
            written += len(chunk.encode("utf-8"))
            index += 1
    return path


MERMAID_DOC = os.path.join(PROJECT_ROOT, "docs", "02-Mermaid.md")

_PASS: list[str] = []
_FAIL: list[tuple[str, str]] = []
_SKIP: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    if condition:
        _PASS.append(label)
    else:
        _FAIL.append((label, detail))
        print(f"    [FAIL] {label}" + (f"  -- {detail}" if detail else ""))
    return bool(condition)


# _enter_offscreen 建的 QApplication 得抓在模組層：QApplication([]) 建完不留
# 參考會被垃圾回收，平台外掛跟著卸載，之後區塊自建的新 QApplication 只看得到
# 環境變數裡「不帶 configfile」的 offscreen——虛擬螢幕縮回預設的 800x800，
# 內文邊距那幾條就紅了（踩過一次）。
_OFFSCREEN_APP = None


def _offscreen() -> bool:
    from PyQt6.QtCore import QCoreApplication
    from PyQt6.QtGui import QGuiApplication

    app = QCoreApplication.instance()
    if isinstance(app, QGuiApplication):
        return app.platformName() == "offscreen"
    return os.environ.get("QT_QPA_PLATFORM", "").startswith("offscreen")


def onscreen_only(label: str) -> bool:
    """這條查的是真視窗系統（原生 HWND、硬體游標、原生 z-order）。

    offscreen 虛擬螢幕上沒有這些東西可問，硬跑只會拿假把手換假答案。
    跳過並明講、記進 _SKIP，不假裝通過——加 --onscreen 才會驗。
    """
    if not _offscreen():
        return True
    _SKIP.append(label)
    print(f"    [僅實機] {label} —— offscreen 沒有原生視窗系統，--onscreen 才驗")
    return False


def _enter_offscreen() -> None:
    """切到 offscreen 虛擬螢幕：視窗全畫在記憶體裡，不佔畫面也不搶焦點。

    兩個坑：
    1. 預設虛擬螢幕只有 800x800，比測試開的視窗還小，幾何全被夾扁
       （內文邊距、搜尋列拖曳的斷言直接紅）——用 configfile 描述一個
       1920x1080 的螢幕。
    2. platform 字串以冒號分隔選項，Windows 磁碟機代號的冒號會把路徑
       截斷，configfile 只吃相對路徑——所以先 chdir 到設定檔的資料夾建
       QApplication（建構當下才讀檔），建完再走回來。
    最後把環境變數改回不帶 configfile 的「offscreen」：測試還會 spawn 別的
    行程（探針、本體實例），它們的工作目錄裡沒有那個檔，繼承了反而找不到；
    它們用不到大螢幕，預設尺寸就夠。
    """
    import json
    import tempfile

    from PyQt6.QtWidgets import QApplication

    cfg_dir = tempfile.mkdtemp(prefix="mdreader-offscreen-")
    with open(os.path.join(cfg_dir, "screen.json"), "w", encoding="utf-8") as fh:
        json.dump({"screens": [{"name": "virt", "x": 0, "y": 0,
                                "width": 1920, "height": 1080,
                                "logicalDpi": 96, "logicalBaseDpi": 96,
                                "dpr": 1.0}]}, fh)
    os.environ["QT_QPA_PLATFORM"] = "offscreen:configfile=screen.json"
    cwd = os.getcwd()
    os.chdir(cfg_dir)
    try:
        global _OFFSCREEN_APP
        _OFFSCREEN_APP = QApplication([])
    finally:
        os.chdir(cwd)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"


# --- QSettings 備份與還原 ---------------------------------------------------
def _registry_snapshot() -> dict:
    """真登錄檔（HKCU\\Software\\<ORG>\\<APP>）整棵的值，用 winreg 直接讀。

    不能用 QSettings 讀：它的原生後端在行程內有快取，別的行程（測試開的子行程）
    改了登錄檔，同一個行程裡新建的 QSettings 仍讀到舊值——實測繞過工廠的子行程
    把幾何寫進去了，QSettings 卻回報「沒變」。winreg 每次都真的去問系統。
    """
    import winreg

    out: dict = {}

    def walk(key, prefix: str) -> None:
        index = 0
        while True:
            try:
                name, data, _kind = winreg.EnumValue(key, index)
            except OSError:
                break
            out[prefix + name] = data
            index += 1
        index = 0
        while True:
            try:
                sub = winreg.EnumKey(key, index)
            except OSError:
                break
            with winreg.OpenKey(key, sub) as child:
                walk(child, prefix + sub + "\\")
            index += 1

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            f"Software\\{config.ORG_NAME}\\{config.APP_NAME}") as root:
            walk(root, "")
    except OSError:
        pass  # 這台機器沒有這棵樹（從沒跑過程式）：空快照
    return out


def _assert_registry_untouched(before: dict) -> int:
    """整趟跑完，真正的登錄檔要和開跑前一模一樣；不一樣就印出差異並回 1。"""
    after = _registry_snapshot()
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    if not changed:
        print("[隔離] 真正的登錄檔在測試前後完全相同（測試只寫專屬的 settings.ini）")
        return 0
    print(f"[隔離] 測試碰到了真正的登錄檔，改了 {len(changed)} 個鍵：{changed[:5]}")
    return 1


def _settings_handle():
    """測試專屬的設定存放處（見模組頂部的隔離說明），和程式本身走同一個工廠。"""
    from PyQt6.QtCore import QCoreApplication

    if QCoreApplication.instance() is None:
        QCoreApplication([])
    return resources.make_settings()


def _expected_title(file_name: str) -> str:
    """組出視窗標題，來源和程式本身完全相同。

    測試不寫死標題字串：產品名稱會隨介面語言變，寫死等於把測試綁在中文上。
    """
    from app import language

    return language.t(
        "window.title", name=file_name, app=language.t("app.displayName")
    )


def pin_language() -> None:
    """把量測／測試期間的介面語言釘成預設語言。

    測試對 UI 文字的斷言必須有一個確定的語言可比對，否則在英文 Windows 上
    整批紅。用的是既有的 QSettings 快照／還原機制（見 snapshot_settings），
    和 benchmark_startup.BENCHMARK_SETTINGS 同一個路數。
    """
    from app import config, language

    settings = _settings_handle()
    settings.setValue(config.KEY_LANGUAGE_MODE, config.DEFAULT_LANGUAGE)
    settings.sync()
    language.set_current(config.DEFAULT_LANGUAGE)


def snapshot_settings() -> dict:
    settings = _settings_handle()
    return {key: settings.value(key) for key in settings.allKeys()}


def restore_settings(saved: dict) -> None:
    settings = _settings_handle()
    settings.clear()
    for key, value in saved.items():
        if value is not None:
            settings.setValue(key, value)
    settings.sync()


# --- 子行程輔助 -------------------------------------------------------------
_CHILD_HEADER = textwrap.dedent(
    '''
    import os, sys
    sys.path.insert(0, r"{root}")
    os.chdir(r"{root}")
    from PyQt6.QtCore import QSettings, QTimer, QEventLoop, Qt, QEvent, QPointF, QByteArray
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtGui import QMouseEvent
    from PyQt6 import sip
    app = QApplication([])
    from app import config, resources
    from app.viewer import MarkdownViewer

    def pump(ms=300):
        loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()
        for _ in range(3):
            app.processEvents()

    def settings():
        return resources.make_settings()   # 測試專屬的 ini（見主檔頂部的隔離說明）

    SAMPLE = os.path.join(r"{root}", "sample.md")
    README = os.path.join(r"{root}", "README.md")
    '''
)


def run_child(name: str, body: str, timeout: int = 120, env: dict | None = None):
    """在獨立行程執行一段程式，回傳 (結束碼, stdout, stderr)。

    子行程一律用 -u（不緩衝）：致命中止會讓緩衝區裡的輸出整段消失，
    那樣連「跑到哪一行才死」都看不出來。
    env 是額外疊在目前環境上的變數（可攜版測試用它指定可攜根目錄）。
    """
    source = _CHILD_HEADER.format(root=PROJECT_ROOT.replace("\\", "/")) + textwrap.dedent(body)
    path = os.path.join(tempfile.gettempdir(), f"mdreader_smoke_{name}.py")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(source)
    proc = subprocess.run(
        [sys.executable, "-u", path],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env={**os.environ, **env} if env else None,
    )
    return proc.returncode, proc.stdout, proc.stderr


def child_values(stdout: str) -> dict[str, str]:
    """把子行程印出的 `KEY value` 收成字典。"""
    values: dict[str, str] = {}
    for line in stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isupper():
            values[parts[0]] = parts[1]
    return values


def last_error(stderr: str) -> str:
    lines = [l for l in stderr.strip().splitlines() if "Error" in l]
    return lines[-1] if lines else ""


# ===========================================================================
# 區塊：渲染與閱讀
# ===========================================================================
def _check_wide_spaces() -> None:
    """全形空白與 &emsp; 這類固定寬度的空白照留：中文段落常用它們縮排。

    以前 Python-Markdown 會去掉區塊開頭的，Qt 會把其他的縮成一個半形空白。
    """
    import html
    import time

    from PyQt6.QtGui import QTextCursor, QTextDocument

    from app import document

    space = chr(0x3000)

    def page_of(source):
        return document.render_document(source, document.meta_for_pasted(source), "light")

    def texts(doc, char=space):
        """每一段的文字；全形空白（或 char）寫成 □，換行寫成 /，沒有字的段落略過。"""
        found, block = [], doc.begin()
        while block.isValid():
            text = block.text().replace(char, "□").replace(chr(0x2028), "/")
            if text.strip():
                found.append(text.strip(" "))
            block = block.next()
        return found

    def shown(source, spelling=space):
        doc = QTextDocument()
        doc.setHtml(page_of(source.replace("□", spelling)))
        return texts(doc, html.unescape(spelling))

    def differences(cases, spelling=space):
        got = {source: shown(source, spelling) for source in cases}
        return {k: v for k, v in got.items() if v != cases[k]}

    at_start = {
        "□□春天": ["□□春天"],
        "甲\n\n□□乙": ["甲", "□□乙"],
        "# □□標題": ["□□標題"],
        "□□標題\n===": ["□□標題"],
        "- □項目\n- 二": ["□項目", "二"],
        "1. □項目": ["□項目"],
        "> □□引文": ["□□引文"],
        "> - □巢狀": ["□巢狀"],
        "名詞\n:   □定義": ["名詞", "□定義"],
        "| □甲 |\n|---|\n| □乙□丙 |": ["□甲", "□乙□丙"],
        "甲[^1]\n\n[^1]: □註腳": ["甲1", "□註腳" + chr(0xA0) + "↩"],
        "<div markdown=\"1\">\n\n□□裡面\n\n</div>": ["□□裡面"],
        "<p>\n□□原始</p>": ["□□原始"],
    }
    wrong = differences(at_start)
    check("區塊開頭的全形空白照留（段落、標題、清單、引言、表格、註腳、HTML）",
          not wrong, str(wrong))
    inside = {
        "王□小明□□先生": ["王□小明□□先生"],
        "甲  \n□□乙": ["甲/□□乙"],
        "甲<br>□□乙": ["甲/□□乙"],
        "甲\n□□乙": ["甲 □□乙"],
        "a□ b □c": ["a□ b □c"],
        "[□連結](x.md)與**粗**□尾": ["□連結與粗□尾"],
    }
    wrong = differences(inside | {
        "用 `□` 縮排": ["用 □ 縮排"],
        "用 ``□a`b□`` 示範": ["用 □a`b□ 示範"],
        "未配對的 `□": ["未配對的 `□"],
        "&#12288;&#x3000;甲": ["□□甲"],
    })
    check("句子裡、換行後、行內碼裡的全形空白照留", not wrong, str(wrong))
    # 同一組情形，換成別種空白與寫法：直接打的字元、具名實體、數字實體
    wrong = {}
    for spelling in (chr(0x2003), chr(0x2002), chr(0x2009), "&emsp;", "&ensp;", "&thinsp;",
                     "&#12288;", "&#8195;", "&#8192;", "&#8202;", "&#x2003;", "&#X200A;"):
        if bad := differences(at_start | inside, spelling):
            wrong[ascii(spelling)] = bad
    check("&emsp;、&ensp;、&thinsp; 與它們的字元、數字寫法也照留", not wrong, str(wrong))
    wrong = differences({
        "甲\n\n□\n\n乙": ["甲", "□", "乙"],
        "用 `□` 縮排": ["用 &emsp; 縮排"],
        "```\n□a\n```": ["&emsp;a"],
    }, "&emsp;")
    check("單獨一段的 &emsp; 是一個空行（和 &nbsp; 一樣），程式碼裡的照原文字顯示",
          not wrong, str(wrong))
    wrong = differences({
        "甲\n\n□\n\n乙": ["甲", "乙"],
        "甲\n□□\n乙": ["甲 乙"],
        "□\n甲": ["甲"],
    })
    check("整行只有全形空白的不多出一段，也不在句子裡留空格", not wrong, str(wrong))
    wrong = differences({
        "```\n□□a\n```": ["□□a"],
        "    □*a*\n    □\n    b": ["□*a*", "□", "b"],
        "`&#12288;`": ["&#12288;"],
    })
    check("程式碼裡的全形空白與實體原樣顯示", not wrong, str(wrong))
    check("程式碼區塊裡不插標籤",
          "white-space" not in page_of(f"```\n{space}a\n```\n\n    {space}b\n"))

    tasks = page_of(f"- [ ] {space}甲\n- [x]{space}乙")
    check("任務清單：方括號後面的全形空白可以當分隔，再後面的是內容",
          tasks.count("taskbox") == 2 and shown("- [ ] □甲") == [chr(0xFFFC) + "□甲"]
          and shown("- [x]□乙") == [chr(0xFFFC) + "乙"], tasks[-400:])
    parsed = document.markdown_to_html(
        f"## {space}甲{space}乙\n\n## 使用{space}`cmd`\n\n"
        f"{space}* 丙* 丁\n\n戊{space}* 己* 庚\n", "light")
    check("標題 id 與強調符號的判斷不受影響",
          'id="甲-乙"' in parsed and 'id="使用-cmd"' in parsed and "<em>" not in parsed,
          parsed)
    image = page_of(f'![{space}圖](a.png "{space}題")')
    check("屬性裡的全形空白不包標籤",
          document.image_alts(image) == {"a.png": f"{space}圖"}
          and "white-space" not in image, image)
    check("沒有這些空白的文件不多出標籤",
          "white-space" not in page_of("# 甲\n\n乙 &amp; 丙&nbsp;丁 &#8203; &#8211;"))

    # 長文件分段載入：後面的片段走 insertHtml，一樣要留住
    head, chunks = document.split_for_progressive_render(
        page_of("\n\n".join(f"{space}{space}第{n}段" for n in range(300))))
    doc = QTextDocument()
    doc.setHtml(head)
    cursor = QTextCursor(doc)
    for chunk in chunks:
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertHtml(chunk)
    got = texts(doc)
    check("分段載入的片段也留住縮排",
          bool(chunks) and sum(text.count("□□第") for text in got) == 300,
          f"片段 {len(chunks)} {got[-2:]}")

    started = time.perf_counter()
    page_of(space * 30000 + "\n\n" + space * 30000 + "甲\n\n" + "# " * 3000 + space + "乙")
    elapsed = time.perf_counter() - started
    check("很長的一整行全形空白不會拖慢", elapsed < 0.8, f"{elapsed:.2f} 秒")


def section_rendering(args) -> None:
    from PyQt6.QtCore import QEventLoop, QSettings, Qt, QTimer, QUrl
    from PyQt6.QtGui import QColor, QDesktopServices, QImage
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])

    def pump(ms=250):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    from app import styles
    from app.language import t
    from app.viewer import MarkdownViewer

    _settings_handle().clear()
    tmp = tempfile.mkdtemp()
    main_doc = os.path.join(tmp, "a.md")
    other_doc = os.path.join(tmp, "b.md")
    with open(main_doc, "w", encoding="utf-8") as handle:
        handle.write(
            "# 主文件\n\n## 章節\n\n~~刪~~ alpha alpha\n\n- [x] 完成\n\n"
            "```py\nx=1\n```\n\n> 引用\n\n[外部](https://example.com) [本機](b.md)\n"
        )
    with open(other_doc, "w", encoding="utf-8") as handle:
        handle.write("# 另一份\n")

    viewer = MarkdownViewer(SAMPLE)
    viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    viewer.resize(1120, 820)
    viewer.show()
    pump(500)

    from app import win32

    handle_id = int(viewer.winId())
    viewer.set_always_on_top(True)
    pump(200)
    if onscreen_only("釘選最上層真的生效（查 WS_EX_TOPMOST，不是只看 API 回傳值）"):
        check("釘選最上層真的生效（查 WS_EX_TOPMOST，不是只看 API 回傳值）",
              win32.is_topmost(handle_id))
    viewer.set_always_on_top(False)
    pump(200)

    viewer.toggle_settings()
    pump(300)
    panel = viewer.settings_panel
    check("設定面板顯示", panel.isVisible())
    check("設定面板不蓋住標題列",
          not panel.geometry().intersects(viewer.title_bar.geometry()))
    viewer.set_theme_mode("light")
    pump(250)
    check("主題切換", viewer._theme == "light")
    viewer.set_line_height("compact")
    pump(250)
    check("行高套用到文件 CSS",
          "line-height: 142%" in viewer.browser.document().defaultStyleSheet())
    viewer.set_content_width(720)
    pump(300)
    check("限制內文寬度會加上左右邊距",
          viewer.browser.document().rootFrame().frameFormat().leftMargin() > 60)
    viewer.zoom_in()
    pump(250)
    check("字級縮放", panel._font_value.text() == "12 pt")
    viewer.reset_settings()
    pump(350)
    check("恢復預設值",
          viewer._theme_mode == "system" and viewer._restore_tabs is False)
    viewer._on_escape()
    pump(250)
    check("Esc 收起設定面板", not panel.isVisible())

    viewer.open_path(main_doc, new_tab=True)
    pump(350)
    text = viewer.browser.toPlainText()
    check("開檔並渲染", "主文件" in text)
    check("刪除線擴充有生效", "刪" in text)

    opened: list[str] = []
    original = QDesktopServices.openUrl
    QDesktopServices.openUrl = staticmethod(lambda url: opened.append(url.toString()) or True)
    viewer._on_anchor_clicked(QUrl("https://example.com"))
    QDesktopServices.openUrl = original
    check("外部連結交給系統瀏覽器，不在閱讀區內跳轉",
          opened == ["https://example.com"], str(opened))

    before = len(viewer._tabs)
    viewer._on_anchor_clicked(QUrl.fromLocalFile(other_doc))
    pump(350)
    check("本機 .md 連結開在新分頁",
          len(viewer._tabs) == before + 1 and "另一份" in viewer.browser.toPlainText())

    index = next(i for i, tab in enumerate(viewer._tabs)
                 if tab.path == os.path.abspath(main_doc))
    viewer.activate_tab(index)
    pump(300)
    viewer.find_bar.activate()
    viewer.find_bar.input.setText("alpha")
    pump(300)
    check("切換分頁後搜尋作用在正確的文件上",
          viewer.find_bar.status.text() == "1 / 2", viewer.find_bar.status.text())
    viewer.find_bar.deactivate()

    with open(main_doc, "w", encoding="utf-8") as handle:
        handle.write("# 主文件\n\ngamma\n")
    pump(900)
    check("存檔後自動重新載入", "gamma" in viewer.browser.toPlainText())

    # 狀態列的路徑可點擊：在檔案總管中顯示該檔
    from app import win32 as _win32

    check("狀態列顯示目前分頁的路徑",
          viewer.status_path_label.text() == os.path.abspath(main_doc),
          viewer.status_path_label.text())
    revealed: list[str] = []
    original_reveal = _win32.reveal_in_explorer
    _win32.reveal_in_explorer = lambda target: revealed.append(target) or True
    viewer.status_path_label.clicked.emit()
    _win32.reveal_in_explorer = original_reveal
    check("點路徑會以目前分頁的檔案呼叫「在檔案總管中顯示」",
          revealed == [os.path.abspath(main_doc)], str(revealed))

    # 連結 hover 在狀態列顯示目標。QTextBrowser.highlighted 帶的是 QUrl 不是
    # str——接成 str 不會報錯，只是真的 hover 時完全不觸發（測試才抓到）。
    meta_line = viewer.status_label.text()
    viewer.browser.highlighted.emit(QUrl("https://example.com/docs"))
    pump(120)
    check("hover 外部連結時狀態列顯示網址",
          "https://example.com/docs" in viewer.status_label.text(),
          viewer.status_label.text())
    check("hover 時不覆蓋可點的路徑欄位",
          viewer.status_path_label.text() == os.path.abspath(main_doc))
    viewer.browser.highlighted.emit(
        QUrl.fromLocalFile(os.path.join("D:", os.sep, "docs", "note.md")))
    pump(120)
    check("hover 本機連結顯示原生反斜線路徑",
          "D:\\docs\\note.md" in viewer.status_label.text(),
          viewer.status_label.text())
    viewer.browser.highlighted.emit(QUrl())
    pump(120)
    check("移開連結後恢復檔案資訊", viewer.status_label.text() == meta_line)

    # 大檔的忙碌回饋：等待游標與「正在載入」必須在凍結『之前』就畫出來，
    # 否則使用者看到的仍是數百毫秒的無反應。用 repaint 當取樣點。
    big_doc = _write_big_doc(tmp)
    observed = {"cursor": False, "text": ""}
    original_repaint = viewer.status_label.repaint

    def sampling_repaint(*args, **kwargs):
        cursor = QApplication.overrideCursor()
        if cursor is not None and cursor.shape() == Qt.CursorShape.WaitCursor:
            observed["cursor"] = True
        observed["text"] = viewer.status_label.text()
        observed["busy"] = viewer._status_is_busy
        return original_repaint(*args, **kwargs)

    viewer.status_label.repaint = sampling_repaint
    viewer.open_path(big_doc, new_tab=True)
    pump(700)
    viewer.status_label.repaint = original_repaint
    check("大檔渲染前就設好等待游標", observed["cursor"])
    # 測旗標而不是文案：文案會隨語言變，_status_is_busy 不會。
    # 這條因此比原本更強——它問的是「忙碌狀態有沒有被正確標記」，
    # 而那正是 _busy_feedback 的 finally 還原邏輯所依賴的東西。
    check("大檔渲染前就標記為忙碌並顯示訊息",
          observed["busy"] and observed["text"], str(observed))
    check("渲染結束後游標已還原（try/finally）",
          QApplication.overrideCursor() is None)

    # 小檔不該閃忙碌提示（低於門檻時渲染在百毫秒內，閃一下只是雜訊）
    calls = {"n": 0}
    plain_repaint = viewer.status_label.repaint

    def counting_repaint(*args, **kwargs):
        calls["n"] += 1
        return plain_repaint(*args, **kwargs)

    viewer.status_label.repaint = counting_repaint
    viewer.open_path(other_doc, new_tab=True)
    pump(300)
    viewer.status_label.repaint = plain_repaint
    check("小檔不觸發忙碌回饋", calls["n"] == 0, str(calls["n"]))

    # --- 讀檔階段也在忙碌回饋之內 ------------------------------------------
    # 以前等待游標到 _render 才出現；大檔光「讀檔＋多重編碼試解＋統計」就凍結
    # 幾百毫秒，看起來像當掉。用 read_text_file 當取樣點：它被呼叫的當下，
    # 覆蓋游標必須已經是等待游標。
    import time as _time

    from app import document as _doc_probe
    from app.document_tab import DocumentTab as _DT

    seen = {"cursor_at_read": None}
    real_read = _doc_probe.read_text_file

    def sampling_read(path):
        cursor = QApplication.overrideCursor()
        seen["cursor_at_read"] = (
            cursor is not None and cursor.shape() == Qt.CursorShape.WaitCursor)
        return real_read(path)

    _doc_probe.read_text_file = sampling_read
    try:
        viewer.open_path(_write_big_doc(tmp, "big2.md"), new_tab=True)
        pump(700)
        check("大檔：讀檔時等待游標已經在（不是等到渲染才出現）",
              seen["cursor_at_read"] is True, str(seen))
        viewer._add_tab(_DT(_write_big_doc(tmp, "big3.md")), activate=False)
        viewer._sync_tab_bar()
        seen["cursor_at_read"] = None
        viewer.activate_tab(viewer.tab_count() - 1)
        pump(700)
        check("延後分頁第一次載入也有等待游標", seen["cursor_at_read"] is True, str(seen))
    finally:
        _doc_probe.read_text_file = real_read
    check("讀檔後游標已還原", QApplication.overrideCursor() is None)

    # --- 字數統計：和逐字元 isspace 完全等價，而且快 -----------------------
    # 舊寫法是逐字元的 Python 迴圈（20 MB 要 0.8 秒）；str.split() 用的正是
    # 同一套 isspace 判定，走 C 迴圈快九倍。樣本刻意塞各種 Unicode 空白。
    probe_text = ("a b" + chr(9) + "c" + chr(10) + chr(0x3000) + "g" + chr(0x1C)
                  + "H" + chr(0xA0) + "i j" + chr(0x2028) + "k" + chr(13) + chr(10))
    probe_path = os.path.join(tmp, "spaces.md")
    with open(probe_path, "w", encoding="utf-8", newline="") as handle:
        handle.write(probe_text)
    _, probe_meta = _doc_probe.read_text_file(probe_path)
    check("字數統計與逐字元 isspace 判定完全等價（全形空白、NBSP、U+001C、U+2028）",
          probe_meta.char_count == sum(1 for c in probe_text if not c.isspace()),
          f"{probe_meta.char_count}")
    ascii_path = os.path.join(tmp, "ascii12mb.md")
    with open(ascii_path, "w", encoding="utf-8") as handle:
        handle.write(("lorem ipsum dolor sit amet consectetur " * 30 + "\n") * 10500)
    t0 = _time.perf_counter()
    _doc_probe.read_text_file(ascii_path)
    elapsed = _time.perf_counter() - t0
    check("12 MB 純文字讀檔含統計在 0.3 秒內（逐字元迴圈要 0.5 秒以上）",
          elapsed < 0.3, f"{elapsed * 1000:.0f} ms")

    # --- 全形空白、&emsp; ----------------------------------------------------
    _check_wide_spaces()

    # --- 中文標題的錨點 ------------------------------------------------------
    # toc 預設的 slugify 把非 ASCII 全丟掉：`## 表格` 的 id 變成 _1，而手寫的
    # `[跳](#表格)` href 仍是 #表格，兩邊對不上，點了沒反應——連 sample.md 自己的
    # 示範連結都是死的。改用 slugify_unicode 之後 id 就是「表格」。
    anchor_doc = os.path.join(tmp, "anchors.md")
    with open(anchor_doc, "w", encoding="utf-8") as handle:
        handle.write("# 目錄\n\n[跳到表格](#表格)\n\n" + "填充段落。\n\n" * 300
                     + "## 表格\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n## 表格\n\n第二個同名標題。\n")
    with open(anchor_doc, encoding="utf-8") as handle:
        anchor_html = _doc_probe.markdown_to_html(handle.read(), "light")
    check("中文標題的 id 保留中文（toc 用 slugify_unicode），重複標題加 _1",
          'name="表格"' in anchor_html and 'name="表格_1"' in anchor_html
          and 'href="#表格"' in anchor_html,
          str(re.findall(r'name="([^"]+)"', anchor_html)))
    viewer.open_path(anchor_doc, new_tab=True)
    pump(500)
    viewer.flush_pending_chunks()
    pump(300)
    anchor_bar = viewer.browser.verticalScrollBar()
    anchor_bar.setValue(0)
    viewer._on_anchor_clicked(QUrl("#表格"))
    pump(400)
    check("點中文錨點會捲到該標題（以前 id 是 _1，對不上，點了沒反應）",
          anchor_bar.value() > 0, f"scroll={anchor_bar.value()} max={anchor_bar.maximum()}")

    # --- 破圖佔位：圖示 + alt 文字 + 作者寫的路徑 ----------------------------
    # Qt 內建的破圖是 :/qt-project.org/styles/commonstyle/images/file-16.png，
    # 一張 16x16 的灰色小檔案圖，既不顯示 alt、也不說是哪個路徑壞了。
    from PyQt6.QtCore import QUrl as _QUrl
    from PyQt6.QtGui import QTextDocument as _QTextDocument

    from app import document as _document

    broken_doc = os.path.join(tmp, "broken_images.md")
    with open(broken_doc, "w", encoding="utf-8") as handle:
        handle.write(chr(10).join([
            "# 破圖", "",
            "![系統架構資料流圖](docs/nope.png)", "",
            "![](assets/no-alt.png)", "",
            "結尾。",
        ]))
    viewer.open_path(broken_doc, new_tab=True)
    pump(500)

    alts = _document.image_alts(viewer._tab.build_html(viewer._theme))
    check("alt 文字有從 HTML 抽出來",
          alts.get("docs/nope.png") == "系統架構資料流圖", str(alts))
    check("沒有 alt 的圖也會被收進對照表（值為空字串）",
          alts.get("assets/no-alt.png") == "", str(alts))

    # 【這條專門守鍵值解析】loadResource 收到的是 Qt 用 baseUrl 解析過的絕對
    # url，不是 HTML 裡的原始 src。用原始 src 當鍵一定查不到，alt 就會失效。
    base = viewer.browser.document().baseUrl()
    resolved = base.resolved(_QUrl("docs/nope.png")).toString()
    check("前置：解析後的 url 和原始 src 不同（否則這條沒在測東西）",
          resolved != "docs/nope.png", resolved)
    check("alt 對照表以解析後的 url 為鍵",
          viewer.browser._image_alts.get(resolved, ("", ""))[0] == "系統架構資料流圖",
          str(list(viewer.browser._image_alts)[:2]))

    image_type = _QTextDocument.ResourceType.ImageResource.value
    placeholder = viewer.browser.loadResource(image_type, _QUrl(resolved))
    check("載不到的圖片回傳自己畫的替代圖，而不是 null",
          placeholder is not None and not placeholder.isNull())
    # Qt 的預設是 16x16；我們畫的一定比它大得多（要放得下圖示與兩行字）。
    # 先確認拿得到東西才量尺寸：上一條紅的時候 placeholder 可能是 None，
    # 直接 .width() 會讓整個區塊當掉而不是乾淨地報一條失敗。
    have = placeholder is not None and hasattr(placeholder, "width")
    check("替代圖不是 Qt 內建的 16x16 小圖示",
          have and placeholder.width() > 120 and placeholder.height() > 40,
          f"{placeholder.width()}x{placeholder.height()}" if have else "沒有拿到圖")

    # 【高 DPI】替代圖要以實體像素繪製並標上 devicePixelRatio，否則會以 1x
    # 畫好再被放大，文字糊掉。
    expected_dpr = viewer.browser.devicePixelRatioF() or 1.0
    check("替代圖標上了正確的裝置像素比",
          have and abs(placeholder.devicePixelRatio() - expected_dpr) < 0.01,
          str(placeholder.devicePixelRatio()) if have else "沒有拿到圖")

    # 【不能重複套用 DPR】設定 devicePixelRatio 的時機若在 QPainter 之前，
    # Qt 會自己套一次縮放、程式再套一次，內容就會被畫成 1.5 倍大而溢出圖片邊界。
    # 虛線圓角框畫在 (1,1)-(w-3,h-3)，所以最右一整欄像素必定是透明的；
    # 一旦重複縮放，那一欄會被內容佔滿。
    if have:
        edge = [placeholder.pixelColor(placeholder.width() - 1, y).alpha()
                for y in range(placeholder.height())]
        check("替代圖的內容沒有溢出邊界（沒有重複套用 DPR）",
              max(edge) == 0, f"最右欄最大 alpha={max(edge)}")

    ok_png = os.path.join(tmp, "real.png")
    _QImage_ok = QImage(120, 40, QImage.Format.Format_ARGB32)
    _QImage_ok.fill(Qt.GlobalColor.green)
    _QImage_ok.save(ok_png)
    real = viewer.browser.loadResource(image_type, _QUrl.fromLocalFile(ok_png))
    check("正常的圖片不受影響（沒有被換成替代圖）",
          real is not None and not real.isNull() and real.width() == 120,
          str(real.width()) if real is not None else "None")

    viewer.close_tab_at(viewer._active)
    pump(300)

    # --- 搜尋：輸入防抖、上下一筆只換兩筆高亮、高亮上限 ----------------------
    search_doc = os.path.join(tmp, "search_perf.md")
    with open(search_doc, "w", encoding="utf-8") as handle:
        handle.write("# 搜尋效能\n\n" + "\n\n".join(
            f"第 {i} 段 zeta 內容。" for i in range(400)))
    viewer.open_path(search_doc, new_tab=True)
    pump(400)
    bar = viewer.find_bar
    bar.activate()
    pump(200)
    # activate() 會沿用上次留在輸入框裡的搜尋詞，先清乾淨再測防抖，
    # 否則 setText 的值和原本一樣就不算變更、textChanged 根本不發
    bar.input.setText("")
    app.processEvents()

    # 防抖：打完字的當下不該立刻掃整份文件
    bar.input.setText("zeta")
    app.processEvents()
    check("輸入後未過防抖時尚未比對", not bar._matches, str(len(bar._matches)))
    pump(bar.DEBOUNCE_MS + 250)
    check("防抖過後才真的比對", len(bar._matches) == 400, str(len(bar._matches)))

    # 清空是廉價操作，要立刻生效才跟手（不進防抖）
    bar.input.setText("")
    app.processEvents()
    check("清空搜尋詞立刻生效，不必等防抖", not bar._matches)

    # Enter 要先把還在等的防抖兌現，不能拿舊結果來跳
    bar.input.setText("zeta")
    app.processEvents()
    bar.search(forward=True)
    check("Enter 會先兌現防抖再跳（不是拿舊結果）",
          len(bar._matches) == 400 and bar._current_index == 1,
          f"matches={len(bar._matches)} index={bar._current_index}")

    # 上/下一筆只換兩筆高亮：其餘 selection 物件必須是同一批被沿用
    pump(200)
    before_list = list(bar._selections)   # 複製一份，讓舊物件不會被回收
    before_ids = [id(sel) for sel in before_list]
    index_before = bar._current_index
    bar.search(forward=True)
    app.processEvents()
    after_ids = [id(sel) for sel in bar._selections]
    reused = sum(1 for a, b in zip(before_ids, after_ids) if a == b)
    check("前置：高亮筆數與比對數一致（未達上限）",
          len(before_ids) == 400 and len(after_ids) == 400,
          f"{len(before_ids)} / {len(after_ids)}")
    check("下一筆只換掉兩筆高亮，其餘沿用",
          reused == len(before_ids) - 2,
          f"沿用 {reused} / {len(before_ids)}，換掉 {len(before_ids) - reused}")
    check("下一筆確實有前進，且記錄的已上色索引跟著更新",
          bar._current_index == (index_before + 1) % 400
          and bar._painted_current == bar._current_index,
          f"index={bar._current_index} painted={bar._painted_current}")

    # 回上一筆同樣只換兩筆
    back_list = list(bar._selections)     # 同上，抓住參照才能安全比對 id
    back_ids = [id(sel) for sel in back_list]
    bar.search(forward=False)
    app.processEvents()
    reused_back = sum(1 for a, b in zip(back_ids, [id(x) for x in bar._selections])
                      if a == b)
    check("上一筆也只換掉兩筆高亮",
          reused_back == len(back_ids) - 2,
          f"沿用 {reused_back} / {len(back_ids)}")

    # 換配色會連帶重新渲染（setHtml 把文件清空再填回），快取裡的 QTextCursor
    # 會整批被折到位置 0。這兩條同時守住「配色有換新」與「位置沒有塌掉」。
    theme_before = viewer._theme
    other_theme = "light" if theme_before == "dark" else "dark"
    viewer.apply_theme(other_theme)
    pump(400)
    positions = [sel.cursor.selectionStart() for sel in bar._selections]
    check("換配色重新渲染後高亮位置沒有塌到文件開頭",
          len(positions) > 2 and positions == sorted(positions)
          and positions[:3] == bar._matches[:3],
          f"前三筆 {positions[:3]} vs {bar._matches[:3]}")
    others = [sel for i, sel in enumerate(bar._selections)
              if i != bar._current_index - bar._window[0]]
    expected_bg = QColor(styles.palette(other_theme)["find_match_bg"]).name()
    check("換配色後高亮用的是新配色",
          bool(others)
          and others[0].format.background().color().name() == expected_bg,
          others[0].format.background().color().name() if others else "無")
    viewer.apply_theme(theme_before)
    pump(400)

    # 高亮上限：比對數不受限，但交給 Qt 的筆數要被夾住
    original_cap = type(bar).MAX_HIGHLIGHTS
    type(bar).MAX_HIGHLIGHTS = 50
    try:
        bar.input.setText("")
        app.processEvents()
        bar.input.setText("zeta")
        pump(bar.DEBOUNCE_MS + 250)
        check("超過上限時比對數仍是實數", len(bar._matches) == 400,
              str(len(bar._matches)))
        check("超過上限時交給 Qt 的高亮筆數被夾住",
              len(bar._selections) == 50, str(len(bar._selections)))
        check("超過上限時狀態列說明只高亮鄰近筆數",
              "400" in bar.status.text() and "50" in bar.status.text(),
              bar.status.text())
        # 窗格要涵蓋目前這一筆，否則使用者所在位置看不到高亮
        low, high = bar._window
        check("高亮窗格涵蓋目前這一筆",
              low <= bar._current_index < high,
              f"index={bar._current_index} window={bar._window}")
        # 窗格不該每跳一筆就滑動——否則快路徑永遠用不到
        window_before = bar._window
        bar.search(forward=True)
        app.processEvents()
        check("在窗格內前進時窗格不滑動（快路徑仍成立）",
              bar._window == window_before, f"{window_before} -> {bar._window}")
    finally:
        type(bar).MAX_HIGHLIGHTS = original_cap
    bar.deactivate()
    pump(200)

    # --- 搜尋比對選項：區分大小寫（Alt+C）、全字（Alt+W）---------------------
    check("預設不區分大小寫、不限全字",
          not bar.case_button.isChecked() and not bar.word_button.isChecked(),
          f"case={bar.case_button.isChecked()} whole={bar.word_button.isChecked()}")

    opt_doc = os.path.join(tmp, "find_options.md")
    with open(opt_doc, "w", encoding="utf-8") as handle:
        handle.write("# Cat\n\ncat category concat cat.\n\n"
                     "The the THE theme\n\n搜尋 搜尋列 全文搜尋\n")
    viewer.open_path(opt_doc, new_tab=True)
    pump(400)
    bar.activate()
    pump(200)

    def scan(text, case, whole):
        """把兩個選項擺好、搜一次，回傳比對數。"""
        bar.case_button.setChecked(case)
        bar.word_button.setChecked(whole)
        # 先清空再填：值和上次一樣的話 textChanged 根本不發（同 §防抖 那段）
        bar.input.setText("")
        app.processEvents()
        bar.input.setText(text)
        pump(bar.DEBOUNCE_MS + 250)
        return len(bar._matches)

    plain_the = scan("the", False, False)
    cased_the = scan("the", True, False)
    check("區分大小寫會濾掉 The / THE",
          plain_the == 4 and cased_the == 2, f"{plain_the} -> {cased_the}")
    check("兩個選項可以同時生效",
          scan("the", True, True) == 1, str(len(bar._matches)))

    plain_cat = scan("cat", False, False)
    whole_cat = scan("cat", False, True)
    check("全字會濾掉 category / concat（標點結尾仍算全字）",
          plain_cat == 5 and whole_cat == 3, f"{plain_cat} -> {whole_cat}")

    # 中文沒有空白斷詞，Qt 會把一整串中文當成同一個詞：這是 FindWholeWords
    # 的既定語意（和其他編輯器一致），刻意不做中文特例。寫成測試是為了讓
    # 「有人哪天覺得這是 bug 而去加特例」時，先看見這條說明。
    plain_cjk = scan("搜尋", False, False)
    whole_cjk = scan("搜尋", False, True)
    check("全字對中文以空白斷詞：「全文搜尋」內的「搜尋」不算相符",
          plain_cjk == 3 and whole_cjk == 1, f"{plain_cjk} -> {whole_cjk}")

    # 高亮的範圍要跟著選項走，不是只有計數變
    scan("the", True, False)
    cased_texts = {sel.cursor.selectedText() for sel in bar._selections}
    check("區分大小寫時高亮到的文字與搜尋詞完全相同",
          cased_texts == {"the"}, str(cased_texts))
    scan("the", False, False)
    plain_texts = {sel.cursor.selectedText() for sel in bar._selections}
    check("不區分大小寫時高亮涵蓋不同大小寫的寫法",
          len(plain_texts) > 1, str(plain_texts))

    # 點按鈕是一次明確的操作，不該還要等防抖才看到結果
    bar.case_button.setChecked(True)
    app.processEvents()
    check("切換選項立刻重算，不進防抖",
          len(bar._matches) == 2, str(len(bar._matches)))

    # 選項要落盤（比照設定面板：元件送訊號、viewer 寫 QSettings）
    bar.case_button.setChecked(True)
    bar.word_button.setChecked(False)
    app.processEvents()
    stored = _settings_handle()
    check("選項變動會寫進 QSettings",
          stored.value(config.KEY_FIND_CASE_SENSITIVE, type=bool) is True
          and stored.value(config.KEY_FIND_WHOLE_WORDS, type=bool) is False,
          f"case={stored.value(config.KEY_FIND_CASE_SENSITIVE)} "
          f"whole={stored.value(config.KEY_FIND_WHOLE_WORDS)}")

    # set_options 是「載入時把外觀對上設定」，不是使用者操作，不該反向寫回去
    stored.setValue(config.KEY_FIND_WHOLE_WORDS, "哨兵")
    bar.set_options(True, True)
    app.processEvents()
    check("set_options 不會反向送出訊號（不覆寫設定）",
          stored.value(config.KEY_FIND_WHOLE_WORDS) == "哨兵",
          str(stored.value(config.KEY_FIND_WHOLE_WORDS)))
    check("set_options 有把按鈕的勾選狀態擺對",
          bar.case_button.isChecked() and bar.word_button.isChecked())

    # 比對規則變了就得重掃，否則按鈕亮著、高亮卻還是舊規則算出來的
    scan("the", False, False)
    bar.set_options(True, False)
    app.processEvents()
    check("搜尋列開著時 set_options 會重掃",
          len(bar._matches) == 2, str(len(bar._matches)))

    # blockSignals 會把 toggled 一起擋掉，而圖示重新著色正是掛在 toggled 上的：
    # 少了 set_checked_silently 裡那次 refresh_icon，按鈕會勾起來卻停在灰色。
    lit = bar.case_button.icon().pixmap(config.ICON_PIXEL_SIZE).toImage()
    bar.set_options(False, False)
    app.processEvents()
    dim = bar.case_button.icon().pixmap(config.ICON_PIXEL_SIZE).toImage()
    check("勾選狀態下圖示改用強調色（set_checked_silently 有補畫）",
          lit != dim)

    # Alt+C／Alt+W：tooltip 上就是這樣寫的，焦點不在輸入框時也必須生效
    from PyQt6.QtTest import QTest

    viewer.activateWindow()
    viewer.raise_()
    pump(300)
    viewer.browser.setFocus()
    pump(150)
    QTest.keyClick(viewer, Qt.Key.Key_C, Qt.KeyboardModifier.AltModifier)
    QTest.keyClick(viewer, Qt.Key.Key_W, Qt.KeyboardModifier.AltModifier)
    pump(200)
    check("焦點在閱讀區時 Alt+C／Alt+W 仍能切換選項",
          bar.case_button.isChecked() and bar.word_button.isChecked(),
          f"case={bar.case_button.isChecked()} whole={bar.word_button.isChecked()}")
    typed = bar.input.text()
    check("Alt+W 不會把 w 打進搜尋框", "w" not in typed, repr(typed))

    # 收起來的搜尋列不該還吃這兩個快捷鍵
    bar.set_options(False, False)
    bar.deactivate()
    pump(200)
    QTest.keyClick(viewer, Qt.Key.Key_C, Qt.KeyboardModifier.AltModifier)
    pump(150)
    check("搜尋列收起時 Alt+C 不生效",
          not bar.case_button.isChecked())

    # 開啟新視窗要沿用上次的選項（讀取發生在 _build_ui 之前）
    stored.setValue(config.KEY_FIND_CASE_SENSITIVE, True)
    stored.setValue(config.KEY_FIND_WHOLE_WORDS, True)
    stored.sync()
    fresh = MarkdownViewer()
    check("新視窗建構時就套用上次的搜尋選項",
          fresh.find_bar.case_button.isChecked()
          and fresh.find_bar.word_button.isChecked(),
          f"case={fresh.find_bar.case_button.isChecked()} "
          f"whole={fresh.find_bar.word_button.isChecked()}")
    fresh.close()
    pump(250)

    # 恢復預設要把這兩項也一起帶回去
    viewer.find_bar.set_options(True, True)
    viewer.reset_settings()
    pump(300)
    check("恢復預設會把搜尋選項一起關掉",
          not bar.case_button.isChecked() and not bar.word_button.isChecked()
          and stored.value(config.KEY_FIND_CASE_SENSITIVE, type=bool) is False
          and stored.value(config.KEY_FIND_WHOLE_WORDS, type=bool) is False,
          f"case={bar.case_button.isChecked()} whole={bar.word_button.isChecked()} "
          f"stored={stored.value(config.KEY_FIND_CASE_SENSITIVE)}/"
          f"{stored.value(config.KEY_FIND_WHOLE_WORDS)}")

    # --- 搜尋列是可拖曳的浮動面板 --------------------------------------------
    from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect
    from PyQt6.QtGui import QMouseEvent

    def send_mouse(widget, kind, pos):
        button = Qt.MouseButton.LeftButton
        buttons = (Qt.MouseButton.NoButton
                   if kind == QEvent.Type.MouseButtonRelease else button)
        app.sendEvent(widget, QMouseEvent(
            kind, QPointF(pos), QPointF(widget.mapToGlobal(pos)),
            button, buttons, Qt.KeyboardModifier.NoModifier))

    def drag_bar(delta):
        """從把手中心按下、拖 delta、放開（走真正的滑鼠事件處理）。"""
        start = bar.grip.mapTo(bar, bar.grip.rect().center())
        send_mouse(bar, QEvent.Type.MouseButtonPress, start)
        send_mouse(bar, QEvent.Type.MouseMove, start + delta)
        send_mouse(bar, QEvent.Type.MouseButtonRelease, start + delta)
        app.processEvents()

    def edges(rect):
        return rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height()

    # 讓位的測試要用長文件（400 段），短文件捲不動
    viewer.activate_tab(viewer._index_of_path(search_doc))
    pump(300)
    stack_before = QRect(viewer.stack.geometry())
    viewer.show_find()
    pump(300)
    check("搜尋列是浮動面板，開啟時不推開內文",
          viewer.stack.geometry() == stack_before,
          f"{edges(stack_before)} -> {edges(viewer.stack.geometry())}")
    sx, sy, sr, sb = edges(viewer.stack.geometry())
    bx, by, br, bb = edges(bar.geometry())
    dx0, dy0 = config.DEFAULT_FIND_BAR_OFFSET
    check("預設停在內文區右上角",
          bar.isVisible() and sr - br == dx0 and by - sy == dy0,
          f"右緣差 {sr - br} 上緣差 {by - sy}")

    # 【浮動面板一定要不透明】純 QWidget 預設不套用 QSS 的 background-color 與
    # border，要開 WA_StyledBackground 才會畫（設定面板早就踩過同一個坑）。
    # 排在版面裡時看不出來，浮到內文上就是整塊透明：文字直接透出來、輸入框
    # 看起來跟頁面同色，像印在文章上。取樣面板左邊框與把手之間那條純背景。
    width_before = viewer._content_width
    viewer.set_content_width(0)          # 不限寬，文字才會鋪到面板底下
    pump(500)
    surface = styles.palette(viewer._theme)["surface"].lower()
    shot = viewer.grab().toImage()
    shot_dpr = shot.width() / viewer.width()   # grab 是實體像素，幾何是邏輯像素
    g = bar.geometry()
    strip = [shot.pixelColor(int((g.x() + 3 + 1) * shot_dpr),
                             int((g.y() + y + 1) * shot_dpr)).name()
             for y in range(12, g.height() - 12)]
    check("搜尋列浮在內文上時不透明（面板背景與外框真的畫出來）",
          bool(strip) and set(strip) == {surface},
          f"面板色 {surface}，取樣到 {sorted(set(strip))[:4]}")
    viewer.set_content_width(width_before)
    pump(400)

    before = bar.geometry()
    drag_bar(QPoint(-300, 200))
    moved = bar.geometry()
    check("拖曳把手會移動面板",
          moved.topLeft() == before.topLeft() + QPoint(-300, 200),
          f"{edges(before)} -> {edges(moved)}")
    check("放開後換算成最近的角落（落在左上半邊 -> TL）",
          bar._corner == "TL"
          and bar._corner_offset == QPoint(moved.x() - sx, moved.y() - sy),
          f"{bar._corner} {bar._corner_offset}")
    check("拖曳放開後位置寫進 QSettings",
          stored.value(config.KEY_FIND_BAR_CORNER) == "TL"
          and stored.value(config.KEY_FIND_BAR_OFFSET_X, type=int) == moved.x() - sx
          and stored.value(config.KEY_FIND_BAR_OFFSET_Y, type=int) == moved.y() - sy,
          f"{stored.value(config.KEY_FIND_BAR_CORNER)} "
          f"{stored.value(config.KEY_FIND_BAR_OFFSET_X)}/"
          f"{stored.value(config.KEY_FIND_BAR_OFFSET_Y)}")

    drag_bar(QPoint(-2000, 2000))
    check("拖出內文區會被夾在邊界內（並錨到左下）",
          viewer.stack.geometry().contains(bar.geometry()) and bar._corner == "BL",
          f"{edges(bar.geometry())} in {edges(viewer.stack.geometry())} {bar._corner}")

    bar.set_placement("TL", 5000, 5000)
    check("位移超出範圍時 reposition 會夾回內文區",
          viewer.stack.geometry().contains(bar.geometry()),
          f"{edges(bar.geometry())} vs {edges(viewer.stack.geometry())}")
    bar.set_placement("BL", 0, 0)

    # 錨定：放在左下的面板，視窗縮放時要一直貼著左下
    viewer.resize(640, 500)
    pump(400)
    sx, sy, sr, sb = edges(viewer.stack.geometry())
    small = bar.geometry()
    viewer.resize(1120, 820)
    pump(400)
    sx2, sy2, sr2, sb2 = edges(viewer.stack.geometry())
    big = bar.geometry()
    check("視窗縮放時面板跟著錨定的角落走（左下）",
          viewer.stack.geometry().contains(big)
          and small.x() - sx == big.x() - sx2 == 0
          and sb - (small.y() + small.height()) == sb2 - (big.y() + big.height()) == 0,
          f"小 {edges(small)}/{(sx, sb)} 大 {edges(big)}/{(sx2, sb2)}")

    # 置中：跳到畫面外的那一筆不能貼在畫面上下緣（ensureCursorVisible 只捲最小量，
    # 從畫面外跳過來一定落在最邊那一行）。捲軸已到頂／底、物理上無法置中的不算。
    bar.set_placement("TR", 0, 0)
    bar.input.setText("")
    app.processEvents()
    bar.input.setText("zeta")
    pump(bar.DEBOUNCE_MS + 300)
    vbar = viewer.browser.verticalScrollBar()
    at_edge = jumps = 0
    for _ in range(60):
        before = vbar.value()
        bar.search(forward=True)
        app.processEvents()
        if vbar.value() == before or vbar.value() in (vbar.minimum(), vbar.maximum()):
            continue
        jumps += 1
        rect = viewer.browser.cursorRect()
        view_h = viewer.browser.viewport().height()
        if rect.top() < view_h // 6 or rect.bottom() > view_h - view_h // 6:
            at_edge += 1
    check("跳到畫面外的相符項會捲到畫面中段，不貼邊（連按 60 次下一筆）",
          jumps >= 5 and at_edge == 0, f"捲動 {jumps} 次，貼邊 {at_edge} 次")

    # 讓位：面板放在底部「靠左」、蓋住文字欄，連按下一筆，目前那筆不得被壓住。
    # 一定要蓋到文字欄：放在底部正中的話文字（靠左）和面板在水平方向根本不相交，
    # 有沒有讓位邏輯都是 0 次，測試等於沒測（實測拿掉 _reveal_current 照樣全綠）。
    bar.input.setText("")
    app.processEvents()
    bar.input.setText("zeta")
    pump(bar.DEBOUNCE_MS + 300)
    sx, sy, sr, sb = edges(viewer.stack.geometry())
    target = QPoint(sx + 40, sb - bar.height() - 4)
    drag_bar(target - bar.geometry().topLeft())
    first_rect = viewer.browser.cursorRect()
    bar_in_vp = QRect(viewer.browser.viewport().mapFromGlobal(
        bar.mapToGlobal(QPoint(0, 0))), bar.size())
    check("前置：面板在水平方向確實蓋到文字欄（否則下一條測不到東西）",
          bar_in_vp.left() <= first_rect.left() <= bar_in_vp.right(),
          f"文字 x={first_rect.left()} 面板 x={bar_in_vp.left()}..{bar_in_vp.right()}")
    covered = 0
    for _ in range(40):
        bar.search(forward=True)
        app.processEvents()
        vp = viewer.browser.viewport()
        bar_in_vp = QRect(vp.mapFromGlobal(bar.mapToGlobal(QPoint(0, 0))), bar.size())
        if bar_in_vp.intersects(viewer.browser.cursorRect()):
            covered += 1
    check("被面板壓住的相符項會自動讓開（連按 40 次下一筆）",
          len(bar._matches) == 400 and covered == 0,
          f"matches={len(bar._matches)} 壓住 {covered} 次")

    # 狀態列收起：內文區變高，錨在底部的面板要跟著下移
    gap_before = edges(viewer.stack.geometry())[3] - (bar.y() + bar.height())
    viewer.set_status_bar_visible(False)
    pump(300)
    gap_after = edges(viewer.stack.geometry())[3] - (bar.y() + bar.height())
    viewer.set_status_bar_visible(True)
    pump(300)
    check("狀態列收起時錨在底部的面板跟著移動",
          gap_before == gap_after, f"{gap_before} -> {gap_after}")

    # 新視窗建構時就套用上次的位置
    corner_now, offset_now = bar._corner, QPoint(bar._corner_offset)
    fresh = MarkdownViewer(search_doc)
    fresh.resize(900, 600)
    fresh.show()
    pump(500)
    fresh.show_find()
    pump(300)
    check("新視窗建構時就套用上次的搜尋列位置",
          fresh.find_bar._corner == corner_now
          and fresh.find_bar._corner_offset == offset_now,
          f"{fresh.find_bar._corner} {fresh.find_bar._corner_offset} "
          f"vs {corner_now} {offset_now}")
    fresh.close()
    pump(250)

    viewer.reset_settings()
    pump(300)
    check("恢復預設會把搜尋列位置一起帶回右上",
          bar._corner == config.DEFAULT_FIND_BAR_CORNER
          and bar._corner_offset == QPoint(*config.DEFAULT_FIND_BAR_OFFSET)
          and stored.value(config.KEY_FIND_BAR_CORNER) == config.DEFAULT_FIND_BAR_CORNER,
          f"{bar._corner} {bar._corner_offset} "
          f"stored={stored.value(config.KEY_FIND_BAR_CORNER)}")
    bar.deactivate()
    pump(200)

    # -- YAML front matter 屬性表 -------------------------------------------
    # 以前：文件開頭 ---…--- 的 metadata 會被畫成水平線＋setext 大標題。
    # 現在：合格的 YAML front matter 被剝離、組成文件頂端一個淡色的小型鍵／值
    #       屬性表；不合格（未關閉、中間有非 YAML 行、前面有空行、空 front
    #       matter）一律退回原樣交給 Markdown，文件絕不會開不了。
    fm_basic = _doc_probe.markdown_to_html(
        "---\ntitle: 我的文章\nauthor: Sam\n---\n# 內文\n", "light")
    check("front matter 基本鍵值顯示成小型屬性表",
          '<table class="frontmatter"' in fm_basic
          and '<td class="fmkey">title</td>' in fm_basic
          and "我的文章" in fm_basic and "author" in fm_basic,
          fm_basic[:200])

    fm_block = _doc_probe.markdown_to_html(
        "---\ntags:\n  - python\n  - qt\n---\nx\n", "light")
    fm_inline = _doc_probe.markdown_to_html(
        "---\nlangs: [zh, en]\n---\nx\n", "light")
    check("front matter 區塊清單與行內清單都以「、」併呈",
          "python、qt" in fm_block and "zh、en" in fm_inline,
          f"block={('python、qt' in fm_block)} inline={('zh、en' in fm_inline)}")

    fm_commas = _doc_probe.markdown_to_html(
        "---\nauthors: [\"Lee, Mei\", 'Chen, Yu', O'Brien, Sam]\n---\nx\n", "light")
    check("front matter 行內清單保留引號內的逗號，姓名中的撇號不影響下一項",
          "Lee, Mei、Chen, Yu、O&#x27;Brien、Sam" in fm_commas, fm_commas[:300])

    fm_quote = _doc_probe.markdown_to_html(
        '---\ntitle: "帶引號"\n---\nx\n', "light")
    check("front matter 值的成對引號被剝除",
          "帶引號" in fm_quote and "&quot;帶引號&quot;" not in fm_quote,
          fm_quote[:200])

    # '...' 後刻意留一行空白：讓「錨點」那條的 body 位移突變（close+2）只吃掉這
    # 行空白而非「內文」，兩條突變因此互相隔離、各自只讓自己那條紅。
    fm_dots = _doc_probe.markdown_to_html("---\ntitle: x\n...\n\n內文\n", "light")
    check("front matter 以 ... 結尾也認得",
          'class="frontmatter"' in fm_dots and "內文" in fm_dots,
          fm_dots[:200])

    # 第一行 --- 後接一個合法鍵行 title: 標題，再接不像 YAML 的散文行「關於本文」，
    # 讓 _parse 能產出非空 pairs——成表與否只由 _looks_like_yaml_line 這一關決定。
    fm_hr = _doc_probe.markdown_to_html(
        "---\ntitle: 標題\n關於本文\n---\n正文\n", "light")
    check("--- 當水平線的普通文件不被誤判成 front matter",
          'class="frontmatter"' not in fm_hr and "關於本文" in fm_hr,
          fm_hr[:200])

    fm_blank = _doc_probe.markdown_to_html("\n---\ntitle: x\n---\n", "light")
    check("front matter 前面有空行就不算（第一行必須正好是 ---）",
          'class="frontmatter"' not in fm_blank, fm_blank[:200])

    fm_esc = _doc_probe.markdown_to_html("---\ntitle: <b>粗</b>\n---\nx\n", "light")
    check("front matter 值裡的 HTML/Markdown 被 escape 不解析",
          "&lt;b&gt;粗&lt;/b&gt;" in fm_esc and "<b>粗</b>" not in fm_esc,
          fm_esc[:200])

    fm_prog_doc = "---\ntitle: 首屏\n---\n\n" + ("## 段\n\n內容一段。\n\n" * 250)
    fm_prog_page = _doc_probe.render_document(
        fm_prog_doc, _doc_probe.meta_for_pasted(fm_prog_doc), "light")
    fm_head, fm_chunks = _doc_probe.split_for_progressive_render(fm_prog_page)
    fm_after_key = (fm_head[fm_head.index("frontmatter"):]
                    if "frontmatter" in fm_head else "")
    check("分段渲染時 front matter 表在首屏且是完整一個表格",
          bool(fm_chunks) and 'class="frontmatter"' in fm_head
          and fm_head.count('class="frontmatter"') == 1
          and "</table>" in fm_after_key,
          f"chunks={len(fm_chunks)} "
          f"count={fm_head.count('class=' + chr(34) + 'frontmatter' + chr(34))}")

    fm_tab = _DT()
    fm_tab.set_pasted("---\nsource: 剪貼簿\n---\n內容\n")
    fm_paste = fm_tab.build_html("light")
    check("貼上的 Markdown 走同一個轉換，front matter 也成表",
          'class="frontmatter"' in fm_paste and "剪貼簿" in fm_paste,
          fm_paste[:200])

    fm_css_light = styles.build_doc_css("light", 11.0, 160, "zh_TW")
    fm_css_dark = styles.build_doc_css("dark", 11.0, 160, "zh_TW")
    check("深淺色主題各有 front matter 屬性表樣式",
          all(sel in fm_css_light for sel in
              ("table.frontmatter", "td.fmkey", "td.fmval"))
          and all(sel in fm_css_dark for sel in
                  ("table.frontmatter", "td.fmkey", "td.fmval")),
          "light/dark 三個選擇器")

    # 渲染路徑會剝離 front matter，但字數統計在 read_text_file 對全文算、不剝離。
    # 對照 full（含 front matter）與 body_only（剝離後）證明兩者不同，再釘死
    # char_count 照 full 算——這才驗到「渲染剝離、統計不剝離」這條不變式。
    fm_wc_path = os.path.join(tmp, "fm_wordcount.md")
    fm_wc_src = "---\ntitle: 統計\ntags: [a, b]\n---\n\n正文一段。\n"
    with open(fm_wc_path, "w", encoding="utf-8") as handle:
        handle.write(fm_wc_src)
    fm_wc_text, fm_wc_meta = _doc_probe.read_text_file(fm_wc_path)
    fm_wc_full = sum(map(len, fm_wc_text.split()))
    fm_wc_body = sum(map(len, _doc_probe.split_front_matter(fm_wc_text)[1].split()))
    check("front matter 不影響原始字數（渲染剝離、統計照全文算）",
          'class="frontmatter"' in _doc_probe.markdown_to_html(fm_wc_text, "light")
          and fm_wc_full > fm_wc_body
          and fm_wc_meta.char_count == fm_wc_full,
          f"full={fm_wc_full} body_only={fm_wc_body} char_count={fm_wc_meta.char_count}")

    fm_anchor = _doc_probe.markdown_to_html("---\ntitle: x\n---\n## 表格\n", "light")
    check("front matter 後的標題錨點與內文不受剝離影響",
          'class="frontmatter"' in fm_anchor and 'name="表格"' in fm_anchor,
          fm_anchor[:200])

    fm_mermaid = _doc_probe.markdown_to_html(
        "---\ntitle: 圖\n---\n\n```mermaid\ngraph TD\nA-->B\n```\n", "light")
    check("front matter 剝離在 Mermaid 前處理之前（兩者並存）",
          'class="frontmatter"' in fm_mermaid and 'src="mermaid:' in fm_mermaid,
          fm_mermaid[:200])

    fm_unclosed = _doc_probe.markdown_to_html(
        "---\ntitle: 未關閉\nauthor: 保留\n", "light")
    check("沒有結尾分隔符的 front matter 退回原樣、不吞內文",
          'class="frontmatter"' not in fm_unclosed and "title: 未關閉" in fm_unclosed,
          fm_unclosed[:200])

    # ── 裸網址自動連結（autolink） ──────────────────────────────────────────
    # 以前：裸網址不成連結；www. 被誤判為本機路徑找不到。
    # 現在：BareUrlInlineProcessor（優先序 85）把 http(s)://、www.、郵件轉成 <a>。
    _al = _doc_probe.markdown_to_html  # 與上面同一個別名

    al_https = _al("看 https://example.com/a 這裡", "light")
    check("裸 http(s) 網址成連結且 href 正確",
          '<a href="https://example.com/a">https://example.com/a</a>' in al_https,
          al_https[:300])

    al_www = _al("www.example.com", "light")
    check("www. 網域補 http:// 成連結，顯示文字不帶 scheme",
          '<a href="http://www.example.com">www.example.com</a>' in al_www,
          al_www[:200])

    al_email = _al("寄 foo@bar.com 給我", "light")
    check("電子郵件轉成 mailto 連結",
          '<a href="mailto:foo@bar.com">foo@bar.com</a>' in al_email,
          al_email[:200])

    al_trail = _al("見 https://example.com. 與 https://x.io! 收", "light")
    check("結尾標點不吃：句點剝掉",
          'href="https://example.com"' in al_trail
          and 'href="https://example.com."' not in al_trail,
          al_trail[:300])
    check("結尾標點不吃：驚嘆號剝掉",
          'href="https://x.io"' in al_trail
          and 'href="https://x.io!"' not in al_trail,
          al_trail[:300])

    al_paren = _al("(https://a/b)", "light")
    al_paren2 = _al("https://a/b_(c)", "light")
    check("右括號配對：(url) 不含 )",
          'href="https://a/b"' in al_paren and 'href="https://a/b)"' not in al_paren,
          al_paren[:200])
    check("右括號配對：url_(c) 保留配對括號",
          'href="https://a/b_(c)"' in al_paren2,
          al_paren2[:200])

    al_code = _al("碼 `http://x.com` 尾", "light")
    check("行內碼裡的網址不變連結（<code> 整棵跳過）",
          '<code>http://x.com</code>' in al_code and '<a href' not in al_code,
          al_code[:200])

    # 程式碼圍欄裡的網址不變（與去掉 bare_url 的轉換器逐位元組相同）
    _al_code_doc = "```python\nhttp://in-code.com\n```\n"
    _al_ref = _doc_probe._build_converter("light")
    _al_ref.treeprocessors.deregister("bare_url")
    _al_ref.reset()
    _al_with = _al(_al_code_doc, "light")
    _al_without = _al_ref.convert(_al_code_doc)
    check("程式碼圍欄裡的網址不變（與無 autolink 轉換器逐位元組相同）",
          _al_with == _al_without and 'href="http://in-code.com"' not in _al_with,
          f"with={_al_with[:200]}")

    al_link = _al("[見 http://x.com](http://y.com)", "light")
    check("既有 Markdown 連結不被二次包（全文恰一個 <a）",
          al_link.lower().count("<a ") == 1 and 'href="http://y.com"' in al_link,
          al_link[:200])

    al_angle = _al("<https://example.com>", "light")
    check("<https://..> 角括號連結不變（已在 <a> 裡，不再包一層）",
          al_angle.lower().count("<a ") == 1
          and 'href="https://example.com"' in al_angle,
          al_angle[:200])

    _NOTE_RE = '<table class="notice mermaid-note"'
    al_mermaid = _al(
        "```mermaid\ngantt\ntitle https://mermaid.example\n```", "light")
    check("Mermaid 不支援型退回程式碼區塊：網址不被連結",
          'href="https://mermaid.example"' not in al_mermaid
          and "https://mermaid.example" in al_mermaid
          and _NOTE_RE in al_mermaid,
          al_mermaid[:300])

    al_br = _al("見 http://x.com<br> 後", "light")
    check("URL 相鄰行內 HTML 不吃進佔位符：<br> 在連結外",
          'href="http://x.com"' in al_br and "klzzwxh" not in al_br,
          al_br[:300])

    al_span = _al('raw <span data-url="http://x.com">t</span> 後', "light")
    check("HTML 屬性裡的網址不變（原始 HTML 進了 htmlStash，樹裡只剩佔位符）",
          '<a href="http://x.com"' not in al_span,
          al_span[:200])

    # 第一版（inline 圖樣）連路徑裡的 *e* 都能護住；改成樹走訪後 inline 先跑完，
    # 星號已經變成強調，只保證底線（真實網址裡常見的那個）不被拆。
    al_under = _al("見 https://x/a_b_c/d_e 完", "light")
    check("URL 路徑內的底線不被當強調（整段網址進同一個 <a>）",
          '<a href="https://x/a_b_c/d_e">https://x/a_b_c/d_e</a>' in al_under
          and "<em>" not in al_under,
          al_under[:200])

    al_raw_a = _al('raw <a href="http://short">https://long.example/x</a> end', "light")
    check("原始 HTML <a> 內的網址不被二次包（全文恰一個 <a）",
          al_raw_a.lower().count("<a ") == 1,
          al_raw_a[:300])

    al_cemail = _al("信箱聯絡foo@bar.com，謝謝", "light")
    check("中文緊接郵件：local part 不吃中文",
          'href="mailto:foo@bar.com"' in al_cemail
          and "mailto:聯絡" not in al_cemail,
          al_cemail[:200])

    # www. 點擊走 http 外部開啟、不誤判本機檔案
    _al_opened: list[str] = []
    _al_orig = QDesktopServices.openUrl
    QDesktopServices.openUrl = staticmethod(
        lambda url: _al_opened.append(url.toString()) or True)
    viewer._on_anchor_clicked(QUrl("www.example.com"))
    QDesktopServices.openUrl = _al_orig
    check("www. 無 scheme 的錨點點擊補 http:// 交外部（不誤判本機路徑）",
          _al_opened == ["http://www.example.com"],
          str(_al_opened))

    # 大檔成本不超過 10%
    import time as _al_time
    _al_big_path = _write_big_doc(tmp, "al_perf.md")
    with open(_al_big_path, encoding="utf-8") as fh:
        _al_big_src = fh.read()
    _al_conv_with = _doc_probe._build_converter("light")
    _al_conv_without = _doc_probe._build_converter("light")
    _al_conv_without.treeprocessors.deregister("bare_url")
    _al_times_w, _al_times_wo = [], []
    for _ in range(3):
        _al_conv_with.reset()
        t0 = _al_time.perf_counter()
        _al_conv_with.convert(_al_big_src)
        _al_times_w.append(_al_time.perf_counter() - t0)
        _al_conv_without.reset()
        t0 = _al_time.perf_counter()
        _al_conv_without.convert(_al_big_src)
        _al_times_wo.append(_al_time.perf_counter() - t0)
    _al_tw = min(_al_times_w)
    _al_two = min(_al_times_wo)
    _al_ratio = _al_tw / _al_two if _al_two > 0 else 999.0
    check(f"大檔轉換多出的成本 < 10%（1.2MB，比值 {_al_ratio:.3f}，門檻 1.10）",
          _al_ratio < 1.10,
          f"with={_al_tw:.3f}s without={_al_two:.3f}s ratio={_al_ratio:.3f}")

    # 病態長字元塊不退化成 O(n²)（lookbehind 防守）
    _al_long = "a" * 200_000
    _al_t0 = _al_time.perf_counter()
    _al(_al_long, "light")
    _al_elapsed = _al_time.perf_counter() - _al_t0
    check("病態長字元塊不退化成 O(n²)（200k 個 a，1 秒內）",
          _al_elapsed < 1.0,
          f"elapsed={_al_elapsed:.3f}s")

    viewer.close()
    pump(300)
    _settings_handle().clear()


# ===========================================================================
# 區塊：渲染快取
# ===========================================================================
def section_render_cache(args) -> None:
    """HTML 快取與轉換器重用——重點是「快得對」，不只是快。

    轉換器重用最危險的是狀態累積：Markdown 實例會留住註腳、參考連結、toc
    與 htmlStash（本專案用來把 fenced code 取出再包成表格的那個）。少了
    reset()，第二份文件會帶著第一份的註腳、程式碼區塊會整段錯位。因此這裡
    比對的是「與全新轉換器逐字元相同」，而不是「看起來沒壞」。
    """
    import re

    from PyQt6.QtCore import QEventLoop, QSettings, Qt, QTimer
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])

    def pump(ms=250):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    from app import document, styles
    from app.viewer import MarkdownViewer

    # 測試文件用 join 組出來（NL 即換行），避免多行字面值在編輯過程被
    # 跳脫層弄斷；內容本身要能同時觸發註腳、參考連結與程式碼區塊三種
    # 會殘留在轉換器狀態裡的東西。
    NL = chr(10)
    doc_a = NL.join([
        "# 文件 A", "", "有註腳[^a1] 與另一個[^a2]。", "",
        "參考 [x][r1]。", "", "[r1]: https://example.com/one", "",
        "```python", "def alpha():", "    return 1", "```", "",
        "[^a1]: 註腳 A1", "[^a2]: 註腳 A2", "",
    ])
    doc_b = NL.join([
        "# 文件 B", "", "不同註腳[^b1]。", "", "[y][rb]", "",
        "[rb]: https://example.org/b", "",
        "```javascript", "const beta = () => 2;", "```", "",
        "[^b1]: 註腳 B1", "",
    ])

    def visible(markup: str) -> str:
        # pygments 會把 def / alpha 拆進不同 span，比對可見文字才有意義
        return re.sub(r"<[^>]+>", "", markup)

    for theme in ("dark", "light"):
        fresh_a = document._build_converter(theme).convert(doc_a)
        fresh_b = document._build_converter(theme).convert(doc_b)
        document._CONVERTERS.clear()
        seq = [document.markdown_to_html(d, theme)
               for d in (doc_a, doc_b, doc_a, doc_b, doc_a)]
        check(f"[{theme}] 重用轉換器：A 與全新結果逐字元相同",
              all(x == fresh_a for x in seq[0::2]))
        check(f"[{theme}] 重用轉換器：B 與全新結果逐字元相同",
              all(x == fresh_b for x in seq[1::2]))
        check(f"[{theme}] 第二份文件沒沾到前一份的註腳", "註腳 A1" not in seq[1])
        check(f"[{theme}] 第二份文件沒沾到前一份的參考連結",
              "example.com/one" not in seq[1])
        text_a, text_b = visible(seq[0]), visible(seq[1])
        check(f"[{theme}] 程式碼區塊沒有跨文件錯位",
              "def alpha():" in text_a and "const beta" in text_b
              and "const beta" not in text_a)

    document._CONVERTERS.clear()
    dark_html = document.markdown_to_html(doc_a, "dark")
    check("深淺色的高亮輸出不同（顏色寫死在 inline style）",
          dark_html != document.markdown_to_html(doc_a, "light"))
    check("換過主題後再轉回來仍與全新一致",
          document.markdown_to_html(doc_a, "dark") == dark_html)

    # --- HTML 快取 ---
    _settings_handle().clear()
    target = _write_big_doc(tempfile.mkdtemp(prefix="mdbig-"), "cache_big.md")
    viewer = MarkdownViewer(target)
    viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    viewer.resize(1000, 700)
    viewer.show()
    pump(600)

    tab = viewer._tab
    check("渲染後留下該主題的快取", viewer._theme in tab._html_cache)
    first_html = tab.build_html(viewer._theme)
    check("同一主題再取是同一個物件（命中而非重算）",
          tab.build_html(viewer._theme) is first_html)

    other_theme = "light" if viewer._theme == "dark" else "dark"
    # 換主題要不要重轉，取決於這份文件有沒有高亮輸出（theme_sensitive）：
    # 有 -> 各主題各留一份；沒有 -> 共用同一份、省整份重轉。兩側的確定性
    # 行為已由上面「無程式碼／含程式碼」兩個固定文件釘死，這裡驗的是
    # 「真實檔案走的路必須和判定一致」，不隨檔案內容變動而失效。
    check("換主題是否重轉，與 theme_sensitive 的判定一致",
          (tab.build_html(other_theme) is first_html)
          == (not document.theme_sensitive(first_html)),
          f"敏感={document.theme_sensitive(first_html)}，"
          f"共用={tab.build_html(other_theme) is first_html}")
    check("兩個主題各留一份，切回原主題直接命中",
          tab.build_html(viewer._theme) is first_html)

    # 內容變了（重新載入）必須自動失效：鍵是文字物件的識別
    tab.text = tab.text + NL + NL + "新增一段" + NL
    check("內容改變後快取自動失效",
          tab.build_html(viewer._theme) is not first_html)

    # 字級縮放不該重跑 Markdown 轉換
    conversions = {"n": 0}
    original_convert = document.markdown_to_html

    def counting_convert(text, theme):
        conversions["n"] += 1
        return original_convert(text, theme)

    document.markdown_to_html = counting_convert
    try:
        viewer._render()          # 暖機，確保目前內容已進快取
        conversions["n"] = 0
        viewer.zoom_in()
        pump(400)
        viewer.zoom_out()
        pump(400)
    finally:
        document.markdown_to_html = original_convert
    check("字級縮放不重跑 Markdown 轉換（快取命中）",
          conversions["n"] == 0, f"轉換了 {conversions['n']} 次")

    # 大檔素材有上百個頂層元素，會走分段渲染；縮放之後剩餘片段還在排隊，
    # resize 裡的 processEvents 會把它們補上、revision 跟著加。先補完，
    # 下面數的才是「縮放引起的重排」。（以前的素材幾乎全是清單，一個 <ul>
    # 算一個元素，根本沒觸發分段，所以沒踩到。）
    viewer.flush_pending_chunks()
    pump(300)

    # --- 內文寬度未變時跳過整份重排 -----------------------------------------
    # _apply_content_width 每個 resize 事件都會被呼叫，而 setFrameFormat 會讓
    # 整份文件重新排版。算出來的邊距沒變就該直接跳過。
    # 用文件的 revision 來數「真的動到文件幾次」：setFrameFormat 每呼叫一次
    # revision 就 +1，連設成同一個值也算——它數的正是實際發生的重排，而不是
    # 「算出來的邊距變了幾次」（後者拿掉守門也一樣，根本測不出差別）。
    def count_reflows(action):
        doc = viewer.browser.document()
        before = doc.revision()
        action()
        return doc.revision() - before

    viewer.set_content_width(720)
    viewer.resize(1100, 700)
    pump(400)
    check("前置：限寬後邊距已套上（不等於預設邊距）",
          viewer._tab.applied_side_margin != styles.DOCUMENT_MARGIN,
          str(viewer._tab.applied_side_margin))

    def resize_height_only():
        for step in range(12):
            viewer.resize(1100, 700 - step * 6)
            app.processEvents()

    check("限寬時只改高度不觸發重排",
          count_reflows(resize_height_only) == 0)

    viewer.resize(1100, 700)
    pump(300)

    def resize_width_only():
        for step in range(12):
            viewer.resize(1100 - step * 10, 700)
            app.processEvents()

    # 限寬時左右邊距是依可視寬度算的，改寬度就真的得重排——這條是對照組，
    # 確認守門不是「一律跳過」那種假優化
    check("限寬時改寬度仍會重排（守門沒有蓋掉必要的重算）",
          count_reflows(resize_width_only) > 0)

    # 不限寬時邊距恆等於預設值，連改寬度都不該重排
    viewer.set_content_width(0)
    viewer.resize(1100, 700)
    pump(400)
    check("不限寬時改寬度也不觸發重排",
          count_reflows(resize_width_only) == 0)

    # 文件重建（setHtml）會把邊距打回預設，快取必須跟著失效
    viewer.set_content_width(720)
    viewer.resize(1100, 700)
    pump(400)
    applied = viewer._tab.applied_side_margin
    viewer._mark_all_dirty()
    viewer._render()
    pump(300)
    check("重新渲染後邊距重新套上（快取沒有誤判為未變）",
          viewer._tab.applied_side_margin == applied,
          f"{viewer._tab.applied_side_margin} vs {applied}")
    frame_fmt = viewer.browser.document().rootFrame().frameFormat()
    check("重新渲染後 root frame 的左邊距確實是算出來的值",
          abs(frame_fmt.leftMargin() - applied) < 0.5,
          f"frame={frame_fmt.leftMargin()} applied={applied}")

    # --- 分段渲染（先見首屏）------------------------------------------------
    # 大文件一次 setHtml 會整份排完版才回來，那段時間介面完全凍結。改成先把
    # 首屏交出去、其餘分批補上。最要緊的性質是「補完後的內容和一次到底完全
    # 一樣」——分段是效能手段，不能改變任何看得到的結果。
    tmp = tempfile.mkdtemp()
    big_doc = os.path.join(tmp, "progressive.md")
    with open(big_doc, "w", encoding="utf-8") as handle:
        handle.write("# 分段渲染" + NL * 2 + (NL * 2).join(
            f"第 {i} 段內容，帶 **粗體** 與 `程式碼`。" for i in range(1300)))

    # 同一個檔案不會重複開（已開著時直接切過去、不重新渲染），
    # 因此每個需要「剛渲染完、還有待補片段」的子測試都要用不同的檔案
    big_doc2 = os.path.join(tmp, "progressive2.md")
    big_doc3 = os.path.join(tmp, "progressive3.md")
    big_doc4 = os.path.join(tmp, "progressive4.md")
    for extra in (big_doc2, big_doc3, big_doc4):
        with open(extra, "w", encoding="utf-8") as handle:
            handle.write("# 分段渲染" + NL * 2 + (NL * 2).join(
                f"第 {i} 段內容，帶 **粗體** 與 `程式碼`。" for i in range(1300)))

    small_doc = os.path.join(tmp, "not_progressive.md")
    with open(small_doc, "w", encoding="utf-8") as handle:
        handle.write((NL * 2).join(f"短文第 {i} 段。" for i in range(20)))

    viewer2 = MarkdownViewer()
    viewer2.resize(1000, 700)
    viewer2.show()
    pump(400)
    # 這裡故意不 pump：片段是靠事件迴圈補的，一 pump 就補完了，
    # 「首屏先出來」這件事只有在 open_path 回來的當下量得到
    viewer2.open_path(big_doc, push_history=False)
    check("大文件開啟後有待補的片段（分段生效）",
          len(viewer2._tab.pending_chunks) > 0,
          str(len(viewer2._tab.pending_chunks)))
    partial_len = len(viewer2.browser.toPlainText())

    # 一次到底的對照組：把門檻調高到不可能達到，等於關掉分段
    saved_min = config.PROGRESSIVE_MIN_ELEMENTS
    config.PROGRESSIVE_MIN_ELEMENTS = 10 ** 9
    try:
        viewer3 = MarkdownViewer(big_doc)
        viewer3.resize(1000, 700)
        viewer3.show()
        pump(400)
        check("對照組：門檻調高後不分段", not viewer3._tab.pending_chunks)
        oneshot_text = viewer3.browser.toPlainText()
        viewer3.close()
        pump(200)
    finally:
        config.PROGRESSIVE_MIN_ELEMENTS = saved_min

    viewer2.flush_pending_chunks()
    pump(200)
    check("補完後不再有待補片段", not viewer2._tab.pending_chunks)
    check("首屏確實只是一部分（補完後內容變多）",
          len(viewer2.browser.toPlainText()) > partial_len,
          f"首屏 {partial_len} -> 補完 {len(viewer2.browser.toPlainText())}")
    check("分段補完的內容與一次到底逐字元相同",
          viewer2.browser.toPlainText() == oneshot_text,
          f"分段 {len(viewer2.browser.toPlainText())} vs 一次 {len(oneshot_text)}")

    # 小文件不該被分段：本來就快，繞路只是多花力氣
    viewer2.open_path(small_doc, new_tab=True)
    pump(400)
    check("小文件不分段", not viewer2._tab.pending_chunks)
    viewer2.close_tab_at(viewer2._active)
    pump(300)

    # 切分頁時要先把離開中的分頁補完，否則它會永遠停在只有首屏的狀態，
    # 而計時器接下來讀的是新分頁的 pending_chunks，舊的再也沒人管。
    # 這裡刻意完全不 pump：片段是靠事件迴圈補的，一 pump 就補完了，
    # 「切走的當下有沒有補完」只有在不回事件迴圈的情況下量得到。
    other_doc2 = os.path.join(tmp, "other_for_switch.md")
    with open(other_doc2, "w", encoding="utf-8") as handle:
        handle.write("# 另一份" + NL * 2 + "只有這一行。")

    viewer2.open_path(big_doc2, new_tab=True)
    big_tab = viewer2._tab
    check("前置：新開的大文件分頁確實有多塊待補",
          len(big_tab.pending_chunks) > 1, str(len(big_tab.pending_chunks)))
    viewer2.open_path(other_doc2, new_tab=True)      # 直接切走，不回事件迴圈
    check("開新分頁切走時，原分頁已被補完（不會停在只有首屏）",
          not big_tab.pending_chunks, str(len(big_tab.pending_chunks)))
    check("切走後原分頁的內容是完整的",
          "第 1299 段" in big_tab.browser.toPlainText())
    pump(300)
    check("切分頁後新分頁的內容沒有被前一個分頁的片段污染",
          "第 1299 段" not in viewer2.browser.toPlainText()
          and "另一份" in viewer2.browser.toPlainText())
    big_index = next(i for i, t in enumerate(viewer2._tabs)
                     if t.path == os.path.abspath(big_doc))
    viewer2.activate_tab(big_index)
    pump(400)
    viewer2.flush_pending_chunks()
    check("切回原分頁時內容仍然完整",
          "第 1299 段" in viewer2.browser.toPlainText())

    # 用分頁列切換走的是 activate_tab，和上面 open_path 開新分頁那條不同，
    # 兩條都要補完（實測拿掉任一條，另一條的測試都不會紅）
    viewer2.open_path(big_doc4, new_tab=True)
    bar_tab = viewer2._tab
    check("前置：分頁列切換前有多塊待補",
          len(bar_tab.pending_chunks) > 1, str(len(bar_tab.pending_chunks)))
    viewer2.activate_tab(0)                          # 中間不回事件迴圈
    check("用分頁列切走時，原分頁也會被補完",
          not bar_tab.pending_chunks, str(len(bar_tab.pending_chunks)))
    check("分頁列切走後原分頁內容完整",
          "第 1299 段" in bar_tab.browser.toPlainText())
    pump(200)

    # 搜尋要掃整份文件：show_find 之前必須補完，否則比對數是錯的
    viewer2.open_path(big_doc3, new_tab=True)
    check("前置：搜尋前確實還有待補片段",
          len(viewer2._tab.pending_chunks) > 1)
    viewer2.show_find()                              # 中間不回事件迴圈
    check("show_find 會先把片段補完", not viewer2._tab.pending_chunks,
          str(len(viewer2._tab.pending_chunks)))
    viewer2.find_bar.input.setText("")
    app.processEvents()
    viewer2.find_bar.input.setText("段內容")
    pump(viewer2.find_bar.DEBOUNCE_MS + 300)
    check("分段渲染的文件搜尋得到全部相符項",
          len(viewer2.find_bar._matches) == 1300,
          str(len(viewer2.find_bar._matches)))
    viewer2.find_bar.deactivate()

    viewer2.close()
    pump(300)

    viewer.close()
    pump(300)

    # --- 無高亮輸出的文件，換主題不重轉 -------------------------------------
    # 主題唯一流進轉換的地方是程式碼高亮的配色；輸出裡連一個 codecell 都
    # 沒有的文件，兩個主題的 HTML 逐位元組相同，重轉純屬白工（3000 行文件
    # 實測約 200ms/次，1MB 文件 518ms）。這組釘住三件事：
    #   1. 無程式碼 -> 換主題直接命中快取（不重轉、兩鍵共用同一份物件）
    #   2. 含程式碼 -> 照舊各轉一次，且兩份 HTML 真的不同（顏色不同）
    #   3. 判定方向保守 -> theme_sensitive 只在輸出含 codecell 時為真
    from datetime import datetime as _dt

    from app.document_tab import DocumentTab as _DT

    _plain = NL.join(f"## 標 {i}" + NL + NL + f"內文 {i}" for i in range(60))
    _coded = _plain + NL + NL + "```python" + NL + "def f():" + NL + "    return 1" + NL + "```" + NL

    _convert_calls = []
    _orig_convert = document.markdown_to_html

    def _counting(text, theme):
        _convert_calls.append(theme)
        return _orig_convert(text, theme)

    def _theme_tab(text):
        tab = _DT.__new__(_DT)
        tab.error = None
        tab.text = text
        tab.meta = document.DocumentMeta(
            path="x.md", encoding="utf-8", size_bytes=len(text),
            modified=_dt(2026, 1, 1), char_count=len(text), line_count=60)
        tab._html_cache = {}
        return tab

    document.markdown_to_html = _counting
    try:
        plain_tab = _theme_tab(_plain)
        _convert_calls.clear()
        plain_light = plain_tab.build_html("light")
        plain_dark = plain_tab.build_html("dark")
        check("無程式碼文件換主題：不重轉（一次轉換、兩鍵共用同一份）",
              len(_convert_calls) == 1 and plain_dark is plain_light,
              f"轉了 {len(_convert_calls)} 次，共用={plain_dark is plain_light}")

        coded_tab = _theme_tab(_coded)
        _convert_calls.clear()
        coded_light = coded_tab.build_html("light")
        coded_dark = coded_tab.build_html("dark")
        check("含程式碼文件換主題：照舊各轉一次，且兩份 HTML 不同",
              len(_convert_calls) == 2 and coded_light != coded_dark,
              f"轉了 {len(_convert_calls)} 次，相同={coded_light == coded_dark}")
    finally:
        document.markdown_to_html = _orig_convert

    check("theme_sensitive 判定方向：有 codecell 才算敏感",
          document.theme_sensitive(coded_light)
          and not document.theme_sensitive(plain_light),
          f"含程式碼={document.theme_sensitive(coded_light)}，"
          f"無程式碼={document.theme_sensitive(plain_light)}")

    _settings_handle().clear()


# ===========================================================================
# 區塊：介面語言
# ===========================================================================
def section_language(args) -> None:
    """語言檔的完整性與一致性。

    這些檢查不需要開視窗，成本極低，但擋掉的是最惱人的一類錯誤：翻譯漏一條、
    佔位符打錯名字。前者會讓英文介面夾雜中文，後者會讓那一句永遠格式化失敗、
    默默顯示成未代入的樣板。兩者都不會當掉，只會靜靜地錯。
    """
    import json
    import re

    from app import config, language, resources

    codes = [code for code, _key in config.LANGUAGE_MODES if code != "system"]
    check("語言模式清單裡有具體語言", len(codes) >= 2, str(codes))

    catalogs = {}
    for code in codes:
        target = resources.resource_path(config.LANGUAGE_DIR, code + ".json")
        exists = os.path.isfile(target)
        check("語言檔存在：" + code, exists, target)
        if not exists:
            return
        with open(target, "r", encoding="utf-8") as handle:
            catalogs[code] = json.load(handle)

    base_code = config.DEFAULT_LANGUAGE
    base = catalogs[base_code]
    check("預設語言的字串表不是空的", len(base) > 100, str(len(base)))

    for code, catalog in catalogs.items():
        if code == base_code:
            continue
        # 扁平結構的回報：對齊與否一句話就驗得完
        check("鍵集合與預設語言完全相同：" + code,
              sorted(catalog) == sorted(base),
              "缺少 " + str(sorted(set(base) - set(catalog))[:5])
              + " / 多出 " + str(sorted(set(catalog) - set(base))[:5]))
        check("鍵順序與預設語言一致（方便並排比對）：" + code,
              list(catalog) == list(base))

    placeholder = re.compile("{(" + chr(92) + "w+)}")
    for code, catalog in catalogs.items():
        empty = [key for key, value in catalog.items() if not str(value).strip()]
        check("沒有空字串：" + code, not empty, str(empty[:5]))
        if code == base_code:
            continue
        mismatched = [
            key for key in base
            if key in catalog
            and set(placeholder.findall(base[key])) != set(placeholder.findall(catalog[key]))
        ]
        # 佔位符對不上時 t() 會靜默回傳未格式化的樣板（見 language.t 的說明），
        # 畫面上就是活生生的 "{count} lines"
        check("佔位符與預設語言一致：" + code, not mismatched, str(mismatched[:5]))

    # t() 的三段 fallback：命中 -> 退回預設語言 -> 回傳鍵本身
    language.set_current(base_code)
    check("t() 取得預設語言的字串",
          language.t("app.displayName") == base[("app.displayName")])
    check("t() 會代入具名參數",
          "5" in language.t("settings.font.value", size=5))
    check("t() 找不到鍵時回傳鍵本身",
          language.t("no.such.key.exists") == "no.such.key.exists")
    check("t() 對佔位符打錯不拋例外，回未格式化的樣板",
          "{" in language.t("settings.font.value", wrong_name=5))

    for code in codes:
        language.set_current(code)
        check("resolve 對具體語言原樣回傳：" + code,
              language.resolve(code) == code)
    check("resolve 對 system 會解析成具體語言",
          language.resolve("system") in codes)
    language.set_current(base_code)

    # --- 切換行為（需要開視窗）---------------------------------------------
    import tempfile

    from PyQt6.QtCore import QEventLoop, QSettings, Qt, QTimer
    from PyQt6.QtWidgets import QApplication, QWidget

    from app.viewer import MarkdownViewer
    from app.window_manager import WindowManager

    app = QApplication.instance() or QApplication([])

    def pump(ms=300):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    # CJK 判定：不用跳脫序列寫，避免在各層編輯中被吃掉
    han_lo, han_hi = chr(0x4E00), chr(0x9FFF)

    def has_cjk(text: str) -> bool:
        return any(han_lo <= ch <= han_hi for ch in text)

    other = next(code for code in codes if code != base_code)

    _settings_handle().clear()
    tmp = tempfile.mkdtemp()
    doc = os.path.join(tmp, "lang.md")
    with open(doc, "w", encoding="utf-8") as handle:
        handle.write("# 標題" + chr(10) * 2
                     + (chr(10) * 2).join(f"第 {i} 段。" for i in range(1200)))

    viewer = MarkdownViewer(doc)
    viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    viewer.resize(1000, 720)
    viewer.show()
    pump(600)

    viewer.set_language_mode(other)
    pump(400)
    check("切換後標題列按鈕的 tooltip 換成新語言",
          viewer.title_bar.open_button.toolTip() == language.t("titleBar.open"),
          viewer.title_bar.open_button.toolTip())

    # 一條斷言掃掉整個面板。走的是**實際的子元件**而不是登記表——
    # 掃登記表的話，漏登記的那個 widget 根本不在清單裡，反而永遠掃不到
    # （實測拿掉 _add_row 對 hint 的登記，掃登記表的版本照樣全綠）。
    # 掃子元件才問得出「畫面上還有沒有舊語言的字」這個真正的問題。
    panel = viewer.settings_panel
    self_named = language.t("settings.language.zhTW")   # 語言選擇器顯示各語言自稱
    leftover = [
        widget.text()
        for widget in panel.findChildren(QWidget)
        if hasattr(widget, "text") and isinstance(widget.text(), str)
        and has_cjk(widget.text()) and widget.text() != self_named
    ]
    check("設定面板沒有殘留舊語言的文字", not leftover, str(leftover[:4]))
    tips = [b.toolTip() for b in viewer.title_bar._buttons if has_cjk(b.toolTip())]
    check("標題列沒有殘留舊語言的 tooltip", not tips, str(tips[:4]))
    # 搜尋列走**實際的子元件**而不是 _buttons：漏加進 _buttons 的那顆按鈕不在
    # 清單裡，掃清單反而永遠掃不到（實測把兩顆選項鈕從 _buttons 拿掉，掃清單的
    # 版本照樣全綠）。這和上面設定面板那條是同一個理由。
    # 只掃 tooltip 不掃 text：狀態標籤的「無相符」本來就是中文，掃 text 會假紅。
    find_tips = [w.toolTip() for w in viewer.find_bar.findChildren(QWidget)
                 if has_cjk(w.toolTip())]
    check("搜尋列沒有殘留舊語言的 tooltip", not find_tips, str(find_tips[:4]))
    check("搜尋列的輸入提示也換了語言",
          viewer.find_bar.input.placeholderText() == language.t("find.placeholder"),
          viewer.find_bar.input.placeholderText())

    check("視窗標題以 applicationDisplayName 結尾（Qt 不會再自動補後綴）",
          viewer.windowTitle().endswith(language.t("app.displayName")),
          viewer.windowTitle())
    check("applicationDisplayName 與標題後綴同源",
          app.applicationDisplayName() == language.t("app.displayName"),
          app.applicationDisplayName())

    status = viewer.status_label.text()
    check("狀態列用新語言的分隔符",
          language.t("status.separator") in status, repr(status[:40]))
    check("行數與字數帶千分位",
          re.search(r"\d,\d{3}", status) is not None,
          repr(status[:80]))
    check("修改時間維持 ISO 格式（不隨語言變）",
          re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", status) is not None,
          repr(status[:80]))

    # 大檔警告要跟著換，小檔不該被清快取（快取鍵不含語言，只有大檔例外）
    small_tab = viewer._tab
    cached_before = dict(small_tab._html_cache)
    viewer.set_language_mode(base_code)
    pump(400)
    check("切回原語言後標題也跟著回來",
          viewer.windowTitle().endswith(language.t("app.displayName")),
          viewer.windowTitle())
    check("一般文件切語言不會清掉 HTML 快取（避免重付轉換成本）",
          set(small_tab._html_cache) == set(cached_before),
          f"{sorted(small_tab._html_cache)} vs {sorted(cached_before)}")

    viewer.close()
    pump(300)

    # 建構期就要是對的語言：驗 set_current 發生在 _build_ui 之前
    _settings_handle().clear()
    handle = _settings_handle()
    handle.setValue(config.KEY_LANGUAGE_MODE, other)
    handle.sync()
    fresh = MarkdownViewer(None)
    fresh.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    fresh.resize(800, 600)
    fresh.show()
    pump(500)
    language.set_current(other)
    check("建構當下就是設定裡的語言（不是建好才補套）",
          fresh.title_bar.open_button.toolTip() == language.t("titleBar.open"),
          fresh.title_bar.open_button.toolTip())
    check("歡迎頁也是新語言",
          language.t("app.displayName") in fresh.browser.toPlainText()
          and not has_cjk(fresh.browser.toPlainText()),
          fresh.browser.toPlainText()[:60])
    fresh.close()
    pump(300)

    # 廣播：一個視窗改語言，其他視窗跟著換
    _settings_handle().clear()
    manager = WindowManager()
    first = manager.create_window(doc)
    first.resize(900, 640)
    first.show()
    second = manager.create_window(None)
    second.resize(700, 520)
    second.show()
    pump(600)

    first.set_language_mode(other)
    pump(500)
    check("廣播：另一個視窗的模式跟著變",
          second._language_mode == other, second._language_mode)
    check("廣播：另一個視窗的文字跟著變",
          second.title_bar.open_button.toolTip() == language.t("titleBar.open"),
          second.title_bar.open_button.toolTip())

    # 關掉一個再切一次：驗「每次重新取 windows()、不快取視窗參照」
    second.close()
    pump(400)
    first.set_language_mode(base_code)
    pump(400)
    check("廣播對象消失後再切語言不會出事",
          first._language_mode == base_code, first._language_mode)

    for window in list(manager.windows()):
        window.close()
    pump(400)
    language.set_current(base_code)
    _settings_handle().clear()


# ===========================================================================
# 區塊：分頁操作
# ===========================================================================
def section_tabs(args) -> None:
    import tempfile

    from PyQt6.QtCore import (
        QEvent, QEventLoop, QPoint, QPointF, QRect, QSettings, Qt, QTimer,
    )
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtWidgets import QApplication

    NL = chr(10)

    app = QApplication.instance() or QApplication([])

    def pump(ms=250):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    from app.language import t
    from app.viewer import MarkdownViewer

    _settings_handle().clear()
    viewer = MarkdownViewer(SAMPLE)
    viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    viewer.resize(1100, 780)
    viewer.show()
    pump(500)

    # 分頁列永遠顯示（含單分頁）：隱藏的話單開一個 .md 就沒有分頁可抓，
    # 永遠拖不去別的視窗合併（實際使用回報）
    check("單一分頁時分頁列也顯示（要能拖去合併）", viewer.tab_bar.isVisible())
    viewer.open_path(README, new_tab=True)
    pump(400)
    check("多分頁時顯示分頁列", viewer.tab_bar.isVisible())

    before = len(viewer._tabs)
    viewer.open_path(README, new_tab=True)
    pump(300)
    check("同一個檔案不會重複開分頁", len(viewer._tabs) == before)
    check("重開已存在的檔案會切過去",
          viewer._tab.path == os.path.abspath(README))

    viewer.new_tab()
    pump(250)
    check("Ctrl+T 開空白分頁", len(viewer._tabs) == before + 1)
    check("空白分頁顯示歡迎頁", viewer._tab.path is None)
    check("歡迎頁列出分頁快速鍵", "Ctrl + T" in viewer.browser.toPlainText())

    viewer.next_tab()
    pump(150)
    viewer.previous_tab()
    pump(150)
    check("分頁循環切換不會越界", 0 <= viewer._active < len(viewer._tabs))

    viewer.close_tab()
    pump(250)
    check("關閉分頁", len(viewer._tabs) == before)

    while len(viewer._tabs) > 1:
        viewer.close_tab_at(len(viewer._tabs) - 1)
        pump(150)
    check("關到只剩一個分頁時分頁列仍顯示", viewer.tab_bar.isVisible())

    # --- 關閉鈕是疊在檔名上的覆蓋層 -----------------------------------------
    # 改版前關閉鈕排在版面裡：滑鼠移進未選取的分頁會讓它多出 24px，整列跟著
    # 位移，很難瞄準。現在改成絕對定位疊在右端，寬度只由檔名決定。
    from PyQt6.QtCore import QEvent, QPointF
    from PyQt6.QtGui import QEnterEvent

    from app import styles as _styles
    from app import tab_bar as _tab_bar

    long_name = "非常非常長的檔案名稱用來把整條分頁塞滿測試中間省略"
    long_path = os.path.join(tempfile.mkdtemp(), long_name + ".md")
    with open(long_path, "w", encoding="utf-8") as handle:
        handle.write("# 長檔名\n\n內容。\n")
    viewer.open_path(long_path, new_tab=True)
    pump(400)

    buttons = viewer.tab_bar._buttons
    long_tab = buttons[-1]          # 剛開的是作用中的，關閉鈕一直看得到
    idle_tab = buttons[0]

    check("關閉鈕與襯底都不在版面裡（在版面裡就會撐寬分頁）",
          viewer.tab_bar._buttons[0].layout().count() == 1,
          f"版面裡有 {viewer.tab_bar._buttons[0].layout().count()} 個項目")

    # 【這次改版的重點】滑鼠移進移出，寬度一格都不能變
    widths_before = [b.width() for b in buttons]
    centre = idle_tab.rect().center()
    global_centre = idle_tab.mapToGlobal(centre)
    app.sendEvent(idle_tab, QEnterEvent(
        QPointF(centre), QPointF(global_centre), QPointF(global_centre)))
    pump(250)
    widths_hover = [b.width() for b in buttons]
    check("滑鼠移進分頁不會改變任何分頁的寬度",
          widths_before == widths_hover,
          f"{widths_before} -> {widths_hover}")
    check("滑鼠移進未選取的分頁才顯示關閉鈕", idle_tab._close.isVisibleTo(idle_tab))
    app.sendEvent(idle_tab, QEvent(QEvent.Type.Leave))
    pump(250)
    check("滑鼠移出後寬度仍然一樣",
          [b.width() for b in buttons] == widths_before,
          f"{[b.width() for b in buttons]} vs {widths_before}")

    # 幾何：貼右緣、讓開框線
    close_rect = long_tab._close.geometry()
    back_rect = long_tab._backdrop.geometry()
    check("關閉鈕貼在分頁右緣（讓開 1px 的 border-right）",
          close_rect.right() + 1 == long_tab.width()
          - _tab_bar._TAB_BORDER_RIGHT - config.TAB_CLOSE_MARGIN,
          f"右緣 {close_rect.right() + 1} 分頁寬 {long_tab.width()}")
    check("襯底從關閉鈕再往左讓出漸層寬度，右緣到分頁邊界",
          back_rect.left() == close_rect.left() - config.TAB_CLOSE_FADE
          and back_rect.right() + 1 == long_tab.width() - _tab_bar._TAB_BORDER_RIGHT,
          f"襯底 {back_rect} 關閉鈕 {close_rect}")
    check("覆蓋層讓開頂端 2px 的 border-top（作用中分頁那條強調色不能被蓋掉）",
          back_rect.top() == _tab_bar._TAB_BORDER_TOP,
          f"襯底頂端 {back_rect.top()}")

    # 疊放順序：襯底要在檔名之上、關閉鈕之下
    order = [child.objectName() for child in long_tab.children()
             if child.objectName() in
             ("tabLabel", "tabLabelActive", "tabCloseBackdrop", "tabClose")]
    check("疊放順序是 檔名 → 襯底 → 關閉鈕（襯底寫成 lower() 就會被字蓋住）",
          order == ["tabLabelActive", "tabCloseBackdrop", "tabClose"], str(order))

    # 像素：襯底真的把檔名尾巴蓋掉，而且叉叉看得見
    def _tab_pixels(tab):
        image = tab.grab().toImage()
        ratio = image.width() / max(1, tab.width())
        return image, ratio

    def _ink_in(tab, rect, wanted):
        image, ratio = _tab_pixels(tab)
        return sum(
            1
            for y in range(int(rect.top() * ratio), int(rect.bottom() * ratio))
            for x in range(int(rect.left() * ratio), int(rect.right() * ratio))
            if image.pixelColor(x, y).name() in wanted
        )

    theme_now = viewer.tab_bar._theme
    name_colours = {_styles.palette(theme_now)["text"].lower(),
                    _styles.palette(theme_now)["text_muted"].lower()}
    solid = QRect(close_rect.left(), back_rect.top(),
                  back_rect.right() - close_rect.left() + 1, back_rect.height())
    check("前置：這個檔名長到會撞上關閉鈕（不然遮蓋測不到）",
          _ink_in(long_tab, QRect(0, back_rect.top(), back_rect.left(),
                                  back_rect.height()), name_colours) > 0,
          "襯底左邊沒有字，換一個更長的檔名")

    def _masking_worst(tab):
        """襯底的實色段裡，和實色底差最多的那個像素差多少（越小越好）。

        量之前要先把叉叉收起來：色票裡 icon_active 和 text 是同一個色碼
        （#1f2328），叉叉自己的像素會被算成「漏出來的檔名」。

        逐欄掃過整個高度，不能只取中線：中文字的筆畫上下分佈不均，只看一列
        會剛好落在字的空隙裡，遮蓋壞掉也量不出來。而且不能用「顏色完全相符」
        來判斷——襯底若只遮一半，字會和底色混成一個中間色，和 text 的色碼並
        不相等，數色碼的版本會綠得莫名其妙。
        """
        was_visible = tab._close.isVisibleTo(tab)
        tab._close.setVisible(False)
        pump(150)
        image, ratio = _tab_pixels(tab)
        tab._close.setVisible(was_visible)
        pump(150)
        back = tab._backdrop.geometry()
        close = tab._close.geometry()
        reference = image.pixelColor(
            int((back.right() - 2) * ratio),
            int((back.top() + back.height() // 2) * ratio),
        ).lightness()
        return max(
            abs(image.pixelColor(int(x * ratio), int(y * ratio)).lightness()
                - reference)
            for x in range(close.left() + 1, back.right() - 1)
            for y in range(back.top() + 1, back.bottom() - 1)
        )

    masked_image, masked_ratio = _tab_pixels(long_tab)
    worst_active = _masking_worst(long_tab)
    check("作用中的分頁：襯底把檔名尾巴蓋掉（整條都是實色，不是半透明）",
          worst_active <= 6, f"最大亮度差 {worst_active}（>6 代表字透出來了）")

    # 漸層存不存在只能從 QSS 判斷，不能量像素：淡出區底下沒有字的時候，
    # 「透明疊在分頁底色上」和「實色」本來就一模一樣（襯底的實色就是分頁底色），
    # 量出來永遠是「第 0 欄就實色」。改成檢查樣板算出來的 stop 位置。
    backdrop_qss = re.search(
        r"QFrame#tabCloseBackdrop\s*\{.*?stop:0\s.*?stop:([0-9.]+)",
        _styles.build_qss(theme_now), re.S)
    fade_stop = float(backdrop_qss.group(1)) if backdrop_qss else -1.0
    check("襯底左側留了一段漸層（stop 落在 0 與 1 之間，不是硬邊）",
          0.05 < fade_stop < 0.95, f"stop = {fade_stop}")

    image, ratio = _tab_pixels(long_tab)
    base = image.pixelColor(int((close_rect.left() + 1) * ratio),
                            int((close_rect.top() + 1) * ratio))
    glyph = sum(
        1
        for y in range(int(close_rect.top() * ratio), int(close_rect.bottom() * ratio))
        for x in range(int(close_rect.left() * ratio), int(close_rect.right() * ratio))
        if abs(image.pixelColor(x, y).lightness() - base.lightness()) > 25
    )
    check("叉叉真的畫在襯底上（不是被字蓋掉或畫在畫面外）", glyph > 10,
          f"只有 {glyph} 個和襯底不同色的像素")

    # 襯底的顏色是用 `#tabActive QFrame#tabCloseBackdrop` 這種後代選擇器挑的，
    # 切換作用中分頁時如果沒有一起重跑選擇器，顏色會停在另一個狀態。
    def _backdrop_colour(tab):
        image, ratio = _tab_pixels(tab)
        rect = tab._backdrop.geometry()
        return image.pixelColor(int((rect.right() - 2) * ratio),
                                int((rect.top() + rect.height() // 2) * ratio)).name()

    active_colour = _backdrop_colour(long_tab)
    viewer.activate_tab(0)
    pump(300)
    # 【不能讓「襯底被收起來」當成通過】切走之後關閉鈕本來就會收起來，
    # 拿 isVisible 當逃生口的話這條會恆真（實測拿掉重跑選擇器那行，照樣全綠）。
    # 強制把它顯示出來，兩個狀態都看得到，才比得出配色有沒有跟著換。
    long_tab._show_close(True)
    pump(200)
    idle_colour = _backdrop_colour(long_tab)
    check("切走之後襯底改用非作用中的底色（後代選擇器要跟著重跑）",
          idle_colour != active_colour,
          f"切換前後都是 {active_colour}")
    # 非作用中走的是另一條 QSS 規則（`QFrame#tabCloseBackdrop`，沒有
    # `#tabActive` 前綴），遮蓋要在這個狀態下也量一次——只量作用中的話，
    # 把非作用中那條規則改壞了測試照樣全綠。
    worst_idle = _masking_worst(long_tab)
    check("非作用中被指著時：襯底一樣把檔名尾巴蓋掉",
          worst_idle <= 6, f"最大亮度差 {worst_idle}")
    long_tab._show_close(False)
    viewer.activate_tab(len(viewer._tabs) - 1)
    pump(300)
    check("切回來又是作用中的底色",
          _backdrop_colour(long_tab) == active_colour,
          f"{_backdrop_colour(long_tab)} vs {active_colour}")

    while len(viewer._tabs) > 1:
        viewer.close_tab_at(len(viewer._tabs) - 1)
        pump(150)

    # 回歸：標題列的 X 曾被誤接到 close_tab——開著多個分頁時按視窗的關閉鈕，
    # 視窗不關、只少一個分頁。視窗控制鈕必須關整個視窗。
    viewer.open_path(README, new_tab=True)
    pump(300)
    tabs_before = len(viewer._tabs)
    viewer.title_bar.closeRequested.emit()
    pump(400)
    # WA_DeleteOnClose：視窗真的關了的話 C++ 物件會被銷毀，
    # 摸它會丟 RuntimeError——那正是我們要的結果。
    from PyQt6 import sip as _sip
    closed = _sip.isdeleted(viewer) or not viewer.isVisible()
    check("多分頁時按標題列的 X 會關閉整個視窗", closed,
          f"視窗仍在，分頁 {tabs_before} -> {len(viewer._tabs)}")
    if not closed:
        viewer.close()
    pump(300)

    # --- 「＋」只做一件事：開新分頁 ---------------------------------------
    # 這顆按鈕有過兩次行為錯誤。第一次是整顆接 open_dialog，和它自己的提示
    #「開新分頁 (Ctrl+T)」對不上；第二次是右側加了一條 14px 的展開箭頭，選單
    # 裡唯一的「開啟檔案…」和標題列資料夾鈕接的是同一個 open_dialog——同一個
    # 功能兩個入口，代價是「＋」最右緣那一條點下去不會開分頁。現在箭頭拿掉，
    # 整顆都是開新分頁；開檔的入口是標題列的資料夾鈕與 Ctrl+O。
    v3 = MarkdownViewer()
    v3.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    v3.resize(1000, 700)
    v3.show()
    pump(400)
    plus = v3.tab_bar.new_button
    check("「＋」是一般按鈕，沒有展開選單（箭頭那條窄帶不存在）",
          not hasattr(plus, "menu_widget"),
          type(plus).__name__)
    check("「＋」的寬度不再替箭頭留位置（30 而不是 30+14）",
          plus.width() == 30, str(plus.width()))
    check("分頁列不再有 openFileRequested 訊號（開檔入口只剩標題列與 Ctrl+O）",
          not hasattr(v3.tab_bar, "openFileRequested"))

    # 【檔案對話框一律換成替身】QFileDialog.getOpenFileName 是 modal，真的彈
    # 出來就沒有人會去關它，整個測試永遠卡住。這裡踩過一次：某個突變把「＋」
    # 接回 open_dialog，測試一點下去就掛死二十分鐘。
    # 換成替身之後，「有沒有開對話框」反而變成可以直接斷言的訊號——
    # 按「＋」誤開對話框（正是最早的行為）當場就會被抓到。
    from PyQt6.QtWidgets import QFileDialog as _QFileDialog
    from PyQt6.QtWidgets import QMenu as _QMenu

    dialog_calls: list = []
    _real_get_open = _QFileDialog.getOpenFileName
    _QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (dialog_calls.append(1), ("", ""))[1]
    )
    # QMenu.exec 同樣是等人操作的巢狀迴圈。正確的程式已經沒有選單可彈，但這個
    # 替身要留著：箭頭若被裝回去，少了它測試會卡死到逾時（實測 25 分鐘後才被
    # 砍掉）而不是變紅——沒有訊號比錯誤訊號更糟。有了替身，「有沒有彈出選單」
    # 就變成可以直接斷言的東西。
    menu_pops: list = []
    _real_menu_exec = _QMenu.exec
    _QMenu.exec = lambda self, *a, **k: menu_pops.append(1)
    new_hits: list = []
    v3.tab_bar.newTabRequested.connect(lambda: new_hits.append(1))

    def click_plus(x_in_button):
        point = QPoint(x_in_button, plus.height() // 2)
        target = plus.mapToGlobal(point)
        for kind, held in (
            (QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
            (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
        ):
            app.sendEvent(plus, QMouseEvent(
                kind, QPointF(point), QPointF(target),
                Qt.MouseButton.LeftButton, held, Qt.KeyboardModifier.NoModifier))
        pump(120)

    tabs_before_click = v3.tab_count()
    click_plus(10)
    check("點「＋」＝開新分頁（不是開檔對話框）",
          len(new_hits) == 1 and not dialog_calls
          and v3.tab_count() == tabs_before_click + 1,
          f"new={len(new_hits)} 對話框={len(dialog_calls)} "
          f"分頁 {tabs_before_click}->{v3.tab_count()}")
    # 最右緣就是以前箭頭佔走的那一條。以前點這裡只會展開選單，不會開分頁。
    click_plus(plus.width() - 2)
    check("點「＋」最右緣（以前的箭頭區）也是開新分頁，不會彈出選單",
          len(new_hits) == 2 and not menu_pops and not dialog_calls
          and v3.tab_count() == tabs_before_click + 2,
          f"new={len(new_hits)} 選單={len(menu_pops)} 對話框={len(dialog_calls)} "
          f"分頁 {tabs_before_click}->{v3.tab_count()}")
    # 開檔的功能沒有消失，只是入口收斂到標題列那一顆
    v3.title_bar.open_button.click()
    pump(120)
    check("標題列的資料夾鈕仍然開得了檔案對話框（開檔功能沒跟著箭頭消失）",
          len(dialog_calls) == 1, f"對話框={len(dialog_calls)}")
    _QFileDialog.getOpenFileName = _real_get_open
    _QMenu.exec = _real_menu_exec

    # --- 空白分頁可以直接貼上 Markdown 原始碼 -----------------------------
    while v3.tab_count() > 1:
        v3.close_tab_at(v3.tab_count() - 1)
        pump(100)
    v3.new_tab()
    pump(200)
    check("貼上前是歡迎頁，分頁名為「新分頁」",
          v3._tab.display_name == t("tab.newTab") and not v3._tab.pasted
          and v3._tab.meta is None)
    check("歡迎頁有提示可以直接貼上",
          "Ctrl+V" in v3.browser.document().toPlainText(),
          v3.browser.document().toPlainText()[:80])

    QApplication.clipboard().setText(
        "# 貼上的標題" + NL + NL + "這是 **粗體** 內文。" + NL)
    v3.paste_markdown()
    pump(300)
    pasted_text = v3.browser.document().toPlainText()
    check("貼上後真的渲染成 Markdown（星號被吃掉、內容出現）",
          "貼上的標題" in pasted_text and "粗體" in pasted_text
          and "**" not in pasted_text,
          pasted_text[:80])
    check("貼上的分頁改名、標記為貼上、沒有檔案路徑",
          v3._tab.display_name == t("tab.pasted") and v3._tab.pasted
          and v3._tab.path is None and v3._tab.meta is not None,
          f"名稱={v3._tab.display_name} pasted={v3._tab.pasted} "
          f"path={v3._tab.path}")

    QApplication.clipboard().setText("# 第二次貼上" + NL)
    v3.paste_markdown()
    pump(300)
    again = v3.browser.document().toPlainText()
    check("再貼一次會覆蓋原本的內容",
          "第二次貼上" in again and "貼上的標題" not in again, again[:60])

    # 正在讀檔案的分頁不能被貼上蓋掉
    v3.open_path(SAMPLE, new_tab=True)
    pump(300)
    QApplication.clipboard().setText("# 不該出現的內容" + NL)
    v3.paste_markdown()
    pump(200)
    check("已開檔案的分頁不會被 Ctrl+V 覆蓋",
          "不該出現的內容" not in v3.browser.document().toPlainText()
          and v3._tab.path is not None)

    # 搜尋框有焦點時 Ctrl+V 是它的貼上，不能被視窗的捷徑吃掉
    v3.show_find()
    pump(200)
    v3.find_bar.input.setFocus()
    pump(150)
    QApplication.clipboard().setText("搜尋關鍵字")
    v3.paste_markdown()
    pump(200)
    check("焦點在搜尋框時，Ctrl+V 貼進搜尋框而不是分頁",
          v3.find_bar.input.text() == "搜尋關鍵字",
          repr(v3.find_bar.input.text()))
    v3.find_bar.deactivate()
    pump(150)

    # 貼上的分頁沒有路徑，工作階段本來就只存有路徑的分頁
    v3.set_restore_tabs(True)
    v3._save_session()
    saved_paths = _settings_handle().value(
        config.KEY_OPEN_TABS, [], type=list)
    check("貼上的分頁不會被寫進工作階段（重開不還原）",
          all(p for p in saved_paths) and len(saved_paths) < v3.tab_count(),
          f"存了 {saved_paths}，分頁數 {v3.tab_count()}")
    v3.set_restore_tabs(False)

    # --- 貼上的分頁關閉時詢問存檔 -------------------------------------------
    # 以前貼上的分頁一關就沒了（沒有路徑、不進工作階段），使用者貼了一大段
    # 東西按到 Ctrl+W 就全部消失。現在關分頁與關視窗都會問「儲存／不儲存／
    # 取消」，選儲存就跳原生存檔對話框。
    #
    # 【三個模態對話框一律換替身】QMessageBox.question / warning 與
    # QFileDialog.getSaveFileName 都是等人按的巢狀迴圈，offscreen 下沒有人會去
    # 按，真的彈出來就是整份測試卡到逾時而不是變紅（這個專案踩過兩次）。
    # 替身在這裡就要裝好：v3 此刻還握著一個貼上分頁，底下的 v3.close() 會進
    # closeEvent 詢問。整段用 try/finally 包住，任何一條炸掉都要還原替身。
    from PyQt6.QtWidgets import QMessageBox as _QMessageBox
    _SB = _QMessageBox.StandardButton
    _SAVE_DISCARD_CANCEL = _SB.Save | _SB.Discard | _SB.Cancel
    _real_question = _QMessageBox.question
    _real_warning = _QMessageBox.warning
    _real_get_save = _QFileDialog.getSaveFileName
    ask_calls: list = []          # 每次詢問記 (訊息, 按鈕組合)
    warn_calls: list = []
    save_calls: list = []
    # answers 是「依序回覆」的佇列（關窗會連問好幾次），用完退回 answer
    reply: dict = {"answer": _SB.Discard, "answers": [], "path": ""}

    def _fake_question(parent, title, text, buttons=_SB.Ok, default=_SB.NoButton):
        ask_calls.append((text, buttons))
        if reply["answers"]:
            return reply["answers"].pop(0)
        return reply["answer"]

    def _fake_warning(parent, title, text, *a, **k):
        warn_calls.append(text)
        return _SB.Ok

    def _fake_get_save(parent=None, caption="", directory="", filter="", *a, **k):
        save_calls.append(directory)
        return (reply["path"], filter)

    _QMessageBox.question = staticmethod(_fake_question)
    _QMessageBox.warning = staticmethod(_fake_warning)
    _QFileDialog.getSaveFileName = staticmethod(_fake_get_save)
    paste_dir = tempfile.mkdtemp(prefix="mdpaste-")
    try:
        # 直接建構、不掛 WA_DeleteOnClose：關窗被取消之後要能查 isVisible 與
        # _closing，掛了的話選「不儲存」關掉後物件就是已銷毀的包裝
        vq = MarkdownViewer()
        vq.resize(900, 640)
        vq.show()
        pump(400)
        vq.open_path(SAMPLE)
        pump(300)
        # 兩個檔案分頁墊底：關分頁的那幾條要一直走 close_tab_at（多分頁）而不是
        # 掉進「最後一個分頁→關視窗」，某條紅了也不會把後面的全部拖下水
        vq.open_path(README, new_tab=True)
        pump(300)

        def paste_new(text):
            vq.new_tab()
            pump(120)
            QApplication.clipboard().setText(text)
            vq.paste_markdown()
            pump(200)
            return vq._tab

        def ensure_kept(tab, text):
            # 前一條若把分頁誤關了（那條已經紅），補一個回來讓這條測自己的事
            if any(t_ is tab for t_ in vq._tabs):
                vq.activate_tab(vq._tabs.index(tab))
                pump(100)
                return tab
            return paste_new(text)

        # 1. 不儲存：有問、分頁照關、沒開存檔對話框
        paste_new("# 貼上一" + NL)
        before_q = vq.tab_count()
        asked_before = len(ask_calls)
        reply["answer"] = _SB.Discard
        vq.close_tab()
        pump(200)
        check("關貼上分頁會先問（儲存／不儲存／取消，以前一關就沒了）；選不儲存就關",
              len(ask_calls) == asked_before + 1
              and ask_calls[-1][1] == _SAVE_DISCARD_CANCEL
              and vq.tab_count() == before_q - 1 and not save_calls,
              f"問了 {len(ask_calls) - asked_before} 次 按鈕={ask_calls[-1][1] if ask_calls else None} "
              f"分頁 {before_q}->{vq.tab_count()} 存檔對話框={len(save_calls)}")

        # 2. 取消：分頁留著、內容不變
        kept = paste_new("# 貼上二" + NL)
        before_q = vq.tab_count()
        reply["answer"] = _SB.Cancel
        vq.close_tab()
        pump(200)
        check("關貼上分頁選取消：分頁留著（以前沒得取消）",
              vq.tab_count() == before_q and any(t_ is kept for t_ in vq._tabs)
              and kept.pasted,
              f"分頁 {before_q}->{vq.tab_count()} pasted={kept.pasted}")

        # 4. 儲存但在存檔對話框按取消：等同取消，分頁留著
        kept = ensure_kept(kept, "# 貼上二" + NL)
        before_q = vq.tab_count()
        reply["answer"] = _SB.Save
        reply["path"] = ""
        saves_before = len(save_calls)
        vq.close_tab()
        pump(200)
        check("選儲存卻在存檔對話框按取消：等同取消關閉、分頁仍是貼上狀態",
              len(save_calls) == saves_before + 1 and vq.tab_count() == before_q
              and kept.pasted and kept.path is None,
              f"存檔對話框={len(save_calls) - saves_before} 分頁 {before_q}->{vq.tab_count()} "
              f"pasted={kept.pasted} path={kept.path}")

        # 10. 寫檔失敗（目錄不存在）：顯示錯誤、分頁留著、不崩潰
        kept = ensure_kept(kept, "# 貼上二" + NL)
        before_q = vq.tab_count()
        reply["answer"] = _SB.Save
        reply["path"] = os.path.join(paste_dir, "沒有這個目錄", "x.md")
        warns_before = len(warn_calls)
        vq.close_tab()
        pump(200)
        check("寫檔失敗（目錄不存在）：顯示錯誤訊息、分頁留著不關、仍是貼上狀態",
              len(warn_calls) == warns_before + 1 and vq.tab_count() == before_q
              and kept.pasted and kept.path is None,
              f"錯誤框={len(warn_calls) - warns_before} 分頁 {before_q}->{vq.tab_count()} "
              f"pasted={kept.pasted} path={kept.path}")

        # 3. 儲存成功：檔案寫出、內容一致（\r\n 正規化成 \n）、分頁關掉
        kept = ensure_kept(kept, "# 貼上二" + NL)
        before_q = vq.tab_count()
        saved_one = os.path.join(paste_dir, "one.md")
        reply["answer"] = _SB.Save
        reply["path"] = saved_one
        kept_text = kept.text
        vq.close_tab()
        pump(200)
        read_back = ""
        if os.path.isfile(saved_one):
            with open(saved_one, "r", encoding="utf-8") as handle:
                read_back = handle.read()
        check("選儲存並給路徑：檔案以 UTF-8 寫出、內容與貼上的一致、分頁關掉",
              read_back == kept_text.replace("\r\n", "\n")
              and vq.tab_count() == before_q - 1,
              f"讀回={read_back[:40]!r} 分頁 {before_q}->{vq.tab_count()}")

        # 5. 全是空白的貼上分頁：沒東西會遺失，不問
        vq.new_tab()
        pump(120)
        vq._tab.set_pasted("   " + NL + chr(9) + NL)
        before_q = vq.tab_count()
        asked_before = len(ask_calls)
        vq.close_tab()
        pump(200)
        check("內容只有空白的貼上分頁：不問直接關（空的新分頁也一樣）",
              len(ask_calls) == asked_before and vq.tab_count() == before_q - 1,
              f"問了 {len(ask_calls) - asked_before} 次 分頁 {before_q}->{vq.tab_count()}")

        # 9. 拖到別的視窗（take_tab / adopt_tab）不是關閉，不問
        moved = paste_new("# 搬去別的視窗" + NL)
        asked_before = len(ask_calls)
        taken = vq.take_tab(vq._tabs.index(moved))
        pump(150)
        vq.adopt_tab(taken)
        pump(200)
        check("把貼上分頁拖到別的視窗（take_tab/adopt_tab）不是關閉，不會問存檔",
              len(ask_calls) == asked_before and taken is moved and moved.pasted
              and any(t_ is moved for t_ in vq._tabs),
              f"問了 {len(ask_calls) - asked_before} 次 taken={taken is moved}")
        reply["answer"] = _SB.Discard
        vq.close_tab_at(vq._tabs.index(moved))
        pump(200)

        # 6. 關視窗：有貼上分頁、選取消 → 視窗留著、_closing 不能被設成 True
        first = paste_new("# 關窗一" + NL)
        before_q = vq.tab_count()
        reply["answer"] = _SB.Cancel
        asked_before = len(ask_calls)
        vq.close()
        pump(300)
        check("關視窗時有貼上分頁、選取消：視窗留著且 _closing 仍為 False（外部開檔不會被路由走）",
              vq.isVisible() and not vq._closing and len(ask_calls) == asked_before + 1
              and first.pasted and vq.tab_count() == before_q,
              f"visible={vq.isVisible()} _closing={vq._closing} "
              f"問了 {len(ask_calls) - asked_before} 次 分頁={vq.tab_count()}")

        # 7. 關視窗、兩個貼上分頁：第一個儲存、第二個取消 → 視窗留著、
        #    第一個已變成一般檔案分頁（路徑、meta、監看都到位），第二個仍是貼上
        second = paste_new("# 關窗二" + NL)
        saved_two = os.path.join(paste_dir, "two.md")
        reply["answers"] = [_SB.Save, _SB.Cancel]
        reply["path"] = saved_two
        asked_before = len(ask_calls)
        vq.close()
        pump(300)
        watched = list(vq._watcher.files())
        check("關視窗逐一詢問每個貼上分頁（不是只問第一個）；中途取消就整個中止、視窗留著",
              vq.isVisible() and not vq._closing
              and len(ask_calls) == asked_before + 2 and second.pasted,
              f"visible={vq.isVisible()} 問了 {len(ask_calls) - asked_before} 次 "
              f"second.pasted={second.pasted}")
        check("存檔成功的分頁變成一般檔案分頁：path 設好、pasted=False、meta 是磁碟上的檔案",
              first.path == os.path.abspath(saved_two) and not first.pasted
              and first.meta is not None and first.meta.path == first.path
              and first.file_stamp is not None,
              f"path={first.path} pasted={first.pasted} "
              f"meta.path={getattr(first.meta, 'path', None)} stamp={first.file_stamp}")
        check("存檔成功的分頁加入檔案監看（外部改了會重載，和開檔的分頁一樣）",
              os.path.abspath(saved_two) in [os.path.abspath(p) for p in watched],
              f"監看={watched}")
        check("存檔後這個分頁再關就不會再問（已經是檔案分頁）",
              not (first.pasted and first.text.strip()),
              f"pasted={first.pasted}")

        # 8. 關視窗、最後一個貼上分頁選儲存 → 視窗關閉、路徑進工作階段
        vq.set_restore_tabs(True)
        saved_three = os.path.join(paste_dir, "three.md")
        reply["answers"] = [_SB.Save]
        reply["path"] = saved_three
        vq.close()
        pump(300)
        session_paths = [os.path.abspath(p) for p in
                         _settings_handle().value(config.KEY_OPEN_TABS, [], type=list)]
        check("關視窗時把貼上分頁存成檔案：視窗關閉、新檔案的路徑進工作階段（下次會還原）",
              not vq.isVisible() and os.path.isfile(saved_three)
              and os.path.abspath(saved_three) in session_paths
              and os.path.abspath(saved_two) in session_paths,
              f"visible={vq.isVisible()} 工作階段={session_paths}")
        # 還原設定，別讓後面建的視窗把這幾個檔案還原回來
        _qs = _settings_handle()
        _qs.setValue(config.KEY_RESTORE_TABS, False)
        _qs.remove(config.KEY_OPEN_TABS)
        _qs.remove(config.KEY_ACTIVE_TAB)
        _qs.sync()
        vq.deleteLater()
        pump(200)

        # v3 還握著一個貼上分頁：選「不儲存」關掉
        reply["answer"] = _SB.Discard
        reply["answers"] = []
        v3.close()
        pump(300)
        check("v3 帶著貼上分頁關閉、選不儲存：視窗真的關了",
              _sip.isdeleted(v3) or not v3.isVisible())
    finally:
        _QMessageBox.question = _real_question
        _QMessageBox.warning = _real_warning
        _QFileDialog.getSaveFileName = _real_get_save
    pump(200)

    # --- 一次開多個檔案（多選、拖放、命令列共用的原語）-----------------------
    # 檔案總管多選是「每個檔案叫一次開啟指令」（實測 MultiSelectModel 與 %*
    # 都改不了），所以十個檔案原本要付十次「讀檔＋轉 Markdown＋排版」。
    # open_paths 只讓第一個真的載入，其餘建成延後分頁，切過去才讀。
    batch_dir = tempfile.mkdtemp(prefix="mdmulti-")
    batch = []
    for index in range(5):
        target = os.path.join(batch_dir, f"batch{index}.md")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(f"# 批次 {index}{NL}{NL}內容 {index}{NL}")
        batch.append(target)

    v4 = MarkdownViewer(batch[0])
    v4.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    v4.resize(900, 640)
    v4.show()
    pump(400)
    opened = v4.open_paths(batch[1:])
    pump(400)
    check("一次開多個：分頁數等於檔案數", v4.tab_count() == 5,
          f"{v4.tab_count()} 個分頁，回報開了 {opened} 個")
    check("一次開多個：整批只有第一個載入，其餘是延後分頁",
          [tab.loaded for tab in v4._tabs[1:]] == [True, False, False, False],
          str([tab.loaded for tab in v4._tabs]))
    check("一次開多個：延後分頁的標題直接用檔名（不是「新分頁」）",
          [t.display_name for t in v4._tabs] ==
          [os.path.basename(p) for p in batch],
          str([t.display_name for t in v4._tabs]))
    check("一次開多個：作用中的是整批的第一個（後面的不會把它搶走）",
          v4._active == 1 and v4._tabs[1].path == os.path.abspath(batch[1]),
          f"active={v4._active}")
    # 切過去才載入，而且內容正確
    v4.activate_tab(3)
    pump(400)
    check("切到延後分頁時才讀檔，內容正確",
          v4._tabs[3].loaded and "內容 3" in v4.browser.toPlainText(),
          v4.browser.toPlainText()[:40])

    # 重複的路徑不會開出第二個分頁
    before = v4.tab_count()
    again = v4.open_paths([batch[1], batch[1], batch[2]])
    pump(300)
    check("一次開多個：已經開著的檔案不重複開",
          v4.tab_count() == before and again == 0,
          f"{before} -> {v4.tab_count()}，回報 {again}")
    check("一次開多個：整批第一個若已開著就切過去",
          v4._tabs[v4._active].path == os.path.abspath(batch[1]),
          str(v4._tabs[v4._active].path))

    # 壞檔案不會中斷整批：其餘照樣開出來，切過去才顯示錯誤頁
    missing = os.path.join(batch_dir, "不存在.md")
    v4.open_paths([missing], activate_first=False)
    pump(300)
    check("一次開多個：讀不到的檔案照樣建分頁，不中斷整批",
          v4.tab_count() == before + 1)
    v4.activate_tab(v4.tab_count() - 1)
    pump(400)
    check("切到讀不到的延後分頁會顯示錯誤頁，不崩潰",
          v4._tabs[v4._active].error is not None)

    # 拖放多個檔案：以前只開第一個，其餘無聲無息地消失
    import shutil

    from PyQt6.QtCore import QMimeData, QUrl
    from PyQt6.QtGui import QDropEvent

    drop_dir = tempfile.mkdtemp(prefix="mddrop-")
    drops = []
    for index in range(3):
        target = os.path.join(drop_dir, f"drop{index}.md")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(f"# 拖放 {index}{NL}")
        drops.append(target)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(p) for p in drops] +
                 [QUrl.fromLocalFile(os.path.join(drop_dir, "忽略.png"))])
    before = v4.tab_count()
    event = QDropEvent(QPointF(10.0, 10.0), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    v4.dropEvent(event)
    pump(500)
    check("拖放多個檔案會全部開出來（不支援的副檔名略過）",
          v4.tab_count() == before + 3,
          f"{before} -> {v4.tab_count()}")
    check("拖放多個檔案：只有第一個載入，其餘延後",
          [t.loaded for t in v4._tabs[-3:]] == [True, False, False],
          str([t.loaded for t in v4._tabs[-3:]]))
    v4.close()
    pump(300)

    # --- 關窗與計時器回呼的競態 ----------------------------------------------
    # 這些回呼是 QTimer.singleShot 排到下一回合的，視窗在那之前被關掉時，
    # _tabs 已清空、browser 可能已銷毀；例外漏出計時器回呼就是行程中止。
    from PyQt6 import sip as _sip
    from app.document_tab import DocumentTab as _DT2

    vt = MarkdownViewer(batch[0])
    vt.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    vt.resize(700, 500)
    vt.show()
    pump(400)
    ghost_tab = _DT2(batch[1])
    _sip.delete(ghost_tab.browser)      # 模擬分頁已被搬走／它的閱讀區已銷毀
    safe = True
    try:
        vt._restore_adopted_scroll(ghost_tab, 0.5)
    except Exception as exc:      # noqa: BLE001
        safe = False
        detail = repr(exc)
    check("收養後的捲動還原：分頁不在這個視窗就不碰它的閱讀區（已銷毀也不崩）",
          safe, "" if safe else detail)
    vt._batch_sync_timer.start(60)
    vt.close()                          # 不 pump：停在關閉中的狀態
    check("關窗時連發尾工的計時器也停了（和另外三個計時器一致）",
          not vt._batch_sync_timer.isActive())
    safe = True
    try:
        vt._apply_scroll_ratio(0.5)
    except Exception as exc:      # noqa: BLE001
        safe = False
        detail = repr(exc)
    check("關窗後排到下一回合的捲動還原不會碰空的分頁清單", safe, "" if safe else detail)
    pump(400)

    # --- 多選連發：一批轉交只切一次分頁、只搶一次前景 ------------------------
    # 檔案總管多選 = N 條轉交訊息在約 150 ms 內陸續進來。route_external_open
    # 認這個連發，同一批只有第一條走完整路徑。時鐘是可注入的，不然這裡會變成
    # 又慢又飄的計時測試。
    from app.window_manager import WindowManager as _WM

    manager_b = _WM()
    fake_now = {"t": 1000.0}
    manager_b._clock = lambda: fake_now["t"]
    host_b = manager_b.create_window(batch[0])
    host_b.resize(900, 640)
    pump(400)
    foreground_calls = []
    host_b.take_foreground = lambda: foreground_calls.append(1)

    manager_b.route_external_open(batch[1])
    pump(300)
    check("連發第一條：走完整路徑（切過去、載入、搶前景）",
          host_b.tab_count() == 2 and host_b._tabs[host_b._active].loaded
          and host_b._tabs[host_b._active].path == os.path.abspath(batch[1])
          and len(foreground_calls) == 1,
          f"分頁={host_b.tab_count()} 前景={len(foreground_calls)}")

    fake_now["t"] += 0.05
    manager_b.route_external_open(batch[2])
    fake_now["t"] += 0.05
    manager_b.route_external_open(batch[3])
    pump(400)
    check("同一批的後續：分頁開出來但不切過去",
          host_b.tab_count() == 4
          and host_b._tabs[host_b._active].path == os.path.abspath(batch[1]),
          f"分頁={host_b.tab_count()} active={host_b._tabs[host_b._active].path}")
    check("同一批的後續：只建延後分頁，不多渲染",
          [t.loaded for t in host_b._tabs] == [True, True, False, False],
          str([t.loaded for t in host_b._tabs]))
    check("同一批的後續：不再重複搶前景（十個檔案不會閃十次）",
          len(foreground_calls) == 1, str(len(foreground_calls)))

    # 連發時的尾工要合併：每條都重建分頁列的話，舊按鈕 setParent(None) 會在被
    # 收掉之前短暫變成頂層視窗，畫面上閃出一堆無標題小視窗（實測十個檔案九個）
    syncs = []
    real_sync = host_b._sync_tab_bar
    host_b._sync_tab_bar = lambda: (syncs.append(1), real_sync())[1]
    fake_now["t"] += 0.05
    manager_b.route_external_open(batch[4])
    check("連發的尾工延後合併：當下不重建分頁列", syncs == [], str(len(syncs)))
    pump(host_b.BATCH_SYNC_MS + 250)
    check("連發靜下來之後補做一次尾工", len(syncs) == 1, str(len(syncs)))
    host_b._sync_tab_bar = real_sync

    # 視窗不在前面時，連發的後續仍要把它叫出來——不然使用者按了開啟卻什麼都
    # 沒發生（檔案安靜地開在看不到的視窗裡），那比「沒切過去」糟得多
    fake_now["t"] += 0.05
    host_b.isActiveWindow = lambda: False
    manager_b.route_external_open(batch[0])
    pump(200)
    check("連發中視窗若不在前面，仍會把它叫到前景",
          len(foreground_calls) == 2, str(len(foreground_calls)))
    del host_b.isActiveWindow

    # 【blocker 回歸】連發的計時要在「做完事之後」蓋章。渲染是同步的，一份大
    # 文件可能就吃掉整個窗口；在開始前蓋章的話，第一個檔案越大越容易被判成
    # 不同批——正好在最需要批次的時候失效。
    fake_now["t"] += manager_b.BURST_SECONDS + 0.1     # 先讓上一批過期
    slow = host_b.handle_external_open

    def slow_open(path):
        fake_now["t"] += 1.0      # 假裝第一份文件渲染了一秒
        slow(path)

    host_b.handle_external_open = slow_open
    manager_b.route_external_open(batch[1])
    pump(300)
    host_b.handle_external_open = slow
    active_before = host_b._tabs[host_b._active].path
    fake_now["t"] += 0.05
    manager_b.route_external_open(batch[2])
    pump(300)
    check("第一個檔案渲染很久也不會把整批拆散（計時在做完之後才起算）",
          host_b._tabs[host_b._active].path == active_before,
          f"active={host_b._tabs[host_b._active].path}")

    # 冷啟動多選：第一個檔案是命令列開的，沒經過 route_external_open
    fake_now["t"] += manager_b.BURST_SECONDS + 0.1
    manager_b.note_batch_started(host_b)
    active_before = host_b._tabs[host_b._active].path
    fake_now["t"] += 0.05
    manager_b.route_external_open(batch[3])
    pump(300)
    check("冷啟動多選：命令列開的第一個檔案也會起一批（第二個不搶走畫面）",
          host_b._tabs[host_b._active].path == active_before,
          f"active={host_b._tabs[host_b._active].path}")

    # 空訊息（無參數啟動）只是「把視窗叫到前面」，不該起一批也不該延長
    fake_now["t"] += manager_b.BURST_SECONDS + 0.1
    manager_b.route_external_open("")
    fake_now["t"] += 0.05
    manager_b.route_external_open(batch[4])
    pump(300)
    check("空訊息不會起一批（之後的檔案照樣切過去）",
          host_b._tabs[host_b._active].path == os.path.abspath(batch[4]),
          f"active={host_b._tabs[host_b._active].path}")

    # 大小寫不同是同一個檔案，不該開出第二個分頁
    before = host_b.tab_count()
    host_b.open_paths([os.path.abspath(batch[4]).upper()])
    pump(300)
    check("大小寫不同的同一個檔案不會重複開",
          host_b.tab_count() == before, f"{before} -> {host_b.tab_count()}")

    # 超過連發窗口＝使用者刻意再開一個檔案，要切過去
    fake_now["t"] += manager_b.BURST_SECONDS + 0.1
    fg_before = len(foreground_calls)
    manager_b.route_external_open(batch[0])
    pump(400)
    check("超過連發窗口就是新的一批：切過去並搶前景",
          host_b._tabs[host_b._active].path == os.path.abspath(batch[0])
          and len(foreground_calls) == fg_before + 1,
          f"active={host_b._tabs[host_b._active].path} "
          f"前景={fg_before}->{len(foreground_calls)}")

    # 連發中的空訊息（無參數啟動）只是「把視窗叫到前面」，不能被整批吞掉
    fake_now["t"] += 0.05
    tabs_before = host_b.tab_count()
    fg_before = len(foreground_calls)
    host_b.isActiveWindow = lambda: False
    manager_b.route_external_open("")
    pump(200)
    del host_b.isActiveWindow
    check("連發中的空訊息仍會把視窗叫到前面，且不開分頁",
          host_b.tab_count() == tabs_before
          and len(foreground_calls) == fg_before + 1,
          f"分頁={tabs_before}->{host_b.tab_count()} "
          f"前景={fg_before}->{len(foreground_calls)}")

    # 空訊息不屬於任何一批，也不該把連發窗口往後延——否則使用者在多選之後
    # 刻意開的下一個檔案會被前面那條無關的訊息拖進同一批而不切過去
    fake_now["t"] += manager_b.BURST_SECONDS + 0.1     # 先讓上一批過期
    manager_b.route_external_open(batch[1])           # 起一批（真的路徑）
    pump(300)
    fake_now["t"] += manager_b.BURST_SECONDS - 0.05   # 還在窗口內
    manager_b.route_external_open("")                 # 空訊息：不該延長
    fake_now["t"] += 0.1                              # 累計已超過窗口
    manager_b.route_external_open(batch[2])
    pump(300)
    check("連發中的空訊息不會把窗口往後延",
          host_b._tabs[host_b._active].path == os.path.abspath(batch[2]),
          f"active={host_b._tabs[host_b._active].path}")

    # 連發途中目標視窗被關掉：檔案不能掉進正在銷毀的視窗裡。
    # 【不要 pump】closeEvent 到 destroyed 之間才是危險窗口：視窗還在管理器的
    # 清單裡，分頁卻已經清空。pump 過了 deleteLater 就跑完，剛好繞過這一段。
    fake_now["t"] += 0.05
    late = os.path.join(batch_dir, "late.md")
    with open(late, "w", encoding="utf-8") as handle:
        handle.write("# 關閉中的視窗不能吃掉這個檔案" + NL)
    keep = manager_b.create_window(batch[2])
    keep.resize(700, 500)
    pump(300)
    # 先讓上一批過期，這一條才會起新的一批、目標才會是 keep
    fake_now["t"] += manager_b.BURST_SECONDS + 0.1
    manager_b.route_external_open(batch[3])     # 讓 keep 成為連發目標
    pump(300)
    check("連發前置：連發目標確實是剛開的那個視窗",
          manager_b._burst_target is keep)
    fake_now["t"] += 0.05
    keep.close()                                # 不 pump，停在關閉中的狀態
    # 讓「最後作用中」也指著這個關閉中的視窗：不這樣的話路由本來就會挑到別人，
    # 這條檢查會變成不管有沒有跳過關閉中的視窗都綠
    manager_b._last_active = keep
    crashed = ""
    try:
        manager_b.route_external_open(late)
    except Exception as exc:      # noqa: BLE001
        crashed = repr(exc)

    # 【不要 pump 就判定】等 deleteLater 跑完，關閉中的視窗會從清單消失，
    # 「檔案掉進去了」和「檔案沒開成」就分不出來了
    def _holds(window, target):
        key = os.path.normcase(os.path.abspath(target))
        return any(tab.path and os.path.normcase(tab.path) == key
                   for tab in window._tabs)

    went_to_closing = _holds(keep, late)
    landed = any(w is not keep and _holds(w, late)
                 for w in manager_b.windows())
    check("連發途中視窗被關掉：不崩潰", not crashed, crashed)
    check("連發途中視窗被關掉：檔案不會掉進正在關閉的視窗", not went_to_closing)
    check("連發途中視窗被關掉：檔案落在活著的視窗裡，不會消失", landed,
          f"視窗數={len(manager_b.windows())}")
    pump(500)
    for window in list(manager_b.windows()):
        window.close()
    pump(400)
    for folder in (batch_dir, drop_dir):
        shutil.rmtree(folder, ignore_errors=True)
    _settings_handle().clear()


# ===========================================================================
# 區塊：分頁狀態還原
# ===========================================================================
def section_session(args) -> None:
    from PyQt6.QtCore import QEventLoop, QSettings, Qt, QTimer
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])

    def pump(ms=300):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    from app.viewer import MarkdownViewer

    def settings():
        return _settings_handle()

    settings().clear()
    tmp = tempfile.mkdtemp()
    files = []
    for i in range(3):
        path = os.path.join(tmp, f"doc{i}.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(f"# 文件 {i}\n\n內容 {i}\n")
        files.append(os.path.abspath(path))

    def new_viewer(target=None):
        viewer = MarkdownViewer(target)
        viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        viewer.show()
        pump(400)
        return viewer

    viewer = new_viewer(files[0])
    for path in files[1:]:
        viewer.open_path(path, new_tab=True)
        pump(250)
    viewer.close()
    pump(350)
    check("預設不記錄分頁", not settings().value(config.KEY_OPEN_TABS))

    viewer = new_viewer(files[0])
    viewer.set_restore_tabs(True)
    pump(200)
    for path in files[1:]:
        viewer.open_path(path, new_tab=True)
        pump(250)
    viewer.activate_tab(1)
    pump(250)
    viewer.close()
    pump(400)
    saved = settings().value(config.KEY_OPEN_TABS)
    check("開啟設定後關閉時會記錄分頁",
          isinstance(saved, list) and len(saved) == 3, str(saved))
    check("記錄作用中的分頁索引",
          int(settings().value(config.KEY_ACTIVE_TAB)) == 1)

    viewer = new_viewer(None)
    check("還原分頁數量正確", len(viewer._tabs) == 3, str(len(viewer._tabs)))
    check("還原到原本作用中的分頁", viewer._active == 1, str(viewer._active))
    check("作用中分頁有載入內容", "文件 1" in viewer.browser.toPlainText())
    check("背景分頁延後載入", not viewer._tabs[2].loaded)
    viewer.activate_tab(2)
    pump(300)
    check("切過去才載入背景分頁",
          viewer._tabs[2].loaded and "文件 2" in viewer.browser.toPlainText())
    viewer.close()
    pump(300)

    # 回歸：作用索引為 0 時 activate_tab 會被「已經在這一頁」擋掉，
    # 導致第一個分頁永遠沒載入，畫面一片空白。
    settings().setValue(config.KEY_RESTORE_TABS, True)
    settings().setValue(config.KEY_OPEN_TABS, files[:2])
    settings().setValue(config.KEY_ACTIVE_TAB, 0)
    settings().sync()
    viewer = new_viewer(None)
    check("還原且作用索引為 0 時，該分頁有被載入", viewer._tabs[0].loaded)
    check("還原且作用索引為 0 時，畫面有內容",
          "文件 0" in viewer.browser.toPlainText())
    check("還原且作用索引為 0 時，堆疊切到該分頁",
          viewer.stack.currentWidget() is viewer._tabs[0].browser)
    viewer.close()
    pump(300)

    viewer = new_viewer(files[2])
    paths = [tab.path for tab in viewer._tabs]
    check("命令列檔案已在還原清單時不重複開",
          len(paths) == len(set(paths)), str(paths))
    check("切到命令列指定的分頁", viewer._tab.path == files[2])
    viewer.close()
    pump(300)

    viewer = new_viewer(files[0])
    viewer.set_restore_tabs(False)
    pump(200)
    viewer.close()
    pump(350)
    check("關掉設定後清除分頁紀錄", not settings().value(config.KEY_OPEN_TABS))
    settings().clear()

    # --- 回歸：先開的視窗關閉時，不可以把後來改過的設定蓋回舊值 -------------
    # closeEvent 原本會把「自己記憶體裡的」每一項設定回寫一次。每個 setter
    # 在改動當下就已經寫過了，那次回寫純屬多餘——而且有害：A 視窗握著的是它
    # 開啟當下的值，B 視窗之後改的設定會在 A 關閉時被舊值蓋回去。
    # 實際症狀是「在 B 視窗調大字級，關掉 A 視窗，下次啟動又變回原樣」。
    settings().clear()
    window_a = new_viewer(files[0])
    window_b = new_viewer(files[1])
    default_width = window_a._content_width
    other_width = next(
        w for w, _key in config.CONTENT_WIDTH_OPTIONS if w != default_width
    )
    window_b.set_content_width(other_width)
    pump(200)
    check("前置：B 視窗改過的設定已經落地",
          settings().value(config.KEY_CONTENT_WIDTH, type=int) == other_width,
          str(settings().value(config.KEY_CONTENT_WIDTH)))
    window_a.close()          # A 還握著舊值
    pump(350)
    check("關閉先開的視窗不會把別的視窗改過的設定蓋回去",
          settings().value(config.KEY_CONTENT_WIDTH, type=int) == other_width,
          str(settings().value(config.KEY_CONTENT_WIDTH)))
    window_b.close()
    pump(350)
    settings().clear()


# ===========================================================================
# 區塊：視窗與邊緣縮放（含兩個會讓行程中止的回歸）
# ===========================================================================
def section_window(args) -> None:
    # --- 回歸：上次最大化就再也打不開 ---------------------------------------
    # showMaximized() 會在 __init__ 中段就把視窗顯示出來，那時第一個分頁還沒
    # 建立，resizeEvent 便去存取 self._tabs[0] -> IndexError -> 行程中止。
    # 而 closeEvent 會把 isMaximized() 存回設定，所以會一直復發。
    code, out, err = run_child(
        "maximized",
        '''
        real = settings()
        backup = {k: real.value(k) for k in real.allKeys()}
        real.clear()
        real.setValue(config.KEY_MAXIMIZED, True)
        real.sync()
        try:
            v = MarkdownViewer(None)
            v.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            v.show(); pump(500)
            print("MAXIMIZED %s" % v.isMaximized())
            print("TABS %d" % len(v._tabs))
            print("RENDERED %s" % (len(v.browser.toPlainText().strip()) > 10))
            v.close(); pump(200)
        finally:
            real.clear()
            for k, val in backup.items():
                if val is not None:
                    real.setValue(k, val)
            real.sync()
        ''',
    )
    values = child_values(out)
    check("上次最大化時能正常啟動（不中止）", code == 0,
          f"結束碼 {code} {last_error(err)}")
    check("還原成最大化", values.get("MAXIMIZED") == "True", out.strip())
    check("最大化啟動時內容有渲染", values.get("RENDERED") == "True", out.strip())

    # --- 回歸：關掉分頁後滑鼠一動就中止 -------------------------------------
    # 邊緣縮放的捲軸名單是 showEvent 拍下的快照。分頁一關，它的捲軸 C++ 物件
    # 就沒了，殘留的 sip 包裝在 eventFilter 裡被碰到會丟 RuntimeError，
    # 而虛擬函式裡的例外對 PyQt6 是致命的。
    code, out, err = run_child(
        "resizer",
        '''
        real = settings(); real.clear(); real.sync()
        v = MarkdownViewer(README)
        v.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        v.resize(1000, 700); v.show(); pump(700)
        v.open_path(SAMPLE, new_tab=True); pump(500)

        new_viewport = v._tabs[-1].browser.viewport()
        seen = {"n": 0}
        original = v._resizer.eventFilter
        def spy(watched, event):
            if event.type() == QEvent.Type.MouseMove and watched is new_viewport:
                seen["n"] += 1
            return original(watched, event)
        v._resizer.eventFilter = spy
        g = v.frameGeometry()
        gp = QPointF(float(g.left() + 3), float(g.center().y()))
        ev = QMouseEvent(QEvent.Type.MouseMove,
                         new_viewport.mapFromGlobal(gp.toPoint()).toPointF(), gp,
                         Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                         Qt.KeyboardModifier.NoModifier)
        app.sendEvent(new_viewport, ev)
        print("FILTER_ON_NEW_TAB %d" % seen["n"])
        v._resizer.eventFilter = original

        v.close_tab_at(0); pump(300)
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete); pump(300)
        print("STALE %d" % sum(1 for w in v._resizer._drag_controls if sip.isdeleted(w)))

        gp2 = QPointF(float(g.center().x()), float(g.center().y()))
        ev2 = QMouseEvent(QEvent.Type.MouseMove,
                          v.mapFromGlobal(gp2.toPoint()).toPointF(), gp2,
                          Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                          Qt.KeyboardModifier.NoModifier)
        app.sendEvent(v, ev2)
        print("MOUSEMOVE_SURVIVED 1")
        v.close(); pump(200)
        real.clear()
        ''',
    )
    values = child_values(out)
    check("關閉分頁後移動滑鼠不會中止行程", code == 0,
          f"結束碼 {code} {last_error(err)}")
    check("關閉分頁後不留下已刪除的捲軸",
          values.get("STALE") == "0", out.strip())
    check("啟動後新增的分頁有裝上縮放事件過濾器",
          values.get("FILTER_ON_NEW_TAB", "0") != "0", out.strip())
    check("移動滑鼠後仍存活", values.get("MOUSEMOVE_SURVIVED") == "1", out.strip())

    # --- 四邊四角與捲軸讓位 ---------------------------------------------------
    from PyQt6.QtCore import QEventLoop, QPoint, QSettings, Qt, QTimer
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])

    def pump(ms=250):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    from app.viewer import _CURSOR_BY_EDGES, MarkdownViewer

    _settings_handle().clear()
    viewer = MarkdownViewer(README)
    viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    viewer.resize(1100, 800)
    viewer.show()
    pump(500)

    geometry = viewer.frameGeometry()
    resizer = viewer._resizer
    edges = (
        ("左", geometry.left() + 2, geometry.center().y()),
        ("右", geometry.right() - 2, geometry.center().y()),
        ("上", geometry.center().x(), geometry.top() + 2),
        ("下", geometry.center().x(), geometry.bottom() - 2),
        ("右下角", geometry.right() - 3, geometry.bottom() - 3),
    )
    for label, x, y in edges:
        check(f"邊緣縮放-{label}",
              _CURSOR_BY_EDGES.get(resizer._edges_at(x, y)) is not None)
    check("視窗中央不觸發縮放",
          _CURSOR_BY_EDGES.get(
              resizer._edges_at(geometry.center().x(), geometry.center().y())) is None)
    if viewer.browser.verticalScrollBar().isVisible():
        check("捲軸位置讓給拖曳，不被縮放搶走",
              resizer._edges_at(geometry.right() - 7, geometry.center().y()) == 0)

    # --- 外框：內容貼齊視窗邊緣，角落的那個像素也點得到關閉 --------------------
    from PyQt6.QtCore import QEvent, QPointF, QRect
    from PyQt6.QtGui import QColor, QMouseEvent

    from app import config, styles, win32

    bar = viewer.title_bar
    right, bottom = viewer.width() - 1, viewer.height() - 1
    check("視窗右上角那個像素就是關閉鈕",
          viewer.childAt(right, 0) is bar.close_button,
          str(viewer.childAt(right, 0)))
    buttons = QRect()
    for button in (bar.minimize_button, bar.maximize_button, bar.close_button):
        buttons |= QRect(button.mapTo(viewer, QPoint(0, 0)), button.size())
    check("縮放讓開的範圍剛好是三顆視窗按鈕",
          (buttons.width(), buttons.height()) == config.WINDOW_BUTTONS_SIZE
          and buttons.topRight() == viewer.rect().topRight(), str(buttons))
    check("視窗按鈕的範圍裡不觸發縮放",
          all(resizer._edges_at(geometry.left() + x, geometry.top() + y) == 0
              for x in (buttons.left(), right) for y in (0, buttons.bottom())))
    top_edge, right_edge = Qt.Edge.TopEdge.value, Qt.Edge.RightEdge.value
    check("視窗按鈕左邊的上緣照樣能縮放",
          resizer._edges_at(geometry.left() + buttons.left() - 1,
                            geometry.top()) == top_edge)
    check("標題列以下的右緣照樣能縮放",
          resizer._edges_at(geometry.right(),
                            geometry.top() + buttons.bottom() + 1) == right_edge)

    def window_pixel(x, y):
        """視窗內容在邏輯座標 (x, y) 的顏色。"""
        image = viewer.grab().toImage()
        ratio = image.devicePixelRatio()
        return image.pixelColor(int(x * ratio), int(y * ratio)).name()

    colors = styles.palette(viewer._theme)
    page = QColor(colors["window_bg"]).name()
    edge_colors = [window_pixel(x, y) for x, y in (
        (0, 0), (0, bottom // 2), (right, bottom // 2), (right // 2, 0))]
    check("視窗邊緣沒有框線", edge_colors == [page] * 4, str(edge_colors))
    bar.close_button.setDown(True)
    pressed = window_pixel(right, 0)
    bar.close_button.setDown(False)
    check("關閉鈕的底色填滿到視窗右上角",
          pressed == QColor(colors["close_pressed_bg"]).name(), pressed)

    # 螢幕縮放 150% 時，最右邊那個實體像素換算成 979.33（寬 980），Qt 把事件送給視窗本身
    gap = QPointF(viewer.width() - 0.67, 0.0)
    closed = []

    def at_window(kind, pos, held=Qt.MouseButton.NoButton):
        button = (Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove
                  else Qt.MouseButton.LeftButton)
        app.sendEvent(viewer, QMouseEvent(
            kind, pos, pos + QPointF(viewer.pos()), button, held, Qt.KeyboardModifier.NoModifier))

    bar.blockSignals(True)  # 只看關閉鈕有沒有被按，不真的關
    bar.close_button.clicked.connect(lambda: closed.append(1))
    try:
        left = Qt.MouseButton.LeftButton
        at_window(QEvent.Type.MouseMove, gap)
        check("滑到最角落的像素，關閉鈕變色", bar.close_button.underMouse())
        at_window(QEvent.Type.MouseButtonPress, gap, left)
        held_down = bar.close_button.isDown()
        at_window(QEvent.Type.MouseButtonRelease, gap)
        check("螢幕有縮放時，最角落的像素也按得到關閉",
              held_down and not bar.close_button.isDown() and closed == [1],
              f"{held_down} {closed}")
        below = QPointF(gap.x(), bar.height() + 5.0)
        at_window(QEvent.Type.MouseButtonPress, gap, left)
        at_window(QEvent.Type.MouseButtonRelease, below)
        at_window(QEvent.Type.MouseButtonPress, below, left)
        at_window(QEvent.Type.MouseButtonRelease, gap)
        at_window(QEvent.Type.MouseButtonPress, gap, left)
        at_window(QEvent.Type.MouseButtonRelease, gap + QPointF(5.0, 0.0))
        check("按著移開再放、從標題列以下按過來都不算", closed == [1], str(closed))
        for x in (viewer.width() - 0.33, viewer.width() + 0.2):  # 其他縮放比例、除不盡的寬度
            at_window(QEvent.Type.MouseButtonPress, QPointF(x, 0.0), left)
            at_window(QEvent.Type.MouseButtonRelease, QPointF(x, 0.0))
        check("寬度除不盡時也按得到", closed == [1, 1, 1], str(closed))
        at_window(QEvent.Type.MouseMove, below)
        check("移開後關閉鈕恢復原樣", not bar.close_button.underMouse())
    finally:
        bar.blockSignals(False)

    margins = (viewer.stack.x(), viewer.width() - viewer.stack.width() - viewer.stack.x())
    check("閱讀區左右留的空白不變（內文不會重新折行）",
          margins == (config.READING_SIDE_MARGIN,) * 2 == (2, 2), str(margins))

    viewer._position_settings_panel()
    panel = viewer.settings_panel.geometry()
    check("設定面板蓋滿標題列以下到視窗邊緣",
          panel == QRect(0, bar.height(), viewer.width(), viewer.height() - bar.height()),
          str(panel))

    # 圓角跟著原生視窗走：每次顯示（包含 Qt 重建原生視窗之後）都要重套。最大化時要改成
    # 直角——Qt 的無邊框視窗最大化只是放大，系統不會自己改
    corners = []
    original_round = win32.round_window
    win32.round_window = lambda handle, rounded=True: corners.append((handle, rounded))

    def corners_after(action):
        corners.clear()
        action()
        pump(200)
        return list(corners)

    try:
        viewer.hide()
        shown = corners_after(viewer.show)
        maximized = corners_after(viewer.showMaximized)
        viewer.hide()
        shown_maximized = corners_after(viewer.show)
        restored = corners_after(viewer.showNormal)
    finally:
        win32.round_window = original_round
    handle = int(viewer.winId())
    check("視窗顯示時套用圓角", shown == [(handle, True)], str(shown))
    check("最大化時改成直角，隱藏再顯示也是",
          maximized[-1:] == shown_maximized[-1:] == [(handle, False)],
          f"{maximized} {shown_maximized}")
    check("還原後改回圓角", restored[-1:] == [(handle, True)], str(restored))
    if sys.getwindowsversion().build >= 22000 and onscreen_only("系統接受圓角與無框線的設定"):
        check("系統接受圓角與無框線的設定",
              win32.round_window(handle, False) and win32.round_window(handle))

    # --- 回歸：關閉作用分頁後搜尋列殘留舊文件的比對位置 ----------------------
    tmp = tempfile.mkdtemp()
    big = os.path.join(tmp, "big.md")
    small = os.path.join(tmp, "small.md")
    with open(big, "w", encoding="utf-8") as handle:
        handle.write("# 大\n\n" + ("alpha " * 200))
    with open(small, "w", encoding="utf-8") as handle:
        handle.write("# 小\n")
    viewer.open_path(big, new_tab=True)
    pump(400)
    viewer.open_path(small, new_tab=True)
    pump(300)
    index = next(i for i, tab in enumerate(viewer._tabs)
                 if tab.path == os.path.abspath(big))
    viewer.activate_tab(index)
    pump(300)
    viewer.find_bar.activate()
    viewer.find_bar.input.setText("alpha")
    pump(400)
    matched = len(viewer.find_bar._matches)
    check("搜尋列在大文件上有比對結果", matched > 100, str(matched))
    viewer.close_tab_at(viewer._active)
    pump(400)
    check("關閉作用分頁後搜尋列會關閉，不留舊文件的比對位置",
          not viewer.find_bar.isVisible() and not viewer.find_bar._matches,
          f"visible={viewer.find_bar.isVisible()} matches={len(viewer.find_bar._matches)}")

    viewer.close()
    pump(300)

    # --- 縮放器的名單不能留著別的視窗的元件 ---------------------------------
    # FramelessResizer 用 _drag_controls 記著「縮放要讓開」的捲軸。這份名單是
    # 快照：分頁被別的視窗收養之後，它的捲軸就改屬別人了。留著不只是髒資料
    # ——對方視窗一關就是懸空指標，而懸空指標在 eventFilter 裡是 0xC0000005
    # 硬崩潰，try/except 接不到。
    #
    # 這一條是確定性的：直接量名單的內容，不去賭那個間歇崩潰會不會發生。
    from PyQt6.QtWidgets import QScrollBar as _QScrollBar

    from app.window_manager import WindowManager as _WM

    def _foreign(window):
        """名單裡有幾個已經不屬於這個視窗。"""
        mine = set(window.findChildren(_QScrollBar))
        return [w for w in window._resizer._drag_controls if w not in mine]

    manager_r = _WM()
    keeper = manager_r.create_window(README)
    keeper.open_path(SAMPLE, new_tab=True)
    keeper.resize(700, 500)
    keeper.show()
    pump(500)
    check("前置：縮放器登記到了捲軸",
          len(keeper._resizer._drag_controls) > 0,
          str(len(keeper._resizer._drag_controls)))

    keeper._on_tab_detached(1, QPoint(1400, 820))
    pump(400)
    check("交出一個分頁後（視窗還有分頁）名單裡沒有別的視窗的元件",
          not _foreign(keeper), str(_foreign(keeper)))

    emptied = manager_r.create_window(SAMPLE)
    emptied.resize(700, 500)
    emptied.move(160, 160)
    emptied.show()
    pump(500)
    before_n = len(emptied._resizer._drag_controls)
    taken = emptied.take_tab(0)
    pump(300)
    # 【這條抓的是那個早退路徑】take_tab 在「視窗變空」時會提早 return，
    # 舊版就這樣跳過了重新登記——實測六筆裡有兩筆變成外來元件。
    check("交出**最後一個**分頁後名單裡也沒有別的視窗的元件",
          not _foreign(emptied),
          f"外來 {len(_foreign(emptied))} 筆，交出前共 {before_n} 筆")
    check("前置：交出最後一個分頁確實會讓名單變短（不然上一條是恆真）",
          len(emptied._resizer._drag_controls) < before_n,
          f"{before_n} -> {len(emptied._resizer._drag_controls)}")

    # 名單在視窗還沒顯示時也要更新：舊版整個 _refresh_resizer_targets 都被
    # isVisible() 擋掉，交出分頁的時機剛好在隱藏之後就照樣留著外來元件。
    hidden = manager_r.create_window(README)
    hidden.resize(600, 400)
    hidden.show()
    pump(400)
    hidden.open_path(SAMPLE, new_tab=True)
    pump(300)
    hidden.hide()
    pump(200)
    hidden._on_tab_detached(1, QPoint(1400, 900))
    pump(400)
    check("視窗隱藏時交出分頁，名單一樣不留外來元件",
          not _foreign(hidden), str(_foreign(hidden)))

    # 已被銷毀的包裝不能讓 eventFilter 爆掉
    probe = manager_r.create_window(README)
    probe.resize(600, 400)
    probe.show()
    pump(400)
    from PyQt6 import sip as _sip
    corpse = _QScrollBar(probe)
    probe._resizer._drag_controls = list(probe._resizer._drag_controls) + [corpse]
    _sip.delete(corpse)
    crashed = False
    try:
        probe._resizer._over_drag_control(10, 10)
    except Exception as exc:      # noqa: BLE001
        crashed = True
        detail = repr(exc)
    check("名單裡混進已銷毀的包裝時，命中測試不會丟例外",
          not crashed, detail if crashed else "")
    check("已銷毀的包裝會被就地剔除",
          all(not _sip.isdeleted(w) for w in probe._resizer._drag_controls))

    # 直接把「別的視窗的」捲軸塞進名單，命中測試要把它剔掉。
    # 上面那幾條走的是「重新登記」那條路（名單根本不會髒），這一條測的是
    # 最後一道防線本身——名單真的髒掉時，命中測試會不會自己清乾淨。
    other = manager_r.create_window(SAMPLE)
    other.resize(500, 360)
    other.move(520, 520)
    other.show()
    pump(400)
    outsider = other.findChildren(_QScrollBar)[0]
    probe._resizer._drag_controls = (
        list(probe._resizer._drag_controls) + [outsider])
    probe._resizer._over_drag_control(10, 10)
    check("名單裡混進別的視窗的元件時，命中測試會把它剔除",
          outsider not in probe._resizer._drag_controls,
          f"還留著 {len(probe._resizer._drag_controls)} 筆")
    check("剔除的只是外來的那個，本視窗的元件要留著",
          all(w.window() is probe for w in probe._resizer._drag_controls)
          and len(probe._resizer._drag_controls) > 0,
          str(len(probe._resizer._drag_controls)))

    for window in list(manager_r.windows()):
        window.close()
    pump(400)

    _settings_handle().clear()


# ===========================================================================
# 區塊：單一實例
# ===========================================================================
def section_single_instance(args) -> None:
    """一定要用兩個行程，而且要用專屬的管道名稱。

    兩個行程：送方的 waitFor* 會把事件迴圈鎖住，同一個行程裡收方根本沒機會
    處理連線，測起來每次都「收到空字串」——那是測試的假象，不是程式的問題。

    專屬名稱：Windows 允許同一個管道名稱有多個監聽者。開發時如果剛好有一個
    真的 MarkdownReader 在跑，送方會連到它去，測試伺服器什麼都收不到，
    看起來像功能壞了。這裡改用帶行程編號的名稱，測試才不受環境影響。
    """
    from PyQt6.QtCore import QCoreApplication, QEventLoop, QTimer

    app = QCoreApplication.instance() or QCoreApplication([])

    def pump(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    from app import single_instance

    # --- 管道名稱一致性 ---
    # 管道名稱＝基底名稱＋登入工作階段編號，Python（config.IPC_SERVER_NAME）與
    # C++ 轉交器（src_cpp/md_open/main.cpp 的 pipe_path）各算一次。改到不同步的話
    # 不會有任何錯誤訊息：轉交器每次都「找不到管道」，安靜退化成每個檔案開一個
    # 視窗。三條都比對原始碼／在行程內算，改壞立刻紅燈。
    #
    # 【為什麼不拿真的轉交器連進來當端對端測試】試過，但殺不動「C++ 端把編號算錯」
    # 這種突變：轉交器連錯名字→找不到→改用命令列參數啟動本體，而那個本體是編號
    # 正確的產物，一起來就連上測試自己開的監聽端、把路徑交回來——路徑照樣抵達，
    # 突變被「被啟動的本體救回來」給遮住。那個測試因此只能證明 Python 名稱與產物
    # 相符（＝下面第三條已經涵蓋的事），卻要付出重編轉交器、殘留本體行程與時序
    # 不穩的代價，不划算。真正的轉交往返由既有的單一實例測試（用測試專屬管道名）
    # 與 onscreen 的「忙碌解除後轉交的檔案有開出來」涵蓋。
    import ctypes

    launcher_src = os.path.join(PROJECT_ROOT, "src_cpp", "md_open", "main.cpp")
    if os.path.isfile(launcher_src):
        with open(launcher_src, encoding="utf-8") as handle:
            cpp = handle.read()
        base_line = next(
            (line for line in cpp.splitlines()
             if "kPipeBase" in line and 'L"' in line),
            "",
        )
        check("C++ 轉交器的管道基底名稱與 config.IPC_SERVER_BASE 一致",
              f'pipe\\\\{config.IPC_SERVER_BASE}"' in base_line,
              base_line.strip() or "(找不到 kPipeBase)")
        check("C++ 轉交器在執行時把登入工作階段編號接在基底名稱後面（和 Python 端同一個算法）",
              "ProcessIdToSessionId(GetCurrentProcessId(), &session)" in cpp
              and re.search(r'wsprintfW\(path,\s*L"%s\.%lu",\s*kPipeBase,\s*session\)', cpp)
              is not None)

    session = ctypes.c_ulong(0)
    ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
    # 測試本身用 MDREADER_PIPE_NAME 覆寫了名稱（見模組頂部的隔離說明），預設算法
    # 要在沒有那個變數的乾淨子行程裡看
    clean_env = {k: v for k, v in os.environ.items() if k != "MDREADER_PIPE_NAME"}
    default_name = subprocess.run(
        [sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
         "from app import config; print(config.IPC_SERVER_NAME)", PROJECT_ROOT],
        capture_output=True, text=True, encoding="utf-8", env=clean_env, timeout=60,
    ).stdout.strip()
    check("管道名稱帶登入工作階段編號（兩個使用者同時登入不再互搶；以前註解說有、其實沒有）",
          default_name == f"{config.IPC_SERVER_BASE}.{session.value}",
          default_name)
    check("MDREADER_PIPE_NAME 環境變數會整個換掉管道名稱（測試隔離靠它，轉交器讀同一個變數）",
          config.IPC_SERVER_NAME == os.environ.get("MDREADER_PIPE_NAME")
          and config.IPC_SERVER_NAME.startswith("MarkdownReaderSmokeTest."),
          config.IPC_SERVER_NAME)
    launcher_src_text = open(launcher_src, encoding="utf-8").read() if os.path.isfile(launcher_src) else ""
    check("C++ 轉交器也讀 MDREADER_PIPE_NAME（兩邊要同時被覆寫，測試的轉交才不會送進使用者的視窗）",
          'GetEnvironmentVariableW(L"MDREADER_PIPE_NAME"' in launcher_src_text)

    # --- build.ps1 不能被 stderr 中斷 ---
    # 為什麼這條在「單一實例」這一節：轉交器只有 build.ps1 的第 5 步會產出並
    # 複製進 dist。腳本若在第 4 步中斷，第 5 步不會跑，dist 裡就沒有
    # MarkdownOpen.exe——而檔案關聯正是指向它。症狀是 .md 圖示變白紙、雙擊
    # 完全沒反應，也沒有任何錯誤訊息，等於單一實例的快路徑整條消失。真的發生過。
    LF = chr(10)
    build_script = os.path.join(PROJECT_ROOT, "build.ps1")
    if os.path.isfile(build_script):
        script_bytes = open(build_script, "rb").read()
        check("build.ps1 存成 UTF-8 with BOM"
              "（沒有 BOM 的話 PowerShell 5.1 當成 cp950，中文全毀）",
              script_bytes.startswith(b"\xef\xbb\xbf"),
              str(script_bytes[:4]))
        ps1 = script_bytes.decode("utf-8-sig")

        # 要連大括號一起比對：只找 "function Invoke-Native" 的話，
        # 改名成 Invoke-NativeRenamed 也會通過（子字串）。
        check("build.ps1 有 Invoke-Native（外部程式的統一入口）",
              re.search(r"function\s+Invoke-Native\s*\{", ps1) is not None)
        # PowerShell 5.1 在 $ErrorActionPreference = "Stop" 下，外部程式往 stderr
        # 寫任何一行都會被包成終止錯誤。PyInstaller 的進度訊息全走 stderr。
        bare_calls = [
            line.strip() for line in ps1.splitlines()
            if "PyInstaller" in line and "Invoke-Native" not in line
            and not line.strip().startswith("#")
            and ("py -3.13" in line or "& " in line)
        ]
        check("PyInstaller 一律經由 Invoke-Native 呼叫（裸呼叫會被 stderr 中斷）",
              not bare_calls, str(bare_calls))
        # $? 在外部程式之後不可靠：stderr 被包裝會讓它變 False，而且任何一次
        # 賦值都會把它重設。唯一可信的是 $LASTEXITCODE。
        # 只看會執行的行：說明為什麼別用 $? 的註解本身也含 $?，
        # 不濾掉的話這條會被自己的文件釘死。
        code_only = re.sub(r"<#.*?#>", "", ps1, flags=re.S)
        code_only = LF.join(
            line for line in code_only.splitlines()
            if not line.strip().startswith("#")
        )
        check("不用 $? 判斷外部程式的成敗（改用 $LASTEXITCODE）",
              "$?" not in code_only,
              next((line.strip() for line in code_only.splitlines()
                    if "$?" in line), ""))
        check("PyInstaller 失敗會就地停，不讓第 5 步在半成品上跑",
              "$packed -ne 0" in ps1 and "exit 1" in ps1)
        check("第 5 步會把轉交器複製進 dist 的兩個位置",
              'foreach ($dest in @("dist", "dist\\MarkdownReader-onedir"))' in ps1,
              "找不到複製轉交器那一段")
        check("成功時明確回 0（不然會沿用最後一個外部程式的結束碼）",
              "exit 0" in ps1)

    # --- 檔案關聯目標的自動解析：速度階梯 -----------------------------------
    # resolve_target 無參數時曾經只認 dist\MarkdownReader.exe（onefile），
    # 照文件跑無參數安裝就把「本體開著、再雙擊 .md」綁在最慢的路徑上
    # （每次先自解壓，約一秒；轉交器 ~10ms）。這組檢查釘住優先序：
    # onedir 轉交器 > dist 轉交器 > onedir 本體 > onefile 本體 > 開發模式。
    import contextlib
    import io as _io
    import importlib.util as _ilu
    spec = _ilu.spec_from_file_location(
        "install_association", os.path.join(PROJECT_ROOT, "tools",
                                            "install_association.py"))
    assoc = _ilu.module_from_spec(spec)
    spec.loader.exec_module(assoc)
    _dist = os.path.join(PROJECT_ROOT, "dist")
    _tiers = [
        os.path.join(_dist, "MarkdownReader-onedir", "MarkdownOpen.exe"),
        os.path.join(_dist, "MarkdownOpen.exe"),
        os.path.join(_dist, "MarkdownReader-onedir", "MarkdownReader.exe"),
        os.path.join(_dist, "MarkdownReader.exe"),
    ]

    def _resolve_with(existing):
        """把 isfile 換成假清單後解析，回傳 (目標, 命令列, 印出的文字)。"""
        real = assoc.os.path.isfile
        table = {os.path.normcase(p) for p in existing}
        assoc.os.path.isfile = lambda p: os.path.normcase(p) in table
        buf = _io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                target, command = assoc.resolve_target(None)
        finally:
            assoc.os.path.isfile = real
        return target, command, buf.getvalue()

    t, _c, _o = _resolve_with(_tiers)
    check("關聯解析①：四個目標都在時挑 onedir 轉交器（開著時 ~10ms）",
          t == _tiers[0], t)
    t, _c, _o = _resolve_with(_tiers[1:])
    check("關聯解析②：沒有 onedir 轉交器時退到 dist 根目錄的轉交器",
          t == _tiers[1], t)
    t, _c, _o = _resolve_with(_tiers[2:])
    check("關聯解析③：只剩本體時挑 onedir（冷啟動快近一倍）",
          t == _tiers[2], t)
    t, _c, warned = _resolve_with(_tiers[3:])
    check("關聯解析④：只有 onefile 時仍可用，但要印自解壓警告",
          t == _tiers[3] and "自解壓" in warned, f"{t} / 印出={warned[:40]}")
    _t, cmd, _o = _resolve_with([])
    check("關聯解析⑤：dist 全空時退回開發模式（pythonw + main.py）",
          "main.py" in cmd, cmd)
    explicit_t, explicit_c = assoc.resolve_target(
        os.path.join(PROJECT_ROOT, "tools", "install_association.py"))
    check("關聯解析⑥：--target 明確指定時照用、不走階梯",
          explicit_t.endswith("install_association.py"), explicit_c)

    # --- 安裝檔腳本的靜態檢查 -------------------------------------------------
    # 動態安裝／反安裝（「安裝檔」區塊）要有 ISCC 與打包產物，offscreen/CI 大多
    # 會 [略過]；真正可靠的護欄是這裡對 .iss 與 build.ps1 字面做的斷言，每一條
    # 都有對應的突變會讓它變紅。只看會生效的行——註解裡會提到「不能用
    # uninsdeletekey」這類字樣，不濾掉會被自己的說明釘死。
    iss_path = os.path.join(PROJECT_ROOT, "installer", "MarkdownReader.iss")
    isl_path = os.path.join(PROJECT_ROOT, "installer", "ChineseTraditional.isl")
    check("安裝檔：腳本存在（installer\\MarkdownReader.iss）", os.path.isfile(iss_path))
    iss_raw = open(iss_path, encoding="utf-8-sig").read() if os.path.isfile(iss_path) else ""
    iss = LF.join(line for line in iss_raw.splitlines()
                  if not line.lstrip().startswith(";"))
    ps1_text = open(os.path.join(PROJECT_ROOT, "build.ps1"),
                    encoding="utf-8-sig").read()

    def _setup_value(key):
        found = re.search(r"(?m)^" + re.escape(key) + r"\s*=\s*(.+?)\s*$", iss)
        return found.group(1) if found else None

    check("安裝檔：每使用者安裝、免系統管理員（PrivilegesRequired=lowest）",
          _setup_value("PrivilegesRequired") == "lowest",
          str(_setup_value("PrivilegesRequired")))
    check("安裝檔：AppId 是固定 GUID（同一個才會就地升級）",
          re.search(r'#define AppId "\{\{[0-9A-F-]{36}\}"', iss) is not None)
    check("安裝檔：ChangesAssociations=yes（通知檔案總管重整關聯）",
          _setup_value("ChangesAssociations") == "yes")
    check("安裝檔：CloseApplications=yes（升級前請本體關閉）",
          _setup_value("CloseApplications") == "yes")
    check("安裝檔：64 位元安裝模式",
          _setup_value("ArchitecturesInstallIn64BitMode") == "x64compatible")
    check("安裝檔：AppVersion 沒有預設值，未定義就 #error（版本只能來自 build.ps1）",
          re.search(r"#ifndef AppVersion\s*\n\s*#error", iss) is not None)
    check("安裝檔：[Files] 明列 MarkdownOpen.exe（來源缺檔要讓 ISCC 直接失敗）",
          re.search(r'Source:\s*"\{#SourceDir\}\\MarkdownOpen\.exe"', iss) is not None)
    # 轉交器的版本資源以前寫死在 app.rc，升版沒人記得改——1.1.0 的安裝檔裡
    # 裝著一個標示 1.0.0.0 的執行檔。現在由 CMake 從 app/__init__.py 產生
    # version.h；這兩條擋的是「有人又把版本抄回 .rc 裡」。
    rc_path = os.path.join(PROJECT_ROOT, "src_cpp", "md_open", "app.rc")
    with open(rc_path, encoding="utf-8") as handle:
        rc_text = handle.read()
    cmake_path = os.path.join(PROJECT_ROOT, "src_cpp", "md_open", "CMakeLists.txt")
    with open(cmake_path, encoding="utf-8") as handle:
        cmake_text = handle.read()
    check("轉交器：app.rc 不寫死版本號，用 CMake 產生的巨集",
          "APP_VERSION_CSV" in rc_text and "APP_VERSION_STR" in rc_text
          and re.search(r"FILEVERSION\s+\d+\s*,", rc_text) is None,
          re.search(r"FILEVERSION.*", rc_text).group(0) if "FILEVERSION" in rc_text else "沒有 FILEVERSION")
    # regdump 查的是寫死的 AppId；和 .iss 對不上時，「Uninstall 項已刪」那條會
    # 因為永遠查不到鍵而假通過——反安裝根本沒驗到。
    iss_appid = re.search(r'#define\s+AppId\s+"\{\{([0-9A-Fa-f-]+)\}?"', iss)
    regdump_path = os.path.join(PROJECT_ROOT, "tools", "sandbox_regdump.cmd")
    with open(regdump_path, encoding="utf-8", errors="replace") as handle:
        regdump_text = handle.read()
    check("安裝檔：沙盒 regdump 查的 AppId 與 .iss 相同（否則反安裝檢查會假通過）",
          iss_appid is not None and iss_appid.group(1) in regdump_text,
          iss_appid.group(1) if iss_appid else "在 .iss 找不到 AppId")
    check("轉交器：CMakeLists 從 app/__init__.py 讀版本（版本來源只有一個）",
          "app/__init__.py" in cmake_text.replace("\\", "/")
          and "__version__" in cmake_text and "configure_file" in cmake_text)
    # 打包排除清單：名字對不上就等於沒排除——1.0.0 與 1.1.0 寫的是改名前的
    # libcrypto-3.dll，產物裡叫 libcrypto-3-x64.dll，於是 6.8MB 的 OpenSSL 白背了兩版。
    spec_path = os.path.join(PROJECT_ROOT, "build.spec")
    with open(spec_path, encoding="utf-8") as handle:
        spec_text = handle.read()
    prefix_block = re.search(r"EXCLUDE_BINARY_PREFIXES\s*=\s*\((.*?)\)", spec_text, re.S)
    prefixes = re.findall(r'"([^"]+)"', prefix_block.group(1)) if prefix_block else []
    import PyQt6 as _pyqt6_pkg

    search_dirs = [os.path.join(os.path.dirname(_pyqt6_pkg.__file__), "Qt6", "bin"),
                   os.path.join(os.path.dirname(sys.executable), "DLLs")]
    real_names = {n.lower() for d in search_dirs if os.path.isdir(d) for n in os.listdir(d)}
    unmatched = [p for p in prefixes if not any(n.startswith(p) for n in real_names)]
    check("打包排除清單的每個前綴都對得上 Qt 或 Python 裡真實存在的檔名",
          bool(prefixes) and not unmatched, f"對不上：{unmatched}")
    check("OpenSSL 的三個使用者（_ssl、ssl、_hashlib）在模組排除清單裡",
          all(f'"{m}"' in spec_text for m in ("_ssl", "ssl", "_hashlib")))
    check("安裝檔：升級前整包清 {app}\\_internal（殘留舊版 Qt 外掛會當機）",
          re.search(r'\[InstallDelete\]\s*\n\s*Type:\s*filesandordirs;\s*'
                    r'Name:\s*"\{app\}\\_internal"', iss) is not None)
    check("安裝檔：關聯 command 指向轉交器，字面與 install_association 相同",
          r'"""{app}\MarkdownOpen.exe"" ""%1"""' in iss
          and r'{app}\MarkdownReader.exe"" ""%1' not in iss)
    check("安裝檔：DefaultIcon 也指向轉交器", r'{app}\MarkdownOpen.exe,0' in iss)
    owp_exts = set(re.findall(r'\{#ClassesRoot\}\\(\.[a-z]+)\\OpenWithProgids', iss))
    fa_exts = set(re.findall(
        r'FileAssociations";\s*ValueType:\s*string;\s*ValueName:\s*"(\.[a-z]+)"', iss))
    check("安裝檔：OpenWithProgids 的副檔名與 config.MARKDOWN_SUFFIXES 逐一相符",
          owp_exts == set(config.MARKDOWN_SUFFIXES),
          f"差集 {sorted(owp_exts ^ set(config.MARKDOWN_SUFFIXES))}")
    check("安裝檔：Capabilities\\FileAssociations 的副檔名與 config 逐一相符",
          fa_exts == set(config.MARKDOWN_SUFFIXES),
          f"差集 {sorted(fa_exts ^ set(config.MARKDOWN_SUFFIXES))}")
    # 反安裝旗標矩陣：三種鍵配三種旗標，錯一個就會砍到使用者的東西
    progid_line = next((line for line in iss.splitlines()
                        if r'Subkey: "{#ClassesRoot}\{#ProgId}"' in line), "")
    check("安裝檔：ProgID 整棵用 uninsdeletekey（整棵都是我們的）",
          "uninsdeletekey" in progid_line, progid_line[-70:])
    owp_lines = [line for line in iss.splitlines() if r'\OpenWithProgids"' in line]
    check("安裝檔：副檔名底下只刪自己的值（uninsdeletevalue），鍵空了才清",
          bool(owp_lines) and all("uninsdeletevalue" in line
                                  and "uninsdeletekeyifempty" in line
                                  for line in owp_lines),
          str([line[-70:] for line in owp_lines
               if "uninsdeletevalue" not in line][:2]))
    check("安裝檔：副檔名那一層絕不出現 uninsdeletekey（那是使用者的鍵）",
          not any(re.search(r"\buninsdeletekey\b", line) for line in owp_lines))
    reg_root_lines = [line for line in iss.splitlines()
                      if r'Subkey: "{#AppRegRoot}' in line]
    check("安裝檔：QSettings 的父鍵不出現 uninsdeletekey（只能砍 Capabilities 子樹）",
          bool(reg_root_lines) and all(
              r"\Capabilities" in line or "uninsdeletekey" not in line
              for line in reg_root_lines))
    check("安裝檔：全部只寫 HKCU，不碰 HKLM",
          "HKLM" not in iss and "Root: HKA" not in iss and "Root: HKCU" in iss)
    check("安裝檔：繁中語言檔 vendored 且以相對路徑引用",
          os.path.isfile(isl_path)
          and 'MessagesFile: "ChineseTraditional.isl"' in iss)
    check("安裝檔：不寫副檔名預設值（UserChoice 下無效，反安裝也難處理）",
          re.search(r'Subkey:\s*"\{#ClassesRoot\}\\\.[a-z]+";', iss) is None)
    check("安裝檔：反安裝時詢問是否移除設定，預設保留",
          "CustomMessage('RemoveSettings')" in iss and "IDNO) = IDYES" in iss)
    check("build.ps1 -Installer：三道前置檢查都在（onedir 本體、轉交器、ISCC）",
          all(marker in ps1_text for marker in (
              r'dist\MarkdownReader-onedir\MarkdownReader.exe"',
              r'dist\MarkdownReader-onedir\MarkdownOpen.exe"',
              "ISCC.exe")))
    check("build.ps1 -Installer：ISCC 經 Invoke-Native 呼叫並檢查 $LASTEXITCODE",
          re.search(r"Invoke-Native -File \$iscc[^\n]*\n\s*if \(\$LASTEXITCODE -ne 0\)",
                    ps1_text) is not None)
    check("build.ps1 -Installer：版本只接受純數字三段",
          r'(\d+\.\d+\.\d+)' in ps1_text)

    pipe_name = f"MarkdownReaderSmokeTest.{os.getpid()}"
    original_pipe = config.IPC_SERVER_NAME
    config.IPC_SERVER_NAME = pipe_name

    sender_source = textwrap.dedent(
        '''
        import sys, time
        sys.path.insert(0, r"{root}")
        from app import config
        config.IPC_SERVER_NAME = "{pipe}"
        from app import single_instance
        start = time.perf_counter()
        ok = single_instance.send_to_existing({payload})
        print("%s %.2f" % (ok, 1000 * (time.perf_counter() - start)))
        '''
    ).format(root=PROJECT_ROOT.replace("\\", "/"), pipe=pipe_name, payload="{payload}")

    server = single_instance.InstanceServer()
    check("具名管道監聽成功", server.listen())
    received: list[str] = []
    server.pathReceived.connect(received.append)

    def send(payload: str):
        proc = subprocess.Popen(
            [sys.executable, "-c", sender_source.format(payload=payload)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8",
        )
        while proc.poll() is None:
            pump(20)
        out, _err = proc.communicate(timeout=10)
        pump(150)
        parts = out.strip().split()
        return (parts[0] == "True", float(parts[1])) if len(parts) == 2 else (None, -1.0)

    timings = []
    for i in range(3):
        ok, elapsed = send(f'r"C:/doc{i}.md"')
        timings.append(elapsed)
        check(f"第 {i + 1} 次轉交回報成功", ok is True)
    check("三次都收到", len(received) == 3, str(received))
    check("轉交內容正確",
          received == [f"C:/doc{i}.md" for i in range(3)], str(received))
    check("轉交夠快（未逾時空等）", max(timings) < 200,
          f"最慢 {max(timings):.1f} ms")

    def last_received() -> str | None:
        return received[-1] if received else None

    send("None")
    check("沒有指定檔案時送出空字串（只喚醒視窗）", last_received() == "",
          repr(last_received()))

    chinese = "D:/我的 文件/測試 檔.md"
    send(f'r"{chinese}"')
    check("含中文與空白的路徑正確傳遞", last_received() == chinese, repr(last_received()))

    long_path = "D:/" + "a" * 200 + "/深/長/路徑.md"
    send(f'r"{long_path}"')
    check("長路徑完整傳遞", last_received() == long_path)

    server.close()
    pump(150)
    import time as _time

    start = _time.perf_counter()
    missed = single_instance.send_to_existing("C:/none.md")
    elapsed = 1000 * (_time.perf_counter() - start)
    check("沒有實例在跑時回報 False", missed is False)
    check("沒有實例時的探測幾乎不花時間（不拖慢正常啟動）",
          elapsed < 25, f"{elapsed:.2f} ms")
    config.IPC_SERVER_NAME = original_pipe

    # --- 回歸：本體忙碌時三條轉交連線背靠背 ---
    # C++ 轉交器的忙碌重試讓多條連線能在本體恢復後一口氣灌進來。收方若在
    # socket 的 readyRead 回呼裡直接做完「拆 socket -> 開分頁 -> 渲染」，
    # 管道回呼會與拆除中的 socket 狀態交錯，必定以 0xC0000005 死在原生層
    # （當時 6 / 6 重現）。修法是 deliver() 用 singleShot(0) 延後派送。
    # 這裡用掛起行程重現「本體正忙」，比等它渲染大檔更可控。
    launcher = os.path.join(PROJECT_ROOT, "dist", "MarkdownReader-onedir",
                            "MarkdownOpen.exe")
    if os.path.isfile(launcher):
        import ctypes as _ct
        _k32 = _ct.windll.kernel32
        _k32.OpenProcess.restype = _ct.c_void_p
        _ntdll = _ct.windll.ntdll
        py313 = sys.executable
        # 不 taskkill /IM：那會連使用者正在用的閱讀器一起砍。專屬管道名稱下不會
        # 有殘留佔著，本體只認測試這個行程開的那一個。
        app_proc = subprocess.Popen(
            [py313, "main.py", SAMPLE],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=PROJECT_ROOT,
        )
        import time as _t
        deadline = _t.perf_counter() + 30
        window = None
        _u32 = _ct.windll.user32
        if _offscreen():
            # offscreen 沒有原生視窗標題可找，改探單一實例管道：連得上就是
            # 本體起來了。「標題後綴陷阱」的精確標題比對只有實機驗得到，
            # 由下面的 onscreen_only 明講跳過。
            from PyQt6.QtNetwork import QLocalSocket
            while _t.perf_counter() < deadline:
                sock = QLocalSocket()
                sock.connectToServer(config.IPC_SERVER_NAME)
                if sock.waitForConnected(200):
                    sock.abort()
                    window = 1
                    break
                _t.sleep(0.05)
        else:
            while _t.perf_counter() < deadline:
                # 用和程式同一個翻譯來源組標題，而不是寫死字串。
                # 【這同時是「標題後綴陷阱」的回歸測試】Qt 在 Windows 上若發現
                # windowTitle 沒有以 applicationDisplayName 結尾，會自動補一段
                # " - <displayName>"。main.py 與 viewer._update_titles 的來源
                # 一旦分家，實際標題就會多出後綴，這裡的精確比對立刻紅燈。
                window = _u32.FindWindowW(None, _expected_title("sample.md"))
                if window:
                    break
                _t.sleep(0.05)
        if not window:
            check("忙碌背靠背回歸：第一個視窗有起來", False)
            app_proc.kill()
        else:
            _t.sleep(0.6)
            handle = _k32.OpenProcess(0x1F0FFF, False, app_proc.pid)
            _ntdll.NtSuspendProcess(_ct.c_void_p(handle))
            senders = [subprocess.Popen([launcher, README]) for _ in range(3)]
            _t.sleep(1.5)
            _ntdll.NtResumeProcess(_ct.c_void_p(handle))
            _k32.CloseHandle(_ct.c_void_p(handle))
            for proc in senders:
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
            _t.sleep(2.0)
            alive = app_proc.poll() is None
            check("本體忙碌時三連發轉交不會讓它崩潰", alive,
                  "" if alive else f"結束碼 {app_proc.poll() & 0xFFFFFFFF:#x}")
            check("三個轉交器都順利交棒（結束碼 0）",
                  all(p.returncode == 0 for p in senders),
                  str([p.returncode for p in senders]))
            if onscreen_only("忙碌解除後轉交的檔案有開出來（查原生視窗標題）"):
                got_tab = bool(
                    _u32.FindWindowW(None, _expected_title("README.md")))
                check("忙碌解除後轉交的檔案有開出來（查原生視窗標題）", got_tab)
            if alive:
                app_proc.terminate()
            try:
                app_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                app_proc.kill()


# ===========================================================================
# 區塊：關閉穩定度
# ===========================================================================
def section_teardown(args) -> None:
    """關閉時的存取違規是機率性的，必須連續跑多次才測得出來。

    分頁功能引進後實測 12 次會崩 4 次——跑三次的話有相當機率全部矇混過關。

    【子行程一定要跑 app.exec()】
    WA_DeleteOnClose 是把主視窗排進 deleteLater，要有事件迴圈才會真的拆除。
    若只 processEvents() 幾輪就結束直譯器，視窗的 C++ 物件會活到 Python 回收
    區域變數時才拆，那時 QApplication 往往已經不在——實測 20 次會崩 3 次。
    但那是測試自己造出來的情境，正式路徑（main.py）一定會跑 app.exec()。
    這裡照著正式路徑寫，測到的才是使用者真的會遇到的行為。
    """
    body = '''
        real = settings(); real.clear(); real.sync()
        v = MarkdownViewer(SAMPLE)
        v.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        v.open_path(README, new_tab=True)
        v.show()
        QTimer.singleShot(400, v.close)
        app.exec()
        print("CLOSED 1")
        real.clear()
    '''
    clean = 0
    for index in range(args.runs):
        code, out, err = run_child(f"teardown{index}", body)
        if code == 0 and "CLOSED 1" in out:
            clean += 1
    check(f"連續開關 {args.runs} 次都乾淨結束", clean == args.runs,
          f"{clean} / {args.runs}")

    # main.py 的物件所有權：server 若掛在 viewer 底下，WA_DeleteOnClose 會把
    # QLocalServer 的 C++ 物件一起銷毀，app.exec() 之後的 server.close() 就爆。
    code, out, err = run_child(
        "ownership",
        '''
        from app import single_instance
        real = settings(); real.clear(); real.sync()
        server = single_instance.InstanceServer()
        if not server.listen():
            server = None
        v = MarkdownViewer(SAMPLE)
        v.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        if server is not None:
            server.setParent(app)
            server.pathReceived.connect(v.handle_external_open)
        v.show()
        QTimer.singleShot(800, v.close)
        app.exec()
        if server is not None:
            server.close()
        print("SHUTDOWN 1")
        real.clear()
        ''',
    )
    check("關閉視窗後 server.close() 不會踩到已銷毀的物件",
          code == 0 and "SHUTDOWN 1" in out,
          f"結束碼 {code} {last_error(err)}")


# ===========================================================================
def section_tab_dnd(args) -> None:
    """瀏覽器式分頁操作：拖曳排序、拆分成新視窗、合併回別的視窗。

    這些檢查走 viewer 層的 API（move_tab / _on_tab_detached / drop_target_at），
    拖曳手勢本身另以合成滑鼠事件驗證重排。座標的教訓：測「拖到空白處」時，
    空白點必須先把所有視窗移開再選——上一版用 (3000,3000)，結果剛拆出去的
    視窗就停在那裡，變成測到合併。
    """
    import tempfile as _tempfile

    from PyQt6.QtCore import (
        QEvent, QEventLoop, QPoint, QPointF, QRect, QSettings, Qt, QTimer,
    )
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])

    def pump(ms=280):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    from app import styles as _styles
    from app.window_manager import WindowManager

    _settings_handle().clear()
    tmp = _tempfile.mkdtemp()
    docs = []
    for i in range(3):
        path = os.path.join(tmp, f"d{i}.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(f"# 文件{i}\n\n內容 {i}\n")
        docs.append(os.path.abspath(path))

    manager = WindowManager()
    viewer = manager.create_window(docs[0])
    viewer.move(80, 80)
    for path in docs[1:]:
        viewer.open_path(path, new_tab=True)
        pump()
    pump()

    def names(w):
        return [t.display_name for t in w._tabs]

    # --- 移動（資料層）---
    viewer.activate_tab(0)
    pump(150)
    viewer.move_tab(0, 2)
    check("拖曳排序：順序正確", names(viewer) == ["d1.md", "d2.md", "d0.md"], str(names(viewer)))
    check("拖曳排序：作用中分頁跟著移動", viewer._tab.display_name == "d0.md")
    viewer.move_tab(2, 0)

    # --- 移動（真實拖曳手勢：合成滑鼠事件掃過鄰居中心）---
    buttons = viewer.tab_bar._buttons
    src = buttons[0]
    start = src.mapToGlobal(src.rect().center())
    press = QMouseEvent(QEvent.Type.MouseButtonPress,
                        QPointF(src.rect().center()), QPointF(start),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier)
    app.sendEvent(src, press)
    target_x = buttons[1].mapToGlobal(buttons[1].rect().center()).x() + 10
    for step_x in range(start.x(), target_x, 12):
        move = QMouseEvent(QEvent.Type.MouseMove,
                           QPointF(src.mapFromGlobal(QPoint(step_x, start.y()))),
                           QPointF(step_x, start.y()),
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
        app.sendEvent(src, move)
    release = QMouseEvent(QEvent.Type.MouseButtonRelease,
                          QPointF(src.mapFromGlobal(QPoint(target_x, start.y()))),
                          QPointF(target_x, start.y()),
                          Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                          Qt.KeyboardModifier.NoModifier)
    app.sendEvent(src, release)
    pump(200)
    check("真實拖曳手勢能重排（跨過右鄰的中心）",
          names(viewer)[1] == "d0.md", str(names(viewer)))
    check("手勢重排後資料與按鈕一致",
          [b._name for b in viewer.tab_bar._buttons] == names(viewer))
    check("放開後列內的指示線收起", not viewer.tab_bar._insert_marker.isVisible())

    # 列內排序只有一條規則：游標落在被拖分頁的哪一半，就畫那一側的緣——
    # 右半畫右緣、左半畫左緣。看的是游標**此刻**相對被拖分頁的位置，不是相對
    # 按下點：往右拖到底再往回晃，一過中心就翻左緣，不會停在「你往右移過」。
    inbar = viewer.tab_bar

    def _side(sample):
        """這一筆該畫哪一側：靠左緣傳 "L"、靠右緣傳 "R"、沒顯示傳 "-"。"""
        if not sample["shown"]:
            return "-"
        if abs(sample["line"] - sample["left"]) <= 1:
            return "L"
        if abs(sample["line"] - sample["right"]) <= 1:
            return "R"
        return "?"

    def sweep(src, xs):
        """按下 src，游標依序移到 xs 這些全域 x，每一步取樣，最後放開。

        【手勢進行中絕對不要跑巢狀事件迴圈】這裡曾經每一步 pump(30)，害後面的
        測試隨機 0xC0000005 崩在 FramelessResizer——巢狀迴圈把排隊的 deleteLater
        沖出來，拖曳中途銷毀元件留下懸空指標。改成不 pump：_move_button 會自己
        activate() 版面，buttons[i].x() 當場就是對的。
        """
        y = src.mapToGlobal(src.rect().center()).y()
        app.sendEvent(src, QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(src.rect().center()),
            QPointF(src.mapToGlobal(src.rect().center())),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))
        bar_left = inbar.mapToGlobal(inbar.rect().topLeft()).x()
        bar_right = bar_left + inbar.rect().width()
        samples = []
        for raw_gx in xs:
            gx = max(bar_left + 6, min(raw_gx, bar_right - 6))
            pt = QPoint(gx, y)
            app.sendEvent(src, QMouseEvent(
                QEvent.Type.MouseMove, QPointF(src.mapFromGlobal(pt)),
                QPointF(pt), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier))
            marker = inbar._insert_marker
            strip_x = inbar._strip.mapFromGlobal(pt).x()
            samples.append({
                "slot": inbar._buttons.index(src),
                # 手勢還沒真的開始（沒超過 startDragDistance）時 _drag_button 是
                # None，那時什麼都不該畫。用它當旗標，不用「跳過第一筆」的土法。
                "dragging": inbar._drag_button is not None,
                "shown": marker.isVisibleTo(inbar),
                "line": marker.x() + marker.line_x(),
                "left": src.x(),
                "right": src.x() + src.width(),
                # 游標此刻相對被拖分頁中心：>0 在右半、<0 在左半
                "rel": strip_x - (src.x() + src.width() // 2),
            })
        app.sendEvent(src, QMouseEvent(
            QEvent.Type.MouseButtonRelease, QPointF(src.mapFromGlobal(pt)),
            QPointF(pt), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier))
        pump(200)
        return samples

    def _rule_holds(samples):
        """有顯示的每一筆，側邊都要吻合「游標落在哪一半」。中心線±2px 的模糊帶
        不計（版面剛換槽位時中心會抖一兩像素）。"""
        bad = []
        for s in samples:
            if not s["dragging"] or not s["shown"] or abs(s["rel"]) <= 2:
                continue
            want = "R" if s["rel"] > 0 else "L"
            if _side(s) != want:
                bad.append((s["slot"], s["rel"], _side(s), want))
        return bad

    src0 = inbar._buttons[0]
    base = src0.mapToGlobal(src0.rect().center()).x()

    # --- 往右拖：游標一路在被拖分頁右半 -> 一路右緣 ---
    right_samples = sweep(src0, list(range(base, base + 400, 8)))
    active_right = [s for s in right_samples if s["dragging"] and s["shown"]]
    check("往右拖：離開原位後指示線會出現",
          bool(active_right) and any(s["slot"] > 0 for s in active_right),
          str([(s["slot"], _side(s)) for s in active_right[:3]]))
    check("往右拖：游標在被拖分頁右半，指示線畫在**右**緣",
          all(_side(s) == "R" for s in active_right),
          str([(s["slot"], _side(s), s["rel"]) for s in active_right[:4]]))
    check("往右拖：跨過鄰居後指示線跟著換位置",
          len({s["slot"] for s in active_right}) > 1,
          str(sorted({s["slot"] for s in active_right})))
    check("列內排序放開後指示線收起",
          not inbar._insert_marker.isVisibleTo(inbar))

    # --- 往左拖回來：游標一路在左半 -> 一路左緣 ---
    src_now = next(b for b in inbar._buttons if b is src0)
    left_from = src_now.mapToGlobal(src_now.rect().center()).x()
    left_samples = sweep(src_now, list(range(left_from, left_from - 400, -8)))
    active_left = [s for s in left_samples if s["dragging"] and s["shown"]]
    check("往左拖：游標在被拖分頁左半，指示線畫在**左**緣",
          bool(active_left) and all(_side(s) == "L" for s in active_left),
          str([(s["slot"], _side(s), s["rel"]) for s in active_left[:4]]))

    # --- 往右拖到底再往回晃：關鍵——一過中心就翻左緣，不停在「往右移過」---
    # 這條抓的正是使用者要的：以游標當下位置判左右，而不是相對按下點。
    src_r = inbar._buttons[0]
    r_base = src_r.mapToGlobal(src_r.rect().center()).x()
    forward = list(range(r_base, r_base + 400, 8))
    backward = list(range(r_base + 400, r_base - 20, -8))
    reverse_samples = sweep(src_r, forward + backward)
    check("往右拖再往回晃：任何時刻的側邊都吻合游標落在哪一半",
          not _rule_holds(reverse_samples),
          str(_rule_holds(reverse_samples)[:4]))
    # 回晃途中一定要出現「曾經右緣、後來左緣」，才證明它真的翻過來
    active_rev = [_side(s) for s in reverse_samples if s["dragging"] and s["shown"]]
    check("往右拖再往回晃：側邊確實從右緣翻成左緣（不是一路右緣）",
          "R" in active_rev and "L" in active_rev
          and active_rev.index("L") > active_rev.index("R"),
          str(active_rev))

    # --- 在中心線附近左右晃：右半右緣、左半左緣、正中不畫 ---
    jig = inbar._buttons[1]
    jig_centre = jig.mapToGlobal(jig.rect().center())
    app.sendEvent(jig, QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(jig.rect().center()),
        QPointF(jig_centre), Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    jiggle = []
    for offset in (20, 28, 20, 0, -20, -28, -20):
        point = QPoint(jig_centre.x() + offset, jig_centre.y())
        app.sendEvent(jig, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(jig.mapFromGlobal(point)),
            QPointF(point), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))
        marker = inbar._insert_marker
        jiggle.append({
            "offset": offset,
            "slot": inbar._buttons.index(jig),
            "shown": marker.isVisibleTo(inbar),
            "line": marker.x() + marker.line_x(),
            "left": jig.x(),
            "right": jig.x() + jig.width(),
        })
    app.sendEvent(jig, QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(jig.mapFromGlobal(jig_centre)), QPointF(jig_centre),
        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier))
    pump(200)
    check("前置：中心線附近晃動全程沒有換過格子（不然測到的是別的東西）",
          len({s["slot"] for s in jiggle}) == 1,
          str(sorted({s["slot"] for s in jiggle})))
    check("游標在中心右邊：畫右緣",
          all(_side(s) == "R" for s in jiggle if s["offset"] > 0),
          str([(s["offset"], _side(s)) for s in jiggle if s["offset"] > 0]))
    check("游標在中心左邊：畫左緣",
          all(_side(s) == "L" for s in jiggle if s["offset"] < 0),
          str([(s["offset"], _side(s)) for s in jiggle if s["offset"] < 0]))
    check("游標落在正中心：仍顯示一側（拖曳中不會 flicker 成空白）",
          all(s["shown"] for s in jiggle if s["offset"] == 0),
          str([(s["offset"], _side(s)) for s in jiggle if s["offset"] == 0]))

    # --- 基準是「被拖分頁中心」，不是「按下點」 -----------------------------
    # 抓分頁左邊緣按下，再把游標移到「比按下點右、但仍在分頁中心左邊」。
    # 中心基準 -> 左緣（游標在左半）；若還用按下點基準 -> 右緣。結論相反，
    # 這條專門把「不是按下點」釘住。
    off_src = inbar._buttons[1]
    grab = QPoint(8, off_src.height() // 2)          # 靠左邊緣按下
    off_start = off_src.mapToGlobal(grab)
    app.sendEvent(off_src, QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(grab), QPointF(off_start),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier))
    off_to = QPoint(off_start.x() + 24, off_start.y())
    app.sendEvent(off_src, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(off_src.mapFromGlobal(off_to)),
        QPointF(off_to), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier))
    off_marker = inbar._insert_marker
    off_slot = inbar._buttons.index(off_src)
    off_shown = off_marker.isVisibleTo(inbar)
    off_line = off_marker.x() + off_marker.line_x()
    off_left = off_src.x()
    off_right = off_src.x() + off_src.width()
    off_centre_x = off_src.mapToGlobal(off_src.rect().center()).x()
    app.sendEvent(off_src, QMouseEvent(
        QEvent.Type.MouseButtonRelease, QPointF(off_src.mapFromGlobal(off_to)),
        QPointF(off_to), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier))
    pump(200)
    check("前置：這一步沒有換格子，而且游標還在分頁中心的左邊",
          off_slot == 1 and off_to.x() < off_centre_x,
          f"格子 {off_slot}，游標 {off_to.x()} vs 中心 {off_centre_x}")
    check("基準是被拖分頁中心（抓左緣往右移到中心左側 -> 仍是左緣）",
          off_shown and abs(off_line - off_left) <= 1,
          f"線 {off_line}，左緣 {off_left}，右緣 {off_right}，顯示={off_shown}")

    # 上面三段拖曳把順序打亂了，後面的拆分／合併測試預期 d0, d1, d2。
    for wanted, name in enumerate(sorted(names(viewer))):
        viewer.move_tab(names(viewer).index(name), wanted)
        pump(80)
    viewer.activate_tab(0)
    pump(150)
    check("前置：拖曳測試後順序已復原成 d0, d1, d2",
          names(viewer) == ["d0.md", "d1.md", "d2.md"], str(names(viewer)))

    # 容忍帶（列外 48px 內）仍會繼續重排，但線不能再畫在自己身上——
    # 那時游標可能正停在別的視窗的分頁列上，兩條線同時亮就分不清會插到哪。
    src3 = inbar._buttons[0]
    start3 = src3.mapToGlobal(src3.rect().center())
    app.sendEvent(src3, QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(src3.rect().center()),
        QPointF(start3), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier))
    below = QPoint(start3.x() + 30, start3.y() + config.TAB_HEIGHT)
    for point in (QPoint(start3.x() + 10, start3.y()), below):
        app.sendEvent(src3, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(src3.mapFromGlobal(point)),
            QPointF(point), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))
    check("游標離開本列（仍在容忍帶內）時，自己的線收起",
          not inbar._insert_marker.isVisible())
    app.sendEvent(src3, QMouseEvent(
        QEvent.Type.MouseButtonRelease, QPointF(src3.mapFromGlobal(below)),
        QPointF(below), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier))
    pump(200)
    viewer.move_tab(names(viewer).index("d0.md"), 0)
    viewer.activate_tab(0)
    pump(150)
    viewer.move_tab(names(viewer).index("d0.md"), 0)
    viewer.activate_tab(0)
    pump(150)

    # --- 拆分 ---
    empty_spot = QPoint(1100, 700)   # 視窗都在左上，這裡保證是空白
    viewer._on_tab_detached(1, empty_spot)
    pump(400)
    check("拆分：多出一個視窗", len(manager.windows()) == 2, str(len(manager.windows())))
    others = [w for w in manager.windows() if w is not viewer]
    if not others:
        check("拆分失敗，後續合併測試跳過", False)
        _settings_handle().clear()
        return
    new_window = others[0]
    check("拆分：新視窗只有拆出去的那個分頁", names(new_window) == ["d1.md"], str(names(new_window)))
    check("拆分：內容直接搬移（不重讀檔）", "內容 1" in new_window.browser.toPlainText())
    # 拆分後兩邊滑鼠移動都要存活（縮放器殘留快照的教訓）
    for w in (viewer, new_window):
        g = w.frameGeometry()
        gp = QPointF(float(g.center().x()), float(g.center().y()))
        ev = QMouseEvent(QEvent.Type.MouseMove, w.mapFromGlobal(gp.toPoint()).toPointF(),
                         gp, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                         Qt.KeyboardModifier.NoModifier)
        app.sendEvent(w, ev)
    check("拆分後兩邊滑鼠移動存活", True)

    # --- 合併 ---
    x, y, width, height = viewer.tab_bar.global_drop_rect()
    drop = QPoint(x + 10, y + height // 2)
    hit = manager.drop_target_at(drop, exclude=new_window)
    check("合併：命中測試找到目標視窗與插入位置",
          hit is not None and hit[0] is viewer and hit[1] == 0, str(hit))

    # 插入位置指示線：徽章說「合併」但不說插在哪，這條線補上落點。
    # 它與實際落點共用同一個 drop_target_at 結果，不會說一套做一套。
    marker = viewer.tab_bar._insert_marker
    check("平常插入指示線是隱藏的", not marker.isVisible())
    intent = new_window._drag_intent_at(drop, False)
    check("拖到目標分頁列時預告為合併", intent == "merge", intent)
    check("目標視窗顯示插入指示線", marker.isVisible())
    check("來源視窗不顯示插入指示線",
          not new_window.tab_bar._insert_marker.isVisible())
    first_button = viewer.tab_bar._buttons[0]
    check("指示線的線心對準那條縫（第一個分頁左緣）",
          abs(marker.x() + marker.line_x() - first_button.x()) <= 1,
          f"線心 {marker.x() + marker.line_x()} vs 縫 {first_button.x()}")
    check("容器比線寬，才放得下三角帽",
          marker.width() > config.TAB_INSERT_MARKER_WIDTH,
          f"{marker.width()} vs {config.TAB_INSERT_MARKER_WIDTH}")

    # 【這條抓的是「有樣式規則但畫不出來」】指示線曾經只寫在拖曳幽靈的那份
    # QSS 裡（幽靈是獨立頂層視窗，自己套一份），主視窗的子元件吃不到，
    # isVisible() 一路是 True 卻一個像素都沒畫。只看 isVisible 的檢查全綠。
    # 量的是指示線那一欄「每一列有多寬」。這樣線、上帽、下帽三者可以各自被
    # 單獨打破：少了線中間那列會歸零，少了帽子該端就縮成線寬。
    # 只掃指示線自己的 x 範圍——作用中的分頁有一條 2px 的強調色上框，
    # 掃整列的話上面那列永遠是滿的。
    def marker_row_widths(window):
        bar = window.tab_bar
        block = bar._insert_marker
        want = _styles.palette(bar._theme)["accent"].lower()
        bar.show_insert_marker(1)
        pump(150)
        image = bar._strip.grab().toImage()
        bar.hide_insert_marker()
        # grab() 回傳裝置像素，換算回邏輯寬度才能跟線寬比
        dpr = image.width() / max(1, bar._strip.width())
        left = max(0, int(block.x() * dpr))
        right = min(image.width(), int((block.x() + block.width()) * dpr))

        def width_at(logical_y):
            y = min(image.height() - 1, max(0, int(logical_y * dpr)))
            hits = sum(
                1
                for x in range(left, right)
                if image.pixelColor(x, y).name() == want
            )
            return hits / dpr

        # 帽子掃一段列取最寬，不押單一列：三角形落在整數像素網格上，
        # 每一列「純強調色」的核心寬度會隨 DPR 跳動——實機縮放下 y=4 夠寬，
        # offscreen 的 DPR=1 同一列只剩 4px，差 1px 就紅。取帶內最寬後兩種
        # 平台都穩，而帽子沒畫出來時整段仍只有線寬，照樣抓得到。
        # 上帽從 y=3 起，避開作用中分頁那條 2px 的強調色上框。
        top = max(width_at(y) for y in range(3, 8))
        bottom = max(width_at(config.TAB_HEIGHT - y) for y in range(3, 8))
        return top, width_at(config.TAB_HEIGHT // 2), bottom

    line_width = config.TAB_INSERT_MARKER_WIDTH
    top_w, mid_w, bottom_w = marker_row_widths(viewer)
    check("線真的畫得出來（不是只有 isVisible 為真）",
          abs(mid_w - line_width) <= 1,
          f"中間那列寬 {mid_w:.1f}，線寬應為 {line_width}")
    check("上面有三角帽（那一列比線寬）",
          top_w > mid_w + 1, f"上 {top_w:.1f} vs 中 {mid_w:.1f}")
    check("下面有三角帽（那一列比線寬）",
          bottom_w > mid_w + 1, f"下 {bottom_w:.1f} vs 中 {mid_w:.1f}")
    check("整塊沒有超出容器寬度",
          max(top_w, mid_w, bottom_w) <= marker.width(),
          f"{max(top_w, mid_w, bottom_w):.1f} vs {marker.width()}")
    before_theme = viewer.tab_bar._theme
    viewer.apply_theme("light" if before_theme == "dark" else "dark")
    pump(200)
    top2, mid2, bottom2 = marker_row_widths(viewer)
    check("換主題後線和兩個三角帽都改用新主題的強調色",
          abs(mid2 - line_width) <= 1 and top2 > mid2 + 1 and bottom2 > mid2 + 1,
          f"上 {top2:.1f} 中 {mid2:.1f} 下 {bottom2:.1f}")
    viewer.apply_theme(before_theme)
    pump(200)
    new_window._drag_intent_at(QPoint(1500, 950), True)
    check("游標離開目標後指示線收起", not marker.isVisible())
    # 拖曳被取消（分頁列重建、Esc 等）也不能留下殘影
    new_window._drag_intent_at(drop, False)
    new_window._clear_insert_markers()
    check("取消拖曳後所有視窗的指示線都清掉", not marker.isVisible())

    new_window._on_tab_detached(0, drop)
    pump(400)
    check("合併：分頁插到目標視窗最前面", names(viewer) == ["d1.md", "d0.md", "d2.md"],
          str(names(viewer)))
    check("合併：切換到搬來的分頁", viewer._tab.display_name == "d1.md")
    check("合併：空掉的來源視窗自動關閉", len(manager.windows()) == 1,
          str(len(manager.windows())))

    # --- 單一分頁拖到真正的空白處：不動作 ---
    viewer.move(80, 80)
    while viewer.tab_count() > 1:
        viewer.close_tab_at(viewer.tab_count() - 1)
        pump(120)
    viewer._on_tab_detached(0, empty_spot)
    pump(250)
    check("單一分頁拖到空白處不拆分（等同拖整個視窗）",
          len(manager.windows()) == 1 and viewer.tab_count() == 1)

    viewer.close()
    pump(300)

    # =====================================================================
    # 對抗式審查抓出的回歸（每一項都真的發生過）
    # =====================================================================
    def settings():
        return _settings_handle()

    settings().clear()
    settings().setValue(config.KEY_RESTORE_TABS, True)
    settings().setValue(config.KEY_OPEN_TABS, docs[:2])
    settings().setValue(config.KEY_ACTIVE_TAB, 0)
    settings().sync()

    manager2 = WindowManager()
    main_win = manager2.create_window(None)
    pump(400)
    check("開啟還原設定時第一個視窗照常還原", main_win.tab_count() == 2)
    main_win.move(80, 80)
    main_win.open_path(docs[2], new_tab=True)
    pump(300)

    # 拆分建立的視窗曾把上次 session 的殼分頁整批復活塞進來
    main_win._on_tab_detached(2, QPoint(1200, 700))
    pump(400)
    torn = [w for w in manager2.windows() if w is not main_win][0]
    check("拆出的視窗只含被拖的分頁（不復活舊 session）",
          torn.tab_count() == 1 and torn._tabs[0].display_name == "d2.md",
          str([t.display_name for t in torn._tabs]))
    check("即使上次最大化關閉，拆出的視窗也不最大化", not torn.isMaximized())

    # 合併走最後一個分頁：空視窗的 closeEvent 曾在 _save_session 裡
    # IndexError（Qt 虛擬函式內＝行程中止），或把空清單寫進 session
    saved_before = settings().value(config.KEY_OPEN_TABS)
    x, y, _w, h = main_win.tab_bar.global_drop_rect()
    torn._on_tab_detached(0, QPoint(x + 10, y + h // 2))
    pump(500)
    check("合併走最後一個分頁：空視窗關閉不崩潰", len(manager2.windows()) == 1)
    check("空視窗關閉不清空已存的 session",
          settings().value(config.KEY_OPEN_TABS) == saved_before)

    # 閱讀位置要跟著分頁走（adopt 的重新渲染曾把捲軸打回頂端）
    long_doc = os.path.join(tmp, "long.md")
    with open(long_doc, "w", encoding="utf-8") as handle:
        handle.write("# 長文\n\n" + "\n\n".join(f"段落 {i}" for i in range(200)))
    main_win.open_path(long_doc, new_tab=True)
    pump(400)
    bar = main_win.browser.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    pump(200)
    ratio_before = main_win._tab.scroll_ratio()
    main_win._on_tab_detached(main_win._active, QPoint(1200, 700))
    pump(600)
    moved_win = [w for w in manager2.windows() if w is not main_win][0]
    ratio_after = moved_win._tabs[0].scroll_ratio()
    check("拆分後閱讀位置保留",
          abs(ratio_after - ratio_before) < 0.1,
          f"{ratio_before:.2f} -> {ratio_after:.2f}")

    # 搬走的閱讀區曾殘留「來源視窗」的縮放事件過濾器：兩窗重疊時，
    # 游標在新視窗內會讓舊視窗跳出縮放游標、按下去縮放到舊視窗
    from PyQt6.QtWidgets import QApplication as _QApp
    geometry = main_win.frameGeometry()
    moved_win.move(geometry.right() - 200, geometry.top() + 100)
    pump(300)
    viewport = moved_win._tabs[0].browser.viewport()
    probe = QPointF(float(geometry.right() - 2), float(geometry.top() + 200))
    hover = QMouseEvent(QEvent.Type.MouseMove,
                        viewport.mapFromGlobal(probe.toPoint()).toPointF(), probe,
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier)
    app.sendEvent(viewport, hover)
    pump(100)
    check("搬走的閱讀區不再觸發來源視窗的縮放游標",
          _QApp.overrideCursor() is None)

    for w in manager2.windows():
        w.close()
    pump(400)

    # =====================================================================
    # 實際使用回饋的回歸（2026-08-27）
    # =====================================================================
    def gesture_drag(button, points):
        """在 button 上合成 按下 -> 逐點移動 -> 在最後一點放開。"""
        start_pos = button.mapToGlobal(button.rect().center())
        app.sendEvent(button, QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(button.rect().center()),
            QPointF(start_pos), Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        for gp in points:
            app.sendEvent(button, QMouseEvent(
                QEvent.Type.MouseMove, QPointF(button.mapFromGlobal(gp)),
                QPointF(gp), Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            app.processEvents()
        end = points[-1]
        app.sendEvent(button, QMouseEvent(
            QEvent.Type.MouseButtonRelease, QPointF(button.mapFromGlobal(end)),
            QPointF(end), Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))

    _settings_handle().clear()
    manager3 = WindowManager()
    solo = manager3.create_window(docs[0])
    solo.move(80, 80)
    pump(400)
    # 回報 2：單開一個 .md 沒有分頁可拖 -> 分頁列永遠顯示
    check("單開一個檔也有分頁列可拖", solo.tab_bar.isVisible()
          and len(solo.tab_bar._buttons) == 1)

    # 回報 3：兩窗相鄰（間距 20px < 容忍帶 48px）、分頁列同高，橫向拖過去
    # 放開在對方分頁列上。舊版撕下判定只看垂直、且放開點不重新判定，
    # 這個幾何下 torn 永遠是 False，放開什麼都不做。
    #
    # 建 neighbor 前再清一次工作階段：前段那些延遲關閉的視窗會在上面的
    # pump 期間把 session 寫回登錄檔，neighbor 建構時吃到還原分頁的話，
    # 這條會以「tabs=4」的樣子偽紅（實測 11 輪出現過 1 次）。
    _settings_handle().clear()
    neighbor = manager3.create_window(docs[1])
    pump(400)
    neighbor.move(solo.frameGeometry().right() + 20, 80)
    pump(300)
    grab_btn = solo.tab_bar._buttons[0]
    grab_start = grab_btn.mapToGlobal(grab_btn.rect().center())
    nx, ny, nw, nh = neighbor.tab_bar.global_drop_rect()
    drop_end = QPoint(nx + 40, grab_start.y())
    gesture_drag(grab_btn,
                 [QPoint(x, grab_start.y())
                  for x in range(grab_start.x(), drop_end.x(), 20)] + [drop_end])
    pump(500)
    check("相鄰視窗橫向拖曳（容忍帶內）能合併",
          neighbor.tab_count() == 2 and len(manager3.windows()) == 1,
          f"tabs={neighbor.tab_count()} windows={len(manager3.windows())}")

    # 回報 1：撕下期間要有幽靈分頁跟著游標
    neighbor.activate_tab(0)
    pump(200)
    tear_btn = neighbor.tab_bar._buttons[0]
    tear_start = tear_btn.mapToGlobal(tear_btn.rect().center())
    app.sendEvent(tear_btn, QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(tear_btn.rect().center()),
        QPointF(tear_start), Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    ghost_seen = False
    badge_texts: set[str] = set()
    for i in range(1, 11):
        gp = QPoint(tear_start.x() + i * 10, tear_start.y() + i * 30)
        app.sendEvent(tear_btn, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(tear_btn.mapFromGlobal(gp)),
            QPointF(gp), Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        app.processEvents()
        ghost = neighbor.tab_bar._ghost
        if ghost is not None and ghost.isVisible():
            ghost_seen = True
            badge_texts.add(ghost._badge.text())
    far = QPoint(tear_start.x() + 100, tear_start.y() + 300)
    app.sendEvent(tear_btn, QMouseEvent(
        QEvent.Type.MouseButtonRelease, QPointF(tear_btn.mapFromGlobal(far)),
        QPointF(far), Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    pump(500)
    from PyQt6.QtWidgets import QApplication as _QAppG
    check("撕下期間幽靈分頁跟著游標", ghost_seen)
    # 幽靈下方的徽章要預告放開的結果；拖向遠處空白的路徑上應出現「拆分」
    from app import language

    check("徽章預告下一步（拆分為新視窗）",
          language.t("tab.drag.detach") in badge_texts, str(badge_texts))
    check("放開後幽靈與覆蓋游標清乾淨",
          neighbor.tab_bar._ghost is None and _QAppG.overrideCursor() is None)
    check("拖到遠處仍能拆分", len(manager3.windows()) == 2)

    # 手滑：超出分頁列一點點（容忍帶內、游標下沒有其他視窗）不噴新視窗
    stray = [w for w in manager3.windows() if w is not neighbor][0]
    stray.move(80, 620)
    pump(200)
    neighbor.open_path(docs[2], new_tab=True)
    pump(300)
    state_before = (neighbor.tab_count(), len(manager3.windows()))
    slip_btn = neighbor.tab_bar._buttons[0]
    slip_start = slip_btn.mapToGlobal(slip_btn.rect().center())
    bar_bottom = neighbor.tab_bar.mapToGlobal(
        neighbor.tab_bar.rect().bottomLeft()).y()
    gesture_drag(slip_btn, [QPoint(slip_start.x() + 40, slip_start.y()),
                            QPoint(slip_start.x(), bar_bottom + 20)])
    pump(400)
    check("手滑超出一點點（容忍帶內、無目標）不噴出新視窗",
          (neighbor.tab_count(), len(manager3.windows())) == state_before)

    for w in manager3.windows():
        w.close()
    pump(400)

    # =====================================================================
    # 幽靈相對抓取位置跟隨（2026-08-27）
    # =====================================================================
    # 舊行為是固定偏移（游標 +12,+12），抓在分頁哪裡都一樣；改成「按下時抓的
    # 那一點永遠在游標底下」（瀏覽器行為）。副作用是幽靈從此蓋住游標，合併的
    # 命中測試不能再用 QApplication.topLevelAt——最後那組測試就是在守這件事。
    from PyQt6.QtCore import QRect

    from app import window_manager as _wm

    def press_at(button, local: QPoint) -> QPoint:
        """在 button 的區域座標 local 按下，回傳對應的全域點。

        直接 sendEvent 給 button（沿用本區塊既有手勢的作法），因此不經過
        命中測試——關閉鈕不會把事件吃掉，可以測到靠近右緣的抓取點。
        """
        gp = button.mapToGlobal(local)
        app.sendEvent(button, QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(local), QPointF(gp),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))
        app.processEvents()
        return gp

    def move_to(button, gp: QPoint) -> None:
        app.sendEvent(button, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(button.mapFromGlobal(gp)), QPointF(gp),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))
        app.processEvents()

    def release_at(button, gp: QPoint) -> None:
        app.sendEvent(button, QMouseEvent(
            QEvent.Type.MouseButtonRelease, QPointF(button.mapFromGlobal(gp)),
            QPointF(gp), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier))
        app.processEvents()

    _settings_handle().clear()
    manager4 = WindowManager()
    host = manager4.create_window(docs[0])
    host.move(120, 120)
    host.open_path(docs[1], new_tab=True)
    pump(400)
    host.activate_tab(0)
    pump(200)

    bar = host.tab_bar
    btn = bar._buttons[0]
    bar_bottom = bar.mapToGlobal(bar.rect().bottomLeft()).y()

    def tear_and_measure(local: QPoint, drop_y_offset: int):
        """在 local 按下、往下拖出分頁列，回傳 (幽靈, 落點, 抓取點)。

        至少走三步：第一步才跨過 startDragDistance 進入拖曳，第二步之後
        幽靈才會被建立。全部走完再量，避免量到還沒定位的那一幀。
        """
        start = press_at(btn, local)
        end = QPoint(start.x() + 30, bar_bottom + drop_y_offset)
        for step in (1, 2, 3):
            move_to(btn, QPoint(
                start.x() + 10 * step,
                start.y() + (end.y() - start.y()) * step // 3,
            ))
        move_to(btn, end)
        return bar._ghost, end, local

    # --- 抓在左上角 ---------------------------------------------------------
    ghost, end, local = tear_and_measure(QPoint(5, 5), 200)
    check("撕下後幽靈存在且可見", ghost is not None and ghost.isVisible())
    delta_a = None
    if ghost is not None:
        top_left = ghost.frameGeometry().topLeft()
        want = end - local
        delta_a = top_left - end   # 幽靈相對游標的偏移，供第二段做差分比對
        # 容許 1px：邏輯座標經由 dpr 換算成原生像素再換回來會有捨入
        check("抓在 (5,5)：幽靈左上角＝游標−抓取點",
              abs(top_left.x() - want.x()) <= 1 and abs(top_left.y() - want.y()) <= 1,
              f"got={top_left} want={want}")
        check("游標真的落在幽靈內（相對跟隨的必然結果）",
              ghost.frameGeometry().contains(end), str(ghost.frameGeometry()))
        check("縮影左上角＝幽靈左上角（相對跟隨的前提）",
              ghost._snapshot.pos() == QPoint(0, 0), str(ghost._snapshot.pos()))
    release_at(btn, QPoint(end.x(), bar.mapToGlobal(bar.rect().center()).y()))
    pump(300)

    # --- 抓在右下角：定點偏移下這兩組會量到一樣的偏移，相對跟隨才會不同 -----
    host.activate_tab(0)
    pump(200)
    btn = bar._buttons[0]
    corner = QPoint(btn.width() - 6, btn.height() - 6)
    # 這個點目前離關閉鈕的下緣還有 2px。分頁或圖示的尺寸一改就可能壓上去，
    # 屆時真人按這裡是按到關閉鈕、拖曳根本不會開始，而測試用 sendEvent 繞過
    # 命中測試照樣綠——先用這條把「測試情境仍然真實」釘住。
    check("前置：右下角抓取點沒有壓在關閉鈕上（真人按得到）",
          not btn._close.geometry().contains(corner),
          f"corner={corner} close={btn._close.geometry()}")
    ghost, end, local = tear_and_measure(corner, 200)
    check("右下角撕下後幽靈存在且可見", ghost is not None and ghost.isVisible())
    if ghost is not None:
        top_left = ghost.frameGeometry().topLeft()
        want = end - local
        check("抓在右下角：幽靈左上角＝游標−抓取點",
              abs(top_left.x() - want.x()) <= 1 and abs(top_left.y() - want.y()) <= 1,
              f"got={top_left} want={want} local={local}")
        # 差分比對：兩段「幽靈相對游標的偏移」之差必須等於抓取點之差。
        # 定點偏移（不管偏多少）會讓兩段偏移相同而在這裡紅——這才是
        # 「抓哪裡就從哪裡拖」的可證版本。
        if delta_a is not None:
            delta_b = top_left - end
            diff = delta_a - delta_b
            expect = corner - QPoint(5, 5)
            check("兩段偏移之差＝抓取點之差（定點偏移在此必紅）",
                  abs(diff.x() - expect.x()) <= 2 and abs(diff.y() - expect.y()) <= 2,
                  f"diff={diff} expect={expect}")

        # 徽章換文案會 adjustSize；縮影原點不能跟著跑。set_intent 對相同 intent
        # 會早退不重算，所以要先短再長，否則這個前置條件會靜默失效。
        ghost.set_intent("none")
        app.processEvents()
        narrow = ghost._badge.width()
        ghost.set_intent("detach")
        app.processEvents()
        wide = ghost._badge.width()
        check("徽章文案變長後寬度確實變過（前置條件）", wide > narrow,
              f"none={narrow} detach={wide}")
        # 與變寬前「同一次拖曳、同一套捨入」的量測值比，理應完全相等；
        # 拿 end-local 比會把捨入誤差混進來，兩種容差標準並存誰也說不清
        ghost.follow(end)
        check("徽章變寬後相對位置不變",
              ghost._snapshot.pos() == QPoint(0, 0)
              and ghost.frameGeometry().topLeft() == top_left,
              f"snap={ghost._snapshot.pos()} tl={ghost.frameGeometry().topLeft()}")
    release_at(btn, QPoint(end.x(), bar.mapToGlobal(bar.rect().center()).y()))
    pump(300)

    # --- 免手勢的單元式檢查：夾值與窄縮影 ------------------------------------
    from app.tab_bar import DragGhost as _DragGhost

    # 夾值：抓取點是按下當下量的、縮影是之後才 grab 的，中間分頁寬度變過的話
    # 抓取點可能超出縮影——沒夾住的話幽靈會整個飛到游標外面去。
    probe_pt = QPoint(600, 400)
    wild = _DragGhost(btn.grab(), host._theme, QPoint(9999, 9999))
    wild.set_intent("none")
    wild.follow(probe_pt)
    check("超出縮影的抓取點被夾回矩形內（游標仍在幽靈裡）",
          wild.frameGeometry().contains(probe_pt), str(wild.frameGeometry()))
    wild.deleteLater()
    # 窄縮影：縮影比徽章窄時（TAB_MIN_WIDTH=92 < 「拆分為新視窗」徽章約 94），
    # AlignHCenter 才真的會把縮影推離 (0,0)——寬縮影下那兩條原點檢查是常綠的
    narrow_pix = btn.grab().copy(0, 0, 60, btn.height())
    narrow_ghost = _DragGhost(narrow_pix, host._theme, QPoint(0, 0))
    narrow_ghost.set_intent("detach")
    app.processEvents()
    check("縮影比徽章窄時仍貼齊左上角（AlignLeft 的真正考驗）",
          narrow_ghost._snapshot.pos() == QPoint(0, 0),
          str(narrow_ghost._snapshot.pos()))
    narrow_ghost.deleteLater()

    # --- 守門：游標壓在幽靈上時，命中測試仍要答出底下真正的視窗 -------------
    # 把另一個視窗整個塞到 host 底下，讓它的分頁列落在 host 的內容區裡。
    # 只改 follow()、不改命中測試的話，topLevelAt 會回傳幽靈 -> 堆疊判定失效
    # -> 退回幾何掃描 -> 找到那個被完全遮住的視窗，分頁就併進使用者看不見的
    # 地方。這一條就是逼出配套修正的那條。
    under = manager4.create_window(docs[2])
    host_geo = host.frameGeometry()
    under.move(host_geo.left() + 30, host_geo.top() + 240)
    pump(400)
    host.raise_()
    host.activateWindow()
    # 從背景行程（agent、排程）跑時 raise_ 沒有前景權，視窗疊不上去，
    # WindowFromPoint 會答出蓋在上面的「別的行程」的視窗——守門兩條會以
    # 機制回歸的樣子偽紅。用專案現成的 AttachThreadInput 繞過前景鎖。
    from app import win32 as _win32

    _win32.force_foreground(int(host.winId()))
    pump(400)          # Windows 的 z-order 變更不是同步反映到 WindowFromPoint

    ux, uy, uw, uh = under.tab_bar.global_drop_rect()
    probe = QPoint(ux + 40, uy + uh // 2)
    # 不用放置區矩形驗 probe——probe 就是拿同一個矩形造的，那是恆真式；
    # 改驗它落在 under 的框架內（放置區含容忍帶，可能超出框架）
    check("守門前置：探測點落在底下視窗的框架內",
          under.frameGeometry().contains(probe),
          f"probe={probe} under={under.frameGeometry()}")
    check("守門前置：探測點同時落在來源視窗的框架內",
          host.frameGeometry().contains(probe),
          f"probe={probe} host={host.frameGeometry()}")

    # 環境前置：此刻幽靈還不存在，這條紅只可能是桌面環境——探測點被別的
    # 視窗（含另一份併行測試）蓋住、或無前景權——不是機制回歸。
    # 紅的話守門三條直接略過，免得跟著紅誤導成命中測試壞了。
    # 這一組問的是原生 WindowFromPoint 的 z-order，offscreen 整組僅實機。
    if onscreen_only("守門前置＋幽靈命中測試（查原生 z-order 的那八條）"):
        env_ok = _wm.top_level_widget_at(probe) is host
        check("守門前置：host 是探測點的最上層（紅＝環境遮擋，非機制回歸）",
              env_ok, type(_wm.top_level_widget_at(probe)).__name__)
    else:
        env_ok = False
    if env_ok:
        host.activate_tab(0)
        pump(200)
        btn = bar._buttons[0]
        start = press_at(btn, QPoint(8, 8))
        for step in (1, 2, 3):
            move_to(btn, QPoint(
                start.x() + (probe.x() - start.x()) * step // 3,
                start.y() + (probe.y() - start.y()) * step // 3,
            ))
        move_to(btn, probe)
        ghost = bar._ghost
        check("守門前置：幽靈確實蓋住探測點",
              ghost is not None and ghost.isVisible()
              and ghost.frameGeometry().contains(probe),
              str(ghost.frameGeometry()) if ghost is not None else "無幽靈")
        top_now = _wm.top_level_widget_at(probe)
        check("命中測試穿過幽靈，答出的是自家視窗而不是 DragGhost",
              top_now is host or top_now is under, type(top_now).__name__)
        # 以前這裡斷言「放在自己視窗上＝拆分」。現在來源本體蓋住 under 的
        # 分頁列要看穿：命中的是 under（真實 z-order 由 win32.window_stack_at
        # 走出來，這條就是它的實機驗證）。移動事件一路上 _drag_intent_at 已經
        # 把被蓋住的 under 疊上來了，下一條驗的就是那個 raise 真的生效。
        info = manager4.drop_target_info_at(probe, exclude=host)
        check("游標落在幽靈內、來源本體蓋住 under 的分頁列：看穿命中 under",
              info is not None and info[0] is under, repr(info))
        pump(300)
        check("被蓋住的目標被疊上來：此刻探測點的最上層是 under（原生 z-order）",
              _wm.top_level_widget_at(probe) is under,
              type(_wm.top_level_widget_at(probe)).__name__)
        release_at(btn, QPoint(start.x(), bar.mapToGlobal(bar.rect().center()).y()))
        pump(400)
        check("拖曳結束（放開在自己列上）：來源疊回最上層",
              _wm.top_level_widget_at(probe) is host,
              type(_wm.top_level_widget_at(probe)).__name__)

        # 釘選置頂的來源蓋住目標：raise_ 疊不過去，改暫時置頂目標；結束還原。
        # 直接用 win32 設置頂（不走標題列的釘選鈕，host 自己的旗標維持 False）。
        _win32.set_topmost(int(host.winId()), True)
        pump(200)
        host.activate_tab(0)
        pump(200)
        btn = bar._buttons[0]
        start = press_at(btn, QPoint(8, 8))
        for step in (1, 2, 3):
            move_to(btn, QPoint(
                start.x() + (probe.x() - start.x()) * step // 3,
                start.y() + (probe.y() - start.y()) * step // 3,
            ))
        move_to(btn, probe)
        pump(300)
        check("釘選置頂的來源蓋住目標：目標被暫時置頂，探測點的最上層是 under",
              _win32.is_topmost(int(under.winId()))
              and _wm.top_level_widget_at(probe) is under,
              f"topmost={_win32.is_topmost(int(under.winId()))} "
              f"top={type(_wm.top_level_widget_at(probe)).__name__}")
        release_at(btn, QPoint(start.x(), bar.mapToGlobal(bar.rect().center()).y()))
        pump(400)
        check("拖曳結束：目標的置頂還原（本來沒釘選）、來源仍置頂",
              not _win32.is_topmost(int(under.winId()))
              and _win32.is_topmost(int(host.winId())),
              f"under={_win32.is_topmost(int(under.winId()))} "
              f"host={_win32.is_topmost(int(host.winId()))}")
        _win32.set_topmost(int(host.winId()), False)
        pump(200)
    elif not _offscreen():
        print("    [略過] 桌面環境遮住探測點，守門三條未執行")

    # --- 對照組：底下的視窗露出來時，合併照樣要成立 -------------------------
    under.move(host_geo.right() + 20, host_geo.top())
    pump(400)
    ux, uy, uw, uh = under.tab_bar.global_drop_rect()
    exposed = QPoint(ux + 40, uy + uh // 2)
    check("對照組前置：探測點已不在來源視窗框架內",
          not host.frameGeometry().contains(exposed))
    check("對照組：目標視窗露出來時仍判定為合併",
          (manager4.drop_target_at(exposed, exclude=host) or (None,))[0] is under,
          repr(manager4.drop_target_at(exposed, exclude=host)))

    # --- 座標換算健檢 -------------------------------------------------------
    # 命中測試把邏輯座標換成原生像素才能問 WindowFromPoint。換錯的話上面兩條
    # 會一起紅，這條負責指出是換算壞了、還是命中測試壞了。
    # 注意：單螢幕機器上原點是 (0,0)，「每螢幕原點守恆」與「天真全域乘 dpr」
    # 輸出相同，這條只驗得到縮放係數；多螢幕的原點項只有多螢幕機器驗得到。
    if onscreen_only("邏輯座標換算與 GetCursorPos 一致（每軸誤差 ≤2px）"):
        import ctypes as _ctypes
        from ctypes import wintypes as _wintypes

        from PyQt6.QtGui import QCursor as _QCursor

        _u32 = _ctypes.windll.user32
        _u32.GetCursorPos.argtypes = [_ctypes.POINTER(_wintypes.POINT)]
        _u32.GetCursorPos.restype = _wintypes.BOOL
        _pt = _wintypes.POINT()
        _u32.GetCursorPos(_ctypes.byref(_pt))
        _converted = _wm._native_point(_QCursor.pos())
        check("邏輯座標換算與 GetCursorPos 一致（每軸誤差 ≤2px）",
              _converted is not None
              and abs(_converted[0] - _pt.x) <= 2
              and abs(_converted[1] - _pt.y) <= 2,
              f"converted={_converted} native={(_pt.x, _pt.y)}")

    # --- 指示線殘留：拖去 B 畫了線、拖回自己列上放開 -------------------------
    # 兩窗並排、列同高時，滑鼠可以一步從 B 的列跳回本列，中間點永遠不會落在
    # 兩列之外——清線的機會不存在。少了「回到本列也探一次」與 drag_ended
    # 收斂，B 的 accent 線會殘留到下一次拖曳。
    under.move(host_geo.right() + 20, host_geo.top())
    pump(300)
    host.activate_tab(0)
    pump(200)
    btn = bar._buttons[0]
    ux, uy, uw, uh = under.tab_bar.global_drop_rect()
    on_b = QPoint(ux + 40, uy + uh // 2)
    start = press_at(btn, QPoint(10, 10))
    for step in (1, 2, 3):
        move_to(btn, QPoint(
            start.x() + (on_b.x() - start.x()) * step // 3,
            start.y() + (on_b.y() - start.y()) * step // 3,
        ))
    move_to(btn, on_b)
    check("前置：拖到 B 的列上時 B 顯示插入指示線",
          under.tab_bar._insert_marker.isVisible())
    back_home = bar.mapToGlobal(bar.rect().center())
    move_to(btn, back_home)     # 一步跳回本列（並排視窗的真實事件步幅）
    check("拖回本列時 B 的指示線即刻收起",
          not under.tab_bar._insert_marker.isVisible())
    release_at(btn, back_home)
    pump(300)
    check("放開後 B 的指示線沒有殘留",
          not under.tab_bar._insert_marker.isVisible())

    # --- 拖曳中換主題：幽靈不能死，手勢要活下來 -----------------------------
    host.activate_tab(0)
    pump(200)
    btn = bar._buttons[0]
    start = press_at(btn, QPoint(10, 10))
    away = QPoint(start.x() + 40, bar.mapToGlobal(bar.rect().bottomLeft()).y() + 200)
    for step in (1, 2, 3):
        move_to(btn, QPoint(
            start.x() + 10 * step,
            start.y() + (away.y() - start.y()) * step // 3,
        ))
    move_to(btn, away)
    other = "light" if host._theme == "dark" else "dark"
    original = host._theme
    host.apply_theme(other)
    app.processEvents()
    ghost = bar._ghost
    check("拖曳中換主題：幽靈仍在且可見", ghost is not None and ghost.isVisible())
    if ghost is not None:
        before = ghost.frameGeometry().topLeft()
        ghost.follow(away)
        check("拖曳中換主題：相對跟隨不受影響",
              ghost.frameGeometry().topLeft() == before)
    host.apply_theme(original)
    release_at(btn, QPoint(away.x(), bar.mapToGlobal(bar.rect().center()).y()))
    pump(300)

    # --- 拖曳中關窗：全域游標與幽靈不能殘留 ---------------------------------
    # 中鍵按在被拖的分頁上、或拖曳中 Ctrl+W，都會在放開事件之前把視窗關掉。
    # 少了 closeEvent 的 cancel_active_drag，全域拖曳游標永遠不會還原、
    # 無父件的置頂幽靈會掛在畫面上等世代 GC。
    from PyQt6.QtWidgets import QApplication as _QAppC

    def _is_alive_and_visible(widget) -> bool:
        # deleteLater 落地後 sip 包裝碰一下就 RuntimeError——那正代表已收掉
        try:
            return widget.isVisible()
        except RuntimeError:
            return False

    closer = manager4.create_window(docs[1])
    closer.move(host_geo.left(), host_geo.top() + 300)
    pump(400)
    cbtn = closer.tab_bar._buttons[0]
    cstart = press_at(cbtn, QPoint(10, 10))
    far_out = QPoint(cstart.x() + 60, cstart.y() + 260)
    for step in (1, 2, 3):
        move_to(cbtn, QPoint(
            cstart.x() + 20 * step,
            cstart.y() + (far_out.y() - cstart.y()) * step // 3,
        ))
    move_to(cbtn, far_out)
    ghost_ref = closer.tab_bar._ghost
    check("前置：關窗前拖曳已撕下（有幽靈、有覆蓋游標）",
          ghost_ref is not None and ghost_ref.isVisible()
          and _QAppC.overrideCursor() is not None)
    closer.close()          # 拖曳中直接關（等同中鍵關最後一個分頁）
    pump(400)
    check("拖曳中關窗：全域覆蓋游標已還原", _QAppC.overrideCursor() is None)
    check("拖曳中關窗：幽靈已收掉（不殘留在畫面最上層）",
          ghost_ref is None or not _is_alive_and_visible(ghost_ref))

    # --- 看穿自家視窗的本體：分頁列被蓋住也能合併 -----------------------------
    # 使用者的抱怨：視窗 1 的本體蓋住視窗 2 的分頁列，分頁就永遠併不進去。
    # 真實 z-order 只有實機問得到（上面 onscreen 那組），這裡換掉
    # manager.stack_probe 餵假堆疊，逐條驗 drop_target_info_at 的規則本身：
    # 來源本體看穿、來源放置區是重排地盤、別的程式的視窗擋、最上層就是別的
    # 程式時退回幾何掃描、問不到堆疊也退回；再驗視窗層「被蓋住就疊上來、
    # 拖曳結束把來源疊回去」。
    from app import window_manager as _wm_rules

    under.move(host_geo.left() + 30, host_geo.top() + 240)
    pump(300)
    ux, uy, uw, uh = under.tab_bar.global_drop_rect()
    covered = QPoint(ux + 40, uy + uh // 2)
    check("看穿前置：探測點在 under 的放置區、也在 host 的框架內",
          host.frameGeometry().contains(covered)
          and QRect(ux, uy, uw, uh).contains(covered),
          f"covered={covered} host={host.frameGeometry()}")
    saved_probe = manager4.stack_probe

    def _fake_stack(stack):
        return lambda _pos: stack

    try:
        manager4.stack_probe = _fake_stack([host, under])
        info = manager4.drop_target_info_at(covered, exclude=host)
        check("看穿：來源本體蓋住 under 的分頁列，命中 under 並列出蓋住它的來源",
              info is not None and info[0] is under and info[2] == (host,), repr(info))
        check("看穿：兩元組版本與三元組同一個答案",
              info is not None
              and manager4.drop_target_at(covered, exclude=host) == (info[0], info[1]),
              repr(manager4.drop_target_at(covered, exclude=host)))
        manager4.stack_probe = _fake_stack([under, host])
        info = manager4.drop_target_info_at(covered, exclude=host)
        check("看穿：under 就在最上層時命中且沒有人蓋住它",
              info is not None and info[0] is under and info[2] == (), repr(info))
        manager4.stack_probe = _fake_stack([host, _wm_rules.FOREIGN, under])
        check("看穿：來源本體底下先碰到別的程式的視窗，不合併",
              manager4.drop_target_info_at(covered, exclude=host) is None,
              repr(manager4.drop_target_info_at(covered, exclude=host)))
        geo = manager4._scan_by_geometry(covered, host)
        check("看穿前置：幾何掃描本身找得到 under", geo is not None and geo[0] is under, repr(geo))
        manager4.stack_probe = _fake_stack(None)
        check("看穿：問不到堆疊 → 退回幾何掃描",
              manager4.drop_target_at(covered, exclude=host) == geo,
              repr(manager4.drop_target_at(covered, exclude=host)))
        manager4.stack_probe = _fake_stack([])
        check("看穿：堆疊是空的 → 也退回幾何掃描",
              manager4.drop_target_at(covered, exclude=host) == geo,
              repr(manager4.drop_target_at(covered, exclude=host)))
        # 別的程式的視窗在最上層（游標壓在它身上）：點在 under 框架內代表那條
        # 分頁列被它蓋住 → 不併；放置區超出框架上緣的那一小圈（TEAR_OFF_MARGIN
        # 48 － 標題列 36 = 12px）落在桌面上，分頁列本身看得到 → 照舊合併
        manager4.stack_probe = _fake_stack([_wm_rules.FOREIGN])
        check("看穿：游標壓在別的程式的視窗上、點在 under 框架內 → 不併（分頁列被它蓋住）",
              manager4.drop_target_info_at(covered, exclude=host) is None,
              repr(manager4.drop_target_info_at(covered, exclude=host)))
        overshoot = QPoint(ux + 40, under.frameGeometry().top() - 4)
        check("看穿前置：溢出點在 under 的放置區內、框架外",
              QRect(ux, uy, uw, uh).contains(overshoot)
              and not under.frameGeometry().contains(overshoot),
              f"overshoot={overshoot} zone={(ux, uy, uw, uh)} frame={under.frameGeometry()}")
        hit = manager4.drop_target_info_at(overshoot, exclude=host)
        check("看穿：溢出框架的容忍帶落在別的程式上，分頁列看得到 → 照舊合併",
              hit is not None and hit[0] is under and hit[2] == (), repr(hit))
        # 來源自己的放置區是列內重排的地盤：即使 under 的放置區也含這個點，
        # 仍然是 None。把 under 挪到和 host 分頁列同高、水平交疊來製造這個點。
        under.move(host.x() + 60, host.y())
        pump(300)
        hx, hy, hw, hh = host.tab_bar.global_drop_rect()
        ux2, uy2, uw2, uh2 = under.tab_bar.global_drop_rect()
        both = QPoint(max(hx, ux2) + 20, hy + hh // 2)
        check("看穿前置：這個點同時落在 host 的分頁列與 under 的放置區",
              QRect(hx, hy, hw, hh).contains(both) and QRect(ux2, uy2, uw2, uh2).contains(both),
              f"both={both} host={(hx, hy, hw, hh)} under={(ux2, uy2, uw2, uh2)}")
        manager4.stack_probe = _fake_stack([host, under])
        check("看穿：點在來源自己的放置區 → None（重排的地盤，不看穿）",
              manager4.drop_target_info_at(both, exclude=host) is None,
              repr(manager4.drop_target_info_at(both, exclude=host)))
        under.move(host_geo.left() + 30, host_geo.top() + 240)
        pump(300)
        # 第三個視窗（單分頁，放置區是標題列）的本體蓋住 under 的分頁列：一樣看穿
        third = manager4.create_window(docs[1])
        third.move(host_geo.right() + 40, host_geo.top() + 300)
        pump(300)
        manager4.stack_probe = _fake_stack([third, under])
        info = manager4.drop_target_info_at(covered, exclude=host)
        check("看穿：第三個視窗的本體蓋住 under 的分頁列，也看穿並列出它",
              info is not None and info[0] is under and info[2] == (third,), repr(info))

        # 解析器：原生 HWND 清單 → 視窗／FOREIGN 的對應（正式路徑的
        # window_stack_at）。offscreen 沒有 HWND 可問，暫時換掉平台守門、座標
        # 換算與原生查詢，餵一串假的 raw 清單：自家 HWND 對回視窗、不認得的
        # 自家頂層略過、第一個別的程式收成 FOREIGN 就停。
        saved_native = (_wm_rules._is_offscreen, _wm_rules._native_point,
                        _wm_rules.win32.window_stack_at)
        try:
            _wm_rules._is_offscreen = lambda: False
            _wm_rules._native_point = lambda _pos: (1, 1)
            raw = [(int(host.winId()), True), (999999, True), (int(third.winId()), True),
                   (424242, False), (int(under.winId()), True)]
            _wm_rules.win32.window_stack_at = lambda _x, _y: list(raw)
            stack = manager4.window_stack_at(covered)
            check("解析器：自家 HWND 對回視窗、不認得的頂層略過、別的程式收成 FOREIGN 就停",
                  stack == [host, third, _wm_rules.FOREIGN], repr(stack))
            _wm_rules.win32.window_stack_at = lambda _x, _y: None
            check("解析器：原生查詢問不出來 → None（走幾何掃描）",
                  manager4.window_stack_at(covered) is None)
        finally:
            (_wm_rules._is_offscreen, _wm_rules._native_point,
             _wm_rules.win32.window_stack_at) = saved_native

        # 視窗層：被蓋住的目標要疊上來讓使用者看到；同一目標只疊一次；
        # 疊不過釘選置頂的遮擋就暫時置頂、結束時還原；拖曳結束把來源疊回去。
        # offscreen 沒有真 z-order，用實例屬性遮住 raise_ 記錄呼叫，並換掉
        # pin_over 與 win32.set_topmost 記錄置頂動作。
        raised: list[str] = []
        pins: list = []
        tops: list = []
        under.raise_ = lambda: raised.append("under")
        host.raise_ = lambda: raised.append("host")
        saved_pin = manager4.pin_over
        saved_set_topmost = _wm_rules.win32.set_topmost
        manager4.pin_over = lambda target, occluders: (pins.append((target, occluders)), False)[1]
        _wm_rules.win32.set_topmost = lambda handle, on: (tops.append((handle, on)), True)[1]
        try:
            manager4.stack_probe = _fake_stack([host, under])
            host._drag_raised = None
            intent = host._drag_intent_at(covered, True)
            check("視窗層：被蓋住的目標預告為合併，而且被疊上來",
                  intent == "merge" and raised == ["under"], f"{intent} {raised}")
            check("視窗層：疊上來時帶著蓋住它的視窗去問要不要暫時置頂",
                  pins == [(under, (host,))], repr(pins))
            host._drag_intent_at(covered, True)
            check("視窗層：游標在同一目標上滑動不重複疊",
                  raised == ["under"] and len(pins) == 1, f"{raised} {len(pins)}")
            check("視窗層：目標分頁列有指示線",
                  under.tab_bar._insert_marker.isVisible())
            host._clear_insert_markers()
            check("視窗層：拖曳結束把來源疊回去、狀態清空",
                  raised == ["under", "host"] and host._drag_raised is None,
                  f"{raised} {host._drag_raised}")
            # 暫時置頂：pin_over 說「有置頂」→ 記在案，結束時還原成目標自己的
            # 釘選狀態（under 沒釘選 → 取消置頂）
            manager4.pin_over = lambda target, occluders: True
            raised.clear()
            host._drag_intent_at(covered, True)
            check("視窗層：暫時置頂的目標記在案", host._drag_pinned == [under],
                  repr(host._drag_pinned))
            host._clear_insert_markers()
            check("視窗層：拖曳結束還原目標自己的釘選狀態（沒釘選 → 取消置頂）",
                  tops == [(int(under.winId()), False)] and host._drag_pinned == [],
                  f"{tops} {host._drag_pinned}")
            # 目標在拖曳中被關掉：還原只做身分比較、不碰已刪除的包裝，不能崩
            gone = manager4.create_window(docs[1])
            gone.move(host_geo.left() + 30, host_geo.top() + 240)
            pump(300)
            gbar = gone.title_bar
            gtl = gbar.mapToGlobal(gbar.rect().topLeft())
            gone_pt = QPoint(gtl.x() + 40, gtl.y() + gbar.height() // 2)
            manager4.stack_probe = _fake_stack([host, gone])
            host._drag_raised = None
            host._drag_intent_at(gone_pt, True)
            check("視窗層前置：疊上來並暫時置頂的是 gone",
                  host._drag_raised is gone and host._drag_pinned == [gone],
                  f"{host._drag_raised} {host._drag_pinned}")
            gone.close()
            pump(400)
            tops.clear()
            host._clear_insert_markers()
            check("視窗層：目標在拖曳中被關掉，結束時不崩、狀態清空",
                  host._drag_pinned == [] and host._drag_raised is None and tops == [],
                  f"{host._drag_pinned} {host._drag_raised} {tops}")
            manager4.pin_over = lambda target, occluders: False
            raised.clear()
            manager4.stack_probe = _fake_stack([under, host])
            host._drag_intent_at(covered, True)
            check("視窗層：目標沒被蓋住就不疊", raised == [], str(raised))
            host._clear_insert_markers()
            check("視窗層：沒疊過別人，結束時也不動來源", raised == [], str(raised))
        finally:
            manager4.pin_over = saved_pin
            _wm_rules.win32.set_topmost = saved_set_topmost
            del under.raise_
            del host.raise_
        third.close()
        pump(300)
    finally:
        manager4.stack_probe = saved_probe

    for w in manager4.windows():
        w.close()
    pump(400)
    _settings_handle().clear()


# ===========================================================================
# 區塊：Mermaid 圖表（子集渲染器：解析、版面、序列圖、繪製、與閱讀器的整合）
# ===========================================================================
def section_mermaid(args) -> None:
    from PyQt6.QtCore import QEventLoop, QSettings, Qt, QTimer, QUrl
    from PyQt6.QtGui import QFont, QTextCursor, QTextDocument
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])

    def pump(ms=250):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    from app import document, mermaid
    from app.mermaid import flowchart, sequence
    from app.mermaid import layout as flow_layout
    from app.mermaid import model
    from app.mermaid.model import FixedMeasurer, MermaidError, UnsupportedDiagram  # noqa: F401
    from app.viewer import MarkdownViewer

    def intersects(a, b):
        return not (a.right <= b.x or b.right <= a.x or a.bottom <= b.y or b.bottom <= a.y)

    # --- 流程圖：解析 --------------------------------------------------------
    flow_src = "\n".join([
        "graph LR",
        "  %% 整行註解",
        "  A[方形] --> B(圓角); B --> C([體育場])",
        "  C --> D[[子程序]] --> E[(資料庫)] --> F((圓))",
        "  F --> G{菱形} --> H{{六角}} --> I>旗標]",
        "  I --> J[/平行/] --> K[\\反向\\] --> L[/梯形\\] --> M[\\倒梯/]",
        "  A -- 文字一 --> N",
        "  A -->|文字二| O",
        "  A -. 文字三 .-> P",
        "  A == 文字四 ==> Q",
        "  A --- R",
        "  A -.- S",
        "  A === T",
        "  A --x U",
        "  A --o V",
        "  A <--> W",
        "  x1 & x2 --> y1 & y2",
        '  Z["引號 [裡面] 可以有 <br> 換行"]:::cls',
        "  classDef cls fill:#fff",
        "  style A fill:#eee",
        '  click A "https://example.com"',
        "  subgraph outer [外層]",
        "    subgraph inner",
        "      I2 --> I3",
        "    end",
        "    O1 --> I2",
        "  end",
    ])
    chart = flowchart.parse_flowchart(flow_src)
    check("流程圖：方向 LR", chart.direction == "LR", chart.direction)
    expected_shapes = dict(zip(
        "ABCDEFGHIJKLM",
        ["rect", "round", "stadium", "subroutine", "cylinder", "circle", "diamond",
         "hexagon", "asym", "lean_right", "lean_left", "trapezoid", "trapezoid_alt"],
    ))
    got_shapes = {k: chart.nodes[k].shape for k in expected_shapes if k in chart.nodes}
    check("流程圖：13 種節點形狀全部解析對", got_shapes == expected_shapes,
          str({k: v for k, v in got_shapes.items() if expected_shapes.get(k) != v}))
    check("流程圖：形狀裡的文字是標籤", chart.nodes["A"].label == "方形"
          and chart.nodes["G"].label == "菱形", f"{chart.nodes['A'].label}/{chart.nodes['G'].label}")

    def edge(src, dst):
        return next(e for e in chart.edges if e.source == src and e.target == dst)

    check("流程圖：三種標籤寫法都拿到文字",
          edge("A", "N").label == "文字一" and edge("A", "O").label == "文字二"
          and edge("A", "P").label == "文字三" and edge("A", "Q").label == "文字四",
          f"{edge('A', 'N').label}/{edge('A', 'O').label}/{edge('A', 'P').label}/{edge('A', 'Q').label}")
    check("流程圖：線型與端點（點線、粗線、無箭頭、叉、圈、雙向）",
          edge("A", "P").style == "dotted" and edge("A", "Q").style == "thick"
          and edge("A", "R").head == "none" and edge("A", "S").style == "dotted"
          and edge("A", "T").style == "thick" and edge("A", "U").head == "cross"
          and edge("A", "V").head == "circle"
          and edge("A", "W").head == "arrow" and edge("A", "W").tail == "arrow",
          str([(e.source, e.target, e.style, e.head, e.tail)
               for e in chart.edges if e.source == "A"]))
    fanout = {(e.source, e.target) for e in chart.edges if e.source in ("x1", "x2")}
    check("流程圖：& 展開成笛卡兒積",
          fanout == {("x1", "y1"), ("x1", "y2"), ("x2", "y1"), ("x2", "y2")}, str(fanout))
    chain = [(e.source, e.target) for e in chart.edges if e.source in ("C", "D", "E")]
    check("流程圖：鏈 C --> D --> E --> F 拆成三條邊",
          ("C", "D") in chain and ("D", "E") in chain and ("E", "F") in chain, str(chain))
    z = chart.nodes["Z"].label
    check("流程圖：引號標籤保留括號、<br> 變換行、:::class 被忽略",
          "引號 [裡面]" in z and "\n" in z and "換行" in z and ":::" not in z, repr(z))
    check("流程圖：style/classDef/click 被忽略而不是報錯",
          "classDef" not in chart.nodes and "style" not in chart.nodes, str(list(chart.nodes)[-4:]))
    outer = chart.subgraphs[0] if chart.subgraphs else None
    check("流程圖：子圖巢狀結構與成員",
          outer is not None and outer.id == "outer" and outer.title == "外層"
          and "O1" in outer.nodes and outer.children and outer.children[0].id == "inner"
          and set(outer.children[0].nodes) == {"I2", "I3"},
          f"{outer.id if outer else None} {outer.nodes if outer else None} "
          f"{[c.id for c in outer.children] if outer else None}")

    # --- 流程圖：錯誤與上限 --------------------------------------------------
    def error_of(fn):
        try:
            fn()
        except MermaidError as error:
            return error
        except UnsupportedDiagram as error:
            return error
        return None

    err = error_of(lambda: flowchart.parse_flowchart("graph TD\n A --> B\n ??? !!!\n B --> C"))
    check("流程圖：看不懂的行回報正確行號與片段",
          isinstance(err, MermaidError) and err.line == 3 and err.key == model.ERR_SYNTAX
          and "???" in str(err.params.get("token", "")), f"{err and err.__dict__}")
    err = error_of(lambda: flowchart.parse_flowchart("graph TD\n subgraph S\n A --> B"))
    check("流程圖：少了 end 指到 subgraph 那一行",
          isinstance(err, MermaidError) and err.key == model.ERR_UNCLOSED and err.line == 2,
          f"{err and (err.key, err.line)}")
    err = error_of(lambda: flowchart.parse_flowchart("graph TD\n A --> B\n end"))
    check("流程圖：多出來的 end 報 unexpectedEnd",
          isinstance(err, MermaidError) and err.key == model.ERR_UNEXPECTED_END,
          f"{err and (err.key, err.line)}")
    err = error_of(lambda: flowchart.parse_flowchart(
        "graph TD\n A --> B\n B --> C\n C --> D", max_nodes=3))
    check("流程圖：節點超過上限報 tooLarge 並帶上限值",
          isinstance(err, MermaidError) and err.key == model.ERR_TOO_LARGE
          and err.params.get("limit") == 3, f"{err and (err.key, err.params)}")
    err = error_of(lambda: mermaid.parse("classDiagram\n  A <|-- B"))
    check("對外介面：未支援類型拋 UnsupportedDiagram 並帶類型名",
          isinstance(err, UnsupportedDiagram) and err.kind == "classDiagram",
          f"{type(err).__name__} {getattr(err, 'kind', None)}")
    err = error_of(lambda: mermaid.parse("%% c\n\ngraph TD\nA-->B\nbad !!\n"))
    check("對外介面：前言（註解、空行）被略過後行號仍指向原始區塊的行",
          isinstance(err, MermaidError) and err.line == 5, f"{err and err.line}")
    check("對外介面：frontmatter 與 %%{init}%% 指令會被略過",
          isinstance(mermaid.parse("---\ntitle: x\n---\n%%{init: {'theme':'dark'}}%%\ngraph TD\nA-->B"),
                     model.Flowchart))

    # --- 流程圖：版面不變量 --------------------------------------------------
    engine = flow_layout.LayeredLayout()
    measurer = FixedMeasurer()

    def lay_out(src):
        parsed = flowchart.parse_flowchart(src)
        placed = engine.layout(
            parsed, flowchart.measure_nodes(parsed, measurer),
            flowchart.measure_edge_labels(parsed, measurer), model.LayoutSpacing(),
            flowchart.measure_subgraph_titles(parsed, measurer))
        return parsed, placed

    parsed_lr, placed_lr = lay_out(flow_src)
    boxes = list(placed_lr.nodes.values())
    overlaps = sum(1 for i in range(len(boxes)) for j in range(i + 1, len(boxes))
                   if intersects(boxes[i], boxes[j]))
    check("版面：節點兩兩不重疊（LR，30+ 節點）", overlaps == 0, f"重疊 {overlaps} 對")
    forward = [e for e in parsed_lr.edges if e.source != e.target]
    wrong = [(e.source, e.target) for e in forward
             if placed_lr.nodes[e.target].x < placed_lr.nodes[e.source].right - 1]
    check("版面：LR 時所有邊的 target 都在 source 右邊（真的有轉置）",
          not wrong, str(wrong[:5]))
    parsed_tb, placed_tb = lay_out(flow_src.replace("graph LR", "graph TD", 1))
    wrong_tb = [(e.source, e.target) for e in parsed_tb.edges if e.source != e.target
                if placed_tb.nodes[e.target].y < placed_tb.nodes[e.source].bottom - 1]
    check("版面：TD 時所有邊的 target 都在 source 下方", not wrong_tb, str(wrong_tb[:5]))
    outer_box = placed_lr.subgraphs.get("outer")
    inner_box = placed_lr.subgraphs.get("inner")
    check("版面：子圖外框包住所有成員，巢狀子圖框在父框內",
          outer_box is not None and inner_box is not None
          and all(intersects(outer_box, placed_lr.nodes[n]) and
                  outer_box.x <= placed_lr.nodes[n].x and placed_lr.nodes[n].right <= outer_box.right
                  for n in ("O1", "I2", "I3"))
          and outer_box.x <= inner_box.x and inner_box.right <= outer_box.right
          and outer_box.y <= inner_box.y and inner_box.bottom <= outer_box.bottom,
          f"outer={outer_box} inner={inner_box}")
    def on_box(pt, box, tol=2.0):
        return (box.x - tol <= pt[0] <= box.right + tol
                and box.y - tol <= pt[1] <= box.bottom + tol)

    bad_ends = [
        (e.source, e.target)
        for r in placed_lr.edges
        for e in [parsed_lr.edges[r.index]]
        if e.source != e.target
        and not (on_box(r.points[0], placed_lr.nodes[e.source])
                 and on_box(r.points[-1], placed_lr.nodes[e.target]))
    ]
    check("版面：邊的路徑起點貼在 source 框上、終點貼在 target 框上（含被反向的回邊）",
          not bad_ends and all(len(r.points) >= 2 for r in placed_lr.edges),
          str(bad_ends[:4]))
    _again, placed_again = lay_out(flow_src)
    check("版面：同樣的輸入兩次算出一模一樣的結果（可重現）",
          repr(placed_again) == repr(placed_lr))
    # 覆審抓到的：_exclude 掃描的層範圍拿成員清單的頭尾當上下界，但清單是
    # 「首次提到」的順序，跟層無關——掃錯範圍，非成員就被留在子圖框裡
    exc, placed_exc = lay_out("flowchart TB\nN0 --> N4\nN3 --> N0\nsubgraph S0\nN4\nN3\nend")
    n0, s0 = placed_exc.nodes["N0"], placed_exc.subgraphs["S0"]
    check("版面：非成員不會落在子圖框裡（exclude 掃對層範圍）",
          not intersects(n0, s0), f"N0={n0} S0={s0}")

    # 標題比成員寬的子圖：框與版面都要撐開，否則字被畫出圖片外
    wide_title = "A very long subgraph title far wider than the member"
    wt, placed_wt = lay_out(f"flowchart TB\nsubgraph S [{wide_title}]\nA\nend")
    need = measurer.measure(wide_title).w + 16
    check("版面：子圖標題比成員寬時框與版面跟著撐開",
          placed_wt.subgraphs["S"].w >= need
          and placed_wt.width >= placed_wt.subgraphs["S"].right,
          f"box.w={placed_wt.subgraphs['S'].w} need={need}")

    # 假節點要受預算約束：病態圖（長邊 × 幾百層）不受控會疊出七萬個、卡秒級
    big_lines = ["flowchart TB"] + [f"N{i} --> N{i+1}" for i in range(299)]
    big_lines += [f"N{i % 50} -->|l{i}| N{299 - (i % 40)}" for i in range(301)]
    _big, placed_big = lay_out("\n".join(big_lines))
    interior = sum(len(r.points) - 2 for r in placed_big.edges)
    check("版面：假節點總數受預算約束（病態圖不會卡住 UI）",
          interior <= flow_layout.DUMMY_BUDGET + 10, f"中繼點 {interior}")

    # 只有空子圖的圖要畫出佔位框，不是一張看不見的小空圖
    _e, placed_empty = lay_out("flowchart TB\nsubgraph S [Hello]\nend")
    check("版面：只有空子圖也畫得出佔位框",
          "S" in placed_empty.subgraphs and placed_empty.width > 60,
          f"{placed_empty.subgraphs} w={placed_empty.width}")

    # 巢狀太深要在解析期擋下——版面是逐層遞迴的，不擋會打穿直譯器（當機而不是標示）
    deep = "flowchart TB\n" + "subgraph s\n" * 100 + "A --> B\n" + "end\n" * 100
    err = error_of(lambda: flowchart.parse_flowchart(deep))
    check("流程圖：巢狀超過上限報 tooDeep（不是 RecursionError）",
          isinstance(err, MermaidError) and err.key == model.ERR_TOO_DEEP,
          f"{type(err).__name__} {getattr(err, 'key', None)}")
    deep_seq = "sequenceDiagram\n" + "loop x\n" * 100 + "A->>B: t\n" + "end\n" * 100
    err = error_of(lambda: sequence.parse_sequence(deep_seq))
    check("序列圖：巢狀超過上限報 tooDeep",
          isinstance(err, MermaidError) and err.key == model.ERR_TOO_DEEP,
          f"{type(err).__name__} {getattr(err, 'key', None)}")

    # 模糊測試：覆審的 parser-robustness 掃描——失敗一律是自家例外，
    # 任何別的例外（IndexError、RecursionError…）都會讓整份文件的轉換當掉
    nasty = [
        "", "graph", "graph XX", "graph TD\nA[--", 'graph TD\nA["', "graph TD\n&",
        "graph TD\nA -->", "graph TD\n--> B", "graph TD\nA -->|", "graph TD\nsubgraph",
        "graph TD\nA((", "graph TD\nA{{{}}}", "graph TD\nA --> B %% c %% d",
        "sequenceDiagram\nA->", "sequenceDiagram\n->>B: x", "sequenceDiagram\nend",
        "sequenceDiagram\nNote over : x", "sequenceDiagram\nbox\nend",
        "graph TD\n" + ";" * 3000, "---\nonly frontmatter",
        "graph TD\nA[" + "x" * 3000 + "]",
    ]
    foreign = []
    for source_text in nasty:
        try:
            mermaid.parse(source_text)
        except (MermaidError, UnsupportedDiagram):
            pass
        except Exception as caught:   # noqa: BLE001（就是要抓「別的」例外）
            foreign.append(f"{type(caught).__name__}: {source_text[:20]!r}")
    check("解析：怪輸入的失敗一律是自家例外（不會炸掉整份文件的轉換）",
          not foreign, str(foreign[:3]))

    cyc, placed_cyc = lay_out("graph TD\n A --> B --> C --> A\n C --> C")
    check("版面：有環與自環的圖也排得出來且不重疊",
          len(placed_cyc.nodes) == 3 and len(placed_cyc.edges) == 4
          and not any(intersects(a, b) for a in placed_cyc.nodes.values()
                      for b in placed_cyc.nodes.values() if a is not b),
          str(placed_cyc.nodes))

    # --- 序列圖：解析與場景 --------------------------------------------------
    seq_src = "\n".join([
        "sequenceDiagram",
        "  title 標題",
        "  autonumber",
        "  actor U as 使用者",
        "  participant S",
        "  U->>+S: 請求",
        "  S-->>-U: 回應<br>兩行",
        "  S->S: 自己",
        "  Note over U,S: 跨越",
        "  Note left of U: 左",
        "  Note right of S: 右",
        "  loop 每次",
        "    U-xS: 叉",
        "  end",
        "  alt 成功",
        "    S-)U: 開放",
        "  else 失敗",
        "    S--)U: 虛線開放",
        "  end",
        "  activate S",
        "  deactivate S",
    ])
    seq = sequence.parse_sequence(seq_src)
    check("序列圖：標題與 autonumber", seq.title == "標題" and seq.autonumber, f"{seq.title!r} {seq.autonumber}")
    check("序列圖：參與者依宣告順序，actor 有標籤與旗標",
          [p.id for p in seq.participants] == ["U", "S"] and seq.participants[0].actor
          and seq.participants[0].label == "使用者" and not seq.participants[1].actor,
          str([(p.id, p.label, p.actor) for p in seq.participants]))
    messages = [i for i in seq.items if isinstance(i, model.Message)]
    check("序列圖：+/- 啟用旗標與 <br> 換行",
          messages[0].activate and messages[1].deactivate and "\n" in messages[1].text,
          f"{messages[0].activate} {messages[1].deactivate} {messages[1].text!r}")
    check("序列圖：八種箭頭的線型與端點（實/虛、箭頭/叉/開放）",
          (messages[0].line, messages[0].head) == ("solid", "arrow")
          and (messages[1].line, messages[1].head) == ("dotted", "arrow")
          and messages[2].source == messages[2].target == "S",
          str([(m.source, m.target, m.line, m.head) for m in messages[:3]]))
    notes = [i for i in seq.items if isinstance(i, model.Note)]
    check("序列圖：三種便條位置",
          [n.position for n in notes] == ["over", "left", "right"]
          and notes[0].participants == ["U", "S"], str([(n.position, n.participants) for n in notes]))
    blocks = [i for i in seq.items if isinstance(i, model.Block)]
    check("序列圖：loop 一段、alt/else 兩段，訊息在各自的段落裡",
          [b.kind for b in blocks] == ["loop", "alt"]
          and [s.label for s in blocks[0].sections] == ["每次"]
          and [s.label for s in blocks[1].sections] == ["成功", "失敗"]
          and isinstance(blocks[0].sections[0].items[0], model.Message)
          and blocks[0].sections[0].items[0].head == "cross"
          and blocks[1].sections[0].items[0].head == "open"
          and blocks[1].sections[1].items[0].line == "dotted",
          str([(b.kind, [s.label for s in b.sections]) for b in blocks]))
    err = error_of(lambda: sequence.parse_sequence("sequenceDiagram\n A->>B: x\n 亂七八糟\n"))
    check("序列圖：看不懂的行回報行號",
          isinstance(err, MermaidError) and err.line == 3 and err.key == model.ERR_SYNTAX,
          f"{err and (err.key, err.line)}")
    err = error_of(lambda: sequence.parse_sequence("sequenceDiagram\n loop x\n A->>B: y\n"))
    check("序列圖：少了 end 指到 loop 那一行",
          isinstance(err, MermaidError) and err.key == model.ERR_UNCLOSED and err.line == 2,
          f"{err and (err.key, err.line)}")
    err = error_of(lambda: sequence.parse_sequence(
        "sequenceDiagram\n A->>B: 1\n B->>A: 2\n A->>B: 3", max_messages=2))
    check("序列圖：訊息超過上限報 tooLarge",
          isinstance(err, MermaidError) and err.key == model.ERR_TOO_LARGE,
          f"{err and err.key}")
    scene = sequence.to_scene(seq, measurer)
    headers = [p for p in scene.items if isinstance(p, model.Rect)
               and p.fill == "header_fill" and p.radius == 4]
    msg_paths = [p for p in scene.items if isinstance(p, model.Path)
                 and p.stroke == "edge" and p.line != "dashed"]
    activations = [p for p in scene.items if isinstance(p, model.Rect)
                   and p.fill == "node_fill" and abs(p.box.w - 10) < 0.01]
    frames = [p for p in scene.items if isinstance(p, model.Rect)
              and p.stroke == "frame" and p.fill == "none"]
    # actor 畫的是小人不是方框，所以框數 = 非 actor 參與者 × 上下兩排；
    # 訊息要連區塊裡的一起算
    def all_messages(items):
        for item in items:
            if isinstance(item, model.Message):
                yield item
            elif isinstance(item, model.Block):
                for section in item.sections:
                    yield from all_messages(section.items)
    total_messages = len(list(all_messages(seq.items)))
    boxed = [p for p in seq.participants if not p.actor]
    check("序列圖場景：參與者框上下各一排、訊息線與訊息數一致、有啟用框與區塊框",
          len(headers) == 2 * len(boxed) and len(msg_paths) == total_messages == 6
          and len(activations) >= 2 and len(frames) == 2 and scene.width > 0 and scene.height > 0,
          f"headers={len(headers)}/{2 * len(boxed)} paths={len(msg_paths)}/{total_messages} "
          f"act={len(activations)} frames={len(frames)}")

    # --- 繪製：對外介面 render() ----------------------------------------------
    font = QFont("Microsoft JhengHei")
    font.setPixelSize(15)
    key = mermaid.register(chart, flow_src)
    image = mermaid.render(key, "light", 900, font, 1.5)
    check("繪製：回傳非空的 QImage，標上正確的裝置像素比",
          image is not None and not image.isNull() and abs(image.devicePixelRatio() - 1.5) < 0.01,
          f"{image and image.devicePixelRatio()}")
    logical_w = image.width() / image.devicePixelRatio()
    check("繪製：寬度不超過內文欄寬（過寬的圖等比縮小）", logical_w <= 900 + 0.5, str(logical_w))
    right = max(image.pixelColor(image.width() - 1, y).alpha() for y in range(image.height()))
    bottom = max(image.pixelColor(x, image.height() - 1).alpha() for x in range(image.width()))
    check("繪製：內容沒有溢出邊界（沒有重複套用 DPR）", right == 0 and bottom == 0,
          f"右欄 alpha={right} 底列 alpha={bottom}")
    dark = mermaid.render(key, "dark", 900, font, 1.5)
    check("繪製：深淺色主題畫出來的圖不同", dark is not None and dark != image)
    check("繪製：同樣的參數第二次直接命中快取（同一個物件）",
          mermaid.render(key, "light", 900, font, 1.5) is image)
    narrow = mermaid.render(key, "light", 300, font, 1.0)
    check("繪製：欄寬變窄圖跟著縮", narrow is not None and narrow.width() <= 300 + 1, str(narrow and narrow.width()))
    big_font = QFont(font)
    big_font.setPixelSize(22)
    small_chart_key = mermaid.register(flowchart.parse_flowchart("graph TD\n A --> B"), "graph TD\n A --> B")
    small_15 = mermaid.render(small_chart_key, "light", 900, font, 1.0)
    small_22 = mermaid.render(small_chart_key, "light", 900, big_font, 1.0)
    check("繪製：字級變大圖跟著變大（快取鍵含字級）",
          small_22.width() > small_15.width() and small_22.height() > small_15.height(),
          f"{small_15.width()}x{small_15.height()} -> {small_22.width()}x{small_22.height()}")
    point_font = QFont("Microsoft JhengHei")
    point_font.setPointSize(11)
    check("繪製：點數字型也能畫（快取鍵用換算後的像素字級，不會全部撞在 -1）",
          mermaid.render(small_chart_key, "light", 900, point_font, 1.0) is not None)
    check("對外介面：查無此鍵回傳 None", mermaid.render("no-such-key", "light", 900, font, 1.0) is None)

    # --- 與閱讀器整合 ---------------------------------------------------------
    _settings_handle().clear()
    tmp = tempfile.mkdtemp()
    doc_path = os.path.join(tmp, "mermaid.md")
    with open(doc_path, "w", encoding="utf-8") as handle:
        handle.write("# Mermaid\n\n```mermaid\n" + flow_src + "\n```\n\n段落。\n\n"
                     "```mermaid\n" + seq_src + "\n```\n\n"
                     "```mermaid\nclassDiagram\n  Animal <|-- Duck\n```\n\n"
                     "```mermaid\ngraph TD\n  A --> B\n  這行壞了 !!!\n```\n")
    # 覆審抓到的：展示用圍欄裡寫著 ```mermaid 是文字不是圖表——docs/02-Mermaid.md 自己的
    # 管線說明就是這樣寫的，被攔走整個區塊會被打散
    IMG_RE = re.compile(r'<img[^>]+src="mermaid:')
    NOTE_RE = re.compile(r'<table class="notice mermaid-note"')
    fenced = ("````markdown\n```mermaid\ngraph TD\n A --> B\n```\n````\n\n"
              "```\n```mermaid 圍欄 --(轉換期)--> 解析\n```\n\n"
              "```mermaid\ngraph TD\nX-->Y\n```\n")
    fenced_html = document.markdown_to_html(fenced, "light")
    check("整合：別的圍欄裡的 ```mermaid 是文字；圍欄外的照畫",
          len(IMG_RE.findall(fenced_html)) == 1 and not NOTE_RE.findall(fenced_html)
          and "graph TD" in fenced_html,
          f"img={len(IMG_RE.findall(fenced_html))} note={len(NOTE_RE.findall(fenced_html))}")
    with open(MERMAID_DOC, encoding="utf-8") as handle:
        mermaid_doc_html = document.markdown_to_html(handle.read(), "light")
    check("整合：docs/02-Mermaid.md 轉換後沒有任何真的 mermaid 圖或標示（管線圖是展示文字）",
          not IMG_RE.findall(mermaid_doc_html) and not NOTE_RE.findall(mermaid_doc_html),
          f"img={len(IMG_RE.findall(mermaid_doc_html))} note={len(NOTE_RE.findall(mermaid_doc_html))}")
    # 上一條曾經是空過的：docs/02 第一段以「```` ```mermaid ````」這個行內碼開頭，
    # 前處理器把它當成沒關上的四反引號圍欄，之後整份文件的 mermaid 都不畫——
    # 所以「沒有任何真的圖」永遠成立。突變（在檔尾接一張真的圖）抓到的。
    # 這兩條釘住：行首行內碼不是圍欄；docs/02 接一張真的圖要真的畫出來。
    with open(MERMAID_DOC, encoding="utf-8") as handle:
        mermaid_doc_source = handle.read()
    appended_html = document.markdown_to_html(
        mermaid_doc_source + "\n```mermaid\ngraph TD\n  A --> B\n```\n", "light")
    check("整合：docs/02-Mermaid.md 檔尾接一張真的圖會畫出來（上一條不是空過）",
          len(IMG_RE.findall(appended_html)) == 1 and not NOTE_RE.findall(appended_html),
          f"img={len(IMG_RE.findall(appended_html))} note={len(NOTE_RE.findall(appended_html))}")
    span_html = document.markdown_to_html(
        "```` ```mermaid ```` 是行內碼，不是圍欄。\n\n"
        "```mermaid\ngraph TD\n  A --> B\n```\n", "light")
    check("整合：行首的四反引號行內碼不是圍欄，後面的 mermaid 圍欄照畫",
          len(IMG_RE.findall(span_html)) == 1 and not NOTE_RE.findall(span_html)
          and "```mermaid" in span_html,
          f"img={len(IMG_RE.findall(span_html))} note={len(NOTE_RE.findall(span_html))}")

    viewer = MarkdownViewer(doc_path)
    viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    viewer.resize(1120, 820)
    viewer.show()
    pump(600)
    viewer.flush_pending_chunks()
    pump(200)
    html = viewer._tab.build_html(viewer._theme)
    check("整合：支援的區塊變成 mermaid: 圖片，不支援與壞掉的變成標示＋原始碼",
          html.count('src="mermaid:') == 2 and html.count("mermaid-note") == 2
          and "classDiagram" in html and 'class="code"' in html,
          f"img={html.count('src=\"mermaid:')} note={html.count('mermaid-note')}")
    check("整合：圖片段落帶 imgblock（避免行高留白）",
          '<p class="imgblock"><img alt="Mermaid" src="mermaid:' in html)
    check("整合：alt 對照表也記到 mermaid 圖片",
          any(src.startswith("mermaid:") and alt == "Mermaid"
              for src, alt in document.image_alts(html).items()))
    keys = re.findall(r'src="mermaid:([0-9a-f]+)"', html)
    image_type = QTextDocument.ResourceType.ImageResource.value
    loaded = viewer.browser.loadResource(image_type, QUrl(f"mermaid:{keys[0]}"))
    expected_dpr = viewer.browser.devicePixelRatioF() or 1.0
    check("整合：loadResource 對 mermaid: 回傳畫好的圖（不是破圖佔位）",
          loaded is not None and not loaded.isNull() and loaded.height() / expected_dpr > 150
          and abs(loaded.devicePixelRatio() - expected_dpr) < 0.01,
          f"{loaded and (loaded.width(), loaded.height(), loaded.devicePixelRatio())}")
    # 【排版當下用的寬度】直接呼叫 loadResource 拿到的是「現在」的欄寬，測不到
    # setHtml 那一刻用的是什麼；要看文件自己快取的那張圖（document().resource）。
    # 每個分頁各有一個閱讀區，新分頁的閱讀區在第一次 setHtml 前還沒被 resize
    # 餵過欄寬——沒有 _render_now 裡那次預先餵入，會用 viewport 減邊距（約 1030）
    # 來畫，超出 900 的內文欄。這張圖自然寬 1800 多，一定會被縮，縮到多寬就是證據。
    doc2_path = os.path.join(tmp, "mermaid2.md")
    with open(doc2_path, "w", encoding="utf-8") as handle:
        handle.write("```mermaid" + chr(10) + flow_src + chr(10) + "```" + chr(10))
    viewer.open_path(doc2_path, new_tab=True)
    pump(600)
    viewer.flush_pending_chunks()
    pump(200)
    html2 = viewer._tab.build_html(viewer._theme)
    key2 = re.findall(r'src="mermaid:([0-9a-f]+)"', html2)[0]
    cached = viewer.browser.document().resource(image_type, QUrl(f"mermaid:{key2}"))
    cached_w = cached.width() / (cached.devicePixelRatio() or 1.0) if cached is not None else -1
    check("整合：新分頁第一次排版就用內文欄寬縮圖（欄寬在 setHtml 之前就餵入）",
          cached is not None and cached_w <= viewer._content_width + 0.5,
          f"{cached_w} vs 欄寬 {viewer._content_width}")
    viewer.close_tab_at(viewer._active)
    pump(300)
    before_theme = viewer._theme
    viewer.apply_theme("dark" if before_theme == "light" else "light")
    pump(500)
    reloaded = viewer.browser.loadResource(image_type, QUrl(f"mermaid:{keys[0]}"))
    check("整合：換主題後重畫的圖不同（配色跟主題走）", reloaded != loaded)
    viewer.apply_theme(before_theme)
    pump(400)
    small = viewer.browser.loadResource(image_type, QUrl(f"mermaid:{keys[1]}"))
    viewer.zoom_in()
    pump(500)
    bigger = viewer.browser.loadResource(image_type, QUrl(f"mermaid:{keys[1]}"))
    check("整合：字級放大後圖跟著變大", bigger.width() > small.width(),
          f"{small.width()} -> {bigger.width()}")
    viewer.zoom_reset()
    pump(400)
    viewer.resize(560, 700)
    pump(700)          # 等 _on_resize_settled（180ms）觸發重繪
    # 不能直接呼叫 loadResource——那會拿「現在」的欄寬重畫一張，永遠是對的，
    # 測不到「文件有沒有真的重新排版」。要看文件自己快取的那張
    # （實測把 has_scalable_images 的正則改成排除 mermaid: 後，直接呼叫的
    # 版本照樣全綠，看文件快取的版本會紅）。
    check("前置：mermaid 圖片算 scalable（視窗縮放要觸發重繪）",
          viewer._tab.has_scalable_images)
    narrow_img = viewer.browser.document().resource(image_type, QUrl(f"mermaid:{keys[0]}"))
    column = viewer.browser.column_width()
    narrow_w = (narrow_img.width() / (narrow_img.devicePixelRatio() or 1.0)
                if narrow_img is not None else -1)
    check("整合：視窗變窄後文件排版用的那張圖重新貼合欄寬",
          narrow_img is not None and narrow_w <= column + 0.5,
          f"{narrow_w} vs {column}")
    viewer.resize(1120, 820)
    pump(500)
    viewer.set_language_mode("en")
    pump(500)
    html_en = viewer._tab.build_html(viewer._theme)
    check("整合：切換語言後標示文字跟著換（含標示的 HTML 快取被清掉）",
          "not supported inline" in html_en and "尚未內嵌支援" not in html_en
          and "parse error" in html_en,
          html_en[html_en.find("mermaid-note"):][:120])
    viewer.set_language_mode(config.DEFAULT_LANGUAGE)
    pump(300)
    viewer.close()
    pump(300)
    _settings_handle().clear()

    # --- 搜尋找得到圖表裡的字（只重畫螢幕看得到的）---------------------------
    from app import styles as _styles
    from app.mermaid import search as _msearch

    # 比對語意必須和內文完全同源，否則會出現「同一個字內文找得到、圖表找不到」
    semantic_bad = []
    for probe_text, probe_needle in (
        ("The the THE theme", "the"), ("cat category concat cat.", "cat"),
        ("搜尋 搜尋列 全文搜尋 搜", "搜尋"), ("a_b b_c b", "b"),
        ("讀取設定\n資料庫\n快取命中?", "資料"), ("my_var var variable", "var"),
    ):
        for cs in (False, True):
            for ww in (False, True):
                probe_doc = QTextDocument()
                probe_doc.setPlainText(probe_text)
                probe_flags = QTextDocument.FindFlag(0)
                if cs:
                    probe_flags |= QTextDocument.FindFlag.FindCaseSensitively
                if ww:
                    probe_flags |= QTextDocument.FindFlag.FindWholeWords
                probe_cursor = QTextCursor(probe_doc)
                want = 0
                while True:
                    probe_cursor = probe_doc.find(probe_needle, probe_cursor, probe_flags)
                    if probe_cursor.isNull():
                        break
                    want += 1
                got = _msearch.matches_in(probe_text, probe_needle, cs, ww)
                if len(got) != want or any(
                    probe_text[s:e].casefold() != probe_needle.casefold() for s, e in got
                ):
                    semantic_bad.append((probe_text, probe_needle, cs, ww, want, got))
    check("圖表比對的語意與位置和內文同源（含大小寫、全字、底線、CJK）",
          not semantic_bad, str(semantic_bad[:2]))

    # 圖層：帶不帶搜尋詞畫出來的差別
    hl_src = "graph TD\n  A[讀取設定] --> B[(資料庫)]"
    hl_key = mermaid.register(mermaid.parse(hl_src), hl_src)
    plain_img = mermaid.render(hl_key, "light", 900, font, 1.0)
    match_img = mermaid.render(hl_key, "light", 900, font, 1.0,
                               mermaid.Highlight("資料庫", False, False, -1))
    cur_img = mermaid.render(hl_key, "light", 900, font, 1.0,
                             mermaid.Highlight("資料庫", False, False, 0))

    def count_colour(img, palette_key):
        want_name = _styles.palette("light")[palette_key].lower()
        return sum(1 for y in range(img.height()) for x in range(img.width())
                   if img.pixelColor(x, y).name() == want_name)

    check("高亮真的畫在圖片裡（不帶搜尋詞時一個都沒有）",
          count_colour(match_img, "find_match_bg") > 0
          and count_colour(plain_img, "find_match_bg") == 0,
          f"帶 {count_colour(match_img, 'find_match_bg')} / "
          f"不帶 {count_colour(plain_img, 'find_match_bg')}")
    check("目前所在那一筆用強調色，和一般相符不同",
          count_colour(cur_img, "find_current_bg") > 0 and cur_img != match_img)
    check("加了高亮的圖尺寸不變（推回文件不會害重排）",
          match_img.size() == plain_img.size() == cur_img.size(),
          f"{match_img.size()} {plain_img.size()}")
    check("場景快取回傳同一個物件（重畫高亮不必重算版面）",
          mermaid.scene_for(hl_key, font) is mermaid.scene_for(hl_key, font))

    # 整合：20 張圖的文件，只有一兩張看得到
    _settings_handle().clear()
    many = os.path.join(tmp, "diagram_search.md")
    with open(many, "w", encoding="utf-8") as handle:
        for i in range(20):
            handle.write(f"## 第 {i} 節\n\n第 {i} 段內文，也有資料庫。\n\n")
            handle.write("```mermaid\ngraph TD\n"
                         + "\n".join(f"  N{k}[步驟 {i}-{k} 資料庫] --> N{k+1}"
                                     for k in range(8))
                         + "\n```\n\n")
    dsv = MarkdownViewer(many)
    dsv.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    dsv.resize(1000, 760)
    dsv.show()
    pump(800)
    dsv.flush_pending_chunks()
    pump(300)
    dbar = dsv.find_bar

    # 數 render 的呼叫次數：這是「只重畫可見的」唯一問得到的問題
    render_calls = []
    real_render = mermaid.render

    def counting_render(key, theme, column_width, render_font, dpr, highlight=None):
        render_calls.append(key)
        return real_render(key, theme, column_width, render_font, dpr, highlight)

    mermaid.render = counting_render
    try:
        dsv.show_find()
        pump(300)
        dbar.input.setText("")
        app.processEvents()
        render_calls.clear()
        dbar.input.setText("資料庫")
        pump(dbar.DEBOUNCE_MS + 400)

        def visible_diagrams():
            doc = dsv.browser.document()
            layout = doc.documentLayout()
            span_top = dsv.browser.verticalScrollBar().value()
            span_bottom = span_top + dsv.browser.viewport().height()
            return [
                (pos, k) for pos, k in dbar._diagram_images()
                if layout.blockBoundingRect(doc.findBlock(pos)).bottom() >= span_top
                and layout.blockBoundingRect(doc.findBlock(pos)).top() <= span_bottom
            ]

        all_images = dbar._diagram_images()
        seen = visible_diagrams()
        per_diagram = {
            pos: len(mermaid.diagram_hits(
                k, dsv.browser.document().defaultFont(),
                dsv.browser.column_width(), "資料庫"))
            for pos, k in all_images
        }
        check("搜尋找得到圖表裡的字（每張圖都有命中）",
              len(dbar._diagram_matches) == len(all_images) == 20,
              f"相符 {len(dbar._diagram_matches)} 圖 {len(all_images)}")
        check("一張圖有幾筆命中就算幾筆（同一個位置放幾次）",
              all(dbar._matches.count(p) == n for p, n in per_diagram.items())
              and min(per_diagram.values()) > 1,
              f"每張 {sorted(set(per_diagram.values()))} 實際 "
              f"{[dbar._matches.count(p) for p in list(per_diagram)[:3]]}")
        check("圖表那幾筆併進 _matches，且仍照文件先後排序",
              all(p in dbar._matches for p in dbar._diagram_matches)
              and dbar._matches == sorted(dbar._matches)
              and len(dbar._matches) > 20,
              f"{len(dbar._matches)} 筆")
        check("狀態列的總數含圖表那幾筆",
              dbar.status.text().endswith(str(len(dbar._matches))), dbar.status.text())
        # 【效能護欄】20 張圖全部命中，但只有看得到的那一兩張該被重畫
        check("只重畫螢幕上看得到的圖（效能護欄）",
              0 < len(render_calls) <= len(seen) + 1,
              f"可見 {len(seen)} 張，render 被呼叫 {len(render_calls)} 次")

        before_calls = len(render_calls)
        dbar._sync_diagram_highlights()
        check("狀態沒變就完全不重畫（_pushed 生效）",
              len(render_calls) == before_calls,
              f"多了 {len(render_calls) - before_calls} 次")

        # 文件裡那張圖真的換成帶高亮的了
        image_type = QTextDocument.ResourceType.ImageResource.value
        lit_key = next(k for _p, k in all_images if dbar._pushed.get(k) is not None)
        lit = dsv.browser.document().resource(image_type, QUrl(f"mermaid:{lit_key}"))
        theme_match = _styles.palette(dsv._theme)["find_match_bg"].lower()
        theme_cur = _styles.palette(dsv._theme)["find_current_bg"].lower()

        def highlight_pixels(img):
            return sum(1 for y in range(0, img.height(), 2)
                       for x in range(0, img.width(), 2)
                       if img.pixelColor(x, y).name() in (theme_match, theme_cur))

        check("文件裡的那張圖真的換成帶高亮的版本", highlight_pixels(lit) > 0)

        # 圖表那一筆不能用 ExtraSelection 上色（會把整張圖刷成一片）
        lit_pos = next(p for p, k in all_images if k == lit_key)
        sel_index = dbar._matches.index(lit_pos) - dbar._window[0]
        sel = (dbar._selections[sel_index]
               if 0 <= sel_index < len(dbar._selections) else None)
        check("圖表那一筆的 ExtraSelection 沒有背景色（否則整張圖會被塗滿）",
              sel is not None
              and sel.format.background().style() == Qt.BrushStyle.NoBrush,
              str(sel.format.background().style()) if sel else "None")

        # 跳到圖表那一筆：該張要換成強調色
        render_calls.clear()
        target = dbar._matches.index(lit_pos)
        dbar._current_index = (target - 1) % len(dbar._matches)
        dbar.search(forward=True)
        pump(300)
        check("跳到圖表那一筆時該張改用強調色",
              dbar._pushed.get(lit_key) is not None
              and dbar._pushed[lit_key].current_ordinal >= 0,
              str(dbar._pushed.get(lit_key)))

        # 捲動之後補畫新進畫面的圖
        render_calls.clear()
        dsv.browser.verticalScrollBar().setValue(4000)
        pump(dbar.SCROLL_DEBOUNCE_MS + 400)
        now_visible = visible_diagrams()
        check("捲動後補畫新進畫面的圖", len(render_calls) > 0,
              f"render {len(render_calls)} 次")
        check("捲動補畫也只做可見的",
              len(render_calls) <= len(now_visible) + 1,
              f"可見 {len(now_visible)} 張，render {len(render_calls)} 次")

        # 關掉搜尋要把圖還原
        dbar.deactivate()
        pump(300)
        restored = dsv.browser.document().resource(
            image_type, QUrl(f"mermaid:{lit_key}"))
        check("關掉搜尋後圖還原成沒有高亮的版本",
              highlight_pixels(restored) == 0 and not dbar._pushed,
              f"還剩 {highlight_pixels(restored)} 個高亮像素")
    finally:
        mermaid.render = real_render
        dsv.close()
        pump(300)
    _settings_handle().clear()

    # --- 完整計數：序號的順序、以及捲到圖裡那一筆 ---------------------------
    # 序列圖的參與者標籤上下各畫一排，兩排都會被標色，所以兩排各算一筆；
    # 但序號必須照畫面（上、訊息、下），不能照場景清單（上、下、訊息）
    seq_hits_src = ("sequenceDiagram\n  participant U as 使用者\n"
                    "  participant DB as 資料庫\n  U->>DB: 查詢\n"
                    "  loop 每次寫入\n    U->>DB: 更新資料庫\n  end")
    seq_hits_key = mermaid.register(mermaid.parse(seq_hits_src), seq_hits_src)
    seq_hits = mermaid.diagram_hits(seq_hits_key, font, 900, "資料庫")
    seq_scene = mermaid.scene_for(seq_hits_key, font)
    check("序列圖上下兩排參與者各算一筆（照畫面數）",
          len(seq_hits) == 3, f"{len(seq_hits)} 筆")
    check("序號照畫面由上而下，不是照場景清單的順序",
          [h.y for h in seq_hits] == sorted(h.y for h in seq_hits)
          and [h.item for h in seq_hits] != sorted(h.item for h in seq_hits),
          f"y={[round(h.y) for h in seq_hits]} item={[h.item for h in seq_hits]}")
    check("每一筆的矩形都落在含有搜尋詞的那個原語上",
          all("資料庫" in seq_scene.items[h.item].text for h in seq_hits),
          str([seq_scene.items[h.item].text for h in seq_hits]))
    twice_src = "graph TD\n  A[資料庫連到資料庫] --> B[結束]"
    twice_key = mermaid.register(mermaid.parse(twice_src), twice_src)
    twice_hits = mermaid.diagram_hits(twice_key, font, 900, "資料庫")
    check("同一個標籤裡出現兩次就算兩筆，且由左而右",
          len(twice_hits) == 2
          and twice_hits[0].item == twice_hits[1].item
          and twice_hits[0].x < twice_hits[1].x,
          f"{len(twice_hits)} 筆 x={[round(h.x) for h in twice_hits]}")

    narrow_hits = mermaid.diagram_hits(seq_hits_key, font, 120, "資料庫")
    want_scale = 120 / seq_scene.width
    check("欄寬變窄時命中座標跟著等比縮小（和畫出來的同一份算法）",
          len(narrow_hits) == len(seq_hits)
          and all(abs(n.y - h.y * want_scale) < 0.01
                  and abs(n.x - h.x * want_scale) < 0.01
                  for n, h in zip(narrow_hits, seq_hits)),
          f"比例 {want_scale:.3f} y={[round(h.y, 1) for h in narrow_hits]}")

    def current_top(img):
        """圖裡強調色那一塊的頂端 y（沒有就回 None）。"""
        want_name = _styles.palette("light")["find_current_bg"].lower()
        rows = [y for y in range(img.height()) for x in range(img.width())
                if img.pixelColor(x, y).name() == want_name]
        return min(rows) if rows else None

    drawn = [
        current_top(mermaid.render(seq_hits_key, "light", 900, font, 1.0,
                                   mermaid.Highlight("資料庫", False, False, k)))
        for k in range(len(seq_hits))
    ]
    check("第 k 筆的強調色就畫在 diagram_hits 說的第 k 個位置",
          all(top is not None and abs(top - h.y) <= 3
              for top, h in zip(drawn, seq_hits)),
          f"畫在 {drawn} vs 說在 {[round(h.y, 1) for h in seq_hits]}")

    # 捲到圖裡那一筆：用一張遠比視窗高的圖
    _settings_handle().clear()
    tall = os.path.join(tmp, "tall_diagram.md")
    with open(tall, "w", encoding="utf-8") as handle:
        handle.write("# 長圖\n\n```mermaid\ngraph TD\n")
        for k in range(20):
            word = "資料庫" if k in (0, 9, 19) else "步驟"
            handle.write(f"  N{k}[{word} {k}] --> N{k + 1}\n")
        handle.write("```\n")
    tallv = MarkdownViewer(tall)
    tallv.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    tallv.resize(1000, 700)
    tallv.show()
    pump(800)
    tallv.flush_pending_chunks()
    pump(300)
    tbar = tallv.find_bar
    tallv.show_find()
    pump(300)
    tbar.input.setText("資料庫")
    pump(tbar.DEBOUNCE_MS + 500)
    tdoc = tallv.browser.document()
    view_h = tallv.browser.viewport().height()
    tpos, tkey = tbar._diagram_images()[0]
    thits = mermaid.diagram_hits(
        tkey, tdoc.defaultFont(), tallv.browser.column_width(), "資料庫")
    check("整張圖只有一個字元，卻算得出圖裡的每一筆",
          len(thits) == 3 and tbar._matches.count(tpos) == 3
          and len(tbar._matches) == 3,
          f"圖裡 {len(thits)} 筆，_matches {tbar._matches}")
    check("前置：命中散佈得比一個視窗還開（不然測不到捲動）",
          thits[-1].y - thits[0].y > view_h,
          f"y={[round(h.y) for h in thits]} 視窗高 {view_h}")
    # 走使用者真正的路徑：在搜尋框裡按 Enter，一次前進一筆。
    # 手動指定索引測不到「連按 Enter 會不會被吃掉」。
    from PyQt6.QtTest import QTest

    tbar._current_index = tbar._matches.index(tpos)
    tbar.input.setFocus()
    ordinals, offsets = [], []
    for k in range(len(thits)):
        if k:
            QTest.keyClick(tbar.input, Qt.Key.Key_Return)
        else:
            tbar._goto_current()
        ordinals.append(tbar._hit_ordinal(tpos))
        pump(300)
        scrolled = tallv.browser.verticalScrollBar().value()
        block_top = tdoc.documentLayout().blockBoundingRect(
            tdoc.findBlock(tpos)).top()
        hit_y = block_top + thits[k].y
        offsets.append((k, round(hit_y), scrolled,
                        scrolled - 5 <= hit_y <= scrolled + view_h + 5))
    check("圖裡逐筆前進時序號依序遞增",
          ordinals == list(range(len(thits))), str(ordinals))
    check("按下一筆會捲到圖裡的那一個字（每一筆都進畫面）",
          all(row[3] for row in offsets), str(offsets))
    check("捲軸真的跟著那一筆走（不是三次都停在同一處）",
          len({row[2] for row in offsets}) == len(offsets),
          str([row[2] for row in offsets]))
    tallv.close()
    pump(300)
    _settings_handle().clear()

    mermaid.clear_caches()


# ===========================================================================
# 區塊：安裝檔
# ===========================================================================
def section_capture_exclusion(args) -> None:
    """標題列的攝影機鈕：錄影、截圖、螢幕分享擷取不到本程式的視窗。

    底層是 Windows 的 SetWindowDisplayAffinity。win32 那層拿一個真的原生視窗測
    （CreateWindowExW 一個隱藏的 STATIC，offscreen 下也有真 HWND）；viewer 那層
    offscreen 沒有真 HWND，把 win32.set_capture_excluded 換成替身，記下呼叫並
    回傳指定結果，驗按鈕、設定、狀態列、廣播、重建後重套、拖曳幽靈。實機的整條
    路徑由最後一條 onscreen_only 讀回原生狀態。
    """
    import ctypes
    from ctypes import wintypes

    from PyQt6.QtCore import QEventLoop, QPoint, QTimer
    from PyQt6.QtWidgets import QApplication

    from app import win32
    from app.language import t
    from app.window_manager import WindowManager

    app = QApplication.instance() or QApplication([])

    def pump(ms=150):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    # --- win32 層：真的原生視窗 -------------------------------------------
    u32 = ctypes.windll.user32
    u32.CreateWindowExW.restype = wintypes.HWND
    u32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    u32.DestroyWindow.argtypes = [wintypes.HWND]
    hwnd = u32.CreateWindowExW(0, "STATIC", "capture-probe", 0x00C00000,
                               0, 0, 120, 80, None, None, None, None)
    try:
        on = win32.set_capture_excluded(int(hwnd), True)
        read_on = win32.get_display_affinity(int(hwnd))
        off = win32.set_capture_excluded(int(hwnd), False)
        check("win32：排除時用 WDA_EXCLUDEFROMCAPTURE、回傳讀回的實際值；恢復時讀回 WDA_NONE",
              on == read_on == win32.WDA_EXCLUDEFROMCAPTURE and off == win32.WDA_NONE,
              f"on={on:#x} read={read_on:#x} off={off:#x}")
    finally:
        u32.DestroyWindow(hwnd)
    check("win32：無效的視窗代碼回 -1（呼叫端靠它判定失敗，不讓按鈕亮著說謊）",
          win32.set_capture_excluded(0, True) == -1
          and win32.set_capture_excluded(0x7FFFFFF0, True) == -1)

    # --- viewer 層：替身 -----------------------------------------------------
    real_set = win32.set_capture_excluded
    calls: list = []
    reply = {"value": win32.WDA_EXCLUDEFROMCAPTURE}

    def fake(window_id, excluded):
        calls.append((int(window_id), bool(excluded)))
        if not excluded:
            return win32.WDA_NONE
        return reply["value"]

    win32.set_capture_excluded = fake
    settings = _settings_handle()
    settings.remove(config.KEY_EXCLUDE_FROM_CAPTURE)
    mgr = WindowManager()
    windows = []
    try:
        a = mgr.create_window(SAMPLE)
        windows.append(a)
        pump(300)
        bar = a.title_bar
        layout = bar.layout()
        order = [layout.itemAt(i).widget() for i in range(layout.count())]
        check("標題列有攝影機鈕：可勾選、緊接在釘選鈕後面、預設未勾",
              bar.capture_button.isCheckable() and not bar.capture_button.isChecked()
              and order.index(bar.capture_button) == order.index(bar.pin_button) + 1,
              str(order.index(bar.capture_button)))
        b = mgr.create_window(README)
        windows.append(b)
        pump(300)
        calls.clear()
        bar.capture_button.click()
        pump(100)
        hwnds = {int(a.winId()), int(b.winId())}
        check("按下攝影機鈕：所有視窗都套上排除、按鈕都亮、設定寫入、狀態列說明",
              {c for c in calls if c[1]} == {(h, True) for h in hwnds}
              and a.title_bar.capture_button.isChecked() and b.title_bar.capture_button.isChecked()
              and settings.value(config.KEY_EXCLUDE_FROM_CAPTURE, False, type=bool)
              and a.status_label.text() == t("status.captureHidden"),
              f"calls={calls} status={a.status_label.text()!r}")
        check("拖曳幽靈的旗標跟著同步（兩個視窗的分頁列）",
              a.tab_bar.exclude_from_capture and b.tab_bar.exclude_from_capture)

        calls.clear()
        c = mgr.create_window(SAMPLE)
        windows.append(c)
        pump(300)
        check("開著排除時新開的視窗：一出現就套上（showEvent），按鈕也是亮的",
              (int(c.winId()), True) in calls and c.title_bar.capture_button.isChecked(),
              str(calls))

        # 拖曳幽靈：走真的拖曳手勢建出幽靈
        calls.clear()
        tb = c.tab_bar
        tb._on_drag_started(tb._buttons[0])
        far = tb.mapToGlobal(QPoint(10, tb.height() + 200))
        tb._on_drag_moved(far)
        pump(50)
        ghost = tb._ghost
        ghost_hit = ghost is not None and (int(ghost.winId()), True) in calls
        tb.cancel_active_drag()
        pump(50)
        check("拖曳分頁時的幽靈（自己的頂層視窗，帶縮圖與檔名）也一起排除",
              ghost_hit, str(calls))

        # 釘選的後備路徑會重建原生視窗：擷取設定要重套
        real_topmost = win32.set_topmost
        win32.set_topmost = lambda *_a, **_k: False
        try:
            calls.clear()
            c.set_always_on_top(True)
            pump(200)
            reapplied = (int(c.winId()), True) in calls
            c.set_always_on_top(False)
            pump(200)
        finally:
            win32.set_topmost = real_topmost
        check("釘選退回 Qt 旗標（會重建原生視窗）之後，擷取排除重新套上",
              reapplied, str(calls))

        calls.clear()
        b.title_bar.capture_button.click()
        pump(100)
        check("在另一個視窗按掉：所有視窗恢復、按鈕都熄、設定寫回 False、狀態列說明",
              {c2 for c2 in calls} >= {(int(w.winId()), False) for w in (a, b, c)}
              and not any(w.title_bar.capture_button.isChecked() for w in (a, b, c))
              and not settings.value(config.KEY_EXCLUDE_FROM_CAPTURE, True, type=bool)
              and b.status_label.text() == t("status.captureVisible"),
              f"calls={calls} status={b.status_label.text()!r}")

        reply["value"] = win32.WDA_MONITOR
        a.title_bar.capture_button.click()
        pump(100)
        check("舊版 Windows 只能變黑（WDA_MONITOR）：仍算開啟，狀態列講清楚只是變黑",
              a.title_bar.capture_button.isChecked()
              and a.status_label.text() == t("status.captureBlackout"),
              a.status_label.text())
        a.title_bar.capture_button.click()
        pump(100)

        reply["value"] = -1
        calls.clear()
        a.title_bar.capture_button.click()
        pump(100)
        check("系統不支援（讀回失敗）：按鈕彈回未勾、設定不寫、不推給別的視窗、狀態列說無法",
              not a.title_bar.capture_button.isChecked()
              and not settings.value(config.KEY_EXCLUDE_FROM_CAPTURE, False, type=bool)
              and not b.title_bar.capture_button.isChecked()
              and all(cid == int(a.winId()) for cid, _ in calls)
              and a.status_label.text() == t("status.captureFailed"),
              f"calls={calls} status={a.status_label.text()!r}")
    finally:
        win32.set_capture_excluded = real_set
        for w in windows:
            try:
                w.close()
            except RuntimeError:
                pass
        pump(200)
        settings.remove(config.KEY_EXCLUDE_FROM_CAPTURE)

    # --- 實機：真的原生視窗讀回 -------------------------------------------
    if onscreen_only("攝影機鈕在真視窗上讀回 WDA_EXCLUDEFROMCAPTURE"):
        mgr2 = WindowManager()
        w = mgr2.create_window(SAMPLE)
        pump(400)
        w.title_bar.capture_button.click()
        pump(150)
        got = win32.get_display_affinity(int(w.winId()))
        w.title_bar.capture_button.click()
        pump(150)
        back = win32.get_display_affinity(int(w.winId()))
        check("攝影機鈕在真視窗上讀回 WDA_EXCLUDEFROMCAPTURE，按掉讀回 WDA_NONE",
              got == win32.WDA_EXCLUDEFROMCAPTURE and back == win32.WDA_NONE,
              f"{got:#x} → {back:#x}")
        w.close()
        pump(200)
        _settings_handle().remove(config.KEY_EXCLUDE_FROM_CAPTURE)


def section_tab_shortcuts(args) -> None:
    """Ctrl+Shift+T 重開剛關掉的分頁、Ctrl+1…9 跳分頁——瀏覽器使用者的肌肉記憶。

    「最近關閉」堆疊每個視窗一份、最多 config.MAX_CLOSED_TABS 筆；只記「使用者關閉
    且存檔詢問通過」的分頁（記錄點在 _ask_save_pasted 之後、pop 之前）；拖到別的
    視窗不是關閉，不記。貼上的分頁記原文：選「不儲存」關掉後，Ctrl+Shift+T 是找回
    它的最後一道安全網。獨立成一個小區塊：關貼上分頁會經過模態詢問，替身在這裡
    自己裝、自己還原，突變跑一次只要幾秒。
    """
    import shutil

    from PyQt6.QtCore import QEventLoop, QSettings, QTimer
    from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

    from app import document
    from app.language import t
    from app.viewer import MarkdownViewer

    app = QApplication.instance() or QApplication([])

    def pump(ms=150):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    NL = "\n"
    _SB = QMessageBox.StandardButton
    _real_question = QMessageBox.question
    _real_get_save = QFileDialog.getSaveFileName
    ask_calls: list = []
    reply: dict = {"answer": _SB.Discard, "path": ""}
    QMessageBox.question = staticmethod(
        lambda parent, title, text, buttons=_SB.Ok, default=_SB.NoButton:
        (ask_calls.append(text), reply["answer"])[1])
    QFileDialog.getSaveFileName = staticmethod(
        lambda parent=None, caption="", directory="", filter="", *a, **k: (reply["path"], filter))
    work = tempfile.mkdtemp(prefix="mdshort-")
    docs = []
    for n in range(12):
        path = os.path.join(work, f"d{n:02d}.md")
        with open(path, "w", encoding="utf-8") as handle:
            # 每行後面要空一行才是各自一段；連在一起 Markdown 會併成一段，文件捲不動，
            # 「還原捲動」就會變成 0 對 0 的空比較。
            handle.write(f"# 文件 {n}" + NL + NL + (f"第 {n} 份的內文行。" + NL + NL) * 80)
        docs.append(path)
    try:
        v = MarkdownViewer(docs[0])
        v.resize(1000, 700)
        v.show()
        pump(300)
        for path in docs[1:4]:
            v.open_path(path, new_tab=True)
            pump(80)
        # d00 d01 d02 d03，作用中是最後一個
        v.activate_tab_by_number(1)
        pump(80)
        first = v._active
        v.activate_tab_by_number(9)
        pump(80)
        last = v._active
        v.activate_tab_by_number(3)
        pump(80)
        before = v._active
        v.activate_tab_by_number(7)
        pump(80)
        check("Ctrl+1 切到第一個、Ctrl+9 切到最後一個、Ctrl+7 超出範圍不動作",
              first == 0 and last == v.tab_count() - 1 and v._active == before == 2,
              f"1→{first} 9→{last} 7→{v._active}（之前 {before}）")

        # 關中間那個再重開：位置與捲動都要對
        v.activate_tab(1)
        pump(80)
        bar = v.browser.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        pump(80)
        ratio = v._tabs[1].scroll_ratio()
        v.close_tab_at(1)
        pump(80)
        gone = v.tab_count()
        v.reopen_closed_tab()
        pump(400)
        v.flush_pending_chunks()
        pump(200)
        check("關掉中間的分頁再 Ctrl+Shift+T：插回原位、切過去、捲動位置還原",
              gone == 3 and v.tab_count() == 4 and v._active == 1
              and v._tabs[1].path == docs[1]
              and ratio > 0.3 and abs(v._tabs[1].scroll_ratio() - ratio) < 0.05,
              f"tabs {gone}→{v.tab_count()} active={v._active} "
              f"path={os.path.basename(v._tabs[1].path or '')} ratio {ratio:.2f}→{v._tabs[1].scroll_ratio():.2f}")

        # 連關兩個，依序重開是後進先出
        v.close_tab_at(3)
        pump(80)
        v.close_tab_at(2)
        pump(80)
        v.reopen_closed_tab()
        pump(200)
        first_back = v._tabs[v._active].path
        v.reopen_closed_tab()
        pump(200)
        second_back = v._tabs[v._active].path
        check("連關兩個再連按兩次 Ctrl+Shift+T：先回來的是最後關的（後進先出）",
              first_back == docs[2] and second_back == docs[3] and v.tab_count() == 4,
              f"{os.path.basename(first_back or '')} 然後 {os.path.basename(second_back or '')}")

        # 上限 10：關 12 個，只留最新的 10 筆
        for path in docs[4:]:
            v.open_path(path, new_tab=True)
            pump(40)
        v._closed_tabs.clear()
        while v.tab_count() > 1:
            v.close_tab_at(v.tab_count() - 1)
            pump(30)
        check(f"堆疊上限 {config.MAX_CLOSED_TABS} 筆：關掉 11 個只留最新的 {config.MAX_CLOSED_TABS} 個，最舊的被丟掉",
              len(v._closed_tabs) == config.MAX_CLOSED_TABS
              and v._closed_tabs[-1].path == docs[1]
              and all(e.path != docs[11] for e in v._closed_tabs),
              f"{len(v._closed_tabs)} 筆，最新 {os.path.basename(v._closed_tabs[-1].path or '')}")
        v._closed_tabs.clear()

        # 貼上分頁：取消不記、不儲存後找得回來、存成檔案後記的是路徑
        v.new_tab()
        pump(80)
        QApplication.clipboard().setText("# 貼上的標題" + NL + NL + "貼上的內文 **粗體**" + NL)
        v.paste_markdown()
        pump(200)
        pasted_index = v._active
        reply["answer"] = _SB.Cancel
        asked = len(ask_calls)
        v.close_tab_at(pasted_index)
        pump(80)
        check("關貼上分頁按「取消」：分頁留著、堆疊不多一筆（記錄點在詢問之後）",
              len(ask_calls) == asked + 1 and v.tab_count() == 2 and not v._closed_tabs,
              f"問了 {len(ask_calls) - asked} 次 tabs={v.tab_count()} 堆疊={len(v._closed_tabs)}")
        reply["answer"] = _SB.Discard
        v.close_tab_at(pasted_index)
        pump(80)
        v.reopen_closed_tab()
        pump(300)
        back = v._tabs[v._active]
        check("貼上分頁選「不儲存」關掉後 Ctrl+Shift+T 找得回來：仍是貼上分頁、原文一字不差",
              v.tab_count() == 2 and back.pasted and back.path is None
              and back.text == "# 貼上的標題" + NL + NL + "貼上的內文 **粗體**" + NL
              and "貼上的標題" in v.browser.toPlainText(),
              f"pasted={back.pasted} path={back.path} text={back.text[:20]!r}")
        reply["answer"] = _SB.Save
        reply["path"] = os.path.join(work, "saved.md")
        v.close_tab_at(v._active)
        pump(120)
        entry = v._closed_tabs[-1] if v._closed_tabs else None
        check("貼上分頁選「儲存」再關：堆疊記的是存好的路徑、不再是貼上文字",
              entry is not None and not entry.pasted and entry.text == ""
              and os.path.normcase(entry.path or "") == os.path.normcase(reply["path"])
              and os.path.isfile(reply["path"]),
              f"{entry}")
        v._closed_tabs.clear()

        # 拖到別的視窗（take_tab）不是關閉，不記；空白歡迎分頁也不記
        v.open_path(docs[5], new_tab=True)
        pump(80)
        moved = v.take_tab(v._active)
        pump(80)
        v.new_tab()
        pump(80)
        v.close_tab_at(v._active)
        pump(80)
        check("take_tab 拖走的分頁與空白歡迎分頁都不進堆疊",
              moved is not None and moved.path == docs[5] and not v._closed_tabs,
              f"堆疊={len(v._closed_tabs)}")
        moved.browser.deleteLater()

        v.reopen_closed_tab()
        pump(80)
        check("堆疊空時 Ctrl+Shift+T 不崩、分頁數不變、狀態列提示沒有可重開的分頁",
              v.tab_count() == 1 and v.status_label.text() == t("status.noClosedTab"),
              f"tabs={v.tab_count()} status={v.status_label.text()!r}")

        from PyQt6.QtGui import QShortcut as _QShortcut
        bound = {s.key().toString() for s in v.findChildren(_QShortcut)}
        wanted = {"Ctrl+Shift+T"} | {f"Ctrl+{n}" for n in range(1, 10)}
        check("Ctrl+Shift+T 與 Ctrl+1…9 真的綁在視窗上（上面的檢查直接呼叫方法，綁定漏了也不會紅）",
              wanted <= bound, str(sorted(wanted - bound)))

        welcome = document.render_welcome()
        check("歡迎頁的快速鍵表列出 Ctrl+Shift+T 與 Ctrl+1…9",
              t("welcome.sc.reopenTab") in welcome and t("welcome.scDesc.jumpTab") in welcome)
        check("錯誤頁的按鍵說明把「Ctrl+W 關閉視窗」改正為關閉分頁（兩種語言）",
              "關閉分頁" in t("error.keys") and "關閉視窗" not in t("error.keys"))
        v.close()
        pump(200)
    finally:
        QMessageBox.question = _real_question
        QFileDialog.getSaveFileName = _real_get_save
        shutil.rmtree(work, ignore_errors=True)
        _settings_handle().clear()


def section_watch(args) -> None:
    """檔案監看不再安靜失效：三層（檔案事件、目錄事件、輪詢）與消失／回來的三態。

    以前 addPath 的回傳值沒人看（掛失敗沒人知道），檔案被刪、改名走開或磁碟拔掉時
    分頁停在舊內容、狀態列還顯示原本的修改時間裝作是最新的。比對與重讀集中在
    viewer._reload_changed_tabs；這裡直接呼叫它（與 _on_poll_timeout）讓時序可控，
    只留一條真的計時器檢查證明輪詢會自己跑。
    """
    import logging
    import shutil

    from PyQt6.QtCore import QEventLoop, QSettings, QTimer
    from PyQt6.QtWidgets import QApplication

    from app import document
    from app.document_tab import DocumentTab
    from app.language import t
    from app.viewer import MarkdownViewer

    app = QApplication.instance() or QApplication([])

    def pump(ms=120):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    def write(path, text):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    NL = "\n"
    _settings_handle().clear()
    work = tempfile.mkdtemp(prefix="mdwatch-")
    main_path = os.path.join(work, "a.md")
    side_path = os.path.join(work, "b.md")
    write(main_path, "# 第一版" + NL + NL + "內容一" + NL)
    write(side_path, "# 旁邊" + NL + NL + "旁邊一" + NL)
    v = None
    try:
        v = MarkdownViewer(main_path)
        v.resize(900, 600)
        v.show()
        pump(300)
        check("開檔後三層都在：watcher 掛了檔案與資料夾、輪詢計時器在跑、沒有退化",
              main_path in v._watcher.files() and work in v._watcher.directories()
              and v._poll_timer.isActive() and not v._watch_degraded,
              f"files={len(v._watcher.files())} dirs={len(v._watcher.directories())} "
              f"poll={v._poll_timer.isActive()} degraded={v._watch_degraded}")

        title_before = v.windowTitle()
        os.remove(main_path)
        v._reload_changed_tabs()
        pump(80)
        check("檔案被刪：分頁標成消失、內容留著、狀態列改提示「檔案已不存在」、標題不變",
              v._tab.missing and "第一版" in v.browser.toPlainText()
              and v.status_label.text() == t("status.fileMissing")
              and v.windowTitle() == title_before,
              f"missing={v._tab.missing} status={v.status_label.text()!r}")

        write(main_path, "# 第二版" + NL + NL + "內容二" + NL)
        v._reload_changed_tabs()
        pump(200)
        check("檔案回來：自動重讀到新內容、消失提示清掉",
              not v._tab.missing and "第二版" in v.browser.toPlainText()
              and v.status_label.text() != t("status.fileMissing"),
              f"missing={v._tab.missing} text={v.browser.toPlainText()[:12]!r}")

        stamp = v._tab.file_stamp
        os.rename(main_path, main_path + ".bak")
        v._reload_changed_tabs()
        pump(50)
        went_missing = v._tab.missing
        os.rename(main_path + ".bak", main_path)
        v._reload_changed_tabs()
        pump(200)
        check("改名走開又改回來（內容與時戳都沒變）：照樣算回來、重讀並清提示（靠 missing 旗標，不靠 stamp 差異）",
              went_missing and not v._tab.missing and v._tab.stamp() == stamp
              and v.status_label.text() != t("status.fileMissing"),
              f"走開 missing={went_missing} 回來 missing={v._tab.missing} stamp相同={v._tab.stamp() == stamp}")

        v._unwatch_all()
        write(main_path, "# 第三版" + NL + NL + "內容三" + NL)
        v._on_poll_timeout()
        pump(200)
        check("watcher 被清空（模擬整批掛失敗）：輪詢仍抓到變動並重讀",
              "第三版" in v.browser.toPlainText() and main_path in v._watcher.files(),
              f"text={v.browser.toPlainText()[:12]!r} 重掛={main_path in v._watcher.files()}")

        # 真的計時器：把間隔縮短，證明輪詢會自己跑、不靠任何檔案事件
        v._unwatch_all()
        v._watcher.blockSignals(True)
        v._poll_timer.start(150)
        write(main_path, "# 第四版" + NL + NL + "內容四" + NL)
        pump(700)
        v._watcher.blockSignals(False)
        check("輪詢真的會自己跑：watcher 全清、訊號封住，改檔後 0.7 秒內仍重讀到新內容",
              "第四版" in v.browser.toPlainText(), v.browser.toPlainText()[:12])
        v._poll_timer.start(config.WATCH_POLL_MS)

        real_read = document.read_text_file

        def _boom(path):
            raise document.DocumentError("error.readFailed", path=path, error="模擬")

        document.read_text_file = _boom
        try:
            write(main_path, "# 第五版" + NL)
            v._on_poll_timeout()
            first = v._reload_timer.isActive()
            pump(450)
            v._on_poll_timeout()
            second = v._reload_timer.isActive()
        finally:
            document.read_text_file = real_read
        check("讀檔失敗的重試有界：同一個版本只排一次 300ms 重試，之後不再排（以前會每 300ms 無限重試、每輪凍結 100ms）",
              first and not second, f"第一次={first} 第二次={second}")
        v._on_poll_timeout()
        pump(200)

        class _Count(logging.Handler):
            def __init__(self):
                super().__init__()
                self.n = 0

            def emit(self, record):
                self.n += 1

        counter = _Count()
        logging.getLogger("app.viewer").addHandler(counter)
        real_add = v._watcher.addPath
        # 只讓「檔案」掛失敗、資料夾照掛：兩者都失敗的話，實作只看資料夾那條的回傳值
        # 也能過，抓不到「檔案那條沒看回傳值」的漏洞。
        v._watcher.addPath = lambda path: False if os.path.isfile(path) else real_add(path)
        try:
            v._watch_files()
            v._watch_files()
            v._on_poll_timeout()
            degraded = v._watch_degraded
            logged = counter.n
        finally:
            v._watcher.addPath = real_add
            logging.getLogger("app.viewer").removeHandler(counter)
        v._watch_files()
        check("addPath 回 False：標成退化、連續三輪只記一次 log；恢復後旗標清掉",
              degraded and logged == 1 and not v._watch_degraded,
              f"degraded={degraded} 記錄={logged} 恢復後={v._watch_degraded}")

        v.adopt_tab(DocumentTab(main_path))
        pump(200)
        v._watch_files()
        check("同一個路徑開在兩個分頁（跨視窗合併會出現）：只掛一次、不算掛失敗",
              v.tab_count() == 2 and not v._watch_degraded
              and sum(1 for f in v._watcher.files() if os.path.normcase(f) == os.path.normcase(main_path)) == 1,
              f"tabs={v.tab_count()} degraded={v._watch_degraded} files={v._watcher.files()}")
        v.close_tab_at(1)
        pump(80)

        v.open_path(side_path, new_tab=True)
        pump(150)
        v.activate_tab(0)
        pump(80)
        write(side_path, "# 旁邊" + NL + NL + "旁邊二" + NL)
        v._reload_changed_tabs()
        pump(80)
        side_tab = v._tabs[1]
        unloaded = not side_tab.loaded
        v.activate_tab(1)
        pump(200)
        check("背景分頁的檔案變了：只標成待重讀不當場轉換，切過去才讀到新內容",
              unloaded and "旁邊二" in v.browser.toPlainText(),
              f"loaded={not unloaded} text={v.browser.toPlainText()[:10]!r}")

        v.set_auto_reload(False)
        off = (not v._watcher.files(), not v._watcher.directories(), not v._poll_timer.isActive())
        v.set_auto_reload(True)
        check("關掉自動重載：監看清空、輪詢停；重新打開：重掛、輪詢重起",
              all(off) and v._watcher.files() and v._poll_timer.isActive(),
              f"關={off} 開 files={len(v._watcher.files())} poll={v._poll_timer.isActive()}")

        v.close()
        pump(200)
        check("關窗時後備輪詢計時器停了（和另外四個計時器一致）", not v._poll_timer.isActive())
        v = None

        # 純還原啟動：分頁集合第一次成形的地方以前沒呼 _watch_files
        settings = _settings_handle()
        settings.setValue(config.KEY_RESTORE_TABS, True)
        settings.setValue(config.KEY_OPEN_TABS, [main_path, side_path])
        settings.setValue(config.KEY_ACTIVE_TAB, 0)
        settings.sync()
        restored = MarkdownViewer()
        restored.resize(900, 600)
        restored.show()
        pump(300)
        check("純還原啟動（命令列沒帶檔案）的分頁也有監看與輪詢（以前這條路徑整批漏掉）",
              restored.tab_count() == 2 and main_path in restored._watcher.files()
              and restored._poll_timer.isActive(),
              f"tabs={restored.tab_count()} files={len(restored._watcher.files())} poll={restored._poll_timer.isActive()}")
        restored.close()
        pump(150)
    finally:
        if v is not None:
            v.close()
            pump(100)
        shutil.rmtree(work, ignore_errors=True)
        _settings_handle().clear()


def section_portable(args) -> None:
    """可攜版真的可攜：exe 旁有 portable.txt 時設定與紀錄都存在旁邊的 data。

    以前可攜版 zip 跑起來和安裝版寫同一個登錄樹與 %LOCALAPPDATA%，拔掉隨身碟
    留痕跡、兩邊並用互相蓋工作階段。判定與儲存後端集中在 app/resources.py：
    portable_root()（環境變數 MDREADER_PORTABLE_ROOT 最優先，其次 frozen 且 exe
    旁有標記檔）、user_data_dir()、make_settings()（全專案唯一的 QSettings 建構點）。
    測試用環境變數指到暫存目錄，不碰真的 exe。
    """
    import glob
    import importlib
    import re as _re

    from PyQt6.QtCore import QByteArray, QCoreApplication, QSettings

    QCoreApplication.instance() or QCoreApplication([])
    from app import resources

    # --- 靜態：打包腳本與建構點 -------------------------------------------
    ps1 = open(os.path.join(PROJECT_ROOT, "build.ps1"), encoding="utf-8-sig").read()
    check("build.ps1：可攜版 zip 步驟會寫出 portable.txt 並用 -Update 加進 zip 的根",
          'Join-Path $env:TEMP "portable.txt"' in ps1
          and _re.search(r"Compress-Archive -Path \$marker -DestinationPath \$zip -Update", ps1)
          is not None)
    marker_lines = [l for l in ps1.splitlines() if "portable.txt" in l]
    check("build.ps1：標記檔不寫進 dist\\MarkdownReader-onedir（放進去會被安裝檔一起裝走）",
          marker_lines and not any("onedir" in l for l in marker_lines),
          " | ".join(l.strip() for l in marker_lines)[:160])
    sites = {
        "main.py": os.path.join(PROJECT_ROOT, "main.py"),
        "app/viewer.py": os.path.join(PROJECT_ROOT, "app", "viewer.py"),
        "tools/benchmark_startup.py": os.path.join(PROJECT_ROOT, "tools", "benchmark_startup.py"),
    }
    bad_sites = [name for name, path in sites.items()
                 if "resources.make_settings()" not in open(path, encoding="utf-8").read()]
    check("三個 QSettings 建構點（main.py、viewer.py、benchmark_startup.py）都走 resources.make_settings()",
          not bad_sites, str(bad_sites))
    direct = []
    # 要找的字面拆開拼，免得測試檔自己也被「把直接建構換成工廠」的全域取代改到
    direct_literal = "QSettings(" + "config.ORG_NAME, config.APP_NAME)"
    for path in glob.glob(os.path.join(PROJECT_ROOT, "app", "*.py")) + list(sites.values()):
        if direct_literal in open(path, encoding="utf-8").read():
            direct.append(os.path.relpath(path, PROJECT_ROOT).replace("\\", "/"))
    check("直接建構 QSettings(ORG_NAME, APP_NAME) 的只剩 app/resources.py（可攜判定一處決定，別處繞不過）",
          direct == ["app/resources.py"], str(direct))

    # --- 行程內：模式判定與儲存後端 ---------------------------------------
    saved_env = {k: os.environ.get(k) for k in ("MDREADER_PORTABLE_ROOT", "LOCALAPPDATA")}
    fake_local = tempfile.mkdtemp(prefix="mdport-local-")
    os.environ["LOCALAPPDATA"] = fake_local          # 退回時記的 error.log 不要寫進真的目錄
    os.environ.pop("MDREADER_PORTABLE_ROOT", None)
    try:
        importlib.reload(resources)
        normal = resources.make_settings()
        check("沒設環境變數、非打包執行＝一般模式：portable_root 是 None、設定走登錄式",
              resources.portable_root() is None
              and normal.format() == QSettings.Format.NativeFormat,
              f"{resources.portable_root()} {normal.format()}")
        del normal

        root = tempfile.mkdtemp(prefix="mdport-")
        os.environ["MDREADER_PORTABLE_ROOT"] = root
        importlib.reload(resources)
        data_dir = os.path.join(os.path.abspath(root), "data")
        check("環境變數指到目錄＝可攜模式：user_data_dir 是 <根>\\data 且已建出",
              resources.portable_root() == os.path.abspath(root)
              and os.path.normcase(resources.user_data_dir()) == os.path.normcase(data_dir)
              and os.path.isdir(data_dir),
              resources.user_data_dir())
        ini = resources.make_settings()
        check("可攜模式的設定是 <根>\\data\\settings.ini（IniFormat），不碰登錄檔",
              ini.format() == QSettings.Format.IniFormat
              and os.path.normcase(os.path.normpath(ini.fileName()))
              == os.path.normcase(os.path.join(data_dir, "settings.ini")),
              f"{ini.format()} {ini.fileName()}")
        geometry = QByteArray(b"\x01\x00\xff\x7f")
        tabs = [r"C:\a b\x.md", r"D:\c,d\y.md"]
        ini.setValue(config.KEY_GEOMETRY, geometry)
        ini.setValue(config.KEY_OPEN_TABS, tabs)
        ini.setValue("probe/one", [r"C:\only.md"])
        ini.setValue("probe/empty", [])
        ini.sync()
        del ini
        back = resources.make_settings()
        geometry_back = back.value(config.KEY_GEOMETRY)
        check("ini 往返：視窗幾何讀回仍是 QByteArray 且位元組相等；含空白與逗號的分頁路徑逐字相符；單元素與空清單也還是 list",
              isinstance(geometry_back, QByteArray) and bytes(geometry_back) == bytes(geometry)
              and back.value(config.KEY_OPEN_TABS, [], type=list) == tabs
              and back.value("probe/one", [], type=list) == [r"C:\only.md"]
              and back.value("probe/empty", [], type=list) == [],
              f"{type(geometry_back).__name__} {back.value(config.KEY_OPEN_TABS)}")
        del back

        # 退回：data 的位置被一個檔案佔著，建不出目錄
        blocked = tempfile.mkdtemp(prefix="mdport-ro-")
        open(os.path.join(blocked, "data"), "w").close()
        os.environ["MDREADER_PORTABLE_ROOT"] = blocked
        importlib.reload(resources)
        fell_back = resources.make_settings()
        log_path = os.path.join(fake_local, "MarkdownReader", "error.log")
        log_text = open(log_path, encoding="utf-8").read() if os.path.isfile(log_path) else ""
        resources.make_settings()  # 再叫一次：那一行只能記一次
        log_again = open(log_path, encoding="utf-8").read() if os.path.isfile(log_path) else ""
        check("可攜目錄寫不進去＝退回一般模式（登錄式）不崩潰，並在一般位置的 error.log 記一行、只記一次",
              fell_back.format() == QSettings.Format.NativeFormat
              and "已退回一般模式" in log_text
              and log_again.count("已退回一般模式") == 1,
              f"{fell_back.format()} 記錄次數={log_again.count('已退回一般模式')}")
        del fell_back
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        importlib.reload(resources)

    # --- 子行程：真的主視窗在可攜模式下跑一遍 -----------------------------
    # 真登錄檔是使用者的設定，不清它：winreg 直讀前後快照，事後比對沒有任何值被動。
    # 視窗尺寸帶 PID：繞過工廠的實作會把幾何寫進真登錄檔，尺寸每次不同才保證寫進去的
    # 值和既有的不一樣、比對得出來（同樣的 offscreen 視窗寫兩次，第二次看不出差異）。
    real_registry_before = _registry_snapshot()   # winreg 直讀，見 _registry_snapshot 的說明
    child_root = tempfile.mkdtemp(prefix="mdport-child-")
    body = '''
        from app import resources
        v = MarkdownViewer(SAMPLE)
        v.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        v.resize(640 + os.getpid() % 97, 480 + os.getpid() % 89)
        v.show(); pump(400)
        print("ROOT", resources.portable_root())
        QTimer.singleShot(300, v.close)
        app.exec()
        print("CLOSED 1")
    '''
    code, out, err = run_child("portable", body, env={"MDREADER_PORTABLE_ROOT": child_root})
    got = child_values(out)
    ini_path = os.path.join(child_root, "data", "settings.ini")
    ini_text = open(ini_path, encoding="utf-8").read() if os.path.isfile(ini_path) else ""
    real_registry_after = _registry_snapshot()
    real_changed = sorted(k for k in set(real_registry_before) | set(real_registry_after)
                          if real_registry_before.get(k) != real_registry_after.get(k))
    check("子行程帶 MDREADER_PORTABLE_ROOT 開真的主視窗再關掉：幾何寫進 <根>\\data\\settings.ini，真登錄檔一個值都沒動（winreg 直讀，不經 Qt 的快取）",
          code == 0 and got.get("CLOSED") == "1"
          and os.path.normcase(got.get("ROOT", "")) == os.path.normcase(os.path.abspath(child_root))
          and "geometry" in ini_text and not real_changed,
          f"code={code} ini={'有' if ini_text else '無'} 真登錄檔被改的鍵={real_changed[:3]} {err[-200:] if code else ''}")

    # --- import 期是葉節點（乾淨的直譯器，不帶 QApplication 的標頭）------------
    leaf = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); import app.resources; "
         "print('QTCORE', 'PyQt6.QtCore' in sys.modules)", PROJECT_ROOT],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    check("import app.resources 不會載入 QtCore（main.py 的轉交快路徑與崩潰紀錄路徑都靠它保持輕量）",
          leaf.returncode == 0 and "QTCORE False" in leaf.stdout,
          f"code={leaf.returncode} {leaf.stdout.strip()} {leaf.stderr[-160:] if leaf.returncode else ''}")


def section_installer(args) -> None:
    """安裝檔的動態檢查：編譯測試變體、靜默安裝到暫存目錄、驗證、靜默反安裝、驗證。

    【完全不碰真正的關聯】測試變體把登錄根改到 HKCU\\Software\\SamHoTest、
    AppId 與群組名也換掉，所以就算開發機上裝著正式版，也不會被當成升級、
    不會被覆蓋、更不會在反安裝時被連坐刪除。先前用「reg export 備份、跑完 import
    還原」的想法不成立——import 是合併不是回滾，救不回被刪掉的鍵。

    需要 Inno Setup 6 的 ISCC.exe 與已打包的 dist\\MarkdownReader-onedir（含轉交器）；
    沒有就印 [略過] 明講並記進僅實機清單，不假裝通過。
    """
    import shutil
    import subprocess
    import tempfile
    import time
    import winreg

    candidates = (
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Inno Setup 6", "ISCC.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
    )
    iscc = next((p for p in candidates if os.path.isfile(p)), None)
    onedir = os.path.join(PROJECT_ROOT, "dist", "MarkdownReader-onedir")
    internal = os.path.join(onedir, "_internal")
    if os.path.isdir(internal):
        leftovers = [n for n in os.listdir(internal)
                     if n.lower().startswith(("libcrypto-", "libssl-", "_ssl.", "_hashlib."))]
        check("打包產物裡沒有 OpenSSL（libcrypto／libssl／_ssl／_hashlib）",
              not leftovers, str(leftovers))
        check("打包產物裡沒有 TLS 外掛目錄",
              not os.path.isdir(os.path.join(internal, "PyQt6", "Qt6", "plugins", "tls")))
        translations = os.path.join(internal, "PyQt6", "Qt6", "translations")
        check("打包產物的 Qt 翻譯檔只剩 qtbase_zh_TW.qm",
              os.path.isdir(translations) and os.listdir(translations) == ["qtbase_zh_TW.qm"],
              str(os.listdir(translations)) if os.path.isdir(translations) else "無目錄")
    else:
        label = "打包產物瘦身檢查（需要 dist\\MarkdownReader-onedir）"
        _SKIP.append(label)
        print(f"    [略過] {label}")
    if iscc is None or not os.path.isfile(os.path.join(onedir, "MarkdownOpen.exe")):
        label = "安裝檔動態檢查（需要 Inno Setup 6 與 dist\\MarkdownReader-onedir 含轉交器）"
        _SKIP.append(label)
        print(f"    [略過] {label}")
        return

    test_root = r"Software\SamHoTest"

    def reg_value(subkey, name):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
                return winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None

    def reg_key_exists(subkey):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey):
                return True
        except OSError:
            return False

    def reg_delete_tree(subkey):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as key:
                children = []
                index = 0
                while True:
                    try:
                        children.append(winreg.EnumKey(key, index))
                        index += 1
                    except OSError:
                        break
        except FileNotFoundError:
            return
        for child in children:
            reg_delete_tree(subkey + "\\" + child)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)

    real_key = r"Software\Classes\MarkdownReader.md\shell\open\command"
    real_before = reg_value(real_key, "")
    tmp = tempfile.mkdtemp(prefix="mdr-installer-")
    app_dir = os.path.join(tmp, "app")
    try:
        compile_args = [
            iscc, "/Q", "/DAppVersion=9.9.9",
            "/DAppId={{0E7C1F6A-2D3B-4C2B-9A1D-5E6F7A8B9C0D}",
            "/DGroupName=MarkdownReader-Test",
            "/DClassesRoot=" + test_root + r"\Classes",
            "/DAppRegRoot=" + test_root + r"\MarkdownReader",
            "/DRegisteredAppsKey=" + test_root + r"\RegisteredApplications",
            "/DUserDataDir=" + os.path.join(tmp, "userdata"),
            "/DOutputDir=" + tmp,
            "/DOutputBaseFilename=Setup-test",
            os.path.join(PROJECT_ROOT, "installer", "MarkdownReader.iss"),
        ]
        compiled = subprocess.run(compile_args, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=300)
        check("安裝檔動態：測試變體可編譯（登錄根改到 SamHoTest）",
              compiled.returncode == 0, (compiled.stdout + compiled.stderr)[-300:])
        if compiled.returncode != 0:
            return
        setup = os.path.join(tmp, "Setup-test.exe")
        installed = subprocess.run(
            [setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=" + app_dir],
            timeout=300)
        check("安裝檔動態：靜默安裝結束碼 0", installed.returncode == 0,
              str(installed.returncode))
        check("安裝檔動態：本體、轉交器、反安裝器、_internal 都裝進去",
              all(os.path.isfile(os.path.join(app_dir, name))
                  for name in ("MarkdownReader.exe", "MarkdownOpen.exe", "unins000.exe"))
              and os.path.isdir(os.path.join(app_dir, "_internal")))
        command = reg_value(test_root + r"\Classes\MarkdownReader.md\shell\open\command", "")
        check("安裝檔動態：關聯 command 指向安裝目錄的轉交器",
              command == '"' + os.path.join(app_dir, "MarkdownOpen.exe") + '" "%1"',
              str(command))
        check("安裝檔動態：六個副檔名的 OpenWithProgids 都登記了",
              all(reg_value(test_root + r"\Classes\{}\OpenWithProgids".format(ext),
                            "MarkdownReader.md") is not None
                  for ext in config.MARKDOWN_SUFFIXES))
        check("安裝檔動態：Capabilities 與 RegisteredApplications 齊全",
              reg_value(test_root + r"\MarkdownReader\Capabilities", "ApplicationName")
              == "Markdown Reader"
              and reg_value(test_root + r"\MarkdownReader\Capabilities\FileAssociations", ".md")
              == "MarkdownReader.md"
              and reg_value(test_root + r"\RegisteredApplications", "MarkdownReader")
              == test_root + r"\MarkdownReader\Capabilities")
        check("安裝檔動態：真正的關聯完全沒被動到",
              reg_value(real_key, "") == real_before, str(reg_value(real_key, "")))

        removed = subprocess.run(
            [os.path.join(app_dir, "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES",
             "/NORESTART"], timeout=300)
        check("安裝檔動態：靜默反安裝結束碼 0", removed.returncode == 0,
              str(removed.returncode))
        # 反安裝器會先把自己複製到暫存目錄再接手，原行程先退出；等它真的收完尾
        for _ in range(75):
            if (not os.path.isfile(os.path.join(app_dir, "MarkdownReader.exe"))
                    and not reg_key_exists(test_root + r"\Classes\MarkdownReader.md")):
                break
            time.sleep(0.2)
        check("安裝檔動態：反安裝後 ProgID 整棵刪除",
              not reg_key_exists(test_root + r"\Classes\MarkdownReader.md"))
        check("安裝檔動態：反安裝後副檔名鍵本身保留、空掉的 OpenWithProgids 清掉",
              reg_key_exists(test_root + r"\Classes\.md")
              and not reg_key_exists(test_root + r"\Classes\.md\OpenWithProgids"))
        check("安裝檔動態：反安裝後 Capabilities 刪、設定父鍵保留（預設不清設定）",
              not reg_key_exists(test_root + r"\MarkdownReader\Capabilities")
              and reg_key_exists(test_root + r"\MarkdownReader"))
        check("安裝檔動態：反安裝後 RegisteredApplications 的值刪掉",
              reg_value(test_root + r"\RegisteredApplications", "MarkdownReader") is None)
        check("安裝檔動態：反安裝後檔案清空",
              not os.path.isfile(os.path.join(app_dir, "MarkdownReader.exe"))
              and not os.path.isdir(os.path.join(app_dir, "_internal")))
    finally:
        reg_delete_tree(test_root)
        shutil.rmtree(tmp, ignore_errors=True)


# ===========================================================================
# 區塊：新分頁動畫
# ===========================================================================
def section_tab_animation(args) -> None:
    """按「＋」或 Ctrl+T 開新分頁時的滑入動畫（設定面板可關）。

    運動：從「＋」底下靜止起步，彈簧＋阻尼（PD）衝過槽位剛好 TAB_SLIDE_OVERSHOOT
    像素一次，再以臨界阻尼退回、不二次越過，總長 TAB_SLIDE_IN_MS。衝過頭時左邊
    看得到的分頁被壓扁（截圖水平壓縮，過衝量平均分攤），回正後復原。分頁多到要
    捲動時，整列先瞬間捲到最右，新分頁再從「＋」底下滑出自己一個寬度。

    【逐毫秒撥動畫，不靠真實時間取樣】衝到最遠的那一下只有十幾毫秒寬，動畫計時
    器 16ms 跳一格，機器一忙就整個錯過，「剛好 12px」會時紅時綠。所以幾何那幾條
    都先把動畫暫停，再用 setCurrentTime 一毫秒一毫秒撥過去、每格記錄；真實時間
    只用來驗「動畫真的跑滿、會準時結束」那一條。

    【slot 例外】PyQt6 的 slot 裡沒攔到的例外預設直接中止行程（0xC0000409），
    區塊只會留下「崩潰」兩個字。這裡整段換上自己的 excepthook 記下來，最後一條
    講清楚是哪個例外；動畫的步進、收尾都是 slot，這類錯最容易出在那裡。
    """
    import json

    from PyQt6.QtCore import QElapsedTimer, QEventLoop, QPoint, QRect, Qt, QTimer
    from PyQt6.QtGui import QColor, QImage, QPalette, QRegion
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QLabel, QWidget

    from app.tab_bar import TabBar, _SqueezeOverlay, slide_offset
    from app.viewer import MarkdownViewer

    app = QApplication.instance() or QApplication([])

    def pump(ms=150):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    slot_errors: list[str] = []
    real_hook = sys.excepthook
    sys.excepthook = lambda kind, value, tb: slot_errors.append(f"{kind.__name__}: {value}")

    duration_ms = config.TAB_SLIDE_IN_MS
    duration = duration_ms / 1000.0
    overshoot = float(config.TAB_SLIDE_OVERSHOOT)
    tab_w = config.TAB_MIN_WIDTH

    # --- 運動曲線（純函式取樣）---------------------------------------------
    steps = 3000
    dt = duration / steps
    curves = {}
    for distance in (40.0, 92.0, 400.0, 900.0):
        curves[distance] = [
            slide_offset(i * dt, distance, duration, overshoot) for i in range(steps + 1)
        ]

    def crossings(xs):
        return sum(1 for a, b in zip(xs, xs[1:]) if (a > 0) != (b > 0) and a != 0)

    check("運動曲線：起點就是整段距離、從靜止起步（起跑速度不到最高速度的 2%）",
          all(xs[0] == d and (xs[0] - xs[1]) / dt
              < 0.02 * max(abs(a - b) for a, b in zip(xs, xs[1:])) / dt
              for d, xs in curves.items()),
          str({d: round((xs[0] - xs[1]) / dt, 1) for d, xs in curves.items()}))
    check(f"運動曲線：不論距離多遠，衝過頭的最大量都剛好是 {overshoot:g}px",
          all(abs(min(xs) + overshoot) < 0.05 for xs in curves.values()),
          str({d: round(min(xs), 3) for d, xs in curves.items()}))
    check("運動曲線：只越過終點一次，退回時不再二次越過、一路逼近終點",
          all(crossings(xs) == 1
              and all(b >= a - 1e-9 for a, b in
                      zip(xs[xs.index(min(xs)):], xs[xs.index(min(xs)) + 1:]))
              for xs in curves.values()),
          str({d: crossings(xs) for d, xs in curves.items()}))
    check("運動曲線：最後一幀之前已收到終點半個像素以內",
          all(abs(xs[-2]) < 0.5 for xs in curves.values()),
          str({d: round(xs[-2], 3) for d, xs in curves.items()}))
    peak_at = {d: xs.index(min(xs)) * dt / duration for d, xs in curves.items()}
    settle_at = {d: max(i for i, x in enumerate(xs) if abs(x) >= 1) * dt / duration
                 for d, xs in curves.items()}
    check("運動曲線的時間軸對準 TAB_SLIDE_IN_MS：衝到最遠落在 25%～60%，回正要到一半之後才收完",
          all(0.25 <= peak_at[d] <= 0.6 and settle_at[d] >= 0.5 for d in curves),
          f"peak={ {d: round(p, 2) for d, p in peak_at.items()} } "
          f"settle={ {d: round(s, 2) for d, s in settle_at.items()} }")
    flat = [slide_offset(i * dt, 900.0, duration, 0.0) for i in range(steps + 1)]
    check("運動曲線：不過衝的情況（左邊沒分頁可擠）從不越過終點、單調逼近",
          min(flat) >= 0 and all(b <= a + 1e-9 for a, b in zip(flat, flat[1:]))
          and flat[-2] < 0.5,
          f"min={min(flat):.3f} last={flat[-2]:.3f}")

    # --- 壓扁層實際畫出來的像素 ---------------------------------------------
    # 三片從 x=20 起（左緣不在 0，順便驗截圖的來源座標有扣掉左緣）。第一、三片
    # 是實色子元件；中間那片什麼都沒有，那裡要看到壓扁層自己鋪的底色。
    # 分頁條在真的程式裡是透明底（QSS），這裡用透明調色盤的子容器扮演它——
    # 頂層視窗自己會鋪背景色，拿它當分頁條就驗不到「透明處鋪底色」。
    probe = QWidget()
    probe.resize(320, config.TAB_HEIGHT)
    strip = QWidget(probe)
    strip.setGeometry(0, 0, 320, config.TAB_HEIGHT)
    clear = strip.palette()
    clear.setColor(QPalette.ColorRole.Window, QColor(0, 0, 0, 0))
    strip.setPalette(clear)
    left0 = 20
    for i, colour in enumerate(("#d02020", None, "#2040d0")):
        if colour is None:
            continue
        block = QWidget(strip)
        block.setGeometry(left0 + i * tab_w, 0, tab_w, config.TAB_HEIGHT)
        block.setAutoFillBackground(True)
        pal = block.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(colour))
        block.setPalette(pal)
    probe.show()
    pump(50)
    overlay = _SqueezeOverlay(
        strip, [QRect(left0 + i * tab_w, 0, tab_w, config.TAB_HEIGHT) for i in range(3)],
        "#30a030")
    hidden_at_zero = not overlay.isVisible()
    overlay.set_squeeze(overshoot)
    # 只畫它自己（不鋪元件背景）：和螢幕上一樣，壓掉的那段是透明的
    image = QImage(overlay.size(), QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    overlay.render(image, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
    mid_y = config.TAB_HEIGHT // 2

    def pixel(x):
        c = image.pixelColor(x, mid_y)
        return (c.red(), c.green(), c.blue(), c.alpha())

    each = tab_w - overshoot / 3                     # 每片分到的寬度
    expect = [(2, (208, 32, 32, 255)), (int(each) - 3, (208, 32, 32, 255)),
              (int(each) + 3, (48, 160, 48, 255)), (int(2 * each) - 3, (48, 160, 48, 255)),
              (int(2 * each) + 3, (32, 64, 208, 255)), (int(3 * each) - 3, (32, 64, 208, 255))]
    tail = [int(3 * each) + 2, 3 * tab_w - 1]        # 壓掉的那段：什麼都不畫
    got = {x: pixel(x) for x, _ in expect}
    check("壓扁層的像素：三片各窄過衝量的三分之一、透明處鋪分頁列底色、右端空出過衝量",
          hidden_at_zero and overlay.isVisible() and overlay.x() == left0
          and all(got[x] == want for x, want in expect)
          and all(pixel(x)[3] == 0 for x in tail),
          f"got={got} tail={[pixel(x) for x in tail]}")
    overlay.set_squeeze(0)
    check("壓扁量歸零時壓扁層收起來", not overlay.isVisible())
    probe.close()
    probe.deleteLater()

    # --- 真的分頁列 ---------------------------------------------------------
    def viewport_edge(bar, x):
        viewport = bar._scroll.viewport()
        return bar._strip.mapFrom(viewport, QPoint(x, 0)).x()

    def leftovers(bar):
        # 截圖（QLabel）與壓扁層都是分頁條的直接子元件；平常一個都不該有
        return [c for c in bar._strip.children()
                if isinstance(c, (QLabel, _SqueezeOverlay))]

    def painted_right(squeeze):
        # 與 paintEvent 同一套分攤（那套本身由上面的像素檢查單獨驗過）
        share = squeeze._squeeze / len(squeeze._slices)
        return squeeze.x() + sum(max(1.0, r.width() - share) for r in squeeze._slices)

    def record(bar, trigger, realtime=False, mid=None):
        """觸發開新分頁並記錄到動畫結束；沒有開始滑入就回 None。

        預設逐毫秒撥動畫（見區塊說明）；realtime=True 讓它照真實時間跑。
        mid=(毫秒, callable)：撥到那一毫秒時插進去做一件事（改視窗寬度之類）。
        """
        scroll = bar._scroll.horizontalScrollBar()
        clock = QElapsedTimer()
        clock.start()
        trigger()
        slide = bar._slide
        if slide is None:
            return None
        anim, snap, squeeze, button = slide
        rec = {
            "start": snap.x(), "edge": viewport_edge(bar, bar._scroll.viewport().width()),
            "vis_left": viewport_edge(bar, 0), "slot": button.x(), "width": button.width(),
            "hidden_at_start": button.isHidden(), "anim_ms": anim.duration(),
            "scroll": scroll.value(), "scroll_max": scroll.maximum(),
            "left_rects": [b.geometry() for b in bar._buttons[:-1]],
            # 壓扁層在動畫結束時就 deleteLater，事後再問它會碰到已刪除的 C++ 物件
            "overlay_x": squeeze.x() if squeeze is not None else None,
            "slices": [QRect(r) for r in squeeze._slices] if squeeze is not None else [],
            "frames": [],
        }
        visible = [b for b in bar._buttons[:-1] if b.geometry().right() >= rec["vis_left"]]
        rec["sliver"] = (visible[0].geometry().right() + 1 - rec["vis_left"]) if visible else 0

        def sample(t):
            rec["frames"].append({
                "t": t, "x": snap.x(), "y": snap.y(),
                "sq": squeeze._squeeze if squeeze is not None else 0.0,
                "right": painted_right(squeeze) if squeeze is not None else None,
                "vis": squeeze.isVisible() if squeeze is not None else False,
                "ox": squeeze.x() if squeeze is not None else None,
                "scroll": scroll.value(), "strip_w": bar._strip.width(),
                "left": [b.geometry() for b in bar._buttons[:-1]],
            })

        # 只記「這一次」的動畫：被收尾或被另一個動畫頂掉（_slide 換人）就停，
        # 那時截圖已經 deleteLater，再讀它就是碰已刪除的 C++ 物件
        if realtime:
            while bar._slide is slide and clock.elapsed() < 3000:
                app.processEvents()
                if bar._slide is slide:
                    sample(clock.elapsed())
        else:
            anim.pause()
            for ms in range(anim.duration() + 1):
                if mid is not None and ms == mid[0]:
                    mid[1]()            # 插進來的動作可能跑事件迴圈，動畫在這裡就可能換人
                    if bar._slide is not slide:
                        break
                anim.setCurrentTime(ms)
                if bar._slide is not slide:
                    break
                sample(ms)
        rec["finished"] = bar._slide is not slide
        rec["elapsed"] = clock.elapsed()
        pump(60)
        rec["after_slot"] = button.x()
        rec["after_shown"] = all(b.isVisible() for b in bar._buttons)
        rec["after_rects"] = [b.geometry() for b in bar._buttons[:-1]]
        rec["leftovers"] = len(leftovers(bar))
        rec["retained"] = [b for b in bar._buttons if b.sizePolicy().retainSizeWhenHidden()]
        return rec

    def gaps(rec):
        return [round(abs(f["right"] - f["x"]), 3) for f in rec["frames"] if f["sq"] > 0]

    def deepest(rec):
        return rec["slot"] - min(f["x"] for f in rec["frames"])

    def steady(rec):
        """滑動途中整列不動：捲動、分頁條寬度、左邊分頁、壓扁層位置、截圖高度。"""
        first = rec["frames"][0]
        keys = ("y", "ox", "scroll", "strip_w", "left")
        return [k for k in keys if any(f[k] != first[k] for f in rec["frames"])]

    def adjacent(rec):
        """新分頁緊接在上一個分頁右邊；滑動途中最多只壓進它過衝量那麼深。"""
        if not rec["left_rects"]:
            return True
        edge = rec["left_rects"][-1].right() + 1
        return rec["slot"] == edge and all(f["x"] >= edge - overshoot for f in rec["frames"])

    settings = _settings_handle()
    settings.remove(config.KEY_ANIMATIONS)
    windows = []
    try:
        v = MarkdownViewer(SAMPLE)
        windows.append(v)
        v.resize(1040, 500)
        v.show()
        v.activateWindow()
        pump(300)
        bar = v.tab_bar
        count = v.tab_count()
        v.open_path(README, new_tab=True)
        started_now = bar._slide is not None
        pump(100)
        check("開檔產生的新分頁不做滑入動畫（只有「＋」與 Ctrl+T 才有）",
              bar.animations_enabled and v.tab_count() == count + 1
              and not started_now and bar._slide is None and not leftovers(bar),
              f"tabs={v.tab_count()} vs {count + 1} started_now={started_now} "
              f"later={bar._slide is not None}")
        v.open_path(MERMAID_DOC, new_tab=True)
        pump(150)

        count = v.tab_count()
        rec = record(bar, bar.new_button.click)
        check("按「＋」開始滑入：多一個分頁，真分頁先藏起來，截圖起點就是捲動區右緣（整個藏在「＋」底下）",
              rec is not None and v.tab_count() == count + 1
              and rec["hidden_at_start"] and rec["start"] == rec["edge"],
              "沒有開始滑入" if rec is None else f"start={rec['start']} edge={rec['edge']}")
        if rec is not None:
            check("前提：分頁還放得下，沒有捲動（下面幾條驗的是不捲動的情況）",
                  rec["scroll_max"] == 0 and rec["vis_left"] == 0)
            check("新分頁緊接在上一個分頁右邊，滑動途中最多只壓進它過衝量那麼深（不會蓋上去）",
                  adjacent(rec),
                  f"slot={rec['slot']} prev_right={rec['left_rects'][-1].right() if rec['left_rects'] else None}")
            check(f"截圖衝過槽位剛好 {overshoot:g}px，結束時真分頁停在槽位上",
                  deepest(rec) == overshoot and rec["after_slot"] == rec["slot"],
                  f"slot={rec['slot']} deepest={deepest(rec)} after={rec['after_slot']}")
            peak_ms = min(rec["frames"], key=lambda f: f["x"])["t"]
            check("動畫的時間軸對準 TAB_SLIDE_IN_MS：衝到最遠落在 25%～60% 之間",
                  0.25 * duration_ms <= peak_ms <= 0.6 * duration_ms, f"peak at {peak_ms} ms")
            squeezed = [f for f in rec["frames"] if f["sq"] > 0]
            check(f"衝過頭時左邊分頁被壓扁：壓掉的量最多 {overshoot:g}px、等於截圖越過槽位的量",
                  squeezed and max(f["sq"] for f in squeezed) == overshoot
                  and all(f["sq"] == rec["slot"] - f["x"] for f in squeezed),
                  f"max={max((f['sq'] for f in squeezed), default=0)}")
            check("壓扁層畫到的右緣每一幀都貼著截圖左緣（中間沒有縫透出沒壓扁的真分頁）",
                  max(gaps(rec), default=1) == 0, f"gaps={sorted(set(gaps(rec)))[-3:]}")
            check("壓扁量與截圖位置用同一個整數（125%／150% 縮放下兩者不會差半像素）",
                  all(float(f["sq"]).is_integer() for f in rec["frames"]),
                  str([f["sq"] for f in rec["frames"] if not float(f["sq"]).is_integer()][:3]))
            check("沒衝過頭的幀，壓扁層收起來、露出真分頁；衝過頭的幀才顯示",
                  all(not f["vis"] for f in rec["frames"] if f["x"] >= rec["slot"])
                  and all(f["vis"] for f in rec["frames"] if f["x"] < rec["slot"]))
            check("滑動途中整列不動：捲動位置、分頁條寬度、左邊分頁、壓扁層位置、截圖高度每一幀都一樣",
                  not steady(rec), f"變動的項目：{steady(rec)}")
            check("結束後：真分頁都看得到、左邊分頁寬度復原、截圖與壓扁層清掉、不再保留隱藏位置",
                  rec["after_shown"] and rec["after_rects"] == rec["left_rects"]
                  and rec["leftovers"] == 0 and not rec["retained"],
                  f"shown={rec['after_shown']} leftovers={rec['leftovers']} "
                  f"retained={len(rec['retained'])}")

        rec = record(bar, bar.new_button.click, realtime=True)
        check("照真實時間跑：動畫長度就是 TAB_SLIDE_IN_MS，真的跑滿、也會準時結束",
              rec is not None and rec["anim_ms"] == duration_ms and rec["finished"]
              and 0.9 * duration_ms <= rec["elapsed"] <= 2 * duration_ms
              and rec["after_shown"] and rec["leftovers"] == 0,
              "沒有開始滑入" if rec is None else f"anim={rec['anim_ms']} ms elapsed={rec['elapsed']} ms")

        def ctrl_t():
            QTest.keyClick(v, Qt.Key.Key_T, Qt.KeyboardModifier.ControlModifier)

        count = v.tab_count()
        rec = record(bar, ctrl_t)
        check("真的按 Ctrl+T：多一個分頁，走同一個滑入動畫（衝過頭剛好那麼多），也正常收尾",
              rec is not None and v.tab_count() == count + 1 and rec["finished"]
              and deepest(rec) == overshoot and rec["after_shown"] and rec["leftovers"] == 0,
              f"tabs={v.tab_count()} vs {count + 1}" if rec is None else f"deepest={deepest(rec)}")

        # 中途打斷：滑到一半把分頁關掉、連按兩次「＋」、切主題
        bar.new_button.click()
        pump(60)
        mid_slide = bar._slide is not None
        v.close_tab_at(v.tab_count() - 1)
        cut_now = bar._slide is None
        pump(80)
        check("滑到一半關掉分頁：動畫立刻收掉，截圖與壓扁層清掉，其餘分頁都看得到",
              mid_slide and cut_now and not leftovers(bar)
              and all(b.isVisible() for b in bar._buttons),
              f"mid={mid_slide} cut={cut_now} leftovers={len(leftovers(bar))}")
        count = v.tab_count()
        bar.new_button.click()
        pump(40)
        rec = record(bar, bar.new_button.click)
        check("連按兩次「＋」：第一個動畫收尾、第二個照常跑完，最後兩個新分頁都在、沒有殘留",
              rec is not None and rec["finished"] and v.tab_count() == count + 2
              and rec["after_shown"] and rec["leftovers"] == 0 and not rec["retained"],
              f"tabs={v.tab_count()} vs {count + 2}")
        theme = v._theme
        rec = record(bar, bar.new_button.click, mid=(80, v.toggle_theme))
        check("滑到一半切換主題：動畫照常收尾，沒有殘留",
              rec is not None and v._theme != theme and rec["finished"]
              and rec["after_shown"] and rec["leftovers"] == 0)
        v.toggle_theme()
        pump(50)

        # 設定開關
        chip = v.settings_panel.animations_chip
        initially = chip.isChecked() and bar.animations_enabled
        chip.click()
        pump(50)
        count = v.tab_count()
        rec = record(bar, bar.new_button.click)
        pump(50)
        check("設定面板關掉「介面動畫」：寫進設定；按「＋」照樣多一個分頁，直接出現、是作用中的那個",
              initially and not v._animations and not bar.animations_enabled
              and not settings.value(config.KEY_ANIMATIONS, True, type=bool)
              and rec is None and v.tab_count() == count + 1
              and v._active == v.tab_count() - 1
              and bar._buttons[-1].isVisible() and not leftovers(bar),
              f"initially={initially} key={settings.value(config.KEY_ANIMATIONS)} "
              f"tabs={v.tab_count()} vs {count + 1}")
        other = MarkdownViewer()
        windows.append(other)
        check("關掉之後新開的視窗也讀到「不做動畫」",
              not other._animations and not other.tab_bar.animations_enabled)
        other.close()
        v.reset_settings()
        pump(100)
        check("恢復預設值把介面動畫打開（面板按鈕、分頁列、設定三處一致）",
              v._animations and bar.animations_enabled and chip.isChecked()
              and settings.value(config.KEY_ANIMATIONS, False, type=bool))
        texts = {}
        for code in ("zh_TW", "en"):
            with open(os.path.join(PROJECT_ROOT, "languages", f"{code}.json"),
                      encoding="utf-8") as handle:
                data = json.load(handle)
            texts[code] = [data.get(k, "") for k in
                           ("settings.animations", "settings.animations.chip",
                            "settings.animations.hint")]
        check("兩種語言都有「動畫」那列的名稱、按鈕文字與說明",
              all(all(texts[c]) for c in texts), str(texts))

        # 分頁多到要捲動
        v.set_animations(False)
        scroll = bar._scroll.horizontalScrollBar()
        # 固定次數上限，不用分頁數當條件：「＋」要是壞到不加分頁，條件永遠不成立會卡死
        for _ in range(40):
            if scroll.maximum() > 0:
                break
            bar.new_button.click()
            pump(30)
        v.set_animations(True)
        rec = record(bar, bar.new_button.click)
        check("分頁滿出來：整列先捲到最右，新分頁從「＋」底下滑出剛好自己一個寬度",
              rec is not None and rec["scroll_max"] > 0 and rec["scroll"] == rec["scroll_max"]
              and rec["start"] == rec["edge"] and rec["start"] - rec["slot"] == rec["width"],
              "沒有開始滑入" if rec is None else
              f"scroll={rec['scroll']}/{rec['scroll_max']} dist={rec['start'] - rec['slot']} "
              f"w={rec['width']}")
        if rec is not None:
            check("滿出來時只擠看得到的分頁：壓扁層從畫面左緣起算，捲到畫面外的不算",
                  rec["overlay_x"] is not None
                  and rec["vis_left"] <= rec["overlay_x"] <= rec["vis_left"] + overshoot
                  and all(r.left() >= rec["vis_left"] for r in rec["slices"])
                  and max(gaps(rec), default=1) == 0,
                  f"overlay_x={rec['overlay_x']} vis_left={rec['vis_left']} "
                  f"gaps={max(gaps(rec), default=None)}")
            check(f"滿出來時一樣衝過頭剛好 {overshoot:g}px、壓扁量也剛好那麼多，新分頁不會蓋上前一個",
                  deepest(rec) == overshoot and max(f["sq"] for f in rec["frames"]) == overshoot
                  and adjacent(rec),
                  f"deepest={deepest(rec)} max_sq={max(f['sq'] for f in rec['frames'])}")
            check("滿出來時滑動途中整列也不動（捲動位置、分頁條寬度、左邊分頁、壓扁層）",
                  not steady(rec), f"變動的項目：{steady(rec)}")
            last = bar._buttons[-1]
            check("滿出來時結束後新分頁完整露出，右緣貼齊「＋」",
                  rec["after_shown"]
                  and last.x() + last.width() - scroll.value() == bar._scroll.viewport().width(),
                  f"right={last.x() + last.width() - scroll.value()} "
                  f"viewport={bar._scroll.viewport().width()}")
        bar.new_button.click()
        pump(40)
        rec = record(bar, ctrl_t)
        check("滿出來時前一個還在滑就按 Ctrl+T：照樣捲到最右、滑出一個寬度、沒有縫、沒有殘留",
              rec is not None and rec["scroll"] == rec["scroll_max"]
              and rec["start"] - rec["slot"] == rec["width"]
              and max(gaps(rec), default=1) == 0 and rec["leftovers"] == 0 and rec["after_shown"])

        # 最左邊只露出一截的分頁：窄到不超過過衝量就不算（份額比它還寬會留縫），
        # 寬一點的照算、只算露出來的那截
        chrome = v.width() - bar._scroll.viewport().width()
        slivers = {}
        for sliver in (1, 13, 40):
            v.resize(chrome + tab_w * 5 + sliver, 500)
            pump(200)
            slivers[sliver] = record(bar, bar.new_button.click)
        rec = slivers[1]
        check("最左邊只露出 1px 的分頁不算進壓扁範圍，壓扁層每一幀仍貼著截圖",
              rec is not None and rec["sliver"] == 1
              and rec["slices"] and rec["slices"][0].x() > rec["vis_left"]
              and max(gaps(rec), default=1) == 0,
              "沒有開始滑入" if rec is None else
              f"sliver={rec['sliver']} first={rec['slices'][0].x() if rec['slices'] else None} "
              f"vis_left={rec['vis_left']}")
        ok = all(slivers[s] is not None and slivers[s]["sliver"] == s
                 and slivers[s]["slices"]
                 and slivers[s]["slices"][0].x() == slivers[s]["vis_left"]
                 and slivers[s]["slices"][0].width() == s
                 and max(gaps(slivers[s]), default=1) == 0 for s in (13, 40))
        check("露出 13px、40px 的分頁照算進壓扁範圍，只算露出來的那截（從畫面左緣起）",
              ok, str({s: (r["sliver"], (r["slices"][0].x(), r["slices"][0].width()) if r["slices"]
                           else None, r["vis_left"]) if r else None
                       for s, r in slivers.items() if s != 1}))

        # 滑到一半改視窗寬度（加寬）：終點是滑動開始時算的，結束時換回真分頁就對了
        rec = record(bar, bar.new_button.click,
                     mid=(120, lambda: (v.resize(v.width() + 120, 500), pump(80))))
        last = bar._buttons[-1]
        check("滑到一半把視窗拉寬：動畫照常收尾、沒有殘留，新分頁最後完整露出、貼齊「＋」",
              rec is not None and rec["finished"] and rec["leftovers"] == 0 and rec["after_shown"]
              and last.x() + last.width() - scroll.value() == bar._scroll.viewport().width())

        # 左邊沒有分頁可擠：不過衝、沒有壓扁層（分頁列單獨拿出來，才做得出「只有一個分頁」）
        lone = TabBar()
        lone.resize(600, config.TAB_HEIGHT + 1)
        lone.set_tabs([("lone.md", None)], 0)
        lone.show()
        pump(80)
        rec = record(lone, lone.slide_in_last_tab)
        check("左邊沒有分頁時：照樣滑入，但不過衝、沒有壓扁層，收尾乾淨",
              rec is not None and rec["overlay_x"] is None and not rec["slices"]
              and min(f["x"] for f in rec["frames"]) >= rec["slot"]
              and rec["finished"] and rec["leftovers"] == 0 and rec["after_shown"],
              "沒有開始滑入" if rec is None else
              f"overlay={rec['overlay_x']} min={min(f['x'] for f in rec['frames'])} slot={rec['slot']}")
        lone.close()
        lone.deleteLater()

        # 視窗顯示之前就建好整列（還原上次分頁、拆出新視窗都是這條路）
        hidden = MarkdownViewer()
        windows.append(hidden)
        hidden.resize(1040, 500)
        for _ in range(14):
            hidden.new_tab()
        quiet = hidden.tab_bar._slide is None and not leftovers(hidden.tab_bar)
        hidden.show()
        pump(300)
        hs = hidden.tab_bar._scroll.horizontalScrollBar()
        check("視窗顯示前就建好的一整列：建的時候不做動畫，顯示出來後捲到作用中的分頁（最後一個）",
              quiet and hidden._active == hidden.tab_count() - 1 and hs.maximum() > 0
              and hs.value() == hs.maximum(),
              f"quiet={quiet} scroll={hs.value()}/{hs.maximum()}")
        middle = MarkdownViewer()
        windows.append(middle)
        middle.resize(1040, 500)
        for _ in range(14):
            middle.new_tab()
        middle.activate_tab(5)
        middle.show()
        pump(300)
        ms_bar = middle.tab_bar
        mscroll = ms_bar._scroll.horizontalScrollBar()
        target = ms_bar._buttons[5]
        inside = (target.x() - mscroll.value() >= 0
                  and target.x() + target.width() - mscroll.value() <= ms_bar._scroll.viewport().width())
        check("作用中的分頁在中間時：顯示出來後捲到它（完整露出），而不是一律捲到最右",
              middle._active == 5 and inside and mscroll.value() != mscroll.maximum(),
              f"x={target.x()} scroll={mscroll.value()}/{mscroll.maximum()}")

        # 滑到一半關掉整個視窗：步進與收尾都是 slot，碰到已刪除的元件就是例外
        errors_before = len(slot_errors)
        doomed = MarkdownViewer(SAMPLE)
        doomed.resize(800, 400)
        doomed.show()
        pump(200)
        doomed.tab_bar.new_button.click()
        pump(60)
        sliding = doomed.tab_bar._slide is not None
        doomed.close()
        doomed.deleteLater()
        pump(500)
        check("滑到一半關掉整個視窗：不丟例外、不崩潰",
              sliding and len(slot_errors) == errors_before,
              f"sliding={sliding} errors={slot_errors[errors_before:][:3]}")
    finally:
        for w in windows:
            try:
                w.close()
            except RuntimeError:
                pass
        pump(200)
        settings.remove(config.KEY_ANIMATIONS)
        sys.excepthook = real_hook
    check("整個區塊沒有任何 slot 裡的例外（PyQt6 預設會直接中止行程）",
          not slot_errors, str(slot_errors[:3]))


# ===========================================================================
# 區塊：分頁列捲動
# ===========================================================================
def section_tab_scroll(args) -> None:
    """分頁滿出來時的捲動：沒有捲軸，滾輪左右捲，整排不會上下動。

    以前分頁滿出來會冒出一條 6px 的橫向捲軸，可視區剩 28px、分頁條卻是 34px，
    多出 6px 的直向捲動範圍：滾輪把整排分頁上下推，ensureWidgetVisible 還會
    順手往下捲 2px，作用中分頁頂端那條強調色線被切掉。這裡驗它不再發生，以及
    滾輪改成左右捲之後的方向、步距、觸控板與左右撥的滾輪。
    """
    from PyQt6.QtCore import QEventLoop, QPoint, QPointF, Qt, QTimer
    from PyQt6.QtGui import QColor, QWheelEvent
    from PyQt6.QtWidgets import QApplication

    from app import styles
    from app.viewer import MarkdownViewer

    app = QApplication.instance() or QApplication([])

    def pump(ms=100):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    step = config.TAB_MIN_WIDTH

    def wheel(viewport, angle=(0, 0), pixels=(0, 0)):
        """送一個滾輪事件到分頁列可視區，回傳事件有沒有被吃掉。"""
        pos = QPointF(viewport.width() / 2, viewport.height() / 2)
        event = QWheelEvent(pos, QPointF(viewport.mapToGlobal(pos.toPoint())),
                            QPoint(*pixels), QPoint(*angle), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        handled = QApplication.sendEvent(viewport, event)
        pump(20)
        return handled

    settings = _settings_handle()
    v = MarkdownViewer(SAMPLE)
    try:
        v.resize(1040, 500)
        v.show()
        pump(300)
        v.set_animations(False)
        bar = v.tab_bar
        sa = bar._scroll
        hs, vs = sa.horizontalScrollBar(), sa.verticalScrollBar()
        viewport = sa.viewport()

        wheel(viewport, angle=(0, -120))
        wheel(viewport, angle=(-120, 0))
        check("分頁放得下時：上下滾、左右撥都什麼都不捲",
              hs.maximum() == 0 and hs.value() == 0 and vs.value() == 0,
              f"H={hs.value()}/{hs.maximum()} V={vs.value()}")

        # 捲動範圍要至少四格寬：剛好滿出來就停的話範圍只有幾 px，
        # 量「一格捲多少」會撞到盡頭被夾掉（固定次數上限，不會因為「＋」壞掉而卡死）
        for _ in range(60):
            if hs.maximum() >= 4 * step:
                break
            bar.new_button.click()
            pump(20)
        pump(100)
        active = bar._buttons[v._active]
        top = active.mapTo(viewport, QPoint(0, 0)).y()
        check("分頁滿出來：沒有捲軸，可視區就是整個分頁高度，沒有直向捲動範圍",
              hs.maximum() > 0 and not hs.isVisible() and not vs.isVisible()
              and viewport.height() == bar._strip.height() == config.TAB_HEIGHT
              and vs.maximum() == 0,
              f"H={hs.value()}/{hs.maximum()} viewport={viewport.height()} "
              f"strip={bar._strip.height()} V={vs.value()}/{vs.maximum()}")
        image = bar.grab().toImage()
        accent = QColor(styles.palette(v._theme)["accent"])
        centre = active.mapTo(bar, QPoint(active.width() // 2, 0))
        line = [image.pixelColor(centre.x(), centre.y() + dy) for dy in (0, 1)]
        check("分頁滿出來：作用中分頁貼齊頂端，頂端那條強調色線完整露出（沒被往上捲掉）",
              top == 0 and all(c.name() == accent.name() for c in line),
              f"top={top} line={[c.name() for c in line]} accent={accent.name()}")

        hs.setValue(hs.maximum() // 2)
        start = hs.value()
        wheel(viewport, angle=(0, -120))
        down = hs.value() - start
        wheel(viewport, angle=(0, 120))
        up = hs.value() - start
        check(f"滾輪往下一格往右捲 {step}px（一個分頁的最小寬度），往上一格捲回來；直向不動",
              down == step and up == 0 and vs.value() == 0,
              f"down={down} back={up} V={vs.value()}")
        start = hs.value()
        wheel(viewport, angle=(0, -15))
        fine = hs.value() - start
        check("高解析滾輪的小刻度照比例捲（1/8 格）",
              fine == round(15 / 120 * step), f"moved={fine}")
        start = hs.value()
        wheel(viewport, angle=(-120, 0))
        tilt = hs.value() - start
        start = hs.value()
        wheel(viewport, angle=(-120, 0), pixels=(-30, 0))
        swipe = hs.value() - start
        check("可以左右撥的滾輪也左右捲；觸控板（帶像素量）照實際移動量捲",
              tilt == step and swipe == 30, f"tilt={tilt} swipe={swipe}")

        hs.setValue(0)
        bar.new_button.click()
        pump(150)
        last = bar._buttons[-1]
        check("捲到最左之後按「＋」：照樣捲回最右，新分頁完整露出、貼齊「＋」",
              hs.value() == hs.maximum()
              and last.x() + last.width() - hs.value() == viewport.width(),
              f"H={hs.value()}/{hs.maximum()}")
    finally:
        v.close()
        pump(150)
        settings.remove(config.KEY_ANIMATIONS)


# ===========================================================================
# 區塊：分頁列滑動與漸層
# ===========================================================================
def section_tab_scroll_hints(args) -> None:
    """分頁滿出來時看得出捲動方向：平滑捲動＋兩端漸層。

    瞬間跳一格的話整排分頁直接換位置，看不出往哪邊動；沒有捲軸也看不出哪一側
    還藏著分頁。所以滾輪一格、切到畫面外的分頁都改成 TAB_SCROLL_MS 先快後慢地
    滑過去（受「介面動畫」開關控制），兩端各一條 TAB_EDGE_FADE 寬、從分頁列底色
    淡到透明的漸層，哪一側還有分頁就畫在哪一側（不受開關控制）。

    幾何那幾條和「新分頁動畫」一樣先把動畫暫停、用 setCurrentTime 逐毫秒撥；
    slot 例外也一樣整段攔下來，最後一條講清楚。
    """
    from PyQt6.QtCore import QAbstractAnimation, QEventLoop, QPoint, QPointF, Qt, QTimer
    from PyQt6.QtGui import QColor, QWheelEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication

    from app import styles
    from app.tab_bar import TabButton, _EdgeFade
    from app.viewer import MarkdownViewer

    app = QApplication.instance() or QApplication([])

    def pump(ms=100):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    slot_errors: list[str] = []
    real_hook = sys.excepthook
    sys.excepthook = lambda kind, value, tb: slot_errors.append(f"{kind.__name__}: {value}")

    step = config.TAB_MIN_WIDTH
    dur = config.TAB_SCROLL_MS
    fade = config.TAB_EDGE_FADE
    settle = dur + 200

    def wheel(viewport, angle=(0, 0), pixels=(0, 0)):
        """送一個滾輪事件到分頁列可視區（不等事件迴圈，呼叫端自己決定要不要等）。"""
        pos = QPointF(viewport.width() / 2, viewport.height() / 2)
        event = QWheelEvent(pos, QPointF(viewport.mapToGlobal(pos.toPoint())),
                            QPoint(*pixels), QPoint(*angle), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(viewport, event)

    def colour_gap(a: QColor, b: QColor) -> int:
        return max(abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue()))

    settings = _settings_handle()
    v = MarkdownViewer(SAMPLE)
    try:
        v.resize(1040, 500)
        v.show()
        pump(300)
        bar = v.tab_bar
        sa = bar._scroll
        hs = sa.horizontalScrollBar()
        viewport = sa.viewport()
        anim = bar._scroll_anim
        left, right = bar._fade_left, bar._fade_right
        running = lambda: anim.state() == QAbstractAnimation.State.Running  # noqa: E731

        check("分頁放得下時：兩端都沒有漸層",
              hs.maximum() == 0 and not left.isVisible() and not right.isVisible(),
              f"max={hs.maximum()} left={left.isVisible()} right={right.isVisible()}")

        # 加分頁時先關動畫（不等每次滑入），捲動範圍至少六格，量連續滾動才不會撞到盡頭
        v.set_animations(False)
        for _ in range(80):
            if hs.maximum() >= 6 * step:
                break
            bar.new_button.click()
            pump(10)
        pump(100)
        v.set_animations(True)

        # --- A. 平滑捲動 ----------------------------------------------------
        bar._stop_scroll()
        hs.setValue(hs.maximum() // 2)
        start = hs.value()
        wheel(viewport, angle=(0, -120))
        right_after = hs.value()
        anim.pause()
        samples = []
        for ms in range(dur + 1):
            anim.setCurrentTime(ms)
            samples.append(hs.value())
        half = samples[dur // 2] - start
        check(f"平滑捲動：滾輪一格不是瞬間到位，{dur}ms 滑到剛好一格（{step}px）",
              anim.duration() == dur and right_after < start + step
              and samples[-1] == start + step,
              f"duration={anim.duration()} 當下={right_after - start} 結束={samples[-1] - start}")
        check("平滑捲動：一路往同一個方向走（不倒退），而且先快後慢（一半時間已走過八成）",
              all(b >= a for a, b in zip(samples, samples[1:])) and half >= 0.8 * step
              and samples[dur // 4] - start < step,
              f"一半時間={half}px 四分之一={samples[dur // 4] - start}px")
        anim.resume()
        pump(settle)
        check("平滑捲動：照真實時間跑完會停在終點，不留著動畫",
              hs.value() == start + step and not running() and bar._scroll_target is None,
              f"H={hs.value() - start} running={running()} target={bar._scroll_target}")

        # 起點拉回左邊：往右三格不能撞到盡頭（撞到會被夾住，量不出「剛好三格」）
        bar._stop_scroll()
        hs.setValue(step // 2)
        start = hs.value()
        trail = []
        hs.valueChanged.connect(trail.append)
        wheel(viewport, angle=(0, -120))
        pump(40)
        wheel(viewport, angle=(0, -120))
        wheel(viewport, angle=(0, -120))
        pump(settle)
        hs.valueChanged.disconnect(trail.append)
        backwards = [(a, b) for a, b in zip([start] + trail, trail) if b <= a]
        check("連續滾三格：滑到一半再滾會接著走，最後剛好三格，途中不倒退",
              hs.value() == start + 3 * step and not backwards,
              f"moved={hs.value() - start} 倒退={backwards[:3]}")

        bar._stop_scroll()
        hs.setValue(hs.maximum() // 2)
        start = hs.value()
        wheel(viewport, angle=(0, -120))
        pump(30)
        wheel(viewport, angle=(0, 120))
        pump(settle)
        check("往下滾一格、還在滑時往上滾一格：回到原位",
              hs.value() == start, f"moved={hs.value() - start}")

        bar._stop_scroll()
        hs.setValue(hs.maximum() - step // 2)
        # 連滾三格撞到最右，還在滑的時候就往回滾：要等滑完才回滾的話，終點早就
        # 被捲軸自己夾回最右，看不出有沒有累積
        for _ in range(3):
            wheel(viewport, angle=(0, -120))
        wheel(viewport, angle=(0, 120))
        target_back = bar._scroll_target
        pump(settle)
        check("捲到底後多滾的格數不累積：連滾三格撞到最右、還在滑時往回滾一格，就從最右往回一格",
              target_back == hs.maximum() - step and hs.value() == hs.maximum() - step,
              f"回滾目標={target_back} H={hs.value()} 最右={hs.maximum()}")

        bar._stop_scroll()
        hs.setValue(hs.maximum() // 2)
        wheel(viewport, angle=(0, -120))
        was_running = running()
        start = hs.value()
        wheel(viewport, angle=(0, 0), pixels=(0, -30))
        check("觸控板（帶像素量）照實際量當場捲，正在滑的滾輪動畫停掉、不再搶位置",
              was_running and not running() and hs.value() == start + 30
              and bar._scroll_target is None,
              f"was_running={was_running} running={running()} moved={hs.value() - start}")
        start = hs.value()
        pump(settle)
        check("觸控板捲完：位置沒有被留下的動畫拉走", hs.value() == start,
              f"drift={hs.value() - start}")

        v.set_animations(False)
        start = hs.value()
        wheel(viewport, angle=(0, -120))
        check("關掉「介面動畫」：滾輪一格瞬間到位，不跑動畫",
              hs.value() == start + step and not running(),
              f"moved={hs.value() - start} running={running()}")
        v.set_animations(True)

        bar._stop_scroll()
        hs.setValue(0)
        wheel(viewport, angle=(0, -120))
        pump(30)
        sliding_scroll = running()
        bar.new_button.click()
        pump(20)
        stopped = not running()
        pump(config.TAB_SLIDE_IN_MS + settle)
        check("滾輪還在滑時按「＋」：捲動動畫先停，整列照樣捲到最右，之後不被拉回",
              sliding_scroll and stopped and hs.value() == hs.maximum()
              and bar._slide is None,
              f"sliding={sliding_scroll} stopped={stopped} H={hs.value()}/{hs.maximum()}")

        # --- A. 切到畫面外的分頁也用滑的 --------------------------------------
        def reference(index):
            """同一個起點下 ensureWidgetVisible(…, 40, 0) 會捲到哪裡。"""
            saved = hs.value()
            sa.ensureWidgetVisible(bar._buttons[index], 40, 0)
            result = hs.value()
            hs.setValue(saved)
            return result

        # 目標用倒數第二個與第二個：最後一個／第一個多留的 40px 會被捲動範圍的
        # 盡頭夾掉，「兩側各留 40px」那條規則就驗不到
        last = len(bar._buttons) - 1
        v.activate_tab(0)
        pump(settle)
        bar._stop_scroll()
        hs.setValue(0)
        expected = reference(last - 1)
        v.activate_tab(last - 1)
        jumped = hs.value()
        anim_on = running()
        pump(settle)
        check("切到畫面右邊外的分頁：用滑的過去，停的位置和 ensureWidgetVisible 一樣（右側留 40px）",
              anim_on and jumped < expected < hs.maximum() and hs.value() == expected,
              f"running={anim_on} 當下={jumped} 結束={hs.value()} 預期={expected}")

        bar._stop_scroll()
        hs.setValue(hs.maximum())
        expected = reference(1)
        v.activate_tab(1)
        pump(settle)
        check("切到畫面左邊外的分頁：一樣滑到 ensureWidgetVisible 的位置（左側留 40px）",
              0 < expected and hs.value() == expected, f"H={hs.value()} 預期={expected}")

        # 從中間找一個整顆看得到、而且左緣離畫面左緣超過 40px 的分頁：貼著左緣的
        # 話，「看得到也照捲」會捲到 left-40，剛好和不捲分不出來的情況要避開
        bar._stop_scroll()
        hs.setValue(hs.maximum() // 2)
        start = hs.value()
        visible = next(i for i, b in enumerate(bar._buttons)
                       if i != v._active and b.x() > start + 40
                       and b.x() + b.width() <= start + viewport.width())
        v.activate_tab(visible)
        check("切到本來就整顆看得到的分頁：不捲", hs.value() == start and not running(),
              f"moved={hs.value() - start} running={running()}")

        v.activate_tab(last)
        pump(settle)
        v.next_tab()
        pump(settle)
        check("在最後一個分頁按 Ctrl+Tab 繞回第一個：滑回最左",
              v._active == 0 and hs.value() == 0, f"active={v._active} H={hs.value()}")

        # --- B. 兩端漸層 ---------------------------------------------------
        def strengths():
            return (left._strength if left.isVisible() else 0.0,
                    right._strength if right.isVisible() else 0.0)

        bar._stop_scroll()
        hs.setValue(0)
        at_left = strengths()
        hs.setValue(hs.maximum())
        at_right = strengths()
        hs.setValue(hs.maximum() // 2)
        middle_s = strengths()
        check("漸層：捲到最左只有右邊有、最右只有左邊有、中間兩邊都有（都是全濃度）",
              at_left == (0.0, 1.0) and at_right == (1.0, 0.0) and middle_s == (1.0, 1.0),
              f"最左={at_left} 最右={at_right} 中間={middle_s}")
        hs.setValue(fade // 2)
        near_left = strengths()
        hs.setValue(hs.maximum() - fade // 4)
        near_right = strengths()
        check("漸層：快到盡頭時跟著淡掉（濃度＝離盡頭的距離／漸層寬度）",
              abs(near_left[0] - 0.5) < 0.05 and near_left[1] == 1.0
              and abs(near_right[1] - 0.25) < 0.05 and near_right[0] == 1.0,
              f"離左端 {fade // 2}px={near_left} 離右端 {fade // 4}px={near_right}")

        hs.setValue(hs.maximum() // 2)
        geo_ok = (left.geometry().getRect() == (0, 0, fade, viewport.height())
                  and right.geometry().getRect()
                  == (viewport.width() - fade, 0, fade, viewport.height()))
        check(f"漸層：貼著可視區兩端、{fade}px 寬、整個分頁高",
              geo_ok, f"left={left.geometry().getRect()} right={right.geometry().getRect()} "
              f"viewport={viewport.width()}x{viewport.height()}")
        # 停在最左、之後不碰捲動位置：變寬變窄只改捲動範圍、位置還是 0，
        # 漸層要靠範圍變動那一路跟上
        hs.setValue(0)
        v.resize(800, 500)
        pump(150)
        narrow = (right.isVisible(), right.geometry().getRect(), viewport.width())
        v.resize(1040, 500)
        pump(150)
        wide = (right.isVisible(), right.geometry().getRect(), viewport.width())
        check("漸層：停在最左時把視窗變窄、再變寬，右邊那條一直貼在可視區右緣",
              hs.value() == 0
              and all(shown and rect == (width - fade, 0, fade, viewport.height())
                      for shown, rect, width in (narrow, wide)),
              f"變窄={narrow} 變寬={wide} H={hs.value()}")

        def edge_pixels(theme):
            """作用中分頁（底色和內容區一樣）貼在左／右緣時，最外面那一點的顏色。"""
            v.apply_theme(theme)
            pump(50)
            values = styles.palette(theme)
            # 拍整條分頁列：只拍可視區的話，分頁那層樣式表底色不會被畫進去
            origin = viewport.mapTo(bar, QPoint(0, 0))
            y = origin.y() + viewport.height() - 3
            shots = []
            # 左緣用第二個分頁、右緣用倒數第二個：兩邊都還有分頁，漸層才會出現，
            # 而且捲動範圍一定夠把它們貼齊那一側
            for index, side in ((1, "left"), (last - 1, "right")):
                v.activate_tab(index)
                pump(settle)
                button = bar._buttons[index]
                bar._stop_scroll()
                if side == "left":
                    hs.setValue(button.x())
                    edge, inner = 0, fade + 2
                else:
                    hs.setValue(button.x() + button.width() - viewport.width())
                    # 最右邊 1px 是分頁的分隔線
                    edge, inner = viewport.width() - 2, viewport.width() - fade - 3
                pump(30)
                image = bar.grab().toImage()
                shots.append((image.pixelColor(origin.x() + edge, y),
                              image.pixelColor(origin.x() + inner, y)))
            return QColor(values["surface"]), QColor(values["window_bg"]), shots

        original_theme = v._theme
        for theme in ("light", "dark"):
            surface, window_bg, shots = edge_pixels(theme)
            (at_left, in_left), (at_right, in_right) = shots
            check(f"漸層像素（{theme}）：左右端點蓋成分頁列底色，漸層裡面是原本的分頁底色",
                  colour_gap(at_left, surface) <= 3 and colour_gap(in_left, window_bg) <= 3
                  and colour_gap(at_right, surface) < colour_gap(at_right, window_bg)
                  and colour_gap(in_right, window_bg) <= 3,
                  f"左端={at_left.name()}/{in_left.name()} 右端={at_right.name()}/{in_right.name()} "
                  f"底色={surface.name()} 分頁={window_bg.name()}")
        v.apply_theme(original_theme)
        pump(50)

        v.activate_tab(last)
        pump(settle)
        bar._stop_scroll()
        target_index = last // 3
        target_button = bar._buttons[target_index]
        hs.setValue(target_button.x() + 3)
        pump(30)
        point = QPoint(5, viewport.height() // 2)
        hit = viewport.childAt(point)
        owner = hit
        while owner is not None and not isinstance(owner, TabButton):
            owner = owner.parentWidget()
        window_point = viewport.mapTo(v, point)
        QTest.mouseClick(v.windowHandle(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, window_point)
        pump(100)
        check("漸層不擋滑鼠：點在左端漸層上，點到的是底下的分頁、它被切成作用中",
              left.isVisible() and not isinstance(hit, _EdgeFade)
              and owner is target_button and v._active == target_index,
              f"漸層={left.isVisible()} 命中={type(hit).__name__} active={v._active} 預期={target_index}")
    finally:
        v.close()
        pump(150)
        settings.remove(config.KEY_ANIMATIONS)
        sys.excepthook = real_hook
    check("整個區塊沒有任何 slot 裡的例外（PyQt6 預設會直接中止行程）",
          not slot_errors, str(slot_errors[:3]))


def section_task_list(args) -> None:
    """任務清單的勾選框：緊密清單、鬆散清單（項目之間有空行）、不該轉的情況。

    以前只看 <li> 自己的文字：項目之間有空行時 Python-Markdown 會把內容包進
    <li><p>，整份清單顯示成 `[ ] 文字`。GFM 的規則是「項目的第一個區塊是段落、
    段落以標記開頭」——第二段、引言、行內程式碼開頭、註腳定義都不算。
    """
    from PyQt6.QtCore import QEventLoop, QTimer, QUrl
    from PyQt6.QtGui import QTextDocument
    from PyQt6.QtWidgets import QApplication

    from app import document
    from app.viewer import MarkdownViewer

    app = QApplication.instance() or QApplication([])

    def pump(ms=100):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    def convert(src: str) -> str:
        """轉換丟例外時記成失敗、回傳空字串，讓後面那條檢查照常變紅，區塊不中斷。"""
        try:
            return document.markdown_to_html(src, "light")
        except Exception as exc:  # noqa: BLE001
            check(f"任務清單轉換時丟出例外（輸入 {src[:24]!r}）", False,
                  f"{type(exc).__name__}: {exc}")
            return ""

    def boxes(html: str) -> list[str]:
        return re.findall(r'src="mdres:checkbox-(on|off)"', html)

    def literal(html: str) -> list[str]:
        """沒被轉掉、留在畫面上的標記文字（程式碼裡的不算）。"""
        text = re.sub(r"<code>.*?</code>|<pre>.*?</pre>", "", html, flags=re.S)
        return re.findall(r"\[[ xX]\]", text)

    html = convert("- [x] 已完成\n\n- [ ] 待辦\n")
    check("鬆散清單（項目之間有空行）每一項都換成勾選框、打勾狀態對",
          boxes(html) == ["on", "off"] and not literal(html), html)

    html = convert("1. [ ] 甲\n2. [x] 乙\n\n3. [ ] 丙\n")
    check("混合清單（最後一項前才有空行）空行前後的項目都有框",
          boxes(html) == ["off", "on", "off"] and not literal(html), html)

    html = convert("- [x] 第一段\n\n    [ ] 第二段\n\n- 乙\n")
    check("鬆散項目第二段開頭的 [ ] 不是任務標記",
          boxes(html) == ["on"] and "<p>[ ] 第二段</p>" in html, html)

    html = convert("- > [ ] 引言裡\n\n- 乙\n")
    check("項目第一個區塊是引言時不畫框",
          not boxes(html) and "[ ] 引言裡" in html, html)

    tight = convert("- `[ ] 程式碼`\n- *[x] 斜* 尾\n")
    loose = convert("- `[ ] 程式碼`\n\n- *[x] 斜* 尾\n")
    check("項目以行內程式碼或斜體開頭時不畫框（框不會被插進 code／em 裡）",
          not boxes(tight) and not boxes(loose)
          and "<code>[ ] 程式碼</code>" in tight and "<em>[x] 斜</em>" in tight,
          f"緊密={tight} 鬆散={loose}")

    html = convert("正文[^1]\n\n[^1]: [ ] 註腳文字\n")
    check("註腳定義的內容以 [ ] 開頭時不畫框（先確認真的輸出了註腳區）",
          '<div class="footnote">' in html and "<p>[ ] 註腳文字" in html and not boxes(html),
          html)

    html = convert("正文[^1]\n\n[^1]: 說明\n\n    - [ ] 甲\n    - [x] 乙\n\n"
                   "    另一段\n\n    - [ ] 丙\n\n    - [x] 丁\n")
    check("註腳裡真正的清單（緊密與鬆散）照樣畫框",
          boxes(html) == ["off", "on", "off", "on"], html)

    html = convert('<div class="footnote extra" markdown="1">\n\n1. [ ] 甲\n2. [x] 乙\n\n</div>\n\n'
                   '<div markdown="1">\n\n1. [x] 丙\n2. [ ] 丁\n\n</div>\n')
    check("手寫 div（含 class 帶 footnote 字樣的）裡的有序清單照樣畫框",
          boxes(html) == ["off", "on", "on", "off"], html)

    tight = convert("- [ ]甲\n- [X] 乙\n")
    loose = convert("- [X] 丙\n\n- [x]丁\n")
    check("標記後沒有空白不算任務；大寫 X 算打勾",
          boxes(tight) == ["on"] and "[ ]甲" in tight
          and boxes(loose) == ["on"] and "[x]丁" in loose,
          f"緊密={tight} 鬆散={loose}")

    html = convert("- [ ] **粗體**尾巴\n\n- [x] [連結](https://example.com)\n")
    check("標記後接粗體或連結：框在段落最前面、行內元素原樣保留",
          # 可點的勾選框外面會多包一層 <a class="tasklink">（見「可點的勾選框」區塊）
          bool(re.search(r'<p>(?:<a class="tasklink" [^>]*>)?<img [^>]*checkbox-off[^>]*/>'
                         r'(?:</a>)?<strong>粗體</strong>尾巴</p>', html))
          and bool(re.search(r'<p>(?:<a class="tasklink" [^>]*>)?<img [^>]*checkbox-on[^>]*/>'
                             r'(?:</a>)?<a href="https://example.com">連結</a></p>', html)),
          html)

    html = convert("- [x] a\n\n- [ ] \n\n- [ ] c\n")
    check("只有框的空任務項目照樣畫框，段落不套圖片段落的邊距（imgblock）",
          boxes(html) == ["on", "off", "off"] and "imgblock" not in html, html)

    html = convert("- \n- x\n\n- y\n")
    check("空項目（只有項目符號）不出錯、不畫框",
          "<li></li>" in html and not boxes(html), html)

    html = convert("- [x] 完成\n- [ ] 待辦\n")
    check("緊密清單維持原樣：框直接放在 li 裡、狀態對",
          boxes(html) == ["on", "off"] and not literal(html)
          and bool(re.search(r'<li>(?:<a class="tasklink" [^>]*>)?<img [^>]*checkbox-on', html)),
          html)

    # 真視窗：超過分段渲染門檻的長文件，連分段補上的部分一起驗
    folder = tempfile.mkdtemp(prefix="mdreader-tasklist-")
    path = os.path.join(folder, "loose.md")
    sections = 300
    with open(path, "w", encoding="utf-8") as handle:
        for index in range(sections):
            handle.write(f"## 節 {index}\n\n- [x] 完成 {index}\n\n- [ ] 待辦 {index}\n\n")

    v = MarkdownViewer()
    try:
        v.resize(1040, 700)
        v.show()
        pump(300)
        # 這裡故意不 pump：片段是靠事件迴圈補的，一 pump 就補完了
        v.open_path(path, push_history=False)
        check("前提：長文件真的走分段渲染（有待補的片段）",
              len(v._tab.pending_chunks) > 0, str(len(v._tab.pending_chunks)))
        # 讓事件迴圈照真實路徑把片段補完
        for _ in range(50):
            if not v._tab.pending_chunks:
                break
            pump(50)
        v.flush_pending_chunks()
        pump(100)
        doc = v.browser.document()
        plain = doc.toPlainText()
        check("真視窗：整份鬆散清單（含分段補上的部分）不留 [ ]／[x] 文字",
              "[ ]" not in plain and "[x]" not in plain,
              f"[ ]={plain.count('[ ]')} [x]={plain.count('[x]')}")

        names: list[str] = []
        block = doc.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fmt = it.fragment().charFormat()
                if fmt.isImageFormat():
                    names.append(fmt.toImageFormat().name())
                it += 1
            block = block.next()
        check("真視窗：文件裡的勾選框圖片數量與狀態都對",
              names.count("mdres:checkbox-on") == sections
              and names.count("mdres:checkbox-off") == sections
              and set(names) == {"mdres:checkbox-on", "mdres:checkbox-off"},
              f"on={names.count('mdres:checkbox-on')} off={names.count('mdres:checkbox-off')} "
              f"其他={sorted(set(names) - {'mdres:checkbox-on', 'mdres:checkbox-off'})[:3]}")

        image = QTextDocument.ResourceType.ImageResource.value
        drawn = [v.browser.loadResource(image, QUrl(name))
                 for name in ("mdres:checkbox-on", "mdres:checkbox-off")]
        check("真視窗：勾選框圖片畫得出來（loadResource 回傳非空圖）",
              all(p is not None and not p.isNull() for p in drawn),
              str([None if p is None else p.size() for p in drawn]))
    finally:
        v.close()
        pump(150)


def section_image_width(args) -> None:
    """圖片寬度與重繪：寬圖、破圖佔位不凸出內文欄；搜尋列推進文件的圖不殘留。

    兩個都是做按鈕時順便查到的既有問題：
    - 圖片縮放用「可視寬度減邊距」，沒扣掉內文寬度上限的左右留白——欄寬 900、
      視窗 1470 時圖被放到 1440，整份文件凸出去，底下冒出橫向捲軸。
    - 搜尋列用 addResource 把高亮圖推進文件，推進去的圖不會被 setHtml 清掉、
      又優先於 loadResource：搜尋過再關掉，之後換字級、主題，圖表都不重畫。
    """
    from PyQt6.QtCore import QEventLoop, QTimer, QUrl
    from PyQt6.QtGui import QColor, QImage, QTextDocument
    from PyQt6.QtWidgets import QApplication

    from app.viewer import MarkdownViewer

    app = QApplication.instance() or QApplication([])

    def pump(ms=100):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    image_type = QTextDocument.ResourceType.ImageResource.value
    folder = tempfile.mkdtemp(prefix="mdreader-imgwidth-")
    wide = os.path.join(folder, "wide.png")
    picture = QImage(2400, 120, QImage.Format.Format_RGB32)
    picture.fill(QColor("#336699"))
    picture.save(wide)
    filler = "".join(f"第 {i} 段內文，讓文件長到出現直向捲軸。\n\n" for i in range(60))
    wide_doc = os.path.join(folder, "wide.md")
    wide_again = os.path.join(folder, "wide-again.md")
    for target in (wide_doc, wide_again):
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("# 寬圖\n\n![寬圖](wide.png)\n\n" + filler)
    broken_doc = os.path.join(folder, "broken.md")
    with open(broken_doc, "w", encoding="utf-8") as handle:
        handle.write("![載不到的圖](" + "很長的資料夾名稱/" * 60 + "x.png)\n\n" + filler)
    diagram_doc = os.path.join(folder, "diagram.md")
    with open(diagram_doc, "w", encoding="utf-8") as handle:
        handle.write("# 圖\n\n```mermaid\nflowchart LR\n  A[甲節點] --> B[乙節點]\n```\n\n")
    other_doc = os.path.join(folder, "other.md")
    with open(other_doc, "w", encoding="utf-8") as handle:
        handle.write("# 另一份\n")

    settings = _settings_handle()
    v = MarkdownViewer()
    try:
        v.set_content_width(900)
        v.resize(1470, 900)
        v.show()
        pump(300)
        v.open_path(wide_doc, push_history=False)
        pump(400)
        b = v.browser

        def picture_width() -> int:
            loaded = b.document().resource(image_type, QUrl.fromLocalFile(wide))
            return loaded.width() if isinstance(loaded, QImage) else -1

        check("限寬 900、視窗 1470：寬圖縮到內文欄寬以內，沒有橫向捲軸",
              0 < picture_width() <= b.column_width()
              and b.horizontalScrollBar().maximum() == 0,
              f"圖寬={picture_width()} 欄寬={b.column_width()} "
              f"橫向捲軸={b.horizontalScrollBar().maximum()}")

        # 從沒有直向捲軸的短文件切過去：圖載入時捲軸還沒出現，欄寬是照沒有捲軸算的
        v.set_content_width(0)
        v.open_path(other_doc, push_history=False)
        v.resize(800, 700)
        pump(600)
        v.open_path(wide_again, push_history=False)
        pump(400)
        check("不限寬、視窗 800：直向捲軸出現後寬圖也不凸出去",
              b.verticalScrollBar().maximum() > 0
              and b.horizontalScrollBar().maximum() == 0,
              f"圖寬={picture_width()} 欄寬={b.column_width()} "
              f"橫向捲軸={b.horizontalScrollBar().maximum()}")

        v.resize(1470, 900)
        pump(600)
        v.set_content_width(720)
        pump(300)
        check("內文寬度從不限切到 720：寬圖照新欄寬重畫，沒有橫向捲軸",
              0 < picture_width() <= 720 and b.horizontalScrollBar().maximum() == 0,
              f"圖寬={picture_width()} 橫向捲軸={b.horizontalScrollBar().maximum()}")

        v.set_content_width(900)
        v.open_path(broken_doc, push_history=False)
        pump(400)
        check("破圖佔位（超長路徑）也不凸出內文欄",
              v.browser.horizontalScrollBar().maximum() == 0,
              f"橫向捲軸={v.browser.horizontalScrollBar().maximum()}")
    finally:
        v.close()
        pump(150)
        settings.remove(config.KEY_CONTENT_WIDTH)

    v = MarkdownViewer()
    try:
        v.resize(1000, 760)
        v.show()
        pump(300)
        v.open_path(diagram_doc, push_history=False)
        pump(400)
        bar = v.find_bar
        images = bar._diagram_images()
        url = QUrl(f"mermaid:{images[0][1]}") if images else QUrl()

        def diagram() -> QImage | None:
            loaded = v.browser.document().resource(image_type, url)
            return loaded if isinstance(loaded, QImage) else None

        start = diagram()
        v.show_find()
        pump(200)
        bar.input.setText("甲節點")
        pump(bar.DEBOUNCE_MS + 300)
        check("前提：搜尋到圖表裡的字，高亮圖推進了文件",
              bool(images) and bool(bar._pushed), f"圖={len(images)} 推過={bar._pushed}")
        bar.deactivate()
        pump(200)
        size = v._font_point_size
        v._set_font_point_size(size + 4)
        pump(400)
        bigger = diagram()
        check("搜尋過再關掉搜尋列，調大字級後圖表照新字級重畫（推進去的圖沒有殘留）",
              start is not None and bigger is not None and bigger.width() > start.width(),
              f"原本={None if start is None else start.size()} "
              f"字級 +4 後={None if bigger is None else bigger.size()}")
        v._set_font_point_size(size)
        pump(300)

        v.show_find()
        pump(200)
        bar.input.setText("甲節點")
        pump(bar.DEBOUNCE_MS + 300)
        pinned = diagram()
        before_key = pinned.cacheKey() if pinned is not None else None
        v.apply_theme("dark" if v._theme == "light" else "light")
        pump(500)
        repainted = diagram()
        check("搜尋列開著時換主題：高亮圖依新主題重畫，不是留著舊的那張",
              repainted is not None and repainted.cacheKey() != before_key
              and bool(bar._pushed),
              f"推過={bar._pushed}")

        first_doc = v.browser.document()
        highlighted = diagram()
        highlighted_key = highlighted.cacheKey() if highlighted is not None else None
        v.open_path(other_doc, new_tab=True)
        pump(400)
        left_behind = first_doc.resource(image_type, url)
        check("換到別的分頁時，舊分頁裡推進去的高亮圖被撤掉",
              isinstance(left_behind, QImage) and left_behind.cacheKey() != highlighted_key,
              "舊分頁的文件還拿得到推進去的那張高亮圖")
    finally:
        v.close()
        pump(150)


def section_buttons(args) -> None:
    """Markdown 按鈕 [文字](連結){.button}：轉換、繪製、互動。

    Qt 的行內元素沒有 padding 與圓角，按鈕是 <a> 裡一張自己畫的圖片
    （mdbutton:變體/序號/縮排層數/表格欄數）。滑鼠移上去、按下、Tab 選到
    是改那個字元的圖片名稱（網址最後一段帶狀態），不是 addResource 推圖——
    推進去的圖不會被 setHtml 清掉，換主題、字級後按鈕會卡在舊圖。
    """
    import html as html_module

    from PyQt6.QtCore import QEvent, QEventLoop, QPoint, QPointF, Qt, QTimer, QUrl
    from PyQt6.QtGui import (
        QColor, QFontMetricsF, QImage, QMouseEvent, QTextCursor, QTextDocument,
    )
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication

    from app import browser as browser_mod
    from app import document, icons, styles
    from app.viewer import MarkdownViewer

    app = QApplication.instance() or QApplication([])

    def pump(ms=100):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    def convert(src: str) -> str:
        """轉換丟例外時記成失敗、回傳空字串，讓後面那條檢查照常變紅。"""
        try:
            return document.markdown_to_html(src, "light")
        except Exception as exc:  # noqa: BLE001
            check(f"按鈕轉換時丟出例外（輸入 {src[:24]!r}）", False,
                  f"{type(exc).__name__}: {exc}")
            return ""

    button_re = re.compile(
        r'<img alt="([^"]*)" class="mdbutton" src="mdbutton:([^"]+)" '
        r'style="vertical-align: middle" />')

    def buttons(text: str) -> list[tuple[str, str]]:
        return [(html_module.unescape(alt), src) for alt, src in button_re.findall(text)]

    # ---- 轉換 ---------------------------------------------------------------
    html = convert("[開啟說明](docs/a.md){.button}")
    check("按鈕轉換：連結裡換成 mdbutton 圖片，href 保留、標籤放在 alt、段落標 btnblock",
          '<p class="btnblock"><a class="button" href="docs/a.md"><img alt="開啟說明" '
          'class="mdbutton" src="mdbutton:primary/1/0/0" style="vertical-align: middle" />'
          '</a></p>' in html, html)

    forms = {
        "{: .button }": "[甲](a.md){: .button }",
        "參考式": "[乙][r]{.button}\n\n[r]: https://example.com",
        "角括號網址": "<https://example.com>{.button}",
        "帶 title": '[丙](c.md "提示"){.button}',
    }
    results = {name: convert(src) for name, src in forms.items()}
    check("按鈕轉換：attr_list 的各種寫法（{: }、參考式、角括號網址、帶 title）都變按鈕",
          all(len(buttons(h)) == 1 for h in results.values())
          and 'title="提示"' in results["帶 title"],
          str({name: len(buttons(h)) for name, h in results.items()}))

    secondary = convert("[甲](a){.button .secondary} [乙](b){#go .button .secondary}")
    upper = convert("[丙](c){.Button}")
    check("按鈕轉換：.secondary 是外框樣式；class 大小寫不同（.Button）不轉",
          [src.split("/")[0] for _alt, src in buttons(secondary)] == ["secondary", "secondary"]
          and not buttons(upper),
          f"{buttons(secondary)} {buttons(upper)}")

    skipped = {
        "空標籤": "[](x){.button}",
        "圖片連結": "[![圖](a.png)](x){.button}",
        "圖片加文字的連結": "[![圖](a.png) 下載](x){.button}",
        "{.button} 前有空白": "[甲](x) {.button}",
        "class 是 buttons": "[甲](x){.buttons}",
        "沒有連結目標": "[甲](){.button}",
    }
    leftovers = {name: len(buttons(convert(src))) for name, src in skipped.items()}
    check("按鈕轉換：空標籤、圖片連結、{.button} 前有空白、class 不是 button、沒有連結目標都不轉",
          not any(leftovers.values()), str(leftovers))

    html = convert("[Q &amp; A](x){.button} [版權 &copy; 2026](x){.button} "
                   "[按 <kbd>Ctrl</kbd> 鍵](x){.button} [a<br>b](x){.button} [a \\* b](x){.button}")
    check("按鈕標籤的佔位符還原：&amp;、&copy;、<kbd>、<br>、\\* 都變回正常文字",
          [alt for alt, _src in buttons(html)] == ["Q & A", "版權 © 2026", "按 Ctrl 鍵", "a b", "a * b"]
          and "\x02" not in html and "wzxhzdk" not in html,
          str([alt for alt, _src in buttons(html)]))

    html = convert("[**粗體**   按鈕](x){.button}")
    check("按鈕標籤的格式被壓平（粗體只留文字、連續空白壓成一個）",
          [alt for alt, _src in buttons(html)] == ["粗體 按鈕"], html)

    source = "[甲](a){.button} [乙](b){.button}\n\n- [丙](c){.button}\n"
    first, second = convert(source), convert(source)
    serials = [src.split("/")[1] for _alt, src in buttons(first)]
    check("按鈕序號從 1 起、互不重複；同一份文字轉兩次結果逐字相同",
          serials == ["1", "2", "3"] and first == second, f"{serials} 相同={first == second}")

    html = convert("- 外\n    - [甲](a){.button}\n\n> [乙](b){.button}\n\n"
                   "| 欄 | 欄 |\n|---|---|\n| [丙](c){.button} | d |\n")
    check("按鈕網址記下縮排層數與表格欄數（巢狀清單 2、引言 1、兩欄表格 2）",
          [src for _alt, src in buttons(html)]
          == ["primary/1/2/0", "primary/2/1/0", "primary/3/0/2"],
          str(buttons(html)))

    alone = convert("[甲](a){.button} [乙](b){.button}")
    mixed = convert("文字 [甲](a){.button}")
    check("只放按鈕的段落標 btnblock，和文字同段的不標",
          '<p class="btnblock">' in alone and "btnblock" not in mixed, f"{alone} | {mixed}")

    long_label = "這是一顆標籤超過二十個字的按鈕會自動補上提示文字"
    auto = convert(f"[{long_label}](a){{.button}}")
    short = convert("[短標籤](a){.button}")
    kept = convert(f'[{long_label}](a "作者的提示"){{.button}}')
    check("長標籤沒寫 title 時自動補全文當提示；短的不補；作者寫的不蓋掉",
          f'title="{long_label}"' in auto and "title=" not in short
          and 'title="作者的提示"' in kept, f"{auto} | {short} | {kept}")

    # ---- 繪製 ---------------------------------------------------------------
    image_type = QTextDocument.ResourceType.ImageResource.value
    folder = tempfile.mkdtemp(prefix="mdreader-buttons-")

    def write(name: str, text: str) -> str:
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    row_doc = write("row.md",
                    "[主要](https://example.com/a){.button} "
                    "[次要](https://example.com/b){.button .secondary} "
                    "[第三](https://example.com/c){.button}\n\n"
                    + "".join(f"第 {i} 段內文。\n\n" for i in range(60)))

    def button_positions(browser) -> list[int]:
        found = []
        doc = browser.document()
        block = doc.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                fmt = fragment.charFormat()
                if fmt.isImageFormat() and fmt.toImageFormat().name().startswith("mdbutton:"):
                    found.append(fragment.position())
                it += 1
            block = block.next()
        return found

    def name_at(browser, position: int) -> str:
        cursor = QTextCursor(browser.document())
        cursor.setPosition(position + 1)
        return cursor.charFormat().toImageFormat().name()

    def center_of(browser, position: int, fraction: float = 0.5) -> QPoint:
        doc = browser.document()
        block = doc.findBlock(position)
        line = block.layout().lineForTextPosition(position - block.position())
        left = line.cursorToX(position - block.position())
        right = line.cursorToX(position - block.position() + 1)
        left = left[0] if isinstance(left, tuple) else left
        right = right[0] if isinstance(right, tuple) else right
        rect = doc.documentLayout().blockBoundingRect(block)
        return QPoint(int(rect.left() + left + (right - left) * fraction
                          - browser.horizontalScrollBar().value()),
                      int(rect.top() + line.y() + line.height() / 2
                          - browser.verticalScrollBar().value()))

    def loaded(browser, name: str) -> QImage | None:
        try:
            image = browser.loadResource(image_type, QUrl(name))
        except Exception:  # noqa: BLE001
            return None
        return image if isinstance(image, QImage) and not image.isNull() else None

    def pixel(image: QImage, x: float, y: float) -> QColor:
        dpr = image.devicePixelRatio()
        return image.pixelColor(int(x * dpr), int(y * dpr))

    def luminance(colour: QColor) -> float:
        def channel(value: float) -> float:
            return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
        return (0.2126 * channel(colour.redF()) + 0.7152 * channel(colour.greenF())
                + 0.0722 * channel(colour.blueF()))

    def contrast(a: QColor, b: QColor) -> float:
        high, low = sorted((luminance(a), luminance(b)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    margin = config.BUTTON_FOCUS_MARGIN
    clicks: list[str] = []
    v = MarkdownViewer()
    v._open_external = lambda url: clicks.append(url.toString())
    try:
        v.resize(1000, 700)
        v.show()
        pump(300)
        v.apply_theme("light")
        v.open_path(row_doc, push_history=False)
        pump(400)
        b = v.browser
        positions = button_positions(b)
        check("前提：這份文件有三顆按鈕", len(positions) == 3, str(positions))
        first_name = "mdbutton:primary/1/0/0"

        image = loaded(b, first_name)
        font = b.button_font()
        metrics = QFontMetricsF(font)
        expected_height = round(metrics.height() * config.BUTTON_HEIGHT_RATIO) + 2 * margin
        logical = (image.width() / image.devicePixelRatio(),
                   image.height() / image.devicePixelRatio()) if image else (0, 0)
        check("按鈕畫得出來：高度＝標籤行高 × 倍數＋焦點邊",
              image is not None and abs(logical[1] - expected_height) <= 1,
              f"圖={logical} 預期高={expected_height}")
        pad = round(font.pixelSize() * config.BUTTON_PADDING_EM)
        check("按鈕寬度＝標籤寬＋兩側內距＋焦點邊",
              abs(logical[0] - (metrics.horizontalAdvance("主要") + 2 * pad + 2 * margin)) <= 1.5,
              f"寬={logical[0]} 標籤={metrics.horizontalAdvance('主要'):.1f} 內距={pad}")

        middle = margin + (logical[1] - 2 * margin) / 2
        light = styles.palette("light")
        check("淺色主題的實心按鈕底色是 button_bg",
              image is not None and pixel(image, margin + 2, middle).name() == light["button_bg"],
              pixel(image, margin + 2, middle).name() if image else "沒有圖")

        hover = loaded(b, first_name + "/hover")
        pressed = loaded(b, first_name + "/pressed")
        normal_lum = luminance(pixel(image, margin + 2, middle)) if image else 0
        check("滑鼠移上去、按下的底色依序變暗（白字對比只會更高）",
              hover is not None and pressed is not None
              and normal_lum > luminance(pixel(hover, margin + 2, middle))
              > luminance(pixel(pressed, margin + 2, middle)),
              f"{pixel(image, margin + 2, middle).name()} "
              f"{pixel(hover, margin + 2, middle).name() if hover else '-'} "
              f"{pixel(pressed, margin + 2, middle).name() if pressed else '-'}")

        ratios = {theme: contrast(QColor(styles.palette(theme)["button_text"]),
                                  QColor(styles.palette(theme)["button_bg"]))
                  for theme in ("light", "dark")}
        check("兩種主題的按鈕字對底色對比都至少 4.5:1",
              all(r >= 4.5 for r in ratios.values()),
              str({k: round(r, 2) for k, r in ratios.items()}))

        second_name = "mdbutton:secondary/2/0/0"
        outline = loaded(b, second_name)
        outline_hover = loaded(b, second_name + "/hover")
        inside = pixel(outline_hover, margin + 4, middle) if outline_hover else QColor()
        check("外框按鈕：平常中間透明；滑鼠移上去鋪半透明底（不是被塗成不透明的黑）",
              outline is not None and pixel(outline, margin + 4, middle).alpha() == 0
              and 0 < inside.alpha() < 255,
              f"平常 alpha={pixel(outline, margin + 4, middle).alpha() if outline else '-'} "
              f"hover={inside.name(QColor.NameFormat.HexArgb)}")

        focused = loaded(b, first_name + "/focus")
        ring = pixel(focused, 1.5, middle) if focused else QColor()
        check("Tab 選到的按鈕外圍有焦點框，平常那一圈是透明的",
              focused is not None and ring.alpha() > 128 and image is not None
              and pixel(image, 1.5, middle).alpha() == 0,
              f"焦點框={ring.name(QColor.NameFormat.HexArgb)}")

        single, _ = icons.button_image("主要", font, "primary", "normal", light, 2000, 1.0)
        double, _ = icons.button_image("主要", font, "primary", "normal", light, 2000, 2.0)
        check("DPR 2 時實體像素加倍、邏輯尺寸不變",
              abs(double.width() - 2 * single.width()) <= 2
              and double.devicePixelRatio() == 2.0,
              f"1x={single.size()} 2x={double.size()} dpr={double.devicePixelRatio()}")

        seen_fonts: list[str] = []
        real_button_image = icons.button_image

        def spying_button_image(label, used_font, *rest):
            seen_fonts.append(used_font.family())
            return real_button_image(label, used_font, *rest)

        icons.button_image = spying_button_image
        try:
            b.set_language("en")
            loaded(b, first_name)
            b.set_language("zh_TW")
            loaded(b, first_name)
        finally:
            icons.button_image = real_button_image
        check("按鈕字型跟內文一樣隨介面語言換（英文 Segoe UI、中文微軟正黑體）",
              seen_fonts == ["Segoe UI", "Microsoft JhengHei"], str(seen_fonts))

        bad = ["mdbutton:foo", "mdbutton:primary/x/0/0", "mdbutton:primary/1/0",
               "mdbutton:weird/1/0/0", "mdbutton:primary/99/0/0", "mdbutton:primary/1/0/0/blink"]
        survived = {name: loaded(b, name) is not None for name in bad}
        check("手寫的怪 mdbutton 網址退回破圖佔位，不丟例外",
              all(survived.values()), str(survived))

        amp_doc = write("amp.md", "[Q &amp; A](https://example.com/q){.button}\n")
        v.open_path(amp_doc, push_history=False)
        pump(300)
        check("閱讀區拿到的按鈕標籤是還原後的文字（&amp; 變回 &）",
              list(v.browser._button_labels.values()) == ["Q & A"],
              str(v.browser._button_labels))
        v.open_path(row_doc, push_history=False)
        pump(300)
        check("含按鈕（沒有截斷）的文件不算可縮放圖片，拉視窗不必重新渲染",
              not v._tab.has_scalable_images and not b.buttons_outgrown(),
              f"scalable={v._tab.has_scalable_images} outgrown={b.buttons_outgrown()}")

        # ---- 互動 -----------------------------------------------------------
        point = center_of(b, positions[0])
        QTest.mouseMove(b.viewport(), point)
        pump(80)
        check("滑鼠移到按鈕上游標變成手指",
              b.viewport().cursor().shape() == Qt.CursorShape.PointingHandCursor,
              str(b.viewport().cursor().shape()))

        QTest.mouseMove(b.viewport(), center_of(b, positions[1]))
        pump(60)
        names = [name_at(b, p) for p in positions]
        check("滑鼠移上去只換那一顆：第二顆是 hover，其他維持一般",
              names == [first_name, second_name + "/hover", "mdbutton:primary/3/0/0"], str(names))
        # 指在右半邊：hitTest 這時回傳的是圖片後面那個位置
        QTest.mouseMove(b.viewport(), center_of(b, positions[2], 0.8))
        pump(60)
        names = [name_at(b, p) for p in positions]
        check("移到另一顆（指在它的右半邊）時前一顆恢復一般",
              names == [first_name, second_name, "mdbutton:primary/3/0/0/hover"], str(names))

        QApplication.sendEvent(b.viewport(), QEvent(QEvent.Type.Leave))
        pump(60)
        check("滑鼠離開閱讀區（viewport 收到 Leave）按鈕恢復一般",
              name_at(b, positions[2]) == "mdbutton:primary/3/0/0" and b._hover_pos is None,
              name_at(b, positions[2]))

        point = center_of(b, positions[0])
        QTest.mouseMove(b.viewport(), point)
        pump(40)
        QTest.mousePress(b.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        pump(40)
        during = name_at(b, positions[0])
        QTest.mouseRelease(b.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        pump(80)
        after = name_at(b, positions[0])
        check("按下換成 pressed，放開後回到 hover",
              during == first_name + "/pressed" and after == first_name + "/hover",
              f"按著={during} 放開={after}")
        check("點按鈕走一般連結的路：外部網址交給 _open_external",
              clicks == ["https://example.com/a"], str(clicks))

        real_cursor = browser_mod.QCursor
        target_global = b.viewport().mapToGlobal(point)

        class FixedCursor:
            @staticmethod
            def pos():
                return target_global

        browser_mod.QCursor = FixedCursor
        try:
            b.verticalScrollBar().setValue(300)
            pump(80)
            scrolled_hover = b._hover_pos
            name_after_scroll = name_at(b, positions[0])
            b.verticalScrollBar().setValue(0)
            pump(80)
            back_hover = b._hover_pos
        finally:
            browser_mod.QCursor = real_cursor
        check("滾輪捲走後依游標位置重算：按鈕離開游標就不再亮，捲回來又亮",
              scrolled_hover is None and name_after_scroll == first_name
              and back_hover == positions[0],
              f"捲走={scrolled_hover} {name_after_scroll} 捲回={back_hover}")
        QApplication.sendEvent(b.viewport(), QEvent(QEvent.Type.Leave))
        pump(40)

        hovered_targets: list[str] = []
        b.highlighted.connect(lambda url: hovered_targets.append(url.toString()))
        b.setFocus()
        start = QTextCursor(b.document())
        start.setPosition(0)
        b.setTextCursor(start)
        QTest.keyClick(b, Qt.Key.Key_Tab)
        pump(60)
        check("Tab 選到按鈕：畫焦點框，狀態列收到連結目標",
              name_at(b, positions[0]) == first_name + "/focus"
              and "https://example.com/a" in hovered_targets,
              f"{name_at(b, positions[0])} {hovered_targets}")
        clicks.clear()
        QTest.keyClick(b, Qt.Key.Key_Return)
        pump(80)
        check("Tab 選到按鈕後按 Enter 會觸發連結", clicks == ["https://example.com/a"], str(clicks))
        point = center_of(b, positions[0])
        QTest.mouseClick(b.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, point)
        pump(80)
        QApplication.sendEvent(b.viewport(), QEvent(QEvent.Type.Leave))
        pump(60)
        check("滑鼠點過之後不再畫鍵盤焦點框（同 :focus-visible）",
              name_at(b, positions[0]) == first_name, name_at(b, positions[0]))

        QTest.mouseMove(b.viewport(), center_of(b, positions[1]))
        pump(60)
        v.apply_theme("dark")
        pump(400)
        positions = button_positions(b)
        dark_image = loaded(b, first_name)
        names = [name_at(b, p) for p in positions]
        check("換主題後按鈕全部回到一般狀態、改用深色主題的底色（滑鼠移上去過的也一樣）",
              names == [first_name, second_name, "mdbutton:primary/3/0/0"]
              and dark_image is not None
              and pixel(dark_image, margin + 2, middle).name()
              == styles.palette("dark")["button_bg"],
              f"{names} {pixel(dark_image, margin + 2, middle).name() if dark_image else '-'}")
        QTest.mouseMove(b.viewport(), center_of(b, positions[1], 0.3))
        pump(60)
        check("換主題後再把滑鼠移到同一顆按鈕上，照樣會亮",
              name_at(b, positions[1]) == second_name + "/hover", name_at(b, positions[1]))
        QApplication.sendEvent(b.viewport(), QEvent(QEvent.Type.Leave))
        pump(40)
        before = loaded(b, first_name)
        size = v._font_point_size
        v._set_font_point_size(size + 4)
        pump(400)
        grown = loaded(b, first_name)
        check("字級調大後按鈕跟著變大",
              before is not None and grown is not None and grown.height() > before.height(),
              f"{None if before is None else before.size()} → {None if grown is None else grown.size()}")
        v._set_font_point_size(size)
        v.apply_theme("light")
        pump(300)

        # 滑鼠點連結後 Qt 會把它選起來當鍵盤焦點、畫一圈虛線框（使用者回報）
        links_doc = write("links.md",
                          "[按鈕](https://example.com/a){.button} 文字 "
                          "[一般連結文字](https://example.com/b) 結尾\n\n"
                          "[跳到下面](#下面){.button}\n\n"
                          + "".join(f"填充段落 {i}。\n\n" for i in range(50))
                          + "## 下面\n\n底部\n")
        v.open_path(links_doc, push_history=False)
        pump(300)
        b = v.browser
        plain = b.document().toPlainText()
        clicks.clear()
        QTest.mouseClick(b.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, center_of(b, 0))
        pump(80)
        check("滑鼠點按鈕之後不留選取（不會出現虛線焦點框）",
              clicks == ["https://example.com/a"] and not b.textCursor().hasSelection(),
              f"{clicks} 選取={b.textCursor().selectedText()!r}")
        link_pos = plain.index("一般連結文字")
        QTest.mouseClick(b.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, center_of(b, link_pos + 2))
        pump(80)
        check("滑鼠點一般文字連結之後也不留選取",
              clicks[-1:] == ["https://example.com/b"] and not b.textCursor().hasSelection(),
              f"{clicks} 選取={b.textCursor().selectedText()!r}")

        start_point = center_of(b, link_pos + 1)
        end_point = center_of(b, link_pos + 4)
        QTest.mousePress(b.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, start_point)
        QApplication.sendEvent(b.viewport(), QMouseEvent(
            QEvent.Type.MouseMove, QPointF(end_point),
            QPointF(b.viewport().mapToGlobal(end_point)),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        QTest.mouseRelease(b.viewport(), Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier, end_point)
        pump(80)
        check("在連結文字上拖曳選字，選取照常留著（只有「點」連結才清掉）",
              len(b.textCursor().selectedText()) >= 2, repr(b.textCursor().selectedText()))

        jump_pos = plain.index("￼", 1)
        before = b.verticalScrollBar().value()
        QTest.mouseClick(b.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, center_of(b, jump_pos))
        pump(200)
        check("點「#錨點」按鈕跳過去後不留選取，也不會被捲回按鈕那裡",
              b.verticalScrollBar().value() > before + 200 and not b.textCursor().hasSelection(),
              f"捲動 {before}→{b.verticalScrollBar().value()} 選取={b.textCursor().hasSelection()}")
    finally:
        v.close()
        pump(150)

    # ---- 長標籤與視窗寬度 -----------------------------------------------------
    long_text = "很長的按鈕標籤" * 30
    containers = {
        "段落": f"[{long_text}](x){{.button}}\n",
        "三層清單": f"- a\n    - b\n        - [{long_text}](x){{.button}}\n",
        "引言": f"> [{long_text}](x){{.button}}\n",
        "兩欄表格": f"| 欄 | 欄 |\n|---|---|\n| [{long_text}](x){{.button}} | b |\n",
    }
    renders: list[int] = []
    v = MarkdownViewer()
    real_render = v._render

    def counting_render(*a, **k):
        renders.append(1)
        return real_render(*a, **k)

    v._render = counting_render
    try:
        v.resize(700, 700)
        v.show()
        pump(300)
        overflow = {}
        for name, text in containers.items():
            v.open_path(write(f"long-{name}.md", text), push_history=False)
            pump(300)
            sizes = list(v.browser._button_sizes.values())
            overflow[name] = (v.browser.horizontalScrollBar().maximum(),
                              bool(sizes) and sizes[0][1])
        check("長標籤在段落、三層清單、引言、兩欄表格裡都被截斷，沒有橫向捲軸",
              all(bar == 0 and elided for bar, elided in overflow.values()), str(overflow))

        renders.clear()
        v.resize(1000, 700)
        pump(600)
        check("截斷過的按鈕：視窗變寬後照新寬度重新渲染",
              len(renders) >= 1 and v.browser.horizontalScrollBar().maximum() == 0,
              f"重新渲染 {len(renders)} 次")

        v.resize(700, 700)
        pump(600)
        v.open_path(write("long-段落-again.md", containers["段落"]), push_history=False)
        pump(300)
        renders.clear()
        # 縮 23px：剛好在 viewer 的 24px 重新渲染門檻以下。縮太少會被截斷時一個字
        # 一個字砍出來的空隙（中文一字約 15px）吃掉，驗不出寬度上限有沒有留餘裕
        v.resize(677, 700)
        pump(600)
        check("視窗縮窄不到 24px（不重新渲染）時，截斷的按鈕也不凸出去",
              not renders and v.browser.horizontalScrollBar().maximum() == 0,
              f"重新渲染 {len(renders)} 次 橫向捲軸={v.browser.horizontalScrollBar().maximum()}")

        v.open_path(row_doc, push_history=False)
        pump(300)
        cursor = QTextCursor(v.browser.document())
        cursor.setPosition(20)
        cursor.setPosition(30, QTextCursor.MoveMode.KeepAnchor)
        v.browser.setTextCursor(cursor)
        renders.clear()
        v.resize(800, 700)
        pump(600)
        check("一般按鈕的文件拉視窗不重新渲染，選取的文字還在",
              not renders and v.browser.textCursor().hasSelection(),
              f"重新渲染 {len(renders)} 次 選取={v.browser.textCursor().hasSelection()}")

        many = write("many.md", "".join(
            f"## 第 {i} 節\n\n[按鈕 {i}](https://example.com/{i}){{.button}}\n\n"
            for i in range(300)))
        v.open_path(many, push_history=False)
        check("前提：長文件走分段渲染（有待補的片段）",
              len(v._tab.pending_chunks) > 0, str(len(v._tab.pending_chunks)))
        for _ in range(60):
            if not v._tab.pending_chunks:
                break
            pump(50)
        v.flush_pending_chunks()
        pump(200)
        check("分段補上的按鈕也畫得出來（300 顆都載入過）",
              len(v.browser._button_sizes) == 300, str(len(v.browser._button_sizes)))
    finally:
        v.close()
        pump(150)


def section_clickable_tasks(args) -> None:
    """能點的勾選框：點了切換 [ ]／[x] 並寫回 .md（只改那一個位元組）。

    轉換前在每個任務行插行號記號（qt_html.TaskMarkPreprocessor），轉換時換成
    <a href="mdtask:行號:摘要">；寫回（app/task_toggle.py）前比對行號、勾選狀態、
    那一行的摘要與磁碟上的內容，任何一樣對不上就拒絕，寧可請使用者再點一次也
    不寫錯行。寫成功只換那顆框的圖，不重新渲染。
    """
    import stat

    from PyQt6.QtCore import QEventLoop, QPoint, Qt, QTimer
    from PyQt6.QtGui import QTextCursor
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication

    from app import document, language, qt_html, task_toggle
    from app.viewer import MarkdownViewer

    app = QApplication.instance() or QApplication([])

    def pump(ms=100):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        for _ in range(3):
            app.processEvents()

    link_re = re.compile(r'<a class="tasklink" href="mdtask:(\d+):([0-9a-f]{8})">'
                         r'<img class="taskbox" src="mdres:checkbox-(on|off)" /></a>')

    def convert(src: str) -> str:
        try:
            return document.markdown_to_html(src, "light")
        except Exception as exc:  # noqa: BLE001
            check(f"可點勾選框轉換時丟出例外（輸入 {src[:24]!r}）", False,
                  f"{type(exc).__name__}: {exc}")
            return ""

    def lines_of(text: str) -> list[str]:
        return re.split(r"\r\n|\r|\n", text)

    def labelled(text: str) -> list[str]:
        """每個可點勾選框對到的原文那一行（照寫回時的換算）。"""
        offset = task_toggle.body_line_offset(text)
        source = lines_of(text)
        return [source[offset + int(line)].strip()
                for line, _digest, _state in link_re.findall(convert(text))]

    # ---- 轉換：行號對到原文 ---------------------------------------------------
    doc = ("# 標題\n\n- [ ] 緊密一\n- [x] 緊密二\n\n段落\n\n- [ ] 鬆散一\n\n- [x] 鬆散二\n\n"
           "1. [ ] 有序\n    - [ ] 巢狀\n\n> - [ ] 引言裡\n")
    check("每個任務行都變成可點的連結，行號對到原文那一行（緊密、鬆散、有序、巢狀、引言裡）",
          labelled(doc) == ["- [ ] 緊密一", "- [x] 緊密二", "- [ ] 鬆散一", "- [x] 鬆散二",
                            "1. [ ] 有序", "- [ ] 巢狀", "> - [ ] 引言裡"],
          str(labelled(doc)))

    fm = "---\ntitle: a\rtags: b\n---\n- [ ] 一\n- [ ] 二\n"
    crlf = "---\r\ntitle: a\r\n---\r\n- [ ] 一\r\n- [x] 二\r\n"
    lone_cr = "- [ ] 一\r- [ ] 二\r"
    check("front matter（含單獨 \\r）、CRLF、單獨 \\r 換行時行號都對",
          labelled(fm) == ["- [ ] 一", "- [ ] 二"]
          and labelled(crlf) == ["- [ ] 一", "- [x] 二"]
          and labelled(lone_cr) == ["- [ ] 一", "- [ ] 二"],
          f"{labelled(fm)} {labelled(crlf)} {labelled(lone_cr)}")

    leaky = {
        "圍欄": "```python\n- [ ] 圍欄裡\n```\n",
        "縮排程式碼": "text\n\n    :::python\n    - [ ] foo = bar\n",
        "原始 HTML": "<div>\n- [ ] 原始\n</div>\n",
        "註腳定義": "正文[^1]\n\n[^1]: [ ] 註腳\n",
        "沒關上的圍欄": "Use ``` here\n```\n\n- [ ] 之後\n",
    }
    results = {name: convert(src) for name, src in leaky.items()}
    # 被 Pygments 上色的程式碼：記號沒先清掉的話會被切碎，多出一串行號數字
    code_text = re.sub(r"<[^>]+>", "", results["縮排程式碼"])
    check("圍欄、縮排程式碼、原始 HTML、註腳定義裡都不留記號，程式碼不會多出數字",
          not any("\x02" in h or "mdtask" in h for name, h in results.items()
                  if name != "沒關上的圍欄")
          and "- [ ] foo = bar" in code_text and not re.search(r"\d", code_text),
          str({name: ("\x02" in h, "mdtask" in h) for name, h in results.items()}) + code_text)
    check("沒關上的 ``` 之後的任務照樣能點（圍欄範圍照 Python-Markdown 判斷）",
          len(link_re.findall(results["沒關上的圍欄"])) == 1, results["沒關上的圍欄"])

    empty = convert("- [ ] \n- [ ]　全形空白\n")
    check("空任務不能點（插記號會改變排版）；框後接全形空白的能點",
          len(link_re.findall(empty)) == 1 and "全形空白" in empty, empty)

    # 半形空白之後的全形空白是內容的縮排：照留，框也要能點
    indented = "- [ ] \u3000甲\n- [x] \u3000\u3000乙\n"
    shown = convert(indented)
    check("框後的內容用全形空白縮排：框能點，縮排照留",
          labelled(indented) == indented.splitlines()
          and "</a>\u3000甲" in shown and "</a>\u3000\u3000乙" in shown, shown)

    converter = document._build_converter("light")
    wanted = ("normalize_whitespace", "task_mark", "mermaid_fence",
              "fenced_code_block", "html_block")
    ranked = [item.name for item in sorted(converter.preprocessors._priority,
                                           key=lambda item: -item.priority)
              if item.name in wanted]
    check("前處理順序：normalize_whitespace → task_mark → mermaid_fence → fenced_code_block → html_block",
          ranked == list(wanted), str(ranked))

    plain = document._build_converter("light")
    plain.preprocessors.deregister("task_mark")
    samples = [doc, fm, crlf, "- [ ] **粗**尾\n- [x] https://example.com 網址\n",
               "- [ ] ~~刪~~ `碼` <b>粗</b> &amp;\n"]
    unchanged = []
    for src in samples:
        _table, body = document.split_front_matter(src)
        marked = re.sub(r'<a class="tasklink" href="mdtask:\d+:[0-9a-f]{8}">(<img [^>]*/>)</a>',
                        r"\1", converter.convert(body))
        plain.reset()
        converter.reset()
        unchanged.append(marked == plain.convert(body))
    check("除了多包一層 <a>，輸出和不插記號時逐字相同", all(unchanged), str(unchanged))

    # ---- 寫回 ---------------------------------------------------------------
    folder = tempfile.mkdtemp(prefix="mdreader-clicktask-")
    source = "---\ntitle: 測試\n---\n# 待辦\n\n- [ ] 第一項 十卅\n- [X] 第二項\n\n  - [ ] 巢狀\n"

    def first_link(text: str, nth: int = 0):
        line, digest, state = link_re.findall(convert(text))[nth]
        return int(line), digest, state == "on"

    def toggle_file(name: str, raw: bytes, nth: int = 0):
        path = os.path.join(folder, name)
        with open(path, "wb") as handle:
            handle.write(raw)
        text, meta = document.read_text_file(path)
        line, digest, checked = first_link(text, nth)
        try:
            toggled, new_meta = task_toggle.write_toggle(path, text, meta, line, digest, checked)
        except task_toggle.ToggleError as error:
            return path, raw, open(path, "rb").read(), error.key, None, meta
        return path, raw, open(path, "rb").read(), toggled, new_meta, meta

    def changed_bytes(before: bytes, after: bytes) -> int:
        if len(before) != len(after):
            return -1
        return sum(1 for a, b in zip(before, after) if a != b)

    encodings = {
        "utf-8": source.encode("utf-8"),
        "utf-8-sig": b"\xef\xbb\xbf" + source.encode("utf-8"),
        "cp950（含十卅）": source.encode("cp950"),
        "gbk": source.replace("卅", "").encode("gbk"),
        "utf-16 LE": b"\xff\xfe" + source.encode("utf-16-le"),
        "utf-16 BE": b"\xfe\xff" + source.encode("utf-16-be"),
    }
    outcome = {}
    for name, raw in encodings.items():
        _path, before, after, toggled, _meta, _old = toggle_file(f"{len(outcome)}.md", raw)
        line = lines_of(toggled.text)[toggled.line] if not isinstance(toggled, str) else toggled
        outcome[name] = (changed_bytes(before, after), line)
    check("各編碼（UTF-8、BOM、cp950、GBK、UTF-16 LE／BE）都只改一個位元組、改到對的那一行",
          all(n == 1 and line == "- [x] 第一項 十卅".replace("十卅", "十卅" if "gbk" not in k else "十")
              for k, (n, line) in outcome.items()),
          str(outcome))

    path, before, after, toggled, meta2, meta1 = toggle_file("upper.md", source.encode("utf-8"), 1)
    check("大寫 X 取消勾選；字數跟著少一個",
          not isinstance(toggled, str) and lines_of(toggled.text)[toggled.line] == "- [ ] 第二項"
          and meta2.char_count == meta1.char_count - 1,
          f"{toggled if isinstance(toggled, str) else lines_of(toggled.text)[toggled.line]}")

    path = os.path.join(folder, "twice.md")
    with open(path, "wb") as handle:
        handle.write(source.encode("utf-8"))
    original = open(path, "rb").read()
    for _ in range(2):
        text, meta = document.read_text_file(path)
        line, digest, checked = first_link(text)
        task_toggle.write_toggle(path, text, meta, line, digest, checked)
    check("同一個框點兩次回到原本的位元組", open(path, "rb").read() == original)

    latin = os.path.join(folder, "latin.md")
    with open(latin, "wb") as handle:
        handle.write(b"- [ ] a \xff\xff\xff b\n- [ ] c\n\xfe")
    rejected = []
    for code in ("zh_TW", "en"):
        language.set_current(code)
        text, meta = document.read_text_file(latin)
        line, digest, checked = first_link(text)
        try:
            task_toggle.write_toggle(latin, text, meta, line, digest, checked)
            rejected.append(False)
        except task_toggle.ToggleError as error:
            # 狀態列要講「可能不正確」（meta.encoding），不是只丟一個 codec 名稱
            rejected.append(error.key == "status.taskEncodingUnsafe"
                            and error.args_map.get("encoding") == meta.encoding)
    language.set_current(config.DEFAULT_LANGUAGE)
    check("編碼是保底猜的（latin-1）時不寫、狀態列說「可能不正確」，換了介面語言也一樣",
          rejected == [True, True] and open(latin, "rb").read().startswith(b"- [ ] a"),
          str(rejected))

    path = os.path.join(folder, "external.md")
    with open(path, "wb") as handle:
        handle.write(source.encode("utf-8"))
    text, meta = document.read_text_file(path)
    line, digest, checked = first_link(text)
    with open(path, "ab") as handle:
        handle.write(b"- [ ] new\n")
    edited = open(path, "rb").read()
    try:
        task_toggle.write_toggle(path, text, meta, line, digest, checked)
        key = None
    except task_toggle.ToggleError as error:
        key = (error.key, error.reload)
    check("檔案在外面被改過：不寫、要求重新載入",
          key == ("status.taskChanged", True) and open(path, "rb").read() == edited, str(key))

    text, meta = document.read_text_file(path)
    line, digest, checked = first_link(text)
    try:
        task_toggle.write_toggle(path, text, meta, line, "00000000", checked)
        key = None
    except task_toggle.ToggleError as error:
        key = error.key
    check("那一行的摘要對不上（行號錯位）就拒絕，不寫錯行",
          key == "status.taskMismatch" and open(path, "rb").read() == edited, str(key))
    try:
        task_toggle.write_toggle(path, text, meta, line, digest, not checked)
        key = None
    except task_toggle.ToggleError as error:
        key = error.key
    check("畫面上的勾選狀態和檔案不一樣（畫面沒跟上）就拒絕",
          key == "status.taskMismatch" and open(path, "rb").read() == edited, str(key))

    os.utime(path, (1_000_000_000, 1_000_000_000))
    try:
        toggled, _meta = task_toggle.write_toggle(path, text, meta, line, digest, checked)
        ok = lines_of(toggled.text)[toggled.line].startswith("- [x]")
    except task_toggle.ToggleError as error:
        ok = error.key
    check("只動了修改時間、內容沒變：照常寫（以內容為準，不看戳記）", ok is True, str(ok))

    readonly = os.path.join(folder, "readonly.md")
    with open(readonly, "wb") as handle:
        handle.write(source.encode("utf-8"))
    os.chmod(readonly, stat.S_IREAD)
    try:
        text, meta = document.read_text_file(readonly)
        line, digest, checked = first_link(text)
        try:
            task_toggle.write_toggle(readonly, text, meta, line, digest, checked)
            key = None
        except task_toggle.ToggleError as error:
            key = error.key
        check("唯讀檔：不寫，狀態列說是唯讀",
              key == "status.taskReadOnly"
              and open(readonly, "rb").read() == source.encode("utf-8"), str(key))
    finally:
        os.chmod(readonly, stat.S_IREAD | stat.S_IWRITE)

    # ---- 真視窗互動 ---------------------------------------------------------
    # 手寫的連結指向真實存在的「乙」那一行（摘要也對）：不先確認點的是勾選框
    # 本身的話，點它就會把乙切換掉
    page = os.path.join(folder, "page.md")
    forged = f"mdtask:3:{qt_html.task_digest('乙')}"
    with open(page, "wb") as handle:
        handle.write((f"# 待辦\n\n- [ ] 甲\n- [x] 乙\n\n[手寫的連結]({forged})\n\n"
                      + "".join(f"## 節 {i}\n\n- [ ] 項目 {i}\n\n" for i in range(300))
                      ).encode("utf-8"))

    def boxes(browser) -> list[tuple[int, str, str]]:
        found = []
        block = browser.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                fmt = fragment.charFormat()
                if fmt.isImageFormat() and "checkbox" in fmt.toImageFormat().name():
                    found.append((fragment.position(), fmt.toImageFormat().name(), fmt.anchorHref()))
                it += 1
            block = block.next()
        return found

    def point_of(browser, position: int) -> QPoint:
        doc = browser.document()
        block = doc.findBlock(position)
        line = block.layout().lineForTextPosition(position - block.position())
        left = line.cursorToX(position - block.position())
        right = line.cursorToX(position - block.position() + 1)
        left = left[0] if isinstance(left, tuple) else left
        right = right[0] if isinstance(right, tuple) else right
        rect = doc.documentLayout().blockBoundingRect(block)
        return QPoint(int(rect.left() + (left + right) / 2 - browser.horizontalScrollBar().value()),
                      int(rect.top() + line.y() + line.height() / 2
                          - browser.verticalScrollBar().value()))

    opened: list[str] = []
    renders: list[int] = []
    v = MarkdownViewer()
    v._open_external = lambda url: opened.append(url.toString())
    real_render = v._render
    v._render = lambda *a, **k: (renders.append(1), real_render(*a, **k))[1]
    try:
        v.resize(900, 600)
        v.show()
        pump(300)
        v.open_path(page, push_history=False)
        check("前提：長文件走分段渲染（有待補的片段）",
              len(v._tab.pending_chunks) > 0, str(len(v._tab.pending_chunks)))
        pump(200)
        v.flush_pending_chunks()
        pump(200)
        b = v.browser
        first = boxes(b)[0]
        renders.clear()
        QTest.mouseMove(b.viewport(), point_of(b, first[0]))
        pump(60)
        check("滑鼠移到勾選框上，狀態列說「按一下勾選或取消勾選（會寫回檔案）」",
              language.t("status.taskHint") in v.status_label.text(), v.status_label.text())
        QTest.mouseClick(b.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, point_of(b, first[0]))
        pump(100)
        data = open(page, "rb").read().decode("utf-8")
        check("滑鼠點勾選框：寫回檔案、換成打勾的圖、不重新渲染、不留選取",
              data.splitlines()[2] == "- [x] 甲" and boxes(b)[0][1] == "mdres:checkbox-on"
              and not renders and not b.textCursor().hasSelection(),
              f"{data.splitlines()[2]!r} {boxes(b)[0][1]} 重新渲染 {len(renders)} 次")
        check("寫回後狀態列說更新了哪個檔案的第幾行",
              language.t("status.taskUpdated", name="page.md", line=3) == v.status_label.text(),
              v.status_label.text())
        cached = v._tab._html_cache.get(v._theme)
        check("HTML 快取跟著換成新內容（之後換字級、主題不用整份重轉）",
              cached is not None and cached[0] is v._tab.text
              and f'href="{first[2]}"><img class="taskbox" src="mdres:checkbox-on"' in cached[1],
              "快取沒有跟著更新")
        pump(config.WATCH_DEBOUNCE_MS + 400)
        check("自動重載不會把自己的寫入當成外部修改再重讀一次", not renders,
              f"重新渲染 {len(renders)} 次")

        b.setFocus()
        start = QTextCursor(b.document())
        start.setPosition(0)
        b.setTextCursor(start)
        QTest.keyClick(b, Qt.Key.Key_Tab)
        QTest.keyClick(b, Qt.Key.Key_Tab)
        pump(60)
        hint = v.status_label.text()
        QTest.keyClick(b, Qt.Key.Key_Return)
        pump(100)
        data = open(page, "rb").read().decode("utf-8")
        check("Tab 選到勾選框時狀態列有提示，按 Enter 也能切換",
              language.t("status.taskHint") in hint and data.splitlines()[3] == "- [ ] 乙",
              f"{hint!r} {data.splitlines()[3]!r}")

        plain_text = b.document().toPlainText()
        link_at = plain_text.index("手寫的連結") + 2
        before = open(page, "rb").read()
        QTest.mouseClick(b.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, point_of(b, link_at))
        pump(100)
        check("手寫的 [連結](mdtask:…) 點了不寫檔，也不交給系統開",
              open(page, "rb").read() == before and not opened, f"開啟 {opened}")

        last = boxes(b)[-1]
        b.verticalScrollBar().setValue(b.verticalScrollBar().maximum())
        pump(80)
        QTest.mouseClick(b.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, point_of(b, last[0]))
        pump(100)
        data = open(page, "rb").read().decode("utf-8").splitlines()
        check("分段渲染補上的勾選框（最後一個）也改到正確的那一行",
              "- [x] 項目 299" in data and "- [ ] 項目 298" in data, repr(data[-4:]))

        with open(page, "ab") as handle:
            handle.write("- [ ] 外面加的\n".encode("utf-8"))
        b.verticalScrollBar().setValue(0)
        pump(50)
        target = boxes(b)[0]
        QTest.mouseClick(b.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, point_of(b, target[0]))
        pump(300)
        data = open(page, "rb").read().decode("utf-8").splitlines()
        check("檔案在外面被改過再點：不寫、重新載入、狀態列請你再點一次",
              data[2] == "- [x] 甲" and data[-1] == "- [ ] 外面加的"
              and language.t("status.taskChanged") == v.status_label.text()
              and len(boxes(b)) == 303,
              f"{data[2]!r} {v.status_label.text()!r} 框 {len(boxes(b))}")

        v.new_tab()
        pump(200)
        QApplication.clipboard().setText("- [ ] 貼上一\n- [ ] 貼上二\n")
        v.paste_markdown()
        pump(200)
        b = v.browser
        target = boxes(b)[1]
        QTest.mouseClick(b.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, point_of(b, target[0]))
        pump(100)
        check("貼上的分頁只改記憶體：內容換成打勾、畫面換圖",
              v._tab.text.splitlines()[1] == "- [x] 貼上二" and boxes(b)[1][1] == "mdres:checkbox-on"
              and v._tab.path is None,
              repr(v._tab.text))
    finally:
        # 貼上的分頁關視窗時會跳「要不要存檔」的對話框，offscreen 沒人按得到
        v._ask_save_pasted = lambda _tab: True
        v.close()
        pump(150)


SECTIONS = [
    ("渲染與閱讀", section_rendering),
    ("渲染快取", section_render_cache),
    ("Mermaid 圖表", section_mermaid),
    ("任務清單", section_task_list),
    ("圖片寬度與重繪", section_image_width),
    ("按鈕", section_buttons),
    ("可點的勾選框", section_clickable_tasks),
    ("介面語言", section_language),
    ("分頁操作", section_tabs),
    ("分頁狀態還原", section_session),
    ("分頁拖曳（移動/拆分/合併）", section_tab_dnd),
    ("視窗與邊緣縮放", section_window),
    ("單一實例", section_single_instance),
    ("關閉穩定度", section_teardown),
    ("錄影擷取排除", section_capture_exclusion),
    ("分頁快速鍵", section_tab_shortcuts),
    ("新分頁動畫", section_tab_animation),
    ("分頁列捲動", section_tab_scroll),
    ("分頁列滑動與漸層", section_tab_scroll_hints),
    ("檔案監看", section_watch),
    ("可攜版", section_portable),
    ("安裝檔", section_installer),
]


def _run_sections_in_process(selected, args) -> int:
    """在本行程內跑指定區塊（--only 與子行程模式走這裡）。"""
    saved = snapshot_settings()
    # 所有區塊統一釘住介面語言：對 UI 文字的斷言需要一個確定的語言可比對，
    # 否則在英文 Windows 上會整批紅。設定在 finally 裡還原。
    pin_language()
    try:
        for name, func in selected:
            print(f"[{name}]")
            before = len(_FAIL)
            func(args)
            failed = len(_FAIL) - before
            passed = len(_PASS)
            print(f"    {'不通過' if failed else '通過'}"
                  f"（累計 {passed} 項通過，{len(_FAIL)} 項失敗）")
    finally:
        restore_settings(saved)

    total = len(_PASS) + len(_FAIL)
    print()
    print(f"===== {len(_PASS)} / {total} 通過 =====")
    if _SKIP:
        print(f"（另有 {len(_SKIP)} 項僅實機，offscreen 模式跳過；"
              f"加 --onscreen 在真螢幕上驗）")
    if _FAIL:
        print("失敗項目：")
        for label, detail in _FAIL:
            print(f"  - {label}" + (f"  ({detail})" if detail else ""))
    return 1 if _FAIL else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Markdown 閱讀器功能回歸測試")
    parser.add_argument("--only", default="", help="只跑名稱含這個字串的區塊")
    parser.add_argument("--list", action="store_true", help="列出所有區塊後結束")
    parser.add_argument("--runs", type=int, default=12,
                        help="穩定度測試的重複次數（預設 12）")
    parser.add_argument(
        "--onscreen", action="store_true",
        help="在真實螢幕上開視窗跑（預設走 offscreen 虛擬螢幕，不佔畫面；"
             "只有原生視窗系統的那幾條檢查需要這個模式）",
    )
    args = parser.parse_args()

    if not args.onscreen:
        _enter_offscreen()

    if args.list:
        for name, _ in SECTIONS:
            print(f"  {name}")
        return 0

    # 隔離的證明：整趟跑完，真正的登錄檔（使用者的設定）要和開跑前完全一樣。
    # 這一條在總結行之後印，紅了代表有測試繞過工廠直接寫了登錄檔。
    # 一定要在 _enter_offscreen 之後：快照會建 application 物件，先建就搶掉了
    # offscreen 那顆的位置（Qt 一個行程只能有一個）。
    _registry_before = _registry_snapshot()

    if args.only:
        selected = [(n, f) for n, f in SECTIONS if args.only in n]
        if not selected:
            print(f"沒有符合「{args.only}」的區塊")
            return 1
        code = _run_sections_in_process(selected, args)
        return _assert_registry_untouched(_registry_before) or code

    # 【完整跑：每個區塊各開一個子行程】
    # 同一個行程連跑多個區塊時，前面區塊大量建毀視窗（WA_DeleteOnClose、
    # 監看器、延遲刪除）累積的拆除工作，會和後面區塊的建構交錯，偶發
    # 0xC0000005——實測約每四、五次完整跑出現一次，單跑任一區塊永遠正常。
    # 這種行程級的拆除競態沒辦法在同行程內「修」，隔離才是正解，
    # 副作用是每個區塊各付一次 Qt 啟動成本（約多十幾秒）。
    import re as _re

    total_pass = total_all = total_skip = 0
    failed_sections: list[str] = []
    for name, _func in SECTIONS:
        proc = subprocess.run(
            [sys.executable, "-u", os.path.abspath(__file__),
             "--only", name, "--runs", str(args.runs)]
            + (["--onscreen"] if args.onscreen else []),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        body = proc.stdout.rstrip()
        skip_note = _re.search(r"另有 (\d+) 項僅實機", body)
        if skip_note:
            total_skip += int(skip_note.group(1))
        summary = _re.search(r"===== (\d+) / (\d+) 通過", body)
        if proc.returncode == 0 and summary:
            total_pass += int(summary.group(1))
            total_all += int(summary.group(2))
            print(f"[{name}] 通過（{summary.group(1)} 項）")
        else:
            failed_sections.append(name)
            print(f"[{name}] 失敗（子行程結束碼 {proc.returncode}）")
            for line in body.splitlines():
                print(f"    {line}")
            # faulthandler 的原生崩潰疊在 stderr，不轉印就等於白裝
            stderr_tail = proc.stderr.strip().splitlines()[-25:]
            for line in stderr_tail:
                print(f"    [stderr] {line}")
            if summary:
                total_pass += int(summary.group(1))
                total_all += int(summary.group(2))

    print()
    print(f"===== {total_pass} / {total_all} 通過，"
          f"{len(failed_sections)} 個區塊失敗 =====")
    if total_skip:
        print(f"（另有 {total_skip} 項僅實機，offscreen 模式跳過；"
              f"加 --onscreen 在真螢幕上驗）")
    code = 1 if failed_sections else 0
    return _assert_registry_untouched(_registry_before) or code


if __name__ == "__main__":
    raise SystemExit(main())
