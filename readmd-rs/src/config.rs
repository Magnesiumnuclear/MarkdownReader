//! 常數：對應 `app/config.py`（名稱與值照抄，Rust 慣例改成大寫常數）。

use std::time::Duration;

/// 視窗標題後綴與歡迎頁標題。
pub const APP_DISPLAY_NAME: &str = "Markdown 閱讀器";

/// `MARKDOWN_SUFFIXES`：比對前先轉小寫。
pub const MARKDOWN_SUFFIXES: [&str; 6] = [".md", ".markdown", ".mdown", ".mkd", ".mkdn", ".mdtxt"];

/// 讀檔重試：總共嘗試 3 次，失敗且不是最後一次才睡 50 ms（所以實際只睡 2 次）。
pub const READ_RETRY_COUNT: u32 = 3;
pub const READ_RETRY_DELAY: Duration = Duration::from_millis(50);

/// 檔案「嚴格大於」這個大小才在文件最前面顯示大檔警告。
pub const LARGE_FILE_BYTES: u64 = 5 * 1024 * 1024;
/// 檔案「大於等於」這個大小才顯示等待游標與「正在載入」。
pub const BUSY_FEEDBACK_BYTES: u64 = 256 * 1024;

/// 存檔後等多久才重載（合併連續的寫入事件）。
pub const WATCH_DEBOUNCE: Duration = Duration::from_millis(150);
/// 讀不到（被鎖住）時多久後再試一次。
pub const WATCH_RETRY: Duration = Duration::from_millis(300);
/// `WATCH_POLL_MS`：沒有變動也每隔這麼久比對一次（讀失敗的檔案靠它一直重試）。
pub const WATCH_POLL: Duration = Duration::from_millis(3000);

/// 字級（pt）：預設、範圍、每次縮放的步進。
pub const DEFAULT_FONT_PT: f32 = 11.0;
pub const MIN_FONT_PT: f32 = 7.0;
pub const MAX_FONT_PT: f32 = 30.0;
pub const FONT_STEP_PT: f32 = 1.0;

/// 行高（名稱、百分比）。名稱是設定檔裡存的值。
pub const LINE_HEIGHTS: [(&str, u32); 3] = [("compact", 142), ("normal", 160), ("relaxed", 188)];
pub const DEFAULT_LINE_HEIGHT: &str = "normal";

/// 內文寬度（px，0 = 不限）。
pub const CONTENT_WIDTHS: [u32; 3] = [720, 900, 0];
pub const DEFAULT_CONTENT_WIDTH: u32 = 900;

/// 文件四周的邊距（px）。圖片縮放的保留邊 = 2 × 30 + 8 = 68。
pub const DOCUMENT_MARGIN: f32 = 30.0;
pub const IMAGE_SIDE_RESERVE: f32 = 2.0 * DOCUMENT_MARGIN + 8.0;
/// 可用寬度扣掉保留邊後大於這個值才縮圖。
pub const IMAGE_MIN_LIMIT: f32 = 80.0;

/// 視窗預設與最小尺寸。
pub const DEFAULT_WINDOW: (f32, f32) = (980.0, 760.0);
pub const MIN_WINDOW: (f32, f32) = (420.0, 320.0);

/// 最近關閉分頁最多記幾筆。
pub const MAX_CLOSED_TABS: usize = 10;
/// 「返回」最多記幾次連結跳轉。
pub const MAX_VISITS: usize = 50;
/// 詢問要不要開外部連結時，網址最多顯示幾個字。
pub const MAX_SHOWN_URL: usize = 90;

/// 搜尋：輸入後等多久才比對；搜尋列距內文區右緣、上緣的距離。
pub const FIND_DEBOUNCE: Duration = Duration::from_millis(120);
pub const FIND_BAR_OFFSET: (f32, f32) = (12.0, 10.0);

/// 單一實例。
pub const IPC_SERVER_BASE: &str = "readmd-rs.SingleInstance";
pub const IPC_PIPE_ENV: &str = "MDREADER_PIPE_NAME";
pub const IPC_CONNECT_TIMEOUT: Duration = Duration::from_millis(150);
pub const IPC_RETRY_BUDGET: Duration = Duration::from_millis(3000);
/// 多選連發：上一條轉交後這麼短時間內再來的，開成延後分頁。
pub const BURST: Duration = Duration::from_millis(400);

/// 可攜模式：設定與 error.log 放到 `<根>\data\`。
pub const PORTABLE_ROOT_ENV: &str = "MDREADER_PORTABLE_ROOT";
/// 一般模式的資料夾名稱（放在 `%LOCALAPPDATA%` 底下）。
pub const DATA_DIR_NAME: &str = "readmd-rs";

/// 副檔名（含點）是不是 Markdown 或 `.txt`（拖放與文件內連結用）。
pub fn is_supported_suffix(path: &std::path::Path) -> bool {
    match path.extension().and_then(|e| e.to_str()) {
        Some(ext) => {
            let dotted = format!(".{}", ext.to_lowercase());
            dotted == ".txt" || MARKDOWN_SUFFIXES.contains(&dotted.as_str())
        }
        None => false,
    }
}

/// 行高名稱 → 百分比；不認得的名稱用預設。
pub fn line_height_percent(name: &str) -> u32 {
    LINE_HEIGHTS
        .iter()
        .find(|(n, _)| *n == name)
        .or_else(|| LINE_HEIGHTS.iter().find(|(n, _)| *n == DEFAULT_LINE_HEIGHT))
        .map_or(160, |(_, p)| *p)
}

/// 百分比 → 行高名稱（存設定用）。
pub fn line_height_name(percent: u32) -> &'static str {
    LINE_HEIGHTS
        .iter()
        .find(|(_, p)| *p == percent)
        .map_or(DEFAULT_LINE_HEIGHT, |(n, _)| *n)
}

/// 設定檔讀到的字級：不是數字就用預設，超出範圍就夾回 7–30（原版會照用或閃退）。
pub fn sanitize_font_pt(raw: Option<&str>) -> f32 {
    match raw.and_then(|s| s.trim().parse::<f32>().ok()) {
        Some(v) if v.is_finite() => v.clamp(MIN_FONT_PT, MAX_FONT_PT),
        _ => DEFAULT_FONT_PT,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    #[test]
    fn supported_suffixes_ignore_case() {
        assert!(is_supported_suffix(Path::new(r"C:\a\B.MD")));
        assert!(is_supported_suffix(Path::new("x.mdtxt")));
        assert!(is_supported_suffix(Path::new("x.txt")));
        assert!(!is_supported_suffix(Path::new("x.png")));
        assert!(!is_supported_suffix(Path::new("README")));
    }

    #[test]
    fn line_height_names_map_to_percent() {
        // 原標籤：行高套用到文件 CSS（compact=142）
        assert_eq!(line_height_percent("compact"), 142);
        assert_eq!(line_height_percent("normal"), 160);
        assert_eq!(line_height_percent("relaxed"), 188);
        assert_eq!(line_height_percent("bogus"), 160);
    }

    #[test]
    fn font_pt_from_settings_is_clamped() {
        assert_eq!(sanitize_font_pt(Some("12")), 12.0);
        assert_eq!(sanitize_font_pt(Some("99")), 30.0);
        assert_eq!(sanitize_font_pt(Some("1")), 7.0);
        assert_eq!(sanitize_font_pt(Some("abc")), 11.0);
        assert_eq!(sanitize_font_pt(Some("NaN")), 11.0);
        assert_eq!(sanitize_font_pt(None), 11.0);
    }
}
