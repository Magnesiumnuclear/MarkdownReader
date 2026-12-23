//! 把分頁拖到別的視窗、或拖出去變成新視窗時的規則（對應 `tab_bar.py` 的拖曳手勢與
//! `window_manager.py` 的命中測試）。這裡只有判斷：座標一律是螢幕上的實體像素，
//! 游標底下疊了哪些視窗由 `win32` 問出來再交進來。
//!
//! 在分頁列內左右拖曳重排沒有做（見 PORTING.md），所以放開在自己的分頁列上一律不動作。

/// 離開分頁列四周多少點才算拖出去。太小會誤觸，太大拖不出去。
pub const TEAR_OFF_MARGIN: f32 = 48.0;

/// 拆出來的新視窗，左上角在游標左邊多少點。
const NEW_WINDOW_LEFT_OF_CURSOR: f32 = 120.0;
/// 新視窗至少要有多寬、多高留在螢幕的工作區裡。
const NEW_WINDOW_KEEP: (f32, f32) = (240.0, 120.0);

/// 螢幕上的矩形（實體像素；右、下不含）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ScreenRect {
    pub left: i32,
    pub top: i32,
    pub right: i32,
    pub bottom: i32,
}

impl ScreenRect {
    pub fn contains(&self, (x, y): (i32, i32)) -> bool {
        self.left <= x && x < self.right && self.top <= y && y < self.bottom
    }

    /// 左右各放寬 `dx`、上下各放寬 `dy`。
    pub fn grown(&self, dx: i32, dy: i32) -> Self {
        Self {
            left: self.left - dx,
            top: self.top - dy,
            right: self.right + dx,
            bottom: self.bottom + dy,
        }
    }
}

/// 游標相對「來源視窗的分頁列」在哪裡。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Zone {
    /// 在分頁列上。
    OnBar,
    /// 離開了分頁列，但還在四周的容忍帶內：手滑幾個像素不該噴出新視窗，只允許合併。
    NearBar,
    /// 真的拖出去了。
    Away,
}

/// 四周都要算：只看上下的話，兩個視窗並排、分頁列同高時，橫著拖到隔壁永遠不算離開。
pub fn zone(bar: ScreenRect, margin: i32, point: (i32, i32)) -> Zone {
    if bar.contains(point) {
        Zone::OnBar
    } else if bar.grown(margin, margin).contains(point) {
        Zone::NearBar
    } else {
        Zone::Away
    }
}

/// 現在放開會發生什麼（縮影下面的徽章寫的就是這個，和放開時真的做的事用同一個判斷）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Intent {
    Nothing,
    Merge,
    Detach,
}

impl Intent {
    pub fn label(self) -> &'static str {
        match self {
            Self::Nothing => "無動作",
            Self::Merge => "合併",
            Self::Detach => "拆分為新視窗",
        }
    }
}

/// `tab_count`：來源視窗現在有幾個分頁。只有一個分頁時拖到空白處等於搬整個視窗，不拆。
pub fn intent(zone: Zone, has_target: bool, tab_count: usize) -> Intent {
    match zone {
        Zone::OnBar => Intent::Nothing,
        _ if has_target => Intent::Merge,
        Zone::Away if tab_count > 1 => Intent::Detach,
        _ => Intent::Nothing,
    }
}

/// 一個看得到的閱讀器視窗在螢幕上的樣子。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WindowShape {
    pub id: u64,
    /// 整個視窗。
    pub frame: ScreenRect,
    /// 分頁列。
    pub bar: ScreenRect,
    /// 各個分頁中線的 x，由左到右。
    pub tab_centers: Vec<i32>,
}

impl WindowShape {
    /// 點落在放置區（分頁列上下各放寬 `margin`）就回傳要插在第幾個分頁之前；最後面是分頁數。
    pub fn drop_index(&self, point: (i32, i32), margin: i32) -> Option<usize> {
        self.bar.grown(0, margin).contains(point).then(|| {
            self.tab_centers
                .iter()
                .position(|center| point.0 < *center)
                .unwrap_or(self.tab_centers.len())
        })
    }
}

/// 游標底下疊著的一層視窗。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Layer {
    /// 自家的閱讀器視窗。
    Own(u64),
    /// 別的程式的視窗（桌面也算）。
    Foreign,
}

/// 要合併進去的地方。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Target {
    pub window: u64,
    pub index: usize,
    /// 蓋在目標上面、被看穿的自家視窗（由上而下）。有的話要先把目標疊上來，使用者才看得到落點。
    pub above: Vec<u64>,
}

/// 游標下有沒有別的視窗可以合併進去（`drop_target_info_at`）。
///
/// `stack`：游標底下由上而下的視窗，碰到別的程式的視窗就以 `Foreign` 收尾。
/// `windows`：所有看得到、沒有最小化的閱讀器視窗，最後用過的排最前面。
///
/// 由上而下，先命中先贏：
/// - 來源視窗的放置區含點 → 沒有目標（那是它自己的分頁列）。
/// - 自家視窗的本體 → 看穿，繼續往下。一個視窗蓋住另一個視窗的分頁列時不必先挪開。
/// - 別的自家視窗的放置區含點 → 目標。
/// - 別的程式的視窗夾在中間 → 沒有目標：那條分頁列是真的看不到。
/// - 最上面就是別的程式的視窗 → 只接受落在目標外框之外的點。放置區比外框高出一小圈，
///   那一圈落在桌面或別的視窗上，分頁列本身看得到；點在外框內卻被別的程式蓋住的不算。
/// - 問不出堆疊 → 只看各視窗的位置。
pub fn drop_target(
    stack: &[Layer],
    windows: &[WindowShape],
    source: u64,
    point: (i32, i32),
    margin: i32,
) -> Option<Target> {
    match stack.first() {
        None => scan(windows, source, point, margin, false),
        Some(Layer::Foreign) => scan(windows, source, point, margin, true),
        Some(Layer::Own(_)) => {
            let mut above = Vec::new();
            for layer in stack {
                let Layer::Own(id) = *layer else {
                    return None;
                };
                let Some(window) = windows.iter().find(|w| w.id == id) else {
                    continue;
                };
                let index = window.drop_index(point, margin);
                if id == source {
                    if index.is_some() {
                        return None;
                    }
                } else if let Some(index) = index {
                    return Some(Target {
                        window: id,
                        index,
                        above,
                    });
                }
                above.push(id);
            }
            None
        }
    }
}

fn scan(
    windows: &[WindowShape],
    source: u64,
    point: (i32, i32),
    margin: i32,
    outside_frame_only: bool,
) -> Option<Target> {
    windows
        .iter()
        .filter(|w| w.id != source && !(outside_frame_only && w.frame.contains(point)))
        .find_map(|w| {
            w.drop_index(point, margin).map(|index| Target {
                window: w.id,
                index,
                above: Vec::new(),
            })
        })
}

/// 目標被蓋住時光是疊上來夠不夠：蓋住它的若有釘選在最上層的視窗，目標要暫時也釘上去才看得到。
pub fn needs_pin(target_pinned: bool, mut above_pinned: impl Iterator<Item = bool>) -> bool {
    !target_pinned && above_pinned.any(|pinned| pinned)
}

/// 拆出來的新視窗左上角放哪裡（`create_window(near=)`）：讓游標落在新視窗的分頁列附近，
/// 並夾在游標所在那個螢幕的工作區 `work` 裡。`tab_height` 是點，`scale` 是每點幾個像素。
pub fn new_window_origin(
    cursor: (i32, i32),
    work: ScreenRect,
    tab_height: f32,
    scale: f32,
) -> (i32, i32) {
    let px = |points: f32| (points * scale).round() as i32;
    let x = (cursor.0 - px(NEW_WINDOW_LEFT_OF_CURSOR))
        .min(work.right - px(NEW_WINDOW_KEEP.0))
        .max(work.left);
    let y = (cursor.1 - px(tab_height))
        .min(work.bottom - px(NEW_WINDOW_KEEP.1))
        .max(work.top);
    (x, y)
}

/// 縮影的左上角：按下時抓的那一點一直在游標底下。抓的點夾在縮影裡面，
/// 不然分頁寬度在按下之後變過的話，縮影會整個偏到游標外面。
pub fn ghost_origin(cursor: (i32, i32), grab: (i32, i32), size: (i32, i32)) -> (i32, i32) {
    let inside = |value: i32, length: i32| value.clamp(0, (length - 1).max(0));
    (
        cursor.0 - inside(grab.0, size.0),
        cursor.1 - inside(grab.1, size.1),
    )
}

/// 縮影的不透明度（0–255）。要合併時讓路：縮影就蓋在游標底下，
/// 不淡一點的話目標分頁列上的插入指示線會被整個蓋掉。
pub fn ghost_alpha(intent: Intent) -> u8 {
    match intent {
        Intent::Merge => 115, // 0.45
        _ => 230,             // 0.9
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const MARGIN: i32 = 48;

    fn rect(left: i32, top: i32, right: i32, bottom: i32) -> ScreenRect {
        ScreenRect {
            left,
            top,
            right,
            bottom,
        }
    }

    /// 寬 600、高 400 的視窗，分頁列在頂端往下 36 的地方、高 34，三個分頁各寬 100。
    fn window(id: u64, left: i32, top: i32) -> WindowShape {
        WindowShape {
            id,
            frame: rect(left, top, left + 600, top + 400),
            bar: rect(left, top + 36, left + 600, top + 70),
            tab_centers: vec![left + 50, left + 150, left + 250],
        }
    }

    #[test]
    fn zones_count_all_four_sides() {
        let bar = rect(100, 100, 700, 134);
        assert_eq!(zone(bar, MARGIN, (100, 100)), Zone::OnBar);
        assert_eq!(zone(bar, MARGIN, (699, 133)), Zone::OnBar);
        assert_eq!(zone(bar, MARGIN, (700, 110)), Zone::NearBar, "右緣不含");
        assert_eq!(zone(bar, MARGIN, (400, 134)), Zone::NearBar, "下緣不含");
        // 橫著拖出去也算離開
        assert_eq!(zone(bar, MARGIN, (747, 110)), Zone::NearBar);
        assert_eq!(zone(bar, MARGIN, (748, 110)), Zone::Away);
        assert_eq!(zone(bar, MARGIN, (52, 110)), Zone::NearBar);
        assert_eq!(zone(bar, MARGIN, (51, 110)), Zone::Away);
        assert_eq!(zone(bar, MARGIN, (400, 52)), Zone::NearBar);
        assert_eq!(zone(bar, MARGIN, (400, 51)), Zone::Away);
        assert_eq!(zone(bar, MARGIN, (400, 181)), Zone::NearBar);
        assert_eq!(zone(bar, MARGIN, (400, 182)), Zone::Away);
    }

    #[test]
    fn intent_follows_the_release_rules() {
        // 放開在自己的分頁列上：不動作（就算游標下剛好算得出目標）
        assert_eq!(intent(Zone::OnBar, true, 3), Intent::Nothing);
        // 容忍帶內只允許合併
        assert_eq!(intent(Zone::NearBar, true, 3), Intent::Merge);
        assert_eq!(intent(Zone::NearBar, false, 3), Intent::Nothing);
        // 拖出去：有目標就合併，沒有就拆分
        assert_eq!(intent(Zone::Away, true, 3), Intent::Merge);
        assert_eq!(intent(Zone::Away, false, 3), Intent::Detach);
        assert_eq!(intent(Zone::Away, false, 2), Intent::Detach);
        // 只有一個分頁：拖到空白處不拆，但還是可以合併進別的視窗
        assert_eq!(intent(Zone::Away, false, 1), Intent::Nothing);
        assert_eq!(intent(Zone::Away, true, 1), Intent::Merge);
        assert_eq!(Intent::Detach.label(), "拆分為新視窗");
        assert_eq!(Intent::Merge.label(), "合併");
        assert_eq!(Intent::Nothing.label(), "無動作");
    }

    #[test]
    fn drop_index_is_the_gap_under_the_cursor() {
        let w = window(1, 0, 0);
        let at = |x| w.drop_index((x, 50), MARGIN);
        assert_eq!(at(0), Some(0));
        assert_eq!(at(49), Some(0));
        assert_eq!(at(50), Some(1), "過了第一個分頁的中線");
        assert_eq!(at(149), Some(1));
        assert_eq!(at(150), Some(2));
        assert_eq!(at(250), Some(3));
        assert_eq!(at(599), Some(3), "分頁右邊的空白：放最後");
        assert_eq!(at(600), None, "左右不放寬");
        assert_eq!(at(-1), None);
        // 上下各放寬一個容忍帶
        assert_eq!(w.drop_index((10, 36 - 48), MARGIN), Some(0));
        assert_eq!(w.drop_index((10, 36 - 49), MARGIN), None);
        assert_eq!(w.drop_index((10, 70 + 47), MARGIN), Some(0));
        assert_eq!(w.drop_index((10, 70 + 48), MARGIN), None);
        let empty = WindowShape {
            tab_centers: vec![],
            ..w
        };
        assert_eq!(empty.drop_index((10, 50), MARGIN), Some(0));
    }

    #[test]
    fn target_is_the_topmost_bar_under_the_cursor() {
        let source = window(1, 0, 0);
        let other = window(2, 1000, 0);
        let windows = [source.clone(), other.clone()];
        let point = (1160, 50);
        let hit = drop_target(&[Layer::Own(2)], &windows, 1, point, MARGIN);
        let target = Target {
            window: 2,
            index: 2,
            above: vec![],
        };
        assert_eq!(hit, Some(target));
        // 游標在別的視窗的內文上：不是放置區
        let body = (1160, 300);
        assert_eq!(
            drop_target(&[Layer::Own(2)], &windows, 1, body, MARGIN),
            None
        );
        // 自己的分頁列（含上下的容忍帶）永遠不是目標
        let own = (160, 90);
        assert_eq!(
            drop_target(&[Layer::Own(1)], &windows, 1, own, MARGIN),
            None
        );
    }

    #[test]
    fn own_windows_are_seen_through_but_foreign_ones_block() {
        // 來源視窗的內文蓋住了目標的分頁列
        let source = window(1, 0, 0);
        let target = window(2, 100, 200);
        let third = window(3, 50, 100);
        let windows = [source, target, third];
        let point = (300, 250);
        let through_source =
            drop_target(&[Layer::Own(1), Layer::Own(2)], &windows, 1, point, MARGIN);
        assert_eq!(
            through_source,
            Some(Target {
                window: 2,
                index: 2,
                above: vec![1]
            })
        );
        // 第三個自家視窗的內文也看穿，而且都記下來（由上而下）
        let through_two = drop_target(
            &[Layer::Own(3), Layer::Own(1), Layer::Own(2)],
            &windows,
            1,
            point,
            MARGIN,
        );
        assert_eq!(through_two.map(|t| t.above), Some(vec![3, 1]));
        // 別的程式的視窗夾在中間：那條分頁列看不到，不併
        let blocked = [Layer::Own(1), Layer::Foreign, Layer::Own(2)];
        assert_eq!(drop_target(&blocked, &windows, 1, point, MARGIN), None);
        // 先碰到的放置區贏：第三個視窗的分頁列在這一點的話就是它
        let on_third = (300, 150);
        let first = drop_target(
            &[Layer::Own(1), Layer::Own(3), Layer::Own(2)],
            &windows,
            1,
            on_third,
            MARGIN,
        );
        assert_eq!(first.map(|t| t.window), Some(3));
        // 來源的放置區在上面：停在那裡，不往下找
        let on_source = (300, 60);
        let stop = drop_target(
            &[Layer::Own(1), Layer::Own(3)],
            &windows,
            1,
            on_source,
            MARGIN,
        );
        assert_eq!(stop, None);
        // 堆疊裡有不在清單上的視窗（最小化了）：略過，不算遮住
        let minimized = [Layer::Own(9), Layer::Own(2)];
        let hit = drop_target(&minimized, &windows, 1, point, MARGIN);
        assert_eq!(hit.map(|t| (t.window, t.above)), Some((2, vec![])));
    }

    #[test]
    fn under_a_foreign_window_only_the_rim_above_the_frame_counts() {
        let windows = [window(1, 0, 0), window(2, 1000, 200)];
        // 放置區比外框高 48 − 36 = 12 個像素：那一圈落在桌面上，分頁列看得到
        let rim = (1100, 195);
        let hit = drop_target(&[Layer::Foreign], &windows, 1, rim, MARGIN);
        assert_eq!(hit.map(|t| (t.window, t.index)), Some((2, 1)));
        // 外框內的點卻要靠這條退路：分頁列被別的程式蓋著
        let covered = (1100, 240);
        assert_eq!(
            drop_target(&[Layer::Foreign], &windows, 1, covered, MARGIN),
            None
        );
        // 問不出堆疊：只看位置，外框內也算；來源自己不算
        let hit = drop_target(&[], &windows, 1, covered, MARGIN);
        assert_eq!(hit.map(|t| t.window), Some(2));
        assert_eq!(drop_target(&[], &windows, 2, covered, MARGIN), None);
        // 兩個視窗的放置區都含點時，排前面的（最後用過的）贏
        let overlapping = [window(3, 1000, 200), window(2, 1000, 200)];
        let hit = drop_target(&[], &overlapping, 1, covered, MARGIN);
        assert_eq!(hit.map(|t| t.window), Some(3));
    }

    #[test]
    fn pinning_is_only_needed_under_a_pinned_window() {
        assert!(needs_pin(false, [false, true].into_iter()));
        assert!(!needs_pin(false, [false, false].into_iter()));
        assert!(!needs_pin(false, std::iter::empty()));
        assert!(!needs_pin(true, [true].into_iter()), "目標自己已經釘著");
    }

    #[test]
    fn new_window_lands_under_the_cursor_inside_the_work_area() {
        let work = rect(0, 0, 1920, 1040);
        // 游標落在新視窗的分頁列附近
        assert_eq!(new_window_origin((800, 500), work, 34.0, 1.0), (680, 466));
        // 縮放 150%：位移跟著放大
        assert_eq!(new_window_origin((800, 500), work, 34.0, 1.5), (620, 449));
        // 靠近邊緣時夾住，至少留一塊在工作區裡
        assert_eq!(new_window_origin((50, 10), work, 34.0, 1.0), (0, 0));
        assert_eq!(
            new_window_origin((1900, 1030), work, 34.0, 1.0),
            (1680, 920)
        );
        // 主螢幕左邊的螢幕：座標是負的，不能夾到 (0, 0)
        let left = rect(-1920, 0, 0, 1040);
        assert_eq!(
            new_window_origin((-1000, 300), left, 34.0, 1.0),
            (-1120, 266)
        );
        assert_eq!(new_window_origin((-1915, 5), left, 34.0, 1.0), (-1920, 0));
    }

    #[test]
    fn ghost_keeps_the_grabbed_point_under_the_cursor() {
        assert_eq!(ghost_origin((500, 300), (40, 12), (150, 34)), (460, 288));
        // 抓的點超出縮影：夾在裡面
        assert_eq!(ghost_origin((500, 300), (200, 50), (150, 34)), (351, 267));
        assert_eq!(ghost_origin((500, 300), (-5, -5), (150, 34)), (500, 300));
        assert_eq!(ghost_origin((500, 300), (3, 3), (0, 0)), (500, 300));
        assert!(ghost_alpha(Intent::Merge) < ghost_alpha(Intent::Detach));
        assert_eq!(ghost_alpha(Intent::Nothing), ghost_alpha(Intent::Detach));
    }
}
