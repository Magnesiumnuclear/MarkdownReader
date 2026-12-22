#!/bin/sh
# Compare the Rust layout against the original (Qt) layout for several files and settings.
# Usage: sh tools/cmp_many.sh <out_dir> <width> <font_pt> <line_height> <file.md>...
out="$1"; w="$2"; pt="$3"; lh="$4"; shift 4
repo="$(cd .. && (pwd -W 2>/dev/null || pwd))"
mkdir -p "$out"
# The original draws some images in device pixels; lay out the Rust side at the same scale.
ppp=$(py -3.13 -c "import sys; from PyQt6.QtWidgets import QApplication; a = QApplication(sys.argv); print(a.primaryScreen().devicePixelRatio())")
for f in "$@"; do
  name=$(basename "$f" .md)
  py -3.13 -X utf8 tools/qtblocks.py "$repo" "$f" "$w" "$pt" "$lh" > "$out/qt_$name.txt" 2>&1
  DUMP_PPP="$ppp" cargo run -q --example dump_layout -- "$f" "$w" "$pt" "$lh" > "$out/rs_$name.txt" 2>&1
  py -3.13 -X utf8 tools/cmp_layout.py "$out/qt_$name.txt" "$out/rs_$name.txt" > "$out/cmp_$name.txt" 2>&1
  off=$(awk 'NR>2 && !/matched/ { k = ($NF == "<--") ? 1 : 0; d = $(NF-3-k); if (d+0 >= 0.3 || d+0 <= -0.3) n++ } END {print n+0}' "$out/cmp_$name.txt")
  echo "$name: qt [$(head -1 "$out/qt_$name.txt")] rs [$(head -1 "$out/rs_$name.txt")] $(grep matched "$out/cmp_$name.txt") off>=0.3: $off"
done
