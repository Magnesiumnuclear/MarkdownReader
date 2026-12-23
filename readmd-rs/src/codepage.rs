//! cp950 與 gbk 的嚴格解碼，表格由 `tools/gen_codepages.py` 從 Python 的編碼器產生，
//! 所以接受哪些位元組、對到哪個字都跟原版一樣。
//!
//! 網頁標準的 Big5／GBK（encoding_rs）比 Python 寬：Big5 多了香港增補字，GBK 其實是 GB18030。
//! 用那兩個會把簡體 GBK 檔誤判成 cp950、解成亂碼，原版不會。

/// 表格格式：前導位元組 0x81..=0xFE × 後隨位元組 0x40..=0xFE，每格 little-endian u16，0 表示不合法。
const LEAD_FIRST: u8 = 0x81;
const LEAD_LAST: u8 = 0xFE;
const TRAIL_FIRST: u8 = 0x40;
const TRAIL_LAST: u8 = 0xFE;
const TRAILS: usize = (TRAIL_LAST - TRAIL_FIRST) as usize + 1;
const TABLE_LEN: usize = (LEAD_LAST - LEAD_FIRST + 1) as usize * TRAILS * 2;

static CP950: &[u8; TABLE_LEN] = include_bytes!("codepages/cp950.bin");
static GBK: &[u8; TABLE_LEN] = include_bytes!("codepages/gbk.bin");

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Codepage {
    Cp950,
    Gbk,
}

impl Codepage {
    fn table(self) -> &'static [u8; TABLE_LEN] {
        match self {
            Self::Cp950 => CP950,
            Self::Gbk => GBK,
        }
    }

    fn lookup(self, lead: u8, trail: u8) -> Option<char> {
        if !(LEAD_FIRST..=LEAD_LAST).contains(&lead) || !(TRAIL_FIRST..=TRAIL_LAST).contains(&trail)
        {
            return None;
        }
        let index = ((lead - LEAD_FIRST) as usize * TRAILS + (trail - TRAIL_FIRST) as usize) * 2;
        let table = self.table();
        let code = u16::from_le_bytes([table[index], table[index + 1]]);
        (code != 0)
            .then(|| char::from_u32(u32::from(code)))
            .flatten()
    }

    /// 嚴格解碼：有任何不合法的位元組就回 `None`（Python 的 `errors="strict"`）。
    pub fn decode(self, raw: &[u8]) -> Option<String> {
        let mut out = String::with_capacity(raw.len());
        let mut i = 0;
        while i < raw.len() {
            let byte = raw[i];
            if byte < 0x80 {
                // 一次搬一整段 ASCII
                let run = raw[i..]
                    .iter()
                    .position(|b| *b >= 0x80)
                    .unwrap_or(raw.len() - i);
                out.push_str(std::str::from_utf8(&raw[i..i + run]).ok()?);
                i += run;
                continue;
            }
            let trail = *raw.get(i + 1)?;
            out.push(self.lookup(byte, trail)?);
            i += 2;
        }
        Some(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cp950_samples_match_python() {
        assert_eq!(Codepage::Cp950.decode(&[0xA4, 0x40]).as_deref(), Some("一"));
        assert_eq!(Codepage::Cp950.decode(&[0xA3, 0xE1]).as_deref(), Some("€"));
        // 0xC6A1 在 Python cp950 是片假名「ヾ」，網頁標準的 Big5 是「①」
        assert_eq!(
            Codepage::Cp950.decode(&[0xC6, 0xA1]).as_deref(),
            Some("\u{30FE}")
        );
        // 0xC8DD 只有網頁標準的 Big5（香港增補字）有，Python cp950 不認
        assert_eq!(Codepage::Cp950.decode(&[0xC8, 0xDD]), None);
        assert_eq!(
            Codepage::Cp950.decode(b"ascii only").as_deref(),
            Some("ascii only")
        );
    }

    #[test]
    fn gbk_samples_and_rejections() {
        assert_eq!(
            Codepage::Gbk.decode(&[0xD6, 0xD0, 0xCE, 0xC4]).as_deref(),
            Some("中文")
        );
        assert_eq!(
            Codepage::Gbk.decode(&[0x80]),
            None,
            "Python 的 gbk 不收單一個 0x80"
        );
        assert_eq!(
            Codepage::Gbk.decode(&[0x81, 0x30, 0x81, 0x30]),
            None,
            "沒有 GB18030 的四位元組序列"
        );
        assert_eq!(Codepage::Gbk.decode(&[0xD6]), None, "前導位元組落單");
    }

    #[test]
    fn tables_have_expected_counts() {
        // 與 gen_codepages.py 印出的合法組合數一致
        let count = |page: Codepage| {
            (LEAD_FIRST..=LEAD_LAST)
                .flat_map(|lead| (TRAIL_FIRST..=TRAIL_LAST).map(move |trail| (lead, trail)))
                .filter(|&(lead, trail)| page.lookup(lead, trail).is_some())
                .count()
        };
        assert_eq!(count(Codepage::Cp950), 13752);
        assert_eq!(count(Codepage::Gbk), 21791);
    }
}
