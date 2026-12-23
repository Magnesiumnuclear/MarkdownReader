# readmd-rs 設計稿（2026-12-22 已核准）

把 `app/` 的 Markdown 閱讀器核心子集移植成 Rust，並與 Python 版比較啟動與回應速度。
這份是**動工前**的設計，35 條取捨在 2026-12-22 照建議核准。實際做法和這份不同的地方（例如第 12 條的編碼
改用 Python 匯出的對照表、不用 encoding_rs；第 16 條的標題列在 2026-12-23 改成程式自己畫；第 17、24 條與
「不做」裡的返回、設定面板、釘選、錄影排除在 2026-12-23 補上）以 `PORTING.md` 為準。

行為依據：8 份規格（7 份子系統規格與 1 份複查報告，共約 950 條行為、26 條關鍵宣稱經原始碼核對），
放在 `C:\Users\samho\AppData\Local\Temp\claude\s\194001600486\scratchpad\spec\`。

---

## 1. 範圍

**要做**（你在第一輪選的「核心閱讀器」）

| 類別 | 內容 |
|---|---|
| 開檔 | 命令列多個路徑、`Ctrl+O`（系統開檔對話框）、拖放多檔、本機 Markdown 連結開新分頁；編碼偵測與鎖定重試；資料夾、找不到、沒權限、其他錯誤的錯誤頁 |
| 排版 | 標題、段落、粗體、斜體、刪除線、行內碼、程式碼區塊（語法高亮）、引言、清單（含巢狀、有序起始號）、任務清單、表格（含對齊）、分隔線、註腳、定義清單、裸網址／`www.`／email 自動連結、YAML front matter 屬性表、圖片（相對路徑、只縮不放、破圖佔位）、大檔警告 |
| 分頁 | 開、關、切換、延後載入分頁、`Ctrl+Tab`／`Ctrl+PgDn` 等循環、`Ctrl+1…9`、`Ctrl+Shift+T` 最近關閉（10 筆）、`Ctrl+T` 空白分頁、`Ctrl+W`／`Esc` 關分頁、還原上次分頁（設定值，預設關）；`Ctrl+V` 把 Markdown 原始碼貼進空白分頁、關閉前問要不要存檔（2026-12-23 加入範圍） |
| 多視窗 | 把分頁拖出分頁列拆成新視窗、拖到別的視窗的分頁列合併（縮影、徽章、插入位置的指示線）；轉交來的檔案開在最後用過的視窗；關掉最後一個視窗才結束（2026-12-23 加入範圍） |
| 視窗 | 無邊框、自己畫的標題列（拖曳移動、雙擊最大化、邊緣縮放；2026-12-23 加入範圍） |
| 閱讀 | 深淺色（跟隨系統／手動，`Ctrl+D`）、字級 `Ctrl+ + / - / 0`（7–30）、行高與內文寬度（讀設定值）、`F5`／`Ctrl+R` 重載、存檔自動重載並保留捲動位置、檔案消失提示、`F11` 最大化、`Ctrl+/` 狀態列 |
| 搜尋 | `Ctrl+F` 浮動搜尋列、去抖 120 ms、區分大小寫（`Alt+C`）、全字（`Alt+W`）、計數、`Enter`／`Shift+Enter` 循環、跳到命中時靠邊才置中、選項記住 |
| 狀態列 | 路徑（點一下在檔案總管選取）、編碼、大小、行數、字數、修改時間；滑過連結時顯示目標 |
| 單一實例 | 第二次啟動把路徑經具名管道交給第一個實例後結束；多選連發判定（0.4 秒內的同批檔案開成延後分頁） |
| 穩健 | 未攔截的錯誤（panic）寫入 `error.log` |

**不做**：Mermaid（當一般程式碼區塊顯示）、在分頁列內左右拖曳重排分頁、英文介面、安裝檔、可攜版的 `portable.txt`。
~~設定面板、錄影擷取排除、釘選最上層、分頁拖曳拆分合併與多視窗、`Ctrl+V` 貼上原始碼（連同關閉時的存檔詢問）~~
原本也不做，2026-12-23 補上。

---

## 2. 架構

一個執行檔 `readmd.exe`，沒有另外的轉交器：Rust 本體啟動夠快，第二個行程自己把路徑送出去就結束。

```
main.rs        進入點：panic hook → 解析命令列 → 試著轉交（成功就結束，不建任何視窗）→ 開管道伺服器 → 開視窗
config.rs      常數（對應 app/config.py；名稱與值照抄）
settings.rs    設定檔讀寫（INI，鍵名沿用 QSettings 的鍵）
document.rs    讀檔、編碼偵測、重試、DocumentMeta、錯誤分類          ← app/document.py 前半
frontmatter.rs YAML front matter 判定與解析                           ← document.py
markdown.rs    pulldown-cmark 事件 → 自己的區塊模型（Block / Span）   ← document.py + qt_html.py
autolink.rs    裸網址／www／email 掃描與修剪                           ← qt_html.BareUrlTreeprocessor
slug.rs        標題 id（Unicode slug、重複加 _N）                      ← toc 擴充的 slugify_unicode
highlight.rs   syntect 高亮（背景執行緒載入語法集）
powershell.rs  PowerShell 的斷詞（語法集裡的那份不能用）              ← Pygments 的 PowerShellLexer
layout.rs      區塊模型 → egui Galley；依寬度排版、只畫可見區塊、命中矩形
search.rs      比對（大小寫、全字、不重疊）、命中清單、目前命中、置中判斷  ← find_bar.py 的純邏輯
tabs.rs        分頁清單、關閉後焦點、最近關閉堆疊、Ctrl+1..9、open_paths 規則、貼上的分頁要不要問存檔
drag.rs        拖曳分頁的規則：離開分頁列多遠才算拖出去、放開會合併還是拆分、游標下哪個視窗是目標、
               新視窗和縮影放哪裡                                        ← tab_bar.py + window_manager.py
links.rs       連結分派（錨點／本機 md／其他本機檔／外部網址）           ← viewer._on_anchor_clicked
ipc.rs         具名管道客戶端與伺服器、管道名稱、連發判定狀態機          ← single_instance.py + window_manager
watch.rs       檔案監看執行緒（輪詢 stamp，去抖 150 ms、讀不到 300 ms 重試） ← viewer 監看三層
theme.rs       色票（light/dark 各 26 色）、字型載入、系統深淺色
app.rs         主程式：每個視窗的狀態（Win）、分頁列、文件區、搜尋列、狀態列、快捷鍵
app/multi.rs   視窗清單、開關視窗、把每個視窗登記給框架的外殼（Shell）  ← window_manager.py + closeEvent
app/tabdrag.rs 拖曳中的縮影與指示線、把分頁搬到別的視窗                ← viewer._on_tab_detached 等
app/pasted.rs  貼上 Markdown、關閉前的存檔詢問                          ← viewer.paste_markdown 等
save_dialog.rs 存檔詢問與通知的對話框（畫在視窗裡）
win32.rs       ShellExecute、檔案總管選取、開檔與存檔對話框、前景視窗、本地時間、
               游標下的視窗堆疊、疊到上層、縮影視窗的透明度與形狀
```

純邏輯（document、frontmatter、markdown、autolink、slug、search、tabs、links、ipc 的狀態機與名稱計算）
都不碰 egui，可以直接寫單元測試。

**排版方式**：開檔時把整份 Markdown 解析成區塊模型（一次）。寬度、字級、主題、行高改變時重排一次，得到每個區塊的
Galley 與 y 座標；每一幀只畫看得到的區塊。所以不需要原版的「分段渲染」（那是為了 Qt 一次 `setHtml` 會卡住）。
256 KiB 以上的檔案照原版顯示「正在載入」。

**相依套件**（已查過 registry、版本釘死）：eframe/egui 0.38.1（glow 後端）、pulldown-cmark 0.13.6、
syntect 5.3.0（純 Rust regex）、encoding_rs 0.8.44、windows-sys 0.101.0。
**另需一個**：`image` 0.25.10（解 PNG/JPEG/GIF/BMP/WebP；2014 年建立、3 億次下載、image-rs/image；
最新版 2026-03 發布、發布者與前 3 版相同，🟢）。這個要你同意才加（已同意）。
**後來加的**：`two-face` 0.5.1（語法集；2023 年建立、2,500 萬次下載；repo 從 GitHub 搬到 Codeberg，🟡，你同意後才裝；
只用 `syntect-fancy`，沒有建置腳本，只多這一個套件）。

---

## 3. 需要你拍板的取捨

原則（rust-port skill）：原版的行為照搬；只因 Python/Qt 才存在的東西不搬；原版的 bug 先保留並標出來，
除非它會讓 Rust 版當掉或資料遺失。下表的「建議」欄就是我預設要做的，你可以逐條改。

### 3.1 排版

| # | 議題 | 原版 | 建議 |
|---|---|---|---|
| 1 | Markdown 方言 | Python-Markdown（`extra`、`sane_lists`、`toc`） | 用 CommonMark＋GFM（pulldown-cmark）。差異列進 PORTING.md：巢狀清單 2 格縮排就成立（原版要 4 格）、段落後直接接清單會成清單（原版不會）。模仿 Python-Markdown 等於重寫它，不做 |
| 2 | `abbr`、`attr_list`、`md_in_html`、`[TOC]` | 有（`extra` 內建） | 不支援，原樣顯示文字 |
| 3 | 原始 HTML 標籤 | 穿透給 Qt，Qt 畫它支援的子集 | `<br>` 換行；其餘標籤拿掉、保留裡面的文字 |
| 4 | 標題字級倍率 | Qt 固定 2.0/1.5/1.2/1.0/0.8，h6 = 0.72 | 照搬 |
| 5 | 程式碼高亮配色 | Pygments `default`／`github-dark` | syntect 內建的 `InspiredGitHub`／`base16-ocean.dark`（最接近的兩個） |
| 6 | 自動連結預篩區分大小寫（全大寫 `HTTPS://X.COM` 單獨出現時不會變連結） | bug | **保留**並記錄（修起來只是一行，你要修就說） |
| 7 | 鬆散清單的任務項不轉核取方塊 | 推論如此 | 照 GFM：鬆散清單的 `[ ]` 也轉（pulldown-cmark 的行為）；記錄差異 |
| 8 | 遠端 `http(s)` 圖片 | 推論顯示破圖 | 顯示破圖佔位，不連網 |
| 9 | SVG 圖片 | Qt 的 SVG 外掛可以畫 | 不支援，顯示破圖佔位（要支援得再加 resvg） |
| 10 | front matter 的怪行為（`key: \|` 內容消失、清單空項不過濾、註解行當內容） | 現狀 | 照搬，測試鎖住 |
| 11 | 圖片縮放基準 | 視窗寬 − 68（不是內文欄寬） | 照搬 |

### 3.2 讀檔

| # | 議題 | 原版 | 建議 |
|---|---|---|---|
| 12 | 編碼偵測 | BOM → utf-8 → cp950 → big5 → gbk → utf-16 → latin-1（可能不正確） | 順序照搬，用 encoding_rs 嚴格模式。cp950／big5 對應它的 Big5（WHATWG 版，含香港增補字），gbk 對應 GBK；少數罕用碼位的判定會不同，記錄。utf-32 自己解（encoding_rs 沒有） |
| 13 | 偶數長度的 latin-1 檔會被 utf-16 接走、變亂碼 | bug（推論） | 照順序保留，記錄 |
| 14 | 字數的空白定義 | Python `str.isspace`（比 Rust 多 U+001C–U+001F） | 照 Python，自己補那 4 個字元 |
| 15 | 路徑含 NUL 字元 | 未攔截例外 | 歸為「讀取檔案時發生錯誤」（Rust 不會讓它閃退） |

### 3.3 分頁與視窗

| # | 議題 | 原版 | 建議 |
|---|---|---|---|
| 16 | 視窗外框 | 無邊框＋自訂標題列（分頁在標題列裡） | ~~用系統標準標題列~~ → **2026-12-23 改成和原版一樣：無邊框、標題列與最小化／最大化／關閉鈕都由程式自己畫**；同一天再改成 Windows 11 的圓角、不要 1px 框線、關閉鈕貼齊右上角（原版當天也跟著改）。分頁列仍在標題列下面一排。視窗標題（工作列、Alt+Tab）同樣是「檔名 — Markdown 閱讀器」 |
| 17 | 返回上一篇（`Alt+←`） | 死功能：歷史永遠是空的 | ~~不做，歡迎頁刪這一列~~ → **2026-12-23 加上，而且真的能用**（`PORTING.md` 3.2） |
| 18 | `Esc` 沒開搜尋列時關分頁 | 有 | 照搬 |
| 19 | 切到空白或錯誤分頁時，狀態列殘留上一頁的資料 | bug | 顯示目前分頁的狀態（egui 每幀重畫，要殘留反而得多寫程式）；記錄 |
| 20 | 同名檔案的分頁不區分 | 只靠滑過時的完整路徑 | 照搬 |
| 21 | 最近關閉不去重（同檔已開也會再開一頁） | 現狀 | 照搬 |
| 22 | 設定檔的字級超出 7–30 或不是數字 | 照用，或直接閃退 | 夾到 7–30、壞值用預設 11 |
| 23 | 還原分頁與命令列的去重區分大小寫 | 不一致（別處不區分） | 統一不區分大小寫（`normcase`） |
| 24 | 歡迎頁快速鍵 | 16 列 | ~~刪掉不做的 4 列：貼上、設定、釘選、返回~~ → 2026-12-23 起 16 列都有，貼上的提示也補回來 |
| 25 | 檔案監看重載迴圈的 `return`（一個分頁讀不到時，後面的分頁延到下一輪） | bug | 監看機制本身不同（每個分頁各自判斷），不重現這個延遲；記錄 |

### 3.4 搜尋

| # | 議題 | 原版 | 建議 |
|---|---|---|---|
| 26 | 全字的定義 | Qt：比對前後各一字元不是字母或數字（底線算分隔、連續中文算一個字） | 照這個定義，`char::is_alphanumeric` |
| 27 | 不分大小寫 | Qt 逐字摺疊 | 逐字轉小寫（只取一對一的對應，不改長度） |
| 28 | 高亮上限 2000 筆、超過只高亮鄰近 | Qt 效能限制 | 不需要（只畫看得到的命中），計數照實顯示，不出現「只高亮鄰近」那句 |
| 29 | 搜尋列可拖到任何角落 | 有 | 不做，固定在右上角（原版預設位置，距邊 12×10） |
| 30 | 重載、切選項後回到游標後的第一筆 | 現狀 | 照搬 |

### 3.5 單一實例與設定

| # | 議題 | 原版 | 建議 |
|---|---|---|---|
| 31 | 管道名稱 | `MarkdownReader.SingleInstance.<工作階段>` | **改成 `readmd-rs.SingleInstance.<工作階段>`**，否則你開著 Python 版時，啟動 Rust 版會把檔案丟給 Python 版然後結束。協定（UTF-8 路徑＋`\n`、一條連線一個路徑、雙向位元組模式）照抄；`MDREADER_PIPE_NAME` 覆寫照舊 |
| 32 | 兩個本體同時冷啟動（檔案總管多選） | Python 本體會各開一個視窗；靠 C++ 轉交器的互斥鎖排隊 | 建第一個管道實例時加 `FILE_FLAG_FIRST_PIPE_INSTANCE`，搶輸的改成轉交。不需要轉交器 |
| 33 | 後續路徑的重試預算 | 名目時間：管道不見時 21 次瞬間用完，檔案無聲遺失 | 真實時鐘 3 秒 |
| 34 | 設定存在哪 | 登錄檔 `HKCU\Software\SamHo\MarkdownReader` | 自己的 INI 檔：`%LOCALAPPDATA%\readmd-rs\settings.ini`（有 `MDREADER_PORTABLE_ROOT` 時放 `<根>\data\`）。鍵名沿用。不讀寫原版登錄檔，免得兩版互相蓋設定 |
| 35 | error.log | `%LOCALAPPDATA%\MarkdownReader\error.log` | `%LOCALAPPDATA%\readmd-rs\error.log`，格式照搬（`===== 日期時間 =====` 加錯誤內容） |

---

## 4. 測試計畫

1. **先移植測試**：06a／06b 規格把 smoke_test 相關區塊的 336 條斷言分成「純邏輯」「需 GUI」「Qt 專屬」。
   純邏輯的照抄輸入與期望值寫成 Rust 單元測試，名稱對應原標籤（例如 front matter 14 組、自動連結 20 組、
   編碼、字數、連發狀態機、管道名稱、最近關閉堆疊、關分頁後的焦點、Ctrl+9、連結分派）。
2. **差異測試**：寫一支 Python 腳本，用原版的 `document._decode`、`split_front_matter`、`markdown_to_html`
   （取出連結與標題 id）跑一批輸入（約 60 個，含邊界與中文），輸出 JSON；Rust 測試讀同一份 JSON 比對。
   這樣「行為一樣」是跑出來的，不是讀程式碼推論的。
3. **需 GUI 的項目**寫成手動驗收清單，我自己用瀏覽器以外的方式實際開視窗走一遍（截圖確認）。
4. `cargo build`、`cargo test`、`cargo clippy --all-targets -- -D warnings` 全過才交。
5. 新寫的斷言照你的規矩做突變驗證（故意弄壞、確認那一條會紅、再還原）。

---

## 5. 速度比較計畫

比較工具 `readmd-rs/bench/compare.py`（只用 Python 標準函式庫＋原版自己的模組）。
**隔離**：兩版都用專屬管道名稱（`MDREADER_PIPE_NAME`）與暫存設定位置（`MDREADER_PORTABLE_ROOT`），
只關閉自己啟動的行程（用 PID，不用 `taskkill /IM`），不會動到你正在用的閱讀器與登錄檔。
每項跑 10 次、丟掉第 1 次、以**最小值**判定（沿用專案的理由：干擾只會讓時間變長），中位數並列。

| 項目 | 怎麼量 | Python 版 | Rust 版 |
|---|---|---|---|
| 冷啟動（`sample.md`） | 建立行程 → 標題含「Markdown 閱讀器」的視窗可見 | `dist\MarkdownReader-onedir\MarkdownReader.exe` | `target\release\readmd.exe` |
| 冷啟動（大檔） | 同上，改開五種輪廓的合成文件（沿用 `benchmark_render.build_documents()`：標題密集、散文、程式碼、表格、混合） | 同上 | 同上 |
| 轉交 | 已開著時再開一個檔：新行程的存活時間，以及「到視窗標題換成新檔名」的時間 | 直接開本體、以及經 C++ 轉交器 `MarkdownOpen.exe` | 直接開 `readmd.exe` |
| 解析＋排版 | 不開視窗，同一行程內量：Markdown → 中間格式、中間格式 → 排版完成 | `markdown_to_html`、`QTextDocument.setHtml` 加版面計算（同 benchmark_render） | pulldown-cmark → 區塊模型、區塊模型 → Galley |
| 搜尋 | 大檔上一個常見詞：從輸入到命中清單算完 | offscreen 的 `FindBar._recompute` | `search.rs` |
| 字級縮放／切主題 | 大檔上按一次到重排完成 | offscreen 的 viewer | 重排時間 |
| 記憶體 | 開完 `sample.md` 與大檔後的工作集 | 同左 | 同左 |

結果寫成 `readmd-rs/bench/RESULTS.md`，附機器狀態（量之前確認沒有別的測試或算圖在跑）。

---

## 6. 預估

- 程式量：Rust 約 4,500–6,000 行（不含測試）。原版相關部分約 4,500 行 Python；skill 的經驗值是 Python 的 1.5–3 倍，
  這裡因為不搬 Qt 變通、不做分段渲染而偏低。
- 時間：實作與測試約 3–5 小時（我自己做，依你的工作規則不交給 workflow 實作）；完成後用 workflow 做一輪審查
  （Sonnet 5.5 high），再跑速度比較約 30 分鐘。
- **全程不提交 Git**：`readmd-rs/` 只會是一個未追蹤的資料夾（`target/` 另加 `.gitignore`），要不要提交、
  `Cargo.lock` 要不要進版控，都等你看完再決定。目前分支上的 3 個未提交修改不會碰。
