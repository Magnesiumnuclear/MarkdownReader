//! 進入點（對應 `main.py`）：裝 panic hook → 解析命令列 → 試著轉交給已開著的實例（成功就結束，
//! 不建任何視窗）→ 開管道伺服器 → 開視窗。

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, OnceLock, mpsc};
use std::time::SystemTime;

use eframe::egui;
use readmd::app::{Incoming, ReadmdApp, Startup};
use readmd::{config, icons, ipc, settings, tabs, win32};

/// 視窗建好之後的 panic 才跳對話框（轉交路徑只寫紀錄）。
static GUI_STARTED: AtomicBool = AtomicBool::new(false);

fn install_panic_hook() {
    let default_hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        let path = settings::error_log_path();
        let detail = format!("{info}\n{}", std::backtrace::Backtrace::force_capture());
        if let Some(dir) = path.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        if let Ok(mut file) = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&path)
        {
            let _ = write!(
                file,
                "\n===== {} =====\n{detail}\n",
                win32::local_time(SystemTime::now())
            );
        }
        if GUI_STARTED.load(Ordering::SeqCst) {
            win32::error_box(
                &format!("{} — 發生未預期的錯誤", config::APP_DISPLAY_NAME),
                &format!(
                    "程式發生未預期的錯誤，但已被攔截。\n\n錯誤紀錄已寫入：\n{}",
                    path.display()
                ),
            );
        } else {
            default_hook(info);
        }
    }));
}

/// 命令列：開頭是 `-` 的參數丟掉，其餘轉成絕對路徑（保留順序、不去重、不看副檔名）。
fn parse_args() -> Vec<PathBuf> {
    std::env::args_os()
        .skip(1)
        .filter(|arg| !arg.to_string_lossy().starts_with('-'))
        .map(|arg| tabs::abspath(Path::new(&arg)))
        .collect()
}

fn handoff(pipe: &str, paths: &[PathBuf]) -> bool {
    let messages: Vec<String> = paths.iter().map(|p| p.display().to_string()).collect();
    ipc::send_all(pipe, &messages)
}

fn native_options(settings: &settings::Settings) -> eframe::NativeOptions {
    let (min_w, min_h) = config::MIN_WINDOW;
    let mut viewport = egui::ViewportBuilder::default()
        .with_title(config::APP_DISPLAY_NAME)
        .with_min_inner_size([min_w, min_h])
        // 標題列自己畫（見 `title_bar`）
        .with_decorations(false)
        .with_icon(icons::window_icon())
        .with_drag_and_drop(true);
    let geometry = settings
        .get(settings::KEY_GEOMETRY)
        .and_then(settings::parse_geometry);
    // 這時視窗系統還沒宣告支援高 DPI，螢幕座標是依系統縮放換算過的，和存下來的邏輯座標一致
    // （各螢幕縮放比例不同時會有誤差，只影響「剛好在邊緣」的判斷）
    let position = geometry.and_then(|g| settings::restored_position(g, win32::on_any_monitor));
    match geometry {
        Some([_, _, w, h]) => viewport = viewport.with_inner_size([w, h]),
        None => {
            viewport =
                viewport.with_inner_size([config::DEFAULT_WINDOW.0, config::DEFAULT_WINDOW.1])
        }
    }
    if let Some(position) = position {
        viewport = viewport.with_position(position);
    }
    if settings.get_bool(settings::KEY_ALWAYS_ON_TOP, false) {
        viewport = viewport.with_always_on_top();
    }
    if settings.get_bool(settings::KEY_MAXIMIZED, false) {
        viewport = viewport.with_maximized(true);
    }
    eframe::NativeOptions {
        viewport,
        centered: position.is_none(),
        persist_window: false,
        dithering: false,
        ..Default::default()
    }
}

fn main() -> ExitCode {
    install_panic_hook();
    let paths = parse_args();
    let pipe = ipc::current_pipe_name();
    if handoff(&pipe, &paths) {
        // 路徑已經寫進管道，行程結束後對方照樣讀得到
        win32::exit_now();
    }

    let (sender, inbox) = mpsc::channel::<Incoming>();
    let ctx_slot: Arc<OnceLock<egui::Context>> = Arc::new(OnceLock::new());
    let server = {
        let sender = sender.clone();
        let ctx_slot = Arc::clone(&ctx_slot);
        ipc::Server::start(&pipe, move |path| {
            let _ = sender.send(Incoming::Open(path));
            if let Some(ctx) = ctx_slot.get() {
                readmd::app::wake(ctx);
            }
        })
    };
    let server = match server {
        Ok(server) => Some(server),
        // 同時冷啟動搶輸了：改成轉交給搶到的那一個
        Err(ipc::ServerError::AlreadyRunning) if handoff(&pipe, &paths) => win32::exit_now(),
        // 管道開不起來就不做單一實例，照樣開視窗
        Err(_) => None,
    };

    let settings = settings::Settings::load(&settings::settings_path());
    let options = native_options(&settings);
    let startup = Startup {
        paths,
        settings,
        inbox,
        sender,
        server,
    };
    GUI_STARTED.store(true, Ordering::SeqCst);
    let result = eframe::run_native(
        "readmd",
        options,
        Box::new(move |cc| {
            let _ = ctx_slot.set(cc.egui_ctx.clone());
            Ok(Box::new(ReadmdApp::new(cc, startup).into_shell()))
        }),
    );
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            win32::error_box(config::APP_DISPLAY_NAME, &format!("無法建立視窗：{error}"));
            ExitCode::FAILURE
        }
    }
}
