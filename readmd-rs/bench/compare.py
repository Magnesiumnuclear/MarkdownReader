"""原版（PyQt6）與 Rust 版的速度比較。只用 Python 標準函式庫，加上原版自己的模組。

    py -3.13 -X utf8 bench/compare.py --out <輸出資料夾> [--runs 10]

量的項目（設計見 DESIGN.md 第 5 節）：
  1. 行程內：讀檔、解析、排版（首屏／整份）、字級 +1 與換主題的重排、搜尋（附命中數）。
     原版用 bench/py_probe.py（每一項各開新行程），Rust 版用 examples/bench.rs。
  2. 冷啟動：建立行程 -> 「視窗可見、標題換成檔名、而且行程第一次閒置下來（WaitForInputIdle）」。
     沒有確認第一屏已經畫出來（沒有看畫面像素）。
  3. 轉交：已經開著一個時再開一個檔：新行程活多久，以及第一個視窗的標題換成新檔名要多久。
  4. 記憶體：開好文件、靜置之後的工作集與私有記憶體。

隔離：每次啟動都用新的暫存設定位置（MDREADER_PORTABLE_ROOT）與專屬管道名稱（MDREADER_PIPE_NAME），
不碰使用者的設定、登錄檔與正在用的閱讀器；視窗以「顯示但不搶焦點」開啟；只關閉自己啟動的行程（用 PID）。
每個啟動的行程（GUI 行程與行程內探針）都關掉 Windows 的省電節流（EcoQoS）：節流不會繼承給子行程，
所以探針直接用 python.exe 啟動，不經 py 啟動器。
兩版交錯量：冷啟動每一輪原版、Rust 各開一次；行程內逐份文件先 Rust 再原版；轉交與記憶體是三種方式依序量。
每項丟掉第一次，以最小值比較（干擾只會讓時間變長），中位數並列。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRATE = HERE.parent
REPO = CRATE.parent
PY_DIR = REPO / "dist" / "MarkdownReader-onedir"
PY_EXE = PY_DIR / "MarkdownReader.exe"
PY_OPEN = PY_DIR / "MarkdownOpen.exe"
RS_EXE = CRATE / "target" / "release" / "readmd.exe"
RS_BENCH = CRATE / "target" / "release" / "examples" / "bench.exe"
# 直接用執行這支程式的 python.exe（請用 py -3.13 執行）：經 py 啟動器的話真正的 python 是子行程，關不到節流
PYTHON = [sys.executable, "-X", "utf8"]

SYNTHETIC = ("headings", "prose", "code", "table", "mixed")
WORDS = ("內容", "粗體", "total", "說明")
TIMEOUT = 60.0
POLL = 0.002

# --- Win32 ---------------------------------------------------------------------
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)

_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_u32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
_u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u32.GetWindowThreadProcessId.restype = wintypes.DWORD
_u32.IsWindowVisible.argtypes = [wintypes.HWND]
_u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_u32.WaitForInputIdle.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_u32.WaitForInputIdle.restype = wintypes.DWORD
_k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_k32.SetProcessInformation.restype = wintypes.BOOL
_k32.GetSystemTimes.argtypes = [ctypes.POINTER(wintypes.FILETIME)] * 3


class _Throttle(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


class _MemCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t)]


_psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MemCounters), wintypes.DWORD]


def no_throttle(proc: subprocess.Popen) -> None:
    """ProcessPowerThrottling：Version 1、ControlMask EXECUTION_SPEED、StateMask 0 = 永不節流。"""
    state = _Throttle(1, 0x1, 0x0)
    _k32.SetProcessInformation(int(proc._handle), 4, ctypes.byref(state), ctypes.sizeof(state))


def run_probe(args: list[str], env: dict | None = None, timeout: float = 3600) -> tuple[str, str]:
    """跑一個行程內探針：關掉節流、等它結束，回傳 (stdout, stderr)。"""
    proc = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace")
    no_throttle(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
    return out, err


def busy_processes(seconds: float = 3.0) -> list[str]:
    """這幾秒內最占 CPU 的 5 個行程（名稱與占整機的百分比），記錄量測時的干擾。"""
    script = (
        "$a = Get-Process | Select-Object Id, ProcessName, CPU; Start-Sleep -Milliseconds " + str(int(seconds * 1000)) + "; "
        "$n = [Environment]::ProcessorCount; "
        "Get-Process | ForEach-Object { $p = $_; $o = $a | Where-Object Id -eq $p.Id; "
        "if ($o -and $p.CPU -and $o.CPU) { '{0:N1} {1}' -f (($p.CPU - $o.CPU) / " + str(seconds) + " / $n * 100), $p.ProcessName } } "
        "| Sort-Object { [double]($_ -split ' ')[0] } -Descending | Select-Object -First 5")
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True,
                              encoding="mbcs", errors="replace", timeout=60)
        return [line.strip() for line in (done.stdout or "").splitlines() if line.strip()]
    except (OSError, subprocess.TimeoutExpired):
        return []


def titles_of(pid: int) -> list[str]:
    """這個行程的可見頂層視窗標題。"""
    found: list[str] = []
    buffer = ctypes.create_unicode_buffer(512)

    def visit(hwnd, _lparam):
        owner = wintypes.DWORD()
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and _u32.IsWindowVisible(hwnd):
            _u32.GetWindowTextW(hwnd, buffer, len(buffer))
            found.append(buffer.value)
        return True

    _u32.EnumWindows(_WNDENUMPROC(visit), 0)
    return found


def is_idle(proc: subprocess.Popen) -> bool:
    return _u32.WaitForInputIdle(int(proc._handle), 0) == 0


def memory_of(proc: subprocess.Popen) -> tuple[int, int]:
    counters = _MemCounters()
    counters.cb = ctypes.sizeof(counters)
    _psapi.GetProcessMemoryInfo(int(proc._handle), ctypes.byref(counters), counters.cb)
    return counters.WorkingSetSize, counters.PrivateUsage


def cpu_busy(seconds: float = 2.0) -> float:
    """整台機器在這段時間的 CPU 使用率（%）。"""
    def sample():
        idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        _k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        value = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime  # noqa: E731
        return value(idle), value(kernel) + value(user)
    idle0, total0 = sample()
    time.sleep(seconds)
    idle1, total1 = sample()
    total = total1 - total0
    return round(100.0 * (1 - (idle1 - idle0) / total), 1) if total else 0.0


# --- 啟動與關閉 ----------------------------------------------------------------
class Launcher:
    """開 GUI 行程：專屬設定位置與管道、顯示但不搶焦點、關掉節流；只關自己開的。"""

    def __init__(self, work: Path):
        self.work = work
        self.count = 0
        self.alive: list[subprocess.Popen] = []

    def env(self, tag: str) -> tuple[dict, str]:
        self.count += 1
        root = self.work / "roots" / f"{tag}-{self.count:04d}"
        root.mkdir(parents=True)
        pipe = f"readmd-bench-{os.getpid()}-{tag}-{self.count}"
        env = dict(os.environ, MDREADER_PORTABLE_ROOT=str(root), MDREADER_PIPE_NAME=pipe)
        return env, pipe

    def spawn(self, exe: Path, args: list[str], env: dict) -> subprocess.Popen:
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 4  # SW_SHOWNOACTIVATE
        proc = subprocess.Popen([str(exe), *args], env=env, startupinfo=info,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        no_throttle(proc)
        self.alive.append(proc)
        return proc

    def close(self, proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            proc.kill()  # TerminateProcess，只針對這個 PID
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            pass
        if proc in self.alive:
            self.alive.remove(proc)

    def close_all(self) -> None:
        for proc in list(self.alive):
            self.close(proc)


def wait_ready(proc: subprocess.Popen, name: str, start: float) -> float | None:
    """等到標題含 name 的視窗可見、而且行程閒置過一次；回傳從 start 起算的秒數。"""
    titled = idle = None
    while time.perf_counter() - start < TIMEOUT:
        now = time.perf_counter()
        if idle is None and is_idle(proc):
            idle = now
        if titled is None and any(name in t for t in titles_of(proc.pid)):
            titled = now
        if titled is not None and idle is not None:
            return max(titled, idle) - start
        if proc.poll() is not None:
            return None
        time.sleep(POLL)
    return None


# --- 量測 ----------------------------------------------------------------------
def summary(samples: list[float]) -> dict:
    samples = [s for s in samples if s is not None]
    if not samples:
        return {"min": None, "median": None, "runs": 0}
    return {"min": round(min(samples), 3), "median": round(statistics.median(samples), 3), "runs": len(samples)}


def cold_start(launcher: Launcher, app: str, exe: Path, doc: Path, runs: int) -> list[float]:
    samples = []
    for index in range(runs + 1):
        env, _pipe = launcher.env(f"cold-{app}-{doc.stem}")
        start = time.perf_counter()
        proc = launcher.spawn(exe, [str(doc)], env)
        took = wait_ready(proc, doc.name, start)
        launcher.close(proc)
        if index > 0:
            samples.append(None if took is None else round(took * 1000, 1))
        time.sleep(0.3)
    return samples


def cold_start_pair(launcher: Launcher, doc: Path, runs: int) -> dict:
    """兩版交錯：每一輪原版、Rust 各開一次（輪流先後），各丟掉第一輪。"""
    apps = [("original", "py", PY_EXE), ("rust", "rs", RS_EXE)]
    samples: dict = {name: [] for name, _, _ in apps}
    for index in range(runs + 1):
        for name, tag, exe in (apps if index % 2 == 0 else apps[::-1]):
            env, _pipe = launcher.env(f"cold-{tag}-{doc.stem}")
            start = time.perf_counter()
            proc = launcher.spawn(exe, [str(doc)], env)
            took = wait_ready(proc, doc.name, start)
            launcher.close(proc)
            if index > 0:
                samples[name].append(None if took is None else round(took * 1000, 1))
            time.sleep(0.3)
    return samples


def handoff(launcher: Launcher, app: str, first_exe: Path, second_exe: Path, first_doc: Path,
            docs: list[Path]) -> dict:
    env, _pipe = launcher.env(f"handoff-{app}")
    start = time.perf_counter()
    first = launcher.spawn(first_exe, [str(first_doc)], env)
    if wait_ready(first, first_doc.name, start) is None:
        launcher.close(first)
        return {"error": "第一個實例沒有就緒"}
    time.sleep(1.0)
    lifetimes, titles = [], []
    for index, doc in enumerate(docs):
        start = time.perf_counter()
        second = launcher.spawn(second_exe, [str(doc)], env)
        exited = titled = None
        while time.perf_counter() - start < TIMEOUT and (exited is None or titled is None):
            now = time.perf_counter()
            if exited is None and second.poll() is not None:
                exited = now - start
            if titled is None and any(doc.name in t for t in titles_of(first.pid)):
                titled = now - start
            time.sleep(POLL)
        launcher.close(second)
        if index > 0:
            lifetimes.append(None if exited is None else round(exited * 1000, 1))
            titles.append(None if titled is None else round(titled * 1000, 1))
        time.sleep(0.5)
    launcher.close(first)
    return {"second_process_ms": lifetimes, "title_ms": titles}


def memory(launcher: Launcher, app: str, exe: Path, doc: Path, runs: int = 3) -> dict:
    working, private = [], []
    for _ in range(runs):
        env, _pipe = launcher.env(f"mem-{app}-{doc.stem}")
        start = time.perf_counter()
        proc = launcher.spawn(exe, [str(doc)], env)
        if wait_ready(proc, doc.name, start) is not None:
            time.sleep(3.0)
            ws, pv = memory_of(proc)
            working.append(round(ws / 2**20, 1))
            private.append(round(pv / 2**20, 1))
        launcher.close(proc)
        time.sleep(0.3)
    return {"working_set_mb": working, "private_mb": private}


def rust_inprocess(docs: list[Path], runs: int) -> dict:
    out, err = run_probe([str(RS_BENCH), str(runs), ",".join(WORDS), *map(str, docs)], timeout=1800)
    if not out.strip():
        raise RuntimeError(f"bench.exe 沒有輸出：{err[-500:]}")
    results = {}
    for line in out.splitlines():
        record = json.loads(line)
        if "doc" in record:
            results[record.pop("doc")] = record
        else:
            results["_startup"] = record
    # 新行程第一次上色：app 冷啟動先畫沒上色的程式碼，顏色大約晚這麼久才出現（第一塊、全部）
    for doc in docs:
        firsts, alls = [], []
        for _ in range(5):
            out, _err = run_probe([str(RS_BENCH), "0", "", str(doc)], timeout=1800)
            first, everything = json.loads(out.splitlines()[0])["cold_color_ms"]
            firsts.append(first)
            alls.append(everything)
        results.get(doc.stem, {}).update({"cold_color_first": firsts, "cold_color_all": alls})
    return results


def python_inprocess(launcher: Launcher, docs: list[Path], runs: int, log) -> dict:
    results: dict = {}
    for doc in docs:
        record: dict = {}
        for metric in ("md", "sethtml", "viewer"):
            env, _pipe = launcher.env(f"probe-{metric}-{doc.stem}")
            args = [*PYTHON, str(HERE / "py_probe.py"), str(REPO), metric, str(doc), str(runs), ",".join(WORDS)]
            stdout, stderr = run_probe(args, env=env)
            line = next((l for l in reversed(stdout.splitlines()) if l.startswith("{")), None)
            if line is None:
                record[f"{metric}_error"] = (stderr or stdout)[-500:]
                continue
            data = json.loads(line)
            data.pop("doc", None)
            if metric == "sethtml":
                data["sethtml_height"] = data.pop("height")
            record.update(data)
        results[doc.stem] = record
        log(f"  原版行程內 {doc.stem} 完成")
    return results


# --- 準備 ----------------------------------------------------------------------
def build_docs(data: Path) -> list[Path]:
    sys.path.insert(0, str(REPO / "tools"))
    sys.path.insert(0, str(REPO))
    import benchmark_render  # 原版的基準測試：只取它產生合成文件的函式

    data.mkdir(parents=True, exist_ok=True)
    docs = benchmark_render.build_documents()
    paths = [data / "sample.md"]
    shutil.copyfile(REPO / "sample.md", paths[0])
    for name in SYNTHETIC:
        path = data / f"{name}.md"
        path.write_text(docs[name], encoding="utf-8", newline="\n")
        paths.append(path)
    readme = data / "readme.md"
    readme.write_text(benchmark_render.profile_source(), encoding="utf-8", newline="\n")
    paths.append(readme)
    return paths


def handoff_docs(data: Path, tag: str, count: int) -> list[Path]:
    folder = data / "handoff"
    folder.mkdir(parents=True, exist_ok=True)
    text = (REPO / "sample.md").read_text(encoding="utf-8")
    paths = []
    for index in range(count):
        path = folder / f"h{index:02d}-{tag}.md"
        path.write_text(text, encoding="utf-8", newline="\n")
        paths.append(path)
    return paths


def machine() -> dict:
    def run(args):
        try:
            # 系統指令用主控台的字碼頁輸出（cp950），不是 UTF-8
            done = subprocess.run(args, capture_output=True, encoding="mbcs", errors="replace", timeout=30)
            return (done.stdout or "").strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""
    cpu = run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"])
    ram = run(["powershell", "-NoProfile", "-Command",
               "[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)"])
    plan = run(["powercfg", "/getactivescheme"])
    return {"cpu": cpu, "ram_gb": ram, "os": platform.platform(), "power_plan": plan,
            "cpu_busy_before_percent": cpu_busy(), "busy_processes_before": busy_processes()}


def describe_binary(path: Path) -> dict:
    stat = path.stat()
    return {"path": str(path), "bytes": stat.st_size,
            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--only", default="", help="只跑這些段落（逗號分隔）：inprocess,cold,handoff,memory")
    parser.add_argument("--docs", default="", help="只用這些文件（逗號分隔的檔名主幹，試跑用）")
    args = parser.parse_args()
    only = set(filter(None, args.only.split(",")))
    want = lambda part: not only or part in only  # noqa: E731

    for path in (PY_EXE, PY_OPEN, RS_EXE, RS_BENCH):
        if not path.exists():
            raise SystemExit(f"找不到 {path}")
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    work = out / "work"
    log_file = (out / "progress.log").open("a", encoding="utf-8")

    def log(message: str) -> None:
        line = f"{datetime.now():%H:%M:%S} {message}"
        print(line, flush=True)
        log_file.write(line + "\n")
        log_file.flush()

    results_path = out / "results.json"
    results = json.loads(results_path.read_text(encoding="utf-8")) if results_path.exists() else {}
    results.setdefault("machine", machine())
    results["binaries"] = {name: describe_binary(path) for name, path in
                           (("original", PY_EXE), ("forwarder", PY_OPEN), ("rust", RS_EXE))}
    results["runs"] = args.runs
    log(f"開始；機器 CPU 使用率 {results['machine']['cpu_busy_before_percent']}%")

    docs = build_docs(out / "data")
    if args.docs:
        keep = set(args.docs.split(","))
        docs = [d for d in docs if d.stem in keep or d.stem == "sample"]
    launcher = Launcher(work)

    def save() -> None:
        results_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    try:
        if want("inprocess"):
            # 逐份文件交錯：先 Rust（一個行程）再原版（每項一個新行程）
            results["rust_inprocess"], results["python_inprocess"] = {}, {}
            for doc in docs:
                results["rust_inprocess"].update(rust_inprocess([doc], args.runs))
                results["python_inprocess"].update(python_inprocess(launcher, [doc], args.runs, log))
                save()
            log("行程內完成")
        if want("cold"):
            cold: dict = {}
            for doc in docs:
                if doc.stem == "readme":
                    continue
                cold[doc.stem] = cold_start_pair(launcher, doc, args.runs)
                log(f"冷啟動 {doc.stem}：原版 {summary(cold[doc.stem]['original'])}，"
                    f"Rust {summary(cold[doc.stem]['rust'])}")
                results["cold_start_ms"] = cold
                save()
        if want("handoff"):
            count = args.runs + 1
            results["handoff"] = {
                "original_direct": handoff(launcher, "pyd", PY_EXE, PY_EXE, docs[0],
                                           handoff_docs(out / "data", "pyd", count)),
                "original_forwarder": handoff(launcher, "pyf", PY_EXE, PY_OPEN, docs[0],
                                              handoff_docs(out / "data", "pyf", count)),
                "rust_direct": handoff(launcher, "rs", RS_EXE, RS_EXE, docs[0],
                                       handoff_docs(out / "data", "rs", count)),
            }
            log("轉交完成")
            save()
        if want("memory"):
            mem: dict = {}
            for doc in [d for d in docs if d.stem in ("sample", "headings", "prose")]:
                mem[doc.stem] = {"original": memory(launcher, "py", PY_EXE, doc),
                                 "rust": memory(launcher, "rs", RS_EXE, doc)}
            results["memory"] = mem
            log("記憶體完成")
            save()
    finally:
        launcher.close_all()
        results["machine"]["cpu_busy_after_percent"] = cpu_busy()
        results["machine"]["busy_processes_after"] = busy_processes()
        save()
        log("結束")
    return 0


if __name__ == "__main__":
    sys.exit(main())
