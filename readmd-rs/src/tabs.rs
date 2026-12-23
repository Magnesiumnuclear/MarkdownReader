//! 分頁的純規則（對應 `viewer.py` 的 close_tab_at、activate_tab_by_number、
//! reopen_closed_tab、open_paths 等）。分頁本身的內容由 `app.rs` 持有。

use std::path::{Component, Path, PathBuf};

use crate::config;

/// 路徑比對鍵：Windows 上不分大小寫、斜線統一（Python 的 `os.path.normcase`）。
pub fn normcase(path: &Path) -> String {
    path.to_string_lossy().replace('/', "\\").to_lowercase()
}

/// `os.path.abspath`：以目前工作目錄補成絕對路徑並去掉 `.`、`..`，不解捷徑、不改大小寫。
pub fn abspath(path: &Path) -> PathBuf {
    let joined = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()
            .map(|cwd| cwd.join(path))
            .unwrap_or_else(|_| path.to_path_buf())
    };
    normalize(&joined)
}

/// 只做字面上的正規化（`.`、`..`、斜線方向），不碰檔案系統。
pub fn normalize(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for component in path.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => {
                if !out.pop() {
                    out.push("..");
                }
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// 顯示名稱：檔名；檔名為空（例如 `C:\`）就用整個路徑。
pub fn display_name(path: &Path) -> String {
    match path.file_name() {
        Some(name) if !name.is_empty() => name.to_string_lossy().into_owned(),
        _ => path.to_string_lossy().into_owned(),
    }
}

/// 視窗標題：`{name} — Markdown 閱讀器`；沒有名稱（歡迎頁）就只有程式名稱。
pub fn window_title(name: Option<&str>) -> String {
    match name {
        Some(name) => format!("{name} — {}", config::APP_DISPLAY_NAME),
        None => config::APP_DISPLAY_NAME.to_owned(),
    }
}

/// 關掉第 `closed` 個分頁之後，作用中分頁的新索引。`remaining` 是關完剩下的分頁數（至少 1）。
///
/// 在左邊關 → 往左挪一格（還是同一頁）；關的就是作用中 → 右邊遞補，關的是最後一個就換成新的最後一個；
/// 在右邊關 → 不變。沒有「回到上一個用過的分頁」。
pub fn active_after_close(closed: usize, active: usize, remaining: usize) -> usize {
    let next = if closed < active {
        active - 1
    } else if closed == active {
        closed.min(remaining.saturating_sub(1))
    } else {
        active
    };
    next.min(remaining.saturating_sub(1))
}

/// Ctrl+1…8 跳到第 n 個（不存在就不動）；Ctrl+9 一律跳到最後一個。
pub fn tab_for_number(number: usize, count: usize) -> Option<usize> {
    if count == 0 {
        return None;
    }
    if number >= 9 {
        return Some(count - 1);
    }
    let target = number.checked_sub(1)?;
    (target < count).then_some(target)
}

/// Ctrl+Tab／Ctrl+Shift+Tab：循環切換；只有一個分頁時不動。
pub fn cycle(active: usize, count: usize, forward: bool) -> Option<usize> {
    if count <= 1 {
        return None;
    }
    Some(if forward {
        (active + 1) % count
    } else {
        (active + count - 1) % count
    })
}

/// 貼上的分頁在分頁列和標題上的名稱。
pub const PASTED_NAME: &str = "貼上的內容";

/// 貼上的分頁要關掉之前，要不要先問存檔（`_ask_save_pasted` 的前提）：
/// 只有貼上的、而且不是只有空白的才問。空白的新分頁、讀檔案的分頁、
/// 已經存成檔案的分頁都沒有東西會遺失。
pub fn needs_save(pasted: Option<&str>) -> bool {
    pasted.is_some_and(|text| !text.trim().is_empty())
}

/// 關視窗時接下來要問哪一個分頁（`closeEvent`）：由左到右，還沒存、也還沒回答過「不儲存」的第一個。
/// `tabs` 是每個分頁的（編號、要不要問）。
pub fn next_to_ask(tabs: impl IntoIterator<Item = (u64, bool)>, answered: &[u64]) -> Option<u64> {
    tabs.into_iter()
        .find(|(id, needs)| *needs && !answered.contains(id))
        .map(|(id, _)| id)
}

/// 貼上的內容存成檔案時寫什麼：換行一律是 `\n`，貼進來的 `\r\n` 不會變成兩個換行。
pub fn text_to_save(text: &str) -> String {
    text.replace("\r\n", "\n")
}

/// 關掉的分頁原本是什麼。
#[derive(Debug, Clone, PartialEq)]
pub enum Closed {
    File(PathBuf),
    /// 貼上的 Markdown 原文。選「不儲存」關掉之後，這是找回它的最後機會。
    Pasted(String),
}

impl Closed {
    /// 空白的新分頁沒有東西可還原，不記。貼上之後存成檔案才關的分頁，記的是路徑。
    pub fn of(path: Option<&Path>, pasted: Option<&str>) -> Option<Self> {
        match (path, pasted) {
            (Some(path), _) => Some(Self::File(path.to_path_buf())),
            (None, Some(text)) => Some(Self::Pasted(text.to_owned())),
            (None, None) => None,
        }
    }
}

/// 最近關閉的分頁（每個視窗一份，不寫進設定）。
#[derive(Debug, Clone, PartialEq)]
pub struct ClosedTab {
    pub what: Closed,
    /// 關閉時的捲動比例（0–1）。
    pub scroll: f32,
    /// 關閉前在第幾個位置。
    pub index: usize,
}

#[derive(Debug, Default)]
pub struct ClosedTabs {
    stack: Vec<ClosedTab>,
}

impl ClosedTabs {
    /// 記一筆；超過 10 筆刪最舊的。
    pub fn remember(&mut self, entry: ClosedTab) {
        self.stack.push(entry);
        if self.stack.len() > config::MAX_CLOSED_TABS {
            self.stack.remove(0);
        }
    }

    /// 拿出最近關的一筆，連同要插回去的位置（原位置，超過現有分頁數就放最後）。
    pub fn reopen(&mut self, tab_count: usize) -> Option<(ClosedTab, usize)> {
        let entry = self.stack.pop()?;
        let at = entry.index.min(tab_count);
        Some((entry, at))
    }

    pub fn len(&self) -> usize {
        self.stack.len()
    }

    pub fn is_empty(&self) -> bool {
        self.stack.is_empty()
    }
}

/// 一次開多個檔案時，每個檔案要怎麼處理。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum OpenStep {
    /// 已經開著：切過去（只有整批第一個、且要求啟用時才會出現）。
    Activate(usize),
    /// 立刻載入並切過去。
    OpenNow(PathBuf),
    /// 建一個延後載入的分頁（切過去才讀檔）。
    AddDeferred(PathBuf),
}

/// `open_paths`：空字串略過、轉絕對路徑、同批以 normcase 去重（保留第一次出現的順序與寫法）；
/// 已開著的檔案不重開，只有整批第一個且 `activate_first` 才切過去；
/// 新檔案只有整批第一個且 `activate_first` 才立刻載入，其餘都是延後分頁。
pub fn plan_open(
    paths: &[PathBuf],
    open_tabs: &[Option<PathBuf>],
    activate_first: bool,
) -> Vec<OpenStep> {
    let mut seen = std::collections::HashSet::new();
    let mut steps = Vec::new();
    let mut first = true;
    for raw in paths {
        if raw.as_os_str().is_empty() {
            continue;
        }
        let path = abspath(raw);
        if !seen.insert(normcase(&path)) {
            continue;
        }
        let key = normcase(&path);
        let existing = open_tabs
            .iter()
            .position(|p| p.as_deref().is_some_and(|p| normcase(p) == key));
        match existing {
            Some(index) if first && activate_first => steps.push(OpenStep::Activate(index)),
            Some(_) => {}
            None if first && activate_first => steps.push(OpenStep::OpenNow(path)),
            None => steps.push(OpenStep::AddDeferred(path)),
        }
        first = false;
    }
    steps
}

/// 記住的捲動位置。
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Spot {
    /// 占可捲動範圍的比例（0–1）：視窗寬度、字級變了之後大致還在同一段。
    Ratio(f32),
    /// 離頂端幾點。文件還沒排完時不知道全長，比例會不準，只能記這個。
    Offset(f32),
}

impl Spot {
    /// `settled`：文件排完了，`maximum` 是真正的長度。
    pub fn new(value: f32, maximum: f32, settled: bool) -> Self {
        if settled {
            Self::Ratio(scroll_ratio(value, maximum))
        } else {
            Self::Offset(value)
        }
    }

    pub fn resolve(self, maximum: f32) -> f32 {
        match self {
            Self::Ratio(ratio) => ratio * maximum,
            Self::Offset(value) => value.min(maximum),
        }
    }
}

/// 點連結之前在哪裡。
#[derive(Debug, Clone, PartialEq)]
pub struct Visit {
    pub path: PathBuf,
    pub spot: Spot,
}

/// 「返回」要回去的地方（每個視窗一份，不寫進設定）。
///
/// 原版有這顆按鈕但永遠是灰的：連結一律開成新分頁，它的紀錄卻是每個分頁各記各的，新分頁的紀錄都是空的。
#[derive(Debug, Default)]
pub struct Visits {
    stack: Vec<Visit>,
}

impl Visits {
    /// 記一筆；太多時刪最舊的。
    pub fn push(&mut self, visit: Visit) {
        self.stack.push(visit);
        if self.stack.len() > config::MAX_VISITS {
            self.stack.remove(0);
        }
    }

    /// 拿出最近一個「不是現在這裡」的地方。途中的（錨點不存在、已經自己捲回去的）直接丟掉，
    /// 按一次才會真的移動。
    pub fn back(&mut self, is_here: impl Fn(&Visit) -> bool) -> Option<Visit> {
        while let Some(visit) = self.stack.pop() {
            if !is_here(&visit) {
                return Some(visit);
            }
        }
        None
    }

    pub fn is_empty(&self) -> bool {
        self.stack.is_empty()
    }
}

/// 捲動比例：`value / maximum`，`maximum` 為 0 時是 0。
pub fn scroll_ratio(value: f32, maximum: f32) -> f32 {
    if maximum <= 0.0 {
        0.0
    } else {
        (value / maximum).clamp(0.0, 1.0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn closing_tab_moves_focus_by_index_rules() {
        // 原標籤：關閉分頁後焦點（左邊關往左挪、關作用中由右邊遞補、關最後一個換成新的最後一個）
        assert_eq!(active_after_close(0, 2, 3), 1, "在左邊關，還是同一頁");
        assert_eq!(active_after_close(1, 1, 3), 1, "關作用中，右邊遞補");
        assert_eq!(
            active_after_close(3, 3, 3),
            2,
            "關最後一個，換成新的最後一個"
        );
        assert_eq!(active_after_close(3, 1, 3), 1, "在右邊關，不變");
    }

    #[test]
    fn ctrl_number_jumps() {
        // 原標籤：Ctrl+9 永遠跳到最後一個；Ctrl+N 超過分頁數時不動
        assert_eq!(tab_for_number(9, 3), Some(2));
        assert_eq!(tab_for_number(9, 12), Some(11));
        assert_eq!(tab_for_number(2, 3), Some(1));
        assert_eq!(tab_for_number(5, 3), None);
        assert_eq!(tab_for_number(1, 0), None);
    }

    #[test]
    fn ctrl_tab_cycles_and_single_tab_does_nothing() {
        assert_eq!(cycle(2, 3, true), Some(0));
        assert_eq!(cycle(0, 3, false), Some(2));
        assert_eq!(cycle(0, 1, true), None);
    }

    #[test]
    fn closed_stack_keeps_ten_and_reinserts_at_clamped_index() {
        // 原標籤：最近關閉最多 10 筆（刪最舊）；重開插回原位置，超過就放最後
        let mut closed = ClosedTabs::default();
        for i in 0..12 {
            closed.remember(ClosedTab {
                what: Closed::File(PathBuf::from(format!("{i}.md"))),
                scroll: 0.0,
                index: i,
            });
        }
        assert_eq!(closed.len(), 10);
        let (entry, at) = closed.reopen(3).unwrap();
        assert_eq!(entry.what, Closed::File(PathBuf::from("11.md")));
        assert_eq!(at, 3);
        let (entry, at) = closed.reopen(30).unwrap();
        assert_eq!((entry.index, at), (10, 10));
        let mut empty = ClosedTabs::default();
        assert!(empty.reopen(1).is_none());
    }

    #[test]
    fn closed_stack_remembers_files_and_pasted_text_but_not_blank_tabs() {
        let file = Path::new("a.md");
        assert_eq!(
            Closed::of(Some(file), None),
            Some(Closed::File(file.into()))
        );
        assert_eq!(
            Closed::of(None, Some("# 貼上")),
            Some(Closed::Pasted("# 貼上".to_owned()))
        );
        assert_eq!(Closed::of(None, None), None, "空白的新分頁");
        // 貼上之後存成檔案：記路徑，重開時讀檔
        assert_eq!(
            Closed::of(Some(file), Some("舊的原文")),
            Some(Closed::File(file.into()))
        );
    }

    #[test]
    fn only_pasted_tabs_with_something_in_them_ask_before_closing() {
        assert!(needs_save(Some("# 標題")));
        assert!(!needs_save(Some(" \n\t\u{3000}")), "只有空白");
        assert!(!needs_save(None), "讀檔案的分頁、空白的新分頁");
        // 關視窗：由左到右一個一個問，回答過「不儲存」的不再問
        let tabs = [(1, false), (2, true), (3, true)];
        assert_eq!(next_to_ask(tabs, &[]), Some(2));
        assert_eq!(next_to_ask(tabs, &[2]), Some(3));
        assert_eq!(next_to_ask(tabs, &[2, 3]), None);
        assert_eq!(next_to_ask([(1, false)], &[]), None);
        assert_eq!(text_to_save("a\r\nb\nc\r\n"), "a\nb\nc\n");
    }

    #[test]
    fn spots_survive_a_changed_layout_or_an_unfinished_one() {
        let finished = Spot::new(300.0, 1000.0, true);
        assert_eq!(finished.resolve(1000.0), 300.0);
        assert_eq!(finished.resolve(2000.0), 600.0, "變長了就照比例");
        // 還沒排完：當時的長度不算數，之後排完了還是回到同一點
        let early = Spot::new(300.0, 1000.0, false);
        assert_eq!(early.resolve(50_000.0), 300.0);
        assert_eq!(early.resolve(200.0), 200.0, "變短了就到底");
    }

    #[test]
    fn going_back_skips_places_that_are_already_here() {
        let at = |name: &str, y: f32| Visit {
            path: PathBuf::from(name),
            spot: Spot::Offset(y),
        };
        let mut visits = Visits::default();
        assert!(visits.is_empty() && visits.back(|_| false).is_none());
        for visit in [at("a.md", 0.0), at("a.md", 80.0), at("a.md", 80.0)] {
            visits.push(visit);
        }
        let here = |v: &Visit| *v == at("a.md", 80.0);
        assert_eq!(visits.back(here), Some(at("a.md", 0.0)));
        assert!(visits.is_empty());
        for i in 0..config::MAX_VISITS + 5 {
            visits.push(at("a.md", i as f32));
        }
        let mut count = 0;
        let mut last = None;
        while let Some(visit) = visits.back(|_| false) {
            count += 1;
            last = Some(visit);
        }
        assert_eq!((count, last), (config::MAX_VISITS, Some(at("a.md", 5.0))));
    }

    #[test]
    fn open_paths_dedupes_and_defers() {
        // 原標籤：一次開多個檔案：第一個立刻開、其餘延後；同批重複與已開著的不重開
        let a = PathBuf::from(r"C:\docs\a.md");
        let b = PathBuf::from(r"C:\docs\b.md");
        let open = vec![Some(PathBuf::from(r"c:\DOCS\B.md")), None];
        let steps = plan_open(
            &[
                a.clone(),
                PathBuf::new(),
                b.clone(),
                PathBuf::from("C:/docs/A.md"),
            ],
            &open,
            true,
        );
        assert_eq!(steps, vec![OpenStep::OpenNow(a.clone())]);
        // 第一個已開著：切過去，後面的新檔延後
        let steps = plan_open(&[b.clone(), a.clone()], &open, true);
        assert_eq!(
            steps,
            vec![OpenStep::Activate(0), OpenStep::AddDeferred(a.clone())]
        );
        // 不啟用：全部延後，已開著的略過
        let steps = plan_open(&[a.clone(), b], &open, false);
        assert_eq!(steps, vec![OpenStep::AddDeferred(a)]);
    }

    #[test]
    fn names_and_titles() {
        assert_eq!(display_name(Path::new(r"C:\x\README.md")), "README.md");
        assert_eq!(display_name(Path::new("C:\\")), "C:\\");
        assert_eq!(window_title(Some("a.md")), "a.md — Markdown 閱讀器");
        assert_eq!(window_title(None), "Markdown 閱讀器");
    }

    #[test]
    fn abspath_normalizes_dots() {
        assert_eq!(
            normalize(Path::new(r"C:\a\.\b\..\c.md")),
            PathBuf::from(r"C:\a\c.md")
        );
        assert!(abspath(Path::new("x.md")).is_absolute());
        assert_eq!(normcase(Path::new("C:/Docs/A.md")), r"c:\docs\a.md");
    }

    #[test]
    fn scroll_ratio_handles_zero_maximum() {
        assert_eq!(scroll_ratio(5.0, 0.0), 0.0);
        assert_eq!(scroll_ratio(50.0, 200.0), 0.25);
    }
}
