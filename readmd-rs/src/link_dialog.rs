//! 開外部連結前的確認（對應 `viewer._open_external` 的對話框），設定裡開了「開啟前詢問」才會出現。
//! 畫在視窗裡、跟著主題，不用系統的對話框。

use eframe::egui::{
    self, Align, Color32, FontId, Frame, Id, Key, Layout, Margin, Modal, Modifiers, Stroke, vec2,
};

use crate::config;
use crate::settings_panel::chip;
use crate::theme::Palette;

const WIDTH: f32 = 380.0;

/// 畫對話框；使用者回答了才回傳（`true` = 開啟）。Enter 是開啟，Esc 是取消。
pub fn show(ctx: &egui::Context, palette: &Palette, url: &str) -> Option<bool> {
    let (enter, escape) = ctx.input_mut(|input| {
        (
            input.consume_key(Modifiers::NONE, Key::Enter),
            input.consume_key(Modifiers::NONE, Key::Escape),
        )
    });
    let mut answer = match (enter, escape) {
        (_, true) => Some(false),
        (true, false) => Some(true),
        (false, false) => None,
    };
    let frame = Frame::NONE
        .fill(palette.surface)
        .stroke(Stroke::new(1.0, palette.border))
        .corner_radius(8.0)
        .inner_margin(Margin::same(18));
    Modal::new(Id::unique("readmd-link-dialog"))
        .backdrop_color(Color32::from_black_alpha(100))
        .frame(frame)
        .show(ctx, |ui| {
            ui.set_width(WIDTH.min(ctx.content_rect().width() - 60.0));
            ui.spacing_mut().item_spacing = vec2(4.0, 10.0);
            let mut line = |text: String, size: f32, color: Color32| {
                let text = egui::RichText::new(text)
                    .font(FontId::proportional(size))
                    .color(color);
                ui.add(egui::Label::new(text).wrap().selectable(false));
            };
            line("開啟外部連結".to_owned(), 14.0, palette.text);
            line(
                "要用預設瀏覽器開啟這個連結嗎？".to_owned(),
                12.0,
                palette.text,
            );
            line(shorten(url), 12.0, palette.text_muted);
            ui.with_layout(Layout::right_to_left(Align::Min), |ui| {
                if chip(ui, palette, "取消", false).clicked() {
                    answer = Some(false);
                }
                if chip(ui, palette, "開啟", true).clicked() {
                    answer = Some(true);
                }
            });
        });
    answer
}

/// 太長的網址只留前面一段。
fn shorten(url: &str) -> String {
    if url.chars().count() <= config::MAX_SHOWN_URL {
        return url.to_owned();
    }
    let head: String = url.chars().take(config::MAX_SHOWN_URL - 3).collect();
    head + "..."
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn enter_opens_and_escape_cancels() {
        let ctx = egui::Context::default();
        let palette = crate::theme::Theme::Dark.palette();
        let frame = |events: Vec<egui::Event>| {
            let mut answer = None;
            let mut shapes = Vec::new();
            for events in [events, vec![]] {
                let input = egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        vec2(600.0, 400.0),
                    )),
                    events,
                    ..Default::default()
                };
                let mut output = ctx.run_ui(input, |ui| {
                    answer = answer.or(show(ui.ctx(), palette, "https://example.invalid/"));
                });
                output.textures_delta.clear();
                shapes = output.shapes;
            }
            (answer, shapes)
        };
        let press = |key| {
            vec![egui::Event::Key {
                key,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: Modifiers::NONE,
            }]
        };
        let (answer, shapes) = frame(vec![]);
        assert_eq!(answer, None);
        assert_eq!(frame(press(Key::Enter)).0, Some(true));
        assert_eq!(frame(press(Key::Escape)).0, Some(false));
        for (label, expected) in [("開啟", true), ("取消", false)] {
            let button = shapes.iter().find_map(|s| match &s.shape {
                egui::Shape::Text(t) if t.galley.text() == label => Some(t.visual_bounding_rect()),
                _ => None,
            });
            let pos = button.unwrap().center();
            frame(vec![egui::Event::PointerMoved(pos)]);
            let click = |pressed| egui::Event::PointerButton {
                pos,
                button: egui::PointerButton::Primary,
                pressed,
                modifiers: Modifiers::NONE,
            };
            assert_eq!(frame(vec![click(true)]).0, None);
            assert_eq!(frame(vec![click(false)]).0, Some(expected), "{label}");
        }
    }

    #[test]
    fn long_urls_are_cut_to_ninety_characters() {
        let url = |n: usize| format!("https://x/{}", "測".repeat(n));
        assert_eq!(shorten(&url(80)), url(80), "剛好 90 個字");
        let cut = shorten(&url(81));
        assert_eq!(cut.chars().count(), 90);
        assert!(cut.starts_with("https://x/測") && cut.ends_with("測..."));
    }
}
