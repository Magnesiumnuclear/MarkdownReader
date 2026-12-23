//! 程式碼區塊的語法高亮（原版是 Pygments 的 codehilite）。
//!
//! 第一次用到某個語言時要解壓語法、編譯正規式，要幾十毫秒，所以新開的文件先畫沒上色的程式碼，
//! 在背景算好再補上顏色（`Flat::color_in_background`）。
//! 語法集用 `two-face`，比 syntect 內附的多了 TOML、TypeScript、Dockerfile 等；
//! 配純 Rust 的正規式引擎時它不含 PowerShell，所以 PowerShell 是純文字。
//! 沒有標語言就不猜（原版 `guess_lang=False`）；不認得的語言也是純文字。

use std::ops::Range;
use std::sync::OnceLock;

use eframe::egui::Color32;
use syntect::easy::HighlightLines;
use syntect::highlighting::{FontStyle, Theme, ThemeSet};
use syntect::parsing::{Scope, SyntaxSet};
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

/// 第一次用到時才載入（解壓語法集與配色）。
pub fn get() -> &'static Highlighter {
    INSTANCE.get_or_init(Highlighter::load)
}

impl Highlighter {
    fn load() -> Self {
        let mut themes = ThemeSet::load_defaults().themes;
        let light = themes.remove("InspiredGitHub").unwrap_or_default();
        let mut dark = themes.remove("base16-ocean.dark").unwrap_or_default();
        // 原版的深色配色（github-dark）註解是斜體；這個配色只換了顏色
        let comment = Scope::new("comment").ok();
        for item in &mut dark.scopes {
            if item
                .scope
                .selectors
                .iter()
                .any(|s| s.path.as_slice().first().copied() == comment && comment.is_some())
            {
                item.style.font_style = Some(FontStyle::ITALIC);
            }
        }
        Self {
            syntaxes: two_face::syntax::extra_newlines(),
            light,
            dark,
        }
    }

    /// 依語言名稱或副檔名找語法（不分大小寫）；沒標語言或找不到回 `None`。
    pub fn has_syntax(&self, lang: &str) -> bool {
        !lang.is_empty() && self.syntaxes.find_syntax_by_token(lang).is_some()
    }

    /// 回傳每一段的位元組範圍與樣式；沒有可用的語法就回 `None`（顯示成純文字）。
    pub fn highlight(
        &self,
        code: &str,
        lang: &str,
        dark: bool,
    ) -> Option<Vec<(Range<usize>, Token)>> {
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
                    Some((last, previous)) if *previous == token && last.end == range.start => {
                        last.end = range.end
                    }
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
        let spans = get().highlight(code, "rust", false).unwrap();
        assert_eq!(spans.first().unwrap().0.start, 0);
        assert_eq!(spans.last().unwrap().0.end, code.len());
        assert!(
            spans.windows(2).all(|w| w[0].0.end == w[1].0.start),
            "連續覆蓋"
        );
        let colors: std::collections::HashSet<_> = spans.iter().map(|(_, t)| t.color).collect();
        assert!(colors.len() > 1, "關鍵字與字串要有不同顏色");
    }

    #[test]
    fn comments_are_italic_in_both_themes() {
        for dark in [false, true] {
            let spans = get().highlight("let x = 1; // 註解", "rust", dark).unwrap();
            assert!(
                !spans[0].1.italic && spans.last().unwrap().1.italic,
                "深色 {dark}：{spans:?}"
            );
        }
    }

    #[test]
    fn languages_beyond_the_syntect_defaults_get_colors() {
        for (lang, code) in [
            ("toml", "[package]\nname = \"x\" # 註解\n"),
            ("typescript", "const x: number = 1; // 註解\n"),
            ("dockerfile", "FROM rust:1 # 註解\nRUN cargo build\n"),
            ("ini", "[a]\nb = 1\n; 註解\n"),
            ("kotlin", "fun main() { val x = \"a\" }\n"),
        ] {
            for dark in [false, true] {
                let spans = get().highlight(code, lang, dark).expect(lang);
                assert_eq!(spans.last().unwrap().0.end, code.len(), "{lang}");
                let colors: std::collections::HashSet<_> =
                    spans.iter().map(|(_, t)| t.color).collect();
                assert!(colors.len() > 1, "{lang} 深色 {dark} 只有一種顏色");
            }
        }
    }

    #[test]
    fn missing_or_unknown_language_stays_plain() {
        // 原版 guess_lang=False：沒標語言不猜
        assert!(get().highlight("print(1)", "", false).is_none());
        assert!(get().highlight("x", "no-such-language", true).is_none());
        assert!(get().has_syntax("Python"));
        assert!(get().has_syntax("py"));
    }
}
