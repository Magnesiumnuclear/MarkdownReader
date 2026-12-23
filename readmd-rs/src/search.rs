//! Ctrl+F 搜尋的純邏輯（對應 `find_bar.py` 與 Qt `QTextDocument::find` 的比對語意）。
//!
//! 文件被切成一個個「文字單位」（標題、段落、表格格子、程式碼區塊……，與畫面上的
//! 文字同源）；命中不跨單位，位置以字元（Unicode 純量值）為單位。

use std::ops::Range;
use std::time::Instant;

use crate::config;

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct SearchOptions {
    pub case_sensitive: bool,
    pub whole_words: bool,
}

/// 一筆命中：第幾個文字單位、從第幾個字元開始、幾個字元長。
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Match {
    pub unit: usize,
    pub start: usize,
    pub len: usize,
}

/// 文件中的一個位置（第幾個單位的第幾個字元），用來決定「從哪裡之後開始找」。
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord)]
pub struct Position {
    pub unit: usize,
    pub char: usize,
}

/// 不分大小寫時逐字轉小寫；轉出來超過一個字元的（例如 `İ`）保持原字，避免位置錯開。
/// 不換行空格當成一般空格（Qt 的 find 也是這樣）。
fn fold(c: char, case_sensitive: bool) -> char {
    let c = if c == '\u{a0}' { ' ' } else { c };
    if case_sensitive {
        return c;
    }
    let mut lower = c.to_lowercase();
    match (lower.next(), lower.next()) {
        (Some(single), None) => single,
        _ => c,
    }
}

/// 在一段文字裡找所有不重疊的命中，回傳字元範圍。
///
/// 照 Qt 的做法：命中後從命中結尾繼續找；全字不成立時從「該候選結尾再後一個字元」繼續找。
/// 全字的條件：命中前一個字元與後一個字元都不是字母或數字（底線算分隔、連續中文算一個詞）。
pub fn find_all(text: &str, needle: &str, options: SearchOptions) -> Vec<Range<usize>> {
    if needle.is_empty() {
        return Vec::new();
    }
    let hay: String = text
        .chars()
        .map(|c| fold(c, options.case_sensitive))
        .collect();
    let pattern: String = needle
        .chars()
        .map(|c| fold(c, options.case_sensitive))
        .collect();
    let pattern_chars = pattern.chars().count();
    let mut found = Vec::new();
    let (mut byte_from, mut char_from) = (0usize, 0usize);
    while byte_from <= hay.len() {
        let Some(relative) = hay[byte_from..].find(&pattern) else {
            break;
        };
        let start_byte = byte_from + relative;
        let start = char_from + hay[byte_from..start_byte].chars().count();
        let end_byte = start_byte + pattern.len();
        let end = start + pattern_chars;
        if options.whole_words && !is_whole_word(&hay, start_byte, end_byte) {
            match hay[end_byte..].chars().next() {
                Some(next) => {
                    byte_from = end_byte + next.len_utf8();
                    char_from = end + 1;
                }
                None => break,
            }
            continue;
        }
        found.push(start..end);
        byte_from = end_byte;
        char_from = end;
    }
    found
}

fn is_whole_word(hay: &str, start: usize, end: usize) -> bool {
    let before = hay[..start].chars().next_back();
    let after = hay[end..].chars().next();
    !before.is_some_and(char::is_alphanumeric) && !after.is_some_and(char::is_alphanumeric)
}

/// 依文件順序在所有單位裡找。
pub fn find_in_units<'a>(
    units: impl IntoIterator<Item = &'a str>,
    needle: &str,
    options: SearchOptions,
) -> Vec<Match> {
    units
        .into_iter()
        .enumerate()
        .flat_map(|(unit, text)| {
            find_all(text, needle, options)
                .into_iter()
                .map(move |r| Match {
                    unit,
                    start: r.start,
                    len: r.end - r.start,
                })
        })
        .collect()
}

/// 搜尋列的狀態：輸入、選項、命中清單、目前是哪一筆、還在等的防抖。
#[derive(Debug, Default)]
pub struct FindState {
    input: String,
    options: SearchOptions,
    matches: Vec<Match>,
    current: Option<usize>,
    deadline: Option<Instant>,
}

impl FindState {
    pub fn new(options: SearchOptions) -> Self {
        Self {
            options,
            ..Self::default()
        }
    }

    pub fn input(&self) -> &str {
        &self.input
    }

    pub fn options(&self) -> SearchOptions {
        self.options
    }

    pub fn matches(&self) -> &[Match] {
        &self.matches
    }

    pub fn current_index(&self) -> Option<usize> {
        self.current
    }

    pub fn current_match(&self) -> Option<Match> {
        self.current.and_then(|i| self.matches.get(i).copied())
    }

    /// 防抖還在等嗎（還在等就要繼續要求重繪，時間到時才比對得到）。
    pub fn pending_deadline(&self) -> Option<Instant> {
        self.deadline
    }

    /// 輸入框文字改變：清空立刻生效；否則等 120 ms 才比對（每次輸入重新計時）。
    pub fn set_input(&mut self, text: &str, now: Instant) {
        if text == self.input {
            return;
        }
        self.input = text.to_owned();
        if text.is_empty() {
            self.deadline = None;
            self.matches.clear();
            self.current = None;
        } else {
            self.deadline = Some(now + config::FIND_DEBOUNCE);
        }
    }

    /// 防抖時間到了沒。
    pub fn is_due(&self, now: Instant) -> bool {
        self.deadline.is_some_and(|d| now >= d)
    }

    /// 重新比對整份文件，目前筆設成「`anchor` 之後（含）的第一筆」，都在前面就回到第一筆。
    pub fn recompute<'a>(&mut self, units: impl IntoIterator<Item = &'a str>, anchor: Position) {
        self.deadline = None;
        self.matches = find_in_units(units, &self.input, self.options);
        self.current = if self.matches.is_empty() {
            None
        } else {
            let first_after = self.matches.iter().position(|m| {
                Position {
                    unit: m.unit,
                    char: m.start,
                } >= anchor
            });
            Some(first_after.unwrap_or(0))
        };
    }

    /// Enter／Shift+Enter：先兌現還在等的防抖，再循環前進或後退一筆。
    pub fn step<'a>(
        &mut self,
        forward: bool,
        units: impl IntoIterator<Item = &'a str> + Clone,
        anchor: Position,
    ) {
        let flushed = self.deadline.is_some();
        if flushed {
            self.recompute(units.clone(), anchor);
        }
        if self.matches.is_empty() {
            if !flushed {
                self.recompute(units, anchor);
            }
            return;
        }
        let len = self.matches.len();
        let current = self.current.unwrap_or(0);
        self.current = Some(if forward {
            (current + 1) % len
        } else {
            (current + len - 1) % len
        });
    }

    /// 切換選項：不進防抖，立刻重算。
    pub fn set_options<'a>(
        &mut self,
        options: SearchOptions,
        units: impl IntoIterator<Item = &'a str>,
        anchor: Position,
    ) {
        self.options = options;
        self.recompute(units, anchor);
    }

    /// 只改選項、不重算（搜尋列沒開時用）。
    pub fn set_options_silently(&mut self, options: SearchOptions) {
        self.options = options;
    }

    /// 關閉搜尋列：清命中與計時器，輸入框文字保留。
    ///
    /// 回傳閱讀區游標該停的位置：目前那筆命中的結尾。原版跳到命中時把它整個選起來
    /// （錨點在開頭、游標在結尾），關閉時取消選取、游標留在結尾，
    /// 所以再開搜尋列時是從「目前那筆之後」找起。
    pub fn deactivate(&mut self) -> Option<Position> {
        let end = self.current_match().map(|m| Position {
            unit: m.unit,
            char: m.start + m.len,
        });
        self.deadline = None;
        self.matches.clear();
        self.current = None;
        end
    }

    /// 狀態文字：沒有搜尋詞是空字串、沒有命中是「無相符」、否則「目前 / 總數」。
    pub fn status_text(&self) -> String {
        if self.input.is_empty() {
            String::new()
        } else if self.matches.is_empty() {
            "無相符".to_owned()
        } else {
            format!(
                "{} / {}",
                self.current.map_or(0, |c| c + 1),
                self.matches.len()
            )
        }
    }
}

/// 跳到命中時：命中靠近上下邊緣（各 1/6 視窗高）或在畫面外，就捲到讓它垂直置中。
/// 回傳要加到捲動位置上的量；已在中段或視窗太矮時回 `None`。座標都相對於可視區頂端。
pub fn center_delta(view_h: f32, top: f32, height: f32) -> Option<f32> {
    let band = (view_h / 6.0).floor().max(height * 2.0);
    if band * 2.0 + height >= view_h {
        return None;
    }
    let bottom = top + height;
    if top >= band && bottom <= view_h - band {
        return None;
    }
    Some(top + height / 2.0 - (view_h / 2.0).floor())
}

/// 搜尋列蓋住目前命中時要捲多少（正值＝內容往上捲）。
/// 兩個方向都捲得動時挑距離短的，平手往上；兩邊都到底就不動。
pub fn reveal_delta(bar: (f32, f32), target: (f32, f32), value: f32, max: f32) -> Option<f32> {
    let (bar_top, bar_bottom) = bar;
    let (target_top, target_bottom) = target;
    if target_bottom <= bar_top || target_top >= bar_bottom {
        return None;
    }
    const MARGIN: f32 = 8.0;
    let push_up = target_bottom - bar_top + MARGIN;
    let push_down = bar_bottom - target_top + MARGIN;
    let can_up = value + push_up <= max;
    let can_down = value - push_down >= 0.0;
    if can_up && (!can_down || push_up <= push_down) {
        Some(push_up)
    } else if can_down {
        Some(-push_down)
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    const FIND_OPTIONS_DOC: [&str; 4] = [
        "Cat",
        "cat category concat cat.",
        "The the THE theme",
        "搜尋 搜尋列 全文搜尋",
    ];

    fn count(needle: &str, case_sensitive: bool, whole_words: bool) -> usize {
        find_in_units(
            FIND_OPTIONS_DOC,
            needle,
            SearchOptions {
                case_sensitive,
                whole_words,
            },
        )
        .len()
    }

    fn texts(needle: &str, case_sensitive: bool) -> std::collections::BTreeSet<String> {
        let options = SearchOptions {
            case_sensitive,
            whole_words: false,
        };
        find_in_units(FIND_OPTIONS_DOC, needle, options)
            .iter()
            .map(|m| {
                FIND_OPTIONS_DOC[m.unit]
                    .chars()
                    .skip(m.start)
                    .take(m.len)
                    .collect()
            })
            .collect()
    }

    fn zeta_doc() -> Vec<String> {
        std::iter::once("搜尋效能".to_owned())
            .chain((0..400).map(|i| format!("第 {i} 段 zeta 內容。")))
            .collect()
    }

    #[test]
    fn defaults_are_off() {
        // 原標籤：預設不區分大小寫、不限全字
        assert_eq!(
            SearchOptions::default(),
            SearchOptions {
                case_sensitive: false,
                whole_words: false
            }
        );
    }

    #[test]
    fn case_sensitive_filters_the_and_whole_word_combines() {
        // 原標籤：區分大小寫會濾掉 The / THE；兩個選項可以同時生效
        assert_eq!(count("the", false, false), 4);
        assert_eq!(count("the", true, false), 2);
        assert_eq!(count("the", true, true), 1);
    }

    #[test]
    fn whole_word_filters_inner_matches_but_keeps_punctuation_end() {
        // 原標籤：全字會濾掉 category / concat（標點結尾仍算全字）
        assert_eq!(count("cat", false, false), 5);
        assert_eq!(count("cat", false, true), 3);
    }

    #[test]
    fn whole_word_treats_chinese_run_as_one_word() {
        // 原標籤：全字對中文以空白斷詞：「全文搜尋」內的「搜尋」不算相符
        assert_eq!(count("搜尋", false, false), 3);
        assert_eq!(count("搜尋", false, true), 1);
    }

    #[test]
    fn highlighted_text_matches_case_option() {
        // 原標籤：區分大小寫時高亮到的文字與搜尋詞完全相同／不區分大小寫時涵蓋不同寫法
        assert_eq!(texts("the", true), ["the".to_owned()].into());
        assert!(texts("the", false).len() > 1);
    }

    #[test]
    fn matches_do_not_overlap_and_underscore_separates_words() {
        assert_eq!(
            find_all("aaaa", "aa", SearchOptions::default()),
            vec![0..2, 2..4]
        );
        let whole = SearchOptions {
            whole_words: true,
            ..SearchOptions::default()
        };
        assert_eq!(find_all("my_var", "var", whole), vec![3..6]);
        assert_eq!(
            find_all("a\u{a0}b", "a b", SearchOptions::default()),
            vec![0..3]
        );
    }

    #[test]
    fn whole_word_rejection_skips_past_candidate_end() {
        // Qt 的怪行為：全字不成立時從候選結尾的下一個字元再找，緊接的候選會被略過
        let whole = SearchOptions {
            whole_words: true,
            ..SearchOptions::default()
        };
        assert_eq!(find_all("c++c++ c++", "c++", whole), vec![7..10]);
    }

    #[test]
    fn case_folding_keeps_positions() {
        // İ 轉小寫是兩個字元，保持原字，位置不錯開
        assert_eq!(
            find_all("İx Ab", "ab", SearchOptions::default()),
            vec![3..5]
        );
    }

    #[test]
    fn debounce_then_compute() {
        // 原標籤：輸入後未過防抖時尚未比對／防抖過後才真的比對
        let doc = zeta_doc();
        let t0 = Instant::now();
        let mut state = FindState::default();
        state.set_input("zeta", t0);
        assert!(state.matches().is_empty());
        assert!(!state.is_due(t0 + Duration::from_millis(119)));
        assert!(state.is_due(t0 + Duration::from_millis(120)));
        state.recompute(doc.iter().map(String::as_str), Position::default());
        assert_eq!(state.matches().len(), 400);
        assert_eq!(state.status_text(), "1 / 400");
    }

    #[test]
    fn clearing_is_immediate() {
        // 原標籤：清空搜尋詞立刻生效，不必等防抖
        let doc = zeta_doc();
        let mut state = FindState::default();
        state.set_input("zeta", Instant::now());
        state.recompute(doc.iter().map(String::as_str), Position::default());
        state.set_input("", Instant::now());
        assert!(state.matches().is_empty());
        assert_eq!(state.pending_deadline(), None);
        assert_eq!(state.status_text(), "");
    }

    #[test]
    fn enter_flushes_debounce_then_advances() {
        // 原標籤：Enter 會先兌現防抖再跳（不是拿舊結果）
        let doc = zeta_doc();
        let mut state = FindState::default();
        state.set_input("zeta", Instant::now());
        state.step(true, doc.iter().map(String::as_str), Position::default());
        assert_eq!(state.matches().len(), 400);
        assert_eq!(state.current_index(), Some(1));
    }

    #[test]
    fn next_and_previous_wrap_around() {
        // 原標籤：下一筆確實有前進（取模）
        let doc = zeta_doc();
        let units = || doc.iter().map(String::as_str);
        let mut state = FindState::default();
        state.set_input("zeta", Instant::now());
        state.recompute(units(), Position::default());
        state.step(false, units(), Position::default());
        assert_eq!(state.current_index(), Some(399));
        state.step(true, units(), Position::default());
        assert_eq!(state.current_index(), Some(0));
    }

    #[test]
    fn recompute_starts_at_first_match_after_anchor() {
        let doc = zeta_doc();
        let mut state = FindState::default();
        state.set_input("zeta", Instant::now());
        // 「第 10 段 zeta」的 zeta 從第 7 個字元開始；錨點正好在起點時選到那一筆（大於等於）
        let anchor = Position { unit: 11, char: 7 };
        state.recompute(doc.iter().map(String::as_str), anchor);
        assert_eq!(
            state.current_match(),
            Some(Match {
                unit: 11,
                start: 7,
                len: 4
            })
        );
        // 錨點在起點後一格：換成下一段那筆
        state.recompute(
            doc.iter().map(String::as_str),
            Position { unit: 11, char: 8 },
        );
        assert_eq!(state.current_match().map(|m| m.unit), Some(12));
        // 錨點在最後一筆之後：回到第一筆
        state.recompute(
            doc.iter().map(String::as_str),
            Position { unit: 999, char: 0 },
        );
        assert_eq!(state.current_index(), Some(0));
    }

    #[test]
    fn toggling_options_recomputes_without_debounce() {
        // 原標籤：切換選項立刻重算，不進防抖／搜尋列開著時 set_options 會重掃
        let mut state = FindState::default();
        state.set_input("the", Instant::now());
        state.recompute(FIND_OPTIONS_DOC, Position::default());
        assert_eq!(state.matches().len(), 4);
        state.set_options(
            SearchOptions {
                case_sensitive: true,
                whole_words: false,
            },
            FIND_OPTIONS_DOC,
            Position::default(),
        );
        assert_eq!(state.matches().len(), 2);
    }

    #[test]
    fn no_match_status_and_deactivate_keeps_input() {
        let mut state = FindState::default();
        state.set_input("不存在", Instant::now());
        state.recompute(FIND_OPTIONS_DOC, Position::default());
        assert_eq!(state.status_text(), "無相符");
        assert_eq!(state.deactivate(), None, "沒有命中就不動游標");
        assert_eq!(state.input(), "不存在");
        assert!(state.matches().is_empty());
    }

    #[test]
    fn reopening_after_close_starts_after_the_current_match() {
        // 原版 deactivate 取消選取後游標停在命中結尾，再開時從下一筆開始
        let mut state = FindState::default();
        state.set_input("the", Instant::now());
        state.recompute(FIND_OPTIONS_DOC, Position::default());
        state.step(true, FIND_OPTIONS_DOC, Position::default());
        let second = state.matches()[1];
        let end = state.deactivate().expect("有目前那筆");
        assert_eq!(
            end,
            Position {
                unit: second.unit,
                char: second.start + second.len
            }
        );
        state.recompute(FIND_OPTIONS_DOC, end);
        assert_eq!(state.current_match(), Some(state.matches()[2]));
    }

    #[test]
    fn center_only_when_near_edges() {
        // 原標籤：跳到畫面外的相符項會捲到畫面中段，不貼邊
        let view = 600.0;
        assert_eq!(center_delta(view, 300.0, 20.0), None, "已在中段");
        assert_eq!(center_delta(view, 10.0, 20.0), Some(10.0 + 10.0 - 300.0));
        assert_eq!(center_delta(view, 590.0, 20.0), Some(590.0 + 10.0 - 300.0));
        assert_eq!(
            center_delta(view, 2000.0, 20.0),
            Some(2000.0 + 10.0 - 300.0),
            "畫面外"
        );
        assert_eq!(center_delta(100.0, 10.0, 40.0), None, "視窗太矮不處理");
    }

    #[test]
    fn bar_makes_way_for_covered_match() {
        // 原標籤：被面板壓住的相符項會自動讓開
        let bar = (10.0, 50.0);
        assert_eq!(
            reveal_delta(bar, (100.0, 120.0), 0.0, 1000.0),
            None,
            "沒蓋到"
        );
        assert_eq!(
            reveal_delta(bar, (50.0, 60.0), 0.0, 1000.0),
            None,
            "剛好貼著面板底邊不算蓋到"
        );
        // 命中在面板上半部：往上推比較短（20-10+8=18 對 50-12+8=46）
        assert_eq!(reveal_delta(bar, (12.0, 20.0), 500.0, 1000.0), Some(18.0));
        // 命中在面板下半部：往下推比較短（55-10+8=53 對 50-40+8=18）
        assert_eq!(reveal_delta(bar, (40.0, 55.0), 500.0, 1000.0), Some(-18.0));
        // 平手（兩邊都是 38）往上
        assert_eq!(reveal_delta(bar, (20.0, 40.0), 500.0, 1000.0), Some(38.0));
        // 往上捲不動（已到底）就往下，即使往上比較短
        assert_eq!(reveal_delta(bar, (12.0, 20.0), 1000.0, 1000.0), Some(-46.0));
        // 兩邊都不行
        assert_eq!(reveal_delta(bar, (12.0, 20.0), 0.0, 0.0), None);
    }
}
