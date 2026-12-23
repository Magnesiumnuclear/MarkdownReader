# HANDOFF — readmd Rust 移植

更新時間：2026-12-23 12:12（台北時間）

## 目前任務

使用者以 `/rust-port` 要求：「試著用Rust重寫readmd 並且比對兩者啟動跟回應速度。在我同意前都不准自行提交Git要先讓我看完」

- 範圍：核心閱讀器（不含返回、釘選、設定面板、錄影排除、Mermaid、語言切換、拖曳分頁、貼上原始碼）。GUI 用 eframe/egui 0.38.1。
- 位置：`D:\software\Customize-Open-File\md\readmd-rs\`，分支 `fix/search-center-on-jump`。
- 移植、速度比較、使用者同意的 8 項改進、自己畫的標題列都做完了。
- 最近兩個要求：
  1. 「安裝」：裝 `two-face` 0.5.1（語法集）。**已完成**，速度影響還在量。
  2. 「修邊緣 用win11同樣的圓角 一樣還是程式畫 關閉按鈕右上角要能點 不用留邊框1px」。使用者選「**只改 Rust 版**」，原版不動。**已完成並通過實機驗收**。

## 已完成

1. 使用者自己提交了三次：`2547e7e`、`438c994`（11:34，自畫標題列、two-face 等）、`2bda019`（圓角第一版）。
2. **two-face 0.5.1**：
   - `Cargo.toml` 用 `=0.5.1`、`default-features = false`、feature `syntect-fancy`；沒有建置腳本，`Cargo.lock` 只多這一個套件。
   - `src\highlight.rs` 改用 `two_face::syntax::extra_newlines()`，語法從 75 種變 213 種（TOML、TypeScript、INI、Dockerfile、Kotlin、Swift 等）。
   - **PowerShell 補不到**：那份語法要用 C 寫的 Oniguruma 引擎，純 Rust 引擎會排除它。安裝前的報告寫錯了，已向使用者更正。
   - 別名 `shell`、`console`、`batch`、`python3`、`jsx`、`docker`、`csharp`、`objc`、`golang` 等也認不得。
   - 安裝前後 check-project 都是 WARN 0、ERROR 0。
3. **視窗外框**（`src\title_bar.rs`、`src\win32.rs`、`src\app.rs`）：
   - Windows 11 圓角、沒有框線；三顆視窗按鈕貼齊上緣和右緣。代價是右上角不能拉著縮放。
   - 實機驗收抓到：winit 把內容往下移 1px，最上緣有一排灰線、點不到。用 `win32::cover_whole_window`（視窗子類別攔 `WM_NCCALCSIZE`）修好，沒有加新套件。
4. **驗證**（都在最終程式碼上，執行檔 12:08 建置、11,679,232 bytes）：
   - `cargo test`：216 個全過（lib 198、差異 3、排版對照 15）；clippy `-D warnings` 無警告；`cargo fmt --check` 符合。
   - `tools\accept_title_bar.py --real-mouse` 18/18、`tools\accept_missing.py`、`tools\accept_minimized.py`（0.16 秒）通過。
   - 突變 107 個：這次只重跑相關的 17 個，全抓到；其餘是 2026-12-23 凌晨跑的。`cover_whole_window` 沒有單元測試，只由實機驗收涵蓋。
   - 排版對照 28/28 組和原版相同（裝 two-face 之後、改外框之前跑的）。
5. **速度報告** `readmd-rs\bench\RESULTS.md`：2026-12-23 02:29–03:03 用 02:16 的執行檔量的。冷啟動原版 860–1,371ms、Rust 220–282ms；轉交 31.8ms 對 16.7ms；首屏 20–617ms 對 0.3–7.2ms。

## 未完成

- **加 two-face 與改外框前後的冷啟動、記憶體、上色時間還沒有結果**：
  - 背景工作 `bz0vydxpv` 正在跑 `tf\quiet.py`，輸出在 `tf\quiet.txt`（路徑見下方 scratchpad）。12:11 時還沒有任何輸出，在等鍵盤滑鼠閒置 15 秒、整機 CPU 低於 12%；最多等 30 分鐘，約 12:40 放棄。
  - 比較的是 `tf\readmd_before.exe`（02:16 建置）和 `readmd-rs\target\release\readmd.exe`，量的期間不要重新建置。
  - 使用者在用電腦時量的行程內數字：`code.md`、`readme.md` 前後相差在雜訊範圍（整份排版 195→211ms、52.9→51.9ms），不能當正式結果。
- `readmd-rs\bench\RESULTS.md` 還沒寫 two-face 的影響，執行檔大小也還是舊的（表格是 02:16 那個執行檔量的，要註明）。
- **還沒提交的改動**：`readmd-rs\PORTING.md`、`readmd-rs\src\win32.rs`、`readmd-rs\tools\accept_title_bar.py`，加上這份 `HANDOFF.md`。`2bda019` 還有上緣 1px 灰線的問題，修正在未提交的 `win32.rs`。
- `readmd-rs\target\review\` 裡的 `feature-only.diff`、`window-maximized.png` 已過時（改圓角之前的），可刪或重做。

## 下一步

1. 看 `tf\quiet.txt`。若是「等不到安靜的時候」，等電腦閒置時重跑：
   ```
   cd D:\software\Customize-Open-File\md\readmd-rs
   py -3.13 -X utf8 C:\Users\samho\AppData\Local\Temp\claude\s\194001600486\scratchpad\tf\quiet.py 30
   ```
2. 把結果寫進 `readmd-rs\bench\RESULTS.md` 的「讀數字時要注意」：加 two-face 前後的冷啟動、記憶體、執行檔 11,079,680 → 11,679,232 bytes。
3. 若又改了程式，重跑：
   ```
   cd D:\software\Customize-Open-File\md\readmd-rs
   cargo test -q
   cargo clippy -q --all-targets -- -D warnings
   cargo fmt --check
   cargo build --release
   ```
4. 用繁體中文回報，並請使用者決定：
   - 要不要提交上面那幾個檔（**使用者同意前不要提交**）。
   - PowerShell 要不要補：改用 Oniguruma（要再加 C 寫的套件、有建置腳本，需先做安全檢查），或自己寫一份簡單的語法。
   - 別名（`shell`、`python3`、`docker`、`csharp`…）要不要加對照表：不用新套件，改動小。

## 關鍵檔案路徑

- 原版（不要改）：
  - 程式：`D:\software\Customize-Open-File\md\app\`
  - 已建置：`D:\software\Customize-Open-File\md\dist\MarkdownReader-onedir\MarkdownReader.exe`、C++ 轉交器 `MarkdownOpen.exe`。
- Rust：`D:\software\Customize-Open-File\md\readmd-rs\`
  - 文件：`DESIGN.md`、`PORTING.md`、`bench\RESULTS.md`
  - 程式 `src\`：`app.rs`、`title_bar.rs`、`icons.rs`、`layout.rs`、`wrap.rs`、`fonts.rs`、`markdown.rs`、`spaced_paths.rs`、`highlight.rs`、`ipc.rs`、`watch.rs`、`search.rs`、`settings.rs`、`win32.rs`
  - 測試：`tests\layout_qt.rs`、`tests\differential.rs`、`tests\data\`
  - 速度比較：`bench\compare.py`、`bench\tables.py`、`examples\bench.rs`
  - 工具 `tools\`：`mutate.py`、`accept_title_bar.py`、`accept_missing.py`、`accept_minimized.py`、`cmp_many.sh`、`gen_*.py`
  - 截圖：`target\review\window.png`、`target\review\corner-hover.png`（`target\` 不進 git）
- scratchpad：`C:\Users\samho\AppData\Local\Temp\claude\s\194001600486\scratchpad\`（可能被清掉）
  - `bench_v4\`：RESULTS.md 用的原始資料（`results.json`、`tables.md`、`data\`）
  - `tf\`：two-face 前後比較（`quiet.py`、`quiet.txt`、`readmd_before.exe`、`bench_before.exe`、`shot2.py`、`mut_run.py`）
  - `sweep_par.sh`：28 組排版對照；`when_idle2.py`：等閒置再跑驗收或量測

## 注意事項

- **沒有使用者同意不要 commit、push**；使用者會自己提交，動手前先看 `git log` 和 `git status`。不要切換分支。
- 不要改原版的 `app\`、`docs\`、`tools\smoke_test.py`。
- 不要跑原版的 `tools\benchmark_startup.py`：它用 `taskkill /IM` 殺掉所有 MarkdownReader.exe，而使用者平常就開著 MarkdownReader。只用 PID 關自己開的行程。
- Cloud_Atlas 的 python 行程是使用者別的工作，不要動；它在跑時速度數字會慢一倍，不能用。
- 測試一律設 `MDREADER_PIPE_NAME` 和 `MDREADER_PORTABLE_ROOT`；`accept_*.py` 要給 exe 的絕對路徑。
- 會開視窗或動滑鼠的測試，等使用者閒置或同意才跑。量速度時不要同時編譯。
- 突變驗證在 `target\mutants\` 的複本上跑，不動 `src\`；完整跑一次會占約 13GB，跑完可刪。
- Python 一律 `py -3.13 -X utf8`。含反斜線的檔案用 Write 或 Python 寫，不要用 bash heredoc。`.ps1` 只用 ASCII。
- 程式註解不要點名品牌（寫「瀏覽器」）。一律用繁體中文回覆，含下一步提示框。
- 新斷言要做突變驗證。
- 加任何新套件前，依全域 CLAUDE.md 第 1 節查 registry、用第 8 節格式回報，等使用者同意；版本用 `=` 釘死。
- workflow 只在使用者要求時用，照模型分層規範：紅線 1.5M tokens／25 agents。

## 背景補充

- 使用者已同意並完成的 8 項：斜體行尾換行（skrifa 0.49.0）、絕對路徑圖片改回破圖、路徑含空白、行內圖片、two-face、程式碼先畫再背景上色、轉交後第二個行程用 `TerminateProcess` 結束、整份 `cargo fmt`。
- 相依套件：eframe/egui 0.38.1、pulldown-cmark 0.13.6、syntect 5.3.0、two-face 0.5.1、image 0.25.10、skrifa 0.49.0、windows-sys 0.101.0，都用 `=` 釘版本。encoding_rs 已移除，改用 Python 產生的 cp950、gbk 對照表。
- 原版排版規則整理在 `readmd-rs\PORTING.md` 第 4 節，方言差異在第 3.1 節，其他差異在第 3.2 節。
- 沒驗到的：拖曳檔案進視窗、`Ctrl+O` 對話框、滑鼠點連結、選取與複製。
- egui 0.38／eframe 重點：
  - 視窗最小化或被遮住時只呼叫 `App::logic`，不呼叫 `ui`。
  - `ctx.set_theme(Dark/Light)` 會讓視窗系統不再送主題變更事件；跟隨系統要用 `ThemePreference::System`。
- 原版 Qt 的 HTML 解析：
  - 連續空白（含全形空白、tab、U+2028，不含 NBSP）縮成一個空白；Python-Markdown 先對整份原文做 `expandtabs(4)`。
  - 只認得 258 個具名實體，而且 `&and;` 解成 ⊥、`&or;` 解成 ⊦、`&emsp;` 解成一般空白。
