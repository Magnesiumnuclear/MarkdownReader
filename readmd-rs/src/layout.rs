//! 文件排版：區塊模型 → egui 的 Galley 與矩形。
//!
//! 1. `Flat::new` 把巢狀的區塊攤平成一串節點（容器開、容器關、文字、程式碼、表格……），
//!    同時依文件順序替每一段文字編號（搜尋的「文字單位」就是這些）。
//! 2. `Layout::advance` 從上一次停下的節點接著排，排到時間用完為止；大文件第一幀只排首屏附近，
//!    其餘逐幀補上（原版的「分段渲染」也是這個用意）。
//! 3. 畫的時候用 `visible` 找出和可視範圍相交的項目，只畫那些。
//!
//! 尺寸照原版的樣式表（`styles.py`）：字級 pt × 4/3 = px，邊距用 em。

use std::collections::{BTreeMap, HashMap};
use std::ops::Range;
use std::path::{Component, Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use eframe::egui::text::{CharIndex, LayoutJob, TextFormat};
use eframe::egui::{
    Align as HAlign, Color32, FontFamily, FontId, Galley, Pos2, Rect, Stroke, Vec2, pos2, vec2,
};
use eframe::epaint::text::{FontsView, PlacedRow};

use crate::config;
use crate::highlight;
use crate::markdown::{Align, Block, DefItem, Document, Image, Inline, NoticeKind, OBJECT};
use crate::theme::{Palette, Theme};

/// 粗體字型家族的名稱（`fonts.rs` 註冊）。
pub const BOLD: &str = "bold";

// ---------------------------------------------------------------- 攤平

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Role {
    /// 一般段落（`<p>`）。
    Body,
    /// 緊湊清單裡沒有 `<p>` 的文字：上下不留段落間距。
    Tight,
    /// 只有一張圖片的段落（`<p class="imgblock">`）：有自己的上下邊距，行高不加倍。
    Figure,
    Heading(u8),
    /// 程式產生的頁面的標題（`Block::PageTitle`）。
    PageTitle(u8),
    DefTitle,
}

#[derive(Debug, Clone, PartialEq)]
enum Marker {
    Bullet(usize),
    Number(u64),
}

#[derive(Debug, Clone, PartialEq)]
enum Frame {
    Quote,
    Notice(NoticeKind),
    List,
    /// `last`：是清單的最後一項（原版會把清單的下邊距掛在這一項自己的文字上）。
    Item {
        marker: Marker,
        task: Option<bool>,
        anchor: Option<String>,
        last: bool,
    },
    DefList,
    Definition,
    Footnotes,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum TableKind {
    Data,
    FrontMatter,
}

#[derive(Debug, Clone)]
enum Node {
    Open(Frame),
    Close,
    Text {
        role: Role,
        inline: Inline,
        unit: usize,
        id: Option<String>,
    },
    Code {
        lang: String,
        lines: Vec<String>,
        first_unit: usize,
    },
    Table {
        kind: TableKind,
        aligns: Vec<Align>,
        cells: Vec<Vec<Inline>>,
        header: bool,
        first_unit: usize,
    },
    Rule {
        footnote: bool,
    },
}

/// 攤平後的文件：排版的輸入，也是搜尋的資料來源。
#[derive(Debug, Default)]
pub struct Flat {
    nodes: Vec<Node>,
    /// 每個文字單位的內容（搜尋比對的對象，與畫面上的文字一字不差）。
    pub units: Vec<String>,
    pub links: Vec<String>,
    pub has_code: bool,
    highlights: HighlightCache,
}

type Spans = Vec<(Range<usize>, highlight::Token)>;
type HighlightKey = (usize, bool);

/// 程式碼區塊的高亮結果，跨執行緒共用。鍵是 (區塊的第一個文字單位, 是否深色) → 每一段的範圍與顏色
/// （沒標語言、不認得的語言是 `None`，維持純文字）。
/// syntect 很慢（一份 40 KB 的程式碼要兩百多毫秒），改寬度、字級時重排不必重跑；
/// 換主題第一次要算，之後兩種主題都有了。原版也是每個主題的 HTML 各快取一份。
#[derive(Default)]
struct HighlightCache(Mutex<HashMap<HighlightKey, Option<Arc<Spans>>>>);

impl std::fmt::Debug for HighlightCache {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let len = self.0.lock().map_or(0, |cache| cache.len());
        write!(f, "HighlightCache({len})")
    }
}

impl Flat {
    pub fn new(doc: Document) -> Self {
        let mut flat = Self {
            links: doc.links,
            has_code: doc.has_code,
            ..Self::default()
        };
        flat.blocks(doc.blocks, 0);
        flat
    }

    fn unit(&mut self, text: &str) -> usize {
        self.units.push(text.to_owned());
        self.units.len() - 1
    }

    /// 已經算好的高亮；還沒算是 `None`。
    fn colors_ready(&self, first_unit: usize, dark: bool) -> Option<Option<Arc<Spans>>> {
        self.highlights
            .0
            .lock()
            .ok()?
            .get(&(first_unit, dark))
            .cloned()
    }

    /// 一個程式碼區塊的高亮：算過就用快取，否則現在算。
    fn colors(
        &self,
        first_unit: usize,
        lang: &str,
        lines: &[String],
        dark: bool,
    ) -> Option<Arc<Spans>> {
        if let Some(ready) = self.colors_ready(first_unit, dark) {
            return ready;
        }
        let spans = if lang.is_empty() {
            None
        } else {
            highlight::get().highlight(&lines.join("\n"), lang, dark)
        }
        .map(Arc::new);
        if let Ok(mut cache) = self.highlights.0.lock() {
            cache.insert((first_unit, dark), spans.clone());
        }
        spans
    }

    /// 在背景依文件順序替所有程式碼區塊上色，每算好一塊呼叫一次 `done`（畫面再用 `Layout::apply_colors` 補上）。
    /// 文件換掉、分頁關掉（`Flat` 沒人用了）就停。執行緒開不起來回 `false`。
    pub fn color_in_background(
        self: &Arc<Self>,
        dark: bool,
        done: impl Fn() + Send + 'static,
    ) -> bool {
        let flat = Arc::downgrade(self);
        let work = move || {
            for at in 0.. {
                let Some(flat) = flat.upgrade() else { return };
                match flat.nodes.get(at) {
                    Some(Node::Code {
                        lang,
                        lines,
                        first_unit,
                    }) => {
                        flat.colors(*first_unit, lang, lines, dark);
                        done();
                    }
                    Some(_) => {}
                    None => return,
                }
            }
        };
        std::thread::Builder::new()
            .name("readmd-colors".into())
            .spawn(work)
            .is_ok()
    }

    fn text(&mut self, role: Role, inline: Inline, id: Option<String>) {
        let unit = self.unit(&inline.text);
        self.nodes.push(Node::Text {
            role,
            inline,
            unit,
            id,
        });
    }

    fn blocks(&mut self, blocks: Vec<Block>, list_depth: usize) {
        for block in blocks {
            self.block(block, list_depth);
        }
    }

    fn block(&mut self, block: Block, depth: usize) {
        match block {
            Block::Heading { level, id, content } => {
                self.text(Role::Heading(level), content, Some(id))
            }
            Block::PageTitle { level, content } => self.text(Role::PageTitle(level), content, None),
            Block::Paragraph { content, tight } => {
                let role = match (tight, content.is_lone_image()) {
                    (true, _) => Role::Tight,
                    (false, true) => Role::Figure,
                    (false, false) => Role::Body,
                };
                self.text(role, content, None);
            }
            Block::Code { lang, code } => {
                let lines: Vec<String> = code.split('\n').map(str::to_owned).collect();
                let first_unit = self.units.len();
                self.units.extend(lines.iter().cloned());
                self.nodes.push(Node::Code {
                    lang,
                    lines,
                    first_unit,
                });
            }
            Block::Quote(inner) => self.framed(Frame::Quote, inner, depth),
            Block::Notice { kind, blocks } => self.framed(Frame::Notice(kind), blocks, depth),
            Block::List { start, items } => {
                self.nodes.push(Node::Open(Frame::List));
                let count = items.len();
                for (i, item) in items.into_iter().enumerate() {
                    let marker = match start {
                        Some(first) => Marker::Number(first + i as u64),
                        None => Marker::Bullet(depth),
                    };
                    let frame = Frame::Item {
                        marker,
                        task: item.task,
                        anchor: None,
                        last: i + 1 == count,
                    };
                    self.framed(frame, item.blocks, depth + 1);
                }
                self.nodes.push(Node::Close);
            }
            Block::Table {
                aligns,
                header,
                rows,
            } => {
                let cells: Vec<Vec<Inline>> = std::iter::once(header).chain(rows).collect();
                self.table(TableKind::Data, aligns, cells, true);
            }
            Block::FrontMatter(rows) => {
                let cells = rows
                    .into_iter()
                    .map(|(k, v)| vec![Inline::plain(&k), Inline::plain(&v)])
                    .collect();
                self.table(
                    TableKind::FrontMatter,
                    vec![Align::None, Align::None],
                    cells,
                    false,
                );
            }
            Block::Rule => self.nodes.push(Node::Rule { footnote: false }),
            Block::DefList(items) => {
                self.nodes.push(Node::Open(Frame::DefList));
                for item in items {
                    match item {
                        DefItem::Title(title) => self.text(Role::DefTitle, title, None),
                        DefItem::Definition(inner) => self.framed(Frame::Definition, inner, depth),
                    }
                }
                self.nodes.push(Node::Close);
            }
            Block::Footnotes(notes) => {
                self.nodes.push(Node::Open(Frame::Footnotes));
                self.nodes.push(Node::Rule { footnote: true });
                self.nodes.push(Node::Open(Frame::List));
                let count = notes.len();
                for (i, note) in notes.into_iter().enumerate() {
                    let frame = Frame::Item {
                        marker: Marker::Number(note.number as u64),
                        task: None,
                        anchor: Some(format!("fn:{}", note.label)),
                        last: i + 1 == count,
                    };
                    self.framed(frame, note.blocks, depth + 1);
                }
                self.nodes.push(Node::Close);
                self.nodes.push(Node::Close);
            }
        }
    }

    fn framed(&mut self, frame: Frame, blocks: Vec<Block>, depth: usize) {
        self.nodes.push(Node::Open(frame));
        self.blocks(blocks, depth);
        self.nodes.push(Node::Close);
    }

    fn table(
        &mut self,
        kind: TableKind,
        aligns: Vec<Align>,
        cells: Vec<Vec<Inline>>,
        header: bool,
    ) {
        let first_unit = self.units.len();
        for cell in cells.iter().flatten() {
            self.units.push(cell.text.clone());
        }
        self.nodes.push(Node::Table {
            kind,
            aligns,
            cells,
            header,
            first_unit,
        });
    }
}

// ---------------------------------------------------------------- 排版結果

/// 一段可以選取、搜尋、點連結的文字。
#[derive(Debug, Clone)]
pub struct TextItem {
    pub galley: Arc<Galley>,
    /// 原始排版工作（搜尋高亮時拿它加底色重排）。
    pub job: Arc<LayoutJob>,
    pub unit: Option<usize>,
    /// 連結的字元範圍與連結編號（`Flat::links` 的索引）。
    pub links: Vec<(Range<usize>, u32)>,
}

#[derive(Debug, Clone)]
pub enum Paint {
    Text(TextItem),
    Fill(Color32),
    /// 實線框（表格格線）。
    Frame(Color32),
    Image {
        path: PathBuf,
        link: Option<u32>,
    },
    Broken {
        title: Arc<Galley>,
        path: Arc<Galley>,
        link: Option<u32>,
    },
    Checkbox {
        checked: bool,
    },
    /// 清單的圓點（實心圓，畫滿這個矩形）。
    Bullet(Color32),
}

#[derive(Debug, Clone)]
pub struct Item {
    /// 文件座標（原點是內文欄左上角，不含捲動）。
    pub rect: Rect,
    pub paint: Paint,
}

/// 排版需要的外部資訊。
pub struct Env<'a> {
    pub font_pt: f32,
    pub line_height_percent: u32,
    pub theme: Theme,
    /// 內文欄寬（像素）。
    pub width: f32,
    /// 閱讀區寬度（圖片縮放的上限用「視窗寬 − 68」）。
    pub viewport_width: f32,
    pub base_dir: Option<&'a Path>,
    /// 螢幕的縮放比例（裝置像素／點）。破圖的替代框照原版以裝置像素開圖，尺寸會跟著它進位。
    pub pixels_per_point: f32,
    /// 讀圖片尺寸（只讀檔頭）；讀不到回 `None`。
    pub image_size: &'a mut dyn FnMut(&Path) -> Option<(u32, u32)>,
    /// 程式碼現在就上色；否則還沒算好的先畫成純文字，之後用 `Layout::apply_colors` 補。
    pub color_now: bool,
}

impl Env<'_> {
    /// 內文字級（像素）。
    fn font_px(&self) -> f32 {
        self.px(1.0)
    }

    /// 內文字級乘上 `factor` 換成像素。Qt 畫字前會把像素字級四捨五入成整數（11pt＝14.67px
    /// 照 15px 畫、22pt 照 29px），字寬、換行位置、行高都跟著走，所以這裡也取整數。
    fn px(&self, factor: f32) -> f32 {
        (self.font_pt * factor * 4.0 / 3.0).round()
    }

    /// h6 的像素字級。原版樣式表把 h6 寫成內文字級 × 0.72、取到小數一位的 pt（11pt → 7.9pt），
    /// 不是直接乘（13pt 時 9.36pt 寫成 9.4pt，畫成 13px 而不是 12px）。
    fn h6_px(&self) -> f32 {
        let pt = ((self.font_pt * 0.72 * 10.0).round() / 10.0).max(1.0);
        (pt * 4.0 / 3.0).round()
    }

    fn palette(&self) -> &'static Palette {
        self.theme.palette()
    }
}

/// 一個開著的容器（排到一半時的狀態）。
#[derive(Debug, Clone)]
struct Open {
    frame: Frame,
    /// 子項目的左緣與寬度。
    x: f32,
    width: f32,
    /// 裡面還沒放任何區塊。
    fresh: bool,
    /// 儲存格（引用、提示框）：裡面第一塊的上邊距不算。清單、定義清單這類是透明的，
    /// 它們的邊距和第一塊、最後一塊的邊距合併取大（原版 Qt 的做法）。
    cell: bool,
    /// 等第一個區塊放下時記到它頂端的錨點（註腳項目）。
    anchor: Option<String>,
    /// 要撐到容器底部的背景、色條（項目索引）。
    stretch: Vec<usize>,
    /// 儲存格內容的頂端（引用、提示框；內容高度要取整數）。
    content_top: f32,
    padding_bottom: f32,
    margin_bottom: f32,
    marker_pending: bool,
    color: Option<Color32>,
}

#[derive(Debug, Clone)]
pub struct Layout {
    pub width: f32,
    pub items: Vec<Item>,
    /// 前 i 個項目的最大下緣（找可視範圍用二分搜尋）。
    max_bottom: Vec<f32>,
    pub anchors: HashMap<String, f32>,
    /// 文字單位 → 項目索引。
    pub unit_items: Vec<Option<usize>>,
    next: usize,
    y: f32,
    /// 前一塊留下、會和下一塊上邊距取大的下邊距。
    pending: f32,
    /// 前一個表格型區塊留下、要和下一塊上邊距相加的下邊距。
    hard: f32,
    /// 文件裡還沒放任何區塊（第一塊的上邊距不算）。
    root_fresh: bool,
    /// 前一塊是分隔線：下一個一般區塊的上邊距不算。原版 HTML 在其他表格型區塊後面都有空白，
    /// Qt 會在那裡補一個高度 0 的空區塊，表格的下邊距和下一塊的上邊距才會相加；分隔線後面沒有。
    tight_after_table: bool,
    stack: Vec<Open>,
    /// 還沒上色的程式碼區塊（節點編號）。
    uncolored: Vec<usize>,
    done: bool,
}

const DOC_MARGIN: f32 = config::DOCUMENT_MARGIN;
const LIST_INDENT: f32 = 40.0;
const CHECKBOX: f32 = 15.0;

// 區塊間距。Qt 把 CSS 邊距裡的 em 一律當 16px 算、四捨五入成整數，不跟字級走（8–24pt 實測
// 都一樣），所以這裡直接寫原版樣式表換算後的像素值（上, 下）。
//
// 原版有兩種區塊：一般區塊（p、h3–h6、清單、定義清單）相鄰的上下邊距取大；「表格型」區塊
// （h1/h2 的底線、程式碼、引用、提示框、分隔線、表格、front matter，原版都包成 <table>）
// 前一塊的下邊距不算、自己的上邊距照加，自己的下邊距則和下一塊的上邊距相加。儲存格裡第一塊
// 的上邊距、最後一塊的下邊距都不算。
const P_MARGIN: (f32, f32) = (6.0, 14.0); // p 0.35em / 0.85em
const QUOTE_P_MARGIN: (f32, f32) = (6.0, 6.0); // td.quotecell p 0.35em / 0.35em
const IMAGE_MARGIN: (f32, f32) = (7.0, 16.0); // p.imgblock 0.45em / 1.00em
const HEADING_MARGIN: (f32, f32) = (19.0, 5.0); // h3–h5 1.20em / 0.30em
const H6_MARGIN_EM: (f64, f64) = (1.2, 0.3); // h6 1.20em / 0.30em，em 見 h6_margin
const HEADRULE_MARGIN: (f32, f32) = (18.0, 9.0); // table.headrule 1.15em / 0.55em
/// 一般 `<h1>`、`<h2>` 的上下邊距：樣式表沒指定，用 Qt 內建的像素值（不跟字級變）
const PAGE_TITLE_MARGIN: [(f32, f32); 2] = [(18.0, 12.0), (16.0, 12.0)];
const HEADRULE_PAD: f32 = 6.0; // td.headcell padding-bottom
const LIST_MARGIN: (f32, f32) = (3.0, 14.0); // ul, ol 0.20em / 0.85em
const ITEM_MARGIN: (f32, f32) = (2.0, 2.0); // li 0.12em
const DL_MARGIN: f32 = 8.0; // Qt 預設的 dl 上下邊距（dt、dd 本身沒有）
const DD_INDENT: f32 = 30.0; // Qt 預設的 dd 左縮排
const CODE_MARGIN: (f32, f32) = (5.0, 15.0); // table.code 0.30em / 0.95em
const QUOTE_MARGIN: (f32, f32) = (5.0, 15.0); // table.bq 0.30em / 0.95em
const NOTICE_MARGIN: (f32, f32) = (6.0, 16.0); // table.notice 0.40em / 1.00em
const RULE_MARGIN: (f32, f32) = (21.0, 21.0); // table.hrule 1.30em（註腳那條 class="rule hrule" 也是後者生效）
const DATA_TABLE_MARGIN: (f32, f32) = (6.0, 15.0); // table.data 0.35em / 0.95em
const FRONT_MATTER_MARGIN: (f32, f32) = (3.0, 18.0); // table.frontmatter 0.20em / 1.10em

/// 照 Qt 分配表格欄寬（沒有指定寬度的欄，QTextDocumentLayout::layoutTable）。`minimum`、`maximum` 是每欄
/// 最寬的字、不換行的寬度（都已加上內距和框線），Qt 先把兩者無條件進位成整數。每欄先給最小寬度，
/// 剩下的寬度一輪一輪由左到右分：每一欄拿「剩下的寬度 ÷ 從這欄起算還有幾欄」，但不超過它的自然寬度
/// （不換行的寬度）；已經到自然寬度的欄也算在欄數裡，所以多出來的寬度偏給右邊的欄。分到某一輪
/// 再也分不出去就停，全部欄都放得下時表格就只有自然寬度那麼寬。Qt 用 1/64 像素的定點數算
/// （除法捨去），欄的分界取整數像素（累加後四捨五入）。
fn column_widths(minimum: &[f32], maximum: &[f32], available: f32) -> Vec<f32> {
    let fixed = |v: f32| (f64::from(v).ceil() * 64.0) as i64;
    let mut widths: Vec<i64> = minimum.iter().map(|&w| fixed(w)).collect();
    let limits: Vec<i64> = maximum
        .iter()
        .zip(&widths)
        .map(|(&w, &min)| fixed(w).max(min))
        .collect();
    let columns = widths.len() as i64;
    let mut remaining = fixed(available) - widths.iter().sum::<i64>();
    let mut last = remaining;
    while remaining > 0 {
        for (k, (width, limit)) in widths.iter_mut().zip(&limits).enumerate() {
            let share = (limit - *width).min(remaining / (columns - k as i64));
            *width += share;
            remaining -= share;
        }
        if remaining == last {
            break;
        }
        last = remaining;
    }
    let mut edge = 0i64;
    let mut placed = 0.0f32;
    widths
        .iter()
        .map(|w| {
            edge += w;
            let next = (edge as f32 / 64.0).round();
            let width = next - placed;
            placed = next;
            width
        })
        .collect()
}

/// Qt 排表格時把每個儲存格內容的總高度四捨五入成整數像素（程式碼 136.32 → 136、h2 38.4 → 38），
/// 裡面各行的位置不動。表格型區塊（h1/h2、程式碼、引用、提示框、表格）都照這樣算。
fn cell_height(content: f32) -> f32 {
    content.round()
}

impl Layout {
    pub fn new(flat: &Flat, width: f32) -> Self {
        Self {
            width,
            items: Vec::new(),
            max_bottom: Vec::new(),
            anchors: HashMap::new(),
            unit_items: vec![None; flat.units.len()],
            next: 0,
            y: 0.0,
            pending: 0.0,
            hard: 0.0,
            root_fresh: true,
            tight_after_table: false,
            stack: Vec::new(),
            uncolored: Vec::new(),
            done: false,
        }
    }

    pub fn is_done(&self) -> bool {
        self.done
    }

    /// 目前已排的高度（含上下文件邊距）。原版文件的最後一定是一個段落，最後排的是表格類的區塊
    /// （程式碼、引言、表格、分隔線、h1/h2）時，後面那個空段落讓表格的下邊距也算進高度。
    pub fn height(&self) -> f32 {
        self.y + self.hard + DOC_MARGIN
    }

    /// 從上次停下的地方接著排；`budget` 用完就停（至少排一個節點）。回傳是否排完。
    pub fn advance(
        &mut self,
        fonts: &mut FontsView<'_>,
        flat: &Flat,
        env: &mut Env<'_>,
        budget: Duration,
    ) -> bool {
        if self.done {
            return true;
        }
        let start = Instant::now();
        while self.next < flat.nodes.len() {
            let node = &flat.nodes[self.next];
            self.next += 1;
            self.node(fonts, flat, node, env);
            if start.elapsed() >= budget {
                break;
            }
        }
        self.done = self.next >= flat.nodes.len();
        self.stretch_open();
        self.done
    }

    /// 排到某個文字單位為止（搜尋跳轉、錨點跳轉前要先排到那裡）。
    pub fn advance_to_unit(
        &mut self,
        fonts: &mut FontsView<'_>,
        flat: &Flat,
        env: &mut Env<'_>,
        unit: usize,
    ) {
        while !self.done && self.unit_items.get(unit).is_some_and(Option::is_none) {
            self.advance(fonts, flat, env, Duration::from_millis(50));
        }
    }

    /// 有排好但還沒上色的程式碼。
    pub fn awaits_colors(&self) -> bool {
        !self.uncolored.is_empty()
    }

    /// 背景算好的顏色補到已經排好的程式碼上。只換顏色（和斜體），位置不變。
    /// 斜體的註解剛好在行尾時可能多折一行，後面的東西要跟著往下移：這時回 `true`，要整份重排。
    pub fn apply_colors(&mut self, fonts: &mut FontsView<'_>, flat: &Flat, theme: Theme) -> bool {
        let mut moved = false;
        for at in std::mem::take(&mut self.uncolored) {
            let Node::Code {
                lines, first_unit, ..
            } = &flat.nodes[at]
            else {
                continue;
            };
            let Some(colors) = flat.colors_ready(*first_unit, theme == Theme::Dark) else {
                self.uncolored.push(at);
                continue;
            };
            let Some(spans) = colors else {
                continue;
            };
            let mut placed = self.unit_items[*first_unit..][..lines.len()]
                .iter()
                .flatten()
                .copied()
                .peekable();
            let Some((plain, wrap)) =
                placed
                    .peek()
                    .and_then(|&index| match &self.items[index].paint {
                        Paint::Text(text) => {
                            Some((text.job.sections[0].format.clone(), text.job.wrap.max_width))
                        }
                        _ => None,
                    })
            else {
                continue;
            };
            for (job, index) in code_jobs(lines, Some(&spans), &plain, wrap)
                .into_iter()
                .zip(placed)
            {
                if let Paint::Text(text) = &mut self.items[index].paint {
                    let galley = spread_rows(fonts, job.clone(), CODE_LINE_HEIGHT, 0.0, &[]).galley;
                    moved |= galley.rows.len() != text.galley.rows.len();
                    text.galley = galley;
                    text.job = Arc::new(job);
                }
            }
        }
        moved
    }

    /// 和 `[top, bottom]` 相交的項目與它們的索引（依文件順序）。
    pub fn visible(&self, top: f32, bottom: f32) -> impl Iterator<Item = (usize, &Item)> {
        let first = self.max_bottom.partition_point(|&b| b < top);
        self.items[first..]
            .iter()
            .enumerate()
            .take_while(move |(_, item)| item.rect.min.y <= bottom)
            .filter(move |(_, item)| item.rect.max.y >= top)
            .map(move |(i, item)| (first + i, item))
    }

    fn push(&mut self, rect: Rect, paint: Paint) -> usize {
        let bottom = self
            .max_bottom
            .last()
            .copied()
            .unwrap_or(f32::MIN)
            .max(rect.max.y);
        self.items.push(Item { rect, paint });
        self.max_bottom.push(bottom);
        self.items.len() - 1
    }

    /// 放好幾個項目，依頂端由上往下：`visible` 遇到頂端超過畫面下緣的項目就停，
    /// 矮的圖片、核取方塊（貼著基線，頂端比較低）要放在高的後面。
    fn push_sorted(&mut self, mut placed: Vec<(Rect, Paint)>) {
        placed.sort_by(|(a, _), (b, _)| a.min.y.total_cmp(&b.min.y));
        for (rect, paint) in placed {
            self.push(rect, paint);
        }
    }

    /// 背景與色條撐到目前位置（容器還沒關時，每次停下也要撐，畫面才不會缺一截）。
    fn stretch_open(&mut self) {
        for open in &self.stack {
            for &index in &open.stretch {
                self.items[index].rect.max.y = self.items[index].rect.max.y.max(self.y);
            }
        }
        // 撐長的背景會改變前綴最大值
        let mut bottom = f32::MIN;
        for (item, max) in self.items.iter().zip(self.max_bottom.iter_mut()) {
            bottom = bottom.max(item.rect.max.y);
            *max = bottom;
        }
    }

    fn frame_x(&self) -> (f32, f32) {
        self.stack
            .last()
            .map_or((DOC_MARGIN_X, self.width), |o| (o.x, o.width))
    }

    fn color(&self, palette: &Palette) -> Color32 {
        self.stack
            .iter()
            .rev()
            .find_map(|o| o.color)
            .unwrap_or(palette.text)
    }

    /// 在引用裡（原版 `td.quotecell p` 有自己的上下邊距）。
    fn in_quote(&self) -> bool {
        self.stack.iter().any(|o| o.frame == Frame::Quote)
    }

    /// 放一個一般區塊：上邊距和前一塊的下邊距取大（盒子裡、文件裡的第一塊不加上邊距），
    /// 前面是表格型區塊時它的下邊距照加。回傳區塊頂端。
    fn begin_block(&mut self, margin_top: f32) -> f32 {
        self.start_document();
        // 儲存格（或文件）裡的第一塊：上邊距連同外層清單併進來的都不算
        let cell_fresh = self
            .stack
            .iter()
            .rev()
            .find(|o| o.cell)
            .map_or(self.root_fresh, |o| o.fresh);
        let skip_top = cell_fresh || self.tight_after_table;
        self.y += self.hard
            + if skip_top {
                0.0
            } else {
                self.pending.max(margin_top)
            };
        self.settle()
    }

    /// 放一個表格型區塊：前一塊的下邊距不算（`keep_soft` 時照加），自己的上邊距照加。
    fn begin_table(&mut self, margin_top: f32, keep_soft: bool) -> f32 {
        self.start_document();
        self.y += self.hard + margin_top + if keep_soft { self.pending } else { 0.0 };
        self.settle()
    }

    fn start_document(&mut self) {
        if self.items.is_empty() && self.y == 0.0 {
            self.y = DOC_MARGIN;
        }
    }

    fn settle(&mut self) -> f32 {
        self.hard = 0.0;
        self.pending = 0.0;
        self.tight_after_table = false;
        self.root_fresh = false;
        let y = self.y;
        for open in &mut self.stack {
            open.fresh = false;
            if let Some(anchor) = open.anchor.take() {
                self.anchors.insert(anchor, y);
            }
        }
        y
    }

    fn end_block(&mut self, bottom: f32, margin_bottom: f32) {
        self.y = bottom;
        self.pending = margin_bottom;
        self.hard = 0.0;
    }

    fn end_table(&mut self, bottom: f32, margin_bottom: f32) {
        self.y = bottom;
        self.pending = 0.0;
        self.hard = margin_bottom;
    }

    fn node(&mut self, fonts: &mut FontsView<'_>, flat: &Flat, node: &Node, env: &mut Env<'_>) {
        match node {
            Node::Open(frame) => self.open(fonts, frame, env),
            Node::Close => self.close(),
            Node::Text {
                role,
                inline,
                unit,
                id,
            } => self.text(fonts, *role, inline, *unit, id.as_deref(), env),
            Node::Code {
                lang,
                lines,
                first_unit,
            } => self.code(fonts, flat, lang, lines, *first_unit, env),
            Node::Table {
                kind,
                aligns,
                cells,
                header,
                first_unit,
            } => {
                self.table(fonts, *kind, aligns, cells, *header, *first_unit, env);
            }
            Node::Rule { footnote } => {
                // 註腳區那條包在 div 裡，前一段的下邊距不會被吃掉
                let y = self.begin_table(RULE_MARGIN.0, *footnote);
                let (x, width) = self.frame_x();
                // 原版的分隔線是空儲存格的下框線：儲存格裡有一個空行（td.rulecell 的 font-size: 0.10em
                // 在 Qt 裡沒有作用，所以是內文字級的一整行）
                let empty = LayoutJob::simple_singleline(
                    String::new(),
                    FontId::proportional(env.font_px()),
                    Color32::TRANSPARENT,
                );
                let pitch = spread_rows(
                    fonts,
                    empty,
                    env.line_height_percent as f32 / 100.0,
                    0.0,
                    &[],
                )
                .height;
                let line = y + cell_height(pitch);
                self.push(
                    Rect::from_min_size(pos2(x, line), vec2(width, 1.0)),
                    Paint::Fill(env.palette().border),
                );
                self.end_table(line + 1.0, RULE_MARGIN.1);
                // 原版的 HTML 在分隔線的 </table> 後面沒有空白，Qt 不會在它後面補空區塊：
                // 接著的一般區塊，上邊距不算（後面是表格型區塊就照加）
                self.tight_after_table = true;
            }
        }
        let _ = flat;
    }

    fn open(&mut self, fonts: &mut FontsView<'_>, frame: &Frame, env: &mut Env<'_>) {
        let palette = env.palette();
        let (x, width) = self.frame_x();
        let mut open = Open {
            frame: frame.clone(),
            x,
            width,
            fresh: true,
            cell: false,
            anchor: None,
            stretch: Vec::new(),
            content_top: 0.0,
            padding_bottom: 0.0,
            margin_bottom: 0.0,
            marker_pending: false,
            color: None,
        };
        match frame {
            Frame::Quote => {
                let top = self.begin_table(QUOTE_MARGIN.0, false);
                open.stretch.push(self.push(
                    Rect::from_min_size(pos2(x, top), vec2(4.0, 0.0)),
                    Paint::Fill(palette.quote_bar),
                ));
                open.x = x + 4.0 + 18.0;
                open.width = (width - 4.0 - 36.0).max(40.0);
                open.color = Some(palette.quote_text);
                open.cell = true;
                open.padding_bottom = 1.0;
                open.margin_bottom = QUOTE_MARGIN.1;
                self.y = top + 1.0;
                open.content_top = self.y;
            }
            Frame::Notice(kind @ (NoticeKind::Info | NoticeKind::Warn)) => {
                let top = self.begin_table(NOTICE_MARGIN.0, false);
                let (bar, pad_y) = if *kind == NoticeKind::Info {
                    (palette.accent, 10.0)
                } else {
                    (palette.warn_bar, 8.0)
                };
                open.stretch.push(self.push(
                    Rect::from_min_size(pos2(x, top), vec2(width, 0.0)),
                    Paint::Fill(palette.code_bg),
                ));
                open.stretch.push(self.push(
                    Rect::from_min_size(pos2(x, top), vec2(4.0, 0.0)),
                    Paint::Fill(bar),
                ));
                open.x = x + 4.0 + 18.0;
                open.width = (width - 4.0 - 36.0).max(40.0);
                open.cell = true;
                open.padding_bottom = pad_y;
                open.margin_bottom = NOTICE_MARGIN.1;
                self.y = top + pad_y;
                open.content_top = self.y;
            }
            Frame::Notice(NoticeKind::Muted) => {
                open.color = Some(palette.text_muted);
            }
            Frame::List => {
                // 原版的怪癖：清單最後一項裡的巢狀清單前面，空的是外層清單的下邊距
                if let Some(parent) = self.stack.last()
                    && matches!(parent.frame, Frame::Item { last: true, .. })
                    && !parent.fresh
                {
                    self.pending = self.pending.max(LIST_MARGIN.1);
                }
                self.pending = self.pending.max(LIST_MARGIN.0);
                open.margin_bottom = LIST_MARGIN.1;
            }
            Frame::Item { anchor, .. } => {
                self.pending = self.pending.max(ITEM_MARGIN.0);
                open.anchor = anchor.clone();
                open.x = x + LIST_INDENT;
                open.width = (width - LIST_INDENT).max(40.0);
                open.margin_bottom = ITEM_MARGIN.1;
                open.marker_pending = true;
            }
            Frame::DefList => {
                self.pending = self.pending.max(DL_MARGIN);
                open.margin_bottom = DL_MARGIN;
            }
            Frame::Definition => {
                open.x = x + DD_INDENT;
                open.width = (width - DD_INDENT).max(40.0);
            }
            Frame::Footnotes => {
                // 原版 div.footnote 的 font-size: 0.90em 在 Qt 裡沒有作用，只有顏色生效
                open.color = Some(palette.text_muted);
            }
        }
        let _ = fonts;
        self.stack.push(open);
    }

    fn close(&mut self) {
        let Some(open) = self.stack.pop() else {
            return;
        };
        match open.frame {
            Frame::Quote | Frame::Notice(NoticeKind::Info | NoticeKind::Warn) => {
                // 儲存格裡最後一塊的下邊距不算；最後一塊是表格型區塊時它的下邊距照加
                self.y = open.content_top
                    + cell_height(self.y + self.hard - open.content_top)
                    + open.padding_bottom;
                for &index in &open.stretch {
                    self.items[index].rect.max.y = self.y;
                }
                self.pending = 0.0;
                self.hard = open.margin_bottom;
            }
            Frame::Notice(NoticeKind::Muted) | Frame::Footnotes => {}
            Frame::List | Frame::Item { .. } | Frame::DefList | Frame::Definition => {
                self.pending = self.pending.max(open.margin_bottom);
            }
        }
    }

    /// 清單項目的第一個區塊：在左邊畫項目符號（與該區塊第一行同高）。
    fn place_marker(&mut self, fonts: &mut FontsView<'_>, y: f32, row_height: f32, env: &Env<'_>) {
        let Some(index) = self.stack.iter().rposition(|o| o.marker_pending) else {
            return;
        };
        // 只有直接在項目裡的第一個區塊才帶符號
        if index + 1 != self.stack.len() {
            return;
        }
        let open = &mut self.stack[index];
        open.marker_pending = false;
        let Frame::Item { marker, .. } = &open.frame else {
            return;
        };
        let (marker, x) = (marker.clone(), open.x);
        let color = self.color(env.palette());
        // 照 Qt 的 drawListItem：符號的右緣離文字一個空白寬
        let metrics = font_metrics(fonts, env.font_px());
        let text = match marker {
            // 每一層都是實心圓（原版沒指定清單樣式，Qt 巢狀清單也用實心圓）：直徑是字型行距的三分之一，
            // 在字型的高度裡垂直置中（不管行高設定）
            Marker::Bullet(_) => {
                let size = metrics.line_spacing() / 3.0;
                let top = y + metrics.height() / 2.0 - size / 2.0;
                self.push(
                    Rect::from_min_size(pos2(x - metrics.space - size, top), Vec2::splat(size)),
                    Paint::Bullet(color),
                );
                return;
            }
            Marker::Number(n) => format!("{n}."),
        };
        let job = LayoutJob::simple_singleline(text, FontId::proportional(env.font_px()), color);
        let galley = fonts.layout_job(job);
        let pos = pos2(
            x - metrics.space - galley.size().x,
            y + (row_height - galley.size().y) / 2.0,
        );
        let job = Arc::new((*galley.job).clone());
        self.push(
            Rect::from_min_size(pos, galley.size()),
            Paint::Text(TextItem {
                galley,
                job,
                unit: None,
                links: Vec::new(),
            }),
        );
    }

    fn task_box(&self) -> Option<bool> {
        let open = self.stack.last()?;
        if !open.marker_pending {
            return None;
        }
        match &open.frame {
            Frame::Item { task, .. } => *task,
            _ => None,
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn text(
        &mut self,
        fonts: &mut FontsView<'_>,
        role: Role,
        inline: &Inline,
        unit: usize,
        id: Option<&str>,
        env: &mut Env<'_>,
    ) {
        let palette = env.palette();
        let em = env.font_px();
        let (x, width) = self.frame_x();
        let lh = env.line_height_percent as f32 / 100.0;
        let mut style = TextStyle {
            size: em,
            line_height: lh,
            color: self.color(palette),
            bold: false,
            palette,
            wrap: width,
            leading: 0.0,
        };
        if role == Role::Figure {
            style.line_height = 1.0;
        }
        let headrule = matches!(role, Role::Heading(1 | 2));
        let (margin_top, margin_bottom) = match role {
            Role::Body | Role::Figure if self.in_quote() => QUOTE_P_MARGIN,
            Role::Body => P_MARGIN,
            Role::Figure => IMAGE_MARGIN,
            Role::Tight | Role::DefTitle => (0.0, 0.0),
            Role::Heading(level) => {
                style.size = if level == 6 {
                    env.h6_px()
                } else {
                    env.px(heading_scale(level))
                };
                style.bold = true;
                style.line_height = 1.28;
                if level == 6 {
                    style.color = palette.text_muted;
                }
                match level {
                    1 | 2 => HEADRULE_MARGIN,
                    6 => h6_margin(fonts, style.size),
                    _ => HEADING_MARGIN,
                }
            }
            Role::PageTitle(level) => {
                style.size = env.px(heading_scale(level));
                style.bold = true;
                style.line_height = 1.28;
                PAGE_TITLE_MARGIN[usize::from(level.clamp(1, 2) - 1)]
            }
        };
        // 任務清單的核取方塊在原版是行首的行內圖片（底部貼齊基線），字緊接在它後面
        let task = self.task_box();
        let checkbox = if task.is_some() {
            qt_image_extent(CHECKBOX, env.pixels_per_point)
        } else {
            0.0
        };
        style.leading = checkbox;
        let pictures = measure_pictures(fonts, inline, width, env);
        let (job, links) = inline_job(inline, &style, &pictures);
        let Rows {
            galley,
            height: pitch,
            baselines,
        } = spread_rows(fonts, job.clone(), style.line_height, checkbox, &pictures);
        let y = if headrule {
            self.begin_table(margin_top, false)
        } else {
            self.begin_block(margin_top)
        };
        let row_height = galley
            .rows
            .first()
            .map_or(galley.size().y, |r| r.rect().height());
        self.place_marker(fonts, y, row_height, env);
        if let Some(id) = id {
            self.anchors.insert(id.to_owned(), y);
        }
        for (at, anchor) in &inline.anchors {
            let chars = inline.text[..*at].chars().count();
            let rect = galley.pos_from_cursor(eframe::egui::text::CCursor::new(chars));
            self.anchors.insert(anchor.clone(), y + rect.min.y);
        }
        let size = galley.size();
        let height = pitch.max(size.y);
        let mut placed = place_pictures(
            &galley,
            &baselines,
            pictures,
            pos2(x, y),
            env.pixels_per_point,
        );
        if let Some(checked) = task {
            // 方塊和行內圖片一樣坐在基線上（第一行的高度已經把它算進去）
            let box_y = y + baselines
                .first()
                .map_or(0.0, |baseline| baseline - checkbox);
            placed.push((
                Rect::from_min_size(pos2(x, box_y), Vec2::splat(checkbox)),
                Paint::Checkbox { checked },
            ));
        }
        let index = self.push(
            Rect::from_min_size(pos2(x, y), vec2(size.x, height)),
            Paint::Text(TextItem {
                galley,
                job: Arc::new(job),
                unit: Some(unit),
                links,
            }),
        );
        self.unit_items[unit] = Some(index);
        self.push_sorted(placed);
        let bottom = y + height;
        if headrule {
            // 原版 h1、h2 包在儲存格裡，底線是儲存格的下框線（padding-bottom 6px）
            let line = y + cell_height(height) + HEADRULE_PAD;
            self.push(
                Rect::from_min_size(pos2(x, line), vec2(width, 1.0)),
                Paint::Fill(palette.border),
            );
            self.end_table(line + 1.0, margin_bottom);
        } else {
            self.end_block(bottom, margin_bottom);
        }
    }

    fn code(
        &mut self,
        fonts: &mut FontsView<'_>,
        flat: &Flat,
        lang: &str,
        lines: &[String],
        first_unit: usize,
        env: &mut Env<'_>,
    ) {
        let palette = env.palette();
        let em = env.font_px();
        let (x, width) = self.frame_x();
        let top = self.begin_table(CODE_MARGIN.0, false);
        self.place_marker(fonts, top, em * 1.6, env);
        let background = self.push(
            Rect::from_min_size(pos2(x, top), vec2(width, 0.0)),
            Paint::Fill(palette.code_bg),
        );
        let (pad_x, pad_y) = (16.0, 10.0);
        // 原版 pre 的 font-size: 0.88em 在 Qt 裡沒有作用，程式碼和內文一樣大
        let size = em;
        let wrap = (width - 2.0 * pad_x).max(40.0);
        let dark = env.theme == Theme::Dark;
        let colors = if env.color_now {
            Some(flat.colors(first_unit, lang, lines, dark))
        } else {
            flat.colors_ready(first_unit, dark)
        };
        if colors.is_none() {
            self.uncolored.push(self.next - 1);
        }
        let plain = TextFormat {
            font_id: FontId::monospace(size),
            color: palette.text,
            ..TextFormat::default()
        };
        let mut y = top + pad_y;
        for (i, job) in code_jobs(lines, colors.flatten().as_deref(), &plain, wrap)
            .into_iter()
            .enumerate()
        {
            let Rows {
                galley,
                height: pitch,
                ..
            } = spread_rows(fonts, job.clone(), CODE_LINE_HEIGHT, 0.0, &[]);
            let rect = Rect::from_min_size(pos2(x + pad_x, y), vec2(galley.size().x, pitch));
            y += pitch;
            let unit = first_unit + i;
            let index = self.push(
                rect,
                Paint::Text(TextItem {
                    galley,
                    job: Arc::new(job),
                    unit: Some(unit),
                    links: Vec::new(),
                }),
            );
            self.unit_items[unit] = Some(index);
        }
        let y = top + pad_y + cell_height(y - top - pad_y) + pad_y;
        self.items[background].rect.max.y = y;
        self.end_table(y, CODE_MARGIN.1);
    }

    #[allow(clippy::too_many_arguments)]
    fn table(
        &mut self,
        fonts: &mut FontsView<'_>,
        kind: TableKind,
        aligns: &[Align],
        cells: &[Vec<Inline>],
        header: bool,
        first_unit: usize,
        env: &mut Env<'_>,
    ) {
        let palette = env.palette();
        let em = env.font_px();
        let (x, width) = self.frame_x();
        let lh = env.line_height_percent as f32 / 100.0;
        let columns = cells.iter().map(Vec::len).max().unwrap_or(0);
        if columns == 0 {
            return;
        }
        let (pad_x, pad_y, margins) = match kind {
            TableKind::Data => (14.0, 7.0, DATA_TABLE_MARGIN),
            TableKind::FrontMatter => (12.0, 4.0, FRONT_MATTER_MARGIN),
        };
        let style_for = |row: usize, col: usize| {
            let mut style = TextStyle {
                size: em,
                line_height: lh,
                color: self.color(palette),
                bold: header && row == 0,
                palette,
                wrap: f32::INFINITY,
                leading: 0.0,
            };
            // 原版 td.fmkey / td.fmval 的 font-size: 0.85em 在 Qt 裡沒有作用
            if kind == TableKind::FrontMatter && col == 1 {
                style.color = palette.text_muted;
            }
            style
        };
        let monospace_key = kind == TableKind::FrontMatter;
        // 先量每一欄不換行的寬度，和最寬的單一個字（Qt 換行時必要可以從任何字中間斷開，
        // 所以欄的最小寬度是最寬的那個字）
        let mut natural = vec![0.0f32; columns];
        let mut widest_char = vec![0.0f32; columns];
        type CellJob = (LayoutJob, Vec<LinkSpan>, Vec<Picture>);
        let jobs: Vec<Vec<CellJob>> = cells
            .iter()
            .enumerate()
            .map(|(r, row)| {
                row.iter()
                    .enumerate()
                    .map(|(c, cell)| {
                        let style = style_for(r, c);
                        let pictures = measure_pictures(fonts, cell, width, env);
                        let (mut job, links) = inline_job(cell, &style, &pictures);
                        if monospace_key && c == 0 {
                            for section in &mut job.sections {
                                section.format.font_id.family = FontFamily::Monospace;
                            }
                        }
                        let galley = fonts.layout_job(job.clone());
                        // 不換行的寬度是一行裡字寬的總和
                        for row in crate::wrap::flat_rows(&galley) {
                            natural[c] = natural[c].max(row.width(&galley.job));
                            widest_char[c] =
                                row.widths.iter().copied().fold(widest_char[c], f32::max);
                        }
                        (job, links, pictures)
                    })
                    .collect()
            })
            .collect();
        // 框線（border-collapse）。原版把欄的對齊寫成儲存格的 style 屬性（style="text-align: …"），
        // Qt 遇到 style 屬性就不套樣式表給儲存格的框線（實測框線寬變成 0，底色、粗體照舊）：
        // 指定了對齊的欄沒有框線，也少占框線的寬度
        let borders: Vec<f32> = (0..columns)
            .map(|c| match (kind, aligns.get(c)) {
                (TableKind::Data, Some(Align::Left | Align::Center | Align::Right)) => 0.0,
                _ => 1.0,
            })
            .collect();
        // 兩格相鄰的邊取較寬的框線，最外側就是那一格自己的；每格的內距各多那條邊的一半
        let edges: Vec<f32> = (0..=columns)
            .map(|i| {
                let left = if i > 0 { borders[i - 1] } else { 0.0 };
                left.max(borders.get(i).copied().unwrap_or(0.0))
            })
            .collect();
        let cell_extra = |c: usize| 2.0 * pad_x + (edges[c] + edges[c + 1]) / 2.0;
        // 表格外圈的框線另外占位置：左右看兩端那一欄，上下看有沒有任何一欄有框線
        let (outer_left, outer_right) = (borders[0], borders[columns - 1]);
        let outer = borders.iter().copied().fold(0.0, f32::max);
        let maximum: Vec<f32> = natural
            .iter()
            .enumerate()
            .map(|(c, w)| w + cell_extra(c))
            .collect();
        let minimum: Vec<f32> = widest_char
            .iter()
            .enumerate()
            .map(|(c, w)| w + cell_extra(c))
            .collect();
        let col_widths = column_widths(&minimum, &maximum, width - outer_left - outer_right);
        let starts: Vec<f32> = col_widths
            .iter()
            .scan(x + outer_left, |edge, w| {
                let start = *edge;
                *edge += w;
                Some(start)
            })
            .collect();
        let top = self.begin_table(margins.0, false);
        self.place_marker(fonts, top, em * lh, env);
        let mut row_y = top + outer;
        let mut unit = first_unit;
        for (r, row) in jobs.into_iter().enumerate() {
            let mut galleys = Vec::with_capacity(row.len());
            let mut content_h: f32 = 0.0;
            for (c, (mut job, links, pictures)) in row.into_iter().enumerate() {
                job.wrap.max_width = (col_widths[c] - cell_extra(c)).max(10.0);
                let Rows {
                    galley,
                    height: pitch,
                    baselines,
                } = spread_rows(fonts, job.clone(), lh, 0.0, &pictures);
                content_h = content_h.max(cell_height(pitch) + borders[c]);
                galleys.push((galley, job, links, pictures, baselines));
            }
            // 每格占「上下內距 + 內容 + 上下框線各半」，一列取最高的那格
            let row_h = content_h + 2.0 * pad_y;
            for c in 0..columns {
                let header_cell = (header && r == 0) || (kind == TableKind::FrontMatter && c == 0);
                if borders[c] > 0.0 {
                    // 框線畫在格線上：這格的左、上框線在內容區外 1px
                    let cell = Rect::from_min_size(
                        pos2(starts[c] - 1.0, row_y - 1.0),
                        vec2(col_widths[c] + 1.0, row_h + 1.0),
                    );
                    if header_cell {
                        self.push(cell.shrink(0.5), Paint::Fill(palette.table_header_bg));
                    }
                    self.push(cell, Paint::Frame(palette.border));
                } else if header_cell {
                    // 沒框線的格子：底色鋪滿到隔壁的框線為止
                    let right = starts[c] + col_widths[c] - edges[c + 1];
                    let area =
                        Rect::from_min_max(pos2(starts[c], row_y), pos2(right, row_y + row_h));
                    self.push(area, Paint::Fill(palette.table_header_bg));
                }
            }
            // 圖片等整列的文字都放好再放（見 `push_sorted`）
            let mut placed = Vec::new();
            for (c, (galley, job, links, pictures, baselines)) in galleys.into_iter().enumerate() {
                let inner = col_widths[c] - cell_extra(c);
                let factor = match aligns.get(c) {
                    Some(Align::Center) => 0.5,
                    Some(Align::Right) => 1.0,
                    // 沒指定對齊的表頭是 <th>，Qt 預設置中
                    _ if kind == TableKind::Data && header && r == 0 => 0.5,
                    _ => 0.0,
                };
                let galley = if factor > 0.0 && galley.rows.len() > 1 {
                    align_rows(&galley, inner, factor)
                } else {
                    galley
                };
                let offset = ((inner - galley.size().x) * factor).max(0.0);
                let rect = Rect::from_min_size(
                    pos2(
                        starts[c] + pad_x + edges[c] / 2.0 + offset,
                        row_y + pad_y + borders[c] / 2.0,
                    ),
                    galley.size(),
                );
                placed.extend(place_pictures(
                    &galley,
                    &baselines,
                    pictures,
                    rect.min,
                    env.pixels_per_point,
                ));
                let index = self.push(
                    rect,
                    Paint::Text(TextItem {
                        galley,
                        job: Arc::new(job),
                        unit: Some(unit),
                        links,
                    }),
                );
                self.unit_items[unit] = Some(index);
                unit += 1;
            }
            self.push_sorted(placed);
            // 這列比欄數少的格子（不規則表格）也要占掉單位編號
            unit = first_unit + cells[..=r].iter().map(Vec::len).sum::<usize>();
            row_y += row_h;
        }
        self.end_table(row_y + outer, margins.1);
    }
}

const DOC_MARGIN_X: f32 = 0.0;

/// 程式碼區塊的行高（原版 CSS `pre { line-height: 142% }`）。
const CODE_LINE_HEIGHT: f32 = 1.42;

/// h6 的上下邊距（像素）。別的區塊邊距的 em 固定是 16px，h6 因為字級用 pt 指定，Qt 換算 em 時改用
/// 這個字級的字型高度：內文字型（微軟正黑體）在 h6 像素字級的上升、下降各自四捨五入後相加
/// （QFontMetrics::height），邊距再乘上去四捨五入（11pt：em 15，上 18、下 5）。
fn h6_margin(fonts: &mut FontsView<'_>, px: f32) -> (f32, f32) {
    let metrics = font_metrics(fonts, px);
    let em = f64::from(metrics.ascent.round() + metrics.descent.round());
    let (top, bottom) = H6_MARGIN_EM;
    ((top * em).round() as f32, (bottom * em).round() as f32)
}

/// 內文字型在 `px` 像素時的度量，照 Qt 的 QFontMetricsF（上升、下降、行距都捨去到 1/64 像素）。
#[derive(Debug, Clone, Copy, PartialEq)]
struct FontMetrics {
    ascent: f32,
    descent: f32,
    leading: f32,
    /// 一個空白的寬度
    space: f32,
}

impl FontMetrics {
    fn height(&self) -> f32 {
        self.ascent + self.descent
    }

    fn line_spacing(&self) -> f32 {
        self.height() + self.leading
    }
}

fn font_metrics(fonts: &mut FontsView<'_>, px: f32) -> FontMetrics {
    let format = TextFormat::simple(FontId::proportional(px), Color32::WHITE);
    let probe = fonts.layout_job(LayoutJob::single_section(" ".to_owned(), format));
    match probe.rows.first().and_then(|r| r.glyphs.first()) {
        Some(glyph) => {
            let [ascent, descent, leading] =
                face_metrics(glyph.font_ascent, glyph.font_height, px, px);
            FontMetrics {
                ascent,
                descent,
                leading,
                space: (glyph.advance_width * 64.0).floor() / 64.0,
            }
        }
        None => FontMetrics {
            ascent: px,
            descent: 0.0,
            leading: 0.0,
            space: px / 4.0,
        },
    }
}

/// 每一列的自然行高（像素，無條件進位）。照 Qt：一段字先依格式（樣式段）和文字系統（漢字、拉丁字母…，
/// 標點符號跟著前一個字）切成一塊一塊，每塊的上升、下降、行距取這塊用到的所有字型（主字型和後備字型）
/// 的最大值。一塊被換行切開時，另一行用到的後備字型也算數（行內程式碼 `<exe 目錄>\data` 在「錄」後面
/// 換行，下一行的 `>\data` 仍然和「目錄」同一塊，跟著有新細明體的行高）。一行的高度是它碰到的各塊裡
/// （上升＋行距）的最大值加上下降的最大值。Qt 先把字級四捨五入成整數像素再量（22pt＝29.33px 照 29px 量），
/// `size` 是這段文字的字級。egui 自己的列高不是這樣算的，不能直接用。
///
/// 行內圖片坐在基線上：高度和字的上升高度（含行距）取大，沒有下降。`lead` 是第一行開頭核取方塊的高度。
/// Qt 沒有設定行內物件的行距，留著預設值 −1；最後一行以外的行高把行距直接加進去，所以圖片在那些行
/// 少算 1 像素（最後一行只加正的行距）。
fn row_heights(
    fonts: &mut FontsView<'_>,
    galley: &Galley,
    size: f32,
    lead: f32,
    pictures: &[Picture],
) -> Vec<RowHeight> {
    if size <= 0.0 {
        let whole = |row: &PlacedRow| RowHeight {
            height: row.rect().height(),
            text: row.rect().height(),
            objects: 0.0,
        };
        return galley.rows.iter().map(whole).collect();
    }
    let px = size.round();
    let max3 = |a: [f32; 3], b: [f32; 3]| [a[0].max(b[0]), a[1].max(b[1]), a[2].max(b[2])];
    let ids = text_items(&galley.job);
    let chars = crate::wrap::chars(&galley.job);
    let mut pictures = pictures.iter().peekable();
    // 每一列最高的行內物件
    let mut objects = vec![0.0f32; galley.rows.len()];
    if let Some(first) = objects.first_mut() {
        *first = lead;
    }
    let mut items: HashMap<u32, [f32; 3]> = HashMap::new();
    // 每一列碰到的塊；空列記下它所在的樣式段
    let mut rows: Vec<Result<Vec<u32>, usize>> = Vec::with_capacity(galley.rows.len());
    // 硬斷的那一段（到下一個斷行點）：一長串不能斷的字（例如 base64）會被硬斷成很多列，
    // 每列都從頭找一次是平方時間，所以一段只找一次。記下段尾，和段裡每一塊最後出現的位置
    let mut chunk: Option<(usize, Vec<(usize, u32)>)> = None;
    let mut char_index = 0;
    for (row, object) in galley.rows.iter().zip(&mut objects) {
        if row.glyphs.is_empty() {
            let section = ids
                .get(char_index)
                .or(ids.last())
                .map_or(0, |&(_, section)| section);
            rows.push(Err(section));
            char_index += usize::from(row.ends_with_newline);
            continue;
        }
        let mut present = Vec::new();
        let start = char_index;
        let end = start + row.glyphs.len();
        // 一行找不到斷行點、只好從放不下的地方斷時，Qt 先把這行開頭到下一個斷行點的字整段排進來，
        // 發現太寬再改用任意處斷行重排，但行高沿用第一次的：那一段碰到的塊都算進這行
        // （`\path\error.log`，在 `.` 後硬斷時，這行也有後面「，」那一塊內文字型的高度）
        if end < chars.len() && chars[end] != '\n' && !crate::wrap::break_before(&chars, end) {
            // 上一段的段尾在這列開頭之後：中間沒有斷行點，從這裡找也會找到同一個段尾
            if !chunk
                .as_ref()
                .is_some_and(|(chunk_end, _)| *chunk_end > start)
            {
                let chunk_end = (start + 1..chars.len())
                    .find(|&j| {
                        chars[j] == '\n'
                            || crate::wrap::is_space(chars[j])
                            || crate::wrap::break_before(&chars, j)
                    })
                    .unwrap_or(chars.len());
                let mut lasts: Vec<(usize, u32)> = Vec::new();
                for (at, &(id, _)) in ids.iter().enumerate().take(chunk_end).skip(end) {
                    match lasts.iter_mut().find(|(_, known)| *known == id) {
                        Some(last) => last.0 = at,
                        None => lasts.push((at, id)),
                    }
                }
                chunk = Some((chunk_end, lasts));
            }
            // 這列結尾到段尾之間出現的塊＝最後出現的位置在這列結尾之後的
            for &(last, id) in chunk.as_ref().map_or(&[][..], |(_, lasts)| lasts) {
                if last >= end && !present.contains(&id) {
                    present.push(id);
                }
            }
        }
        // 行尾的空白只占寬度：Qt 換行時把它們另外記，那一塊的字型不算進這行的行高
        // （「`程式碼` 接著」在空白後換行時，這行只有程式碼字型的高度）
        let trailing = row
            .glyphs
            .iter()
            .rev()
            .take_while(|g| crate::wrap::is_space(g.chr))
            .count();
        let counted = if trailing < row.glyphs.len() {
            row.glyphs.len() - trailing
        } else {
            row.glyphs.len()
        };
        for (index, glyph) in row.glyphs.iter().enumerate() {
            let id = ids.get(char_index).map_or(u32::MAX, |&(id, _)| id);
            let picture = pictures.next_if(|picture| picture.at == char_index);
            char_index += 1;
            if let Some(picture) = picture {
                *object = object.max(picture.size.y);
                continue;
            }
            let face = face_metrics(glyph.font_face_ascent, glyph.font_face_height, size, px);
            let metrics = items
                .entry(id)
                .or_insert_with(|| face_metrics(glyph.font_ascent, glyph.font_height, size, px));
            *metrics = max3(*metrics, face);
            if index < counted && !present.contains(&id) {
                present.push(id);
            }
        }
        if row.ends_with_newline {
            char_index += 1;
        }
        rows.push(Ok(present));
    }
    let last = galley.rows.len().saturating_sub(1);
    rows.iter()
        .zip(&galley.rows)
        .zip(objects)
        .enumerate()
        .map(|(index, ((present, row), objects))| {
            let (top, bottom) = match present {
                Ok(present) => {
                    let metrics = || present.iter().filter_map(|id| items.get(id));
                    let top = metrics().map(|m| m[0] + m[2]).fold(0.0f32, f32::max);
                    let bottom = metrics().map(|m| m[1]).fold(0.0f32, f32::max);
                    (top, bottom)
                }
                // 空行沒有字：Qt 用這個位置的主字型。排一個空白拿到它
                Err(section) => match galley.job.sections.get(*section) {
                    Some(section) => {
                        let probe = fonts.layout_job(LayoutJob::single_section(
                            " ".to_owned(),
                            section.format.clone(),
                        ));
                        match probe.rows.first().and_then(|r| r.glyphs.first()) {
                            Some(glyph) => {
                                let [ascent, descent, gap] =
                                    face_metrics(glyph.font_ascent, glyph.font_height, size, px);
                                (ascent + gap, descent)
                            }
                            None => (row.rect().height() * px / size, 0.0),
                        }
                    }
                    None => (row.rect().height() * px / size, 0.0),
                },
            };
            let object_top = if index == last {
                objects
            } else {
                objects - 1.0
            };
            RowHeight {
                height: (top.max(object_top) + bottom - 1e-3).ceil(),
                text: top,
                objects,
            }
        })
        .collect()
}

/// [`row_heights`] 量出的一行。
struct RowHeight {
    /// 行高（像素，無條件進位）
    height: f32,
    /// 字的上升高度（含行距）
    text: f32,
    /// 最高的行內物件（圖片、核取方塊）
    objects: f32,
}

/// 一張行內圖片：在文字裡的位置（字元）、排版尺寸，和畫的方式。
struct Picture {
    at: usize,
    size: Vec2,
    paint: Paint,
}

/// 量出 `inline` 裡每張圖片的大小：太寬的等比縮到欄寬，讀不到的換成破圖替代框。
fn measure_pictures(
    fonts: &mut FontsView<'_>,
    inline: &Inline,
    width: f32,
    env: &mut Env<'_>,
) -> Vec<Picture> {
    let mut chars = 0;
    let mut byte = 0;
    let mut pictures = Vec::with_capacity(inline.images.len());
    for (at, image) in &inline.images {
        chars += inline.text[byte..*at].chars().count();
        byte = *at;
        let (size, paint) = measure_picture(fonts, image, width, env);
        pictures.push(Picture {
            at: chars,
            size,
            paint,
        });
    }
    pictures
}

fn measure_picture(
    fonts: &mut FontsView<'_>,
    image: &Image,
    width: f32,
    env: &mut Env<'_>,
) -> (Vec2, Paint) {
    let limit = (env.viewport_width - config::IMAGE_SIDE_RESERVE).min(width);
    if let Some(path) = resolve_image(&image.src, env.base_dir)
        && let Some((w, h)) = (env.image_size)(&path).filter(|&(w, h)| w > 0 && h > 0)
    {
        let (mut w, mut h) = (w as f32, h as f32);
        if limit > config::IMAGE_MIN_LIMIT && w > limit {
            h = (h * limit / w).round();
            w = limit;
        }
        return (
            vec2(w, h),
            Paint::Image {
                path,
                link: image.link,
            },
        );
    }
    let palette = env.palette();
    let title_text = if image.alt.is_empty() {
        "找不到圖片"
    } else {
        &image.alt
    };
    let title = fonts.layout_job(LayoutJob::simple_singleline(
        title_text.to_owned(),
        FontId::proportional(14.0),
        palette.text,
    ));
    let path = fonts.layout_job(LayoutJob::simple_singleline(
        image.src.clone(),
        FontId::monospace(11.0),
        palette.text_muted,
    ));
    let (pad, icon, gap) = (14.0, 24.0, 10.0);
    let text_w = title.size().x.max(path.size().x);
    let max_w = (env.viewport_width - config::IMAGE_SIDE_RESERVE)
        .max(200.0)
        .min(width);
    let w = (pad + icon + gap + text_w.ceil() + pad).min(max_w).floor();
    // 原版用 QFontMetrics.height() 量字高：14px 的微軟正黑體 UI 是 18、11px 的 Consolas 是 13
    let h = pad + (BROKEN_TITLE_HEIGHT + 4.0 + BROKEN_PATH_HEIGHT).max(icon) + pad;
    let size = vec2(
        qt_image_extent(w, env.pixels_per_point),
        qt_image_extent(h, env.pixels_per_point),
    );
    (
        size,
        Paint::Broken {
            title,
            path,
            link: image.link,
        },
    )
}

/// 圖片在版面上的矩形：右緣是替身字元的位置，底部坐在那一行的基線上。`origin` 是文字的左上角。
fn place_pictures(
    galley: &Galley,
    baselines: &[f32],
    pictures: Vec<Picture>,
    origin: Pos2,
    ppp: f32,
) -> Vec<(Rect, Paint)> {
    let snap = |v: f32| (v * ppp).round() / ppp;
    let mut pictures = pictures.into_iter().peekable();
    let mut placed = Vec::with_capacity(pictures.len());
    let mut start = 0;
    for (row, baseline) in galley.rows.iter().zip(baselines) {
        while let Some(picture) = pictures.next_if(|picture| picture.at < start + row.glyphs.len())
        {
            let right = row.pos.x + row.glyphs[picture.at - start].pos.x;
            let corner = origin + vec2(right - picture.size.x, baseline - picture.size.y);
            placed.push((
                Rect::from_min_size(pos2(snap(corner.x), snap(corner.y)), picture.size),
                picture.paint,
            ));
        }
        start += row.glyphs.len() + usize::from(row.ends_with_newline);
    }
    placed
}

/// 每個字屬於哪一塊（[`row_heights`] 說的塊）和哪個樣式段：樣式段換了、或遇到和目前不同的文字系統，
/// 就開新的一塊。
/// 標點、數字、空白不算文字系統，歸前一塊；段首的標點歸後面第一個有文字系統的字。
fn text_items(job: &LayoutJob) -> Vec<(u32, usize)> {
    let mut ids = Vec::with_capacity(job.text.len());
    let mut id = 0;
    let mut section = 0;
    let mut current_section = None;
    let mut current_script = None;
    for (byte, c) in job.text.char_indices() {
        while section + 1 < job.sections.len() && job.sections[section].byte_range.end.0 <= byte {
            section += 1;
        }
        let mut split = current_section.is_some_and(|s| s != section);
        current_section = Some(section);
        if let Some(script) = script(c) {
            split |= current_script.is_some_and(|s| s != script);
            current_script = Some(script);
        }
        if split {
            id += 1;
        }
        ids.push((id, section));
    }
    ids
}

/// 文字系統（Unicode script）的粗分類，只分到會讓 Qt 切塊的程度。標點、數字、空白等共用字元回傳 `None`。
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Script {
    Latin,
    Greek,
    Cyrillic,
    Han,
    Hiragana,
    Katakana,
    Hangul,
    Bopomofo,
    /// 其他文字系統，以 Unicode 區塊（高位）區分
    Other(u32),
}

fn script(c: char) -> Option<Script> {
    let u = c as u32;
    Some(match u {
        0x41..=0x5A
        | 0x61..=0x7A
        | 0xAA
        | 0xBA
        | 0xC0..=0xD6
        | 0xD8..=0xF6
        | 0xF8..=0x24F
        | 0x1E00..=0x1EFF
        | 0xFF21..=0xFF3A
        | 0xFF41..=0xFF5A => Script::Latin,
        0x370..=0x3FF | 0x1F00..=0x1FFF => Script::Greek,
        0x400..=0x52F => Script::Cyrillic,
        0x2E80..=0x2FDF
        | 0x3005
        | 0x3007
        | 0x3021..=0x3029
        | 0x3038..=0x303B
        | 0x3400..=0x4DBF
        | 0x4E00..=0x9FFF
        | 0xF900..=0xFAFF
        | 0x20000..=0x3FFFF => Script::Han,
        0x3041..=0x3096 | 0x309D..=0x309F => Script::Hiragana,
        0x30A1..=0x30FA | 0x30FD..=0x30FF | 0x31F0..=0x31FF | 0xFF66..=0xFF6F | 0xFF71..=0xFF9D => {
            Script::Katakana
        }
        0x1100..=0x11FF | 0x3131..=0x318E | 0xAC00..=0xD7A3 => Script::Hangul,
        0x3105..=0x312F | 0x31A0..=0x31BF => Script::Bopomofo,
        // 其餘的共用區：標點、符號、數字、空白、組合符號、表情符號
        0..=0x2FF
        | 0x2000..=0x2BFF
        | 0x3000..=0x303F
        | 0x3099..=0x309C
        | 0x30FB..=0x30FC
        | 0xFE00..=0xFE6F
        | 0xFF00..=0xFFEF
        | 0x1F000..=0x1FAFF => return None,
        _ => Script::Other(u >> 7),
    })
}

/// 一個字型在這個字級的 [上升, 下降, 行距]（像素）。`ascent`、`height` 是 egui 給的值（點）；
/// 認得的字型換成它完整的度量，乘上 Qt 四捨五入過的像素字級 `px`。不認得的（egui 內建的後備字型、
/// 或字級不同的上標）照 egui 的值，行距算 0。Qt 用 1/64 像素的定點數存度量、捨去多的位數，
/// 這裡照做（不然 16.19＋3.82 會比 20 多一點點，進位成 21）。
fn face_metrics(ascent: f32, height: f32, size: f32, px: f32) -> [f32; 3] {
    let fixed = |v: f32| (v * 64.0).floor() / 64.0;
    let [a, d, g] = match crate::fonts::find_metrics(ascent / size, height / size) {
        Some(m) => [m.ascent * px, m.descent * px, m.gap * px],
        None => [ascent, height - ascent, 0.0],
    };
    [fixed(a), fixed(d), fixed(g)]
}

/// 一段排好、照原版行高分開的文字。
struct Rows {
    galley: Arc<Galley>,
    /// 在版面上占的總高度
    height: f32,
    /// 每一行的基線位置（從第一行頂端算起）
    baselines: Vec<f32>,
}

/// 原版（Qt）的比例行高：每一行（含最後一行）在版面上占「自然行高無條件進位 × 比例」（捨去到 1/64 像素），
/// 字貼齊這一格的上緣。`lead` 是第一行開頭的核取方塊高度（任務清單；沒有就是 0），`pictures` 是行內圖片：
/// 都是底部貼在基線上，比字高時把那一行撐高、字往下移。
fn spread_rows(
    fonts: &mut FontsView<'_>,
    job: LayoutJob,
    factor: f32,
    lead: f32,
    pictures: &[Picture],
) -> Rows {
    let galley = crate::wrap::layout(fonts, job);
    let size = galley
        .job
        .sections
        .iter()
        .map(|s| s.format.font_id.size)
        .fold(0.0f32, f32::max);
    let rows = row_heights(fonts, &galley, size, lead, pictures);
    // Qt 把每行占的高度存成 1/64 像素的定點數、捨去多的位數（21 × 1.42 = 29.82 → 29.8125），
    // 一段長程式碼一行行累積下來會差到零點幾像素
    let pitches: Vec<f32> = rows
        .iter()
        .map(|r| (r.height * factor * 64.0).floor() / 64.0)
        .collect();
    let height: f32 = pitches.iter().sum();
    if let [only] = &rows[..]
        && only.objects <= only.text
    {
        return Rows {
            galley,
            height,
            baselines: vec![only.text],
        };
    }
    let mut spread = (*galley).clone();
    let ppp = spread.pixels_per_point.max(1.0);
    let mut y = 0.0;
    let mut bounds = Rect::NOTHING;
    let mut baselines = Vec::with_capacity(rows.len());
    for ((row, step), metrics) in spread.rows.iter_mut().zip(pitches).zip(&rows) {
        let baseline = y + metrics.text.max(metrics.objects);
        // 整行只有圖片時沒有字的高度，讓替身的底部貼著基線
        let text = if metrics.text > 0.0 {
            metrics.text
        } else {
            row.rect().height()
        };
        row.pos.y = ((baseline - text) * ppp).round() / ppp;
        bounds = bounds.union(row.visuals.mesh_bounds.translate(row.pos.to_vec2()));
        baselines.push(baseline);
        y += step;
    }
    if let Some(last) = spread.rows.last() {
        spread.rect.max.y = last.rect().max.y;
    }
    spread.mesh_bounds = bounds;
    Rows {
        galley: Arc::new(spread),
        height,
        baselines,
    }
}

/// 換成多行的置中、靠右儲存格：Qt 每一行各自在 `width` 裡對齊（行尾的空白不算寬度）。
/// 回傳的 Galley 寬度是 `width`。
fn align_rows(galley: &Galley, width: f32, factor: f32) -> Arc<Galley> {
    let mut aligned = galley.clone();
    let ppp = aligned.pixels_per_point.max(1.0);
    let mut bounds = Rect::NOTHING;
    for row in &mut aligned.rows {
        let trailing: f32 = row
            .glyphs
            .iter()
            .rev()
            .take_while(|g| crate::wrap::is_space(g.chr))
            .map(|g| g.advance_width)
            .sum();
        let used = row.rect().width() - trailing;
        row.pos.x = (((width - used) * factor).max(0.0) * ppp).round() / ppp;
        bounds = bounds.union(row.visuals.mesh_bounds.translate(row.pos.to_vec2()));
    }
    aligned.rect.min.x = 0.0;
    aligned.rect.max.x = aligned.rect.max.x.max(width);
    aligned.mesh_bounds = bounds;
    Arc::new(aligned)
}

/// 破圖替代框裡標題、路徑兩行字的高度（原版在 Qt 量到的值）。
const BROKEN_TITLE_HEIGHT: f32 = 18.0;
const BROKEN_PATH_HEIGHT: f32 = 13.0;

/// 原版畫的圖（破圖替代框）在版面上的大小：它照裝置像素開圖，`int(round(長度 × 縮放比例))`
/// （Python 的 round 遇 .5 取偶數），Qt 排版時再除回縮放比例、捨去小數。150% 縮放下 63 會變成
/// 94 個裝置像素、排成 62。
fn qt_image_extent(logical: f32, pixels_per_point: f32) -> f32 {
    let scale = if pixels_per_point > 0.0 {
        pixels_per_point
    } else {
        1.0
    };
    ((logical * scale).round_ties_even().max(1.0) / scale).floor()
}

/// Qt 的上標字級：整數 pt 乘 2/3 後捨去小數，再換成整數像素（11pt 的內文 → 7pt → 9px）。
fn superscript_px(px: f32) -> f32 {
    let pt = (px * 0.75).round();
    ((pt * 2.0 / 3.0).floor() * 4.0 / 3.0).round()
}

fn heading_scale(level: u8) -> f32 {
    match level {
        1 => 2.0,
        2 => 1.5,
        3 => 1.2,
        4 => 1.0,
        5 => 0.8,
        _ => 0.72,
    }
}

/// 一段行內文字的排版參數。
struct TextStyle {
    size: f32,
    line_height: f32,
    color: Color32,
    bold: bool,
    palette: &'static Palette,
    wrap: f32,
    leading: f32,
}

/// 行內文字 → LayoutJob，並算出連結的字元範圍。
/// 一段連結在排版文字裡的位置（位元組範圍）和它的連結編號。
type LinkSpan = (Range<usize>, u32);

fn inline_job(
    inline: &Inline,
    style: &TextStyle,
    pictures: &[Picture],
) -> (LayoutJob, Vec<LinkSpan>) {
    let mut job = LayoutJob::default();
    job.wrap.max_width = style.wrap;
    let mut links: Vec<(Range<usize>, u32)> = Vec::new();
    let mut chars = 0;
    let mut first = true;
    let mut images = inline
        .images
        .iter()
        .map(|(at, _)| *at)
        .zip(pictures)
        .peekable();
    for (range, span) in inline.spans() {
        let text = &inline.text[range.clone()];
        let mut size = style.size;
        // 原版 code 的 font-size: 0.90em 在 Qt 裡沒有作用，行內程式碼和內文一樣大
        let family = if span.code || span.mono {
            FontFamily::Monospace
        } else if span.bold || style.bold {
            FontFamily::Name(BOLD.into())
        } else {
            FontFamily::Proportional
        };
        let mut valign = HAlign::BOTTOM;
        if span.sup {
            size = superscript_px(size);
            valign = HAlign::TOP;
        }
        let color = if span.link.is_some() {
            style.palette.accent
        } else if span.strike {
            style.palette.text_muted
        } else {
            style.color
        };
        let format = TextFormat {
            font_id: FontId::new(size, family),
            color,
            background: if span.code {
                style.palette.code_inline_bg
            } else {
                Color32::TRANSPARENT
            },
            italics: span.italic,
            strikethrough: if span.strike {
                Stroke::new(1.0, color)
            } else {
                Stroke::NONE
            },
            valign,
            ..TextFormat::default()
        };
        let count = text.chars().count();
        if let Some(link) = span.link {
            match links.last_mut() {
                Some((last, index)) if *index == link && last.end == chars => last.end += count,
                _ => links.push((chars..chars + count, link)),
            }
        }
        chars += count;
        // 段首縮排放在一段空字串前面：後面是文字就會併成一段，是圖片就留著（圖片的寬度也是用段前縮排留的）
        if first && style.leading > 0.0 {
            job.append("", style.leading, format.clone());
        }
        first = false;
        let mut done = range.start;
        while let Some((at, picture)) = images.next_if(|(at, _)| *at < range.end) {
            if done < at {
                job.append(&inline.text[done..at], 0.0, format.clone());
            }
            crate::wrap::append_object(&mut job, picture.size.x, style.size);
            done = at + OBJECT.len_utf8();
        }
        if done < range.end {
            job.append(&inline.text[done..range.end], 0.0, format);
        }
    }
    if first {
        // 空段落：放一個空字串撐出一行高
        let format = TextFormat {
            font_id: FontId::proportional(style.size),
            color: style.color,
            ..TextFormat::default()
        };
        job.append("", style.leading, format);
    }
    (job, links)
}

/// 圖片路徑：相對路徑以文件資料夾為基準，絕對路徑只認 `file:///`。其他一律不載入（顯示破圖替代框）：
/// 遠端、`data:`、SVG，還有直接寫磁碟機的 `D:\…`、`D:/…` 和 `/…`、`\\主機\…`（原版也載不到：
/// Qt 把 `D:` 當成網址的協定）。
pub fn resolve_image(src: &str, base_dir: Option<&Path>) -> Option<PathBuf> {
    let lower = src.to_ascii_lowercase();
    let (raw, absolute) = match lower.strip_prefix("file:///") {
        Some(rest) => (&src[src.len() - rest.len()..], true),
        None if lower.contains("://") || lower.starts_with("data:") => return None,
        None => (src, false),
    };
    let raw = raw.split(['?', '#']).next().unwrap_or(raw);
    let path = PathBuf::from(crate::links::percent_decode(raw).replace('/', "\\"));
    if path
        .extension()
        .is_some_and(|e| e.eq_ignore_ascii_case("svg"))
    {
        return None;
    }
    let path = match (
        absolute,
        path.has_root() || matches!(path.components().next(), Some(Component::Prefix(_))),
    ) {
        (true, _) => path,
        (false, true) => return None,
        (false, false) => base_dir?.join(path),
    };
    Some(crate::tabs::normalize(&path))
}

/// 字元範圍 `[start, end)` 在 galley 裡占的矩形（跨行時每行一塊；galley 座標）。
pub fn range_rects(galley: &Galley, start: usize, end: usize) -> Vec<Rect> {
    let rects = row_rects(galley, start, end);
    rects.into_iter().map(|(_, rect)| rect).collect()
}

/// 同 `range_rects`，連同每一塊在第幾行。
fn row_rects(galley: &Galley, start: usize, end: usize) -> Vec<(usize, Rect)> {
    let mut rects = Vec::new();
    let mut row_start = 0;
    for (index, row) in galley.rows.iter().enumerate() {
        let count = row.glyphs.len();
        let row_end = row_start + count;
        let (s, e) = (start.max(row_start), end.min(row_end));
        if s < e {
            let x0 = row.pos.x + row.x_offset(CharIndex(s - row_start));
            let x1 = row.pos.x + row.x_offset(CharIndex(e - row_start));
            let rect = Rect::from_min_max(pos2(x0, row.min_y()), pos2(x1, row.max_y()));
            rects.push((index, rect));
        }
        row_start = row_end + usize::from(row.ends_with_newline);
        if row_start >= end {
            break;
        }
    }
    rects
}

/// 替幾段字元範圍塗上底色（搜尋高亮），畫在字的後面、行內程式碼的底色前面。
///
/// 行內程式碼的底色在 galley 自己的網格裡，先畫在 galley 底下的東西會被它蓋住，
/// 所以要插進網格：底色之後、字形之前，和 egui 畫選取反白的位置一樣。
pub fn mark_ranges(
    galley: &mut Arc<Galley>,
    marks: impl IntoIterator<Item = (Range<usize>, Color32)>,
) {
    let mut by_row: BTreeMap<usize, Vec<(Rect, Color32)>> = BTreeMap::new();
    for (range, color) in marks {
        for (row, rect) in row_rects(galley, range.start, range.end) {
            by_row.entry(row).or_default().push((rect, color));
        }
    }
    if by_row.is_empty() {
        return;
    }
    let galley = Arc::make_mut(galley);
    for (index, rects) in by_row {
        let placed = &mut galley.rows[index];
        let origin = placed.pos.to_vec2();
        let visuals = &mut Arc::make_mut(&mut placed.row).visuals;
        let old_len = visuals.mesh.indices.len();
        for (rect, color) in rects {
            visuals
                .mesh
                .add_colored_rect(rect.translate(-origin), color);
        }
        let added = visuals.mesh.indices.len() - old_len;
        visuals.mesh.indices[visuals.glyph_index_start..].rotate_right(added);
        // 選取反白插在這個位置：往後移，反白才會疊在這些底色上面
        visuals.glyph_index_start += added;
        visuals.mesh_bounds = visuals.mesh.calc_bounds();
    }
}

/// 指標底下的字元（galley 座標）；不在任何字上回 `None`。
/// 字的位置會對齊裝置像素，字和字之間可能多出半點的縫，縫算在前一個字裡（不然連結中間會點不到）。
pub fn char_at(galley: &Galley, pos: Pos2) -> Option<usize> {
    let mut row_start = 0;
    for row in &galley.rows {
        if pos.y >= row.min_y() && pos.y < row.max_y() {
            let x = pos.x - row.pos.x;
            let glyphs = &row.glyphs;
            return (0..glyphs.len())
                .find(|&i| {
                    let left = glyphs[i].pos.x;
                    let next = glyphs.get(i + 1).map_or(left, |g| g.pos.x);
                    x >= left && x < next.max(left + glyphs[i].advance_width)
                })
                .map(|i| row_start + i);
        }
        row_start += row.glyphs.len() + usize::from(row.ends_with_newline);
    }
    None
}

/// 程式碼區塊每一行的排版工作。`spans` 是整塊（各行用換行接起來）的顏色，沒有就整塊用 `plain`。
fn code_jobs(
    lines: &[String],
    spans: Option<&Spans>,
    plain: &TextFormat,
    wrap: f32,
) -> Vec<LayoutJob> {
    let mut spans = spans.map_or(&[][..], Vec::as_slice);
    let mut start = 0;
    let mut jobs = Vec::with_capacity(lines.len());
    for line in lines {
        let mut job = LayoutJob::default();
        job.wrap.max_width = wrap;
        let end = start + line.len();
        let mut at = start;
        while let Some((range, token)) = spans.first() {
            let piece_end = range.end.min(end);
            if piece_end > at {
                let format = TextFormat {
                    color: token.color,
                    italics: token.italic,
                    ..plain.clone()
                };
                job.append(&line[at - start..piece_end - start], 0.0, format);
                at = piece_end;
            }
            if range.end > end {
                break; // 這一段還沒完，下一行接著用
            }
            spans = &spans[1..];
        }
        if at < end || line.is_empty() {
            job.append(&line[at - start..], 0.0, plain.clone());
        }
        jobs.push(job);
        start = end + 1;
    }
    jobs
}

#[cfg(test)]
mod tests {
    use super::*;

    use eframe::egui;

    use crate::markdown::parse;

    fn flat(text: &str) -> Flat {
        Flat::new(parse(text))
    }

    #[test]
    fn code_highlighting_is_computed_once_per_theme() {
        let flat = flat("```rust\nfn main() {}\n```");
        let lines = ["fn main() {}".to_owned()];
        assert!(flat.colors_ready(0, true).is_none(), "還沒算");
        let dark = flat.colors(0, "rust", &lines, true).expect("rust 有語法");
        let again = flat.colors(0, "rust", &lines, true).expect("快取");
        assert!(Arc::ptr_eq(&dark, &again), "同一個區塊、同一個主題不重算");
        let light = flat.colors(0, "rust", &lines, false).expect("淺色");
        assert!(!Arc::ptr_eq(&dark, &light), "兩種主題各一份");
        assert!(flat.colors(7, "沒有這種語言", &lines, true).is_none());
        assert!(
            matches!(flat.colors_ready(7, true), Some(None)),
            "不認得的語言也記下來，不必再等"
        );
    }

    #[test]
    fn code_lines_take_their_part_of_the_colors() {
        let token = |n: u8| highlight::Token {
            color: Color32::from_gray(n),
            italic: n == 2,
        };
        let lines = [
            "ab".to_owned(),
            String::new(),
            "cde".to_owned(),
            "f".to_owned(),
        ];
        // 整塊是 "ab\n\ncde\nf"：第二段從 b 跨過空行到 c，最後的 f 沒有顏色
        let spans = vec![(0..1, token(1)), (1..5, token(2)), (5..8, token(3))];
        let plain = TextFormat {
            color: Color32::from_gray(9),
            ..TextFormat::default()
        };
        let got: Vec<Vec<(String, u8, bool)>> = code_jobs(&lines, Some(&spans), &plain, 100.0)
            .iter()
            .map(|job| {
                job.sections
                    .iter()
                    .map(|s| {
                        (
                            job.text[s.byte_range.start.0..s.byte_range.end.0].to_owned(),
                            s.format.color.r(),
                            s.format.italics,
                        )
                    })
                    .collect()
            })
            .collect();
        let piece = |text: &str, color, italic| (text.to_owned(), color, italic);
        assert_eq!(
            got,
            [
                vec![piece("a", 1, false), piece("b", 2, true)],
                vec![piece("", 9, false)],
                vec![piece("c", 2, true), piece("de", 3, false)],
                vec![piece("f", 9, false)],
            ]
        );
    }

    #[test]
    fn every_point_inside_a_line_belongs_to_a_character() {
        let ctx = egui::Context::default();
        ctx.set_fonts(crate::fonts::definitions());
        let mut input = egui::RawInput::default();
        let root = input.viewports.entry(egui::ViewportId::ROOT).or_default();
        root.native_pixels_per_point = Some(1.5);
        let mut galley = None;
        let mut output = ctx.run_ui(input, |ui| {
            let mut job = LayoutJob::default();
            job.append(
                "網站與字 link",
                0.0,
                TextFormat::simple(FontId::proportional(14.67), Color32::WHITE),
            );
            galley = Some(ui.fonts_mut(|f| f.layout_job(job)));
        });
        output.textures_delta.clear();
        let galley = galley.unwrap();
        let row = &galley.rows[0];
        let (first, last) = (&row.glyphs[0], &row.glyphs[row.glyphs.len() - 1]);
        let y = row.min_y() + 1.0;
        let right = last.pos.x + last.advance_width;
        let mut seen = Vec::new();
        let mut x = first.pos.x;
        while x < right {
            let at = char_at(&galley, pos2(row.pos.x + x, y));
            seen.push(at.unwrap_or_else(|| panic!("x={x} 不在任何字上")));
            x += 0.05;
        }
        assert!(seen.is_sorted(), "由左到右");
        seen.dedup();
        assert_eq!(seen, (0..row.glyphs.len()).collect::<Vec<_>>());
        assert_eq!(char_at(&galley, pos2(row.pos.x + right + 0.1, y)), None);
        assert_eq!(
            char_at(&galley, pos2(row.pos.x + first.pos.x - 0.1, y)),
            None
        );
    }

    #[test]
    fn marks_land_on_their_characters_in_every_row() {
        let ctx = egui::Context::default();
        ctx.set_fonts(crate::fonts::definitions());
        let mut galley = None;
        let mut output = ctx.run_ui(egui::RawInput::default(), |ui| {
            let mut job = LayoutJob::default();
            job.wrap.max_width = 60.0;
            let format = TextFormat::simple(FontId::proportional(14.67), Color32::WHITE);
            job.append("一二三四五六七八九十", 0.0, format);
            galley = Some(ui.fonts_mut(|f| f.layout_job(job)));
        });
        output.textures_delta.clear();
        let plain = galley.unwrap();
        assert!(plain.rows.len() >= 3);
        let mut marked = Arc::clone(&plain);
        mark_ranges(&mut marked, [(2..9, Color32::RED)]);

        let mut got = Vec::new();
        for row in &marked.rows {
            let mesh = &row.visuals.mesh;
            for quad in mesh.indices.chunks(6) {
                if mesh.vertices[quad[0] as usize].color == Color32::RED {
                    let corners = quad.iter().map(|&i| mesh.vertices[i as usize].pos);
                    let corners: Vec<Pos2> = corners.collect();
                    let rect = Rect::from_points(&corners);
                    assert!(row.visuals.mesh_bounds.contains_rect(rect));
                    got.push(rect.translate(row.pos.to_vec2()));
                }
            }
        }
        assert_eq!(got, range_rects(&plain, 2, 9));
        assert!(got.len() >= 3, "跨行時每行一塊：{got:?}");
    }

    #[test]
    fn images_snap_to_device_pixels_like_qt() {
        // 150% 縮放：15 → 22.5 個裝置像素，取偶數成 22，排成 14.67 再捨去成 14
        assert_eq!(qt_image_extent(15.0, 1.5), 14.0);
        // 破圖替代框 63 → 94.5 → 94 → 62
        assert_eq!(qt_image_extent(63.0, 1.5), 62.0);
        assert_eq!(qt_image_extent(64.0, 1.5), 64.0);
        assert_eq!(qt_image_extent(15.0, 1.0), 15.0);
    }

    #[test]
    fn text_items_split_by_format_and_script() {
        let mut job = LayoutJob::default();
        job.append("「中文，abc", 0.0, TextFormat::default());
        job.append(
            "（x）",
            0.0,
            TextFormat {
                italics: true,
                ..TextFormat::default()
            },
        );
        let ids: Vec<u32> = text_items(&job).into_iter().map(|(id, _)| id).collect();
        // 段首的「歸後面的漢字，「，」跟著前面的漢字；換了樣式段一定開新的一塊
        assert_eq!(ids, [0, 0, 0, 0, 1, 1, 1, 2, 2, 2]);
    }

    /// 欄寬分配的實測（原版 Qt，970px 寬的視窗、表格可用 908px）。
    #[test]
    fn column_widths_match_qt() {
        // 三欄都很長：平均分
        assert_eq!(
            column_widths(&[44.0; 3], &[929.0; 3], 908.0),
            [303.0, 302.0, 303.0]
        );
        // 中間那欄放得下：它省下的寬度全給右邊的欄，左邊的不拿
        assert_eq!(
            column_widths(&[44.0; 3], &[929.0, 179.0, 929.0], 908.0),
            [303.0, 179.0, 426.0]
        );
        // 最右邊那欄放得下：省下的寬度下一輪再分給左邊兩欄
        assert_eq!(
            column_widths(&[44.0; 3], &[929.0, 929.0, 179.0], 908.0),
            [364.0, 365.0, 179.0]
        );
        // 多輪分配：每輪第一欄拿 1/4、第三欄拿剩下的一半
        assert_eq!(
            column_widths(&[44.0; 4], &[929.0, 179.0, 344.0, 179.0], 908.0),
            [256.0, 179.0, 294.0, 179.0]
        );
        // 最小寬度不同時，多出的寬度從最小寬度往上加（docs/04 的表格在 16pt：「——」比漢字寬，
        // 51.67 進位成 52）
        assert_eq!(
            column_widths(&[50.0, 50.0, 51.671875], &[351.75, 281.0, 612.45], 908.0),
            [302.0, 281.0, 325.0]
        );
        // README 的表格在 16pt：W 的 21.08 讓第一欄最小寬度進位成 51，分到 453.5、四捨五入成 454
        assert_eq!(
            column_widths(&[50.078125, 51.671875], &[617.0, 900.0], 908.0),
            [454.0, 454.0]
        );
        assert_eq!(
            column_widths(&[50.0, 51.671875], &[617.0, 900.0], 908.0),
            [453.0, 455.0]
        );
        // 全部放得下：表格只有自然寬度那麼寬
        assert_eq!(
            column_widths(&[44.0; 2], &[100.0, 200.0], 908.0),
            [100.0, 200.0]
        );
    }

    #[test]
    fn units_follow_document_order() {
        let f = flat(
            "# 標題\n\n段落 **粗**\n\n```\na\nb\n```\n\n| h1 | h2 |\n|---|---|\n| c | d |\n\n- 項目\n",
        );
        assert_eq!(
            f.units,
            ["標題", "段落 粗", "a", "b", "h1", "h2", "c", "d", "項目"]
        );
    }

    #[test]
    fn image_paths_resolve_relative_and_skip_remote() {
        let base = Path::new(r"D:\docs");
        assert_eq!(
            resolve_image("img/a%20b.png", Some(base)),
            Some(PathBuf::from(r"D:\docs\img\a b.png"))
        );
        assert_eq!(
            resolve_image("../x.jpg", Some(base)),
            Some(PathBuf::from(r"D:\x.jpg"))
        );
        assert_eq!(resolve_image("https://example.com/a.png", Some(base)), None);
        assert_eq!(resolve_image("pic.SVG", Some(base)), None);
        assert_eq!(resolve_image("a.png", None), None);
        assert_eq!(
            resolve_image("file:///C:/a.png", None),
            Some(PathBuf::from(r"C:\a.png"))
        );
        // 直接寫絕對路徑的，原版載不到
        for src in [
            r"C:\a.png",
            "C:/a.png",
            "c:/a.png",
            "/a.png",
            r"\\host\share\a.png",
            "file://C:/a.png",
        ] {
            assert_eq!(resolve_image(src, Some(base)), None, "{src}");
        }
    }
}
