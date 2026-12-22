//! 排版和原版（Qt）實測值的對照。
//!
//! 數值是用 tools/qtblocks.py 讓原版的閱讀元件（app/browser.py 的 MarkdownBrowser）排同一份文字量出來的，
//! 螢幕縮放 150%、行高 160%、深色主題。需要系統裝有微軟正黑體、Cascadia Code、新細明體。

use std::path::Path;
use std::time::Duration;

use eframe::egui;
use readmd::layout::{Env, Flat, Layout, Paint};
use readmd::markdown::Document;
use readmd::theme::Theme;
use readmd::{document, fonts, markdown, pages};

/// 原版量到的文件高度只印到小數一位。
const TOLERANCE: f32 = 0.05;

/// 用 `view_w` 寬的閱讀區、`font_pt` 的字級排版。
fn lay_out(text: &str, view_w: f32, font_pt: f32) -> Layout {
    lay_out_doc(markdown::parse(text), view_w, font_pt)
}

fn lay_out_doc(doc: Document, view_w: f32, font_pt: f32) -> Layout {
    let flat = Flat::new(doc);
    let ctx = egui::Context::default();
    ctx.set_fonts(fonts::definitions());
    let mut output = ctx.run_ui(egui::RawInput::default(), |_| {});
    output.textures_delta.clear();
    let width = view_w - 60.0;
    let mut sizes = |_: &Path| None;
    let mut env = Env {
        font_pt,
        line_height_percent: 160,
        theme: Theme::Dark,
        width,
        viewport_width: view_w,
        base_dir: None,
        pixels_per_point: 1.5,
        image_size: &mut sizes,
    };
    let mut layout = Layout::new(&flat, width);
    ctx.fonts_mut(|f| layout.advance(f, &flat, &mut env, Duration::from_secs(60)));
    layout
}

fn assert_height(layout: &Layout, qt: f32) {
    let height = layout.height();
    assert!((height - qt).abs() < TOLERANCE, "文件高度 {height}，原版 {qt}");
}

/// 文字開頭是 `start` 的文字項目：它的左上角，和第一個字的左緣。
fn text_item(layout: &Layout, start: &str) -> (egui::Pos2, f32) {
    layout
        .items
        .iter()
        .find_map(|item| match &item.paint {
            Paint::Text(text) if text.galley.job.text.starts_with(start) => {
                let glyph_x = text.galley.rows[0].glyphs[0].pos.x;
                Some((item.rect.min, item.rect.min.x + glyph_x))
            }
            _ => None,
        })
        .unwrap_or_else(|| panic!("找不到「{start}」"))
}

/// 文字開頭是 `start` 的文字項目，第一個字的基線 y。
fn baseline(layout: &Layout, start: &str) -> f32 {
    layout
        .items
        .iter()
        .find_map(|item| match &item.paint {
            Paint::Text(text) if text.galley.job.text.starts_with(start) => {
                let row = &text.galley.rows[0];
                Some(item.rect.min.y + row.pos.y + row.glyphs[0].pos.y)
            }
            _ => None,
        })
        .unwrap_or_else(|| panic!("找不到「{start}」"))
}

fn checkbox_rect(layout: &Layout) -> egui::Rect {
    layout.items.iter().find(|item| matches!(item.paint, Paint::Checkbox { .. })).expect("沒有核取方塊").rect
}

#[test]
fn columns_with_an_alignment_have_no_borders() {
    // 原版把對齊寫成儲存格的 style 屬性，Qt 就不套樣式表的框線：表格窄 2px、列矮 1px
    let aligned = lay_out("| a | b |\n|---|---|\n| 1 | 2 |\n\npara\n\n| a | b |\n|:--|--:|\n| 1 | 2 |\n\npara\n", 970.0, 11.0);
    assert_height(&aligned, 366.0);
    // 有框線和沒框線的欄混在一起：沒框線的格子內容高半個像素
    let mixed = lay_out(
        "| a | b | c |\n|---|:-:|---|\n| 1 | 2 | 3 |\n\npara\n\n| a | b | c |\n|:--|---|--:|\n| 1 | 2 | 3 |\n\npara\n",
        970.0,
        11.0,
    );
    assert_height(&mixed, 370.0);
    assert_eq!(text_item(&mixed, "a").0.y, 44.5);
    assert_eq!(text_item(&mixed, "b").0.y, 44.0);
    assert_eq!(text_item(&mixed, "2").0.y, 91.0);
}

/// 文字開頭是 `start` 的文字項目，每一行的左緣。
fn rows_x(layout: &Layout, start: &str) -> Vec<f32> {
    layout
        .items
        .iter()
        .find_map(|item| match &item.paint {
            Paint::Text(text) if text.galley.job.text.starts_with(start) => {
                Some(text.galley.rows.iter().map(|row| item.rect.min.x + row.pos.x).collect())
            }
            _ => None,
        })
        .unwrap_or_else(|| panic!("找不到「{start}」"))
}

#[test]
fn header_cells_without_alignment_are_centered() {
    // 原版沒指定對齊的表頭是 <th>，Qt 預設置中（原版「說明」在 217，扣掉左邊距 30）
    let layout = lay_out("| 名稱 | 說明 |\n|---|---|\n| a | 很長很長很長很長很長很長的說明文字 |\n", 970.0, 11.0);
    assert_eq!(text_item(&layout, "說明").1, 187.0);
    assert_eq!(text_item(&layout, "很長").1, 74.5);
}

#[test]
fn wrapped_aligned_cells_align_each_line() {
    let cell = "很長很長很長的內容 很長的內容 再來一段 很長很長很長的內容";
    let layout = lay_out(&format!("| 中 | 右 |\n|:-:|--:|\n| {cell} | {cell} |\n"), 500.0, 11.0);
    // 原版每一行各自置中、靠右；Rust 取到裝置像素，差半個像素以內
    let close = |got: Vec<f32>, qt: [f32; 3]| {
        assert_eq!(got.len(), 3, "{got:?}");
        for (g, q) in got.iter().zip(qt) {
            assert!((g - q).abs() <= 0.5, "{got:?}，原版 {qt:?}");
        }
    };
    let cells: Vec<Vec<f32>> = layout
        .items
        .iter()
        .filter_map(|item| match &item.paint {
            Paint::Text(text) if text.galley.job.text == cell => {
                Some(text.galley.rows.iter().map(|row| item.rect.min.x + row.pos.x).collect())
            }
            _ => None,
        })
        .collect();
    assert_eq!(cells.len(), 2);
    close(cells[0].clone(), [18.12, 16.25, 87.5]);
    close(cells[1].clone(), [242.25, 238.5, 381.0]);
    assert_eq!(rows_x(&layout, "中"), [102.5]);
    // 在空白處斷行時，行尾的空白不算寬度（原版 25.16、14.88、95.97）
    let words = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda";
    let layout = lay_out(&format!("| 右 |\n|--:|\n| {words} |\n"), 270.0, 11.0);
    close(rows_x(&layout, "alpha"), [25.16, 14.88, 95.97]);
}

#[test]
fn task_checkbox_is_an_inline_image_on_the_baseline() {
    let text = "- [x] 已完成\n- [ ] 未完成\n  第二行接續\n\n段落\n";
    // 8pt 時 14px 的核取方塊比字高，把第一行撐高
    let small = lay_out(text, 970.0, 8.0);
    assert_height(&small, 154.4);
    assert_height(&lay_out(text, 970.0, 11.0), 172.0);
    assert_height(&lay_out(text, 970.0, 24.0), 282.4);
    // 方塊 15px 在 150% 縮放下是 22 個裝置像素、排成 14px；字緊接在方塊後面
    assert_eq!(checkbox_rect(&small).size(), egui::vec2(14.0, 14.0));
    assert_eq!(checkbox_rect(&small).min, egui::pos2(40.0, 30.0));
    assert_eq!(text_item(&small, "已完成").1, 54.0);
    // 方塊比字的 ascent（11.83）高，字的基線跟著方塊的底邊（原版 44.0）
    let line = baseline(&small, "已完成");
    assert!((line - 44.0).abs() < 0.5, "基線 {line}，原版 44.0");
    // 24pt 時字比方塊高：方塊底邊貼在基線上（原版方塊頂端 50.422）
    let large = lay_out(text, 970.0, 24.0);
    let top = checkbox_rect(&large).min.y;
    assert!((top - 50.422).abs() < 0.01, "方塊頂端 {top}，原版 50.422");
}

#[test]
fn h6_size_and_margins_follow_its_point_size() {
    let text = "para\n\n###### 六級標題\n\npara\n";
    assert_height(&lay_out(text, 970.0, 11.0), 167.2);
    // 13pt：h6 是 9.4pt（不是 9.36pt），畫成 13px
    assert_height(&lay_out(text, 970.0, 13.0), 182.6);
    // 16pt：邊距的 em 是 11.5pt 微軟正黑體的高度 20，上 24、下 6
    assert_height(&lay_out(text, 970.0, 16.0), 205.2);
}

#[test]
fn trailing_spaces_do_not_add_their_font_to_the_line() {
    // 「MarkdownReader.exe 」這行只有程式碼字型的高度（25），後面那個內文的空白不算
    assert_height(&lay_out("清除：`taskkill /F /IM MarkdownReader.exe` 會一次清乾淨\n", 300.0, 16.0), 229.6);
}

#[test]
fn a_hard_broken_line_keeps_the_height_of_its_whole_word() {
    // `\MarkdownReader\error.log`，整段找不到斷行點，在「err」後面硬斷；這行仍有「，」那塊內文字型的高度（28）
    assert_height(&lay_out("查看 `%LOCALAPPDATA%\\MarkdownReader\\error.log`，未攔截的例外都會寫在這裡\n", 300.0, 16.0), 239.2);
}

#[test]
fn a_long_unbreakable_run_lays_out_in_linear_time() {
    // 一長串不能斷的字硬斷成上千列（每列都要知道它所在那一段碰到哪些塊）
    let text = format!("前 {} 後", "Abc".repeat(60_000));
    let start = std::time::Instant::now();
    let layout = lay_out(&text, 970.0, 11.0);
    let elapsed = start.elapsed();
    assert!(layout.height() > 10_000.0, "{}", layout.height());
    assert!(elapsed < Duration::from_secs(10), "{elapsed:?}");
}

#[test]
fn welcome_and_error_pages_match_the_original() {
    // 原版的這兩頁是一般的 <h1>、<h2>（Qt 內建邊距、沒有底線）；歡迎頁拿原版同樣 12 列的內容量
    let welcome = lay_out_doc(pages::welcome(), 970.0, 11.0);
    assert_height(&welcome, 904.3);
    assert!(!welcome.items.iter().any(|item| matches!(item.paint, Paint::Fill(_)) && item.rect.height() == 1.0), "標題下面有底線");
    // 快速鍵是 span.mono：等寬字，沒有行內碼的底色
    let key = welcome
        .items
        .iter()
        .find_map(|item| match &item.paint {
            Paint::Text(text) if text.galley.job.text == "Ctrl + O" => Some(text.galley.job.sections[0].format.clone()),
            _ => None,
        })
        .expect("找不到 Ctrl + O");
    assert_eq!(key.font_id.family, egui::FontFamily::Monospace);
    assert_eq!(key.background, egui::Color32::TRANSPARENT);

    let missing = Path::new("D:/no_such_dir_probe/missing.md");
    let Err(error) = document::read_text_file(missing) else { panic!("這個路徑應該不存在") };
    assert_height(&lay_out_doc(pages::error(&error, missing), 970.0, 11.0), 297.9);
}

#[test]
fn list_markers_are_placed_like_qt() {
    // 原版（Qt 的 drawListItem）：每層都是實心圓，直徑是行距的三分之一，右緣離文字一個空白寬，
    // 在字型高度裡垂直置中。期望值是用原版的 QFontMetricsF 照同一個公式算的，再扣掉左邊距 30
    let bullets = |pt: f32| -> Vec<egui::Rect> {
        let layout = lay_out("- 第一層\n    - 第二層\n        - 第三層\n\n段落\n", 600.0, pt);
        layout.items.iter().filter(|item| matches!(item.paint, Paint::Bullet(_))).map(|item| item.rect).collect()
    };
    let near = |got: egui::Rect, qt: [f32; 4]| {
        let values = [got.min.x, got.max.x, got.min.y, got.max.y];
        assert!(values.iter().zip(qt).all(|(g, q)| (g - q).abs() < 0.02), "{values:?}，原版 {qt:?}");
    };
    let at11 = bullets(11.0);
    assert_eq!(at11.len(), 3);
    near(at11[0], [29.604, 36.25, 36.646, 43.292]);
    near(at11[1], [69.604, 76.25, 82.646, 89.292]);
    near(bullets(24.0)[0], [17.812, 32.0, 44.188, 58.375]);
    near(bullets(8.0)[0], [32.375, 37.25, 34.875, 39.75]);

    // 編號的右緣也離文字一個空白寬（11pt 是 3.75）
    let numbers = lay_out("1. 第一\n2. 第二\n", 600.0, 11.0);
    let (_, right) = numbers
        .items
        .iter()
        .find_map(|item| match &item.paint {
            Paint::Text(text) if text.galley.job.text == "1." => Some((item.rect.min.x, item.rect.max.x)),
            _ => None,
        })
        .expect("找不到 1.");
    assert!((right - 36.25).abs() < 0.02, "右緣 {right}");
}
