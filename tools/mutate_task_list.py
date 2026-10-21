"""「任務清單」測試區塊的突變驗證。

用途：改了 smoke_test.py 的 section_task_list，或改了它測的程式（qt_html 的任務清單
轉換與圖片段落標記、browser 畫勾選框的 loadResource）之後跑一次，確認每一條檢查
仍然「抓得到它該抓的錯」。

    py -3.13 tools/mutate_task_list.py                          # 全部突變
    py -3.13 tools/mutate_task_list.py no-loose-branch box-last  # 只跑指定的
    py -3.13 tools/mutate_task_list.py --list                   # 列出突變與預期會紅的檢查
    py -3.13 tools/mutate_task_list.py --jobs 3                 # 降低並行數（預設 6）

基準（不改）全過、而且每個突變都讓「預期會紅的那一條」紅，才回傳 0。

【引擎】和 tools/mutate_tab_bar.py 相同（照抄，函式名與簽章不變）：每個突變把專案
複製一份到暫存目錄，只改那份副本，再在副本裡跑 `smoke_test.py --only 任務清單`，
收集 [FAIL] 行。工作目錄裡的原始碼從頭到尾不碰。目前只有兩支突變工具，抽共用引擎
要連帶重跑分頁列那 70 個突變才能證明沒變弱，等第三支出現再抽。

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

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECTION = "任務清單"
# 副本只需要跑得起來這個區塊的東西：程式、圖示、語言檔、素材與測試本身
COPY_DIRS = ["app", "assets", "languages", "docs"]
COPY_FILES = ["sample.md", "README.md", os.path.join("tools", "smoke_test.py")]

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
    ("lowercase-only", QH, r'_TASK_RE = re.compile(r"^\[([ xX])\]\s+")',
     r'_TASK_RE = re.compile(r"^\[([ x])\]\s+")', "大寫 X 算打勾"),
    ("no-lower", QH, 'match.group(1).lower() == "x"', 'match.group(1) == "x"', "大寫 X 算打勾"),
    ("space-optional", QH, r'_TASK_RE = re.compile(r"^\[([ xX])\]\s+")',
     r'_TASK_RE = re.compile(r"^\[([ xX])\]\s*")', "標記後沒有空白不算任務"),
    # --- 換成框 ---
    ("text-kept", QH, '            holder.text = ""\n            box.tail = remainder\n',
     "            box.tail = remainder\n", "鬆散清單（項目之間有空行）每一項都換成勾選框"),
    ("box-last", QH, "            holder.insert(0, box)\n", "            holder.append(box)\n",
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
    parser = argparse.ArgumentParser(description="「任務清單」測試區塊的突變驗證")
    parser.add_argument("names", nargs="*", help="只跑這些突變（不給就全跑）")
    parser.add_argument("--list", action="store_true", help="列出所有突變與預期會紅的檢查")
    parser.add_argument("--jobs", type=int, default=6, help="同時跑幾個副本（預設 6）")
    args = parser.parse_args()

    if args.list:
        for spec in MUTATIONS:
            name, rel, _old, _new, expect = spec[:5]
            print(f"  {name:26s} {_section(spec):6s} {rel:16s} →「{expect}」")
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
        print(f"{status:6s} {name:26s} {summary or '（沒有總結行）'}  結束碼 {exit_text}"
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
