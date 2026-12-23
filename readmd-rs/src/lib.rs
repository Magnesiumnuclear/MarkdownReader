//! readmd：Markdown 閱讀器（MarkdownReader）核心子集的 Rust 移植版。
//!
//! 純邏輯模組（不碰 GUI）放在這裡，執行檔與測試共用。

pub mod app;
pub mod autolink;
pub mod codepage;
pub mod config;
pub mod document;
pub mod drag;
pub mod fonts;
pub mod frontmatter;
pub mod highlight;
mod html_entities;
pub mod icons;
pub mod ipc;
pub mod layout;
pub mod link_dialog;
pub mod links;
pub mod markdown;
pub mod pages;
pub mod powershell;
pub mod pytext;
pub mod save_dialog;
pub mod search;
pub mod settings;
pub mod settings_panel;
pub mod slug;
pub mod spaced_paths;
pub mod tabs;
pub mod theme;
pub mod title_bar;
pub mod watch;
pub mod win32;
pub mod wrap;
