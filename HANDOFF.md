# HANDOFF — readmd Rust 移植

更新時間：2026-12-22 21:18（台北時間）

## 目前任務

使用者以 `/rust-port` 要求：「試著用 Rust 重寫 readmd，並且比對兩者啟動跟回應速度。**在我同意前都不准自行提交 Git，要先讓我看完。**」

- 範圍：核心閱讀器（不含標題列工具鈕、釘選、上一頁、設定面板、Mermaid、語言切換、拖曳分頁、貼上原始碼）。
- GUI：eframe/egui 0.38.1。位置：`D:\software\Customize-Open-File\md\readmd-rs\`（未追蹤，**不得 commit**）。
- 設計文件 `D:\software\Customize-Open-File\md\readmd-rs\DESIGN.md` 的 35 項決策，使用者已核准（「全部按照建議執行」）。
- 8 步計畫：1–6 完成。**第 7 步（速度比較）資料已量完、RESULTS.md 已寫好，正在等文件核對 workflow 的結果**。第 8 步大部分已做完。

## 已完成

1. 相依套件都用 `=` 釘版本，也都查過 registry：
   - eframe/egui 0.38.1、pulldown-cmark 0.13.6、syntect 5.3.0、image 0.25.10、windows-sys 0.101.0。
   - encoding_rs 已移除，改用 Python 產生的 cp950、gbk 對照表。
2. 全部模組、介面、排版對齊原版（Qt）都已完成。
3. **審查 workflow**（wf_94665c8d-25b）共 30 項，主控修了 24 項，其餘記在 `readmd-rs\PORTING.md` 第 3 節。這次 session 修的：
   - **主題與視窗**：
     - 最小化時仍處理轉交：新增 `App::logic`。
     - 登錄機碼字串：原本是 raw string 的 `\0`，等於沒有 NUL 結尾。
     - 跟隨系統主題時用 `ThemePreference::System`。
     - 視窗不在任何螢幕上時置中：`settings::restored_position`、`win32::on_any_monitor`。
     - 「在檔案總管中顯示」改用 `SHOpenFolderAndSelectItems`。
   - **連發轉交與檔案監看**：
     - 第一個檔還沒排好前送來的檔算同一批：`BurstRouter` 的 `begin`、`start_batch`。
     - 恢復 3 秒輪詢：`config::WATCH_POLL`。
     - 重新載入只讀一次檔，而且先取時間戳記。
     - 圖片載入帶世代編號。
     - 管道：訊息上限 128 KB、`serve` 失敗時重試、`SECURITY_IDENTIFICATION`、關窗時先停伺服器。
   - **搜尋列**：
     - 延後載入的分頁載完後重新搜尋。
     - 關掉搜尋列時，游標停在命中的結尾。
   - **照原版（Qt）的文字處理**：
     - 空白縮減，但不縮 NBSP。
     - `expandtabs(4)`。
     - HTML 實體表：258 個，由 `tools\gen_entities.py` 產生 `src\html_entities.rs`。
     - 標題 id 不含圖片的替代文字。
     - slug 編號照 Python 的整數加一。
   - **效能**：
     - 程式碼高亮依（區塊, 主題）快取在 `Flat` 裡。
     - `row_heights` 的硬斷段落只找一次斷點。
     - HTML 區塊裡大量 `<`、`&` 不再是平方時間。
     - 自動連結剝結尾括號改成線性。
4. **驗證**：
   - `cargo test`：187 個全過（lib 174、差異 3、排版對照 10）。
   - `cargo clippy --all-targets -- -D warnings`：無警告。
   - release 建置成功：`readmd.exe` 10,980,352 bytes，21:13 建置。
   - 突變驗證：66 個全部被抓到。報告在 `mutation_report6.txt`、`mutation_report7.txt`。
   - 最小化轉交的實機驗收通過（`accept\minimized.py`），0.14 秒內還原並換到新檔。
5. **速度比較**：
   - 輸出：`scratchpad\bench_final\results.json`。量測時間 20:50–20:57，每項 10 次。
   - 冷啟動 Rust 快 3.1–6.1 倍；轉交到換成新檔，Rust 17.6ms，原版經轉交器 33.9ms。
   - 開檔首屏快 24–111 倍；搜尋快 4–121 倍，命中數兩版一致。
   - 工作集 Rust 少 36–45%，私有記憶體 Rust 多 19–48MB。
6. **追查實驗**，結論已寫進 RESULTS.md 的「讀數字時要注意」：
   - 有程式碼的文件冷啟動多 30–50ms：syntect 第一次用某語言要編譯正規式（`cold_probe.py`）。
   - Rust 轉交行程活 70ms：其中約 50ms 是卸載 DLL。暫時加 `TerminateProcess` 實驗後降到 15ms，實驗程式已移除，`main.rs` 已從備份還原（`handoff_probe.py`）。
   - 私有記憶體較多：Rust 空視窗就 109MB，載入了 NVIDIA OpenGL 驅動 `nvoglv64.dll`；原版 77MB（`mem_probe.py`）。
   - 三份文件高度兩版不同，逐區塊比對後全是方言差異或探針沒載入圖片（`scratchpad\cmp_bench\`）。
7. **文件**：
   - `readmd-rs\bench\RESULTS.md` 已寫好，186 行。
   - `readmd-rs\PORTING.md` 已全部填完：測試對照、方言差異（新增 3 列）、其他差異、保留的原版行為、第 5 節審查、第 6 節驗證。
8. `D:\shared\tools\check-project.ps1 -Path D:\software\Customize-Open-File\md\readmd-rs` 的結果：WARN 0、ERROR 0，只有 INFO（沒有 .project.json，不是 Python 專案）。
9. 審查 workflow 已記到 `C:\Users\samho\.claude\workflow-timing.md`，含 tokstat 的 list-price。

## 未完成

- **文件核對 workflow 還在跑**：
  - run `wf_71c1e53c-418`，task `w83hrpcrq`，21:15 開始，預估 21:35 完成，軟超時 21:45、硬超時 21:55。
  - 3 個 agent：results 與 porting 用 claude-sonnet-5-5/high，porting-quick 用 claude-haiku-5-5/medium。
  - 它們只讀，核對 RESULTS.md、PORTING.md 的每個說法。超過 15 項時寫到 `scratchpad\docs_check\<label>.json`。
  - transcript：`C:\Users\samho\.claude\projects\D--software-Customize-Open-File-md\f1a0ba95-e841-49ad-97db-1abf1a1e98ec\subagents\workflows\wf_71c1e53c-418`
- 依核對結果修 RESULTS.md、PORTING.md：主控自己改，逐項回頭查資料確認，不照單全收。
- 這次 workflow 要記到 `workflow-timing.md`：
  - 實際模型與 effort、耗時。
  - tokens 兩種數字：/workflows 口徑，以及 tokstat 的 list-price（haiku 沒有單價，寫「未計」）。
  - tokstat 指令：`py -3.13 -X utf8 D:\software\Gemini\temp\model-eval-0930\tools\tokstat.py <transcript dir>`。
- 最後向使用者完整回報，然後等使用者看完並同意（**不要 commit**）。

## 下一步

1. 等 `w83hrpcrq` 完成通知，讀結果。若失敗，看 transcript 裡的 `journal.jsonl`。
2. 修文件，再跑一次：
   ```
   cd D:\software\Customize-Open-File\md\readmd-rs
   cargo test -q
   cargo clippy -q --all-targets -- -D warnings
   ```
3. 記錄 workflow 的耗時與 tokens。
4. 用繁體中文寫最終報告，內容包括：
   - 速度摘要：照 RESULTS.md 摘要表。
   - 🟢 `[安全檢查]`：image 的 7 個間接相依 color_quant、gif、image-webp、quick-error、weezl、zune-core、zune-jpeg。沒有 build.rs 或 proc-macro，都不是 72 小時內發布，repo 對得上，等待確認：否。
   - encoding_rs 已移除。
   - windows-sys 加了這些 feature（同一個 crate，沒有新相依）：UI_Input_KeyboardAndMouse、System_Com、System_Memory、System_Time、UI_Shell_Common、Graphics_Gdi。
   - 審查發現與修正。
   - 提交範圍：readmd-rs 共 50 個檔、約 850 KB。`target\` 已由 `readmd-rs\.gitignore` 排除。
   - 要使用者決定的事：
     1. 斜體行尾：要不要加 skrifa。
     2. 原版絕對路徑圖片的 bug：要不要改回破圖。
     3. 圖片路徑含空白、沒用 `<>`：要不要支援。
     4. 行內圖片：要不要做。
     5. 要不要加 `two-face` 補語法集（PowerShell、TOML、TypeScript、Dockerfile 等）。
     6. 程式碼要不要改成先畫、背景上色：冷啟動可省 30–50ms，但和原版不同。
     7. 轉交行程要不要用 `TerminateProcess`：行程活 70ms 降到 15ms，使用者看不到差別。
     8. 要不要整份套用 `cargo fmt`：目前沒照 rustfmt，只是格式。
   - 沒驗到的：拖曳檔案、`Ctrl+O` 對話框、滑鼠點連結、選取與複製。
5. 等使用者同意才可以 commit。

## 關鍵檔案路徑

- 原版：
  - 程式：`D:\software\Customize-Open-File\md\app\`
  - 已建置：`D:\software\Customize-Open-File\md\dist\MarkdownReader-onedir\MarkdownReader.exe`，C++ 轉交器 `MarkdownOpen.exe`。
- Rust：`D:\software\Customize-Open-File\md\readmd-rs\`
  - 文件：`DESIGN.md`、`PORTING.md`、`bench\RESULTS.md`
  - 程式 `src\`：`app.rs`、`layout.rs`、`markdown.rs`、`wrap.rs`、`ipc.rs`、`watch.rs`、`search.rs`、`settings.rs`、`win32.rs`、`theme.rs`、`slug.rs`、`autolink.rs`、`html_entities.rs`（產生的）
  - 測試：`tests\layout_qt.rs`、`tests\differential.rs`
  - 速度比較：`bench\compare.py`、`bench\py_probe.py`、`examples\bench.rs`
  - 工具 `tools\`：
    - 量測：`qtblocks.py`、`cmp_layout.py`、`cmp_many.sh`
    - 產生器：`gen_entities.py`、`gen_codepages.py`、`gen_differential.py`
    - 操作：`shot.ps1`、`keys.ps1`
- scratchpad：`C:\Users\samho\AppData\Local\Temp\claude\s\194001600486\scratchpad\`（可能被清掉）
  - 突變：`mutate.py`（66 個突變，可用 `mutate.py <crate> <報告> V28 V29` 只跑指定的）
  - 速度比較：`bench_final\`（`results.json`、`tables.md`、`data\`）
  - 產生表格：`results_tables.py`
  - 追查實驗：`cold_probe.py`、`mem_probe.py`、`handoff_probe.py`，以及同名的輸出資料夾
  - 驗收：`accept\minimized.py`
  - `main.rs.orig`：TerminateProcess 實驗前的 `main.rs` 備份，已還原，可刪。

## 注意事項

- **絕對不要 commit 或 push**；使用者要先看過全部內容。
- 不要動目前分支 `fix/search-center-on-jump` 上 3 個未提交的修改：`app\find_bar.py`、`docs\03-搜尋.md`、`tools\smoke_test.py`。不要切換分支。
- 不要跑原版的 `tools\benchmark_startup.py`：它用 `taskkill /IM` 殺掉所有 MarkdownReader.exe。只用 PID 關自己開的行程。
  - 21:18 確認過，目前沒有 readmd、MarkdownReader 的行程在跑。
- 測試時一律設 `MDREADER_PIPE_NAME` 和 `MDREADER_PORTABLE_ROOT`。compare.py 和各 probe 已經自動設好。
- Python 一律 `py -3.13 -X utf8`。
- 突變跑的時候會暫時改壞 `src\`：這段期間不要建置或跑 cargo。
- 跑速度比較時不要同時編譯。
- 含 Windows 路徑或反斜線的檔案用 Write 或 Python 寫，不要用 bash heredoc。
- `.ps1` 只用 ASCII。
- 程式註解不要點名品牌。
- 一律用繁體中文回覆（含 wrap_up）。
- 新斷言要做突變驗證。
- workflow 只用於唯讀的設計與審查，程式由主控自己寫。
- workflow 的模型分層：
  - 這個帳號沒有 Fable 5.2 的額度，併發 lens 改用 claude-opus-5-5/high。
  - schema 的檔案清單不要設 maxItems，用字串。
  - 開跑前的時間預估註解格式要照 workflow-timer：`開始時間：HH:MM`、`| 合計 | N |`、`軟超時（1.5x）：HH:MM`、`硬超時（2x）：HH:MM`。
- 加任何新 crate 前要依全域 CLAUDE.md §1 查 registry 並回報，等使用者同意。

## 背景補充

- 原版排版規則的整理在 `readmd-rs\PORTING.md` 第 4 節。
- 方言差異在第 3.1 節。這次新增 3 列：
  - 隔一個空行的兩段引言，原版併成一個。
  - 鬆散任務清單，原版只把空行兩側的項目包成段落，`[x]` 當文字。
  - 一般段落裡 HTML5 才有的實體。
- 速度比較的方法、所有數字和解釋都在 `readmd-rs\bench\RESULTS.md`。
- egui 0.38 / eframe 重點：
  - 視窗最小化或被遮住時只呼叫 `App::logic`，不呼叫 `ui`。
  - `ctx.set_theme(Dark/Light)` 會讓視窗系統不再送主題變更事件；跟隨系統要用 `ThemePreference::System`。
- 原版 Qt 的 HTML 解析：
  - 會把連續空白（含全形空白、tab、U+2028，不含 NBSP）縮成一個空白。
  - Python-Markdown 先對整份原文做 `expandtabs(4)`。
  - Qt 只認得 258 個具名實體，而且 `&and;` 解成 ⊥、`&or;` 解成 ⊦、`&emsp;` 解成一般空白。
