//! 單一實例：第二次啟動把路徑經具名管道交給已開著的視窗（對應 `single_instance.py`
//! 與 `window_manager.route_external_open`）。
//!
//! 協定照抄原版：一條連線一個路徑，內容是 UTF-8 路徑加一個 `\n`；只送 `\n` 表示「把視窗叫到前面」。

use std::time::Instant;

use crate::config;
use crate::pytext::py_strip;

/// 管道名稱：有 `MDREADER_PIPE_NAME`（非空）就整個換掉；否則基底名稱加登入工作階段編號。
pub fn pipe_name(env_override: Option<&str>, session_id: u32) -> String {
    match env_override {
        Some(name) if !name.is_empty() => name.to_owned(),
        _ => format!("{}.{session_id}", config::IPC_SERVER_BASE),
    }
}

/// 完整的管道路徑 `\\.\pipe\<名稱>`。
pub fn pipe_path(name: &str) -> String {
    format!(r"\\.\pipe\{name}")
}

/// 送出的位元組：路徑（沒有就空字串）加一個換行。
pub fn encode(path: Option<&str>) -> Vec<u8> {
    let mut bytes = path.unwrap_or_default().as_bytes().to_vec();
    bytes.push(b'\n');
    bytes
}

/// 收到的位元組轉成路徑：不合法的 UTF-8 換成 U+FFFD，去掉頭尾空白；空字串表示只要叫到前面。
pub fn decode(bytes: &[u8]) -> String {
    py_strip(&String::from_utf8_lossy(bytes)).to_owned()
}

/// 外部送來的路徑要怎麼開。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Route {
    /// 一般情況：開新分頁（已開著就切過去）並把視窗叫到前面；空路徑只叫到前面。
    Foreground,
    /// 同一批多選的後續檔案：開成延後分頁、不切過去；視窗不在前面時才叫到前面。
    Background,
}

/// 多選連發判定：檔案總管一次選十個檔按 Enter，會連續來十個行程，各送一個路徑。
/// 0.4 秒內接續送來的算同一批，只有第一個切過去，其餘開成延後分頁。
///
/// 原版的渲染是同步的：第一個檔案渲染完才開始計時，渲染期間送來的路徑在佇列裡等，
/// 輪到它們時一定在窗口內。這裡的讀檔排版在之後的幀才做，所以「一批開了頭、
/// 第一個檔案還沒排好」要另外記住（`begin`），這段期間送來的都算同一批。
#[derive(Debug, Default)]
pub struct BurstRouter {
    deadline: Option<Instant>,
    rendering: bool,
}

impl BurstRouter {
    /// 判斷這個路徑屬於哪一種。空路徑永遠不算同一批。
    pub fn route(&self, path: &str, now: Instant) -> Route {
        if !path.is_empty()
            && (self.rendering || self.deadline.is_some_and(|deadline| now < deadline))
        {
            Route::Background
        } else {
            Route::Foreground
        }
    }

    /// 一批的第一個檔案開了分頁、還沒讀檔排版：排好時呼叫 `start_batch`。
    pub fn begin(&mut self) {
        self.rendering = true;
    }

    /// 是否在等第一個檔案排好。
    pub fn rendering(&self) -> bool {
        self.rendering
    }

    /// 處理完一個路徑之後呼叫（時間要取「做完之後」，第一個檔案渲染很久也不會把整批拆散）。
    /// 空路徑不會起一批，也不會把窗口往後延。
    pub fn handled(&mut self, path: &str, now: Instant) {
        if !path.is_empty() {
            self.deadline = Some(now + config::BURST);
        }
    }

    /// 第一個檔案排好了（冷啟動時命令列開的第一個檔案也算一批的開頭）：從現在起算窗口。
    pub fn start_batch(&mut self, now: Instant) {
        self.rendering = false;
        self.deadline = Some(now + config::BURST);
    }
}

#[cfg(windows)]
pub use self::win::{Server, ServerError, current_pipe_name, send_all, send_one};

#[cfg(windows)]
mod win {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use std::sync::Arc;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::thread::JoinHandle;
    use std::time::{Duration, Instant};

    use windows_sys::Win32::Foundation::{
        CloseHandle, ERROR_ACCESS_DENIED, ERROR_NO_DATA, ERROR_PIPE_BUSY, ERROR_PIPE_CONNECTED,
        GENERIC_READ, GENERIC_WRITE, GetLastError, HANDLE, INVALID_HANDLE_VALUE,
    };
    use windows_sys::Win32::Storage::FileSystem::{
        CreateFileW, FILE_FLAG_FIRST_PIPE_INSTANCE, FILE_SHARE_NONE, OPEN_EXISTING,
        PIPE_ACCESS_DUPLEX, ReadFile, SECURITY_IDENTIFICATION, SECURITY_SQOS_PRESENT, WriteFile,
    };
    use windows_sys::Win32::System::Pipes::{
        ConnectNamedPipe, CreateNamedPipeW, DisconnectNamedPipe, PIPE_READMODE_BYTE,
        PIPE_REJECT_REMOTE_CLIENTS, PIPE_TYPE_BYTE, PIPE_UNLIMITED_INSTANCES, PIPE_WAIT,
        PeekNamedPipe, WaitNamedPipeW,
    };
    use windows_sys::Win32::System::RemoteDesktop::ProcessIdToSessionId;
    use windows_sys::Win32::System::Threading::GetCurrentProcessId;
    use windows_sys::Win32::UI::WindowsAndMessaging::{ASFW_ANY, AllowSetForegroundWindow};

    use super::{decode, encode, pipe_name, pipe_path};
    use crate::config;

    const BUFFER_SIZE: u32 = 8192;
    /// 連上之後等對方寫完的上限（對方連上卻不寫也不關時，不讓伺服器卡住）。
    const READ_LIMIT: Duration = Duration::from_secs(2);
    /// 管道消失時兩次重試之間的間隔（重試預算用真實時鐘算）。
    const RETRY_PAUSE: Duration = Duration::from_millis(50);
    /// 一條訊息的上限：最長的路徑（32,767 個 UTF-16 單位）轉成 UTF-8 也不到這麼多。
    /// 超過的不是本程式送的，整條丟掉。
    pub(super) const MAX_MESSAGE: usize = 128 * 1024;

    fn wide(text: &str) -> Vec<u16> {
        OsStr::new(text)
            .encode_wide()
            .chain(std::iter::once(0))
            .collect()
    }

    /// 這個行程該用的管道名稱（讀環境變數與登入工作階段編號；查不到編號用 0）。
    pub fn current_pipe_name() -> String {
        let mut session = 0u32;
        // SAFETY: `session` 是有效的輸出位址；失敗時不寫入，保持 0。
        let ok = unsafe { ProcessIdToSessionId(GetCurrentProcessId(), &mut session) };
        if ok == 0 {
            session = 0;
        }
        let env = std::env::var(config::IPC_PIPE_ENV).ok();
        pipe_name(env.as_deref(), session)
    }

    /// 擁有一個 Win32 HANDLE，離開範圍時關閉。
    struct Handle(HANDLE);

    // SAFETY: 管道 HANDLE 只是核心物件的編號，可以交給別的執行緒使用。
    unsafe impl Send for Handle {}

    impl Drop for Handle {
        fn drop(&mut self) {
            // SAFETY: 這個 HANDLE 由本結構獨佔，只關一次。
            unsafe { CloseHandle(self.0) };
        }
    }

    /// 連上管道：不存在就立刻失敗（冷啟動不能多等）；全忙就等，最多等 `limit`。
    fn connect(path: &[u16], limit: Duration) -> Option<Handle> {
        let start = Instant::now();
        loop {
            // SAFETY: `path` 以 0 結尾；其餘參數是常數或空指標。
            let handle = unsafe {
                CreateFileW(
                    path.as_ptr(),
                    GENERIC_READ | GENERIC_WRITE,
                    FILE_SHARE_NONE,
                    std::ptr::null(),
                    OPEN_EXISTING,
                    // 只讓伺服器端「識別」我們的身分，不能拿去冒用（管道名稱是猜得到的）
                    SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION,
                    std::ptr::null_mut(),
                )
            };
            if handle != INVALID_HANDLE_VALUE {
                return Some(Handle(handle));
            }
            // SAFETY: 只讀這條執行緒的最後錯誤碼。
            if unsafe { GetLastError() } != ERROR_PIPE_BUSY {
                return None;
            }
            let left = limit.saturating_sub(start.elapsed());
            if left.is_zero() {
                return None;
            }
            // 提早返回後可能又被別人搶走，所以回頭再試 CreateFile。
            // SAFETY: `path` 以 0 結尾。
            unsafe { WaitNamedPipeW(path.as_ptr(), left.as_millis().clamp(1, 200) as u32) };
        }
    }

    /// 送一個路徑（`None` 只叫視窗到前面）。資料寫進管道就算成功，不等對方處理完。
    pub fn send_one(pipe: &str, path: Option<&str>) -> bool {
        let Some(handle) = connect(&wide(&pipe_path(pipe)), config::IPC_CONNECT_TIMEOUT) else {
            return false;
        };
        // 讓收方有權限把自己的視窗叫到前面。
        // SAFETY: 純旗標呼叫。
        unsafe { AllowSetForegroundWindow(ASFW_ANY) };
        let bytes = encode(path);
        let mut written = 0u32;
        // SAFETY: 緩衝區與長度一致，`written` 是有效的輸出位址，同步寫入不用 OVERLAPPED。
        let ok = unsafe {
            WriteFile(
                handle.0,
                bytes.as_ptr(),
                bytes.len() as u32,
                &mut written,
                std::ptr::null_mut(),
            )
        };
        ok != 0 && written as usize == bytes.len()
    }

    /// 送出全部路徑。第一個送不出去＝沒有實例在跑，回 `false` 讓本行程自己開視窗；
    /// 第一個送出去之後一律回 `true`（否則會一個檔案開在舊視窗、其餘又另開視窗），
    /// 其餘的路徑各自在 3 秒（真實時間）內重試。
    pub fn send_all(pipe: &str, paths: &[String]) -> bool {
        let Some((first, rest)) = paths.split_first() else {
            return send_one(pipe, None);
        };
        if !send_one(pipe, Some(first)) {
            return false;
        }
        for path in rest {
            let start = Instant::now();
            while !send_one(pipe, Some(path)) {
                if start.elapsed() >= config::IPC_RETRY_BUDGET {
                    break;
                }
                std::thread::sleep(RETRY_PAUSE);
            }
        }
        true
    }

    #[derive(Debug)]
    pub enum ServerError {
        /// 管道名稱已經有人在用（另一個實例搶先），呼叫端該改成轉交。
        AlreadyRunning,
        Os(std::io::Error),
    }

    impl std::fmt::Display for ServerError {
        fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            match self {
                Self::AlreadyRunning => f.write_str("另一個實例已經在監聽同一個管道"),
                Self::Os(error) => write!(f, "無法建立具名管道：{error}"),
            }
        }
    }

    impl std::error::Error for ServerError {}

    fn create_instance(path: &[u16], first: bool) -> Result<Handle, ServerError> {
        let open_mode = PIPE_ACCESS_DUPLEX
            | if first {
                FILE_FLAG_FIRST_PIPE_INSTANCE
            } else {
                0
            };
        // SAFETY: `path` 以 0 結尾；預設安全性描述元（空指標）。
        let handle = unsafe {
            CreateNamedPipeW(
                path.as_ptr(),
                open_mode,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                PIPE_UNLIMITED_INSTANCES,
                BUFFER_SIZE,
                BUFFER_SIZE,
                0,
                std::ptr::null(),
            )
        };
        if handle == INVALID_HANDLE_VALUE {
            // SAFETY: 只讀這條執行緒的最後錯誤碼。
            let code = unsafe { GetLastError() };
            if first && code == ERROR_ACCESS_DENIED {
                return Err(ServerError::AlreadyRunning);
            }
            return Err(ServerError::Os(std::io::Error::from_raw_os_error(
                code as i32,
            )));
        }
        Ok(Handle(handle))
    }

    /// 讀一條連線：讀到換行或對方關閉就交件；對方遲遲不寫就放棄（回傳已讀到的部分）。
    /// 超過 `MAX_MESSAGE` 回 `None`（整條不要）。
    fn read_message(pipe: &Handle) -> Option<Vec<u8>> {
        let start = Instant::now();
        let mut buffer = Vec::new();
        let mut chunk = [0u8; 4096];
        while !buffer.contains(&b'\n') && start.elapsed() < READ_LIMIT {
            let mut available = 0u32;
            // SAFETY: 只查可讀位元組數，其餘輸出參數給空指標。
            let ok = unsafe {
                PeekNamedPipe(
                    pipe.0,
                    std::ptr::null_mut(),
                    0,
                    std::ptr::null_mut(),
                    &mut available,
                    std::ptr::null_mut(),
                )
            };
            if ok == 0 {
                break; // 對方已關閉且資料讀完（ERROR_BROKEN_PIPE）或其他錯誤
            }
            if available == 0 {
                std::thread::sleep(Duration::from_millis(1));
                continue;
            }
            let mut read = 0u32;
            let want = available.min(chunk.len() as u32);
            // SAFETY: 讀入長度不超過 `chunk`；PeekNamedPipe 保證有這麼多資料，不會卡住。
            let ok = unsafe {
                ReadFile(
                    pipe.0,
                    chunk.as_mut_ptr(),
                    want,
                    &mut read,
                    std::ptr::null_mut(),
                )
            };
            if ok == 0 {
                break; // 對方在兩次呼叫之間關閉（ERROR_BROKEN_PIPE）
            }
            buffer.extend_from_slice(&chunk[..read as usize]);
            if buffer.len() > MAX_MESSAGE {
                return None;
            }
        }
        Some(buffer)
    }

    /// 管道伺服器：背景執行緒接連線，收到的路徑交給 `deliver`（在背景執行緒呼叫，
    /// 呼叫端應把它丟進 channel 交給 UI 執行緒，並要求重繪）。
    pub struct Server {
        stop: Arc<AtomicBool>,
        path: Vec<u16>,
        thread: Option<JoinHandle<()>>,
    }

    impl Server {
        /// 建立第一個管道實例（`FILE_FLAG_FIRST_PIPE_INSTANCE`：兩個行程同時冷啟動時只有一個搶得到）。
        pub fn start(
            pipe: &str,
            deliver: impl Fn(String) + Send + 'static,
        ) -> Result<Self, ServerError> {
            let path = wide(&pipe_path(pipe));
            let first = create_instance(&path, true)?;
            let stop = Arc::new(AtomicBool::new(false));
            let thread = {
                let stop = Arc::clone(&stop);
                let path = path.clone();
                std::thread::Builder::new()
                    .name("readmd-pipe".into())
                    .spawn(move || serve(first, &path, &stop, deliver))
                    .map_err(ServerError::Os)?
            };
            Ok(Self {
                stop,
                path,
                thread: Some(thread),
            })
        }

        /// 停止接新連線（晚到的轉交會連不上，改成自己開視窗）。
        pub fn shutdown(&mut self) {
            self.stop.store(true, Ordering::SeqCst);
            // 自己連一次，把卡在 ConnectNamedPipe 的執行緒叫醒。
            let _ = connect(&self.path, Duration::from_millis(200));
            if let Some(thread) = self.thread.take() {
                let _ = thread.join();
            }
        }
    }

    impl Drop for Server {
        fn drop(&mut self) {
            if self.thread.is_some() {
                self.shutdown();
            }
        }
    }

    fn serve(mut current: Handle, path: &[u16], stop: &AtomicBool, deliver: impl Fn(String)) {
        loop {
            // SAFETY: `current` 是有效的管道實例；同步模式不用 OVERLAPPED。
            let connected = unsafe { ConnectNamedPipe(current.0, std::ptr::null_mut()) } != 0 || {
                // 客戶端在我們呼叫之前就連上（PIPE_CONNECTED），或連上、寫完、關掉了（NO_DATA，資料還在管道裡）。
                // SAFETY: 只讀這條執行緒的最後錯誤碼。
                let code = unsafe { GetLastError() };
                code == ERROR_PIPE_CONNECTED || code == ERROR_NO_DATA
            };
            if stop.load(Ordering::SeqCst) {
                return;
            }
            // 先把下一個實例開好，管道才不會有「沒有實例」的空窗（客戶端遇到不存在會立刻放棄）。
            // 開不起來（資源暫時不足之類）就等一下再試；直接結束的話，之後的轉交全都會落空
            let next = loop {
                match create_instance(path, false) {
                    Ok(next) => break next,
                    Err(_) if !stop.load(Ordering::SeqCst) => std::thread::sleep(RETRY_PAUSE),
                    Err(_) => return,
                }
            };
            if connected {
                let message = read_message(&current);
                // SAFETY: 斷開這條連線；HANDLE 隨後在 drop 時關閉。
                unsafe { DisconnectNamedPipe(current.0) };
                if let Some(message) = message {
                    deliver(decode(&message));
                }
            }
            current = next;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pipe_name_uses_session_or_override() {
        // 原標籤：管道名稱帶登入工作階段編號／MDREADER_PIPE_NAME 環境變數會整個換掉管道名稱
        assert_eq!(pipe_name(None, 3), "readmd-rs.SingleInstance.3");
        assert_eq!(
            pipe_name(Some(""), 0),
            "readmd-rs.SingleInstance.0",
            "空字串視為未設定"
        );
        assert_eq!(pipe_name(Some("Test.42"), 3), "Test.42");
        assert_eq!(pipe_path("x"), r"\\.\pipe\x");
    }

    #[test]
    fn message_encoding_round_trip() {
        // 原標籤：沒有指定檔案時送出空字串（只喚醒視窗）／含中文與空白的路徑正確傳遞
        assert_eq!(encode(None), b"\n");
        assert_eq!(encode(Some("C:/doc0.md")), b"C:/doc0.md\n");
        assert_eq!(decode(b"C:/doc0.md\n"), "C:/doc0.md");
        assert_eq!(decode(b"\n"), "");
        assert_eq!(
            decode("D:/我的 文件/測試 檔.md\n".as_bytes()),
            "D:/我的 文件/測試 檔.md"
        );
        assert_eq!(
            decode(b"C:/a.md"),
            "C:/a.md",
            "沒有換行（對方先斷線）也交件"
        );
        assert_eq!(decode(b"  C:/a.md \r\n"), "C:/a.md");
        assert_eq!(decode(b"\xff\xfeabc\n"), "\u{FFFD}\u{FFFD}abc");
        assert_eq!(decode(b"a.md\nb.md\n"), "a.md\nb.md", "不拆行");
    }

    use std::time::Duration;

    /// 等某個條件成立，最多 `limit`。
    fn wait_until(limit: Duration, mut done: impl FnMut() -> bool) -> bool {
        let start = Instant::now();
        while start.elapsed() < limit {
            if done() {
                return true;
            }
            std::thread::sleep(Duration::from_millis(2));
        }
        done()
    }

    fn at(base: Instant, seconds: f64) -> Instant {
        base + Duration::from_secs_f64(seconds)
    }

    #[test]
    fn burst_follow_ups_open_in_background() {
        // 原標籤：同一批的後續：分頁開出來但不切過去
        let t = Instant::now();
        let mut router = BurstRouter::default();
        assert_eq!(router.route("a.md", t), Route::Foreground);
        router.handled("a.md", t);
        assert_eq!(router.route("b.md", at(t, 0.05)), Route::Background);
        router.handled("b.md", at(t, 0.05));
        assert_eq!(router.route("c.md", at(t, 0.10)), Route::Background);
    }

    #[test]
    fn burst_window_is_strict_and_restamped_after_work() {
        // 原標籤：超過連發窗口就是新的一批／第一個檔案渲染很久也不會把整批拆散（計時在做完之後才起算）
        let t = Instant::now();
        let mut router = BurstRouter::default();
        router.handled("a.md", at(t, 1.0)); // 第一個檔案做了 1 秒才完成
        assert_eq!(router.route("b.md", at(t, 1.05)), Route::Background);
        assert_eq!(
            router.route("b.md", at(t, 1.4)),
            Route::Foreground,
            "剛好 0.4 秒就算新的一批"
        );
    }

    #[test]
    fn empty_messages_never_join_or_extend_a_batch() {
        // 原標籤：連發中的空訊息仍會把視窗叫到前面，且不開分頁／連發中的空訊息不會把窗口往後延
        let t = Instant::now();
        let mut router = BurstRouter::default();
        router.handled("a.md", t);
        assert_eq!(router.route("", at(t, 0.35)), Route::Foreground);
        router.handled("", at(t, 0.35));
        assert_eq!(router.route("b.md", at(t, 0.45)), Route::Foreground);
        // 空訊息不會起一批
        let mut fresh = BurstRouter::default();
        fresh.handled("", t);
        assert_eq!(fresh.route("c.md", at(t, 0.05)), Route::Foreground);
    }

    #[test]
    fn cold_start_counts_as_batch_start() {
        // 原標籤：冷啟動多選：命令列開的第一個檔案也會起一批（第二個不搶走畫面）
        let t = Instant::now();
        let mut router = BurstRouter::default();
        router.start_batch(t);
        assert_eq!(router.route("d.md", at(t, 0.05)), Route::Background);
    }

    #[test]
    fn paths_during_first_render_join_the_batch() {
        // 原版第一個檔案同步渲染，渲染期間送來的轉交在佇列裡等，輪到時一定算同一批
        let t = Instant::now();
        let mut router = BurstRouter::default();
        router.begin();
        assert!(router.rendering());
        assert_eq!(
            router.route("b.md", at(t, 5.0)),
            Route::Background,
            "還沒排好，多久都算同一批"
        );
        router.handled("b.md", at(t, 5.0));
        assert!(router.rendering(), "後續檔案不會結束等待");
        assert_eq!(
            router.route("", at(t, 5.0)),
            Route::Foreground,
            "空訊息照樣叫到前面"
        );
        router.start_batch(at(t, 6.0));
        assert!(!router.rendering());
        assert_eq!(router.route("c.md", at(t, 6.3)), Route::Background);
        assert_eq!(router.route("c.md", at(t, 6.4)), Route::Foreground);
    }

    #[cfg(windows)]
    mod pipe {
        use super::super::*;
        use super::wait_until;
        use std::sync::{Arc, Mutex};
        use std::time::Duration;

        fn unique_name(tag: &str) -> String {
            format!("readmd-rs-test.{tag}.{}", std::process::id())
        }

        #[test]
        fn round_trip_in_order() {
            // 原標籤：第 N 次轉交回報成功／三次都收到／轉交內容正確／轉交夠快（未逾時空等）
            let name = unique_name("order");
            let received = Arc::new(Mutex::new(Vec::new()));
            let sink = Arc::clone(&received);
            let mut server =
                Server::start(&name, move |text| sink.lock().unwrap().push(text)).unwrap();
            let mut slowest = Duration::ZERO;
            for i in 0..3 {
                let start = Instant::now();
                assert!(send_one(&name, Some(&format!("C:/doc{i}.md"))));
                slowest = slowest.max(start.elapsed());
            }
            assert!(wait_until(Duration::from_secs(2), || received
                .lock()
                .unwrap()
                .len()
                == 3));
            assert_eq!(
                *received.lock().unwrap(),
                ["C:/doc0.md", "C:/doc1.md", "C:/doc2.md"]
            );
            assert!(slowest < Duration::from_millis(200), "最慢一次 {slowest:?}");
            assert!(send_one(&name, None));
            let long = format!("D:/{}/深/長/路徑.md", "a".repeat(200));
            assert!(send_all(
                &name,
                &["D:/我的 文件/測試 檔.md".to_owned(), long.clone()]
            ));
            assert!(wait_until(Duration::from_secs(2), || received
                .lock()
                .unwrap()
                .len()
                == 6));
            assert_eq!(
                received.lock().unwrap()[3..],
                ["".to_owned(), "D:/我的 文件/測試 檔.md".to_owned(), long]
            );
            server.shutdown();
        }

        #[test]
        fn oversized_message_is_dropped() {
            let name = unique_name("big");
            let received = Arc::new(Mutex::new(Vec::new()));
            let sink = Arc::clone(&received);
            let mut server =
                Server::start(&name, move |text| sink.lock().unwrap().push(text)).unwrap();
            let huge = "x".repeat(super::super::win::MAX_MESSAGE + 1);
            let _ = send_one(&name, Some(&huge)); // 伺服器讀到上限就斷線，這邊寫入可能失敗
            assert!(send_one(&name, Some("C:/ok.md")));
            assert!(wait_until(Duration::from_secs(3), || !received
                .lock()
                .unwrap()
                .is_empty()));
            std::thread::sleep(Duration::from_millis(50));
            assert_eq!(*received.lock().unwrap(), ["C:/ok.md"]);
            // 剛好在上限內的照收（路徑本身加一個換行）
            let fits = "y".repeat(super::super::win::MAX_MESSAGE - 1);
            assert!(send_one(&name, Some(&fits)));
            assert!(wait_until(Duration::from_secs(3), || received
                .lock()
                .unwrap()
                .len()
                == 2));
            assert_eq!(received.lock().unwrap()[1].len(), fits.len());
            server.shutdown();
        }

        #[test]
        fn second_server_on_same_name_is_refused() {
            let name = unique_name("first");
            let _server = Server::start(&name, |_| {}).unwrap();
            assert!(matches!(
                Server::start(&name, |_| {}),
                Err(ServerError::AlreadyRunning)
            ));
        }

        #[test]
        fn no_server_fails_fast() {
            // 原標籤：沒有實例在跑時回報 False／沒有實例時的探測幾乎不花時間
            let name = unique_name("none");
            let mut server = Server::start(&name, |_| {}).unwrap();
            server.shutdown();
            let start = Instant::now();
            assert!(!send_one(&name, Some("C:/none.md")));
            assert!(!send_all(&name, &["C:/none.md".to_owned()]));
            assert!(
                start.elapsed() < Duration::from_millis(25),
                "{:?}",
                start.elapsed()
            );
        }
    }
}
