//! 檔案監看（對應 viewer 的監看三層）。
//!
//! 原版用系統的檔案變動通知加 3 秒後備輪詢；這裡改成一條背景執行緒每 200 ms 看一次
//! 每個開著的檔案的「修改時間＋大小」，變動停下 150 ms 後通知 UI。開著的檔案通常只有幾個，
//! 輪詢的成本可以忽略，也不會有「通知掛不上去」的退化路徑。
//!
//! 原版的 3 秒輪詢也照留：沒看到變動也每 3 秒通知一次，UI 拿分頁記下的戳記比對。
//! 這個執行緒只看得到「它自己看過的」變動，下面這些情況要靠 3 秒那一輪才會補上：
//! 讀檔失敗（被別的程式鎖住）之後的重試、分頁讀完到這裡第一次看到之間的改寫、
//! 每 150 ms 內就改寫一次、去抖永遠等不到安靜的檔案。

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant, SystemTime};

use crate::config;

/// 檔案的戳記：修改時間＋大小。兩者都沒變就視為沒改。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Stamp {
    pub modified: SystemTime,
    pub size: u64,
}

/// 是一般檔案才有戳記；不存在、是資料夾或讀不到屬性都回 `None`。
pub fn stamp(path: &Path) -> Option<Stamp> {
    let meta = std::fs::metadata(path).ok()?;
    if !meta.is_file() {
        return None;
    }
    Some(Stamp {
        modified: meta.modified().ok()?,
        size: meta.len(),
    })
}

/// 一個分頁在檔案可能變動後該做什麼。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Nothing,
    /// 檔案不見了：保留最後讀到的內容，狀態列改成「檔案已不存在」。
    MarkMissing,
    /// 作用中分頁：重讀並以捲動比例還原位置。
    Reload,
    /// 背景分頁：標成未載入、記下新戳記，切過去時才重讀。
    MarkStale,
}

/// 依原版 `_reload_changed_tabs` 的規則判斷。
/// - 不見了：只有曾經成功讀過（`known` 有值）且還沒標過的才標成消失；
/// - 消失後又回來：不管戳記一律重讀；
/// - 戳記沒變：不動。
pub fn decide(current: Option<Stamp>, known: Option<Stamp>, missing: bool, active: bool) -> Action {
    let Some(current) = current else {
        return if known.is_some() && !missing {
            Action::MarkMissing
        } else {
            Action::Nothing
        };
    };
    if !missing && known == Some(current) {
        return Action::Nothing;
    }
    if active {
        Action::Reload
    } else {
        Action::MarkStale
    }
}

const POLL_INTERVAL: Duration = Duration::from_millis(200);

/// 背景監看執行緒。`set_paths` 換掉要看的檔案；有檔案變動並安靜 150 ms 後呼叫 `notify`。
pub struct Watcher {
    paths: Arc<Mutex<Vec<PathBuf>>>,
    stop: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
}

impl Watcher {
    pub fn spawn(notify: impl Fn() + Send + 'static) -> Self {
        Self::spawn_with_poll(notify, config::WATCH_POLL)
    }

    fn spawn_with_poll(notify: impl Fn() + Send + 'static, poll: Duration) -> Self {
        let paths = Arc::new(Mutex::new(Vec::new()));
        let stop = Arc::new(AtomicBool::new(false));
        let thread = {
            let paths = Arc::clone(&paths);
            let stop = Arc::clone(&stop);
            std::thread::Builder::new()
                .name("readmd-watch".into())
                .spawn(move || run(&paths, &stop, notify, poll))
                .ok()
        };
        Self {
            paths,
            stop,
            thread,
        }
    }

    /// 換掉監看清單（新加入的檔案只記下目前戳記，不算變動）。
    pub fn set_paths(&self, paths: Vec<PathBuf>) {
        if let Ok(mut current) = self.paths.lock() {
            *current = paths;
        }
    }
}

impl Drop for Watcher {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

fn run(paths: &Mutex<Vec<PathBuf>>, stop: &AtomicBool, notify: impl Fn(), poll: Duration) {
    let mut seen: Vec<(PathBuf, Option<Stamp>)> = Vec::new();
    let mut changed_at: Option<Instant> = None;
    let mut notified_at = Instant::now();
    while !stop.load(Ordering::SeqCst) {
        let list = paths.lock().map(|p| p.clone()).unwrap_or_default();
        let mut next = Vec::with_capacity(list.len());
        for path in list {
            let now = stamp(&path);
            if let Some((_, before)) = seen.iter().find(|(p, _)| *p == path)
                && *before != now
            {
                changed_at = Some(Instant::now());
            }
            next.push((path, now));
        }
        let watching = !next.is_empty();
        seen = next;
        if changed_at.is_some_and(|at| at.elapsed() >= config::WATCH_DEBOUNCE)
            || (watching && notified_at.elapsed() >= poll)
        {
            changed_at = None;
            notified_at = Instant::now();
            notify();
        }
        let pause = if changed_at.is_some() {
            config::WATCH_DEBOUNCE / 3
        } else {
            POLL_INTERVAL
        };
        std::thread::sleep(pause);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(secs: u64, size: u64) -> Option<Stamp> {
        Some(Stamp {
            modified: SystemTime::UNIX_EPOCH + Duration::from_secs(secs),
            size,
        })
    }

    #[test]
    fn unchanged_stamp_does_nothing() {
        assert_eq!(decide(s(1, 10), s(1, 10), false, true), Action::Nothing);
    }

    #[test]
    fn changed_file_reloads_active_and_marks_background() {
        // 原標籤：外部修改後自動重載／背景分頁只標未載入，切過去才重讀
        assert_eq!(decide(s(2, 10), s(1, 10), false, true), Action::Reload);
        assert_eq!(decide(s(1, 11), s(1, 10), false, false), Action::MarkStale);
    }

    #[test]
    fn vanished_file_is_marked_once_and_only_if_ever_read() {
        // 原標籤：檔案被刪除時保留內容並提示／延後載入或讀失敗的分頁不會被標成消失
        assert_eq!(decide(None, s(1, 10), false, true), Action::MarkMissing);
        assert_eq!(decide(None, s(1, 10), true, true), Action::Nothing);
        assert_eq!(decide(None, None, false, true), Action::Nothing);
    }

    #[test]
    fn returning_file_always_reloads() {
        // 原標籤：檔案回來（原子存檔：先刪後改名）會自動重讀，即使戳記相同
        assert_eq!(decide(s(1, 10), s(1, 10), true, true), Action::Reload);
        // 讀失敗的分頁（沒有戳記）在檔案變得可讀後重讀
        assert_eq!(decide(s(1, 10), None, false, true), Action::Reload);
    }

    #[test]
    fn watcher_notifies_after_quiet_period() {
        let dir = std::env::temp_dir().join(format!("readmd-watch-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("w.md");
        std::fs::write(&file, "a").unwrap();
        let hits = Arc::new(Mutex::new(0u32));
        let counter = Arc::clone(&hits);
        let watcher = Watcher::spawn(move || *counter.lock().unwrap() += 1);
        watcher.set_paths(vec![file.clone()]);
        std::thread::sleep(Duration::from_millis(450));
        assert_eq!(*hits.lock().unwrap(), 0, "加入監看本身不算變動");
        std::fs::write(&file, "abc").unwrap();
        let start = Instant::now();
        while *hits.lock().unwrap() == 0 && start.elapsed() < Duration::from_secs(3) {
            std::thread::sleep(Duration::from_millis(10));
        }
        let waited = start.elapsed();
        assert_eq!(*hits.lock().unwrap(), 1);
        assert!(
            waited >= config::WATCH_DEBOUNCE,
            "去抖至少 150 ms，實際 {waited:?}"
        );
        drop(watcher);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn watcher_also_notifies_periodically_without_changes() {
        // 原版的 3 秒輪詢：檔案沒變也照樣比對（讀失敗後的重試靠它）
        let dir = std::env::temp_dir().join(format!("readmd-poll-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("p.md");
        std::fs::write(&file, "a").unwrap();
        let hits = Arc::new(Mutex::new(0u32));
        let counter = Arc::clone(&hits);
        let watcher = Watcher::spawn_with_poll(
            move || *counter.lock().unwrap() += 1,
            Duration::from_millis(300),
        );
        std::thread::sleep(Duration::from_millis(250));
        assert_eq!(*hits.lock().unwrap(), 0, "沒到輪詢時間");
        watcher.set_paths(vec![file.clone()]);
        std::thread::sleep(Duration::from_millis(1100));
        let polled = *hits.lock().unwrap();
        assert!(
            (2..=4).contains(&polled),
            "1.35 秒內每 0.3 秒一次（加上 0.2 秒一圈的誤差），實際 {polled} 次"
        );
        watcher.set_paths(Vec::new());
        std::thread::sleep(Duration::from_millis(250));
        let after = *hits.lock().unwrap();
        std::thread::sleep(Duration::from_millis(700));
        assert_eq!(*hits.lock().unwrap(), after, "沒有要看的檔案就不通知");
        drop(watcher);
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
