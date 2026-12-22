//! 照原版（Qt）的規則換行。
//!
//! egui 自己的換行和 Qt 有兩點不同，會讓同一段字斷在不同地方：
//! 1. egui 連行尾的空白也算寬度，空白超出就把前一個字移到下一行；Qt 的行尾空白可以超出行寬。
//! 2. 可斷行的位置不同。Qt 照 Unicode 斷行規則（UAX #14）：中文字之間、空白之後、`/` `-` 之後
//!    可以斷，`，。）」` 這類收尾標點前面、`（「` 這類開頭標點後面不能斷。
//!
//! 做法：先不換行排一次拿到每個字的位置，照 Qt 的規則挑出斷行點，再把每一行各自排好、
//! 用 egui 的 `Galley::concat` 接起來。接起來的 galley 字元數和原文一樣（斷行處沒有插入字元），
//! 選取、搜尋高亮、連結的字元位置都不必換算。

use std::ops::Range;
use std::sync::Arc;

use eframe::egui::Galley;
use eframe::egui::text::{ByteIndex, LayoutJob, LayoutSection};
use eframe::epaint::text::FontsView;

/// 排一段字，寬度超過 `job.wrap.max_width` 時照 Qt 的規則換行。
pub fn layout(fonts: &mut FontsView<'_>, mut job: LayoutJob) -> Arc<Galley> {
    let width = job.wrap.max_width;
    if !width.is_finite() {
        return fonts.layout_job(job);
    }
    job.wrap.max_width = f32::INFINITY;
    let flat = fonts.layout_job(job.clone());

    // 每一段（硬換行分開的）各自找斷行點；`lines` 是每一行在原文的位元組範圍，和它是否以換行結尾
    let mut lines: Vec<(Range<usize>, bool)> = Vec::new();
    let mut byte = 0;
    for row in &flat.rows {
        let chars: Vec<char> = row.glyphs.iter().map(|g| g.chr).collect();
        // Qt 量字寬：每個字的前進寬度捨去到 1/64 像素再累加。egui 給的字位置對齊了整數像素，
        // 一串等寬字下來會比 Qt 少零點幾像素，剛好卡在行寬邊上的字就會斷在不同地方
        let mut left = Vec::with_capacity(chars.len());
        let mut right = Vec::with_capacity(chars.len());
        let mut x = row.glyphs.first().map_or(0.0, |g| g.pos.x);
        for glyph in &row.glyphs {
            left.push(x);
            x += (glyph.advance_width * 64.0).floor() / 64.0;
            right.push(x);
        }
        let mut starts = vec![0];
        starts.extend(breaks(&chars, &left, &right, width));
        starts.push(chars.len());
        for pair in starts.windows(2) {
            let len: usize = chars[pair[0]..pair[1]].iter().map(|c| c.len_utf8()).sum();
            lines.push((byte..byte + len, false));
            byte += len;
        }
        if row.ends_with_newline {
            if let Some(last) = lines.last_mut() {
                last.1 = true;
            }
            byte += 1;
        }
    }
    if lines.len() == flat.rows.len() {
        // 沒有要換行的地方：不換行的結果就是答案
        return flat;
    }
    let galleys: Vec<Arc<Galley>> = lines.iter().map(|(range, _)| fonts.layout_job(slice(&job, range.clone()))).collect();
    let mut merged = Galley::concat(Arc::new(job), &galleys, flat.pixels_per_point);
    // concat 以為每一段之間都有一個換行字元；換行處其實沒有，改回來字元位置才對得上
    for (row, (_, newline)) in merged.rows.iter_mut().zip(&lines) {
        row.ends_with_newline = *newline;
    }
    Arc::new(merged)
}

/// 取出原文 `range` 這一段的排版工作（樣式照舊，不換行）。
fn slice(job: &LayoutJob, range: Range<usize>) -> LayoutJob {
    let mut part = LayoutJob {
        text: job.text[range.clone()].to_owned(),
        wrap: job.wrap,
        break_on_newline: job.break_on_newline,
        halign: job.halign,
        justify: job.justify,
        round_output_to_gui: job.round_output_to_gui,
        ..LayoutJob::default()
    };
    part.wrap.max_width = f32::INFINITY;
    for section in &job.sections {
        let (from, to) = (section.byte_range.start.0, section.byte_range.end.0);
        let (start, end) = (from.max(range.start), to.min(range.end));
        if start < end || (range.is_empty() && (from..=to).contains(&range.start)) {
            part.sections.push(LayoutSection {
                // 段首縮排只給第一行
                leading_space: if from >= range.start { section.leading_space } else { 0.0 },
                byte_range: ByteIndex(start - range.start)..ByteIndex(end.max(start) - range.start),
                ..section.clone()
            });
        }
    }
    if part.sections.is_empty()
        && let Some(section) = job.sections.iter().rev().find(|s| s.byte_range.start.0 <= range.start)
    {
        // 空行：沒有涵蓋它的樣式段時用前一段的字型撐出行高
        part.sections.push(LayoutSection { leading_space: 0.0, byte_range: ByteIndex(0)..ByteIndex(0), ..section.clone() });
    }
    part
}

/// 一段（不含換行字元）的斷行點：回傳每一個新行開頭的字元索引。`left`、`right` 是每個字的左右緣。
/// 第一行從 0 算起（含段首縮排），之後每行從該行第一個字的左緣算起。行尾的空白不算寬度；
/// 一行裡找不到可以斷的地方時，從放不下的那個字前面斷（Qt 的 WrapAtWordBoundaryOrAnywhere）。
fn breaks(chars: &[char], left: &[f32], right: &[f32], width: f32) -> Vec<usize> {
    let mut found = Vec::new();
    let mut start = 0;
    loop {
        let origin = if found.is_empty() { 0.0 } else { left[start] };
        let mut candidate = None;
        let mut next = None;
        for i in start..chars.len() {
            if i > start && can_break(i.checked_sub(2).map(|j| chars[j]), chars[i - 1], chars[i]) {
                candidate = Some(i);
            }
            if is_space(chars[i]) {
                continue;
            }
            if i > start && right[i] - origin > width {
                next = Some(candidate.unwrap_or(i));
                break;
            }
        }
        let Some(at) = next else { return found };
        found.push(at);
        start = at;
    }
}

/// 斷行時的字元類別。原版 Qt 斷行的地方：Unicode 斷行規則（UAX #14）允許的位置，
/// 再加上一般空白之後（不管後面接什麼）。類別、下面的表和 `can_break` 裡的例外是照 Qt 實測分出來的
/// （tools/qtbreaks.py，結果在 tests/data/qt_line_breaks.txt）。
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Class {
    /// 英文字母和大部分符號：`a` `#` `&` `@` `_`
    Alpha,
    Numeric,
    /// `.` `,` `:` `;` `)` `]`
    Infix,
    /// 收尾標點、不能放行首的字：`!` `?` `}` `/` `，` `。` `）` `」` `…` `ー` 小假名
    Close,
    /// `(` `[` `{`
    Open,
    /// `"` `'` `“` `‘`
    Quote,
    Hyphen,
    /// 前綴符號：`\` `$` `+`
    Prefix,
    /// 後綴符號：`%`
    Postfix,
    /// `|`
    Bar,
    /// 中日文字
    Ideographic,
    /// 全形開頭標點：`（` `「` `『` `【`
    OpenWide,
    /// `”` `’`
    QuoteClose,
    EmDash,
    EnDash,
    /// 不可斷的空白
    Glue,
    /// 一般空白：之後一律可以斷，行尾可以超出行寬
    Space,
}

/// `BREAK[前][後]`：兩個字直接相鄰時，後一個字前面可以斷行嗎。順序和 [`Class`] 一樣。
const BREAK: [[bool; 17]; 17] = [
    [false, false, false, false, false, false, false, false, false, false, true, true, false, true, false, false, false], // Alpha
    [false, false, false, false, false, false, false, false, false, false, true, true, false, true, false, false, false], // Numeric
    [false, false, false, false, true, false, false, true, true, false, true, true, false, true, false, false, false], // Infix
    [true, true, false, false, true, false, false, true, true, false, true, true, false, true, false, false, false], // Close
    [false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false], // Open
    [false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false], // Quote
    [false, false, false, false, true, false, false, true, true, false, true, true, false, true, false, true, false], // Hyphen
    [false, false, false, false, true, false, false, true, true, false, false, true, false, true, false, false, false], // Prefix
    [false, false, false, false, true, false, false, true, true, false, true, true, false, true, false, false, false], // Postfix
    [true, true, false, false, true, false, false, true, true, false, true, true, false, true, false, true, false], // Bar
    [true, true, false, false, true, false, false, true, false, false, true, true, false, true, false, false, false], // Ideographic
    [false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false], // OpenWide
    [false, false, false, false, false, false, false, false, false, false, true, false, false, false, false, false, false], // QuoteClose
    [true, true, false, false, true, false, false, true, true, false, true, true, false, false, false, false, false], // EmDash
    [false, true, false, false, true, false, false, true, true, false, true, true, false, true, false, true, false], // EnDash
    [false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false], // Glue
    [true, true, true, true, true, true, true, true, true, true, true, true, true, true, true, true, false], // Space
];

/// 可以斷行的空白（不含不斷行空白）。
pub(crate) fn is_space(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\u{1680}' | '\u{2000}'..='\u{2006}' | '\u{2008}'..='\u{200a}' | '\u{205f}' | '\u{3000}')
}

fn class(c: char) -> Class {
    match c {
        c if is_space(c) => Class::Space,
        '\u{a0}' | '\u{2007}' | '\u{202f}' | '\u{2060}' | '\u{feff}' => Class::Glue,
        '0'..='9' => Class::Numeric,
        '.' | ',' | ':' | ';' | ')' | ']' => Class::Infix,
        '!' | '?' | '}' | '/' | '…' | '‥' | '‼' | '、' | '。' | '，' | '．' | '：' | '；' | '！' | '？' | '）' | '］' | '｝'
        | '」' | '』' | '】' | '〕' | '〉' | '》' | '〗' | '〙' | '〛' | '｡' | '､' | 'ー' | '々' | '〻' | 'ゝ' | 'ゞ' | 'ヽ'
        | 'ヾ' | 'ぁ' | 'ぃ' | 'ぅ' | 'ぇ' | 'ぉ' | 'っ' | 'ゃ' | 'ゅ' | 'ょ' | 'ゎ' | 'ァ' | 'ィ' | 'ゥ' | 'ェ' | 'ォ' | 'ッ'
        | 'ャ' | 'ュ' | 'ョ' | 'ヮ' | 'ヵ' | 'ヶ' => Class::Close,
        '(' | '[' | '{' => Class::Open,
        '"' | '\'' | '“' | '‘' | '«' | '»' | '‹' | '›' => Class::Quote,
        '-' => Class::Hyphen,
        '\\' | '$' | '+' | '£' | '¥' | '€' | '₩' => Class::Prefix,
        '%' | '‰' | '°' | '¢' => Class::Postfix,
        '|' | '\u{ad}' | '‐' | '‒' => Class::Bar,
        '（' | '［' | '｛' | '「' | '『' | '【' | '〔' | '〈' | '《' | '〖' | '〘' | '〚' => Class::OpenWide,
        '”' | '’' => Class::QuoteClose,
        '—' => Class::EmDash,
        '–' => Class::EnDash,
        c if is_ideographic(c) => Class::Ideographic,
        _ => Class::Alpha,
    }
}

fn is_ideographic(c: char) -> bool {
    matches!(c as u32,
        0x1100..=0x115F // 諺文字母
        | 0x2E80..=0x2FFF // 部首
        | 0x3003..=0x3007 | 0x3012..=0x3013 | 0x3020..=0x303F // 中日韓符號
        | 0x3040..=0x30FF // 假名
        | 0x3100..=0x31FF // 注音、片假名延伸
        | 0x3200..=0x4DBF // 圈字、擴充 A
        | 0x4E00..=0x9FFF // 中日韓統一表意文字
        | 0xA000..=0xA4CF // 彝文
        | 0xAC00..=0xD7AF // 諺文音節
        | 0xF900..=0xFAFF // 相容表意文字
        | 0xFE30..=0xFE4F // 直排標點
        | 0xFF01..=0xFF60 // 全形字母數字
        | 0x1F000..=0x1FAFF // 表情符號
        | 0x20000..=0x3FFFD // 擴充 B 之後
    )
}

/// 整段文字（可含換行字元）裡，第 `i` 個字前面是不是斷行點（可以斷行，或前面一個字是可斷行的空白）。
/// 段落開頭、換行字元前後都不算。
pub(crate) fn break_before(chars: &[char], i: usize) -> bool {
    if i == 0 || i >= chars.len() || chars[i] == '\n' || chars[i - 1] == '\n' {
        return false;
    }
    let prev = i.checked_sub(2).map(|j| chars[j]).filter(|&c| c != '\n');
    can_break(prev, chars[i - 1], chars[i])
}

/// `before` 和 `after` 之間可以斷行嗎；`prev` 是 `before` 前面的那個字，段落開頭是 `None`
/// （Qt 在段落開頭的斷法和在空白後面一樣）。表是前一個字為空白時的結果，
/// 前一個字是別的字時有幾種例外。
fn can_break(prev: Option<char>, before: char, after: char) -> bool {
    let prev_class = prev.map_or(Class::Space, class);
    // 字的開頭：段落開頭、一般空白或不斷行空白之後（全形空白在這裡算漢字）
    let word_start = prev != Some('\u{3000}') && matches!(prev_class, Class::Space | Class::Glue);
    let (b, a) = (class(before), class(after));
    match (b, a) {
        // 字首的連字號黏著後面的字（「 -a」），字中間的連字號後面可以斷（「x-a」）；
        // 短破折號對英文字一樣，對數字剛好相反
        (Class::Hyphen | Class::EnDash, Class::Alpha) => !word_start,
        (Class::EnDash, Class::Numeric) => word_start,
        // 數字或左括號後面的 `.,:;` 不和後面的 `$`、`+`、`\` 拆開
        (Class::Infix, Class::Prefix) if matches!(before, '.' | ',' | ':' | ';') => {
            !matches!(prev_class, Class::Numeric | Class::Open | Class::OpenWide)
        }
        // 「1/2」
        (Class::Close, Class::Numeric) if before == '/' => prev_class != Class::Numeric,
        // 右引號後面接漢字：前一個字是空白或東亞文字才能斷（「中”中」可以、「x”中」不行）
        (Class::QuoteClose, Class::Ideographic) => prev_class == Class::Space || prev.is_some_and(is_east_asian),
        _ => BREAK[b as usize][a as usize],
    }
}

/// 東亞寬字元（漢字、假名、諺文、全形標點和符號）。
fn is_east_asian(c: char) -> bool {
    is_ideographic(c) || matches!(c as u32, 0x3000..=0x303F | 0xFE10..=0xFE19 | 0xFF00..=0xFF60 | 0xFFE0..=0xFFE6)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 每個字寬 10 的位置。
    fn positions(text: &str) -> (Vec<char>, Vec<f32>, Vec<f32>) {
        let chars: Vec<char> = text.chars().collect();
        let left: Vec<f32> = (0..chars.len()).map(|i| i as f32 * 10.0).collect();
        let right: Vec<f32> = left.iter().map(|x| x + 10.0).collect();
        (chars, left, right)
    }

    /// 前面是空白（或段落開頭）時，`a` 和 `b` 之間可以斷行嗎。
    fn pair(a: char, b: char) -> bool {
        can_break(None, a, b)
    }

    fn lines(text: &str, width: f32) -> Vec<String> {
        let (chars, left, right) = positions(text);
        let mut starts = vec![0];
        starts.extend(breaks(&chars, &left, &right, width));
        starts.push(chars.len());
        starts.windows(2).map(|w| chars[w[0]..w[1]].iter().collect()).collect()
    }

    #[test]
    fn trailing_space_may_overflow() {
        // 「abcd 」剛好 4 個字寬 + 一個空白：空白超出不算，下一個字才換行
        assert_eq!(lines("abcd efgh", 40.0), ["abcd ", "efgh"]);
    }

    #[test]
    fn words_move_whole_to_the_next_line() {
        assert_eq!(lines("ab cdef", 50.0), ["ab ", "cdef"]);
    }

    #[test]
    fn a_word_too_long_breaks_anywhere() {
        assert_eq!(lines("abcdefgh", 30.0), ["abc", "def", "gh"]);
    }

    #[test]
    fn ideographs_break_between_any_two() {
        assert_eq!(lines("中文換行測試", 30.0), ["中文換", "行測試"]);
    }

    #[test]
    fn closing_punctuation_never_starts_a_line() {
        // 「，」不能在行首，連前一個字一起移下去
        assert_eq!(lines("中文換，行", 30.0), ["中文", "換，行"]);
    }

    #[test]
    fn opening_punctuation_never_ends_a_line() {
        assert_eq!(lines("中文「換行", 30.0), ["中文", "「換行"]);
    }

    #[test]
    fn break_after_slash_and_after_a_hyphen_inside_a_word() {
        assert_eq!(lines("aaa/bbb", 50.0), ["aaa/", "bbb"]);
        assert_eq!(lines("aaa-bbb", 50.0), ["aaa-", "bbb"]);
    }

    #[test]
    fn a_hyphen_starting_a_word_sticks_to_it() {
        // 「 -bbbb」的 `-` 前面是空白：不在 `-` 後面斷，整個字移到下一行
        assert_eq!(lines("aa -bbbb", 60.0), ["aa ", "-bbbb"]);
        assert!(!can_break(None, '-', 'b'));
        assert!(can_break(Some('a'), '-', 'b'));
        // 短破折號對數字剛好相反
        assert!(can_break(Some(' '), '–', '1'));
        assert!(!can_break(Some('a'), '–', '1'));
        // 全形空白後面不算字首
        assert!(can_break(Some('\u{3000}'), '-', 'b'));
    }

    #[test]
    fn numbers_keep_their_punctuation() {
        assert!(can_break(Some('a'), '/', '2'));
        assert!(!can_break(Some('1'), '/', '2'));
        assert!(can_break(Some('a'), '.', '$'));
        assert!(!can_break(Some('1'), '.', '$'));
        assert!(!can_break(Some('('), ',', '+'));
    }

    #[test]
    fn closing_quote_before_ideographs_breaks_only_after_east_asian_text() {
        assert!(can_break(Some('中'), '”', '中'));
        assert!(can_break(Some('。'), '’', '文'));
        assert!(can_break(Some(' '), '”', '中'));
        assert!(!can_break(Some('x'), '”', '中'));
        assert!(!can_break(Some('1'), '’', '中'));
    }

    #[test]
    fn no_break_between_letters_and_ascii_punctuation() {
        assert!(!pair('f', '('));
        assert!(!pair(')', 'x'));
        assert!(!pair('a', '.'));
        assert!(!pair('.', 'b'));
        assert!(!pair('1', '%'));
        assert!(!pair('-', '1'));
    }

    #[test]
    fn breaks_around_ideographs_and_wide_punctuation() {
        assert!(pair('中', 'a'));
        assert!(pair('a', '中'));
        assert!(pair('，', 'a'));
        assert!(pair('a', '（'));
        assert!(!pair('（', '中'));
        assert!(!pair('中', '。'));
        // 一般空白之後一律可以斷，連 `)` `.` 也一樣（原版在 `接受 .txt` 這種地方就是這樣斷）
        assert!(pair(' ', ')'));
        assert!(pair(' ', '.'));
        assert!(!pair('a', ' '));
    }

    #[test]
    fn no_break_at_non_breaking_space() {
        assert!(!pair('a', '\u{a0}'));
        assert!(!pair('\u{a0}', 'b'));
    }

    #[test]
    fn first_line_counts_from_zero_later_lines_from_their_start() {
        // 段首縮排 15：第一行的第一個字從 15 開始
        let chars: Vec<char> = "abcdef".chars().collect();
        let left: Vec<f32> = (0..6).map(|i| 15.0 + i as f32 * 10.0).collect();
        let right: Vec<f32> = left.iter().map(|x| x + 10.0).collect();
        // 若第一行也從第一個字算起，a–d 都放得下；從 0 算起只放得下 a、b
        assert_eq!(breaks(&chars, &left, &right, 40.0), [2]);
    }
}

#[cfg(test)]
mod qt_table {
    use super::*;

    /// 原版 Qt 排版的實測，由 tools/qtbreaks.py 產生。第一行列出受測的字元（十六進位碼位）；
    /// 之後每行是「前一個字 前字 位元」：位元的第 i 位是前字和第 i 個受測字元之間可否斷行。
    const TABLE: &str = include_str!("../tests/data/qt_line_breaks.txt");

    fn hex_char(text: &str) -> char {
        char::from_u32(u32::from_str_radix(text, 16).unwrap()).unwrap()
    }

    #[test]
    fn matches_qt_for_every_pair_after_every_context() {
        let mut lines = TABLE.lines().filter(|l| !l.is_empty());
        let chars: Vec<char> = lines.next().unwrap().split(' ').map(hex_char).collect();
        let mut wrong = Vec::new();
        let mut checked = 0;
        for line in lines {
            let parts: Vec<&str> = line.split(' ').collect();
            let (prev, a) = (hex_char(parts[0]), hex_char(parts[1]));
            let bits = u128::from_str_radix(parts[2], 16).unwrap();
            for (i, &b) in chars.iter().enumerate() {
                let qt = bits >> i & 1 == 1;
                checked += 1;
                if can_break(Some(prev), a, b) != qt {
                    wrong.push(format!("{prev:?}{a:?}{b:?} qt={qt}"));
                }
            }
        }
        assert_eq!(checked, chars.len().pow(3));
        assert!(wrong.is_empty(), "{} mismatches:\n{}", wrong.len(), wrong.join("\n"));
    }
}
