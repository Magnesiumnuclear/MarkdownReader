"""實機驗收：自己畫的標題列。

用法：py -3.13 -X utf8 tools/accept_title_bar.py <readmd.exe> <文件> <資料夾> [--real-mouse]
- 按鈕、雙擊：看視窗狀態（IsZoomed、IsIconic）、畫面顏色、行程結束。
- 拖曳、拉邊緣（--real-mouse 才做，系統的移動迴圈看的是真正的滑鼠鍵）：看系統有沒有發出
  「開始移動或縮放視窗」的事件，以及視窗四邊各移了多少。
不加 --real-mouse 時滑鼠動作用 PostMessage 送給視窗，不動使用者的滑鼠，但偶爾會被系統補的「滑鼠離開」打斷。
加了就真的移動滑鼠約 10 秒：每次按下前確認游標底下是測試的視窗，發現使用者在動滑鼠就停手。
只結束自己開的行程。
"""
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

exe, doc, folder = (str(Path(p).resolve()) for p in sys.argv[1:4])
real_mouse = "--real-mouse" in sys.argv[4:]
user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wt.POINT], wt.HWND
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wt.HWND, wt.UINT], wt.HWND
user32.SetWindowPos.argtypes = [wt.HWND, ctypes.c_void_p] + [ctypes.c_int] * 4 + [wt.UINT]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetDC.restype = ctypes.c_void_p
user32.PrintWindow.argtypes = [wt.HWND, ctypes.c_void_p, wt.UINT]
gdi32.CreateCompatibleDC.argtypes, gdi32.CreateCompatibleDC.restype = [ctypes.c_void_p], ctypes.c_void_p
gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [ctypes.c_void_p] * 2
gdi32.GetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
gdi32.GetPixel.restype = wt.DWORD
gdi32.DeleteDC.argtypes = gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
user32.ReleaseDC.argtypes = [wt.HWND, ctypes.c_void_p]

WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x200, 0x201, 0x202
MOVESIZESTART, MOVESIZEEND = 0x000A, 0x000B
CLOSE, MAXIMIZE, MINIMIZE, THEME, FIND = (24, 68, 112, 156, 188)  # 各按鈕中心離視窗右緣幾點

root = Path(folder) / "title_root"
(root / "data").mkdir(parents=True, exist_ok=True)
(root / "data" / "settings.ini").write_text("[view]\nthemeMode=dark\n", encoding="utf-8")
env = dict(os.environ, MDREADER_PIPE_NAME=f"readmd-accept.{uuid.uuid4().hex[:8]}", MDREADER_PORTABLE_ROOT=str(root))
results = []
home = (0, 0)


def check(name, ok, detail=""):
    results.append(ok)
    print(("通過" if ok else "失敗"), name, detail, flush=True)


events = []
WINEVENTPROC = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)


@WINEVENTPROC
def on_event(_hook, event, hwnd, *_):
    events.append((event, hwnd))


def pump(seconds):
    """等一下，同時收 WinEvent。"""
    message = wt.MSG()
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            user32.DispatchMessageW(ctypes.byref(message))
        time.sleep(0.005)


def wait(condition, seconds=5.0):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        if condition():
            return True
        pump(0.02)
    return condition()


proc = subprocess.Popen([exe, doc], env=env)


def window():
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _):
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == proc.pid and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            found.append(hwnd)
        return True

    user32.EnumWindows(callback, 0)
    return found[0] if found else None


try:
    wait(lambda: window() is not None, 15)
    hwnd = window()
    pump(1.0)
    user32.SetWinEventHook(MOVESIZESTART, MOVESIZEEND, None, on_event, proc.pid, 0, 0)
    scale = user32.GetDpiForWindow(hwnd) / 96

    def client():
        rect = wt.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        return rect.right, rect.bottom

    def window_rect():
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        return rect.left, rect.top, rect.right, rect.bottom

    def mouse(message, x, y, buttons=0):
        """x、y 是點；x 是負的時從右緣算起，y 是負的時從下緣算起。"""
        width, height = client()
        px = round(x * scale) + (width if x < 0 else 0)
        py = round(y * scale) + (height if y < 0 else 0)
        user32.PostMessageW(hwnd, message, buttons, (py << 16) | (px & 0xFFFF))

    def click(x, y=20):
        if real_mouse:
            real_move(x, y)
        else:
            mouse(WM_MOUSEMOVE, x, y)
            pump(0.1)
        press_release(x, y)
        pump(0.3)

    def press_release(x, y):
        if real_mouse:
            real_button(True)
            pump(0.04)
            real_button(False)
            pump(0.04)
            return
        # 游標其實不在視窗上，系統會補「滑鼠離開」，所以每個動作前都先移過去（偶爾還是會被打斷）
        for message, buttons in ((WM_LBUTTONDOWN, 1), (WM_LBUTTONUP, 0)):
            mouse(WM_MOUSEMOVE, x, y)
            mouse(message, x, y, buttons)

    def pixel(x, y):
        """視窗畫面上一點的顏色（座標同 mouse）。"""
        left, top, right, bottom = window_rect()
        width, height = right - left, bottom - top
        screen = user32.GetDC(None)
        memory = gdi32.CreateCompatibleDC(screen)
        bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
        gdi32.SelectObject(memory, bitmap)
        user32.PrintWindow(hwnd, memory, 2)
        px = round(x * scale) + (width if x < 0 else 0)
        py = round(y * scale) + (height if y < 0 else 0)
        color = gdi32.GetPixel(memory, px, py)
        gdi32.DeleteDC(memory)
        gdi32.DeleteObject(bitmap)
        user32.ReleaseDC(None, screen)
        return "#%02x%02x%02x" % (color & 255, color >> 8 & 255, color >> 16 & 255)

    class INPUT(ctypes.Structure):
        class MOUSE(ctypes.Structure):
            _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("data", wt.DWORD), ("flags", wt.DWORD),
                        ("time", wt.DWORD), ("extra", ctypes.c_size_t)]

        _fields_ = [("type", wt.DWORD), ("mouse", MOUSE)]

    def real_button(down):
        event = INPUT(0, INPUT.MOUSE(0, 0, 0, 0x0002 if down else 0x0004, 0, 0))
        user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(event))

    def cursor():
        point = wt.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def real_move(x, y):
        """把游標移過去，並確認底下是這個視窗、使用者沒有在動滑鼠（不然就整個停手）。"""
        left, top, right, bottom = window_rect()
        if user32.IsZoomed(hwnd):  # 最大化時視窗外框超出螢幕，用客戶區算
            origin, (width, height) = wt.POINT(0, 0), client()
            user32.ClientToScreen(hwnd, ctypes.byref(origin))
            left, top, right, bottom = origin.x, origin.y, origin.x + width, origin.y + height
        target = (round(x * scale) + (right if x < 0 else left), round(y * scale) + (bottom if y < 0 else top))
        user32.SetCursorPos(*target)
        pump(0.12)
        if cursor() != target:
            raise SystemExit("使用者在動滑鼠，停止測試")
        if user32.GetAncestor(user32.WindowFromPoint(wt.POINT(*target)), 2) != hwnd:
            raise SystemExit(f"{target} 底下不是測試的視窗，停止測試")
        return target

    def drag(name, x, y, dx, dy, expected):
        events.clear()
        start = window_rect()
        sx, sy = real_move(x, y)
        real_button(True)
        try:
            pump(0.08)
            for step in range(1, 9):
                user32.SetCursorPos(sx + dx * step // 8, sy + dy * step // 8)
                pump(0.03)
        finally:
            real_button(False)
        wait(lambda: any(e == MOVESIZEEND for e, _ in events), 1)
        pump(0.1)
        moved = tuple(b - a for a, b in zip(start, window_rect()))
        started = any(e == MOVESIZESTART for e, _ in events)
        close = all(abs(m - e) <= 2 for m, e in zip(moved, expected))
        check(name, started and close, f"系統移動={started} 四邊位移={moved}")

    def drags():
        real_move(-2, 300)  # 在邊緣很快點一下（不移動），之後還是要拖得動
        real_button(True)
        real_button(False)
        pump(0.3)
        drag("拖標題列移動", 300, 20, 120, 60, (120, 60, 120, 60))
        drag("拉右下角放大", -3, -3, 60, 45, (0, 0, 60, 45))
        drag("拉左邊縮小", 2, 300, 60, 0, (60, 0, 0, 0))
        drag("拉上緣", 300, 2, 0, 40, (0, 40, 0, 0))
        drag("縮放之後還能移動", 300, 20, -90, -60, (-90, -60, -90, -60))

    home = cursor()
    if real_mouse:
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x13)  # 測試期間放最上層，不搶焦點
    before = window_rect()
    click(-MAXIMIZE)
    check("按最大化", wait(lambda: user32.IsZoomed(hwnd)), str(window_rect()))
    pump(0.3)
    click(-MAXIMIZE)
    check("再按一次還原", wait(lambda: not user32.IsZoomed(hwnd)) and wait(lambda: window_rect() == before), str(window_rect()))

    def double_click(x):
        if real_mouse:
            real_move(x, 20)
        else:
            mouse(WM_MOUSEMOVE, x, 20)
            pump(0.1)
        press_release(x, 20)
        press_release(x, 20)
        pump(0.3)

    pump(0.6)  # 和上一次點擊隔開
    double_click(300)
    check("雙擊標題列最大化", wait(lambda: user32.IsZoomed(hwnd)))
    pump(0.8)
    double_click(300)
    check("再雙擊還原", wait(lambda: not user32.IsZoomed(hwnd)) and wait(lambda: window_rect() == before), str(window_rect()))

    pump(0.6)
    click(-MINIMIZE)
    check("按最小化", wait(lambda: user32.IsIconic(hwnd)))
    user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE：還原
    check("還原後位置不變", wait(lambda: not user32.IsIconic(hwnd)) and wait(lambda: window_rect() == before))

    pump(0.4)
    dark = pixel(300, 20)
    click(-THEME)
    light = pixel(300, 20)
    check("按主題鈕換色", (dark, light) == ("#0d1117", "#ffffff"), f"{dark} → {light}")

    plain = pixel(400, 100)
    click(-FIND)
    pump(0.3)
    check("按搜尋鈕開搜尋列", pixel(-300, 85) != plain, f"{plain} → {pixel(-300, 85)}")

    if real_mouse:
        drags()

    click(-CLOSE)
    check("按關閉結束程式", wait(lambda: proc.poll() is not None, 5), f"結束碼 {proc.poll()}")
finally:
    if real_mouse:
        user32.SetCursorPos(*home)
    if proc.poll() is None:
        proc.kill()
    proc.wait()
print(f"{sum(results)}/{len(results)} 通過")
sys.exit(0 if all(results) else 1)
