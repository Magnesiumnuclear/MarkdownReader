"""「任務清單」測試區塊的突變驗證。

用途：改了 smoke_test.py 的 section_task_list，或改了它測的程式（qt_html 的任務清單
轉換與圖片段落標記、browser 畫勾選框的 loadResource）之後跑一次，確認每一條檢查
仍然「抓得到它該抓的錯」。

    py -3.13 tools/mutate_task_list.py                          # 全部突變
    py -3.13 tools/mutate_task_list.py no-loose-branch box-last  # 只跑指定的
    py -3.13 tools/mutate_task_list.py --list                   # 列出突變與預期會紅的檢查
    py -3.13 tools/mutate_task_list.py --jobs 3                 # 降低並行數（預設 6）

基準（不改）全過、而且每個突變都讓「預期會紅的那一條」紅，才回傳 0。

【引擎】tools/mutation_engine.py（和 tools/mutate_button.py 共用）：每個突變把專案
複製一份到暫存目錄，只改那份副本，再在副本裡跑 `smoke_test.py --only 任務清單`，
收集 [FAIL] 行。工作目錄裡的原始碼從頭到尾不碰。

【原字串對不上】突變是「原字串 → 新字串」的精確替換。被測的程式改寫之後原字串
可能不存在了，這時那一列印 PATCHERR、結束碼 1——不是測試壞了，是這份清單要跟著
更新（不能讓它默默跳過，那等於少驗一條）。

【刻意不列的突變】（改了看不出差別的等價突變）
- 拿掉「li 自己沒有文字」這個條件：Python-Markdown 只在鬆散項目裡產生 <p>，
  而鬆散項目的 li 一定沒有文字；緊密項目有文字時第一個子元素不會是 <p>。
- 正則拿掉開頭的 ^：re.match 本來就只從開頭比對。
「項目第一個區塊是引言時不畫框」由 descend-into-blocks 負責；只拿掉「第一個子元素
必須是 <p>」的突變殺不到它（引言自己的文字只有空白，正則不會吻合）。
"""

from __future__ import annotations

import os
import sys

# 用 py -I 執行時 sys.path 不含腳本所在資料夾，引擎要自己找得到
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mutation_engine  # noqa: E402

SECTION = "任務清單"

QH = "app/qt_html.py"
BR = "app/browser.py"

HOLDER = (
    '            if not (item.text or "").strip() and len(item) and item[0].tag == "p":\n'
    "                holder = item[0]\n"
)
FOOTNOTE_SKIP = (
    "            parent = parents.get(item)\n"
    "            grand = parents.get(parent) if parent is not None else None\n"
    "            if (\n"
    "                parent is not None\n"
    '                and parent.tag == "ol"\n'
    "                and grand is not None\n"
    '                and grand.tag == "div"\n'
    '                and grand.get("class") == "footnote"\n'
    "            ):\n"
    "                continue\n"
)

# (名稱, 檔案, 原字串, 新字串, 預期會紅的檢查名稱片段)
MUTATIONS = [
    # --- 去哪裡找標記 ---
    ("no-loose-branch", QH, HOLDER, "", "鬆散清單（項目之間有空行）每一項都換成勾選框"),
    ("no-p-check", QH, 'and len(item) and item[0].tag == "p":', "and len(item):",
     "項目以行內程式碼或斜體開頭"),
    ("last-paragraph", QH, "                holder = item[0]\n",
     '                holder = [c for c in item if c.tag == "p"][-1]\n', "第二段開頭的 [ ] 不是任務標記"),
    ("descend-into-blocks", QH, HOLDER,
     '            if not (item.text or "").strip() and any(True for _ in item.iter("p")):\n'
     '                holder = next(item.iter("p"))\n', "第一個區塊是引言時不畫框"),
    ("no-empty-guard", QH, 'and len(item) and item[0].tag == "p":', 'and item[0].tag == "p":',
     "空項目（只有項目符號）不出錯"),
    # --- 註腳 ---
    ("no-footnote-skip", QH, FOOTNOTE_SKIP, "", "註腳定義的內容以 [ ] 開頭時不畫框"),
    ("footnote-token-class", QH, '                and grand.get("class") == "footnote"\n',
     '                and "footnote" in (grand.get("class") or "").split()\n', "手寫 div（含 class 帶 footnote"),
    ("footnote-any-div", QH, '                and grand.get("class") == "footnote"\n', "",
     "手寫 div（含 class 帶 footnote"),
    ("footnote-descendants", QH, FOOTNOTE_SKIP,
     "            node, inside = item, False\n"
     "            while node is not None:\n"
     "                node = parents.get(node)\n"
     '                if node is not None and node.tag == "div" and node.get("class") == "footnote":\n'
     "                    inside = True\n"
     "            if inside:\n"
     "                continue\n", "註腳裡真正的清單（緊密與鬆散）照樣畫框"),
    # --- 標記的寫法 ---
    ("lowercase-only", QH, r'_TASK_RE = re.compile(r"^\[([ xX])\](?:[ \t\n]+|\s+)")',
     r'_TASK_RE = re.compile(r"^\[([ x])\](?:[ \t\n]+|\s+)")', "大寫 X 算打勾"),
    ("no-lower", QH, 'match.group(1).lower() == "x"', 'match.group(1) == "x"', "大寫 X 算打勾"),
    ("space-optional", QH, r'_TASK_RE = re.compile(r"^\[([ xX])\](?:[ \t\n]+|\s+)")',
     r'_TASK_RE = re.compile(r"^\[([ xX])\](?:[ \t\n]*|\s*)")', "標記後沒有空白不算任務"),
    # --- 換成框 ---
    ("text-kept", QH, '            holder.text = ""\n            first.tail = remainder\n',
     "            first.tail = remainder\n", "鬆散清單（項目之間有空行）每一項都換成勾選框"),
    ("box-last", QH, "            holder.insert(0, first)\n", "            holder.append(first)\n",
     "框在段落最前面"),
    ("state-inverted", QH, "CHECKBOX_ON if checked else CHECKBOX_OFF",
     "CHECKBOX_OFF if checked else CHECKBOX_ON", "每一項都換成勾選框、打勾狀態對"),
    ("imgblock-taskbox", QH,
     '            if children[0].get("class") == "taskbox":\n                continue\n', "",
     "段落不套圖片段落的邊距"),
    # --- 畫框 ---
    ("loadresource-no-checkbox", BR,
     '            return icons.checkbox_pixmap(checked, colors["text_muted"], colors["accent"])\n',
     "            return None\n", "勾選框圖片畫得出來"),
]



if __name__ == "__main__":
    raise SystemExit(mutation_engine.main(MUTATIONS, SECTION, "「任務清單」測試區塊的突變驗證"))
