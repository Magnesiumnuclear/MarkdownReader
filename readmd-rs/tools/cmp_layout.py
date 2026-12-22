"""Pair Qt block dump and Rust layout dump by text, print y positions and gap deltas.

Usage: py -3.13 -X utf8 cmp_layout.py qt_dump.txt rs_dump.txt
"""
import re
import sys

qt_re = re.compile(r"^\s*\d+ y=\s*([\d.]+) h=\s*([\d.]+).* '(.*)'$")
rs_re = re.compile(r'^text y=\s*([\d.]+) h=\s*([\d.]+) x=\s*([\d.-]+) rows=.* "(.*)"$')


def key(text):
    text = text.replace("\ufffc", "").replace('\\"', '"').strip()
    return text[:8]


qt = []
for line in open(sys.argv[1], encoding="utf-8"):
    m = qt_re.match(line)
    if m and key(m.group(3)):
        qt.append((float(m.group(1)), float(m.group(2)), key(m.group(3))))
rs = []
for line in open(sys.argv[2], encoding="utf-8"):
    m = rs_re.match(line)
    if m and key(m.group(4)) and len(m.group(4)) > 2:
        rs.append((float(m.group(1)), float(m.group(2)), key(m.group(4))))

# greedy in-order matching
j = 0
pairs = []
for qy, qh, k in qt:
    for jj in range(j, min(j + 6, len(rs))):
        if rs[jj][2] == k:
            pairs.append((k, qy, rs[jj][0], qh, rs[jj][1]))
            j = jj + 1
            break
prev = None
print(f"{'text':10s} {'qt_y':>8s} {'rs_y':>8s} {'diff':>7s} {'qt_gap':>7s} {'rs_gap':>7s} {'gapΔ':>6s}")
for k, qy, ry, qh, rh in pairs:
    if prev:
        qg, rg = qy - prev[1], ry - prev[2]
        flag = "  <--" if abs(qg - rg) > 2.5 else ""
        print(f"{k:10s} {qy:8.1f} {ry:8.1f} {ry - qy:7.1f} {qg:7.1f} {rg:7.1f} {rg - qg:6.1f}{flag}")
    else:
        print(f"{k:10s} {qy:8.1f} {ry:8.1f} {ry - qy:7.1f}")
    prev = (k, qy, ry)
print(f"matched {len(pairs)} of qt {len(qt)} / rs {len(rs)}")
