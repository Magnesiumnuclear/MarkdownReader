# readmd-rs 移植說明

把 `app/` 的 Markdown 閱讀器（PyQt6）核心部分移植成 Rust（eframe/egui）。範圍與 35 條取捨見
[DESIGN.md](DESIGN.md)（2026-12-22 照建議核准；第 12 條的編碼、第 16 條的標題列後來改了，見 3.2、第 4 節）；這份記錄實際做出來的對照、和原版不同的地方、刻意保留的原版行為、以及驗證結果。
速度比較另見 [bench/RESULTS.md](bench/RESULTS.md)。

「原版」指 2026-12-22 的工作目錄，包含 `fix/search-center-on-jump` 分支上還沒提交的搜尋修改
（`app/find_bar.py` 的 `_center_if_near_edge`：跳到的命中靠近上下緣 1/6 時置中）。已提交的版本只捲到看得見。

```powershell
cargo build --release          # target\release\readmd.exe
cargo test                     # 單元測試、差異測試、排版對照
cargo clippy --all-targets -- -D warnings
```

排版測試（`tests/layout_qt.rs`）和斷行對照表需要系統裝有微軟正黑體、Cascadia Code、Consolas、新細明體、Segoe UI Symbol。

---

## 1. 模組對照

| 原版 | Rust | 說明 |
|---|---|---|
| `main.py` | `main.rs` | panic 紀錄 → 解析命令列 → 試著轉交 → 開管道伺服器 → 開視窗。沒有另外的轉交器 exe |
| `app/config.py` | `config.rs` | 值照抄（只搬用得到的），名稱改成 Rust 的寫法，毫秒、秒改成 `Duration`；另外放了原版寫在別處的常數（`BURST`、`IPC_*`、`WATCH_RETRY`、`FIND_DEBOUNCE` 等） |
| `app/document.py` 讀檔、編碼、`DocumentMeta`、錯誤分類 | `document.rs`、`codepage.rs`、`src/codepages/*.bin`、`pytext.rs` | 編碼偵測順序照搬，但省略 cp950 之後的 big5（Python 的 big5 能解的位元組 cp950 都能解，結果相同，`tools/gen_codepages.py` 有檢查）；cp950、gbk 用 Python 產生的對照表（見 3.2）；`pytext.rs` 是 Python 的 `str.isspace`／`strip` 空白集合 |
| `app/document.py` front matter | `frontmatter.rs` | 包含原版的怪行為（DESIGN 第 10 條） |
| `app/document.py` `markdown_to_html` ＋ `app/qt_html.py` | `markdown.rs`、`autolink.rs`、`slug.rs` | Markdown → 自己的區塊模型（`Document`／`Block`／`Inline`），不經 HTML |
| `app/styles.py` `build_doc_css` ＋ Qt 的 rich text 排版（`app/browser.py`） | `layout.rs`、`wrap.rs`、`fonts.rs` | 區塊模型 → egui Galley；斷行、行高、邊距、表格照 Qt 實測重現（見第 4 節） |
| `app/title_bar.py`、`assets/icons/*.svg` | `title_bar.rs`、`icons.rs` | 無邊框視窗的標題列、按鈕、邊緣縮放；圖示照 SVG 的座標用線條畫。程式圖示由 `tools/gen_app_icon.py` 從原版的 SVG 轉成 PNG |
| Python-Markdown 的「路徑可以有空白」 | `spaced_paths.rs` | 解析前替這種路徑補上 `<>` |
| Pygments | `highlight.rs`、`powershell.rs` | syntect，語法集用 `two-face`；PowerShell 自己斷詞。新開的文件先畫沒上色的程式碼，在背景上色（`Flat::color_in_background`） |
| `app/theme.py` | `theme.rs` | 色票照抄（測試逐色比對） |
| `app/find_bar.py` | `search.rs`（邏輯）＋ `app.rs`（介面） | 比對、去抖、循環、置中判斷可以不開視窗測 |
| `app/tab_bar.py`、`app/window_manager.py` 的分頁規則 | `tabs.rs` ＋ `app.rs` | 關分頁後的焦點、最近關閉（檔案與貼上的文字）、`Ctrl+1…9`、`Ctrl+Tab`；「返回」的紀錄（`Visits`）也在這裡 |
| `app/tab_bar.py` 的拖曳、`app/window_manager.py` 的視窗清單與落點判斷 | `drag.rs`（規則）＋ `app/tabdrag.rs`（縮影、指示線、搬分頁）＋ `app/multi.rs`（視窗清單、開關視窗） | 拖出分頁列拆成新視窗、拖到別的視窗的分頁列合併。**在分頁列內左右拖曳重排不做**（見 3.2） |
| `app/viewer.py` 的貼上與存檔詢問（`paste_markdown`、`_confirm_close_tab`、`closeEvent`） | `app/pasted.rs` ＋ `save_dialog.rs` | 詢問畫在視窗裡（原版是系統的訊息方塊）；存檔對話框是系統的 |
| `app/settings_panel.py` | `settings_panel.rs`（畫面）＋ `app.rs`（套用、存檔） | 沒有「語言」那一列，其他選項與文案相同 |
| `app/viewer.py` `_open_external` 的對話框 | `link_dialog.rs` | 畫在視窗裡、跟著主題；Enter 開啟、Esc 取消 |
| `app/viewer.py` 連結分派 | `links.rs` | |
| `app/viewer.py` 檔案監看 | `watch.rs` | |
| `app/viewer.py` 歡迎頁、錯誤頁 | `pages.rs` | 16 列快速鍵和貼上的提示都有 |
| `app/viewer.py` 其餘介面 | `app.rs` | |
| `app/single_instance.py` ＋ `window_manager.py` 的連發判定 | `ipc.rs` | 管道名稱改成 `readmd-rs.SingleInstance.<工作階段>`（DESIGN 第 31 條） |
| QSettings（登錄檔） | `settings.rs` | INI 檔，鍵名沿用（DESIGN 第 34 條） |
| `app/win32.py` | `win32.rs` | 檔案總管選取、開檔與存檔對話框、前景視窗、本地時間、錄影排除（`set_capture_hidden`）；拖曳分頁用的：游標位置、游標下由上到下的視窗、把視窗疊到上面、暫時釘選、工作區、縮影視窗的透明度與形狀 |

程式量（不含空行與註解）：Rust 約 17,500 行，其中測試約 5,200 行（不含產生出來的 `html_entities.rs`；
照 `cargo fmt` 的格式算，沒套用之前行寬較寬、行數較少）；
上表原版的檔案合計約 6,000 行 Python（標題列、設定面板、Mermaid 的檔案沒算；`viewer.py` 等檔案裡的 Mermaid、拖曳分頁程式碼有算進去）。
Rust 多出來的主要是 `layout.rs`／`wrap.rs`：
原版的排版是 Qt 做的，Rust 要自己做。

---

## 2. 測試對照

原版的測試是 `tools/smoke_test.py`（一支程式分成多個 section、用 `check(label, ...)` 斷言）。

| 原版 section | Rust 測試 | 備註 |
|---|---|---|
| `section_rendering`：編碼、front matter、Markdown 轉換、自動連結、標題 id、圖片路徑、註腳、定義清單、大檔 | `document.rs`、`frontmatter.rs`、`markdown.rs`、`autolink.rs`、`slug.rs`、`links.rs` 的單元測試；`tests/differential.rs` | 差異測試由 `tools/gen_differential.py` 用原版程式跑同一批輸入產生期望值（解碼 20 組、front matter 24 組、Markdown 39 組，共 83 組） |
| `section_render_cache` | 無 | Qt 專屬（`setHtml` 快取）。Rust 只解析一次、改寬度時重排 |
| `section_language` | 無 | 不做英文介面 |
| `section_tabs`、`section_tab_shortcuts` | `tabs.rs`：`closing_tab_moves_focus_by_index_rules`、`ctrl_number_jumps`、`ctrl_tab_cycles_and_single_tab_does_nothing`、`closed_stack_keeps_ten_and_reinserts_at_clamped_index`、`open_paths_dedupes_and_defers`、`names_and_titles`、`closed_stack_remembers_files_and_pasted_text_but_not_blank_tabs` | |
| `section_session` | `settings.rs`：`ini_round_trip_keeps_sections_and_unknown_keys`、`prefs_defaults_and_sanitizing`、`booleans_fall_back_to_default_on_garbage`、`geometry_parsing`、`position_is_kept_only_when_title_bar_is_on_a_monitor` | |
| `section_window` | `app.rs`：`pinning_tells_the_window_and_is_saved`、`settings_panel_covers_the_page_and_closes_again`、`every_setting_applies_and_is_saved`、`font_buttons_stop_at_the_limits`、`external_links_are_confirmed_when_asked_to`、`following_the_system_again_ignores_the_locked_color`；`link_dialog.rs` 2 個 | 不開視窗、送按鍵和滑鼠跑完整的主程式。標題、`F11`、狀態列是手動驗收 |
| `section_capture_exclusion` | `win32.rs`：`capture_state_is_read_back_from_the_window`；`app.rs`：`capture_switch_never_claims_more_than_the_system_did` | 前者用一個真的（沒顯示的）視窗。錄影時看不看得到由 `tools/accept_title_bar.py` 實機驗收 |
| （原版的返回鈕沒有作用，也沒有測試） | `tabs.rs`：`going_back_skips_places_that_are_already_here`、`spots_survive_a_changed_layout_or_an_unfinished_one`；`app.rs`：`back_returns_to_where_the_link_was_clicked`、`back_ignores_links_that_went_nowhere` | |
| （捲到底不回彈） | `app.rs`：`jumping_near_the_end_stops_at_the_bottom_at_once`、`trackpads_do_not_pull_the_page_past_its_edge` | |
| `section_single_instance` | `ipc.rs`：`pipe_name_uses_session_or_override`、`message_encoding_round_trip`、`round_trip_in_order`、`second_server_on_same_name_is_refused`、`no_server_fails_fast`、`oversized_message_is_dropped`、連發判定 5 個（含 `paths_during_first_render_join_the_batch`） | |
| `section_watch` | `watch.rs` 6 個（含 3 秒輪詢 `watcher_also_notifies_periodically_without_changes`） | |
| `section_portable` | `settings.rs`：`data_dir_honors_portable_root` | |
| `section_tab_dnd`（拆分、合併、落點、縮影位置） | `drag.rs` 9 個（離開分頁列多遠才算、放開時合併／拆分／無動作、插入位置、游標下最上面的分頁列、看穿自己的視窗但不看穿別的程式、被別的程式蓋住時只認露出來的上緣、什麼時候要暫時釘選、新視窗與縮影的位置）；`app/tests/windows.rs`：`a_tab_torn_off_gets_its_own_window_and_can_be_merged_back`、`pressing_a_tab_switches_to_it_and_moving_starts_a_drag`、`the_insert_marker_sits_on_the_gap_the_tab_would_land_in`、`moving_a_pasted_tab_to_another_window_never_asks` | 規則不碰視窗系統，直接測。真的用滑鼠拖由 `tools/accept_windows.py` 實機驗收。在分頁列內重排的部分沒有對應（不做） |
| （`section_tabs`、`section_tab_dnd` 裡多個視窗的部分：開關、轉交給最後用過的視窗） | `app/tests/windows.rs`：`the_first_window_hides_while_others_stay_and_the_last_one_quits`、`closing_another_window_leaves_the_first_one_alone`、`forwarded_files_open_in_the_window_used_last`、`dialog_results_go_back_to_the_window_that_asked`、`changed_files_reload_in_every_window`、`pinning_is_per_window_and_new_windows_follow_the_last_choice`、`hiding_from_capture_covers_every_window_at_once`、`settings_changed_in_one_window_reach_the_others`、`the_shell_hands_every_window_to_the_framework_each_frame` | |
| （`section_tabs`、`section_tab_shortcuts` 裡貼上的部分） | `app/tests/windows.rs`：`pasting_fills_a_tab_without_a_file_and_nothing_else`、`closing_a_pasted_tab_asks_first_and_every_answer_is_honoured`、`saving_over_an_open_file_refreshes_the_tab_that_shows_it`、`closing_the_window_asks_about_each_pasted_tab_and_cancel_keeps_it_open`；`tabs.rs`：`only_pasted_tabs_with_something_in_them_ask_before_closing`；`save_dialog.rs` 2 個 | 系統的存檔對話框在測試裡不開，直接把選到的路徑交回去 |
| `section_mermaid`、`section_installer`、`section_teardown` | 無 | 不在範圍內（DESIGN 第 1 節「不做」） |
| （原版沒有，搜尋列的行為散在各 section） | `search.rs` 18 個 | 照 `find_bar.py` 的行為寫的特性測試 |
| （原版沒有，排版由 Qt 負責） | `wrap.rs` 17 個、`layout.rs` 8 個、`tests/layout_qt.rs` 17 個、`fonts.rs` 10 個 | 期望值都是讓原版實際排版量出來的（見第 4 節） |
| `section_window` 的標題列、`section_rendering` 的圖片路徑 | `title_bar.rs` 7 個、`icons.rs` 6 個、`spaced_paths.rs` 3 個 | 視窗的實際動作（拖曳、縮放、最大化）由 `tools/accept_title_bar.py` 實機驗收 |
| （原版沒有，跟著系統主題） | `theme.rs`：`system_theme_matches_registry` | 直接用 `reg query` 讀同一個登錄值比對 |

---

## 3. 刻意的差異

### 3.1 Markdown 方言（DESIGN 第 1 條）

原版是 Python-Markdown（`extra`、`sane_lists`、`toc`），Rust 是 CommonMark＋GFM（pulldown-cmark）。
repo 內的文件實際碰到的差異，以及差異測試和文件核對時用原版實測找到的（例子欄寫「原版實測」的，repo 的文件裡沒有）：

| 寫法 | 原版 | Rust | 例子 |
|---|---|---|---|
| 巢狀清單縮排 2 或 3 格 | 不算巢狀（要 4 格） | 算巢狀 | `HANDOFF.md` |
| 段落後直接接清單（沒空行） | 清單併進段落 | 開始一個清單 | `docs/07-打包與發布.md`、原版基準測試的 `readme.md`（都在引言裡，各差 80px） |
| 清單或引言裡的程式碼圍欄 | 圍欄記號被吃掉，內容變成段落裡的行內程式碼（第一行留著語言名稱，沒有高亮）；縮排不到 4 格時清單先結束 | 程式碼區塊（留在清單或引言裡） | 原版實測；`HANDOFF.md` |
| 清單項目裡縮排 3 格的表格 | 清單先結束，表格變成清單外的獨立表格（4 格才留在項目裡） | 表格留在清單項目裡 | 原版實測 |
| 標題：`#` 後沒空白、7 個 `#` | `#Title` 是第 1 層標題；7 個 `#` 是第 6 層、標題文字開頭留一個 `#` | 都是一般段落 | 差異測試的允許清單 |
| 兩段引言中間只隔一個空行 | 併成同一個引言（兩個段落） | 兩個引言（中間多 16px） | 合成的 `mixed.md`（22 處） |
| 項目之間有空行的任務清單（鬆散清單） | 只有空行兩側的項目包成段落，那些項目的 `[ ]`、`[x]` 照原文字顯示 | 整個清單都是鬆散的（每項都包成段落），一律換成方塊（GFM） | 合成的 `mixed.md`（兩組任務清單只隔一個空行，每處差 3–8px） |
| 沒有收尾的程式碼圍欄 | 不算程式碼區塊，圍欄記號和內容排成一般段落 | 程式碼區塊，一直到文件結尾（CommonMark） | 原版實測 |
| HTML5 才有的實體（`&check;` 等）寫在一般段落裡 | Qt 不認得，照原文字顯示 | 解碼成字元（pulldown-cmark） | 極少見；HTML 區塊裡的實體照 Qt 的 258 個表（第 4 節） |

### 3.2 其他

- **Mermaid**：當一般程式碼區塊顯示（DESIGN 範圍）。
- **編碼**：原本計畫用 encoding_rs，後來拿掉了：它的 Big5 是 WHATWG 版，會接受原版 cp950 拒絕的位元組，
  一部分 GBK 檔會被誤判成 Big5。改用 `tools/gen_codepages.py` 從 Python 的 codec 匯出的 cp950、gbk 對照表，
  判定和原版逐位元組一致（`cp950_samples_match_python`、`gbk_samples_and_rejections`）。
- **視窗外框**：兩版都用 Windows 11 的圓角、沒有框線，有系統的陰影（你指定的；原版 2026-12-23 跟著改，之前是直角加一圈 1px 框線）。
  圓角由系統裁，標題列和按鈕仍是程式畫的；最大化或貼齊時系統會自動改回直角。Windows 10 沒有圓角，是直角、沒有框線。
  winit 會把無邊框視窗的內容往下移 1px（上緣露出一排灰線、點不到），所以 `win32::cover_whole_window` 攔下算內容範圍的
  那一則訊息，讓內容蓋滿整個視窗。
- **視窗按鈕**：兩版的最小化、最大化、關閉都貼齊視窗的上緣和右緣（原版 2026-12-23 跟著改，之前是 44×28、離邊緣 2px 以上），
  滑鼠推到最右上角的像素也點得到關閉。代價是右上角不能拉著縮放（上緣、右緣和其他三個角照常）。
- **等寬英數斜體的行尾**：原版用的是 Cascadia Code 自己的斜體，系統字型資料夾裡沒有這個檔案，凸出的量用實測值估算，
  小寫字母會多算一點（15px 時不到 1px）。剛好卡在行寬邊上時可能差一個斷行點。
- **圖片路徑 `file:名稱.png`**（只有 `file:`、沒有斜線）：原版讀得到，Rust 當成破圖。極少見。
- **程式碼上色的時機**：原版轉 HTML 時同步上色；Rust 新開的文件先顯示沒上色的程式碼，背景算好再補上。
  重新載入、換主題、改字級時照舊同步上色，免得閃一下。
- **語法高亮的語言**：語法集用 `two-face` 0.5.1（bat 整理的 213 種；syntect 內附的是 75 種），多了 TOML、TypeScript、INI、
  Dockerfile、Kotlin、Swift、SCSS、CMake 等。仍然比 Pygments 少，這些程式碼區塊在 Rust 是單色：
  - 沒有語法檔的：VB.NET、HLSL 等。
  - PowerShell 有顏色，但不是用語法檔：`two-face` 的那份要用 C 寫的 Oniguruma 正規式引擎，所以 `powershell.rs` 自己斷詞，
    哪些字算哪一類照 Pygments（怪規則也照抄：`ForEach-Object` 是關鍵字 `ForEach` 接一般文字）。顏色照 Rust 版的配色取，
    和原版不同色。不跟的兩處：緊接文字的 `%`、`?`（`%H`）原版當成關鍵字，Rust 是一般文字；空的 here-string
    （`@"` 換行 `"@`）原版不認得、後面整片變成字串，Rust 當成空字串。`pwsh-session`、`ps1con` 當成一般程式碼。
  - 語法集認不得的別名（`shell`、`python3`、`docker`、`csharp`、`objc`、`golang` 等）由 `highlight.rs` 的 `ALIASES` 對照，
    只收 Pygments 認得的名稱。少數借用最接近的語法，顏色會和原版不同：`console`、`pycon`、`irb` 當成一般程式碼
    （原版會分出提示符號和輸出），`jsx` 用 TypeScriptReact，`mysql`、`postgresql`、`tsql` 用一般 SQL，`cuda`、`arduino` 用 C++。
  - 語法檔裡有些授權要求附上出處；正式發布執行檔時要附上 `two_face::acknowledgement::url()` 指的那份清單。
- **漸進式顯示**：原版大檔先 `setHtml` 前 40 個區塊、再每次 `insertHtml` 400 個；這樣插進去的區塊間距和一次
  `setHtml` 不同（`mixed.md` 漸進式總高 90,688px、一次排完 109,248px），是原版的 bug。Rust 依時間預算分批排，
  結果和一次排完一致（排版對照都拿原版一次 `setHtml` 的結果比）。
- **自動連結的病態輸入**：一個沒有空白的長字串裡塞滿不成立的網址開頭（例如 `http://-http://-…`）時，
  每個開頭都往後掃到字串尾，是平方時間。一般文件碰不到，記錄不改。（網址後面接一大串 `)` 的情形已修成線性。）
- **還原視窗位置**：原版交給 Qt 的 `restoreGeometry`（存的位置在螢幕外時由 Qt 移回可見範圍）。Rust 自己判斷：
  標題列中間那段還在某個螢幕上才沿用上次的位置，否則置中（`settings::restored_position`）。
- **U+2029（段落分隔字元）**：Qt 當成換段，Rust 當成一般空白。極少見。
- **第二個執行個體確認伺服器身分**：轉交時用 `SECURITY_IDENTIFICATION` 開管道（伺服器不能冒用轉交方的身分），
  但不檢查伺服器行程是不是自己（原版也不檢查）。
- **「返回」真的能用**：原版的返回鈕永遠是灰的（連結一律開成新分頁，紀錄卻是每個分頁各記各的，新分頁的紀錄都是空的）。
  Rust 每個視窗記一份：點文件裡的錨點或別的文件之前，記下目前的檔案與捲動位置，返回就回到那裡（那個分頁關掉了會重開）。
  最多 50 筆，不寫進設定；已經在那個位置的紀錄直接跳過，所以按一次一定會移動。
- **設定面板**：沒有「語言」（只有繁體中文介面）。選項、預設值、鍵名、「恢復預設值不動錄影排除」都照原版。
  套用時立刻存檔。改回「跟隨系統」時先看登錄檔：鎖定過深淺色之後，視窗系統回報的還是鎖定時的顏色。
- **錄影排除的狀態**：和原版一樣設定完再讀回來，沒生效就不亮、不存，並在狀態列說明。
- **捲到底就停**：egui 預設會衝過頭再彈回來（跳到靠近文件尾端的錨點、觸控板），原版不會，所以關掉。
- **拖曳分頁**（2026-12-23 補上拆分與合併）：
  - 在分頁列內左右拖曳重排**不做**（使用者決定）。在自己的分頁列上放開等於沒拖；指示線只畫在要併進去的**另一個**視窗上。
  - 縮影、徽章文字（合併／拆分為新視窗／無動作）、不透明度（0.9，要合併時 0.45）、離開分頁列 48 點才算拖出去、
    新視窗落在游標左邊 120 點、看穿自己的視窗找目標、被蓋住的目標疊到上面並暫時釘選，都照原版。
  - 只剩一個分頁的視窗拖到空白處是「無動作」（原版也是：拆出去等於搬視窗）。
- **多個視窗**：
  - 主題、字級、行高、內文寬度、狀態列、自動重新載入等設定是整個程式共用的，在一個視窗改了，其他視窗立刻跟著變（原版只有語言和錄影排除會推給其他視窗）。錄影排除和原版一樣是所有視窗一起開關：按的那個視窗生效了才推給其他視窗，每個視窗的按鈕照它自己讀回來的結果亮。釘選是每個視窗各自的，設定檔記最後切換的那個值，新視窗照它。
  - 第一個視窗關掉、別的還開著時，它只是藏起來（框架規定第一個視窗一關程式就結束），分頁和狀態都丟掉；之後轉交來的檔案開在最後用過的視窗。最後一個視窗關了才結束。
  - 還原分頁記的是最後關掉的那個視窗（和原版相同）；「最近關閉」每個視窗各記各的。
- **貼上**：只收文字。剪貼簿裡沒有文字時框架不會送出貼上事件，所以不會出現「剪貼簿沒有文字可以貼上」；只有空白時才有這句（原版兩種情形都會顯示）。
- **存檔詢問**畫在視窗裡（原版用系統的訊息方塊）；問的時候快捷鍵都不作用，Enter 是儲存、Esc 是取消。
- DESIGN 第 3 節其他各條照建議做（搜尋列固定右上角等）。

---

## 4. 刻意保留的原版行為（排版）

egui 自己的排版和 Qt 不同，下面這些都是照原版的閱讀元件實測後重現的，**不是 egui 的預設、也不是 CSS 規格**，
改之前先用工具量原版：

- 量測工具：`tools/qtblocks.py`（每個區塊的位置與每行高度）、`tools/qtbreaks.py`（斷行對照表）、
  `tools/cmp_many.sh` ＋ `examples/dump_layout.rs`（逐區塊比對）。

**字與行**

- 字級先換成整數像素（11pt × 4/3 = 14.67 → 15px）；字型的 ascent、descent 取 hhea 值、捨去到 1/64 像素。
- 行高：一行裡每一「塊」（同樣式且同文字系統的連續文字）各自的 ascent、descent 取最大值，`ceil` 後乘上行高百分比，
  再捨去到 1/64 像素。行尾的空白不算它那一塊的高度。
- 一行找不到斷行點、從中間硬斷時，那一行的高度包含原本那整段（到下一個斷行點）碰到的塊。
- 斷行點照 Qt：可不可以斷要看前一個字（例：字首的 `-` 不和後面的字分開；`1/2`、`1.$` 不斷；右引號後接漢字，
  只有引號前面是空白或東亞文字才能斷）。`tests/data/qt_line_breaks.txt` 是 73 個字元任三個連在一起的全部組合
  （389,017 種）在原版的結果，測試逐一比對。
- 行尾的空白不占寬度；字寬總和以 1/64 像素累加。
- 行尾那個字往右凸出的部分也要放得下（`fonts::overhang`），斜體特別明顯；只在可以斷行的地方檢查，字詞中間的字不算。
  凸出的量是「字形方框的右緣＋方框頂端高度 × 0.3397 − 字寬」（Windows 模擬斜體的算法，逐字和原版比對過）。
  表格欄的自然寬度也算進去。
- 只有離行寬不到「字型自己宣告的最大凸出量」（`hhea` 表）時才看凸出多少（`fonts::declared_overhang`）。
  粗體正黑體只宣告 0.08em，所以粗斜體的字通常會超出一點也不換行；這是 Qt 省時間的做法，照搬。
- 程式碼裡中文用新細明體後備（原版 Cascadia Code 沒有中文時 Qt 選到的字型）；其他缺字先找 Consolas。
- 字型的上升、下降照 Windows 的規則：沒設 USE_TYPO_METRICS 的用 OS/2 表的 win 值。egui 用 hhea 值，
  用到的字型裡只有 Consolas 兩者不同。

**圖片**

- 和文字寫在同一行的圖片排在行內（`U+FFFC` 占一個字元），坐在基線上；圖片前後都可以斷行，但不會斷在開頭標點後面，
  也不會讓空白跑到行首。
- 圖片比字高時撐高那一行。Qt 的行內物件自帶 −1 的行距，所以除了段落的最後一行，圖片都少算 1px
  （再乘上行高百分比）。
- 自己獨占一段、沒有連結的圖片（原版的 `p.imgblock`）：行高 100%，上邊距 7、下邊距 16（引言裡是 6／6）。
  有連結的、在緊密清單項目裡的，照一般文字行排。
- 路徑規則照原版實測：相對路徑（`/`、`\`、`./`、`../`、空白、`%20` 都可以）和 `file:///C:/…` 讀得到；
  `C:\…`、`C:/…`、`/…`、`file://C:/…` 顯示破圖替代框（**原版的 bug，照樣保留**；原版文件說絕對路徑可以，實際不行）。
- 路徑有空白、沒用 `<>` 括起來也認得（連結也是），這是 Python-Markdown 的行為。

**清單符號**

- 有高的圖片時，圓點和編號放在第一行的頂端，不跟著基線往下。
- 每一層都是實心圓（原版沒有指定清單樣式，Qt 巢狀也是實心圓）：直徑是字型行距的 1/3，在字型高度裡垂直置中
  （不看行高設定），右緣離文字一個空白寬。編號的右緣也離文字一個空白寬。

**區塊**

- 相鄰區塊的上下邊距取較大值；em 一律是 16px，只有 h6 用 h6 自己字型的高度（`round(ascent) + round(descent)`）。
- h6 的字級：先取到 0.1pt（`round1(pt × 0.72)`）再換像素。
- 任務清單的核取方塊是基線上的行內圖片：15px 依螢幕縮放進位到裝置像素（偶數取捨），排版尺寸再捨去
  （150% 時是 14px）；比字高時把第一行撐高、字往下移；字緊接在方塊後面。
- 破圖替代框也照這個方式進位。

**表格**

- 指定了對齊的欄（`:--`、`:-:`、`--:`）沒有框線：原版把對齊寫成儲存格的 `style` 屬性，Qt 遇到 `style` 屬性就不套
  樣式表的框線。相鄰兩格的邊取較寬的框線。
- 欄寬照 Qt 的 `layoutTable`：最小寬度（最寬的一個字）和自然寬度先進位成整數，剩下的寬度一輪一輪由左到右分，
  用 1/64 像素的定點數算（除法捨去），欄的分界四捨五入。
- 儲存格內容的高度四捨五入成整數像素。
- 沒指定對齊的表頭置中；指定了對齊、內容換成多行的儲存格，每一行各自對齊（行尾空白不算寬度）。

**文字（Qt 解析 HTML 時做的事）**

原版把 Markdown 轉成 HTML 再交給 Qt，Qt 的 HTML 解析器會改動文字；Rust 不經 HTML，所以照做：

- 連續空白（tab、U+2028 等；不含不換行空格 U+00A0、全形空白 U+3000、`&emsp;` 那一組 U+2000–U+200A）縮成一個半形空白，區塊開頭、強制換行後的空白去掉，
  跨行內樣式也算連續。程式碼區塊（`pre`）不縮；行內程式碼也縮。
- 全形空白與 `&emsp;`、`&ensp;`、`&thinsp;` 照留（2026-12-23 起，原版也同時改了；以前兩版都會丟掉區塊開頭的、
  把句子裡的縮成半形空白）。整行只有這種字元的當成沒有字：不多出一段，也不在句子裡留空格；寫成實體的、
  和 HTML 區塊裡的則是一個空行，和 `&nbsp;` 一樣。
- 這些空白的寬度：內文用 Segoe UI 的，程式碼裡用 Consolas 的（原版等寬字型清單的第二個，Cascadia Code 沒有這些字）。
  細空格 egui 固定當成半個半形空白，用 `thin_space_width` 調成一樣寬。
  沒對齊的一種：程式碼裡直接打細空格（U+2009）又混中文，某些字級的行高差 1～3px。
- 一行開頭的空白不會自己占一列（2026-12-23）：一段以空白開頭（程式碼的縮排、內文的全形空白、`&emsp;`），
  第一個字又長到一行放不下時，接在空白後面排、從字中間斷開，不在空白後面換行。空白剛好放滿一行時也至少接一個字，
  超出行寬照排。空白自己就比一行寬，或空白後面已經有放得下的斷行點（`    x 長字`、`    aaa/長字`）時照一般規則；
  不換行空格算一般的字，不套用這條。縮排的長型別名稱、一長串沒有空白的數字會碰到。
- Python-Markdown 先對整份原文做 `expandtabs(4)`：程式碼區塊裡的 tab 變成補到 4 的倍數的空白。
- 程式碼圍欄裡開頭和結尾的空行都去掉（2026-12-23；原版 `CodeHilite.hilite` 的 `strip('\n')`）。只有半形空白或 tab 的行也算空行
  （Python-Markdown 先把它們清成空行），只有全形空白的不算；中間的空行、第一行的縮排、行尾的空白照留，整塊都是空行時剩一個空行。
- HTML 區塊裡的實體只認 Qt 認得的 258 個（HTML4 的 252 個加 `apos`、`AMP`、`GT`、`LT`、`QUOT`、`percnt`），
  連 Qt 的怪值也照抄：`&and;` → ⊥、`&or;` → ⊦。
  表由 `tools/gen_entities.py` 讓 Qt 逐個解碼產生（`src/html_entities.rs`）。
- 標題 id：圖片的替代文字不算（`# Logo ![b](b.png) Title` → `logo-title`）；重複時加的編號照 Python 的整數加一
  （`x_007` 的下一個是 `x_8`，超過 64 位元也照算）。

**介面行為**

- 連開多個檔：第一個檔同步排完才開始算連發的等待時間（原版第一個檔是同步 render），這段期間轉交來的檔都在背景開。
- 檔案監看：除了檔案系統通知，每 3 秒也檢查一次（原版的 `WATCH_POLL_MS`）；監看觸發的重新載入先取檔案的時間戳記再讀檔
  （原版如此；原版手動重新載入是先讀檔再取，Rust 兩種都先取，見第 5 節）。
- 搜尋列：關掉時游標停在目前命中的結尾，再打開從下一個開始找；延後載入的分頁載完時，搜尋列開著就重新搜尋（沒有記住的捲動位置或錨點時才跳到第一個命中）。

---

## 5. 審查

做完之後用一個唯讀的審查 workflow 從四個角度各看一次：和原版不一致的行為、介面狀態與 Win32、會 panic 或變慢的輸入、
執行緒與管道。共 30 項，其中登錄機碼那項兩個角度都找到，實際 29 項；修了 26 項（自動連結那項只修了一半）。
當時沒修的 3 項：行內圖片、緊密清單裡圖片的上下邊距，2026-12-23 都做了（第 4 節「圖片」）；語法集還沒加（3.2「語法高亮的語言」）。
審查的原始清單在 workflow 的紀錄裡，不在 repo。修的項目：

| 類別 | 修正 |
|---|---|
| 和原版不一致 | 空白縮減、tab 展開、HTML 實體表、標題 id 不含圖片替代文字、重複標題的編號、程式碼高亮快取（改寬度／字級時不重跑 syntect） |
| 介面 | 視窗最小化時仍處理轉交（eframe 最小化時只呼叫 `logic`）、登錄機碼（原本寫成 raw string 的 `…\0`，結尾是反斜線加 0、沒有 NUL）、跟隨系統主題改用 `ThemePreference::System`（原本收不到系統切換）、延後載入的分頁重新搜尋、關搜尋後的游標、重新載入只讀一次檔、重新載入先取時間戳記再讀檔、視窗不在任何螢幕上時置中、「在檔案總管中顯示」改用 `SHOpenFolderAndSelectItems`、關窗時先停管道伺服器 |
| 連發與監看 | 第一個檔排完前轉交來的檔算同一批、第一個檔排完才開始算連發的等待時間、3 秒輪詢、圖片載入結果帶世代編號（換文件後丟掉舊的） |
| 輸入防護 | 自動連結剝結尾括號改成線性、管道訊息上限 128 KB、伺服器建立管道失敗時重試、轉交端用 `SECURITY_IDENTIFICATION`、HTML 區塊裡大量 `<`／`&` 不再是平方時間、硬斷的長字串（例如 base64）排版不再是平方時間 |

有單元測試（也做了突變驗證）的：和原版不一致那 6 項、登錄機碼、關搜尋後的游標、視窗位置、連發的兩項、3 秒輪詢、
訊息上限、自動連結、HTML 區塊、硬斷長字串。沒有自動測試、靠實機驗收或讀程式碼確認的：最小化時轉交（實機驗收腳本）、
`ThemePreference::System`、延後載入的分頁重新搜尋、重新載入的兩項、檔案總管選取、關窗停伺服器、圖片世代編號、
管道重試、`SECURITY_IDENTIFICATION`。

---

## 6. 驗證

| 項目 | 指令 | 結果 |
|---|---|---|
| 建置 | `cargo build --release` | 成功；`readmd.exe` 12,037,120 bytes |
| 測試 | `cargo test` | 286 個全過（lib 266、差異 3、排版對照 17） |
| clippy | `cargo clippy --all-targets -- -D warnings` | 無警告 |
| 突變驗證 | `py -3.13 -X utf8 tools/mutate.py . <報告檔>`：一次弄壞一處、跑對應測試，看該測試有沒有失敗。在 `target/mutants/` 的複本上平行跑，不動 `src/` | 303 個全部抓到（2026-12-27 加的 `N36`～`N40`（搜尋高亮畫在行內程式碼的底色上面）單獨跑；2026-12-24 加的 `U1`～`U5` 單獨跑；2026-12-23 加上拆分合併、多視窗、貼上之後整組重跑 291 個，有 2 個要修：一個舊項目的字串沒跟著改、一個新測試沒測到，修完重跑通過；之後補的 `E1`、`E2` 單獨跑。這次新增 93 個：`D1`～`D21`、`Q1`～`Q30`、`M1`～`M40`、`E1`、`E2`）。只涵蓋有單元測試的部分（見第 5 節）。把語法集換回 syntect 內附的，`languages_beyond_the_syntect_defaults_get_colors` 會失敗 |
| 排版對照 | `sample.md`、`README.md`、`docs/01`、`docs/04` × 7 種設定（寬 700／970／1600、字級 8／11／16／24、行高 140／160／200），`tools/cmp_many.sh`，最終程式碼 | 28 組的文件總高度和原版完全相同，配得上的區塊位置也都一致（用每個區塊文字的前 8 個字配對；圖片、分隔線等沒有文字的配不上） |
| 排版對照 | 根目錄與 `docs/` 的 15 份文件（寬 970、11pt），最終程式碼 | 12 份總高度和原版完全相同。不同的 3 份：`HANDOFF.md`（清單縮排、清單裡的圍欄）、`docs/07`（段落後接清單，80px）、`Mermaid 測試.md`（Mermaid）。`專案架構路徑.md` 有 1 個區塊被比對腳本配錯（兩行開頭都是「→ Window」），總高度相同 |
| 排版對照 | `tests/data/inline_images.md`（28 張圖片，行內、清單、表格、引言、破圖）× 4 種設定 | 每張圖片的位置和文件總高度都和原版相同 |
| 排版對照 | `tests/data/fullwidth_spaces.md`（全形空白在各種區塊開頭、句中、換行後）× 10 種設定（寬 420～1300、字級 8～24） | 總高度全部和原版相同；寬 970、11pt 的每一段文字與位置也相同 |
| 排版對照 | `tests/data/wide_spaces.md`（同一份內容換成 `&emsp;`、`&ensp;`、`&thinsp;`、直接打的 em 空格）× 同樣 10 種設定 | 總高度全部和原版相同；寬 970、11pt 的每一段文字與位置也相同 |
| PowerShell 的類別 | 這台電腦上 Windows 與 PowerShell 模組、這個專案的 405 個 `.ps1`／`.psm1`，共 400 萬字，逐字和 Pygments 2.21.0 比 | 只有 1 個字不同（`%H` 的 `%`，刻意不跟）。斷詞共 26ms，Pygments 4.5 秒。`tests/data/powershell.ps1` 是濃縮的樣本，期望值由 `tools/gen_powershell.py` 產生 |
| 排版對照 | `tests/data/powershell.ps1` × 7 種設定，加上 25 個真實腳本（各取前 150 行）× 寬 560、970 | 57 組總高度全部和原版相同（修掉「開頭的空白自己占一列」和「圍欄頭尾的空行」之前有 7 組不同）。上色與否高度一樣 |
| 排版對照 | 上面兩條規則的邊界情況 87 種（空白的種類與長度、空白後面接什麼、各種區塊；圍欄頭尾的空行、只有空白的行、有無語言、波浪圍欄），寬 420、11pt | 85 種總高度和原版相同；不同的 2 種是沒有收尾的圍欄（3.1）和 Mermaid（不做） |
| 排版對照 | `tests/data/italics.md` × 6 種字級 × 200 種寬度，挑出「凸出規則會影響結果」的 81 組和原版比 | 81 組總高度全部相同 |
| 實機驗收 | `tools/accept_windows.py`、`tools/accept_title_bar.py --real-mouse`、`tools/accept_minimized.py`、`tools/accept_missing.py`；畫面檢查 | 2026-12-23 22:23 的建置在真正的桌面上跑 `accept_windows.py` 33 項、`accept_title_bar.py` 33 項，全部通過。`accept_windows.py` 真的用滑鼠拖分頁：按分頁切換；拖出去出現縮影（抓的那一點在游標底下、不擋滑鼠、在最上層、不透明度 0.9、畫出分頁的樣子、徽章描邊、只露出分頁和徽章），放開變成新視窗（標題、落在游標旁、內容蓋滿、畫出來了），原視窗換到別的分頁；只有一個分頁的視窗拖到空白處不拆；拖到另一個視窗的分頁列上縮影變淡、跟著游標、徽章變實心、目標出現指示線，放開後合併、插在兩個分頁中間、指示線收掉；目標的分頁列被來源蓋住也找得到並疊上來；關第一個視窗另一個還在、轉交的檔案開在剩下的視窗、最後一個關了程式結束、還原清單是最後關的那個視窗的。第一次跑（20:51 的建置）26/29：縮影一直留在螢幕外。原因是框架把它設成不收滑鼠的視窗，系統要等這個程式的其他視窗都畫完才讓它畫，拖曳中來源視窗每一幀都在重畫，它就永遠輪不到；改成縮影第一次畫的時候自己找到視窗、畫完才設成不收滑鼠，要重畫時先改回來（`app/tabdrag.rs`、`win32::set_click_through`）。這段只有真的視窗才會跑，單元測試測不到，靠這支腳本（修之前的建置在這幾項會失敗）。2026-12-24 加 `--clipboard` 再跑一次：貼上 4 項全過（`Ctrl+V` 貼進空白分頁、關視窗先問、選儲存開出系統的存檔對話框、對話框取消後視窗和分頁都留著），但縮影的 4 項取色檢查這次讀到程式不會畫的淺色 `#f4f7fc`（37 項過 33 項）。當時誤判成腳本用 PrintWindow 取色造成的；使用者的錄影證明一般使用也會出現：框架的無邊框視窗留著標題列樣式，縮影套上形狀之後，系統會把標題列畫在內容上面（白邊和 `readmd-ghost` 字樣）。同一段錄影還有新建的視窗在預設位置閃一下，因為框架建立視窗時先顯示、再設大小和位置。2026-12-24 修正：縮影和新視窗藏著建立、準備好才顯示，縮影拿掉標題列和邊框的樣式（`win32::make_ghost`）。腳本加了一項，拖曳期間不停地看有沒有閃過這些東西（共 34 項）：修正前的建置只有這一項失敗（33/34），修正後的建置（現在 `dist` 裡的這個）連跑 3 次都 34/34。`accept_title_bar.py --real-mouse` 也重跑過，33/33。`accept_title_bar.py` 33 項：內容蓋滿整個視窗、最大化時剛好是工作區、四個角是圓的、邊緣沒有框線、最大化與還原（按鈕、雙擊）、最小化、換主題、開搜尋列、拖曳移動、拉右下角／左邊／上緣、縮放後還能移動、按最右上角那一個像素關閉（結束碼 0）；釘選（系統的最上層狀態、存檔）、錄影排除（系統讀回 0x11，螢幕截圖和視窗截圖都拍不到，關掉後恢復）、兩者下次啟動照舊、設定面板開關、點連結之後按返回回到原來的位置。`accept_minimized.py`、`accept_missing.py` 是在 20:51 的建置上、放在另一個桌面跑的（都通過：最小化時轉交 0.16 秒內還原並換成新檔；轉交不存在的路徑開出錯誤頁分頁、第二個行程結束碼 0），之後只改了縮影，沒有重跑。設定面板（深色、淺色、420 點寬）和外部連結對話框的長相，是把程式畫出來的內容算成圖片看的，沒有開視窗。搜尋、字級、分頁、檔案改了自動重新載入是 2026-12-22 在較早的建置上手動看的 |
| 沒驗到 | | 貼上之後真的存檔（腳本只開到存檔對話框就取消）；拖曳檔案進視窗、`Ctrl+O` 對話框、選取與複製；釘選視窗蓋住目標時的暫時釘選只有單元測試；多視窗之後的啟動速度沒有重量；錄影排除只用螢幕擷取驗過，沒有用錄影軟體實際錄 |
| 格式 | `cargo fmt --check` | 符合（預設設定；2026-12-23 整份套用） |
