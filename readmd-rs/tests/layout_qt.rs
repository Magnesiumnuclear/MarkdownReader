//! 排版和原版（Qt）實測值的對照。
//!
//! 數值是用 tools/qtblocks.py 讓原版的閱讀元件（app/browser.py 的 MarkdownBrowser）排同一份文字量出來的，
//! 螢幕縮放 150%、行高 160%、深色主題。需要系統裝有微軟正黑體、Cascadia Code、新細明體。

use std::path::Path;
use std::sync::Arc;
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
    lay_out_with(doc, view_w, font_pt, 160)
}

/// 測試文件裡的圖片：檔名 → 尺寸。其他的都當成讀不到（破圖替代框）。
fn picture_size(path: &Path) -> Option<(u32, u32)> {
    match path.file_name()?.to_str()? {
        "s10.png" => Some((30, 10)),
        "s20.png" => Some((20, 20)),
        "s40.png" => Some((90, 40)),
        "big.png" => Some((1400, 300)),
        _ => None,
    }
}

fn lay_out_with(doc: Document, view_w: f32, font_pt: f32, line_height_percent: u32) -> Layout {
    let flat = Flat::new(doc);
    let ctx = egui::Context::default();
    ctx.set_fonts(fonts::definitions());
    let mut output = ctx.run_ui(egui::RawInput::default(), |_| {});
    output.textures_delta.clear();
    let width = view_w - 60.0;
    let mut sizes = picture_size;
    let mut env = Env {
        font_pt,
        line_height_percent,
        theme: Theme::Dark,
        width,
        viewport_width: view_w,
        base_dir: Some(Path::new("D:/pictures")),
        pixels_per_point: 1.5,
        image_size: &mut sizes,
        color_now: true,
    };
    let mut layout = Layout::new(&flat, width);
    ctx.fonts_mut(|f| layout.advance(f, &flat, &mut env, Duration::from_secs(60)));
    layout
}

fn assert_height(layout: &Layout, qt: f32) {
    let height = layout.height();
    assert!(
        (height - qt).abs() < TOLERANCE,
        "文件高度 {height}，原版 {qt}"
    );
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
    layout
        .items
        .iter()
        .find(|item| matches!(item.paint, Paint::Checkbox { .. }))
        .expect("沒有核取方塊")
        .rect
}

#[test]
fn columns_with_an_alignment_have_no_borders() {
    // 原版把對齊寫成儲存格的 style 屬性，Qt 就不套樣式表的框線：表格窄 2px、列矮 1px
    let aligned = lay_out(
        "| a | b |\n|---|---|\n| 1 | 2 |\n\npara\n\n| a | b |\n|:--|--:|\n| 1 | 2 |\n\npara\n",
        970.0,
        11.0,
    );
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
            Paint::Text(text) if text.galley.job.text.starts_with(start) => Some(
                text.galley
                    .rows
                    .iter()
                    .map(|row| item.rect.min.x + row.pos.x)
                    .collect(),
            ),
            _ => None,
        })
        .unwrap_or_else(|| panic!("找不到「{start}」"))
}

#[test]
fn header_cells_without_alignment_are_centered() {
    // 原版沒指定對齊的表頭是 <th>，Qt 預設置中（原版「說明」在 217，扣掉左邊距 30）
    let layout = lay_out(
        "| 名稱 | 說明 |\n|---|---|\n| a | 很長很長很長很長很長很長的說明文字 |\n",
        970.0,
        11.0,
    );
    assert_eq!(text_item(&layout, "說明").1, 187.0);
    assert_eq!(text_item(&layout, "很長").1, 74.5);
}

#[test]
fn wrapped_aligned_cells_align_each_line() {
    let cell = "很長很長很長的內容 很長的內容 再來一段 很長很長很長的內容";
    let layout = lay_out(
        &format!("| 中 | 右 |\n|:-:|--:|\n| {cell} | {cell} |\n"),
        500.0,
        11.0,
    );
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
            Paint::Text(text) if text.galley.job.text == cell => Some(
                text.galley
                    .rows
                    .iter()
                    .map(|row| item.rect.min.x + row.pos.x)
                    .collect(),
            ),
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
    assert_height(
        &lay_out(
            "清除：`taskkill /F /IM MarkdownReader.exe` 會一次清乾淨\n",
            300.0,
            16.0,
        ),
        229.6,
    );
}

#[test]
fn a_hard_broken_line_keeps_the_height_of_its_whole_word() {
    // `\MarkdownReader\error.log`，整段找不到斷行點，在「err」後面硬斷；這行仍有「，」那塊內文字型的高度（28）
    assert_height(
        &lay_out(
            "查看 `%LOCALAPPDATA%\\MarkdownReader\\error.log`，未攔截的例外都會寫在這裡\n",
            300.0,
            16.0,
        ),
        239.2,
    );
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
    // 原版的這兩頁是一般的 <h1>、<h2>（Qt 內建邊距、沒有底線）；歡迎頁拿原版同樣 15 列的內容量
    let welcome = lay_out_doc(pages::welcome(), 970.0, 11.0);
    assert_height(&welcome, 1047.3);
    assert!(
        !welcome
            .items
            .iter()
            .any(|item| matches!(item.paint, Paint::Fill(_)) && item.rect.height() == 1.0),
        "標題下面有底線"
    );
    // 快速鍵是 span.mono：等寬字，沒有行內碼的底色
    let key = welcome
        .items
        .iter()
        .find_map(|item| match &item.paint {
            Paint::Text(text) if text.galley.job.text == "Ctrl + O" => {
                Some(text.galley.job.sections[0].format.clone())
            }
            _ => None,
        })
        .expect("找不到 Ctrl + O");
    assert_eq!(key.font_id.family, egui::FontFamily::Monospace);
    assert_eq!(key.background, egui::Color32::TRANSPARENT);

    let missing = Path::new("D:/no_such_dir_probe/missing.md");
    let Err(error) = document::read_text_file(missing) else {
        panic!("這個路徑應該不存在")
    };
    assert_height(
        &lay_out_doc(pages::error(&error, missing), 970.0, 11.0),
        297.9,
    );
}

#[test]
fn list_markers_are_placed_like_qt() {
    // 原版（Qt 的 drawListItem）：每層都是實心圓，直徑是行距的三分之一，右緣離文字一個空白寬，
    // 在字型高度裡垂直置中。期望值是用原版的 QFontMetricsF 照同一個公式算的，再扣掉左邊距 30
    let bullets = |pt: f32| -> Vec<egui::Rect> {
        let layout = lay_out(
            "- 第一層\n    - 第二層\n        - 第三層\n\n段落\n",
            600.0,
            pt,
        );
        layout
            .items
            .iter()
            .filter(|item| matches!(item.paint, Paint::Bullet(_)))
            .map(|item| item.rect)
            .collect()
    };
    let near = |got: egui::Rect, qt: [f32; 4]| {
        let values = [got.min.x, got.max.x, got.min.y, got.max.y];
        assert!(
            values.iter().zip(qt).all(|(g, q)| (g - q).abs() < 0.02),
            "{values:?}，原版 {qt:?}"
        );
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
            Paint::Text(text) if text.galley.job.text == "1." => {
                Some((item.rect.min.x, item.rect.max.x))
            }
            _ => None,
        })
        .expect("找不到 1.");
    assert!((right - 36.25).abs() < 0.02, "右緣 {right}");
}

#[test]
fn inline_images_sit_on_the_baseline_like_qt() {
    // tests/data/inline_images.md：段落、標題、清單、引言、表格、任務、定義清單裡的圖片，換行處的圖片，
    // 破圖替代框、太寬縮小的圖。原版文件高度和每張圖的（左緣, 底部），用 tools/qtblocks.py 量的，左緣扣掉左邊距 30
    let text = include_str!("data/inline_images.md");
    let layout = lay_out(text, 970.0, 11.0);
    assert_height(&layout, 2728.1);
    let qt: [(f32, f32); 28] = [
        (48.8, 140.0),
        (0.0, 192.4),
        (23.8, 192.4),
        (0.0, 264.8),
        (0.0, 342.8),
        (40.0, 444.8),
        (58.8, 490.8),
        (40.0, 643.2),
        (22.0, 737.2),
        (55.8, 837.2),
        (59.5, 941.2),
        (0.0, 1015.2),
        (33.8, 1042.9),
        (168.5, 1093.3),
        (15.5, 1160.3),
        (168.3, 1140.3),
        (735.0, 1300.8),
        (645.0, 1369.6),
        (54.0, 1454.0),
        (87.8, 1502.5),
        (63.8, 1594.3),
        (0.0, 1844.9),
        (0.0, 2085.9),
        (0.0, 2318.1),
        (30.0, 2444.9),
        (0.0, 2484.9),
        (23.8, 2484.9),
        (54.0, 2537.3),
    ];
    let mut got: Vec<(f32, f32)> = layout
        .items
        .iter()
        .filter(|item| matches!(item.paint, Paint::Image { .. } | Paint::Broken { .. }))
        .map(|item| (item.rect.left(), item.rect.bottom()))
        .collect();
    // 同一行、同一列的圖片依頂端放，順序和文件不一定一樣：兩邊都照位置排好再比
    assert_eq!(got.len(), qt.len(), "{got:?}");
    got.sort_by(|a, b| a.1.total_cmp(&b.1).then(a.0.total_cmp(&b.0)));
    let mut want = qt.to_vec();
    want.sort_by(|a, b| a.1.total_cmp(&b.1).then(a.0.total_cmp(&b.0)));
    for (g, q) in got.iter().zip(&want) {
        // egui 的字、圖片都對齊裝置像素，差一個像素以內
        assert!(
            (g.0 - q.0).abs() < 1.0 && (g.1 - q.1).abs() < 0.7,
            "{g:?}，原版 {q:?}"
        );
    }

    assert_height(
        &lay_out_with(markdown::parse(text), 700.0, 16.0, 140),
        2841.0,
    );
    assert_height(
        &lay_out_with(markdown::parse(text), 970.0, 24.0, 200),
        4765.6,
    );
    assert_height(&lay_out(text, 1600.0, 8.0), 2708.7);
}

#[test]
fn fullwidth_spaces_take_the_same_room_as_in_qt() {
    // tests/data/fullwidth_spaces.md：各種區塊開頭、句中、換行後的全形空白，換行位置也受影響
    let text = include_str!("data/fullwidth_spaces.md");
    for (view_w, font_pt, height) in [
        (420.0, 11.0, 2279.3),
        (500.0, 14.0, 2831.1),
        (970.0, 11.0, 1895.3),
        (970.0, 24.0, 3982.5),
    ] {
        assert_height(&lay_out(text, view_w, font_pt), height);
    }
}

#[test]
fn wide_spaces_take_the_same_room_as_in_qt() {
    // tests/data/wide_spaces.md：同一份內容換成 `&emsp;`、`&ensp;`、`&thinsp;` 和直接打的 em 空格
    let text = include_str!("data/wide_spaces.md");
    for (view_w, font_pt, height) in [
        (420.0, 11.0, 2598.1),
        (500.0, 14.0, 3216.5),
        (833.0, 11.0, 2246.1),
        (970.0, 24.0, 4556.1),
    ] {
        assert_height(&lay_out(text, view_w, font_pt), height);
    }
}

#[test]
fn items_are_ordered_by_their_top() {
    // `visible` 由上往下找，遇到頂端超過畫面下緣的項目就停：後面的項目頂端不能更高
    let layout = lay_out(include_str!("data/inline_images.md"), 970.0, 11.0);
    let cell = "| 一 | ![m](s40.png) ![n](s10.png) |\n|---|---|\n| ![a](s10.png)<br>![b](s40.png)<br>字 | 字 |\n";
    for layout in [layout, lay_out(cell, 970.0, 11.0)] {
        let mut lowest = 0.0;
        for item in &layout.items {
            // 差一像素是對齊裝置像素和表格框線，不影響；清單的圓點在字的高度裡置中，比它後面的文字低幾像素，也不影響
            if !matches!(item.paint, Paint::Bullet(_)) {
                assert!(
                    item.rect.top() >= lowest - 1.0,
                    "{:?} 前面有頂端在 {lowest} 的項目",
                    item.rect
                );
                lowest = f32::max(lowest, item.rect.top());
            }
        }
    }
}

#[test]
fn coloring_later_does_not_move_anything() {
    // 先畫沒上色的、背景算好再補，要和一開始就上色的完全一樣（含折行、中文、斜體的註解、空行）
    let long = "let 很長的變數名稱 = compute(alpha, beta) + \"字串裡有中文\"; ".repeat(4);
    let text = format!(
        "開頭\n\n```rust\n/// *註解* italic\nfn main() {{\n\n    {long}\n}}\n```\n\n```沒有這種語言\nabc\n```\n\n- 清單\n\n    ```python\n    def f(x): # 註解\n        return 'x'\n    ```\n\n結尾\n"
    );
    let flat = Arc::new(Flat::new(markdown::parse(&text)));
    let ctx = egui::Context::default();
    ctx.set_fonts(fonts::definitions());
    let mut output = ctx.run_ui(egui::RawInput::default(), |_| {});
    output.textures_delta.clear();
    let lay_out = |flat: &Flat, color_now| {
        let mut sizes = picture_size;
        let mut env = Env {
            font_pt: 11.0,
            line_height_percent: 160,
            theme: Theme::Dark,
            width: 640.0,
            viewport_width: 700.0,
            base_dir: None,
            pixels_per_point: 1.5,
            image_size: &mut sizes,
            color_now,
        };
        let mut layout = Layout::new(flat, 640.0);
        ctx.fonts_mut(|f| layout.advance(f, flat, &mut env, Duration::from_secs(60)));
        layout
    };
    let describe = |layout: &Layout, colors: bool| -> Vec<String> {
        let item = |item: &readmd::layout::Item| match &item.paint {
            Paint::Text(text) => {
                let rows: Vec<_> = text
                    .galley
                    .rows
                    .iter()
                    .map(|r| {
                        (
                            r.pos,
                            r.glyphs.iter().map(|g| (g.chr, g.pos)).collect::<Vec<_>>(),
                        )
                    })
                    .collect();
                let formats: Vec<_> = text
                    .job
                    .sections
                    .iter()
                    .map(|s| (s.byte_range.clone(), s.format.color, s.format.italics))
                    .collect();
                format!(
                    "{:?} {rows:?} {:?}",
                    item.rect,
                    if colors { formats } else { Vec::new() }
                )
            }
            other => format!("{:?} {other:?}", item.rect),
        };
        layout.items.iter().map(item).collect()
    };

    let mut later = lay_out(&flat, false);
    assert!(later.awaits_colors());
    let plain = describe(&later, true);
    ctx.fonts_mut(|f| later.apply_colors(f, &flat, Theme::Dark));
    assert_eq!(describe(&later, true), plain, "還沒算好，什麼都不變");

    let (sender, done) = std::sync::mpsc::channel();
    assert!(flat.color_in_background(true, move || sender.send(()).unwrap()));
    assert_eq!(done.iter().count(), 3, "每塊通知一次，做完就結束");
    ctx.fonts_mut(|f| later.apply_colors(f, &flat, Theme::Light));
    assert!(later.awaits_colors(), "算的是深色，淺色還沒有");
    ctx.fonts_mut(|f| later.apply_colors(f, &flat, Theme::Dark));
    assert!(!later.awaits_colors());
    let now = lay_out(&Flat::new(markdown::parse(&text)), true);
    assert_eq!(describe(&later, true), describe(&now, true));
    assert_ne!(describe(&later, true), plain, "真的有上色");
    assert_eq!(later.height(), now.height());

    // 沒上色的和上了色的，字的位置一樣（畫面不會跳動）
    let plain = lay_out(&Flat::new(markdown::parse(&text)), false);
    assert_eq!(describe(&plain, false), describe(&now, false));
}

#[test]
fn italics_wrap_like_qt() {
    // tests/data/italics.md：行尾的斜體字往右凸出的部分也要放得下。原版的文件高度，用 tools/qtblocks.py 量的
    let text = include_str!("data/italics.md");
    for (width, pt, line_height, qt) in [
        (970.0, 11.0, 160, 579.0),
        (700.0, 16.0, 160, 1017.2),
        (640.0, 13.0, 140, 758.7),
        (555.0, 11.0, 160, 736.0),
        (823.0, 9.0, 160, 487.0),
        (1000.0, 20.0, 160, 1132.3),
        (970.0, 24.0, 200, 1704.0),
        // 以下的寬度剛好卡在邊上，少算任何一條規則高度都會不同：
        // 行尾的字凸出去、所以提早換行
        (785.0, 9.0, 160, 535.0),
        (518.0, 16.0, 160, 1237.4),
        (656.0, 20.0, 160, 1467.7),
        (980.0, 24.0, 160, 1498.0),
        // 字詞中間的字凸出去不算
        (923.0, 11.0, 160, 608.0),
        // 粗體宣告的凸出量很小，離邊界還遠時不看
        (587.0, 9.0, 160, 586.2),
        (719.0, 11.0, 160, 672.0),
        (524.0, 16.0, 160, 1151.6),
    ] {
        let height = lay_out_with(markdown::parse(text), width, pt, line_height).height();
        assert!(
            (height - qt).abs() < TOLERANCE,
            "寬 {width}、{pt}pt、行高 {line_height}：{height}，原版 {qt}"
        );
    }
}

#[test]
fn coloring_reports_when_a_comment_wraps_differently() {
    // 斜體的註解剛好在行尾時，上色後多折一行：後面的內容要往下移，得整份重排
    let text = "```python\n# 註解註解註解註解註解\n```\n";
    let ctx = egui::Context::default();
    ctx.set_fonts(fonts::definitions());
    let mut output = ctx.run_ui(egui::RawInput::default(), |_| {});
    output.textures_delta.clear();
    let rows = |layout: &Layout| -> usize {
        layout
            .items
            .iter()
            .map(|item| {
                if let Paint::Text(text) = &item.paint {
                    text.galley.rows.len()
                } else {
                    0
                }
            })
            .sum()
    };
    let mut seen = [0, 0];
    for step in 0..40 {
        let width = 190.0 + step as f32;
        let flat = Arc::new(Flat::new(markdown::parse(text)));
        let mut sizes = picture_size;
        let mut env = Env {
            font_pt: 11.0,
            line_height_percent: 160,
            theme: Theme::Dark,
            width,
            viewport_width: 700.0,
            base_dir: None,
            pixels_per_point: 1.0,
            image_size: &mut sizes,
            color_now: false,
        };
        let mut layout = Layout::new(&flat, width);
        ctx.fonts_mut(|f| layout.advance(f, &flat, &mut env, Duration::from_secs(60)));
        let before = rows(&layout);
        let (sender, done) = std::sync::mpsc::channel();
        assert!(flat.color_in_background(true, move || sender.send(()).unwrap()));
        done.recv().unwrap();
        let moved = ctx.fonts_mut(|f| layout.apply_colors(f, &flat, Theme::Dark));
        assert_eq!(moved, rows(&layout) != before, "寬 {width}");
        seen[usize::from(moved)] += 1;
    }
    assert!(seen[0] > 0 && seen[1] > 0, "兩種情形都要測到：{seen:?}");
}
