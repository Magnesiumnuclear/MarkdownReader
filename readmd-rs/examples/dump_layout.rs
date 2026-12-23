//! 把一份 Markdown 排版後的文字項目位置印出來，用來和原版（Qt）的區塊位置對照。
//!
//! `cargo run --example dump_layout -- <檔案.md> [閱讀區寬度] [字級 pt] [行高 %]`
//!
//! 檔案寫 `::welcome` 排歡迎頁、`::error:<路徑>` 排開那個路徑的錯誤頁。

use std::path::{Path, PathBuf};
use std::time::Duration;

use eframe::egui;
use readmd::layout::{Env, Flat, Layout, Paint};
use readmd::theme::Theme;
use readmd::{document, fonts, markdown, pages};

fn main() {
    let mut args = std::env::args().skip(1);
    let path = PathBuf::from(args.next().expect("用法：dump_layout <檔案.md> [寬度]"));
    let view_w: f32 = args.next().and_then(|w| w.parse().ok()).unwrap_or(970.0);
    let font_pt: f32 = args.next().and_then(|w| w.parse().ok()).unwrap_or(11.0);
    let line_height_percent: u32 = args.next().and_then(|w| w.parse().ok()).unwrap_or(160);
    let name = path.to_string_lossy().into_owned();
    let doc = if name == "::welcome" {
        pages::welcome()
    } else if let Some(target) = name.strip_prefix("::error:") {
        let Err(error) = document::read_text_file(Path::new(target)) else {
            panic!("這個路徑讀得到，沒有錯誤頁")
        };
        pages::error(&error, Path::new(target))
    } else {
        markdown::parse(&document::read_text_file(&path).expect("讀不到檔案").text)
    };
    let flat = Flat::new(doc);

    let ctx = egui::Context::default();
    ctx.set_fonts(fonts::definitions());
    let mut output = ctx.run_ui(egui::RawInput::default(), |_| {});
    output.textures_delta.clear();

    let width = view_w - 60.0;
    let base_dir = path.parent().map(Path::to_path_buf);
    let mut sizes = |p: &Path| {
        image::ImageReader::open(p)
            .ok()?
            .with_guessed_format()
            .ok()?
            .into_dimensions()
            .ok()
    };
    let mut env = Env {
        font_pt,
        line_height_percent,
        theme: Theme::Dark,
        width,
        viewport_width: view_w,
        base_dir: base_dir.as_deref(),
        // 和原版比對時要用同一個螢幕縮放比例（破圖替代框的大小跟著它進位）
        pixels_per_point: std::env::var("DUMP_PPP")
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(1.0),
        image_size: &mut sizes,
        color_now: true,
    };
    let mut layout = Layout::new(&flat, width);
    ctx.fonts_mut(|f| {
        layout.advance(f, &flat, &mut env, Duration::from_secs(60));
    });
    println!("doc height {:.1}", layout.height());
    for item in &layout.items {
        if let Paint::Image { .. } | Paint::Broken { .. } = &item.paint {
            let (min, size) = (item.rect.min, item.rect.size());
            println!(
                "image y={:7.1} h={:6.1} x={:6.1} w={:6.1}",
                min.y, size.y, min.x, size.x
            );
        }
        if let Paint::Text(text) = &item.paint {
            let rows: Vec<(f32, f32)> = text
                .galley
                .rows
                .iter()
                .take(3)
                .map(|r| (r.pos.y, r.rect().height()))
                .collect();
            let snippet: String = text.galley.job.text.chars().take(20).collect();
            println!(
                "text y={:7.1} h={:6.1} x={:6.1} rows={rows:?} {snippet:?}",
                item.rect.min.y,
                item.rect.height(),
                item.rect.min.x
            );
            if std::env::var_os("DUMP_ROWS").is_some() {
                for row in &text.galley.rows {
                    let line: String = row.glyphs.iter().map(|g| g.chr).collect();
                    println!(
                        "    row x={:6.1} y={:6.1} w={:6.1} {line:?}",
                        item.rect.min.x + row.pos.x,
                        row.pos.y,
                        row.rect().width()
                    );
                }
            }
        }
    }
}
