//! 把分頁拖出分頁列：拆成新視窗，或併進別的視窗（對應 `tab_bar.py` 的拖曳手勢、`DragGhost`，
//! 以及 `viewer.py` 的 `_drag_intent_at`、`_on_tab_detached`、`take_tab`、`adopt_tab`）。
//! 判斷規則在 `crate::drag`，這裡負責問系統、畫縮影、搬分頁。
//!
//! 在分頁列內左右拖曳重排沒有做。

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::Duration;

use eframe::egui::{
    self, Color32, CursorIcon, FontId, Pos2, Rect, Stroke, StrokeKind, Vec2, ViewportCommand,
    ViewportId, pos2, vec2,
};

use super::{ReadmdApp, TAB_HEIGHT, TAB_LABEL_WIDTH, Tab, elide_middle};
use crate::drag::{self, Intent, Layer, ScreenRect, Target, WindowShape, Zone};
use crate::tabs;
use crate::theme::Theme;
use crate::win32;

/// 分頁和徽章之間的空隙。
const BADGE_GAP: f32 = 4.0;
/// 等縮影第一次畫好的期間，來源視窗隔多久自己再看一次。
const GHOST_POLL: Duration = Duration::from_millis(50);
/// 縮影視窗的大小上限（徽章最寬的那一種也放得下；真正露出來的範圍由 `set_shape` 決定）。
const GHOST_SIZE: Vec2 = vec2(220.0, TAB_HEIGHT + BADGE_GAP + 30.0);

/// 分頁列在視窗裡的位置（實體像素，相對視窗內容的左上角）。
pub(super) struct BarShape {
    /// 左、上、右、下。
    pub(super) bar: [i32; 4],
    /// 各個分頁中線的 x。
    pub(super) centers: Vec<i32>,
}

/// 正在拖的分頁。
pub(super) struct TabDrag {
    tab: u64,
    name: String,
    /// 按下時抓在分頁的哪裡、分頁多大（點）。
    grab: Vec2,
    size: Vec2,
    ghost: Option<Ghost>,
    /// 拖曳中為了讓使用者看得到而疊上來的目標視窗。
    raised: Option<u64>,
    /// 光疊上來還看不到（被釘選的視窗蓋著）、所以暫時釘在最上層的視窗。
    pinned: Vec<u64>,
}

impl TabDrag {
    pub(super) fn new(tab: u64, name: String, grab: Vec2, size: Vec2) -> Self {
        Self {
            tab,
            name,
            grab,
            size,
            ghost: None,
            raised: None,
            pinned: Vec::new(),
        }
    }
}

/// 跟著游標的縮影：一個不收滑鼠、永遠在最上層的小視窗。
struct Ghost {
    viewport: ViewportId,
    builder: egui::ViewportBuilder,
    title: String,
    shared: Arc<GhostShared>,
    alpha: Option<u8>,
    intent: Option<Intent>,
}

/// 縮影自己那一輪畫面寫、來源視窗讀的狀態。
#[derive(Default)]
struct GhostShared {
    /// 縮影的視窗代碼（0＝還沒建好）。
    hwnd: AtomicU64,
    /// 已經套上形狀畫過一次（之前留在螢幕外，不讓使用者看到還沒畫好的樣子）。
    painted: AtomicBool,
    /// 上一次套用的形狀是照哪個意圖、哪個縮放比例算的。
    shape: AtomicU64,
}

/// 縮影要畫成什麼樣子。
#[derive(Clone)]
struct GhostLook {
    name: String,
    tab_width: f32,
    theme: Theme,
    intent: Intent,
    /// 來源視窗；縮影第一次畫好時叫它來把縮影搬到游標旁。
    source: ViewportId,
    shared: Arc<GhostShared>,
}

/// 放開之後要做的事。
#[derive(Debug, Clone, Copy, PartialEq)]
pub(super) enum Landing {
    /// 併進這個視窗，插在第 `index` 個分頁之前。
    Merge { window: u64, index: usize },
    /// 拆成新視窗；`cursor` 是放開時游標在螢幕上的位置，`scale` 是每點幾個像素。
    Detach { cursor: (i32, i32), scale: f32 },
}

/// 這一刻游標在哪、放開會怎樣。
struct Verdict {
    cursor: (i32, i32),
    zone: Zone,
    target: Option<Target>,
}

impl ReadmdApp {
    /// 按著分頁拖動了：開始一次拖曳。
    pub(super) fn begin_drag(&mut self, tab: u64, name: String, grab: Vec2, size: Vec2) {
        if self.win.drag.is_none() {
            self.win.drag = Some(TabDrag::new(tab, name, grab, size));
        }
    }

    /// 每一幀：拖曳中就更新縮影、徽章、目標視窗上的指示線；放開了就決定要做什麼。
    pub(super) fn drive_drag(&mut self, ctx: &egui::Context) {
        let Some(drag) = &self.win.drag else {
            return;
        };
        let tab = drag.tab;
        if !self.win.tabs.iter().any(|t| t.id == tab) {
            // 拖到一半分頁被關了（中鍵、Ctrl+W）
            self.cancel_drag(ctx);
            return;
        }
        let scale = ctx.pixels_per_point();
        let verdict = self.verdict(scale);
        if !ctx.input(|i| i.pointer.primary_down()) {
            // 用放開這一刻的位置重新判斷，不看拖曳途中的狀態：兩個視窗緊鄰時，
            // 游標已經在對方的分頁列上、卻還沒離開自己的容忍帶，也要能合併
            let drop = verdict.and_then(|v| self.decide(&v, scale));
            self.cancel_drag(ctx);
            self.pending_drop = drop.map(|drop| (tab, drop));
            return;
        }
        let Some(verdict) = verdict else {
            return;
        };
        let intent = drag::intent(verdict.zone, verdict.target.is_some(), self.win.tabs.len());
        self.show_markers(ctx, verdict.target.as_ref());
        self.reveal_target(verdict.target.as_ref());
        if verdict.zone == Zone::Away {
            ctx.set_cursor_icon(CursorIcon::Grabbing);
        }
        self.update_ghost(ctx, &verdict, intent, scale);
    }

    /// 取消進行中的拖曳（放開之後的收尾也走這裡）：清掉指示線、還原暫時釘選的視窗、
    /// 把來源視窗疊回去。縮影不再登記，框架下一幀就關掉它。
    ///
    /// 關分頁、關視窗之前都要先呼叫：拖曳中用中鍵關掉被拖的分頁不會經過放開。
    pub(super) fn cancel_drag(&mut self, ctx: &egui::Context) {
        let Some(drag) = self.win.drag.take() else {
            return;
        };
        for id in &drag.pinned {
            if let Some(window) = self.window(*id)
                && let Some(hwnd) = window.hwnd
            {
                win32::set_topmost(hwnd, window.pinned);
            }
        }
        self.show_markers(ctx, None);
        // 放開在目標上時，接著的合併會再把目標叫到最前面；放開在別處時，
        // 來源不該被自己發起的拖曳壓到後面
        if drag.raised.is_some_and(|id| id != self.win.id)
            && let Some(hwnd) = self.win.hwnd
        {
            win32::raise(hwnd);
        }
        ctx.request_repaint();
    }

    /// 所有看得到的視窗在螢幕上的樣子，最後用過的排最前面。
    fn window_shapes(&self) -> Vec<(WindowShape, u64)> {
        let mut shapes: Vec<(WindowShape, u64)> = self
            .windows()
            .filter_map(|w| {
                let hwnd = w.hwnd.filter(|hwnd| win32::is_shown(*hwnd))?;
                let bar = w.bar.as_ref()?;
                let (x, y) = win32::client_origin(hwnd)?;
                let [left, top, right, bottom] = win32::window_rect(hwnd)?;
                let shape = WindowShape {
                    id: w.id,
                    frame: ScreenRect {
                        left,
                        top,
                        right,
                        bottom,
                    },
                    bar: ScreenRect {
                        left: x + bar.bar[0],
                        top: y + bar.bar[1],
                        right: x + bar.bar[2],
                        bottom: y + bar.bar[3],
                    },
                    tab_centers: bar.centers.iter().map(|c| x + c).collect(),
                };
                Some((shape, hwnd))
            })
            .collect();
        shapes.sort_by_key(|(shape, _)| shape.id != self.last_active);
        shapes
    }

    fn verdict(&self, scale: f32) -> Option<Verdict> {
        let cursor = win32::cursor_pos()?;
        let known = self.window_shapes();
        let shapes: Vec<WindowShape> = known.iter().map(|(shape, _)| shape.clone()).collect();
        let source = shapes.iter().find(|s| s.id == self.win.id)?;
        let margin = (drag::TEAR_OFF_MARGIN * scale).round() as i32;
        let zone = drag::zone(source.bar, margin, cursor);
        let target = (zone != Zone::OnBar)
            .then(|| {
                // 自家不是閱讀器的視窗（縮影、藏起來的第一個視窗）略過；別的程式的視窗擋住
                let stack: Vec<Layer> = win32::stack_at(cursor)
                    .into_iter()
                    .filter_map(|(hwnd, ours)| {
                        if !ours {
                            return Some(Layer::Foreign);
                        }
                        let own = known.iter().find(|(_, h)| *h == hwnd)?;
                        Some(Layer::Own(own.0.id))
                    })
                    .collect();
                drag::drop_target(&stack, &shapes, self.win.id, cursor, margin)
            })
            .flatten();
        Some(Verdict {
            cursor,
            zone,
            target,
        })
    }

    /// 現在放開要做什麼。和徽章寫的一定是同一件事。
    fn decide(&self, verdict: &Verdict, scale: f32) -> Option<Landing> {
        let has_target = verdict.target.is_some();
        match drag::intent(verdict.zone, has_target, self.win.tabs.len()) {
            Intent::Nothing => None,
            Intent::Merge => verdict.target.as_ref().map(|t| Landing::Merge {
                window: t.window,
                index: t.index,
            }),
            Intent::Detach => Some(Landing::Detach {
                cursor: verdict.cursor,
                scale,
            }),
        }
    }

    /// 只在目標視窗的分頁列上畫插入位置的指示線，其餘視窗清掉。
    fn show_markers(&mut self, ctx: &egui::Context, target: Option<&Target>) {
        for window in self.windows_mut() {
            let marker = target.filter(|t| t.window == window.id).map(|t| t.index);
            if window.insert_marker != marker {
                window.insert_marker = marker;
                ctx.request_repaint_of(window.viewport);
            }
        }
    }

    /// 目標的分頁列被自家視窗蓋住（多半就是來源視窗）：先把目標疊上來，使用者放開前看得到
    /// 那條分頁列和指示線，不是併進一個看不見的地方。目標換了才做一次。
    fn reveal_target(&mut self, target: Option<&Target>) {
        let Some(target) = target.filter(|t| !t.above.is_empty()) else {
            return;
        };
        if self.win.drag.as_ref().and_then(|d| d.raised) == Some(target.window) {
            return;
        }
        let hwnd_of = |id: &u64| self.window(*id).and_then(|w| w.hwnd);
        let Some(hwnd) = hwnd_of(&target.window) else {
            return;
        };
        win32::raise(hwnd);
        // 蓋住它的若是釘選在最上層的視窗，光疊上來還是在底下：暫時也釘上去，拖曳結束時還原
        let above = target.above.iter().filter_map(hwnd_of);
        let pin = drag::needs_pin(win32::is_topmost(hwnd), above.map(win32::is_topmost))
            && win32::set_topmost(hwnd, true);
        if let Some(drag) = &mut self.win.drag {
            drag.raised = Some(target.window);
            if pin {
                drag.pinned.push(target.window);
            }
        }
    }

    /// 縮影：離開自己的分頁列才出現，之後跟著游標走，回到分頁列上就收到螢幕外。
    fn update_ghost(&mut self, ctx: &egui::Context, verdict: &Verdict, intent: Intent, scale: f32) {
        if ctx.embed_viewports() {
            return; // 沒有真的視窗可以開（測試）
        }
        let theme = self.theme;
        let capture_hidden = self.win.capture_hidden;
        let source = self.win.viewport;
        let Some(drag) = &mut self.win.drag else {
            return;
        };
        if drag.ghost.is_none() && verdict.zone == Zone::OnBar {
            return;
        }
        let tab = drag.tab;
        let ghost = drag.ghost.get_or_insert_with(|| Ghost::new(tab));
        let look = GhostLook {
            name: drag.name.clone(),
            tab_width: drag.size.x,
            theme,
            intent,
            source,
            shared: Arc::clone(&ghost.shared),
        };
        // 每一幀都要登記，沒登記的框架會關掉
        ctx.show_viewport_deferred(ghost.viewport, ghost.builder.clone(), move |ui, _class| {
            paint_ghost(ui, &look);
        });
        let mut hwnd = ghost.shared.hwnd.load(Ordering::Relaxed);
        if hwnd == 0 {
            // 這一幀結束時框架才真的建立它，下一幀找得到
            let Some(found) = win32::find_own_window(&ghost.title) else {
                ctx.request_repaint();
                return;
            };
            // 還藏著的時候改成縮影該有的樣子，再顯示出來（在螢幕外）
            win32::make_ghost(found);
            win32::set_alpha(found, drag::ghost_alpha(intent));
            if capture_hidden {
                // 來源視窗不給錄影：縮影上有檔名，也不能露出來
                win32::set_capture_hidden(found, true);
            }
            win32::show_inactive(found);
            ghost.shared.hwnd.store(found, Ordering::Relaxed);
            hwnd = found;
            ctx.request_repaint_of(ghost.viewport);
        }
        if ghost.intent != Some(intent) {
            ghost.intent = Some(intent);
            // 徽章要重畫。不收滑鼠的視窗要等這個程式底下的視窗都畫完才輪得到畫，
            // 而拖曳中來源視窗一直在重畫：先讓它恢復正常，畫完它自己會改回去（見 `paint_ghost`）
            win32::set_click_through(hwnd, false);
            ctx.request_repaint_of(ghost.viewport);
        }
        if !ghost.shared.painted.load(Ordering::Relaxed) {
            // 第一次還沒畫好：留在螢幕外，等它畫完再搬過來。它畫完會叫醒這個視窗；
            // 這裡不能一直要求重畫等它，萬一沒叫到，過一下再來看一次就好
            ctx.request_repaint_after(GHOST_POLL);
            return;
        }
        let alpha = drag::ghost_alpha(intent);
        if ghost.alpha != Some(alpha) {
            ghost.alpha = Some(alpha);
            win32::set_alpha(hwnd, alpha);
        }
        let px = |points: f32| (points * scale).round() as i32;
        let (x, y) = if verdict.zone == Zone::OnBar {
            (
                px(super::multi::OFFSCREEN[0]),
                px(super::multi::OFFSCREEN[1]),
            )
        } else {
            drag::ghost_origin(
                verdict.cursor,
                (px(drag.grab.x), px(drag.grab.y)),
                (px(drag.size.x), px(drag.size.y)),
            )
        };
        win32::move_window(hwnd, x, y);
    }

    // ------------------------------------------------------------ 搬分頁

    /// 這個視窗這一幀畫完了：放開拖曳時決定的事現在做（可能會關掉這個視窗）。
    pub(super) fn finish_drop(&mut self, ctx: &egui::Context) {
        if let Some((tab, drop)) = self.pending_drop.take() {
            self.apply_drop(ctx, tab, drop);
        }
    }

    /// 把正在處理的視窗裡編號 `tab` 的分頁併進別的視窗、或拆成新視窗（`_on_tab_detached`）。
    /// 搬走之後這個視窗空了就關掉。搬去別的視窗不是關閉，貼上的分頁不會問要不要存。
    pub(super) fn apply_drop(&mut self, ctx: &egui::Context, tab: u64, drop: Landing) {
        let source = self.win.id;
        let Some(index) = self.win.tabs.iter().position(|t| t.id == tab) else {
            return;
        };
        match drop {
            Landing::Merge { window, index: at } => {
                if window == source || self.window(window).is_none() {
                    return;
                }
                let tab = self.take_tab(index);
                self.switch_to(window);
                self.adopt_tab(tab, at);
                // 併進去的視窗叫到最前面，使用者接著就是要看它
                self.send(ctx, ViewportCommand::Focus);
                self.last_active = window;
                ctx.request_repaint_of(self.win.viewport);
            }
            Landing::Detach { cursor, scale } => {
                if self.win.tabs.len() <= 1 {
                    return; // 只有一個分頁：拖到空白處等於搬整個視窗，沒有拆的意義
                }
                let tab = self.take_tab(index);
                let origin = win32::work_area_at(cursor).map(|[left, top, right, bottom]| {
                    let work = ScreenRect {
                        left,
                        top,
                        right,
                        bottom,
                    };
                    drag::new_window_origin(cursor, work, TAB_HEIGHT, scale)
                });
                self.new_window(ctx, tab, origin);
            }
        }
        if self.switch_to(source) {
            if self.win.tabs.is_empty() {
                self.close_window(ctx);
            } else {
                ctx.request_repaint_of(self.win.viewport);
            }
        }
        self.sync_watch();
    }

    /// 把分頁從正在處理的視窗取出來，準備搬去別的視窗（`take_tab`）。
    /// 取走最後一個分頁之後這個視窗就空了，由呼叫的人關掉。
    fn take_tab(&mut self, index: usize) -> Tab {
        if self.win.find.visible {
            self.close_find();
        }
        let tab = self.win.tabs.remove(index);
        self.win.active = tabs::active_after_close(index, self.win.active, self.win.tabs.len());
        self.win.status_message = None;
        self.win.hover_link = None;
        tab
    }

    /// 收下別的視窗搬來的分頁，插在第 `index` 個之前並切過去（`adopt_tab`）。
    fn adopt_tab(&mut self, tab: Tab, index: usize) {
        let index = index.min(self.win.tabs.len());
        self.win.tabs.insert(index, tab);
        // 插在作用中分頁的前面：它往後挪了一格，下面的切換才會真的換過去
        if index <= self.win.active && self.win.tabs.len() > 1 {
            self.win.active += 1;
        }
        // 設定面板、搜尋列都收起來：蓋著的話看起來像拖進去之後什麼都沒發生
        self.activate(index);
    }
}

impl Ghost {
    fn new(tab: u64) -> Self {
        let title = format!("readmd-ghost-{}-{tab}", std::process::id());
        let builder = egui::ViewportBuilder::default()
            .with_title(&title)
            .with_inner_size(GHOST_SIZE)
            .with_position(super::multi::OFFSCREEN)
            // 框架建立視窗時是先顯示、再設大小和位置：不藏起來的話，會先在系統給的預設位置閃一下
            .with_visible(false)
            .with_decorations(false)
            .with_resizable(false)
            .with_taskbar(false)
            .with_always_on_top()
            // 不能搶焦點：搶了來源視窗就收不到放開滑鼠的那一下
            .with_active(false)
            // 不收滑鼠是畫好之後才自己設的（見 `paint_ghost`），不交給框架
            .with_drag_and_drop(false);
        Self {
            viewport: ViewportId::from_hash_of(("readmd-ghost", tab)),
            builder,
            title,
            shared: Arc::default(),
            alpha: None,
            intent: None,
        }
    }
}

/// 畫縮影：上面是分頁的樣子，下面一個寫著「放開會怎樣」的徽章。
/// 兩塊都靠左貼齊視窗左上角：抓的那一點是相對分頁左上角量的，徽章變寬時分頁不能跟著移動。
fn paint_ghost(ui: &mut egui::Ui, look: &GhostLook) {
    let palette = look.theme.palette();
    let painter = ui.painter().clone();
    // 露出來的範圍比畫面早一點變大（徽章變寬），先鋪滿底色才不會露出沒畫過的地方
    painter.rect_filled(ui.max_rect(), 0.0, palette.window_bg);
    let tab = Rect::from_min_size(Pos2::ZERO, vec2(look.tab_width, TAB_HEIGHT));
    painter.rect_filled(tab, 0.0, palette.window_bg);
    painter.rect_stroke(
        tab.shrink(0.5),
        0.0,
        Stroke::new(1.0, palette.border),
        StrokeKind::Middle,
    );
    painter.rect_filled(
        Rect::from_min_size(tab.min, vec2(tab.width(), 2.0)),
        0.0,
        palette.accent,
    );
    let font = FontId::proportional(12.0);
    let label = elide_middle(
        ui,
        &look.name,
        &font,
        TAB_LABEL_WIDTH.min(tab.width() - 17.0),
    );
    let text_pos = pos2(12.0, 2.0 + (TAB_HEIGHT - 2.0 - label.size().y) / 2.0);
    painter.galley(text_pos, label, palette.text);

    // 合併＝強調色實心、拆分＝描邊、無動作＝灰
    let (fill, text, border) = match look.intent {
        Intent::Merge => (palette.accent, palette.icon_on_accent, palette.accent),
        Intent::Detach => (palette.surface, palette.accent, palette.accent),
        Intent::Nothing => (palette.surface, palette.text_muted, palette.border),
    };
    let caption = painter.layout_no_wrap(
        look.intent.label().to_owned(),
        FontId::proportional(11.0),
        Color32::PLACEHOLDER,
    );
    let badge = Rect::from_min_size(
        pos2(0.0, TAB_HEIGHT + BADGE_GAP),
        caption.size() + vec2(22.0, 8.0),
    );
    painter.rect_filled(badge, 0.0, fill);
    painter.rect_stroke(
        badge.shrink(0.5),
        0.0,
        Stroke::new(1.0, border),
        StrokeKind::Middle,
    );
    painter.galley(badge.min + vec2(11.0, 4.0), caption, text);

    let hwnd = look.shared.hwnd.load(Ordering::Relaxed);
    if hwnd == 0 {
        return; // 還藏著，來源視窗下一幀才會來改它的樣式
    }
    // 視窗只露出這兩塊；意圖或縮放比例變了才重設
    let scale = ui.ctx().pixels_per_point();
    let key = (u64::from(look.intent as u8) << 32) | u64::from(scale.to_bits());
    if look.shared.shape.swap(key, Ordering::Relaxed) != key {
        let px = |rect: Rect| {
            [
                (rect.left() * scale).round() as i32,
                (rect.top() * scale).round() as i32,
                (rect.right() * scale).round() as i32,
                (rect.bottom() * scale).round() as i32,
            ]
        };
        win32::set_shape(hwnd, &[px(tab), px(badge)]);
    }
    // 這一次已經輪到它畫了，之後不收滑鼠：游標下的視窗查詢會穿過它。
    // 要重畫時來源視窗會先改回來，不然它會一直排在來源視窗後面、輪不到
    win32::set_click_through(hwnd, true);
    if !look.shared.painted.swap(true, Ordering::Relaxed) {
        ui.ctx().request_repaint_of(look.source);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 建立時就顯示的話，框架會先讓它在系統給的預設位置亮一下，才設大小和位置。
    #[test]
    fn a_ghost_is_created_hidden() {
        assert_eq!(Ghost::new(1).builder.visible, Some(false));
    }
}
