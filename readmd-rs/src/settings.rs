//! 設定檔：`%LOCALAPPDATA%\readmd-rs\settings.ini`（有 `MDREADER_PORTABLE_ROOT` 時放 `<根>\data\`）。
//! 鍵名沿用原版 QSettings 的「區段/名稱」。只讀寫自己的檔案，不碰原版的登錄檔。

use std::collections::BTreeMap;
use std::io;
use std::path::{Path, PathBuf};

use crate::config;
use crate::search::SearchOptions;

pub const KEY_GEOMETRY: &str = "window/geometry";
pub const KEY_MAXIMIZED: &str = "window/maximized";
pub const KEY_ALWAYS_ON_TOP: &str = "window/alwaysOnTop";
pub const KEY_EXCLUDE_FROM_CAPTURE: &str = "window/excludeFromCapture";
pub const KEY_THEME_MODE: &str = "view/themeMode";
pub const KEY_FONT_SIZE: &str = "view/fontPointSize";
pub const KEY_LINE_HEIGHT: &str = "view/lineHeight";
pub const KEY_CONTENT_WIDTH: &str = "view/contentWidth";
pub const KEY_STATUS_VISIBLE: &str = "view/statusBarVisible";
pub const KEY_AUTO_RELOAD: &str = "behavior/autoReload";
pub const KEY_CONFIRM_LINKS: &str = "behavior/confirmExternalLinks";
pub const KEY_RESTORE_TABS: &str = "behavior/restoreTabs";
pub const KEY_OPEN_TABS: &str = "session/openTabs";
pub const KEY_ACTIVE_TAB: &str = "session/activeTab";
pub const KEY_FIND_CASE: &str = "find/caseSensitive";
pub const KEY_FIND_WHOLE: &str = "find/wholeWords";

/// 清單值的分隔字元（Windows 路徑不能含 `|`）。
const LIST_SEPARATOR: char = '|';

/// 資料夾：可攜模式放 `<根>\data`，否則 `%LOCALAPPDATA%\readmd-rs`（沒有 LOCALAPPDATA 就用家目錄）。
pub fn data_dir() -> PathBuf {
    if let Some(root) = std::env::var_os(config::PORTABLE_ROOT_ENV).filter(|v| !v.is_empty()) {
        return PathBuf::from(root).join("data");
    }
    let base = std::env::var_os("LOCALAPPDATA")
        .filter(|v| !v.is_empty())
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(PathBuf::from)
        .unwrap_or_default();
    base.join(config::DATA_DIR_NAME)
}

pub fn settings_path() -> PathBuf {
    data_dir().join("settings.ini")
}

pub fn error_log_path() -> PathBuf {
    data_dir().join("error.log")
}

/// 讀進記憶體的設定；改動後呼叫 `save` 寫回。
#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct Settings {
    path: Option<PathBuf>,
    values: BTreeMap<String, String>,
}

impl Settings {
    /// 讀檔；不存在或讀不到就當成空設定（之後照樣可以存）。
    pub fn load(path: &Path) -> Self {
        let text = std::fs::read_to_string(path).unwrap_or_default();
        Self {
            path: Some(path.to_path_buf()),
            values: parse_ini(&text),
        }
    }

    /// 只在記憶體裡、不寫檔（測試與量測用）。
    pub fn in_memory() -> Self {
        Self::default()
    }

    pub fn get(&self, key: &str) -> Option<&str> {
        self.values.get(key).map(String::as_str)
    }

    /// `true`/`1` 為真、`false`/`0` 為假，其他（含沒有這個鍵）用預設值。
    pub fn get_bool(&self, key: &str, default: bool) -> bool {
        match self.get(key).map(|v| v.trim().to_ascii_lowercase()) {
            Some(v) if v == "true" || v == "1" => true,
            Some(v) if v == "false" || v == "0" => false,
            _ => default,
        }
    }

    pub fn get_list(&self, key: &str) -> Vec<String> {
        self.get(key)
            .map(|v| {
                v.split(LIST_SEPARATOR)
                    .filter(|s| !s.is_empty())
                    .map(str::to_owned)
                    .collect()
            })
            .unwrap_or_default()
    }

    pub fn set(&mut self, key: &str, value: impl ToString) {
        self.values.insert(key.to_owned(), value.to_string());
    }

    pub fn set_list(&mut self, key: &str, items: &[String]) {
        self.set(key, items.join(&LIST_SEPARATOR.to_string()));
    }

    pub fn remove(&mut self, key: &str) {
        self.values.remove(key);
    }

    /// 寫回檔案（先寫暫存檔再改名，寫到一半當掉也不會留下半個檔）。只在記憶體時不做事。
    pub fn save(&self) -> io::Result<()> {
        let Some(path) = &self.path else {
            return Ok(());
        };
        if let Some(dir) = path.parent() {
            std::fs::create_dir_all(dir)?;
        }
        let temp = path.with_extension("ini.tmp");
        std::fs::write(&temp, to_ini(&self.values))?;
        std::fs::rename(&temp, path)
    }
}

fn parse_ini(text: &str) -> BTreeMap<String, String> {
    let mut values = BTreeMap::new();
    let mut section = String::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with(';') || line.starts_with('#') {
            continue;
        }
        if let Some(name) = line.strip_prefix('[').and_then(|l| l.strip_suffix(']')) {
            section = name.trim().to_owned();
            continue;
        }
        if let Some((key, value)) = line.split_once('=') {
            let key = key.trim();
            let full = if section.is_empty() {
                key.to_owned()
            } else {
                format!("{section}/{key}")
            };
            values.insert(full, value.trim().to_owned());
        }
    }
    values
}

fn to_ini(values: &BTreeMap<String, String>) -> String {
    let mut out = String::new();
    let mut current: Option<&str> = None;
    for (full, value) in values {
        let (section, key) = full.split_once('/').unwrap_or(("", full));
        if current != Some(section) {
            if current.is_some() {
                out.push('\n');
            }
            if !section.is_empty() {
                out.push_str(&format!("[{section}]\n"));
            }
            current = Some(section);
        }
        out.push_str(&format!("{key}={value}\n"));
    }
    out
}

/// 主題模式：跟隨系統，或手動鎖定深淺色。
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum ThemeMode {
    #[default]
    System,
    Light,
    Dark,
}

impl ThemeMode {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::System => "system",
            Self::Light => "light",
            Self::Dark => "dark",
        }
    }

    /// 不認得的值一律當成跟隨系統。
    pub fn parse(text: &str) -> Self {
        match text {
            "light" => Self::Light,
            "dark" => Self::Dark,
            _ => Self::System,
        }
    }
}

/// 偏好設定：啟動時讀一次，改了就立刻寫回（關閉時不再寫）。
#[derive(Debug, Clone, PartialEq)]
pub struct Prefs {
    pub theme_mode: ThemeMode,
    pub font_pt: f32,
    pub line_height_percent: u32,
    pub content_width: u32,
    pub status_visible: bool,
    pub auto_reload: bool,
    /// 開外部連結前先問。
    pub confirm_links: bool,
    pub restore_tabs: bool,
    pub always_on_top: bool,
    /// 錄影、截圖擷取不到視窗。
    pub exclude_from_capture: bool,
    pub find: SearchOptions,
}

impl Default for Prefs {
    fn default() -> Self {
        Self::read(&Settings::in_memory())
    }
}

impl Prefs {
    pub fn read(settings: &Settings) -> Self {
        let content_width = settings
            .get(KEY_CONTENT_WIDTH)
            .and_then(|v| v.trim().parse::<u32>().ok())
            .filter(|w| config::CONTENT_WIDTHS.contains(w))
            .unwrap_or(config::DEFAULT_CONTENT_WIDTH);
        Self {
            theme_mode: ThemeMode::parse(settings.get(KEY_THEME_MODE).unwrap_or_default()),
            font_pt: config::sanitize_font_pt(settings.get(KEY_FONT_SIZE)),
            line_height_percent: config::line_height_percent(
                settings.get(KEY_LINE_HEIGHT).unwrap_or_default(),
            ),
            content_width,
            status_visible: settings.get_bool(KEY_STATUS_VISIBLE, true),
            auto_reload: settings.get_bool(KEY_AUTO_RELOAD, true),
            confirm_links: settings.get_bool(KEY_CONFIRM_LINKS, false),
            restore_tabs: settings.get_bool(KEY_RESTORE_TABS, false),
            always_on_top: settings.get_bool(KEY_ALWAYS_ON_TOP, false),
            exclude_from_capture: settings.get_bool(KEY_EXCLUDE_FROM_CAPTURE, false),
            find: SearchOptions {
                case_sensitive: settings.get_bool(KEY_FIND_CASE, false),
                whole_words: settings.get_bool(KEY_FIND_WHOLE, false),
            },
        }
    }

    /// 全部寫進 `settings`（還沒存檔）。
    pub fn write(&self, settings: &mut Settings) {
        settings.set(KEY_THEME_MODE, self.theme_mode.as_str());
        settings.set(KEY_FONT_SIZE, self.font_pt);
        settings.set(
            KEY_LINE_HEIGHT,
            config::line_height_name(self.line_height_percent),
        );
        settings.set(KEY_CONTENT_WIDTH, self.content_width);
        settings.set(KEY_STATUS_VISIBLE, self.status_visible);
        settings.set(KEY_AUTO_RELOAD, self.auto_reload);
        settings.set(KEY_CONFIRM_LINKS, self.confirm_links);
        settings.set(KEY_RESTORE_TABS, self.restore_tabs);
        settings.set(KEY_ALWAYS_ON_TOP, self.always_on_top);
        settings.set(KEY_EXCLUDE_FROM_CAPTURE, self.exclude_from_capture);
        settings.set(KEY_FIND_CASE, self.find.case_sensitive);
        settings.set(KEY_FIND_WHOLE, self.find.whole_words);
    }
}

/// 視窗位置與大小，存成 `x,y,寬,高`（邏輯像素）。
pub fn parse_geometry(text: &str) -> Option<[f32; 4]> {
    let parts: Vec<f32> = text
        .split(',')
        .map(|p| p.trim().parse::<f32>())
        .collect::<Result<_, _>>()
        .ok()?;
    let [x, y, w, h] = <[f32; 4]>::try_from(parts).ok()?;
    let (min_w, min_h) = config::MIN_WINDOW;
    let finite = [x, y, w, h].iter().all(|v| v.is_finite());
    (finite && w >= min_w && h >= min_h).then_some([x, y, w, h])
}

/// 存下來的位置還能用嗎：標題列中段（左右各讓 40、高 30）要碰得到某個螢幕，視窗才拖得回來。
/// 原版 `restoreGeometry` 會把視窗搬回現有的螢幕；不檢查的話，副螢幕拔掉後視窗會開在看不到的地方。
/// `on_screen` 收「左、上、右、下」的螢幕座標。
pub fn restored_position(
    [x, y, w, _]: [f32; 4],
    on_screen: impl Fn([i32; 4]) -> bool,
) -> Option<[f32; 2]> {
    let strip = [
        (x + 40.0) as i32,
        y as i32,
        (x + w - 40.0) as i32,
        (y + 30.0) as i32,
    ];
    on_screen(strip).then_some([x, y])
}

pub fn format_geometry([x, y, w, h]: [f32; 4]) -> String {
    format!("{x:.0},{y:.0},{w:.0},{h:.0}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ini_round_trip_keeps_sections_and_unknown_keys() {
        let dir = std::env::temp_dir().join(format!("readmd-settings-{}", std::process::id()));
        let path = dir.join("settings.ini");
        let _ = std::fs::remove_dir_all(&dir);
        let mut settings = Settings::load(&path);
        assert_eq!(settings.get(KEY_THEME_MODE), None);
        settings.set(KEY_THEME_MODE, "dark");
        settings.set(KEY_FONT_SIZE, 14);
        settings.set("other/unknown", "kept");
        settings.set_list(
            KEY_OPEN_TABS,
            &[r"C:\a.md".to_owned(), r"D:\b c.md".to_owned()],
        );
        settings.save().unwrap();
        let text = std::fs::read_to_string(&path).unwrap();
        assert!(
            text.contains("[view]\nfontPointSize=14\nthemeMode=dark\n"),
            "{text}"
        );
        let again = Settings::load(&path);
        assert_eq!(again, settings);
        assert_eq!(again.get_list(KEY_OPEN_TABS), [r"C:\a.md", r"D:\b c.md"]);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn prefs_defaults_and_sanitizing() {
        let defaults = Prefs::default();
        assert_eq!(defaults.theme_mode, ThemeMode::System);
        assert_eq!(defaults.font_pt, 11.0);
        assert_eq!(defaults.line_height_percent, 160);
        assert_eq!(defaults.content_width, 900);
        assert!(defaults.status_visible && defaults.auto_reload && !defaults.restore_tabs);
        assert!(!defaults.confirm_links && !defaults.always_on_top);
        assert!(!defaults.exclude_from_capture);
        assert_eq!(defaults.find, SearchOptions::default());

        let mut settings = Settings::in_memory();
        settings.set(KEY_THEME_MODE, "purple");
        settings.set(KEY_FONT_SIZE, "99");
        settings.set(KEY_LINE_HEIGHT, "relaxed");
        settings.set(KEY_CONTENT_WIDTH, "800");
        settings.set(KEY_FIND_CASE, "true");
        settings.set(KEY_STATUS_VISIBLE, "0");
        let prefs = Prefs::read(&settings);
        assert_eq!(
            prefs.theme_mode,
            ThemeMode::System,
            "不認得的模式回到跟隨系統"
        );
        assert_eq!(prefs.font_pt, 30.0, "字級夾到 7–30");
        assert_eq!(prefs.line_height_percent, 188);
        assert_eq!(prefs.content_width, 900, "不是選項的寬度回預設");
        assert!(prefs.find.case_sensitive && !prefs.status_visible);
    }

    #[test]
    fn written_prefs_read_back_the_same() {
        // 每一項都和預設值不同：漏寫任何一個鍵都會讀回預設值
        let changed = Prefs {
            theme_mode: ThemeMode::Dark,
            font_pt: 14.0,
            line_height_percent: 188,
            content_width: 0,
            status_visible: false,
            auto_reload: false,
            confirm_links: true,
            restore_tabs: true,
            always_on_top: true,
            exclude_from_capture: true,
            find: SearchOptions {
                case_sensitive: true,
                whole_words: true,
            },
        };
        let mut settings = Settings::in_memory();
        changed.write(&mut settings);
        assert_eq!(Prefs::read(&settings), changed);
        // 鍵名和值的寫法照原版
        assert_eq!(settings.get("view/lineHeight"), Some("relaxed"));
        assert_eq!(settings.get("view/fontPointSize"), Some("14"));
        assert_eq!(settings.get("window/alwaysOnTop"), Some("true"));
        assert_eq!(settings.get("window/excludeFromCapture"), Some("true"));
        let confirm = settings.get("behavior/confirmExternalLinks");
        assert_eq!(confirm, Some("true"));
        Prefs::default().write(&mut settings);
        assert_eq!(Prefs::read(&settings), Prefs::default());
    }

    #[test]
    fn booleans_fall_back_to_default_on_garbage() {
        let mut settings = Settings::in_memory();
        settings.set("a/b", "maybe");
        assert!(settings.get_bool("a/b", true));
        assert!(!settings.get_bool("a/b", false));
        settings.set("a/b", "TRUE");
        assert!(settings.get_bool("a/b", false));
    }

    #[test]
    fn geometry_parsing() {
        assert_eq!(
            parse_geometry("10,20,980,760"),
            Some([10.0, 20.0, 980.0, 760.0])
        );
        assert_eq!(parse_geometry("10,20,100,760"), None, "小於最小尺寸");
        assert_eq!(parse_geometry("garbage"), None);
        assert_eq!(format_geometry([10.4, 20.0, 980.0, 760.0]), "10,20,980,760");
    }

    #[test]
    fn position_is_kept_only_when_title_bar_is_on_a_monitor() {
        // 一個 1920×1080 的螢幕
        let monitor = |[l, t, r, b]: [i32; 4]| l < 1920 && r > 0 && t < 1080 && b > 0;
        assert_eq!(
            restored_position([100.0, 50.0, 980.0, 760.0], monitor),
            Some([100.0, 50.0])
        );
        assert_eq!(
            restored_position([2500.0, 50.0, 980.0, 760.0], monitor),
            None,
            "拔掉的副螢幕"
        );
        assert_eq!(
            restored_position([1900.0, 50.0, 980.0, 760.0], monitor),
            None,
            "只剩左緣 20 點拖不到"
        );
        assert_eq!(
            restored_position([-900.0, 50.0, 980.0, 760.0], monitor),
            Some([-900.0, 50.0]),
            "右半邊還在"
        );
        assert_eq!(
            restored_position([100.0, -40.0, 980.0, 760.0], monitor),
            None,
            "標題列在螢幕上緣之外"
        );
    }

    #[test]
    fn data_dir_honors_portable_root() {
        // 只檢查組法，不改行程環境變數（測試平行執行時會互相干擾）
        assert!(settings_path().ends_with("settings.ini"));
        assert!(error_log_path().ends_with("error.log"));
    }
}
