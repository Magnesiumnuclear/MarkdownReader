//! 自己畫的標題列與視窗外框（對應 `title_bar.py` 的 `CustomTitleBar`、`viewer.py` 的
//! `FramelessResizer` 和樣式表的 `#rootFrame`）。
//!
//! 視窗沒有系統的標題列；拖曳與縮放交給系統做（`win32::begin_move_or_resize`），拖到螢幕邊緣貼齊、
//! Win+方向鍵都照常。原版標題列裡這個移植版沒有的功能（返回、設定、釘選、錄影排除）不放按鈕。

use eframe::egui::{
    self, Color32, CursorIcon, FontId, Id, PointerButton, Pos2, Rect, Response, Sense,
    TextureHandle, TextureOptions, Ui, Vec2, pos2, vec2,
};

use crate::app::elide_middle;
use crate::icons::{self, ICON_SIZE, Icon};
use crate::theme::{Palette, Theme};
use crate::win32::{self, Grip};

/// `TITLE_BAR_HEIGHT`。
pub const HEIGHT: f32 = 36.0;
/// 最小化、最大化、關閉：貼齊視窗的上緣和右緣，滑鼠推到右上角也點得到關閉（`TITLE_BUTTON_SIZE`）。
const WINDOW_BUTTON: Vec2 = vec2(44.0, HEIGHT);
/// `TOOL_BUTTON_SIZE`：開檔、搜尋、主題。
const TOOL_BUTTON: Vec2 = vec2(32.0, 28.0);
/// 工具按鈕和視窗按鈕之間的空隙。
const GROUP_GAP: f32 = 6.0;
/// 圖示離左緣、標題文字離圖示右緣多遠（標題那邊是原版畫面量出來的）。
const ICON_LEFT: f32 = 8.0;
const TITLE_LEFT: f32 = 7.0;
/// 標題右邊留的空白，與省略後至少留的寬度。
const TITLE_RIGHT: f32 = 4.0;
const TITLE_MIN_WIDTH: f32 = 40.0;
/// 兩次按下的位置差在這個距離內才算雙擊（系統預設是 4 像素）。
const DOUBLE_CLICK_DISTANCE: f32 = 4.0;

/// `RESIZE_MARGIN`：邊緣這麼寬的範圍可以拉動縮放；角落沿著邊放寬到兩倍。
const RESIZE_MARGIN: f32 = 6.0;
/// `RESIZE_MARGIN_OVER_CONTROL`：游標在捲軸上時只留最外側這麼寬，其餘讓給捲軸。
const RESIZE_MARGIN_OVER_SCROLLBAR: f32 = 4.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TitleAction {
    Open,
    Find,
    ToggleTheme,
    Minimize,
    ToggleMaximize,
    Close,
    /// 按住標題列：開始移動視窗。
    Move,
}

#[derive(Default)]
pub struct TitleBar {
    /// 程式圖示的貼圖，和它是為哪個大小（裝置像素）縮的。
    icon: Option<(u32, TextureHandle)>,
    /// 上一次在標題列空白處按下的時間（秒）和位置，判斷雙擊用。
    last_press: Option<(f64, Pos2)>,
}

impl TitleBar {
    /// 畫標題列並回傳使用者做了什麼。
    pub fn show(
        &mut self,
        ui: &mut Ui,
        theme: Theme,
        title: &str,
        maximized: bool,
    ) -> Option<TitleAction> {
        let palette = theme.palette();
        egui::Panel::top("readmd-title")
            .exact_size(HEIGHT)
            .show_separator_line(false)
            .frame(egui::Frame::NONE)
            .show(ui, |ui| self.contents(ui, palette, theme, title, maximized))
            .inner
    }

    fn contents(
        &mut self,
        ui: &mut Ui,
        palette: &Palette,
        theme: Theme,
        title: &str,
        maximized: bool,
    ) -> Option<TitleAction> {
        let bar = ui.max_rect();
        // 先放整條的拖曳區，後放的按鈕蓋在上面
        let blank = ui.interact(bar, Id::unique("readmd-title-drag"), Sense::drag());
        let mut action = blank
            .drag_started_by(PointerButton::Primary)
            .then(|| self.press(ui));

        let to_theme = theme.other();
        let (theme_icon, theme_tip) = match to_theme {
            Theme::Dark => (Icon::ThemeDark, "切換到深色主題 (Ctrl+D)"),
            Theme::Light => (Icon::ThemeLight, "切換到淺色主題 (Ctrl+D)"),
        };
        let (max_icon, max_tip) = if maximized {
            (Icon::Restore, "還原 (F11)")
        } else {
            (Icon::Maximize, "最大化 (F11)")
        };
        // 由右往左排
        let buttons = [
            (
                Icon::Close,
                WINDOW_BUTTON,
                0.0,
                "關閉 (Ctrl+W)",
                TitleAction::Close,
            ),
            (
                max_icon,
                WINDOW_BUTTON,
                0.0,
                max_tip,
                TitleAction::ToggleMaximize,
            ),
            (
                Icon::Minimize,
                WINDOW_BUTTON,
                0.0,
                "最小化",
                TitleAction::Minimize,
            ),
            (
                theme_icon,
                TOOL_BUTTON,
                GROUP_GAP,
                theme_tip,
                TitleAction::ToggleTheme,
            ),
            (
                Icon::Search,
                TOOL_BUTTON,
                0.0,
                "搜尋 (Ctrl+F)",
                TitleAction::Find,
            ),
            (
                Icon::Open,
                TOOL_BUTTON,
                0.0,
                "開啟檔案 (Ctrl+O)",
                TitleAction::Open,
            ),
        ];
        let mut right = bar.right();
        for (icon, size, gap, tip, on_click) in buttons {
            right -= gap;
            let rect =
                Rect::from_min_size(pos2(right - size.x, bar.center().y - size.y / 2.0), size);
            right = rect.left();
            // 用動作當識別（圖示會換）。也要接住拖曳，不然按下時底下的標題列會開始移動視窗
            let id = Id::unique(("readmd-title-button", on_click as u8));
            let response = ui.interact(rect, id, Sense::click_and_drag());
            paint_button(ui, &response, icon, palette);
            if response.on_hover_text(tip).clicked() {
                action = Some(on_click);
            }
        }

        let icon_rect = Rect::from_min_size(
            pos2(bar.left() + ICON_LEFT, bar.center().y - ICON_SIZE / 2.0),
            Vec2::splat(ICON_SIZE),
        );
        self.paint_app_icon(ui, icon_rect);
        let left = icon_rect.right() + TITLE_LEFT;
        let galley = elide_middle(
            ui,
            title,
            &FontId::proportional(12.0),
            (right - TITLE_RIGHT - left).max(TITLE_MIN_WIDTH),
        );
        let pos = pos2(left, bar.center().y - galley.size().y / 2.0);
        ui.painter()
            .with_clip_rect(bar.with_max_x(right))
            .galley(pos, galley, palette.text);
        action
    }

    /// 在空白處按下：和原版一樣按下就開始移動視窗，雙擊時間內在同一處按第二下則切換最大化。
    /// （移動由系統接手，介面收不到放開，所以不能用 egui 的雙擊判斷。）
    fn press(&mut self, ui: &Ui) -> TitleAction {
        let (now, pos) = ui.input(|i| (i.time, i.pointer.press_origin().unwrap_or_default()));
        let again = self.last_press.is_some_and(|(time, at)| {
            now - time <= win32::double_click_time().as_secs_f64()
                && at.distance(pos) <= DOUBLE_CLICK_DISTANCE
        });
        self.last_press = (!again).then_some((now, pos));
        if again {
            TitleAction::ToggleMaximize
        } else {
            TitleAction::Move
        }
    }

    fn paint_app_icon(&mut self, ui: &Ui, rect: Rect) {
        let ppp = ui.ctx().pixels_per_point();
        let side = (ICON_SIZE * ppp).round() as u32;
        if self.icon.as_ref().is_none_or(|(size, _)| *size != side) {
            let texture = ui.ctx().load_texture(
                "readmd-app-icon",
                icons::app_image(side),
                TextureOptions::LINEAR,
            );
            self.icon = Some((side, texture));
        }
        if let Some((_, texture)) = &self.icon {
            let uv = Rect::from_min_max(Pos2::ZERO, pos2(1.0, 1.0));
            ui.painter()
                .image(texture.id(), icons::snap(rect, ppp), uv, Color32::WHITE);
        }
    }
}

/// 一顆標題列按鈕（`IconButton` 與 `#navBtn`、`#closeBtn` 的樣式）：滑過與按下換底色和圖示色，關閉鈕是紅底。
fn paint_button(ui: &Ui, response: &Response, icon: Icon, palette: &Palette) {
    let danger = icon == Icon::Close;
    let hovered = response.hovered();
    let background = match (
        danger,
        hovered && response.is_pointer_button_down_on(),
        hovered,
    ) {
        (true, true, _) => palette.close_pressed_bg,
        (true, false, true) => palette.close_hover_bg,
        (false, true, _) => palette.pressed_bg,
        (false, false, true) => palette.hover_bg,
        _ => Color32::TRANSPARENT,
    };
    // 視窗按鈕填滿整格（右上角由系統裁成視窗的圓角）；工具按鈕照樣式表的 margin: 0 1px 和圓角
    let (rect, radius) = if response.rect.height() == HEIGHT {
        (response.rect, 0.0)
    } else {
        (response.rect.shrink2(vec2(1.0, 0.0)), 4.0)
    };
    ui.painter().rect_filled(rect, radius, background);
    let color = match (hovered, danger) {
        (true, true) => palette.icon_on_accent,
        (true, false) => palette.icon_active,
        _ => palette.icon,
    };
    icons::paint(ui.painter(), response.rect.center(), icon, color);
}

/// 視窗邊緣的縮放感應區：換游標，按下時回傳拉的是哪一邊。要在其他元件之後呼叫，才會蓋在它們上面；
/// 最大化時不要呼叫。`scrollbar` 是閱讀區捲軸的範圍（沒有捲軸就給 `None`）。
pub fn resize_edges(ui: &Ui, window: Rect, scrollbar: Option<Rect>) -> Option<Grip> {
    let mut pulled = None;
    for (index, strip) in edge_strips(window, scrollbar).into_iter().enumerate() {
        let response = ui.interact(strip, Id::unique(("readmd-resize", index)), Sense::drag());
        if !response.hovered() && !response.dragged() {
            continue;
        }
        let Some(pointer) = ui.input(|i| i.pointer.press_origin().or(i.pointer.latest_pos()))
        else {
            continue;
        };
        let Some(grip) = edge_at(window, pointer) else {
            continue;
        };
        ui.ctx().set_cursor_icon(cursor(grip));
        if response.drag_started_by(PointerButton::Primary) {
            pulled = Some(grip);
        }
    }
    pulled
}

/// 感應區的長條：上、下、左、右，右邊遇到捲軸的那一段變窄。
/// 右上角整塊讓給三顆視窗按鈕，所以那個角不能拉。
fn edge_strips(window: Rect, scrollbar: Option<Rect>) -> Vec<Rect> {
    let m = RESIZE_MARGIN;
    let mut strips = vec![
        window
            .with_max_y(window.top() + m)
            .with_max_x(window.right() - 3.0 * WINDOW_BUTTON.x),
        window.with_min_y(window.bottom() - m),
        window.with_max_x(window.left() + m),
    ];
    let right = window
        .with_min_x(window.right() - m)
        .with_min_y(window.top() + HEIGHT);
    match scrollbar {
        Some(bar) => strips.extend([
            right.with_max_y(bar.top()),
            right
                .with_min_x(window.right() - RESIZE_MARGIN_OVER_SCROLLBAR)
                .with_min_y(bar.top())
                .with_max_y(bar.bottom()),
            right.with_min_y(bar.bottom()),
        ]),
        None => strips.push(right),
    }
    strips
}

/// 已經在感應區裡的點往哪個方向縮放（`_edges_at`）：靠近角落兩倍寬度以內就算對角。
fn edge_at(window: Rect, p: Pos2) -> Option<Grip> {
    let near = |distance: f32, other_axis: f32| {
        distance <= RESIZE_MARGIN
            || (distance <= RESIZE_MARGIN * 2.0 && other_axis <= RESIZE_MARGIN)
    };
    let (left, right) = (p.x - window.left(), window.right() - p.x);
    let (top, bottom) = (p.y - window.top(), window.bottom() - p.y);
    let (side, end) = (left.min(right), top.min(bottom));
    let horizontal = near(side, end).then_some(left < right);
    let vertical = near(end, side).then_some(top < bottom);
    Some(match (horizontal, vertical) {
        (Some(true), Some(true)) => Grip::NorthWest,
        (Some(true), Some(false)) => Grip::SouthWest,
        (Some(false), Some(true)) => Grip::NorthEast,
        (Some(false), Some(false)) => Grip::SouthEast,
        (Some(true), None) => Grip::West,
        (Some(false), None) => Grip::East,
        (None, Some(true)) => Grip::North,
        (None, Some(false)) => Grip::South,
        (None, None) => return None,
    })
}

fn cursor(grip: Grip) -> CursorIcon {
    match grip {
        Grip::Move => CursorIcon::Default,
        Grip::North | Grip::South => CursorIcon::ResizeVertical,
        Grip::East | Grip::West => CursorIcon::ResizeHorizontal,
        Grip::NorthEast | Grip::SouthWest => CursorIcon::ResizeNeSw,
        Grip::NorthWest | Grip::SouthEast => CursorIcon::ResizeNwSe,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const WINDOW: Rect = Rect::from_min_max(Pos2::ZERO, pos2(980.0, 760.0));

    #[test]
    fn edges_and_corners() {
        let at = |x, y| edge_at(WINDOW, pos2(x, y));
        assert_eq!(at(3.0, 300.0), Some(Grip::West));
        assert_eq!(at(977.0, 300.0), Some(Grip::East));
        assert_eq!(at(400.0, 3.0), Some(Grip::North));
        assert_eq!(at(400.0, 757.0), Some(Grip::South));
        // 角落沿著邊放寬到兩倍
        assert_eq!(at(3.0, 11.0), Some(Grip::NorthWest));
        assert_eq!(at(11.0, 3.0), Some(Grip::NorthWest));
        assert_eq!(at(978.0, 750.0), Some(Grip::SouthEast));
        assert_eq!(at(970.0, 2.0), Some(Grip::NorthEast));
        assert_eq!(at(2.0, 749.0), Some(Grip::SouthWest));
        assert_eq!(at(3.0, 13.0), Some(Grip::West), "超過兩倍寬度就只是邊");
        // 離兩邊都超過 6：不是邊緣（對角線方向不放寬）
        assert_eq!(at(9.0, 9.0), None);
        assert_eq!(at(400.0, 300.0), None);
    }

    #[test]
    fn scrollbar_keeps_most_of_its_width() {
        let bar = Rect::from_min_max(pos2(968.0, 73.0), pos2(978.0, 735.0));
        let covered = |strips: &[Rect], p: Pos2| strips.iter().any(|r| r.contains(p));
        let strips = edge_strips(WINDOW, Some(bar));
        // 捲軸旁邊：只有最外側 4 點能縮放
        assert!(!covered(&strips, pos2(975.0, 300.0)));
        assert!(covered(&strips, pos2(977.0, 300.0)));
        // 捲軸上下（標題列、狀態列旁邊）照樣是 6 點
        assert!(covered(&strips, pos2(975.0, 40.0)) && covered(&strips, pos2(975.0, 745.0)));
        // 沒有捲軸：整條 6 點
        assert!(covered(&edge_strips(WINDOW, None), pos2(975.0, 300.0)));
        // 右上角的視窗按鈕：到最角落都不能縮放；按鈕左邊的上緣可以
        for p in [pos2(980.0, 0.0), pos2(977.0, 20.0), pos2(850.0, 2.0)] {
            assert!(!covered(&strips, p), "{p:?}");
        }
        assert!(covered(&strips, pos2(845.0, 2.0)));
        // 感應區裡的每一點都有方向
        for strip in strips {
            assert!(edge_at(WINDOW, strip.center()).is_some(), "{strip:?}");
        }
    }

    /// 跑一幀：標題列加邊緣感應區，回傳（標題列的動作、拉的邊、游標）。
    fn frame(
        ctx: &egui::Context,
        bar: &mut TitleBar,
        time: f64,
        events: Vec<egui::Event>,
    ) -> (Option<TitleAction>, Option<Grip>, CursorIcon) {
        let input = egui::RawInput {
            screen_rect: Some(WINDOW),
            time: Some(time),
            events,
            ..Default::default()
        };
        let mut result = (None, None);
        let mut output = ctx.run_ui(input, |ui| {
            result = (
                bar.show(ui, Theme::Dark, "sample.md", false),
                resize_edges(ui, WINDOW, None),
            );
        });
        output.textures_delta.clear(); // 沒有真的畫面可以貼
        (result.0, result.1, output.platform_output.cursor_icon)
    }

    fn press(pos: Pos2, pressed: bool) -> egui::Event {
        egui::Event::PointerButton {
            pos,
            button: PointerButton::Primary,
            pressed,
            modifiers: egui::Modifiers::NONE,
        }
    }

    #[test]
    fn title_bar_reports_clicks_double_clicks_and_drags() {
        let ctx = egui::Context::default();
        let mut bar = TitleBar::default();
        let mut time = 0.0;
        // 移動滑鼠前先隔一秒，前後的點擊才不會被當成連點
        let mut run = |events: Vec<egui::Event>| {
            time += if matches!(events[..], [egui::Event::PointerMoved(_)]) {
                1.0
            } else {
                0.05
            };
            frame(&ctx, &mut bar, time, events)
        };
        run(vec![]);
        // 各按鈕中心離右緣：關閉 22、最大化 66、最小化 110，隔 6 之後是主題 154、搜尋 186、開檔 218
        let buttons = [
            (22.0, TitleAction::Close),
            (66.0, TitleAction::ToggleMaximize),
            (110.0, TitleAction::Minimize),
            (154.0, TitleAction::ToggleTheme),
            (186.0, TitleAction::Find),
            (218.0, TitleAction::Open),
        ];
        for (from_right, expected) in buttons {
            let pos = pos2(980.0 - from_right, 18.0);
            run(vec![egui::Event::PointerMoved(pos)]);
            assert_eq!(run(vec![press(pos, true)]).0, None, "按下還不算");
            assert_eq!(run(vec![press(pos, false)]).0, Some(expected));
        }
        // 空白處：按下立刻開始移動，雙擊時間內按第二下切換最大化，第三下重新算起
        let blank = pos2(400.0, 18.0);
        run(vec![egui::Event::PointerMoved(blank)]);
        let mut clicks = [None; 3];
        for click in &mut clicks {
            *click = run(vec![press(blank, true)]).0;
            assert_eq!(run(vec![press(blank, false)]).0, None);
        }
        assert_eq!(
            clicks,
            [
                Some(TitleAction::Move),
                Some(TitleAction::ToggleMaximize),
                Some(TitleAction::Move)
            ]
        );
        // 隔太久，或換了地方：都只是移動
        run(vec![egui::Event::PointerMoved(blank)]);
        assert_eq!(run(vec![press(blank, true)]).0, Some(TitleAction::Move));
        run(vec![press(blank, false)]);
        let other = blank + vec2(20.0, 0.0);
        assert_eq!(run(vec![press(other, true)]).0, Some(TitleAction::Move));
        // 按著移動不會再報一次
        assert_eq!(
            run(vec![egui::Event::PointerMoved(other + vec2(24.0, 0.0))]).0,
            None
        );
        run(vec![press(other, false)]);
        // 從按鈕上拖出去不會移動視窗
        let close = pos2(958.0, 18.0);
        run(vec![egui::Event::PointerMoved(close)]);
        run(vec![press(close, true)]);
        assert_eq!(run(vec![egui::Event::PointerMoved(blank)]).0, None);
        assert_eq!(run(vec![press(blank, false)]).0, None);
    }

    #[test]
    fn close_button_fills_the_corner() {
        let ctx = egui::Context::default();
        let mut bar = TitleBar::default();
        let red = Theme::Dark.palette().close_hover_bg;
        let mut filled = Vec::new();
        for time in 0..3 {
            let input = egui::RawInput {
                screen_rect: Some(WINDOW),
                time: Some(f64::from(time)),
                events: vec![egui::Event::PointerMoved(pos2(979.5, 0.5))],
                ..Default::default()
            };
            let mut output = ctx.run_ui(input, |ui| {
                bar.show(ui, Theme::Dark, "sample.md", false);
            });
            output.textures_delta.clear();
            filled = output
                .shapes
                .iter()
                .filter_map(|s| match &s.shape {
                    egui::Shape::Rect(r) if r.fill == red => Some((r.rect, r.corner_radius)),
                    _ => None,
                })
                .collect();
        }
        let whole = Rect::from_min_max(pos2(936.0, 0.0), pos2(980.0, 36.0));
        assert_eq!(filled, [(whole, egui::CornerRadius::ZERO)]);
    }

    #[test]
    fn edges_win_over_the_title_bar() {
        let ctx = egui::Context::default();
        let mut bar = TitleBar::default();
        let mut time = 0.0;
        let mut run = |events| {
            time += 0.05;
            frame(&ctx, &mut bar, time, events)
        };
        run(vec![]);
        // 標題列最上緣：游標變成上下縮放，按下就開始拉，標題列不會同時開始移動
        let top = pos2(400.0, 2.0);
        run(vec![egui::Event::PointerMoved(top)]);
        assert_eq!(run(vec![]).2, CursorIcon::ResizeVertical);
        let (title, edge, _) = run(vec![press(top, true)]);
        assert_eq!((title, edge), (None, Some(Grip::North)));
        assert_eq!(
            run(vec![egui::Event::PointerMoved(pos2(400.0, 30.0))]).0,
            None
        );
        run(vec![press(top, false)]);
        // 視窗最右上角是關閉鈕，不是縮放
        let corner = pos2(979.5, 0.5);
        run(vec![egui::Event::PointerMoved(corner)]);
        let (_, edge, icon) = run(vec![press(corner, true)]);
        assert_eq!((edge, icon), (None, CursorIcon::Default));
        assert_eq!(run(vec![press(corner, false)]).0, Some(TitleAction::Close));
        // 離開邊緣就恢復一般游標
        run(vec![egui::Event::PointerMoved(pos2(400.0, 300.0))]);
        assert_eq!(run(vec![]).2, CursorIcon::Default);
    }

    #[test]
    fn cursor_matches_direction() {
        assert_eq!(cursor(Grip::NorthEast), CursorIcon::ResizeNeSw);
        assert_eq!(cursor(Grip::SouthEast), CursorIcon::ResizeNwSe);
        assert_eq!(cursor(Grip::West), CursorIcon::ResizeHorizontal);
        assert_eq!(cursor(Grip::South), CursorIcon::ResizeVertical);
    }
}
