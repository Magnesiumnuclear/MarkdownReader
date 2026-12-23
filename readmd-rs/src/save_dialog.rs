//! 關掉貼上的分頁之前問要不要存檔（對應 `viewer._ask_save_pasted` 的對話框），以及存不進去時的通知。
//! 和開連結的確認一樣畫在視窗裡、跟著主題，不用系統的對話框。

use eframe::egui::{
    self, Align, Color32, FontId, Frame, Id, Key, Layout, Margin, Modal, Modifiers, Stroke, vec2,
};

use crate::settings_panel::chip;
use crate::theme::Palette;

const WIDTH: f32 = 380.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Answer {
    Save,
    Discard,
    /// 不關了：分頁（或整個視窗）留著。
    Cancel,
}

fn keys(ctx: &egui::Context) -> (bool, bool) {
    ctx.input_mut(|input| {
        (
            input.consume_key(Modifiers::NONE, Key::Enter),
            input.consume_key(Modifiers::NONE, Key::Escape),
        )
    })
}

fn modal(ctx: &egui::Context, palette: &Palette, id: &str, content: impl FnOnce(&mut egui::Ui)) {
    let frame = Frame::NONE
        .fill(palette.surface)
        .stroke(Stroke::new(1.0, palette.border))
        .corner_radius(8.0)
        .inner_margin(Margin::same(18));
    Modal::new(Id::unique(id))
        .backdrop_color(Color32::from_black_alpha(100))
        .frame(frame)
        .show(ctx, |ui| {
            ui.set_width(WIDTH.min(ctx.content_rect().width() - 60.0));
            ui.spacing_mut().item_spacing = vec2(4.0, 10.0);
            content(ui);
        });
}

fn line(ui: &mut egui::Ui, text: &str, size: f32, color: Color32) {
    let text = egui::RichText::new(text)
        .font(FontId::proportional(size))
        .color(color);
    ui.add(egui::Label::new(text).wrap().selectable(false));
}

/// 問要不要把分頁 `name` 存成檔案；使用者回答了才回傳。Enter 是儲存（預設），Esc 是取消。
pub fn ask(ctx: &egui::Context, palette: &Palette, name: &str) -> Option<Answer> {
    let (enter, escape) = keys(ctx);
    let mut answer = match (enter, escape) {
        (_, true) => Some(Answer::Cancel),
        (true, false) => Some(Answer::Save),
        (false, false) => None,
    };
    modal(ctx, palette, "readmd-save-dialog", |ui| {
        line(ui, "分頁未儲存", 14.0, palette.text);
        let question = format!("分頁「{name}」的內容尚未儲存，要存成檔案嗎？");
        line(ui, &question, 12.0, palette.text);
        ui.with_layout(Layout::right_to_left(Align::Min), |ui| {
            if chip(ui, palette, "取消", false).clicked() {
                answer = Some(Answer::Cancel);
            }
            if chip(ui, palette, "不儲存", false).clicked() {
                answer = Some(Answer::Discard);
            }
            if chip(ui, palette, "儲存", true).clicked() {
                answer = Some(Answer::Save);
            }
        });
    });
    answer
}

/// 告訴使用者一件事；按了「確定」（或 Enter、Esc）回傳 `true`。
pub fn notice(ctx: &egui::Context, palette: &Palette, title: &str, text: &str) -> bool {
    let (enter, escape) = keys(ctx);
    let mut closed = enter || escape;
    modal(ctx, palette, "readmd-notice-dialog", |ui| {
        line(ui, title, 14.0, palette.text);
        line(ui, text, 12.0, palette.text);
        ui.with_layout(Layout::right_to_left(Align::Min), |ui| {
            if chip(ui, palette, "確定", true).clicked() {
                closed = true;
            }
        });
    });
    closed
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 跑兩幀（第二幀才畫得出按鈕），回傳回答和畫面上的字。
    fn frames<T>(
        ctx: &egui::Context,
        events: Vec<egui::Event>,
        mut show: impl FnMut(&egui::Context) -> Option<T>,
    ) -> (Option<T>, Vec<egui::epaint::ClippedShape>) {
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
                let shown = show(ui.ctx());
                if answer.is_none() {
                    answer = shown;
                }
            });
            output.textures_delta.clear();
            shapes = output.shapes;
        }
        (answer, shapes)
    }

    fn press(key: Key) -> Vec<egui::Event> {
        vec![egui::Event::Key {
            key,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers: Modifiers::NONE,
        }]
    }

    fn center_of(shapes: &[egui::epaint::ClippedShape], label: &str) -> egui::Pos2 {
        let found = shapes.iter().find_map(|s| match &s.shape {
            egui::Shape::Text(t) if t.galley.text() == label => Some(t.visual_bounding_rect()),
            _ => None,
        });
        found
            .unwrap_or_else(|| panic!("畫面上沒有「{label}」"))
            .center()
    }

    fn click(pos: egui::Pos2, pressed: bool) -> Vec<egui::Event> {
        vec![egui::Event::PointerButton {
            pos,
            button: egui::PointerButton::Primary,
            pressed,
            modifiers: Modifiers::NONE,
        }]
    }

    #[test]
    fn enter_saves_escape_cancels_and_each_button_answers() {
        let ctx = egui::Context::default();
        let palette = crate::theme::Theme::Dark.palette();
        let show = |ctx: &egui::Context| ask(ctx, palette, "貼上的內容");
        let (answer, shapes) = frames(&ctx, vec![], show);
        assert_eq!(answer, None);
        let question = "分頁「貼上的內容」的內容尚未儲存，要存成檔案嗎？";
        center_of(&shapes, question);
        assert_eq!(frames(&ctx, press(Key::Enter), show).0, Some(Answer::Save));
        assert_eq!(
            frames(&ctx, press(Key::Escape), show).0,
            Some(Answer::Cancel)
        );
        for (label, expected) in [
            ("儲存", Answer::Save),
            ("不儲存", Answer::Discard),
            ("取消", Answer::Cancel),
        ] {
            let pos = center_of(&shapes, label);
            frames(&ctx, vec![egui::Event::PointerMoved(pos)], show);
            assert_eq!(frames(&ctx, click(pos, true), show).0, None);
            assert_eq!(
                frames(&ctx, click(pos, false), show).0,
                Some(expected),
                "{label}"
            );
        }
    }

    #[test]
    fn notice_stays_until_acknowledged() {
        let ctx = egui::Context::default();
        let palette = crate::theme::Theme::Light.palette();
        let show =
            |ctx: &egui::Context| notice(ctx, palette, "寫入失敗", "無法儲存檔案").then_some(());
        let (closed, shapes) = frames(&ctx, vec![], show);
        assert_eq!(closed, None);
        center_of(&shapes, "寫入失敗");
        center_of(&shapes, "無法儲存檔案");
        assert_eq!(frames(&ctx, press(Key::Enter), show).0, Some(()));
        assert_eq!(frames(&ctx, press(Key::Escape), show).0, Some(()));
        let pos = center_of(&shapes, "確定");
        frames(&ctx, vec![egui::Event::PointerMoved(pos)], show);
        frames(&ctx, click(pos, true), show);
        assert_eq!(frames(&ctx, click(pos, false), show).0, Some(()));
    }
}
