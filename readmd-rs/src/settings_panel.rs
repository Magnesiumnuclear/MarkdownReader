//! 設定面板（對應 `settings_panel.py`）：蓋住標題列以下整個視窗的一頁，用 `Ctrl+,` 或標題列的齒輪開關。
//!
//! 這裡只照目前的設定畫出來、回報使用者改了什麼；套用和存檔在 `app.rs`。
//! 文案照 `languages/zh_TW.json`。原版第一列的「語言」不放：這個移植版只有繁體中文介面。

use eframe::egui::{
    self, FontFamily, FontId, Frame, Margin, Panel, Rect, Response, ScrollArea, Sense, Stroke,
    StrokeKind, Ui, Vec2, pos2, vec2,
};

use crate::app::SCROLLBAR_SPACE;
use crate::config;
use crate::icons::{self, Icon};
use crate::layout::BOLD;
use crate::settings::{Prefs, ThemeMode};
use crate::theme::Palette;

const HEADER_HEIGHT: f32 = 44.0;
/// 內容離左右緣多遠；頁首的標題和它對齊。
const SIDE_MARGIN: f32 = 30.0;
/// 每列左邊的名稱靠右對齊在這麼寬的欄裡，控制項才會上下對齊。
const LABEL_WIDTH: f32 = 96.0;
const LABEL_GAP: f32 = 14.0;
const CORNER: f32 = 5.0;
/// 選項按鈕、恢復預設值按鈕的內距。
const CHIP_PADDING: Vec2 = vec2(14.0, 5.0);
const RESET_PADDING: Vec2 = vec2(16.0, 6.0);

/// 使用者在面板上做了什麼。
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Change {
    Close,
    Theme(ThemeMode),
    /// 字級加減幾 pt。
    FontStep(f32),
    /// 行高（百分比）。
    LineHeight(u32),
    /// 內文寬度（px，0 = 不限）。
    ContentWidth(u32),
    Switch(Switch, bool),
    Reset,
}

/// 只有開和關的設定。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Switch {
    AutoReload,
    AlwaysOnTop,
    StatusBar,
    ConfirmLinks,
    RestoreTabs,
}

pub struct Shown {
    pub change: Option<Change>,
    /// 捲軸在畫面上的範圍（內容比視窗長時才有）；視窗邊緣的縮放感應區要讓開它。
    pub scrollbar: Option<Rect>,
}

pub fn show(ui: &mut Ui, palette: &Palette, prefs: &Prefs) -> Shown {
    let closed = Panel::top("readmd-settings-header")
        .exact_size(HEADER_HEIGHT)
        .show_separator_line(false)
        .frame(Frame::NONE)
        .show(ui, |ui| header(ui, palette))
        .inner;
    let body = egui::CentralPanel::no_frame().show(ui, |ui| {
        let area = ui.max_rect();
        ui.painter().rect_filled(area, 0.0, palette.window_bg);
        let margin = Margin {
            left: SIDE_MARGIN as i8,
            right: SIDE_MARGIN as i8,
            top: 22,
            bottom: 26,
        };
        let output = ScrollArea::vertical()
            .id_salt("readmd-settings")
            .auto_shrink([false, false])
            .show(ui, |ui| {
                Frame::NONE
                    .inner_margin(margin)
                    .show(ui, |ui| {
                        ui.spacing_mut().item_spacing = Vec2::ZERO;
                        rows(ui, palette, prefs)
                    })
                    .inner
            });
        let overflows = output.content_size.y > output.inner_rect.height();
        Shown {
            change: output.inner,
            scrollbar: overflows.then(|| area.with_min_x(area.right() - SCROLLBAR_SPACE)),
        }
    });
    let mut shown = body.inner;
    if closed {
        shown.change = Some(Change::Close);
    }
    shown
}

/// 頁首：標題和關閉鈕。回傳有沒有按關閉。
fn header(ui: &mut Ui, palette: &Palette) -> bool {
    let bar = ui.max_rect();
    ui.painter().rect_filled(bar, 0.0, palette.surface);
    ui.painter().hline(
        bar.x_range(),
        bar.bottom() - 0.5,
        Stroke::new(1.0, palette.border),
    );
    let title = ui
        .painter()
        .layout_no_wrap("設定".to_owned(), bold(15.0), palette.text);
    let pos = pos2(
        bar.left() + SIDE_MARGIN,
        bar.center().y - title.size().y / 2.0,
    );
    ui.painter().galley(pos, title, palette.text);
    let size = vec2(30.0, 26.0);
    let min = pos2(
        bar.right() - 10.0 - size.x,
        bar.center().y - 0.5 - size.y / 2.0,
    );
    let response = ui.interact(
        Rect::from_min_size(min, size),
        egui::Id::unique("readmd-settings-close"),
        Sense::click(),
    );
    paint_step(ui, &response, Icon::Close, true, palette);
    response.on_hover_text("關閉設定 (Esc)").clicked()
}

fn rows(ui: &mut Ui, palette: &Palette, prefs: &Prefs) -> Option<Change> {
    let mut change = None;

    section(ui, palette, "外觀");
    let hint = "「跟隨系統」會採用 Windows 目前的深淺色設定，並在你切換系統配色時即時跟著變；\
                選擇淺色或深色則會鎖定。";
    row(ui, palette, "主題", hint, |ui| {
        for (mode, label) in [
            (ThemeMode::Light, "淺色"),
            (ThemeMode::Dark, "深色"),
            (ThemeMode::System, "跟隨系統"),
        ] {
            let chip = chip(ui, palette, label, prefs.theme_mode == mode);
            if chip.on_hover_text(format!("主題模式：{label}")).clicked() {
                change = Some(Change::Theme(mode));
            }
        }
    });
    let hint = format!(
        "{}～{} pt，與 Ctrl 加號／減號／0 連動。標題與程式碼會等比縮放。",
        config::MIN_FONT_PT,
        config::MAX_FONT_PT
    );
    row(ui, palette, "字級", &hint, |ui| {
        ui.spacing_mut().item_spacing.x = 0.0;
        let smaller = prefs.font_pt > config::MIN_FONT_PT;
        let response = step(ui, palette, Icon::Minus, smaller);
        if response.on_hover_text("縮小字級 (Ctrl+-)").clicked() {
            change = Some(Change::FontStep(-config::FONT_STEP_PT));
        }
        let (cell, _) = ui.allocate_exact_size(vec2(52.0, 28.0), Sense::hover());
        ui.painter().text(
            cell.center(),
            egui::Align2::CENTER_CENTER,
            format!("{} pt", prefs.font_pt),
            FontId::proportional(12.0),
            palette.text,
        );
        let larger = prefs.font_pt < config::MAX_FONT_PT;
        let response = step(ui, palette, Icon::Plus, larger);
        if response.on_hover_text("放大字級 (Ctrl++)").clicked() {
            change = Some(Change::FontStep(config::FONT_STEP_PT));
        }
    });
    row(
        ui,
        palette,
        "行高",
        "調整內文與清單的行距。",
        |ui| {
            for ((_, percent), label) in config::LINE_HEIGHTS
                .into_iter()
                .zip(["緊湊", "標準", "寬鬆"])
            {
                let checked = prefs.line_height_percent == percent;
                let chip = chip(ui, palette, &format!("{label} {percent}%"), checked);
                if chip.on_hover_text(format!("內文行高 {percent}%")).clicked() {
                    change = Some(Change::LineHeight(percent));
                }
            }
        },
    );
    let hint = "限制文字欄寬度並置中。視窗拉寬時文字不會變成超長的一行，長文閱讀舒適很多。";
    row(ui, palette, "內文寬度", hint, |ui| {
        for (width, label) in config::CONTENT_WIDTHS.into_iter().zip(["窄", "中", "不限"]) {
            let (text, tip) = if width == 0 {
                (label.to_owned(), "不限制行寬，文字填滿視窗".to_owned())
            } else {
                (
                    format!("{label} {width}px"),
                    format!("文字欄固定 {width}px 並置中"),
                )
            };
            let chip = chip(ui, palette, &text, prefs.content_width == width);
            if chip.on_hover_text(tip).clicked() {
                change = Some(Change::ContentWidth(width));
            }
        }
    });

    section(ui, palette, "行為");
    let switches = [
        (
            Switch::AutoReload,
            prefs.auto_reload,
            "檔案監看",
            "自動重載",
            "外部編輯器存檔後自動重新渲染，並保留目前的閱讀位置。",
        ),
        (
            Switch::AlwaysOnTop,
            prefs.always_on_top,
            "視窗",
            "釘選最上層",
            "把視窗固定在其他程式之上，等同 Ctrl+P。",
        ),
        (
            Switch::StatusBar,
            prefs.status_visible,
            "狀態列",
            "顯示狀態列",
            "底部顯示檔案路徑、編碼、大小、行數與修改時間，等同 Ctrl+/。",
        ),
        (
            Switch::ConfirmLinks,
            prefs.confirm_links,
            "外部連結",
            "開啟前詢問",
            "點擊外部連結時先跳出確認，再交給系統預設瀏覽器開啟。",
        ),
        (
            Switch::RestoreTabs,
            prefs.restore_tabs,
            "分頁",
            "還原上次分頁",
            "關閉程式時記住開著哪些檔案，下次啟動自動還原。\
             還原的分頁會等你切過去才載入內容，不影響啟動速度。",
        ),
    ];
    for (switch, on, label, text, hint) in switches {
        row(ui, palette, label, hint, |ui| {
            if chip(ui, palette, text, on).clicked() {
                change = Some(Change::Switch(switch, !on));
            }
        });
    }

    section(ui, palette, "重設");
    let hint = "把上面所有設定恢復成預設值，主題也會回到「跟隨系統」。";
    row(ui, palette, "", hint, |ui| {
        if button(ui, palette, "恢復預設值", false, RESET_PADDING).clicked() {
            change = Some(Change::Reset);
        }
    });
    change
}

fn bold(size: f32) -> FontId {
    FontId::new(size, FontFamily::Name(BOLD.into()))
}

/// 分區標題，右邊接一條線。
fn section(ui: &mut Ui, palette: &Palette, title: &str) {
    ui.add_space(22.0);
    let galley = ui
        .painter()
        .layout_no_wrap(title.to_owned(), bold(11.0), palette.text_muted);
    let size = vec2(ui.available_width(), galley.size().y);
    let (rect, _) = ui.allocate_exact_size(size, Sense::hover());
    let line_from = rect.left() + galley.size().x + 10.0;
    ui.painter().galley(rect.min, galley, palette.text_muted);
    ui.painter().hline(
        line_from..=rect.right(),
        rect.center().y,
        Stroke::new(1.0, palette.border),
    );
    ui.add_space(10.0);
}

/// 一列設定：左邊名稱，右邊控制項，下面一行說明。
fn row(ui: &mut Ui, palette: &Palette, label: &str, hint: &str, control: impl FnOnce(&mut Ui)) {
    ui.add_space(6.0);
    ui.horizontal_top(|ui| {
        let galley =
            ui.painter()
                .layout_no_wrap(label.to_owned(), FontId::proportional(12.0), palette.text);
        let size = vec2(LABEL_WIDTH, 6.0 + galley.size().y);
        let (cell, _) = ui.allocate_exact_size(size, Sense::hover());
        let pos = pos2(cell.right() - galley.size().x, cell.top() + 6.0);
        ui.painter().galley(pos, galley, palette.text);
        ui.add_space(LABEL_GAP);
        ui.vertical(|ui| {
            // 視窗很窄時選項按鈕換到下一行
            ui.horizontal_wrapped(|ui| {
                ui.spacing_mut().item_spacing = vec2(2.0, 2.0);
                control(ui);
            });
            ui.add_space(4.0);
            let hint = ui.painter().layout(
                hint.to_owned(),
                FontId::proportional(11.0),
                palette.text_muted,
                ui.available_width(),
            );
            let (rect, _) = ui.allocate_exact_size(hint.size(), Sense::hover());
            ui.painter().galley(rect.min, hint, palette.text_muted);
        });
    });
    ui.add_space(6.0);
}

/// 選項按鈕（`#segBtn`）：選中的是強調色底。
pub(crate) fn chip(ui: &mut Ui, palette: &Palette, text: &str, checked: bool) -> Response {
    button(ui, palette, text, checked, CHIP_PADDING)
}

fn button(ui: &mut Ui, palette: &Palette, text: &str, checked: bool, padding: Vec2) -> Response {
    let (fill, border, color) = if checked {
        (palette.accent, palette.accent, palette.icon_on_accent)
    } else {
        (palette.window_bg, palette.border, palette.text)
    };
    let galley = ui
        .painter()
        .layout_no_wrap(text.to_owned(), FontId::proportional(12.0), color);
    let size = galley.size() + 2.0 * (padding + Vec2::splat(1.0));
    let (rect, response) = ui.allocate_exact_size(size, Sense::click());
    let painter = ui.painter();
    painter.rect(
        rect,
        CORNER,
        fill,
        Stroke::new(1.0, border),
        StrokeKind::Inside,
    );
    if !checked {
        paint_hover(ui, &response, palette);
    }
    painter.galley(rect.center() - galley.size() / 2.0, galley, color);
    response
}

/// 小方塊按鈕（`#stepBtn`）：字級加減。
fn step(ui: &mut Ui, palette: &Palette, icon: Icon, enabled: bool) -> Response {
    let (_, response) = ui.allocate_exact_size(vec2(30.0, 28.0), Sense::click());
    paint_step(ui, &response, icon, enabled, palette);
    response
}

fn paint_step(ui: &Ui, response: &Response, icon: Icon, enabled: bool, palette: &Palette) {
    ui.painter().rect(
        response.rect,
        CORNER,
        palette.window_bg,
        Stroke::new(1.0, palette.border),
        StrokeKind::Inside,
    );
    let color = if !enabled {
        palette.icon.gamma_multiply(icons::DISABLED_OPACITY)
    } else if response.hovered() {
        palette.icon_active
    } else {
        palette.icon
    };
    if enabled {
        paint_hover(ui, response, palette);
    }
    icons::paint(ui.painter(), response.rect.center(), icon, color);
}

fn paint_hover(ui: &Ui, response: &Response, palette: &Palette) {
    if response.hovered() {
        let color = if response.is_pointer_button_down_on() {
            palette.pressed_bg
        } else {
            palette.hover_bg
        };
        ui.painter()
            .rect_filled(response.rect.shrink(1.0), CORNER - 1.0, color);
    }
}
