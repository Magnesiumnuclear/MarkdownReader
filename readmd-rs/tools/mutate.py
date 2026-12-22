"""突變驗證：一次弄壞一處，跑對應的測試，記下哪些測試失敗，再還原。

用法：py -3.13 -X utf8 tools/mutate.py <crate 目錄> <報告檔> [只跑的編號 …]
每個突變跑完都把檔案寫回原樣，最後比對雜湊確認都還原了。跑的時候 src/ 會暫時被改壞，
這段期間不要建置或用 cargo。要改的字串必須在檔案裡剛好出現一次，程式改過就要跟著更新。
"""
import hashlib
import re
import subprocess
import sys
from pathlib import Path

CRATE = Path(sys.argv[1])
REPORT = Path(sys.argv[2])

WRAP = ["--lib", "wrap::"]
COLS = ["--lib", "layout::tests::column_widths_match_qt"]
UNIT = ["--lib", "layout::tests::"]
QT = ["--test", "layout_qt"]

MUTATIONS = [
    ("W1 全形空白算字首", "src/wrap.rs", "let word_start = prev != Some('\\u{3000}') && matches!", "let word_start = matches!", WRAP,
     ["a_hyphen_starting_a_word_sticks_to_it"]),
    ("W2 連字號後一律可斷", "src/wrap.rs", "(Class::Hyphen | Class::EnDash, Class::Alpha) => !word_start,", "(Class::Hyphen | Class::EnDash, Class::Alpha) => true,", WRAP,
     ["a_hyphen_starting_a_word_sticks_to_it"]),
    ("W3 短破折號對數字一律可斷", "src/wrap.rs", "(Class::EnDash, Class::Numeric) => word_start,", "(Class::EnDash, Class::Numeric) => true,", WRAP,
     ["a_hyphen_starting_a_word_sticks_to_it"]),
    ("W4 數字後的句點可斷", "src/wrap.rs", "!matches!(prev_class, Class::Numeric | Class::Open | Class::OpenWide)", "true", WRAP,
     ["numbers_keep_their_punctuation"]),
    ("W5 數字後的斜線可斷", "src/wrap.rs", "(Class::Close, Class::Numeric) if before == '/' => prev_class != Class::Numeric,", "(Class::Close, Class::Numeric) if before == '/' => true,", WRAP,
     ["numbers_keep_their_punctuation"]),
    ("W6 右引號後一律可斷", "src/wrap.rs", "(Class::QuoteClose, Class::Ideographic) => prev_class == Class::Space || prev.is_some_and(is_east_asian),", "(Class::QuoteClose, Class::Ideographic) => true,", WRAP,
     ["closing_quote_before_ideographs_breaks_only_after_east_asian_text"]),
    ("W7 斷行不看前一個字", "src/wrap.rs", "if i > start && can_break(i.checked_sub(2).map(|j| chars[j]), chars[i - 1], chars[i]) {", "if i > start && can_break(None, chars[i - 1], chars[i]) {", WRAP,
     ["break_after_slash_and_after_a_hyphen_inside_a_word"]),
    ("W8 斷行點判斷一律可斷", "src/wrap.rs", "    can_break(prev, chars[i - 1], chars[i])\n}", "    let _ = (prev, can_break);\n    true\n}", QT,
     ["a_hard_broken_line_keeps_the_height_of_its_whole_word"]),
    ("C1 最小寬度不進位", "src/layout.rs", "let fixed = |v: f32| (f64::from(v).ceil() * 64.0) as i64;", "let fixed = |v: f32| (f64::from(v) * 64.0) as i64;", COLS,
     ["column_widths_match_qt"]),
    ("C2 每輪平均分給所有欄", "src/layout.rs", "remaining / (columns - k as i64)", "remaining / columns", COLS,
     ["column_widths_match_qt"]),
    ("C3 欄界捨去", "src/layout.rs", "let next = (edge as f32 / 64.0).round();", "let next = (edge as f32 / 64.0).floor();", COLS,
     ["column_widths_match_qt"]),
    ("T1 對齊的欄也有框線", "src/layout.rs", "(TableKind::Data, Some(Align::Left | Align::Center | Align::Right)) => 0.0,", "(TableKind::Data, Some(Align::Left | Align::Center | Align::Right)) => 1.0,", QT,
     ["columns_with_an_alignment_have_no_borders"]),
    ("T2 內容不下移半條框線", "src/layout.rs", "row_y + pad_y + borders[c] / 2.0),", "row_y + pad_y + 0.5),", QT,
     ["columns_with_an_alignment_have_no_borders"]),
    ("H1 h6 字級不先取一位小數", "src/layout.rs", "let pt = ((self.font_pt * 0.72 * 10.0).round() / 10.0).max(1.0);", "let pt = (self.font_pt * 0.72).max(1.0);", QT,
     ["h6_size_and_margins_follow_its_point_size"]),
    ("H2 h6 的 em 用排版行高", "src/layout.rs", "f64::from(metrics.ascent.round() + metrics.descent.round())", "f64::from((metrics.ascent + metrics.descent).ceil())", QT,
     ["h6_size_and_margins_follow_its_point_size"]),
    ("K1 方塊不上移", "src/layout.rs", "let box_y = y + (first_ascent - checkbox).max(0.0);", "let box_y = y + first_ascent - checkbox;", QT,
     ["task_checkbox_is_an_inline_image_on_the_baseline"]),
    ("K2 方塊不把字往下推", "src/layout.rs", "let shift = (object - first_ascent).max(0.0);", "let shift = 0.0f32.max(0.0 * object);", QT,
     ["task_checkbox_is_an_inline_image_on_the_baseline"]),
    ("K3 方塊高度不算進第一行", "src/layout.rs", "let line_top = if index == 0 { top.max(object) } else { top };", "let line_top = top;", QT,
     ["task_checkbox_is_an_inline_image_on_the_baseline"]),
    ("K4 方塊後留 4px", "src/layout.rs", "style.leading = checkbox;", "style.leading = checkbox + 4.0;", QT,
     ["task_checkbox_is_an_inline_image_on_the_baseline"]),
    ("R1 行尾空白也算行高", "src/layout.rs", "let counted = if trailing < row.glyphs.len() { row.glyphs.len() - trailing } else { row.glyphs.len() };", "let counted = row.glyphs.len() + 0 * trailing;", QT,
     ["trailing_spaces_do_not_add_their_font_to_the_line"]),
    ("R2 硬斷的行不算整段", "src/layout.rs", "for &(last, id) in chunk.as_ref().map_or(&[][..], |(_, lasts)| lasts) {", "for &(last, id) in chunk.as_ref().map_or(&[][..], |(_, lasts)| &lasts[..0]) {", QT,
     ["a_hard_broken_line_keeps_the_height_of_its_whole_word"]),
    ("I1 圖片四捨五入不取偶", "src/layout.rs", "((logical * scale).round_ties_even().max(1.0) / scale).floor()", "((logical * scale).round().max(1.0) / scale).floor()", UNIT,
     ["images_snap_to_device_pixels_like_qt"]),
    ("I2 圖片尺寸四捨五入", "src/layout.rs", "((logical * scale).round_ties_even().max(1.0) / scale).floor()", "((logical * scale).round_ties_even().max(1.0) / scale).round()", UNIT,
     ["images_snap_to_device_pixels_like_qt"]),
    ("S1 不依文字系統切塊", "src/layout.rs", "split |= current_script.is_some_and(|s| s != script);", "split |= current_script.is_some_and(|s| s != script) && false;", UNIT,
     ["text_items_split_by_format_and_script"]),
    ("S2 不依樣式段切塊", "src/layout.rs", "let mut split = current_section.is_some_and(|s| s != section);", "let mut split = current_section.is_some_and(|s| s != section) && false;", UNIT,
     ["text_items_split_by_format_and_script"]),
    ("A1 表頭不置中", "src/layout.rs", "_ if kind == TableKind::Data && header && r == 0 => 0.5,", "_ if kind == TableKind::Data && header && r == 0 => 0.0,", QT,
     ["header_cells_without_alignment_are_centered"]),
    ("A2 多行不逐行對齊", "src/layout.rs", "let galley = if factor > 0.0 && galley.rows.len() > 1 {", "let galley = if factor > 0.0 && galley.rows.len() > 1000 {", QT,
     ["wrapped_aligned_cells_align_each_line"]),
    ("A3 行尾空白算寬度", "src/layout.rs", "let used = row.rect().width() - trailing;", "let used = row.rect().width() - 0.0 * trailing;", QT,
     ["wrapped_aligned_cells_align_each_line"]),
    ("P1 頁面標題用 Markdown 標題", "src/pages.rs", "    Block::PageTitle { level, content: Inline::plain(text) }", "    Block::Heading { level, id: String::new(), content: Inline::plain(text) }", QT,
     ["welcome_and_error_pages_match_the_original"]),
    ("P2 頁面標題邊距", "src/layout.rs", "const PAGE_TITLE_MARGIN: [(f32, f32); 2] = [(18.0, 12.0), (16.0, 12.0)];", "const PAGE_TITLE_MARGIN: [(f32, f32); 2] = [(18.0, 12.0), (18.0, 12.0)];", QT,
     ["welcome_and_error_pages_match_the_original"]),
    ("P3 mono 有底色", "src/pages.rs", "inline.push(text, Style { mono: true, ..Style::default() });", "inline.push(text, Style { code: true, ..Style::default() });", QT,
     ["welcome_and_error_pages_match_the_original"]),
    ("P4 mono 不用等寬字", "src/layout.rs", "let family = if span.code || span.mono {", "let family = if span.code {", QT,
     ["welcome_and_error_pages_match_the_original"]),
    ("B1 圓點直徑改成行距的 2.5 分之一", "src/layout.rs", "let size = metrics.line_spacing() / 3.0;", "let size = metrics.line_spacing() / 2.5;", QT,
     ["list_markers_are_placed_like_qt"]),
    ("B2 圓點不留空白寬", "src/layout.rs", "pos2(x - metrics.space - size, top)", "pos2(x - size, top)", QT,
     ["list_markers_are_placed_like_qt"]),
    ("B3 圓點在整列裡置中", "src/layout.rs", "let top = y + metrics.height() / 2.0 - size / 2.0;", "let top = y + row_height / 2.0 - size / 2.0;", QT,
     ["list_markers_are_placed_like_qt"]),
    ("B4 編號用固定 6px 間距", "src/layout.rs", "let pos = pos2(x - metrics.space - galley.size().x,", "let pos = pos2(x - 6.0 - galley.size().x,", QT,
     ["list_markers_are_placed_like_qt"]),
    ("B5 第二層改回空心圓字元", "src/layout.rs", "            Marker::Bullet(_) => {\n                let size", "            Marker::Bullet(1) => \"◦\".to_owned(),\n            Marker::Bullet(_) => {\n                let size", QT,
     ["list_markers_are_placed_like_qt"]),
]


THEME = ["--lib", "theme::"]
IPC = ["--lib", "ipc::"]
WATCH = ["--lib", "watch::"]
SEARCH = ["--lib", "search::"]
SETTINGS = ["--lib", "settings::"]
MD = ["--lib", "markdown::"]
SLUG = ["--lib", "slug::"]
MUTATIONS += [
    ("V1 登錄機碼字串結尾是反斜線加 0", "src/theme.rs", r'let key = wide(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize");', r'let key = wide(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize\0");', THEME,
     ["system_theme_matches_registry"]),
    ("V2 第一個檔案還沒排好時不算同一批", "src/ipc.rs", "(self.rendering || self.deadline", "(self.deadline", IPC,
     ["paths_during_first_render_join_the_batch"]),
    ("V3 後續檔案結束等待", "src/ipc.rs", "        if !path.is_empty() {\n            self.deadline = Some(now + config::BURST);", "        if !path.is_empty() {\n            self.start_batch(now);", IPC,
     ["paths_during_first_render_join_the_batch"]),
    ("V4 沒有 3 秒輪詢", "src/watch.rs", "|| (watching && notified_at.elapsed() >= poll)", "|| (watching && notified_at.elapsed() >= poll * 1000)", WATCH,
     ["watcher_also_notifies_periodically_without_changes"]),
    ("V5 沒有檔案也輪詢", "src/watch.rs", "let watching = !next.is_empty();", "let watching = true || next.is_empty();", WATCH,
     ["watcher_also_notifies_periodically_without_changes"]),
    ("V6 關閉搜尋時游標停在命中開頭", "src/search.rs", "char: m.start + m.len })", "char: m.start })", SEARCH,
     ["reopening_after_close_starts_after_the_current_match"]),
    ("V7 訊息沒有上限", "src/ipc.rs", "if buffer.len() > MAX_MESSAGE {", "if buffer.len() > usize::MAX - 1 {", IPC,
     ["oversized_message_is_dropped"]),
    ("V8 上限差一", "src/ipc.rs", "if buffer.len() > MAX_MESSAGE {", "if buffer.len() >= MAX_MESSAGE {", IPC,
     ["oversized_message_is_dropped"]),
    ("V9 標題列不內縮", "src/settings.rs", "let strip = [(x + 40.0) as i32, y as i32, (x + w - 40.0) as i32, (y + 30.0) as i32];", "let strip = [x as i32, y as i32, (x + w) as i32, (y + 30.0) as i32];", SETTINGS,
     ["position_is_kept_only_when_title_bar_is_on_a_monitor"]),
    ("V10 不檢查螢幕", "src/settings.rs", "on_screen(strip).then_some([x, y])", "(on_screen(strip) || true).then_some([x, y])", SETTINGS,
     ["position_is_kept_only_when_title_bar_is_on_a_monitor"]),
    ("V11 不縮空白", "src/markdown.rs", "if c != '\\n' && c != '\\u{a0}' && c.is_whitespace() {", "if c != '\\n' && c != '\\u{a0}' && c.is_whitespace() && false {", MD,
     ["whitespace_runs_collapse_like_qt"]),
    ("V12 不換行空格也縮", "src/markdown.rs", "if c != '\\n' && c != '\\u{a0}' && c.is_whitespace() {", "if c != '\\n' && c.is_whitespace() {", MD,
     ["whitespace_runs_collapse_like_qt"]),
    ("V13 換行後的空白照留", "src/markdown.rs", "None | Some(' ' | '\\n'))", "None | Some(' '))", MD,
     ["inline_html_attributes_and_anchor_text"]),
    ("V14 tab 欄位換行不歸零", "src/markdown.rs", "                out.push(c);\n                column = 0;", "                out.push(c);\n                column += 1;", MD,
     ["tabs_expand_to_four_column_stops"]),
    ("V15 tab 一律 4 格", "src/markdown.rs", "let spaces = TAB - column % TAB;", "let spaces = TAB + 0 * column;", MD,
     ["tabs_expand_to_four_column_stops"]),
    ("V16 不查實體表", "src/markdown.rs", ".binary_search_by(|(known, _)| (*known).cmp(name))", ".binary_search_by(|(known, _)| (*known).cmp(\"~\"))", MD,
     ["html_block_entities_decode_like_qt"]),
    ("V17 HTML 區塊把不換行空格縮掉", "src/markdown.rs", "if c.is_whitespace() && c != '\\u{a0}' {", "if c.is_whitespace() {", MD,
     ["html_block_entities_decode_like_qt"]),
    ("V18 每個 < 都掃到底", "src/markdown.rs", "                no_more_close = true;", "                no_more_close = false;", MD,
     ["long_html_blocks_without_closers_stay_linear"]),
    ("V19 每個 & 都掃到底", "src/markdown.rs", ".iter().take(11).position(|&b| b == b';');", ".iter().position(|&b| b == b';').filter(|&e| e <= 10);", MD,
     ["long_html_blocks_without_closers_stay_linear"]),
    ("V20 編號不去前導 0", "src/slug.rs", "digits.trim_start_matches('0').bytes()", "digits.bytes()", SLUG,
     ["counters_increment_like_python_ints"]),
    ("V21 進位錯", "src/slug.rs", "            out[i] = b'0';", "            out[i] = b'9';", SLUG,
     ["counters_increment_like_python_ints"]),
    ("V22 高亮不查快取", "src/layout.rs", "if let Some(hit) = self.highlights.0.lock().ok().and_then(|cache| cache.get(&(first_unit, dark)).cloned()) {", "if let Some(hit) = None::<Arc<Spans>> {", UNIT,
     ["code_highlighting_is_computed_once_per_theme"]),
    ("V23 快取不分主題", "src/layout.rs", "cache.get(&(first_unit, dark)).cloned()", "cache.get(&(first_unit, true)).cloned()", UNIT,
     ["code_highlighting_is_computed_once_per_theme"]),
    ("V24 硬斷段的塊位置比錯", "src/layout.rs", "if last >= end && !present.contains(&id) {", "if last == usize::MAX && !present.contains(&id) {", QT,
     ["a_hard_broken_line_keeps_the_height_of_its_whole_word"]),
    ("V25 硬斷段每列重找", "src/layout.rs", ".is_some_and(|(chunk_end, _)| *chunk_end > start)", ".is_some_and(|(chunk_end, _)| *chunk_end > start + usize::MAX / 2)", QT,
     ["a_long_unbreakable_run_lays_out_in_linear_time"]),
    ("V26 標題 id 含替代文字", "src/markdown.rs", 'id_text.replace_range(range.clone(), "");', "let _ = range;", MD,
     ["heading_ids_skip_image_alt_text"]),
    ("V28 剝括號後不扣數量", "src/autolink.rs", "            counts[i] -= 1;", "            let _ = i;", ["--lib", "autolink::"],
     ["long_runs_of_closing_parens_trim_in_linear_time"]),
    ("V29 剝括號每次重數", "src/autolink.rs", "(last == ')' && counts[0] > counts[1])", "(last == ')' && url.matches(')').count() > url.matches('(').count())", ["--lib", "autolink::"],
     ["long_runs_of_closing_parens_trim_in_linear_time"]),
    ("V27 標題中間的圖片不記位置", "src/markdown.rs", "            inline.current.push(&image.alt, style);\n            inline.alt_ranges.push(from..inline.current.text.len());", "            inline.current.push(&image.alt, style);\n            let _ = from;", MD,
     ["heading_ids_skip_image_alt_text"]),
]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


files = sorted({m[1] for m in MUTATIONS})
before = {f: digest(CRATE / f) for f in files}
lines = []
ok_all = True
ONLY = set(sys.argv[3:])
for name, rel, old, new, args, expected in MUTATIONS:
    if ONLY and name.split()[0] not in ONLY:
        continue
    path = CRATE / rel
    original = path.read_bytes()
    text = original.decode("utf-8")
    if "\r\n" in text:
        old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
    count = text.count(old)
    if count != 1:
        lines.append(f"{name}: 找不到要改的地方（{count} 處）")
        ok_all = False
        continue
    try:
        path.write_bytes(text.replace(old, new).encode("utf-8"))
        run = subprocess.run(["cargo", "test", *args], cwd=CRATE, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200)
        out = run.stdout + run.stderr
    finally:
        path.write_bytes(original)
    failed = sorted(set(re.findall(r"^test (\S+) \.\.\. FAILED", out, re.M)))
    compile_error = "error[E" in out or "could not compile" in out
    short = [f.rsplit("::", 1)[-1] for f in failed]
    caught = [e for e in expected if e in short]
    status = "抓到" if caught and not compile_error else ("編譯失敗" if compile_error else "沒抓到")
    if status != "抓到":
        ok_all = False
    lines.append(f"{name}: {status}；失敗的測試 {short}")
    print(lines[-1], flush=True)
after = {f: digest(CRATE / f) for f in files}
lines.append("檔案已還原" if after == before else f"檔案沒有還原：{[f for f in files if after[f] != before[f]]}")
lines.append("全部抓到" if ok_all else "有突變沒抓到")
REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(lines[-2], lines[-1], sep="\n")
