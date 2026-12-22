//! 和原版（Python）逐筆比對：資料由 `tools/gen_differential.py` 用原版程式產生。

use readmd::document::decode;
use readmd::frontmatter::split_front_matter;
use readmd::markdown::{Block, Chunk, DefItem, Document, parse};

pub struct MdCase {
    pub input: &'static str,
    pub heading_ids: &'static [&'static str],
    pub hrefs: &'static [&'static str],
    pub images: &'static [(&'static str, &'static str)],
}

/// 前置資料的一筆案例：原文、原版解析出的欄位（沒有前置資料時是 `None`）、剩下的內文。
pub type FrontMatterCase = (&'static str, Option<&'static [(&'static str, &'static str)]>, &'static str);

include!("data/differential_cases.rs");

#[test]
fn decode_matches_original() {
    let mut failures = Vec::new();
    for (raw, text, encoding) in DECODE_CASES {
        let (got_text, got_encoding) = decode(raw);
        if got_text != *text || got_encoding != *encoding {
            failures.push(format!("{raw:x?}\n  原版 {encoding} {text:?}\n  移植 {got_encoding} {got_text:?}"));
        }
    }
    assert!(failures.is_empty(), "{} 筆不同：\n{}", failures.len(), failures.join("\n"));
}

#[test]
fn front_matter_matches_original() {
    let mut failures = Vec::new();
    for (input, rows, body) in FRONT_MATTER_CASES {
        let (got, got_body) = split_front_matter(input);
        let got_rows: Option<Vec<(&str, &str)>> =
            got.as_ref().map(|fm| fm.rows.iter().map(|(k, v)| (k.as_str(), v.as_str())).collect());
        let want_rows: Option<Vec<(&str, &str)>> = rows.map(<[_]>::to_vec);
        if got_rows != want_rows || got_body != *body {
            failures.push(format!(
                "{input:?}\n  原版 {want_rows:?} 內文 {body:?}\n  移植 {got_rows:?} 內文 {got_body:?}"
            ));
        }
    }
    assert!(failures.is_empty(), "{} 筆不同：\n{}", failures.len(), failures.join("\n"));
}

/// 依文件順序收集標題 id、連結目標（依第一次出現的位置）、圖片。
struct Collected {
    ids: Vec<String>,
    hrefs: Vec<String>,
    images: Vec<(String, String)>,
}

fn collect(doc: &Document) -> Collected {
    fn walk(blocks: &[Block], doc: &Document, out: &mut Collected) {
        let inline = |inline: &readmd::markdown::Inline, out: &mut Collected| {
            let mut last = None;
            for (_, style) in inline.spans() {
                if let Some(link) = style.link
                    && last != Some(link)
                {
                    out.hrefs.push(doc.links[link as usize].clone());
                }
                last = style.link;
            }
        };
        for block in blocks {
            match block {
                Block::Heading { id, content, .. } => {
                    out.ids.push(id.clone());
                    inline(content, out);
                }
                // 只有程式產生的頁面才有，Markdown 解析不會產生
                Block::PageTitle { content, .. } => inline(content, out),
                Block::Paragraph { chunks, .. } => {
                    for chunk in chunks {
                        match chunk {
                            Chunk::Text(text) => inline(text, out),
                            Chunk::Image(image) => {
                                if let Some(link) = image.link {
                                    out.hrefs.push(doc.links[link as usize].clone());
                                }
                                out.images.push((image.src.clone(), image.alt.clone()));
                            }
                        }
                    }
                }
                Block::Quote(inner) | Block::Notice { blocks: inner, .. } => walk(inner, doc, out),
                Block::List { items, .. } => items.iter().for_each(|item| walk(&item.blocks, doc, out)),
                Block::Table { header, rows, .. } => {
                    header.iter().chain(rows.iter().flatten()).for_each(|cell| inline(cell, out));
                }
                Block::DefList(items) => {
                    for item in items {
                        match item {
                            DefItem::Title(title) => inline(title, out),
                            DefItem::Definition(inner) => walk(inner, doc, out),
                        }
                    }
                }
                Block::Footnotes(notes) => notes.iter().for_each(|note| walk(&note.blocks, doc, out)),
                Block::Code { .. } | Block::Rule | Block::FrontMatter(_) => {}
            }
        }
    }
    let mut out = Collected { ids: Vec::new(), hrefs: Vec::new(), images: Vec::new() };
    walk(&doc.blocks, doc, &mut out);
    out
}

/// 已知且刻意的差異（DESIGN.md 第 1 條：Markdown 方言改用 CommonMark + GFM）。
/// 這些輸入照樣要跟原版不同；哪天變成一樣，代表行為變了，要回來看。
const KNOWN_DIFFERENCES: &[(&str, &str)] = &[(
    "# 結尾的井號 ##\n\n#沒有空白\n\n####### 七個\n",
    "CommonMark 的標題井號後面要有空白、最多 6 個；原版（Python-Markdown）不用空白、7 個以上當第 6 層",
)];

#[test]
fn markdown_matches_original() {
    let mut failures = Vec::new();
    for (input, _) in KNOWN_DIFFERENCES {
        let case = MARKDOWN_CASES.iter().find(|c| c.input == *input).expect("已知差異的輸入要在資料裡");
        assert_ne!(collect(&parse(input)).ids, case.heading_ids, "已知差異消失了：{input:?}");
    }
    for case in MARKDOWN_CASES.iter().filter(|c| !KNOWN_DIFFERENCES.iter().any(|(i, _)| *i == c.input)) {
        let got = collect(&parse(case.input));
        let want_images: Vec<(String, String)> =
            case.images.iter().map(|(s, a)| ((*s).to_owned(), (*a).to_owned())).collect();
        let mut problems = Vec::new();
        if got.ids != case.heading_ids {
            problems.push(format!("  標題 id：原版 {:?}\n           移植 {:?}", case.heading_ids, got.ids));
        }
        if got.hrefs != case.hrefs {
            problems.push(format!("  連結：原版 {:?}\n        移植 {:?}", case.hrefs, got.hrefs));
        }
        if got.images != want_images {
            problems.push(format!("  圖片：原版 {want_images:?}\n        移植 {:?}", got.images));
        }
        if !problems.is_empty() {
            failures.push(format!("{:?}\n{}", case.input, problems.join("\n")));
        }
    }
    assert!(failures.is_empty(), "{} 筆不同：\n{}", failures.len(), failures.join("\n\n"));
}
