//! 多視窗：視窗清單、開新視窗、關視窗，以及把框架的每個視窗接到主程式
//! （對應 `window_manager.py` 的登記與 `viewer.py` 的 `closeEvent`）。
//!
//! 框架只認得「第一個視窗」：它一關，整個程式就結束，其他視窗都是掛在它底下的。
//! 所以使用者先關掉第一個視窗、別的視窗還開著時，它只是藏起來撐著整個程式
//! （這時視窗清單裡已經沒有它，`root_window` 回傳 0），等最後一個視窗也關了才真的關。

use std::sync::{Arc, Mutex, MutexGuard, PoisonError};

use eframe::egui::{self, ViewportCommand, ViewportId};

use super::{ReadmdApp, Tab, Win};
use crate::ipc::BurstRouter;
use crate::{config, icons, settings, tabs, win32};

/// 新視窗先建在這裡（螢幕外），畫好第一幀才搬到該出現的地方。
pub(super) const OFFSCREEN: [f32; 2] = [-20_000.0, -20_000.0];

/// 交給框架的外殼。主程式放在鎖裡：其他視窗的畫面由框架另外回呼，拿不到 `&mut ReadmdApp`。
/// 所有回呼都在主執行緒上輪流跑，這把鎖不會真的有人搶。
pub struct Shell(Arc<Mutex<ReadmdApp>>);

impl Shell {
    pub fn new(app: ReadmdApp) -> Self {
        Self(Arc::new(Mutex::new(app)))
    }

    #[cfg(test)]
    pub(super) fn with<R>(&self, read: impl FnOnce(&ReadmdApp) -> R) -> R {
        read(&lock(&self.0))
    }
}

fn lock(app: &Mutex<ReadmdApp>) -> MutexGuard<'_, ReadmdApp> {
    app.lock().unwrap_or_else(PoisonError::into_inner)
}

impl eframe::App for Shell {
    fn logic(&mut self, ctx: &egui::Context, frame: &mut eframe::Frame) {
        eframe::App::logic(&mut *lock(&self.0), ctx, frame);
    }

    fn ui(&mut self, ui: &mut egui::Ui, frame: &mut eframe::Frame) {
        // 鎖只握到第一個視窗畫完：登記其他視窗時不能握著（測試用的環境會當場回呼）
        let children = {
            let mut app = lock(&self.0);
            app.adopt_new_windows(ui.ctx());
            eframe::App::ui(&mut *app, ui, frame);
            app.child_windows()
        };
        // 其他視窗每一幀都要登記一次，沒登記的框架會關掉
        for (id, viewport, builder) in children {
            let app = Arc::clone(&self.0);
            ui.ctx()
                .show_viewport_deferred(viewport, builder, move |ui, _class| {
                    lock(&app).child_ui(id, ui);
                });
        }
    }

    fn on_exit(&mut self, gl: Option<&eframe::glow::Context>) {
        eframe::App::on_exit(&mut *lock(&self.0), gl);
    }
}

impl ReadmdApp {
    pub fn into_shell(self) -> Shell {
        Shell::new(self)
    }

    pub(super) fn windows(&self) -> impl Iterator<Item = &Win> {
        std::iter::once(&self.win).chain(&self.others)
    }

    pub(super) fn windows_mut(&mut self) -> impl Iterator<Item = &mut Win> {
        std::iter::once(&mut self.win).chain(&mut self.others)
    }

    pub(super) fn window(&self, id: u64) -> Option<&Win> {
        self.windows().find(|w| w.id == id)
    }

    /// 把編號 `id` 的視窗換成正在處理的視窗；沒有這個視窗（已經關了）就回傳 `false`。
    pub(super) fn switch_to(&mut self, id: u64) -> bool {
        if self.win.id == id {
            return true;
        }
        match self.others.iter().position(|w| w.id == id) {
            Some(index) => {
                std::mem::swap(&mut self.win, &mut self.others[index]);
                true
            }
            None => false,
        }
    }

    /// 對每個視窗各做一次 `each`（輪流換成正在處理的視窗，做完換回來）。`each` 不能開關視窗。
    pub(super) fn each_window(&mut self, mut each: impl FnMut(&mut Self)) {
        each(self);
        for index in 0..self.others.len() {
            std::mem::swap(&mut self.win, &mut self.others[index]);
            each(self);
            std::mem::swap(&mut self.win, &mut self.others[index]);
        }
    }

    /// 對正在處理的視窗下指令。不能用「目前這個視窗」的版本：
    /// 外部事件是在第一個視窗的那一輪處理的，要動的卻可能是別的視窗。
    pub(super) fn send(&self, ctx: &egui::Context, command: ViewportCommand) {
        ctx.send_viewport_cmd_to(self.win.viewport, command);
    }

    /// 設定改了、檔案變了：每個視窗都要重畫。
    pub(super) fn repaint_all(&self, ctx: &egui::Context) {
        for window in self.windows() {
            ctx.request_repaint_of(window.viewport);
        }
    }

    /// 第一個視窗以外的視窗：（編號、框架的識別碼、建立時的設定）。
    pub(super) fn child_windows(&self) -> Vec<(u64, ViewportId, egui::ViewportBuilder)> {
        self.windows()
            .filter_map(|w| Some((w.id, w.viewport, w.builder.clone()?)))
            .collect()
    }

    /// 開一個新視窗放這個分頁（`create_window(adopt=, near=)`）。`origin` 是視窗左上角在螢幕上的位置。
    /// 不還原上次的分頁，也不套用上次的最大化：拖到哪就落在哪。
    pub(super) fn new_window(
        &mut self,
        ctx: &egui::Context,
        tab: Tab,
        origin: Option<(i32, i32)>,
    ) -> u64 {
        self.next_window += 1;
        let id = self.next_window;
        let probe = format!("readmd-window-{}-{id}", std::process::id());
        let (min_w, min_h) = config::MIN_WINDOW;
        let mut builder = egui::ViewportBuilder::default()
            .with_title(&probe)
            .with_min_inner_size([min_w, min_h])
            .with_inner_size([config::DEFAULT_WINDOW.0, config::DEFAULT_WINDOW.1])
            // 框架建立視窗時是先顯示、再設大小和位置：不藏起來的話，會先在系統給的預設位置閃一下。
            // 找到它之後才顯示（見 `adopt_new_windows`）
            .with_visible(false)
            .with_decorations(false)
            .with_icon(icons::window_icon())
            .with_drag_and_drop(true);
        if origin.is_some() {
            builder = builder.with_position(OFFSCREEN);
        }
        if self.prefs.always_on_top {
            builder = builder.with_always_on_top();
        }
        let viewport = ViewportId::from_hash_of(("readmd-window", id));
        let mut win = Win::new(id, viewport, self.prefs.find, self.prefs.always_on_top);
        win.builder = Some(builder);
        win.probe_title = Some(probe);
        win.place = origin;
        win.tabs.push(tab);
        self.others.push(win);
        self.last_active = id;
        self.sync_watch();
        // 新視窗要等第一個視窗那一輪去登記才會出現
        ctx.request_repaint_of(ViewportId::ROOT);
        id
    }

    /// 框架要畫編號 `id` 的視窗。
    pub(super) fn child_ui(&mut self, id: u64, ui: &mut egui::Ui) {
        let ctx = ui.ctx().clone();
        self.adopt_new_windows(&ctx);
        if !self.switch_to(id) {
            return; // 已經關了，只是框架還沒收到
        }
        self.place_window(&ctx);
        if ctx.input(|i| i.viewport().close_requested()) {
            self.window_close_requested(&ctx);
            if self.win.id != id {
                return;
            }
        }
        self.window_ui(ui);
    }

    /// 剛建好、還藏著的新視窗：找到視窗代碼、套上圓角和錄影排除，然後才顯示。
    /// 藏著的視窗自己很久才輪到畫一次，所以不等它，由任何一個視窗的那一輪來做。
    pub(super) fn adopt_new_windows(&mut self, ctx: &egui::Context) {
        let exclude = self.prefs.exclude_from_capture;
        let mut waiting = false;
        for win in self.windows_mut() {
            let Some(probe) = win.probe_title.as_ref().filter(|_| win.hwnd.is_none()) else {
                continue;
            };
            let Some(hwnd) = win32::find_own_window(probe) else {
                waiting = true;
                continue;
            };
            win.hwnd = Some(hwnd);
            win32::round_window(hwnd);
            if exclude {
                win.capture_hidden = super::capture_of(win, true).0;
            }
            // 用框架的指令顯示：直接叫系統顯示的話，框架以為它還藏著，之後改別的屬性會又把它藏起來
            ctx.send_viewport_cmd_to(win.viewport, ViewportCommand::Visible(true));
            ctx.request_repaint_of(win.viewport);
        }
        if waiting && !ctx.embed_viewports() {
            ctx.request_repaint_of(ViewportId::ROOT);
        }
    }

    /// 新視窗的頭幾幀：畫好了再把它從螢幕外搬到該出現的地方。
    fn place_window(&mut self, ctx: &egui::Context) {
        if self.awaiting_native_window() {
            return;
        }
        self.win.frames = self.win.frames.saturating_add(1);
        // 第一幀已經畫在螢幕外的視窗上了，現在搬過來不會露出還沒畫的空白
        if self.win.frames >= 2
            && let Some(hwnd) = self.win.hwnd
            && let Some((x, y)) = self.win.place.take()
        {
            win32::move_window(hwnd, x, y);
        }
        if self.win.place.is_some() {
            ctx.request_repaint();
        }
    }

    /// 新視窗還在用暫時的標題等著被找到：這時不能換標題。
    pub(super) fn awaiting_native_window(&self) -> bool {
        self.win.probe_title.is_some() && self.win.hwnd.is_none()
    }

    // ------------------------------------------------------------ 關視窗

    /// 使用者要關正在處理的視窗（標題列的叉、Alt+F4、最後一個分頁被關掉）。
    pub(super) fn window_close_requested(&mut self, ctx: &egui::Context) {
        if self.quitting {
            return;
        }
        if self.win.ask.is_some() {
            // 還在問要不要存：等使用者回答
            self.keep_open(ctx);
            return;
        }
        self.close_window_asking(ctx, Vec::new());
    }

    /// 關視窗之前，還沒存的貼上分頁一個一個問（`closeEvent`）；`answered` 是已經回答「不儲存」的。
    /// 都問完了才真的關。
    pub(super) fn close_window_asking(&mut self, ctx: &egui::Context, answered: Vec<u64>) {
        let tabs = self.win.tabs.iter().map(|t| (t.id, t.needs_save()));
        if let Some(tab) = tabs::next_to_ask(tabs, &answered) {
            self.keep_open(ctx);
            self.cancel_drag(ctx);
            self.start_ask(tab, super::pasted::Goal::CloseWindow { answered });
            return;
        }
        self.close_window(ctx);
    }

    /// 第一個視窗被要求關閉時，框架這一幀結束就會結束程式，除非說不要。
    fn keep_open(&self, ctx: &egui::Context) {
        if self.win.viewport == ViewportId::ROOT {
            self.send(ctx, ViewportCommand::CancelClose);
        }
    }

    /// 關掉正在處理的視窗。位置、大小、開著的分頁在這時存：最後關的那個視窗說了算。
    pub(super) fn close_window(&mut self, ctx: &egui::Context) {
        self.cancel_drag(ctx);
        self.save_window_state();
        if self.others.is_empty() {
            // 最後一個視窗：整個程式結束。立刻停止接轉交（原版 lastWindowClosed → server.close）：
            // 晚一步送來的檔案若還連得上，會被這個正在結束的行程吞掉、什麼都不開；
            // 管道一關，新行程連不上就會自己開視窗
            self.quitting = true;
            self.server = None;
            ctx.send_viewport_cmd_to(ViewportId::ROOT, ViewportCommand::Close);
            return;
        }
        // 第一個視窗不能真的關（它一關程式就結束），其他視窗則要等第一個視窗那一輪、
        // 框架才知道它不在了：都先藏起來
        self.keep_open(ctx);
        self.send(ctx, ViewportCommand::Visible(false));
        let Some(next) = self.others.pop() else {
            return;
        };
        let gone = std::mem::replace(&mut self.win, next);
        if self.burst_target == gone.id {
            // 這一批檔案的目的地沒了：之後送來的當成新的一批
            self.burst = BurstRouter::default();
        }
        if self.last_active == gone.id {
            self.last_active = self.win.id;
        }
        if self
            .pending_drop
            .as_ref()
            .is_some_and(|(tab, _)| gone.tabs.iter().any(|t| t.id == *tab))
        {
            self.pending_drop = None;
        }
        drop(gone);
        self.sync_watch();
        ctx.request_repaint_of(ViewportId::ROOT);
    }

    /// 把正在處理的視窗的位置、大小和開著的分頁寫進設定（`closeEvent`、`_save_session`）。
    /// 分頁都搬去別的視窗的空視窗不寫分頁清單：寫了會把還有分頁的那個視窗要存的清掉。
    pub(super) fn save_window_state(&mut self) {
        let win = &self.win;
        self.settings.set(settings::KEY_MAXIMIZED, win.maximized);
        if !win.maximized
            && let Some(geometry) = win.geometry
        {
            self.settings
                .set(settings::KEY_GEOMETRY, settings::format_geometry(geometry));
        }
        if self.prefs.restore_tabs && !win.tabs.is_empty() {
            let paths: Vec<String> = win
                .tabs
                .iter()
                .filter_map(|t| t.path.as_ref())
                .map(|p| p.display().to_string())
                .collect();
            let active = win.tabs[win.active]
                .path
                .as_ref()
                .map(|p| p.display().to_string())
                .and_then(|p| paths.iter().position(|q| *q == p))
                .unwrap_or(0);
            self.settings.set_list(settings::KEY_OPEN_TABS, &paths);
            self.settings.set(settings::KEY_ACTIVE_TAB, active);
        }
        let _ = self.settings.save();
    }

    /// 第一個視窗被要求關閉（每一幀在畫面之前檢查：不回答的話框架這一幀就結束程式）。
    pub(super) fn root_close_requested(&mut self, ctx: &egui::Context) {
        if self.quitting {
            return;
        }
        if !self.switch_to(self.root_window()) {
            // 藏著的第一個視窗被要求關閉（例如系統要整個程式結束）：還有別的視窗開著，不能走
            ctx.send_viewport_cmd_to(ViewportId::ROOT, ViewportCommand::CancelClose);
            return;
        }
        self.window_close_requested(ctx);
    }

    /// 第一個視窗的編號（它關了之後沒有這個視窗，回傳 0）。
    pub(super) fn root_window(&self) -> u64 {
        self.windows()
            .find(|w| w.viewport == ViewportId::ROOT)
            .map_or(0, |w| w.id)
    }
}
