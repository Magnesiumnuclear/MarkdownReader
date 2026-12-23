# HANDOFF — readmd Rust 移植

更新時間：2026-12-23 21:10（台北時間）

## 目前任務

把原版（Python／Qt）閱讀器的分頁邏輯補進 Rust 版。

- 原始要求（`/rust-port`）：「試著用Rust重寫readmd 並且比對兩者啟動跟回應速度。在我同意前都不准自行提交Git要先讓我看完」
- 這一輪的要求：「rust版還缺分頁邏輯」→ 列出差距後，使用者說「除了(在分頁列內左右拖曳重排，含插入位置的 I 形指示線) 其他都做」。
- 範圍：把分頁拖出去變成新視窗、拖到別的視窗合併、多個視窗的規則、在空白分頁貼上 Markdown 與關閉前的存檔詢問。**在分頁列內左右拖曳重排不做。**

現況：**程式寫完，單元測試與突變驗證全過；還沒在真正的桌面上跑過，新執行檔也還沒換到 `dist\`，沒有提交。** 21:00 已經問使用者能不能跑實機驗收，還沒得到回答。

- 專案根目錄：`D:\software\Customize-Open-File\md`；Rust 版在 `D:\software\Customize-Open-File\md\readmd-rs\`，GUI 用 eframe/egui 0.38.1。
- 分支 `fix/search-center-on-jump`，HEAD `1a2ac3f`（使用者自己提交的）。這個分支沒有推到遠端。
- 使用者雙擊 `.md` 開的是 `D:\software\Customize-Open-File\md\dist\readmd-rs\readmd.exe`，**目前還是 19:03 的建置（11,812,864 bytes，沒有多視窗）**。
- 新的執行檔在 `D:\software\Customize-Open-File\md\readmd-rs\target\release\readmd.exe`（20:51 建置，12,019,200 bytes）。

## 已完成

### 這一輪（都還沒提交）

| 項目 | 做法 |
|---|---|
| 把分頁拖出去變成新視窗 | 拖離分頁列 48 點以上放開。拖曳中有跟著游標的縮影和徽章（合併／拆分為新視窗／無動作） |
| 拖到別的視窗合併 | 放在另一個視窗的分頁列上；那個視窗畫出插入位置的指示線。目標被自己的視窗蓋住也認得，會把它疊上來（必要時暫時釘選） |
| 多個視窗 | 轉交來的檔案開在最後用過的視窗；拖空的視窗自己關掉；關掉最後一個視窗程式才結束；還原分頁只記最後關的那個視窗 |
| 貼上 | 在沒有檔案的分頁按 `Ctrl+V` 貼上 Markdown 原始碼；關分頁或關視窗前問「儲存／不儲存／取消」；選不儲存的可以用 `Ctrl+Shift+T` 找回來 |
| 歡迎頁 | 補回貼上的提示和 `Ctrl + V` 那一列（16 列，高度和原版相同） |
| 錄影排除 | 對照原版後改成所有視窗一起開關：按的那個視窗生效了才推給其他視窗 |

沒有加套件。

還沒提交的檔案（`git status` 列出的全部）：

- 新檔：
  - `D:\software\Customize-Open-File\md\readmd-rs\src\drag.rs`
  - `D:\software\Customize-Open-File\md\readmd-rs\src\save_dialog.rs`
  - `D:\software\Customize-Open-File\md\readmd-rs\src\app\multi.rs`、`tabdrag.rs`、`pasted.rs`、`tests\windows.rs`
  - `D:\software\Customize-Open-File\md\readmd-rs\tools\accept_windows.py`
- 改動：`D:\software\Customize-Open-File\md\readmd-rs\src\` 的 `app.rs`、`tabs.rs`、`win32.rs`、`document.rs`、`pages.rs`、`lib.rs`、`main.rs`；`readmd-rs\tests\layout_qt.rs`；`readmd-rs\tools\mutate.py`
- 文件：`readmd-rs\PORTING.md`、`readmd-rs\DESIGN.md`、這份 `HANDOFF.md`

驗證（最終程式碼，20:51 的建置）：

- `cargo test` 281 個全過（lib 261、差異 3、排版對照 17），clippy 無警告，`cargo fmt --check` 符合。
- 突變驗證 293 個全部抓到。整組 291 個在 20:33 跑，有 2 個沒過，都是驗證這邊的問題：`N11` 的字串沒跟著程式改、`Q22` 的測試沒測到那個守衛；修完重跑通過。之後補的 `E1`、`E2`（錄影排除推給其他視窗）單獨跑通過。
- 這一輪新加的測試：`drag.rs` 9 個（規則）、`app\tests\windows.rs` 17 個（視窗之間的行為；測試裡沒有真的視窗，直接呼叫每個視窗的畫面函式）、`save_dialog.rs` 2 個、`tabs.rs` 2 個。
- 歡迎頁的高度：用原版實際排版量到 1168.3（同一支腳本在 15 列時量到舊值 1047.3），Rust 相同。
- `accept_minimized.py`、`accept_missing.py` 20:51 在另一個桌面（使用者看不到）用新執行檔跑過，都通過，0.16 秒內還原。這只證明單一視窗的開啟、轉交、關閉沒壞。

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

1. **實機驗收沒跑。** 卡在要使用者同意（會開視窗、動滑鼠約 30 秒）。拆分、合併、多個視窗、貼上，在真正的桌面上一次都沒跑過：縮影視窗（透明度、形狀、不擋滑鼠）、看穿視窗找目標、把目標疊上來、第一個視窗藏起來、新視窗從螢幕外搬進來、系統的存檔對話框，全部只有單元測試，而單元測試碰不到視窗系統。
2. **驗收腳本 `accept_windows.py` 本身沒跑過**，可能有錯（例如它假設每個分頁是最小寬度 92 點、縮影視窗的不透明度是 230／115）。第一次失敗時先分清楚是腳本還是程式。
3. **`accept_title_bar.py --real-mouse` 沒有在新執行檔上重跑。** 視窗外框的程式沒改，但根視窗現在經過 `Shell`。
4. **新執行檔沒換到 `dist\`。** 刻意等實機驗收通過才換，免得使用者日常用到沒驗過的版本。
5. 沒有提交（使用者自己提交）。
6. 以前就沒驗的：拖曳檔案進視窗、`Ctrl+O` 對話框、選取與複製；錄影排除沒有用錄影軟體錄；多視窗之後速度沒有重量。

Rust 版仍然沒有的功能：Mermaid、在分頁列內拖曳重排、英文介面、安裝檔與可攜版。

## 下一步

1. 等使用者回答能不能跑實機驗收。同意後在 `D:\software\Customize-Open-File\md\readmd-rs` 執行（暫存資料夾自己建一個空的，例如 scratchpad 底下）：

   ```powershell
   py -3.13 -X utf8 tools/accept_windows.py target\release\readmd.exe <暫存資料夾>
   ```

   ```powershell
   py -3.13 -X utf8 tools/accept_title_bar.py target\release\readmd.exe ..\sample.md <暫存資料夾> --real-mouse
   ```

   - 要驗貼上就在第一行後面加 `--clipboard`：會暫時改掉剪貼簿的文字，做完放回去；剪貼簿裡不是文字就略過。這個要另外問使用者。
   - 腳本每次按下前會確認游標底下是測試視窗，發現使用者在動滑鼠就停手；只結束自己開的行程。

2. 有失敗就修（程式或腳本），改完重跑 `cargo test -q`、`cargo clippy -q --all-targets -- -D warnings`、`cargo fmt --check`、相關的突變，再 `cargo build --release`，然後再問一次能不能跑。
3. 通過後換上新執行檔：`dist\readmd-rs\readmd.exe` 被占用時先改名再複製，不要關使用者的視窗。

   ```powershell
   Copy-Item D:\software\Customize-Open-File\md\readmd-rs\target\release\readmd.exe D:\software\Customize-Open-File\md\dist\readmd-rs\readmd.exe
   ```

4. 把實機驗收的結果寫進 `readmd-rs\PORTING.md` 第 6 節的「實機驗收」「沒驗到」兩列和這份文件。
5. 告訴使用者可以提交了；不要自己提交。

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
- `win32.rs`：游標下的視窗堆疊、疊到上層、縮影視窗的透明度與形狀、存檔對話框
- `app\tests\windows.rs`：多視窗、拖曳、貼上的測試

工具（都在 `D:\software\Customize-Open-File\md\readmd-rs\tools\`）：

- `mutate.py`：突變驗證
- `accept_windows.py`：拆分、合併、多視窗、貼上的實機驗收（新寫的，沒跑過）
- `accept_title_bar.py`、`accept_minimized.py`、`accept_missing.py`：既有的實機驗收
- `qtblocks.py`（量原版排版）對 `D:\software\Customize-Open-File\md\readmd-rs\examples\dump_layout.rs`（量 Rust）

常用指令，Rust（在 `D:\software\Customize-Open-File\md\readmd-rs` 執行）：

```powershell
cargo test -q
cargo clippy -q --all-targets -- -D warnings
cargo fmt --check
cargo build --release
py -3.13 -X utf8 tools/mutate.py . <報告檔>
```

- `mutate.py` 後面可以接編號只跑幾個：空白 `X1`～`X13`，PowerShell `Y1`～`Y29`，開頭的空白與圍欄空行 `Z1`～`Z8`，拖曳規則 `D1`～`D21`，貼上與存檔詢問 `Q1`～`Q30`，多視窗與拖曳 `M1`～`M40`，錄影排除推給其他視窗 `E1`、`E2`。整組 293 個約 10 分鐘。
- `B1`～`B5`、`P1`～`P4` 有重複編號，指定時會跑到兩個。加新編號前先確認字母沒用過（已用：A B C D E F G H I K M N P Q R S T V W X Y Z）。

常用指令，原版（在 `D:\software\Customize-Open-File\md` 執行；每個區塊開一個行程、同時跑 5 個，全部約 2.5 分鐘）：

```powershell
py -3.13 -X utf8 tools/smoke_test.py --list
py -3.13 -X utf8 tools/smoke_test.py --only <區塊名稱>
.\build.ps1 -OneDir
```

暫存腳本（可能被清掉）：

- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\on_hidden_desktop.py`：把任何一支 Python 腳本（連同它開的行程）放到另一個桌面跑，輸出寫檔，結束時整組行程一起收掉
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\accept_hidden_new.py <輸出資料夾> min miss`：用上面那支，在另一個桌面跑兩支轉交驗收，執行檔取 `target\release`（`accept_hidden_all.py` 相同，但取 `dist`）
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\qt_welcome.py`：量原版歡迎頁的高度
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\alldocs.py`：一次跑完既有文件的兩版總高度比對（71 組，約 30 秒）
- `C:\Users\samho\AppData\Local\Temp\claude\s\125252719492\scratchpad\loc.py`：算程式行數（`PORTING.md` 那個數字的算法）
- `C:\Users\samho\AppData\Local\Temp\claude\s\194001600486\scratchpad\tf\`：更早的腳本。`sections.py` 平行跑原版全部測試區塊；`ps\cmp.py` 把真實的 `.ps1` 逐字和 Pygments 比；`ps\probe.py`、`ps\probe2.py` 是排版差異的邊界情況；`ws\par.py` 是兩版排版 × 10 種設定

可以清掉的：

- `D:\software\Customize-Open-File\md\dist\readmd-rs\readmd.old.exe`：20:55 時使用者有一個視窗（PID 54076，14:39 開的）還在用它。**那個視窗關掉之前，再雙擊的檔案都會交給它顯示**；關掉後就可以刪。
- `D:\software\Customize-Open-File\md\readmd-rs\target\mutants\`：約 12 GB，突變驗證的複本，下次跑會重建。

## 注意事項

- **沒有使用者同意不要 commit、push**，也不要切換分支。動手前先看 `git log` 和 `git status`，使用者會自己提交。
- **`accept_windows.py`、`accept_title_bar.py --real-mouse` 只能在真正的桌面上跑，絕對不要用 `on_hidden_desktop.py` 放到另一個桌面：它們送出的滑鼠和鍵盤會落在使用者的桌面上。** 每次跑之前都要問使用者。
- 會開視窗或動滑鼠的測試，等使用者閒置或同意才跑。量速度時不要同時編譯。
- 原版的 `app\` 只在使用者點名要改時才動；改完要用 `build.ps1` 重建執行檔。
- 不要跑這兩支：
  - `D:\software\Customize-Open-File\md\tools\benchmark_startup.py`：會用 `taskkill /IM` 關掉使用者開著的所有閱讀器。
  - `D:\software\Customize-Open-File\md\tools\install_association.py`：會把 `.md` 改回用原版開。
- **檔案關聯不能從 Claude 的 shell 查或改。** 那裡看到的是 App 的私有複本，和使用者實際的值不同。
- 只用 PID 關自己開的行程。使用者的閱讀器（PID 54076）、Cloud_Atlas、blender、comfyui 的行程都不要動。
- 測試一律設 `MDREADER_PIPE_NAME` 和 `MDREADER_PORTABLE_ROOT`，才不會碰到使用者的視窗與設定。
- 換上新的 Rust 執行檔：重建後要複製到 `dist\readmd-rs\readmd.exe`，使用者雙擊才會用到。使用者開著視窗時，把正在用的 exe 改名再複製新的，不要關掉視窗。
- 每個檔案保留原本的換行格式。`readmd-rs\PORTING.md`、`readmd-rs\DESIGN.md`、`readmd-rs\src\title_bar.rs` 是 CRLF；其他 Rust 原始碼、`HANDOFF.md`、`mutate.py`、`accept_*.py` 是 LF；`app\`、`docs\` 混用，改之前先查。Git Bash 的 `sed -i` 會剝掉 CR，不要用在 CRLF 的檔案上。`git apply` 會把套到的檔案整個寫成 CRLF，套完要改回來。用 Python 改檔時以 `newline=""` 讀寫。
- Python 一律 `py -3.13 -X utf8`。含反斜線的內容用 Write 工具寫成檔再執行，不要靠 bash heredoc。`.ps1` 只用 ASCII。
- 新斷言要做突變驗證。註解不要點名品牌（寫「瀏覽器」）。一律用繁體中文回覆，含下一步提示框。
- 加任何新套件前，依全域 CLAUDE.md 第 1 節查 registry、用第 8 節格式回報，等使用者同意；版本用 `=` 釘死。
- workflow 只在使用者要求時用，紅線 1.5M tokens／25 agents。

## 背景補充

多視窗的架構：

- 每個視窗的狀態是 `Win`。主程式 `ReadmdApp` 隨時拿著一個「正在處理的視窗」（`win`），其他的放在 `others`，用 `switch_to` 交換。`Shell` 把主程式包起來交給框架，每一幀把每個子視窗登記一次。
- 第一個視窗是框架的根視窗，一關程式就結束。所以還有別的視窗時，關它只是藏起來（送 `CancelClose` 和 `Visible(false)`），分頁和狀態丟掉；最後一個視窗關了才真的結束。
- 新視窗先建在螢幕外，找到視窗代碼、套上圓角和錄影排除、畫完第一幀之後才搬到該出現的地方。

和原版不同的地方（細節在 `PORTING.md` 3.2）：

- 主題、字級等設定所有視窗共用，在一個視窗改了其他視窗立刻跟著變（原版只有語言和錄影排除會推給其他視窗）。
- 錄影排除和原版一樣是所有視窗一起開關；釘選是每個視窗各自的，設定檔記最後切換的值，新視窗照它。
- 存檔詢問畫在視窗裡（原版用系統的訊息方塊）；問的時候快捷鍵不作用，Enter 是儲存、Esc 是取消。
- 剪貼簿沒有文字時不會有提示（框架不送事件）；只有空白時才有。
- 只剩一個分頁的視窗拖到空白處是「無動作」（原版也是）。

egui 0.38.1 的重點（都對過原始碼）：

- 子視窗每一幀都要重新登記，沒登記的在那一幀結束時被關掉；登記用的設定要固定不變（框架會比對差異）。
- 背景執行緒的 `ctx.request_repaint()` 會落在「當下的」視窗上，所以一律用 `app::wake`（指定根視窗）。
- 根視窗收到關閉要求時，同一幀送 `CancelClose` 才留得住。
- `Ctrl+V` 只會以 `Event::Paste(文字)` 送來，剪貼簿沒有文字就什麼都不送。
- 視窗最小化或被遮住時只呼叫 `App::logic`，不呼叫 `ui`。
- `ctx.set_theme(Dark/Light)` 之後系統不再送主題變更事件，跟隨系統要用 `ThemePreference::System`。
- 測試裡的多視窗：`Window` 的 `target` 指定要畫哪個子視窗（直接呼叫 `child_ui`）；要測 `Shell` 本身得先 `ctx.set_embed_viewports(false)`，再自己呼叫框架回傳的每個視窗的回呼。

其他：

- 相依套件都用 `=` 釘版本：eframe/egui 0.38.1、pulldown-cmark 0.13.6、syntect 5.3.0、two-face 0.5.1、image 0.25.10、skrifa 0.49.0、windows-sys 0.101.0。
- 另一個桌面（`CreateDesktop`）上程式不畫畫面、不處理點擊，所以只有不看畫面、不送滑鼠的驗收（`accept_minimized.py`、`accept_missing.py`）能放過去。
- `HANDOFF.md`、`docs\07-打包與發布.md`、`Mermaid 測試.md` 的總高度兩版不同，是 Markdown 方言與 Mermaid 的已知差異，不是錯誤。`readmd-rs\PORTING.md`、`readmd-rs\bench\RESULTS.md` 也不同（縮排 2 格的巢狀清單，原版要 4 格才算巢狀）。
- 全形空白原本是被兩個地方弄丟的：Python-Markdown 的 `str.strip()` 去掉行首的，Qt 的 HTML 解析器再把句中的縮成半形空白。
- 語法集 `two-face` 有 PowerShell，但那份要用 C 寫的 Oniguruma，所以改成自己斷詞。樣本 `readmd-rs\tests\data\powershell.ps1` 改了之後，要跑 `readmd-rs\tools\gen_powershell.py` 重新產生期望值。
