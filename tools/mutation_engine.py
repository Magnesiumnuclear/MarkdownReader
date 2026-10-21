"""突變驗證的共用引擎（tools/mutate_task_list.py、tools/mutate_button.py 用它）。

每個突變把專案複製一份到暫存目錄，只改那份副本，再在副本裡跑
`smoke_test.py --only <該突變針對的區塊>`，收集 [FAIL] 行；基準是每個用到的
區塊各跑一次不改的版本。工作目錄裡的原始碼從頭到尾不碰——直接改真檔再還原，
一旦中途被打斷就會留下壞掉的程式碼。副本跑完即刪。smoke_test 的測試隔離
（專屬 settings.ini、專屬管道）每個副本各自一份，可以並行。

突變是 (名稱, 檔案, 原字串, 新字串, 預期會紅的檢查名稱片段[, 區塊名稱])。
原字串對不上時那一列印 PATCHERR、結束碼 1——是清單要跟著程式更新，不能讓它
默默跳過（那等於少驗一條）。

tools/mutate_tab_bar.py 是更早的版本，引擎和這裡相同但還沒改用這個模組：
它有 70 個突變，改了要整套重跑才能證明沒變弱，另外處理。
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
# 副本只需要跑得起來這些區塊的東西：程式、圖示、語言檔、素材（sample／README／
# docs/02-Mermaid.md）與測試本身
COPY_DIRS = ["app", "assets", "languages", "docs"]
COPY_FILES = ["sample.md", "README.md", os.path.join("tools", "smoke_test.py")]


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


def _job(work: str, spec, section: str):
    name, rel, old, new, expect = spec[:5]
    try:
        dest = _prepare(work, name)
        if rel is not None:
            _apply(dest, rel, old, new)
        code, fails, summary, err = _run(dest, section)
    except subprocess.TimeoutExpired:
        return name, expect, "TIMEOUT", [], None, "超過 600 秒（多半是測試卡在等不會發生的條件）"
    except Exception as exc:
        return name, expect, "PATCHERR", [], None, str(exc)
    finally:
        shutil.rmtree(os.path.join(work, name), ignore_errors=True)
    return name, expect, code, fails, summary, err


def main(mutations: list, default_section: str, description: str) -> int:
    """命令列入口：基準全過、而且每個突變都讓預期那一條紅，才回傳 0。"""

    def section_of(spec) -> str:
        """突變的第六欄是區塊名稱；沒寫就是 default_section。"""
        return spec[5] if len(spec) > 5 else default_section

    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("names", nargs="*", help="只跑這些突變（不給就全跑）")
    parser.add_argument("--list", action="store_true", help="列出所有突變與預期會紅的檢查")
    parser.add_argument("--jobs", type=int, default=6, help="同時跑幾個副本（預設 6）")
    args = parser.parse_args()

    if args.list:
        for spec in mutations:
            name, rel, _old, _new, expect = spec[:5]
            print(f"  {name:28s} {section_of(spec):10s} {rel:16s} →「{expect}」")
        return 0
    known = {m[0] for m in mutations}
    unknown = [n for n in args.names if n not in known]
    if unknown:
        print(f"沒有這些突變：{unknown}（--list 看全部）")
        return 1
    chosen = [m for m in mutations if not args.names or m[0] in args.names]

    work = tempfile.mkdtemp(prefix="mdreader-mutate-")
    try:
        # 每個用到的區塊各一個基準：區塊本身不改就紅的話，突變結果不能信
        sections = sorted({section_of(m) for m in chosen})
        # 名稱會變成資料夾名：Windows 路徑不能有冒號
        baselines = [(f"baseline-{sec}", None, None, None, None, sec) for sec in sections]
        specs = baselines + chosen
        with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            results = list(pool.map(lambda spec: _job(work, spec, section_of(spec)), specs))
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
        print(f"{status:6s} {name:28s} {summary or '（沒有總結行）'}  結束碼 {exit_text}"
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
