//! 字型（比照原版 zh_TW 介面的字型堆疊）：微軟正黑體 → Segoe UI；粗體用兩者的粗體檔；
//! 等寬 Cascadia Code → Cascadia Mono → Consolas，缺字（中文）時和原版一樣落到新細明體。
//! 符號（↩、✕、↑ 這類）落到 Segoe UI Symbol，最後才是 egui 內建字型。字型檔用記憶體對映，不整個讀進來。

use std::path::{Path, PathBuf};
use std::sync::{Arc, LazyLock};

use eframe::egui::epaint::text::Blob;
use eframe::egui::{FontData, FontDefinitions, FontFamily};

use crate::layout::BOLD;

/// 一個字型：照順序找第一個存在的檔案；TTC 檔要指定是裡面第幾個字型。
struct Face {
    files: &'static [&'static str],
    index: u32,
}

const UI: Face = Face { files: &["segoeui.ttf"], index: 0 };
const CJK: Face = Face { files: &["msjh.ttc"], index: 0 };
const UI_BOLD: Face = Face { files: &["segoeuib.ttf"], index: 0 };
const CJK_BOLD: Face = Face { files: &["msjhbd.ttc"], index: 0 };
const MONO: Face = Face { files: &["CascadiaCode.ttf", "CascadiaMono.ttf", "consola.ttf"], index: 0 };
/// 原版的等寬字型沒有中文字，Qt 會落到新細明體（mingliu.ttc 裡的第 2 個字型 PMingLiU）。
const MONO_CJK: Face = Face { files: &["mingliu.ttc"], index: 1 };
const SYMBOL: Face = Face { files: &["seguisym.ttf"], index: 0 };
const ALL: [&Face; 7] = [&UI, &CJK, &UI_BOLD, &CJK_BOLD, &MONO, &MONO_CJK, &SYMBOL];

fn fonts_dir() -> PathBuf {
    let windows = std::env::var_os("WINDIR").map_or_else(|| PathBuf::from(r"C:\Windows"), PathBuf::from);
    windows.join("Fonts")
}

/// 找到第一個存在的檔案，對映進來。
fn load(dir: &Path, face: &Face) -> Option<(String, Blob)> {
    face.files.iter().find_map(|name| {
        let blob = crate::win32::map_file(&dir.join(name))?;
        Some(((*name).to_owned(), blob))
    })
}

pub fn definitions() -> FontDefinitions {
    let mut defs = FontDefinitions::default();
    let fallbacks_prop = defs.families.get(&FontFamily::Proportional).cloned().unwrap_or_default();
    let fallbacks_mono = defs.families.get(&FontFamily::Monospace).cloned().unwrap_or_default();
    let dir = fonts_dir();

    let mut add = |face: &Face| -> Option<String> {
        let (name, blob) = load(&dir, face)?;
        defs.font_data.insert(name.clone(), Arc::new(FontData::from_blob(blob, face.index)));
        Some(name)
    };
    let ui = add(&UI);
    let cjk = add(&CJK);
    let ui_bold = add(&UI_BOLD);
    let cjk_bold = add(&CJK_BOLD);
    let mono = add(&MONO);
    let mono_cjk = add(&MONO_CJK);
    let symbol = add(&SYMBOL);

    let chain = |first: &[Option<String>], rest: &[String]| -> Vec<String> {
        first.iter().flatten().cloned().chain(rest.iter().cloned()).collect()
    };
    let prop = chain(&[cjk.clone(), ui.clone(), symbol.clone()], &fallbacks_prop);
    let bold = chain(&[cjk_bold, ui_bold, cjk.clone(), ui, symbol.clone()], &fallbacks_prop);
    let monospace = chain(&[mono, mono_cjk, cjk, symbol], &fallbacks_mono);
    defs.families.insert(FontFamily::Proportional, prop);
    defs.families.insert(FontFamily::Name(BOLD.into()), bold);
    defs.families.insert(FontFamily::Monospace, monospace);
    defs
}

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

/// 讀字型檔的垂直度量。規則和 egui（以及原版的 Qt）相同：OS/2 設了 USE_TYPO_METRICS 就用
/// typo 值，否則用 hhea。`index` 是 TTC 檔裡第幾個字型，單一字型檔給 0。
pub fn vertical_metrics(data: &[u8], index: u32) -> Option<VerticalMetrics> {
    let u16_at = |at: usize| data.get(at..at + 2).map(|b| u16::from_be_bytes([b[0], b[1]]));
    let u32_at = |at: usize| data.get(at..at + 4).map(|b| u32::from_be_bytes([b[0], b[1], b[2], b[3]]));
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
            if data.get(record..record + 4)? == tag { u32_at(record + 8).map(|at| at as usize) } else { None }
        })
    };
    let units_per_em = f32::from(u16_at(table(b"head")? + 18)?);
    if units_per_em <= 0.0 {
        return None;
    }
    let hhea = table(b"hhea")?;
    let (mut ascent, mut descent, mut gap) = (i16_at(hhea + 4)?, i16_at(hhea + 6)?, i16_at(hhea + 8)?);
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

/// 上面那些字型的度量。
static METRICS: LazyLock<Vec<VerticalMetrics>> = LazyLock::new(|| {
    let dir = fonts_dir();
    ALL.iter()
        .filter_map(|face| {
            let (_, blob) = load(&dir, face)?;
            vertical_metrics((*blob).as_ref(), face.index)
        })
        .collect()
});

/// egui 排好的字只帶「這個字用的字型」的上升高度和列高（上升＋下降＋行距），不分開給下降和
/// 行距。拿這兩個值（以 em 為單位）比對已知字型，找回它完整的度量；找不到就是 `None`。
pub fn find_metrics(ascent: f32, height: f32) -> Option<VerticalMetrics> {
    closest(&METRICS, ascent, height)
}

fn closest(table: &[VerticalMetrics], ascent: f32, height: f32) -> Option<VerticalMetrics> {
    // egui 的度量四捨五入到 1/32 點，換成 em 的誤差遠小於這個門檻
    const TOLERANCE: f32 = 0.02;
    table
        .iter()
        .map(|m| (m, (m.ascent - ascent).abs() + (m.height() - height).abs()))
        .filter(|(_, distance)| *distance < TOLERANCE)
        .min_by(|a, b| a.1.total_cmp(&b.1))
        .map(|(m, _)| *m)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 只有 head、hhea、OS/2 三張表的最小字型檔；`ttc` 時包成只有一個字型的 TTC。
    fn font(units_per_em: u16, hhea: [i16; 3], typo: [i16; 3], use_typo: bool, ttc: bool) -> Vec<u8> {
        fn put16(data: &mut [u8], at: usize, v: u16) {
            data[at..at + 2].copy_from_slice(&v.to_be_bytes());
        }
        fn put32(data: &mut [u8], at: usize, v: usize) {
            data[at..at + 4].copy_from_slice(&u32::try_from(v).unwrap().to_be_bytes());
        }
        let base = if ttc { 16 } else { 0 };
        let directory = 12 + 3 * 16;
        let (head_at, hhea_at, os2_at) = (base + directory, base + directory + 54, base + directory + 54 + 36);
        let mut data = vec![0u8; os2_at + 78];
        if ttc {
            data[..4].copy_from_slice(b"ttcf");
            put32(&mut data, 8, 1);
            put32(&mut data, 12, base);
        }
        put16(&mut data, base + 4, 3);
        for (i, (tag, at)) in [(b"head", head_at), (b"hhea", hhea_at), (b"OS/2", os2_at)].into_iter().enumerate() {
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
        assert_eq!(vertical_metrics(&data, 0), Some(VerticalMetrics { ascent: 0.8, descent: 0.2, gap: 0.2 }));
    }

    #[test]
    fn typo_metrics_win_when_the_font_asks_for_them() {
        let data = font(1000, [800, -200, 200], [700, -300, 0], true, false);
        assert_eq!(vertical_metrics(&data, 0), Some(VerticalMetrics { ascent: 0.7, descent: 0.3, gap: 0.0 }));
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
    fn the_closest_known_face_is_found() {
        let mono = VerticalMetrics { ascent: 0.928, descent: 0.234, gap: 0.0 };
        let ming = VerticalMetrics { ascent: 0.801, descent: 0.199, gap: 0.199 };
        let table = [mono, ming];
        assert_eq!(closest(&table, 0.80, 1.20), Some(ming));
        assert_eq!(closest(&table, 0.93, 1.16), Some(mono));
        assert_eq!(closest(&table, 1.10, 1.30), None);
    }
}
