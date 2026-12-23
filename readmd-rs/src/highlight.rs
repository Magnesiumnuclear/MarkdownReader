//! 程式碼區塊的語法高亮（原版是 Pygments 的 codehilite）。
//!
//! 第一次用到某個語言時要解壓語法、編譯正規式，要幾十毫秒，所以新開的文件先畫沒上色的程式碼，
//! 在背景算好再補上顏色（`Flat::color_in_background`）。
//! 語法集用 `two-face`，比 syntect 內附的多了 TOML、TypeScript、Dockerfile 等；
//! 配純 Rust 的正規式引擎時它不含 PowerShell，那個語言自己斷詞（`powershell.rs`），顏色一樣照配色取。
//! 沒有標語言就不猜（原版 `guess_lang=False`）；不認得的語言也是純文字。

use std::ops::Range;
use std::sync::OnceLock;

use eframe::egui::Color32;
use syntect::easy::HighlightLines;
use syntect::highlighting::{FontStyle, Style, Theme, ThemeSet};
use syntect::parsing::{Scope, SyntaxReference, SyntaxSet};
use syntect::util::LinesWithEndings;

use crate::powershell::{self, Kind};

pub struct Highlighter {
    syntaxes: SyntaxSet,
    light: Theme,
    dark: Theme,
}

/// 語法集認不得、但原版（Pygments）認得的語言名稱：前面是語法集認得的寫法，後面是它的別名（小寫）。
/// 最後幾列是方言或互動畫面，借用最接近的語法。
const ALIASES: &[(&str, &[&str])] = &[
    ("bash", &["shell", "ksh"]),
    (
        "python",
        &[
            "python3", "python2", "py2", "sage", "starlark", "cython", "pyrex",
        ],
    ),
    ("bat", &["batch", "dosbatch", "winbatch"]),
    ("dockerfile", &["docker"]),
    ("cs", &["csharp"]),
    ("f#", &["fsharp"]),
    ("go", &["golang"]),
    ("objective-c", &["objectivec", "obj-c", "objc"]),
    ("objective-c++", &["objectivec++", "obj-c++", "objc++"]),
    ("makefile", &["mf", "bsdmake"]),
    ("ini", &["dosini", "registry", "systemd"]),
    ("properties", &["jproperties"]),
    ("diff", &["udiff"]),
    ("Apache Conf", &["apache", "apacheconf", "aconf"]),
    ("coffee", &["coffee-script"]),
    ("clj", &["clojurescript"]),
    (
        "lisp",
        &["common-lisp", "scheme", "elisp", "emacs-lisp", "emacs"],
    ),
    ("pas", &["delphi", "objectpascal"]),
    ("f90", &["fortran"]),
    ("ada", &["ada95", "ada2005"]),
    ("awk", &["gawk", "mawk", "nawk"]),
    ("asm", &["gas"]),
    ("dot", &["graphviz"]),
    ("groff", &["nroff"]),
    ("fish", &["fishshell"]),
    ("gd", &["gdscript"]),
    ("nim", &["nimrod"]),
    ("nix", &["nixos"]),
    ("lhs", &["literate-haskell", "lhaskell"]),
    ("org", &["org-mode"]),
    ("mediawiki", &["wikitext"]),
    ("robot", &["robotframework"]),
    ("jinja", &["django"]),
    ("rhtml", &["html+erb", "html+ruby"]),
    ("tsx", &["jsx", "react"]),
    ("json", &["json5", "jsonld", "json-ld", "json-object"]),
    (
        "sql",
        &[
            "mysql",
            "postgresql",
            "postgres",
            "plpgsql",
            "tsql",
            "t-sql",
        ],
    ),
    ("c++", &["cuda", "arduino"]),
    ("matlab", &["octave"]),
    ("bash", &["console", "shell-session"]),
    ("python", &["pycon", "python-console"]),
    ("ruby", &["irb", "rbcon"]),
];

/// PowerShell 在原版（Pygments）的名稱。最後兩個是互動畫面，當成一般程式碼。
const POWERSHELL: &[&str] = &[
    "powershell",
    "pwsh",
    "posh",
    "ps1",
    "psm1",
    "pwsh-session",
    "ps1con",
];

/// 這一類在配色裡用哪個名稱查。挑兩個配色都有顏色、彼此也分得開的，不一定是字面上那一類：
/// 淺色配色的 `variable` 和深色配色的 `keyword.operator` 都是一般文字的顏色。
fn scope_of(kind: Kind) -> &'static str {
    match kind {
        Kind::Plain => "source.powershell",
        Kind::Comment => "comment",
        Kind::Doc | Kind::Str => "string.quoted",
        Kind::Escape => "constant.character.escape",
        Kind::Variable => "entity.other.attribute-name",
        Kind::Keyword => "keyword.control",
        Kind::Operator => "keyword.other",
        Kind::Command => "support.function",
        Kind::Type => "support.class",
    }
}

/// 一段程式碼的顏色與樣式（底色一律用色票的 `code_bg`，所以只取前景色）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Token {
    pub color: Color32,
    pub italic: bool,
}

impl From<Style> for Token {
    fn from(style: Style) -> Self {
        let fg = style.foreground;
        Self {
            color: Color32::from_rgba_unmultiplied(fg.r, fg.g, fg.b, fg.a),
            italic: style.font_style.contains(FontStyle::ITALIC),
        }
    }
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

    /// 依語言名稱、副檔名或別名找語法（不分大小寫）；沒標語言或找不到回 `None`。
    fn syntax(&self, lang: &str) -> Option<&SyntaxReference> {
        if lang.is_empty() {
            return None;
        }
        self.syntaxes.find_syntax_by_token(lang).or_else(|| {
            let lang = lang.to_ascii_lowercase();
            let (token, _) = ALIASES
                .iter()
                .find(|(_, names)| names.contains(&lang.as_str()))?;
            self.syntaxes.find_syntax_by_token(token)
        })
    }

    /// 回傳每一段的位元組範圍與樣式；沒有可用的語法就回 `None`（顯示成純文字）。
    pub fn highlight(
        &self,
        code: &str,
        lang: &str,
        dark: bool,
    ) -> Option<Vec<(Range<usize>, Token)>> {
        let theme = if dark { &self.dark } else { &self.light };
        if POWERSHELL
            .iter()
            .any(|name| name.eq_ignore_ascii_case(lang))
        {
            return Some(powershell_spans(code, theme));
        }
        let syntax = self.syntax(lang)?;
        let mut lines = HighlightLines::new(syntax, theme);
        let mut spans: Vec<(Range<usize>, Token)> = Vec::new();
        let mut offset = 0;
        for line in LinesWithEndings::from(code) {
            let Ok(regions) = lines.highlight_line(line, &self.syntaxes) else {
                return None;
            };
            for (style, text) in regions {
                let token = Token::from(style);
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

fn powershell_spans(code: &str, theme: &Theme) -> Vec<(Range<usize>, Token)> {
    let styles = syntect::highlighting::Highlighter::new(theme);
    let mut known: Vec<(Kind, Token)> = Vec::new();
    powershell::tokens(code)
        .into_iter()
        .map(|(range, kind)| {
            if let Some((_, token)) = known.iter().find(|(k, _)| *k == kind) {
                return (range, *token);
            }
            let scopes: Vec<Scope> = ["source.powershell", scope_of(kind)]
                .iter()
                .filter_map(|name| Scope::new(name).ok())
                .collect();
            let token = Token::from(styles.style_for_stack(&scopes));
            known.push((kind, token));
            (range, token)
        })
        .collect()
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
    fn powershell_classes_have_their_own_colors() {
        let code = "# 註解\nif ($a -eq 'x') { Get-Item \"`n\" [int] }";
        let color = |dark: bool, text: &str| {
            let spans = get().highlight(code, "powershell", dark).unwrap();
            let at = code.find(text).unwrap();
            spans
                .iter()
                .find(|(range, _)| range.contains(&at))
                .unwrap()
                .1
        };
        for dark in [false, true] {
            let different = ["{", "#", "if", "'x'", "Get-Item", "$a", "[int]"];
            for (n, text) in different.iter().enumerate() {
                for other in &different[..n] {
                    let (a, b) = (color(dark, text).color, color(dark, other).color);
                    assert_ne!(a, b, "{text} 和 {other}，深色 {dark}");
                }
            }
            assert_eq!(color(dark, "-eq"), color(dark, "if"), "-eq 和關鍵字同色");
            assert_ne!(color(dark, "`n"), color(dark, "'x'"), "跳脫和字串分得開");
            assert!(color(dark, "#").italic, "註解是斜體");
        }
        assert_eq!(
            color(true, "{").color,
            Color32::from_rgb(0xc0, 0xc5, 0xce),
            "沒有類別的字和其他語言同一個顏色"
        );
    }

    #[test]
    fn powershell_is_known_by_every_name_pygments_has() {
        let expected = get().highlight("if ($a) { }", "powershell", true);
        assert!(expected.is_some());
        for name in POWERSHELL.iter().chain(&["PowerShell", "PS1"]) {
            assert_eq!(
                get().highlight("if ($a) { }", name, true),
                expected,
                "{name}"
            );
            assert!(
                get().syntax(name).is_none(),
                "{name} 本來就認得，不用自己斷詞"
            );
        }
    }

    #[test]
    fn missing_or_unknown_language_stays_plain() {
        // 原版 guess_lang=False：沒標語言不猜
        assert!(get().highlight("print(1)", "", false).is_none());
        assert!(get().highlight("x", "no-such-language", true).is_none());
        assert!(get().syntax("Python").is_some());
        assert!(get().syntax("py").is_some());
    }

    #[test]
    fn aliases_use_the_syntax_they_stand_for() {
        let name = |lang: &str| get().syntax(lang).map(|s| s.name.as_str());
        for (token, names) in ALIASES {
            assert!(name(token).is_some(), "語法集裡沒有 {token}");
            for alias in *names {
                assert_eq!(name(alias), name(token), "{alias}");
                let known = get().syntaxes.find_syntax_by_token(alias);
                assert!(known.is_none(), "{alias} 本來就認得，不用列");
            }
        }
        for (alias, expected) in [
            ("shell", "Bourne Again Shell (bash)"),
            ("Python3", "Python"),
            ("CSharp", "C#"),
            ("docker", "Dockerfile"),
            ("jsx", "TypeScriptReact"),
        ] {
            assert_eq!(name(alias), Some(expected), "{alias}");
        }
        let code = "x = 1  # 註解";
        assert_eq!(
            get().highlight(code, "python3", true),
            get().highlight(code, "python", true)
        );
    }
}
