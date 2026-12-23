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
        CloseHandle, FILETIME, HWND, LPARAM, LRESULT, RECT, SYSTEMTIME, WPARAM,
    };
    use windows_sys::Win32::Graphics::Dwm::{
        DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND,
        DwmSetWindowAttribute,
    };
    use windows_sys::Win32::Graphics::Gdi::{MONITOR_DEFAULTTONULL, MonitorFromRect};
    use windows_sys::Win32::System::Com::{
        COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE, CoInitializeEx, CoUninitialize,
    };
    use windows_sys::Win32::System::Memory::{
        CreateFileMappingW, FILE_MAP_READ, MEMORY_MAPPED_VIEW_ADDRESS, MapViewOfFile,
        PAGE_READONLY, UnmapViewOfFile,
    };
    use windows_sys::Win32::System::Threading::{GetCurrentProcess, TerminateProcess};
    use windows_sys::Win32::System::Time::{FileTimeToSystemTime, SystemTimeToTzSpecificLocalTime};
    use windows_sys::Win32::UI::Controls::Dialogs::{
        GetOpenFileNameW, OFN_EXPLORER, OFN_FILEMUSTEXIST, OFN_HIDEREADONLY, OFN_NOCHANGEDIR,
        OFN_PATHMUSTEXIST, OPENFILENAMEW,
    };
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        GetActiveWindow, GetDoubleClickTime, ReleaseCapture,
    };
    use windows_sys::Win32::UI::Shell::Common::ITEMIDLIST;
    use windows_sys::Win32::UI::Shell::{
        DefSubclassProc, ILFree, SHOpenFolderAndSelectItems, SHParseDisplayName, SetWindowSubclass,
        ShellExecuteW,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetWindowDisplayAffinity, HTCAPTION, IsZoomed, MB_ICONERROR, MB_OK, MB_SETFOREGROUND,
        MessageBoxW, PostMessageW, SC_MOVE, SC_SIZE, SW_SHOWNORMAL, SWP_FRAMECHANGED,
        SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, SetWindowDisplayAffinity,
        SetWindowPos, WDA_EXCLUDEFROMCAPTURE, WDA_MONITOR, WDA_NONE, WM_LBUTTONUP, WM_NCCALCSIZE,
        WM_SYSCOMMAND, WMSZ_BOTTOM, WMSZ_BOTTOMLEFT, WMSZ_BOTTOMRIGHT, WMSZ_LEFT, WMSZ_RIGHT,
        WMSZ_TOP, WMSZ_TOPLEFT, WMSZ_TOPRIGHT,
    };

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
    pub fn message_box(_title: &str, _text: &str) {}
    pub fn map_file(path: &Path) -> Option<Arc<dyn AsRef<[u8]> + Send + Sync>> {
        Some(Arc::new(std::fs::read(path).ok()?))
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
        use std::ptr::{null, null_mut};
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            CreateWindowExW, DestroyWindow, WS_POPUP,
        };
        let class: Vec<u16> = "STATIC\0".encode_utf16().collect();
        // SAFETY：類別名稱以 NUL 結尾；沒有顯示的視窗，用完就銷毀。
        let window = unsafe {
            CreateWindowExW(
                0,
                class.as_ptr(),
                null(),
                WS_POPUP,
                0,
                0,
                10,
                10,
                null_mut(),
                null_mut(),
                null_mut(),
                null(),
            )
        };
        assert!(!window.is_null());
        let hwnd = window as u64;
        let states = [true, false].map(|hidden| set_capture_hidden(hwnd, hidden));
        // SAFETY：上面自己建立的視窗。
        unsafe { DestroyWindow(window) };
        // Windows 10 2004 之前是 Black
        assert!(
            matches!(states[0], Some(Capture::Hidden | Capture::Black)),
            "{states:?}"
        );
        assert_eq!(states[1], Some(Capture::Visible));
        assert_eq!(set_capture_hidden(hwnd, true), None, "視窗已經不在了");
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
