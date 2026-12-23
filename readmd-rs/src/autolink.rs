//! 裸網址、`www.`、email 自動連結（對應 `qt_html.BareUrlTreeprocessor`）。
//!
//! 輸入是一個「文字節點」（兩個行內元素之間的連續文字），輸出切成純文字與連結。
//! 哪些節點要跳過（行內碼、程式碼區塊、已在連結裡、原始 HTML `<a>` 內）由呼叫端決定。

use crate::pytext::{is_py_alnum, is_py_space, is_py_word};

/// 一段切好的文字。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Piece<'a> {
    Text(&'a str),
    Link { href: String, label: &'a str },
}

/// 結尾標點：剝掉，讓句點、全形標點與強調符號不被吃進網址。
const TRAIL: &[char] = &[
    '.', ',', ':', ';', '!', '?', '*', '_', '~', '。', '，', '、', '；', '：', '！', '？', '」',
    '』', '》', '〉',
];

#[derive(Clone, Copy, PartialEq, Eq)]
enum Trigger {
    /// `http://` 或 `https://`，帶觸發字串的長度。
    Url(usize),
    Www,
    /// email 的結束位置（位元組）。
    Email(usize),
}

/// 原版的預過濾**區分大小寫**：沒有小寫 `http`、`www.` 或 `@` 的節點整個跳過，
/// 所以單獨出現的 `HTTPS://X.COM` 不會變連結（保留的 bug）。
pub fn worth_scanning(text: &str) -> bool {
    text.contains("http") || text.contains("www.") || text.contains('@')
}

/// 把一個文字節點切成文字與連結。沒有任何連結時回傳 `None`。
pub fn split(text: &str) -> Option<Vec<Piece<'_>>> {
    if !worth_scanning(text) {
        return None;
    }
    let mut pieces = Vec::new();
    let mut pos = 0; // 已經輸出到的位置
    let mut search = 0; // 下一次找觸發點的起點（正規式 finditer 的語意）
    while search < text.len() {
        let Some((start, trigger, match_end)) = next_trigger(text, search) else {
            break;
        };
        search = match_end;
        if start < pos {
            continue; // 落在上一個已收下的網址裡
        }
        let Some((end, href)) = scan(text, start, trigger) else {
            continue;
        };
        if start > pos {
            pieces.push(Piece::Text(&text[pos..start]));
        }
        pieces.push(Piece::Link {
            href,
            label: &text[start..end],
        });
        pos = end;
    }
    if pieces.is_empty() {
        return None;
    }
    if pos < text.len() {
        pieces.push(Piece::Text(&text[pos..]));
    }
    Some(pieces)
}

/// 從 `from` 開始找下一個觸發點：回傳 (起點, 種類, 正規式比對的結尾)。
/// 同一個位置依序試 url → www → email。
fn next_trigger(text: &str, from: usize) -> Option<(usize, Trigger, usize)> {
    let bytes = text.as_bytes();
    let mut prev: Option<char> = text[..from].chars().next_back();
    for (offset, c) in text[from..].char_indices() {
        let at = from + offset;
        if c.is_ascii() {
            let not_after_alnum = !prev.is_some_and(|p| p.is_ascii_alphanumeric());
            if not_after_alnum {
                if let Some(len) = url_prefix_len(&bytes[at..]) {
                    return Some((at, Trigger::Url(len), at + len));
                }
                if bytes[at..].len() >= 4 && bytes[at..at + 4].eq_ignore_ascii_case(b"www.") {
                    return Some((at, Trigger::Www, at + 4));
                }
            }
            let email_allowed =
                !prev.is_some_and(|p| p.is_ascii_alphanumeric() || "._+-@".contains(p));
            if email_allowed && let Some(end) = email_end(bytes, at) {
                return Some((at, Trigger::Email(end), end));
            }
        }
        prev = Some(c);
    }
    None
}

/// `https?://`（不分大小寫）的長度。
fn url_prefix_len(rest: &[u8]) -> Option<usize> {
    let starts = |p: &[u8]| rest.len() >= p.len() && rest[..p.len()].eq_ignore_ascii_case(p);
    if starts(b"https://") {
        Some(8)
    } else if starts(b"http://") {
        Some(7)
    } else {
        None
    }
}

fn is_local(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'+' | b'-')
}

fn is_label(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'-'
}

/// `[A-Za-z0-9._+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}` 從 `at` 起的比對結尾。
///
/// 回溯的結果等於：網域切成以點分隔的段，取最後一個「以至少兩個英文字母開頭」的段
/// （第一段除外），比對到該段開頭的字母串為止。
fn email_end(bytes: &[u8], at: usize) -> Option<usize> {
    let mut i = at;
    while i < bytes.len() && is_local(bytes[i]) {
        i += 1;
    }
    if i == at || bytes.get(i) != Some(&b'@') {
        return None;
    }
    i += 1;
    let label_run = |from: usize| {
        let mut j = from;
        while j < bytes.len() && is_label(bytes[j]) {
            j += 1;
        }
        j
    };
    let first_end = label_run(i);
    if first_end == i {
        return None;
    }
    let mut cursor = first_end;
    let mut best = None;
    while bytes.get(cursor) == Some(&b'.') {
        let seg_start = cursor + 1;
        let seg_end = label_run(seg_start);
        if seg_end == seg_start {
            break;
        }
        let letters = bytes[seg_start..seg_end]
            .iter()
            .take_while(|b| b.is_ascii_alphabetic())
            .count();
        if letters >= 2 {
            best = Some(seg_start + letters);
        }
        cursor = seg_end;
    }
    best
}

/// 從觸發點收出網址：回傳 (結尾, href)。不成立回 `None`。
fn scan(text: &str, start: usize, trigger: Trigger) -> Option<(usize, String)> {
    if let Trigger::Email(end) = trigger {
        return Some((end, format!("mailto:{}", &text[start..end])));
    }
    // 吃到空白、< 或控制字元為止
    let end = text[start..]
        .char_indices()
        .find(|&(_, c)| is_py_space(c) || c == '<' || c < ' ')
        .map_or(text.len(), |(i, _)| start + i);
    let candidate = &text[start..end];
    match trigger {
        Trigger::Www => {
            // www. 之後至少要有一個字元組成網域（`^[\w\-]+(?:\.[\w\-]+)+`）
            let after = candidate[4..].chars().next();
            if !after.is_some_and(|c| is_py_word(c) || c == '-') {
                return None;
            }
        }
        Trigger::Url(len) => {
            let first = candidate[len..].chars().next();
            if !first.is_some_and(|c| is_py_alnum(c) || c == '_') {
                return None;
            }
        }
        Trigger::Email(_) => unreachable!(),
    }
    let url = trim(candidate);
    if url.is_empty() {
        return None;
    }
    let href = if trigger == Trigger::Www {
        format!("http://{url}")
    } else {
        url.to_owned()
    };
    Some((start + url.len(), href))
}

/// 逐字剝結尾標點與不成對的右括號（半形、全形各自配對）。
fn trim(url: &str) -> &str {
    // 括號先數一次，剝掉一個字就扣掉它（每剝一個都重數的話，網址後面接一大串 `)` 是平方時間）
    const PARENS: [char; 4] = [')', '(', '）', '（'];
    let mut counts = PARENS.map(|p| url.chars().filter(|&c| c == p).count());
    let mut url = url;
    while let Some(last) = url.chars().next_back() {
        let strip = TRAIL.contains(&last)
            || (last == ')' && counts[0] > counts[1])
            || (last == '）' && counts[2] > counts[3]);
        if !strip {
            break;
        }
        if let Some(i) = PARENS.iter().position(|&p| p == last) {
            counts[i] -= 1;
        }
        url = &url[..url.len() - last.len_utf8()];
    }
    url
}

#[cfg(test)]
mod tests {
    use super::*;

    fn links(text: &str) -> Vec<(String, String)> {
        split(text)
            .unwrap_or_default()
            .into_iter()
            .filter_map(|p| match p {
                Piece::Link { href, label } => Some((href, label.to_owned())),
                Piece::Text(_) => None,
            })
            .collect()
    }

    fn link(href: &str, label: &str) -> (String, String) {
        (href.to_owned(), label.to_owned())
    }

    #[test]
    fn bare_http_url() {
        // 原標籤：裸 http(s) 網址成連結且 href 正確
        let pieces = split("看 https://example.com/a 這裡").unwrap();
        assert_eq!(
            pieces,
            vec![
                Piece::Text("看 "),
                Piece::Link {
                    href: "https://example.com/a".into(),
                    label: "https://example.com/a"
                },
                Piece::Text(" 這裡"),
            ]
        );
    }

    #[test]
    fn www_gets_http_prefix_but_label_does_not() {
        // 原標籤：www. 網域補 http:// 成連結，顯示文字不帶 scheme
        assert_eq!(
            links("www.example.com"),
            vec![link("http://www.example.com", "www.example.com")]
        );
    }

    #[test]
    fn email_becomes_mailto() {
        // 原標籤：電子郵件轉成 mailto 連結
        assert_eq!(
            links("寄 foo@bar.com 給我"),
            vec![link("mailto:foo@bar.com", "foo@bar.com")]
        );
    }

    #[test]
    fn trailing_punctuation_is_not_eaten() {
        // 原標籤：結尾標點不吃：句點剝掉／驚嘆號剝掉
        assert_eq!(
            links("見 https://example.com. 與 https://x.io! 收"),
            vec![
                link("https://example.com", "https://example.com"),
                link("https://x.io", "https://x.io")
            ]
        );
    }

    #[test]
    fn parentheses_balance() {
        // 原標籤：右括號配對：(url) 不含 )；url_(c) 保留配對括號
        assert_eq!(
            links("(https://a/b)"),
            vec![link("https://a/b", "https://a/b")]
        );
        assert_eq!(
            links("https://a/b_(c)"),
            vec![link("https://a/b_(c)", "https://a/b_(c)")]
        );
        assert_eq!(
            links("（https://a/b）"),
            vec![link("https://a/b", "https://a/b")]
        );
    }

    #[test]
    fn url_stops_before_inline_html() {
        // 原標籤：URL 相鄰行內 HTML 不吃進佔位符：<br> 在連結外
        assert_eq!(
            links("見 http://x.com<br> 後"),
            vec![link("http://x.com", "http://x.com")]
        );
    }

    #[test]
    fn underscores_in_path_stay_in_one_link() {
        // 原標籤：URL 路徑內的底線不被當強調（整段網址進同一個 <a>）
        assert_eq!(
            links("見 https://x/a_b_c/d_e 完"),
            vec![link("https://x/a_b_c/d_e", "https://x/a_b_c/d_e")]
        );
    }

    #[test]
    fn local_part_does_not_eat_chinese() {
        // 原標籤：中文緊接郵件：local part 不吃中文
        assert_eq!(
            links("信箱聯絡foo@bar.com，謝謝"),
            vec![link("mailto:foo@bar.com", "foo@bar.com")]
        );
    }

    #[test]
    fn uppercase_alone_is_skipped_by_case_sensitive_prefilter() {
        // 保留的 bug：預過濾區分大小寫
        assert_eq!(split("HTTPS://EXAMPLE.COM"), None);
        assert_eq!(split("WWW.X.COM"), None);
        // 同一節點另有小寫 http 時，大寫那個又會被連結
        assert_eq!(links("HTTPS://A.COM http://b.io").len(), 2);
    }

    #[test]
    fn rejected_candidates() {
        assert_eq!(split("http:// x"), None);
        assert_eq!(split("http://-x"), None);
        assert_eq!(split("http://[::1]"), None);
        assert_eq!(split("www."), None);
        assert_eq!(split("awww.x.com"), None, "前面緊貼英數字不觸發");
        assert_eq!(
            links("中www.x.com"),
            vec![link("http://www.x.com", "www.x.com")]
        );
        assert_eq!(links("_http://x.y"), vec![link("http://x.y", "http://x.y")]);
    }

    #[test]
    fn long_runs_of_closing_parens_trim_in_linear_time() {
        let text = format!("http://x{}", ")".repeat(50_000));
        let start = std::time::Instant::now();
        assert_eq!(links(&text), vec![link("http://x", "http://x")]);
        assert!(
            start.elapsed() < std::time::Duration::from_secs(1),
            "{:?}",
            start.elapsed()
        );
        // 成對的照留，多出來的剝掉（半形、全形各自算）
        assert_eq!(
            links("http://x/(a))）"),
            vec![link("http://x/(a)", "http://x/(a)")]
        );
        assert_eq!(
            links("http://x/（a）)）"),
            vec![link("http://x/（a）", "http://x/（a）")]
        );
    }

    #[test]
    fn trimming_quirks_preserved() {
        // `http://_` 剝掉底線後只剩 http:// 仍成連結；] 不修剪
        assert_eq!(links("http://_"), vec![link("http://", "http://")]);
        assert_eq!(
            links("[見 https://x.com]"),
            vec![link("https://x.com]", "https://x.com]")]
        );
    }

    #[test]
    fn email_domain_backtracking() {
        assert_eq!(links("a@b.co1"), vec![link("mailto:a@b.co", "a@b.co")]);
        assert_eq!(links("a@b.com."), vec![link("mailto:a@b.com", "a@b.com")]);
        assert_eq!(links("a@b.x"), vec![]);
        assert_eq!(links("x.a@b.cc"), vec![link("mailto:x.a@b.cc", "x.a@b.cc")]);
    }

    #[test]
    fn triggers_inside_a_url_are_skipped() {
        assert_eq!(
            links("https://x.com/www.y/a@b.cc end"),
            vec![link(
                "https://x.com/www.y/a@b.cc",
                "https://x.com/www.y/a@b.cc"
            )]
        );
    }

    #[test]
    fn pathological_long_word_is_linear() {
        // 原標籤：病態長字元塊不退化成 O(n²)（200k 個 a，1 秒內）
        let text = "a".repeat(200_000) + "@";
        let started = std::time::Instant::now();
        let _ = split(&text);
        assert!(started.elapsed().as_secs_f64() < 1.0);
    }
}
