//! 與 Python 字串方法等價的小工具。
//!
//! 原版大量用 `str.strip()`、`str.split()`、`str.isspace()`；Python 的空白集合比 Rust 的
//! `char::is_whitespace` 多了 U+001C–U+001F，字數統計與 front matter 判定都會受影響，
//! 所以集中在這裡處理。

/// Python `str.isspace()` 的判定：Unicode White_Space 再加上 U+001C–U+001F。
pub fn is_py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// Python `str.strip()`。
pub fn py_strip(s: &str) -> &str {
    s.trim_matches(is_py_space)
}

/// Python `str.rstrip()`。
pub fn py_rstrip(s: &str) -> &str {
    s.trim_end_matches(is_py_space)
}

/// `sum(len(w) for w in text.split())`：非空白字元的個數。
pub fn non_space_chars(text: &str) -> usize {
    text.chars().filter(|&c| !is_py_space(c)).count()
}

/// Python 的 `str.isalnum()` 近似值。Rust 的 Alphabetic 屬性比 Python 的 isalpha
/// 多一些組合記號，只有罕見字元會不同。
pub fn is_py_alnum(c: char) -> bool {
    c.is_alphanumeric()
}

/// 正規式 `\w`（Unicode）：英數或底線。
pub fn is_py_word(c: char) -> bool {
    is_py_alnum(c) || c == '_'
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn file_separator_chars_count_as_space() {
        for c in [
            '\u{1c}', '\u{1d}', '\u{1e}', '\u{1f}', '\u{3000}', '\u{a0}', '\u{2028}', '\u{85}',
        ] {
            assert!(is_py_space(c), "{c:?}");
        }
        // 零寬空格兩邊都不算空白
        assert!(!is_py_space('\u{200b}'));
    }

    #[test]
    fn strip_uses_python_space_set() {
        assert_eq!(py_strip("\u{1c} a \u{3000}"), "a");
        assert_eq!(py_rstrip("--- \r"), "---");
    }
}
