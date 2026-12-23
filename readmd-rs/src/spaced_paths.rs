//! 路徑含空白、又沒用 `<>` 括起來的連結與圖片：`![圖](my pic.png)`。
//!
//! CommonMark 不把這種寫法當連結，原版的 Python-Markdown 會。做法：解析之前先把路徑補上 `<>`
//! （`![圖](<my pic.png>)`），程式碼、HTML、已經成立的連結都不動。

use std::borrow::Cow;
use std::ops::Range;

use pulldown_cmark::{Event, Options, Parser, Tag};

/// 路徑（含標題）最長掃多遠、`]` 往回找 `[` 最遠找多遠（位元組）。
/// 真的路徑和替代文字不會這麼長；沒有上限的話，塞滿 `](` 的一長行會變成平方時間。
const MAX_DESTINATION: usize = 1024;
const MAX_LABEL: usize = 2048;

/// 替需要的路徑補上 `<>`；沒有這種寫法時原樣借用。
pub fn quote(body: &str, options: Options) -> Cow<'_, str> {
    let found = candidates(body);
    if found.is_empty() {
        return Cow::Borrowed(body);
    }
    let literal = literal_ranges(body, options);
    let mut out = String::with_capacity(body.len() + found.len() * 2);
    let mut copied = 0;
    for Candidate { span, path } in found {
        // 第一個結尾在候選之後的範圍；它的開頭在候選結束之前就是重疊
        let next = literal.partition_point(|r| r.end <= span.start);
        if path.start < copied || literal.get(next).is_some_and(|r| r.start < span.end) {
            continue;
        }
        out.push_str(&body[copied..path.start]);
        out.push('<');
        out.push_str(&body[path.clone()]);
        out.push('>');
        copied = path.end;
    }
    out.push_str(&body[copied..]);
    Cow::Owned(out)
}

struct Candidate {
    /// 整段寫法，從 `[` 到 `)`。
    span: Range<usize>,
    /// 路徑本身（去掉前後空白與標題）。
    path: Range<usize>,
}

fn candidates(body: &str) -> Vec<Candidate> {
    let mut found = Vec::new();
    for (at, _) in body.match_indices("](") {
        let open = at + 2;
        if let Some(close) = closing_paren(body, open)
            && let Some(path) = spaced_path(body, open..close)
            && let Some(start) = label_start(body, at)
        {
            found.push(Candidate {
                span: start..close + 1,
                path,
            });
        }
    }
    found
}

/// `open` 是 `(` 後面的位置；回傳同一行裡和它成對的 `)`。
fn closing_paren(body: &str, open: usize) -> Option<usize> {
    let mut depth = 1;
    for (i, byte) in body.as_bytes()[open..]
        .iter()
        .enumerate()
        .take(MAX_DESTINATION)
    {
        match byte {
            b'\n' | b'\r' => return None,
            b'(' => depth += 1,
            b')' => {
                depth -= 1;
                if depth == 0 {
                    return Some(open + i);
                }
            }
            _ => {}
        }
    }
    None
}

/// 括號裡的路徑中間有空白、又沒有 `<>` 時，回傳它的範圍（不含結尾用引號括著的標題）。
fn spaced_path(body: &str, inside: Range<usize>) -> Option<Range<usize>> {
    let text = body[inside.clone()].trim_end_matches(' ');
    let mut path = text;
    for quote in ['"', '\''] {
        // 標題：結尾是引號，前面還有一個同樣的引號，再前面是空白
        if let Some(rest) = text.strip_suffix(quote)
            && let Some(at) = rest.find(quote)
            && rest[..at].ends_with(' ')
        {
            path = &rest[..at];
        }
    }
    let path = path.trim_matches(' ');
    if !path.contains(' ') || path.contains(['<', '>']) {
        return None;
    }
    let start = inside.start + (text.len() - text.trim_start_matches(' ').len());
    Some(start..start + path.len())
}

/// `close` 是 `]` 的位置；往回找成對的 `[`（同一段落內、沒有被反斜線跳脫）。註腳引用不算。
fn label_start(body: &str, close: usize) -> Option<usize> {
    let bytes = body.as_bytes();
    let escaped = |at: usize| {
        bytes[..at]
            .iter()
            .rev()
            .take_while(|&&b| b == b'\\')
            .count()
            % 2
            == 1
    };
    if escaped(close) {
        return None;
    }
    let mut depth = 1;
    for at in (close.saturating_sub(MAX_LABEL)..close).rev() {
        match bytes[at] {
            b'\n' if bytes[at + 1] == b'\n' => return None,
            b']' if !escaped(at) => depth += 1,
            b'[' if !escaped(at) => {
                depth -= 1;
                if depth == 0 {
                    return (bytes[at + 1] != b'^').then_some(at);
                }
            }
            _ => {}
        }
    }
    None
}

/// 照字面顯示、不解析的範圍：程式碼和 HTML（依位置排好、互不重疊）。
fn literal_ranges(body: &str, options: Options) -> Vec<Range<usize>> {
    Parser::new_ext(body, options)
        .into_offset_iter()
        .filter_map(|(event, range)| match event {
            Event::Code(_)
            | Event::InlineHtml(_)
            | Event::Start(Tag::CodeBlock(_) | Tag::HtmlBlock) => Some(range),
            _ => None,
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn quoted(body: &str) -> String {
        quote(body, Options::empty()).into_owned()
    }

    #[test]
    fn spaced_destinations_get_angle_brackets() {
        // 期望的路徑都是原版（Python-Markdown）實測取到的
        assert_eq!(quoted("![圖](my pic.png)"), "![圖](<my pic.png>)");
        assert_eq!(
            quoted("[甲](my file.md) 和 [乙](b c.md)"),
            "[甲](<my file.md>) 和 [乙](<b c.md>)"
        );
        assert_eq!(
            quoted("[乙](my file.md \"標 題\")"),
            "[乙](<my file.md> \"標 題\")"
        );
        assert_eq!(quoted("[戊](a b.md 'x y')"), "[戊](<a b.md> 'x y')");
        assert_eq!(quoted("[己]( c d.md )"), "[己]( <c d.md> )");
        assert_eq!(quoted("![丁](a (b c).png)"), "![丁](<a (b c).png>)");
        assert_eq!(quoted("[庚](a \"b c\".md)"), "[庚](<a \"b c\".md>)");
        assert_eq!(
            quoted("[![圖](a b.png)](https://x.io)"),
            "[![圖](<a b.png>)](https://x.io)"
        );
    }

    #[test]
    fn everything_else_is_left_alone() {
        for body in [
            "![圖](pic.png)",
            "[甲](a.md \"標題\")",
            "[甲](<a b.md>)",
            "`[甲](a b.md)`",
            "```\n[甲](a b.md)\n```",
            "<div>\n[甲](a b.md)\n</div>",
            "\\[甲](a b.md)",
            "[甲\\](a b.md)",
            "文字](a b.md)",
            "[甲](a\nb.md)",
            "[甲](a b.md",
            "[^1](a b)",
        ] {
            assert_eq!(quoted(body), body);
        }
        // 程式碼後面的照樣處理
        assert_eq!(quoted("`[甲](a b)` [乙](c d)"), "`[甲](a b)` [乙](<c d>)");
    }

    #[test]
    fn many_unclosed_brackets_stay_fast() {
        let started = std::time::Instant::now();
        quoted(&"](".repeat(40_000));
        quoted(&"](a b)".repeat(20_000));
        assert!(started.elapsed().as_secs() < 5, "{:?}", started.elapsed());
    }
}
