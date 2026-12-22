//! 程式碼區塊的語法高亮（原版是 Pygments 的 codehilite）。
//!
//! 語法集與配色要先解壓才能用，放到背景執行緒載入，載好之前程式碼區塊先以純文字顯示，
//! 載好後重排一次。沒有標語言就不猜（原版 `guess_lang=False`）；不認得的語言也是純文字。

use std::ops::Range;
use std::sync::OnceLock;

use eframe::egui::Color32;
use syntect::easy::HighlightLines;
use syntect::highlighting::{FontStyle, Theme, ThemeSet};
use syntect::parsing::SyntaxSet;
use syntect::util::LinesWithEndings;

pub struct Highlighter {
    syntaxes: SyntaxSet,
    light: Theme,
    dark: Theme,
}

/// 一段程式碼的顏色與樣式（底色一律用色票的 `code_bg`，所以只取前景色）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Token {
    pub color: Color32,
    pub italic: bool,
}

static INSTANCE: OnceLock<Highlighter> = OnceLock::new();

/// 已經載好就回傳，否則 `None`（呼叫端先用純文字）。
pub fn get() -> Option<&'static Highlighter> {
    INSTANCE.get()
}

/// 在背景執行緒載入，完成後呼叫 `done`（通常是要求 UI 重排）。
pub fn load_in_background(done: impl FnOnce() + Send + 'static) {
    let spawned = std::thread::Builder::new().name("readmd-syntect".into()).spawn(move || {
        INSTANCE.get_or_init(Highlighter::load);
        done();
    });
    if spawned.is_err() {
        INSTANCE.get_or_init(Highlighter::load);
    }
}

/// 立刻載入（量測與測試用）。
pub fn load_now() -> &'static Highlighter {
    INSTANCE.get_or_init(Highlighter::load)
}

impl Highlighter {
    fn load() -> Self {
        let mut themes = ThemeSet::load_defaults().themes;
        let light = themes.remove("InspiredGitHub").unwrap_or_default();
        let dark = themes.remove("base16-ocean.dark").unwrap_or_default();
        Self { syntaxes: SyntaxSet::load_defaults_newlines(), light, dark }
    }

    /// 依語言名稱或副檔名找語法（不分大小寫）；沒標語言或找不到回 `None`。
    pub fn has_syntax(&self, lang: &str) -> bool {
        !lang.is_empty() && self.syntaxes.find_syntax_by_token(lang).is_some()
    }

    /// 回傳每一段的位元組範圍與樣式；沒有可用的語法就回 `None`（顯示成純文字）。
    pub fn highlight(&self, code: &str, lang: &str, dark: bool) -> Option<Vec<(Range<usize>, Token)>> {
        if lang.is_empty() {
            return None;
        }
        let syntax = self.syntaxes.find_syntax_by_token(lang)?;
        let theme = if dark { &self.dark } else { &self.light };
        let mut lines = HighlightLines::new(syntax, theme);
        let mut spans: Vec<(Range<usize>, Token)> = Vec::new();
        let mut offset = 0;
        for line in LinesWithEndings::from(code) {
            let Ok(regions) = lines.highlight_line(line, &self.syntaxes) else {
                return None;
            };
            for (style, text) in regions {
                let fg = style.foreground;
                let token = Token {
                    color: Color32::from_rgba_unmultiplied(fg.r, fg.g, fg.b, fg.a),
                    italic: style.font_style.contains(FontStyle::ITALIC),
                };
                let range = offset..offset + text.len();
                offset = range.end;
                match spans.last_mut() {
                    Some((last, previous)) if *previous == token && last.end == range.start => last.end = range.end,
                    _ => spans.push((range, token)),
                }
            }
        }
        Some(spans)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn known_language_gets_colors_and_covers_all_text() {
        let code = "fn main() {\n    let x = \"hi\";\n}";
        let spans = load_now().highlight(code, "rust", false).unwrap();
        assert_eq!(spans.first().unwrap().0.start, 0);
        assert_eq!(spans.last().unwrap().0.end, code.len());
        assert!(spans.windows(2).all(|w| w[0].0.end == w[1].0.start), "連續覆蓋");
        let colors: std::collections::HashSet<_> = spans.iter().map(|(_, t)| t.color).collect();
        assert!(colors.len() > 1, "關鍵字與字串要有不同顏色");
    }

    #[test]
    fn missing_or_unknown_language_stays_plain() {
        // 原版 guess_lang=False：沒標語言不猜
        assert!(load_now().highlight("print(1)", "", false).is_none());
        assert!(load_now().highlight("x", "no-such-language", true).is_none());
        assert!(load_now().has_syntax("Python"));
        assert!(load_now().has_syntax("py"));
    }
}
