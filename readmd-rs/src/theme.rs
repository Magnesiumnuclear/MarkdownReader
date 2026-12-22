//! 色票與系統深淺色偵測（對應 `styles.py` 的 PALETTES 與 `theme.py`）。

use eframe::egui::Color32;

use crate::settings::ThemeMode;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Theme {
    Light,
    Dark,
}

impl Theme {
    pub fn other(self) -> Self {
        match self {
            Self::Light => Self::Dark,
            Self::Dark => Self::Light,
        }
    }

    pub fn mode(self) -> ThemeMode {
        match self {
            Self::Light => ThemeMode::Light,
            Self::Dark => ThemeMode::Dark,
        }
    }

    pub fn palette(self) -> &'static Palette {
        match self {
            Self::Light => &LIGHT,
            Self::Dark => &DARK,
        }
    }
}

/// 一個主題的全部顏色（名稱照原版）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Palette {
    pub window_bg: Color32,
    pub surface: Color32,
    pub border: Color32,
    pub text: Color32,
    pub text_muted: Color32,
    pub text_faint: Color32,
    pub accent: Color32,
    pub code_bg: Color32,
    pub code_inline_bg: Color32,
    pub quote_bar: Color32,
    pub quote_text: Color32,
    pub table_header_bg: Color32,
    pub hover_bg: Color32,
    pub pressed_bg: Color32,
    /// 非作用中分頁被滑過時關閉鈕底下的實色（`hover_bg` 疊在 `surface` 上）。
    pub tab_close_bg: Color32,
    pub close_hover_bg: Color32,
    pub close_pressed_bg: Color32,
    pub icon: Color32,
    pub icon_active: Color32,
    pub icon_on_accent: Color32,
    pub scrollbar: Color32,
    pub scrollbar_hover: Color32,
    pub selection_bg: Color32,
    pub selection_fg: Color32,
    pub find_match_bg: Color32,
    pub find_current_bg: Color32,
    /// 警告提示格的左邊條（兩個主題同色）。
    pub warn_bar: Color32,
}

const fn hex(rgb: u32) -> Color32 {
    Color32::from_rgb((rgb >> 16) as u8, (rgb >> 8) as u8, rgb as u8)
}

/// `rgba(r, g, b, a)`，透明度以千分之一為單位（0.08 → 80）。egui 的顏色是預乘 alpha。
const fn rgba(r: u8, g: u8, b: u8, alpha_milli: u32) -> Color32 {
    let a = ((alpha_milli * 255 + 500) / 1000) as u8;
    Color32::from_rgba_unmultiplied_const(r, g, b, a)
}

/// 原版 `_blend`：把半透明色疊在不透明底色上，每通道四捨五入（用整數算，避免預乘 alpha 的誤差）。
const fn blend(r: u8, g: u8, b: u8, alpha_milli: u32, under: u32) -> Color32 {
    Color32::from_rgb(
        mix(r, (under >> 16) as u8, alpha_milli),
        mix(g, (under >> 8) as u8, alpha_milli),
        mix(b, under as u8, alpha_milli),
    )
}

const fn mix(over: u8, under: u8, alpha_milli: u32) -> u8 {
    ((over as u32 * alpha_milli + under as u32 * (1000 - alpha_milli) + 500) / 1000) as u8
}

pub static LIGHT: Palette = Palette {
    window_bg: hex(0xffffff),
    surface: hex(0xf6f8fa),
    border: hex(0xd1d9e0),
    text: hex(0x1f2328),
    text_muted: hex(0x59636e),
    text_faint: hex(0x818b98),
    accent: hex(0x0969da),
    code_bg: hex(0xf6f8fa),
    code_inline_bg: hex(0xeceef1),
    quote_bar: hex(0xd0d7de),
    quote_text: hex(0x59636e),
    table_header_bg: hex(0xf6f8fa),
    hover_bg: rgba(31, 35, 40, 80),
    pressed_bg: rgba(31, 35, 40, 160),
    tab_close_bg: blend(31, 35, 40, 80, 0xf6f8fa),
    close_hover_bg: hex(0xe81123),
    close_pressed_bg: hex(0xc50f1f),
    icon: hex(0x59636e),
    icon_active: hex(0x1f2328),
    icon_on_accent: hex(0xffffff),
    scrollbar: hex(0xc9d1d9),
    scrollbar_hover: hex(0x9aa5b1),
    selection_bg: hex(0xb3d7ff),
    selection_fg: hex(0x1f2328),
    find_match_bg: hex(0xfff3c4),
    find_current_bg: hex(0xffd33d),
    warn_bar: hex(0xbf8700),
};

pub static DARK: Palette = Palette {
    window_bg: hex(0x0d1117),
    surface: hex(0x161b22),
    border: hex(0x3d444d),
    text: hex(0xe6edf3),
    text_muted: hex(0x9198a1),
    text_faint: hex(0x6e7681),
    accent: hex(0x4493f8),
    code_bg: hex(0x161b22),
    code_inline_bg: hex(0x262c36),
    quote_bar: hex(0x3d444d),
    quote_text: hex(0x9198a1),
    table_header_bg: hex(0x1c2128),
    hover_bg: rgba(230, 237, 243, 100),
    pressed_bg: rgba(230, 237, 243, 180),
    tab_close_bg: blend(230, 237, 243, 100, 0x161b22),
    close_hover_bg: hex(0xe81123),
    close_pressed_bg: hex(0xc50f1f),
    icon: hex(0x9198a1),
    icon_active: hex(0xe6edf3),
    icon_on_accent: hex(0xffffff),
    scrollbar: hex(0x484f58),
    scrollbar_hover: hex(0x6e7681),
    selection_bg: hex(0x1f4b7f),
    selection_fg: hex(0xe6edf3),
    find_match_bg: hex(0x4a3f00),
    find_current_bg: hex(0x9e6a03),
    warn_bar: hex(0xbf8700),
};

/// 系統目前是深色還是淺色（讀 `AppsUseLightTheme`；讀不到回 `None`）。
#[cfg(windows)]
pub fn system_theme() -> Option<Theme> {
    use windows_sys::Win32::System::Registry::{HKEY_CURRENT_USER, RRF_RT_REG_DWORD, RegGetValueW};
    // 不能用 raw string：r"…\0" 結尾是反斜線加字元 0，不是 NUL
    let wide = |s: &str| -> Vec<u16> { s.encode_utf16().chain(std::iter::once(0)).collect() };
    let key = wide(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize");
    let value = wide("AppsUseLightTheme");
    let mut data = 0u32;
    let mut size = std::mem::size_of::<u32>() as u32;
    // SAFETY: 兩個字串都以 0 結尾；`data` 與 `size` 是對應大小的有效輸出位址。
    let status = unsafe {
        RegGetValueW(
            HKEY_CURRENT_USER,
            key.as_ptr(),
            value.as_ptr(),
            RRF_RT_REG_DWORD,
            std::ptr::null_mut(),
            (&mut data as *mut u32).cast(),
            &mut size,
        )
    };
    (status == 0).then_some(if data == 0 { Theme::Dark } else { Theme::Light })
}

#[cfg(not(windows))]
pub fn system_theme() -> Option<Theme> {
    None
}

/// 模式 → 實際主題：手動就照用；跟隨系統時先看視窗系統回報，再看登錄檔，都沒有就淺色。
pub fn resolve(mode: ThemeMode, reported: Option<Theme>) -> Theme {
    match mode {
        ThemeMode::Light => Theme::Light,
        ThemeMode::Dark => Theme::Dark,
        ThemeMode::System => reported.or_else(system_theme).unwrap_or(Theme::Light),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn palette_values_match_original() {
        assert_eq!(LIGHT.accent, Color32::from_rgb(0x09, 0x69, 0xda));
        assert_eq!(DARK.window_bg, Color32::from_rgb(0x0d, 0x11, 0x17));
        assert_eq!(DARK.find_current_bg, Color32::from_rgb(0x9e, 0x6a, 0x03));
    }

    #[test]
    fn blended_tab_close_colors() {
        // 原版 _blend：淺色 #e5e7e9、深色 #2b3037
        assert_eq!(LIGHT.tab_close_bg, Color32::from_rgb(0xe5, 0xe7, 0xe9));
        assert_eq!(DARK.tab_close_bg, Color32::from_rgb(0x2b, 0x30, 0x37));
    }

    #[test]
    fn manual_mode_wins_and_toggle_swaps() {
        assert_eq!(resolve(ThemeMode::Dark, Some(Theme::Light)), Theme::Dark);
        assert_eq!(resolve(ThemeMode::System, Some(Theme::Dark)), Theme::Dark);
        assert_eq!(Theme::Light.other(), Theme::Dark);
        assert_eq!(Theme::Dark.other().mode(), ThemeMode::Light);
    }

    /// 和 `reg query` 讀到的值一致（值不存在時兩邊都是「讀不到」）。
    #[cfg(windows)]
    #[test]
    fn system_theme_matches_registry() {
        let output = std::process::Command::new("reg")
            .args([
                "query",
                r"HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                "/v",
                "AppsUseLightTheme",
            ])
            .output()
            .expect("reg.exe");
        let text = String::from_utf8_lossy(&output.stdout);
        let expected = if !output.status.success() {
            None
        } else if text.trim_end().ends_with("0x0") {
            Some(Theme::Dark)
        } else {
            Some(Theme::Light)
        };
        assert_eq!(system_theme(), expected);
    }
}
