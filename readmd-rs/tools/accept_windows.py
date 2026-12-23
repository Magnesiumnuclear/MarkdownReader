"""實機驗收：把分頁拖出去變成新視窗、拖到別的視窗合併、多個視窗的開關，以及貼上 Markdown。

用法：py -3.13 -X utf8 tools/accept_windows.py <readmd.exe> <資料夾> [--clipboard]
會真的移動滑鼠、按滑鼠鍵約 30 秒（拖分頁只能用真的滑鼠）：每次按下前確認游標底下是測試的視窗，
發現使用者在動滑鼠就停手。測試的視窗會放在螢幕左上角，拖曳都在它們附近。
加 --clipboard 才驗收貼上：會暫時改掉剪貼簿的文字，做完放回去；剪貼簿裡不是文字（圖片、檔案）就略過不做。
只結束自己開的行程。
"""
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

exe, folder = (str(Path(p).resolve()) for p in sys.argv[1:3])
use_clipboard = "--clipboard" in sys.argv[3:]
user32, gdi32, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wt.POINT], wt.HWND
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wt.HWND, wt.UINT], wt.HWND
user32.SetWindowPos.argtypes = [wt.HWND, ctypes.c_void_p] + [ctypes.c_int] * 4 + [wt.UINT]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetDC.restype = ctypes.c_void_p
user32.PrintWindow.argtypes = [wt.HWND, ctypes.c_void_p, wt.UINT]
user32.ReleaseDC.argtypes = [wt.HWND, ctypes.c_void_p]
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowRgnBox.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetLayeredWindowAttributes.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_ubyte),
                                              ctypes.POINTER(wt.DWORD)]
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [wt.UINT, ctypes.c_void_p]
gdi32.CreateCompatibleDC.argtypes, gdi32.CreateCompatibleDC.restype = [ctypes.c_void_p], ctypes.c_void_p
gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [ctypes.c_void_p] * 2
gdi32.GetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
gdi32.GetPixel.restype = wt.DWORD
gdi32.DeleteDC.argtypes = gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
kernel32.GlobalAlloc.argtypes, kernel32.GlobalAlloc.restype = [wt.UINT, ctypes.c_size_t], ctypes.c_void_p
kernel32.GlobalLock.argtypes, kernel32.GlobalLock.restype = [ctypes.c_void_p], ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]

WM_CLOSE = 0x0010
GWL_STYLE, WS_CAPTION = -16, 0x00C00000
GWL_EXSTYLE, WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = -20, 0x8, 0x20, 0x80
CF_UNICODETEXT = 13
# 標題列高 36 點、分頁列高 34 點、每個分頁寬 92 點（檔名很短時的最小寬度）
TAB_Y, TAB_W, TAB_H = 36 + 17, 92, 34
ACCENT, TITLE_BG = "#4493f8", "#0d1117"

root = Path(folder) / "windows_root"
(root / "data").mkdir(parents=True, exist_ok=True)
settings = root / "data" / "settings.ini"
settings.write_text("[view]\nthemeMode=dark\n[behavior]\nrestoreTabs=true\n", encoding="utf-8")
docs = {}
for name, title in (("a", "甲"), ("b", "乙"), ("c", "丙"), ("d", "丁")):
    docs[name] = root / f"{name}.md"
    docs[name].write_text(f"# {title}\n\n這是 {name}.md。\n", encoding="utf-8")
env = dict(os.environ, MDREADER_PIPE_NAME=f"readmd-accept.{uuid.uuid4().hex[:8]}", MDREADER_PORTABLE_ROOT=str(root))
results = []
home = wt.POINT()
user32.GetCursorPos(ctypes.byref(home))


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("通過" if ok else "失敗"), name, detail, flush=True)


def pump(seconds):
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
    return bool(condition())


def title(hwnd):
    buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buffer, 512)
    return buffer.value


def ex_style(hwnd):
    return user32.GetWindowLongW(hwnd, GWL_EXSTYLE)


def rect(hwnd):
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def own_windows(pid):
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _):
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            found.append(hwnd)
        return True

    user32.EnumWindows(callback, 0)
    return found


def readers():
    """看得到的閱讀器視窗（縮影是工具視窗，不算）。"""
    return [h for h in own_windows(proc.pid) if not ex_style(h) & WS_EX_TOOLWINDOW
            and not title(h).startswith("readmd-")]


def ghosts():
    return [h for h in own_windows(proc.pid) if title(h).startswith("readmd-ghost-")]


def cursor():
    point = wt.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def under(point):
    return user32.GetAncestor(user32.WindowFromPoint(wt.POINT(*point)), 2)


class INPUT(ctypes.Structure):
    class UNION(ctypes.Union):
        class MOUSE(ctypes.Structure):
            _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("data", wt.DWORD), ("flags", wt.DWORD),
                        ("time", wt.DWORD), ("extra", ctypes.c_size_t)]

        class KEY(ctypes.Structure):
            _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                        ("extra", ctypes.c_size_t)]

        _fields_ = [("mouse", MOUSE), ("key", KEY)]

    _fields_ = [("type", wt.DWORD), ("union", UNION)]


def button(down):
    event = INPUT(0, INPUT.UNION(mouse=INPUT.UNION.MOUSE(0, 0, 0, 0x0002 if down else 0x0004, 0, 0)))
    user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(event))


def key(vk, down):
    event = INPUT(1, INPUT.UNION(key=INPUT.UNION.KEY(vk, 0, 0 if down else 2, 0, 0)))
    user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(event))


def chord(hwnd, *keys):
    """對測試的視窗按鍵。按鍵是送給前景視窗的，前景不是它就停手，免得按到使用者的程式。"""
    if user32.GetForegroundWindow() != hwnd:
        raise SystemExit("前景不是測試的視窗，停止測試")
    for vk in keys:
        key(vk, True)
    pump(0.03)
    for vk in reversed(keys):
        key(vk, False)
    pump(0.3)


def move_to(target):
    user32.SetCursorPos(*target)
    pump(0.1)
    if cursor() != tuple(target):
        raise SystemExit("使用者在動滑鼠，停止測試")


def point(hwnd, x, y):
    """視窗裡的一點（點）在螢幕上的位置。"""
    left, top, _, _ = rect(hwnd)
    return left + round(x * scale), top + round(y * scale)


def tab(hwnd, index):
    return point(hwnd, TAB_W * index + TAB_W / 2, TAB_Y)


def press_on(hwnd, target):
    move_to(target)
    if under(target) != hwnd:
        raise SystemExit(f"{target} 底下不是測試的視窗，停止測試")
    button(True)
    pump(0.08)


def click(hwnd, target):
    press_on(hwnd, target)
    button(False)
    pump(0.4)


def glide(start, end, steps=12):
    for step in range(1, steps + 1):
        target = (start[0] + (end[0] - start[0]) * step // steps, start[1] + (end[1] - start[1]) * step // steps)
        user32.SetCursorPos(*target)
        pump(0.03)
    pump(0.5)  # 縮影要幾幀才出現
    if cursor() != tuple(end):
        raise SystemExit("使用者在動滑鼠，停止測試")


def pixels(hwnd, points):
    left, top, right, bottom = rect(hwnd)
    screen = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, right - left, bottom - top)
    gdi32.SelectObject(memory, bitmap)
    user32.PrintWindow(hwnd, memory, 2)
    colors = [gdi32.GetPixel(memory, round(x * scale), round(y * scale)) for x, y in points]
    gdi32.DeleteDC(memory)
    gdi32.DeleteObject(bitmap)
    user32.ReleaseDC(None, screen)
    return ["#%02x%02x%02x" % (c & 255, c >> 8 & 255, c >> 16 & 255) for c in colors]


def marker_at(hwnd, x):
    """分頁列上 x（點）那條縫有沒有強調色的指示線。"""
    return ACCENT in pixels(hwnd, [(x + dx, 36 + dy) for dx in (-1, 0, 1) for dy in (12, 17, 22)])


def ghost_arrived():
    """縮影先建在螢幕外，畫好才搬到游標旁：等它搬過來。"""
    wait(lambda: any(rect(g)[0] > -10000 for g in ghosts()), 1.5)
    pump(0.2)
    return ghosts()


def on_screen(hwnd, points):
    """視窗裡幾個點（點）在螢幕上實際的顏色，分成藍（強調色）、暗、亮、其他。
    縮影從螢幕上讀，看到的才和使用者一樣。縮影是半透明的，讀到的是疊在後面視窗上的顏色，只能分類，不能比對確切的值。"""
    left, top, _, _ = rect(hwnd)
    screen = user32.GetDC(None)
    kinds = []
    for x, y in points:
        c = gdi32.GetPixel(screen, left + round(x * scale), top + round(y * scale))
        r, g, b = c & 255, c >> 8 & 255, c >> 16 & 255
        kinds.append("藍" if b - r >= 60 and b > g else "暗" if max(r, g, b) <= 0x30
                     else "亮" if min(r, g, b) >= 0xb0 else f"其他#{r:02x}{g:02x}{b:02x}")
    user32.ReleaseDC(None, screen)
    return kinds


class Watch(threading.Thread):
    """拖曳期間不停地看：有沒有只閃一兩幀、不該讓使用者看到的東西。
    - 新視窗或縮影還沒準備好就出現在螢幕上（框架建立視窗時先顯示、再設位置，會在預設位置閃一下）
    - 縮影露出系統的標題列（左邊一條白、標題寫著 readmd-ghost）"""

    def __init__(self):
        super().__init__(daemon=True)
        self.seen, self.rounds, self.stop = set(), 0, False

    def run(self):
        while not self.stop:
            self.rounds += 1
            for h in own_windows(proc.pid):
                name, at = title(h), rect(h)
                if not name.startswith("readmd-") or at[0] < -10000 or at[2] <= at[0]:
                    continue
                if name.startswith("readmd-window-"):
                    self.seen.add(f"新視窗還沒準備好就出現 {at}")
                    continue
                box = wt.RECT()
                shaped = user32.GetWindowRgnBox(h, ctypes.byref(box)) > 1
                if not shaped:
                    self.seen.add(f"縮影還沒套形狀就出現 {at}")
                elif user32.GetWindowLongW(h, GWL_STYLE) & WS_CAPTION == WS_CAPTION:
                    self.seen.add("縮影留著系統的標題列樣式")
                left = on_screen(h, [(3, 20), (3, 28), (3, TAB_H + 12)])
                # 取色中途縮影動了的話，讀到的是後面的東西，不算
                if rect(h) == at and left.count("亮") >= 2:
                    self.seen.add("縮影左邊一條白")
            time.sleep(0.0005)


def badge(hwnd):
    """縮影下面那個徽章的底色（左邊框線和文字之間）：描邊的是暗的，實心的是藍的。"""
    return on_screen(hwnd, [(4, TAB_H + 4 + 8)])[0]


def alpha(hwnd):
    value, flags = ctypes.c_ubyte(), wt.DWORD()
    user32.GetLayeredWindowAttributes(hwnd, None, ctypes.byref(value), ctypes.byref(flags))
    return value.value


def bring_up(hwnd):
    """把視窗疊到一般視窗的最上面（不搶焦點；之後第一次點它才會變成前景）。"""
    for after in (-1, -2):  # 先設成最上層再取消
        user32.SetWindowPos(hwnd, ctypes.c_void_p(after), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
    pump(0.3)


def place(hwnd, x, y):
    """把視窗放到螢幕上的（x, y）點，大小不變。"""
    user32.SetWindowPos(hwnd, None, round(x * scale), round(y * scale), 0, 0, 0x0001 | 0x0004 | 0x0010)
    pump(0.3)


def tear_off(hwnd, index, name):
    """把第 index 個分頁往右下拖出去，回傳新視窗和拖曳途中看到的事。"""
    before = set(readers())
    start = tab(hwnd, index)
    end = (start[0] + round(260 * scale), start[1] + round(230 * scale))
    seen = {}
    press_on(hwnd, start)
    try:
        glide(start, end)
        ghost = ghost_arrived()
        seen["ghost"] = len(ghost)
        if ghost:
            g = rect(ghost[0])
            box = wt.RECT()
            user32.GetWindowRgnBox(ghost[0], ctypes.byref(box))
            style = ex_style(ghost[0])
            seen.update(offset=(end[0] - g[0], end[1] - g[1]), alpha=alpha(ghost[0]),
                        through=bool(style & WS_EX_TRANSPARENT), top=bool(style & WS_EX_TOPMOST),
                        shape=(box.right - box.left, box.bottom - box.top), under=under(end) not in ghost,
                        face=on_screen(ghost[0], [(6, 1), (6, 20), (80, 30)]), badge=badge(ghost[0]))
    finally:
        button(False)
    wait(lambda: len(set(readers()) - before) == 1 and not ghosts(), 5)
    new = list(set(readers()) - before)
    wait(lambda: new and name in title(new[0]), 3)
    return (new[0] if new else None), seen, end


proc = subprocess.Popen([exe, str(docs["a"]), str(docs["b"]), str(docs["c"])], env=env)
try:
    wait(lambda: len(readers()) == 1, 15)
    first = readers()[0]
    pump(1.0)
    scale = user32.GetDpiForWindow(first) / 96
    place(first, 60, 60)
    bring_up(first)
    watch = Watch()
    watch.start()

    # ---- 按下分頁就切過去
    click(first, tab(first, 1))
    check("按分頁切過去", wait(lambda: "b.md" in title(first), 2), title(first))

    # ---- 拖出去：縮影跟著游標，放開變成新視窗
    second, seen, end = tear_off(first, 1, "b.md")
    grab = (round(TAB_W / 2 * scale), round((TAB_Y - 36) * scale))
    offset = seen.get("offset", (0, 0))
    check("拖出分頁列出現縮影", seen.get("ghost") == 1, str(seen))
    check("縮影上抓的那一點在游標底下", all(abs(a - b) <= 2 for a, b in zip(offset, grab)), f"{offset} 應為 {grab}")
    check("縮影不擋滑鼠、在最上層", seen.get("through") and seen.get("top") and seen.get("under"), str(seen))
    check("要拆分時縮影不透明度 0.9", seen.get("alpha") == 230, str(seen.get("alpha")))
    face = seen.get("face", [])
    check("縮影畫出分頁的樣子（上緣強調色、底色）", face == ["藍", "暗", "暗"], str(face))
    check("要拆分時徽章是描邊的", seen.get("badge") == "暗", str(seen.get("badge")))
    shape = seen.get("shape", (0, 0))
    check("縮影只露出分頁和徽章", abs(shape[1] - round((TAB_H + 4) * scale)) < 40 * scale and shape[0] >= TAB_W * scale - 2,
          f"{shape}")
    check("放開後多一個視窗、縮影消失", second is not None and len(readers()) == 2 and not ghosts(),
          f"{[title(h) for h in readers()]}")
    if second is None:
        raise SystemExit("沒有開出新視窗，後面的不用驗了")
    check("新視窗的標題是拖出去的分頁", "b.md" in title(second), title(second))
    # 新視窗的標題會比原視窗早一兩幀換好，等一下
    check("原視窗換到別的分頁", wait(lambda: "b.md" not in title(first), 2), title(first))
    left, top, right, bottom = rect(second)
    expected = (end[0] - round(120 * scale), end[1] - round(TAB_H * scale))
    check("新視窗落在游標旁邊", abs(left - expected[0]) <= 2 and abs(top - expected[1]) <= 2,
          f"({left}, {top}) 應為 {expected}")
    client = wt.RECT()
    user32.GetClientRect(second, ctypes.byref(client))
    check("新視窗的內容蓋滿整個視窗", (client.right, client.bottom) == (right - left, bottom - top),
          f"{(client.right, client.bottom)} / {(right - left, bottom - top)}")
    pump(0.5)
    check("新視窗畫出來了", pixels(second, [(300, 18)])[0] == TITLE_BG, pixels(second, [(300, 18)])[0])

    # ---- 只有一個分頁的視窗：拖到空白處不拆
    start = tab(second, 0)
    away = (start[0] + round(200 * scale), start[1] + round(150 * scale))
    press_on(second, start)
    try:
        glide(start, away)
        ghost = ghost_arrived()
        check("只有一個分頁時徽章是無動作（不透明度不變）",
              len(ghost) == 1 and alpha(ghost[0]) == 230 and badge(ghost[0]) == "暗")
    finally:
        button(False)
    pump(0.6)
    check("放開後沒有多開視窗", len(readers()) == 2 and not ghosts(), f"{len(readers())}")

    # ---- 拖到另一個視窗的分頁列：出現指示線，放開就合併
    start = tab(second, 0)
    target = point(first, TAB_W, TAB_Y)  # a.md 和 c.md 中間那條縫
    press_on(second, start)
    try:
        glide(start, target)
        ghost = ghost_arrived()
        check("要合併時縮影變淡", len(ghost) == 1 and alpha(ghost[0]) == 115, str([alpha(g) for g in ghost]))
        if ghost:
            at = rect(ghost[0])
            check("縮影跟到目標的分頁列上", abs(target[0] - at[0] - grab[0]) <= 2 and abs(target[1] - at[1] - grab[1]) <= 2,
                  f"{at[:2]} 游標 {target}")
            check("要合併時徽章換成實心", badge(ghost[0]) == "藍", badge(ghost[0]))
        check("目標視窗的分頁列出現指示線", marker_at(first, TAB_W))
    finally:
        button(False)
    check("放開後剩一個視窗", wait(lambda: readers() == [first], 5), f"{[title(h) for h in readers()]}")
    check("併進去的分頁變成作用中", wait(lambda: "b.md" in title(first), 3), title(first))
    pump(0.4)
    check("指示線收掉了", not marker_at(first, TAB_W))
    click(first, tab(first, 0))
    names = [title(first)]
    click(first, tab(first, 1))
    names.append(title(first))
    click(first, tab(first, 2))
    names.append(title(first))
    check("插在兩個分頁中間", ["a.md" in names[0], "b.md" in names[1], "c.md" in names[2]] == [True] * 3, str(names))

    # ---- 目標的分頁列被來源視窗蓋住：看穿過去，並把目標疊上來
    # 來源放在目標的右上方：它的內文蓋住目標的分頁列，自己的分頁列則離得夠遠（不然算放回自己身上）
    place(first, 60, 200)
    second, _, _ = tear_off(first, 1, "b.md")
    if second is None:
        raise SystemExit("沒有開出新視窗，後面的不用驗了")
    place(second, 210, 60)
    click(second, point(second, 500, 400))  # 點一下內文，讓它在最上面
    target = point(first, 260, TAB_Y)  # 第一個視窗分頁列上、兩個分頁右邊的空白
    covered = under(target) == second
    start = tab(second, 0)
    press_on(second, start)
    try:
        glide(start, target)
        check("被來源蓋住的分頁列也能當目標", covered and ghosts() and alpha(ghosts()[0]) == 115,
              f"蓋住={covered} {[alpha(g) for g in ghosts()]}")
        check("目標視窗被疊到上面", under(target) == first)
    finally:
        button(False)
    check("放開後合併", wait(lambda: readers() == [first], 5) and wait(lambda: "b.md" in title(first), 3), title(first))
    click(first, tab(first, 2))
    check("放在最後面", "b.md" in title(first), title(first))

    # ---- 整段拖曳（拆了兩次、合併兩次、無動作一次）下來，有沒有閃過不該看到的東西
    watch.stop = True
    watch.join()
    check("拖曳時沒有閃過未完成的視窗或白邊", not watch.seen and watch.rounds > 1000, f"看了 {watch.rounds} 次 {sorted(watch.seen)}")

    # ---- 關掉第一個視窗：別的視窗還在，程式不結束；轉交來的檔案開在剩下的視窗
    second, _, _ = tear_off(first, 2, "b.md")
    if second is None:
        raise SystemExit("沒有開出新視窗，後面的不用驗了")
    user32.SetCursorPos(home.x, home.y)
    user32.PostMessageW(first, WM_CLOSE, 0, 0)
    check("關第一個視窗，另一個還在", wait(lambda: readers() == [second], 5) and proc.poll() is None,
          f"{[title(h) for h in readers()]} 結束碼 {proc.poll()}")
    forward = subprocess.run([exe, str(docs["d"])], env=env, timeout=15)
    check("轉交的檔案開在剩下的視窗", forward.returncode == 0 and wait(lambda: "d.md" in title(second), 5),
          f"結束碼 {forward.returncode} {title(second)}")
    check("沒有多出視窗", readers() == [second], f"{[title(h) for h in readers()]}")
    user32.PostMessageW(second, WM_CLOSE, 0, 0)
    check("最後一個視窗關了程式就結束", wait(lambda: proc.poll() is not None, 8), f"結束碼 {proc.poll()}")
    saved = settings.read_text(encoding="utf-8")
    tabs_line = next((line for line in saved.splitlines() if line.startswith("openTabs=")), "")
    check("還原清單是最後關的那個視窗的", "b.md" in tabs_line and "d.md" in tabs_line and "a.md" not in tabs_line, tabs_line)

    # ---- 貼上
    def clipboard_text():
        """剪貼簿的文字；沒有東西回傳空字串，有東西但不是文字回傳 None。"""
        if not user32.OpenClipboard(None):
            return None
        try:
            if user32.CountClipboardFormats() == 0:
                return ""
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            locked = kernel32.GlobalLock(handle)
            text = ctypes.wstring_at(locked)
            kernel32.GlobalUnlock(handle)
            return text
        finally:
            user32.CloseClipboard()

    def set_clipboard(text):
        data = ctypes.create_unicode_buffer(text)
        handle = kernel32.GlobalAlloc(0x0002, ctypes.sizeof(data))
        ctypes.memmove(kernel32.GlobalLock(handle), data, ctypes.sizeof(data))
        kernel32.GlobalUnlock(handle)
        if not user32.OpenClipboard(None):
            return False
        user32.EmptyClipboard()
        user32.SetClipboardData(CF_UNICODETEXT, handle)
        user32.CloseClipboard()
        return True

    def paste():
        global proc
        kept = clipboard_text()
        if kept is None:
            print("略過 貼上：剪貼簿裡不是文字，不去動它")
            return
        settings.write_text("[view]\nthemeMode=dark\n", encoding="utf-8")
        proc = subprocess.Popen([exe], env=env)
        try:
            wait(lambda: len(readers()) == 1, 15)
            hwnd = readers()[0]
            pump(1.0)
            place(hwnd, 60, 60)
            bring_up(hwnd)
            click(hwnd, point(hwnd, 400, 300))
            if not set_clipboard("# 貼上的標題\n\n內文。\n"):
                print("略過 貼上：打不開剪貼簿")
                return
            ctrl, v = 0x11, 0x56
            chord(hwnd, ctrl, v)
            check("Ctrl+V 把 Markdown 貼進空白分頁", wait(lambda: "貼上的內容" in title(hwnd), 3), title(hwnd))
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            pump(1.0)
            check("關視窗先問要不要存", proc.poll() is None and readers() == [hwnd])
            chord(hwnd, 0x1B)  # Esc：取消
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            pump(0.6)
            chord(hwnd, 0x0D)  # Enter：儲存 → 系統的存檔對話框
            dialog = lambda: [h for h in own_windows(proc.pid) if "儲存貼上的 Markdown" in title(h)]
            check("選儲存會開存檔對話框", wait(lambda: bool(dialog()), 5))
            for h in dialog():
                user32.PostMessageW(h, WM_CLOSE, 0, 0)
            pump(1.0)
            check("存檔對話框取消，視窗和分頁都留著", proc.poll() is None and "貼上的內容" in title(hwnd), title(hwnd))
        finally:
            if kept:
                set_clipboard(kept)
            elif user32.OpenClipboard(None):  # 原本是空的
                user32.EmptyClipboard()
                user32.CloseClipboard()

    if use_clipboard:
        paste()
finally:
    user32.SetCursorPos(home.x, home.y)
    if proc.poll() is None:
        proc.kill()
    proc.wait()
print(f"{sum(results)}/{len(results)} 通過")
sys.exit(0 if all(results) else 1)
