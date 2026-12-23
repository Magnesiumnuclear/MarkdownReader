//! 標題列的圖示和破圖圖示：照原版 `assets/icons/*.svg` 的座標（16×16 的格子）用線條畫，隨主題換色。
//! 程式圖示是固定配色的點陣圖（`tools/gen_app_icon.py` 從原版的 SVG 產生）。

use std::f32::consts::{PI, TAU};

use eframe::egui::{
    Color32, ColorImage, IconData, Painter, Pos2, Rect, Shape, Stroke, Vec2, pos2, vec2,
};

/// 圖示的邊長（`ICON_PIXEL_SIZE`）。
pub const ICON_SIZE: f32 = 16.0;
/// 不能按的按鈕，圖示淡到這個程度。
pub const DISABLED_OPACITY: f32 = 0.4;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Icon {
    Open,
    Search,
    /// 月亮：點下去會變深色。
    ThemeDark,
    /// 太陽：點下去會變淺色。
    ThemeLight,
    Minimize,
    Maximize,
    Restore,
    Close,
    Back,
    Settings,
    PinOff,
    PinOn,
    CaptureVisible,
    CaptureHidden,
    Minus,
    Plus,
    ImageBroken,
}

/// 一筆線條：點（16×16 座標）、線寬、頭尾相接嗎。
type Line = (Vec<Pos2>, f32, bool);

/// 把圖示畫在 `center` 為中心的 16×16 範圍。
pub fn paint(painter: &Painter, center: Pos2, icon: Icon, color: Color32) {
    paint_in(
        painter,
        Rect::from_center_size(center, Vec2::splat(ICON_SIZE)),
        icon,
        color,
    );
}

/// 把圖示放大（或縮小）到 `rect`（正方形）。
pub fn paint_in(painter: &Painter, rect: Rect, icon: Icon, color: Color32) {
    let scale = rect.width() / ICON_SIZE;
    let place = |points: Vec<Pos2>| -> Vec<Pos2> {
        points
            .into_iter()
            .map(|p| rect.min + p.to_vec2() * scale)
            .collect()
    };
    for piece in fills(icon) {
        painter.add(Shape::convex_polygon(place(piece), color, Stroke::NONE));
    }
    for (points, width, closed) in lines(icon) {
        let points = place(points);
        let stroke = Stroke::new(width * scale, color);
        painter.add(if closed {
            Shape::closed_line(points, stroke)
        } else {
            Shape::line(points, stroke)
        });
    }
}

/// 要填滿的部分，拆成凸多邊形（繪圖只會填凸的）。相鄰的塊要重疊，接縫才不會透出底色。
fn fills(icon: Icon) -> Vec<Vec<Pos2>> {
    match icon {
        // 釘頭：上緣的橫條、往下變寬的頸部、底座
        Icon::PinOn => vec![
            Path::at(6.1, 2.2)
                .to(9.9, 2.2)
                .arc(9.9, 3.2, 0.5, false, true)
                .to(6.1, 3.2)
                .arc(6.1, 2.2, 0.5, false, true)
                .0,
            Path::at(6.6, 3.2)
                .to(6.667, 2.7)
                .to(9.333, 2.7)
                .to(9.95, 7.3)
                .to(9.95, 8.3)
                .to(6.05, 8.3)
                .to(6.05, 7.3)
                .0,
            Path::at(6.05, 7.3)
                .to(9.95, 7.3)
                .to(11.7, 8.85)
                .arc(11.35, 9.75, 0.5, false, true)
                .to(4.65, 9.75)
                .arc(4.3, 8.85, 0.5, false, true)
                .0,
        ],
        _ => Vec::new(),
    }
}

/// 釘頭的外框。
fn pin_head() -> Vec<Pos2> {
    // M6.1 2.2 h3.8 a0.5 0.5 0 0 1 0 1 h-0.5 l0.55 4.1 1.75 1.55 a0.5 0.5 0 0 1-0.35 0.9 H4.65
    // a0.5 0.5 0 0 1-0.35-0.9 L6.05 7.3 6.6 3.2 h-0.5 a0.5 0.5 0 0 1 0-1 z
    Path::at(6.1, 2.2)
        .to(9.9, 2.2)
        .arc(9.9, 3.2, 0.5, false, true)
        .to(9.4, 3.2)
        .to(9.95, 7.3)
        .to(11.7, 8.85)
        .arc(11.35, 9.75, 0.5, false, true)
        .to(4.65, 9.75)
        .arc(4.3, 8.85, 0.5, false, true)
        .to(6.05, 7.3)
        .to(6.6, 3.2)
        .to(6.1, 3.2)
        .arc(6.1, 2.2, 0.5, false, true)
        .0
}

fn lines(icon: Icon) -> Vec<Line> {
    let open = |points: &[(f32, f32)], width| {
        (
            points.iter().map(|&(x, y)| pos2(x, y)).collect(),
            width,
            false,
        )
    };
    match icon {
        Icon::Open => vec![
            // M2 12.2 V4 a1 1 0 0 1 1-1 h3.2 l1.4 1.6 H13 a1 1 0 0 1 1 1 v1.2
            (
                Path::at(2.0, 12.2)
                    .to(2.0, 4.0)
                    .arc(3.0, 3.0, 1.0, false, true)
                    .to(6.2, 3.0)
                    .to(7.6, 4.6)
                    .to(13.0, 4.6)
                    .arc(14.0, 5.6, 1.0, false, true)
                    .to(14.0, 6.8)
                    .0,
                1.2,
                false,
            ),
            // M2 12.2 L3.9 7.4 a1 1 0 0 1 .95-.65 H14.2 a0.6 0.6 0 0 1 .56.82 L13 12.5 a1 1 0 0 1-.95.7 H3 a1 1 0 0 1-1-1 z
            (
                Path::at(2.0, 12.2)
                    .to(3.9, 7.4)
                    .arc(4.85, 6.75, 1.0, false, true)
                    .to(14.2, 6.75)
                    .arc(14.76, 7.57, 0.6, false, true)
                    .to(13.0, 12.5)
                    .arc(12.05, 13.2, 1.0, false, true)
                    .to(3.0, 13.2)
                    .arc(2.0, 12.2, 1.0, false, true)
                    .0,
                1.2,
                true,
            ),
        ],
        Icon::Search => vec![
            (circle(7.0, 7.0, 4.2), 1.3, true),
            open(&[(10.2, 10.2), (13.6, 13.6)], 1.3),
        ],
        // M13.1 10.2 A5.6 5.6 0 0 1 5.8 2.9 A5.9 5.9 0 1 0 13.1 10.2 z
        Icon::ThemeDark => vec![(
            Path::at(13.1, 10.2)
                .arc(5.8, 2.9, 5.6, false, true)
                .arc(13.1, 10.2, 5.9, true, false)
                .0,
            1.2,
            true,
        )],
        Icon::ThemeLight => {
            let mut all = vec![(circle(8.0, 8.0, 3.1), 1.2, true)];
            let rays = [
                [(8.0, 1.2), (8.0, 2.9)],
                [(8.0, 13.1), (8.0, 14.8)],
                [(1.2, 8.0), (2.9, 8.0)],
                [(13.1, 8.0), (14.8, 8.0)],
                [(3.2, 3.2), (4.4, 4.4)],
                [(11.6, 11.6), (12.8, 12.8)],
                [(12.8, 3.2), (11.6, 4.4)],
                [(4.4, 11.6), (3.2, 12.8)],
            ];
            all.extend(rays.iter().map(|ray| open(ray, 1.2)));
            all
        }
        Icon::Minimize => vec![open(&[(3.0, 8.0), (13.0, 8.0)], 1.2)],
        Icon::Maximize => vec![(rounded_rect(3.6, 3.6, 8.8, 8.8, 1.0), 1.2, true)],
        Icon::Restore => vec![
            // M5.6 5.6 V4.4 a1 1 0 0 1 1-1 h5 a1 1 0 0 1 1 1 v5 a1 1 0 0 1-1 1 h-1.2
            (
                Path::at(5.6, 5.6)
                    .to(5.6, 4.4)
                    .arc(6.6, 3.4, 1.0, false, true)
                    .to(11.6, 3.4)
                    .arc(12.6, 4.4, 1.0, false, true)
                    .to(12.6, 9.4)
                    .arc(11.6, 10.4, 1.0, false, true)
                    .to(10.4, 10.4)
                    .0,
                1.2,
                false,
            ),
            (rounded_rect(3.2, 5.8, 7.0, 7.0, 1.0), 1.2, true),
        ],
        Icon::Close => vec![
            open(&[(4.0, 4.0), (12.0, 12.0)], 1.3),
            open(&[(12.0, 4.0), (4.0, 12.0)], 1.3),
        ],
        Icon::Back => vec![
            open(&[(12.5, 8.0), (4.0, 8.0)], 1.3),
            open(&[(7.5, 4.5), (4.0, 8.0), (7.5, 11.5)], 1.3),
        ],
        Icon::Settings => {
            // 八個齒：每一組是齒頂的兩個角和齒根的兩端，齒根之間是半徑 4.9 的圓弧
            let teeth = [
                [(6.55, 3.15), (6.85, 1.4), (9.15, 1.4), (9.45, 3.15)],
                [(10.75, 3.9), (12.3, 3.05), (13.1, 3.85), (12.25, 5.4)],
                [(13.0, 6.7), (14.75, 7.0), (14.75, 8.15), (13.0, 8.45)],
                [(12.25, 9.75), (13.1, 11.3), (12.3, 12.1), (10.75, 11.25)],
                [(9.45, 12.0), (9.15, 13.75), (6.85, 13.75), (6.55, 12.0)],
                [(5.25, 11.25), (3.7, 12.1), (2.9, 11.3), (3.75, 9.75)],
                [(3.0, 8.45), (1.25, 8.15), (1.25, 7.0), (3.0, 6.7)],
                [(3.75, 5.4), (2.9, 3.85), (3.7, 3.05), (5.25, 3.9)],
            ];
            let (x, y) = teeth[0][0];
            let mut gear = Path::at(x, y);
            for (i, tooth) in teeth.iter().enumerate() {
                if i > 0 {
                    gear = gear.arc(tooth[0].0, tooth[0].1, 4.9, false, true);
                }
                for &(x, y) in &tooth[1..] {
                    gear = gear.to(x, y);
                }
            }
            vec![
                (circle(8.0, 8.0, 2.3), 1.2, true),
                (gear.arc(x, y, 4.9, false, true).0, 1.1, true),
            ]
        }
        Icon::PinOff => vec![
            (pin_head(), 1.1, true),
            open(&[(8.0, 9.9), (8.0, 14.0)], 1.1),
        ],
        Icon::PinOn => vec![
            (pin_head(), 1.1, true),
            open(&[(8.0, 9.9), (8.0, 14.0)], 1.3),
        ],
        Icon::CaptureVisible | Icon::CaptureHidden => {
            let mut all = vec![
                (rounded_rect(1.6, 4.4, 9.0, 7.2, 1.3), 1.1, true),
                (
                    Path::at(10.6, 7.1)
                        .to(14.4, 5.2)
                        .to(14.4, 10.8)
                        .to(10.6, 8.9)
                        .0,
                    1.1,
                    true,
                ),
            ];
            if icon == Icon::CaptureHidden {
                all.push(open(&[(1.8, 1.8), (14.2, 14.2)], 1.5));
            }
            all
        }
        Icon::Minus => vec![open(&[(3.5, 8.0), (12.5, 8.0)], 1.4)],
        Icon::Plus => vec![
            open(&[(8.0, 3.5), (8.0, 12.5)], 1.4),
            open(&[(3.5, 8.0), (12.5, 8.0)], 1.4),
        ],
        Icon::ImageBroken => vec![
            (rounded_rect(2.2, 2.2, 11.6, 11.6, 1.2), 1.3, true),
            open(&[(6.1, 6.1), (9.9, 9.9)], 1.3),
            open(&[(9.9, 6.1), (6.1, 9.9)], 1.3),
        ],
    }
}

/// 照 SVG 路徑一段一段接下去的折線（圓弧拆成短線段）。
struct Path(Vec<Pos2>);

impl Path {
    fn at(x: f32, y: f32) -> Self {
        Self(vec![pos2(x, y)])
    }

    fn to(mut self, x: f32, y: f32) -> Self {
        self.0.push(pos2(x, y));
        self
    }

    /// SVG 的 `A r r 0 large sweep x y`（只有正圓）。
    fn arc(mut self, x: f32, y: f32, r: f32, large: bool, sweep: bool) -> Self {
        let (from, to) = (self.0[self.0.len() - 1], pos2(x, y));
        let half = (to - from) / 2.0;
        // 兩點的距離超過直徑時，SVG 規定把半徑放大到剛好
        let r = r.max(half.length());
        let rise =
            (r * r - half.length_sq()).max(0.0).sqrt() * if large == sweep { -1.0 } else { 1.0 };
        let center = from + half - half.rot90().normalized() * rise;
        let (start, end) = ((from - center).angle(), (to - center).angle());
        let mut turn = end - start;
        if sweep && turn < 0.0 {
            turn += TAU;
        } else if !sweep && turn > 0.0 {
            turn -= TAU;
        }
        let steps = (turn.abs() / (PI / 12.0)).ceil().max(1.0) as usize;
        self.0.extend((1..steps).map(|i| {
            let angle = start + turn * i as f32 / steps as f32;
            center + vec2(angle.cos(), angle.sin()) * r
        }));
        self.0.push(to);
        self
    }
}

fn circle(cx: f32, cy: f32, r: f32) -> Vec<Pos2> {
    (0..32)
        .map(|i| (TAU * i as f32 / 32.0).sin_cos())
        .map(|(sin, cos)| pos2(cx + r * cos, cy + r * sin))
        .collect()
}

/// 圓角矩形的外框（從左上角圓弧開始，順時針）。
pub fn rounded_rect(x: f32, y: f32, w: f32, h: f32, r: f32) -> Vec<Pos2> {
    Path::at(x, y + r)
        .arc(x + r, y, r, false, true)
        .to(x + w - r, y)
        .arc(x + w, y + r, r, false, true)
        .to(x + w, y + h - r)
        .arc(x + w - r, y + h, r, false, true)
        .to(x + r, y + h)
        .arc(x, y + h - r, r, false, true)
        .0
}

static APP_PNG: &[u8] = include_bytes!("icons/app.png");

fn app_rgba() -> image::RgbaImage {
    image::load_from_memory(APP_PNG)
        .map(|i| i.to_rgba8())
        .unwrap_or_default()
}

/// 視窗（工作列、Alt+Tab）的圖示。
pub fn window_icon() -> IconData {
    let image = app_rgba();
    IconData {
        width: image.width(),
        height: image.height(),
        rgba: image.into_raw(),
    }
}

/// 標題列左邊的程式圖示，縮到 `side` 個裝置像素（自己縮比貼圖取樣清楚）。
pub fn app_image(side: u32) -> ColorImage {
    let side = side.max(1);
    let small = image::imageops::resize(
        &app_rgba(),
        side,
        side,
        image::imageops::FilterType::Lanczos3,
    );
    ColorImage::from_rgba_unmultiplied([side as usize; 2], small.as_raw())
}

/// 標題列圖示要畫的範圍：以 `rect` 左上角對齊裝置像素，免得貼圖被重新取樣。
pub fn snap(rect: Rect, pixels_per_point: f32) -> Rect {
    let min = (rect.min.to_vec2() * pixels_per_point).round() / pixels_per_point;
    Rect::from_min_size(min.to_pos2(), rect.size())
}

#[cfg(test)]
mod tests {
    use super::*;

    const ALL: [Icon; 17] = [
        Icon::Back,
        Icon::Settings,
        Icon::PinOff,
        Icon::PinOn,
        Icon::CaptureVisible,
        Icon::CaptureHidden,
        Icon::Minus,
        Icon::Plus,
        Icon::ImageBroken,
        Icon::Open,
        Icon::Search,
        Icon::ThemeDark,
        Icon::ThemeLight,
        Icon::Minimize,
        Icon::Maximize,
        Icon::Restore,
        Icon::Close,
    ];

    /// 含線寬的外框。
    fn bounds(icon: Icon) -> Rect {
        let mut rect = Rect::NOTHING;
        for (points, width, _) in lines(icon) {
            for p in points {
                rect = rect.union(Rect::from_center_size(p, vec2(width, width)));
            }
        }
        rect
    }

    #[test]
    fn icons_stay_inside_their_box() {
        let page = Rect::from_min_size(Pos2::ZERO, vec2(ICON_SIZE, ICON_SIZE));
        for icon in ALL {
            assert!(
                page.contains_rect(bounds(icon)),
                "{icon:?} {:?}",
                bounds(icon)
            );
        }
    }

    #[test]
    fn filled_pieces_are_convex_and_cover_the_outline() {
        let pieces = fills(Icon::PinOn);
        for piece in &pieces {
            let count = piece.len();
            for i in 0..count {
                let [a, b, c] = [0, 1, 2].map(|step| piece[(i + step) % count]);
                let (ab, bc) = (b - a, c - b);
                let turn = ab.x * bc.y - ab.y * bc.x;
                assert!(turn >= -1e-3, "{b:?} 往內凹：{piece:?}");
            }
        }
        // 外框裡面每一點都有填到：拿外框和填色各自判斷，結果要一樣
        let inside = |polygon: &[Pos2], p: Pos2| {
            let mut odd = false;
            for i in 0..polygon.len() {
                let (a, b) = (polygon[i], polygon[(i + 1) % polygon.len()]);
                if (a.y > p.y) != (b.y > p.y) && p.x < a.x + (p.y - a.y) / (b.y - a.y) * (b.x - a.x)
                {
                    odd = !odd;
                }
            }
            odd
        };
        let head = pin_head();
        for step in 0..64 * 64 {
            let p = pos2((step % 64) as f32 + 0.5, (step / 64) as f32 + 0.5) / 4.0;
            let filled = pieces.iter().any(|piece| inside(piece, p));
            assert_eq!(filled, inside(&head, p), "{p:?}");
        }
        assert!(ALL.iter().all(|&i| i == Icon::PinOn || fills(i).is_empty()));
    }

    #[test]
    fn gear_teeth_stick_out_and_valleys_curve_outwards() {
        let gear = &lines(Icon::Settings)[1].0;
        // 圓弧的圓心都在 (8, 7.575)：外框的點不是在半徑 4.9 附近（齒根），就是更外面（齒頂）
        let center = pos2(8.0, 7.575);
        for p in gear {
            let r = p.distance(center);
            assert!((4.5..7.0).contains(&r), "{p:?} 半徑 {r}");
        }
    }

    #[test]
    fn arcs_turn_the_right_way() {
        // 圓角矩形：左上角的弧往外凸（中點靠近角落），不是往內凹
        let corner = Path::at(0.0, 1.0).arc(1.0, 0.0, 1.0, false, true).0;
        for p in &corner[1..corner.len() - 1] {
            assert!(
                ((*p - pos2(1.0, 1.0)).length() - 1.0).abs() < 1e-3,
                "圓心要在 (1, 1)：{p:?}"
            );
            assert!(p.x + p.y < 1.0, "要在兩端連線的外側：{p:?}");
        }
        // 月亮：大弧從左邊和下面繞過去（圓心 (7.2, 8.8) 附近、半徑 5.9）
        let moon = bounds(Icon::ThemeDark);
        assert!(moon.left() < 2.5 && moon.bottom() > 13.5, "{moon:?}");
        let inner = Path::at(13.1, 10.2).arc(5.8, 2.9, 5.6, false, true).0;
        let middle = inner[inner.len() / 2];
        assert!(
            middle.x < 8.0 && middle.y > 8.0,
            "內側的弧往左下凹：{middle:?}"
        );
    }

    #[test]
    fn app_icon_is_readable_and_scales() {
        let icon = window_icon();
        assert_eq!((icon.width, icon.height), (64, 64));
        let small = app_image(24);
        assert_eq!(small.resolution(), [24, 24]);
        // 角落透明、中間不透明
        assert_eq!(small.pixels()[0].a(), 0);
        assert_eq!(small.pixels()[12 * 24 + 12].a(), 255);
    }

    #[test]
    fn snapping_aligns_to_device_pixels() {
        let rect = snap(Rect::from_min_size(pos2(8.0, 12.3), vec2(16.0, 16.0)), 1.5);
        assert_eq!(rect.min, pos2(8.0, 12.0), "12.3 × 1.5 = 18.45 → 18 → 12");
        assert_eq!(rect.size(), vec2(16.0, 16.0));
    }
}
