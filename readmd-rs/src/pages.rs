//! 程式自己產生的頁面：歡迎頁、錯誤頁、大檔警告（對應 `document.render_welcome`、
//! `render_error`、`render_document` 的 warncell）。文案照 `languages/zh_TW.json`。

use std::path::Path;

use crate::config;
use crate::document::DocumentError;
use crate::markdown::{Align, Block, Document, Inline, NoticeKind, Style, parse_fragment};

/// 歡迎頁的快速鍵表（和原版一樣 16 列；「返回」照這一版的行為寫）。
const SHORTCUTS: [(&str, &str); 16] = [
    ("Ctrl + O", "開啟 Markdown 檔案（開在新分頁）"),
    ("Ctrl + T", "開一個空白分頁"),
    ("Ctrl + V", "把剪貼簿的 Markdown 原始碼貼進空白分頁並顯示"),
    ("Ctrl + W", "關閉目前分頁；只剩一個時關閉視窗"),
    (
        "Ctrl + Shift + T",
        "重開剛關掉的分頁（貼上後選不儲存的也找得回來）",
    ),
    (
        "Ctrl + Tab / Ctrl + Shift + Tab",
        "切換到下一個／上一個分頁",
    ),
    ("Ctrl + 1 … 9", "跳到第 1…8 個分頁，Ctrl + 9 跳到最後一個"),
    ("F5 / Ctrl + R", "重新載入目前檔案"),
    ("Ctrl + F", "在文件中搜尋"),
    ("Ctrl + ,", "開啟設定"),
    ("Ctrl + D", "切換深色／淺色主題（會鎖定，不再跟隨系統）"),
    ("Ctrl + P", "切換視窗釘選最上層"),
    ("Ctrl + + / - / 0", "放大／縮小／重設字級"),
    ("Alt + 左方向鍵", "回到點連結之前的位置"),
    ("F11", "切換最大化"),
    ("Esc", "先關搜尋列或設定面板；都沒開時同 Ctrl + W"),
];

fn notice(kind: NoticeKind, markdown: &str) -> Block {
    Block::Notice {
        kind,
        blocks: parse_fragment(markdown).blocks,
    }
}

fn heading(level: u8, text: &str) -> Block {
    Block::PageTitle {
        level,
        content: Inline::plain(text),
    }
}

/// 原版的 `<span class="mono">`：等寬字，沒有行內碼的底色。
fn mono(text: &str) -> Inline {
    let mut inline = Inline::default();
    inline.push(
        text,
        Style {
            mono: true,
            ..Style::default()
        },
    );
    inline
}

pub fn welcome() -> Document {
    let rows = SHORTCUTS
        .iter()
        .map(|(key, action)| vec![mono(key), Inline::plain(action)])
        .collect();
    Document {
        blocks: vec![
            heading(1, config::APP_DISPLAY_NAME),
            notice(
                NoticeKind::Info,
                "把 **.md** 檔案拖曳到這個視窗，或按 **Ctrl+O** 選擇檔案即可開始閱讀。<br>\
                 設定成 **.md** 的預設開啟程式後，直接雙擊檔案就會用本程式開啟。",
            ),
            notice(
                NoticeKind::Info,
                "也可以直接複製 **Markdown 原始碼**，在空白分頁按 **Ctrl+V** 貼上就會立刻排版顯示；\
                 再貼一次會覆蓋原本的內容。",
            ),
            heading(2, "快速鍵"),
            Block::Table {
                aligns: vec![Align::None, Align::None],
                header: vec![Inline::plain("快速鍵"), Inline::plain("功能")],
                rows,
            },
        ],
        links: Vec::new(),
        has_code: false,
    }
}

pub fn error(error: &DocumentError, path: &Path) -> Document {
    let detail = Block::Paragraph {
        content: mono(&error.detail(path)),
        tight: false,
    };
    let mut blocks = vec![
        heading(1, error.title()),
        Block::Notice {
            kind: NoticeKind::Info,
            blocks: vec![detail],
        },
    ];
    let muted = |text: &str| Block::Notice {
        kind: NoticeKind::Muted,
        blocks: parse_fragment(text).blocks,
    };
    blocks.push(muted(error.hint()));
    blocks.push(muted(
        "可用按鍵：**Ctrl+O** 開啟其他檔案、**F5** 重新載入、**Ctrl+W** 關閉分頁。",
    ));
    Document {
        blocks,
        links: Vec::new(),
        has_code: false,
    }
}

/// 大於 5 MiB 的文件最前面加一條黃色警告。
pub fn add_large_file_notice(doc: &mut Document, size_text: &str) {
    let warn = notice(
        NoticeKind::Warn,
        &format!("**大型文件（{size_text}）**<br>內容較多，排版與捲動可能較慢。"),
    );
    doc.blocks.insert(0, warn);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn welcome_has_title_hints_and_sixteen_shortcuts() {
        let doc = welcome();
        assert!(
            matches!(&doc.blocks[0], Block::PageTitle { level: 1, content } if content.text == "Markdown 閱讀器")
        );
        let Block::Notice { blocks, .. } = &doc.blocks[1] else {
            panic!()
        };
        let Block::Paragraph { content: text, .. } = &blocks[0] else {
            panic!()
        };
        assert!(
            text.text.contains("拖曳到這個視窗") && text.text.contains('\n'),
            "{:?}",
            text.text
        );
        let Block::Notice { blocks, .. } = &doc.blocks[2] else {
            panic!()
        };
        let Block::Paragraph { content: text, .. } = &blocks[0] else {
            panic!()
        };
        assert!(
            text.text.contains("Ctrl+V") && !text.text.contains('\n'),
            "{:?}",
            text.text
        );
        let Block::Table { rows, .. } = &doc.blocks[4] else {
            panic!()
        };
        assert_eq!(rows.len(), 16);
        assert_eq!(rows[2][0].text, "Ctrl + V");
    }

    #[test]
    fn error_page_shows_title_detail_and_keys() {
        let doc = error(&DocumentError::NotFound, Path::new(r"C:\x\a.md"));
        assert!(
            matches!(&doc.blocks[0], Block::PageTitle { level: 1, content } if content.text == "找不到檔案")
        );
        let dump = format!("{doc:?}");
        assert!(dump.contains(r"C:\\x\\a.md"));
        assert!(dump.contains("請確認路徑是否正確"));
        assert!(dump.contains("Ctrl+W"));
    }

    #[test]
    fn large_file_notice_goes_first() {
        let mut doc = crate::markdown::parse("# 內文\n");
        add_large_file_notice(&mut doc, "6.0 MB");
        assert!(matches!(
            &doc.blocks[0],
            Block::Notice {
                kind: NoticeKind::Warn,
                ..
            }
        ));
        assert!(format!("{:?}", doc.blocks[0]).contains("大型文件（6.0 MB）"));
    }
}
