# HANDOFF — readmd Rust 移植

更新時間：2026-12-23 19:20（台北時間）

## 目前狀態

使用者要求的事都做完了，沒有排定的下一件事。**最後四項（全形空白、`&emsp;`、PowerShell 上色、Rust 版的兩個排版小差異）還沒提交，等使用者看過。**

原始要求（`/rust-port`）：「試著用Rust重寫readmd 並且比對兩者啟動跟回應速度。在我同意前都不准自行提交Git要先讓我看完」

- Rust 版在 `D:\software\Customize-Open-File\md\readmd-rs\`，GUI 用 eframe/egui 0.38.1。
- 分支 `fix/search-center-on-jump`，HEAD `596ebfa`（使用者 14:55 自己提交的）。這個分支沒有推到遠端。
- 使用者雙擊 `.md` 開的是 Rust 版：`dist\readmd-rs\readmd.exe`。

### 還沒提交的檔案

全部屬於「行首全形空白被吃掉，兩版都修」、「`&emsp;` 的縮排兩版也一起修」、「PowerShell 程式碼區塊的顏色也補上」（只有 Rust）和「修掉那兩個 Rust 版的排版小差異」（只有 Rust：`wrap.rs`、`markdown.rs`、`mutate.py`、`PORTING.md`），另外加上這份 `HANDOFF.md`：

- 原版：`app/qt_html.py`、`app/document.py`、`tools/smoke_test.py`
- Rust：`readmd-rs/src/` 的 `markdown.rs`、`wrap.rs`、`fonts.rs`、`html_entities.rs`、`highlight.rs`、`lib.rs`，`readmd-rs/tests/layout_qt.rs`，`readmd-rs/tools/` 的 `mutate.py`、`gen_entities.py`、`accept_minimized.py`、`accept_missing.py`
- 新檔：`readmd-rs/src/powershell.rs`、`readmd-rs/tools/gen_powershell.py`，`readmd-rs/tests/data/` 的 `fullwidth_spaces.md`、`wide_spaces.md`、`powershell.ps1`、`powershell.txt`
- 文件：`CHANGELOG.md`、`docs/01-渲染.md`、`readmd-rs/PORTING.md`、`readmd-rs/DESIGN.md`

## 今天中午之後做完的

| 要求 | 結果 | 提交 |
|---|---|---|
| 量 two-face 與新外框的速度影響 | 冷啟動沒有可分辨的差別，寫在 `readmd-rs/bench/RESULTS.md` | `75598ae` |
| 「補別名」 | `highlight.rs` 的 `ALIASES`（`shell`、`python3`、`docker`、`csharp` 等） | `75598ae` |
| 「把電腦預設開啟的.md改成rust版」 | 只改 ProgID `MarkdownReader.md` 的開啟指令，原值存在 `dist\readmd-rs\association-before.json` | 不在 git |
| 「把python的圓角改好」 | 原版也用 Windows 11 圓角，關閉鈕貼齊右上角 | `1996e63`、`596ebfa` |
| 「rust版還缺4個功能」 | 返回、設定面板、釘選、錄影排除 | `596ebfa` |
| 「行首的全形空白吃掉了」→「兩版都修」 | 全形空白照留；整行只有全形空白的維持原樣 | **未提交** |
| 「&emsp; 的縮排兩版也一起修」 | `&emsp;`、`&ensp;`、`&thinsp;`（名稱、數字、直接打的字元）照留；單獨一段的是一個空行，和 `&nbsp;` 一樣 | **未提交** |
| 「PowerShell 程式碼區塊的顏色也補上」 | Rust 自己斷詞（`powershell.rs`），沒有加套件；分類照 Pygments，顏色照 Rust 版的配色 | **未提交** |
| 「修掉那兩個 Rust 版的排版小差異」 | 一行開頭的空白不再自己占一列（`wrap.rs` 的 `breaks`）；程式碼圍欄頭尾的空行去掉（`markdown.rs` 的 `without_outer_blank_lines`）。規則寫在 `PORTING.md` 第 4 節 | **未提交** |

Rust 版仍然沒有的（一開始就說好不做）：Mermaid、分頁拖曳拆分合併與多視窗、英文介面、`Ctrl+V` 貼上原始碼、安裝檔與可攜版。

## 驗證（最終程式碼）

Rust 執行檔 19:03 建置、原版 16:17 建置，都比各自的原始碼新。`dist\readmd-rs\readmd.exe`（11,812,864 bytes）和 `target\release` 那份雜湊相同。

- Rust：`cargo test` 251 個全過（lib 231、差異 3、排版對照 17），clippy 無警告，`cargo fmt --check` 符合。
- Rust 突變：200 個（原有 192 個，兩個排版差異新增 `Z1`～`Z8`）用最終程式碼整組重跑，全部抓到。
- PowerShell 的分類：405 個真實腳本、400 萬字逐字和 Pygments 比，只有 1 個字不同（刻意不跟）。
- 原版：`tools/smoke_test.py` 15 個區塊共 681 項全過；空白這組檢查做了 23 種突變，全部抓到。
- 兩版排版（都用最終程式碼重跑）：`fullwidth_spaces.md`、`wide_spaces.md` × 10 種寬度與字級，總高度完全相同；`sample.md`、`README.md`、`docs/01`、`docs/04` × 7 種設定共 28 組全部相同；根目錄與 `docs/` 的 15 份文件有 12 份相同，不同的 3 份是已知的（見「背景」）。
- PowerShell 程式碼區塊的排版：57 組總高度全部相同（修之前 7 組不同）。上色與否高度一樣。
- 兩個排版差異的邊界情況 87 種（`ps\probe.py`、`ps\probe2.py`）：85 種總高度和原版相同。不同的 2 種和這次的修正無關：沒有收尾的圍欄（原版不當程式碼區塊，已補進 `PORTING.md` 3.1）和 Mermaid。
- 兩個新執行檔都在隱藏桌面上開過，能正常開啟和關閉（Rust 版 19:04 重開過）。原版的畫面有拍到，縮排正確。
- 實機驗收（19:03 的最終執行檔）：`accept_title_bar.py --real-mouse` 19:19 在真正的桌面上跑，33/33 通過（使用者說「現在可以跑」）。`accept_minimized.py`、`accept_missing.py` 19:14 在另一個桌面（`CreateDesktop`，使用者看不到）各跑 3 次，全部通過，最小化時轉交 0.16～0.19 秒內還原；兩支找視窗的條件補上 `IsWindowVisible`（原本會先抓到一個隱形的 `Tooltip` 視窗）。
- `accept_title_bar.py` 不能放到另一個桌面跑：那裡程式不畫畫面、不處理點擊（最大化、最小化、關閉鈕都沒反應，啟動時存好的釘選和錄影排除也沒套用），26 項只過 9 項，都是環境造成的。這支只能在真正的桌面上跑，要先問使用者。

沒驗到的：

- 新 Rust 執行檔的視窗畫面。隱藏桌面拍到全黑，舊版也一樣，是那種拍法的限制；縮排和 PowerShell 的顏色（深淺兩個主題）是用同一份程式碼把畫面算成圖片確認的。
- 拖曳檔案進視窗、`Ctrl+O` 對話框、Rust 版的選取與複製；錄影排除只用螢幕擷取驗過，沒有用錄影軟體錄。
- 速度：`RESULTS.md` 的表格是 02:16 的執行檔量的，影響比較只做到 12:08 的執行檔。別名、四個功能、空白的規則、多載入一個字型（Consolas）、PowerShell 上色之後，Rust 版沒有重量。

## 等使用者決定

- 要不要提交上面那批檔案（使用者通常自己提交）。

## 可以清掉的東西

- `dist\readmd-rs\readmd.old.exe`：19:04 時使用者有一個視窗（PID 54076，14:39 開的）還在用它。**那個視窗關掉之前，再雙擊的檔案都會交給舊版顯示**；關掉後就可以刪。
- `readmd-rs\target\mutants\`：約 12 GB，突變驗證的複本，下次跑會重建。

## 接手後常用的指令

Rust（在 `readmd-rs\` 執行）：

```powershell
cargo test -q
cargo clippy -q --all-targets -- -D warnings
cargo fmt --check
cargo build --release
py -3.13 -X utf8 tools/mutate.py . <報告檔>
```

- `mutate.py` 後面可以接編號只跑幾個（空白的是 `X1`～`X13`，PowerShell 的是 `Y1`～`Y29`，開頭的空白與圍欄空行是 `Z1`～`Z8`）；整組約 7.5 分鐘。
- `B1`～`B5`、`P1`～`P4` 有重複編號，指定時會跑到兩個。

原版（在專案根目錄執行）：

```powershell
py -3.13 -X utf8 tools/smoke_test.py --list
py -3.13 -X utf8 tools/smoke_test.py --only <區塊名稱>
.\build.ps1 -OneDir
```

- 每個區塊開一個行程、同時跑 5 個，全部約 2.5 分鐘。

**換上新的 Rust 執行檔：** 重建後要複製到 `dist\readmd-rs\readmd.exe`，使用者雙擊才會用到。使用者開著視窗時，把正在用的 exe 改名再複製新的，不要關掉視窗。

## 關鍵檔案

- `readmd-rs\PORTING.md`：對照表、刻意的差異（第 3 節）、照原版實測重現的排版規則（第 4 節）、驗證結果（第 6 節）
- `readmd-rs\DESIGN.md`：範圍與設計決定；`readmd-rs\bench\RESULTS.md`：速度比較
- `docs\01-渲染.md` 的「全形空白與 `&emsp;`」：原版的做法，以及各步驟為什麼要照那個順序
- 排版比對：`readmd-rs\tools\qtblocks.py`（量原版）對 `examples\dump_layout.rs`（量 Rust）
- 實機驗收：`readmd-rs\tools\accept_title_bar.py`、`accept_missing.py`、`accept_minimized.py`
- 暫存腳本在 `C:\Users\samho\AppData\Local\Temp\claude\s\194001600486\scratchpad\tf\`（可能被清掉）：
  - `sections.py`：平行跑原版全部測試區塊
  - `chain6.py`：等使用者閒置 45 秒再跑整套實機驗收
  - `ps\cmp.py`：真實的 `.ps1` 逐字和 Pygments 比分類（要先把 `ps\ps_tmp.rs` 放進 `examples\` 建置正式版，用完拿掉）
  - `ps\three.py`：PowerShell 區塊的兩版排版；`ps\probe.py`、`ps\probe2.py`：兩個排版差異的邊界情況，和原版比高度、印出原版每一行的文字（`probe.py` 用 `==` 比，Rust 只印到一位小數，差 0.01 以內的不算不同）
  - `ws\par.py`：兩版排版 × 10 種設定；`ws\fwmut2.py`：原版空白那組檢查的突變；`ws\hidden.py`：在隱藏桌面開執行檔再關掉
  - `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\on_hidden_desktop.py`：把任何一支 Python 腳本（連同它開的行程）放到另一個桌面跑，輸出寫檔，結束時整組行程一起收掉；`accept_hidden_all.py <輸出資料夾> min miss` 用它跑兩支轉交驗收
  - `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\alldocs.py`：一次跑完既有文件的兩版總高度比對（71 組，約 30 秒）

## 注意事項

- **沒有使用者同意不要 commit、push**，也不要切換分支。動手前先看 `git log` 和 `git status`，使用者會自己提交。
- 原版的 `app\` 只在使用者點名要改時才動；改完要重建執行檔。
- 不要跑這兩支：
  - `tools\benchmark_startup.py`：會用 `taskkill /IM` 關掉使用者開著的所有閱讀器。
  - `tools\install_association.py`：會把 `.md` 改回用原版開。
- **檔案關聯不能從 Claude 的 shell 查或改。** 那裡看到的是 App 的私有複本，15:27 讀到的還是原版的 `MarkdownOpen.exe`，但從使用者的終端機面板查，真正的值是 Rust 版。
- 只用 PID 關自己開的行程。Cloud_Atlas、blender、comfyui 的 python 行程是別的工作，不要動。
- 測試一律設 `MDREADER_PIPE_NAME` 和 `MDREADER_PORTABLE_ROOT`，才不會碰到使用者的視窗與設定。
- 會開視窗或動滑鼠的測試，等使用者閒置或同意才跑。量速度時不要同時編譯。
- 每個檔案保留原本的換行格式。`app\`、`docs\` 裡 CRLF 和 LF 混用，Rust 的原始碼只有 `src\title_bar.rs` 是 CRLF，改之前先查那個檔案。Git Bash 的 `sed -i` 會剝掉 CR，不要用在 CRLF 的檔案上。`git apply` 反過來，會把套到的檔案整個寫成 CRLF（`autocrlf`），套完要改回 LF。
- Python 一律 `py -3.13 -X utf8`。含反斜線的內容不要用 bash heredoc 寫。`.ps1` 只用 ASCII。
- 新斷言要做突變驗證。註解不要點名品牌（寫「瀏覽器」）。一律用繁體中文回覆，含下一步提示框。
- 加任何新套件前，依全域 CLAUDE.md 第 1 節查 registry、用第 8 節格式回報，等使用者同意；版本用 `=` 釘死。
- workflow 只在使用者要求時用，紅線 1.5M tokens／25 agents。

## 背景

- 相依套件都用 `=` 釘版本：eframe/egui 0.38.1、pulldown-cmark 0.13.6、syntect 5.3.0、two-face 0.5.1、image 0.25.10、skrifa 0.49.0、windows-sys 0.101.0。
- 全形空白是被兩個地方弄丟的：Python-Markdown 的 `str.strip()` 去掉行首的，Qt 的 HTML 解析器再把句中的縮成半形空白。Rust 版原本照抄了這個行為。
- `HANDOFF.md`、`docs/07`、`Mermaid 測試.md` 的總高度兩版不同，是 Markdown 方言與 Mermaid 的已知差異，不是錯誤。`readmd-rs/PORTING.md`、`bench/RESULTS.md` 也不同，都從縮排 2 格的巢狀清單開始（原版要 4 格才算巢狀）。
- 語法集 `two-face` 有 PowerShell，但那份要用 C 寫的 Oniguruma，所以改成自己斷詞。樣本 `tests/data/powershell.ps1` 改了之後，要跑 `tools/gen_powershell.py` 重新產生期望值。
- egui 重點：視窗最小化或被遮住時只呼叫 `App::logic`，不呼叫 `ui`；`ctx.set_theme(Dark/Light)` 之後系統不再送主題變更事件，跟隨系統要用 `ThemePreference::System`。
