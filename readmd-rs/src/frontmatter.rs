//! YAML front matter：判定、最小解析（對應 `document.py` 的 `split_front_matter` 一族）。
//!
//! 原版輸出 HTML 屬性表；這裡回傳 (鍵, 值) 清單，值是要顯示的純文字：行內清單與
//! 區塊清單以「、」併呈，多行值以 `\n` 分行（原版是 `<br>`）。值裡的 Markdown／HTML
//! 一律當純文字，不解析（原版是 escape 之後交給 Qt 顯示，看起來一樣）。

use crate::pytext::{is_py_space, py_rstrip, py_strip};

/// 剝離 front matter 的結果。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FrontMatter {
    /// 檔案順序；重複的鍵各保留一列。
    pub rows: Vec<(String, String)>,
}

/// 回傳 (屬性表, 剝離後內文)。任何一步不符就回 (None, 原文)：front matter 判錯絕不能讓文件開不了。
pub fn split_front_matter(text: &str) -> (Option<FrontMatter>, &str) {
    let lines: Vec<&str> = text.split('\n').collect();
    // 第一行必須正好是 ---（尾端空白與 CRLF 的 \r 可以）
    if py_rstrip(lines[0]) != "---" {
        return (None, text);
    }
    let Some(close) = (1..lines.len()).find(|&i| matches!(py_rstrip(lines[i]), "---" | "..."))
    else {
        return (None, text);
    };
    let inner = &lines[1..close];
    if inner
        .iter()
        .any(|raw| !py_strip(raw).is_empty() && !looks_like_yaml_line(raw))
    {
        return (None, text);
    }
    let rows = parse(inner);
    if rows.is_empty() {
        return (None, text);
    }
    // 內文 = 結尾行之後的原文（"\n".join(lines[close+1:])），也就是原文的一段後綴
    let consumed: usize = lines[..=close].iter().map(|l| l.len() + 1).sum();
    let body = text.get(consumed..).unwrap_or("");
    (Some(FrontMatter { rows }), body)
}

/// `^[^\s#:][^:]*:(?:\s.*)?$`：頂層 `key: value`，冒號後必須是行尾或空白。
fn is_key_line(raw: &str) -> bool {
    let Some(first) = raw.chars().next() else {
        return false;
    };
    if is_py_space(first) || first == '#' || first == ':' {
        return false;
    }
    let Some(colon) = raw.find(':') else {
        return false;
    };
    raw[colon + 1..].chars().next().is_none_or(is_py_space)
}

fn is_list_item(stripped: &str) -> bool {
    stripped == "-" || stripped.starts_with("- ")
}

fn is_indented(raw: &str) -> bool {
    raw.starts_with([' ', '\t'])
}

fn looks_like_yaml_line(raw: &str) -> bool {
    let s = py_strip(raw);
    s.is_empty() || s.starts_with('#') || is_list_item(s) || is_indented(raw) || is_key_line(raw)
}

fn strip_quotes(s: &str) -> &str {
    let s = py_strip(s);
    let mut chars = s.chars();
    match (chars.next(), chars.next_back()) {
        (Some(first), Some(last)) if first == last && (first == '\'' || first == '"') => {
            &s[1..s.len() - 1]
        }
        _ => s,
    }
}

/// 只在項目開頭認引號，保留引號內的逗號與跳脫字元原文。
fn inline_items(text: &str) -> Vec<&str> {
    let mut items = Vec::new();
    let mut start = 0;
    let mut quote = None;
    let mut at_start = true;
    let mut chars = text.char_indices().peekable();
    while let Some((i, ch)) = chars.next() {
        if let Some(q) = quote {
            if (q == '"' && ch == '\\')
                || (q == '\'' && ch == '\'' && chars.peek().is_some_and(|&(_, c)| c == '\''))
            {
                chars.next();
            } else if ch == q {
                quote = None;
            }
        } else if ch == ',' {
            items.push(strip_quotes(&text[start..i]));
            start = i + 1;
            at_start = true;
        } else if at_start && !is_py_space(ch) {
            at_start = false;
            if matches!(ch, '\'' | '"') {
                quote = Some(ch);
            }
        }
    }
    items.push(strip_quotes(&text[start..]));
    items
}

fn render_value(v: &str) -> String {
    let v = py_strip(v);
    if v.len() >= 2 && v.starts_with('[') && v.ends_with(']') {
        let mut items = inline_items(&v[1..v.len() - 1]);
        items.retain(|x| !x.is_empty());
        return items.join("、");
    }
    strip_quotes(v).to_owned()
}

fn render_block(block: &[&str]) -> String {
    let items: Vec<&str> = block
        .iter()
        .copied()
        .filter(|l| !py_strip(l).is_empty())
        .collect();
    if items.is_empty() {
        return String::new();
    }
    let stripped: Vec<&str> = items.iter().map(|l| py_strip(l)).collect();
    if stripped.iter().all(|s| is_list_item(s)) {
        // 這裡不過濾空項（「-」單獨一行會留下空的一格），與行內清單不同，照原版
        return stripped
            .iter()
            .map(|s| strip_quotes(py_strip(&s[1..])))
            .collect::<Vec<_>>()
            .join("、");
    }
    stripped.join("\n")
}

fn parse(inner: &[&str]) -> Vec<(String, String)> {
    let mut rows = Vec::new();
    let mut i = 0;
    while i < inner.len() {
        let raw = inner[i];
        let s = py_strip(raw);
        if s.is_empty()
            || s.starts_with('#')
            || is_indented(raw)
            || is_list_item(s)
            || !is_key_line(raw)
        {
            i += 1;
            continue;
        }
        let colon = raw.find(':').expect("is_key_line 保證有冒號");
        let key = py_strip(&raw[..colon]).to_owned();
        let value = py_strip(&raw[colon + 1..]);
        i += 1;
        if !value.is_empty() {
            rows.push((key, render_value(value)));
            continue;
        }
        // `key:` 空值：往下收到下一個頂層 key 為止（非縮排、非清單、且像 key 行）
        let start = i;
        while i < inner.len() {
            let next = inner[i];
            if !is_indented(next) && !is_list_item(py_strip(next)) && is_key_line(next) {
                break;
            }
            i += 1;
        }
        rows.push((key, render_block(&inner[start..i])));
    }
    rows
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rows(text: &str) -> Vec<(String, String)> {
        split_front_matter(text)
            .0
            .map(|fm| fm.rows)
            .unwrap_or_default()
    }

    fn pair(k: &str, v: &str) -> (String, String) {
        (k.to_owned(), v.to_owned())
    }

    #[test]
    fn basic_key_values_become_a_table() {
        // 原標籤：front matter 基本鍵值顯示成小型屬性表
        let (fm, body) = split_front_matter("---\ntitle: 我的文章\nauthor: Sam\n---\n# 內文\n");
        assert_eq!(
            fm.unwrap().rows,
            vec![pair("title", "我的文章"), pair("author", "Sam")]
        );
        assert_eq!(body, "# 內文\n");
    }

    #[test]
    fn block_and_inline_lists_join_with_ideographic_comma() {
        // 原標籤：front matter 區塊清單與行內清單都以「、」併呈
        assert_eq!(
            rows("---\ntags:\n  - python\n  - qt\n---\nx\n"),
            vec![pair("tags", "python、qt")]
        );
        assert_eq!(
            rows("---\nlangs: [zh, en]\n---\nx\n"),
            vec![pair("langs", "zh、en")]
        );
    }

    #[test]
    fn commas_inside_quoted_list_items_are_literal() {
        assert_eq!(
            rows("---\nk: [a, \"b, c\", 'Lee, Mei', O'Brien, z]\n---\n"),
            vec![pair("k", "a、b, c、Lee, Mei、O'Brien、z")]
        );
        assert_eq!(
            render_value(r#"["a\", b", 'c''d, e', f]"#),
            r#"a\", b、c''d, e、f"#
        );
    }

    #[test]
    fn paired_quotes_are_stripped() {
        // 原標籤：front matter 值的成對引號被剝除
        assert_eq!(
            rows("---\ntitle: \"帶引號\"\n---\nx\n"),
            vec![pair("title", "帶引號")]
        );
        assert_eq!(rows("---\na: 'x\n---\n"), vec![pair("a", "'x")]);
    }

    #[test]
    fn dots_close_the_block() {
        // 原標籤：front matter 以 ... 結尾也認得
        let (fm, body) = split_front_matter("---\ntitle: x\n...\n\n內文\n");
        assert!(fm.is_some());
        assert_eq!(body, "\n內文\n");
    }

    #[test]
    fn horizontal_rule_document_is_not_front_matter() {
        // 原標籤：--- 當水平線的普通文件不被誤判成 front matter
        let text = "---\ntitle: 標題\n關於本文\n---\n正文\n";
        assert_eq!(split_front_matter(text), (None, text));
    }

    #[test]
    fn leading_blank_line_disqualifies() {
        // 原標籤：front matter 前面有空行就不算（第一行必須正好是 ---）
        assert_eq!(split_front_matter("\n---\ntitle: x\n---\n").0, None);
        assert_eq!(split_front_matter(" ---\ntitle: x\n---\n").0, None);
    }

    #[test]
    fn html_in_values_stays_literal() {
        // 原標籤：front matter 值裡的 HTML/Markdown 被 escape 不解析
        assert_eq!(
            rows("---\ntitle: <b>粗</b>\n---\nx\n"),
            vec![pair("title", "<b>粗</b>")]
        );
    }

    #[test]
    fn unclosed_front_matter_is_left_alone() {
        // 原標籤：沒有結尾分隔符的 front matter 退回原樣、不吞內文
        let text = "---\ntitle: 未關閉\nauthor: 保留\n";
        assert_eq!(split_front_matter(text), (None, text));
    }

    #[test]
    fn heading_after_front_matter_survives() {
        // 原標籤：front matter 後的標題錨點與內文不受剝離影響
        let (fm, body) = split_front_matter("---\ntitle: x\n---\n## 表格\n");
        assert!(fm.is_some());
        assert_eq!(body, "## 表格\n");
    }

    #[test]
    fn crlf_lines_and_trailing_spaces() {
        let (fm, body) = split_front_matter("--- \r\ntitle: x\r\n---\r\nbody\r\n");
        assert_eq!(fm.unwrap().rows, vec![pair("title", "x")]);
        assert_eq!(body, "body\r\n");
    }

    #[test]
    fn close_line_at_end_without_newline_gives_empty_body() {
        let (fm, body) = split_front_matter("---\na: b\n---");
        assert!(fm.is_some());
        assert_eq!(body, "");
    }

    #[test]
    fn key_line_shape() {
        assert!(is_key_line("title: A: B"));
        assert!(is_key_line("key:"));
        assert!(is_key_line("key:\r"));
        assert!(!is_key_line("url:http://x"));
        assert!(!is_key_line("http://x"));
        assert!(!is_key_line("散文行"));
        assert!(!is_key_line(": x"));
        assert!(!is_key_line("#a: b"));
    }

    #[test]
    fn empty_or_keyless_front_matter_is_not_front_matter() {
        assert_eq!(split_front_matter("---\n---\nx").0, None);
        assert_eq!(split_front_matter("---\n- a\n- b\n---\nx").0, None);
        assert_eq!(split_front_matter("---\n# 只有註解\n---\nx").0, None);
    }

    #[test]
    fn preserved_quirks() {
        // key: | 的區塊純量：值就是字面「|」，後面的縮排內容消失
        assert_eq!(
            rows("---\ns: |\n  第一行\n  第二行\nn: 1\n---\n"),
            vec![pair("s", "|"), pair("n", "1")]
        );
        // 行尾註解不剝
        assert_eq!(
            rows("---\nk: v  # note\n---\n"),
            vec![pair("k", "v  # note")]
        );
        // 區塊清單的空項不過濾；行內清單的空項會過濾
        assert_eq!(
            rows("---\nk:\n- a\n-\n- b\n---\n"),
            vec![pair("k", "a、、b")]
        );
        assert_eq!(rows("---\nk: [a, , '']\n---\n"), vec![pair("k", "a")]);
        // 巢狀 map 與註解行都當多行內容
        assert_eq!(
            rows("---\nk:\n  a: 1\n  # c\n---\n"),
            vec![pair("k", "a: 1\n# c")]
        );
        // 空值且後面沒有內容：仍成一列、值為空
        assert_eq!(
            rows("---\nk:\nj: 2\n---\n"),
            vec![pair("k", ""), pair("j", "2")]
        );
        // 重複鍵各保留一列
        assert_eq!(
            rows("---\na: 1\na: 2\n---\n"),
            vec![pair("a", "1"), pair("a", "2")]
        );
    }

    #[test]
    fn toml_is_ignored() {
        assert_eq!(split_front_matter("+++\na = 1\n+++\n").0, None);
    }
}
