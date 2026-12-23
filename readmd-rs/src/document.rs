//! 讀檔、編碼偵測、文件資訊與錯誤分類（對應 `app/document.py` 前半）。

use std::fmt;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::time::SystemTime;

use crate::codepage::Codepage;
use crate::config;
use crate::pytext;

/// 什麼編碼都解不開時的保底標籤（狀態列直接顯示這串字）。
pub const LATIN1_LABEL: &str = "latin-1（可能不正確）";

/// 讀檔失敗的四種情況；文案照 `languages/zh_TW.json` 的 `error.*`。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DocumentError {
    IsDir,
    NotFound,
    Denied,
    /// 其他 I/O 錯誤，帶「錯誤種類: 系統訊息」。
    ReadFailed(String),
}

impl DocumentError {
    pub fn title(&self) -> &'static str {
        match self {
            Self::IsDir => "無法開啟資料夾",
            Self::NotFound => "找不到檔案",
            Self::Denied => "沒有讀取權限",
            Self::ReadFailed(_) => "讀取檔案時發生錯誤",
        }
    }

    pub fn detail(&self, path: &Path) -> String {
        let path = path.display();
        match self {
            Self::IsDir => format!("指定的路徑是一個資料夾，而不是檔案：\n{path}"),
            Self::NotFound => format!("這個路徑不存在，或檔案已被移動、刪除、更名：\n{path}"),
            Self::Denied => format!("系統拒絕存取這個檔案：\n{path}"),
            Self::ReadFailed(error) => format!("{path}\n\n{error}"),
        }
    }

    pub fn hint(&self) -> &'static str {
        match self {
            Self::IsDir => "請改為指定一個 Markdown 檔案，或按 Ctrl+O 選擇檔案。",
            Self::NotFound => "請確認路徑是否正確，或按 Ctrl+O 重新選擇檔案。",
            Self::Denied => "檔案可能正被其他程式獨占，或需要較高權限才能讀取。",
            Self::ReadFailed(_) => "請確認磁碟或網路位置是否正常。",
        }
    }
}

impl fmt::Display for DocumentError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::ReadFailed(error) => write!(f, "{}：{error}", self.title()),
            _ => f.write_str(self.title()),
        }
    }
}

impl std::error::Error for DocumentError {}

/// 狀態列用的文件資訊。
#[derive(Debug, Clone, PartialEq)]
pub struct DocumentMeta {
    pub path: PathBuf,
    /// 實際使用的編碼名稱（就是顯示字串）。
    pub encoding: &'static str,
    /// 原始位元組數（含 BOM）。
    pub size_bytes: u64,
    pub modified: SystemTime,
    /// 非空白字元數（空白依 Python `str.isspace`）。
    pub char_count: usize,
    /// `'\n'` 的個數 + 1（空檔也是 1）。
    pub line_count: usize,
}

impl DocumentMeta {
    pub fn size_text(&self) -> String {
        size_text(self.size_bytes)
    }
}

/// `1023 B`、`1.0 KB`、`5.3 MB`……，除以 1024，最大到 GB。
pub fn size_text(size_bytes: u64) -> String {
    let mut size = size_bytes as f64;
    for unit in ["B", "KB", "MB", "GB"] {
        if size < 1024.0 || unit == "GB" {
            return if unit == "B" {
                format!("{size:.0} {unit}")
            } else {
                format!("{size:.1} {unit}")
            };
        }
        size /= 1024.0;
    }
    unreachable!("迴圈最後一輪一定回傳")
}

/// 讀檔成功的結果。
#[derive(Debug, Clone)]
pub struct LoadedDocument {
    pub text: String,
    pub meta: DocumentMeta,
}

/// 讀取文字檔：判斷資料夾 → 讀位元組（鎖定／暫時消失會重試）→ 解碼 → 組文件資訊。
pub fn read_text_file(path: &Path) -> Result<LoadedDocument, DocumentError> {
    if path.is_dir() {
        return Err(DocumentError::IsDir);
    }
    let raw = read_bytes_with_retry(path).map_err(|e| classify(&e))?;
    let (text, encoding) = decode(&raw);
    let modified = fs::metadata(path)
        .and_then(|m| m.modified())
        .unwrap_or_else(|_| SystemTime::now());
    let meta = DocumentMeta {
        path: path.to_path_buf(),
        encoding,
        size_bytes: raw.len() as u64,
        modified,
        char_count: pytext::non_space_chars(&text),
        line_count: line_count(&text),
    };
    Ok(LoadedDocument { text, meta })
}

/// 貼上的內容沒有檔案，替它造一份資訊（`meta_for_pasted`）：路徑是空的，
/// 編碼寫的是「存成檔案時會是什麼」，字數照原版算全部的字元（含空白）。
pub fn meta_for_pasted(text: &str) -> DocumentMeta {
    DocumentMeta {
        path: PathBuf::new(),
        encoding: "UTF-8",
        size_bytes: text.len() as u64,
        modified: SystemTime::now(),
        char_count: text.chars().count(),
        line_count: line_count(text),
    }
}

pub fn line_count(text: &str) -> usize {
    text.bytes().filter(|&b| b == b'\n').count() + 1
}

/// 這個錯誤是不是「檔案暫時無法存取」：找不到、沒權限，以及 Windows 的
/// 共用違規（32）、鎖定違規（33）——Python 會把後兩者當成 PermissionError。
fn is_transient(error: &io::Error) -> bool {
    matches!(
        error.kind(),
        io::ErrorKind::NotFound | io::ErrorKind::PermissionDenied
    ) || matches!(error.raw_os_error(), Some(5 | 32 | 33))
}

/// 總共試 `READ_RETRY_COUNT` 次；只有暫時性錯誤、且不是最後一次才等一下再試。
fn read_bytes_with_retry(path: &Path) -> io::Result<Vec<u8>> {
    let mut attempt = 1;
    loop {
        match fs::read(path) {
            Ok(bytes) => return Ok(bytes),
            Err(error) if is_transient(&error) && attempt < config::READ_RETRY_COUNT => {
                std::thread::sleep(config::READ_RETRY_DELAY);
                attempt += 1;
            }
            Err(error) => return Err(error),
        }
    }
}

fn classify(error: &io::Error) -> DocumentError {
    if error.kind() == io::ErrorKind::NotFound {
        DocumentError::NotFound
    } else if error.kind() == io::ErrorKind::PermissionDenied
        || matches!(error.raw_os_error(), Some(5 | 32 | 33))
    {
        DocumentError::Denied
    } else {
        DocumentError::ReadFailed(format!("{:?}: {error}", error.kind()))
    }
}

/// 把位元組解碼成文字，回傳 (內容, 編碼名稱)。
///
/// 順序照原版：BOM（UTF-32 → UTF-8 → UTF-16；BOM 解不開就放棄 BOM、改走下面的清單）
/// → utf-8 → cp950 → big5 → gbk → utf-16 → latin-1。每一步都是嚴格解碼，非法就換下一個。
pub fn decode(raw: &[u8]) -> (String, &'static str) {
    if let Some(found) = decode_with_bom(raw) {
        return found;
    }
    if let Ok(text) = std::str::from_utf8(raw) {
        return (text.to_owned(), "utf-8");
    }
    // 原版在 cp950 之後還試 big5，但 Python 的 big5 接受的 cp950 全都接受（gen_codepages.py 有檢查），
    // 那一步永遠用不到，所以省略。
    if let Some(text) = Codepage::Cp950.decode(raw) {
        return (text, "cp950");
    }
    if let Some(text) = Codepage::Gbk.decode(raw) {
        return (text, "gbk");
    }
    if let Some(text) = decode_utf16(raw) {
        return (text, "utf-16");
    }
    (raw.iter().map(|&b| char::from(b)).collect(), LATIN1_LABEL)
}

fn decode_with_bom(raw: &[u8]) -> Option<(String, &'static str)> {
    let (decoded, label) = if raw.starts_with(&[0xFF, 0xFE, 0, 0]) {
        (decode_utf32(&raw[4..], false), "utf-32")
    } else if raw.starts_with(&[0, 0, 0xFE, 0xFF]) {
        (decode_utf32(&raw[4..], true), "utf-32")
    } else if raw.starts_with(&[0xEF, 0xBB, 0xBF]) {
        (
            std::str::from_utf8(&raw[3..]).ok().map(str::to_owned),
            "utf-8-sig",
        )
    } else if raw.starts_with(&[0xFF, 0xFE]) || raw.starts_with(&[0xFE, 0xFF]) {
        (decode_utf16(raw), "utf-16")
    } else {
        return None;
    };
    decoded.map(|text| (text, label))
}

/// Python 的 `utf-16` 解碼：開頭有 BOM 就依它決定位元組序並剝掉，否則用小端序；
/// 奇數長度或落單的代理字元都算失敗。
fn decode_utf16(raw: &[u8]) -> Option<String> {
    let (body, big_endian) = match raw {
        [0xFF, 0xFE, rest @ ..] => (rest, false),
        [0xFE, 0xFF, rest @ ..] => (rest, true),
        _ => (raw, false),
    };
    if body.len() % 2 != 0 {
        return None;
    }
    let units = body.as_chunks::<2>().0.iter().map(|&pair| {
        if big_endian {
            u16::from_be_bytes(pair)
        } else {
            u16::from_le_bytes(pair)
        }
    });
    char::decode_utf16(units)
        .collect::<Result<String, _>>()
        .ok()
}

fn decode_utf32(body: &[u8], big_endian: bool) -> Option<String> {
    if !body.len().is_multiple_of(4) {
        return None;
    }
    body.as_chunks::<4>()
        .0
        .iter()
        .map(|&quad| {
            let value = if big_endian {
                u32::from_be_bytes(quad)
            } else {
                u32::from_le_bytes(quad)
            };
            char::from_u32(value)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    fn temp_dir(name: &str) -> PathBuf {
        let dir =
            std::env::temp_dir().join(format!("readmd-rs-test-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn bom_table_and_fallback_order() {
        assert_eq!(decode(b"abc"), ("abc".into(), "utf-8"));
        assert_eq!(decode(b""), (String::new(), "utf-8"));
        assert_eq!(decode(b"\xEF\xBB\xBFhi"), ("hi".into(), "utf-8-sig"));
        assert_eq!(decode(b"\xFF\xFEh\x00i\x00"), ("hi".into(), "utf-16"));
        assert_eq!(decode(b"\xFE\xFF\x00h\x00i"), ("hi".into(), "utf-16"));
        assert_eq!(
            decode(b"\xFF\xFE\x00\x00h\x00\x00\x00"),
            ("h".into(), "utf-32")
        );
        assert_eq!(
            decode(b"\x00\x00\xFE\xFF\x00\x00\x00h"),
            ("h".into(), "utf-32")
        );
        // 「中文」的 Big5
        assert_eq!(decode(b"\xA4\xA4\xA4\xE5"), ("中文".into(), "cp950"));
        // 「中文」的 GBK（Big5 不合法：0xD6 0xD0 在 Big5 是合法的，所以換一組 Big5 解不開的）
        let (text, label) = decode(b"\x81\x40\xB0\xA1");
        assert_eq!(label, "gbk", "{text}");
    }

    #[test]
    fn broken_bom_falls_through_to_plain_list() {
        // UTF-16 BOM 之後是奇數長度：BOM 這步失敗，改走清單；utf-8 不合法、Big5/GBK 也不合法，
        // utf-16 同樣奇數長度失敗 → latin-1
        let raw = b"\xFF\xFEa";
        assert_eq!(decode(raw).1, LATIN1_LABEL);
        assert_eq!(decode(raw).0, "\u{ff}\u{fe}a");
    }

    #[test]
    fn odd_length_invalid_bytes_reach_latin1() {
        // 原版疑點：偶數長度的 latin-1 會被 utf-16 接走；奇數長度才到 latin-1
        assert_eq!(decode(b"caf\xE9 xy").1, LATIN1_LABEL);
        assert_eq!(decode(b"caf\xE9 x").1, "utf-16");
    }

    #[test]
    fn size_text_units() {
        assert_eq!(size_text(0), "0 B");
        assert_eq!(size_text(1023), "1023 B");
        assert_eq!(size_text(1024), "1.0 KB");
        // 1.25 KB：Python 的 f"{:.1f}" 是銀行家捨入，得 1.2
        assert_eq!(size_text(1280), "1.2 KB");
        assert_eq!(size_text(5 * 1024 * 1024), "5.0 MB");
        assert_eq!(size_text(3 * 1024 * 1024 * 1024 * 1024), "3072.0 GB");
    }

    #[test]
    fn char_count_matches_python_isspace() {
        // 原標籤：字數統計與逐字元 isspace 判定完全等價（全形空白、NBSP、U+001C、U+2028）
        let dir = temp_dir("charcount");
        let path = dir.join("probe.md");
        let probe = "a b\tc\n\u{3000}g\u{1c}H\u{a0}i j\u{2028}k\r\n";
        fs::write(&path, probe).unwrap();
        let doc = read_text_file(&path).unwrap();
        assert_eq!(doc.meta.char_count, 8);
        assert_eq!(doc.meta.line_count, 3);
        assert_eq!(doc.meta.encoding, "utf-8");
        assert_eq!(doc.meta.size_bytes, probe.len() as u64);
        assert_eq!(doc.text, probe, "CRLF 原樣保留");
    }

    #[test]
    fn empty_file_meta() {
        let dir = temp_dir("empty");
        let path = dir.join("e.md");
        fs::write(&path, b"").unwrap();
        let doc = read_text_file(&path).unwrap();
        assert_eq!(
            (
                doc.meta.char_count,
                doc.meta.line_count,
                doc.meta.size_bytes
            ),
            (0, 1, 0)
        );
    }

    #[test]
    fn directory_and_missing_file_errors() {
        let dir = temp_dir("errors");
        assert_eq!(read_text_file(&dir).unwrap_err(), DocumentError::IsDir);
        let started = std::time::Instant::now();
        assert_eq!(
            read_text_file(&dir.join("nope.md")).unwrap_err(),
            DocumentError::NotFound
        );
        // 找不到也要先付完兩次重試延遲（2 × 50 ms）
        assert!(started.elapsed() >= std::time::Duration::from_millis(95));
    }

    #[test]
    fn nul_in_path_is_read_failed_not_a_crash() {
        let err = read_text_file(Path::new("a\0b.md")).unwrap_err();
        assert!(matches!(err, DocumentError::ReadFailed(_)), "{err:?}");
    }

    #[cfg(windows)]
    #[test]
    fn exclusively_locked_file_is_denied() {
        use std::os::windows::fs::OpenOptionsExt;
        let dir = temp_dir("locked");
        let path = dir.join("locked.md");
        fs::write(&path, b"# x").unwrap();
        // share_mode(0)：其他人連讀都不行（ERROR_SHARING_VIOLATION = 32）
        let mut guard = fs::OpenOptions::new()
            .write(true)
            .share_mode(0)
            .open(&path)
            .unwrap();
        guard.flush().unwrap();
        assert_eq!(read_text_file(&path).unwrap_err(), DocumentError::Denied);
    }

    #[test]
    fn twelve_megabyte_file_reads_quickly() {
        // 原標籤：12 MB 純文字讀檔含統計在 0.3 秒內（debug 版放寬到 3 秒）
        let dir = temp_dir("big");
        let path = dir.join("big.md");
        let line = "lorem ipsum dolor sit amet consectetur ".repeat(30) + "\n";
        fs::write(&path, line.repeat(10_500)).unwrap();
        let started = std::time::Instant::now();
        let doc = read_text_file(&path).unwrap();
        let limit = if cfg!(debug_assertions) { 3.0 } else { 0.3 };
        assert!(started.elapsed().as_secs_f64() < limit);
        assert_eq!(doc.meta.line_count, 10_501);
    }

    #[test]
    fn error_texts() {
        let path = Path::new(r"C:\x\a.md");
        assert_eq!(DocumentError::NotFound.title(), "找不到檔案");
        assert!(DocumentError::IsDir.detail(path).ends_with(r"C:\x\a.md"));
        assert_eq!(
            DocumentError::ReadFailed("E: m".into()).detail(path),
            "C:\\x\\a.md\n\nE: m"
        );
    }
}
