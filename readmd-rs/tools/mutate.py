"""突變驗證：一次弄壞一處，跑對應的測試，看有沒有測試抓到。

用法：py -3.13 -X utf8 tools/mutate.py <crate 目錄> <報告檔> [只跑的編號 …]
在 target/mutants/ 的複本裡平行跑，不會動到 src/。第一次要各自建置相依套件，之後就快。
要改的字串不管空白與換行，但必須在檔案裡剛好出現一次；程式改過就要跟著更新。
"""
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

CRATE = Path(sys.argv[1])
REPORT = Path(sys.argv[2])
ONLY = set(sys.argv[3:])
WORKERS = 5

WRAP = ["--lib", "wrap::"]
COLS = ["--lib", "layout::tests::column_widths_match_qt"]
UNIT = ["--lib", "layout::tests::"]
QT = ["--test", "layout_qt"]
TITLE = ["--lib", "title_bar::"]
ICONS = ["--lib", "icons::"]
SPACED = ["--lib", "spaced_paths::"]
APP = ["--lib", "app::tests::"]
TABS = ["--lib", "tabs::"]
WIN32 = ["--lib", "win32::"]
DIALOG = ["--lib", "link_dialog::"]
POSH = ["--lib", "powershell"]
DRAG = ["--lib", "drag::tests::"]
SAVE = ["--lib", "save_dialog::"]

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
    ("W7 斷行不看前一個字", "src/wrap.rs", "if i >= at_least && can_break(i.checked_sub(2).map(|j| chars[j]), chars[i - 1], chars[i]) {", "if i >= at_least && can_break(None, chars[i - 1], chars[i]) {", WRAP,
     ["break_after_slash_and_after_a_hyphen_inside_a_word"]),
    ("Z1 開頭的空白後面可以斷", "src/wrap.rs", "if i >= at_least && can_break(i.checked_sub(2)", "if i > start && can_break(i.checked_sub(2)", WRAP,
     ["leading_spaces_never_get_a_line_of_their_own"]),
    ("Z2 空白剛好放滿就自己一行", "src/wrap.rs", "right[text - 1] - origin <= width", "right[text - 1] - origin < width", WRAP,
     ["leading_spaces_never_get_a_line_of_their_own"]),
    ("Z3 硬斷時不管開頭的空白", "src/wrap.rs", "next.map(|at: usize| at.max(at_least))", "next.map(|at: usize| at)", WRAP,
     ["leading_spaces_never_get_a_line_of_their_own"]),
    ("Z4 斷在整段結尾之後", "src/wrap.rs", "if at >= chars.len() {\n            return found;\n        }", "", WRAP,
     ["leading_spaces_never_get_a_line_of_their_own"]),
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
    ('Y1 不數括號', 'src/powershell.rs', "'(' => {\n                self.states.push(State::Parenthesis);", "'(' => {", POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y2 縮排的註解也認段落名稱', 'src/powershell.rs', 'if line_start && self.at >= self.checked_help', 'if (line_start || true) && self.at >= self.checked_help', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y3 每行重掃 #', 'src/powershell.rs', 'self.checked_help = self.at + marks;', '', POSH,
     ['long_hostile_input_stays_linear']),
    ('Y4 每個 [ 重掃', 'src/powershell.rs', 'self.checked_type = self.at + 1 + len;', '', POSH,
     ['long_hostile_input_stays_linear']),
    ("Y5 每個 @' 重找結尾", 'src/powershell.rs', 'None => self.no_here_string_end = true,', 'None => self.take(1, Kind::Plain),', POSH,
     ['long_hostile_input_stays_linear']),
    ('Y6 區塊註解不分段落名稱', 'src/powershell.rs', '} else if let Some(section) = help_section(rest) {\n            self.take(section, Kind::Doc);', '} else if let Some(section) = help_section(rest) {\n            self.take(section, Kind::Comment);', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y7 區塊註解只停在句點', 'src/powershell.rs', "|c| !matches!(c, '#' | '.')", "|c| !matches!(c, '.')", POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y8 here-string 吃掉開頭的換行', 'src/powershell.rs', '// 換行留給 `here_string`：空的內容只有一個換行\n                self.take(2, Kind::Str);', 'self.take(3, Kind::Str);', POSH,
     ['unfinished_pieces_do_not_swallow_what_they_should_not']),
    ('Y9 單引號 here-string 不必在行首收尾', 'src/powershell.rs', 'match rest.find("\\n\'@") {\n                    Some(end) => self.take(end + 3, Kind::Str),', 'match rest.find(" \'@") {\n                    Some(end) => self.take(end + 3, Kind::Str),', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y10 here-string 裡不看 $(', 'src/powershell.rs', '} else if rest.starts_with("$(") {', '} else if false {', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y11 字串裡不看 $(', 'src/powershell.rs', "b'$' if second == Some('(') => self.subexpression(),", '', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y12 每個反引號都是跳脫', 'src/powershell.rs', 'b\'`\' if second.is_some_and(|c| "0abfnrtv\'\\"$`".contains(c.to_ascii_lowercase())) => {', "b'`' if second.is_some() => {", POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y13 字串外的反引號不跳脫', 'src/powershell.rs', '\'`\' if matches!(second, Some(\'\\\'\' | \'"\' | \'$\' | \'@\' | \'-\')) => {', "'`' if false => {", POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y14 沒收尾的單引號吃到底', 'src/powershell.rs', 'Some(end) => self.take(end + 2, Kind::Str),\n                None => self.take(1, Kind::Plain),', 'Some(end) => self.take(end + 2, Kind::Str),\n                None => self.take(rest.len(), Kind::Str),', POSH,
     ['unfinished_pieces_do_not_swallow_what_they_should_not']),
    ('Y15 local 也算變數範圍', 'src/powershell.rs', 'among(name, &["global", "script", "private", "env"])', 'among(name, &["global", "script", "private", "env", "local"])', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y16 @@ 不算開頭', 'src/powershell.rs', 'let sign = if text.starts_with("@@") { 2 } else { 1 };', 'let sign = 1;', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y17 分大小寫', 'src/powershell.rs', 'known.eq_ignore_ascii_case(name)', '*known == name', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y18 global: 不算關鍵字', 'src/powershell.rs', 'if among(name, &["global", "local"])', 'if among(name, &["local"])', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y19 名詞不看開頭', 'src/powershell.rs', '&& noun.starts_with(starts_name)', '&& !noun.is_empty()', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y20 別名後面不必空白', 'src/powershell.rs', 'if among(name, ALIASES) && after.starts_with(char::is_whitespace) {', 'if among(name, ALIASES) {', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y21 型別到第一個 ]', 'src/powershell.rs', "inside[..len].rfind(']')", "inside[..len].find(']')", POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y22 運算子只比開頭', 'src/powershell.rs', 'let kind = if among(name, OPERATORS) {', 'let kind = if OPERATORS.iter().any(|o| name.starts_with(o)) {', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y23 % 緊接文字是關鍵字', 'src/powershell.rs', "'[' => self.type_name(rest),", "'[' => self.type_name(rest),\n            '%' if second.is_some_and(is_word) => self.take(1, Kind::Keyword),", POSH,
     ['unfinished_pieces_do_not_swallow_what_they_should_not']),
    ('Y24 相鄰同類不看種類就併', 'src/powershell.rs', 'Some((last, previous)) if *previous == kind => last.end = range.end,', 'Some((last, _)) => last.end = range.end,', POSH,
     ['every_character_gets_the_class_pygments_gives_it']),
    ('Y25 名稱分大小寫', 'src/highlight.rs', 'name.eq_ignore_ascii_case(lang)', '*name == lang', POSH,
     ['powershell_is_known_by_every_name_pygments_has']),
    ('Y26 變數用一般文字的顏色', 'src/highlight.rs', 'Kind::Variable => "entity.other.attribute-name",', 'Kind::Variable => "variable.other",', POSH,
     ['powershell_classes_have_their_own_colors']),
    ('Y27 運算子用一般文字的顏色', 'src/highlight.rs', 'Kind::Operator => "keyword.other",', 'Kind::Operator => "keyword.operator",', POSH,
     ['powershell_classes_have_their_own_colors']),
    ('Y28 每一類都用第一個顏色', 'src/highlight.rs', 'known.iter().find(|(k, _)| *k == kind)', 'known.first()', POSH,
     ['powershell_classes_have_their_own_colors']),
    ('Y29 少一個名稱', 'src/highlight.rs', '    "ps1con",\n', '    "ps1con",\n    "bash",\n', POSH,
     ['powershell_is_known_by_every_name_pygments_has']),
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
    ("V11 不縮空白", "src/markdown.rs", "if c != '\\n' && collapses(c) {", "if c != '\\n' && collapses(c) && false {", MD,
     ["whitespace_runs_collapse_like_qt"]),
    ("V12 不換行空格也縮", "src/markdown.rs", "!matches!(c, '\\u{a0}' | ", "!matches!(c, ", MD,
     ["whitespace_runs_collapse_like_qt"]),
    ("V13 換行後的空白照留", "src/markdown.rs", "None | Some(' ' | '\\n'))", "None | Some(' '))", MD,
     ["inline_html_attributes_and_anchor_text"]),
    ("V14 tab 欄位換行不歸零", "src/markdown.rs", "                out.push(c);\n                column = 0;", "                out.push(c);\n                column += 1;", MD,
     ["tabs_expand_to_four_column_stops"]),
    ("V15 tab 一律 4 格", "src/markdown.rs", "let spaces = TAB - column % TAB;", "let spaces = TAB + 0 * column;", MD,
     ["tabs_expand_to_four_column_stops"]),
    ("V16 不查實體表", "src/markdown.rs", ".binary_search_by(|(known, _)| (*known).cmp(name))", ".binary_search_by(|(known, _)| (*known).cmp(\"~\"))", MD,
     ["html_block_entities_decode_like_qt"]),
    ("V17 HTML 區塊把不換行空格縮掉", "src/markdown.rs", "if collapses(c) { if !current.is_empty()", "if c.is_whitespace() { if !current.is_empty()", MD,
     ["html_block_entities_decode_like_qt"]),
    ("X1 全形空白也縮", "src/markdown.rs", "'\\u{2000}'..='\\u{200a}' | '\\u{3000}')", "'\\u{2000}'..='\\u{200a}')", MD,
     ["fullwidth_spaces_are_kept"]),
    ("X2 整行只有全形空白的照留", "src/markdown.rs", "if line_start && text.trim().is_empty()", "if false && line_start && text.trim().is_empty()", MD,
     ["lines_with_only_fullwidth_spaces_add_nothing"]),
    ("X3 行尾的全形空白也丟", "src/markdown.rs", "if line_start && text.trim().is_empty()", "if text.trim().is_empty()", MD,
     ["fullwidth_spaces_are_kept"]),
    ("X4 粗體前面的全形空白也丟", "src/markdown.rs", "line_start = starts_line;", "line_start = starts_line; if line_start && matches!(events.peek(), Some((Event::Text(t), _)) if t.trim().is_empty()) { events.next(); }", MD,
     ["fullwidth_spaces_are_kept"]),
    ("X5 HTML 區塊行首的全形空白丟掉", "src/markdown.rs", "line.trim_matches(collapses)", "line.trim()", MD,
     ["fullwidth_spaces_are_kept"]),
    ("X6 HTML 區塊只有全形空白的丟掉", "src/markdown.rs", ".filter(|p| !p.is_empty())", ".filter(|p| !p.trim().is_empty())", MD,
     ["lines_with_only_fullwidth_spaces_add_nothing"]),
    ("X7 em 空格也縮", "src/markdown.rs", "'\\u{2000}'..='\\u{200a}' | '\\u{3000}')", "'\\u{3000}')", MD,
     ["fullwidth_spaces_are_kept"]),
    ("X8 HTML 區塊的 &emsp; 是半形空白", "src/html_entities.rs", "(\"emsp\", '\\u{2003}')", "(\"emsp\", '\\u{20}')", MD,
     ["fullwidth_spaces_are_kept"]),
    ("X9 單獨一行的 &emsp; 也丟", "src/markdown.rs", "Event::Text(text) if is_entity(&body[range.clone()]) =>", "Event::Text(text) if is_entity(&body[range.clone()]) && !text.trim().is_empty() =>", MD,
     ["lines_with_only_fullwidth_spaces_add_nothing"]),
    ("X10 細空格照 egui 的寬度", "src/fonts.rs", "data.tweak.thin_space_width = face.thin_space / space;", "data.tweak.thin_space_width = 0.5 + 0.0 * face.thin_space * space;", ["--lib", "fonts::"],
     ["thin_spaces_are_as_wide_as_in_qt"]),
    ("X11 程式碼的 em 空格沒有後備字型", "src/fonts.rs", "&[&MONO, &MONO_SECOND, &MONO_CJK, &CJK, &SYMBOL]", "&[&MONO, &MONO_CJK, &CJK, &SYMBOL]", QT,
     ["wide_spaces_take_the_same_room_as_in_qt"]),
    ("X12 行高用 egui 的度量", "src/fonts.rs", "Some([own, windows.unwrap_or(own)])", "Some([own, windows.map_or(own, |_| own)])", ["--lib", "fonts::"],
     ["line_metrics_match_qt"]),
    ("X13 細空格的寬度不分字型", "src/fonts.rs", "const MONO_THIN: f32 = 0.55;", "const MONO_THIN: f32 = 0.2;", ["--lib", "fonts::"],
     ["thin_spaces_are_as_wide_as_in_qt"]),
    ("Z5 圍欄只去開頭的空行", "src/markdown.rs", "let end = lines.iter().rev().take_while(|line| blank(line)).count();", "let end = 0 * lines.iter().rev().take_while(|line| blank(line)).count();", MD,
     ["blank_lines_around_fenced_code_are_dropped"]),
    ("Z6 圍欄只去結尾的空行", "src/markdown.rs", "let start = lines.iter().take_while(|line| blank(line)).count();", "let start = 0 * lines.iter().take_while(|line| blank(line)).count();", MD,
     ["blank_lines_around_fenced_code_are_dropped"]),
    ("Z7 只有空白的行不算空行", "src/markdown.rs", "let blank = |line: &&str| line.bytes().all(|b| b == b' ');", "let blank = |line: &&str| line.is_empty();", MD,
     ["blank_lines_around_fenced_code_are_dropped"]),
    ("Z8 全形空白的行也算空行", "src/markdown.rs", "let blank = |line: &&str| line.bytes().all(|b| b == b' ');", "let blank = |line: &&str| line.trim().is_empty();", MD,
     ["blank_lines_around_fenced_code_are_dropped"]),
    ("V18 每個 < 都掃到底", "src/markdown.rs", "                no_more_close = true;", "                no_more_close = false;", MD,
     ["long_html_blocks_without_closers_stay_linear"]),
    ("V19 每個 & 都掃到底", "src/markdown.rs", ".iter().take(11).position(|&b| b == b';');", ".iter().position(|&b| b == b';').filter(|&e| e <= 10);", MD,
     ["long_html_blocks_without_closers_stay_linear"]),
    ("V20 編號不去前導 0", "src/slug.rs", "digits.trim_start_matches('0').bytes()", "digits.bytes()", SLUG,
     ["counters_increment_like_python_ints"]),
    ("V21 進位錯", "src/slug.rs", "            out[i] = b'0';", "            out[i] = b'9';", SLUG,
     ["counters_increment_like_python_ints"]),
    ("V24 硬斷段的塊位置比錯", "src/layout.rs", "if last >= end && !present.contains(&id) {", "if last == usize::MAX && !present.contains(&id) {", QT,
     ["a_hard_broken_line_keeps_the_height_of_its_whole_word"]),
    ("V25 硬斷段每列重找", "src/layout.rs", ".is_some_and(|(chunk_end, _)| *chunk_end > start)", ".is_some_and(|(chunk_end, _)| *chunk_end > start + usize::MAX / 2)", QT,
     ["a_long_unbreakable_run_lays_out_in_linear_time"]),
    ("V28 剝括號後不扣數量", "src/autolink.rs", "            counts[i] -= 1;", "            let _ = i;", ["--lib", "autolink::"],
     ["long_runs_of_closing_parens_trim_in_linear_time"]),
    ("V29 剝括號每次重數", "src/autolink.rs", "(last == ')' && counts[0] > counts[1])", "(last == ')' && url.matches(')').count() > url.matches('(').count())", ["--lib", "autolink::"],
     ["long_runs_of_closing_parens_trim_in_linear_time"]),
    ("W6 右引號後一律可斷", "src/wrap.rs", "prev_class == Class::Space || prev.is_some_and(is_east_asian)", "true || prev_class == Class::Space", WRAP,
     ["closing_quote_before_ideographs_breaks_only_after_east_asian_text"]),
    ("K1 方塊不在基線上", "src/layout.rs", "baseline - checkbox)", "baseline - checkbox - 2.0)", QT,
     ["task_checkbox_is_an_inline_image_on_the_baseline"]),
    ("K2 方塊高度不算進第一行", "src/layout.rs", "*first = lead;", "*first = 0.0 * lead;", QT,
     ["task_checkbox_is_an_inline_image_on_the_baseline"]),
    ("V22 高亮不查快取", "src/layout.rs", "if let Some(ready) = self.colors_ready(first_unit, dark) {", "if let Some(ready) = None::<Option<Arc<Spans>>> {", UNIT,
     ["code_highlighting_is_computed_once_per_theme"]),
    ("V23 快取不分主題", "src/layout.rs", ".get(&(first_unit, dark)).cloned()", ".get(&(first_unit, true)).cloned()", UNIT,
     ["code_highlighting_is_computed_once_per_theme"]),
    ("V26 標題 id 含替代文字", "src/markdown.rs", "self.push(OBJECT.encode_utf8(&mut [0; 4]), style);", "let alt = self.images[self.images.len() - 1].1.alt.clone(); self.push(&alt, style);", MD,
     ["heading_ids_skip_image_alt_text"]),

    # 行內圖片
    ("P1 圖片不依頂端排", "src/layout.rs", "placed.sort_by(|(a, _), (b, _)| a.min.y.total_cmp(&b.min.y));", "placed.sort_by(|_, _| std::cmp::Ordering::Equal);", QT,
     ["items_are_ordered_by_their_top"]),
    ("P2 圖片行不少算 1px", "src/layout.rs", "objects - 1.0", "objects", QT,
     ["inline_images_sit_on_the_baseline_like_qt"]),
    ("P3 段首縮排的空樣式段拿掉", "src/wrap.rs", "let indent = from == to && range.contains(&from);", "let indent = false;", QT,
     ["inline_images_sit_on_the_baseline_like_qt"]),
    ("P4 圖片後面不能斷", "src/wrap.rs", "if before == OBJECT { return !is_space(after); }", "if before == OBJECT { return false; }", WRAP,
     ["images_break_on_both_sides"]),
    ("P5 單張圖片不排除有連結的", "src/markdown.rs", "[(_, image)] if image.link.is_none()", "[(_, _)]", MD,
     ["a_lone_image_has_nothing_around_it"]),
    ("P6 絕對路徑的圖片照樣開", "src/layout.rs", "(false, true) => return None,", "(false, true) => path,", ["--lib", "image_paths"],
     ["image_paths"]),
    ("P7 含空白的路徑沒處理", "src/markdown.rs", "let body = &*crate::spaced_paths::quote(body, options());", "", MD,
     ["paths_with_spaces_work_without_angle_brackets"]),
    ("P8 標題算進路徑", "src/spaced_paths.rs", "path = &rest[..at];", "let _ = &rest[..at];", SPACED,
     ["spaced_destinations_get_angle_brackets"]),
    ("P9 註腳引用也當連結", "src/spaced_paths.rs", "(bytes[at + 1] != b'^').then_some(at)", "Some(at)", SPACED,
     ["everything_else_is_left_alone"]),
    ("P10 不管反斜線跳脫", "src/spaced_paths.rs", "b'[' if !escaped(at) =>", "b'[' =>", SPACED,
     ["everything_else_is_left_alone"]),
    ("P11 程式碼裡的也改", "src/spaced_paths.rs", "| Event::Start(Tag::CodeBlock(_) | Tag::HtmlBlock) => Some(range),", "| Event::Start(Tag::CodeBlock(_) | Tag::HtmlBlock) => Some(range.start..range.start),", SPACED,
     ["everything_else_is_left_alone"]),
    ("P12 路徑不限長度", "src/spaced_paths.rs", "const MAX_DESTINATION: usize = 1024;", "const MAX_DESTINATION: usize = usize::MAX;", SPACED,
     ["many_unclosed_brackets_stay_fast"]),
    ("P13 替代文字不限長度", "src/spaced_paths.rs", "const MAX_LABEL: usize = 2048;", "const MAX_LABEL: usize = usize::MAX;", SPACED,
     ["many_unclosed_brackets_stay_fast"]),

    # 行尾往右凸出的字
    ("F1 不算凸出的部分", "src/wrap.rs", "end + overhang(at, width - end) > width", "end + 0.0 * overhang(at, width - end) > width", QT,
     ["italics_wrap_like_qt"]),
    ("F2 字詞中間的字也算", "src/wrap.rs", "&& ends_here() &&", "&& (true || ends_here()) &&", WRAP,
     ["the_overhang_of_the_last_glyph_has_to_fit"]),
    ("F3 硬斷時不看每個字", "src/wrap.rs", "candidate.or_else(first)", "candidate.or_else(|| first().filter(|_| false))", WRAP,
     ["the_overhang_of_the_last_glyph_has_to_fit"]),
    ("F4 表格欄寬不算凸出", "src/wrap.rs", ".map_or(0.0, |last| self.overhang(job, last))", ".map_or(0.0, |last| 0.0 * self.overhang(job, last))", QT,
     ["italics_wrap_like_qt"]),
    ("F5 斜體不傾斜", "src/fonts.rs", "if italic { face.slant } else { 0.0 }", "if italic { 0.0 * face.slant } else { 0.0 }", ["--lib", "fonts::"],
     ["overhang_matches_qt"]),
    ("F11 不看別名", "src/highlight.rs", "names.contains(&lang.as_str())", "names.is_empty()", ["--lib", "highlight::"],
     ["aliases_use_the_syntax_they_stand_for"]),
    ("F12 別名分大小寫", "src/highlight.rs", "let lang = lang.to_ascii_lowercase();", "let lang = lang.to_owned();", ["--lib", "highlight::"],
     ["aliases_use_the_syntax_they_stand_for"]),
    ("F6 深色註解不斜", "src/highlight.rs", "item.style.font_style = Some(FontStyle::ITALIC);", "item.style.font_style = None;", ["--lib", "highlight::"],
     ["comments_are_italic_in_both_themes"]),
    ("F7 凸出上限太小", "src/wrap.rs", "const MAX_OVERHANG: f32 = 0.4;", "const MAX_OVERHANG: f32 = 0.05;", QT,
     ["italics_wrap_like_qt"]),
    ("F9 不看字型宣告的凸出量", "src/wrap.rs", "if crate::fonts::declared_overhang(&font.family) * font.size > room", "if room > f32::MIN", QT,
     ["italics_wrap_like_qt"]),
    ("F10 宣告的凸出量讀錯字型", "src/fonts.rs", "FontFamily::Name(_) => (2, BOLD_CHAIN),", "FontFamily::Name(_) => (2, PROPORTIONAL_CHAIN),", ["--lib", "fonts::"],
     ["declared_overhang_matches_qt"]),
    ("F8 曲線用控制點", "src/fonts.rs", "self.visit(row[0].0, row[0].1);", "self.visit(points[0].0, points[0].1);", ["--lib", "fonts::"],
     ["curves_reach_their_real_edge_not_the_control_point"]),

    # 背景上色
    ("G1 多折一行沒回報", "src/layout.rs", "moved |= galley.rows.len() != text.galley.rows.len();", "moved |= false;", QT,
     ["coloring_reports_when_a_comment_wraps_differently"]),
    ("G2 沒記住還沒上色的區塊", "src/layout.rs", "self.uncolored.push(self.next - 1);", "", QT,
     ["coloring_later_does_not_move_anything"]),
    ("G3 跨行的顏色只用一次", "src/layout.rs", "if range.end > end {", "if range.end > end + usize::MAX / 2 {", UNIT,
     ["code_lines_take_their_part_of_the_colors"]),
    ("G4 算好不通知", "src/layout.rs", "done();", "let _ = &done;", QT,
     ["coloring_later_does_not_move_anything"]),
    ("G5 不認得的語言沒記下來", "src/layout.rs", "cache.insert((first_unit, dark), spans.clone());", "if spans.is_some() { cache.insert((first_unit, dark), spans.clone()); }", UNIT,
     ["code_highlighting_is_computed_once_per_theme"]),
    ("G6 還沒算好就當完成", "src/layout.rs", "self.uncolored.push(at);", "", QT,
     ["coloring_later_does_not_move_anything"]),

    # 標題列
    ("B1 雙擊不看距離", "src/title_bar.rs", "&& at.distance(pos) <= DOUBLE_CLICK_DISTANCE", "", TITLE,
     ["title_bar_reports_clicks_double_clicks_and_drags"]),
    ("B2 雙擊不看時間", "src/title_bar.rs", "now - time <= win32::double_click_time().as_secs_f64()", "now >= time", TITLE,
     ["title_bar_reports_clicks_double_clicks_and_drags"]),
    ("B3 第三下又切換", "src/title_bar.rs", "(!again).then_some((now, pos))", "Some((now, pos))", TITLE,
     ["title_bar_reports_clicks_double_clicks_and_drags"]),
    ("B4 按鈕不接拖曳", "src/title_bar.rs", "Sense::click_and_drag()", "Sense::click()", TITLE,
     ["title_bar_reports_clicks_double_clicks_and_drags"]),
    ("B5 角落不放寬", "src/title_bar.rs", "(distance <= RESIZE_MARGIN * 2.0 && other_axis <= RESIZE_MARGIN)", "(distance <= RESIZE_MARGIN && other_axis <= RESIZE_MARGIN)", TITLE,
     ["edges_and_corners"]),
    ("B6 捲軸旁不變窄", "src/title_bar.rs", "window.right() - RESIZE_MARGIN_OVER_SCROLLBAR", "window.right() - m", TITLE,
     ["scrollbar_keeps_most_of_its_width"]),
    ("B7 對角游標相反", "src/title_bar.rs", "Grip::NorthEast | Grip::SouthWest => CursorIcon::ResizeNeSw,", "Grip::NorthEast | Grip::SouthWest => CursorIcon::ResizeNwSe,", TITLE,
     ["cursor_matches_direction"]),
    ("B11 右上角又能縮放", "src/title_bar.rs", ".with_min_y(window.top() + HEIGHT);", ".with_min_y(window.top());", TITLE,
     ["edges_win_over_the_title_bar", "scrollbar_keeps_most_of_its_width"]),
    ("B12 按鈕上緣又能縮放", "src/title_bar.rs", ".with_max_x(window.right() - 3.0 * WINDOW_BUTTON.x)", ".with_max_x(window.right())", TITLE,
     ["edges_win_over_the_title_bar", "scrollbar_keeps_most_of_its_width"]),
    ("B13 關閉鈕沒貼到上緣", "src/title_bar.rs", "const WINDOW_BUTTON: Vec2 = vec2(44.0, HEIGHT);", "const WINDOW_BUTTON: Vec2 = vec2(44.0, 28.0);", TITLE,
     ["close_button_fills_the_corner"]),
    ("B14 關閉鈕留一圈", "src/title_bar.rs", "(response.rect, 0.0)", "(response.rect.shrink(1.0), 0.0)", TITLE,
     ["close_button_fills_the_corner"]),
    ("B8 圓弧往反方向", "src/icons.rs", "if large == sweep { -1.0 } else { 1.0 }", "if large != sweep { -1.0 } else { 1.0 }", ICONS,
     ["arcs_turn_the_right_way"]),
    ("B9 圖示畫出格子", "src/icons.rs", "open(&[(4.0, 4.0), (12.0, 12.0)], 1.3)", "open(&[(4.0, 4.0), (17.0, 12.0)], 1.3)", ICONS,
     ["icons_stay_inside_their_box"]),
    ("B10 圖示不對齊像素", "src/icons.rs", "(rect.min.to_vec2() * pixels_per_point).round() / pixels_per_point", "(rect.min.to_vec2() * pixels_per_point) / pixels_per_point", ICONS,
     ["snapping_aligns_to_device_pixels"]),
    ("B15 返回不能用也接點擊", "src/title_bar.rs", "response.on_hover_text(button.tip).clicked() && button.enabled", "response.on_hover_text(button.tip).clicked()", TITLE,
     ["switches_light_up_and_back_is_dimmed_when_unusable"]),
    ("B16 返回不能用沒變淡", "src/title_bar.rs", "_ if !button.enabled => palette.icon.gamma_multiply(DISABLED_OPACITY),", "", TITLE,
     ["switches_light_up_and_back_is_dimmed_when_unusable"]),
    ("B17 釘選不亮", "src/title_bar.rs", "_ if button.checked => palette.accent,", "", TITLE,
     ["switches_light_up_and_back_is_dimmed_when_unusable"]),
    ("B18 釘選沒有底色", "src/title_bar.rs", "(false, false, _) if button.checked => palette.pressed_bg,", "", TITLE,
     ["switches_light_up_and_back_is_dimmed_when_unusable"]),
    ("B19 釘頭少一塊", "src/icons.rs", "Path::at(6.05, 7.3) .to(9.95, 7.3) .to(11.7, 8.85)", "Path::at(6.05, 7.3) .to(9.95, 7.3) .to(11.0, 8.85)", ICONS,
     ["filled_pieces_are_convex_and_cover_the_outline"]),
    ("B20 齒輪的齒根往內彎", "src/icons.rs", "[(13.0, 6.7), (14.75, 7.0), (14.75, 8.15), (13.0, 8.45)]", "[(12.0, 6.7), (14.75, 7.0), (14.75, 8.15), (12.0, 8.45)]", ICONS,
     ["gear_teeth_stick_out_and_valleys_curve_outwards"]),

    # 返回、設定、釘選、錄影排除
    ("N1 返回不看現在在哪", "src/tabs.rs", "if !is_here(&visit) {", "if !is_here(&visit) || true {", TABS,
     ["going_back_skips_places_that_are_already_here"]),
    ("N2 返回紀錄不限筆數", "src/tabs.rs", "if self.stack.len() > config::MAX_VISITS {", "if self.stack.len() > usize::MAX - 1 {", TABS,
     ["going_back_skips_places_that_are_already_here"]),
    ("N3 沒排完也記比例", "src/tabs.rs", "if settled {", "if settled || true {", TABS,
     ["spots_survive_a_changed_layout_or_an_unfinished_one"]),
    ("N4 跳錨點不記", "src/app.rs", "LinkAction::Anchor(anchor) => { self.remember_place();", "LinkAction::Anchor(anchor) => {", APP,
     ["back_returns_to_where_the_link_was_clicked"]),
    ("N5 開文件不記", "src/app.rs", "LinkAction::OpenDocument { path, anchor } => { self.remember_place();", "LinkAction::OpenDocument { path, anchor } => {", APP,
     ["back_returns_to_where_the_link_was_clicked"]),
    ("N6 返回不還原捲動", "src/app.rs", "tab.pending_spot = Some(visit.spot);", "", APP,
     ["back_returns_to_where_the_link_was_clicked"]),
    ("N7 已經在這裡也算一次返回", "src/app.rs", "&& (visit.spot.resolve(max) - tab.scroll).abs() < 1.0", "&& (visit.spot.resolve(max) - tab.scroll).abs() < -1.0", APP,
     ["back_ignores_links_that_went_nowhere"]),
    ("N8 錨點捲過文件底部", "src/app.rs", ".then_some(y.min(max))", ".then_some(y)", APP,
     ["jumping_near_the_end_stops_at_the_bottom_at_once"]),
    ("N9 觸控板拉過頭會回彈", "src/app.rs", "rubber_band: false,", "rubber_band: true,", APP,
     ["trackpads_do_not_pull_the_page_past_its_edge"]),
    ("N10 釘選沒告訴視窗", "src/app.rs", "egui::WindowLevel::AlwaysOnTop } else {", "egui::WindowLevel::Normal } else {", APP,
     ["pinning_tells_the_window_and_is_saved"]),
    ("N11 釘選沒存", "src/app.rs", "self.set_always_on_top(ctx, !self.win.pinned); self.save_prefs();", "self.set_always_on_top(ctx, !self.win.pinned);", APP,
     ["pinning_tells_the_window_and_is_saved"]),
    ("N12 錄影排除失敗也說成功", "src/app.rs", "(true, Some(Capture::Visible) | None) => (false,", "(true, Some(Capture::Visible) | None) => (true,", APP,
     ["capture_switch_never_claims_more_than_the_system_did"]),
    ("N13 錄影排除失敗也寫設定", "src/app.rs", "if hidden == wanted {", "if hidden == wanted || true {", APP,
     ["capture_switch_never_claims_more_than_the_system_did"]),
    ("N14 沒真的排除錄影", "src/win32.rs", "&[WDA_EXCLUDEFROMCAPTURE, WDA_MONITOR]", "&[WDA_NONE, WDA_EXCLUDEFROMCAPTURE, WDA_MONITOR]", WIN32,
     ["capture_state_is_read_back_from_the_window"]),
    ("N15 恢復預設值動到錄影排除", "src/app.rs", "self.prefs = Prefs { exclude_from_capture: self.prefs.exclude_from_capture, ..Prefs::default() };", "self.prefs = Prefs::default();", APP,
     ["every_setting_applies_and_is_saved"]),
    ("N16 恢復預設值不重套釘選", "src/app.rs", "self.set_always_on_top(ctx, self.prefs.always_on_top);", "", APP,
     ["every_setting_applies_and_is_saved"]),
    ("N17 關掉自動重載還在監看", "src/app.rs", "self.watcher = on.then(|| start_watcher(ctx, &self.sender));", "self.watcher = (on || true).then(|| start_watcher(ctx, &self.sender));", APP,
     ["every_setting_applies_and_is_saved"]),
    ("N18 關掉還原分頁留著清單", "src/app.rs", "self.settings.remove(settings::KEY_OPEN_TABS); self.settings.remove(settings::KEY_ACTIVE_TAB);", "self.settings.remove(settings::KEY_ACTIVE_TAB);", APP,
     ["every_setting_applies_and_is_saved"]),
    ("N19 行高的名稱找錯", "src/config.rs", ".find(|(_, p)| *p == percent)", ".find(|(_, p)| *p != percent)", SETTINGS,
     ["written_prefs_read_back_the_same"]),
    ("N20 有一項沒存", "src/settings.rs", "settings.set(KEY_CONFIRM_LINKS, self.confirm_links);", "", SETTINGS,
     ["written_prefs_read_back_the_same"]),
    ("N21 Esc 不先關面板", "src/app.rs", "if self.win.settings_open { self.win.settings_open = false; } else if self.win.find.visible {", "if self.win.find.visible {", APP,
     ["settings_panel_covers_the_page_and_closes_again"]),
    ("N22 面板開著還捲得動文件", "src/app.rs", "let reading = !self.win.settings_open;", "let reading = true;", APP,
     ["settings_panel_covers_the_page_and_closes_again"]),
    ("N23 切分頁不收面板", "src/app.rs", "fn activate(&mut self, index: usize) { self.win.settings_open = false;", "fn activate(&mut self, index: usize) {", APP,
     ["settings_panel_covers_the_page_and_closes_again"]),
    ("N24 開新分頁不收面板", "src/app.rs", "fn add_and_activate(&mut self, tab: Tab) { self.win.settings_open = false;", "fn add_and_activate(&mut self, tab: Tab) {", APP,
     ["settings_panel_covers_the_page_and_closes_again"]),
    ("N25 搜尋不收面板", "src/app.rs", "fn show_find(&mut self, ctx: &egui::Context) { self.win.settings_open = false;", "fn show_find(&mut self, ctx: &egui::Context) {", APP,
     ["settings_panel_covers_the_page_and_closes_again"]),
    ("N26 開面板不收搜尋列", "src/app.rs", "if !self.win.settings_open && self.win.find.visible { self.close_find(); }", "", APP,
     ["settings_panel_covers_the_page_and_closes_again"]),
    ("N27 跟隨系統時信視窗回報的顏色", "src/app.rs", "theme::system_theme().or(reported)", "reported.or(theme::system_theme())", APP,
     ["following_the_system_again_ignores_the_locked_color"]),
    ("N28 對話框開著還收快捷鍵", "src/app.rs", "if !asking {", "if !asking || true {", APP,
     ["external_links_are_confirmed_when_asked_to"]),
    ("N29 沒畫出對話框", "src/app.rs", "self.link_dialog(&ctx);", "", APP,
     ["external_links_are_confirmed_when_asked_to"]),
    ("N30 Esc 也開啟連結", "src/link_dialog.rs", "(_, true) => Some(false),", "(_, true) => Some(true),", DIALOG,
     ["enter_opens_and_escape_cancels"]),
    ("N31 取消鈕也開啟連結", "src/link_dialog.rs", "\"取消\", false).clicked() { answer = Some(false);", "\"取消\", false).clicked() { answer = Some(true);", DIALOG,
     ["enter_opens_and_escape_cancels"]),
    ("N32 長網址沒扣省略號", "src/link_dialog.rs", ".take(config::MAX_SHOWN_URL - 3)", ".take(config::MAX_SHOWN_URL)", DIALOG,
     ["long_urls_are_cut_to_ninety_characters"]),
    ("N33 減號是放大", "src/settings_panel.rs", "Change::FontStep(-config::FONT_STEP_PT)", "Change::FontStep(config::FONT_STEP_PT)", APP,
     ["every_setting_applies_and_is_saved", "font_buttons_stop_at_the_limits"]),
    ("N34 字和字之間的縫不算字", "src/layout.rs", "x < next.max(left + glyphs[i].advance_width)", "x < left + glyphs[i].advance_width", UNIT,
     ["every_point_inside_a_line_belongs_to_a_character"]),
    ("N35 最後一個字沒有寬度", "src/layout.rs", "x < next.max(left + glyphs[i].advance_width)", "x < next", UNIT,
     ["every_point_inside_a_line_belongs_to_a_character"]),
    ('D1 橫著拖出去不算離開', 'src/drag.rs', 'bar.grown(margin, margin).contains(point)', 'bar.grown(0, margin).contains(point)', DRAG,
     ["zones_count_all_four_sides"]),
    ('D2 放開在自己的分頁列上也合併', 'src/drag.rs', 'Zone::OnBar => Intent::Nothing,', 'Zone::OnBar if !has_target => Intent::Nothing,', DRAG,
     ["intent_follows_the_release_rules"]),
    ('D3 容忍帶內就拆分', 'src/drag.rs', 'Zone::Away if tab_count > 1 => Intent::Detach,', '_ if tab_count > 1 => Intent::Detach,', DRAG,
     ["intent_follows_the_release_rules"]),
    ('D4 只有一個分頁也拆', 'src/drag.rs', 'Zone::Away if tab_count > 1', 'Zone::Away if tab_count > 0', DRAG,
     ["intent_follows_the_release_rules"]),
    ('D5 剛好在中線算前面', 'src/drag.rs', '.position(|center| point.0 < *center)', '.position(|center| point.0 <= *center)', DRAG,
     ["drop_index_is_the_gap_under_the_cursor"]),
    ('D6 放置區左右也放寬', 'src/drag.rs', 'self.bar.grown(0, margin).contains(point).then(', 'self.bar.grown(margin, margin).contains(point).then(', DRAG,
     ["drop_index_is_the_gap_under_the_cursor"]),
    ('D7 放置區上下不放寬', 'src/drag.rs', 'self.bar.grown(0, margin).contains(point).then(', 'self.bar.contains(point).then(', DRAG,
     ["drop_index_is_the_gap_under_the_cursor"]),
    ('D8 自己的分頁列也是目標', 'src/drag.rs', 'if id == source {', 'if id == source && false {', DRAG,
     ["target_is_the_topmost_bar_under_the_cursor"]),
    ('D9 別的程式夾在中間也看穿', 'src/drag.rs', 'let Layer::Own(id) = *layer else { return None; };', 'let Layer::Own(id) = *layer else { continue; };', DRAG,
     ["own_windows_are_seen_through_but_foreign_ones_block"]),
    ('D10 沒記下蓋住目標的視窗', 'src/drag.rs', 'above.push(id);', '', DRAG,
     ["own_windows_are_seen_through_but_foreign_ones_block"]),
    ('D11 最小化的視窗算遮住', 'src/drag.rs', 'windows.iter().find(|w| w.id == id) else { continue; };', 'windows.iter().find(|w| w.id == id) else { above.push(id); continue; };', DRAG,
     ["own_windows_are_seen_through_but_foreign_ones_block"]),
    ('D12 被別的程式蓋住的分頁列也併', 'src/drag.rs', 'Some(Layer::Foreign) => scan(windows, source, point, margin, true),', 'Some(Layer::Foreign) => scan(windows, source, point, margin, false),', DRAG,
     ["under_a_foreign_window_only_the_rim_above_the_frame_counts"]),
    ('D13 只看位置時來源也算', 'src/drag.rs', 'w.id != source && !(outside_frame_only', '!(outside_frame_only', DRAG,
     ["under_a_foreign_window_only_the_rim_above_the_frame_counts"]),
    ('D14 外框內外弄反', 'src/drag.rs', '!(outside_frame_only && w.frame.contains(point))', '!(outside_frame_only && !w.frame.contains(point))', DRAG,
     ["under_a_foreign_window_only_the_rim_above_the_frame_counts"]),
    ('D15 目標已釘選還再釘', 'src/drag.rs', '!target_pinned && above_pinned.any(|pinned| pinned)', 'above_pinned.any(|pinned| pinned)', DRAG,
     ["pinning_is_only_needed_under_a_pinned_window"]),
    ('D16 新視窗位移沒跟著縮放', 'src/drag.rs', '(points * scale).round() as i32', 'points.round() as i32', DRAG,
     ["new_window_lands_under_the_cursor_inside_the_work_area"]),
    ('D17 新視窗跑出工作區左邊', 'src/drag.rs', '.max(work.left)', '', DRAG,
     ["new_window_lands_under_the_cursor_inside_the_work_area"]),
    ('D18 新視窗跑出工作區下面', 'src/drag.rs', '.min(work.bottom - px(NEW_WINDOW_KEEP.1))', '', DRAG,
     ["new_window_lands_under_the_cursor_inside_the_work_area"]),
    ('D19 新視窗夾到主螢幕', 'src/drag.rs', '.max(work.left)', '.max(0)', DRAG,
     ["new_window_lands_under_the_cursor_inside_the_work_area"]),
    ('D20 抓的點沒夾在縮影裡', 'src/drag.rs', 'value.clamp(0, (length - 1).max(0))', 'value', DRAG,
     ["ghost_keeps_the_grabbed_point_under_the_cursor"]),
    ('D21 合併時縮影沒變淡', 'src/drag.rs', 'Intent::Merge => 115,', 'Intent::Merge => 230,', DRAG,
     ["ghost_keeps_the_grabbed_point_under_the_cursor"]),
    ('Q1 只有空白也問存檔', 'src/tabs.rs', 'pasted.is_some_and(|text| !text.trim().is_empty())', 'pasted.is_some()', TABS,
     ["only_pasted_tabs_with_something_in_them_ask_before_closing"]),
    ('Q2 回答過不儲存的再問一次', 'src/tabs.rs', '*needs && !answered.contains(id)', '*needs', TABS,
     ["only_pasted_tabs_with_something_in_them_ask_before_closing"]),
    ('Q3 存檔沒統一換行', 'src/tabs.rs', 'text.replace("\\r\\n", "\\n")', 'text.to_owned()', TABS,
     ["only_pasted_tabs_with_something_in_them_ask_before_closing"]),
    ('Q4 貼上的分頁關了找不回來', 'src/tabs.rs', '(None, Some(text)) => Some(Self::Pasted(text.to_owned())),', '(None, Some(_)) => None,', TABS,
     ["closed_stack_remembers_files_and_pasted_text_but_not_blank_tabs"]),
    ('Q5 Esc 變成儲存', 'src/save_dialog.rs', '(_, true) => Some(Answer::Cancel),', '(_, true) => Some(Answer::Save),', SAVE,
     ["enter_saves_escape_cancels_and_each_button_answers"]),
    ('Q6 不儲存鈕變成儲存', 'src/save_dialog.rs', '"不儲存", false).clicked() { answer = Some(Answer::Discard);', '"不儲存", false).clicked() { answer = Some(Answer::Save);', SAVE,
     ["enter_saves_escape_cancels_and_each_button_answers"]),
    ('Q7 取消鈕變成不儲存', 'src/save_dialog.rs', '"取消", false).clicked() { answer = Some(Answer::Cancel);', '"取消", false).clicked() { answer = Some(Answer::Discard);', SAVE,
     ["enter_saves_escape_cancels_and_each_button_answers"]),
    ('Q8 通知按 Enter 關不掉', 'src/save_dialog.rs', 'let mut closed = enter || escape;', 'let mut closed = escape;', SAVE,
     ["notice_stays_until_acknowledged"]),
    ('Q9 貼上會蓋掉正在讀的檔案', 'src/app/pasted.rs', 'if tab.path.is_some() { return; }', 'if false { return; }', APP,
     ["pasting_fills_a_tab_without_a_file_and_nothing_else"]),
    ('Q10 只有空白也貼進去', 'src/app/pasted.rs', 'if text.trim().is_empty() {', 'if false {', APP,
     ["pasting_fills_a_tab_without_a_file_and_nothing_else"]),
    ('Q11 搜尋框裡的貼上跑到分頁', 'src/app.rs', 'if !find_focused && let Some(text) = pasted_text(&ctx)', 'if let Some(text) = pasted_text(&ctx)', APP,
     ["pasting_fills_a_tab_without_a_file_and_nothing_else"]),
    ('Q12 貼上之後設定面板還蓋著', 'src/app/pasted.rs', 'self.win.settings_open = false;', '', APP,
     ["pasting_fills_a_tab_without_a_file_and_nothing_else"]),
    ('Q13 貼上的分頁標題是程式名稱', 'src/app.rs', '(_, None, Some(_)) => Some(tabs::PASTED_NAME.to_owned()),', '(_, None, Some(_)) => None,', APP,
     ["pasting_fills_a_tab_without_a_file_and_nothing_else"]),
    ('Q14 貼上的分頁狀態列有空路徑', 'src/app.rs', 'Content::Doc(meta) if tab.pasted.is_none() => Some(meta.path.clone()),', 'Content::Doc(meta) => Some(meta.path.clone()),', APP,
     ["pasting_fills_a_tab_without_a_file_and_nothing_else"]),
    ('Q15 貼上的字數算成位元組', 'src/document.rs', 'char_count: text.chars().count(),\n        line_count: line_count(text),\n    }\n}\n\npub fn line_count', 'char_count: text.len(),\n        line_count: line_count(text),\n    }\n}\n\npub fn line_count', APP,
     ["pasting_fills_a_tab_without_a_file_and_nothing_else"]),
    ('Q16 關貼上的分頁不問', 'src/app.rs', 'if self.win.tabs[index].needs_save() {', 'if false {', APP,
     ["closing_a_pasted_tab_asks_first_and_every_answer_is_honoured"]),
    ('Q17 問的時候還收快捷鍵', 'src/app.rs', 'self.win.confirm_link.is_some() || self.win.ask.is_some() || self.win.notice.is_some();', 'self.win.confirm_link.is_some() || self.win.notice.is_some();', APP,
     ["closing_a_pasted_tab_asks_first_and_every_answer_is_honoured"]),
    ('Q18 沒畫出存檔詢問', 'src/app.rs', 'self.save_dialogs(&ctx);', '', APP,
     ["closing_a_pasted_tab_asks_first_and_every_answer_is_honoured"]),
    ('Q19 取消還是關掉', 'src/app/pasted.rs', 'Some(Answer::Cancel) => self.win.ask = None,', 'Some(Answer::Cancel) => self.after_ask(ctx, true),', APP,
     ["closing_a_pasted_tab_asks_first_and_every_answer_is_honoured"]),
    ('Q20 存檔對話框取消還是關掉', 'src/app/pasted.rs', 'let Some(path) = picked else {', 'let Some(path) = picked else { self.after_ask(ctx, true); return; };\n        #[cfg(any())]\n        let Some(path) = picked else {', APP,
     ["closing_a_pasted_tab_asks_first_and_every_answer_is_honoured"]),
    ('Q21 寫不進去也當成存好了', 'src/app/pasted.rs', 'std::fs::write(path, tabs::text_to_save(&text))?;', 'let _ = std::fs::write(path, tabs::text_to_save(&text));', APP,
     ["closing_a_pasted_tab_asks_first_and_every_answer_is_honoured"]),
    ('Q22 沒在等的存檔結果也照寫', 'src/app/pasted.rs', 'if !ask.picking {\n            return;\n        }\n        let tab = ask.tab;', 'let tab = ask.tab;', APP,
     ["closing_a_pasted_tab_asks_first_and_every_answer_is_honoured"]),
    ('Q23 不儲存關掉的找不回來', 'src/app.rs', 'Closed::of(tab.path.as_deref(), tab.pasted.as_deref())', 'Closed::of(tab.path.as_deref(), None)', APP,
     ["closing_a_pasted_tab_asks_first_and_every_answer_is_honoured"]),
    ('Q24 重新開啟貼上的分頁是空的', 'src/app.rs', 'tab.set_pasted(&text);\n                tab', 'tab', APP,
     ["closing_a_pasted_tab_asks_first_and_every_answer_is_honoured"]),
    ('Q25 存到開著的檔案沒更新那個分頁', 'src/app/pasted.rs', 'self.win.tabs[other].stale = true;', '', APP,
     ["saving_over_an_open_file_refreshes_the_tab_that_shows_it"]),
    ('Q26 存好的分頁還被當成沒存', 'src/app/pasted.rs', 'saved.pasted = None;', '', APP,
     ["closing_the_window_asks_about_each_pasted_tab_and_cancel_keeps_it_open"]),
    ('Q27 關視窗時回答過的再問', 'src/app/pasted.rs', 'if discarded { answered.push(ask.tab); }', 'if false { answered.push(ask.tab); }', APP,
     ["closing_the_window_asks_about_each_pasted_tab_and_cancel_keeps_it_open"]),
    ('Q28 還在問就讓視窗關掉', 'src/app/multi.rs', 'self.send(ctx, ViewportCommand::CancelClose);', '', APP,
     ["closing_the_window_asks_about_each_pasted_tab_and_cancel_keeps_it_open"]),
    ('Q29 關視窗不問貼上的分頁', 'src/app/multi.rs', 'if let Some(tab) = tabs::next_to_ask(tabs, &answered) {', 'if let Some(tab) = tabs::next_to_ask(tabs, &answered).filter(|_| false) {', APP,
     ["closing_the_window_asks_about_each_pasted_tab_and_cancel_keeps_it_open"]),
    ('Q30 問的時候沒切到那個分頁', 'src/app/pasted.rs', 'self.activate(index);\n        }\n        self.win.ask = Some(SaveAsk {', '}\n        self.win.ask = Some(SaveAsk {', APP,
     ["closing_the_window_asks_about_each_pasted_tab_and_cancel_keeps_it_open"]),
    ('M1 只有一個分頁也拆', 'src/app/tabdrag.rs', 'if self.win.tabs.len() <= 1 {', 'if false {', APP,
     ["a_tab_torn_off_gets_its_own_window_and_can_be_merged_back"]),
    ('M2 併到自己也搬', 'src/app/tabdrag.rs', 'if window == source || self.window(window).is_none() {', 'if self.window(window).is_none() {', APP,
     ["a_tab_torn_off_gets_its_own_window_and_can_be_merged_back"]),
    ('M3 併到不在的視窗也搬', 'src/app/tabdrag.rs', 'if window == source || self.window(window).is_none() {', 'if window == source {', APP,
     ["a_tab_torn_off_gets_its_own_window_and_can_be_merged_back"]),
    ('M4 搬空的視窗沒關', 'src/app/tabdrag.rs', 'if self.win.tabs.is_empty() {\n                self.close_window(ctx);', 'if false {\n                self.close_window(ctx);', APP,
     ["a_tab_torn_off_gets_its_own_window_and_can_be_merged_back"]),
    ('M5 插在作用中分頁前面沒切過去', 'src/app/tabdrag.rs', 'if index <= self.win.active && self.win.tabs.len() > 1 {', 'if index < self.win.active && self.win.tabs.len() > 1 {', APP,
     ["a_tab_torn_off_gets_its_own_window_and_can_be_merged_back"]),
    ('M6 插入位置沒夾住', 'src/app/tabdrag.rs', 'let index = index.min(self.win.tabs.len());', '', APP,
     ["a_tab_torn_off_gets_its_own_window_and_can_be_merged_back"]),
    ('M7 拿走分頁後作用中的沒調整', 'src/app/tabdrag.rs', 'self.win.active = tabs::active_after_close(index, self.win.active, self.win.tabs.len());', '', APP,
     ["a_tab_torn_off_gets_its_own_window_and_can_be_merged_back"]),
    ('M8 新視窗不算最後用過的', 'src/app/multi.rs', 'self.last_active = id;', '', APP,
     ["a_tab_torn_off_gets_its_own_window_and_can_be_merged_back"]),
    ('M9 併進去的視窗不算最後用過的', 'src/app/tabdrag.rs', 'self.last_active = window;', '', APP,
     ["a_tab_torn_off_gets_its_own_window_and_can_be_merged_back"]),
    ('M10 搬空的視窗蓋掉還原清單', 'src/app/multi.rs', 'if self.prefs.restore_tabs && !win.tabs.is_empty() {', 'if self.prefs.restore_tabs {', APP,
     ["a_tab_torn_off_gets_its_own_window_and_can_be_merged_back"]),
    ('M11 搬去別的視窗的貼上分頁被問', 'src/app/tabdrag.rs', 'let tab = self.take_tab(index);\n                let origin', 'let tab = self.take_tab(index);\n                self.start_ask(tab.id, super::pasted::Goal::CloseTab);\n                let origin', APP,
     ["moving_a_pasted_tab_to_another_window_never_asks"]),
    ('M12 還有別的視窗就結束程式', 'src/app/multi.rs', 'if self.others.is_empty() {', 'if true {', APP,
     ["the_first_window_hides_while_others_stay_and_the_last_one_quits"]),
    ('M13 第一個視窗關了沒藏起來', 'src/app/multi.rs', 'self.send(ctx, ViewportCommand::Visible(false));', '', APP,
     ["the_first_window_hides_while_others_stay_and_the_last_one_quits"]),
    ('M14 藏著的第一個視窗被關掉', 'src/app/multi.rs', 'ctx.send_viewport_cmd_to(ViewportId::ROOT, ViewportCommand::CancelClose);', '', APP,
     ["the_first_window_hides_while_others_stay_and_the_last_one_quits"]),
    ('M15 關視窗沒存位置和分頁', 'src/app/multi.rs', 'self.cancel_drag(ctx);\n        self.save_window_state();', 'self.cancel_drag(ctx);', APP,
     ["the_first_window_hides_while_others_stay_and_the_last_one_quits"]),
    ('M16 最後一個視窗關了程式沒結束', 'src/app/multi.rs', 'ctx.send_viewport_cmd_to(ViewportId::ROOT, ViewportCommand::Close);', '', APP,
     ["the_first_window_hides_while_others_stay_and_the_last_one_quits"]),
    ('M17 結束時又存一次', 'src/app.rs', 'if !self.quitting {\n            self.save_window_state();', 'if true {\n            self.save_window_state();', APP,
     ["the_first_window_hides_while_others_stay_and_the_last_one_quits"]),
    ('M18 關掉的視窗還算最後用過的', 'src/app/multi.rs', 'if self.last_active == gone.id {', 'if false {', APP,
     ["closing_another_window_leaves_the_first_one_alone"]),
    ('M19 沒經過關視窗就結束時沒存', 'src/app.rs', 'if !self.quitting {\n            self.save_window_state();', 'if false {\n            self.save_window_state();', APP,
     ["closing_another_window_leaves_the_first_one_alone"]),
    ('M20 轉交的檔案開在正在處理的視窗', 'src/app.rs', 'if !self.switch_to(self.last_active) {', 'if false {', APP,
     ["forwarded_files_open_in_the_window_used_last"]),
    ('M21 同一批跟著使用者換視窗', 'src/app.rs', 'if !self.switch_to(self.burst_target) {', 'if !self.switch_to(self.last_active) {', APP,
     ["forwarded_files_open_in_the_window_used_last"]),
    ('M22 沒記下這一批開在哪個視窗', 'src/app.rs', 'self.burst_target = self.win.id;', '', APP,
     ["forwarded_files_open_in_the_window_used_last"]),
    ('M23 這一批的視窗關了還在等它', 'src/app/multi.rs', 'if self.burst_target == gone.id {', 'if false {', APP,
     ["forwarded_files_open_in_the_window_used_last"]),
    ('M24 存檔結果給了別的視窗', 'src/app.rs', 'if self.switch_to(window) {\n                        self.save_picked(ctx, picked);', 'if self.switch_to(self.win.id) {\n                        self.save_picked(ctx, picked);', APP,
     ["dialog_results_go_back_to_the_window_that_asked"]),
    ('M25 開檔結果給了別的視窗', 'src/app.rs', 'if self.switch_to(window) {\n                        self.open_path(&path, None);', 'if self.switch_to(self.win.id) {\n                        self.open_path(&path, None);', APP,
     ["dialog_results_go_back_to_the_window_that_asked"]),
    ('M26 檔案變了只看一個視窗', 'src/app.rs', 'self.each_window(|app| app.check_changed_files(now));', 'self.check_changed_files(now);', APP,
     ["changed_files_reload_in_every_window"]),
    ('M27 釘選沒記在視窗上', 'src/app.rs', 'self.win.pinned = on;', '', APP,
     ["pinning_is_per_window_and_new_windows_follow_the_last_choice"]),
    ('M28 新視窗沒照釘選的設定', 'src/app/multi.rs', 'if self.prefs.always_on_top {\n            builder = builder.with_always_on_top();', 'if false {\n            builder = builder.with_always_on_top();', APP,
     ["pinning_is_per_window_and_new_windows_follow_the_last_choice"]),
    ('M29 新視窗的釘選狀態沒跟著設定', 'src/app/multi.rs', 'Win::new(id, viewport, self.prefs.find, self.prefs.always_on_top)', 'Win::new(id, viewport, self.prefs.find, false)', APP,
     ["pinning_is_per_window_and_new_windows_follow_the_last_choice"]),
    ('M30 改設定只重新渲染一個視窗', 'src/app.rs', 'self.each_window(Self::after_rerender);', 'self.after_rerender();', APP,
     ["settings_changed_in_one_window_reach_the_others"]),
    ('M31 外殼沒登記其他視窗', 'src/app/multi.rs', 'for (id, viewport, builder) in children {', 'for (id, viewport, builder) in children.into_iter().take(0) {', APP,
     ["the_shell_hands_every_window_to_the_framework_each_frame"]),
    ('M32 其他視窗登記了卻沒畫', 'src/app/multi.rs', 'lock(&app).child_ui(id, ui);', 'let _ = (&app, id, ui);', APP,
     ["the_shell_hands_every_window_to_the_framework_each_frame"]),
    ('M33 按下分頁沒切過去', 'src/app.rs', '} else if response.clicked() || pressed {', '} else if response.clicked() {', APP,
     ["pressing_a_tab_switches_to_it_and_moving_starts_a_drag"]),
    ('M34 拖動分頁沒開始拖曳', 'src/app.rs', 'self.begin_drag(tab, name, grab, size);', '', APP,
     ["pressing_a_tab_switches_to_it_and_moving_starts_a_drag"]),
    ('M35 放開之後拖曳沒結束', 'src/app/tabdrag.rs', 'let drop = verdict.and_then(|v| self.decide(&v, scale));\n            self.cancel_drag(ctx);', 'let drop = verdict.and_then(|v| self.decide(&v, scale));', APP,
     ["pressing_a_tab_switches_to_it_and_moving_starts_a_drag"]),
    ('M36 指示線畫在下一條縫', 'src/app.rs', 'let x = slots.get(index).map_or_else(', 'let x = slots.get(index + 1).map_or_else(', APP,
     ["the_insert_marker_sits_on_the_gap_the_tab_would_land_in"]),
    ('M37 沒畫指示線', 'src/app.rs', 'if let Some(index) = marker {', 'if let Some(index) = marker.filter(|_| false) {', APP,
     ["the_insert_marker_sits_on_the_gap_the_tab_would_land_in"]),
    ('M38 分頁中線記成左緣', 'src/app.rs', 'centers: slots.iter().map(|slot| px(slot.center().x)).collect(),', 'centers: slots.iter().map(|slot| px(slot.left())).collect(),', APP,
     ["the_insert_marker_sits_on_the_gap_the_tab_would_land_in"]),
    ('M39 指示線的帽子少一個', 'src/app.rs', '(bottom - CAP_INSET, bottom - CAP_INSET - CAP_HEIGHT),', '', APP,
     ["the_insert_marker_sits_on_the_gap_the_tab_would_land_in"]),
    ('M40 分頁列的範圍記成整個視窗高', 'src/app.rs', 'px(bar.top() + TAB_HEIGHT),\n                    ],', 'px(bar.top() + TAB_HEIGHT * 2.0),\n                    ],', APP,
     ["the_insert_marker_sits_on_the_gap_the_tab_would_land_in"]),
    ('E1 錄影排除沒推給其他視窗', 'src/app.rs', 'other.capture_hidden = capture_of(other, wanted).0;', 'other.capture_hidden = other.capture_hidden;', APP,
     ['hiding_from_capture_covers_every_window_at_once']),
    ('E2 其他視窗的錄影排除推反了', 'src/app.rs', 'other.capture_hidden = capture_of(other, wanted).0;', 'other.capture_hidden = capture_of(other, !wanted).0;', APP,
     ['hiding_from_capture_covers_every_window_at_once']),
    ('U1 新視窗建立時就顯示', 'src/app/multi.rs', '.with_visible(false)', '.with_visible(true)', APP,
     ['a_new_window_stays_hidden_until_it_has_been_found']),
    ('U2 找到新視窗後沒有顯示', 'src/app/multi.rs', 'ViewportCommand::Visible(true)', 'ViewportCommand::Visible(false)', APP,
     ['a_new_window_stays_hidden_until_it_has_been_found']),
    ('U3 縮影建立時就顯示', 'src/app/tabdrag.rs', '.with_visible(false)', '.with_visible(true)', ['--lib', 'app::tabdrag::'],
     ['a_ghost_is_created_hidden']),
    ('U4 縮影留著標題列樣式', 'src/win32.rs', '& !frame | WS_POPUP', '| WS_POPUP', ['--lib', 'win32::'],
     ['a_ghost_has_no_native_frame_left_to_draw']),
    ('U5 拿掉標題列樣式後沒叫系統重算', 'src/win32.rs',
     'SetWindowPos(hwnd, null_mut(), 0, 0, 0, 0, flags);\n DwmSetWindowAttribute', 'DwmSetWindowAttribute', ['--lib', 'win32::'],
     ['a_ghost_has_no_native_frame_left_to_draw']),
    ("N36 搜尋高亮畫在字上面", "src/layout.rs", "visuals.mesh.indices[visuals.glyph_index_start..].rotate_right(added);", "", APP,
     ["find_marks_cover_inline_code_backgrounds_but_not_text_or_selection"]),
    ("N37 搜尋高亮被行內程式碼的底色蓋住", "src/layout.rs", "visuals.mesh.indices[visuals.glyph_index_start..].rotate_right(added);", "visuals.mesh.indices.rotate_right(added);", APP,
     ["find_marks_cover_inline_code_backgrounds_but_not_text_or_selection"]),
    ("N38 選取反白被搜尋高亮蓋住", "src/layout.rs", "visuals.glyph_index_start += added;", "", APP,
     ["find_marks_cover_inline_code_backgrounds_but_not_text_or_selection"]),
    ("N39 換行後的高亮位置沒扣掉行的位置", "src/layout.rs", "add_colored_rect(rect.translate(-origin), color)", "add_colored_rect(rect.translate(-origin * 0.0), color)", UNIT,
     ["marks_land_on_their_characters_in_every_row"]),
    ("N40 加了高亮沒更新網格範圍", "src/layout.rs", "visuals.mesh_bounds = visuals.mesh.calc_bounds();", "", UNIT,
     ["marks_land_on_their_characters_in_every_row"]),
]


def find(text, old):
    """`old` 出現的位置。不管空白和換行，右括號前多一個逗號也算（rustfmt 會這樣改）。"""
    parts = []
    for char in "".join(old.split()):
        if char in ")]}":
            parts.append(r",?\s*")
        parts.append(re.escape(char) + r"\s*")
    parts[-1] = parts[-1].removesuffix(r"\s*")
    return list(re.finditer("".join(parts), text))


def cargo_test(crate, args):
    run = subprocess.run(
        ["cargo", "test", *args], cwd=crate, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=1200, creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )
    return run.returncode, run.stdout + run.stderr


def copy_crate(number):
    """第 `number` 個複本：原始碼照抄，建置資料夾留著（下次就快）。"""
    copy = CRATE / "target" / "mutants" / str(number)
    copy.mkdir(parents=True, exist_ok=True)
    for name in ("src", "tests"):
        shutil.rmtree(copy / name, ignore_errors=True)
        # 不保留修改時間：時間是舊的，cargo 會以為沒變，拿上次突變的成品來測
        shutil.copytree(CRATE / name, copy / name, copy_function=shutil.copyfile)
    for name in ("Cargo.toml", "Cargo.lock"):
        shutil.copy(CRATE / name, copy / name)
    # 自成一個 workspace，不往上找
    with open(copy / "Cargo.toml", "a", encoding="utf-8") as manifest:
        manifest.write("\n[workspace]\n")
    return copy


def run_one(crate, mutation):
    name, rel, old, new, args, expected = mutation
    path = crate / rel
    text = path.read_bytes().decode("utf-8").replace("\r\n", "\n")
    found = find(text, old)
    if len(found) != 1:
        return False, f"{name}: 找不到要改的地方（{len(found)} 處）"
    start, end = found[0].span()
    try:
        path.write_bytes((text[:start] + new + text[end:]).encode("utf-8"))
        code, out = cargo_test(crate, args)
        if "LNK1104" in out or "exit code: 1104" in out:  # 執行檔剛好被別的程式（例如防毒）占住
            time.sleep(3)
            code, out = cargo_test(crate, args)
    finally:
        path.write_bytes(text.encode("utf-8"))
    failed = sorted(set(re.findall(r"^test (\S+) \.\.\. FAILED", out, re.M)))
    short = [f.rsplit("::", 1)[-1] for f in failed]
    if "error[E" in out or "could not compile" in out:
        return False, f"{name}: 編譯失敗\n" + "\n".join(re.findall(r"^error.*$", out, re.M)[:3])
    caught = code != 0 and any(e in f for e in expected for f in short)
    return caught, f"{name}: {'抓到' if caught else '沒抓到'}；失敗的測試 {short}"


def worker(number, jobs, results):
    crate = copy_crate(number)
    code, out = cargo_test(crate, ["--lib", "--test", "layout_qt"])
    if code != 0:
        results.append((-1, False, f"沒有突變時測試就沒過（第 {number} 個複本）：\n{out[-1500:]}"))
        return
    while True:
        try:
            index, mutation = jobs.get_nowait()
        except queue.Empty:
            return
        ok, line = run_one(crate, mutation)
        results.append((index, ok, line))
        print(line, flush=True)


def main():
    chosen = [m for m in MUTATIONS if not ONLY or m[0].split()[0] in ONLY]
    jobs = queue.Queue()
    for job in enumerate(chosen):
        jobs.put(job)
    results = []
    threads = [threading.Thread(target=worker, args=(n, jobs, results)) for n in range(min(WORKERS, len(chosen)))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    results.sort(key=lambda r: r[0])
    lines = [line for _, _, line in results]
    ok = len(results) == len(chosen) and all(ok for _, ok, _ in results)
    lines.append(f"全部抓到（{len(chosen)} 個）" if ok else f"有突變沒抓到，或沒跑完（{len(results)}/{len(chosen)}）")
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(lines[-1])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
