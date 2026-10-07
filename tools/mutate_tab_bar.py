"""分頁列三個測試區塊（「新分頁動畫」「分頁列捲動」「分頁列滑動與漸層」）的突變驗證。

用途：改了 smoke_test.py 的 section_tab_animation／section_tab_scroll／
section_tab_scroll_hints，或改了它們測的程式（tab_bar 的滑入動畫、滾輪與平滑捲動、
兩端漸層，viewer 的入口與設定）之後跑一次，確認每一條檢查仍然「抓得到它該抓的錯」。

    py -3.13 tools/mutate_tab_bar.py                        # 全部突變
    py -3.13 tools/mutate_tab_bar.py no-round end-shifted   # 只跑指定的
    py -3.13 tools/mutate_tab_bar.py --list                 # 列出突變與預期會紅的檢查
    py -3.13 tools/mutate_tab_bar.py --jobs 3               # 降低並行數（預設 6）

基準（不改）全過、而且每個突變都讓「預期會紅的那一條」紅，才回傳 0。

【怎麼做的】每個突變把專案複製一份到暫存目錄，只改那份副本，再在副本裡跑
`smoke_test.py --only <該突變針對的區塊>`，收集 [FAIL] 行；基準是每個用到的區塊
各跑一次不改的版本。工作目錄裡的原始碼從頭到尾
不碰——直接改真檔再還原，一旦中途被打斷就會留下壞掉的程式碼。副本跑完即刪。
smoke_test 的測試隔離（專屬 settings.ini、專屬管道）每個副本各自一份，可以並行。

【原字串對不上】突變是「原字串 → 新字串」的精確替換。被測的程式改寫之後原字串
可能不存在了，這時那一列印 PATCHERR、結束碼 1——不是測試壞了，是這份清單要跟著
更新（不能讓它默默跳過，那等於少驗一條）。

【刻意不列的突變】把分頁條在 _settle_strip 裡多撐寬 50px：捲動區自己會把它縮回
視窗寬，使用者看不出差別（等價突變），所以「前提：分頁還放得下」那條本來就只是
前提、不是能被推翻的檢查。漸層濃度 0 時照樣 setVisible(True)：濃度 0 畫出來是全透明，
又是滑鼠穿透，使用者看不出差別，也是等價突變。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECTION = "新分頁動畫"           # 突變沒另外指定區塊時用這個
SCROLL = "分頁列捲動"
HINTS = "分頁列滑動與漸層"
# 副本只需要跑得起來這個區塊的東西：程式、圖示、語言檔、素材（sample／README／
# docs/02-Mermaid.md）與測試本身
COPY_DIRS = ["app", "assets", "languages", "docs"]
COPY_FILES = ["sample.md", "README.md", os.path.join("tools", "smoke_test.py")]

TB = "app/tab_bar.py"
VW = "app/viewer.py"
STEP_CALL = "                slide_offset(progress * duration, distance, duration, overshoot)\n"

# (名稱, 檔案, 原字串, 新字串, 預期會紅的檢查名稱片段)
MUTATIONS = [
    # --- 運動曲線 ---
    ("underdamped-forever", TB, "    if elapsed < t_peak:\n", "    if True:\n", "只越過終點一次"),
    ("launch-with-speed", TB, "    if distance <= 0 or elapsed >= duration:\n        return 0.0\n",
     "    elapsed = elapsed + duration * 0.05\n    if distance <= 0 or elapsed >= duration:\n        return 0.0\n",
     "從靜止起步"),
    ("overshoot-doubled", TB, "log_ratio = math.log(overshoot / distance)",
     "log_ratio = math.log(2 * overshoot / distance)", "剛好是 12px"),
    ("flat-path-overshoots", TB,
     "        u = _SETTLE_NO_OVERSHOOT * elapsed / duration\n        return distance * (1 + u) * math.exp(-u)\n",
     "        return distance * math.cos(math.pi * elapsed / duration)\n", "不過衝的情況"),
    ("curve-time-compressed", TB, STEP_CALL,
     STEP_CALL.replace("progress * duration,", "progress * duration * 2,"), "動畫的時間軸對準"),
    # --- 壓扁層的繪製 ---
    ("paint-share-full", TB, "        share = self._squeeze / len(self._slices)\n",
     "        share = self._squeeze\n", "壓扁層的像素"),
    ("paint-x-advance", TB, "            x += width\n", "            x += rect.width()\n", "壓扁層的像素"),
    ("paint-fill-transparent", TB, "self._pixmap.fill(QColor(colour))",
     "self._pixmap.fill(QColor(0, 0, 0, 0))", "壓扁層的像素"),
    ("paint-source-left", TB, "(rect.x() - self._left) * self._dpr", "rect.x() * self._dpr", "壓扁層的像素"),
    ("overlay-always-visible", TB, "        self.setVisible(self._squeeze > 0)\n",
     "        self.setVisible(True)\n", "沒衝過頭的幀"),
    # --- 滑入的幾何 ---
    # 拿掉取整：move() 收到小數會在 slot 裡丟 TypeError（PyQt6 預設直接中止行程）
    ("no-round", TB, "            offset = round(\n", "            offset = (\n", "slot 裡的例外"),
    # 修正前的原樣：截圖取整、壓扁量用小數，125%／150% 縮放下兩者差半像素露線
    ("squeeze-unrounded", TB,
     "            offset = round(\n" + STEP_CALL + "            )\n            snapshot.move(end.x() + offset, end.y())\n",
     "            offset = slide_offset(progress * duration, distance, duration, overshoot)\n"
     "            snapshot.move(round(end.x() + offset), end.y())\n", "同一個整數"),
    ("squeeze-half", TB, "                squeeze.set_squeeze(-offset)\n",
     "                squeeze.set_squeeze(-offset / 2)\n", "壓掉的量最多"),
    ("start-not-at-edge", TB, "        snapshot.move(start_x, end.y())\n",
     "        snapshot.move(start_x - 20, end.y())\n", "截圖起點就是捲動區右緣"),
    ("end-shifted", TB, "        end = button.pos()\n", "        end = button.pos() - QPoint(30, 0)\n",
     "緊接在上一個分頁右邊"),
    ("overshoot-always", TB, "        squeeze = None\n        overshoot = 0.0\n",
     "        squeeze = None\n        overshoot = float(config.TAB_SLIDE_OVERSHOOT)\n", "左邊沒有分頁時"),
    # --- 時間 ---
    ("too-short", TB, "        animation.setDuration(config.TAB_SLIDE_IN_MS)\n",
     "        animation.setDuration(30)\n", "照真實時間跑"),
    ("duration-1.8x", TB, "        animation.setDuration(config.TAB_SLIDE_IN_MS)\n",
     "        animation.setDuration(int(config.TAB_SLIDE_IN_MS * 1.8))\n", "照真實時間跑"),
    # --- 生命週期 ---
    ("rebuild-no-finish", TB,
     "            self._finish_slide_in()\n            for button in self._buttons:\n",
     "            for button in self._buttons:\n", "滑到一半關掉分頁"),
    ("button-not-restored", TB, "        button.setSizePolicy(policy)\n        button.show()\n",
     "        button.setSizePolicy(policy)\n", "結束後：真分頁都看得到"),
    ("retain-left-on", TB, "        policy.setRetainSizeWhenHidden(False)\n",
     "        policy.setRetainSizeWhenHidden(True)\n", "不再保留隱藏位置"),
    ("overlay-not-cleared", TB, "        for overlay in (snapshot, squeeze):\n",
     "        for overlay in (snapshot,):\n", "截圖與壓扁層清掉"),
    ("anim-no-parent", TB, "        animation = QVariantAnimation(self)\n",
     "        animation = QVariantAnimation()\n", "關掉整個視窗"),
    # --- 捲動（分頁滿出來）---
    ("no-settle-strip", TB, "                self._buttons.append(button)\n            self._settle_strip()\n",
     "                self._buttons.append(button)\n", "整列先捲到最右"),
    ("squeeze-all-left", TB, "        visible_left = self._strip.mapFrom(viewport, QPoint(0, 0)).x()\n",
     "        visible_left = -10**6\n", "只擠看得到的分頁"),
    ("overflow-overshoot-6", TB, "            overshoot = float(config.TAB_SLIDE_OVERSHOOT)\n",
     "            overshoot = float(config.TAB_SLIDE_OVERSHOOT)\n"
     "            if self._scroll.horizontalScrollBar().maximum():\n                overshoot = 6.0\n",
     "滿出來時一樣衝過頭"),
    ("step-scrolls", TB, "            snapshot.move(end.x() + offset, end.y())\n",
     "            snapshot.move(end.x() + offset, end.y())\n"
     "            self._scroll.horizontalScrollBar().setValue("
     "self._scroll.horizontalScrollBar().value() - (1 if offset < 0 else 0))\n",
     "滿出來時滑動途中整列也不動"),
    ("sliver-counted", TB,
     "                if rect.width() <= config.TAB_SLIDE_OVERSHOOT:\n                    continue\n", "",
     "最左邊只露出 1px"),
    ("sliver-threshold-3x", TB, "                if rect.width() <= config.TAB_SLIDE_OVERSHOOT:\n",
     "                if rect.width() <= 3 * config.TAB_SLIDE_OVERSHOOT:\n", "露出 13px、40px"),
    ("no-setleft", TB, "                rect.setLeft(visible_left)\n", "", "露出 13px、40px"),
    ("showevent-no-rescroll", TB,
     "        index = self._active_index\n        if 0 <= index < len(self._buttons):\n"
     "            self._scroll.ensureWidgetVisible(self._buttons[index], 40, 0)\n", "",
     "視窗顯示前"),
    ("showevent-last", TB, "            self._scroll.ensureWidgetVisible(self._buttons[index], 40, 0)\n",
     "            self._scroll.ensureWidgetVisible(self._buttons[-1], 40, 0)\n", "作用中的分頁在中間"),
    # --- 入口與設定 ---
    ("new-tab-no-slide", VW, "        self._sync_tab_bar()\n        self.tab_bar.slide_in_last_tab()\n",
     "        self._sync_tab_bar()\n", "按「＋」開始滑入"),
    ("open-file-slides", VW,
     "            [(tab.display_name, tab.path) for tab in self._tabs], self._active\n        )\n",
     "            [(tab.display_name, tab.path) for tab in self._tabs], self._active\n        )\n"
     "        self.tab_bar.slide_in_last_tab()\n", "開檔產生的新分頁"),
    # 延到下一個事件回合才滑：只在開檔當下檢查一次的話抓不到
    ("open-file-slides-later", VW,
     "            [(tab.display_name, tab.path) for tab in self._tabs], self._active\n        )\n",
     "            [(tab.display_name, tab.path) for tab in self._tabs], self._active\n        )\n"
     "        QTimer.singleShot(0, self.tab_bar.slide_in_last_tab)\n", "開檔產生的新分頁"),
    ("ctrl-t-unbound", VW, '            ("Ctrl+T", self.new_tab),\n',
     '            ("Ctrl+Shift+F12", self.new_tab),\n', "真的按 Ctrl+T"),
    ("toggle-ignored", TB, "        if (not self.animations_enabled or config.TAB_SLIDE_IN_MS <= 0\n",
     "        if (False or config.TAB_SLIDE_IN_MS <= 0\n", "關掉「介面動畫」"),
    # 關掉動畫時「＋」乾脆不加分頁：只看「沒有動畫」的話會被當成通過
    ("new-tab-noop-when-off", VW,
     '    def new_tab(self) -> None:\n        """開一個空白分頁並顯示歡迎頁。"""\n',
     '    def new_tab(self) -> None:\n        """開一個空白分頁並顯示歡迎頁。"""\n'
     "        if not self.tab_bar.animations_enabled:\n            return\n", "照樣多一個分頁"),
    ("setting-not-saved", VW,
     "        self._settings.setValue(config.KEY_ANIMATIONS, self._animations)\n        self.tab_bar",
     "        self.tab_bar", "新開的視窗也讀到"),
    ("reset-skips-animations", VW,
     "        self._animations = config.DEFAULT_ANIMATIONS\n        self.tab_bar.animations_enabled = self._animations\n",
     "", "恢復預設值把介面動畫打開"),
    ("en-hint-missing", "languages/en.json", '  "settings.animations.hint":', '  "settings.animations.hintX":',
     "兩種語言"),
    # --- 分頁列捲動（第六欄指定區塊）---
    ("scrollbar-shown", TB,
     "        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)\n",
     "        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)\n",
     "沒有捲軸", SCROLL),
    ("no-wheel-filter", TB, "        self._viewport.installEventFilter(self)\n", "",
     "滾輪往下一格", SCROLL),
    ("wheel-reversed", TB, "            self._scroll_to(base - round(step))\n",
     "            self._scroll_to(base + round(step))\n", "滾輪往下一格", SCROLL),
    ("wheel-step-small", TB, "            step = notch / 120 * config.TAB_MIN_WIDTH\n",
     "            step = notch / 120 * 20\n", "滾輪往下一格", SCROLL),
    ("wheel-ignores-pixels", TB, "        if not pixels.isNull():\n", "        if False:\n",
     "觸控板", SCROLL),
    ("wheel-vertical-only", TB,
     "            notch = angle.y() if abs(angle.y()) >= abs(angle.x()) else angle.x()\n",
     "            notch = angle.y()\n", "左右撥", SCROLL),
    # 不吃掉事件：捲動區照它預設的方式再捲一次，左右撥的滾輪會捲兩次
    ("wheel-passed-on", TB, "            self._wheel_scroll(event)\n            return True\n",
     "            self._wheel_scroll(event)\n            return False\n", "左右撥", SCROLL),
    # --- 平滑捲動（第六欄指定區塊）---
    ("scroll-instant", TB,
     "        if (not animate or not self.animations_enabled or config.TAB_SCROLL_MS <= 0\n",
     "        if (True or not self.animations_enabled or config.TAB_SCROLL_MS <= 0\n",
     "不是瞬間到位", HINTS),
    ("scroll-duration-2x", TB, "        self._scroll_anim.setDuration(config.TAB_SCROLL_MS)\n",
     "        self._scroll_anim.setDuration(config.TAB_SCROLL_MS * 2)\n", "不是瞬間到位", HINTS),
    ("scroll-linear", TB, "        self._scroll_anim.setEasingCurve(QEasingCurve.Type.OutCubic)\n", "",
     "先快後慢", HINTS),
    ("wheel-base-current", TB,
     "            base = bar.value() if self._scroll_target is None else self._scroll_target\n",
     "            base = bar.value()\n", "連續滾三格", HINTS),
    # 停著時發來的 valueChanged 照收：重設區間時被舊時間點內插的值拉偏
    ("step-unguarded", TB,
     "        if self._scroll_anim.state() == QAbstractAnimation.State.Stopped:\n            return\n"
     "        self._scroll.horizontalScrollBar().setValue(round(value))\n",
     "        self._scroll.horizontalScrollBar().setValue(round(value))\n", "連續滾三格", HINTS),
    ("target-unclamped", TB,
     "        target = max(bar.minimum(), min(bar.maximum(), int(target)))\n",
     "        target = int(target)\n", "不累積", HINTS),
    ("done-keeps-target", TB,
     "    def _scroll_done(self) -> None:\n        self._scroll_target = None\n",
     "    def _scroll_done(self) -> None:\n        pass\n", "照真實時間跑完", HINTS),
    ("pixels-animated", TB, "            self._scroll_to(bar.value() - round(step), animate=False)\n",
     "            self._scroll_to(bar.value() - round(step))\n", "觸控板（帶像素量）", HINTS),
    ("stop-keeps-running", TB,
     "        self._scroll_anim.stop()\n        self._scroll_target = None\n",
     "        self._scroll_target = None\n", "觸控板（帶像素量）", HINTS),
    ("rebuild-no-stop", TB,
     "            self._stop_scroll()\n            # 滑入途中整列重建", "            # 滑入途中整列重建",
     "按「＋」", HINTS),
    ("scroll-toggle-ignored", TB,
     "        if (not animate or not self.animations_enabled or config.TAB_SCROLL_MS <= 0\n",
     "        if (not animate or False or config.TAB_SCROLL_MS <= 0\n",
     "關掉「介面動畫」：滾輪", HINTS),
    ("switch-instant", TB, "                self._reveal(self._buttons[active])\n",
     "                self._scroll.ensureWidgetVisible(self._buttons[active], 40, 0)\n",
     "切到畫面右邊外", HINTS),
    ("reveal-no-margin", TB, "        left -= 40\n        right += 40\n", "",
     "切到畫面右邊外", HINTS),
    ("reveal-always", TB,
     "        if base <= left and right <= base + width - 1:\n            return\n", "",
     "本來就整顆看得到", HINTS),
    # --- 兩端漸層 ---
    ("fade-never", TB, "        self.setVisible(self._strength > 0)\n",
     "        self.setVisible(False)\n", "漸層：捲到最左", HINTS),
    ("fade-no-ramp", TB,
     "        self._fade_left.set_strength((bar.value() - bar.minimum()) / fade)\n",
     "        self._fade_left.set_strength(float(bar.value() > bar.minimum()))\n",
     "跟著淡掉", HINTS),
    ("fade-sides-swapped", TB,
     "        self._fade_left.set_strength((bar.value() - bar.minimum()) / fade)\n"
     "        self._fade_right.set_strength((bar.maximum() - bar.value()) / fade)\n",
     "        self._fade_right.set_strength((bar.value() - bar.minimum()) / fade)\n"
     "        self._fade_left.set_strength((bar.maximum() - bar.value()) / fade)\n",
     "漸層：捲到最左", HINTS),
    ("fade-not-on-range", TB, "        hbar.rangeChanged.connect(self._update_fades)\n", "",
     "變窄、再變寬", HINTS),
    ("fade-right-misplaced", TB,
     "self._fade_right.setGeometry(self._viewport.width() - fade, 0, fade, height)",
     "self._fade_right.setGeometry(self._viewport.width() - 2 * fade, 0, fade, height)",
     "貼著可視區兩端", HINTS),
    ("fade-theme-ignored", TB,
     "        self._fade_left.set_colour(surface)\n        self._fade_right.set_colour(surface)\n", "",
     "漸層像素", HINTS),
    ("fade-gradient-reversed", TB,
     '        gradient.setColorAt(0.0, solid if self._side == "left" else clear)\n',
     '        gradient.setColorAt(0.0, clear if self._side == "left" else solid)\n',
     "漸層像素", HINTS),
    ("fade-blocks-mouse", TB,
     "        super().__init__(viewport)\n"
     "        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)\n",
     "        super().__init__(viewport)\n", "漸層不擋滑鼠", HINTS),
]


def _prepare(work: str, name: str) -> str:
    dest = os.path.join(work, name)
    os.makedirs(os.path.join(dest, "tools"))
    for item in COPY_DIRS:
        shutil.copytree(os.path.join(ROOT, item), os.path.join(dest, item),
                        ignore=shutil.ignore_patterns("__pycache__"))
    for item in COPY_FILES:
        shutil.copy2(os.path.join(ROOT, item), os.path.join(dest, item))
    return dest


def _apply(dest: str, rel: str, old: str, new: str) -> None:
    """精確替換一次；行尾照原檔（CRLF 的檔案替換完寫回 CRLF）。"""
    path = os.path.join(dest, rel)
    with open(path, "rb") as handle:
        data = handle.read().decode("utf-8")
    crlf = "\r\n" in data
    text = data.replace("\r\n", "\n")
    if text.count(old) != 1:
        raise RuntimeError(f"{rel} 裡原字串出現 {text.count(old)} 次（要剛好 1 次）")
    text = text.replace(old, new)
    if crlf:
        text = text.replace("\n", "\r\n")
    with open(path, "wb") as handle:
        handle.write(text.encode("utf-8"))


def _section(spec) -> str:
    """突變的第六欄是區塊名稱；沒寫就是 SECTION。"""
    return spec[5] if len(spec) > 5 else SECTION


def _run(dest: str, section: str):
    # 拿掉外層可能帶進來的隔離變數，讓每個副本的 smoke_test 自己開一組
    env = {k: v for k, v in os.environ.items() if not k.startswith("MDREADER_")}
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-u", os.path.join(dest, "tools", "smoke_test.py"), "--only", section],
        cwd=dest, capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=600,
    )
    fails = re.findall(r"\[FAIL\] (.+?)(?:  -- |$)", proc.stdout, re.M)
    summary = re.search(r"===== (\d+) / (\d+) 通過", proc.stdout)
    return proc.returncode, fails, summary.group(0) if summary else None, proc.stderr


def _job(work: str, spec):
    name, rel, old, new, expect = spec[:5]
    try:
        dest = _prepare(work, name)
        if rel is not None:
            _apply(dest, rel, old, new)
        code, fails, summary, err = _run(dest, _section(spec))
    except subprocess.TimeoutExpired:
        return name, expect, "TIMEOUT", [], None, "超過 600 秒（多半是測試卡在等不會發生的條件）"
    except Exception as exc:
        return name, expect, "PATCHERR", [], None, str(exc)
    finally:
        shutil.rmtree(os.path.join(work, name), ignore_errors=True)
    return name, expect, code, fails, summary, err


def main() -> int:
    parser = argparse.ArgumentParser(description="分頁列三個測試區塊的突變驗證")
    parser.add_argument("names", nargs="*", help="只跑這些突變（不給就全跑）")
    parser.add_argument("--list", action="store_true", help="列出所有突變與預期會紅的檢查")
    parser.add_argument("--jobs", type=int, default=6, help="同時跑幾個副本（預設 6）")
    args = parser.parse_args()

    if args.list:
        for spec in MUTATIONS:
            name, rel, _old, _new, expect = spec[:5]
            print(f"  {name:24s} {_section(spec):8s} {rel:20s} →「{expect}」")
        return 0
    known = {m[0] for m in MUTATIONS}
    unknown = [n for n in args.names if n not in known]
    if unknown:
        print(f"沒有這些突變：{unknown}（--list 看全部）")
        return 1
    chosen = [m for m in MUTATIONS if not args.names or m[0] in args.names]

    work = tempfile.mkdtemp(prefix="mdreader-mutate-")
    try:
        # 每個用到的區塊各一個基準：區塊本身不改就紅的話，突變結果不能信
        sections = sorted({_section(m) for m in chosen})
        # 名稱會變成資料夾名：Windows 路徑不能有冒號
        baselines = [(f"baseline-{sec}", None, None, None, None, sec) for sec in sections]
        specs = baselines + chosen
        with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            results = list(pool.map(lambda spec: _job(work, spec), specs))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    killed = 0
    baseline_ok = True
    for name, expect, code, fails, summary, err in results:
        if expect is None:
            this_ok = code == 0 and not fails
            baseline_ok = baseline_ok and this_ok
            status = "基準通過" if this_ok else "基準失敗"
        elif code in ("PATCHERR", "TIMEOUT"):
            status = code
        elif any(expect in f for f in fails):
            status = "抓到"
            killed += 1
        else:
            status = "崩潰" if summary is None else "沒抓到"
        exit_text = code if isinstance(code, str) else f"{code & 0xFFFFFFFF:#x}"
        print(f"{status:6s} {name:24s} {summary or '（沒有總結行）'}  結束碼 {exit_text}"
              + (f"  預期紅：「{expect}」" if expect else ""))
        if status != "抓到" and expect is not None:
            for line in fails:
                print(f"         - {line}")
            if summary is None:
                tail = err.strip().splitlines()[-1:] if err.strip() else []
                print(f"         {tail[0] if tail else '（stderr 是空的）'}")
        if expect is None and status == "基準失敗":
            for line in fails:
                print(f"         - {line}")

    print()
    print(f"===== 抓到 {killed} / {len(chosen)} 個突變；基準{'通過' if baseline_ok else '失敗'} =====")
    return 0 if baseline_ok and killed == len(chosen) else 1


if __name__ == "__main__":
    raise SystemExit(main())
