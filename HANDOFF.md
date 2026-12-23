# HANDOFF — readmd Rust 移植

更新時間：2026-12-24 02:27（台北時間）

## 目前任務

把原版（Python／Qt）閱讀器的分頁邏輯補進 Rust 版。

- 原始要求（`/rust-port`）：「試著用Rust重寫readmd 並且比對兩者啟動跟回應速度。在我同意前都不准自行提交Git要先讓我看完」
- 這一輪的要求：「rust版還缺分頁邏輯」→ 列出差距後，使用者說「除了(在分頁列內左右拖曳重排，含插入位置的 I 形指示線) 其他都做」。
- 範圍：把分頁拖出去變成新視窗、拖到別的視窗合併、多個視窗的規則、在空白分頁貼上 Markdown 與關閉前的存檔詢問。**在分頁列內左右拖曳重排不做。**

現況：**這一輪做完了，實機驗收全部跑完。** 程式在 `eb327a9`（使用者 2026-12-23 22:26 提交），新執行檔已換到 `dist\`。之後只改了驗收腳本和文件，**沒有提交**：`readmd-rs\tools\accept_windows.py`、`readmd-rs\PORTING.md`、這份 `HANDOFF.md`。

- 專案根目錄：`D:\software\Customize-Open-File\md`；Rust 版在 `D:\software\Customize-Open-File\md\readmd-rs\`，GUI 用 eframe/egui 0.38.1。
- 分支 `fix/search-center-on-jump`，HEAD `eb327a9`（使用者自己提交的）。這個分支沒有推到遠端。
- 使用者雙擊 `.md` 開的是 `D:\software\Customize-Open-File\md\dist\readmd-rs\readmd.exe`，**現在就是最新的建置**（22:23，12,020,736 bytes，SHA-256 `4F92031EBB3C7E70799662C33E906487FB41BA9C3D048A66087282CF6373DB48`，和 `readmd-rs\target\release\readmd.exe` 相同）。

## 已完成

### 這一輪（都在 `eb327a9` 裡）

| 項目 | 做法 |
|---|---|
| 把分頁拖出去變成新視窗 | 拖離分頁列 48 點以上放開。拖曳中有跟著游標的縮影和徽章（合併／拆分為新視窗／無動作） |
| 拖到別的視窗合併 | 放在另一個視窗的分頁列上；那個視窗畫出插入位置的指示線。目標被自己的視窗蓋住也認得，會把它疊上來（必要時暫時釘選） |
| 多個視窗 | 轉交來的檔案開在最後用過的視窗；拖空的視窗自己關掉；關掉最後一個視窗程式才結束；還原分頁只記最後關的那個視窗 |
| 貼上 | 在沒有檔案的分頁按 `Ctrl+V` 貼上 Markdown 原始碼；關分頁或關視窗前問「儲存／不儲存／取消」；選不儲存的可以用 `Ctrl+Shift+T` 找回來 |
| 歡迎頁 | 補回貼上的提示和 `Ctrl + V` 那一列（16 列，高度和原版相同） |
| 錄影排除 | 對照原版後改成所有視窗一起開關：按的那個視窗生效了才推給其他視窗 |

沒有加套件。

實機驗收抓到並修掉的問題（22:00～22:23）：

- 第一輪 `accept_windows.py`（20:51 的建置）26/29：拖出分頁時縮影一直留在螢幕外。
- 原因：框架把縮影設成不收滑鼠的視窗（`WS_EX_TRANSPARENT`）。系統要等這個程式的其他視窗都畫完才讓這種視窗畫，拖曳中來源視窗每一幀都在重畫，縮影就永遠輪不到。
- 修法：縮影第一次畫的時候自己找到視窗、改樣式，畫完才設成不收滑鼠；之後要重畫（徽章換字）時先改回來（`readmd-rs\src\app\tabdrag.rs` 的 `paint_ghost`、`update_ghost`，`readmd-rs\src\win32.rs` 新增 `set_click_through`）。縮影建立時不再用 `with_mouse_passthrough`。
- 這段只有真的視窗才會跑（測試裡 `embed_viewports` 時直接跳過），單元測試測不到，靠驗收腳本。腳本因此加了幾項：縮影的畫面顏色、徽章描邊／實心、合併時縮影跟到游標、等縮影搬到螢幕上才量、原視窗的標題等 2 秒。
- 第二項「原視窗換到別的分頁」只是腳本量得太早（原視窗的標題晚新視窗一兩幀才換），不是程式的錯。

驗證（最終程式碼，22:23 的建置）：

- `cargo test` 281 個全過（lib 261、差異 3、排版對照 17），clippy 無警告，`cargo fmt --check` 符合。
- 突變：293 個項目都還對得上程式碼（用 `mutate.py` 自己的比對函式檢查）。整組最後一次跑是 20:33（之後補的 `E1`、`E2`、`N11`、`Q22` 單獨跑過，都抓到）；修縮影之後沒有整組重跑，那段改動也沒有單元測試能抓。
- `accept_windows.py` 33/33（真正的桌面，22:24 左右）；2026-12-24 改完取色方式後又連跑兩次，都 33/33。
- `accept_title_bar.py --real-mouse` 33/33（真正的桌面）。
- `accept_minimized.py`、`accept_missing.py` 在 20:51 的建置上、在另一個桌面跑過，都通過；之後只改了縮影，沒有重跑。
- 結果已寫進 `D:\software\Customize-Open-File\md\readmd-rs\PORTING.md` 第 6 節。

### 2026-12-24 凌晨（還沒提交）

- 「跑貼上驗收」：`accept_windows.py --clipboard` 貼上的 4 項全過（`Ctrl+V` 貼進空白分頁、關視窗先問要不要存、選儲存開出系統的存檔對話框、對話框取消後視窗和分頁都留著），剪貼簿已放回。
- 同一次跑，縮影的 4 項取色檢查讀到程式不會畫的淺色 `#f4f7fc`（37 項過 33 項）。當時判斷是腳本用 PrintWindow 取色造成的，**這個判斷是錯的**，見下一節。
- 修法只改腳本：`accept_windows.py` 新增 `on_screen()`，縮影的取色改從螢幕讀、分成藍／暗／亮（縮影半透明，讀到的是疊在後面視窗上的顏色）；拿掉用不到的 `SURFACE`。這次沒有改程式。
- 診斷時加過暫時的追蹤輸出（`READMD_TRACE`），已全部拿掉（`git diff -- readmd-rs/src` 是空的）。
- `PORTING.md` 第 6 節已寫進貼上結果。

### 2026-12-24 拖曳時的透明視窗和白邊（還沒提交）

使用者錄影回報「拖拉時會出現一個透明視窗還有白邊」。逐幀看 643 幀，再對照框架原始碼：

| 看到的 | 原因 | 修法 |
|---|---|---|
| 很大的透明外框、白色圓角方塊，閃一下 | 框架建立視窗時先顯示、再設大小和位置，所以先在系統給的預設位置亮一下 | 縮影和新視窗都藏著建立，準備好才顯示（`tabdrag.rs` 的 `Ghost::new`、`multi.rs` 的 `adopt_new_windows`） |
| 縮影左邊一條白、上面有 `readmd-ghost` 字樣 | 框架的無邊框視窗留著標題列樣式；套上形狀之後，系統把標題列畫在內容上面。昨晚讀到的 `#f4f7fc` 就是它，不是 PrintWindow 造成的 | `win32::make_ghost` 真的拿掉標題列和邊框的樣式，也關掉開關動畫 |
| 拖標題列時只有白色細框跟著跑 | 不是程式的問題：這台電腦的 Windows 設定「拖曳時顯示視窗內容」是關的（只查詢，沒有改） | 不用修 |

- 順便修掉：`find_own_window` 走訪視窗時剛好有別的視窗關閉就會中斷、說找不到，改用 `EnumWindows`。
- `accept_windows.py` 加了一項（共 34 項）：拖曳期間不停地看有沒有閃過未完成的視窗或白邊。
- 真正的桌面上驗收：修正前的版本 33/34，只有新加的那一項失敗，抓到的和錄影裡一樣；修正後連跑 3 次都 34/34。`dist` 裡的 `readmd.exe` 已換成修正後的（SHA-256 `CAAAE806…9305`）。修正後的 `accept_title_bar.py --real-mouse` 也是 33/33。
- `cargo test` 284 個全過，clippy 無警告；突變 `U1`～`U5` 都抓到。電腦很忙時，計時類的測試（`twelve_megabyte_file_reads_quickly` 等）會超時，單獨跑 12 次都過。


### 今天中午到 19:20（都提交了）

| 要求 | 結果 | 提交 |
|---|---|---|
| 量 two-face 與新外框的速度影響 | 冷啟動沒有可分辨的差別，寫在 `readmd-rs\bench\RESULTS.md` | `75598ae` |
| 「補別名」 | `highlight.rs` 的 `ALIASES`（`shell`、`python3`、`docker`、`csharp` 等） | `75598ae` |
| 「把電腦預設開啟的.md改成rust版」 | 只改 ProgID `MarkdownReader.md` 的開啟指令，原值存在 `dist\readmd-rs\association-before.json` | 不在 git |
| 「把python的圓角改好」 | 原版也用 Windows 11 圓角，關閉鈕貼齊右上角 | `1996e63`、`596ebfa` |
| 「rust版還缺4個功能」 | 返回、設定面板、釘選、錄影排除 | `596ebfa` |
| 全形空白、`&emsp;` 的縮排（兩版都修） | 照留；整行只有空白的維持原樣 | `1a2ac3f` |
| 「PowerShell 程式碼區塊的顏色也補上」 | Rust 自己斷詞（`powershell.rs`），沒有加套件 | `1a2ac3f` |
| 「修掉那兩個 Rust 版的排版小差異」 | 一行開頭的空白不再自己占一列；程式碼圍欄頭尾的空行去掉 | `1a2ac3f` |

## 未完成

1. **上面這次修正沒有提交**（`readmd-rs\src\win32.rs`、`src\app\tabdrag.rs`、`src\app\multi.rs`、`src\app\tests\windows.rs`、`tools\accept_windows.py`、`tools\mutate.py`、`PORTING.md`、`HANDOFF.md`），等使用者自己提交。
2. 修縮影之後沒有整組重跑突變驗證（約 10 分鐘，只會證明其他部分沒被影響）。
3. 貼上之後真的存檔沒有實機驗過（腳本開到系統的存檔對話框就取消）。
4. 以前就沒驗的：拖曳檔案進視窗、`Ctrl+O` 對話框、選取與複製；被釘選的視窗蓋住目標時的暫時釘選只有單元測試；錄影排除沒有用錄影軟體錄；多視窗之後啟動速度沒有重量。
5. `accept_title_bar.py` 不加 `--real-mouse` 的模式現在按不動按鈕（9/26；修正前的執行檔結果完全相同，所以是腳本的問題，沒有查原因）。要驗收標題列一律加 `--real-mouse`。

Rust 版仍然沒有的功能：Mermaid、在分頁列內拖曳重排、英文介面、安裝檔與可攜版。

## 下一步

這一輪沒有剩下要做的事，等使用者指示。

1. 告訴使用者三個檔案可以提交；不要自己提交。
2. 之後要重跑驗收時，在 `D:\software\Customize-Open-File\md\readmd-rs` 執行（暫存資料夾自己建一個空的，例如 scratchpad 底下；每次跑之前問使用者）：

   ```powershell
   py -3.13 -X utf8 tools/accept_windows.py target\release\readmd.exe <暫存資料夾>
   ```

   - 約 30 秒，真的動滑鼠。加 `--clipboard` 會再驗貼上（多約 10 秒，暫時改剪貼簿，要另外問）。
   - 腳本每次按下前確認游標底下是測試視窗，發現使用者在動滑鼠就停手；按鍵前確認前景是測試視窗；只結束自己開的行程。
   - 想在使用者閒置時才跑，可以套 `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\wait_idle.py <閒置秒數> <最多等幾秒> <指令…>`。

3. 程式有改動時：跑 `cargo test -q`、`cargo clippy -q --all-targets -- -D warnings`、`cargo fmt --check`、`cargo build --release`，再把 exe 複製到 `dist\readmd-rs\readmd.exe`，並更新 `readmd-rs\PORTING.md` 第 6 節。

## 關鍵檔案路徑

文件：

- `D:\software\Customize-Open-File\md\readmd-rs\PORTING.md`：對照表、刻意的差異（第 3 節，多視窗與貼上在 3.2）、照原版實測重現的排版規則（第 4 節）、驗證結果（第 6 節）
- `D:\software\Customize-Open-File\md\readmd-rs\DESIGN.md`：範圍與設計決定、模組清單
- `D:\software\Customize-Open-File\md\readmd-rs\bench\RESULTS.md`：速度比較
- `D:\software\Customize-Open-File\md\docs\01-渲染.md`：原版全形空白與 `&emsp;` 的做法

多視窗的程式（都在 `D:\software\Customize-Open-File\md\readmd-rs\src\`）：

- `drag.rs`：拖曳的規則，不碰視窗系統（離開分頁列多遠才算、合併／拆分／無動作、游標下哪個視窗是目標、新視窗和縮影的位置）
- `app.rs`：每個視窗的狀態 `Win`、主程式 `ReadmdApp`、分頁列、畫面
- `app\multi.rs`：視窗清單、開關視窗、交給框架的外殼 `Shell`
- `app\tabdrag.rs`：拖曳中的縮影與指示線、把分頁搬到別的視窗
- `app\pasted.rs`：貼上、關閉前的存檔詢問；`save_dialog.rs`：詢問與通知的對話框
- `win32.rs`：游標下的視窗堆疊、疊到上層、縮影視窗的透明度、形狀與不收滑鼠、存檔對話框
- `app\tests\windows.rs`：多視窗、拖曳、貼上的測試

工具（都在 `D:\software\Customize-Open-File\md\readmd-rs\tools\`）：

- `mutate.py`：突變驗證
- `accept_windows.py`：拆分、合併、多視窗、貼上的實機驗收
- `accept_title_bar.py`、`accept_minimized.py`、`accept_missing.py`：既有的實機驗收
- `qtblocks.py`（量原版排版）對 `D:\software\Customize-Open-File\md\readmd-rs\examples\dump_layout.rs`（量 Rust）

常用指令，Rust（在 `D:\software\Customize-Open-File\md\readmd-rs` 執行）：

```powershell
cargo test -q
cargo clippy -q --all-targets -- -D warnings
cargo fmt --check
cargo build --release
py -3.13 -X utf8 tools/mutate.py . <報告檔>
py -3.13 -X utf8 tools/accept_windows.py target\release\readmd.exe <暫存資料夾>
py -3.13 -X utf8 tools/accept_title_bar.py target\release\readmd.exe ..\sample.md <暫存資料夾> --real-mouse
```

- `mutate.py` 後面可以接編號只跑幾個：空白 `X1`～`X13`，PowerShell `Y1`～`Y29`，開頭的空白與圍欄空行 `Z1`～`Z8`，拖曳規則 `D1`～`D21`，貼上與存檔詢問 `Q1`～`Q30`，多視窗與拖曳 `M1`～`M40`，錄影排除推給其他視窗 `E1`、`E2`。整組 293 個約 10 分鐘。
- `B1`～`B5`、`P1`～`P4` 有重複編號，指定時會跑到兩個。加新編號前先確認字母沒用過（已用：A B C D E F G H I K M N P Q R S T V W X Y Z）。
- `mutate.py` 比對字串不管空白和換行（`find()`），檢查項目有沒有過期要用它，不能用 `str.count`。

常用指令，原版（在 `D:\software\Customize-Open-File\md` 執行；每個區塊開一個行程、同時跑 5 個，全部約 2.5 分鐘）：

```powershell
py -3.13 -X utf8 tools/smoke_test.py --list
py -3.13 -X utf8 tools/smoke_test.py --only <區塊名稱>
.\build.ps1 -OneDir
```

暫存腳本（可能被清掉）：

- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\wait_idle.py`：等使用者閒置夠久才跑後面的指令
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\diag_tear.py`：只做一次拖出分頁、印出縮影位置與視窗清單的診斷（約 5 秒，真的動滑鼠）；程式要另外加 `READMD_TRACE` 追蹤才會寫 log，追蹤已拿掉
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\diag_color.py`、`diag_print.py`：拖出分頁後 3 秒內每 10 毫秒記錄縮影的視窗樣式和螢幕上的顏色（後者另外用 PrintWindow 取色），查縮影閃淺色用的
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\on_hidden_desktop.py`：把任何一支 Python 腳本（連同它開的行程）放到另一個桌面跑，輸出寫檔，結束時整組行程一起收掉
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\accept_hidden_new.py <輸出資料夾> min miss`：用上面那支，在另一個桌面跑兩支轉交驗收，執行檔取 `target\release`（`accept_hidden_all.py` 相同，但取 `dist`）
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\qt_welcome.py`：量原版歡迎頁的高度
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\alldocs.py`：一次跑完既有文件的兩版總高度比對（71 組，約 30 秒）
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\loc.py`：算程式行數（`PORTING.md` 那個數字的算法）
- `C:\Users\samho\AppData\Local\Temp\claude\s\194001600486\scratchpad\tf\`：更早的腳本。`sections.py` 平行跑原版全部測試區塊；`ps\cmp.py` 把真實的 `.ps1` 逐字和 Pygments 比；`ps\probe.py`、`ps\probe2.py` 是排版差異的邊界情況；`ws\par.py` 是兩版排版 × 10 種設定

可以清掉的：

- `D:\software\Customize-Open-File\md\dist\readmd-rs\readmd.old.exe`：13:47 的舊建置。22:20 查時已經沒有行程在用它（之前用它的 PID 54076 已經關了），可以刪，但沒問過使用者。
- `D:\software\Customize-Open-File\md\readmd-rs\target\mutants\`：約 12 GB，突變驗證的複本，下次跑會重建。

## 注意事項

- **沒有使用者同意不要 commit、push**，也不要切換分支。動手前先看 `git log` 和 `git status`，使用者會自己提交。
- **`accept_windows.py`、`accept_title_bar.py --real-mouse`、`diag_tear.py` 只能在真正的桌面上跑，絕對不要用 `on_hidden_desktop.py` 放到另一個桌面：它們送出的滑鼠和鍵盤會落在使用者的桌面上。** 每次跑之前都要問使用者；`--clipboard` 要另外問。
- 會開視窗或動滑鼠的測試，等使用者閒置或同意才跑。量速度時不要同時編譯。
- 原版的 `app\` 只在使用者點名要改時才動；改完要用 `build.ps1` 重建執行檔。
- 不要跑這兩支：
  - `D:\software\Customize-Open-File\md\tools\benchmark_startup.py`：會用 `taskkill /IM` 關掉使用者開著的所有閱讀器。
  - `D:\software\Customize-Open-File\md\tools\install_association.py`：會把 `.md` 改回用原版開。
- **檔案關聯不能從 Claude 的 shell 查或改。** 那裡看到的是 App 的私有複本，和使用者實際的值不同。
- 只用 PID 關自己開的行程。Cloud_Atlas、blender、comfyui 的行程，以及使用者自己開的閱讀器都不要動。
- 測試一律設 `MDREADER_PIPE_NAME` 和 `MDREADER_PORTABLE_ROOT`，才不會碰到使用者的視窗與設定。
- 換上新的 Rust 執行檔：重建後要複製到 `dist\readmd-rs\readmd.exe`，使用者雙擊才會用到。使用者開著視窗時，把正在用的 exe 改名再複製新的，不要關掉視窗。
- 每個檔案保留原本的換行格式。`readmd-rs\PORTING.md`、`readmd-rs\DESIGN.md`、`readmd-rs\src\title_bar.rs` 是 CRLF；其他 Rust 原始碼、`HANDOFF.md`、`mutate.py`、`accept_*.py` 是 LF；`app\`、`docs\` 混用，改之前先查。Git Bash 的 `sed -i` 會剝掉 CR，不要用在 CRLF 的檔案上。`git apply` 會把套到的檔案整個寫成 CRLF，套完要改回來。用 Python 改檔時以 `newline=""` 或位元組讀寫。
- Python 一律 `py -3.13 -X utf8`。含反斜線的內容用 Write 工具寫成檔再執行，不要靠 bash heredoc。`.ps1` 只用 ASCII。
- 新斷言要做突變驗證（驗收腳本的新檢查：用修之前的建置跑會失敗就算）。註解不要點名品牌（寫「瀏覽器」）。一律用繁體中文回覆，含下一步提示框。
- 加任何新套件前，依全域 CLAUDE.md 第 1 節查 registry、用第 8 節格式回報，等使用者同意；版本用 `=` 釘死。
- workflow 只在使用者要求時用，紅線 1.5M tokens／25 agents。

## 背景補充

多視窗的架構：

- 每個視窗的狀態是 `Win`。主程式 `ReadmdApp` 隨時拿著一個「正在處理的視窗」（`win`），其他的放在 `others`，用 `switch_to` 交換。`Shell` 把主程式包起來交給框架，每一幀把每個子視窗登記一次。
- 第一個視窗是框架的根視窗，一關程式就結束。所以還有別的視窗時，關它只是藏起來（送 `CancelClose` 和 `Visible(false)`），分頁和狀態丟掉；最後一個視窗關了才真的結束。
- 新視窗先建在螢幕外，找到視窗代碼、套上圓角和錄影排除、畫完第一幀之後才搬到該出現的地方。
- 縮影也是先建在螢幕外；它第一次畫的時候自己找到視窗代碼（存在 `GhostShared.hwnd`）、改成分層／不搶焦點／工具視窗、套透明度與形狀，畫完叫醒來源視窗，來源視窗才把它搬到游標旁。

和原版不同的地方（細節在 `PORTING.md` 3.2）：

- 主題、字級等設定所有視窗共用，在一個視窗改了其他視窗立刻跟著變（原版只有語言和錄影排除會推給其他視窗）。
- 錄影排除和原版一樣是所有視窗一起開關；釘選是每個視窗各自的，設定檔記最後切換的值，新視窗照它。
- 存檔詢問畫在視窗裡（原版用系統的訊息方塊）；問的時候快捷鍵不作用，Enter 是儲存、Esc 是取消。
- 剪貼簿沒有文字時不會有提示（框架不送事件）；只有空白時才有。
- 只剩一個分頁的視窗拖到空白處是「無動作」（原版也是）。

egui 0.38.1 與 Windows 的重點（都對過原始碼或實測）：

- 子視窗每一幀都要重新登記，沒登記的在那一幀結束時被關掉；登記用的設定要固定不變（框架會比對差異）。
- 背景執行緒的 `ctx.request_repaint()` 會落在「當下的」視窗上，所以一律用 `app::wake`（指定根視窗）。
- 根視窗收到關閉要求時，同一幀送 `CancelClose` 才留得住。
- `Ctrl+V` 只會以 `Event::Paste(文字)` 送來，剪貼簿沒有文字就什麼都不送。
- 視窗最小化或被遮住時只呼叫 `App::logic`，不呼叫 `ui`。
- `ctx.set_theme(Dark/Light)` 之後系統不再送主題變更事件，跟隨系統要用 `ThemePreference::System`。
- 有 `WS_EX_TRANSPARENT` 的視窗，系統要等同一個程式的其他視窗都畫完才送它重畫；其他視窗一直在重畫的話它就畫不到（實測，見上面縮影的修法）。
- 框架的無邊框視窗其實留著 `WS_CAPTION`，只是讓內容蓋過去。對它用 `SetWindowRgn` 的話，系統會自己畫出標題列；要先拿掉樣式。
- 框架建立視窗是先顯示、再設大小和位置。會閃到使用者的視窗一律 `with_visible(false)` 建立，準備好再顯示。
- 測試裡的多視窗：`Window` 的 `target` 指定要畫哪個子視窗（直接呼叫 `child_ui`）；要測 `Shell` 本身得先 `ctx.set_embed_viewports(false)`，再自己呼叫框架回傳的每個視窗的回呼。

其他：

- 相依套件都用 `=` 釘版本：eframe/egui 0.38.1、pulldown-cmark 0.13.6、syntect 5.3.0、two-face 0.5.1、image 0.25.10、skrifa 0.49.0、windows-sys 0.101.0。
- 另一個桌面（`CreateDesktop`）上程式不畫畫面、不處理點擊，所以只有不看畫面、不送滑鼠的驗收（`accept_minimized.py`、`accept_missing.py`）能放過去。
- `HANDOFF.md`、`docs\07-打包與發布.md`、`Mermaid 測試.md` 的總高度兩版不同，是 Markdown 方言與 Mermaid 的已知差異，不是錯誤。`readmd-rs\PORTING.md`、`readmd-rs\bench\RESULTS.md` 也不同（縮排 2 格的巢狀清單，原版要 4 格才算巢狀）。
- 全形空白原本是被兩個地方弄丟的：Python-Markdown 的 `str.strip()` 去掉行首的，Qt 的 HTML 解析器再把句中的縮成半形空白。
- 語法集 `two-face` 有 PowerShell，但那份要用 C 寫的 Oniguruma，所以改成自己斷詞。樣本 `readmd-rs\tests\data\powershell.ps1` 改了之後，要跑 `readmd-rs\tools\gen_powershell.py` 重新產生期望值。
