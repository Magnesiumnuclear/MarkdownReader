//! 在空白分頁貼上 Markdown 原始碼，以及關掉這種分頁之前問要不要存成檔案
//! （對應 `viewer.py` 的 `paste_markdown`、`_ask_save_pasted`）。
//!
//! 原版的詢問是同步的對話框；這裡畫面不能停，所以把「問完之後要接著做什麼」記在 `SaveAsk` 裡，
//! 使用者回答（以及存檔對話框選好路徑）之後再接下去。

use std::path::{Path, PathBuf};

use eframe::egui;

use super::{Content, Incoming, ReadmdApp, Tab};
use crate::layout::Flat;
use crate::save_dialog::{self, Answer};
use crate::{config, document, markdown, pages, tabs, win32};

/// 存檔對話框預設的檔名。
const DEFAULT_FILE_NAME: &str = "貼上的內容.md";

/// 問完之後要接著做什麼。
pub(super) enum Goal {
    /// 關掉這個分頁。
    CloseTab,
    /// 關掉整個視窗；`answered` 是已經回答「不儲存」的分頁，不再問第二次。
    CloseWindow { answered: Vec<u64> },
}

/// 正在問要不要存的分頁。
pub(super) struct SaveAsk {
    tab: u64,
    goal: Goal,
    /// 使用者選了「儲存」，存檔對話框開著。
    picking: bool,
}

impl Tab {
    /// 把 Markdown 原文當成這個分頁的內容（`set_pasted`）。
    pub(super) fn set_pasted(&mut self, text: &str) {
        let meta = document::meta_for_pasted(text);
        let mut doc = markdown::parse(text);
        if meta.size_bytes > config::LARGE_FILE_BYTES {
            pages::add_large_file_notice(&mut doc, &meta.size_text());
        }
        self.color_later = !matches!(self.content, Content::Doc(_));
        self.set_content(Content::Doc(meta), Flat::new(doc));
        self.pasted = Some(text.to_owned());
    }
}

impl ReadmdApp {
    /// Ctrl+V：把剪貼簿裡的 Markdown 原始碼貼進目前的分頁並顯示（`paste_markdown`）。
    /// 只對沒有檔案的分頁有效，正在讀檔案時不會把它的內容換掉；貼上的分頁可以再貼一次蓋掉。
    pub(super) fn paste_markdown(&mut self, text: &str) {
        let tab = &mut self.win.tabs[self.win.active];
        if tab.path.is_some() {
            return;
        }
        if text.trim().is_empty() {
            self.win.status_message = Some("剪貼簿沒有文字可以貼上".to_owned());
            return;
        }
        tab.set_pasted(text);
        tab.pending_spot = None;
        tab.pending_anchor = None;
        tab.set_scroll = Some(0.0);
        // 設定面板蓋著的話，貼了也看不到
        self.win.settings_open = false;
        self.win.status_message = None;
        self.win.hover_link = None;
        self.after_rerender();
    }

    /// 開始問這個分頁要不要存。先切過去，使用者才看得到被問的是哪一個（貼上的分頁名稱都一樣）。
    pub(super) fn start_ask(&mut self, tab: u64, goal: Goal) {
        if let Some(index) = self.win.tabs.iter().position(|t| t.id == tab) {
            self.activate(index);
        }
        self.win.ask = Some(SaveAsk {
            tab,
            goal,
            picking: false,
        });
    }

    /// 畫存檔的詢問和通知（有的話），並處理回答。
    pub(super) fn save_dialogs(&mut self, ctx: &egui::Context) {
        let palette = self.theme.palette();
        if let Some((title, text)) = &self.win.notice {
            if save_dialog::notice(ctx, palette, title, text) {
                self.win.notice = None;
            }
            return;
        }
        let Some(ask) = &self.win.ask else {
            return;
        };
        if ask.picking {
            return; // 系統的存檔對話框開著，這個視窗本來就點不到
        }
        let Some(tab) = self.win.tabs.iter().find(|t| t.id == ask.tab) else {
            self.win.ask = None; // 分頁被拖去別的視窗了
            return;
        };
        match save_dialog::ask(ctx, palette, &tab.display_name()) {
            None => {}
            // 取消：整個關閉動作作罷，分頁（和視窗）留著
            Some(Answer::Cancel) => self.win.ask = None,
            Some(Answer::Discard) => self.after_ask(ctx, true),
            Some(Answer::Save) => self.pick_save_path(ctx),
        }
    }

    /// 開存檔對話框。起始資料夾用最近一個有檔案的分頁的，沒有就用「文件」資料夾：
    /// 只給檔名的話對話框會落在行程的工作目錄，從檔案總管啟動時那是個說不準的地方。
    fn pick_save_path(&mut self, ctx: &egui::Context) {
        if let Some(ask) = &mut self.win.ask {
            ask.picking = true;
        }
        if cfg!(test) {
            return; // 測試不開真的對話框，直接呼叫 `save_picked`
        }
        let dir = self
            .win
            .tabs
            .iter()
            .rev()
            .find_map(|t| t.base_dir())
            .or_else(win32::documents_dir);
        let sender = self.sender.clone();
        let ctx = ctx.clone();
        let window = self.win.id;
        win32::save_file(self.win.hwnd, dir, DEFAULT_FILE_NAME, move |picked| {
            let _ = sender.send(Incoming::SavePicked(window, picked));
            super::wake(&ctx);
        });
    }

    /// 存檔對話框有結果了（正在處理的視窗就是當初問的那個）。
    pub(super) fn save_picked(&mut self, ctx: &egui::Context, picked: Option<PathBuf>) {
        let Some(ask) = &self.win.ask else {
            return;
        };
        if !ask.picking {
            return;
        }
        let tab = ask.tab;
        let Some(path) = picked else {
            // 存檔對話框按取消 ＝ 整個關閉動作取消，分頁留著
            self.win.ask = None;
            return;
        };
        match self.save_pasted_tab(tab, &path) {
            Ok(()) => self.after_ask(ctx, false),
            Err(error) => {
                self.win.ask = None;
                self.win.notice = Some(("寫入失敗".to_owned(), format!("無法儲存檔案：\n{error}")));
            }
        }
    }

    /// 把貼上的內容寫進 `path`。寫成功之後這個分頁就是一般的檔案分頁：從磁碟讀回來
    /// （狀態列的路徑、大小、修改時間才是真的），之後會被監看、也會寫進還原清單。
    fn save_pasted_tab(&mut self, tab: u64, path: &Path) -> std::io::Result<()> {
        let Some(index) = self.win.tabs.iter().position(|t| t.id == tab) else {
            return Ok(());
        };
        let text = self.win.tabs[index].pasted.clone().unwrap_or_default();
        std::fs::write(path, tabs::text_to_save(&text))?;
        let path = tabs::abspath(path);
        // 存到別的分頁已經開著的路徑（對話框問過要不要取代）：那個分頁的內容是舊的，下次切過去重讀
        if let Some(other) = self.index_of_path(&path) {
            self.win.tabs[other].stale = true;
        }
        let saved = &mut self.win.tabs[index];
        saved.path = Some(path);
        saved.pasted = None;
        self.load_tab(index);
        self.sync_watch();
        Ok(())
    }

    /// 這個分頁問完了（存好了，或選了「不儲存」）：接著做原本要做的事。
    fn after_ask(&mut self, ctx: &egui::Context, discarded: bool) {
        let Some(ask) = self.win.ask.take() else {
            return;
        };
        match ask.goal {
            Goal::CloseTab => {
                if let Some(index) = self.win.tabs.iter().position(|t| t.id == ask.tab) {
                    self.close_tab_now(ctx, index);
                }
            }
            Goal::CloseWindow { mut answered } => {
                if discarded {
                    answered.push(ask.tab);
                }
                self.close_window_asking(ctx, answered);
            }
        }
    }
}
