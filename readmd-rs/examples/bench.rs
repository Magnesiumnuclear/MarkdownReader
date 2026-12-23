//! 速度比較用：在同一個行程裡量讀檔、解析、排版、重排與搜尋，結果以 JSON 印出（每份文件一行）。
//!
//! `cargo run --release --example bench -- <次數> <搜尋詞,以逗號分隔> <檔案.md>...`
//!
//! 每一項先丟掉兩次暖機，再取 `<次數>` 個樣本（毫秒）。排版的設定比照原版的基準測試：
//! 字級 11 pt、行高 160%、內文欄寬 900、深色主題；重排量「字級 +1」與「換成淺色主題」。
//! 每個樣本之間跑兩個空的 egui 畫面，讓上一次排好的字串快取過期，量到的才是真的重排。

use std::fmt::Write as _;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use eframe::egui;
use readmd::layout::{Env, Flat, Layout};
use readmd::search::{self, SearchOptions};
use readmd::theme::Theme;
use readmd::{document, fonts, highlight, markdown};

const WARMUP: usize = 2;
const FONT_PT: f32 = 11.0;
const LINE_HEIGHT: u32 = 160;
const COLUMN: f32 = 900.0;
const VIEWPORT: f32 = 1260.0;
/// 「首屏」：排到文件高度超過這個值（閱讀區高度）為止。
const FIRST_SCREEN: f32 = 800.0;

fn main() {
    let mut args = std::env::args().skip(1);
    let runs: usize = args
        .next()
        .and_then(|v| v.parse().ok())
        .expect("用法：bench <次數> <搜尋詞> <檔案>...");
    let words: Vec<String> = args
        .next()
        .map(|w| w.split(',').map(str::to_owned).collect())
        .unwrap_or_default();
    let paths: Vec<PathBuf> = args.map(PathBuf::from).collect();

    let ctx = egui::Context::default();
    ctx.set_fonts(fonts::definitions());
    flush(&ctx);
    let started = Instant::now();
    highlight::get();
    let load = ms(started.elapsed());
    let (first, all) = paths.first().map_or((0.0, 0.0), |path| cold_colors(path));
    println!("{{\"syntax_load_ms\":{load:.3},\"cold_color_ms\":[{first:.3},{all:.3}]}}");

    for path in &paths {
        println!("{}", bench_file(&ctx, path, runs, &words));
    }
}

/// 這個行程第一次替一份文件上色（語法、正規式都還沒準備好）：第一塊、全部各花多少毫秒。
/// app 冷啟動時先畫沒上色的程式碼，顏色大約晚這麼久才出現。
fn cold_colors(path: &Path) -> (f64, f64) {
    let text = document::read_text_file(path).expect("讀不到檔案").text;
    let flat = Arc::new(Flat::new(markdown::parse(&text)));
    let (sender, done) = std::sync::mpsc::channel();
    let started = Instant::now();
    flat.color_in_background(true, move || {
        let _ = sender.send(ms(started.elapsed()));
    });
    let times: Vec<f64> = done.iter().collect();
    (
        times.first().copied().unwrap_or(0.0),
        times.last().copied().unwrap_or(0.0),
    )
}

/// 跑兩個空畫面：字型貼圖該清就清，上一次排好的字串從快取裡過期。
/// 設了 `BENCH_NO_FLUSH` 就不跑（用來確認快取真的有清掉：不清的話重排會快很多）。
fn flush(ctx: &egui::Context) {
    if std::env::var_os("BENCH_NO_FLUSH").is_some() {
        return;
    }
    for _ in 0..2 {
        let mut output = ctx.run_ui(egui::RawInput::default(), |_| {});
        output.textures_delta.clear();
    }
}

fn ms(d: Duration) -> f64 {
    d.as_secs_f64() * 1000.0
}

fn sample(ctx: &egui::Context, runs: usize, mut action: impl FnMut() -> Duration) -> Vec<f64> {
    (0..WARMUP + runs)
        .map(|_| {
            flush(ctx);
            ms(action())
        })
        .skip(WARMUP)
        .collect()
}

/// 排一次版。`first` 時排到超過首屏高度就停，否則整份排完。回傳花的時間與排完的高度。
fn lay_out(
    ctx: &egui::Context,
    flat: &Flat,
    font_pt: f32,
    theme: Theme,
    first: bool,
) -> (Duration, f32) {
    let mut sizes = |_: &Path| None;
    let mut env = Env {
        font_pt,
        line_height_percent: LINE_HEIGHT,
        theme,
        width: COLUMN,
        viewport_width: VIEWPORT,
        base_dir: None,
        pixels_per_point: 1.0,
        image_size: &mut sizes,
        // app 開檔時先畫沒上色的程式碼，在背景上色：首屏不含上色，整份才含
        color_now: !first,
    };
    ctx.fonts_mut(|fonts| {
        let started = Instant::now();
        let mut layout = Layout::new(flat, COLUMN);
        if first {
            while !layout.advance(fonts, flat, &mut env, Duration::ZERO)
                && layout.height() < FIRST_SCREEN
            {}
        } else {
            layout.advance(fonts, flat, &mut env, Duration::from_secs(600));
        }
        (started.elapsed(), layout.height())
    })
}

fn bench_file(ctx: &egui::Context, path: &Path, runs: usize, words: &[String]) -> String {
    let read = sample(ctx, runs, || {
        let started = Instant::now();
        document::read_text_file(path).expect("讀不到檔案");
        started.elapsed()
    });
    let text = document::read_text_file(path).expect("讀不到檔案").text;
    let parse = sample(ctx, runs, || {
        let started = Instant::now();
        let flat = Flat::new(markdown::parse(&text));
        std::hint::black_box(&flat);
        started.elapsed()
    });
    let flat = Flat::new(markdown::parse(&text));
    let height = lay_out(ctx, &flat, FONT_PT, Theme::Dark, false).1;
    let mut out = String::new();
    let name = path
        .file_stem()
        .map(|s| s.to_string_lossy().into_owned())
        .unwrap_or_default();
    let _ = write!(
        out,
        "{{\"doc\":\"{name}\",\"bytes\":{},\"height\":{height:.1}",
        text.len()
    );
    let mut field = |key: &str, values: &[f64]| {
        let list: Vec<String> = values.iter().map(|v| format!("{v:.3}")).collect();
        let _ = write!(out, ",\"{key}\":[{}]", list.join(","));
    };
    field("read", &read);
    field("parse", &parse);
    // 開檔：每次都是新的 Flat（程式碼高亮的快取是空的），和真的開一份文件一樣。
    // 改字級、換主題：沿用同一份 Flat（app 裡也是），高亮已經算過；換主題在暖機時兩種都算過了，
    // 量到的是「來回切換」的情況（原版也是每個主題的 HTML 各快取一份）。
    for (key, font_pt, theme) in [
        ("layout", FONT_PT, Theme::Dark),
        ("font", FONT_PT + 1.0, Theme::Dark),
        ("theme", FONT_PT, Theme::Light),
    ] {
        let opening = key == "layout";
        let pick = || {
            if opening {
                Some(Flat::new(markdown::parse(&text)))
            } else {
                None
            }
        };
        let full = sample(ctx, runs, || {
            let fresh = pick();
            lay_out(ctx, fresh.as_ref().unwrap_or(&flat), font_pt, theme, false).0
        });
        let first = sample(ctx, runs, || {
            let fresh = pick();
            lay_out(ctx, fresh.as_ref().unwrap_or(&flat), font_pt, theme, true).0
        });
        field(&format!("{key}_full"), &full);
        field(&format!("{key}_first"), &first);
    }
    let units = || flat.units.iter().map(String::as_str);
    let mut counts = Vec::new();
    for word in words {
        let found = search::find_in_units(units(), word, SearchOptions::default()).len();
        counts.push(format!("\"{word}\":{found}"));
        let times = sample(ctx, runs, || {
            let started = Instant::now();
            std::hint::black_box(search::find_in_units(
                units(),
                word,
                SearchOptions::default(),
            ));
            started.elapsed()
        });
        field(&format!("search_{word}"), &times);
    }
    let _ = write!(out, ",\"hits\":{{{}}}}}", counts.join(","));
    out
}
