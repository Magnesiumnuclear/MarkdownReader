//! 主視窗（對應 `viewer.py` 的核心子集）：分頁列、閱讀區、搜尋列、狀態列、快捷鍵、拖放、
//! 外部轉交開檔、檔案監看。規則都在純邏輯模組裡（tabs、search、links、watch、ipc），
//! 這裡負責接線與畫面。

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::mpsc::{Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use eframe::egui::{
    self, Align2, Color32, CornerRadius, CursorIcon, FontId, Id, Key, KeyboardShortcut, Modifiers,
    Order, Pos2, Rect, Sense, Stroke, StrokeKind, TextureHandle, TextureOptions, UiBuilder, Vec2,
    ViewportCommand, ViewportId, WidgetText, pos2, vec2,
};

mod multi;
mod pasted;
mod tabdrag;

pub use multi::Shell;

use crate::config;
use crate::document::{self, DocumentError, DocumentMeta};
use crate::icons;
use crate::ipc::{BurstRouter, Route};
use crate::layout::{self, Env, Flat, Layout, Paint};
use crate::link_dialog;
use crate::links::{self, LinkAction, RealFs};
use crate::markdown;
use crate::pages;
use crate::search::{self, FindState, Position};
use crate::settings::{self, Prefs, Settings, ThemeMode};
use crate::settings_panel::{self, Change, Switch};
use crate::tabs::{self, Closed, ClosedTab, ClosedTabs, OpenStep, Spot, Visit, Visits};
use crate::theme::{self, Palette, Theme};
use crate::title_bar::{self, TitleAction, TitleBar, TitleState};
use crate::watch::{self, Stamp, Watcher};
use crate::win32::{self, Capture, Grip};

/// 背景執行緒送進主執行緒的事件。
pub enum Incoming {
    /// 單一實例轉交來的路徑（空字串＝只把視窗叫到前面）。
    Open(String),
    /// 檔案監看：有檔案變了（已去抖）。
    FilesChanged,
    /// 開檔對話框的結果（哪個視窗問的、選了什麼）。
    Picked(u64, Option<PathBuf>),
    /// 存檔對話框的結果（哪個視窗問的、存到哪裡；取消是 `None`）。
    SavePicked(u64, Option<PathBuf>),
    /// 背景解好的圖片（`None`＝解不開）。帶著請求當時的世代，清過快取之後才到的舊結果不收。
    Image(PathBuf, u64, Option<egui::ColorImage>),
}

/// 啟動參數（main.rs 準備好交進來）。
pub struct Startup {
    pub paths: Vec<PathBuf>,
    pub settings: Settings,
    pub inbox: Receiver<Incoming>,
    pub sender: Sender<Incoming>,
    /// 單一實例的管道伺服器（開不起來時是 `None`）。
    pub server: Option<crate::ipc::Server>,
}

const TAB_HEIGHT: f32 = 34.0;
const TAB_MIN_WIDTH: f32 = 92.0;
const TAB_MAX_WIDTH: f32 = 190.0;
const TAB_LABEL_WIDTH: f32 = 130.0;
const NEW_TAB_WIDTH: f32 = 30.0;
const STATUS_SEPARATOR: &str = "\u{3000}·\u{3000}";
const FIND_BAR_WIDTH: f32 = 520.0;
/// 第一幀與之後每幀的排版時間預算。
const FIRST_BUDGET: Duration = Duration::from_millis(40);
const FRAME_BUDGET: Duration = Duration::from_millis(10);
/// 視窗縮放停手多久才重排（排版很快的文件不等）。
const RESIZE_SETTLE: Duration = Duration::from_millis(180);
const QUICK_LAYOUT: Duration = Duration::from_millis(30);

#[derive(Debug, Clone, PartialEq)]
enum Content {
    /// 延後分頁：切過去才讀檔。
    Unloaded,
    Welcome,
    Error(DocumentError),
    Doc(DocumentMeta),
}

#[derive(Debug, Clone, Copy, PartialEq)]
struct LayoutKey {
    width: f32,
    viewport_width: f32,
    font_pt: f32,
    line_height: u32,
    theme: Theme,
    /// 螢幕縮放比例：核取方塊、破圖框的大小跟著它進位，排好的文字也只能畫在同一個比例的字型貼圖上
    pixels_per_point: f32,
}

impl LayoutKey {
    fn same_except_width(&self, other: &Self) -> bool {
        self.font_pt == other.font_pt
            && self.line_height == other.line_height
            && self.theme == other.theme
            && self.pixels_per_point == other.pixels_per_point
    }
}

struct Tab {
    id: u64,
    path: Option<PathBuf>,
    /// 貼上的 Markdown 原文（這個分頁沒有檔案）。存成檔案之後就是一般的分頁，這裡清掉。
    pasted: Option<String>,
    content: Content,
    /// 檔案監看用的戳記（最後一次成功讀到時）。
    stamp: Option<Stamp>,
    retry_stamp: Option<Stamp>,
    missing: bool,
    /// 背景分頁的檔案變了：切過去時重讀。
    stale: bool,
    /// 大檔已經先顯示過「正在載入」，這一幀可以讀了。
    busy_shown: bool,
    /// 程式碼先畫沒上色的，在背景上色。只用在新開的文件：重載、換主題時先變成沒上色再變回來會閃一下。
    color_later: bool,
    flat: Arc<Flat>,
    layout: Option<Layout>,
    key: Option<LayoutKey>,
    layout_cost: Duration,
    scroll: f32,
    set_scroll: Option<f32>,
    /// 排完之後要捲到的地方。
    pending_spot: Option<Spot>,
    pending_anchor: Option<String>,
    /// 閱讀區的「游標」：搜尋從這裡往後找第一筆。
    cursor: Position,
}

impl Tab {
    fn new(id: u64, path: Option<PathBuf>, content: Content, flat: Flat) -> Self {
        Self {
            id,
            path,
            pasted: None,
            content,
            stamp: None,
            retry_stamp: None,
            missing: false,
            stale: false,
            busy_shown: false,
            color_later: false,
            flat: Arc::new(flat),
            layout: None,
            key: None,
            layout_cost: Duration::ZERO,
            scroll: 0.0,
            set_scroll: None,
            pending_spot: None,
            pending_anchor: None,
            cursor: Position::default(),
        }
    }

    fn needs_load(&self) -> bool {
        self.content == Content::Unloaded || self.stale
    }

    fn display_name(&self) -> String {
        match (&self.path, &self.pasted) {
            (Some(path), _) => tabs::display_name(path),
            (None, Some(_)) => tabs::PASTED_NAME.to_owned(),
            (None, None) => "新分頁".to_owned(),
        }
    }

    /// 視窗標題和標題列上的名稱；歡迎頁和還沒有內容的新分頁沒有。
    fn title_name(&self) -> Option<String> {
        match (&self.content, &self.path, &self.pasted) {
            (Content::Welcome, ..) | (_, None, None) => None,
            (_, Some(path), _) => Some(tabs::display_name(path)),
            (_, None, Some(_)) => Some(tabs::PASTED_NAME.to_owned()),
        }
    }

    /// 關掉之前要先問存檔（見 `tabs::needs_save`）。
    fn needs_save(&self) -> bool {
        tabs::needs_save(self.pasted.as_deref())
    }

    fn base_dir(&self) -> Option<PathBuf> {
        self.path
            .as_deref()
            .and_then(Path::parent)
            .map(Path::to_path_buf)
    }

    fn max_scroll(&self, view_h: f32) -> f32 {
        self.layout
            .as_ref()
            .map_or(0.0, |l| (l.height() - view_h).max(0.0))
    }

    fn scroll_ratio(&self, view_h: f32) -> f32 {
        tabs::scroll_ratio(self.scroll, self.max_scroll(view_h))
    }

    fn set_content(&mut self, content: Content, flat: Flat) {
        self.content = content;
        self.flat = Arc::new(flat);
        self.layout = None;
        self.key = None;
        self.cursor = Position::default();
    }
}

#[derive(Default)]
enum Texture {
    #[default]
    NotRequested,
    Loading,
    Ready(TextureHandle),
    Failed,
}

#[derive(Default)]
struct ImageEntry {
    size: Option<Option<(u32, u32)>>,
    texture: Texture,
}

struct FindUi {
    visible: bool,
    state: FindState,
    text: String,
    focus: bool,
    select_all: bool,
    /// 上一幀搜尋列在畫面上的位置（讓位計算用）。
    bar_rect: Option<Rect>,
}

impl FindUi {
    fn new(options: search::SearchOptions) -> Self {
        Self {
            visible: false,
            state: FindState::new(options),
            text: String::new(),
            focus: false,
            select_all: false,
            bar_rect: None,
        }
    }
}

/// 接住「選取的文字已定案」的輸出（Ctrl+F 帶入選取字詞用）。
struct SelectionTap(Arc<Mutex<String>>);

impl egui::plugin::Plugin for SelectionTap {
    fn debug_name(&self) -> &'static str {
        "readmd-selection"
    }

    fn output_hook(&mut self, _ctx: &egui::Context, output: &mut egui::FullOutput) {
        for command in &output.platform_output.commands {
            if let egui::OutputCommand::TextSelectionSettled(text) = command
                && let Ok(mut slot) = self.0.lock()
            {
                slot.clone_from(text);
            }
        }
    }
}

/// 一個視窗自己的狀態。
///
/// 主程式手上隨時有一個「正在處理的視窗」（`ReadmdApp::win`），其餘的放在 `ReadmdApp::others`。
/// 輪到哪個視窗畫、或要對哪個視窗做事，就先把它換進來（`ReadmdApp::switch_to`），
/// 之後的程式一律對 `self.win` 動手，不必知道現在是第幾個視窗。
struct Win {
    /// 視窗編號（第一個是 1）。
    id: u64,
    viewport: ViewportId,
    /// 第一個視窗以外的視窗：建立時交給框架的設定。每一幀都要原樣再交一次（改了框架會照著去搬視窗）。
    builder: Option<egui::ViewportBuilder>,
    /// 還沒找到視窗代碼時暫時用的標題（見 `win32::find_own_window`）。
    probe_title: Option<String>,
    /// 新視窗要出現的位置（螢幕上的實體像素）。視窗先建在螢幕外，畫好第一幀才搬過去，不會閃一下空白。
    place: Option<(i32, i32)>,
    /// 這個視窗畫過幾幀。
    frames: u32,
    tabs: Vec<Tab>,
    active: usize,
    closed: ClosedTabs,
    /// 點連結之前在哪裡（「返回」用）。
    visits: Visits,
    find: FindUi,
    /// 設定面板開著：蓋住標題列以下的全部。
    settings_open: bool,
    /// 正在問要不要開的外部連結。
    confirm_link: Option<String>,
    /// 正在問要不要存的貼上分頁。
    ask: Option<pasted::SaveAsk>,
    /// 要告訴使用者的事（標題、內容），按了確定才消失。
    notice: Option<(String, String)>,
    /// 視窗真的已經從錄影、截圖裡消失（不是只有設定開著）。
    capture_hidden: bool,
    /// 這個視窗釘在最上層。
    pinned: bool,
    /// 一次性的狀態列訊息（直到下一次切換、開檔、重載）。
    status_message: Option<String>,
    hover_link: Option<String>,
    /// 上一幀閱讀區的可視範圍（螢幕座標）。
    view_rect: Rect,
    width_changed_at: Option<Instant>,
    geometry: Option<[f32; 4]>,
    maximized: bool,
    title: String,
    title_bar: TitleBar,
    hwnd: Option<u64>,
    /// 閱讀區的捲軸在畫面上的範圍（文件比視窗長時才有）；視窗邊緣的縮放感應區要讓開它。
    scrollbar: Option<Rect>,
    /// 下一次排版完成後跳到目前命中。
    goto_current: bool,
    last_view_width: f32,
    last_active_id: u64,
    /// 上一幀分頁列在視窗裡的位置（別的視窗拖分頁過來時用）。
    bar: Option<tabdrag::BarShape>,
    /// 正在從這個視窗拖出去的分頁。
    drag: Option<tabdrag::TabDrag>,
    /// 別的視窗正拖著分頁停在這個視窗的分頁列上：放開會插在第幾個分頁之前。
    insert_marker: Option<usize>,
}

impl Win {
    fn new(id: u64, viewport: ViewportId, find: search::SearchOptions, pinned: bool) -> Self {
        Self {
            id,
            viewport,
            builder: None,
            probe_title: None,
            place: None,
            frames: 0,
            tabs: Vec::new(),
            active: 0,
            closed: ClosedTabs::default(),
            visits: Visits::default(),
            find: FindUi::new(find),
            settings_open: false,
            confirm_link: None,
            ask: None,
            notice: None,
            capture_hidden: false,
            pinned,
            status_message: None,
            hover_link: None,
            view_rect: Rect::from_min_size(Pos2::ZERO, vec2(900.0, 600.0)),
            width_changed_at: None,
            geometry: None,
            maximized: false,
            title: String::new(),
            title_bar: TitleBar::default(),
            hwnd: None,
            scrollbar: None,
            goto_current: false,
            last_view_width: 0.0,
            last_active_id: 0,
            bar: None,
            drag: None,
            insert_marker: None,
        }
    }
}

/// 第一個視窗的編號。
const FIRST_WINDOW: u64 = 1;

pub struct ReadmdApp {
    settings: Settings,
    /// 設定是整個程式共用的：在一個視窗改了主題、字級，所有視窗一起變。
    prefs: Prefs,
    theme: Theme,
    /// 正在處理的視窗。
    win: Win,
    /// 其餘的視窗。
    others: Vec<Win>,
    next_id: u64,
    next_window: u64,
    /// 最後用過的視窗：從外面轉交來的檔案開在這裡。
    last_active: u64,
    /// 這一批連續轉交來的檔案開在哪個視窗。
    burst_target: u64,
    /// 最後一個視窗關了，程式正要結束。
    quitting: bool,
    /// 放開拖曳的分頁之後要做的事（分頁編號、做什麼）；等這個視窗這一幀畫完才做。
    pending_drop: Option<(u64, tabdrag::Landing)>,
    inbox: Receiver<Incoming>,
    sender: Sender<Incoming>,
    server: Option<crate::ipc::Server>,
    burst: BurstRouter,
    watcher: Option<Watcher>,
    watch_retry_at: Option<Instant>,
    images: HashMap<PathBuf, ImageEntry>,
    /// 圖片快取的世代：每清一次快取加一（見 `Incoming::Image`）。
    image_epoch: u64,
    selection: Arc<Mutex<String>>,
    /// 上一幀結束時字型貼圖的用量（見 `window_ui` 開頭）。
    atlas_fill: f32,
}

impl ReadmdApp {
    pub fn new(cc: &eframe::CreationContext<'_>, startup: Startup) -> Self {
        let ctx = &cc.egui_ctx;
        ctx.set_fonts(crate::fonts::definitions());
        ctx.options_mut(|o| o.zoom_with_keyboard = false);
        let selection = Arc::new(Mutex::new(String::new()));
        ctx.add_plugin(SelectionTap(Arc::clone(&selection)));

        let Startup {
            paths,
            settings,
            inbox,
            sender,
            server,
        } = startup;
        let prefs = Prefs::read(&settings);
        let theme = theme::resolve(prefs.theme_mode, theme::system_theme());
        apply_style(ctx, theme, prefs.theme_mode == ThemeMode::System);

        let watcher = prefs.auto_reload.then(|| start_watcher(ctx, &sender));

        // Windows 上視窗的識別碼就是 HWND
        let hwnd = cc.winit_window().map(|window| u64::from(window.id()));
        let mut win = Win::new(
            FIRST_WINDOW,
            ViewportId::ROOT,
            prefs.find,
            prefs.always_on_top,
        );
        win.hwnd = hwnd;
        let mut app = Self {
            settings,
            prefs,
            theme,
            win,
            others: Vec::new(),
            next_id: 0,
            next_window: FIRST_WINDOW,
            last_active: FIRST_WINDOW,
            burst_target: FIRST_WINDOW,
            quitting: false,
            pending_drop: None,
            inbox,
            server,
            sender,
            burst: BurstRouter::default(),
            watcher,
            watch_retry_at: None,
            images: HashMap::new(),
            image_epoch: 0,
            selection,
            atlas_fill: 0.0,
        };
        if let Some(hwnd) = hwnd {
            win32::round_window(hwnd);
        }
        app.open_initial_tabs(paths);
        // 視窗這時還沒顯示，錄影不會錄到一瞬間
        if app.prefs.exclude_from_capture {
            let (hidden, message) = app.apply_capture(true);
            app.win.capture_hidden = hidden;
            if !hidden {
                app.win.status_message = Some(message.to_owned());
            }
        }
        app
    }

    // ------------------------------------------------------------ 分頁

    fn new_id(&mut self) -> u64 {
        self.next_id += 1;
        self.next_id
    }

    fn welcome_tab(&mut self) -> Tab {
        let id = self.new_id();
        Tab::new(id, None, Content::Welcome, Flat::new(pages::welcome()))
    }

    fn deferred_tab(&mut self, path: PathBuf) -> Tab {
        let id = self.new_id();
        Tab::new(id, Some(path), Content::Unloaded, Flat::default())
    }

    /// 啟動時開哪些分頁（`_open_initial_tabs`）。
    fn open_initial_tabs(&mut self, paths: Vec<PathBuf>) {
        let first = paths.first().cloned();
        if self.prefs.restore_tabs {
            let skip = first.as_deref().map(tabs::normcase);
            for saved in self.settings.get_list(settings::KEY_OPEN_TABS) {
                let path = PathBuf::from(&saved);
                if !path.is_file() || skip.as_deref() == Some(tabs::normcase(&path).as_str()) {
                    continue;
                }
                let tab = self.deferred_tab(path);
                self.win.tabs.push(tab);
            }
        }
        if let Some(first) = first {
            let tab = self.deferred_tab(tabs::abspath(&first));
            self.win.tabs.push(tab);
            self.win.active = self.win.tabs.len() - 1;
            self.burst.begin();
            self.open_paths(&paths[1..], false);
        } else if !self.win.tabs.is_empty() {
            let saved = self
                .settings
                .get(settings::KEY_ACTIVE_TAB)
                .and_then(|v| v.trim().parse::<usize>().ok());
            self.win.active = saved.unwrap_or(0).min(self.win.tabs.len() - 1);
        } else {
            let tab = self.welcome_tab();
            self.win.tabs.push(tab);
        }
        self.sync_watch();
    }

    fn index_of_path(&self, path: &Path) -> Option<usize> {
        let key = tabs::normcase(path);
        self.win
            .tabs
            .iter()
            .position(|t| t.path.as_deref().is_some_and(|p| tabs::normcase(p) == key))
    }

    /// 切到某個分頁（`activate_tab`）：搜尋列開著就關掉（命中是針對舊文件算的）。
    /// 設定面板也收起來，不然蓋住了，看起來像什麼都沒發生。
    fn activate(&mut self, index: usize) {
        self.win.settings_open = false;
        if index >= self.win.tabs.len() || index == self.win.active {
            return;
        }
        if self.win.find.visible {
            self.close_find();
        }
        self.win.active = index;
        self.win.status_message = None;
        self.win.hover_link = None;
    }

    /// 新增並切到這個分頁（`_add_tab(activate=True)`）：不關搜尋列，但命中改對新文件重算。
    fn add_and_activate(&mut self, tab: Tab) {
        self.win.settings_open = false;
        self.win.tabs.push(tab);
        self.win.active = self.win.tabs.len() - 1;
        self.win.status_message = None;
        self.win.hover_link = None;
        if self.win.find.visible {
            self.recompute_find(false);
        }
        self.sync_watch();
    }

    /// 開一個檔案（`open_path(new_tab=True)`）：已開著就切過去。
    fn open_path(&mut self, path: &Path, anchor: Option<String>) {
        let path = tabs::abspath(path);
        if let Some(index) = self.index_of_path(&path) {
            self.activate(index);
            if anchor.as_deref().is_some_and(|a| !a.is_empty()) {
                self.win.tabs[index].pending_anchor = anchor;
            }
            return;
        }
        let mut tab = self.deferred_tab(path);
        tab.pending_anchor = anchor.filter(|a| !a.is_empty());
        self.add_and_activate(tab);
    }

    /// 一次開多個檔案（`open_paths`）。
    fn open_paths(&mut self, paths: &[PathBuf], activate_first: bool) {
        let open: Vec<Option<PathBuf>> = self.win.tabs.iter().map(|t| t.path.clone()).collect();
        for step in tabs::plan_open(paths, &open, activate_first) {
            match step {
                OpenStep::Activate(index) => self.activate(index),
                OpenStep::OpenNow(path) => self.open_path(&path, None),
                OpenStep::AddDeferred(path) => {
                    let tab = self.deferred_tab(path);
                    self.win.tabs.push(tab);
                }
            }
        }
        self.sync_watch();
    }

    fn new_tab(&mut self) {
        let tab = self.welcome_tab();
        self.add_and_activate(tab);
    }

    /// 關分頁（`close_tab_at`）；只剩一個時關視窗。
    fn close_tab(&mut self, ctx: &egui::Context, index: usize) {
        if index >= self.win.tabs.len() {
            return;
        }
        if self.win.tabs.len() == 1 {
            self.send(ctx, ViewportCommand::Close);
            return;
        }
        // 拖曳要在詢問跳出來之前收掉（拖曳中用中鍵關被拖的分頁）
        self.cancel_drag(ctx);
        if self.win.tabs[index].needs_save() {
            let tab = self.win.tabs[index].id;
            self.start_ask(tab, pasted::Goal::CloseTab);
            return;
        }
        self.close_tab_now(ctx, index);
    }

    /// 真的關掉（要問的已經問過了）。記進「最近關閉」一定在詢問之後：
    /// 使用者按取消的話分頁留著，不能多記一筆。
    fn close_tab_now(&mut self, ctx: &egui::Context, index: usize) {
        if self.win.tabs.len() <= 1 {
            // 問的期間其他分頁都搬走了：關最後一個分頁就是關視窗，問過的不再問
            let answered = self.win.tabs.iter().map(|t| t.id).collect();
            self.close_window_asking(ctx, answered);
            return;
        }
        if self.win.find.visible {
            self.close_find();
        }
        let view_h = self.win.view_rect.height();
        let tab = self.win.tabs.remove(index);
        if let Some(what) = Closed::of(tab.path.as_deref(), tab.pasted.as_deref()) {
            self.win.closed.remember(ClosedTab {
                what,
                scroll: tab.scroll_ratio(view_h),
                index,
            });
        }
        self.win.active = tabs::active_after_close(index, self.win.active, self.win.tabs.len());
        self.win.status_message = None;
        self.win.hover_link = None;
        self.sync_watch();
    }

    /// Ctrl+Shift+T（`reopen_closed_tab`）：插回原位置並切過去，捲動比例還原。
    fn reopen_closed(&mut self) {
        let Some((entry, index)) = self.win.closed.reopen(self.win.tabs.len()) else {
            self.win.status_message = Some("沒有可重開的分頁".to_owned());
            return;
        };
        let mut tab = match entry.what {
            Closed::File(path) => self.deferred_tab(path),
            Closed::Pasted(text) => {
                let mut tab = self.welcome_tab();
                tab.set_pasted(&text);
                tab
            }
        };
        if entry.scroll > 0.0 {
            tab.pending_spot = Some(Spot::Ratio(entry.scroll));
        }
        self.win.tabs.insert(index, tab);
        if index <= self.win.active && self.win.tabs.len() > 1 {
            self.win.active += 1;
        }
        self.activate(index);
        self.sync_watch();
    }

    /// 點連結要離開這裡之前：記下目前的文件和捲動位置。
    fn remember_place(&mut self) {
        let tab = &self.win.tabs[self.win.active];
        let Some(path) = tab.path.clone() else {
            return;
        };
        let settled = tab.layout.as_ref().is_some_and(Layout::is_done);
        let max = tab.max_scroll(self.win.view_rect.height());
        let spot = Spot::new(tab.scroll, max, settled);
        self.win.visits.push(Visit { path, spot });
    }

    /// 回到點連結之前的地方（`go_back`）；那個分頁已經關掉就重開。
    fn go_back(&mut self) {
        let tab = &self.win.tabs[self.win.active];
        let max = tab.max_scroll(self.win.view_rect.height());
        let here = tab.layout.as_ref().and(tab.path.as_deref());
        let here = here.map(tabs::normcase);
        let Some(visit) = self.win.visits.back(|visit| {
            here.as_deref() == Some(tabs::normcase(&visit.path).as_str())
                && (visit.spot.resolve(max) - tab.scroll).abs() < 1.0
        }) else {
            return;
        };
        self.open_path(&visit.path, None);
        let tab = &mut self.win.tabs[self.win.active];
        tab.pending_anchor = None;
        tab.pending_spot = Some(visit.spot);
    }

    fn sync_watch(&mut self) {
        if let Some(watcher) = &self.watcher {
            let tabs = self.windows().flat_map(|w| &w.tabs);
            watcher.set_paths(tabs.filter_map(|t| t.path.clone()).collect());
        }
    }

    // ------------------------------------------------------------ 讀檔

    /// 讀檔並換掉分頁內容。回傳是否成功。
    fn load_tab(&mut self, index: usize) -> bool {
        let Some(path) = self.win.tabs[index].path.clone() else {
            return false;
        };
        // 戳記在讀檔之前取：讀完到記下戳記之間又被改寫的話，下一輪比對還看得出不同
        let stamp = watch::stamp(&path);
        let result = document::read_text_file(&path);
        self.apply_loaded(index, &path, stamp, result)
    }

    /// 把讀檔結果放進分頁（`stamp` 是讀檔前取的戳記）。
    fn apply_loaded(
        &mut self,
        index: usize,
        path: &Path,
        stamp: Option<watch::Stamp>,
        result: Result<document::LoadedDocument, document::DocumentError>,
    ) -> bool {
        let tab = &mut self.win.tabs[index];
        tab.busy_shown = false;
        tab.stale = false;
        match result {
            Ok(loaded) => {
                let mut doc = markdown::parse(&loaded.text);
                if loaded.meta.size_bytes > config::LARGE_FILE_BYTES {
                    pages::add_large_file_notice(&mut doc, &loaded.meta.size_text());
                }
                tab.stamp = stamp;
                tab.retry_stamp = None;
                tab.missing = false;
                tab.color_later = !matches!(tab.content, Content::Doc(_));
                tab.set_content(Content::Doc(loaded.meta), Flat::new(doc));
                true
            }
            Err(error) => {
                tab.stamp = None;
                let flat = Flat::new(pages::error(&error, path));
                tab.set_content(Content::Error(error), flat);
                false
            }
        }
    }

    /// 作用中分頁還沒讀就讀；大檔先顯示一幀「正在載入」。
    fn ensure_active_loaded(&mut self, ctx: &egui::Context) {
        let index = self.win.active;
        let Some(tab) = self.win.tabs.get_mut(index) else {
            return;
        };
        if !tab.needs_load() {
            return;
        }
        let big = tab
            .path
            .as_deref()
            .and_then(|p| std::fs::metadata(p).ok())
            .is_some_and(|m| m.len() >= config::BUSY_FEEDBACK_BYTES);
        if big && !tab.busy_shown {
            tab.busy_shown = true;
            ctx.set_cursor_icon(CursorIcon::Wait);
            ctx.request_repaint();
            return;
        }
        let was_stale = tab.stale;
        let ratio = was_stale.then(|| tab.scroll_ratio(self.win.view_rect.height()));
        self.load_tab(index);
        let tab = &mut self.win.tabs[index];
        if let Some(ratio) = ratio.filter(|r| *r > 0.0) {
            tab.pending_spot.get_or_insert(Spot::Ratio(ratio));
        }
        // 原版渲染完會重算搜尋並跳到第一筆；要還原捲動位置或跳到錨點的，那兩個後做、會蓋過跳轉
        if self.win.find.visible {
            tab.cursor = Position::default();
            let jump = tab.pending_spot.is_none() && tab.pending_anchor.is_none();
            self.recompute_find(jump);
        }
    }

    /// F5／Ctrl+R：只對有路徑的分頁。保留捲動比例。
    fn reload(&mut self) {
        let index = self.win.active;
        if self.win.tabs[index].path.is_none() {
            return;
        }
        let ratio = self.win.tabs[index].scroll_ratio(self.win.view_rect.height());
        self.win.status_message = None;
        self.load_tab(index);
        if ratio > 0.0 {
            self.win.tabs[index].pending_spot = Some(Spot::Ratio(ratio));
        }
        self.after_rerender();
        self.clear_images();
    }

    /// 重新渲染後：搜尋列開著就從文件開頭重算（原版 setHtml 會把游標折回 0）。
    fn after_rerender(&mut self) {
        if self.win.find.visible {
            self.win.tabs[self.win.active].cursor = Position::default();
            self.recompute_find(false);
        }
    }

    /// 主題、字級、行高是所有視窗共用的：改了之後每個視窗都重新渲染。
    fn after_rerender_all(&mut self) {
        self.each_window(Self::after_rerender);
    }

    /// 清掉圖片快取（圖檔可能也改了）；還在背景解的舊結果之後到也不收。
    fn clear_images(&mut self) {
        self.images.clear();
        self.image_epoch += 1;
    }

    /// 檔案監看（`_reload_changed_tabs`）：每個分頁各自判斷。
    fn check_changed_files(&mut self, now: Instant) {
        if !self.prefs.auto_reload {
            return;
        }
        let view_h = self.win.view_rect.height();
        let mut reloaded_active = false;
        for index in 0..self.win.tabs.len() {
            let active = index == self.win.active;
            let tab = &mut self.win.tabs[index];
            let Some(path) = tab.path.clone() else {
                continue;
            };
            if tab.content == Content::Unloaded {
                continue;
            }
            let current = watch::stamp(&path);
            match watch::decide(current, tab.stamp, tab.missing, active) {
                watch::Action::Nothing => {}
                watch::Action::MarkMissing => tab.missing = true,
                watch::Action::MarkStale => {
                    tab.missing = false;
                    tab.stale = true;
                    tab.stamp = current;
                }
                watch::Action::Reload => {
                    let ratio = tab.scroll_ratio(view_h);
                    match document::read_text_file(&path) {
                        Ok(loaded) => {
                            // 讀失敗就保留舊內容（下面），所以這裡用已經讀到的這份，不再讀第二次
                            self.apply_loaded(index, &path, current, Ok(loaded));
                            if ratio > 0.0 {
                                self.win.tabs[index].pending_spot = Some(Spot::Ratio(ratio));
                            }
                            reloaded_active = true;
                        }
                        Err(_) => {
                            if tab.retry_stamp != current {
                                tab.retry_stamp = current;
                                self.watch_retry_at = Some(now + config::WATCH_RETRY);
                            }
                        }
                    }
                }
            }
        }
        if reloaded_active {
            self.clear_images();
            self.after_rerender();
        }
    }

    // ------------------------------------------------------------ 外部事件

    fn drain_inbox(&mut self, ctx: &egui::Context) {
        while let Ok(message) = self.inbox.try_recv() {
            match message {
                Incoming::Open(path) => self.handle_external_open(ctx, &path),
                Incoming::FilesChanged => self.check_all_changed_files(ctx, Instant::now()),
                Incoming::Picked(window, Some(path)) => {
                    if self.switch_to(window) {
                        self.open_path(&path, None);
                        ctx.request_repaint_of(self.win.viewport);
                    }
                }
                Incoming::Picked(_, None) => {}
                Incoming::SavePicked(window, picked) => {
                    if self.switch_to(window) {
                        self.save_picked(ctx, picked);
                        ctx.request_repaint_of(self.win.viewport);
                    }
                }
                Incoming::Image(path, epoch, image) => {
                    if epoch != self.image_epoch {
                        continue; // 重載前就開始解的舊檔案
                    }
                    let entry = self.images.entry(path.clone()).or_default();
                    entry.texture = match image {
                        Some(image) => Texture::Ready(ctx.load_texture(
                            path.to_string_lossy(),
                            image,
                            TextureOptions::LINEAR,
                        )),
                        None => Texture::Failed,
                    };
                    self.repaint_all(ctx);
                }
            }
        }
    }

    /// 每個視窗的分頁都檢查一次有沒有變。
    fn check_all_changed_files(&mut self, ctx: &egui::Context, now: Instant) {
        self.each_window(|app| app.check_changed_files(now));
        self.repaint_all(ctx);
    }

    /// 單一實例轉交（`route_external_open`）：開在最後用過的視窗。同一批的後續檔案開成延後分頁，
    /// 其餘開新分頁並叫到前面。整批送到同一個視窗：中途切換視窗也不該把一次多選拆散。
    fn handle_external_open(&mut self, ctx: &egui::Context, path: &str) {
        let now = Instant::now();
        match self.burst.route(path, now) {
            Route::Foreground => {
                if !self.switch_to(self.last_active) {
                    self.last_active = self.win.id;
                }
                if !path.is_empty() {
                    self.open_path(Path::new(path), None);
                    // 讀檔排版在之後的幀；排好才開始算連發窗口（見 `BurstRouter`）
                    self.burst.begin();
                    self.burst_target = self.win.id;
                }
                self.send(ctx, ViewportCommand::Minimized(false));
                self.send(ctx, ViewportCommand::Focus);
            }
            Route::Background => {
                if !self.switch_to(self.burst_target) {
                    self.switch_to(self.last_active);
                }
                self.open_paths(&[PathBuf::from(path)], false);
                let viewport = self.win.viewport;
                let focused = ctx.input_for(viewport, |i| i.viewport().focused);
                if !focused.unwrap_or(true) {
                    self.send(ctx, ViewportCommand::Focus);
                }
                self.burst.handled(path, Instant::now());
            }
        }
        ctx.request_repaint_of(self.win.viewport);
    }

    fn handle_drops(&mut self, ctx: &egui::Context) {
        let dropped: Vec<PathBuf> = ctx.input(|i| {
            i.raw
                .dropped_files
                .iter()
                .map(|f| f.path().to_path_buf())
                .filter(|p| config::is_supported_suffix(p))
                .collect()
        });
        if !dropped.is_empty() {
            self.open_paths(&dropped, true);
        }
    }

    fn follow_system_theme(&mut self, ctx: &egui::Context) {
        if self.prefs.theme_mode != ThemeMode::System {
            return;
        }
        let reported = ctx.input(|i| i.raw.system_theme).map(|t| match t {
            egui::Theme::Dark => Theme::Dark,
            egui::Theme::Light => Theme::Light,
        });
        // 登錄檔優先：鎖定過深淺色再改回跟隨系統時，視窗系統回報的還是鎖定時的顏色
        let wanted = theme::resolve(ThemeMode::System, theme::system_theme().or(reported));
        if wanted != self.theme {
            self.set_theme(ctx, wanted);
        }
    }

    fn save_prefs(&mut self) {
        self.prefs.write(&mut self.settings);
        let _ = self.settings.save();
    }

    fn set_theme_mode(&mut self, ctx: &egui::Context, mode: ThemeMode) {
        self.prefs.theme_mode = mode;
        self.save_prefs();
        self.set_theme(ctx, theme::resolve(mode, theme::system_theme()));
    }

    fn set_theme(&mut self, ctx: &egui::Context, theme: Theme) {
        self.theme = theme;
        apply_style(ctx, theme, self.prefs.theme_mode == ThemeMode::System);
        self.after_rerender_all();
        self.repaint_all(ctx);
    }

    fn set_font(&mut self, pt: f32) {
        let pt = pt.clamp(config::MIN_FONT_PT, config::MAX_FONT_PT);
        if pt == self.prefs.font_pt {
            return;
        }
        self.prefs.font_pt = pt;
        self.save_prefs();
        self.after_rerender_all();
    }

    fn set_auto_reload(&mut self, ctx: &egui::Context, on: bool) {
        self.prefs.auto_reload = on;
        self.watcher = on.then(|| start_watcher(ctx, &self.sender));
        self.watch_retry_at = None;
        self.sync_watch();
    }

    fn set_restore_tabs(&mut self, on: bool) {
        self.prefs.restore_tabs = on;
        if !on {
            self.settings.remove(settings::KEY_OPEN_TABS);
            self.settings.remove(settings::KEY_ACTIVE_TAB);
        }
    }

    /// 釘選是每個視窗各自的；設定裡存的是最後一次改的值，新開的視窗照它。
    fn set_always_on_top(&mut self, ctx: &egui::Context, on: bool) {
        self.prefs.always_on_top = on;
        self.win.pinned = on;
        let level = if on {
            egui::WindowLevel::AlwaysOnTop
        } else {
            egui::WindowLevel::Normal
        };
        self.send(ctx, ViewportCommand::WindowLevel(level));
    }

    /// 讓錄影、截圖擷取不到視窗（或恢復），回傳（真的藏起來了嗎、要告訴使用者的話）。
    fn apply_capture(&self, hidden: bool) -> (bool, &'static str) {
        capture_of(&self.win, hidden)
    }

    /// 標題列的攝影機鈕：藏的是這個程式的**所有**視窗。開了卻沒生效時按鈕不亮、設定也不寫：
    /// 使用者正要開始錄影，以為藏起來了其實沒有，比按了沒反應更糟。
    fn toggle_capture(&mut self, ctx: &egui::Context) {
        let wanted = !self.win.capture_hidden;
        let (hidden, message) = self.apply_capture(wanted);
        self.win.capture_hidden = hidden;
        self.win.status_message = Some(message.to_owned());
        if hidden == wanted {
            self.prefs.exclude_from_capture = hidden;
            self.save_prefs();
            // 這個視窗生效了才推給其他視窗；每個視窗的按鈕照它自己實際的結果亮
            for other in &mut self.others {
                other.capture_hidden = capture_of(other, wanted).0;
            }
            self.repaint_all(ctx);
        }
    }

    // ------------------------------------------------------------ 設定面板

    fn toggle_settings(&mut self) {
        if !self.win.settings_open && self.win.find.visible {
            self.close_find();
        }
        self.win.settings_open = !self.win.settings_open;
        self.win.hover_link = None;
    }

    fn settings_panel(&mut self, ui: &mut egui::Ui) {
        let prefs = Prefs {
            always_on_top: self.win.pinned,
            ..self.prefs.clone()
        };
        let shown = settings_panel::show(ui, self.theme.palette(), &prefs);
        self.win.scrollbar = shown.scrollbar;
        if let Some(change) = shown.change {
            self.apply_change(ui.ctx(), change);
        }
    }

    fn apply_change(&mut self, ctx: &egui::Context, change: Change) {
        match change {
            Change::Close => self.win.settings_open = false,
            Change::Theme(mode) => self.set_theme_mode(ctx, mode),
            Change::FontStep(step) => self.set_font(self.prefs.font_pt + step),
            Change::LineHeight(percent) => {
                self.prefs.line_height_percent = percent;
                self.save_prefs();
                self.after_rerender_all();
            }
            Change::ContentWidth(width) => {
                self.prefs.content_width = width;
                self.save_prefs();
            }
            Change::Switch(switch, on) => {
                match switch {
                    Switch::AutoReload => self.set_auto_reload(ctx, on),
                    Switch::AlwaysOnTop => self.set_always_on_top(ctx, on),
                    Switch::StatusBar => self.prefs.status_visible = on,
                    Switch::ConfirmLinks => self.prefs.confirm_links = on,
                    Switch::RestoreTabs => self.set_restore_tabs(on),
                }
                self.save_prefs();
            }
            Change::Reset => self.reset_settings(ctx),
        }
    }

    /// 恢復預設值（`reset_settings`）。錄影排除不在面板上，照原版不動它，免得正在錄影時突然現形。
    fn reset_settings(&mut self, ctx: &egui::Context) {
        self.prefs = Prefs {
            exclude_from_capture: self.prefs.exclude_from_capture,
            ..Prefs::default()
        };
        self.set_auto_reload(ctx, self.prefs.auto_reload);
        self.set_always_on_top(ctx, self.prefs.always_on_top);
        self.set_restore_tabs(self.prefs.restore_tabs);
        self.set_find_options(self.prefs.find);
        // 這裡面會存檔並重新渲染
        self.set_theme_mode(ctx, self.prefs.theme_mode);
        self.win.status_message = Some("已恢復預設設定".to_owned());
    }

    // ------------------------------------------------------------ 搜尋

    fn units(&self) -> Arc<Flat> {
        Arc::clone(&self.win.tabs[self.win.active].flat)
    }

    fn show_find(&mut self, ctx: &egui::Context) {
        self.win.settings_open = false;
        let selected = self
            .selection
            .lock()
            .map(|s| s.trim().to_owned())
            .unwrap_or_default();
        let has_selection = ctx
            .with_plugin::<egui::text_selection::LabelSelectionState, _>(|s| s.has_selection())
            .unwrap_or(false);
        if has_selection && !selected.is_empty() && !selected.contains(' ') {
            self.win.find.text = selected;
        }
        self.win.find.visible = true;
        self.win.find.focus = true;
        self.win.find.select_all = true;
        let now = Instant::now();
        self.win.find.state.set_input(&self.win.find.text, now);
        self.recompute_find(true);
    }

    fn close_find(&mut self) {
        self.win.find.visible = false;
        if let Some(end) = self.win.find.state.deactivate() {
            self.win.tabs[self.win.active].cursor = end;
        }
    }

    /// 重算命中；`jump` 時跳到目前那筆。
    fn recompute_find(&mut self, jump: bool) {
        let flat = self.units();
        let anchor = self.win.tabs[self.win.active].cursor;
        self.win
            .find
            .state
            .recompute(flat.units.iter().map(String::as_str), anchor);
        if jump {
            self.win.goto_current = true;
        }
    }

    fn step_find(&mut self, forward: bool) {
        let flat = self.units();
        let anchor = self.win.tabs[self.win.active].cursor;
        self.win
            .find
            .state
            .step(forward, flat.units.iter().map(String::as_str), anchor);
        self.win.goto_current = true;
    }

    fn toggle_find_option(&mut self, case: bool) {
        let mut options = self.win.find.state.options();
        if case {
            options.case_sensitive = !options.case_sensitive;
        } else {
            options.whole_words = !options.whole_words;
        }
        self.set_find_options(options);
        self.win.goto_current = true;
        self.save_prefs();
    }

    fn set_find_options(&mut self, options: search::SearchOptions) {
        self.prefs.find = options;
        let flat = self.units();
        let anchor = self.win.tabs[self.win.active].cursor;
        self.win
            .find
            .state
            .set_options(options, flat.units.iter().map(String::as_str), anchor);
    }
}

/// 檔案有變動時通知主執行緒。
fn start_watcher(ctx: &egui::Context, sender: &Sender<Incoming>) -> Watcher {
    let sender = sender.clone();
    let ctx = ctx.clone();
    Watcher::spawn(move || {
        let _ = sender.send(Incoming::FilesChanged);
        wake(&ctx);
    })
}

/// 背景執行緒有東西要交給主程式：叫第一個視窗那一輪起來收（外部事件都在那裡處理）。
/// 不能用「目前的視窗」：別的視窗剛好在畫的話，請求會落到它頭上，事件就沒人收。
pub fn wake(ctx: &egui::Context) {
    ctx.request_repaint_of(ViewportId::ROOT);
}

/// 讓錄影、截圖擷取不到某個視窗（或恢復），回傳（真的藏起來了嗎、狀態列要怎麼說）。
fn capture_of(win: &Win, hidden: bool) -> (bool, &'static str) {
    let actual = win
        .hwnd
        .and_then(|hwnd| win32::set_capture_hidden(hwnd, hidden));
    capture_outcome(hidden, actual)
}

/// 切換錄影排除的結果：（真的藏起來了嗎、狀態列要怎麼說）。`actual` 是設定之後讀回來的狀態。
fn capture_outcome(wanted: bool, actual: Option<Capture>) -> (bool, &'static str) {
    match (wanted, actual) {
        (false, _) => (false, "已恢復：錄影與截圖可以擷取本程式的視窗"),
        (true, Some(Capture::Hidden)) => (
            true,
            "已排除於錄影擷取：錄影、截圖與螢幕分享都看不到本程式的視窗",
        ),
        (true, Some(Capture::Black)) => (
            true,
            "已排除於錄影擷取：這版 Windows 只能讓錄到的視窗變成一塊黑（Windows 10 2004 以上才能完全隱藏）",
        ),
        (true, Some(Capture::Visible) | None) => (false, "無法排除於錄影擷取：這個系統不支援"),
    }
}

// ------------------------------------------------------------ 每一幀

/// 快捷鍵（`_create_shortcuts`）。先在這裡吃掉，搜尋框裡也一樣有效。
#[derive(Debug, Clone, Copy, PartialEq)]
enum Action {
    Open,
    Back,
    Reload,
    Find,
    Settings,
    Theme,
    Pin,
    FontUp,
    FontDown,
    FontReset,
    ToggleStatus,
    Maximize,
    NewTab,
    CloseTab,
    Cycle(bool),
    Escape,
    Reopen,
    Number(usize),
    FindOption(bool),
    FindStep(bool),
    Scroll(ScrollKey),
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum ScrollKey {
    LineUp,
    LineDown,
    PageUp,
    PageDown,
    Home,
    End,
}

const FIND_INPUT: &str = "readmd-find-input";

/// `reading`：看得到文件（設定面板沒開著），方向鍵、空白鍵才拿來捲動。
fn collect_actions(
    ctx: &egui::Context,
    find_visible: bool,
    find_focused: bool,
    reading: bool,
) -> Vec<Action> {
    let ctrl = Modifiers::COMMAND;
    let ctrl_shift = Modifiers::COMMAND | Modifiers::SHIFT;
    let mut actions = Vec::new();
    ctx.input_mut(|input| {
        let mut take = |modifiers: Modifiers, key: Key, action: Action| {
            if input.consume_shortcut(&KeyboardShortcut::new(modifiers, key)) {
                actions.push(action);
            }
        };
        // 有 Shift 的組合要先吃（比對時沒指定 Shift 的組合不看 Shift）
        take(ctrl_shift, Key::T, Action::Reopen);
        take(ctrl_shift, Key::Tab, Action::Cycle(false));
        take(ctrl, Key::Tab, Action::Cycle(true));
        take(ctrl, Key::PageDown, Action::Cycle(true));
        take(ctrl, Key::PageUp, Action::Cycle(false));
        take(ctrl, Key::O, Action::Open);
        take(ctrl, Key::R, Action::Reload);
        take(Modifiers::NONE, Key::F5, Action::Reload);
        take(ctrl, Key::F, Action::Find);
        take(ctrl, Key::Comma, Action::Settings);
        take(ctrl, Key::D, Action::Theme);
        take(ctrl, Key::P, Action::Pin);
        take(Modifiers::ALT, Key::ArrowLeft, Action::Back);
        take(ctrl, Key::Plus, Action::FontUp);
        take(ctrl, Key::Equals, Action::FontUp);
        take(ctrl, Key::Minus, Action::FontDown);
        take(ctrl, Key::Num0, Action::FontReset);
        take(ctrl, Key::Slash, Action::ToggleStatus);
        take(Modifiers::NONE, Key::F11, Action::Maximize);
        take(ctrl, Key::T, Action::NewTab);
        take(ctrl, Key::W, Action::CloseTab);
        let digits = [
            Key::Num1,
            Key::Num2,
            Key::Num3,
            Key::Num4,
            Key::Num5,
            Key::Num6,
            Key::Num7,
            Key::Num8,
            Key::Num9,
        ];
        for (i, key) in digits.into_iter().enumerate() {
            take(ctrl, key, Action::Number(i + 1));
        }
        if find_visible {
            take(Modifiers::ALT, Key::C, Action::FindOption(true));
            take(Modifiers::ALT, Key::W, Action::FindOption(false));
        }
        if find_focused {
            take(Modifiers::SHIFT, Key::Enter, Action::FindStep(false));
            take(Modifiers::NONE, Key::Enter, Action::FindStep(true));
        }
        take(Modifiers::NONE, Key::Escape, Action::Escape);
        if reading && !find_focused {
            take(
                Modifiers::NONE,
                Key::ArrowUp,
                Action::Scroll(ScrollKey::LineUp),
            );
            take(
                Modifiers::NONE,
                Key::ArrowDown,
                Action::Scroll(ScrollKey::LineDown),
            );
            take(
                Modifiers::NONE,
                Key::PageUp,
                Action::Scroll(ScrollKey::PageUp),
            );
            take(
                Modifiers::NONE,
                Key::PageDown,
                Action::Scroll(ScrollKey::PageDown),
            );
            take(
                Modifiers::SHIFT,
                Key::Space,
                Action::Scroll(ScrollKey::PageUp),
            );
            take(
                Modifiers::NONE,
                Key::Space,
                Action::Scroll(ScrollKey::PageDown),
            );
            take(Modifiers::NONE, Key::Home, Action::Scroll(ScrollKey::Home));
            take(Modifiers::NONE, Key::End, Action::Scroll(ScrollKey::End));
        }
    });
    actions
}

impl ReadmdApp {
    fn run_action(&mut self, ctx: &egui::Context, action: Action) {
        match action {
            Action::Open => {
                let dir = self.win.tabs[self.win.active].base_dir();
                let sender = self.sender.clone();
                let ctx = ctx.clone();
                let window = self.win.id;
                win32::pick_file(dir, move |picked| {
                    let _ = sender.send(Incoming::Picked(window, picked));
                    wake(&ctx);
                });
            }
            Action::Back => self.go_back(),
            Action::Reload => self.reload(),
            Action::Find => self.show_find(ctx),
            Action::Settings => self.toggle_settings(),
            Action::Theme => self.set_theme_mode(ctx, self.theme.other().mode()),
            Action::Pin => {
                self.set_always_on_top(ctx, !self.win.pinned);
                self.save_prefs();
            }
            Action::FontUp => self.set_font(self.prefs.font_pt + config::FONT_STEP_PT),
            Action::FontDown => self.set_font(self.prefs.font_pt - config::FONT_STEP_PT),
            Action::FontReset => self.set_font(config::DEFAULT_FONT_PT),
            Action::ToggleStatus => {
                self.prefs.status_visible = !self.prefs.status_visible;
                self.save_prefs();
            }
            Action::Maximize => {
                self.send(ctx, ViewportCommand::Maximized(!self.win.maximized));
            }
            Action::NewTab => self.new_tab(),
            Action::CloseTab => self.close_tab(ctx, self.win.active),
            Action::Cycle(forward) => {
                if let Some(index) = tabs::cycle(self.win.active, self.win.tabs.len(), forward) {
                    self.activate(index);
                }
            }
            Action::Escape => {
                if self.win.settings_open {
                    self.win.settings_open = false;
                } else if self.win.find.visible {
                    self.close_find();
                } else {
                    self.close_tab(ctx, self.win.active);
                }
            }
            Action::Reopen => self.reopen_closed(),
            Action::Number(n) => {
                if let Some(index) = tabs::tab_for_number(n, self.win.tabs.len()) {
                    self.activate(index);
                }
            }
            Action::FindOption(case) => self.toggle_find_option(case),
            Action::FindStep(forward) => {
                self.step_find(forward);
                self.win.find.focus = true;
            }
            Action::Scroll(key) => self.scroll_by_key(key),
        }
    }

    fn scroll_by_key(&mut self, key: ScrollKey) {
        let view_h = self.win.view_rect.height();
        let line = self.prefs.font_pt * 4.0 / 3.0 * self.prefs.line_height_percent as f32 / 100.0;
        let tab = &mut self.win.tabs[self.win.active];
        let max = tab.max_scroll(view_h);
        let value = match key {
            ScrollKey::LineUp => tab.scroll - line,
            ScrollKey::LineDown => tab.scroll + line,
            ScrollKey::PageUp => tab.scroll - view_h,
            ScrollKey::PageDown => tab.scroll + view_h,
            ScrollKey::Home => 0.0,
            ScrollKey::End => max,
        };
        tab.set_scroll = Some(value.clamp(0.0, max));
    }

    fn update_title(&mut self, ctx: &egui::Context) {
        if self.awaiting_native_window() {
            return;
        }
        let name = self.win.tabs[self.win.active].title_name();
        let title = tabs::window_title(name.as_deref());
        if title != self.win.title {
            self.send(ctx, ViewportCommand::Title(title.clone()));
            self.win.title = title;
        }
    }

    fn remember_geometry(&mut self, ctx: &egui::Context) {
        ctx.input(|i| {
            let viewport = i.viewport();
            self.win.maximized = viewport.maximized.unwrap_or(false);
            if !self.win.maximized
                && let (Some(outer), Some(inner)) = (viewport.outer_rect, viewport.inner_rect)
            {
                self.win.geometry = Some([outer.min.x, outer.min.y, inner.width(), inner.height()]);
            }
        });
    }

    // ------------------------------------------------------------ 標題列

    fn title_bar(&mut self, ui: &mut egui::Ui) {
        // 標題列只寫檔名，視窗標題（工作列、Alt+Tab）後面還有程式名稱
        let title = self.win.tabs[self.win.active]
            .title_name()
            .unwrap_or_else(|| config::APP_DISPLAY_NAME.to_owned());
        let state = TitleState {
            title: &title,
            maximized: self.win.maximized,
            can_go_back: !self.win.visits.is_empty(),
            pinned: self.win.pinned,
            capture_hidden: self.win.capture_hidden,
        };
        let Some(action) = self.win.title_bar.show(ui, self.theme, state) else {
            return;
        };
        let ctx = ui.ctx().clone();
        match action {
            TitleAction::Back => self.run_action(&ctx, Action::Back),
            TitleAction::Open => self.run_action(&ctx, Action::Open),
            TitleAction::Find => self.run_action(&ctx, Action::Find),
            TitleAction::Settings => self.run_action(&ctx, Action::Settings),
            TitleAction::ToggleTheme => self.run_action(&ctx, Action::Theme),
            TitleAction::TogglePin => self.run_action(&ctx, Action::Pin),
            TitleAction::ToggleCapture => self.toggle_capture(&ctx),
            TitleAction::ToggleMaximize => self.run_action(&ctx, Action::Maximize),
            TitleAction::Minimize => self.send(&ctx, ViewportCommand::Minimized(true)),
            // 關整個視窗；關分頁是 Ctrl+W 和分頁上的叉
            TitleAction::Close => self.send(&ctx, ViewportCommand::Close),
            TitleAction::Move => self.grab_window(Grip::Move),
        }
    }

    fn grab_window(&self, grip: Grip) {
        if let Some(hwnd) = self.win.hwnd {
            win32::begin_move_or_resize(hwnd, grip);
        }
    }

    // ------------------------------------------------------------ 分頁列

    fn tab_bar(&mut self, ui: &mut egui::Ui) {
        let palette = self.theme.palette();
        let mut clicked = None;
        let mut close = None;
        let mut new_tab = false;
        let mut drag_start = None;
        let mut shape = None;
        let marker = self.win.insert_marker;
        egui::Panel::top("readmd-tabs")
            .exact_size(TAB_HEIGHT + 1.0)
            .show_separator_line(false)
            .frame(egui::Frame::NONE)
            .show(ui, |ui| {
                let bar = ui.max_rect();
                let painter = ui.painter().clone();
                painter.rect_filled(bar, 0.0, palette.surface);
                painter.hline(
                    bar.x_range(),
                    bar.bottom() - 0.5,
                    Stroke::new(1.0, palette.border),
                );
                let font = FontId::proportional(12.0);
                let tabs_right = bar.right() - NEW_TAB_WIDTH;
                let mut x = bar.left();
                let active_changed = self
                    .win
                    .tabs
                    .get(self.win.active)
                    .is_some_and(|t| t.id != self.win.last_active_id);
                let mut active_rect = None;
                let mut slots = Vec::with_capacity(self.win.tabs.len());
                egui::ScrollArea::horizontal()
                    .id_salt(("readmd-tab-scroll", self.win.id))
                    .max_width(tabs_right - bar.left())
                    .scroll_bar_visibility(egui::scroll_area::ScrollBarVisibility::AlwaysHidden)
                    .show(ui, |ui| {
                        let origin = ui.max_rect().left();
                        x = origin;
                        for (index, tab) in self.win.tabs.iter().enumerate() {
                            let name = tab.display_name();
                            let label = elide_middle(ui, &name, &font, TAB_LABEL_WIDTH);
                            let label_w = label.size().x;
                            let width = (12.0 + label_w + 5.0).clamp(TAB_MIN_WIDTH, TAB_MAX_WIDTH);
                            let rect =
                                Rect::from_min_size(pos2(x, bar.top()), vec2(width, TAB_HEIGHT));
                            x += width;
                            slots.push(rect);
                            let response = ui.allocate_rect(rect, Sense::click_and_drag());
                            let is_active = index == self.win.active;
                            let hovered = response.hovered();
                            let bg = if is_active {
                                palette.window_bg
                            } else if hovered {
                                palette.hover_bg
                            } else {
                                Color32::TRANSPARENT
                            };
                            let p = ui.painter();
                            p.rect_filled(rect, 0.0, bg);
                            if is_active {
                                p.rect_filled(
                                    Rect::from_min_size(rect.min, vec2(width, 2.0)),
                                    0.0,
                                    palette.accent,
                                );
                                active_rect = Some(rect);
                            }
                            p.vline(
                                rect.right() - 0.5,
                                rect.y_range(),
                                Stroke::new(1.0, palette.border),
                            );
                            let color = if is_active {
                                palette.text
                            } else {
                                palette.text_muted
                            };
                            let text_pos = pos2(
                                rect.left() + 12.0,
                                rect.top() + 2.0 + (TAB_HEIGHT - 2.0 - label.size().y) / 2.0,
                            );
                            p.galley(text_pos, label, color);
                            // 關閉鈕：作用中分頁恆顯示，其他分頁滑過時才顯示
                            let close_rect = Rect::from_min_size(
                                pos2(
                                    rect.right() - 1.0 - 5.0 - 18.0,
                                    rect.top() + 2.0 + (TAB_HEIGHT - 2.0 - 18.0) / 2.0,
                                ),
                                Vec2::splat(18.0),
                            );
                            let close_response = ui.interact(
                                close_rect,
                                Id::unique(("readmd-tab-close", tab.id)),
                                Sense::click(),
                            );
                            if is_active || hovered || close_response.hovered() {
                                let under = if is_active {
                                    palette.window_bg
                                } else {
                                    palette.tab_close_bg
                                };
                                let fade = Rect::from_min_max(
                                    pos2(close_rect.left() - 16.0, rect.top() + 2.0),
                                    pos2(rect.right() - 1.0, rect.bottom()),
                                );
                                paint_fade(ui.painter(), fade, under);
                                if close_response.hovered() {
                                    ui.painter()
                                        .rect_filled(close_rect, 3.0, palette.pressed_bg);
                                }
                                // 原版的叉是 16 單位的圖（4→12、線寬 1.3）畫成 10px：半長 2.5、線寬 0.81
                                paint_cross(
                                    ui.painter(),
                                    close_rect.center(),
                                    2.5,
                                    1.3 * 10.0 / 16.0,
                                    palette.icon,
                                );
                            }
                            // 和瀏覽器一樣：按下就切到這個分頁，之後才可能開始拖
                            let pressed = response.is_pointer_button_down_on()
                                && ui.input(|i| i.pointer.primary_pressed());
                            if close_response.clicked() {
                                close = Some(index);
                            } else if response.clicked() || pressed {
                                clicked = Some(index);
                            } else if response.middle_clicked() {
                                close = Some(index);
                            }
                            if response.drag_started_by(egui::PointerButton::Primary) {
                                // 抓在分頁的哪裡在按下那一刻就定了，縮影靠它跟著游標
                                let origin = ui.input(|i| i.pointer.press_origin());
                                let grab = origin.unwrap_or(rect.center()) - rect.min;
                                drag_start = Some((tab.id, name.clone(), grab, rect.size()));
                            }
                            let tip = tab.path.as_deref().map_or_else(
                                || "尚未開啟檔案".to_owned(),
                                |p| p.display().to_string(),
                            );
                            response.on_hover_text(tip);
                        }
                        if active_changed && let Some(rect) = active_rect {
                            ui.scroll_to_rect(rect, None);
                        }
                    });
                // 別的視窗拖分頁過來時要知道這條分頁列在哪、每個分頁的中線在哪
                let scale = ui.ctx().pixels_per_point();
                let px = |points: f32| (points * scale).round() as i32;
                shape = Some(tabdrag::BarShape {
                    bar: [
                        px(bar.left()),
                        px(bar.top()),
                        px(bar.right()),
                        px(bar.top() + TAB_HEIGHT),
                    ],
                    centers: slots.iter().map(|slot| px(slot.center().x)).collect(),
                });
                if let Some(index) = marker {
                    // 第 index 個分頁之前的那條縫；超過就是最後一個分頁的右緣
                    let x = slots
                        .get(index)
                        .map_or_else(|| slots.last().map_or(bar.left(), Rect::right), Rect::left);
                    let clipped = painter.with_clip_rect(bar);
                    paint_insert_marker(&clipped, x, bar.top(), palette.accent);
                }
                let plus = Rect::from_min_size(
                    pos2(tabs_right, bar.top()),
                    vec2(NEW_TAB_WIDTH, TAB_HEIGHT),
                );
                let response = ui.interact(plus, Id::unique("readmd-new-tab"), Sense::click());
                if response.hovered() {
                    ui.painter().rect_filled(plus, 3.0, palette.pressed_bg);
                }
                // 原版的加號是 16px 的圖：3.5→12.5、線寬 1.4
                paint_plus(ui.painter(), plus.center(), 4.5, palette.icon);
                if response.on_hover_text("開新分頁 (Ctrl+T)").clicked() {
                    new_tab = true;
                }
            });
        if let Some(tab) = self.win.tabs.get(self.win.active) {
            self.win.last_active_id = tab.id;
        }
        self.win.bar = shape;
        if let Some((tab, name, grab, size)) = drag_start {
            self.begin_drag(tab, name, grab, size);
        }
        let ctx = ui.ctx().clone();
        if let Some(index) = close {
            self.close_tab(&ctx, index);
        } else if let Some(index) = clicked {
            self.activate(index);
        }
        if new_tab {
            self.new_tab();
        }
    }

    // ------------------------------------------------------------ 狀態列

    fn status_text(&self) -> (Option<PathBuf>, String) {
        let tab = &self.win.tabs[self.win.active];
        let path = match &tab.content {
            Content::Doc(meta) if tab.pasted.is_none() => Some(meta.path.clone()),
            _ => None,
        };
        if let Some(target) = &self.win.hover_link {
            return (path, format!("{STATUS_SEPARATOR}{target}"));
        }
        if let Some(message) = &self.win.status_message {
            return (path, message.clone());
        }
        if tab.needs_load() {
            return (
                path,
                format!("{STATUS_SEPARATOR}正在載入 {}…", tab.display_name()),
            );
        }
        let text = match &tab.content {
            Content::Doc(_) if tab.missing => "檔案已不存在（顯示的是最後讀到的內容）".to_owned(),
            Content::Doc(meta) => {
                let fields = [
                    meta.encoding.to_owned(),
                    meta.size_text(),
                    format!("{} 行", group_digits(meta.line_count)),
                    format!("{} 字", group_digits(meta.char_count)),
                    win32::local_time(meta.modified),
                ];
                format!("{STATUS_SEPARATOR}{}", fields.join(STATUS_SEPARATOR))
            }
            Content::Error(_) => format!(
                "無法讀取：{}",
                tab.path
                    .as_deref()
                    .map(Path::display)
                    .map(|d| d.to_string())
                    .unwrap_or_default()
            ),
            Content::Welcome | Content::Unloaded => {
                "尚未開啟檔案 — 按 Ctrl+O 或直接拖放 .md 檔到視窗".to_owned()
            }
        };
        (path, text)
    }

    fn status_bar(&mut self, ui: &mut egui::Ui) {
        let palette = self.theme.palette();
        let (path, text) = self.status_text();
        egui::Panel::bottom("readmd-status")
            .exact_size(24.0)
            .show_separator_line(false)
            .frame(egui::Frame::NONE)
            .show(ui, |ui| {
                let bar = ui.max_rect();
                ui.painter().rect_filled(bar, 0.0, palette.surface);
                ui.painter().hline(
                    bar.x_range(),
                    bar.top() + 0.5,
                    Stroke::new(1.0, palette.border),
                );
                let font = FontId::proportional(11.0);
                let mut x = bar.left() + 12.0 + 4.0;
                if let Some(path) = path {
                    let shown = path.display().to_string();
                    let galley =
                        ui.painter()
                            .layout_no_wrap(shown, font.clone(), palette.text_muted);
                    let rect = Rect::from_min_size(
                        pos2(x, bar.center().y - galley.size().y / 2.0),
                        galley.size(),
                    );
                    let response =
                        ui.interact(rect, Id::unique("readmd-status-path"), Sense::click());
                    let color = if response.hovered() {
                        palette.accent
                    } else {
                        palette.text_muted
                    };
                    ui.painter().galley(rect.min, galley, color);
                    if response.hovered() {
                        ui.painter().hline(
                            rect.x_range(),
                            rect.bottom(),
                            Stroke::new(1.0, palette.accent),
                        );
                        ui.ctx().set_cursor_icon(CursorIcon::PointingHand);
                    }
                    if response.on_hover_text("在檔案總管中顯示").clicked() {
                        win32::reveal_in_explorer(&path);
                    }
                    x = rect.right() + 8.0;
                }
                let galley = ui.painter().layout_no_wrap(text, font, palette.text_muted);
                let pos = pos2(x, bar.center().y - galley.size().y / 2.0);
                ui.painter()
                    .with_clip_rect(bar)
                    .galley(pos, galley, palette.text_muted);
            });
    }

    // ------------------------------------------------------------ 閱讀區

    fn layout_key(&self, width: f32, viewport_width: f32, pixels_per_point: f32) -> LayoutKey {
        LayoutKey {
            width,
            viewport_width,
            font_pt: self.prefs.font_pt,
            line_height: self.prefs.line_height_percent,
            theme: self.theme,
            pixels_per_point,
        }
    }

    /// 左右邊距：內文寬度有設定且視窗夠寬時置中，否則 30。
    fn side_margin(&self, view_w: f32) -> f32 {
        let width = self.prefs.content_width as f32;
        if width > 0.0 && view_w > width + 2.0 * config::DOCUMENT_MARGIN {
            (view_w - width) / 2.0
        } else {
            config::DOCUMENT_MARGIN
        }
    }

    /// 排版到可以畫：鍵改了就重排（寬度改變且排版慢時等縮放停手），然後依預算往下排。
    fn ensure_layout(&mut self, ctx: &egui::Context, view_w: f32, view_h: f32, now: Instant) {
        let margin = self.side_margin(view_w);
        let key = self.layout_key(view_w - 2.0 * margin, view_w, ctx.pixels_per_point());
        if view_w != self.win.last_view_width {
            self.win.last_view_width = view_w;
            self.win.width_changed_at = Some(now);
        }
        let settled = self
            .win
            .width_changed_at
            .is_none_or(|t| now.duration_since(t) >= RESIZE_SETTLE);
        let index = self.win.active;
        let Self { win, images, .. } = self;
        let tab = &mut win.tabs[index];
        let rebuild = match (&tab.layout, &tab.key) {
            (Some(_), Some(old)) if *old == key => false,
            (Some(_), Some(old))
                if old.same_except_width(&key) && tab.layout_cost > QUICK_LAYOUT && !settled =>
            {
                ctx.request_repaint_after(RESIZE_SETTLE);
                false
            }
            _ => true,
        };
        if rebuild {
            if tab.layout.is_some() && tab.pending_spot.is_none() {
                let ratio = tab.scroll_ratio(view_h);
                if ratio > 0.0 {
                    tab.pending_spot = Some(Spot::Ratio(ratio));
                }
            }
            tab.color_later = tab.color_later
                && match (&tab.layout, &tab.key) {
                    // 還沒上色就要重排：繼續等背景（背景只算開檔時的主題）
                    (Some(layout), Some(old)) => layout.awaits_colors() && old.theme == key.theme,
                    _ => {
                        let ctx = ctx.clone();
                        // 上色在背景執行緒做完；到時候「目前的視窗」不見得是這一個
                        let viewport = ctx.viewport_id();
                        tab.flat.has_code
                            && tab
                                .flat
                                .color_in_background(key.theme == Theme::Dark, move || {
                                    ctx.request_repaint_of(viewport)
                                })
                    }
                };
            tab.layout = Some(Layout::new(&tab.flat, key.width));
            tab.key = Some(key);
            tab.layout_cost = Duration::ZERO;
        }
        let key = tab.key.unwrap_or(key);
        let flat = Arc::clone(&tab.flat);
        let base_dir = tab.base_dir();
        let Some(layout) = tab.layout.as_mut() else {
            return;
        };
        if !layout.is_done() {
            let first = layout.items.is_empty();
            // 要還原捲動位置時一次排完（否則捲軸長度不對）；要跳錨點時排到錨點出現為止
            let budget = if tab.pending_spot.is_some() {
                Duration::from_secs(60)
            } else if first {
                FIRST_BUDGET
            } else {
                FRAME_BUDGET
            };
            let started = Instant::now();
            let mut sizes = |p: &Path| image_size(images, p);
            let mut env = Env {
                font_pt: key.font_pt,
                line_height_percent: key.line_height,
                theme: key.theme,
                width: key.width,
                viewport_width: key.viewport_width,
                base_dir: base_dir.as_deref(),
                pixels_per_point: key.pixels_per_point,
                image_size: &mut sizes,
                color_now: !tab.color_later,
            };
            ctx.fonts_mut(|fonts| {
                layout.advance(fonts, &flat, &mut env, budget);
                if let Some(anchor) = tab.pending_anchor.as_deref() {
                    while anchor_offset(layout, anchor, view_h).is_none() && !layout.is_done() {
                        layout.advance(fonts, &flat, &mut env, Duration::from_millis(50));
                    }
                }
            });
            tab.layout_cost += started.elapsed();
            if !layout.is_done() {
                ctx.request_repaint();
            }
        }
        if layout.awaits_colors()
            && ctx.fonts_mut(|fonts| layout.apply_colors(fonts, &flat, key.theme))
        {
            tab.key = None;
            ctx.request_repaint();
        }
        if layout.is_done()
            && let Some(spot) = tab.pending_spot.take()
        {
            tab.set_scroll = Some(spot.resolve((layout.height() - view_h).max(0.0)));
        }
        if let Some(anchor) = tab.pending_anchor.as_deref() {
            let offset = anchor_offset(layout, anchor, view_h);
            if offset.is_some() {
                tab.set_scroll = offset;
            }
            if offset.is_some() || layout.is_done() {
                tab.pending_anchor = None;
            }
        }
    }

    /// 跳到目前命中（`_goto_current`）：先確保看得到，靠邊才置中，再讓開搜尋列。
    fn apply_goto(&mut self, ctx: &egui::Context, view_h: f32) {
        if !std::mem::take(&mut self.win.goto_current) {
            return;
        }
        let Some(m) = self.win.find.state.current_match() else {
            return;
        };
        let bar = self.win.find.bar_rect.map(|r| {
            (
                r.top() - self.win.view_rect.top(),
                r.bottom() - self.win.view_rect.top(),
            )
        });
        let index = self.win.active;
        let Self { win, images, .. } = self;
        let tab = &mut win.tabs[index];
        tab.cursor = Position {
            unit: m.unit,
            char: m.start,
        };
        let flat = Arc::clone(&tab.flat);
        let base_dir = tab.base_dir();
        let (Some(layout), Some(key)) = (tab.layout.as_mut(), tab.key) else {
            return;
        };
        let mut sizes = |p: &Path| image_size(images, p);
        let mut env = Env {
            font_pt: key.font_pt,
            line_height_percent: key.line_height,
            theme: key.theme,
            width: key.width,
            viewport_width: key.viewport_width,
            base_dir: base_dir.as_deref(),
            pixels_per_point: key.pixels_per_point,
            image_size: &mut sizes,
            color_now: !tab.color_later,
        };
        ctx.fonts_mut(|fonts| layout.advance_to_unit(fonts, &flat, &mut env, m.unit));
        let Some(item) = layout
            .unit_items
            .get(m.unit)
            .copied()
            .flatten()
            .map(|i| &layout.items[i])
        else {
            return;
        };
        let Paint::Text(text) = &item.paint else {
            return;
        };
        let Some(rect) = layout::range_rects(&text.galley, m.start, m.start + m.len)
            .first()
            .copied()
        else {
            return;
        };
        let rect = rect.translate(item.rect.min.to_vec2());
        let max = (layout.height() - view_h).max(0.0);
        let mut value = tab.set_scroll.unwrap_or(tab.scroll);
        if rect.top() < value {
            value = rect.top();
        } else if rect.bottom() > value + view_h {
            value = rect.bottom() - view_h;
        }
        value = value.clamp(0.0, max);
        if let Some(delta) = search::center_delta(view_h, rect.top() - value, rect.height()) {
            value = (value + delta).clamp(0.0, max);
        }
        if let Some(bar) = bar
            && let Some(delta) =
                search::reveal_delta(bar, (rect.top() - value, rect.bottom() - value), value, max)
        {
            value += delta;
        }
        tab.set_scroll = Some(value);
    }

    fn reading_area(&mut self, ui: &mut egui::Ui, now: Instant) {
        let ctx = ui.ctx().clone();
        let palette = self.theme.palette();
        // 左右各留 2 點：和原版的外框一樣寬，同樣大小的視窗斷行才會相同，捲軸也不會被縮放感應區蓋掉
        let frame = egui::Frame::NONE.inner_margin(egui::Margin::symmetric(2, 0));
        egui::CentralPanel::no_frame().frame(frame).show(ui, |ui| {
            let area = ui.max_rect();
            ui.painter().rect_filled(area, 0.0, palette.window_bg);
            let view_w = (area.width() - SCROLLBAR_SPACE).max(80.0);
            let view_h = area.height();
            self.win.view_rect = area;
            self.ensure_layout(&ctx, view_w, view_h, now);
            self.apply_goto(&ctx, view_h);
            let margin = self.side_margin(view_w);
            let index = self.win.active;
            let mut events = DrawEvents::default();
            let output = {
                let Self {
                    win,
                    images,
                    image_epoch,
                    sender,
                    theme,
                    ..
                } = self;
                let Win { tabs, find, .. } = win;
                let tab = &mut tabs[index];
                let mut area = egui::ScrollArea::vertical()
                    .id_salt(("readmd-doc", tab.id))
                    .auto_shrink([false, false])
                    .animated(false);
                if let Some(y) = tab.set_scroll.take() {
                    area = area.vertical_scroll_offset(y);
                }
                area.show_viewport(ui, |ui, viewport| {
                    let Some(layout) = tab.layout.as_ref() else {
                        return;
                    };
                    ui.set_min_size(vec2(viewport.width(), layout.height()));
                    let origin = ui.max_rect().min + vec2(margin, 0.0);
                    let matches = if find.visible {
                        find.state.matches()
                    } else {
                        &[]
                    };
                    let current = find.state.current_index();
                    let ctx = DrawCtx {
                        palette: theme.palette(),
                        tab_id: tab.id,
                        origin,
                        matches,
                        current,
                        sender,
                        image_epoch: *image_epoch,
                    };
                    draw_items(ui, &ctx, layout, viewport, images, &mut events);
                })
            };
            self.win.tabs[index].scroll = output.state.clamped_offset().y;
            let overflows = output.content_size.y > output.inner_rect.height();
            self.win.scrollbar = overflows.then(|| area.with_min_x(area.right() - SCROLLBAR_SPACE));
            self.handle_draw_events(&ctx, events);
        });
    }

    fn handle_draw_events(&mut self, ctx: &egui::Context, events: DrawEvents) {
        let tab = &mut self.win.tabs[self.win.active];
        if let Some(cursor) = events.cursor {
            tab.cursor = cursor;
        }
        let links = Arc::clone(&tab.flat);
        let base_dir = tab.base_dir();
        self.win.hover_link = events
            .hovered
            .and_then(|i| links.links.get(i as usize))
            .map(|href| links::hover_text(href));
        if self.win.hover_link.is_some() {
            ctx.set_cursor_icon(CursorIcon::PointingHand);
        }
        let Some(href) = events
            .clicked
            .and_then(|i| links.links.get(i as usize))
            .cloned()
        else {
            return;
        };
        match links::classify(&href, base_dir.as_deref(), &RealFs) {
            LinkAction::External(url) if self.prefs.confirm_links => {
                self.win.confirm_link = Some(url)
            }
            LinkAction::External(url) => {
                win32::shell_open(&url);
            }
            LinkAction::Anchor(anchor) => {
                self.remember_place();
                self.win.tabs[self.win.active].pending_anchor = Some(anchor);
            }
            LinkAction::OpenDocument { path, anchor } => {
                self.remember_place();
                self.open_path(&path, Some(anchor));
            }
            LinkAction::OpenWithSystem(path) => {
                win32::shell_open(&path.to_string_lossy());
            }
            LinkAction::NotFound(path) => {
                self.win.status_message = Some(format!("找不到連結目標：{path}"))
            }
        }
    }

    /// 問要不要開外部連結（設定裡的「開啟前詢問」）。
    fn link_dialog(&mut self, ctx: &egui::Context) {
        let Some(url) = &self.win.confirm_link else {
            return;
        };
        let Some(open) = link_dialog::show(ctx, self.theme.palette(), url) else {
            return;
        };
        if open {
            win32::shell_open(url);
        } else {
            self.win.status_message = Some(format!("已取消開啟連結：{url}"));
        }
        self.win.confirm_link = None;
    }

    // ------------------------------------------------------------ 搜尋列

    fn find_bar(&mut self, ctx: &egui::Context, now: Instant) {
        if !self.win.find.visible {
            self.win.find.bar_rect = None;
            return;
        }
        if self.win.find.state.is_due(now) {
            self.recompute_find(true);
        } else if let Some(deadline) = self.win.find.state.pending_deadline() {
            ctx.request_repaint_after(deadline.saturating_duration_since(now));
        }
        let palette = self.theme.palette();
        let input_id = self.find_input_id();
        if std::mem::take(&mut self.win.find.select_all) {
            let mut state = egui::text_edit::TextEditState::load(ctx, input_id).unwrap_or_default();
            let end = self.win.find.text.chars().count();
            state
                .cursor
                .set_char_range(Some(egui::text::CCursorRange::two(
                    egui::text::CCursor::new(0),
                    egui::text::CCursor::new(end),
                )));
            state.store(ctx, input_id);
        }
        let area = self.win.view_rect;
        let width = FIND_BAR_WIDTH.min(area.width() - 16.0).max(200.0);
        let pos = pos2(
            area.right() - config::FIND_BAR_OFFSET.0 - SCROLLBAR_SPACE - width,
            area.top() + config::FIND_BAR_OFFSET.1,
        );
        let mut actions = Vec::new();
        let response = egui::Area::new(Id::unique(("readmd-find-bar", self.win.id)))
            .order(Order::Foreground)
            .fixed_pos(pos)
            .show(ctx, |ui| {
                egui::Frame::NONE
                    .fill(palette.surface)
                    .stroke(Stroke::new(1.0, palette.border))
                    .corner_radius(8.0)
                    .inner_margin(egui::Margin::symmetric(8, 6))
                    .show(ui, |ui| {
                        ui.set_width(width - 16.0);
                        ui.horizontal(|ui| {
                            ui.spacing_mut().item_spacing.x = 4.0;
                            let status = self.win.find.state.status_text();
                            let status_galley = ui.painter().layout_no_wrap(
                                status,
                                FontId::proportional(11.0),
                                palette.text_muted,
                            );
                            let buttons = 5.0 * 26.0 + 5.0 * 4.0;
                            let input_w = (ui.available_width()
                                - buttons
                                - status_galley.size().x
                                - 12.0
                                - 4.0)
                                .max(60.0);
                            let edit = egui::TextEdit::singleline(&mut self.win.find.text)
                                .id(input_id)
                                .hint_text("搜尋文件內容…")
                                .font(FontId::proportional(12.0))
                                .desired_width(input_w)
                                .return_key(None)
                                .margin(egui::Margin::symmetric(8, 3));
                            let output = ui.add(edit);
                            if std::mem::take(&mut self.win.find.focus) {
                                output.request_focus();
                            }
                            if output.changed() {
                                actions.push(FindAction::Input);
                            }
                            let (rect, _) = ui.allocate_exact_size(
                                vec2(status_galley.size().x + 12.0, 26.0),
                                Sense::hover(),
                            );
                            ui.painter().galley(
                                pos2(
                                    rect.left() + 6.0,
                                    rect.center().y - status_galley.size().y / 2.0,
                                ),
                                status_galley,
                                palette.text_muted,
                            );
                            let options = self.win.find.state.options();
                            if icon_button(ui, palette, "Aa", options.case_sensitive)
                                .on_hover_text("區分大小寫 (Alt+C)")
                                .clicked()
                            {
                                actions.push(FindAction::Option(true));
                            }
                            if icon_button(ui, palette, "ab", options.whole_words)
                                .on_hover_text("全字拼寫相符 (Alt+W)")
                                .clicked()
                            {
                                actions.push(FindAction::Option(false));
                            }
                            if icon_button(ui, palette, "↑", false)
                                .on_hover_text("上一個 (Shift+Enter)")
                                .clicked()
                            {
                                actions.push(FindAction::Step(false));
                            }
                            if icon_button(ui, palette, "↓", false)
                                .on_hover_text("下一個 (Enter)")
                                .clicked()
                            {
                                actions.push(FindAction::Step(true));
                            }
                            if icon_button(ui, palette, "✕", false)
                                .on_hover_text("關閉搜尋 (Esc)")
                                .clicked()
                            {
                                actions.push(FindAction::Close);
                            }
                        });
                    });
            });
        self.win.find.bar_rect = Some(response.response.rect);
        for action in actions {
            match action {
                FindAction::Input => {
                    let text = self.win.find.text.clone();
                    self.win.find.state.set_input(&text, now);
                    if text.is_empty() {
                        // 清空立刻生效（不等去抖）
                        self.recompute_find(false);
                    } else {
                        ctx.request_repaint_after(config::FIND_DEBOUNCE);
                    }
                }
                FindAction::Option(case) => self.toggle_find_option(case),
                FindAction::Step(forward) => self.step_find(forward),
                FindAction::Close => self.close_find(),
            }
        }
    }
}

/// 錨點要捲到哪裡，最遠到文件底部。後面還沒排到夠捲到那裡時是 `None`（排完還是 `None` 就是沒有這個錨點）。
fn anchor_offset(layout: &Layout, anchor: &str, view_h: f32) -> Option<f32> {
    let y = *layout.anchors.get(anchor)?;
    let max = (layout.height() - view_h).max(0.0);
    (y <= max || layout.is_done()).then_some(y.min(max))
}

/// 捲軸占的寬度。
pub(crate) const SCROLLBAR_SPACE: f32 = 10.0;

enum FindAction {
    Input,
    Option(bool),
    Step(bool),
    Close,
}

impl ReadmdApp {
    fn find_input_id(&self) -> Id {
        Id::unique((FIND_INPUT, self.win.id))
    }

    /// 畫正在處理的視窗（每個視窗每一幀各跑一次）。
    fn window_ui(&mut self, ui: &mut egui::Ui) {
        let ctx = ui.ctx().clone();
        let now = Instant::now();
        if ctx.input(|i| i.viewport().focused) == Some(true) {
            self.last_active = self.win.id;
        }
        // egui 在縮放比例改變、或字型貼圖用到八成時，會在這一幀開始前清掉貼圖重建（貼圖只會在這時變少）。
        // 分頁保存的排版還指著舊貼圖的位置，字會畫不出來，全部要重排（貼圖是所有視窗共用的）
        if ctx.fonts(|f| f.font_atlas_fill_ratio()) < self.atlas_fill {
            for tab in self.windows_mut().flat_map(|w| &mut w.tabs) {
                tab.key = None;
            }
            self.repaint_all(&ctx);
        }
        let shared = (self.prefs.clone(), self.theme);
        // 正在問事情（開連結、存檔）時，按鍵都留給對話框
        let asking =
            self.win.confirm_link.is_some() || self.win.ask.is_some() || self.win.notice.is_some();
        if !asking {
            let find_focused = ctx.memory(|m| m.has_focus(self.find_input_id()));
            // 搜尋框裡的 Ctrl+V 是貼進搜尋框，不能在這裡吃掉
            if !find_focused && let Some(text) = pasted_text(&ctx) {
                self.paste_markdown(&text);
            }
            let reading = !self.win.settings_open;
            for action in collect_actions(&ctx, self.win.find.visible, find_focused, reading) {
                self.run_action(&ctx, action);
            }
        }
        self.handle_drops(&ctx);
        self.ensure_active_loaded(&ctx);
        self.update_title(&ctx);
        let window = ui.max_rect();
        ui.painter()
            .rect_filled(window, 0.0, self.theme.palette().window_bg);
        self.title_bar(ui);
        if self.win.settings_open {
            self.settings_panel(ui);
        } else {
            self.tab_bar(ui);
            if self.prefs.status_visible {
                self.status_bar(ui);
            }
            self.reading_area(ui, now);
        }
        if !self.win.maximized
            && let Some(grip) = title_bar::resize_edges(ui, window, self.win.scrollbar)
        {
            self.grab_window(grip);
        }
        if self.burst.rendering()
            && self.win.id == self.burst_target
            && !self.win.tabs[self.win.active].needs_load()
        {
            self.burst.start_batch(Instant::now());
        }
        self.find_bar(&ctx, now);
        self.link_dialog(&ctx);
        self.save_dialogs(&ctx);
        self.remember_geometry(&ctx);
        self.atlas_fill = ctx.fonts(|f| f.font_atlas_fill_ratio());
        if shared != (self.prefs.clone(), self.theme) {
            // 設定是所有視窗共用的，別的視窗也要照新的畫
            self.repaint_all(&ctx);
        }
        self.drive_drag(&ctx);
        // 一定放最後：可能會關掉這個視窗，之後 `self.win` 就是別的視窗了
        self.finish_drop(&ctx);
    }
}

/// 這一幀按了 Ctrl+V 的話，剪貼簿裡的文字（剪貼簿沒有文字時框架不會送這個事件）。
fn pasted_text(ctx: &egui::Context) -> Option<String> {
    ctx.input(|input| {
        input.events.iter().find_map(|event| match event {
            egui::Event::Paste(text) => Some(text.clone()),
            _ => None,
        })
    })
}

impl eframe::App for ReadmdApp {
    /// 每幀在 `ui` 之前跑，只有第一個視窗那一輪會跑；視窗最小化或藏起來時 eframe 不跑 `ui`、只跑這裡，
    /// 所以轉交、檔案監看、對話框的結果這些外部事件都要在這裡處理（轉交會把視窗叫回來），
    /// 而且要自己把事件送到對的視窗。
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        let now = Instant::now();
        if ctx.input(|i| i.viewport().close_requested()) {
            self.root_close_requested(ctx);
        }
        self.drain_inbox(ctx);
        if self.watch_retry_at.is_some_and(|t| now >= t) {
            self.watch_retry_at = None;
            self.check_all_changed_files(ctx, now);
        } else if let Some(at) = self.watch_retry_at {
            ctx.request_repaint_after(at.saturating_duration_since(now));
        }
        self.follow_system_theme(ctx);
    }

    /// 畫第一個視窗；其他視窗由 `Shell` 登記給框架、各自回呼 `child_ui`。
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        // 第一個視窗已經關了的話（見 `close_window`），這裡沒有東西要畫
        if self.quitting || !self.switch_to(self.root_window()) {
            return;
        }
        self.window_ui(ui);
    }

    fn on_exit(&mut self, _gl: Option<&eframe::glow::Context>) {
        // 正常關閉時每個視窗關的時候就存過了；沒走到那裡（系統直接結束程式）才在這裡補存
        if !self.quitting {
            self.save_window_state();
        }
    }
}

// ------------------------------------------------------------ 畫文件

#[derive(Default)]
struct DrawEvents {
    hovered: Option<u32>,
    clicked: Option<u32>,
    cursor: Option<Position>,
}

struct DrawCtx<'a> {
    palette: &'static Palette,
    tab_id: u64,
    origin: Pos2,
    matches: &'a [search::Match],
    current: Option<usize>,
    sender: &'a Sender<Incoming>,
    image_epoch: u64,
}

fn draw_items(
    ui: &mut egui::Ui,
    dc: &DrawCtx<'_>,
    layout: &Layout,
    viewport: Rect,
    images: &mut HashMap<PathBuf, ImageEntry>,
    events: &mut DrawEvents,
) {
    let painter = ui.painter().clone();
    let offset = dc.origin.to_vec2();
    for (index, item) in layout.visible(viewport.top(), viewport.bottom()) {
        let rect = item.rect.translate(offset);
        match &item.paint {
            Paint::Fill(color) => {
                painter.rect_filled(rect, 0.0, *color);
            }
            Paint::Frame(color) => {
                painter.rect_stroke(
                    rect.shrink(0.5),
                    0.0,
                    Stroke::new(1.0, *color),
                    StrokeKind::Middle,
                );
            }
            Paint::Checkbox { checked } => paint_checkbox(&painter, rect, *checked, dc.palette),
            Paint::Bullet(color) => {
                painter.circle_filled(rect.center(), rect.width() / 2.0, *color);
            }
            Paint::Image { path, .. } => {
                let entry = images.entry(path.clone()).or_default();
                match &entry.texture {
                    Texture::Ready(texture) => {
                        painter.image(
                            texture.id(),
                            rect,
                            Rect::from_min_max(Pos2::ZERO, pos2(1.0, 1.0)),
                            Color32::WHITE,
                        );
                    }
                    Texture::NotRequested => {
                        entry.texture = Texture::Loading;
                        request_image(dc.sender, ui.ctx(), path.clone(), dc.image_epoch);
                    }
                    Texture::Loading => {}
                    Texture::Failed => {
                        painter.rect_stroke(
                            rect.shrink(1.0),
                            6.0,
                            Stroke::new(1.0, dc.palette.text_muted),
                            StrokeKind::Inside,
                        );
                    }
                }
                link_hit(
                    ui,
                    rect,
                    ("img", dc.tab_id, index),
                    item_link(&item.paint),
                    events,
                );
            }
            Paint::Broken { title, path, .. } => {
                paint_broken(&painter, rect, title, path, dc.palette);
                link_hit(
                    ui,
                    rect,
                    ("broken", dc.tab_id, index),
                    item_link(&item.paint),
                    events,
                );
            }
            Paint::Text(text) => {
                let mut galley = Arc::clone(&text.galley);
                if let Some(unit) = text.unit {
                    let start = dc.matches.partition_point(|m| m.unit < unit);
                    let marks = dc
                        .matches
                        .iter()
                        .enumerate()
                        .skip(start)
                        .take_while(|(_, m)| m.unit == unit)
                        .map(|(k, m)| {
                            let color = if Some(k) == dc.current {
                                dc.palette.find_current_bg
                            } else {
                                dc.palette.find_match_bg
                            };
                            (m.start..m.start + m.len, color)
                        });
                    layout::mark_ranges(&mut galley, marks);
                }
                let label = egui::Label::new(WidgetText::Galley(galley))
                    .selectable(true)
                    .sense(Sense::click());
                let response = ui
                    .scope_builder(
                        UiBuilder::new()
                            .id_salt(("item", dc.tab_id, index))
                            .max_rect(rect),
                        |ui| ui.add(label),
                    )
                    .inner;
                let pointer = response.hover_pos();
                if !text.links.is_empty()
                    && let Some(pointer) = pointer
                    && let Some(ch) = layout::char_at(&text.galley, pointer - rect.min.to_vec2())
                    && let Some((_, link)) =
                        text.links.iter().find(|(range, _)| range.contains(&ch))
                {
                    events.hovered = Some(*link);
                    if response.clicked() {
                        events.clicked = Some(*link);
                    }
                }
                if response.clicked()
                    && let (Some(unit), Some(pos)) = (text.unit, response.interact_pointer_pos())
                {
                    let cursor = text.galley.cursor_from_pos(pos - rect.min);
                    events.cursor = Some(Position {
                        unit,
                        char: cursor.index.0,
                    });
                }
            }
        }
    }
}

fn item_link(paint: &Paint) -> Option<u32> {
    match paint {
        Paint::Image { link, .. } | Paint::Broken { link, .. } => *link,
        _ => None,
    }
}

fn link_hit(
    ui: &mut egui::Ui,
    rect: Rect,
    id: impl std::hash::Hash + std::fmt::Debug,
    link: Option<u32>,
    events: &mut DrawEvents,
) {
    let Some(link) = link else {
        return;
    };
    let response = ui.interact(rect, Id::unique(id), Sense::click());
    if response.hovered() {
        events.hovered = Some(link);
    }
    if response.clicked() {
        events.clicked = Some(link);
    }
}

fn image_size(images: &mut HashMap<PathBuf, ImageEntry>, path: &Path) -> Option<(u32, u32)> {
    *images
        .entry(path.to_path_buf())
        .or_default()
        .size
        .get_or_insert_with(|| {
            image::ImageReader::open(path)
                .ok()?
                .with_guessed_format()
                .ok()?
                .into_dimensions()
                .ok()
        })
}

fn request_image(sender: &Sender<Incoming>, ctx: &egui::Context, path: PathBuf, epoch: u64) {
    let sender = sender.clone();
    let ctx = ctx.clone();
    let _ = std::thread::Builder::new()
        .name("readmd-image".into())
        .spawn(move || {
            let image = decode_image(&path);
            let _ = sender.send(Incoming::Image(path, epoch, image));
            wake(&ctx);
        });
}

fn decode_image(path: &Path) -> Option<egui::ColorImage> {
    let image = image::ImageReader::open(path)
        .ok()?
        .with_guessed_format()
        .ok()?
        .decode()
        .ok()?;
    let rgba = image.to_rgba8();
    let size = [rgba.width() as usize, rgba.height() as usize];
    Some(egui::ColorImage::from_rgba_unmultiplied(
        size,
        rgba.as_raw(),
    ))
}

fn paint_checkbox(painter: &egui::Painter, rect: Rect, checked: bool, palette: &Palette) {
    let side = rect.width() - 2.5;
    let bx = Rect::from_min_size(rect.min + vec2(1.0, 1.5), Vec2::splat(side));
    if checked {
        painter.rect(
            bx,
            3.0,
            palette.accent,
            Stroke::new(1.2, palette.accent),
            StrokeKind::Middle,
        );
        let point = |fx: f32, fy: f32| pos2(bx.left() + fx * side, bx.top() + fy * side);
        painter.line(
            vec![point(0.24, 0.50), point(0.43, 0.70), point(0.76, 0.30)],
            Stroke::new(1.8, Color32::WHITE),
        );
    } else {
        painter.rect_stroke(
            bx,
            3.0,
            Stroke::new(1.3, palette.text_muted),
            StrokeKind::Middle,
        );
    }
}

fn paint_broken(
    painter: &egui::Painter,
    rect: Rect,
    title: &Arc<egui::Galley>,
    path: &Arc<egui::Galley>,
    palette: &Palette,
) {
    let mut frame = icons::rounded_rect(
        rect.left() + 1.0,
        rect.top() + 1.0,
        rect.width() - 3.0,
        rect.height() - 3.0,
        6.0,
    );
    frame.push(frame[0]);
    painter.extend(egui::Shape::dashed_line(
        &frame,
        Stroke::new(1.0, palette.text_muted),
        4.0,
        2.0,
    ));
    let icon = Rect::from_min_size(
        pos2(rect.left() + 14.0, rect.center().y - 12.0),
        Vec2::splat(24.0),
    );
    icons::paint_in(painter, icon, icons::Icon::ImageBroken, palette.text_muted);
    let x = rect.left() + 48.0;
    painter.galley(pos2(x, rect.top() + 14.0), Arc::clone(title), palette.text);
    painter.galley(
        pos2(x, rect.top() + 14.0 + title.size().y + 4.0),
        Arc::clone(path),
        palette.text_muted,
    );
}

fn paint_cross(painter: &egui::Painter, center: Pos2, half: f32, width: f32, color: Color32) {
    let stroke = Stroke::new(width, color);
    painter.line_segment(
        [center + vec2(-half, -half), center + vec2(half, half)],
        stroke,
    );
    painter.line_segment(
        [center + vec2(-half, half), center + vec2(half, -half)],
        stroke,
    );
}

/// 「分頁會插進這條縫」的指示：一條強調色的線，上下各一個三角帽。
/// 分頁之間本來就有 1px 的分隔線，光把線加粗很難看出是新東西；兩端張開的三角不會和任何邊框混淆。
/// `x` 是線的中心；在最左邊那條縫時帽子有一半在分頁列外被裁掉，寧可這樣也不把線挪進第一個分頁裡。
fn paint_insert_marker(painter: &egui::Painter, x: f32, top: f32, color: Color32) {
    // 原版：線寬 3；帽子是 16 單位的圖（底 0.5→15.5、尖端在 9.5）畫成 13px
    const LINE: f32 = 3.0;
    const CAP_HALF: f32 = 7.5 * 13.0 / 16.0;
    const CAP_HEIGHT: f32 = 9.0 * 13.0 / 16.0;
    const CAP_INSET: f32 = 0.5 * 13.0 / 16.0;
    let bottom = top + TAB_HEIGHT;
    painter.rect_filled(
        Rect::from_min_max(pos2(x - LINE / 2.0, top), pos2(x + LINE / 2.0, bottom)),
        0.0,
        color,
    );
    for (base, tip) in [
        (top + CAP_INSET, top + CAP_INSET + CAP_HEIGHT),
        (bottom - CAP_INSET, bottom - CAP_INSET - CAP_HEIGHT),
    ] {
        painter.add(egui::Shape::convex_polygon(
            vec![
                pos2(x - CAP_HALF, base),
                pos2(x + CAP_HALF, base),
                pos2(x, tip),
            ],
            color,
            Stroke::NONE,
        ));
    }
}

fn paint_plus(painter: &egui::Painter, center: Pos2, half: f32, color: Color32) {
    let stroke = Stroke::new(1.4, color);
    painter.line_segment(
        [center + vec2(-half, 0.0), center + vec2(half, 0.0)],
        stroke,
    );
    painter.line_segment(
        [center + vec2(0.0, -half), center + vec2(0.0, half)],
        stroke,
    );
}

/// 關閉鈕底下的漸層襯底：左邊全透明，到 41% 變成實色。
fn paint_fade(painter: &egui::Painter, rect: Rect, color: Color32) {
    let mut mesh = egui::Mesh::default();
    let mid = rect.left() + rect.width() * 0.41;
    let clear = Color32::from_rgba_unmultiplied(color.r(), color.g(), color.b(), 0);
    let quad = |mesh: &mut egui::Mesh, x0: f32, x1: f32, c0: Color32, c1: Color32| {
        let base = mesh.vertices.len() as u32;
        mesh.colored_vertex(pos2(x0, rect.top()), c0);
        mesh.colored_vertex(pos2(x1, rect.top()), c1);
        mesh.colored_vertex(pos2(x1, rect.bottom()), c1);
        mesh.colored_vertex(pos2(x0, rect.bottom()), c0);
        mesh.add_triangle(base, base + 1, base + 2);
        mesh.add_triangle(base, base + 2, base + 3);
    };
    quad(&mut mesh, rect.left(), mid, clear, color);
    quad(&mut mesh, mid, rect.right(), color, color);
    painter.add(egui::Shape::mesh(mesh));
}

fn icon_button(ui: &mut egui::Ui, palette: &Palette, glyph: &str, checked: bool) -> egui::Response {
    let (rect, response) = ui.allocate_exact_size(Vec2::splat(26.0), Sense::click());
    let bg = if checked {
        palette.pressed_bg
    } else if response.hovered() {
        palette.hover_bg
    } else {
        Color32::TRANSPARENT
    };
    ui.painter().rect_filled(rect, 4.0, bg);
    let color = if checked {
        palette.accent
    } else {
        palette.icon
    };
    ui.painter().text(
        rect.center(),
        Align2::CENTER_CENTER,
        glyph,
        FontId::proportional(13.0),
        color,
    );
    if glyph == "ab" {
        // 全字：字下加一條底線
        let y = rect.center().y + 7.0;
        ui.painter().hline(
            rect.center().x - 7.0..=rect.center().x + 7.0,
            y,
            Stroke::new(1.0, color),
        );
    }
    response
}

/// 文字太長時中間省略（分頁標籤、標題列）。
pub(crate) fn elide_middle(
    ui: &egui::Ui,
    text: &str,
    font: &FontId,
    max_width: f32,
) -> Arc<egui::Galley> {
    let layout = |s: String| {
        ui.painter()
            .layout_no_wrap(s, font.clone(), Color32::PLACEHOLDER)
    };
    let full = layout(text.to_owned());
    if full.size().x <= max_width {
        return full;
    }
    let chars: Vec<char> = text.chars().collect();
    let (mut lo, mut hi) = (0, chars.len());
    let make = |keep: usize| {
        let right = keep / 2;
        let left = keep - right;
        let s: String = chars[..left]
            .iter()
            .chain(std::iter::once(&'…'))
            .chain(chars[chars.len() - right..].iter())
            .collect();
        s
    };
    while lo < hi {
        let mid = (lo + hi).div_ceil(2);
        if layout(make(mid)).size().x <= max_width {
            lo = mid;
        } else {
            hi = mid - 1;
        }
    }
    layout(make(lo))
}

fn group_digits(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// 套用主題色到 egui 自己的元件（搜尋框、捲軸、選取、提示框）。
///
/// 跟隨系統時偏好要設成 `System`：設成深色或淺色的話，egui 會把它推給原生視窗，
/// 之後系統切換深淺色時視窗系統就不再回報，介面跟不上。兩種 egui 主題都放同一組顏色，
/// 不管 egui 自己認為系統是哪一種，畫出來都是 `theme`。
fn apply_style(ctx: &egui::Context, theme: Theme, follow_system: bool) {
    let p = theme.palette();
    ctx.set_theme(match (follow_system, theme) {
        (true, _) => egui::ThemePreference::System,
        (false, Theme::Dark) => egui::ThemePreference::Dark,
        (false, Theme::Light) => egui::ThemePreference::Light,
    });
    let mut visuals = if theme == Theme::Dark {
        egui::Visuals::dark()
    } else {
        egui::Visuals::light()
    };
    visuals.panel_fill = p.window_bg;
    visuals.window_fill = p.surface;
    visuals.window_stroke = Stroke::new(1.0, p.border);
    visuals.extreme_bg_color = p.window_bg;
    visuals.text_edit_bg_color = Some(p.window_bg);
    visuals.selection.bg_fill = p.selection_bg;
    visuals.selection.stroke = Stroke::new(1.0, p.selection_fg);
    visuals.hyperlink_color = p.accent;
    visuals.widgets.noninteractive.fg_stroke = Stroke::new(1.0, p.text);
    visuals.widgets.noninteractive.bg_stroke = Stroke::new(1.0, p.border);
    visuals.widgets.inactive.bg_fill = p.scrollbar;
    visuals.widgets.inactive.weak_bg_fill = p.window_bg;
    visuals.widgets.inactive.bg_stroke = Stroke::new(1.0, p.border);
    visuals.widgets.inactive.fg_stroke = Stroke::new(1.0, p.text);
    visuals.widgets.hovered.bg_fill = p.scrollbar_hover;
    visuals.widgets.hovered.bg_stroke = Stroke::new(1.0, p.border);
    visuals.widgets.hovered.fg_stroke = Stroke::new(1.0, p.text);
    visuals.widgets.active.bg_fill = p.scrollbar_hover;
    visuals.widgets.active.bg_stroke = Stroke::new(1.0, p.accent);
    visuals.widgets.active.fg_stroke = Stroke::new(1.0, p.text);
    visuals.widgets.inactive.corner_radius = CornerRadius::same(3);
    visuals.widgets.hovered.corner_radius = CornerRadius::same(3);
    visuals.widgets.active.corner_radius = CornerRadius::same(3);
    ctx.set_visuals_of(egui::Theme::Dark, visuals.clone());
    ctx.set_visuals_of(egui::Theme::Light, visuals);
    ctx.all_styles_mut(|style| {
        style.spacing.scroll = egui::style::ScrollStyle {
            bar_width: 6.0,
            handle_min_length: 36.0,
            bar_inner_margin: 2.0,
            bar_outer_margin: 2.0,
            foreground_color: false,
            // 捲到底就停，不要衝過頭再彈回來（原版也不會）
            kinetic: egui::style::KineticScrollStyle {
                rubber_band: false,
                ..Default::default()
            },
            ..egui::style::ScrollStyle::solid()
        };
        style.interaction.selectable_labels = true;
        style
            .text_styles
            .insert(egui::TextStyle::Body, FontId::proportional(12.0));
        style
            .text_styles
            .insert(egui::TextStyle::Small, FontId::proportional(11.0));
        style
            .text_styles
            .insert(egui::TextStyle::Button, FontId::proportional(12.0));
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    mod windows;

    /// 不開視窗、照著真的流程跑主程式：送按鍵和滑鼠，看畫出來的字和程式的狀態。
    struct Window {
        ctx: egui::Context,
        app: ReadmdApp,
        frame: eframe::Frame,
        time: f64,
        shapes: Vec<egui::Shape>,
        commands: Vec<ViewportCommand>,
        folder: PathBuf,
        height: f32,
        /// 視窗系統回報的深淺色。
        system_theme: Option<egui::Theme>,
        /// 這一幀畫哪個視窗；`None` 是第一個視窗（連同只有它那一輪會跑的 `logic`）。
        target: Option<u64>,
        /// 這一幀視窗系統要求關閉視窗。
        closing: bool,
    }

    impl Window {
        /// `files` 是（檔名、內容），開第一個。`name` 是測試專用的資料夾名稱。
        fn open(name: &str, files: &[(&str, &str)], prefs: &Prefs) -> Self {
            let folder =
                std::env::temp_dir().join(format!("readmd-app-{name}-{}", std::process::id()));
            std::fs::create_dir_all(&folder).unwrap();
            for (file, text) in files {
                std::fs::write(folder.join(file), text).unwrap();
            }
            let mut settings = Settings::in_memory();
            prefs.write(&mut settings);
            let (sender, inbox) = std::sync::mpsc::channel();
            let ctx = egui::Context::default();
            let startup = Startup {
                paths: vec![folder.join(files[0].0)],
                settings,
                inbox,
                sender,
                server: None,
            };
            let app = ReadmdApp::new(&eframe::CreationContext::_new_kittest(ctx.clone()), startup);
            let mut window = Self {
                ctx,
                app,
                frame: eframe::Frame::_new_kittest(),
                time: 0.0,
                shapes: Vec::new(),
                commands: Vec::new(),
                folder,
                height: 760.0,
                system_theme: None,
                target: None,
                closing: false,
            };
            window.settle();
            window
        }

        fn step(&mut self, events: Vec<egui::Event>) {
            self.time += 0.05;
            let mut input = egui::RawInput {
                screen_rect: Some(Rect::from_min_size(Pos2::ZERO, vec2(980.0, self.height))),
                time: Some(self.time),
                system_theme: self.system_theme,
                events,
                ..Default::default()
            };
            if self.closing {
                let info = input.viewports.entry(ViewportId::ROOT).or_default();
                info.events.push(egui::ViewportEvent::Close);
            }
            let target = self.target;
            let Self {
                ctx, app, frame, ..
            } = self;
            let mut output = ctx.run_ui(input, |ui| match target {
                None => {
                    let ctx = ui.ctx().clone();
                    eframe::App::logic(app, &ctx, frame);
                    eframe::App::ui(app, ui, frame);
                }
                Some(id) => app.child_ui(id, ui),
            });
            output.textures_delta.clear();
            self.shapes = output.shapes.into_iter().map(|s| s.shape).collect();
            self.commands = output
                .viewport_output
                .into_values()
                .flat_map(|viewport| viewport.commands)
                .collect();
        }

        /// 跑幾幀，讓讀檔、排版、捲動都到位。
        fn settle(&mut self) {
            for _ in 0..4 {
                self.step(vec![]);
            }
        }

        fn key(&mut self, modifiers: Modifiers, key: Key) {
            self.step(vec![egui::Event::Key {
                key,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers,
            }]);
            let commands = std::mem::take(&mut self.commands);
            self.settle();
            self.commands = commands;
        }

        fn click(&mut self, pos: Pos2) {
            self.press_and_release(pos);
            let commands = std::mem::take(&mut self.commands);
            self.settle();
            self.commands = commands;
        }

        /// 按一下，不等捲動、排版到位。
        fn press_and_release(&mut self, pos: Pos2) {
            self.time += 1.0; // 和上一次點擊隔開
            self.step(vec![egui::Event::PointerMoved(pos)]);
            let mut commands = Vec::new();
            for pressed in [true, false] {
                self.step(vec![egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: Modifiers::NONE,
                }]);
                commands.append(&mut self.commands);
            }
            self.commands = commands;
        }

        /// 畫面上剛好寫著這段字的地方。
        fn find(&self, text: &str) -> Option<Rect> {
            self.shapes.iter().find_map(|shape| match shape {
                egui::Shape::Text(t) if t.galley.text() == text => {
                    Some(Rect::from_min_size(t.pos, t.galley.size()))
                }
                _ => None,
            })
        }

        fn click_text(&mut self, text: &str) {
            let rect = self.find(text);
            let rect = rect.unwrap_or_else(|| panic!("畫面上沒有「{text}」"));
            self.click(rect.center());
        }

        /// 點標題列的按鈕（`from_right`：中心離視窗右緣幾點）。
        fn click_title(&mut self, from_right: f32) {
            self.click(pos2(980.0 - from_right, 18.0));
        }

        fn names(&self) -> Vec<String> {
            self.app.win.tabs.iter().map(Tab::display_name).collect()
        }

        fn current(&self) -> (String, f32) {
            let tab = &self.app.win.tabs[self.app.win.active];
            (tab.display_name(), tab.scroll)
        }

        fn saved(&self) -> Prefs {
            Prefs::read(&self.app.settings)
        }
    }

    impl Drop for Window {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.folder);
        }
    }

    const PIN: f32 = 186.0;
    const CAPTURE: f32 = 154.0;
    const SETTINGS: f32 = 250.0;
    const BACK: f32 = 346.0;

    /// 頁首有三個連結、底部有一個，中間很長。
    fn long_document() -> String {
        let filler = "內文。\n\n".repeat(120);
        format!(
            "# 甲\n\n[到底部](#底部)\n\n[不存在的標題](#沒有)\n\n[開乙](b.md)\n\n{filler}\
             ## 底部\n\n[從底部開乙](b.md)\n"
        )
    }

    fn two_documents(name: &str) -> Window {
        let long = long_document();
        let files = [("a.md", long.as_str()), ("b.md", "# 乙\n\n短短的一篇。\n")];
        Window::open(name, &files, &Prefs::default())
    }

    #[test]
    fn back_returns_to_where_the_link_was_clicked() {
        let mut window = two_documents("back");
        window.click_title(BACK);
        window.key(Modifiers::ALT, Key::ArrowLeft);
        assert_eq!(window.current(), ("a.md".to_owned(), 0.0), "還沒點過連結");

        // 同一份文件裡的錨點
        window.click_text("到底部");
        let bottom = window.current().1;
        assert!(bottom > 2000.0, "{bottom}");
        window.click_title(BACK);
        assert_eq!(window.current(), ("a.md".to_owned(), 0.0));
        assert!(window.app.win.visits.is_empty());

        // 開到另一個分頁；原本的分頁關掉了也回得去
        window.click_text("到底部");
        window.click_text("從底部開乙");
        assert_eq!(window.current(), ("b.md".to_owned(), 0.0));
        window.app.close_tab(&window.ctx.clone(), 0);
        window.settle();
        assert_eq!(window.names(), ["b.md"]);
        window.key(Modifiers::ALT, Key::ArrowLeft);
        let (name, scroll) = window.current();
        assert_eq!(name, "a.md");
        assert!((scroll - bottom).abs() < 1.0, "{scroll}，離開時在 {bottom}");
        assert_eq!(window.names(), ["b.md", "a.md"]);
        window.key(Modifiers::ALT, Key::ArrowLeft);
        assert_eq!(window.current(), ("a.md".to_owned(), 0.0), "再往前一個");
    }

    /// 這段文字的網格裡，字形以外的三角形依畫的順序排出來的顏色（同一塊的兩個三角形併成一個），
    /// 分成（字形之前、字形之後）。
    fn fills_around_glyphs(window: &Window, text: &str) -> (Vec<Color32>, Vec<Color32>) {
        let galley = window
            .shapes
            .iter()
            .find_map(|shape| match shape {
                egui::Shape::Text(t) if t.galley.text() == text => Some(&t.galley),
                _ => None,
            })
            .unwrap_or_else(|| panic!("畫面上沒有「{text}」"));
        let visuals = &galley.rows[0].visuals;
        let (mut before, mut after) = (Vec::new(), Vec::new());
        let mut seen_glyph = false;
        for quad in visuals.mesh.indices.chunks(6) {
            let vertex = quad[0] as usize;
            if visuals.glyph_vertex_range.contains(&vertex) {
                seen_glyph = true;
            } else if seen_glyph {
                after.push(visuals.mesh.vertices[vertex].color);
            } else {
                before.push(visuals.mesh.vertices[vertex].color);
            }
        }
        (before, after)
    }

    #[test]
    fn find_marks_cover_inline_code_backgrounds_but_not_text_or_selection() {
        let files = [("a.md", "見 `CMakeLists.txt` 與 txt\n")];
        let mut window = Window::open("find-code", &files, &Prefs::default());
        let palette = window.app.theme.palette();
        let text = "見 CMakeLists.txt 與 txt";
        assert_eq!(
            fills_around_glyphs(&window, text),
            (vec![palette.code_inline_bg], vec![])
        );

        window.app.show_find(&window.ctx.clone());
        window.app.win.find.text = "txt".to_owned();
        window.app.win.find.state.set_input("txt", Instant::now());
        window.app.recompute_find(true);
        window.settle();
        let marked = vec![
            palette.code_inline_bg,
            palette.find_current_bg,
            palette.find_match_bg,
        ];
        assert_eq!(fills_around_glyphs(&window, text), (marked.clone(), vec![]));

        // 用滑鼠選一段：反白疊在搜尋高亮上面
        let rect = window.find(text).unwrap();
        let from = rect.left_center() + vec2(2.0, 0.0);
        let to = rect.right_center() - vec2(2.0, 0.0);
        window.step(vec![egui::Event::PointerMoved(from)]);
        window.step(vec![egui::Event::PointerButton {
            pos: from,
            button: egui::PointerButton::Primary,
            pressed: true,
            modifiers: Modifiers::NONE,
        }]);
        window.step(vec![egui::Event::PointerMoved(to)]);
        window.step(vec![]);
        let (before, after) = fills_around_glyphs(&window, text);
        assert_eq!(before.len(), 4, "{before:?}");
        assert_eq!(before[..3], marked);
        assert!(after.is_empty(), "{after:?}");
    }

    #[test]
    fn jumping_near_the_end_stops_at_the_bottom_at_once() {
        let mut window = two_documents("bottom");
        window.press_and_release(window.find("到底部").unwrap().center());
        // 從看得到底部的第一幀起就不再動
        let mut seen = Vec::new();
        for _ in 0..8 {
            window.step(vec![]);
            seen.extend(window.find("從底部開乙"));
        }
        assert!(seen.len() >= 6, "{seen:?}");
        let after = seen[0];
        assert!(seen.iter().all(|rect| *rect == after), "{seen:?}");
        let tab = &window.app.win.tabs[0];
        let max = tab.max_scroll(window.app.win.view_rect.height());
        assert!((tab.scroll - max).abs() < 1.0, "{} / {max}", tab.scroll);
        // 最後一段離視窗底部只有文件的下邊距：沒有捲過頭
        assert!(
            window.app.win.view_rect.bottom() - after.bottom() < 60.0,
            "{after:?}"
        );
    }

    #[test]
    fn trackpads_do_not_pull_the_page_past_its_edge() {
        let mut window = two_documents("trackpad");
        let before = window.find("到底部").unwrap();
        window.step(vec![egui::Event::PointerMoved(before.center())]);
        for phase in [egui::TouchPhase::Start, egui::TouchPhase::Move] {
            window.step(vec![egui::Event::MouseWheel {
                unit: egui::MouseWheelUnit::Point,
                delta: vec2(0.0, 60.0),
                phase,
                source: egui::MouseWheelSource::Trackpad,
                modifiers: Modifiers::NONE,
            }]);
            window.step(vec![]);
            assert_eq!(window.find("到底部"), Some(before));
        }
    }

    #[test]
    fn back_ignores_links_that_went_nowhere() {
        let mut window = two_documents("back-nowhere");
        window.click_text("開乙");
        window.app.activate(0);
        window.settle();
        window.click_text("不存在的標題");
        assert_eq!(
            window
                .app
                .win
                .visits
                .back(|_| false)
                .map(|v| v.path.ends_with("a.md")),
            Some(true)
        );
        // 捲到別處後點不存在的標題，再返回：那一筆就是現在這裡，直接回到更早的地方
        window.key(Modifiers::NONE, Key::End);
        window.app.remember_place();
        window.click_title(BACK);
        assert_eq!(window.current(), ("a.md".to_owned(), 0.0));
    }

    #[test]
    fn pinning_tells_the_window_and_is_saved() {
        let mut window = two_documents("pin");
        window.click_title(PIN);
        let level = |on| ViewportCommand::WindowLevel(on);
        let commands = &window.commands;
        assert!(
            commands.contains(&level(egui::WindowLevel::AlwaysOnTop)),
            "{commands:?}"
        );
        assert!(window.saved().always_on_top);
        window.key(Modifiers::COMMAND, Key::P);
        let commands = &window.commands;
        assert!(
            commands.contains(&level(egui::WindowLevel::Normal)),
            "{commands:?}"
        );
        assert!(!window.saved().always_on_top);
    }

    #[test]
    fn capture_switch_never_claims_more_than_the_system_did() {
        assert!(capture_outcome(true, Some(Capture::Hidden)).0);
        let black = capture_outcome(true, Some(Capture::Black));
        assert!(black.0 && black.1.contains("一塊黑"));
        for failed in [Some(Capture::Visible), None] {
            let (hidden, message) = capture_outcome(true, failed);
            assert!(!hidden && message.starts_with("無法排除"), "{message}");
        }
        assert!(!capture_outcome(false, Some(Capture::Visible)).0);
        // 沒有真的視窗，一定失敗：按鈕不亮、不寫設定、狀態列說明
        let mut window = two_documents("capture");
        window.click_title(CAPTURE);
        assert!(!window.app.win.capture_hidden && !window.saved().exclude_from_capture);
        assert!(window.find("無法排除於錄影擷取：這個系統不支援").is_some());
        // 上次存的是開著、這次沒生效：按鈕不亮，但不把存好的設定改掉
        window.app.prefs.exclude_from_capture = true;
        window.app.save_prefs();
        window.click_title(CAPTURE);
        assert!(!window.app.win.capture_hidden && window.saved().exclude_from_capture);
        // 已經藏起來的，按一下恢復
        window.app.win.capture_hidden = true;
        window.app.prefs.exclude_from_capture = true;
        window.click_title(CAPTURE);
        assert!(!window.app.win.capture_hidden && !window.saved().exclude_from_capture);
        assert!(
            window
                .find("已恢復：錄影與截圖可以擷取本程式的視窗")
                .is_some()
        );
    }

    #[test]
    fn settings_panel_covers_the_page_and_closes_again() {
        let mut window = two_documents("panel");
        let link = "到底部";
        assert!(window.find(link).is_some() && window.find("恢復預設值").is_none());
        window.key(Modifiers::COMMAND, Key::Comma);
        assert!(window.find(link).is_none() && window.find("外觀").is_some());
        // 方向鍵不會捲動被蓋住的文件
        window.key(Modifiers::NONE, Key::End);
        window.key(Modifiers::NONE, Key::Escape);
        assert!(!window.app.win.settings_open);
        assert_eq!(window.current(), ("a.md".to_owned(), 0.0), "Esc 只關面板");
        // 齒輪和關閉鈕
        window.click_title(SETTINGS);
        assert!(window.app.win.settings_open);
        window.click(pos2(980.0 - 25.0, 36.0 + 21.0));
        assert!(!window.app.win.settings_open);
        // 搜尋列和面板不會同時開著
        window.key(Modifiers::COMMAND, Key::F);
        window.key(Modifiers::COMMAND, Key::Comma);
        assert!(window.app.win.settings_open && !window.app.win.find.visible);
        window.key(Modifiers::COMMAND, Key::F);
        assert!(!window.app.win.settings_open && window.app.win.find.visible);
        // 從外面開檔案時收起來，才看得到開了什麼
        window.key(Modifiers::COMMAND, Key::Comma);
        let path = window.folder.join("a.md");
        window.app.open_path(&path, None);
        assert!(!window.app.win.settings_open, "已經開著的檔案");
        window.key(Modifiers::COMMAND, Key::Comma);
        let path = window.folder.join("b.md");
        window.app.open_path(&path, None);
        assert!(!window.app.win.settings_open, "新的分頁");
    }

    #[test]
    fn every_setting_applies_and_is_saved() {
        let mut window = two_documents("settings");
        window
            .app
            .set_theme_mode(&window.ctx.clone(), ThemeMode::Light);
        window.height = 1000.0; // 每一列都看得到
        window.key(Modifiers::COMMAND, Key::Comma);
        window.click_text("深色");
        assert_eq!(
            (window.app.theme, window.saved().theme_mode),
            (Theme::Dark, ThemeMode::Dark)
        );
        // 字級的加減鈕在數字兩邊
        let value = window.find("11 pt").unwrap().center();
        window.click(value + vec2(41.0, 0.0));
        assert_eq!(window.saved().font_pt, 12.0);
        window.click(value - vec2(41.0, 0.0));
        window.click(value - vec2(41.0, 0.0));
        assert_eq!(window.saved().font_pt, 10.0);
        window.click_text("寬鬆 188%");
        window.click_text("不限");
        for text in [
            "自動重載",
            "釘選最上層",
            "顯示狀態列",
            "開啟前詢問",
            "還原上次分頁",
        ] {
            window.click_text(text);
        }
        let changed = Prefs {
            theme_mode: ThemeMode::Dark,
            font_pt: 10.0,
            line_height_percent: 188,
            content_width: 0,
            status_visible: false,
            auto_reload: false,
            confirm_links: true,
            restore_tabs: true,
            always_on_top: true,
            ..Prefs::default()
        };
        assert_eq!(window.app.prefs, changed);
        assert_eq!(window.saved(), changed);
        assert!(window.app.watcher.is_none(), "不監看了");

        // 恢復預設值：錄影排除不在面板上，不動它
        window.app.prefs.exclude_from_capture = true;
        window.app.prefs.find.whole_words = true;
        window.app.settings.set(settings::KEY_OPEN_TABS, "x");
        window.click_text("恢復預設值");
        let defaults = Prefs {
            exclude_from_capture: true,
            ..Prefs::default()
        };
        assert_eq!(window.app.prefs, defaults);
        assert_eq!(window.saved(), defaults);
        assert!(window.app.watcher.is_some(), "又開始監看");
        let tabs = window.app.settings.get(settings::KEY_OPEN_TABS);
        assert_eq!(tabs, None, "不還原分頁就不留清單");
        let normal = ViewportCommand::WindowLevel(egui::WindowLevel::Normal);
        assert!(window.commands.contains(&normal), "取消釘選");
    }

    #[test]
    fn following_the_system_again_ignores_the_locked_color() {
        // 鎖定過深淺色之後，視窗系統回報的是鎖定時的顏色；改回跟隨系統要看系統真正的設定
        let Some(real) = theme::system_theme() else {
            return; // 沒有這個設定的系統
        };
        let mut window = two_documents("follow");
        let locked = real.other();
        window
            .app
            .set_theme_mode(&window.ctx.clone(), locked.mode());
        window.system_theme = Some(match locked {
            Theme::Dark => egui::Theme::Dark,
            Theme::Light => egui::Theme::Light,
        });
        window.settle();
        assert_eq!(window.app.theme, locked);
        window.key(Modifiers::COMMAND, Key::Comma);
        window.click_text("跟隨系統");
        assert_eq!(window.app.theme, real);
    }

    #[test]
    fn font_buttons_stop_at_the_limits() {
        let prefs = Prefs {
            font_pt: config::MAX_FONT_PT,
            ..Prefs::default()
        };
        let mut window = Window::open("font", &[("a.md", "# 甲\n")], &prefs);
        window.key(Modifiers::COMMAND, Key::Comma);
        let value = window.find("30 pt").unwrap().center();
        window.click(value + vec2(41.0, 0.0));
        assert_eq!(window.app.prefs.font_pt, 30.0);
        window.click(value - vec2(41.0, 0.0));
        assert_eq!(window.app.prefs.font_pt, 29.0);
    }

    #[test]
    fn external_links_are_confirmed_when_asked_to() {
        let text = "# 甲\n\n[網站](https://example.invalid/page)\n\n[到乙](b.md)\n";
        let prefs = Prefs {
            confirm_links: true,
            ..Prefs::default()
        };
        let files = [("a.md", text), ("b.md", "# 乙\n")];
        let mut window = Window::open("confirm", &files, &prefs);
        let question = "要用預設瀏覽器開啟這個連結嗎？";
        window.click_text("網站");
        assert!(window.find(question).is_some());
        assert!(window.find("https://example.invalid/page").is_some());
        // 對話框開著：底下的連結點不到，快捷鍵也不會動到分頁
        window.click_text("到乙");
        window.key(Modifiers::COMMAND, Key::T);
        assert_eq!(window.names(), ["a.md"]);
        window.key(Modifiers::NONE, Key::Escape);
        assert!(window.find(question).is_none());
        assert_eq!(window.names(), ["a.md"], "Esc 只關對話框");
        let cancelled = "已取消開啟連結：https://example.invalid/page";
        assert_eq!(window.app.win.status_message.as_deref(), Some(cancelled));
        window.click_text("網站");
        window.click_text("取消");
        assert!(window.app.win.confirm_link.is_none());
        // 文件之間的連結不問
        window.click_text("到乙");
        assert_eq!(window.names(), ["a.md", "b.md"]);
    }

    #[test]
    fn digits_are_grouped_by_thousands() {
        assert_eq!(group_digits(0), "0");
        assert_eq!(group_digits(999), "999");
        assert_eq!(group_digits(1000), "1,000");
        assert_eq!(group_digits(1234567), "1,234,567");
    }
}
