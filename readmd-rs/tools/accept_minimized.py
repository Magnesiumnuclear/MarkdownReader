"""實機驗收：視窗最小化時轉交檔案，視窗要還原、分頁要開出來。

用法：py -3.13 -X utf8 tools/accept_minimized.py <readmd.exe> <第一個檔> <第二個檔> <資料夾>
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

exe, doc1, doc2, root = sys.argv[1:5]
user32 = ctypes.windll.user32
SW_SHOWNOACTIVATE, SW_SHOWMINNOACTIVE = 4, 7

env = dict(os.environ)
env["MDREADER_PIPE_NAME"] = f"readmd-accept.{uuid.uuid4().hex[:8]}"
env["MDREADER_PORTABLE_ROOT"] = str(Path(root) / "min_root")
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
    user32.ShowWindow(hwnd, SW_SHOWMINNOACTIVE)
    time.sleep(1.0)
    print("最小化了嗎：", bool(user32.IsIconic(hwnd)))
    started = time.perf_counter()
    second = start(doc2)
    code = second.wait(timeout=20)
    print("第二個行程結束碼：", code)
    deadline = time.time() + 10
    while time.time() < deadline and (user32.IsIconic(hwnd) or Path(doc2).stem not in title(hwnd)):
        time.sleep(0.02)
    waited = time.perf_counter() - started
    print(f"{waited:.2f} 秒後：最小化={bool(user32.IsIconic(hwnd))}，標題={title(hwnd)!r}")
    ok = not user32.IsIconic(hwnd) and Path(doc2).stem in title(hwnd)
    print("通過" if ok else "失敗")
finally:
    first.kill()
    first.wait()
