//! 字型（比照原版 zh_TW 介面的字型堆疊）：微軟正黑體 → Segoe UI；粗體用兩者的粗體檔；
//! 等寬 Cascadia Code（沒有就 Cascadia Mono）→ Consolas，缺字（中文）時和原版一樣落到新細明體。
//! 符號（↩、✕、↑ 這類）落到 Segoe UI Symbol，最後才是 egui 內建字型。字型檔用記憶體對映，不整個讀進來。

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, LazyLock, Mutex, OnceLock};

use eframe::egui::epaint::text::Blob;
use eframe::egui::{FontData, FontDefinitions, FontFamily};
use skrifa::instance::{LocationRef, Size};
use skrifa::outline::{DrawSettings, OutlinePen};
use skrifa::raw::TableProvider;
use skrifa::raw::tables::os2::SelectionFlags;
use skrifa::{FontRef, MetadataProvider};

use crate::layout::BOLD;

/// 一個字型：照順序找第一個存在的檔案；TTC 檔要指定是裡面第幾個字型。
#[derive(PartialEq)]
struct Face {
    files: &'static [&'static str],
    index: u32,
    /// 斜體時每往上一個單位往右移多少。
    slant: f32,
    /// 細空格（U+2009）的寬度，以 em 為單位，照原版實際用的字型。egui 不看字形，一律當成半個半形空白。
    thin_space: f32,
}

/// 原版的內文用 Segoe UI 的細空格。
const THIN: f32 = 0.2;
/// 原版的程式碼用 Consolas 的，和其他字一樣寬。
const MONO_THIN: f32 = 0.55;

/// Windows 替沒有斜體檔的字型模擬斜體時傾斜的量（拿原版的字形寬度算出來的，每個字都一樣）。
const SIMULATED: f32 = 0.3397;
/// 等寬字型有自己的斜體，字形不同、傾得也少；這裡只有正體的檔案，用原版實測的凸出量換算，小寫字母會多算一點（15px 時不到 1px）。
const MONO_ITALIC: f32 = 0.11;

const UI: Face = Face {
    files: &["segoeui.ttf"],
    index: 0,
    slant: SIMULATED,
    thin_space: THIN,
};
const CJK: Face = Face {
    files: &["msjh.ttc"],
    index: 0,
    slant: SIMULATED,
    thin_space: THIN,
};
const UI_BOLD: Face = Face {
    files: &["segoeuib.ttf"],
    index: 0,
    slant: SIMULATED,
    thin_space: THIN,
};
const CJK_BOLD: Face = Face {
    files: &["msjhbd.ttc"],
    index: 0,
    slant: SIMULATED,
    thin_space: THIN,
};
const MONO: Face = Face {
    files: &["CascadiaCode.ttf", "CascadiaMono.ttf", "consola.ttf"],
    index: 0,
    slant: MONO_ITALIC,
    thin_space: MONO_THIN,
};
/// 原版等寬字型清單的第二個：Cascadia Code 沒有的字先找它（em 空格這一組）。
const MONO_SECOND: Face = Face {
    files: &["consola.ttf"],
    index: 0,
    slant: MONO_ITALIC,
    thin_space: MONO_THIN,
};
/// 原版的等寬字型沒有中文字，Qt 會落到新細明體（mingliu.ttc 裡的第 2 個字型 PMingLiU）。
const MONO_CJK: Face = Face {
    files: &["mingliu.ttc"],
    index: 1,
    slant: SIMULATED,
    thin_space: THIN,
};
const SYMBOL: Face = Face {
    files: &["seguisym.ttf"],
    index: 0,
    slant: SIMULATED,
    thin_space: THIN,
};
const ALL: [&Face; 8] = [
    &UI,
    &CJK,
    &UI_BOLD,
    &CJK_BOLD,
    &MONO,
    &MONO_SECOND,
    &MONO_CJK,
    &SYMBOL,
];

/// 每個字型家族依序找字的字型（後面還有 egui 內建的）。
const PROPORTIONAL_CHAIN: &[&Face] = &[&CJK, &UI, &SYMBOL];
const BOLD_CHAIN: &[&Face] = &[&CJK_BOLD, &UI_BOLD, &CJK, &UI, &SYMBOL];
const MONOSPACE_CHAIN: &[&Face] = &[&MONO, &MONO_SECOND, &MONO_CJK, &CJK, &SYMBOL];

fn fonts_dir() -> PathBuf {
    let windows =
        std::env::var_os("WINDIR").map_or_else(|| PathBuf::from(r"C:\Windows"), PathBuf::from);
    windows.join("Fonts")
}

/// 找到第一個存在的檔案，對映進來。
fn load(dir: &Path, face: &Face) -> Option<(String, Blob)> {
    face.files.iter().find_map(|name| {
        let blob = crate::win32::map_file(&dir.join(name))?;
        Some(((*name).to_owned(), blob))
    })
}

/// 找得到的字型檔（記憶體對映）。
static LOADED: LazyLock<Vec<(&Face, String, Blob)>> = LazyLock::new(|| {
    let dir = fonts_dir();
    ALL.iter()
        .filter_map(|&face| {
            let (name, blob) = load(&dir, face)?;
            Some((face, name, blob))
        })
        .collect()
});

fn loaded(face: &Face) -> Option<&'static (&'static Face, String, Blob)> {
    LOADED.iter().find(|(known, ..)| *known == face)
}

pub fn definitions() -> FontDefinitions {
    let mut defs = FontDefinitions::default();
    for (face, name, blob) in LOADED.iter() {
        let mut data = FontData::from_blob(Arc::clone(blob), face.index);
        if let Some(space) = space_width((**blob).as_ref(), face.index) {
            data.tweak.thin_space_width = face.thin_space / space;
        }
        defs.font_data.insert(name.clone(), Arc::new(data));
    }
    let mut chain = |family: FontFamily, faces: &[&Face], built_in: &FontFamily| {
        let ours = faces
            .iter()
            .filter_map(|face| Some(loaded(face)?.1.clone()));
        let rest = defs.families.get(built_in).cloned().unwrap_or_default();
        defs.families.insert(family, ours.chain(rest).collect());
    };
    chain(
        FontFamily::Name(BOLD.into()),
        BOLD_CHAIN,
        &FontFamily::Proportional,
    );
    chain(
        FontFamily::Proportional,
        PROPORTIONAL_CHAIN,
        &FontFamily::Proportional,
    );
    chain(
        FontFamily::Monospace,
        MONOSPACE_CHAIN,
        &FontFamily::Monospace,
    );
    defs
}

/// 半形空白的寬度，以 em 為單位。
fn space_width(data: &[u8], index: u32) -> Option<f32> {
    let font = FontRef::from_index(data, index).ok()?;
    let (size, location) = (Size::unscaled(), LocationRef::default());
    let em = f32::from(font.metrics(size, location).units_per_em);
    let glyph = font.charmap().map(' ')?;
    let width = font.glyph_metrics(size, location).advance_width(glyph)? / em;
    (width > 0.0).then_some(width)
}

// ---------------------------------------------------------------- 字形往右凸出的量

/// 一個字的筆畫超出自己的寬度、往右凸出多少（以 em 為單位；沒有凸出是 0）。
/// 原版（Qt）判斷一行放不放得下時會算進行尾那個字凸出的部分，斜體特別明顯。
pub fn overhang(family: &FontFamily, c: char, italic: bool) -> f32 {
    /// 鍵是（字型家族, 字, 斜體）。
    type Known = HashMap<(usize, char, bool), f32>;
    /// 讀外框要幾微秒，同樣的字算一次就好。
    static KNOWN: LazyLock<Mutex<Known>> = LazyLock::new(Mutex::default);
    let (number, chain) = chain_of(family);
    let key = (number, c, italic);
    if let Some(&known) = KNOWN.lock().ok().as_ref().and_then(|known| known.get(&key)) {
        return known;
    }
    let value = chain
        .iter()
        .find_map(|face| {
            let (_, _, blob) = loaded(face)?;
            glyph_overhang(
                (**blob).as_ref(),
                face.index,
                c,
                if italic { face.slant } else { 0.0 },
            )
        })
        .unwrap_or(0.0);
    if let Ok(mut known) = KNOWN.lock() {
        known.insert(key, value);
    }
    value
}

/// 家族裡第一個字型宣告的最大凸出量（`hhea` 表，以 em 為單位）。原版（Qt）只有離行寬不到這麼多時才看字凸出多少，
/// 而宣告的值不一定蓋得住每個字（模擬的斜體就沒算在內）。
pub fn declared_overhang(family: &FontFamily) -> f32 {
    static KNOWN: [OnceLock<f32>; 3] = [const { OnceLock::new() }; 3];
    let (number, chain) = chain_of(family);
    *KNOWN[number].get_or_init(|| {
        let first = chain.iter().find_map(|face| {
            let (_, _, blob) = loaded(face)?;
            let font = FontRef::from_index((**blob).as_ref(), face.index).ok()?;
            let em = f32::from(font.head().ok()?.units_per_em()).max(1.0);
            Some(-f32::from(font.hhea().ok()?.min_right_side_bearing().to_i16()) / em)
        });
        first.unwrap_or(0.0).max(0.0)
    })
}

/// 這個家族的編號和依序找字的字型。
fn chain_of(family: &FontFamily) -> (usize, &'static [&'static Face]) {
    match family {
        FontFamily::Proportional => (0, PROPORTIONAL_CHAIN),
        FontFamily::Monospace => (1, MONOSPACE_CHAIN),
        FontFamily::Name(_) => (2, BOLD_CHAIN),
    }
}

/// 字型裡沒有這個字就回 `None`。
fn glyph_overhang(data: &[u8], index: u32, c: char, slant: f32) -> Option<f32> {
    let font = FontRef::from_index(data, index).ok()?;
    let glyph = font.charmap().map(c).filter(|glyph| glyph.to_u32() != 0)?;
    let (size, location) = (Size::unscaled(), LocationRef::default());
    let em = f32::from(font.metrics(size, location).units_per_em).max(1.0);
    let advance = font.glyph_metrics(size, location).advance_width(glyph)?;
    let mut corner = TopRight {
        at: (0.0, 0.0),
        x: f32::MIN,
        y: f32::MIN,
    };
    font.outline_glyphs()
        .get(glyph)?
        .draw(DrawSettings::unhinted(size, location), &mut corner)
        .ok()?;
    Some(((corner.x + slant * corner.y - advance) / em).max(0.0))
}

/// 沿著外框走，記下外框的右緣和頂端。Windows 量模擬斜體的字時傾斜的是這個方框，不是筆畫本身。
/// 曲線取幾個點就夠準。
struct TopRight {
    at: (f32, f32),
    x: f32,
    y: f32,
}

impl TopRight {
    fn visit(&mut self, x: f32, y: f32) {
        self.x = self.x.max(x);
        self.y = self.y.max(y);
    }

    /// 貝茲曲線：`points` 是控制點和終點。
    fn curve<const N: usize>(&mut self, points: [(f32, f32); N]) {
        const STEPS: u8 = 8;
        let from = self.at;
        for step in 1..=STEPS {
            let t = f32::from(step) / f32::from(STEPS);
            // 反覆在相鄰兩點之間內插，直到剩一點
            let mut row: Vec<(f32, f32)> = std::iter::once(from).chain(points).collect();
            while row.len() > 1 {
                row = row
                    .windows(2)
                    .map(|p| {
                        (
                            p[0].0 + (p[1].0 - p[0].0) * t,
                            p[0].1 + (p[1].1 - p[0].1) * t,
                        )
                    })
                    .collect();
            }
            self.visit(row[0].0, row[0].1);
        }
        self.at = points[N - 1];
    }
}

impl OutlinePen for TopRight {
    fn move_to(&mut self, x: f32, y: f32) {
        self.at = (x, y);
        self.visit(x, y);
    }

    fn line_to(&mut self, x: f32, y: f32) {
        self.move_to(x, y);
    }

    fn quad_to(&mut self, cx: f32, cy: f32, x: f32, y: f32) {
        self.curve([(cx, cy), (x, y)]);
    }

    fn curve_to(&mut self, ax: f32, ay: f32, bx: f32, by: f32, x: f32, y: f32) {
        self.curve([(ax, ay), (bx, by), (x, y)]);
    }

    fn close(&mut self) {}
}

// ---------------------------------------------------------------- 垂直度量

/// 字型的垂直度量，以 em 為單位（descent 取正值）。
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct VerticalMetrics {
    pub ascent: f32,
    pub descent: f32,
    pub gap: f32,
}

impl VerticalMetrics {
    fn height(&self) -> f32 {
        self.ascent + self.descent + self.gap
    }
}

/// 讀字型檔的垂直度量。規則和 egui 相同：OS/2 設了 USE_TYPO_METRICS 就用
/// typo 值，否則用 hhea。`index` 是 TTC 檔裡第幾個字型，單一字型檔給 0。
pub fn vertical_metrics(data: &[u8], index: u32) -> Option<VerticalMetrics> {
    let u16_at = |at: usize| {
        data.get(at..at + 2)
            .map(|b| u16::from_be_bytes([b[0], b[1]]))
    };
    let u32_at = |at: usize| {
        data.get(at..at + 4)
            .map(|b| u32::from_be_bytes([b[0], b[1], b[2], b[3]]))
    };
    let i16_at = |at: usize| u16_at(at).map(u16::cast_signed);
    let start = if data.get(..4) == Some(b"ttcf") {
        if index >= u32_at(8)? {
            return None;
        }
        u32_at(12 + 4 * index as usize)? as usize
    } else {
        0
    };
    let count = usize::from(u16_at(start + 4)?);
    let table = |tag: &[u8; 4]| -> Option<usize> {
        (0..count).find_map(|i| {
            let record = start + 12 + 16 * i;
            if data.get(record..record + 4)? == tag {
                u32_at(record + 8).map(|at| at as usize)
            } else {
                None
            }
        })
    };
    let units_per_em = f32::from(u16_at(table(b"head")? + 18)?);
    if units_per_em <= 0.0 {
        return None;
    }
    let hhea = table(b"hhea")?;
    let (mut ascent, mut descent, mut gap) =
        (i16_at(hhea + 4)?, i16_at(hhea + 6)?, i16_at(hhea + 8)?);
    if let Some(os2) = table(b"OS/2") {
        const USE_TYPO_METRICS: u16 = 1 << 7;
        if u16_at(os2 + 62).is_some_and(|selection| selection & USE_TYPO_METRICS != 0) {
            (ascent, descent, gap) = (i16_at(os2 + 68)?, i16_at(os2 + 70)?, i16_at(os2 + 72)?);
        }
    }
    Some(VerticalMetrics {
        ascent: f32::from(ascent) / units_per_em,
        descent: -f32::from(descent) / units_per_em,
        gap: f32::from(gap) / units_per_em,
    })
}

/// 原版（Windows）用的度量：沒設 USE_TYPO_METRICS 的字型用 OS/2 的 win 值，行距是 `own`（egui 的值）比它多出來的部分。
/// 用到的字型裡只有 Consolas 和 egui 的不同。
fn windows_metrics(data: &[u8], index: u32, own: VerticalMetrics) -> Option<VerticalMetrics> {
    let font = FontRef::from_index(data, index).ok()?;
    let os2 = font.os2().ok()?;
    if os2
        .fs_selection()
        .contains(SelectionFlags::USE_TYPO_METRICS)
    {
        return Some(own);
    }
    let em = f32::from(font.head().ok()?.units_per_em());
    let ascent = f32::from(os2.us_win_ascent()) / em;
    let descent = f32::from(os2.us_win_descent()) / em;
    Some(VerticalMetrics {
        ascent,
        descent,
        gap: (own.height() - ascent - descent).max(0.0),
    })
}

/// 上面那些字型的度量：[egui 的, 原版的]。
static METRICS: LazyLock<Vec<[VerticalMetrics; 2]>> = LazyLock::new(|| {
    LOADED
        .iter()
        .filter_map(|(face, _, blob)| {
            let own = vertical_metrics((**blob).as_ref(), face.index)?;
            let windows = windows_metrics((**blob).as_ref(), face.index, own);
            Some([own, windows.unwrap_or(own)])
        })
        .collect()
});

/// egui 排好的字只帶「這個字用的字型」的上升高度和列高（上升＋下降＋行距），不分開給下降和
/// 行距。拿這兩個值（以 em 為單位）比對已知字型，換成原版用的完整度量；找不到就是 `None`。
pub fn find_metrics(ascent: f32, height: f32) -> Option<VerticalMetrics> {
    closest(&METRICS, ascent, height)
}

fn closest(table: &[[VerticalMetrics; 2]], ascent: f32, height: f32) -> Option<VerticalMetrics> {
    // egui 的度量四捨五入到 1/32 點，換成 em 的誤差遠小於這個門檻
    const TOLERANCE: f32 = 0.02;
    table
        .iter()
        .map(|[own, windows]| {
            let distance = (own.ascent - ascent).abs() + (own.height() - height).abs();
            (windows, distance)
        })
        .filter(|(_, distance)| *distance < TOLERANCE)
        .min_by(|a, b| a.1.total_cmp(&b.1))
        .map(|(m, _)| *m)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 只有 head、hhea、OS/2 三張表的最小字型檔；`ttc` 時包成只有一個字型的 TTC。
    fn font(
        units_per_em: u16,
        hhea: [i16; 3],
        typo: [i16; 3],
        use_typo: bool,
        ttc: bool,
    ) -> Vec<u8> {
        fn put16(data: &mut [u8], at: usize, v: u16) {
            data[at..at + 2].copy_from_slice(&v.to_be_bytes());
        }
        fn put32(data: &mut [u8], at: usize, v: usize) {
            data[at..at + 4].copy_from_slice(&u32::try_from(v).unwrap().to_be_bytes());
        }
        let base = if ttc { 16 } else { 0 };
        let directory = 12 + 3 * 16;
        let (head_at, hhea_at, os2_at) = (
            base + directory,
            base + directory + 54,
            base + directory + 54 + 36,
        );
        let mut data = vec![0u8; os2_at + 78];
        if ttc {
            data[..4].copy_from_slice(b"ttcf");
            put32(&mut data, 8, 1);
            put32(&mut data, 12, base);
        }
        put16(&mut data, base + 4, 3);
        for (i, (tag, at)) in [(b"head", head_at), (b"hhea", hhea_at), (b"OS/2", os2_at)]
            .into_iter()
            .enumerate()
        {
            let record = base + 12 + 16 * i;
            data[record..record + 4].copy_from_slice(tag);
            put32(&mut data, record + 8, at);
        }
        put16(&mut data, head_at + 18, units_per_em);
        for (k, v) in hhea.into_iter().enumerate() {
            put16(&mut data, hhea_at + 4 + 2 * k, v.cast_unsigned());
        }
        put16(&mut data, os2_at + 62, if use_typo { 1 << 7 } else { 0 });
        for (k, v) in typo.into_iter().enumerate() {
            put16(&mut data, os2_at + 68 + 2 * k, v.cast_unsigned());
        }
        data
    }

    #[test]
    fn hhea_metrics_are_used_by_default() {
        let data = font(1000, [800, -200, 200], [700, -300, 0], false, false);
        assert_eq!(
            vertical_metrics(&data, 0),
            Some(VerticalMetrics {
                ascent: 0.8,
                descent: 0.2,
                gap: 0.2
            })
        );
    }

    #[test]
    fn typo_metrics_win_when_the_font_asks_for_them() {
        let data = font(1000, [800, -200, 200], [700, -300, 0], true, false);
        assert_eq!(
            vertical_metrics(&data, 0),
            Some(VerticalMetrics {
                ascent: 0.7,
                descent: 0.3,
                gap: 0.0
            })
        );
    }

    #[test]
    fn collections_are_read_by_index() {
        let data = font(1000, [800, -200, 200], [0, 0, 0], false, true);
        assert_eq!(vertical_metrics(&data, 0).map(|m| m.ascent), Some(0.8));
        assert_eq!(vertical_metrics(&data, 1), None);
    }

    #[test]
    fn truncated_data_is_rejected() {
        let data = font(1000, [800, -200, 200], [0, 0, 0], false, false);
        assert_eq!(vertical_metrics(&data[..40], 0), None);
        assert_eq!(vertical_metrics(&[], 0), None);
    }

    #[test]
    fn declared_overhang_matches_qt() {
        // 原版的 QFontMetricsF.minRightBearing，字級 1000px
        for (family, qt) in [
            (FontFamily::Proportional, 0.9277),
            (FontFamily::Name(BOLD.into()), 0.0786),
            (FontFamily::Monospace, 1.6211),
        ] {
            let ours = declared_overhang(&family);
            assert!((ours - qt).abs() < 0.0001, "{family:?}：{ours}，原版 {qt}");
        }
    }

    #[test]
    fn overhang_matches_qt() {
        // 原版的 QFontMetricsF.rightBearing，字級 32px（負的才算凸出）
        let near = |family: &FontFamily, italic, expected: &[(char, f32)]| {
            for &(c, qt) in expected {
                let ours = overhang(family, c, italic) * 32.0;
                assert!(
                    (ours - qt).abs() < 0.15,
                    "{c} 斜體 {italic}：{ours}，原版 {qt}"
                );
            }
        };
        let upright = [
            ('斜', 0.0),
            ('。', 0.0),
            ('f', 0.55),
            ('T', 0.0),
            ('a', 0.0),
            ('/', 0.25),
        ];
        near(&FontFamily::Proportional, false, &upright);
        let italic = [
            ('斜', 7.03),
            ('體', 6.86),
            ('。', 0.0),
            ('f', 9.36),
            ('T', 7.58),
            ('a', 3.56),
            ('/', 8.47),
            ('」', 0.0),
        ];
        near(&FontFamily::Proportional, true, &italic);
        let code = [('斜', 7.47), ('體', 7.38), ('。', 0.0)];
        near(&FontFamily::Monospace, true, &code);
        near(
            &FontFamily::Monospace,
            false,
            &[('斜', 0.0), ('f', 0.0), ('/', 0.0)],
        );
        // 等寬的英數是近似值（真正的斜體字形不一樣）
        for (c, qt) in [('f', 1.48), ('T', 1.19), ('/', 1.88)] {
            let ours = overhang(&FontFamily::Monospace, c, true) * 32.0;
            assert!((ours - qt).abs() < 0.6, "{c}：{ours}，原版 {qt}");
        }
    }

    #[test]
    fn curves_reach_their_real_edge_not_the_control_point() {
        let mut corner = TopRight {
            at: (0.0, 0.0),
            x: f32::MIN,
            y: f32::MIN,
        };
        corner.quad_to(10.0, 5.0, 0.0, 10.0);
        assert!(
            (corner.x - 5.0).abs() < 1e-4 && (corner.y - 10.0).abs() < 1e-4,
            "{} {}",
            corner.x,
            corner.y
        );
    }

    #[test]
    fn the_closest_known_face_is_found() {
        let mono = VerticalMetrics {
            ascent: 0.928,
            descent: 0.234,
            gap: 0.0,
        };
        let ming = VerticalMetrics {
            ascent: 0.801,
            descent: 0.199,
            gap: 0.199,
        };
        let table = [[mono, mono], [ming, ming]];
        assert_eq!(closest(&table, 0.80, 1.20), Some(ming));
        assert_eq!(closest(&table, 0.93, 1.16), Some(mono));
        assert_eq!(closest(&table, 1.10, 1.30), None);
        assert_eq!(
            closest(&[[ming, mono]], 0.80, 1.20),
            Some(mono),
            "用 egui 的值找，回原版的值"
        );
    }

    #[test]
    fn thin_spaces_are_as_wide_as_in_qt() {
        // 原版的 QFontMetricsF.horizontalAdvance，字級 100px
        let defs = definitions();
        for (family, qt) in [
            (FontFamily::Proportional, 20.0),
            (FontFamily::Name(BOLD.into()), 20.0),
            (FontFamily::Monospace, 55.0),
        ] {
            let data = &defs.font_data[&defs.families[&family][0]];
            let space = space_width((*data.font).as_ref(), data.index).expect("半形空白");
            let ours = data.tweak.thin_space_width * space * 100.0;
            assert!((ours - qt).abs() < 0.1, "{family:?}：{ours}，原版 {qt}");
        }
    }

    #[test]
    fn line_metrics_match_qt() {
        // 原版的 QRawFont.ascent、descent、leading，字級 1000px
        for (face, qt) in [
            (&UI, [1.0791, 0.2510, 0.0]),
            (&CJK, [1.0757, 0.2544, 0.0]),
            (&MONO, [0.9277, 0.2344, 0.0]),
            (&MONO_SECOND, [0.9199, 0.2510, 0.0]),
            (&MONO_CJK, [0.8008, 0.1992, 0.1992]),
            (&SYMBOL, [1.0791, 0.2510, 0.0]),
        ] {
            let (_, name, blob) = loaded(face).expect("系統字型");
            let own = vertical_metrics((**blob).as_ref(), face.index).expect("度量");
            let m = find_metrics(own.ascent, own.height()).expect("認得的字型");
            for (ours, qt) in [m.ascent, m.descent, m.gap].into_iter().zip(qt) {
                assert!((ours - qt).abs() < 0.0001, "{name}：{m:?}，原版 {qt}");
            }
        }
    }
}
