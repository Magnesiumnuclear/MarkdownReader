更新時間：2026-12-13

# 交接筆記：feature/task-checkbox-button 分支

## 目前任務
`feature/task-checkbox-button` 從 `feature/ui-animations`（`1c85708`）開出來，做「.md 裡的勾選框與按鈕」。已完成三步：(1) 鬆散清單的勾選框，使用者已 commit（`93653f4`）；(2) 按鈕 `[文字](連結){.button}`，連同做按鈕時查到的兩個既有 bug（圖片縮放沒算內文寬度、Mermaid 搜尋高亮殘留），使用者已 commit（`bc00bd5`）；(3) 能點的勾選框（寫回 .md），使用者已 commit（`d276f8f`、`3e4294f`）。之後又修了「搜尋跳轉落在畫面邊緣」，**還沒 commit**（使用者自己看 diff 再 commit）。全套 offscreen 822/822，突變：任務清單 17/17、按鈕 50/50、可點的勾選框 27/27、搜尋置中 1/1（手動）。分支版 exe 已重建並啟動給使用者試用。

### 搜尋跳轉置中（2026-12-13；未 commit）
- 問題：`Ctrl+F` 跳到下一筆時，從畫面外跳過來的那一筆會貼在畫面最上或最下一行，不好找。原因是 `ensureCursorVisible`（以及 `setTextCursor` 本身）只捲「剛好看得到」的最小量。
- 修法 `app/find_bar.py`：新增 `_center_if_near_edge(rect)`。目前這筆落在畫面上下各 1/6 的邊緣區（至少兩倍行高）或畫面外時，捲到讓它位在畫面正中；已經在中段的不動，免得同一屏內連按下一筆時畫面一直跳。視窗矮到沒有「中段」就不處理。`_goto_current` 對一般文字在 `ensureCursorVisible` 之後呼叫；Mermaid 圖那一筆的 `_scroll_to_hit` 原本用 24px 邊距捲最小量，改成也走同一個函式。浮動面板讓位 `_reveal_current` 照舊在置中之後執行。
- 測試：`tools/smoke_test.py` 的「渲染與閱讀」區塊（面板讓位測試之前）加一條：面板放右上，搜尋 `zeta` 連按 60 次下一筆，凡是有捲動、且捲軸不在頂／底的跳轉，游標矩形都不得落在上下 1/6 邊緣區（另要求至少捲動 5 次，避免測不到東西）。突變：把 `_goto_current` 裡的置中呼叫拿掉 → 該區塊 121/122，確認會紅，已還原。沒有寫進突變工具。
- 文件：`docs/03-搜尋.md`「搜尋列是浮動的」一節，在面板讓位那段之後新增「跳到的那一筆要落在畫面中段」一段。

### 能點的勾選框（寫回 .md；已 commit：`d276f8f`、`3e4294f`）
- 使用者決定：點了要寫回檔案。設計經兩位審查者反駁（25000 份隨機文件無對錯行），三條關鍵發現主控實跑確認後併入。
- 行號記號 `qt_html.TaskMarkPreprocessor`（優先序 29，NormalizeWhitespace 之後、所有改行數的前處理之前；smoke_test 鎖住順序）：任務行插 `STX mdtask:行號:摘要 ETX`（STX／ETX 會被 NormalizeWhitespace 從原文刪掉，偽造不了）。圍欄範圍用 Python-Markdown 的 `FENCED_BLOCK_RE`（**不要**自己追蹤）。縮排程式碼的記號由 `TaskMarkCodeTreeprocessor`（40，比 codehilite 早，Pygments 會把記號切碎）清；其他剩下的由 `TaskMarkPostprocessor`（5）清。空任務 `- [ ] ` 不插（會改變解析）。`_convert_task_items` 把記號換成 `<a class="tasklink" href="mdtask:行號:摘要">` 包住框。
- 寫回 `app/task_toggle.py`：行號換算用 body 起點字元位置照 `\r\n|\r|\n` 數（front matter 裡單獨 `\r` 的坑）；比對行號、勾選狀態、**行摘要**（crc32）、磁碟內容（以內容為準不看戳記）；`DocumentMeta.uncertain` 擋 latin-1 保底（`encoding` 是會隨語言變的顯示字串，不能拿來判斷）。原地改一個位元組：UTF-8／cp950／Big5／GBK 在位元組上切行找 `[`，UTF-16／32 依 BOM 判斷順序算前綴長度。唯讀與被鎖分開說明；fsync 失敗只記錄。
- 點擊 `viewer._toggle_task`：只認選取剛好一個字元、是勾選框圖片、連結就是這個網址（手寫的 `mdtask:` 連結什麼都不做、也不交給系統開）。寫成功只換圖（`browser.set_checkbox_checked`）不重新渲染；`DocumentTab.apply_task_toggle` 就地改 HTML 快取並更新 `file_stamp`（自動重載不重讀）。狀態列提示（滑鼠與 Tab）、結果訊息在語言檔 `status.task*`。貼上的分頁只改記憶體。
- 測試：新區塊「可點的勾選框」（27）；「任務清單」兩條斷言改成接受 `<a>` 包裝。突變 `tools/mutate_checkbox.py`（27 個）。
- 文件：README（新增「勾選框」小節）、`docs/01`（新一節）、`docs/08`、`專案架構路徑.md`、`sample.md`（說明點了會寫回）。

### 按鈕（已 commit：`bc00bd5`）
- 轉換 `qt_html._convert_buttons`：class token 含 `button`、有 href、標籤非空、裡面沒有 `<img>` 的 `<a>`，裡面換成 `<img src="mdbutton:變體/序號/縮排層數/表格欄數" alt="標籤" class="mdbutton" style="vertical-align: middle">`；序號是這一趟的區域變數（轉兩次要逐字相同）。標籤 `_plain_text` 要自己還原 htmlStash 佔位符（`&amp;`、`<kbd>`、`<br>`）；反斜線跳脫不用管（unescape 處理器連屬性都會還原）。只放按鈕的段落標 `btnblock`（行高 100%）。標籤超過 20 字又沒 title 時自動補 title。
- 繪製 `icons.button_image`；`browser.loadResource` 的 `mdbutton:` 分支整段 try/except（怪網址退回破圖佔位）。標籤從 alt 來（`set_image_alts` 存 `_button_labels`）。字級用點數 × `logicalDpiY` ÷ 72（**不要用 QFontInfo**：offscreen 沒字型時回 -1）。配色 `styles` 的 `button_bg`／`button_text`（深色用 `#1f6feb`，白字 4.63:1）；hover／pressed 一律變暗；外框按鈕的半透明底要用 `styles.rgba()`。
- 狀態（hover／pressed／focus）是改字元格式的圖片名稱（`…/hover`），**不是 addResource**：推進去的圖不會被 setHtml 清掉、又優先於 loadResource。`setHtml` 被覆寫來重設狀態。Leave 要掛在 viewport 的事件過濾器；滾輪捲動後照 `QCursor.pos()` 重算；焦點框只在鍵盤操作時畫，Tab 走 `focusNextPrevChild`（Qt 這時不發 selectionChanged／highlighted，要自己同步並補發 highlighted）。
- 寬度上限 `browser.button_cap`：`content_limit` 扣縮排（每層 40px）、表格平分欄數再扣 24px 內距，最後再少 24px（＝viewer 的重新渲染門檻）。含按鈕的文件不算 `has_scalable_images`；拉視窗只有 `buttons_outgrown()`（有截斷、或放不進新寬度）才重新渲染。
- 既有 bug 修正：`browser.content_limit()`（欄寬再少一條直向捲軸）取代「可視寬度減邊距」，圖片與破圖佔位都用它，改內文寬度設定時有圖就重新渲染；`find_bar._push_diagram(None)` 改成 `addResource(..., None)` 撤掉而不是推一張乾淨的，`release_pushed_images()` 在 `viewer._render_now` 的 setHtml 前呼叫、`attach` 換分頁時也撤。
- 測試：新區塊「圖片寬度與重繪」（8）、「按鈕」（46）。突變：共用引擎 `tools/mutation_engine.py`，`mutate_task_list.py` 改用它，新增 `tools/mutate_button.py`（50 個）。`mutate_tab_bar.py` 還沒遷移到共用引擎。
- 文件：README（功能表、新增「按鈕」小節）、`docs/01`（圖片寬度、按鈕兩節）、`docs/02`（addResource 殘留）、`docs/08`、`專案架構路徑.md`、`sample.md`（示範按鈕）。

### 鬆散清單勾選框（已 commit：`93653f4`）
- `app/qt_html.py` `_convert_task_items`：項目有文字看 `<li>`，沒有文字而第一個子元素是 `<p>` 就看那個 `<p>`（GFM：第一個區塊是段落、以標記加空白開頭）。跳過註腳定義（`div.footnote > ol > li`，class 整串相等）。`len(item)` 防呆不能拿掉：`- ` 會產生空 `<li>`。
- `_tag_image_paragraphs`：只有一個勾選框的段落（鬆散清單的 `- [ ] `）不標 `imgblock`。
- 測試：`tools/smoke_test.py` 新區塊「任務清單」（17 項，`section_task_list`）；全套 offscreen 740/740（`--onscreen` 全開 752）。
- 突變：新工具 `tools/mutate_task_list.py`（17 個，全抓到；做按鈕時已改用共用引擎 `tools/mutation_engine.py`）。
- 文件：`docs/01-渲染.md`（新增「任務清單：鬆散清單也要認」）、`docs/08`（測試數、新區塊與突變工具一節）、`專案架構路徑.md`（行數、工具表、§11 表格）、`sample.md`（加一組鬆散清單示範）。CHANGELOG 沒有「未發布」段落，這次不動。
- 沿用沒改的既有行為（寫在 docs/01）：`- [ ]` 後沒空白不轉、全形空白算空白、名叫 `x` 的參考連結／縮寫會先吃掉 `[x]`、搜尋 `[ ]` 找不到。

### 這個分支接下來
- 等使用者試用回饋。
- 之後可能要做的（使用者還沒決定）：複製選取時把按鈕換回標籤、勾選框換回 `[ ]`／`[x]`；搜尋列找得到按鈕上的字（比照 Mermaid）；`mutate_tab_bar.py` 遷移到共用引擎。
- 另開的任務卡（使用者決定要不要開始）：「連結開啟本機執行檔前先確認」——連結（包括按鈕）會直接用系統預設程式開本機 `.exe` 等，不經「連結先詢問」。

---

## 前一階段：feature/ui-animations（已併進本分支的起點）
在 `feature/ui-animations` 分支替 Markdown 閱讀器（PyQt6）加介面動畫。已完成「新分頁滑入動畫」與「分頁列改成無捲軸、滾輪左右捲」，這兩項已 commit（`dc059d0`）。之後又做了「分頁列平滑捲動＋兩端漸層」，**還沒 commit**（使用者自己看 diff 再 commit）；測試與突變都全過，分支版 exe 已重建並啟動給使用者試用，等使用者回饋。

## 已完成
- 新分頁滑入動畫（按「＋」或 Ctrl+T；開檔產生的分頁不做）：新分頁從「＋」底下靜止起步，彈簧＋阻尼（PD）衝過槽位 12px 一次，再以臨界阻尼回正、不二次越過，總長 300ms。
  - 衝過頭時，左邊「看得到」的分頁被畫成壓扁（截圖水平壓縮，過衝量平均分攤）；最左邊只露出不到 12px 的窄條不算。
  - 分頁滿出來時：整列先瞬間捲到最右，新分頁再從「＋」底下滑出一個分頁寬。
  - 設定面板「外觀 → 動畫 → 介面動畫」可關（`KEY_ANIMATIONS = view/animations`，預設開；恢復預設值會打開）。
- 分頁列不顯示捲軸，滾輪左右捲：往下滾往右、往上往左，一格＝`TAB_MIN_WIDTH`（92px）；觸控板／左右撥照實際量。修掉了舊的 6px 直向捲動（分頁上下動、作用中分頁頂端藍線被切 2px）。
- 修了既有問題：整列重建後 `ensureWidgetVisible` 用到舊幾何、滿出來時不捲到新分頁（`_settle_strip`）；視窗顯示前建好的整列（還原分頁、拆出新視窗）顯示後不捲到作用中分頁（`TabBar.showEvent` 補捲）。
- 【未 commit】分頁列平滑捲動＋兩端漸層（解決「分頁滿出來時看不出滾輪往哪邊捲、不知道哪一側還有分頁」）：
  - A 平滑捲動：滾輪一格、切到畫面外的分頁（點分頁、Ctrl+Tab）都用 `TAB_SCROLL_MS = 150` 的 OutCubic 滑過去。連續滾輪從「正在滑向的終點」往後加；終點夾在捲動範圍內，捲到底多滾不累積。觸控板（pixelDelta）照舊直接捲。整列重建、`showEvent` 照舊瞬間到位，並先停掉正在滑的捲動。受「介面動畫」開關控制。切分頁的判斷和 `ensureWidgetVisible(…, 40, 0)` 一樣（`_reveal`）。
  - B 兩端漸層 `_EdgeFade`：哪一側還有分頁，那一端就畫 `TAB_EDGE_FADE = 24` px、從分頁列底色（`surface`）淡到透明的漸層，濃度＝離盡頭的距離／24。掛在可視區上，滑鼠穿透。**不受**動畫開關控制（使用者決定）。
  - Qt 的坑：動畫停在半路時改起點／終點，`QVariantAnimation` 會用舊的時間點再發一次 valueChanged，把捲軸拉偏。所以 `_scroll_step` 在動畫停著時不理會。
  - 設定面板動畫說明（`settings.animations.hint`）兩種語言都改成也提到分頁列捲動。
- 測試：`tools/smoke_test.py` 有「新分頁動畫」（43）、「分頁列捲動」（7）、「分頁列滑動與漸層」（23，新）三個分頁列區塊；全套 offscreen 723/723 通過（`--onscreen` 全開 735 項）。新區塊原本叫「分頁列捲動提示」，但 `--only` 是子字串比對，會連帶跑到「分頁列捲動」，整套被跑兩次，所以改名。**以後取區塊名稱不要讓一個名字包含另一個。**
- 突變驗證工具已改名為 `tools/mutate_tab_bar.py`（舊名 `mutate_tab_animation.py`，是用一般 mv 搬的，git 會看到刪除＋未追蹤）：70 個突變（動畫 41、捲動 7、滑動與漸層 22）全部抓到，三個區塊基準都通過。等價突變刻意不列：漸層濃度 0 時照樣 setVisible(True)。
- 文件已更新：README 功能表、`docs/04`（新增「看得出往哪邊捲：平滑捲動＋兩端漸層」一節）、`docs/08`（測試數、突變工具）、`專案架構路徑.md`（行數、行號、新增 §8.8 分頁列捲動流程、§10／§11 表格）。

## 未完成
- 等使用者試用分支版 exe 後回饋平滑捲動與漸層的手感（時間、漸層寬度、顏色）。
- 最初動畫工作量評估中 A／B 級的其餘動畫都還沒做：設定面板／搜尋列滑入淡入、按鈕 hover 漸變、分頁關閉／重排動畫、切主題淡出。
- 已知小議題（沒改）：`app/tab_bar.py` 模組開頭說明寫「本模組不呼叫 setStyleSheet」，但 `DragGhost` 有兩次呼叫（現在是第 252、298 行，原本就如此）。

## 下一步
1. 依使用者試用的回饋調整；之後再問要做哪一項新動畫。
2. 每次改 `app/` 後：
   - 跑全套測試：`cd /d D:\software\Customize-Open-File\md && set PYTHONIOENCODING=utf-8 && py -3.13 -u tools/smoke_test.py`（輸出導到檔案時要加 `-u`，否則會緩衝到跑完才看得到）
   - 動到分頁列（動畫、捲動、漸層）時跑突變：`py -3.13 tools/mutate_tab_bar.py`（`--list` 看清單；原字串對不上會印 PATCHERR，要更新清單）
   - 動到任務清單（`qt_html` 的 `_convert_task_items`／`_tag_image_paragraphs`、`browser.loadResource` 的勾選框）時跑：`py -3.13 tools/mutate_task_list.py`
   - 重建分支版 exe 並幫使用者啟動（見「注意事項」，**記得補回 `portable.txt`**）。

## 關鍵檔案路徑
- `D:\software\Customize-Open-File\md\app\find_bar.py`：`_goto_current`、`_center_if_near_edge`（搜尋跳轉置中）、`_scroll_to_hit`、`_reveal_current`
- `D:\software\Customize-Open-File\md\app\qt_html.py`：`QtRichTextTreeprocessor._convert_task_items`、`_tag_image_paragraphs`、`_TASK_RE`、`CHECKBOX_SCHEME`
- `D:\software\Customize-Open-File\md\app\browser.py`：`loadResource`（`mdres:` 勾選框由 `icons.checkbox_pixmap` 畫）
- `D:\software\Customize-Open-File\md\tools\smoke_test.py`：`section_task_list`（區塊名「任務清單」）；`tools\mutate_task_list.py`
- 本分支 exe：`D:\software\Customize-Open-File\md\dist\feature-task-checkbox-button\MarkdownReader-onedir\MarkdownReader.exe`（旁邊有 `portable.txt`）；建置與啟動照下面「注意事項」，把 `feature-ui-animations` 換成 `feature-task-checkbox-button`、管道名稱用 `MarkdownReader.SingleInstance.task-checkbox`
- `D:\software\Customize-Open-File\md\app\tab_bar.py`：`slide_offset()`（運動曲線）、`_SqueezeOverlay`（壓扁層）、`_EdgeFade`（兩端漸層）、`TabBar.set_tabs` / `_settle_strip` / `showEvent` / `eventFilter` / `_wheel_scroll` / `_scroll_to` / `_scroll_step` / `_stop_scroll` / `_reveal` / `_update_fades` / `slide_in_last_tab` / `_finish_slide_in`
- `D:\software\Customize-Open-File\md\app\config.py`：`TAB_SLIDE_IN_MS = 300`、`TAB_SLIDE_OVERSHOOT = 12`、`TAB_SCROLL_MS = 150`、`TAB_EDGE_FADE = 24`、`KEY_ANIMATIONS`、`DEFAULT_ANIMATIONS`
- `D:\software\Customize-Open-File\md\app\viewer.py`：`new_tab()`（呼叫 `slide_in_last_tab`）、`set_animations()`、`reset_settings()`
- `D:\software\Customize-Open-File\md\app\settings_panel.py`：`_build_animations_row`、`animationsChanged`
- `D:\software\Customize-Open-File\md\app\styles.py`：已移除 `#tabScroll` 捲軸樣式
- `D:\software\Customize-Open-File\md\languages\zh_TW.json`、`en.json`：`settings.animations*` 三個鍵
- `D:\software\Customize-Open-File\md\tools\smoke_test.py`：`section_tab_animation`、`section_tab_scroll`、`section_tab_scroll_hints`（區塊名「分頁列滑動與漸層」）
- `D:\software\Customize-Open-File\md\tools\mutate_tab_bar.py`
- `D:\software\Customize-Open-File\md\docs\04-分頁與多視窗.md`、`docs\08-測試與基準.md`、`專案架構路徑.md`、`README.md`
- 分支版 exe：`D:\software\Customize-Open-File\md\dist\feature-ui-animations\MarkdownReader-onedir\MarkdownReader.exe`（旁邊有 `portable.txt`，設定存在旁邊的 `data\`）
- 正式版（不可動）：`D:\software\Customize-Open-File\md\dist\MarkdownReader-onedir\`（.md 關聯指向其中的 `MarkdownOpen.exe`）

## 注意事項
- 功能分支**不准替換正式版 exe**。不要跑 `build.ps1`（會覆蓋關聯指向的 `dist\MarkdownReader-onedir`）。分支版這樣建：
  ```
  cd /d D:\software\Customize-Open-File\md
  set MDREADER_ONEDIR=1
  py -3.13 -m PyInstaller --noconfirm --distpath "dist\feature-ui-animations" --workpath "build\feature-ui-animations" build.spec
  set MDREADER_ONEDIR=
  ```
  **PyInstaller `--noconfirm` 會把整個 `dist\feature-ui-animations\MarkdownReader-onedir\` 清空**，`portable.txt` 和旁邊的 `data\`（分支版自己的設定）都會一起被刪掉（2026-10-07 實際發生過，設定回到預設值）。所以：
  - 重建前，如果 `data\` 裡有要留的設定，先複製到別處，建完再放回去。
  - 建完一定要補回 `portable.txt`（程式只看檔案在不在，內容隨意）。沒有它的話，分支版會變成一般模式，設定寫進登錄檔，跟正式版共用同一份設定：
    ```
    echo 分支版可攜標記> "D:\software\Customize-Open-File\md\dist\feature-ui-animations\MarkdownReader-onedir\portable.txt"
    ```
  然後用獨立管道名稱啟動，避免轉交給正式版：
  ```
  set MDREADER_PIPE_NAME=MarkdownReader.SingleInstance.ui-animations
  start "" "D:\software\Customize-Open-File\md\dist\feature-ui-animations\MarkdownReader-onedir\MarkdownReader.exe" "D:\software\Customize-Open-File\md\sample.md"
  ```
  重建前先關掉正在跑的分支版（路徑含 `feature-ui-animations` 的 MarkdownReader 行程）。
- 不要 commit，使用者自己看 diff 再 commit。
- 使用者要求：描述不清楚一定要先問，不要自己猜；設計／計畫先給使用者看。
- 新的 smoke_test 斷言要做突變驗證，新功能測試開獨立小區塊並登記到 `SECTIONS`。
- smoke_test 在 Git Bash 下要設 `PYTHONIOENCODING=utf-8`，否則 cp950 印不出「≤」會崩潰（測試本身沒問題）。只加 `-X utf8` 不夠：它不會傳給子行程，子行程照樣用 cp950 輸出，主行程用 UTF-8 解讀後對不上「通過」字樣，結果每個區塊明明 N/N 通過卻全判成「區塊失敗」（2026-12-13 實際發生）。要用環境變數（`PYTHONUTF8=1` 或 `PYTHONIOENCODING=utf-8`），子行程才會繼承。
- 自己寫探針時要設 `QT_QPA_PLATFORM=offscreen`、`MDREADER_PORTABLE_ROOT=<暫存目錄>`、`MDREADER_PIPE_NAME=<專屬名稱>`，才不會在使用者螢幕彈視窗、也不碰真設定。
- PyQt6：slot／虛擬函式（paintEvent、eventFilter、showEvent、動畫的 valueChanged）裡拋例外會直接以 0xC0000409 中止行程。
- Bash heredoc 會吃反斜線；含 `\n` 的 Python 修改腳本改用 Write 寫檔再執行。
- `tools/CLAUDE.md` 是另一個專案（EyeSeeMore）的檔案，被 gitignore 的量測素材，與本專案無關，不要照做。
- workflow 相關規則見 `C:\Users\samho\.claude\CLAUDE.md`；跑完要記 `C:\Users\samho\.claude\workflow-timing.md`。

## 背景補充
- 專案：PyQt6 + QTextBrowser 的 Windows Markdown 閱讀器，無邊框、多分頁、多視窗、單一實例（`main.py`、`app/`、原生轉交器 `src_cpp/md_open/`）。測試用 `py -3.13`，沒有 venv。
- 最初的評估結論：外框 UI 動畫可行；文件內容（QTextBrowser rich text）與 Mermaid（靜態 QImage）無法做個別元素動畫，除非換成 QWebEngine（不建議）。
- 動畫做法：真分頁先藏（`setRetainSizeWhenHidden`），滑動的是截圖 QLabel；`QVariantAnimation` 只推時間，位置由 `slide_offset` 算；截圖與壓扁量用同一個取整後的 offset（避免 125%／150% 縮放露線）。
- 測試做法：幾何檢查把動畫 `pause()` 後用 `setCurrentTime` 逐毫秒撥（避免取樣抖動）；壓扁層有像素檢查；整區塊裝 `sys.excepthook` 把 slot 例外變成可讀失敗。
- 已知等價突變（刻意不列）：`_settle_strip` 把分頁條多撐寬 50px，捲動區會自己縮回，看不出差別。
- 使用者已選的設計決定：過衝 12px 一次、總長 300ms、靜止起步；左邊分頁整顆壓扁、平均分攤、只擠看得到的；滿出來時先捲到底再滑出；分頁列無捲軸、滾輪左右捲。
