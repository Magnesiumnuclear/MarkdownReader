"""實機驗收：轉交一個不存在的路徑。第一個視窗要還在、開出一個以那個檔名為標題的分頁（錯誤頁），第二個行程正常結束。

用法：py -3.13 -X utf8 tools/accept_missing.py <readmd.exe> <第一個檔> <資料夾>
只結束自己開的行程（用 PID）。
"""
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

exe, doc1, root = sys.argv[1:4]
user32 = ctypes.windll.user32
SW_SHOWNOACTIVATE = 4
missing = str(Path(root) / f"不存在-{uuid.uuid4().hex[:6]}.md")

env = dict(os.environ)
env["MDREADER_PIPE_NAME"] = f"readmd-accept.{uuid.uuid4().hex[:8]}"
env["MDREADER_PORTABLE_ROOT"] = str(Path(root) / "missing_root")
Path(env["MDREADER_PORTABLE_ROOT"]).mkdir(parents=True, exist_ok=True)


def start(path):
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = SW_SHOWNOACTIVATE
    return subprocess.Popen([exe, path], env=env, startupinfo=info)


def window_of(pid):
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _):
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            found.append(hwnd)
        return True

    user32.EnumWindows(callback, 0)
    return found[0] if found else None


def title(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


first = start(doc1)
try:
    hwnd = None
    deadline = time.time() + 20
    while time.time() < deadline and not (hwnd and Path(doc1).stem in title(hwnd)):
        hwnd = window_of(first.pid)
        time.sleep(0.05)
    print("第一個視窗：", title(hwnd))
    # 命令列開的第一個檔也算一批連發的開頭（0.4 秒內轉交來的會開在背景分頁），等它過去
    time.sleep(1.0)
    second = start(missing)
    code = second.wait(timeout=20)
    print("第二個行程結束碼：", code)
    deadline = time.time() + 10
    while time.time() < deadline and Path(missing).stem not in title(hwnd):
        time.sleep(0.02)
    time.sleep(0.5)
    alive = first.poll() is None
    others = window_of(second.pid)
    print(f"第一個行程還在：{alive}；標題：{title(hwnd)!r}；第二個行程留下視窗：{bool(others)}")
    ok = alive and code == 0 and Path(missing).stem in title(hwnd) and not others
    print("通過" if ok else "失敗")
finally:
    first.kill()
    first.wait()
