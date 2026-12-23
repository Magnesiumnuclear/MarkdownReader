"""「可點的勾選框」測試區塊的突變驗證。

用途：改了 smoke_test.py 的 section_clickable_tasks，或改了它測的程式（qt_html 的
行號記號與勾選框連結、app/task_toggle.py 的找行與寫回、document 的編碼欄位、
document_tab 的快取更新、viewer 的點擊處理與狀態列提示、browser 的換圖與 Tab
提示）之後跑一次，確認每一條檢查仍然「抓得到它該抓的錯」。

    py -3.13 tools/mutate_checkbox.py                         # 全部突變
    py -3.13 tools/mutate_checkbox.py no-digest-check         # 只跑指定的
    py -3.13 tools/mutate_checkbox.py --list                  # 列出突變與預期會紅的檢查
    py -3.13 tools/mutate_checkbox.py --jobs 3                # 降低並行數（預設 6）

基準（不改）全過、而且每個突變都讓「預期會紅的那一條」紅，才回傳 0。
引擎是 tools/mutation_engine.py。

【刻意不列的突變】（改了看不出差別的等價突變）
- 轉換時不把記號從剩餘文字刪掉：記號留在框後面的文字裡，最後的 Postprocessor
  照樣刪掉，輸出逐字相同。
- 寫入前不比對磁碟上那個位置的舊位元組：位置算對時這道檢查永遠通過；它是
  「位置算錯」時的最後保險，單獨拿掉驗不出差別（位置算錯另有突變）。
- 點擊驗證只拿掉「連結就是這個網址」那一條：其他兩條（剛好選中一個字元、
  是勾選框圖片）已經擋住手寫連結；從介面點不出「勾選框圖片的連結和收到的
  網址不同」。整段驗證拿掉由 no-click-validation 負責。
- Mermaid 圍欄的原始碼不先清記號：只有「Python-Markdown 不認、Mermaid 認」的
  圍欄（縮排 1–3 格）裡剛好有任務行才會用到，那種圍欄裡的流程圖語法本來就畫不
  出任務行，測不出差別。
"""

from __future__ import annotations

import os
import sys

# 用 py -I 執行時 sys.path 不含腳本所在資料夾，引擎要自己找得到
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mutation_engine  # noqa: E402

SECTION = "可點的勾選框"

QH = "app/qt_html.py"
TT = "app/task_toggle.py"
DT = "app/document_tab.py"
VW = "app/viewer.py"
BR = "app/browser.py"

# (名稱, 檔案, 原字串, 新字串, 預期會紅的檢查名稱片段)
MUTATIONS = [
    # --- 轉換：行號記號與連結 ---
    ("no-mark-insert", QH, "            out.append(line[:cut] + marker + line[cut:])\n",
     "            out.append(line)\n", "每個任務行都變成可點的連結"),
    ("line-off-by-one", QH, r"{TASK_SCHEME}:{index}:", r"{TASK_SCHEME}:{index + 1}:",
     "行號對到原文那一行"),
    ("no-fence-skip", QH, "match = None if index in fenced else TASK_LINE_RE.match(line)",
     "match = TASK_LINE_RE.match(line)", "不留記號"),
    ("no-code-strip", QH,
     '                code.text = util.AtomicString(_TASK_MARK_ANY_RE.sub("", code.text))\n',
     "                code.text = code.text\n", "不留記號"),
    ("no-final-strip", QH, '        return _TASK_MARK_ANY_RE.sub("", text)\n', "        return text\n",
     "不留記號"),
    ("empty-task-marked", QH, 'if match is None or not match.group("rest").strip():',
     "if match is None:", "空任務不能點"),
    ("narrow-whitespace", QH, r"(?P<close>\](?:[ \t]+|\s+))", r"(?P<close>\][ \t]+)",
     "全形空白的能點"),
    ("greedy-whitespace", QH, r"(?P<close>\](?:[ \t]+|\s+))", r"(?P<close>\]\s+)",
     "全形空白縮排"),
    ("priority-after-mermaid", QH, '"task_mark", 29)', '"task_mark", 26)', "前處理順序"),
    ("no-link", QH, "            mark = _TASK_MARK_RE.match(remainder)\n", "            mark = None\n",
     "每個任務行都變成可點的連結"),
    # --- 寫回：找行與驗證 ---
    ("offset-by-newline", TT, "    return len(_LINE_BREAK_RE.findall(text, 0, start))\n",
     '    return text.count("\\n", 0, start)\n', "front matter（含單獨"),
    ("no-digest-check", TT,
     '        or qt_html.task_digest(match.group("rest")) != digest\n', "",
     "摘要對不上"),
    ("no-state-check", TT, '        or (match.group("mark") in "xX") != checked\n', "",
     "勾選狀態和檔案不一樣"),
    ("no-uncertain-check", TT, "    if meta.uncertain or not meta.codec:\n",
     "    if not meta.codec:\n", "編碼是保底猜的"),
    ("no-content-compare", TT, "    if current != text:\n", "    if False:\n", "檔案在外面被改過：不寫"),
    ("no-readonly-check", TT, "    if not os.access(path, os.W_OK):\n", "    if False:\n",
     "唯讀檔"),
    ("byte-offset-off", TT, '        return lead.end(), "ascii"\n', '        return lead.end() - 1, "ascii"\n',
     "各編碼"),
    ("utf16-order-ignored", TT, '            bom, order = width, "be"\n', '            bom, order = width, "le"\n',
     "各編碼"),
    ("char-count-stale", TT, "char_count=meta.char_count + (-1 if checked else 1)",
     "char_count=meta.char_count", "字數跟著少一個"),
    # --- 點擊、快取、畫面 ---
    ("no-task-route", VW, "            self._toggle_task(url)\n            return\n", "            pass\n",
     "滑鼠點勾選框：寫回檔案"),
    ("no-click-validation", VW,
     "        if (\n"
     "            selection.selectionEnd() - position != 1\n"
     "            or name not in (qt_html.CHECKBOX_ON, qt_html.CHECKBOX_OFF)\n"
     "            or fmt.anchorHref() != url.toString()\n"
     "        ):\n"
     "            return\n", "", "手寫的 [連結](mdtask"),
    ("no-cache-patch", DT, "                self._html_cache[theme] = (text, html.replace(before, after))\n",
     "                del self._html_cache[theme]\n", "HTML 快取跟著換成新內容"),
    ("no-stamp-update", DT,
     "            # 自己的寫入不能被自動重載當成外部修改再重讀一次\n"
     "            self.file_stamp = self.stamp()\n", "            pass\n",
     "自動重載不會把自己的寫入"),
    ("rerender-instead", VW, "        browser.set_checkbox_checked(position, not checked)\n",
     "        browser.set_checkbox_checked(position, not checked)\n        self._render()\n",
     "不重新渲染"),
    ("no-image-swap", VW, "        browser.set_checkbox_checked(position, not checked)\n", "",
     "換成打勾的圖"),
    ("no-hover-hint", VW,
     '            key = "status.taskHint" if self._tab.path else "status.taskHintPasted"\n',
     '            key = "status.noFile"\n', "狀態列說「按一下"),
    ("no-tab-hint", BR, "        self._announce_task_focus()\n", "", "Tab 選到勾選框時狀態列有提示"),
    ("no-reload-on-change", VW, "            if error.reload and tab.path:\n", "            if False:\n",
     "檔案在外面被改過再點"),
]


if __name__ == "__main__":
    raise SystemExit(mutation_engine.main(MUTATIONS, SECTION, "「可點的勾選框」測試區塊的突變驗證"))
