//! Markdown → 區塊模型（對應 `document.markdown_to_html` 與 `qt_html.py` 的樹改寫）。
//!
//! 原版把 Markdown 轉成 HTML 再交給 Qt；這裡用 pulldown-cmark（CommonMark＋GFM）的事件流
//! 直接建自己的區塊模型，排版層（`layout.rs`）再把它畫出來。模型不碰 egui，可以直接測試。

use std::collections::HashMap;

use pulldown_cmark::{Alignment, CodeBlockKind, Event, HeadingLevel, Options, Parser, Tag, TagEnd};

use crate::autolink::{self, Piece};
use crate::frontmatter::{self, FrontMatter};
use crate::slug::SlugSet;

/// 一段行內文字的樣式。
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Style {
    pub bold: bool,
    pub italic: bool,
    pub strike: bool,
    /// 行內碼（等寬、淡底）。
    pub code: bool,
    /// 等寬字、沒有底色（程式產生的頁面用，原版的 `span.mono`）。
    pub mono: bool,
    /// 上標（註腳編號）。
    pub sup: bool,
    /// 連結：`Document::links` 的索引。
    pub link: Option<u32>,
}

/// 同一樣式的一段文字：`Inline::text[前一段的 end..end]`。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Run {
    pub end: usize,
    pub style: Style,
}

/// 一段可排版的行內內容（一個標題、一段文字、一格表格……）。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Inline {
    pub text: String,
    pub runs: Vec<Run>,
    /// 文字中的錨點（位元組位置, id），例如註腳引用處。
    pub anchors: Vec<(usize, String)>,
    /// 行內圖片（位元組位置, 圖片）；文字裡的那個位置是 [`OBJECT`]。
    pub images: Vec<(usize, Image)>,
}

/// 會被縮成一個半形空白的字元：tab、U+2028 等都算。不換行空格照留；全形空白和
/// `&emsp;` 這一組固定寬度的空白也照留，中文段落常用它們縮排（原版也特別留住，見 `app/qt_html.py`）。
fn collapses(c: char) -> bool {
    c.is_whitespace() && !matches!(c, '\u{a0}' | '\u{2000}'..='\u{200a}' | '\u{3000}')
}

/// 行內圖片在文字裡占的字元（U+FFFC，和 Qt 的文件一樣）。
pub const OBJECT: char = '\u{FFFC}';

impl Inline {
    pub fn plain(text: &str) -> Self {
        let mut inline = Self::default();
        inline.push(text, Style::default());
        inline
    }

    pub fn is_blank(&self) -> bool {
        self.text.trim().is_empty()
    }

    /// 只有一張圖片，而且圖片外面沒有包連結。
    pub fn is_lone_image(&self) -> bool {
        matches!(&self.images[..], [(_, image)] if image.link.is_none())
            && self.text.trim().chars().eq([OBJECT])
    }

    /// 接一張圖片。
    pub fn push_image(&mut self, image: Image, style: Style) {
        self.images.push((self.text.len(), image));
        self.push(OBJECT.encode_utf8(&mut [0; 4]), style);
    }

    /// 接一段文字；和前一段同樣式就併在一起。
    ///
    /// 空白照原版：原版把 HTML 交給 Qt，Qt 的剖析器把連續的空白字元縮成一個半形空白，
    /// 開頭與換行後的空白丟掉（哪些字元算，見 [`collapses`]）。`\n` 是硬換行（`<br>`），照留。
    pub fn push(&mut self, text: &str, style: Style) {
        let start = self.text.len();
        for c in text.chars() {
            if c != '\n' && collapses(c) {
                if !matches!(self.text.chars().next_back(), None | Some(' ' | '\n')) {
                    self.text.push(' ');
                }
            } else {
                self.text.push(c);
            }
        }
        if self.text.len() == start {
            return;
        }
        let end = self.text.len();
        match self.runs.last_mut() {
            Some(last) if last.style == style => last.end = end,
            _ => self.runs.push(Run { end, style }),
        }
    }

    /// 每一段 (位元組範圍, 樣式)。
    pub fn spans(&self) -> impl Iterator<Item = (std::ops::Range<usize>, Style)> + '_ {
        let mut start = 0;
        self.runs.iter().map(move |run| {
            let range = start..run.end;
            start = run.end;
            (range, run.style)
        })
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Image {
    /// 作者寫的原始路徑（破圖佔位要顯示這個）。
    pub src: String,
    pub alt: String,
    /// 圖片外面包著的連結。
    pub link: Option<u32>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Align {
    None,
    Left,
    Center,
    Right,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ListItem {
    /// 任務清單：`Some(true)` 已勾選。
    pub task: Option<bool>,
    pub blocks: Vec<Block>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DefItem {
    Title(Inline),
    Definition(Vec<Block>),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Footnote {
    pub label: String,
    pub number: usize,
    pub blocks: Vec<Block>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum NoticeKind {
    /// 左邊 accent 色條（歡迎頁、錯誤頁）。
    Info,
    /// 左邊黃色條（大檔警告）。
    Warn,
    /// 不加框，文字用次要色（錯誤頁的提示行）。
    Muted,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Block {
    Heading {
        level: u8,
        id: String,
        content: Inline,
    },
    /// 程式產生的頁面（歡迎頁、錯誤頁）的標題：原版是一般的 `<h1>`、`<h2>`，沒有 Markdown 標題的底線。
    PageTitle {
        level: u8,
        content: Inline,
    },
    /// `tight`：緊湊清單裡沒有 `<p>` 包著的文字（上下不留段落間距）。
    Paragraph {
        content: Inline,
        tight: bool,
    },
    Code {
        lang: String,
        code: String,
    },
    Quote(Vec<Block>),
    List {
        start: Option<u64>,
        items: Vec<ListItem>,
    },
    Table {
        aligns: Vec<Align>,
        header: Vec<Inline>,
        rows: Vec<Vec<Inline>>,
    },
    Rule,
    DefList(Vec<DefItem>),
    Footnotes(Vec<Footnote>),
    Notice {
        kind: NoticeKind,
        blocks: Vec<Block>,
    },
    FrontMatter(Vec<(String, String)>),
}

/// 解析好的一份文件。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Document {
    pub blocks: Vec<Block>,
    /// 連結目標（`Style::link` 指到這裡）。
    pub links: Vec<String>,
    /// 有沒有程式碼區塊（換主題時要重排高亮）。
    pub has_code: bool,
}

impl Document {
    /// 所有行內內容，依文件順序。
    pub fn inlines(&self) -> Vec<&Inline> {
        fn walk<'a>(blocks: &'a [Block], out: &mut Vec<&'a Inline>) {
            for block in blocks {
                match block {
                    Block::Heading { content, .. }
                    | Block::PageTitle { content, .. }
                    | Block::Paragraph { content, .. } => {
                        out.push(content);
                    }
                    Block::Quote(inner) | Block::Notice { blocks: inner, .. } => walk(inner, out),
                    Block::List { items, .. } => items.iter().for_each(|i| walk(&i.blocks, out)),
                    Block::Table { header, rows, .. } => {
                        out.extend(header.iter().chain(rows.iter().flatten()))
                    }
                    Block::DefList(items) => items.iter().for_each(|i| match i {
                        DefItem::Title(title) => out.push(title),
                        DefItem::Definition(inner) => walk(inner, out),
                    }),
                    Block::Footnotes(notes) => notes.iter().for_each(|n| walk(&n.blocks, out)),
                    Block::Code { .. } | Block::Rule | Block::FrontMatter(_) => {}
                }
            }
        }
        let mut out = Vec::new();
        walk(&self.blocks, &mut out);
        out
    }
}

fn options() -> Options {
    // 單一波浪線開下標再原樣印回 `~`，讓刪除線只認 `~~`（原版的行為）
    Options::ENABLE_TABLES
        | Options::ENABLE_FOOTNOTES
        | Options::ENABLE_STRIKETHROUGH
        | Options::ENABLE_TASKLISTS
        | Options::ENABLE_DEFINITION_LIST
        | Options::ENABLE_SUBSCRIPT
}

/// 解析整份文字：先剝 front matter，再轉 Markdown。
pub fn parse(text: &str) -> Document {
    let (front_matter, body) = frontmatter::split_front_matter(text);
    parse_body(body, front_matter)
}

/// 不剝 front matter，直接轉（歡迎頁、錯誤頁這些程式自己組的內容用）。
pub fn parse_fragment(text: &str) -> Document {
    parse_body(text, None)
}

/// 去掉開頭和結尾的空行（只有半形空白的也算），中間的照留。
fn without_outer_blank_lines(code: &str) -> String {
    let blank = |line: &&str| line.bytes().all(|b| b == b' ');
    let lines: Vec<&str> = code.split('\n').collect();
    let start = lines.iter().take_while(|line| blank(line)).count();
    let end = lines.iter().rev().take_while(|line| blank(line)).count();
    lines
        .get(start..lines.len() - end)
        .unwrap_or_default()
        .join("\n")
}

/// Python-Markdown 先把整份原始碼 `expandtabs(4)`（`NormalizeWhitespace`）：tab 換成空白，
/// 補到下一個 4 的倍數欄（欄數以字元算，換行歸零）。程式碼區塊裡的對齊因此和原版一樣。
fn expand_tabs(text: &str) -> std::borrow::Cow<'_, str> {
    const TAB: usize = 4;
    if !text.contains('\t') {
        return std::borrow::Cow::Borrowed(text);
    }
    let mut out = String::with_capacity(text.len() + 16);
    let mut column = 0;
    for c in text.chars() {
        match c {
            '\t' => {
                let spaces = TAB - column % TAB;
                out.extend(std::iter::repeat_n(' ', spaces));
                column += spaces;
            }
            '\n' | '\r' => {
                out.push(c);
                column = 0;
            }
            _ => {
                out.push(c);
                column += 1;
            }
        }
    }
    std::borrow::Cow::Owned(out)
}

fn parse_body(body: &str, front_matter: Option<FrontMatter>) -> Document {
    let body = &*expand_tabs(body);
    let body = &*crate::spaced_paths::quote(body, options());
    let mut builder = Builder::default();
    if body.contains("[^") {
        // 引用可能出現在定義之前，先掃一遍定義的順序才知道編號
        for event in Parser::new_ext(body, options()) {
            if let Event::Start(Tag::FootnoteDefinition(label)) = event
                && !builder.footnote_order.iter().any(|l| *l == *label)
            {
                builder.footnote_order.push(label.to_string());
            }
        }
    }
    let mut events = Parser::new_ext(body, options())
        .into_offset_iter()
        .peekable();
    let mut line_start = false;
    while let Some((event, range)) = events.next() {
        let starts_line = matches!(
            event,
            Event::SoftBreak | Event::HardBreak | Event::Start(Tag::Paragraph | Tag::Item)
        );
        match event {
            // 原版把實體（`&amp;`）與跳脫字元（`\_`）換成佔位符，所以裸網址掃到那裡就停、
            // 佔位符本身也不會被掃成網址。這裡照做：這種文字不併入待掃描的文字。
            Event::Text(text) if is_entity(&body[range.clone()]) => builder.opaque_text(&text),
            Event::Text(text) if is_escaped(body, range.start) => {
                // 跳脫字元的範圍從被跳脫的字開始（反斜線不在範圍內），後面可能接著一般文字
                let split = text.chars().next().map_or(0, char::len_utf8);
                builder.opaque_text(&text[..split]);
                if split < text.len() {
                    builder.event(Event::Text(text[split..].to_owned().into()));
                }
            }
            // 整行只有全形空白這類字元：當成沒有字，不在句子中間留一段空格（寫成實體的照留）
            Event::Text(text)
                if line_start
                    && text.trim().is_empty()
                    && matches!(
                        events.peek(),
                        Some((
                            Event::SoftBreak
                                | Event::HardBreak
                                | Event::End(TagEnd::Paragraph | TagEnd::Item),
                            _
                        ))
                    ) => {}
            other => builder.event(other),
        }
        line_start = starts_line;
    }
    builder.finish(front_matter)
}

/// 原始碼片段是 HTML 實體（`&amp;`、`&#160;`）。
fn is_entity(source: &str) -> bool {
    source.len() >= 3
        && source.len() <= 40
        && source.starts_with('&')
        && source.ends_with(';')
        && !source[1..source.len() - 1].contains(char::is_whitespace)
}

/// `start` 位置的字前面是奇數個反斜線，也就是被跳脫了（`\\_` 是跳脫反斜線，不算）。
fn is_escaped(body: &str, start: usize) -> bool {
    body.as_bytes()[..start]
        .iter()
        .rev()
        .take_while(|&&b| b == b'\\')
        .count()
        % 2
        == 1
}

// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum InlineKind {
    Paragraph { tight: bool },
    Heading(u8),
    Cell,
    DefTitle,
}

struct InlineBuilder {
    kind: InlineKind,
    current: Inline,
    /// 連續的純文字（一個「文字節點」），收齊才做自動連結。
    pending: String,
    pending_style: Style,
    bold: u32,
    italic: u32,
    strike: u32,
    links: Vec<Option<u32>>,
    /// 原始 HTML `<a>` 推進來的連結個數（`</a>` 只彈自己推的）。
    html_links: u32,
    /// 正在收集的圖片（替代文字還在累積）。
    image: Option<Image>,
}

impl InlineBuilder {
    fn new(kind: InlineKind) -> Self {
        Self {
            kind,
            current: Inline::default(),
            pending: String::new(),
            pending_style: Style::default(),
            bold: 0,
            italic: 0,
            strike: 0,
            links: Vec::new(),
            html_links: 0,
            image: None,
        }
    }

    fn style(&self) -> Style {
        Style {
            bold: self.bold > 0,
            italic: self.italic > 0,
            strike: self.strike > 0,
            code: false,
            mono: false,
            sup: false,
            link: self.links.last().copied().flatten(),
        }
    }
}

enum Container {
    Root(Vec<Block>),
    Quote(Vec<Block>),
    List {
        start: Option<u64>,
        items: Vec<ListItem>,
    },
    Item(ListItem),
    Footnote {
        label: String,
        blocks: Vec<Block>,
    },
    DefList(Vec<DefItem>),
    Definition(Vec<Block>),
    Table {
        aligns: Vec<Align>,
        header: Vec<Inline>,
        rows: Vec<Vec<Inline>>,
        row: Vec<Inline>,
    },
}

struct Builder {
    stack: Vec<Container>,
    inline: Option<InlineBuilder>,
    code: Option<(String, String)>,
    html_block: Option<String>,
    links: Vec<String>,
    slugs: SlugSet,
    footnotes: HashMap<String, Vec<Block>>,
    /// 註腳定義出現的順序（原版依定義順序編號，沒被引用的也照樣列出）。
    footnote_order: Vec<String>,
    /// 每個註腳被引用了幾次（每次引用各有一個錨點與返回連結）。
    footnote_refs: HashMap<String, usize>,
    has_code: bool,
    /// 原始 HTML `<a>` 的深度：大於 0 時不做自動連結；進入區塊時歸零。
    html_a_depth: i32,
}

impl Default for Builder {
    fn default() -> Self {
        Self {
            stack: vec![Container::Root(Vec::new())],
            inline: None,
            code: None,
            html_block: None,
            links: Vec::new(),
            slugs: SlugSet::default(),
            footnotes: HashMap::new(),
            footnote_order: Vec::new(),
            footnote_refs: HashMap::new(),
            has_code: false,
            html_a_depth: 0,
        }
    }
}

impl Builder {
    fn event(&mut self, event: Event<'_>) {
        match event {
            Event::Start(tag) => self.start(tag),
            Event::End(end) => self.end(end),
            Event::Text(text) => {
                if let Some((_, code)) = &mut self.code {
                    code.push_str(&text);
                } else if let Some(html) = &mut self.html_block {
                    html.push_str(&text);
                } else {
                    self.text(&text);
                }
            }
            Event::Code(code) => {
                let style = Style {
                    code: true,
                    ..self.inline_mut().style()
                };
                self.push_styled(&code, style);
            }
            Event::Html(html) => {
                if let Some(buf) = &mut self.html_block {
                    buf.push_str(&html);
                }
            }
            Event::InlineHtml(html) => self.inline_html(&html),
            Event::FootnoteReference(label) => self.footnote_reference(&label),
            Event::SoftBreak => self.text(" "),
            Event::HardBreak => self.text("\n"),
            Event::Rule => {
                self.close_inline();
                self.push_block(Block::Rule);
            }
            Event::TaskListMarker(checked) => {
                if let Some(Container::Item(item)) = self.stack.last_mut() {
                    item.task = Some(checked);
                }
            }
            Event::InlineMath(_) | Event::DisplayMath(_) => {}
        }
    }

    fn start(&mut self, tag: Tag<'_>) {
        match tag {
            Tag::Paragraph => self.open_inline(InlineKind::Paragraph { tight: false }),
            Tag::Heading { level, .. } => {
                self.open_inline(InlineKind::Heading(heading_level(level)))
            }
            Tag::BlockQuote(_) => self.open_container(Container::Quote(Vec::new())),
            Tag::CodeBlock(kind) => {
                self.close_inline();
                let lang = match kind {
                    CodeBlockKind::Fenced(info) => {
                        info.split_whitespace().next().unwrap_or("").to_owned()
                    }
                    CodeBlockKind::Indented => String::new(),
                };
                self.code = Some((lang, String::new()));
            }
            Tag::HtmlBlock => {
                self.close_inline();
                self.html_block = Some(String::new());
            }
            Tag::List(start) => self.open_container(Container::List {
                start,
                items: Vec::new(),
            }),
            Tag::Item => self.open_container(Container::Item(ListItem {
                task: None,
                blocks: Vec::new(),
            })),
            Tag::FootnoteDefinition(label) => {
                self.open_container(Container::Footnote {
                    label: label.to_string(),
                    blocks: Vec::new(),
                });
            }
            Tag::DefinitionList => self.open_container(Container::DefList(Vec::new())),
            Tag::DefinitionListTitle => self.open_inline(InlineKind::DefTitle),
            Tag::DefinitionListDefinition => self.open_container(Container::Definition(Vec::new())),
            Tag::Table(aligns) => self.open_container(Container::Table {
                aligns: aligns.into_iter().map(convert_align).collect(),
                header: Vec::new(),
                rows: Vec::new(),
                row: Vec::new(),
            }),
            Tag::TableHead | Tag::TableRow => {
                if let Some(Container::Table { row, .. }) = self.stack.last_mut() {
                    row.clear();
                }
            }
            Tag::TableCell => self.open_inline(InlineKind::Cell),
            Tag::Emphasis => self.with_style(|b| b.italic += 1),
            Tag::Strong => self.with_style(|b| b.bold += 1),
            Tag::Strikethrough => self.with_style(|b| b.strike += 1),
            Tag::Subscript => self.text("~"),
            Tag::Superscript | Tag::MetadataBlock(_) => {}
            Tag::Link { dest_url, .. } => {
                let index = self.add_link(&dest_url);
                self.with_style(|b| b.links.push(Some(index)));
            }
            Tag::Image { dest_url, .. } => {
                let link = self.inline_mut().style().link;
                self.flush_pending();
                self.inline_mut().image = Some(Image {
                    src: dest_url.to_string(),
                    alt: String::new(),
                    link,
                });
            }
        }
    }

    fn end(&mut self, end: TagEnd) {
        match end {
            TagEnd::Paragraph | TagEnd::Heading(_) => self.close_inline(),
            TagEnd::BlockQuote(_) => {
                self.close_inline();
                if let Some(Container::Quote(blocks)) = self.pop_container() {
                    self.push_block(Block::Quote(blocks));
                }
            }
            TagEnd::CodeBlock => {
                if let Some((lang, code)) = self.code.take() {
                    let code = without_outer_blank_lines(&code);
                    self.has_code = true;
                    self.push_block(Block::Code { lang, code });
                }
            }
            TagEnd::HtmlBlock => {
                if let Some(html) = self.html_block.take() {
                    for paragraph in html_block_text(&html) {
                        self.push_block(Block::Paragraph {
                            content: Inline::plain(&paragraph),
                            tight: false,
                        });
                    }
                }
            }
            TagEnd::List(_) => {
                self.close_inline();
                if let Some(Container::List { start, items }) = self.pop_container() {
                    self.push_block(Block::List { start, items });
                }
            }
            TagEnd::Item => {
                self.close_inline();
                if let Some(Container::Item(item)) = self.pop_container()
                    && let Some(Container::List { items, .. }) = self.stack.last_mut()
                {
                    items.push(item);
                }
            }
            TagEnd::FootnoteDefinition => {
                self.close_inline();
                if let Some(Container::Footnote { label, blocks }) = self.pop_container() {
                    self.footnotes.entry(label).or_insert(blocks);
                }
            }
            TagEnd::DefinitionList => {
                self.close_inline();
                if let Some(Container::DefList(items)) = self.pop_container() {
                    self.push_block(Block::DefList(items));
                }
            }
            TagEnd::DefinitionListTitle => {
                if let Some(inline) = self.take_inline()
                    && let Some(Container::DefList(items)) = self.stack.last_mut()
                {
                    items.push(DefItem::Title(inline));
                }
            }
            TagEnd::DefinitionListDefinition => {
                self.close_inline();
                if let Some(Container::Definition(blocks)) = self.pop_container()
                    && let Some(Container::DefList(items)) = self.stack.last_mut()
                {
                    items.push(DefItem::Definition(blocks));
                }
            }
            TagEnd::Table => {
                if let Some(Container::Table {
                    aligns,
                    header,
                    rows,
                    ..
                }) = self.pop_container()
                {
                    self.push_block(Block::Table {
                        aligns,
                        header,
                        rows,
                    });
                }
            }
            TagEnd::TableHead => {
                if let Some(Container::Table { header, row, .. }) = self.stack.last_mut() {
                    *header = std::mem::take(row);
                }
            }
            TagEnd::TableRow => {
                if let Some(Container::Table { rows, row, .. }) = self.stack.last_mut() {
                    rows.push(std::mem::take(row));
                }
            }
            TagEnd::TableCell => {
                let cell = self.take_inline().unwrap_or_default();
                if let Some(Container::Table { row, .. }) = self.stack.last_mut() {
                    row.push(cell);
                }
            }
            TagEnd::Emphasis => self.with_style(|b| b.italic = b.italic.saturating_sub(1)),
            TagEnd::Strong => self.with_style(|b| b.bold = b.bold.saturating_sub(1)),
            TagEnd::Strikethrough => self.with_style(|b| b.strike = b.strike.saturating_sub(1)),
            TagEnd::Subscript => self.text("~"),
            TagEnd::Superscript | TagEnd::MetadataBlock(_) => {}
            TagEnd::Link => self.with_style(|b| {
                b.links.pop();
            }),
            TagEnd::Image => self.finish_image(),
        }
    }

    // -- 區塊容器 --------------------------------------------------------------

    fn open_container(&mut self, container: Container) {
        self.close_inline();
        self.html_a_depth = 0;
        self.stack.push(container);
    }

    fn pop_container(&mut self) -> Option<Container> {
        if self.stack.len() > 1 {
            self.stack.pop()
        } else {
            None
        }
    }

    fn push_block(&mut self, block: Block) {
        let target = self.stack.iter_mut().rev().find_map(|c| match c {
            Container::Root(b)
            | Container::Quote(b)
            | Container::Footnote { blocks: b, .. }
            | Container::Definition(b) => Some(b),
            Container::Item(item) => Some(&mut item.blocks),
            _ => None,
        });
        if let Some(blocks) = target {
            blocks.push(block);
        }
    }

    // -- 行內內容 --------------------------------------------------------------

    fn open_inline(&mut self, kind: InlineKind) {
        self.close_inline();
        self.html_a_depth = 0;
        self.inline = Some(InlineBuilder::new(kind));
    }

    /// 目前的行內內容；緊湊清單的項目沒有 `Paragraph` 事件，第一次用到時自動開一個。
    fn inline_mut(&mut self) -> &mut InlineBuilder {
        self.inline
            .get_or_insert_with(|| InlineBuilder::new(InlineKind::Paragraph { tight: true }))
    }

    fn with_style(&mut self, change: impl FnOnce(&mut InlineBuilder)) {
        self.flush_pending();
        change(self.inline_mut());
    }

    fn text(&mut self, text: &str) {
        let inline = self.inline_mut();
        if let Some(image) = &mut inline.image {
            image.alt.push_str(text);
            return;
        }
        let style = inline.style();
        if inline.pending_style != style && !inline.pending.is_empty() {
            self.flush_pending();
        }
        let inline = self.inline_mut();
        inline.pending_style = style;
        inline.pending.push_str(text);
    }

    /// 不參與裸網址掃描的文字（實體、跳脫字元），在程式碼區塊與 HTML 區塊裡照常累積。
    fn opaque_text(&mut self, text: &str) {
        if let Some((_, code)) = &mut self.code {
            code.push_str(text);
        } else if let Some(html) = &mut self.html_block {
            html.push_str(text);
        } else {
            let style = self.inline_mut().style();
            self.push_styled(text, style);
        }
    }

    fn push_styled(&mut self, text: &str, style: Style) {
        self.flush_pending();
        let inline = self.inline_mut();
        if let Some(image) = &mut inline.image {
            image.alt.push_str(text);
        } else {
            inline.current.push(text, style);
        }
    }

    /// 把累積的文字節點寫進去；不在連結、原始 HTML `<a>` 裡才做自動連結。
    fn flush_pending(&mut self) {
        let Some(inline) = self.inline.as_mut() else {
            return;
        };
        if inline.pending.is_empty() {
            return;
        }
        let pending = std::mem::take(&mut inline.pending);
        let style = inline.pending_style;
        let allow_autolink = style.link.is_none() && self.html_a_depth <= 0;
        let pieces = if allow_autolink {
            autolink::split(&pending)
        } else {
            None
        };
        match pieces {
            None => self.inline_mut().current.push(&pending, style),
            Some(pieces) => {
                for piece in pieces {
                    match piece {
                        Piece::Text(text) => self.inline_mut().current.push(text, style),
                        Piece::Link { href, label } => {
                            let index = self.add_link(&href);
                            self.inline_mut().current.push(
                                label,
                                Style {
                                    link: Some(index),
                                    ..style
                                },
                            );
                        }
                    }
                }
            }
        }
    }

    fn add_link(&mut self, href: &str) -> u32 {
        self.links.push(href.to_owned());
        u32::try_from(self.links.len() - 1).unwrap_or(u32::MAX)
    }

    fn finish_image(&mut self) {
        let Some(inline) = self.inline.as_mut() else {
            return;
        };
        let Some(image) = inline.image.take() else {
            return;
        };
        let style = Style {
            link: image.link,
            ..inline.style()
        };
        inline.current.push_image(image, style);
    }

    fn inline_html(&mut self, html: &str) {
        let Some(tag) = parse_tag(html) else {
            return;
        };
        match (tag.name.as_str(), tag.closing) {
            ("br", _) => self.text("\n"),
            ("a", false) => {
                self.html_a_depth += 1;
                if let Some(href) = tag.href {
                    let index = self.add_link(&href);
                    self.with_style(|b| {
                        b.links.push(Some(index));
                        b.html_links += 1;
                    });
                }
            }
            ("a", true) => {
                self.html_a_depth -= 1;
                self.with_style(|b| {
                    if b.html_links > 0 {
                        b.html_links -= 1;
                        b.links.pop();
                    }
                });
            }
            ("b" | "strong", closing) => self.with_style(|b| b.bold = step(b.bold, closing)),
            ("i" | "em", closing) => self.with_style(|b| b.italic = step(b.italic, closing)),
            ("del" | "s" | "strike", closing) => {
                self.with_style(|b| b.strike = step(b.strike, closing))
            }
            _ => {}
        }
    }

    fn footnote_reference(&mut self, label: &str) {
        let number = match self.footnote_order.iter().position(|l| l == label) {
            Some(at) => at + 1,
            None => {
                self.footnote_order.push(label.to_owned());
                self.footnote_order.len()
            }
        };
        let count = self.footnote_refs.entry(label.to_owned()).or_insert(0);
        *count += 1;
        let anchor = backref_anchor(label, *count);
        let index = self.add_link(&format!("#fn:{label}"));
        self.flush_pending();
        let inline = self.inline_mut();
        let at = inline.current.text.len();
        inline.current.anchors.push((at, anchor));
        let style = Style {
            sup: true,
            link: Some(index),
            ..inline.style()
        };
        inline.current.push(&number.to_string(), style);
    }

    /// 結束目前的行內內容，表格格子與定義標題由呼叫端接手，其餘變成區塊。
    fn close_inline(&mut self) {
        let Some(kind) = self.inline.as_ref().map(|i| i.kind) else {
            return;
        };
        if matches!(kind, InlineKind::Cell | InlineKind::DefTitle) {
            return;
        }
        let Some(content) = self.take_inline() else {
            return;
        };
        match kind {
            InlineKind::Paragraph { tight } => {
                if !content.text.is_empty() {
                    self.push_block(Block::Paragraph { content, tight });
                }
            }
            InlineKind::Heading(level) => {
                // 原版 toc 取標題文字時不含圖片（`# Logo ![badge](b.png) Title` 的 id 是 logo-title）；
                // 圖片在這裡是一個 OBJECT 字元，算 id 時和其他符號一樣會被拿掉
                let id = self.slugs.heading_id(&content.text);
                self.push_block(Block::Heading { level, id, content });
            }
            InlineKind::Cell | InlineKind::DefTitle => unreachable!(),
        }
    }

    /// 收掉目前的行內內容。
    fn take_inline(&mut self) -> Option<Inline> {
        self.flush_pending();
        self.finish_image();
        self.inline.take().map(|inline| inline.current)
    }

    fn finish(mut self, front_matter: Option<FrontMatter>) -> Document {
        self.close_inline();
        while self.stack.len() > 1 {
            // 事件流一定成對；這裡只是保險，把沒關的容器收掉
            match self.stack.pop() {
                Some(Container::Quote(blocks)) => self.push_block(Block::Quote(blocks)),
                Some(Container::List { start, items }) => {
                    self.push_block(Block::List { start, items })
                }
                _ => {}
            }
        }
        let Some(Container::Root(mut blocks)) = self.stack.pop() else {
            unreachable!("最底層一定是 Root")
        };
        let mut notes = Vec::new();
        for (index, label) in std::mem::take(&mut self.footnote_order)
            .into_iter()
            .enumerate()
        {
            let Some(mut note_blocks) = self.footnotes.remove(&label) else {
                continue;
            };
            // 每次引用一個返回連結；沒被引用的也有一個（指向不存在的錨點，原版如此）
            let refs = self.footnote_refs.get(&label).copied().unwrap_or(0).max(1);
            let backs: Vec<u32> = (1..=refs)
                .map(|n| self.add_link(&format!("#{}", backref_anchor(&label, n))))
                .collect();
            append_backlinks(&mut note_blocks, &backs);
            notes.push(Footnote {
                label,
                number: index + 1,
                blocks: note_blocks,
            });
        }
        if !notes.is_empty() {
            blocks.push(Block::Footnotes(notes));
        }
        if let Some(fm) = front_matter {
            blocks.insert(0, Block::FrontMatter(fm.rows));
        }
        Document {
            blocks,
            links: self.links,
            has_code: self.has_code,
        }
    }
}

fn step(count: u32, closing: bool) -> u32 {
    if closing {
        count.saturating_sub(1)
    } else {
        count + 1
    }
}

fn heading_level(level: HeadingLevel) -> u8 {
    match level {
        HeadingLevel::H1 => 1,
        HeadingLevel::H2 => 2,
        HeadingLevel::H3 => 3,
        HeadingLevel::H4 => 4,
        HeadingLevel::H5 => 5,
        HeadingLevel::H6 => 6,
    }
}

fn convert_align(align: Alignment) -> Align {
    match align {
        Alignment::None => Align::None,
        Alignment::Left => Align::Left,
        Alignment::Center => Align::Center,
        Alignment::Right => Align::Right,
    }
}

/// 註腳最後一段後面接「↩」回到引用處。
/// 第 n 次引用的錨點：第一次 `fnref:標籤`，之後 `fnref2:標籤`、`fnref3:標籤`……
fn backref_anchor(label: &str, n: usize) -> String {
    if n <= 1 {
        format!("fnref:{label}")
    } else {
        format!("fnref{n}:{label}")
    }
}

/// 註腳最後一段後面接不換行空白與返回連結（每次引用一個 ↩）。
fn append_backlinks(blocks: &mut Vec<Block>, links: &[u32]) {
    let push_all = |inline: &mut Inline| {
        for link in links {
            inline.push(
                "↩",
                Style {
                    link: Some(*link),
                    ..Style::default()
                },
            );
        }
    };
    if let Some(Block::Paragraph { content, .. }) = blocks.last_mut() {
        content.push("\u{a0}", Style::default());
        push_all(content);
        return;
    }
    let mut inline = Inline::default();
    push_all(&mut inline);
    blocks.push(Block::Paragraph {
        content: inline,
        tight: true,
    });
}

struct HtmlTag {
    name: String,
    closing: bool,
    href: Option<String>,
}

/// 解析一個行內 HTML 標籤（註解、宣告回傳 `None`）。
fn parse_tag(html: &str) -> Option<HtmlTag> {
    let inner = html.trim().strip_prefix('<')?.strip_suffix('>')?;
    if inner.starts_with('!') || inner.starts_with('?') {
        return None;
    }
    let (closing, inner) = match inner.strip_prefix('/') {
        Some(rest) => (true, rest),
        None => (false, inner),
    };
    let name: String = inner
        .chars()
        .take_while(|c| c.is_ascii_alphanumeric())
        .collect::<String>()
        .to_ascii_lowercase();
    if name.is_empty() {
        return None;
    }
    let href = attribute(inner, "href");
    Some(HtmlTag {
        name,
        closing,
        href,
    })
}

fn attribute(tag: &str, name: &str) -> Option<String> {
    let lower = tag.to_ascii_lowercase();
    let mut from = 0;
    while let Some(found) = lower[from..].find(name) {
        let at = from + found;
        from = at + name.len();
        let before_ok = at > 0 && lower.as_bytes()[at - 1].is_ascii_whitespace();
        let rest = tag[from..].trim_start();
        if !before_ok || !rest.starts_with('=') {
            continue;
        }
        let value = rest[1..].trim_start();
        return Some(match value.chars().next() {
            Some(q @ ('"' | '\'')) => value[1..].split(q).next().unwrap_or("").to_owned(),
            _ => value
                .split(|c: char| c.is_whitespace() || c == '>')
                .next()
                .unwrap_or("")
                .to_owned(),
        });
    }
    None
}

/// HTML 區塊：拿掉標籤與註解、保留文字；`<br>` 換行，區塊標籤分段。
fn html_block_text(html: &str) -> Vec<String> {
    const BLOCK_TAGS: &[&str] = &[
        "p",
        "div",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "ul",
        "ol",
        "tr",
        "table",
        "blockquote",
        "pre",
        "section",
        "details",
        "summary",
        "hr",
        "dl",
        "dt",
        "dd",
        "figure",
        "figcaption",
    ];
    let mut paragraphs = vec![String::new()];
    let mut rest = html;
    let mut skip_until: Option<&str> = None;
    // 找不到 `>` 一次之後，剩下的部分也不會有：不再每個 `<` 都掃到底（否則是平方時間）
    let mut no_more_close = false;
    while !rest.is_empty() {
        if let Some(end_tag) = skip_until {
            match rest.to_ascii_lowercase().find(end_tag) {
                Some(at) => rest = &rest[at..],
                None => break,
            }
            skip_until = None;
        }
        if let Some(after) = rest.strip_prefix("<!--") {
            rest = after.find("-->").map_or("", |at| &after[at + 3..]);
            continue;
        }
        if rest.starts_with('<')
            && !no_more_close
            && let Some(close) = rest.find('>').or_else(|| {
                no_more_close = true;
                None
            })
        {
            let raw = &rest[..=close];
            rest = &rest[close + 1..];
            if let Some(tag) = parse_tag(raw) {
                if tag.name == "br" {
                    paragraphs.last_mut().expect("至少一段").push('\n');
                } else if BLOCK_TAGS.contains(&tag.name.as_str()) {
                    paragraphs.push(String::new());
                } else if !tag.closing && (tag.name == "script" || tag.name == "style") {
                    skip_until = Some(if tag.name == "script" {
                        "</script"
                    } else {
                        "</style"
                    });
                }
            }
            continue;
        }
        let first_len = rest.chars().next().map_or(1, char::len_utf8);
        let next = rest[first_len..]
            .find('<')
            .map_or(rest.len(), |at| at + first_len);
        let current = paragraphs.last_mut().expect("至少一段");
        for c in decode_entities(&rest[..next]).chars() {
            if collapses(c) {
                if !current.is_empty() && !current.ends_with([' ', '\n']) {
                    current.push(' ');
                }
            } else {
                current.push(c);
            }
        }
        rest = &rest[next..];
    }
    paragraphs
        .into_iter()
        .map(|p| {
            p.split('\n')
                .map(|line| line.trim_matches(collapses))
                .collect::<Vec<_>>()
                .join("\n")
                .trim_matches('\n')
                .to_owned()
        })
        .filter(|p| !p.is_empty())
        .collect()
}

fn decode_entities(text: &str) -> String {
    if !text.contains('&') {
        return text.to_owned();
    }
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(at) = rest.find('&') {
        out.push_str(&rest[..at]);
        rest = &rest[at..];
        // 最長的名稱是 `thetasym`：只在開頭幾個位元組找 `;`（整段找的話很多 `&` 時是平方時間）
        let entity_end = rest.as_bytes().iter().take(11).position(|&b| b == b';');
        let decoded = entity_end.and_then(|end| {
            let name = &rest[1..end];
            let c = match name.strip_prefix('#') {
                Some(num) => {
                    let value = match num.strip_prefix(['x', 'X']) {
                        Some(hex) => u32::from_str_radix(hex, 16).ok(),
                        None => num.parse().ok(),
                    };
                    value.and_then(char::from_u32)
                }
                // 具名的照原版 Qt 認得的那一份（含它自己的怪值），見 tools/gen_entities.py
                None => crate::html_entities::ENTITIES
                    .binary_search_by(|(known, _)| (*known).cmp(name))
                    .ok()
                    .map(|i| crate::html_entities::ENTITIES[i].1),
            };
            c.map(|c| (c, end))
        });
        match decoded {
            Some((c, end)) => {
                out.push(c);
                rest = &rest[end + 1..];
            }
            None => {
                out.push('&');
                rest = &rest[1..];
            }
        }
    }
    out.push_str(rest);
    out
}

// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fullwidth_spaces_are_kept() {
        let text = |source: &str| first_inline(&parse(source)).text.replace('\u{3000}', "□");
        for (source, expected) in [
            ("　　春天", "□□春天"),
            ("# 　　標題", "□□標題"),
            ("王　小明　　先生", "王□小明□□先生"),
            ("甲  \n　　乙", "甲\n□□乙"),
            ("甲<br>　　乙", "甲\n□□乙"),
            ("甲\n　　乙", "甲 □□乙"),
            ("a　 b 　c", "a□ b □c"),
            ("用 `　` 縮排", "用 □ 縮排"),
            ("&#12288;&#x3000;甲", "□□甲"),
            ("　**甲**　\n乙", "□甲□ 乙"),
            ("<p>　　甲　乙</p>", "□□甲□乙"),
            ("<p>甲<br> 　乙</p>", "甲\n□乙"),
        ] {
            assert_eq!(text(source), expected, "{source:?}");
        }
        // 別種固定寬度的空白，直接打的和寫成實體的都一樣
        for (spelling, c) in [
            ("\u{2003}", '\u{2003}'),
            ("\u{2009}", '\u{2009}'),
            ("&emsp;", '\u{2003}'),
            ("&ensp;", '\u{2002}'),
            ("&thinsp;", '\u{2009}'),
            ("&#8192;", '\u{2000}'),
            ("&#x200A;", '\u{200a}'),
        ] {
            for (source, expected) in [
                ("□□春天", "□□春天"),
                ("# □標題", "□標題"),
                ("甲□乙  \n□丙\n□丁", "甲□乙\n□丙 □丁"),
                ("<p>□□甲□乙<br>□丙</p>", "□□甲□乙\n□丙"),
            ] {
                assert_eq!(
                    first_inline(&parse(&source.replace('□', spelling))).text,
                    expected.replace('□', &c.to_string()),
                    "{spelling} {source:?}"
                );
            }
        }
        let doc = parse("- 　項目\n\n> 　引文\n\n| 　甲 |\n|---|\n| 　乙 |");
        let [
            Block::List { items, .. },
            Block::Quote(quote),
            Block::Table { header, rows, .. },
        ] = &doc.blocks[..]
        else {
            panic!("{:?}", doc.blocks)
        };
        let first = |blocks: &[Block]| match &blocks[0] {
            Block::Paragraph { content, .. } => content.text.clone(),
            other => panic!("{other:?}"),
        };
        assert_eq!(first(&items[0].blocks), "　項目");
        assert_eq!(first(quote), "　引文");
        assert_eq!([&*header[0].text, &*rows[0][0].text], ["　甲", "　乙"]);
    }

    #[test]
    fn lines_with_only_fullwidth_spaces_add_nothing() {
        for (source, expected) in [
            ("甲\n\n　\n\n乙", vec!["甲", "乙"]),
            ("甲\n　　\n乙", vec!["甲 乙"]),
            ("　\n甲\n　", vec!["甲"]),
            ("甲\n\n\u{2003}\n\n乙\n\u{2003}\n丙", vec!["甲", "乙 丙"]),
            ("<p>甲</p><p> \n </p>", vec!["甲"]),
            // 特地寫出來的是一個空行，和 `&nbsp;` 一樣
            ("甲\n\n&emsp;\n\n&nbsp;", vec!["甲", "\u{2003}", "\u{a0}"]),
            (
                "<p>甲</p><p>　</p><p>&nbsp;</p>",
                vec!["甲", "　", "\u{a0}"],
            ),
        ] {
            let doc = parse(source);
            let texts: Vec<&str> = doc
                .blocks
                .iter()
                .map(|block| match block {
                    Block::Paragraph { content, .. } => content.text.trim_end_matches(' '),
                    other => panic!("{other:?}"),
                })
                .collect();
            assert_eq!(texts, expected, "{source:?}");
        }
    }

    #[test]
    fn whitespace_runs_collapse_like_qt() {
        // 期望值是原版（Qt）實際排出來的文字
        let doc = parse("para a  b \u{3000}\u{3000}c\u{a0}\u{a0}d `x    y` end");
        assert_eq!(
            first_inline(&doc).text,
            "para a b \u{3000}\u{3000}c\u{a0}\u{a0}d x y end"
        );
        assert_eq!(
            first_inline(&parse("# head  two  spaces")).text,
            "head two spaces"
        );
        assert_eq!(
            first_inline(&parse("a  **b**  c  \nd")).text,
            "a b c\nd",
            "跨樣式也縮；硬換行照留"
        );
        let table = parse("| h1 | h2 |\n|---|---|\n| c  d | e |");
        let Block::Table { rows, .. } = &table.blocks[0] else {
            panic!("表格")
        };
        assert_eq!(rows[0][0].text, "c d");
        let code = parse("```\na  b\n```");
        assert!(
            matches!(&code.blocks[0], Block::Code { code, .. } if code == "a  b"),
            "程式碼區塊不縮"
        );
    }

    #[test]
    fn blank_lines_around_fenced_code_are_dropped() {
        for (code, expected) in [
            ("x = 1\n", "x = 1"),
            ("\n\nx = 1\n\n\n", "x = 1"),
            ("   \nx = 1\n    ", "x = 1"),
            ("\t\nx = 1", "x = 1"),
            ("\n    x = 1  \n", "    x = 1  "),
            ("x\n\n\ny", "x\n\n\ny"),
            ("x\n\u{3000}", "x\n\u{3000}"),
            ("\n\n", ""),
        ] {
            let doc = parse(&format!("```\n{code}\n```\n"));
            assert!(
                matches!(&doc.blocks[0], Block::Code { code, .. } if code == expected),
                "{code:?}：{:?}",
                doc.blocks[0]
            );
        }
    }

    #[test]
    fn html_block_entities_decode_like_qt() {
        // 期望值是原版 Qt 實際解出來的：HTML 4 的名稱都認得，`&and;` 是 U+22A5（Qt 的值）、
        // 不認得的原樣留著
        assert_eq!(
            decode_entities(
                "&copy; &mdash;&hellip;&eacute;&frac12;&trade; &bogus; &and; a&emsp;b &#x41;&#66; &AMP;&percnt;"
            ),
            "© —…é½™ &bogus; \u{22a5} a\u{2003}b AB &%"
        );
        assert_eq!(
            decode_entities("a &amp b &thetasym; c"),
            "a &amp b \u{3d1} c",
            "沒有分號不算"
        );
        let table = &crate::html_entities::ENTITIES;
        assert_eq!(table.len(), 258);
        assert!(
            table.windows(2).all(|w| w[0].0 < w[1].0),
            "要排序過才能二分搜尋"
        );
        let doc = parse("<p align=\"center\">Copyright &copy; 2025 &mdash; a&nbsp;&nbsp;b  c</p>");
        assert_eq!(
            first_inline(&doc).text,
            "Copyright © 2025 — a\u{a0}\u{a0}b c"
        );
    }

    #[test]
    fn long_html_blocks_without_closers_stay_linear() {
        // 很多 `<` 卻沒有 `>`、很多 `&` 卻沒有 `;`：每個都往後掃到底的話是平方時間
        let start = std::time::Instant::now();
        let text = html_block_text(&format!("<div>{}", "<".repeat(400_000)));
        assert_eq!(text, ["<".repeat(400_000)]);
        assert!(
            start.elapsed() < std::time::Duration::from_secs(1),
            "`<`：{:?}",
            start.elapsed()
        );
        let start = std::time::Instant::now();
        assert_eq!(decode_entities(&"&".repeat(100_000)).len(), 100_000);
        assert!(
            start.elapsed() < std::time::Duration::from_secs(1),
            "`&`：{:?}",
            start.elapsed()
        );
    }

    #[test]
    fn heading_ids_skip_image_alt_text() {
        // 期望值是原版產生的 id
        let doc = parse("# Logo ![badge](b.png) Title\n\n## ![x](a.png)\n\n# a ![b](c.png)\n\n# a");
        let ids: Vec<&str> = doc
            .blocks
            .iter()
            .filter_map(|b| match b {
                Block::Heading { id, .. } => Some(id.as_str()),
                _ => None,
            })
            .collect();
        assert_eq!(ids, ["logo-title", "_1", "a", "a_1"]);
        assert_eq!(
            first_inline(&doc).text,
            "Logo \u{fffc} Title",
            "圖片留在文字裡"
        );
    }

    #[test]
    fn tabs_expand_to_four_column_stops() {
        // 原版 Python-Markdown 先對整份原始碼 expandtabs(4)
        assert_eq!(expand_tabs("ab\tcd\n\tx\n中\ty"), "ab  cd\n    x\n中   y");
        let fenced = parse("```\nab\tcd\n\tx\n```");
        assert!(
            matches!(&fenced.blocks[0], Block::Code { code, .. } if code == "ab  cd\n    x"),
            "{:?}",
            fenced.blocks[0]
        );
        let indented = parse("    ind\tcode");
        assert!(
            matches!(&indented.blocks[0], Block::Code { code, .. } if code == "ind code"),
            "{:?}",
            indented.blocks[0]
        );
        assert_eq!(first_inline(&parse("tab\tin\ttext")).text, "tab in text");
    }

    fn first_inline(doc: &Document) -> &Inline {
        fn find(blocks: &[Block]) -> Option<&Inline> {
            blocks.iter().find_map(|b| match b {
                Block::Paragraph { content, .. } | Block::Heading { content, .. } => Some(content),
                Block::List { items, .. } => items.iter().find_map(|i| find(&i.blocks)),
                Block::Quote(inner) => find(inner),
                _ => None,
            })
        }
        find(&doc.blocks).expect("文件裡有文字")
    }

    /// 文件裡所有 (連結文字, href)。
    fn links(doc: &Document) -> Vec<(String, String)> {
        doc.inlines()
            .into_iter()
            .flat_map(|inline| {
                inline
                    .spans()
                    .map(move |(range, style)| (&inline.text[range], style))
            })
            .filter_map(|(text, style)| {
                Some((text.to_owned(), doc.links[style.link? as usize].clone()))
            })
            .collect()
    }

    fn pair(a: &str, b: &str) -> (String, String) {
        (a.to_owned(), b.to_owned())
    }

    fn images(doc: &Document) -> Vec<&Image> {
        doc.inlines()
            .into_iter()
            .flat_map(|inline| &inline.images)
            .map(|(_, image)| image)
            .collect()
    }

    #[test]
    fn strikethrough_only_double_tilde() {
        // 原標籤：刪除線擴充有生效
        let doc = parse("~~刪~~ alpha");
        let inline = first_inline(&doc);
        assert_eq!(inline.text, "刪 alpha");
        assert!(inline.spans().next().unwrap().1.strike);
        // 單一波浪線原樣顯示（原版只認 ~~）
        assert_eq!(first_inline(&parse("~x~ y")).text, "~x~ y");
    }

    #[test]
    fn heading_ids_follow_toc_rules() {
        // 原標籤：中文標題的 id 保留中文，重複標題加 _1
        let text = "# 目錄\n\n[跳到表格](#表格)\n\n## 表格\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n## 表格\n\n第二個同名標題。\n";
        let doc = parse(text);
        let ids: Vec<&str> = doc
            .blocks
            .iter()
            .filter_map(|b| match b {
                Block::Heading { id, .. } => Some(id.as_str()),
                _ => None,
            })
            .collect();
        assert_eq!(ids, ["目錄", "表格", "表格_1"]);
        assert_eq!(links(&doc), vec![pair("跳到表格", "#表格")]);
    }

    #[test]
    fn heading_id_uses_plain_text() {
        let doc = parse("# **粗** `code` 標題");
        assert!(matches!(&doc.blocks[0], Block::Heading { id, .. } if id == "粗-code-標題"));
    }

    #[test]
    fn image_alts_are_collected_even_when_empty() {
        // 原標籤：alt 文字有從 HTML 抽出來／沒有 alt 的圖也會被收進對照表
        let doc = parse(
            "# 破圖\n\n![系統架構資料流圖](docs/nope.png)\n\n![](assets/no-alt.png)\n\n結尾。",
        );
        let images: Vec<(&str, &str)> = images(&doc)
            .iter()
            .map(|i| (i.src.as_str(), i.alt.as_str()))
            .collect();
        assert_eq!(
            images,
            [
                ("docs/nope.png", "系統架構資料流圖"),
                ("assets/no-alt.png", "")
            ]
        );
    }

    #[test]
    fn image_only_paragraph_drops_whitespace() {
        assert_eq!(
            first_inline(&parse("  ![a](x.png)\n![b](y.png)  ")).text,
            "\u{fffc} \u{fffc}"
        );
    }

    #[test]
    fn images_sit_inside_the_text() {
        // 段落、標題、表格裡的圖片都占一個字元，位置記在 images
        let doc = parse("前 ![a](x.png)後\n\n## 標 ![b](y.png)\n\n| ![c](z.png) |\n|---|\n| 1 |\n");
        let found: Vec<(&str, usize, &str)> = doc
            .inlines()
            .into_iter()
            .flat_map(|inline| {
                inline
                    .images
                    .iter()
                    .map(|(at, image)| (inline.text.as_str(), *at, image.src.as_str()))
            })
            .collect();
        assert_eq!(
            found,
            [
                ("前 \u{fffc}後", 4, "x.png"),
                ("標 \u{fffc}", 4, "y.png"),
                ("\u{fffc}", 0, "z.png")
            ]
        );
    }

    #[test]
    fn a_lone_image_has_nothing_around_it() {
        // 原版只替「段落裡只有一張圖」的段落調行高與邊距；外面包了連結的不算
        let lone = |text: &str| first_inline(&parse(text)).is_lone_image();
        assert!(lone("![a](x.png)"));
        assert!(!lone("![a](x.png) ![b](y.png)"));
        assert!(!lone("[![a](x.png)](https://x.io)"));
        assert!(!lone("字 ![a](x.png)"));
        assert!(!lone("\u{fffc}"));
    }

    #[test]
    fn paths_with_spaces_work_without_angle_brackets() {
        let doc = parse("![圖](my pic.png) 和 [檔](my file.md \"標題\")\n\n`[碼](a b)`\n");
        assert_eq!(images(&doc)[0].src, "my pic.png");
        assert_eq!(links(&doc), [pair("檔", "my file.md")]);
    }

    #[test]
    fn linked_image_keeps_link() {
        let doc = parse("[![logo](a.png)](https://x.io)");
        let img = images(&doc)[0];
        assert_eq!(doc.links[img.link.unwrap() as usize], "https://x.io");
    }

    #[test]
    fn task_items_in_tight_and_loose_lists() {
        let doc = parse("- [x] 完成\n- [ ] 未完\n- 普通\n");
        let Block::List { items, .. } = &doc.blocks[0] else {
            panic!()
        };
        let tasks: Vec<Option<bool>> = items.iter().map(|i| i.task).collect();
        assert_eq!(tasks, [Some(true), Some(false), None]);
        // 照 GFM：鬆散清單也轉（原版不轉，已記錄差異）
        let loose = parse("- [x] a\n\n- [ ] b\n");
        let Block::List { items, .. } = &loose.blocks[0] else {
            panic!()
        };
        assert_eq!(items[0].task, Some(true));
    }

    #[test]
    fn ordered_list_start_number() {
        let doc = parse("3. c\n4. d\n");
        assert!(matches!(&doc.blocks[0], Block::List { start: Some(3), .. }));
    }

    #[test]
    fn bare_urls_link_but_code_and_links_do_not() {
        // 原標籤：行內碼裡的網址不變連結／程式碼圍欄裡的網址不變／既有 Markdown 連結不被二次包
        assert_eq!(
            links(&parse("看 https://example.com/a 這裡")),
            vec![pair("https://example.com/a", "https://example.com/a")]
        );
        assert!(links(&parse("碼 `http://x.com` 尾")).is_empty());
        let fenced = parse("```python\nhttp://in-code.com\n```\n");
        assert!(links(&fenced).is_empty());
        assert!(
            matches!(&fenced.blocks[0], Block::Code { lang, code } if lang == "python" && code == "http://in-code.com")
        );
        assert_eq!(
            links(&parse("[見 http://x.com](http://y.com)")),
            vec![pair("見 http://x.com", "http://y.com")]
        );
    }

    #[test]
    fn angle_autolink_is_not_wrapped_twice() {
        // 原標籤：<https://..> 角括號連結不變（不再包一層）
        assert_eq!(
            links(&parse("<https://example.com>")),
            vec![pair("https://example.com", "https://example.com")]
        );
    }

    #[test]
    fn inline_html_attributes_and_anchor_text() {
        // 原標籤：HTML 屬性裡的網址不變／原始 HTML <a> 內的網址不被二次包
        assert!(links(&parse("raw <span data-url=\"http://x.com\">t</span> 後")).is_empty());
        assert_eq!(
            links(&parse(
                "raw <a href=\"http://short\">https://long.example/x</a> end"
            )),
            vec![pair("https://long.example/x", "http://short")]
        );
        // <br> 在連結外
        let doc = parse("見 http://x.com<br> 後");
        assert_eq!(links(&doc), vec![pair("http://x.com", "http://x.com")]);
        assert_eq!(
            first_inline(&doc).text,
            "見 http://x.com\n後",
            "換行後的空白丟掉（原版 Qt 實測）"
        );
    }

    #[test]
    fn urls_with_underscores_split_by_parser_are_rejoined() {
        // 原標籤：URL 路徑內的底線不被當強調（整段網址進同一個 <a>）
        let doc = parse("見 https://x/a_b_c/d_e 完");
        assert_eq!(
            links(&doc),
            vec![pair("https://x/a_b_c/d_e", "https://x/a_b_c/d_e")]
        );
        assert!(first_inline(&doc).spans().all(|(_, s)| !s.italic));
    }

    #[test]
    fn autolinks_inside_headings_and_tables() {
        let doc = parse("# 看 www.a.com\n\n| h |\n|---|\n| x@y.io |\n");
        assert_eq!(
            links(&doc),
            vec![
                pair("www.a.com", "http://www.a.com"),
                pair("x@y.io", "mailto:x@y.io")
            ]
        );
    }

    #[test]
    fn footnotes_are_isolated_per_document() {
        // 原標籤：第二份文件沒沾到前一份的註腳／參考連結
        let doc_a = "# 文件 A\n\n有註腳[^a1] 與另一個[^a2]。\n\n參考 [x][r1]。\n\n[r1]: https://example.com/one\n\n```python\ndef alpha():\n    return 1\n```\n\n[^a1]: 註腳 A1\n[^a2]: 註腳 A2\n";
        let doc_b = "# 文件 B\n\n不同註腳[^b1]。\n\n[y][rb]\n\n[rb]: https://example.org/b\n\n```javascript\nconst beta = () => 2;\n```\n\n[^b1]: 註腳 B1\n";
        let a = parse(doc_a);
        let b = parse(doc_b);
        let Some(Block::Footnotes(notes)) = a.blocks.last() else {
            panic!("{:?}", a.blocks.last())
        };
        assert_eq!(
            notes
                .iter()
                .map(|n| (n.label.as_str(), n.number))
                .collect::<Vec<_>>(),
            [("a1", 1), ("a2", 2)]
        );
        assert!(!format!("{b:?}").contains("註腳 A1"));
        assert!(!b.links.iter().any(|l| l.contains("example.com/one")));
        assert!(links(&a).contains(&pair("x", "https://example.com/one")));
        // 同一輸入重複解析結果相同（原版測的是轉換器重用後與全新一致）
        assert_eq!(parse(doc_a), a);
    }

    #[test]
    fn footnotes_follow_definition_order_and_keep_unreferenced_ones() {
        // 原版實測（Python-Markdown 3.10.3）：依定義順序編號、沒被引用的也列出、引用幾次就有幾個返回連結
        let doc = parse("a[^a] b[^b] a[^a]\n\n[^b]: B\n[^c]: C\n[^a]: A\n");
        let Some(Block::Footnotes(notes)) = doc.blocks.last() else {
            panic!("{:?}", doc.blocks.last())
        };
        assert_eq!(
            notes
                .iter()
                .map(|n| (n.label.as_str(), n.number))
                .collect::<Vec<_>>(),
            [("b", 1), ("c", 2), ("a", 3)]
        );
        assert_eq!(first_inline(&doc).text, "a3 b1 a3");
        let anchors: Vec<&str> = first_inline(&doc)
            .anchors
            .iter()
            .map(|(_, a)| a.as_str())
            .collect();
        assert_eq!(anchors, ["fnref:a", "fnref:b", "fnref2:a"]);
        let Block::Paragraph { content: last, .. } = &notes[2].blocks[0] else {
            panic!()
        };
        assert_eq!(last.text, "A\u{a0}↩↩");
        // 引用了未定義的註腳保持原字面
        assert_eq!(
            first_inline(&parse("文[^x]\n\n[^y]: 沒人引用\n")).text,
            "文[^x]"
        );
    }

    #[test]
    fn front_matter_becomes_first_block() {
        let doc = parse("---\ntitle: 首屏\n---\n\n## 段\n");
        assert_eq!(
            doc.blocks[0],
            Block::FrontMatter(vec![pair("title", "首屏")])
        );
        assert!(matches!(&doc.blocks[1], Block::Heading { id, .. } if id == "段"));
        // 沒剝的時候當成水平線 + setext 標題
        let unclosed = parse("---\ntitle: 未關閉\nauthor: 保留\n");
        assert_eq!(unclosed.blocks[0], Block::Rule);
    }

    #[test]
    fn mermaid_is_a_plain_code_block() {
        let doc = parse("```mermaid\ngantt\ntitle https://mermaid.example\n```");
        assert!(links(&doc).is_empty());
        assert!(matches!(&doc.blocks[0], Block::Code { lang, .. } if lang == "mermaid"));
    }

    #[test]
    fn tables_with_alignment() {
        let doc = parse("| a | b | c |\n|:--|:-:|--:|\n| 1 | 2 | 3 |\n");
        let Block::Table {
            aligns,
            header,
            rows,
        } = &doc.blocks[0]
        else {
            panic!()
        };
        assert_eq!(aligns, &[Align::Left, Align::Center, Align::Right]);
        assert_eq!(
            header.iter().map(|c| c.text.as_str()).collect::<Vec<_>>(),
            ["a", "b", "c"]
        );
        assert_eq!(rows[0][2].text, "3");
    }

    #[test]
    fn definition_lists() {
        let doc = parse("術語\n: 解釋一\n: 解釋二\n");
        let Block::DefList(items) = &doc.blocks[0] else {
            panic!("{:?}", doc.blocks)
        };
        assert!(matches!(&items[0], DefItem::Title(t) if t.text == "術語"));
        assert_eq!(items.len(), 3);
    }

    #[test]
    fn html_blocks_keep_text_only() {
        let doc = parse(
            "<div align=\"center\">\n  <b>粗</b> &amp; 字<br>下一行\n  <!-- 註解 -->\n</div>\n",
        );
        let texts: Vec<&str> = doc
            .blocks
            .iter()
            .filter_map(|b| match b {
                Block::Paragraph { content, .. } => Some(content.text.as_str()),
                _ => None,
            })
            .collect();
        assert_eq!(texts, ["粗 & 字\n下一行"]);
    }

    #[test]
    fn soft_breaks_render_as_spaces() {
        assert_eq!(first_inline(&parse("一\n二")).text, "一 二");
    }

    #[test]
    fn code_spans_are_marked() {
        let doc = parse("a `b` c");
        let styles: Vec<bool> = first_inline(&doc).spans().map(|(_, s)| s.code).collect();
        assert_eq!(styles, [false, true, false]);
    }

    #[test]
    fn large_documents_parse_quickly() {
        // 原標籤：大檔轉換多出的成本／病態長字元塊不退化（Rust 版只測整體不退化）
        let started = std::time::Instant::now();
        let _ = parse(&"a".repeat(200_000));
        assert!(started.elapsed().as_secs_f64() < 1.0);
    }
}
