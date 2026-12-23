//! 連結點擊分派（對應 `viewer._on_anchor_clicked`）與滑過時狀態列的顯示文字。

use std::path::{Path, PathBuf};

use crate::config;
use crate::tabs::normalize;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LinkAction {
    /// 交給系統預設瀏覽器／郵件程式。
    External(String),
    /// 文件內錨點（已解百分比編碼）。
    Anchor(String),
    /// 本機 Markdown／純文字檔：開新分頁（已開著就切過去），再跳到錨點。
    OpenDocument { path: PathBuf, anchor: String },
    /// 其他存在的本機檔案或資料夾：交給系統開。
    OpenWithSystem(PathBuf),
    /// 本機目標不存在：狀態列顯示「找不到連結目標：{path}」。
    NotFound(String),
}

/// 檔案系統查詢，測試時可以換掉。
pub trait FileProbe {
    fn is_file(&self, path: &Path) -> bool;
    fn exists(&self, path: &Path) -> bool;
}

pub struct RealFs;

impl FileProbe for RealFs {
    fn is_file(&self, path: &Path) -> bool {
        path.is_file()
    }
    fn exists(&self, path: &Path) -> bool {
        path.exists()
    }
}

const EXTERNAL_SCHEMES: [&str; 5] = ["http", "https", "ftp", "ftps", "mailto"];

/// `scheme:` 的 scheme（字母開頭，接字母、數字、`+ - .`）。單一字母視為磁碟機代號，不算。
fn scheme(href: &str) -> Option<&str> {
    let colon = href.find(':')?;
    let candidate = &href[..colon];
    let mut chars = candidate.chars();
    let first = chars.next()?;
    let valid = first.is_ascii_alphabetic()
        && chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '-' | '.'));
    (valid && candidate.len() > 1).then_some(candidate)
}

/// 解 `%XX`；解出來不是合法 UTF-8 就保留原字串。
pub fn percent_decode(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%'
            && i + 3 <= bytes.len()
            && let Some(value) = std::str::from_utf8(&bytes[i + 1..i + 3])
                .ok()
                .and_then(|h| u8::from_str_radix(h, 16).ok())
        {
            out.push(value);
            i += 3;
            continue;
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8(out).unwrap_or_else(|_| text.to_owned())
}

/// `file:///C:/x.md` → `C:\x.md`。
fn file_url_path(href: &str) -> Option<String> {
    let rest = href
        .get(..7)
        .filter(|p| p.eq_ignore_ascii_case("file://"))
        .map(|_| &href[7..])?;
    let rest = rest.strip_prefix('/').unwrap_or(rest);
    Some(percent_decode(rest).replace('/', "\\"))
}

/// 分出路徑與 `#` 後面的錨點（`?` 查詢字串丟掉）。
fn split_fragment(href: &str) -> (&str, &str) {
    let (path, fragment) = href.split_once('#').unwrap_or((href, ""));
    let path = path.split_once('?').map_or(path, |(p, _)| p);
    (path, fragment)
}

/// 依原版的順序分派：外部 scheme → 純錨點 → `www.` → 相對路徑以文件資料夾解析 → 本機檔案 → 其他交給系統。
pub fn classify(href: &str, base_dir: Option<&Path>, fs: &impl FileProbe) -> LinkAction {
    let scheme_lower = scheme(href).map(str::to_ascii_lowercase);
    if let Some(s) = &scheme_lower
        && EXTERNAL_SCHEMES.contains(&s.as_str())
    {
        return LinkAction::External(href.to_owned());
    }
    if let Some(fragment) = href.strip_prefix('#') {
        return LinkAction::Anchor(percent_decode(fragment));
    }
    if href.to_lowercase().starts_with("www.") {
        return LinkAction::External(format!("http://{href}"));
    }
    let local = match scheme_lower.as_deref() {
        Some("file") => {
            let (path, fragment) = split_fragment(href);
            file_url_path(path).map(|p| (PathBuf::from(p), fragment))
        }
        Some(_) => None,
        None => {
            let (path, fragment) = split_fragment(href);
            let decoded = PathBuf::from(percent_decode(path).replace('/', "\\"));
            if decoded.is_absolute() {
                Some((decoded, fragment))
            } else {
                // 沒有檔案路徑的分頁（歡迎頁）解析不到相對連結
                base_dir.map(|base| (normalize(&base.join(decoded)), fragment))
            }
        }
    };
    let Some((path, fragment)) = local else {
        if scheme_lower.is_none() {
            return LinkAction::NotFound(href.to_owned());
        }
        return LinkAction::External(href.to_owned());
    };
    if config::is_supported_suffix(&path) && fs.is_file(&path) {
        LinkAction::OpenDocument {
            path,
            anchor: percent_decode(fragment),
        }
    } else if fs.exists(&path) {
        LinkAction::OpenWithSystem(path)
    } else {
        LinkAction::NotFound(path.to_string_lossy().into_owned())
    }
}

/// 滑過連結時狀態列顯示的目標：本機檔案網址轉成反斜線路徑，其餘原樣。
pub fn hover_text(href: &str) -> String {
    match file_url_path(split_fragment(href).0) {
        Some(path) => normalize(Path::new(&path)).to_string_lossy().into_owned(),
        None => href.to_owned(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct FakeFs(Vec<PathBuf>);

    impl FileProbe for FakeFs {
        fn is_file(&self, path: &Path) -> bool {
            self.0.iter().any(|p| p == path && p.extension().is_some())
        }
        fn exists(&self, path: &Path) -> bool {
            self.0.iter().any(|p| p == path)
        }
    }

    fn fs() -> FakeFs {
        FakeFs(vec![
            PathBuf::from(r"D:\docs\b.md"),
            PathBuf::from(r"D:\docs\pic.png"),
            PathBuf::from(r"D:\docs\sub"),
        ])
    }

    fn base() -> Option<&'static Path> {
        Some(Path::new(r"D:\docs"))
    }

    #[test]
    fn external_links_go_to_the_browser() {
        // 原標籤：外部連結交給系統瀏覽器，不在閱讀區內跳轉
        assert_eq!(
            classify("https://example.com", base(), &fs()),
            LinkAction::External("https://example.com".into())
        );
        assert_eq!(
            classify("MAILTO:a@b.c", base(), &fs()),
            LinkAction::External("MAILTO:a@b.c".into())
        );
    }

    #[test]
    fn www_without_scheme_gets_http() {
        // 原標籤：www. 無 scheme 的錨點點擊補 http:// 交外部（不誤判本機路徑）
        assert_eq!(
            classify("www.example.com", base(), &fs()),
            LinkAction::External("http://www.example.com".into())
        );
    }

    #[test]
    fn local_markdown_opens_in_new_tab_with_anchor() {
        // 原標籤：本機 .md 連結開在新分頁
        assert_eq!(
            classify("b.md#%E8%A1%A8%E6%A0%BC", base(), &fs()),
            LinkAction::OpenDocument {
                path: PathBuf::from(r"D:\docs\b.md"),
                anchor: "表格".into()
            }
        );
        assert_eq!(
            classify("./sub/../b.md", base(), &fs()),
            LinkAction::OpenDocument {
                path: PathBuf::from(r"D:\docs\b.md"),
                anchor: String::new()
            }
        );
        assert_eq!(
            classify("file:///D:/docs/b.md", None, &fs()),
            LinkAction::OpenDocument {
                path: PathBuf::from(r"D:\docs\b.md"),
                anchor: String::new()
            }
        );
    }

    #[test]
    fn anchors_are_decoded() {
        // 原標籤：點中文錨點會捲到該標題
        assert_eq!(
            classify("#表格", base(), &fs()),
            LinkAction::Anchor("表格".into())
        );
        assert_eq!(
            classify("#%E8%A1%A8", base(), &fs()),
            LinkAction::Anchor("表".into())
        );
    }

    #[test]
    fn other_local_targets() {
        assert_eq!(
            classify("pic.png", base(), &fs()),
            LinkAction::OpenWithSystem(PathBuf::from(r"D:\docs\pic.png"))
        );
        assert_eq!(
            classify("sub", base(), &fs()),
            LinkAction::OpenWithSystem(PathBuf::from(r"D:\docs\sub"))
        );
        assert_eq!(
            classify("nope.md", base(), &fs()),
            LinkAction::NotFound(r"D:\docs\nope.md".into())
        );
        assert_eq!(
            classify("nope.md", None, &fs()),
            LinkAction::NotFound("nope.md".into())
        );
        assert_eq!(
            classify("tel:123", base(), &fs()),
            LinkAction::External("tel:123".into())
        );
        assert_eq!(
            classify(r"D:\docs\b.md", None, &fs()),
            LinkAction::OpenDocument {
                path: PathBuf::from(r"D:\docs\b.md"),
                anchor: String::new()
            }
        );
    }

    #[test]
    fn hover_shows_native_paths() {
        // 原標籤：hover 本機連結顯示原生反斜線路徑／hover 外部連結時狀態列顯示網址
        assert_eq!(hover_text("file:///D:/docs/note.md"), r"D:\docs\note.md");
        assert_eq!(
            hover_text("https://example.com/docs"),
            "https://example.com/docs"
        );
    }
}
