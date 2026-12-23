//! 標題列的圖示和破圖圖示：照原版 `assets/icons/*.svg` 的座標（16×16 的格子）用線條畫，隨主題換色。
//! 程式圖示是固定配色的點陣圖（`tools/gen_app_icon.py` 從原版的 SVG 產生）。

use std::f32::consts::{PI, TAU};

use eframe::egui::{
    Color32, ColorImage, IconData, Painter, Pos2, Rect, Shape, Stroke, Vec2, pos2, vec2,
};

/// 圖示的邊長（`ICON_PIXEL_SIZE`）。
pub const ICON_SIZE: f32 = 16.0;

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
    for (points, width, closed) in lines(icon) {
        let points: Vec<Pos2> = points
            .into_iter()
            .map(|p| rect.min + p.to_vec2() * scale)
            .collect();
        let stroke = Stroke::new(width * scale, color);
        painter.add(if closed {
            Shape::closed_line(points, stroke)
        } else {
            Shape::line(points, stroke)
        });
    }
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

    const ALL: [Icon; 9] = [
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
