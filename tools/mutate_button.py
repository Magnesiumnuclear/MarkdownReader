"""「按鈕」「圖片寬度與重繪」兩個測試區塊的突變驗證。

用途：改了 smoke_test.py 的 section_buttons／section_image_width，或改了它們測的程式
（qt_html 的按鈕轉換、browser 的按鈕繪製與滑鼠鍵盤狀態、icons.button_image、圖片與
破圖佔位的寬度上限、viewer 的重新渲染時機、find_bar 推進文件的高亮圖）之後跑一次，
確認每一條檢查仍然「抓得到它該抓的錯」。

    py -3.13 tools/mutate_button.py                        # 全部突變
    py -3.13 tools/mutate_button.py cap-no-slack no-dpr-tag # 只跑指定的
    py -3.13 tools/mutate_button.py --list                 # 列出突變與預期會紅的檢查
    py -3.13 tools/mutate_button.py --jobs 3               # 降低並行數（預設 6）

基準（不改）全過、而且每個突變都讓「預期會紅的那一條」紅，才回傳 0。
引擎是 tools/mutation_engine.py（和 tools/mutate_task_list.py 共用）。

【刻意不列的突變】（改了看不出差別的等價突變）
- 按鈕圖的四周透明邊（BUTTON_FOCUS_MARGIN）改成 0 而焦點框照畫：框會畫在按鈕身上，
  「外圍有焦點框」那條取樣點落在框裡照樣不透明——邊距本身由「高度＝…＋焦點邊」與
  「寬度＝…＋焦點邊」兩條鎖住，不另列。
- 按鈕的狀態優先序把 hover 和 focus 對調：測試裡兩者不會同時落在同一顆上。
- mousePressEvent 不重設「鍵盤操作」旗標：滑鼠點連結後選取本來就會被清掉
  （_drop_link_selection），焦點框照樣不會出現。旗標只剩「Tab 過之後再用滑鼠
  拖曳、剛好只選中一顆按鈕」這種邊角情況有作用，程式保留、不另列突變。
「指在它的右半邊」那條是行為鎖定，沒有對應的突變：行內圖片整個框裡 hitTest 都回傳
圖片本身的位置（實測），沒有「右半邊要退一格」的程式可以弄壞。
"""

from __future__ import annotations

import os
import sys

# 用 py -I 執行時 sys.path 不含腳本所在資料夾，引擎要自己找得到
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mutation_engine  # noqa: E402

SECTION = "按鈕"
IMAGES = "圖片寬度與重繪"

QH = "app/qt_html.py"
BR = "app/browser.py"
IC = "app/icons.py"
VW = "app/viewer.py"
FB = "app/find_bar.py"

# (名稱, 檔案, 原字串, 新字串, 預期會紅的檢查名稱片段[, 區塊])
MUTATIONS = [
    # --- 轉換：哪些連結算按鈕 ---
    ("class-substring", QH, 'if "button" not in classes or not link.get("href"):',
     'if "button" not in (link.get("class") or "") or not link.get("href"):', "沒有連結目標都不轉"),
    ("no-href-check", QH, 'if "button" not in classes or not link.get("href"):',
     'if "button" not in classes:', "沒有連結目標都不轉"),
    ("image-link-converted", QH, 'if any(child.tag == "img" for child in link.iter()):',
     "if False:", "沒有連結目標都不轉"),
    ("secondary-ignored", QH, 'variant = "secondary" if "secondary" in classes else "primary"',
     'variant = "primary"', ".secondary 是外框樣式"),
    ("depth-ignored", QH, "if node.tag in _BUTTON_INDENT_TAGS:", "if False:", "記下縮排層數與表格欄數"),
    ("columns-ignored", QH, 'columns = max(columns, sum(1 for c in row if c.tag in ("td", "th")))',
     "columns = max(columns, 0)", "記下縮排層數與表格欄數"),
    ("serial-fixed", QH, "            serial += 1\n", "            serial = 1\n", "序號從 1 起"),
    ("no-auto-title", QH, 'if not link.get("title") and len(label) > config.BUTTON_TITLE_CHARS:',
     "if False:", "自動補全文當提示"),
    ("title-overwrite", QH, 'if not link.get("title") and len(label) > config.BUTTON_TITLE_CHARS:',
     "if len(label) > config.BUTTON_TITLE_CHARS:", "作者寫的不蓋掉"),
    ("no-btnblock", QH, "            self._tag_button_paragraphs(root, set(converted))\n",
     "            pass\n", "只放按鈕的段落標 btnblock"),
    # --- 轉換：標籤文字 ---
    ("stash-not-restored", QH,
     '        text = _STASH_PLACEHOLDER_RE.sub(stashed, "".join(element.itertext()))\n',
     '        text = "".join(element.itertext())\n', "佔位符還原"),
    ("br-no-space", QH, 'if raw.lstrip().lower().startswith("<br"):', "if False:", "佔位符還原"),
    ("tags-kept", QH, 'return html.unescape(_TAG_RE.sub("", raw))', "return html.unescape(raw)",
     "佔位符還原"),
    ("whitespace-kept", QH, '        return " ".join(text.split())\n', "        return text.strip()\n",
     "連續空白壓成一個"),
    ("label-not-unescaped", BR, "labels[src] = html.unescape(alt)", "labels[src] = alt",
     "閱讀區拿到的按鈕標籤是還原後的文字"),
    # --- 繪製 ---
    ("height-ratio", IC, "height = round(metrics.height() * config.BUTTON_HEIGHT_RATIO)",
     "height = round(metrics.height())", "高度＝標籤行高"),
    ("no-padding", IC, "pad = round(font.pixelSize() * config.BUTTON_PADDING_EM)", "pad = 0",
     "寬度＝標籤寬"),
    ("hover-lighter", IC, "background = background.darker(115)", "background = background.lighter(115)",
     "依序變暗"),
    ("secondary-hover-black", IC, "painter.setBrush(QColor(*styles.rgba(fill)) if fill",
     "painter.setBrush(QColor(fill) if fill", "外框按鈕"),
    ("no-focus-ring", IC, '    if state == "focus":\n', "    if False:\n", "外圍有焦點框"),
    ("no-dpr-tag", IC, "    image.setDevicePixelRatio(dpr)\n    return image, elided\n",
     "    return image, elided\n", "DPR 2 時實體像素加倍"),
    ("no-elide", IC, "text = metrics.elidedText(label, Qt.TextElideMode.ElideRight, room)",
     "text = label", "長標籤在段落"),
    ("font-fixed-size", BR, "pixels = round(default.pointSizeF() * self.logicalDpiY() / 72)",
     "pixels = 15", "字級調大後按鈕跟著變大"),
    ("font-ignores-language", BR, 'family = styles.font_ui(self._language).split(",")[0]',
     'family = styles.font_ui("zh_TW").split(",")[0]', "隨介面語言換"),
    ("no-broken-fallback", BR,
     "            try:\n                return self._button_image(url)\n            except Exception:\n",
     "            if True:\n                return self._button_image(url)\n            if False:\n",
     "怪 mdbutton 網址退回破圖佔位"),
    # --- 寬度上限與重新渲染 ---
    ("cap-no-depth", BR, "room = self.content_limit() - depth * config.BUTTON_INDENT_PX",
     "room = self.content_limit()", "長標籤在段落"),
    ("cap-no-columns", BR, "room = room / columns - config.BUTTON_CELL_PADDING_PX", "room = room",
     "長標籤在段落"),
    ("cap-no-slack", BR, "return max(0.0, room - config.BUTTON_RESIZE_SLACK)", "return max(0.0, room)",
     "縮窄不到 24px"),
    ("outgrown-ignores-elided", BR, "if elided or width > self.button_cap(depth, columns):",
     "if width > self.button_cap(depth, columns):", "視窗變寬後照新寬度重新渲染"),
    ("outgrown-always", BR, "if elided or width > self.button_cap(depth, columns):", "if True:",
     "拉視窗不重新渲染"),
    ("buttons-count-scalable", VW, "src=\"(?!mdres:|mdbutton:)'", "src=\"(?!mdres:)'",
     "不算可縮放圖片"),
    ("resize-ignores-buttons", VW,
     "        if self._tab.has_scalable_images or self.browser.has_buttons:\n",
     "        if self._tab.has_scalable_images:\n", "視窗變寬後照新寬度重新渲染"),
    # --- 滑鼠、鍵盤狀態 ---
    ("no-name-swap", BR,
     "        # 只換名稱，連結（anchorHref）、對齊這些都沿用原本的格式\n        cursor.setCharFormat(image)\n",
     "        pass\n", "滑鼠移上去只換那一顆"),
    ("no-press-state", BR, "                self._pressed_pos = target\n                self._refresh_button(target)\n",
     "                pass\n", "按下換成 pressed"),
    ("press-not-released", BR, "            self._pressed_pos = None\n            self._refresh_button(pressed)\n",
     "            pass\n", "放開後回到 hover"),
    ("pressed-not-first", BR, "        if position == self._pressed_pos:\n", "        if False:\n",
     "按下換成 pressed"),
    ("leave-ignored", BR, "            self._hover_to(None)\n        return super().eventFilter",
     "            pass\n        return super().eventFilter", "滑鼠離開閱讀區"),
    ("no-scroll-sync", BR, "        self.verticalScrollBar().valueChanged.connect(self._sync_hover_to_cursor)\n",
     "", "滾輪捲走後"),
    ("tab-no-sync", BR, "        moved = super().focusNextPrevChild(forward)\n        self._sync_focus()\n",
     "        moved = super().focusNextPrevChild(forward)\n", "Tab 選到按鈕"),
    # --- 滑鼠點連結後的虛線焦點框（使用者回報） ---
    ("keep-click-selection", BR, "        if clicked_link:\n            self._drop_link_selection()\n",
     "", "滑鼠點按鈕之後不留選取"),
    ("drop-scrolls-back", BR, "        self.verticalScrollBar().setValue(vertical)\n", "",
     "不會被捲回按鈕那裡"),
    ("drop-on-drag-too", BR,
     "            and (point - press_point).manhattanLength() < QApplication.startDragDistance()\n",
     "", "在連結文字上拖曳選字"),
    ("stale-hover-after-render", BR,
     "        self._hover_pos = self._pressed_pos = self._focus_pos = None\n", "",
     "換主題後再把滑鼠移到同一顆按鈕上"),
    # --- 圖片寬度與搜尋高亮（既有 bug 的回歸） ---
    ("image-limit-viewport", BR, "            limit = self.content_limit()\n",
     "            limit = self.viewport().width() - 2 * styles.DOCUMENT_MARGIN - 8\n",
     "限寬 900、視窗 1470", IMAGES),
    ("no-scrollbar-reserve", BR,
     "return max(0, self.column_width() - self.verticalScrollBar().sizeHint().width())",
     "return max(0, self.column_width())", "不限寬、視窗 800", IMAGES),
    ("broken-limit-viewport", BR, "limit = max(200, self.content_limit())",
     "limit = max(200, self.viewport().width() - 2 * styles.DOCUMENT_MARGIN - 8)",
     "破圖佔位", IMAGES),
    ("content-width-no-render", VW,
     "        if self._tab.has_scalable_images or self.browser.buttons_outgrown():\n"
     "            self._render()\n",
     "        if False:\n            self._render()\n", "內文寬度從不限切到 720", IMAGES),
    ("restore-pins-plain", FB, "        if want is None:\n", "        if False:\n",
     "搜尋過再關掉搜尋列", IMAGES),
    ("no-release-before-render", VW, "        self.find_bar.release_pushed_images()\n", "",
     "搜尋列開著時換主題", IMAGES),
    ("attach-no-restore", FB, "            self._restore_diagrams()\n        self._browser = browser\n",
     "        self._browser = browser\n", "換到別的分頁時", IMAGES),
]


if __name__ == "__main__":
    raise SystemExit(mutation_engine.main(
        MUTATIONS, SECTION, "「按鈕」「圖片寬度與重繪」測試區塊的突變驗證"))
