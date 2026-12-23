//! 和 Windows 打交道的小功能：開網址／檔案、在檔案總管中選取、開檔對話框、本地時間、
//! 錯誤對話框、把字型檔對映進記憶體。其他平台給不做事的版本，讓純邏輯測試照樣能編譯。

use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, SystemTime};

/// 本地時間 `YYYY-MM-DD HH:MM:SS`（狀態列的修改時間、error.log 的時間戳）。
pub fn local_time(time: SystemTime) -> String {
    let [y, mo, d, h, mi, s] = imp::local_fields(time);
    format!("{y:04}-{mo:02}-{d:02} {h:02}:{mi:02}:{s:02}")
}

/// 用系統預設程式開網址或檔案（`ShellExecuteW` 的 open）。
pub fn shell_open(target: &str) -> bool {
    imp::shell_open(target)
}

/// 在檔案總管中顯示並選取這個檔案；失敗時資料夾存在就開資料夾。
pub fn reveal_in_explorer(path: &Path) {
    if !imp::reveal(path)
        && let Some(folder) = path.parent().filter(|f| f.is_dir())
    {
        shell_open(&folder.to_string_lossy());
    }
}

/// 這個矩形（螢幕座標：左、上、右、下）有沒有碰到任何一個螢幕。
pub fn on_any_monitor(rect: [i32; 4]) -> bool {
    imp::on_any_monitor(rect)
}

/// 開檔對話框（單選）。在另一條執行緒跑，結果交給 `done`；對話框以目前作用中的視窗為擁有者。
pub fn pick_file(
    initial_dir: Option<PathBuf>,
    done: impl FnOnce(Option<PathBuf>) + Send + 'static,
) {
    let owner = imp::active_window();
    let spawned = std::thread::Builder::new()
        .name("readmd-dialog".into())
        .spawn(move || {
            done(imp::open_dialog(owner, initial_dir.as_deref()));
        });
    if spawned.is_err() {
        // 開不了執行緒就當作取消（不會發生在正常系統上）
    }
}

/// 抓著視窗的哪裡拖：標題列（移動）或邊緣、角落（縮放）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Grip {
    Move,
    North,
    South,
    East,
    West,
    NorthEast,
    NorthWest,
    SouthEast,
    SouthWest,
}

/// 滑鼠左鍵按著時呼叫：接下來由系統移動或縮放視窗，直到放開（貼齊螢幕邊緣等行為和一般視窗一樣）。
/// 只能在視窗所在的執行緒呼叫。送的系統指令和原版（Qt 的 `startSystemMove`、`startSystemResize`）一樣。
///
/// 不用 egui 的 `StartDrag`／`BeginResize`：winit 要等系統送出「結束移動」才清掉「拖曳中」的記號，
/// 按下後很快放開、系統來不及進入移動狀態時記號會留著，之後就再也拖不動。
pub fn begin_move_or_resize(hwnd: u64, grip: Grip) {
    imp::begin_move_or_resize(hwnd as isize, grip);
}

/// 存檔對話框。在另一條執行緒跑，結果交給 `done`（取消是 `None`）。
/// `owner` 是擁有對話框的視窗；對話框開著時那個視窗不能操作。
pub fn save_file(
    owner: Option<u64>,
    initial_dir: Option<PathBuf>,
    default_name: &'static str,
    done: impl FnOnce(Option<PathBuf>) + Send + 'static,
) {
    let owner = owner.map_or_else(imp::active_window, |hwnd| hwnd as isize);
    let spawned = std::thread::Builder::new()
        .name("readmd-dialog".into())
        .spawn(move || {
            done(imp::save_dialog(
                owner,
                initial_dir.as_deref(),
                default_name,
            ));
        });
    if spawned.is_err() {
        // 開不了執行緒就當作取消（不會發生在正常系統上）
    }
}

/// 使用者的「文件」資料夾。
pub fn documents_dir() -> Option<PathBuf> {
    imp::documents_dir()
}

/// 游標在螢幕上的位置（實體像素）。
pub fn cursor_pos() -> Option<(i32, i32)> {
    imp::cursor_pos()
}

/// 視窗內容的左上角在螢幕上的位置（實體像素）。
pub fn client_origin(hwnd: u64) -> Option<(i32, i32)> {
    imp::client_origin(hwnd as isize)
}

/// 視窗在螢幕上的範圍（左、上、右、下，實體像素）。
pub fn window_rect(hwnd: u64) -> Option<[i32; 4]> {
    imp::window_rect(hwnd as isize)
}

/// 視窗看得到，而且沒有最小化。
pub fn is_shown(hwnd: u64) -> bool {
    imp::is_shown(hwnd as isize)
}

/// 這個行程裡標題剛好是 `title` 的頂層視窗。
///
/// 第一個視窗以外的視窗是框架建立的，沒有別的辦法拿到它的代碼：先給它一個獨一無二的標題，
/// 找到之後再換成真正的標題。
pub fn find_own_window(title: &str) -> Option<u64> {
    imp::find_own_window(title).map(|hwnd| hwnd as u64)
}

/// 螢幕上這一點底下，由上而下疊著的頂層視窗：（視窗代碼、是不是這個行程的）。
/// 走到第一個別的行程的視窗就停，它也放進清單：被別的程式蓋住的東西是真的看不到。
///
/// 隱藏的、最小化的、不收滑鼠的（拖曳縮影就是）、在別的虛擬桌面上的都不算。
pub fn stack_at(point: (i32, i32)) -> Vec<(u64, bool)> {
    imp::stack_at(point)
}

/// 視窗是不是釘在最上層。
pub fn is_topmost(hwnd: u64) -> bool {
    imp::is_topmost(hwnd as isize)
}

/// 把視窗釘在最上層（或取消），回傳是否真的生效。
pub fn set_topmost(hwnd: u64, on: bool) -> bool {
    imp::set_topmost(hwnd as isize, on)
}

/// 把視窗疊到最上面，不搶輸入焦點。
pub fn raise(hwnd: u64) {
    imp::raise(hwnd as isize);
}

/// 這一點所在的螢幕扣掉工作列之後的範圍（左、上、右、下）。
pub fn work_area_at(point: (i32, i32)) -> Option<[i32; 4]> {
    imp::work_area_at(point)
}

/// 把視窗的左上角移到螢幕上的這一點，大小和前後順序不變，也不搶輸入焦點。
pub fn move_window(hwnd: u64, x: i32, y: i32) {
    imp::move_window(hwnd as isize, x, y);
}

/// 把視窗變成拖曳縮影：可以調不透明度、不搶焦點、不上工作列，也沒有系統的標題列和開關動畫。
/// 要在視窗還藏著的時候做。
///
/// 框架的「無邊框」視窗其實留著標題列的樣式，只是讓內容蓋過去；一旦套上形狀（`set_shape`），
/// 系統就會自己把標題列畫在內容上面，縮影就會冒出一塊白邊和視窗標題。所以要把樣式真的拿掉。
pub fn make_ghost(hwnd: u64) {
    imp::make_ghost(hwnd as isize);
}

/// 顯示視窗，不搶輸入焦點。
pub fn show_inactive(hwnd: u64) {
    imp::show_inactive(hwnd as isize);
}

/// 視窗要不要收滑鼠。不收的時候，游標下的視窗查詢會穿過它；
/// 但系統也會等這個程式底下的其他視窗都畫完才讓它畫，要重畫之前得先改回來。
pub fn set_click_through(hwnd: u64, on: bool) {
    imp::set_click_through(hwnd as isize, on);
}

/// 整個視窗的不透明度（0–255）。只對 `make_ghost` 過的視窗有效。
pub fn set_alpha(hwnd: u64, alpha: u8) {
    imp::set_alpha(hwnd as isize, alpha);
}

/// 視窗只留下這幾塊矩形（視窗內的實體像素：左、上、右、下），其餘的地方不畫也不擋。
pub fn set_shape(hwnd: u64, rects: &[[i32; 4]]) {
    imp::set_shape(hwnd as isize, rects);
}

/// 立刻結束這個行程，跳過正常結束時的收尾（DLL 卸載等約 50 毫秒）。
/// 只能在沒有東西要存、沒有別的執行緒在做事時用。
pub fn exit_now() -> ! {
    imp::terminate_self();
    std::process::exit(0)
}

/// 系統設定的雙擊間隔。
pub fn double_click_time() -> Duration {
    imp::double_click_time()
}

/// 視窗外緣：用 Windows 11 的圓角（最大化和貼齊時系統會自動改回直角），不要 1px 的框線。
/// Windows 10 沒有這兩個設定，維持直角。同時讓內容蓋滿整個視窗（見 `cover_whole_window`）。
pub fn round_window(hwnd: u64) {
    imp::round_window(hwnd as isize);
}

/// 錄影、截圖、螢幕分享擷取到的這個視窗是什麼樣子。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Capture {
    /// 照常看得到。
    Visible,
    /// 完全不在畫面裡，看到的是它後面的東西。
    Hidden,
    /// 一塊黑（Windows 10 2004 之前只能做到這樣）。
    Black,
}

/// 讓錄影、截圖、螢幕分享擷取不到這個視窗（或恢復）。
///
/// 回傳的是設定完再讀回來的實際狀態，讀不到就是 `None`：使用者靠它判斷錄影時安不安全，
/// 不能只看設定的那個呼叫有沒有報錯。
pub fn set_capture_hidden(hwnd: u64, hidden: bool) -> Option<Capture> {
    imp::set_capture_hidden(hwnd as isize, hidden)
}

/// 程式內部錯誤的對話框（panic hook 用）。
pub fn error_box(title: &str, text: &str) {
    imp::message_box(title, text);
}

/// 把整個檔案對映進記憶體（唯讀），給字型用：不必先把 20 MB 的字型檔讀進來。
pub fn map_file(path: &Path) -> Option<Arc<dyn AsRef<[u8]> + Send + Sync>> {
    imp::map_file(path)
}

#[cfg(windows)]
mod imp {
    use std::ffi::OsStr;
    use std::os::windows::ffi::{OsStrExt, OsStringExt};
    use std::os::windows::io::AsRawHandle;
    use std::path::{Path, PathBuf};
    use std::ptr::{null, null_mut};
    use std::sync::Arc;
    use std::time::{Duration, SystemTime, UNIX_EPOCH};

    use windows_sys::Win32::Foundation::{
        CloseHandle, FILETIME, HWND, LPARAM, LRESULT, POINT, RECT, SYSTEMTIME, WPARAM,
    };
    use windows_sys::Win32::Graphics::Dwm::{
        DWMWA_BORDER_COLOR, DWMWA_CLOAKED, DWMWA_COLOR_NONE, DWMWA_EXTENDED_FRAME_BOUNDS,
        DWMWA_TRANSITIONS_FORCEDISABLED, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND,
        DwmGetWindowAttribute, DwmSetWindowAttribute,
    };
    use windows_sys::Win32::Graphics::Gdi::{
        ClientToScreen, CombineRgn, CreateRectRgn, DeleteObject, GetMonitorInfoW,
        MONITOR_DEFAULTTONEAREST, MONITOR_DEFAULTTONULL, MONITORINFO, MonitorFromPoint,
        MonitorFromRect, RGN_OR, SetWindowRgn,
    };
    use windows_sys::Win32::System::Com::{
        COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE, CoInitializeEx, CoTaskMemFree,
        CoUninitialize,
    };
    use windows_sys::Win32::System::Memory::{
        CreateFileMappingW, FILE_MAP_READ, MEMORY_MAPPED_VIEW_ADDRESS, MapViewOfFile,
        PAGE_READONLY, UnmapViewOfFile,
    };
    use windows_sys::Win32::System::Threading::{
        GetCurrentProcess, GetCurrentProcessId, TerminateProcess,
    };
    use windows_sys::Win32::System::Time::{FileTimeToSystemTime, SystemTimeToTzSpecificLocalTime};
    use windows_sys::Win32::UI::Controls::Dialogs::{
        GetOpenFileNameW, GetSaveFileNameW, OFN_EXPLORER, OFN_FILEMUSTEXIST, OFN_HIDEREADONLY,
        OFN_NOCHANGEDIR, OFN_OVERWRITEPROMPT, OFN_PATHMUSTEXIST, OPENFILENAMEW,
    };
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        GetActiveWindow, GetDoubleClickTime, ReleaseCapture,
    };
    use windows_sys::Win32::UI::Shell::Common::ITEMIDLIST;
    use windows_sys::Win32::UI::Shell::{
        DefSubclassProc, FOLDERID_Documents, ILFree, SHGetKnownFolderPath,
        SHOpenFolderAndSelectItems, SHParseDisplayName, SetWindowSubclass, ShellExecuteW,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GA_ROOT, GW_HWNDNEXT, GWL_EXSTYLE, GWL_STYLE, GetAncestor, GetCursorPos,
        GetWindow, GetWindowDisplayAffinity, GetWindowLongPtrW, GetWindowRect,
        GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId, HTCAPTION, HWND_NOTOPMOST,
        HWND_TOP, HWND_TOPMOST, IsIconic, IsWindowVisible, IsZoomed, LWA_ALPHA, MB_ICONERROR,
        MB_OK, MB_SETFOREGROUND, MessageBoxW, PostMessageW, SC_MOVE, SC_SIZE, SW_SHOWNOACTIVATE,
        SW_SHOWNORMAL, SWP_FRAMECHANGED, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER,
        SetLayeredWindowAttributes, SetWindowDisplayAffinity, SetWindowLongPtrW, SetWindowPos,
        ShowWindow, WDA_EXCLUDEFROMCAPTURE, WDA_MONITOR, WDA_NONE, WM_LBUTTONUP, WM_NCCALCSIZE,
        WM_SYSCOMMAND, WMSZ_BOTTOM, WMSZ_BOTTOMLEFT, WMSZ_BOTTOMRIGHT, WMSZ_LEFT, WMSZ_RIGHT,
        WMSZ_TOP, WMSZ_TOPLEFT, WMSZ_TOPRIGHT, WS_CAPTION, WS_EX_LAYERED, WS_EX_NOACTIVATE,
        WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_WINDOWEDGE, WS_MAXIMIZEBOX,
        WS_MINIMIZEBOX, WS_POPUP, WS_SYSMENU, WS_THICKFRAME, WindowFromPoint,
    };
    use windows_sys::core::BOOL;

    use super::{Capture, Grip};

    fn wide(text: &OsStr) -> Vec<u16> {
        text.encode_wide().chain(std::iter::once(0)).collect()
    }

    /// 1601-01-01 到 1970-01-01 的 100 奈秒數。
    const EPOCH_DIFF: u64 = 116_444_736_000_000_000;

    pub fn local_fields(time: SystemTime) -> [u16; 6] {
        let ticks = match time.duration_since(UNIX_EPOCH) {
            Ok(d) => EPOCH_DIFF + (d.as_nanos() / 100) as u64,
            Err(_) => EPOCH_DIFF,
        };
        let file_time = FILETIME {
            dwLowDateTime: ticks as u32,
            dwHighDateTime: (ticks >> 32) as u32,
        };
        let mut utc: SYSTEMTIME = unsafe { std::mem::zeroed() };
        let mut local: SYSTEMTIME = unsafe { std::mem::zeroed() };
        // SAFETY：兩個指標都指向區域變數。
        let ok = unsafe {
            FileTimeToSystemTime(&file_time, &mut utc) != 0
                && SystemTimeToTzSpecificLocalTime(null(), &utc, &mut local) != 0
        };
        let t = if ok { local } else { utc };
        [t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond]
    }

    pub fn shell_open(target: &str) -> bool {
        let verb = wide(OsStr::new("open"));
        let file = wide(OsStr::new(target));
        // SAFETY：字串都以 NUL 結尾，活到呼叫結束。回傳值大於 32 表示成功。
        let result = unsafe {
            ShellExecuteW(
                null_mut(),
                verb.as_ptr(),
                file.as_ptr(),
                null(),
                null(),
                SW_SHOWNORMAL,
            )
        };
        result as isize > 32
    }

    /// 原版 `reveal_in_explorer`：用 Shell API 而不是 `explorer /select,`。後者每次都開新視窗，
    /// Shell API 會重用已經開著同一個資料夾的視窗（和檔案總管右鍵的「開啟檔案位置」一樣）。
    pub fn reveal(path: &Path) -> bool {
        if !path.exists() {
            return false;
        }
        let target = wide(path.as_os_str());
        // SAFETY：這條執行緒已經初始化過 COM 時回 S_FALSE（仍要配對）；模式不同時回錯誤碼，不配對。
        let com = unsafe { CoInitializeEx(null(), COINIT_APARTMENTTHREADED as u32) };
        let mut pidl: *mut ITEMIDLIST = null_mut();
        // SAFETY：`target` 以 NUL 結尾；`pidl` 是輸出位址，成功時拿到要自己釋放的項目清單。
        let parsed =
            unsafe { SHParseDisplayName(target.as_ptr(), null_mut(), &mut pidl, 0, null_mut()) };
        let shown = parsed == 0 && !pidl.is_null() && {
            // SAFETY：`pidl` 是剛解析出的有效項目清單，用完以 ILFree 釋放一次。
            let result = unsafe { SHOpenFolderAndSelectItems(pidl, 0, null(), 0) };
            unsafe { ILFree(pidl) };
            result == 0
        };
        if com >= 0 {
            // SAFETY：和上面成功的 CoInitializeEx 配對。
            unsafe { CoUninitialize() };
        }
        shown
    }

    pub fn on_any_monitor([left, top, right, bottom]: [i32; 4]) -> bool {
        let rect = RECT {
            left,
            top,
            right,
            bottom,
        };
        // SAFETY：`rect` 是區域變數；只查詢、不保留回傳的螢幕代碼。
        !unsafe { MonitorFromRect(&rect, MONITOR_DEFAULTTONULL) }.is_null()
    }

    pub fn begin_move_or_resize(hwnd: isize, grip: Grip) {
        // 移動和縮放是系統指令加上抓著的位置
        let command = match grip {
            Grip::Move => SC_MOVE | HTCAPTION,
            Grip::North => SC_SIZE | WMSZ_TOP,
            Grip::South => SC_SIZE | WMSZ_BOTTOM,
            Grip::East => SC_SIZE | WMSZ_RIGHT,
            Grip::West => SC_SIZE | WMSZ_LEFT,
            Grip::NorthEast => SC_SIZE | WMSZ_TOPRIGHT,
            Grip::NorthWest => SC_SIZE | WMSZ_TOPLEFT,
            Grip::SouthEast => SC_SIZE | WMSZ_BOTTOMRIGHT,
            Grip::SouthWest => SC_SIZE | WMSZ_BOTTOMLEFT,
        };
        // SAFETY：訊息不帶指標，視窗代碼無效時只會失敗。
        unsafe {
            ReleaseCapture();
            // 放開滑鼠的訊息會被系統的移動迴圈收走，所以先補一個給介面，免得它以為鍵還按著
            PostMessageW(hwnd as HWND, WM_LBUTTONUP, 0, 0);
            PostMessageW(hwnd as HWND, WM_SYSCOMMAND, command as usize, 0);
        }
    }

    pub fn terminate_self() {
        // SAFETY：GetCurrentProcess 回傳的是不必關閉的假代碼，永遠指自己；成功的話不會回來。
        unsafe { TerminateProcess(GetCurrentProcess(), 0) };
    }

    pub fn double_click_time() -> Duration {
        // SAFETY：沒有參數。
        Duration::from_millis(u64::from(unsafe { GetDoubleClickTime() }))
    }

    pub fn round_window(hwnd: isize) {
        for (attribute, value) in [
            (DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND as u32),
            (DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE),
        ] {
            let (data, size) = ((&raw const value).cast(), size_of::<u32>() as u32);
            // SAFETY：`value` 是 4 位元組的區域變數；視窗代碼無效或系統不支援時只會回傳錯誤碼。
            unsafe { DwmSetWindowAttribute(hwnd as HWND, attribute as u32, data, size) };
        }
        let flags = SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE;
        // SAFETY：在建立視窗的執行緒上呼叫（eframe 建立 app 時）；處理函式是靜態的，也沒有帶資料，
        // 視窗銷毀時系統會自己拿掉。第二個呼叫只是讓系統重算一次內容的範圍。
        unsafe {
            SetWindowSubclass(hwnd as HWND, Some(cover_whole_window), 1, 0);
            SetWindowPos(hwnd as HWND, null_mut(), 0, 0, 0, 0, flags);
        }
    }

    /// winit 為了讓無邊框的視窗有陰影，把內容往下移 1px，最上緣就露出一排灰線，也收不到點擊。
    /// 這裡搶先回答「內容就是整個視窗」；有圓角的視窗系統本來就會畫陰影。最大化時照舊交給 winit（避開工作列）。
    unsafe extern "system" fn cover_whole_window(
        hwnd: HWND,
        message: u32,
        wparam: WPARAM,
        lparam: LPARAM,
        _id: usize,
        _data: usize,
    ) -> LRESULT {
        // SAFETY：參數原封不動來自系統。
        unsafe {
            if message == WM_NCCALCSIZE && wparam != 0 && IsZoomed(hwnd) == 0 {
                return 0;
            }
            DefSubclassProc(hwnd, message, wparam, lparam)
        }
    }

    pub fn set_capture_hidden(hwnd: isize, hidden: bool) -> Option<Capture> {
        // 舊版 Windows 不認得第一種，才退回第二種
        let wanted: &[u32] = if hidden {
            &[WDA_EXCLUDEFROMCAPTURE, WDA_MONITOR]
        } else {
            &[WDA_NONE]
        };
        for &affinity in wanted {
            // SAFETY：不帶指標，視窗代碼無效時只會失敗。
            if unsafe { SetWindowDisplayAffinity(hwnd as HWND, affinity) } != 0 {
                break;
            }
        }
        let mut actual = 0u32;
        // SAFETY：`actual` 是區域變數；視窗代碼無效時只會失敗。
        if unsafe { GetWindowDisplayAffinity(hwnd as HWND, &mut actual) } == 0 {
            return None;
        }
        match actual {
            WDA_NONE => Some(Capture::Visible),
            WDA_EXCLUDEFROMCAPTURE => Some(Capture::Hidden),
            WDA_MONITOR => Some(Capture::Black),
            _ => None,
        }
    }

    pub fn active_window() -> isize {
        // SAFETY：沒有參數。
        unsafe { GetActiveWindow() as isize }
    }

    const FILTER: &str = "Markdown 文件 (*.md *.markdown *.mdown *.mkd *.mkdn *.mdtxt)\0*.md;*.markdown;*.mdown;*.mkd;*.mkdn;*.mdtxt\0\
                          純文字檔 (*.txt)\0*.txt\0\
                          所有檔案 (*.*)\0*.*\0\0";

    pub fn open_dialog(owner: isize, initial_dir: Option<&Path>) -> Option<PathBuf> {
        // SAFETY：這條執行緒專門跑對話框，結束前配對 CoUninitialize。
        let com = unsafe {
            CoInitializeEx(
                null(),
                (COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE) as u32,
            )
        };
        let filter: Vec<u16> = FILTER.encode_utf16().collect();
        let title = wide(OsStr::new("開啟 Markdown 檔案"));
        let dir = initial_dir.map(|d| wide(d.as_os_str()));
        let mut buffer = vec![0u16; 32_768];
        let mut ofn: OPENFILENAMEW = unsafe { std::mem::zeroed() };
        ofn.lStructSize = size_of::<OPENFILENAMEW>() as u32;
        ofn.hwndOwner = owner as HWND;
        ofn.lpstrFilter = filter.as_ptr();
        ofn.nFilterIndex = 1;
        ofn.lpstrFile = buffer.as_mut_ptr();
        ofn.nMaxFile = buffer.len() as u32;
        ofn.lpstrInitialDir = dir.as_ref().map_or(null(), |d| d.as_ptr());
        ofn.lpstrTitle = title.as_ptr();
        ofn.Flags = OFN_EXPLORER
            | OFN_FILEMUSTEXIST
            | OFN_PATHMUSTEXIST
            | OFN_HIDEREADONLY
            | OFN_NOCHANGEDIR;
        // SAFETY：所有指標指向上面的區域緩衝區，對話框結束前都有效。
        let picked = unsafe { GetOpenFileNameW(&mut ofn) } != 0;
        if com >= 0 {
            // SAFETY：和上面成功的 CoInitializeEx 配對。
            unsafe { CoUninitialize() };
        }
        if !picked {
            return None;
        }
        let end = buffer.iter().position(|&c| c == 0).unwrap_or(buffer.len());
        Some(PathBuf::from(std::ffi::OsString::from_wide(&buffer[..end])))
    }

    pub fn save_dialog(
        owner: isize,
        initial_dir: Option<&Path>,
        default_name: &str,
    ) -> Option<PathBuf> {
        // SAFETY：這條執行緒專門跑對話框，結束前配對 CoUninitialize。
        let com = unsafe {
            CoInitializeEx(
                null(),
                (COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE) as u32,
            )
        };
        let filter: Vec<u16> = FILTER.encode_utf16().collect();
        let title = wide(OsStr::new("儲存貼上的 Markdown"));
        let extension = wide(OsStr::new("md"));
        let dir = initial_dir.map(|d| wide(d.as_os_str()));
        let mut buffer = vec![0u16; 32_768];
        for (slot, unit) in buffer.iter_mut().zip(default_name.encode_utf16()) {
            *slot = unit;
        }
        let mut ofn: OPENFILENAMEW = unsafe { std::mem::zeroed() };
        ofn.lStructSize = size_of::<OPENFILENAMEW>() as u32;
        ofn.hwndOwner = owner as HWND;
        ofn.lpstrFilter = filter.as_ptr();
        ofn.nFilterIndex = 1;
        ofn.lpstrFile = buffer.as_mut_ptr();
        ofn.nMaxFile = buffer.len() as u32;
        ofn.lpstrInitialDir = dir.as_ref().map_or(null(), |d| d.as_ptr());
        ofn.lpstrTitle = title.as_ptr();
        // 沒打副檔名時補上；檔案已經存在時由對話框問要不要取代
        ofn.lpstrDefExt = extension.as_ptr();
        ofn.Flags = OFN_EXPLORER
            | OFN_OVERWRITEPROMPT
            | OFN_PATHMUSTEXIST
            | OFN_HIDEREADONLY
            | OFN_NOCHANGEDIR;
        // SAFETY：所有指標指向上面的區域緩衝區，對話框結束前都有效。
        let picked = unsafe { GetSaveFileNameW(&mut ofn) } != 0;
        if com >= 0 {
            // SAFETY：和上面成功的 CoInitializeEx 配對。
            unsafe { CoUninitialize() };
        }
        if !picked {
            return None;
        }
        let end = buffer.iter().position(|&c| c == 0).unwrap_or(buffer.len());
        Some(PathBuf::from(std::ffi::OsString::from_wide(&buffer[..end])))
    }

    pub fn documents_dir() -> Option<PathBuf> {
        let mut raw: *mut u16 = null_mut();
        // SAFETY：`raw` 是輸出位址；不論成功與否，拿到的指標都要用 CoTaskMemFree 釋放（空指標也可以）。
        let result = unsafe { SHGetKnownFolderPath(&FOLDERID_Documents, 0, null_mut(), &mut raw) };
        let path = (result == 0 && !raw.is_null()).then(|| {
            // SAFETY：成功時是以 NUL 結尾的字串。
            let len = (0..).take_while(|&i| unsafe { *raw.add(i) } != 0).count();
            let text = unsafe { std::slice::from_raw_parts(raw, len) };
            PathBuf::from(std::ffi::OsString::from_wide(text))
        });
        // SAFETY：見上。
        unsafe { CoTaskMemFree(raw.cast()) };
        path
    }

    pub fn cursor_pos() -> Option<(i32, i32)> {
        let mut point = POINT { x: 0, y: 0 };
        // SAFETY：`point` 是區域變數。
        (unsafe { GetCursorPos(&mut point) } != 0).then_some((point.x, point.y))
    }

    pub fn client_origin(hwnd: isize) -> Option<(i32, i32)> {
        let mut point = POINT { x: 0, y: 0 };
        // SAFETY：`point` 是區域變數；視窗代碼無效時只會失敗。
        (unsafe { ClientToScreen(hwnd as HWND, &mut point) } != 0).then_some((point.x, point.y))
    }

    pub fn window_rect(hwnd: isize) -> Option<[i32; 4]> {
        let mut rect: RECT = unsafe { std::mem::zeroed() };
        // SAFETY：`rect` 是區域變數；視窗代碼無效時只會失敗。
        (unsafe { GetWindowRect(hwnd as HWND, &mut rect) } != 0).then_some([
            rect.left,
            rect.top,
            rect.right,
            rect.bottom,
        ])
    }

    pub fn is_shown(hwnd: isize) -> bool {
        // SAFETY：只查詢；視窗代碼無效時回傳 0。
        unsafe { IsWindowVisible(hwnd as HWND) != 0 && IsIconic(hwnd as HWND) == 0 }
    }

    fn is_ours(hwnd: HWND) -> bool {
        let mut pid = 0u32;
        // SAFETY：`pid` 是區域變數；視窗代碼無效時 `pid` 維持 0。
        unsafe { GetWindowThreadProcessId(hwnd, &mut pid) };
        pid == unsafe { GetCurrentProcessId() }
    }

    pub fn find_own_window(title: &str) -> Option<isize> {
        struct Search {
            wanted: Vec<u16>,
            found: Option<isize>,
        }

        unsafe extern "system" fn visit(hwnd: HWND, search: LPARAM) -> BOOL {
            // SAFETY：`search` 就是下面傳進來的那一個，列舉期間只有這裡在用。
            let search = unsafe { &mut *(search as *mut Search) };
            let len = search.wanted.len();
            // SAFETY：只查詢；緩衝區比宣告的長度多一格放結尾的 NUL。
            let same = is_ours(hwnd) && unsafe { GetWindowTextLengthW(hwnd) } == len as i32 && {
                let mut text = vec![0u16; len + 1];
                let copied = unsafe { GetWindowTextW(hwnd, text.as_mut_ptr(), text.len() as i32) };
                text[..copied.max(0) as usize] == search.wanted[..]
            };
            if same {
                search.found = Some(hwnd as isize);
            }
            i32::from(!same)
        }

        let mut search = Search {
            wanted: title.encode_utf16().collect(),
            found: None,
        };
        // 別的行程也可能有同名的視窗，所以要一個一個看。不用 FindWindowExW 從上一個往下找：
        // 走到一半剛好有視窗關掉就會斷，明明在的視窗也會說找不到
        // SAFETY：`search` 活得比這次呼叫久；提早停下來時回傳值是失敗，不用管。
        unsafe { EnumWindows(Some(visit), (&raw mut search) as LPARAM) };
        search.found
    }

    fn ex_style(hwnd: HWND) -> u32 {
        // SAFETY：只查詢；視窗代碼無效時回傳 0。
        unsafe { GetWindowLongPtrW(hwnd, GWL_EXSTYLE) as u32 }
    }

    /// 這個頂層視窗此刻是否真的蓋在這一點上。問的是「看不看得到」：停用的視窗照樣遮住底下的東西。
    /// 外框用視窗管理員回報的真實邊界：別的程式的視窗四周有一圈看不見的縮放邊框，不能算成蓋住。
    fn covers(hwnd: HWND, point: POINT) -> bool {
        // SAFETY：只查詢；輸出都寫進區域變數，大小照實傳。
        unsafe {
            if IsWindowVisible(hwnd) == 0 || IsIconic(hwnd) != 0 {
                return false;
            }
            if ex_style(hwnd) & WS_EX_TRANSPARENT != 0 {
                return false;
            }
            let mut cloaked = 0u32;
            let size = size_of::<u32>() as u32;
            let asked =
                DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED as u32, (&raw mut cloaked).cast(), size);
            if asked == 0 && cloaked != 0 {
                return false;
            }
            let mut rect: RECT = std::mem::zeroed();
            let size = size_of::<RECT>() as u32;
            let bounds = DWMWA_EXTENDED_FRAME_BOUNDS as u32;
            if DwmGetWindowAttribute(hwnd, bounds, (&raw mut rect).cast(), size) != 0
                && GetWindowRect(hwnd, &mut rect) == 0
            {
                return false;
            }
            rect.left <= point.x
                && point.x < rect.right
                && rect.top <= point.y
                && point.y < rect.bottom
        }
    }

    /// 最多往下走幾個視窗（正常的桌面只有幾十個）。
    const STACK_WALK_LIMIT: usize = 512;

    pub fn stack_at((x, y): (i32, i32)) -> Vec<(u64, bool)> {
        let point = POINT { x, y };
        let mut stack = Vec::new();
        // SAFETY：只查詢。系統直接回答的第一個視窗已經套過它自己的規則，可能是子視窗，要爬到頂層。
        let mut hwnd = unsafe { WindowFromPoint(point) };
        if hwnd.is_null() {
            return stack;
        }
        let root = unsafe { GetAncestor(hwnd, GA_ROOT) };
        if !root.is_null() {
            hwnd = root;
        }
        for step in 0..STACK_WALK_LIMIT {
            if hwnd.is_null() {
                break;
            }
            if step == 0 || covers(hwnd, point) {
                let ours = is_ours(hwnd);
                stack.push((hwnd as u64, ours));
                if !ours {
                    break;
                }
            }
            // SAFETY：只查詢；頂層視窗之間的「下一個」就是疊在它下面的那一個。
            hwnd = unsafe { GetWindow(hwnd, GW_HWNDNEXT) };
        }
        stack
    }

    pub fn is_topmost(hwnd: isize) -> bool {
        ex_style(hwnd as HWND) & WS_EX_TOPMOST != 0
    }

    pub fn set_topmost(hwnd: isize, on: bool) -> bool {
        let after = if on { HWND_TOPMOST } else { HWND_NOTOPMOST };
        let flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE;
        // SAFETY：不帶指標；視窗代碼無效時只會失敗。
        unsafe { SetWindowPos(hwnd as HWND, after, 0, 0, 0, 0, flags) };
        is_topmost(hwnd) == on
    }

    pub fn raise(hwnd: isize) {
        let flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE;
        // SAFETY：不帶指標；視窗代碼無效時只會失敗。
        unsafe { SetWindowPos(hwnd as HWND, HWND_TOP, 0, 0, 0, 0, flags) };
    }

    pub fn work_area_at((x, y): (i32, i32)) -> Option<[i32; 4]> {
        let mut info: MONITORINFO = unsafe { std::mem::zeroed() };
        info.cbSize = size_of::<MONITORINFO>() as u32;
        // SAFETY：`info` 是區域變數，大小已經填好；點不在任何螢幕上時拿最近的那個。
        let ok = unsafe {
            let monitor = MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST);
            GetMonitorInfoW(monitor, &mut info) != 0
        };
        let work = info.rcWork;
        ok.then_some([work.left, work.top, work.right, work.bottom])
    }

    pub fn move_window(hwnd: isize, x: i32, y: i32) {
        let flags = SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE;
        // SAFETY：不帶指標；視窗代碼無效時只會失敗。
        unsafe { SetWindowPos(hwnd as HWND, null_mut(), x, y, 0, 0, flags) };
    }

    pub fn make_ghost(hwnd: isize) {
        let hwnd = hwnd as HWND;
        let frame = WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX;
        let wanted = WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW;
        let ex = ex_style(hwnd) & !WS_EX_WINDOWEDGE | wanted;
        let flags = SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE;
        let no_animation: i32 = 1;
        // SAFETY：指標只有 `no_animation`，大小照實給；視窗代碼無效時都只會失敗。
        unsafe {
            let style = GetWindowLongPtrW(hwnd, GWL_STYLE) as u32 & !frame | WS_POPUP;
            SetWindowLongPtrW(hwnd, GWL_STYLE, style as isize);
            SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex as isize);
            SetWindowPos(hwnd, null_mut(), 0, 0, 0, 0, flags);
            DwmSetWindowAttribute(
                hwnd,
                DWMWA_TRANSITIONS_FORCEDISABLED as u32,
                (&raw const no_animation).cast(),
                size_of::<i32>() as u32,
            );
        }
    }

    pub fn show_inactive(hwnd: isize) {
        // SAFETY：不帶指標；視窗代碼無效時只會失敗。
        unsafe { ShowWindow(hwnd as HWND, SW_SHOWNOACTIVATE) };
    }

    pub fn set_click_through(hwnd: isize, on: bool) {
        let old = ex_style(hwnd as HWND);
        let style = if on {
            old | WS_EX_TRANSPARENT
        } else {
            old & !WS_EX_TRANSPARENT
        };
        if style != old {
            // SAFETY：不帶指標；視窗代碼無效時只會失敗。
            unsafe { SetWindowLongPtrW(hwnd as HWND, GWL_EXSTYLE, style as isize) };
        }
    }

    pub fn set_alpha(hwnd: isize, alpha: u8) {
        // SAFETY：不帶指標；視窗不是分層視窗或代碼無效時只會失敗。
        unsafe { SetLayeredWindowAttributes(hwnd as HWND, 0, alpha, LWA_ALPHA) };
    }

    pub fn set_shape(hwnd: isize, rects: &[[i32; 4]]) {
        // SAFETY：區域都是這裡建立的。交給視窗之後歸系統管，不能再刪；合併用過的那一塊自己刪。
        unsafe {
            let shape = CreateRectRgn(0, 0, 0, 0);
            for [left, top, right, bottom] in rects {
                let part = CreateRectRgn(*left, *top, *right, *bottom);
                CombineRgn(shape, shape, part, RGN_OR);
                DeleteObject(part);
            }
            if SetWindowRgn(hwnd as HWND, shape, 1) == 0 {
                DeleteObject(shape);
            }
        }
    }

    pub fn message_box(title: &str, text: &str) {
        let title = wide(OsStr::new(title));
        let text = wide(OsStr::new(text));
        // SAFETY：字串以 NUL 結尾。
        unsafe {
            MessageBoxW(
                null_mut(),
                text.as_ptr(),
                title.as_ptr(),
                MB_OK | MB_ICONERROR | MB_SETFOREGROUND,
            )
        };
    }

    /// 唯讀對映的檔案內容；程式結束前不會釋放（字型一直在用）。
    struct Mapped {
        view: MEMORY_MAPPED_VIEW_ADDRESS,
        len: usize,
    }

    // SAFETY：唯讀對映，任何執行緒讀都安全。
    unsafe impl Send for Mapped {}
    unsafe impl Sync for Mapped {}

    impl AsRef<[u8]> for Mapped {
        fn as_ref(&self) -> &[u8] {
            // SAFETY：view 是 len 位元組的唯讀對映，活到 Drop。
            unsafe { std::slice::from_raw_parts(self.view.Value as *const u8, self.len) }
        }
    }

    impl Drop for Mapped {
        fn drop(&mut self) {
            // SAFETY：view 來自 MapViewOfFile，只釋放一次。
            unsafe { UnmapViewOfFile(self.view) };
        }
    }

    pub fn map_file(path: &Path) -> Option<Arc<dyn AsRef<[u8]> + Send + Sync>> {
        let file = std::fs::File::open(path).ok()?;
        let len = usize::try_from(file.metadata().ok()?.len())
            .ok()
            .filter(|&n| n > 0)?;
        // SAFETY：handle 來自上面開好的檔案；對映物件在取得視圖後就可以關掉（視圖會保留它）。
        unsafe {
            let mapping =
                CreateFileMappingW(file.as_raw_handle(), null(), PAGE_READONLY, 0, 0, null());
            if mapping.is_null() {
                return None;
            }
            let view = MapViewOfFile(mapping, FILE_MAP_READ, 0, 0, 0);
            CloseHandle(mapping);
            if view.Value.is_null() {
                return None;
            }
            Some(Arc::new(Mapped { view, len }))
        }
    }
}

#[cfg(not(windows))]
mod imp {
    use std::path::{Path, PathBuf};
    use std::sync::Arc;
    use std::time::SystemTime;

    pub fn local_fields(_time: SystemTime) -> [u16; 6] {
        [1970, 1, 1, 0, 0, 0]
    }
    pub fn shell_open(_target: &str) -> bool {
        false
    }
    pub fn reveal(_path: &Path) -> bool {
        false
    }
    pub fn on_any_monitor(_rect: [i32; 4]) -> bool {
        true
    }
    pub fn begin_move_or_resize(_hwnd: isize, _grip: super::Grip) {}
    pub fn terminate_self() {}
    pub fn double_click_time() -> std::time::Duration {
        std::time::Duration::from_millis(500)
    }
    pub fn round_window(_hwnd: isize) {}
    pub fn set_capture_hidden(_hwnd: isize, _hidden: bool) -> Option<super::Capture> {
        None
    }
    pub fn active_window() -> isize {
        0
    }
    pub fn open_dialog(_owner: isize, _initial_dir: Option<&Path>) -> Option<PathBuf> {
        None
    }
    pub fn save_dialog(
        _owner: isize,
        _initial_dir: Option<&Path>,
        _default_name: &str,
    ) -> Option<PathBuf> {
        None
    }
    pub fn documents_dir() -> Option<PathBuf> {
        None
    }
    pub fn cursor_pos() -> Option<(i32, i32)> {
        None
    }
    pub fn client_origin(_hwnd: isize) -> Option<(i32, i32)> {
        None
    }
    pub fn window_rect(_hwnd: isize) -> Option<[i32; 4]> {
        None
    }
    pub fn is_shown(_hwnd: isize) -> bool {
        false
    }
    pub fn find_own_window(_title: &str) -> Option<isize> {
        None
    }
    pub fn stack_at(_point: (i32, i32)) -> Vec<(u64, bool)> {
        Vec::new()
    }
    pub fn is_topmost(_hwnd: isize) -> bool {
        false
    }
    pub fn set_topmost(_hwnd: isize, _on: bool) -> bool {
        false
    }
    pub fn raise(_hwnd: isize) {}
    pub fn work_area_at(_point: (i32, i32)) -> Option<[i32; 4]> {
        None
    }
    pub fn move_window(_hwnd: isize, _x: i32, _y: i32) {}
    pub fn make_ghost(_hwnd: isize) {}
    pub fn show_inactive(_hwnd: isize) {}
    pub fn set_click_through(_hwnd: isize, _on: bool) {}
    pub fn set_alpha(_hwnd: isize, _alpha: u8) {}
    pub fn set_shape(_hwnd: isize, _rects: &[[i32; 4]]) {}
    pub fn message_box(_title: &str, _text: &str) {}
    pub fn map_file(path: &Path) -> Option<Arc<dyn AsRef<[u8]> + Send + Sync>> {
        Some(Arc::new(std::fs::read(path).ok()?))
    }
}

/// 測試用：一個真的、但沒有顯示的視窗，離開範圍時銷毀（要在建立它的執行緒上）。
#[cfg(all(test, windows))]
pub(crate) struct TestWindow(pub u64);

#[cfg(all(test, windows))]
impl TestWindow {
    pub(crate) fn new() -> Self {
        use windows_sys::Win32::UI::WindowsAndMessaging::WS_POPUP;
        Self::with("", WS_POPUP)
    }

    pub(crate) fn with(title: &str, style: u32) -> Self {
        use std::ptr::{null, null_mut};
        use windows_sys::Win32::UI::WindowsAndMessaging::CreateWindowExW;
        let class: Vec<u16> = "STATIC\0".encode_utf16().collect();
        let title: Vec<u16> = title.encode_utf16().chain([0]).collect();
        // SAFETY：類別名稱和標題以 NUL 結尾；其餘參數都是空的。
        let window = unsafe {
            CreateWindowExW(
                0,
                class.as_ptr(),
                title.as_ptr(),
                style,
                0,
                0,
                300,
                200,
                null_mut(),
                null_mut(),
                null_mut(),
                null(),
            )
        };
        assert!(!window.is_null());
        Self(window as u64)
    }
}

#[cfg(all(test, windows))]
impl Drop for TestWindow {
    fn drop(&mut self) {
        // SAFETY：`new` 建立的視窗；已經銷毀的話只會失敗。
        unsafe { windows_sys::Win32::UI::WindowsAndMessaging::DestroyWindow(self.0 as _) };
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_time_has_fixed_shape() {
        let text = local_time(SystemTime::UNIX_EPOCH + Duration::from_secs(1_700_000_000));
        assert_eq!(text.len(), 19, "{text}");
        assert!(text.starts_with("2023-11-1"), "{text}");
        assert_eq!(&text[4..5], "-");
        assert_eq!(&text[10..11], " ");
    }

    #[cfg(windows)]
    #[test]
    fn capture_state_is_read_back_from_the_window() {
        let window = TestWindow::new();
        let hwnd = window.0;
        let states = [true, false].map(|hidden| set_capture_hidden(hwnd, hidden));
        drop(window);
        // Windows 10 2004 之前是 Black
        assert!(
            matches!(states[0], Some(Capture::Hidden | Capture::Black)),
            "{states:?}"
        );
        assert_eq!(states[1], Some(Capture::Visible));
        assert_eq!(set_capture_hidden(hwnd, true), None, "視窗已經不在了");
    }

    /// 留著標題列樣式的話，套上形狀之後系統會把標題列畫在縮影上（白邊和「readmd-ghost」字樣）。
    #[cfg(windows)]
    #[test]
    fn a_ghost_has_no_native_frame_left_to_draw() {
        use windows_sys::Win32::Foundation::RECT;
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            GWL_EXSTYLE, GWL_STYLE, GetClientRect, GetWindowLongPtrW, IsWindowVisible, WS_CAPTION,
            WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_OVERLAPPEDWINDOW, WS_THICKFRAME,
        };
        let window = TestWindow::with("ghost", WS_OVERLAPPEDWINDOW);
        let hwnd = window.0;
        let client = || {
            let mut rect = RECT::default();
            // SAFETY：`rect` 是有效的可寫位置。
            unsafe { GetClientRect(hwnd as _, &mut rect) };
            (rect.right, rect.bottom)
        };
        assert_ne!(client(), (300, 200), "一開始有標題列和邊框");
        make_ghost(hwnd);
        assert_eq!(client(), (300, 200), "內容就是整個視窗");
        // SAFETY：只查詢。
        let style = |index| unsafe { GetWindowLongPtrW(hwnd as _, index) as u32 };
        assert_eq!(style(GWL_STYLE) & (WS_CAPTION | WS_THICKFRAME), 0);
        let wanted = WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW;
        assert_eq!(style(GWL_EXSTYLE) & wanted, wanted);
        // SAFETY：只查詢。
        assert_eq!(unsafe { IsWindowVisible(hwnd as _) }, 0, "還沒叫它顯示");
    }

    #[test]
    fn map_file_reads_whole_file() {
        let path = std::env::temp_dir().join(format!("readmd-map-{}.bin", std::process::id()));
        std::fs::write(&path, b"abc\x00def").unwrap();
        let blob = map_file(&path).unwrap();
        assert_eq!((*blob).as_ref(), b"abc\x00def");
        drop(blob);
        std::fs::remove_file(&path).unwrap();
    }
}
