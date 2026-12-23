"""把 compare.py 的 results.json 轉成 RESULTS.md 用的 Markdown 表格。

用法：py -3.13 -X utf8 bench/tables.py <results.json> <輸出.md>
每格「最小／中位數」，倍數用最小值（原版 ÷ Rust）。
"""
import json
import statistics
import sys
from pathlib import Path

data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
out: list[str] = []


def clean(values):
    return [v for v in (values or []) if v is not None]


def stat(values):
    values = clean(values)
    if not values:
        return None
    return min(values), statistics.median(values)


def cell(values, digits=1):
    s = stat(values)
    if s is None:
        return "—"
    return f"{s[0]:.{digits}f}／{s[1]:.{digits}f}"


def ratio(a, b):
    sa, sb = stat(a), stat(b)
    if not sa or not sb or sb[0] <= 0:
        return "—"
    return f"{sa[0] / sb[0]:.1f}×"


def add(values_list):
    """同一個行程裡逐次取樣的幾段逐次相加（同一次的讀檔＋解析＋排版）。長度不一時取最短。"""
    lists = [clean(v) for v in values_list]
    n = min(len(v) for v in lists)
    return [sum(v[i] for v in lists) for i in range(n)]


def min_sum(values_list):
    """各自在不同行程取樣的幾段：最小值相加（比真的一次做完的最小值小或相等）。"""
    mins = [stat(v) for v in values_list]
    if any(m is None for m in mins):
        return None
    return sum(m[0] for m in mins)


m = data.get("machine", {})
out.append(f"- CPU：{m.get('cpu')}；記憶體 {m.get('ram_gb')} GB；{m.get('os')}")
out.append(f"- 電源計畫：{m.get('power_plan')}")
out.append(f"- 量之前 CPU 忙碌 {m.get('cpu_busy_before_percent')}%，量完 {m.get('cpu_busy_after_percent')}%；每項 {data.get('runs')} 次")
for when, key in (("量之前", "busy_processes_before"), ("量完", "busy_processes_after")):
    if m.get(key):
        out.append(f"- {when}最占 CPU 的行程（3 秒內占整機的 %）：{'、'.join(m[key])}")
for key, b in data.get("binaries", {}).items():
    out.append(f"- {key}：`{b.get('path')}`，{b.get('bytes'):,} bytes，{b.get('modified')}")
out.append("")

cold = data.get("cold_start_ms", {})
if cold:
    out.append("### 冷啟動（ms，最小／中位數）")
    out.append("")
    out.append("| 文件 | 原版 | Rust | 原版 ÷ Rust |")
    out.append("|---|---|---|---|")
    for doc, v in cold.items():
        out.append(f"| {doc} | {cell(v['original'])} | {cell(v['rust'])} | {ratio(v['original'], v['rust'])} |")
    out.append("")

handoff = data.get("handoff", {})
if handoff:
    out.append("### 轉交（ms，最小／中位數）")
    out.append("")
    out.append("| 方式 | 第二個行程活多久 | 第一個視窗標題換成新檔名 |")
    out.append("|---|---|---|")
    names = {"original_direct": "原版：直接開本體", "original_forwarder": "原版：經 C++ 轉交器", "rust_direct": "Rust：直接開本體"}
    for key, v in handoff.items():
        if "error" in v:
            out.append(f"| {names.get(key, key)} | {v['error']} | |")
            continue
        out.append(f"| {names.get(key, key)} | {cell(v['second_process_ms'])} | {cell(v['title_ms'])} |")
    out.append("")

rs = data.get("rust_inprocess", {})
py = data.get("python_inprocess", {})
docs = [d for d in rs if not d.startswith("_")]
if docs:
    out.append(f"Rust 載入語法集：{rs.get('_startup', {}).get('syntax_load_ms')} ms")
    out += ["", "### Rust 冷啟動後的程式碼上色（在背景，ms，最小／中位數）", "", "| 文件 | 第一塊 | 全部 |", "|---|---|---|"]
    for name, record in rs.items():
        if any(clean(record.get("cold_color_all"))):
            out.append(f"| {name} | {cell(record['cold_color_first'])} | {cell(record['cold_color_all'])} |")
    out.append("")
    out.append("### 行程內：開檔（ms，最小／中位數）")
    out.append("")
    out.append("| 文件 | 大小 | 原版首屏 | Rust 首屏 | 比 | 原版整份 | Rust 整份 | 比 | 高度 原版閱讀器／原版一次 setHtml／Rust |")
    out.append("|---|---|---|---|---|---|---|---|---|")
    for doc in docs:
        r, p = rs[doc], py.get(doc, {})
        r_first = add([r.get("read"), r.get("parse"), r.get("layout_first")])
        r_full = add([r.get("read"), r.get("parse"), r.get("layout_full")])
        out.append(
            f"| {doc} | {r.get('bytes', 0) / 1024:.0f} KB | {cell(p.get('open_first'))} | {cell(r_first)} | {ratio(p.get('open_first'), r_first)} "
            f"| {cell(p.get('open_full'))} | {cell(r_full)} | {ratio(p.get('open_full'), r_full)} "
            f"| {p.get('height', '—')}／{p.get('sethtml_height', '—')}／{r.get('height', '—')} |")
    out.append("")
    out.append("### 行程內：分段（ms，最小／中位數）")
    out.append("")
    out.append("| 文件 | 讀檔 原版 | 讀檔 Rust | 轉換 原版（→HTML） | 解析 Rust（→區塊） | 整份排版 原版（一次 setHtml） | 整份排版 Rust | 三段相加 原版 | 三段相加 Rust | 比 |")
    out.append("|---|---|---|---|---|---|---|---|---|---|")
    for doc in docs:
        r, p = rs[doc], py.get(doc, {})
        p_sum = min_sum([p.get("read"), p.get("md"), p.get("sethtml")])
        r_sum = add([r.get("read"), r.get("parse"), r.get("layout_full")])
        r_min = stat(r_sum)
        both = f"{p_sum / r_min[0]:.1f}×" if p_sum is not None and r_min and r_min[0] > 0 else "—"
        out.append(f"| {doc} | {cell(p.get('read'), 2)} | {cell(r.get('read'), 2)} | {cell(p.get('md'))} | {cell(r.get('parse'))} "
                   f"| {cell(p.get('sethtml'))} | {cell(r.get('layout_full'))} "
                   f"| {'—' if p_sum is None else f'{p_sum:.1f}'} | {cell(r_sum)} | {both} |")
    out.append("")
    for key, title in (("font", "改字級後重排"), ("theme", "換主題後重排")):
        out.append(f"### 行程內：{title}（ms，最小／中位數）")
        out.append("")
        out.append("| 文件 | 原版首屏 | Rust 首屏 | 比 | 原版整份 | Rust 整份 | 比 |")
        out.append("|---|---|---|---|---|---|---|")
        for doc in docs:
            r, p = rs[doc], py.get(doc, {})
            a, b = p.get(f"{key}_first"), r.get(f"{key}_first")
            c, d = p.get(f"{key}_full"), r.get(f"{key}_full")
            out.append(f"| {doc} | {cell(a)} | {cell(b)} | {ratio(a, b)} | {cell(c)} | {cell(d)} | {ratio(c, d)} |")
        out.append("")
    out.append("### 行程內：搜尋（ms，最小／中位數）")
    out.append("")
    out.append("| 文件 | 詞 | 命中 | 原版比對 | Rust 比對 | 比 | 原版整個流程 |")
    out.append("|---|---|---|---|---|---|---|")
    words = sorted({k[len("search_"):] for d in docs for k in rs[d] if k.startswith("search_")})
    mismatched = []
    for doc in docs:
        r, p = rs[doc], py.get(doc, {})
        for w in words:
            ph, rh = p.get("hits", {}).get(w), r.get("hits", {}).get(w)
            if ph != rh:
                mismatched.append(f"{doc}「{w}」原版 {ph}、Rust {rh}")
            core, mine = p.get(f"searchcore_{w}"), r.get(f"search_{w}")
            out.append(f"| {doc} | {w} | {rh} | {cell(core, 2)} | {cell(mine, 3)} | {ratio(core, mine)} | {cell(p.get(f'search_{w}'), 2)} |")
    out.append("")
    out.append("命中數不一致：" + ("；".join(mismatched) if mismatched else "無"))
    out.append("")

mem = data.get("memory", {})
if mem:
    out.append("### 記憶體（MB，開好文件靜置 3 秒後，3 次的最小／中位數）")
    out.append("")
    out.append("| 文件 | 工作集 原版 | 工作集 Rust | 私有 原版 | 私有 Rust |")
    out.append("|---|---|---|---|---|")
    for doc, v in mem.items():
        o, r = v["original"], v["rust"]
        out.append(f"| {doc} | {cell(o['working_set_mb'])} | {cell(r['working_set_mb'])} | {cell(o['private_mb'])} | {cell(r['private_mb'])} |")
    out.append("")

Path(sys.argv[2]).write_text("\n".join(out) + "\n", encoding="utf-8")
print(f"寫好 {sys.argv[2]}，{len(out)} 行")
