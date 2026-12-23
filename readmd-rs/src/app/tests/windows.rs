//! 多視窗、把分頁拖出去、貼上 Markdown 與關閉前的存檔詢問。

use super::*;
use crate::app::tabdrag::Landing;

const QUESTION: &str = "分頁「貼上的內容」的內容尚未儲存，要存成檔案嗎？";
const PASTED: &str = "# 貼上標題\n\n貼上的內文。\n";
const DETACH: Landing = Landing::Detach {
    cursor: (500, 400),
    scale: 1.0,
};

/// 開著 a.md、b.md、c.md 三個分頁（作用中的是 c.md），另外還有 d、e、f 三個檔案可以開。
fn three(name: &str, prefs: &Prefs) -> Window {
    let files = [
        ("a.md", "# 甲\n"),
        ("b.md", "# 乙\n"),
        ("c.md", "# 丙\n"),
        ("d.md", "# 丁\n"),
        ("e.md", "# 戊\n"),
        ("f.md", "# 己\n"),
    ];
    let mut window = Window::open(name, &files, prefs);
    for file in ["b.md", "c.md"] {
        let path = window.folder.join(file);
        window.app.open_path(&path, None);
        window.settle();
    }
    window
}

fn tab_id(window: &Window, name: &str) -> u64 {
    let tab = window
        .app
        .win
        .tabs
        .iter()
        .find(|t| t.display_name() == name);
    tab.unwrap_or_else(|| panic!("這個視窗沒有「{name}」")).id
}

fn names_of(window: &Window, id: u64) -> Vec<String> {
    let win = window.app.window(id).expect("沒有這個視窗");
    win.tabs.iter().map(Tab::display_name).collect()
}

fn paste(window: &mut Window, text: &str) {
    window.step(vec![egui::Event::Paste(text.to_owned())]);
    window.settle();
}

/// 視窗系統要求關閉正在畫的那個視窗（按標題列的叉、Alt+F4 最後都走到這裡）。
fn request_close(window: &mut Window) {
    window.closing = true;
    window.step(vec![]);
    window.closing = false;
    let commands = std::mem::take(&mut window.commands);
    window.settle();
    window.commands = commands;
}

/// 把 b.md 拆成第二個視窗，回傳它的編號。
fn tear_off(window: &mut Window, name: &str) -> u64 {
    let ctx = window.ctx.clone();
    let tab = tab_id(window, name);
    window.app.apply_drop(&ctx, tab, DETACH);
    window.app.others.last().expect("沒有開出新視窗").id
}

fn forward(window: &mut Window, file: &str) {
    let path = window.folder.join(file).display().to_string();
    window.app.sender.send(Incoming::Open(path)).unwrap();
    let target = window.target.take();
    window.step(vec![]);
    window.target = target;
}

fn saved_tabs(window: &Window) -> Vec<String> {
    let saved = window.app.settings.get_list(settings::KEY_OPEN_TABS);
    let name = |path: &String| tabs::display_name(Path::new(path));
    saved.iter().map(name).collect()
}

const CTRL: Modifiers = Modifiers::COMMAND;

// ------------------------------------------------------------ 貼上

#[test]
fn pasting_fills_a_tab_without_a_file_and_nothing_else() {
    let mut window = three("paste", &Prefs::default());
    // 正在讀檔案：貼上不會把它換掉
    paste(&mut window, PASTED);
    assert_eq!(window.current().0, "c.md");
    assert!(window.app.win.tabs.iter().all(|t| t.pasted.is_none()));
    assert!(window.find("貼上標題").is_none());

    window.key(CTRL, Key::T);
    // 只有空白：不動分頁，只說一聲
    paste(&mut window, " \n\t");
    assert_eq!(window.current().0, "新分頁");
    let message = window.app.win.status_message.as_deref();
    assert_eq!(message, Some("剪貼簿沒有文字可以貼上"));
    // 搜尋框裡的 Ctrl+V 是貼進搜尋框
    window.key(CTRL, Key::F);
    paste(&mut window, PASTED);
    assert_eq!(window.current().0, "新分頁");
    window.key(Modifiers::NONE, Key::Escape);
    assert!(!window.app.win.find.visible);

    // 設定面板蓋著也貼得進去，而且會收起來讓人看到
    window.click_title(SETTINGS);
    assert!(window.app.win.settings_open);
    paste(&mut window, PASTED);
    assert!(!window.app.win.settings_open);
    assert_eq!(window.current().0, tabs::PASTED_NAME);
    assert!(window.find("貼上標題").is_some());
    assert_eq!(window.app.win.status_message, None);
    let title = tabs::window_title(Some(tabs::PASTED_NAME));
    assert_eq!(window.app.win.title, title);
    // 狀態列的字數照貼上的內容算，沒有檔案路徑
    let chars = PASTED.chars().count();
    let (path, status) = window.app.status_text();
    assert!(status.contains(&format!("{chars} 字")), "{status}");
    assert_eq!(path, None);

    // 再貼一次是蓋掉，不是多開一個
    paste(&mut window, "# 第二次\n");
    assert!(window.find("第二次").is_some() && window.find("貼上標題").is_none());
    assert_eq!(window.names().len(), 4);
    // 貼上的分頁不進還原清單、也不監看
    window.app.prefs.restore_tabs = true;
    window.app.save_window_state();
    assert_eq!(saved_tabs(&window), ["a.md", "b.md", "c.md"]);
}

#[test]
fn closing_a_pasted_tab_asks_first_and_every_answer_is_honoured() {
    let mut window = three("ask", &Prefs::default());
    let ctx = window.ctx.clone();
    window.key(CTRL, Key::T);
    paste(&mut window, PASTED);

    // 取消：分頁留著，也不記進「最近關閉」
    window.key(CTRL, Key::W);
    assert!(window.find(QUESTION).is_some());
    // 問的時候快捷鍵都留給對話框
    window.key(CTRL, Key::T);
    assert_eq!(window.names().len(), 4);
    // 還沒選「儲存」就送來的存檔結果（上一次問剩下的）不算數
    let stray = window.folder.join("stray.md");
    window.app.save_picked(&ctx, Some(stray.clone()));
    window.settle();
    assert!(!stray.exists());
    assert!(window.find(QUESTION).is_some());
    window.key(Modifiers::NONE, Key::Escape);
    assert!(window.find(QUESTION).is_none());
    assert_eq!(window.current().0, tabs::PASTED_NAME);
    assert!(window.app.win.closed.is_empty());

    // 不儲存：關掉，但「重新開啟」找得回來
    window.key(CTRL, Key::W);
    window.click_text("不儲存");
    assert_eq!(window.names(), ["a.md", "b.md", "c.md"]);
    window.key(CTRL | Modifiers::SHIFT, Key::T);
    assert_eq!(window.current().0, tabs::PASTED_NAME);
    assert!(window.find("貼上標題").is_some());

    // 儲存，但存檔對話框按了取消：整個關閉作罷
    window.key(CTRL, Key::W);
    window.key(Modifiers::NONE, Key::Enter);
    assert!(window.find(QUESTION).is_none(), "這時是系統的存檔對話框");
    assert!(window.app.win.ask.is_some());
    window.app.save_picked(&ctx, None);
    window.settle();
    assert!(window.app.win.ask.is_none());
    assert_eq!(window.current().0, tabs::PASTED_NAME);

    // 寫不進去：說一聲，分頁留著
    window.key(CTRL, Key::W);
    window.key(Modifiers::NONE, Key::Enter);
    let nowhere = window.folder.join("沒有這個資料夾").join("x.md");
    window.app.save_picked(&ctx, Some(nowhere));
    window.settle();
    assert!(window.find("寫入失敗").is_some());
    assert_eq!(window.current().0, tabs::PASTED_NAME);
    window.key(Modifiers::NONE, Key::Enter);
    assert!(window.find("寫入失敗").is_none());
    assert_eq!(window.names().len(), 4, "Enter 只關通知");
    assert!(window.app.win.ask.is_none());

    // 存成功：寫進檔案、分頁關掉，「重新開啟」開的是那個檔案
    window.key(CTRL, Key::W);
    window.key(Modifiers::NONE, Key::Enter);
    let out = window.folder.join("out.md");
    window.app.save_picked(&ctx, Some(out.clone()));
    window.settle();
    let written = std::fs::read_to_string(&out).unwrap();
    assert_eq!(written, tabs::text_to_save(PASTED));
    assert_eq!(window.names(), ["a.md", "b.md", "c.md"]);
    window.key(CTRL | Modifiers::SHIFT, Key::T);
    assert_eq!(window.current().0, "out.md");
    assert!(window.app.win.tabs[window.app.win.active].pasted.is_none());
}

#[test]
fn saving_over_an_open_file_refreshes_the_tab_that_shows_it() {
    let mut window = three("overwrite", &Prefs::default());
    let ctx = window.ctx.clone();
    window.key(CTRL, Key::T);
    paste(&mut window, PASTED);
    window.key(CTRL, Key::W);
    window.key(Modifiers::NONE, Key::Enter);
    let target = window.folder.join("c.md");
    window.app.save_picked(&ctx, Some(target));
    window.settle();
    // 貼上的分頁關了，回到 c.md：它顯示的是剛存進去的內容
    assert_eq!(window.names(), ["a.md", "b.md", "c.md"]);
    window.app.activate(2);
    window.settle();
    assert!(window.find("貼上標題").is_some());
    assert!(window.find("丙").is_none());
}

#[test]
fn closing_the_window_asks_about_each_pasted_tab_and_cancel_keeps_it_open() {
    let prefs = Prefs {
        restore_tabs: true,
        ..Prefs::default()
    };
    let mut window = three("close-ask", &prefs);
    for text in ["# 第一份\n", "# 第二份\n"] {
        window.key(CTRL, Key::T);
        paste(&mut window, text);
    }
    window.app.activate(0);
    window.settle();

    request_close(&mut window);
    let commands = &window.commands;
    assert!(
        commands.contains(&ViewportCommand::CancelClose),
        "{commands:?}"
    );
    // 切到被問的那個分頁（名稱都一樣，要看內容才知道是哪一個）
    assert!(window.find(QUESTION).is_some() && window.find("第一份").is_some());
    // 還在問的時候又按了一次關閉：繼續等回答
    request_close(&mut window);
    assert!(window.commands.contains(&ViewportCommand::CancelClose));
    assert!(window.find("第一份").is_some());
    window.click_text("不儲存");
    assert!(window.find(QUESTION).is_some() && window.find("第二份").is_some());
    window.click_text("取消");
    assert!(!window.app.quitting && window.app.win.ask.is_none());
    assert_eq!(window.names().len(), 5);
    assert!(saved_tabs(&window).is_empty(), "沒關成，不該存");

    // 再關一次從頭問。第一份存成檔案（存好的不再問），第二份不存；都回答了才真的關
    request_close(&mut window);
    assert!(window.find("第一份").is_some());
    window.key(Modifiers::NONE, Key::Enter);
    let ctx = window.ctx.clone();
    let first = window.folder.join("first.md");
    window.app.save_picked(&ctx, Some(first.clone()));
    window.settle();
    assert_eq!(std::fs::read_to_string(&first).unwrap(), "# 第一份\n");
    assert!(window.find(QUESTION).is_some() && window.find("第二份").is_some());
    assert!(!window.app.quitting);
    window.click_text("不儲存");
    assert!(window.app.quitting);
    let commands = &window.commands;
    assert!(commands.contains(&ViewportCommand::Close), "{commands:?}");
    // 存成檔案的那一份進了還原清單，沒存的沒有
    assert_eq!(saved_tabs(&window), ["a.md", "b.md", "c.md", "first.md"]);
}

// ------------------------------------------------------------ 多視窗

#[test]
fn a_tab_torn_off_gets_its_own_window_and_can_be_merged_back() {
    let prefs = Prefs {
        restore_tabs: true,
        ..Prefs::default()
    };
    let mut window = three("tear", &prefs);
    let ctx = window.ctx.clone();
    let b = tab_id(&window, "b.md");
    let second = tear_off(&mut window, "b.md");
    assert_eq!(window.app.win.id, FIRST_WINDOW);
    assert_eq!(window.names(), ["a.md", "c.md"]);
    assert_eq!(window.current().0, "c.md");
    assert_eq!(names_of(&window, second), ["b.md"]);
    assert_eq!(window.app.last_active, second);
    // 交給框架的設定每一幀都一樣（不一樣的話框架會照著去搬視窗）
    let registered = window.app.child_windows();
    assert_eq!(registered.len(), 1);
    assert_eq!(registered[0].0, second);
    assert_eq!(registered[0].2.title, window.app.child_windows()[0].2.title);

    // 新視窗畫得出來
    window.target = Some(second);
    window.settle();
    assert_eq!(window.app.win.id, second);
    assert!(window.find("乙").is_some() && window.find("丙").is_none());
    // 只剩一個分頁：拆不出去
    window.app.apply_drop(&ctx, b, DETACH);
    assert_eq!(window.app.others.len(), 1);
    assert_eq!(window.names(), ["b.md"]);

    // 併回第一個視窗、插在作用中分頁的位置；搜尋列收起來，空了的視窗跟著關掉
    window.target = None;
    window.settle();
    window.app.activate(0);
    window.key(CTRL, Key::F);
    assert!(window.app.win.find.visible);
    assert!(window.app.switch_to(second));
    let merge = |index| Landing::Merge {
        window: FIRST_WINDOW,
        index,
    };
    window.app.apply_drop(&ctx, b, merge(0));
    assert_eq!(window.app.win.id, FIRST_WINDOW);
    assert!(window.app.others.is_empty());
    assert!(window.app.child_windows().is_empty());
    // 搬空的視窗不寫還原清單：寫了會把還有分頁的視窗要存的蓋掉
    assert!(saved_tabs(&window).is_empty());
    window.settle();
    assert_eq!(window.names(), ["b.md", "a.md", "c.md"]);
    assert_eq!(window.current().0, "b.md");
    assert!(!window.app.win.find.visible);
    assert!(!window.app.quitting && window.app.root_window() == FIRST_WINDOW);
    assert_eq!(window.app.last_active, FIRST_WINDOW);

    // 併到自己、併到已經不在的視窗：不動
    window.app.apply_drop(&ctx, b, merge(2));
    let gone = Landing::Merge {
        window: second,
        index: 2,
    };
    window.app.apply_drop(&ctx, b, gone);
    assert_eq!(window.names(), ["b.md", "a.md", "c.md"]);

    // 插在中間、插在最後（位置超過分頁數）
    for (index, expected) in [(1, ["a.md", "b.md", "c.md"]), (9, ["a.md", "c.md", "b.md"])] {
        let other = tear_off(&mut window, "b.md");
        assert!(window.app.switch_to(other));
        window.app.apply_drop(&ctx, b, merge(index));
        assert_eq!(window.names(), expected);
        assert_eq!(window.current().0, "b.md");
    }

    // 來源還有別的分頁：它留著；併進去的視窗是使用者接著要看的，轉交來的檔案之後開在那裡
    let other = tear_off(&mut window, "b.md");
    window.app.last_active = FIRST_WINDOW;
    let a = tab_id(&window, "a.md");
    let into_other = Landing::Merge {
        window: other,
        index: 0,
    };
    window.app.apply_drop(&ctx, a, into_other);
    assert_eq!(window.app.win.id, FIRST_WINDOW);
    assert_eq!(window.names(), ["c.md"]);
    assert_eq!(names_of(&window, other), ["a.md", "b.md"]);
    assert_eq!(window.app.last_active, other);
}

#[test]
fn moving_a_pasted_tab_to_another_window_never_asks() {
    let mut window = three("move-pasted", &Prefs::default());
    window.key(CTRL, Key::T);
    paste(&mut window, PASTED);
    let second = tear_off(&mut window, tabs::PASTED_NAME);
    assert!(window.app.win.ask.is_none());
    assert_eq!(names_of(&window, second), [tabs::PASTED_NAME]);
    // 關那個視窗才問
    window.target = Some(second);
    window.settle();
    assert!(window.find("貼上標題").is_some());
    request_close(&mut window);
    assert!(window.find(QUESTION).is_some());
    assert_eq!(window.app.win.id, second);
    window.click_text("不儲存");
    assert_eq!(window.app.win.id, FIRST_WINDOW);
    assert!(window.app.others.is_empty() && !window.app.quitting);
}

#[test]
fn the_first_window_hides_while_others_stay_and_the_last_one_quits() {
    let prefs = Prefs {
        restore_tabs: true,
        ..Prefs::default()
    };
    let mut window = three("close-order", &prefs);
    let second = tear_off(&mut window, "b.md");

    // 第一個視窗關了：還有別的視窗，它只是藏起來
    request_close(&mut window);
    let commands = &window.commands;
    assert!(
        commands.contains(&ViewportCommand::CancelClose),
        "{commands:?}"
    );
    assert!(
        commands.contains(&ViewportCommand::Visible(false)),
        "{commands:?}"
    );
    assert!(!window.app.quitting);
    assert_eq!(window.app.win.id, second);
    assert!(window.app.others.is_empty());
    assert_eq!(window.app.last_active, second);
    assert_eq!(saved_tabs(&window), ["a.md", "c.md"]);
    assert_eq!(window.app.root_window(), 0);

    // 藏著的第一個視窗又被要求關閉：不能走，也不畫東西
    request_close(&mut window);
    assert!(window.commands.contains(&ViewportCommand::CancelClose));
    assert!(!window.app.quitting);
    assert!(window.find("乙").is_none());

    // 轉交來的檔案開在還在的視窗
    forward(&mut window, "d.md");
    assert_eq!(names_of(&window, second), ["b.md", "d.md"]);

    // 最後一個視窗關了：整個程式結束，還原清單是它的
    window.target = Some(second);
    request_close(&mut window);
    assert!(window.app.quitting);
    let commands = &window.commands;
    assert!(commands.contains(&ViewportCommand::Close), "{commands:?}");
    assert_eq!(saved_tabs(&window), ["b.md", "d.md"]);
    // 結束時不再存第二次（存了會蓋掉最後關的那個視窗的）
    window.app.win.tabs.truncate(1);
    eframe::App::on_exit(&mut window.app, None);
    assert_eq!(saved_tabs(&window), ["b.md", "d.md"]);
}

#[test]
fn closing_another_window_leaves_the_first_one_alone() {
    let prefs = Prefs {
        restore_tabs: true,
        ..Prefs::default()
    };
    let mut window = three("close-second", &prefs);
    let second = tear_off(&mut window, "b.md");
    window.target = Some(second);
    request_close(&mut window);
    assert_eq!(window.app.win.id, FIRST_WINDOW);
    assert!(window.app.others.is_empty());
    assert!(!window.app.quitting && window.app.root_window() == FIRST_WINDOW);
    assert_eq!(window.app.last_active, FIRST_WINDOW);
    assert_eq!(saved_tabs(&window), ["b.md"]);
    // 已經關掉的視窗，框架晚一步再叫它畫：什麼都不做
    window.settle();
    assert_eq!(window.app.win.id, FIRST_WINDOW);
    assert!(window.find("乙").is_none());
    // 沒經過關視窗就結束（系統直接要程式走）：這時才補存
    window.target = None;
    eframe::App::on_exit(&mut window.app, None);
    assert_eq!(saved_tabs(&window), ["a.md", "c.md"]);
}

#[test]
fn forwarded_files_open_in_the_window_used_last() {
    let mut window = three("forward", &Prefs::default());
    let second = tear_off(&mut window, "b.md");
    // 啟動時開的檔案自己算一批，等它過去
    window.app.burst = BurstRouter::default();
    forward(&mut window, "d.md");
    assert_eq!(names_of(&window, second), ["b.md", "d.md"]);
    assert_eq!(names_of(&window, FIRST_WINDOW), ["a.md", "c.md"]);
    // 同一批接著送來的跟著第一個走，就算這時使用者已經切到別的視窗
    window.app.last_active = FIRST_WINDOW;
    forward(&mut window, "e.md");
    assert_eq!(names_of(&window, second), ["b.md", "d.md", "e.md"]);

    // 新的一批：開在現在用的視窗
    window.app.burst = BurstRouter::default();
    forward(&mut window, "f.md");
    assert_eq!(names_of(&window, FIRST_WINDOW), ["a.md", "c.md", "f.md"]);
    assert_eq!(names_of(&window, second).len(), 3);

    // 這一批的視窗中途關了：之後送來的當成新的一批，開在還在的視窗並切過去
    window.app.burst = BurstRouter::default();
    window.app.last_active = second;
    forward(&mut window, "a.md");
    assert!(window.app.burst.rendering());
    window.target = Some(second);
    request_close(&mut window);
    window.target = None;
    assert!(!window.app.burst.rendering());
    forward(&mut window, "d.md");
    assert_eq!(window.app.win.id, FIRST_WINDOW);
    assert_eq!(window.names(), ["a.md", "c.md", "f.md", "d.md"]);
    assert_eq!(window.current().0, "d.md");
}

#[test]
fn dialog_results_go_back_to_the_window_that_asked() {
    let mut window = three("dialogs", &Prefs::default());
    let second = tear_off(&mut window, "b.md");
    // 第二個視窗貼了東西、關分頁時選了儲存，正在等存檔對話框
    window.target = Some(second);
    window.settle();
    window.key(CTRL, Key::T);
    paste(&mut window, PASTED);
    window.key(CTRL, Key::W);
    window.key(Modifiers::NONE, Key::Enter);
    // 結果送回來時，正在處理的是第一個視窗
    window.target = None;
    window.settle();
    assert_eq!(window.app.win.id, FIRST_WINDOW);
    let out = window.folder.join("out.md");
    let send = |window: &mut Window, event| {
        window.app.sender.send(event).unwrap();
        window.step(vec![]);
        assert!(window.app.switch_to(FIRST_WINDOW));
    };
    send(&mut window, Incoming::SavePicked(second, Some(out.clone())));
    assert_eq!(std::fs::read_to_string(&out).unwrap(), PASTED);
    assert_eq!(names_of(&window, second), ["b.md"]);
    // 開檔對話框也一樣
    let picked = window.folder.join("d.md");
    send(&mut window, Incoming::Picked(second, Some(picked.clone())));
    assert_eq!(names_of(&window, second), ["b.md", "d.md"]);
    assert_eq!(names_of(&window, FIRST_WINDOW), ["a.md", "c.md"]);
    // 問的那個視窗已經關了：結果不要了，不能開到別的視窗去
    send(&mut window, Incoming::Picked(99, Some(picked)));
    send(&mut window, Incoming::SavePicked(99, Some(out)));
    assert_eq!(names_of(&window, FIRST_WINDOW), ["a.md", "c.md"]);
    assert_eq!(names_of(&window, second), ["b.md", "d.md"]);
}

#[test]
fn changed_files_reload_in_every_window() {
    let mut window = three("reload", &Prefs::default());
    let second = tear_off(&mut window, "b.md");
    window.target = Some(second);
    window.settle();
    assert!(window.find("乙").is_some());
    // 外部事件只在第一個視窗那一輪收，那時正在處理的也是第一個視窗
    window.target = None;
    window.settle();
    assert_eq!(window.app.win.id, FIRST_WINDOW);
    std::fs::write(window.folder.join("b.md"), "# 乙改過了\n\n多一段。\n").unwrap();
    window.app.sender.send(Incoming::FilesChanged).unwrap();
    window.step(vec![]);
    window.target = Some(second);
    window.settle();
    assert!(window.find("乙改過了").is_some());
    // 兩個視窗的檔案都在監看的清單裡
    let watched: Vec<String> = window
        .app
        .windows()
        .flat_map(|w| &w.tabs)
        .map(Tab::display_name)
        .collect();
    assert_eq!(watched.len(), 3);
}

#[test]
fn pinning_is_per_window_and_new_windows_follow_the_last_choice() {
    let mut window = three("pin-each", &Prefs::default());
    let second = tear_off(&mut window, "b.md");
    window.target = Some(second);
    window.settle();
    window.key(CTRL, Key::P);
    assert!(window.app.win.pinned && window.saved().always_on_top);
    assert!(!window.app.window(FIRST_WINDOW).unwrap().pinned);
    // 之後拆出來的視窗照最後一次的選擇
    window.target = None;
    window.settle();
    let third = tear_off(&mut window, "c.md");
    let third = window.app.window(third).unwrap();
    assert!(third.pinned);
    assert_eq!(
        third.builder.as_ref().unwrap().window_level,
        Some(egui::WindowLevel::AlwaysOnTop)
    );
}

#[test]
fn hiding_from_capture_covers_every_window_at_once() {
    let mut window = three("capture-all", &Prefs::default());
    let second = tear_off(&mut window, "b.md");
    // 測試裡沒有真的視窗，藏不起來；所以從「都藏著」開始，按一下全部恢復
    for win in window.app.windows_mut() {
        win.capture_hidden = true;
    }
    window.app.prefs.exclude_from_capture = true;
    window.click_title(CAPTURE);
    assert!(!window.app.win.capture_hidden && !window.saved().exclude_from_capture);
    assert!(!window.app.window(second).unwrap().capture_hidden);
    // 這個視窗沒藏成的話，別的視窗不跟著動
    let other = window.app.windows_mut().find(|w| w.id == second).unwrap();
    other.capture_hidden = true;
    window.click_title(CAPTURE);
    assert!(!window.app.win.capture_hidden);
    assert!(window.app.window(second).unwrap().capture_hidden);
    // 換成真的視窗（沒有顯示）：按一下，每個視窗都真的藏起來
    #[cfg(windows)]
    {
        let real = [win32::TestWindow::new(), win32::TestWindow::new()];
        for (win, real) in window.app.windows_mut().zip(&real) {
            win.hwnd = Some(real.0);
            win.capture_hidden = false;
        }
        window.click_title(CAPTURE);
        assert!(window.app.windows().all(|w| w.capture_hidden));
        assert!(window.saved().exclude_from_capture);
        for win in window.app.windows_mut() {
            win.hwnd = None;
        }
    }
}

#[test]
fn settings_changed_in_one_window_reach_the_others() {
    let mut window = three("shared", &Prefs::default());
    let second = tear_off(&mut window, "b.md");
    // 第二個視窗開著搜尋列、游標不在開頭
    window.target = Some(second);
    window.settle();
    window.key(CTRL, Key::F);
    assert!(window.app.win.find.visible);
    window.app.win.tabs[0].cursor = Position { unit: 1, char: 0 };
    // 在第一個視窗改字級：第二個視窗也重新渲染（搜尋從文件開頭重算）
    window.target = None;
    window.settle();
    window.key(CTRL, Key::Equals);
    let other = window.app.window(second).unwrap();
    assert_eq!(other.tabs[0].cursor, Position::default());
}

// ------------------------------------------------------------ 拖曳

fn pointer(pos: Pos2, pressed: bool) -> egui::Event {
    egui::Event::PointerButton {
        pos,
        button: egui::PointerButton::Primary,
        pressed,
        modifiers: Modifiers::NONE,
    }
}

#[test]
fn pressing_a_tab_switches_to_it_and_moving_starts_a_drag() {
    let mut window = three("drag", &Prefs::default());
    let pos = window.find("a.md").expect("分頁列上沒有 a.md").center();
    window.step(vec![egui::Event::PointerMoved(pos)]);
    window.step(vec![pointer(pos, true)]);
    assert_eq!(window.current().0, "a.md", "按下就切過去，不等放開");
    assert!(window.app.win.drag.is_none(), "還沒動，不算拖");
    let moved = pos + vec2(60.0, 0.0);
    window.step(vec![egui::Event::PointerMoved(pos + vec2(30.0, 0.0))]);
    window.step(vec![egui::Event::PointerMoved(moved)]);
    assert!(window.app.win.drag.is_some());
    // 拖到一半用快捷鍵關掉被拖的分頁：拖曳跟著收掉
    window.step(vec![egui::Event::Key {
        key: Key::W,
        physical_key: None,
        pressed: true,
        repeat: false,
        modifiers: CTRL,
    }]);
    assert!(window.app.win.drag.is_none());
    assert_eq!(window.names(), ["b.md", "c.md"]);
    window.step(vec![pointer(moved, false)]);
    window.settle();

    // 放開：測試裡沒有真的視窗可以量位置，當成什麼都沒發生
    // （作用中的 b.md 在標題列上也有，找 c.md 才一定是分頁）
    let pos = window.find("c.md").expect("分頁列上沒有 c.md").center();
    window.step(vec![egui::Event::PointerMoved(pos)]);
    window.step(vec![pointer(pos, true)]);
    window.step(vec![egui::Event::PointerMoved(pos + vec2(30.0, 0.0))]);
    window.step(vec![egui::Event::PointerMoved(pos + vec2(60.0, 0.0))]);
    assert!(window.app.win.drag.is_some());
    window.step(vec![pointer(pos + vec2(60.0, 0.0), false)]);
    assert!(window.app.win.drag.is_none() && window.app.pending_drop.is_none());
    assert_eq!(window.names(), ["b.md", "c.md"]);
    assert_eq!(window.current().0, "c.md");
}

/// 指示線兩端三角帽的尖端 x。
fn marker_tips(window: &Window) -> Vec<f32> {
    let accent = window.app.theme.palette().accent;
    let tip = |shape: &egui::Shape| match shape {
        egui::Shape::Path(path) if path.points.len() == 3 && path.fill == accent => {
            Some(path.points[2].x)
        }
        _ => None,
    };
    window.shapes.iter().filter_map(tip).collect()
}

#[test]
fn the_insert_marker_sits_on_the_gap_the_tab_would_land_in() {
    let mut window = three("marker", &Prefs::default());
    assert!(marker_tips(&window).is_empty());
    let bar = window.app.win.bar.as_ref().expect("分頁列的位置沒有記下來");
    assert_eq!(bar.bar[3] - bar.bar[1], TAB_HEIGHT as i32);
    assert_eq!((bar.bar[0], bar.bar[2]), (0, 980));
    let centers: Vec<f32> = bar.centers.iter().map(|x| *x as f32).collect();
    assert_eq!(centers.len(), 3);
    // 三個分頁的名稱一樣長、一樣寬
    let half = (centers[1] - centers[0]) / 2.0;
    assert!(half > 20.0 && centers[2] - centers[1] == half * 2.0);
    for (index, x) in [
        (0, centers[0] - half),
        (1, centers[0] + half),
        (2, centers[1] + half),
        (3, centers[2] + half),
        (9, centers[2] + half),
    ] {
        window.app.win.insert_marker = Some(index);
        window.step(vec![]);
        assert_eq!(marker_tips(&window), [x, x], "第 {index} 個之前");
    }
    window.app.win.insert_marker = None;
    window.step(vec![]);
    assert!(marker_tips(&window).is_empty());
}

// ------------------------------------------------------------ 外殼

/// 把主程式從測試視窗裡換出來（原地留一個空的）。
fn take_app(window: &mut Window) -> ReadmdApp {
    let (sender, inbox) = std::sync::mpsc::channel();
    let startup = Startup {
        paths: Vec::new(),
        settings: Settings::in_memory(),
        inbox,
        sender,
        server: None,
    };
    let creation = eframe::CreationContext::_new_kittest(window.ctx.clone());
    std::mem::replace(&mut window.app, ReadmdApp::new(&creation, startup))
}

#[test]
fn the_shell_hands_every_window_to_the_framework_each_frame() {
    let mut window = three("shell", &Prefs::default());
    let second = tear_off(&mut window, "b.md");
    assert!(window.app.window(second).unwrap().bar.is_none());
    let mut shell = take_app(&mut window).into_shell();
    let ctx = window.ctx.clone();
    // 和真的執行時一樣：其他視窗不是嵌在第一個視窗裡，而是登記給框架、由框架另外叫它畫
    ctx.set_embed_viewports(false);
    let screen = Rect::from_min_size(Pos2::ZERO, vec2(980.0, 760.0));
    let mut texts = Vec::new();
    for _ in 0..4 {
        let input = egui::RawInput {
            screen_rect: Some(screen),
            ..Default::default()
        };
        let mut output = ctx.run_ui(input, |ui| {
            let ctx = ui.ctx().clone();
            eframe::App::logic(&mut shell, &ctx, &mut window.frame);
            eframe::App::ui(&mut shell, ui, &mut window.frame);
        });
        output.textures_delta.clear();
        let registered: Vec<_> = output
            .viewport_output
            .iter()
            .filter_map(|(id, viewport)| Some((*id, viewport.viewport_ui_cb.clone()?)))
            .collect();
        assert_eq!(registered.len(), 1, "每一幀都要登記，沒登記的框架會關掉");
        for (viewport_id, draw) in registered {
            let mut input = egui::RawInput {
                viewport_id,
                screen_rect: Some(screen),
                ..Default::default()
            };
            input.viewports.entry(viewport_id).or_default();
            let mut output = ctx.run_ui(input, |ui| draw(ui));
            output.textures_delta.clear();
            texts = output
                .shapes
                .iter()
                .filter_map(|clipped| match &clipped.shape {
                    egui::Shape::Text(text) => Some(text.galley.text().to_owned()),
                    _ => None,
                })
                .collect();
        }
    }
    assert!(texts.iter().any(|text| text == "乙"), "{texts:?}");
    assert!(!texts.iter().any(|text| text == "丙"), "{texts:?}");
    // 兩個視窗的分頁列都畫過了
    let drawn = |id| shell.with(|app| app.window(id).unwrap().bar.is_some());
    assert!(drawn(FIRST_WINDOW));
    assert!(drawn(second));
}

/// 建立時就顯示的話，框架會先讓它在系統給的預設位置亮一下，才設大小和位置。
#[test]
fn a_new_window_stays_hidden_until_it_has_been_found() {
    let mut window = three("hidden", &Prefs::default());
    let id = tear_off(&mut window, "b.md");
    let ctx = window.ctx.clone();
    let win = window.app.windows_mut().find(|w| w.id == id).unwrap();
    assert_eq!(win.builder.as_ref().unwrap().visible, Some(false));
    // 同時在跑的其他測試也有編號一樣的視窗，換一個不會撞的標題
    let probe = format!("readmd-hidden-test-{}", std::process::id());
    win.probe_title = Some(probe.clone());

    window.app.adopt_new_windows(&ctx);
    assert_eq!(window.app.window(id).unwrap().hwnd, None, "還沒建好");

    #[cfg(windows)]
    {
        let real = win32::TestWindow::with(&probe, 0);
        // 照 `Shell` 的順序：第一個視窗那一輪先來找，再登記其他視窗。
        // 不能等新視窗自己那一輪：藏著的視窗很久才輪到一次
        ctx.set_embed_viewports(false);
        let app = &mut window.app;
        let output = ctx.run_ui(egui::RawInput::default(), |ui| {
            app.adopt_new_windows(ui.ctx());
            for (_, viewport, builder) in app.child_windows() {
                ui.ctx()
                    .show_viewport_deferred(viewport, builder, |_, _| {});
            }
        });
        ctx.set_embed_viewports(true);
        let win = window.app.window(id).unwrap();
        assert_eq!(win.hwnd, Some(real.0));
        let sent = &output.viewport_output[&win.viewport].commands;
        assert_eq!(sent.as_slice(), [ViewportCommand::Visible(true)]);
        for win in window.app.windows_mut() {
            win.hwnd = None;
        }
    }
    #[cfg(not(windows))]
    drop(probe);
}
