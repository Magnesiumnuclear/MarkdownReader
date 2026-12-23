//! 標題 id：Python-Markdown `toc` 擴充的 `slugify_unicode` 與 `unique`。
//!
//! 保留中文等 Unicode 字母數字（不做 ASCII 化）；同名標題第二次起加 `_1`、`_2`……
//! （注意是底線，不是 GitHub 的 `-1`）；全是標點的標題 slug 為空，會變成 `_1`。

use std::collections::HashSet;

use crate::pytext::{is_py_space, is_py_word, py_strip};

/// `re.sub(r'[^\w\s-]', '', text).strip().lower()`，再把連續的 `-` 與空白換成一個 `-`。
pub fn slugify(text: &str) -> String {
    let kept: String = text
        .chars()
        .filter(|&c| is_py_word(c) || is_py_space(c) || c == '-')
        .collect();
    let lowered = py_strip(&kept).to_lowercase();
    let mut out = String::with_capacity(lowered.len());
    let mut in_separator = false;
    for c in lowered.chars() {
        if c == '-' || is_py_space(c) {
            if !in_separator {
                out.push('-');
                in_separator = true;
            }
        } else {
            out.push(c);
            in_separator = false;
        }
    }
    out
}

/// 一份文件裡已用過的 id。
#[derive(Debug, Default)]
pub struct SlugSet {
    used: HashSet<String>,
}

impl SlugSet {
    /// 回傳不重複的 id 並登記。已用過（或為空）就加 `_1`；本來就是 `xxx_N` 的遞增 N。
    pub fn unique(&mut self, id: String) -> String {
        let mut id = id;
        while id.is_empty() || self.used.contains(&id) {
            id = match split_counter(&id) {
                Some((stem, digits)) => format!("{stem}_{}", increment(digits)),
                None => format!("{id}_1"),
            };
        }
        self.used.insert(id.clone());
        id
    }

    pub fn heading_id(&mut self, heading_text: &str) -> String {
        self.unique(slugify(heading_text))
    }
}

/// `^(.*)_([0-9]+)$`（`.*` 貪婪，所以取最後一個底線）。
fn split_counter(id: &str) -> Option<(&str, &str)> {
    let underscore = id.rfind('_')?;
    let digits = &id[underscore + 1..];
    if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    Some((&id[..underscore], digits))
}

/// 十進位數字字串加一。原版是 Python 的大整數：`int("007") + 1` 是 8，位數不限，不會溢位。
fn increment(digits: &str) -> String {
    let mut out: Vec<u8> = digits.trim_start_matches('0').bytes().collect();
    let mut i = out.len();
    loop {
        if i == 0 {
            out.insert(0, b'1');
            break;
        }
        i -= 1;
        if out[i] == b'9' {
            out[i] = b'0';
        } else {
            out[i] += 1;
            break;
        }
    }
    String::from_utf8(out).expect("都是 ASCII 數字")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn counters_increment_like_python_ints() {
        let mut set = SlugSet::default();
        for id in ["x_007", "x_99", "x_18446744073709551615", "x_000"] {
            set.unique(id.to_owned());
        }
        assert_eq!(
            set.unique("x_007".to_owned()),
            "x_8",
            "前導 0 照 int() 去掉"
        );
        assert_eq!(set.unique("x_99".to_owned()), "x_100");
        assert_eq!(
            set.unique("x_18446744073709551615".to_owned()),
            "x_18446744073709551616",
            "超過 u64 也照加"
        );
        assert_eq!(set.unique("x_000".to_owned()), "x_1");
    }

    #[test]
    fn chinese_heading_ids_keep_chinese_and_dedupe_with_underscore() {
        // 原標籤：中文標題的 id 保留中文（toc 用 slugify_unicode），重複標題加 _1
        let mut set = SlugSet::default();
        assert_eq!(set.heading_id("目錄"), "目錄");
        assert_eq!(set.heading_id("表格"), "表格");
        assert_eq!(set.heading_id("表格"), "表格_1");
        assert_eq!(set.heading_id("表格"), "表格_2");
    }

    #[test]
    fn slugify_rules() {
        assert_eq!(slugify("Hello World"), "hello-world");
        assert_eq!(slugify("安裝與執行"), "安裝與執行");
        assert_eq!(slugify("žlutý kůň"), "žlutý-kůň");
        assert_eq!(slugify("  A -- b!? "), "a-b");
        assert_eq!(slugify("snake_case"), "snake_case");
        assert_eq!(slugify("!!!"), "");
    }

    #[test]
    fn empty_slug_and_existing_counters() {
        let mut set = SlugSet::default();
        assert_eq!(set.heading_id("!!!"), "_1");
        assert_eq!(set.heading_id("???"), "_2");
        assert_eq!(set.heading_id("v_1"), "v_1");
        assert_eq!(set.heading_id("v"), "v");
        assert_eq!(set.heading_id("v"), "v_2", "v_1 已被占用，遞增到 v_2");
    }
}
