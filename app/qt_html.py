"""把標準 Markdown 輸出改寫成 Qt rich text 能正確呈現的 HTML。

Qt 的 QTextDocument 只支援 CSS 2.1 子集，實測結果：
  * blockquote / pre / div / h1 / hr 這類「區塊元素」的 border 與 padding 完全無效
  * 只有「表格儲存格」的 border / padding / background 可用
  * <input type="checkbox"> 會被直接丟棄

因此本模組提供一個 markdown 擴充，在 ElementTree 階段把結構安全地改寫成
Qt 認得的等效結構（而不是用正規表達式改字串，以免誤傷程式碼區塊的內容）：

  <blockquote>  -> <table class="bq">   <tr><td class="quotecell">...</td></tr></table>
  <pre>         -> <table class="code">  <tr><td class="codecell">...</td></tr></table>
  <hr>          -> <table class="rule"> <tr><td class="rulecell"></td></tr></table>
  h1 / h2 後方   -> 追加一列 table.hrule 當作 GitHub 風格的標題底線
  <table>       -> 加上 class="data" 以便和上述包裝用表格區分樣式
  - [ ] / - [x] -> <img src="mdres:checkbox-off|on">（由 viewer 以 QPainter 繪製；
                   緊密清單與項目之間有空行的鬆散清單都認，註腳定義不算）
  [文字](連結){.button} -> <a href="連結"><img src="mdbutton:..." alt="文字"></a>
                   （由 browser 以 QPainter 畫成圓角按鈕；只放按鈕的段落加 class="btnblock"）
  標題 id       -> 於標題開頭插入 <a name="id"> 讓 #錨點 連結可以跳轉
  ```mermaid    -> <img src="mermaid:鍵">（前處理階段攔截，由 app/mermaid 解析並繪製；
                   不支援的類型或解析失敗則保留原始碼區塊並在前面加一行標示）
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
import zlib

from markdown import util
from markdown.extensions import Extension
from markdown.extensions.fenced_code import FencedBlockPreprocessor
from markdown.inlinepatterns import SimpleTagInlineProcessor
from markdown.postprocessors import Postprocessor
from markdown.preprocessors import Preprocessor
from markdown.treeprocessors import Treeprocessor
from markdown.util import AtomicString, code_escape
from markdown.inlinepatterns import BACKTICK_RE, BacktickInlineProcessor

from . import config, mermaid
from .language import t

# 任務清單語法：位於清單項目開頭的 [ ] 或 [x]。後面的全形空白等是內容的縮排，要留著
# （直接接在方括號後面的才算分隔，會吃掉）。
_TASK_RE = re.compile(r"^\[([ xX])\](?:[ \t\n]+|\s+)")

# ── 能點的勾選框：原始碼的哪一行 ─────────────────────────────────────────────
# Python-Markdown 不給行號，靠「第幾個勾選框」對應不安全：註腳的內容會被搬到
# 文件最後，順序對不上、數量卻對得上，點了會改到別行。所以轉換前先在每個任務行
# 插一個記號 STX mdtask:行號:摘要 ETX，轉換時換成 <a href="mdtask:行號:摘要">。
# 用 STX／ETX 包：NormalizeWhitespace（優先序 30）會先刪掉原文裡所有的 STX／ETX，
# 文件內容偽造不了記號，也撞不到文件自己的字元；而且不是 STX 數字 ETX（那是
# Python-Markdown 反斜線跳脫的佔位符）。
TASK_SCHEME = "mdtask"
# 任務行：(前綴＋「[」)(標記字元)(「]」＋空白)(剩下的文字)。寫回時（task_toggle）
# 用同一個正則找行，兩邊對「哪些行是任務」的判斷才會一致。方括號後面的空白和
# _TASK_RE 用同一條規則：直接接全形空白也算分隔，半形空白之後的全形空白是內容。
# 兩邊不同的話，記號會插在全形空白後面，轉換時認不出來，框就點不動。
TASK_LINE_RE = re.compile(
    r"^(?P<lead>(?:[ \t]*>)*[ \t]*(?:[-*+]|\d+[.)])[ \t]+\[)(?P<mark>[ xX])"
    r"(?P<close>\](?:[ \t]+|\s+))(?P<rest>.*)$"
)
_TASK_MARK_RE = re.compile("^\x02mdtask:(\\d+):([0-9a-f]{8})\x03")
_TASK_MARK_ANY_RE = re.compile("\x02mdtask:\\d+:[0-9a-f]{8}\x03")


def task_digest(rest: str) -> str:
    """任務行「標記之後那段文字」的摘要，跟著行號一起放進連結。

    寫回前比對這一行的摘要：清單裡大多數項目勾選狀態相同，只比狀態的話，行號
    算錯一行照樣會寫進去；比摘要，任何對應錯誤都只會變成「拒絕寫入」。空白全部
    拿掉再算（前處理階段的行已經 expandtabs 過，原文還是 tab），STX／ETX 也拿掉
    （NormalizeWhitespace 刪過了，原文可能還有）。
    """
    text = "".join(rest.split()).replace("\x02", "").replace("\x03", "")
    return f"{zlib.crc32(text.encode('utf-8')) & 0xFFFFFFFF:08x}"

# codehilite 產生的外層 div 會把底色寫死在 inline style 上，深色主題下會突兀，
# 這兩個樣式只出現在最外層的開頭標籤，內容本身已 HTML 轉義，不會被誤傷。
_CODEHILITE_DIV_RE = re.compile(r'^<div class="codehilite"[^>]*>')
_PRE_OPEN_RE = re.compile(r"<pre[^>]*>")

# 供 viewer.loadResource() 辨識的自訂資源協定
CHECKBOX_SCHEME = "mdres"
CHECKBOX_ON = f"{CHECKBOX_SCHEME}:checkbox-on"
CHECKBOX_OFF = f"{CHECKBOX_SCHEME}:checkbox-off"

# 按鈕 [文字](連結){.button}：<img src="mdbutton:變體/序號/縮排層數/表格欄數">，
# 由 browser.loadResource 畫。標籤放在 alt，不放進網址——網址只帶畫圖要的參數，
# 省掉百分比編碼的二次解碼與 `.`／`..` 被正規化掉這類坑。
BUTTON_SCHEME = "mdbutton"
BUTTON_VARIANTS = ("primary", "secondary")
# 會讓按鈕可用寬度變窄的容器：清單、引言、定義（縮排），表格儲存格另計欄數
_BUTTON_INDENT_TAGS = {"li", "blockquote", "dd"}

# Treeprocessor 階段還沒展開的佔位符：行內 HTML 與實體（&amp;、<kbd>）收在
# htmlStash，文字裡只剩 STX wzxhzdk:N ETX。（反斜線跳脫 \* 的 STX 字碼 ETX 不用管：
# 後面的 unescape 處理器連屬性值都會還原，alt 拿到的就是 *）
_STASH_PLACEHOLDER_RE = re.compile("\x02wzxhzdk:(\\d+)\x03")
_TAG_RE = re.compile(r"<[^>]*>")

# ── 裸網址自動連結（GFM autolink 子集） ──────────────────────────────────────
# 三個具名群組：url（http/https scheme）、www（www. 起頭）、email（郵件地址）。
# email lookbehind 限 ASCII 字元集，防止緊貼的中文字被吃進 local-part。
_AUTOLINK_TRIGGER = re.compile(
    r"(?<![A-Za-z0-9])(?P<url>https?://)"
    r"|(?<![A-Za-z0-9])(?P<www>www\.)"
    r"|(?<![A-Za-z0-9._+\-@])(?P<email>[A-Za-z0-9._+\-]+@[A-Za-z0-9\-]+"
    r"(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,})",
    re.IGNORECASE,
)
# www. 之後至少一個點（驗網域結構）
_AUTOLINK_DOMAIN = re.compile(r"^[\w\-]+(?:\.[\w\-]+)+", re.UNICODE)
# 結尾標點集合（GFM + 全形中文標點）；`* _ ~` 讓強調語法不被吃進 href
_AUTOLINK_TRAIL = frozenset(".,:;!?*_~。，、；：！？」』》〉")
# htmlStash 佔位符 \x02wzxhzdk:N\x03：inline 結束後樹裡的原始 HTML 只剩這個，
# 走訪時拿 N 去 htmlStash 查原文，數 <a 與 </a> 的差追蹤「還在不在原始 <a> 裡」
_WZXH_RE = re.compile(r"\x02wzxhzdk:(\d+)\x03")
_A_OPEN_RE = re.compile(r"<a\b", re.IGNORECASE)
_A_CLOSE_RE = re.compile(r"</a\b", re.IGNORECASE)


def _new_table(table_class: str, cell_class: str) -> tuple[ET.Element, ET.Element]:
    """建立單格表格，回傳 (table, td)。

    cellspacing/cellpadding/border 用 HTML 屬性明確歸零，避免 Qt 套用預設值，
    實際外觀一律交給 styles.py 的 CSS 控制。
    """
    table = ET.Element(
        "table",
        {
            "class": table_class,
            "width": "100%",
            "border": "0",
            "cellspacing": "0",
            "cellpadding": "0",
        },
    )
    row = ET.SubElement(table, "tr")
    cell = ET.SubElement(row, "td", {"class": cell_class})
    return table, cell


class MermaidPreprocessor(Preprocessor):
    """在 fenced_code 之前攔下 ```mermaid 圍欄。

    【為什麼是前處理器】語言標記在 fenced_code + codehilite 那一關就被吃掉了：
    沒有 mermaid 的 lexer，區塊變成純文字丟進 htmlStash，最後的 HTML 裡找不到
    任何「這曾經是 mermaid」的痕跡。所以只能在它們之前、還看得到圍欄的時候動手。
    優先序 27：在 normalize_whitespace(30) 之後、fenced_code(25) 之前。

    做法和 fenced_code 一樣——把 HTML 交給 md.htmlStash.store()，留下佔位符
    （轉換流程末端會換回來）。成功解析：整個圍欄換成一個 <img src="mermaid:鍵">；
    類型不支援或解析失敗：在圍欄「前面」插一段標示，圍欄原封不動留給
    fenced_code，畫面上就是原本的程式碼區塊加一行說明。
    """

    _OPEN_RE = re.compile(r"^(?P<indent>[ ]{0,3})(?P<fence>`{3,}|~{3,})[ \t]*mermaid\b")
    # 任何圍欄的開頭（含沒有語言標記的）。用來略過別的圍欄的內容：
    # 展示用的程式碼區塊裡寫著 ```mermaid 是「文字」，不是圖表。
    # rest 抓圍欄後面的資訊字串：反引號圍欄的資訊字串裡不能再有反引號
    # （CommonMark 的規則，fenced_code 也照這個判），否則那只是行首的行內碼——
    # 例如「```` ```mermaid ```` 區塊會…」這種說明句。曾經把它當成沒關上的
    # 四反引號圍欄，之後整份文件的 mermaid 圖全部不畫，而且沒有任何提示。
    _ANY_FENCE_RE = re.compile(r"^[ ]{0,3}(?P<fence>`{3,}|~{3,})(?P<rest>.*)$")

    @classmethod
    def _other_fence(cls, line: str) -> str | None:
        """這行是不是別種圍欄的開頭；是就回傳圍欄字串。"""
        match = cls._ANY_FENCE_RE.match(line)
        if match is None:
            return None
        fence = match.group("fence")
        if fence[0] == "`" and "`" in match.group("rest"):
            return None
        return fence

    def run(self, lines: list[str]) -> list[str]:
        out: list[str] = []
        index = 0
        total = len(lines)
        while index < total:
            match = self._OPEN_RE.match(lines[index])
            if match is None:
                out.append(lines[index])
                index += 1
                # 別的圍欄（```python、~~~、甚至光禿禿的 ```）整塊原樣跳過：
                # 裡面出現的 ```mermaid 是被展示的文字，不是圖表。實際踩過的例子
                # 就是本專案的 docs/02-Mermaid.md——說明管線的程式碼區塊裡寫著 ```mermaid，
                # 沒有這一段會被當成真的圍欄攔走，整個區塊被打散。
                # 收尾找不到就照原樣走到檔尾，與 fenced_code 對沒關上的圍欄一致。
                other = self._other_fence(lines[index - 1])
                if other is not None:
                    closing = self._find_closing(lines, index, other)
                    stop = (closing + 1) if closing is not None else total
                    out.extend(lines[index:stop])
                    index = stop
                continue
            fence = match.group("fence")
            closing = self._find_closing(lines, index + 1, fence)
            if closing is None:
                # 沒關上的圍欄：照 fenced_code 的規則會被當成一般段落，這裡不插手
                out.append(lines[index])
                index += 1
                continue

            # 圍欄的認法和 fenced_code 不完全一樣（例如縮排 1–3 格），這裡認得、
            # TaskMarkPreprocessor 照 fenced_code 判斷時不認得的圍欄裡可能被插了
            # 行號記號；畫圖前清掉
            source = _TASK_MARK_ANY_RE.sub("", "\n".join(lines[index + 1:closing]))
            notice = self._try_embed(source, out)
            if notice is not None:
                out.extend(["", self.md.htmlStash.store(notice), ""])
                out.extend(lines[index:closing + 1])
            index = closing + 1
        return out

    @staticmethod
    def _find_closing(lines: list[str], start: int, fence: str) -> int | None:
        char = fence[0]
        for index in range(start, len(lines)):
            stripped = lines[index].strip()
            if stripped and set(stripped) == {char} and len(stripped) >= len(fence):
                return index
        return None

    def _try_embed(self, source: str, out: list[str]) -> str | None:
        """成功就把 <img> 佔位符放進 out 並回 None；否則回傳標示的 HTML。"""
        try:
            parsed = mermaid.parse(source)
        except mermaid.UnsupportedDiagram as error:
            text = t("mermaid.unsupported", kind=html.escape(error.kind))
        except mermaid.MermaidError as error:
            params = {k: html.escape(str(v)) for k, v in error.params.items()}
            reason = t(error.key, **params)
            text = t("mermaid.parseFailed", line=error.line, reason=reason)
        else:
            key = mermaid.register(parsed, source)
            # alt 固定用 Mermaid 不翻譯：HTML 快取不含語言，翻了會在切語言後停在舊語言。
            # class="imgblock" 要自己帶——stash 進去的 HTML 不在文件樹裡，
            # _tag_image_paragraphs 掃不到它。
            out.extend([
                "",
                self.md.htmlStash.store(
                    '<p class="imgblock"><img alt="Mermaid" '
                    f'src="{mermaid.SCHEME}:{key}" class="mermaid"></p>'
                ),
                "",
            ])
            return None
        # mermaid-note 是給 document_tab.on_language_changed 認的記號：
        # 這段文字翻譯過，切語言時含它的 HTML 快取要作廢
        return (
            '<table class="notice mermaid-note" width="100%" border="0" '
            'cellspacing="0" cellpadding="0">'
            f'<tr><td class="warncell">{text}</td></tr></table>'
        )


class TaskMarkPreprocessor(Preprocessor):
    """在每個任務行插行號記號（見 TASK_SCHEME 的說明）。

    優先序 29：在 NormalizeWhitespace(30) 之後——這時的行和原文一行對一行，單獨
    的 \\r 也已經算成換行——而在所有會改變行數的前處理（mermaid_fence 27、
    fenced_code 25、html_block 20）之前。smoke_test 有一條守住這個順序。

    圍欄裡的行不插，圍欄範圍直接用 Python-Markdown 自己的 FENCED_BLOCK_RE 判斷，
    和 fenced_code 逐字一致：自己追蹤的話，沒關上的 ``` 會讓後面的任務全部點不動，
    反過來也會把記號插進真正的程式碼。縮排程式碼裡的記號由
    TaskMarkCodeTreeprocessor 清掉，其他沒變成勾選框的地方（原始 HTML 區塊、
    註腳定義、不是清單的地方）由 TaskMarkPostprocessor 在最後清掉。

    框後面沒有文字的空任務不插：插了以後這一行不再以空白結尾，會改變它和下一行
    的解析（例如被當成 setext 標題）。空任務因此不能點。
    """

    def run(self, lines: list[str]) -> list[str]:
        fenced = self._fenced_lines(lines)
        out: list[str] = []
        for index, line in enumerate(lines):
            match = None if index in fenced else TASK_LINE_RE.match(line)
            if match is None or not match.group("rest").strip():
                out.append(line)
                continue
            cut = match.start("rest")
            marker = f"\x02{TASK_SCHEME}:{index}:{task_digest(match.group('rest'))}\x03"
            out.append(line[:cut] + marker + line[cut:])
        return out

    @staticmethod
    def _fenced_lines(lines: list[str]) -> set[int]:
        source = "\n".join(lines)
        fenced: set[int] = set()
        for match in FencedBlockPreprocessor.FENCED_BLOCK_RE.finditer(source):
            first = source.count("\n", 0, match.start())
            last = source.count("\n", 0, match.end())
            fenced.update(range(first, last + 1))
        return fenced


class TaskMarkCodeTreeprocessor(Treeprocessor):
    """清掉縮排程式碼裡的行號記號。

    要趕在 codehilite（優先序 30）之前：Pygments 會把 STX／ETX 當錯誤字元各包
    一層 span，記號被切碎，最後的 TaskMarkPostprocessor 就刪不掉了，畫面上的
    程式碼會多出一串數字。文字維持 AtomicString，行內語法才不會跑進程式碼裡。
    """

    def run(self, root: ET.Element) -> None:
        for code in root.iter("code"):
            if code.text and "\x02" + TASK_SCHEME in code.text:
                code.text = util.AtomicString(_TASK_MARK_ANY_RE.sub("", code.text))


class TaskMarkPostprocessor(Postprocessor):
    """最後一道：沒變成勾選框的任務行，記號都還在原處，刪掉就是原文。

    優先序 5：在 raw_html（30）把原始 HTML 區塊放回去之後才跑，那裡面的也刪得到。
    """

    def run(self, text: str) -> str:
        return _TASK_MARK_ANY_RE.sub("", text)


class QtRichTextTreeprocessor(Treeprocessor):
    """把文件樹改寫成 Qt 相容結構。"""

    def run(self, root: ET.Element) -> ET.Element:
        # ElementTree 沒有 parent 指標，先建對照表再改寫（標準作法）
        parents = {child: parent for parent in root.iter() for child in parent}

        self._convert_task_items(root, parents)
        self._convert_buttons(root, parents)
        self._tag_image_paragraphs(root)
        self._convert_blocks(root, parents)
        self._mark_data_tables(root)
        self._add_heading_anchors(root)
        self._wrap_stashed_code_blocks()
        return root

    # -- 程式碼區塊（暫存在 htmlStash 的原始 HTML） --------------------------
    def _wrap_stashed_code_blocks(self) -> None:
        """包裝 fenced_code / codehilite 產生的程式碼區塊。

        這兩個擴充是在前處理階段就把高亮後的 HTML 丟進 md.htmlStash，
        文件樹裡只留下佔位符，因此 <pre> 不會出現在 ElementTree 中，
        必須直接對暫存區的字串做包裝。這裡只在「整個區塊的最外層」加上
        表格與移除 inline 底色，不解析區塊內部，因此不會動到程式碼內容。
        """
        stash = getattr(self.md, "htmlStash", None)
        if stash is None:
            return

        for index, block in enumerate(stash.rawHtmlBlocks):
            if not isinstance(block, str):
                continue
            stripped = block.strip()
            if not (
                stripped.startswith('<div class="codehilite"')
                or stripped.startswith("<pre")
            ):
                continue

            # 拆掉 codehilite 的外層 div（含寫死的底色），儲存格本身就是容器
            cleaned = stripped
            if _CODEHILITE_DIV_RE.match(cleaned):
                cleaned = _CODEHILITE_DIV_RE.sub("", cleaned, count=1)
                if cleaned.endswith("</div>"):
                    cleaned = cleaned[: -len("</div>")]
            cleaned = _PRE_OPEN_RE.sub("<pre>", cleaned, count=1)
            # 去掉結尾多餘的換行，否則程式碼區塊底部會多出一整行空白
            cleaned = cleaned.replace("\n</code></pre>", "</code></pre>")
            cleaned = cleaned.replace("\n</pre>", "</pre>")
            stash.rawHtmlBlocks[index] = (
                '<table class="code" width="100%" border="0" '
                'cellspacing="0" cellpadding="0">'
                '<tr><td class="codecell">' + cleaned + "</td></tr></table>"
            )

    # -- 任務清單 ------------------------------------------------------------
    def _convert_task_items(self, root: ET.Element, parents: dict) -> None:
        """把以 [ ] / [x] 開頭的清單項目換成勾選框圖片。

        GFM 的規則是「項目的第一個區塊是段落，而且該段落以標記開頭」。
        緊密清單的文字直接掛在 <li> 上；項目之間有空行（鬆散清單）時，
        Python-Markdown 會把內容包進 <li><p>，文字在第一個 <p> 裡——只看
        li.text 的話整份清單都顯示成 `[ ] 文字`。第一個區塊不是段落（引言、
        以行內程式碼或強調開頭）就不是任務項目：拿 item[0] 直接比對的話，
        `[ ] 程式碼` 的框會被插進 <code> 裡。
        """
        for item in list(root.iter("li")):
            # 註腳定義到這裡已是 div.footnote > ol > li（footnotes 優先序 50，
            # 比這裡早），內容以 [ ] 開頭也不是任務項目（GitHub 不畫框）。
            # class 用整串相等，和 Python-Markdown 自己找註腳區的判斷一致；
            # 手寫的 <div class="footnote extra"> 裡的清單照常轉。
            parent = parents.get(item)
            grand = parents.get(parent) if parent is not None else None
            if (
                parent is not None
                and parent.tag == "ol"
                and grand is not None
                and grand.tag == "div"
                and grand.get("class") == "footnote"
            ):
                continue

            holder = item
            # `- ` 只有項目符號時是沒有子元素的空 <li>，要先看 len 才能取 item[0]
            if not (item.text or "").strip() and len(item) and item[0].tag == "p":
                holder = item[0]
            text = holder.text or ""
            match = _TASK_RE.match(text)
            if not match:
                continue
            checked = match.group(1).lower() == "x"
            remainder = text[match.end() :]

            box = ET.Element(
                "img",
                {
                    "src": CHECKBOX_ON if checked else CHECKBOX_OFF,
                    "class": "taskbox",
                },
            )
            first = box
            # 有行號記號的才能點：框包進 <a href="mdtask:行號:摘要">，點擊、Tab、
            # Enter 就和一般連結一樣（viewer._on_anchor_clicked 接手寫回）
            mark = _TASK_MARK_RE.match(remainder)
            if mark is not None:
                remainder = remainder[mark.end():]
                first = ET.Element(
                    "a",
                    {
                        "class": "tasklink",
                        "href": f"{TASK_SCHEME}:{mark.group(1)}:{mark.group(2)}",
                    },
                )
                first.append(box)
            # 文字會排在第一個子元素之前，因此把剩餘文字移到框的 tail
            holder.text = ""
            first.tail = remainder
            holder.insert(0, first)

    # -- 按鈕 ----------------------------------------------------------------
    def _convert_buttons(self, root: ET.Element, parents: dict) -> None:
        """把 class 含 button 的連結（`[文字](連結){.button}`）換成按鈕圖片。

        Qt 的行內元素沒有 padding 與圓角，「真文字＋圓角底色」做不到，只能
        自己畫：<a> 裡面換成一張 <img src="mdbutton:...">，href 與 title 留著，
        點擊、Tab、Enter、游標、狀態列就全都和一般連結一樣。

        序號用這一趟的區域變數、從 1 開始：轉換器是重用的，同一份文字轉兩次
        輸出要逐字元相同（渲染快取靠這一點）。
        """
        serial = 0
        converted: list[ET.Element] = []
        for link in list(root.iter("a")):
            classes = (link.get("class") or "").split()
            if "button" not in classes or not link.get("href"):
                continue
            # 圖片連結維持原樣：圖本身就是可點的東西，再包一層按鈕反而看不到圖
            if any(child.tag == "img" for child in link.iter()):
                continue
            label = self._plain_text(link)
            if not label:
                continue

            serial += 1
            variant = "secondary" if "secondary" in classes else "primary"
            # columns 是所在表格列的儲存格數，0 表示不在表格裡
            depth, columns = 0, 0
            node = parents.get(link)
            while node is not None:
                if node.tag in _BUTTON_INDENT_TAGS:
                    depth += 1
                elif node.tag in ("td", "th"):
                    row = parents.get(node)
                    if row is not None:
                        columns = max(columns, sum(1 for c in row if c.tag in ("td", "th")))
                node = parents.get(node)

            for child in list(link):
                link.remove(child)
            link.text = None
            link.append(
                ET.Element(
                    "img",
                    {
                        "src": f"{BUTTON_SCHEME}:{variant}/{serial}/{depth}/{columns}",
                        "alt": label,
                        "class": "mdbutton",
                        # 預設是底邊對齊基線，按鈕會把整行往上撐、比旁邊的字高一截
                        "style": "vertical-align: middle",
                    },
                )
            )
            # 太長的標籤畫的時候會被截斷；作者沒寫 title 就補上全文當 tooltip
            if not link.get("title") and len(label) > config.BUTTON_TITLE_CHARS:
                link.set("title", label)
            converted.append(link)

        if converted:
            self._tag_button_paragraphs(root, set(converted))

    def _plain_text(self, element: ET.Element) -> str:
        """元素裡看得到的文字，佔位符還原、空白壓成一個。

        這個 treeprocessor 比展開 htmlStash 的後處理早跑：`[Q &amp; A]` 的文字
        還是 `Q STX wzxhzdk:0 ETX A`，直接放進 alt，後處理會把原始 HTML 塞進屬性值
        （`<kbd>` 就變成裸的標籤），畫出來是控制字元。
        """
        stash = self.md.htmlStash.rawHtmlBlocks

        def stashed(match: re.Match) -> str:
            index = int(match.group(1))
            raw = stash[index] if index < len(stash) else ""
            if not isinstance(raw, str):
                return ""
            # <br> 是換行，在一行的按鈕上當空白；其他標籤（<kbd> 之類）只留內文
            if raw.lstrip().lower().startswith("<br"):
                return " "
            return html.unescape(_TAG_RE.sub("", raw))

        text = _STASH_PLACEHOLDER_RE.sub(stashed, "".join(element.itertext()))
        return " ".join(text.split())

    @staticmethod
    def _tag_button_paragraphs(root: ET.Element, buttons: set) -> None:
        """只放按鈕的段落改回 100% 行高（理由同 imgblock：Qt 把行高倍率套到
        圖片所在的行框，按鈕下方會多出一截空白）。間距照一般段落。"""
        for paragraph in root.iter("p"):
            children = list(paragraph)
            if not children or any(child not in buttons for child in children):
                continue
            if (paragraph.text or "").strip() or any(
                (child.tail or "").strip() for child in children
            ):
                continue
            classes = (paragraph.get("class") or "").split()
            classes.append("btnblock")
            paragraph.set("class", " ".join(classes).strip())

    # -- 圖片段落 ------------------------------------------------------------
    def _tag_image_paragraphs(self, root: ET.Element) -> None:
        """替「只有一張圖片」的段落加上 class，讓樣式表把行高調回 100%。

        Qt 會把段落的行高倍率也套用到圖片所在的行框上，例如行高 160%、
        圖高 214px 時，該行會佔掉 342px，圖片下方就多出一大片空白。
        """
        for paragraph in root.iter("p"):
            children = list(paragraph)
            if len(children) != 1 or children[0].tag != "img":
                continue
            # 只有一個勾選框的段落是鬆散清單裡的空任務（`- [ ] `），不是圖片
            # 段落：套上 imgblock 的邊距，它和前後項目的間距就對不上
            if children[0].get("class") == "taskbox":
                continue
            if (paragraph.text or "").strip() or (children[0].tail or "").strip():
                continue
            classes = (paragraph.get("class") or "").split()
            classes.append("imgblock")
            paragraph.set("class", " ".join(classes).strip())

    # -- 區塊改寫 ------------------------------------------------------------
    def _convert_blocks(self, root: ET.Element, parents: dict) -> None:
        """把 blockquote / pre / hr / h1 / h2 換成 Qt 認得的單格表格。

        【為什麼是「先排計畫、再依父節點一次換完」】
        直覺寫法是走到一個就 `list(parent).index(e)` 找位置、`remove` 再
        `insert`。這三個操作每一個都要掃過父節點的整份子清單，而 Markdown
        文件的區塊多半都是 root 的直接子節點——一份 N 個區塊、其中 M 個要換
        的文件就是 O(N x M)。標題很多的文件（每個 h1/h2 都要換）M 逼近 N，
        直接退化成 O(n^2)：實測 3000 個標題的文件，光這一段就要好幾秒。

        改法是把「哪個節點要換成哪個表格」先蒐集起來，再對每個父節點走一次
        子清單、用 `parent[index] = table` 就地替換（O(1)，不必 remove/insert
        搬動後面的元素）。總成本降到 O(N)。
        """
        # 蒐集階段完全不動樹：先走一次就把四種目標都收齊，也省下原本的四趟遍歷
        specs: list[tuple[ET.Element, str, str, bool]] = []
        for element in root.iter():
            tag = element.tag
            if tag == "blockquote":
                specs.append((element, "bq", "quotecell", True))
            elif tag == "pre":
                specs.append((element, "code", "codecell", True))
            elif tag == "hr":
                # hr 本身丟棄，只留下那條細橫線表格
                specs.append((element, "rule hrule", "rulecell", False))
            elif tag in ("h1", "h2"):
                # 包進單格表格，靠儲存格的 border-bottom 做出 GitHub 風格底線。
                # 不是「在標題後面另插一條橫線」，因為 Qt 會讓獨立的橫線區塊帶上
                # 整行行高，和標題之間出現一大段空白；包進儲存格才能用 padding
                # 精準控制底線與文字的距離。
                specs.append((element, "headrule", "headcell", True))

        # parent -> {要被換掉的子節點: 換上去的表格}
        replacements: dict[ET.Element, dict[ET.Element, ET.Element]] = {}

        for element, table_class, cell_class, wrap in specs:
            parent = parents.get(element)
            if parent is None:
                continue
            node = element
            # codehilite 會在 <pre> 外再包一層 <div class="codehilite">，
            # 且把背景色直接寫在 inline style 上，會和儲存格底色打架，故移除；
            # 這種情況要換掉的是那層 div，不是 pre 本身。
            if element.tag == "pre":
                element.attrib.pop("style", None)
                if parent.tag == "div" and "codehilite" in (parent.get("class") or ""):
                    grandparent = parents.get(parent)
                    if grandparent is not None:
                        parent.attrib.pop("style", None)
                        parent.attrib.pop("class", None)
                        node, parent = parent, grandparent

            table, cell = _new_table(table_class, cell_class)
            if wrap:
                # 此刻 node 同時掛在 cell 與 parent 底下；下面的就地替換會把它
                # 從 parent 拿掉。ElementTree 沒有 parent 指標，這樣是安全的。
                cell.append(node)
            replacements.setdefault(parent, {})[node] = table
            parents[table] = parent

        # 套用階段：每個父節點只走一次子清單，就地替換不搬動其他元素。
        # 只做替換、不增刪，所以 index 在整趟迴圈中都保持有效。
        for parent, mapping in replacements.items():
            for index, child in enumerate(list(parent)):
                table = mapping.get(child)
                if table is not None:
                    parent[index] = table

    # -- 資料表格 ------------------------------------------------------------
    def _mark_data_tables(self, root: ET.Element) -> None:
        wrappers = {"bq", "code", "rule", "hrule", "headrule"}
        for table in root.iter("table"):
            classes = (table.get("class") or "").split()
            if not wrappers & set(classes):
                classes.append("data")
                table.set("class", " ".join(classes).strip())

    # -- 標題錨點 ------------------------------------------------------------
    def _add_heading_anchors(self, root: ET.Element) -> None:
        for tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            for heading in root.iter(tag):
                anchor_id = heading.get("id")
                if not anchor_id:
                    continue
                anchor = ET.Element("a", {"name": anchor_id})
                anchor.tail = heading.text or ""
                heading.text = ""
                heading.insert(0, anchor)


class BareUrlTreeprocessor(Treeprocessor):
    """把裸網址（http/https/www.）與電子郵件轉成 <a href>——一趟樹走訪，不進 inline 引擎。

    第一版是 InlineProcessor。功能對，但成本錯：Python-Markdown 的 inline 引擎對
    每個文字節點都要把每個已註冊的圖樣各跑一輪，多一個圖樣＝每個節點多一輪函式
    呼叫與正則搜尋，散文輪廓量到轉換整體 +14%、表格 +14%——正則本身只佔其中的
    四分之一，其餘是引擎的逐圖樣固定開銷。改成 Treeprocessor 在 inline（20）之後、
    prettify（10）之前跑一次：整棵樹只走一趟，每個文字節點只搜一次。

    排除規則改用樹結構判斷，比優先序更直白：
      * 祖先有 <a>（Markdown 連結、角括號連結、郵件連結）→ 不進去。
      * <code>／<pre>（行內碼、縮排程式碼）→ 不進去。圍欄程式碼與 Mermaid 在前處理
        階段就進了 htmlStash，樹裡只剩佔位符文字，本來就看不到內容。
      * 原始 HTML 的 <a href="…">…</a>：inline 階段把兩個標籤各自收進 htmlStash，
        文字節點裡只剩 \x02wzxhzdk:N\x03 佔位符，中間的網址仍是純文字。走訪時
        依文件順序遇到佔位符就去 htmlStash 數 <a 與 </a> 的差，開多於關代表還在
        連結裡，不包。深度在每個區塊元素進入時歸零（和第一版「只看同一段」一致）。
    網址掃描與收尾規則（結尾標點、括號配對、www. 補 http://、郵件加 mailto:）
    與第一版相同，集中在 _scan_autolinks。
    """

    # 進到這些元素就整棵跳過
    SKIP_TAGS = frozenset({"a", "code", "pre", "kbd", "samp", "script", "style", "textarea"})
    # 進到這些元素時原始 HTML <a> 的深度歸零：第一版只在同一段 inline 文字裡數
    BLOCK_TAGS = frozenset({
        "p", "li", "td", "th", "dd", "dt", "h1", "h2", "h3", "h4", "h5", "h6",
        "blockquote", "div", "summary", "figcaption", "caption",
    })

    def run(self, root: ET.Element) -> ET.Element | None:
        self._walk(root, {"depth": 0})
        return None

    # -- 走訪 -----------------------------------------------------------------
    def _walk(self, el: ET.Element, state: dict) -> None:
        if el.tag in self.SKIP_TAGS:
            return
        if el.tag in self.BLOCK_TAGS:
            state["depth"] = 0
        # el.text：新元素插在最前面。剛插進去的 <a> 不再走進去——它的文字就是
        # 網址，再走一次就會再包一層，直到遞迴上限（不能靠 SKIP_TAGS 有 "a" 才停）。
        index = 0
        if el.text:
            pieces = self._split(el.text, state)
            if pieces is not None:
                el.text = pieces[0]
                for offset, node in enumerate(pieces[1]):
                    el.insert(offset, node)
                index = len(pieces[1])
        # 子元素：先遞迴進去，再處理它的 tail（新元素插在它後面，同樣跳過）
        while index < len(el):
            child = el[index]
            self._walk(child, state)
            if child.tail:
                pieces = self._split(child.tail, state)
                if pieces is not None:
                    child.tail = pieces[0]
                    for offset, node in enumerate(pieces[1], start=1):
                        el.insert(index + offset, node)
                    index += len(pieces[1])
            index += 1

    def _split(self, text: str, state: dict):
        """把一段文字裡的網址切成 <a> 元素。

        回傳 (剩下的前置文字, [新元素…])；沒有任何網址就回 None，呼叫端不必動樹。
        佔位符與網址依文件順序一起掃，深度才會正確。
        """
        if not ("http" in text or "www." in text or "@" in text or "\x02" in text):
            # 大多數文字節點三個字面都沒有，連正則都不必跑；佔位符要看是為了追深度
            return None
        stash = self.md.htmlStash.rawHtmlBlocks
        nodes: list[ET.Element] = []
        head = ""
        pos = 0
        cursor = 0  # 已經處理到的位置（佔位符深度也照這個順序推進）
        for match in _AUTOLINK_TRIGGER.finditer(text):
            start = match.start()
            if start < pos:
                continue  # 落在上一個已收下的網址裡
            # 推進到 start 之前的佔位符，更新原始 HTML <a> 深度
            for placeholder in _WZXH_RE.finditer(text, cursor, start):
                raw = stash[int(placeholder.group(1))]
                state["depth"] += len(_A_OPEN_RE.findall(raw)) - len(_A_CLOSE_RE.findall(raw))
            cursor = start
            if state["depth"] > 0:
                continue
            found = _scan_autolink(text, match)
            if found is None:
                continue
            end, href, label = found
            segment = text[pos:start]
            if nodes:
                nodes[-1].tail = segment
            else:
                head = segment
            anchor = ET.Element("a")
            anchor.set("href", href)
            anchor.text = label
            nodes.append(anchor)
            pos = end
            cursor = end
        # 剩下的佔位符也要算進深度，後面的 tail 才會接對
        for placeholder in _WZXH_RE.finditer(text, cursor):
            raw = stash[int(placeholder.group(1))]
            state["depth"] += len(_A_OPEN_RE.findall(raw)) - len(_A_CLOSE_RE.findall(raw))
        if not nodes:
            return None
        nodes[-1].tail = text[pos:]
        return head, nodes


def _scan_autolink(text: str, match) -> tuple[int, str, str] | None:
    """從觸發點往後收出一個網址／郵件。回傳 (結束位置, href, 顯示文字)，不成立回 None。"""
    start = match.start()
    if match.group("email"):
        email = match.group("email")
        return match.end("email"), "mailto:" + email, email
    # 消費到空白、< 或控制字元（佔位符的 STX/ETX 界）為止
    n = len(text)
    end = start
    while end < n:
        ch = text[end]
        if ch.isspace() or ch == "<" or ch < " ":
            break
        end += 1
    candidate = text[start:end]
    if match.group("www"):
        if not _AUTOLINK_DOMAIN.match(candidate):
            return None
    else:
        rest = candidate[len(match.group("url")):]
        if not rest or not (rest[0].isalnum() or rest[0] == "_"):
            return None
    url = _trim_autolink(candidate)
    if not url:
        return None
    href = ("http://" + url) if match.group("www") else url
    return start + len(url), href, url


def _trim_autolink(url: str) -> str:
    """逐字剝結尾標點與不配對的右括號（GFM 規則）。"""
    while url:
        last = url[-1]
        if last in _AUTOLINK_TRAIL:
            url = url[:-1]
            continue
        if last == ")" and url.count(")") > url.count("("):
            url = url[:-1]
            continue
        if last == "）" and url.count("）") > url.count("（"):
            url = url[:-1]
            continue
        break
    return url


# ── 固定寬度的空白 ───────────────────────────────────────────────────────────
# 中文段落常用兩個全形空白縮排，也有人寫 &emsp;&emsp;。有兩個地方會把它們弄丟：
#   * Python-Markdown 用 str.strip() 去掉段落、標題、清單項目開頭的空白，這些也算。
#     所以切區塊之前先在它前面擋一個佔位字元，切完就拿掉。寫成 &emsp; 的這時還是
#     一般文字，不會被去掉。
#   * Qt 的 HTML 解析器把它們當一般空白，連續的縮成一個半形空白，區塊開頭與換行後
#     的丟掉。所以交給 Qt 之前包一層 pre-wrap（keep_wide_spaces）。
_WIDE = "\u2000-\u200a\u3000"  # em、en、細空格這一組，和全形空白
# Unicode 保留給程式內部用的非字元，文件裡不會有。避開 U+FDD0、U+FDD1：Qt 自己拿來標框架。
_WIDE_MARK = "\ufdd5"

_WIDE_RE = re.compile(f"[{_WIDE}]")
# 行首的這些空白，前面可以有引言、清單、定義、標題、註腳的記號。
_WIDE_LEAD_RE = re.compile(
    r"((?:[ \t>:*+-]|#{1,6}(?=[ \t])|\d+[.)]|\[\^[^\]]*\]:)*)" + f"[{_WIDE}]"
)
_WIDE_ENTITY = r"&(?:e[mn]sp|thinsp|#(?:12288|819[2-9]|820[0-2]|x(?:3000|200[0-9a])));"
# <pre> 與標籤（含屬性）原樣跳過；沒有收尾的 <pre> 一路算到底，免得每個開頭都重掃一次。
_WIDE_HTML_RE = re.compile(
    rf"<pre\b.*?(?:</pre>|\Z)|<[^<>]*>|(?:[{_WIDE}]|{_WIDE_ENTITY})+",
    re.DOTALL | re.IGNORECASE,
)
_HAS_WIDE_RE = re.compile(f"[{_WIDE}]|{_WIDE_ENTITY}", re.IGNORECASE)


class _WideSpaceMarkPreprocessor(Preprocessor):
    """行首有固定寬度的空白時，前面擋一個佔位字元。"""

    def run(self, lines: list[str]) -> list[str]:
        return [self._mark(line) for line in lines]

    @staticmethod
    def _mark(line: str) -> str:
        match = _WIDE_LEAD_RE.match(line)
        # 後面沒有字的（整行都是空白、只有記號）不算
        if match is None or not line[match.end():].strip():
            return line
        return match[1] + _WIDE_MARK + line[match.end(1):]


class _WideSpaceTreeprocessor(Treeprocessor):
    """區塊切好了，拿掉佔位字元。"""

    def run(self, root: ET.Element) -> None:
        for element in root.iter():
            element.text = self._restore(element.text)
            element.tail = self._restore(element.tail)

    @staticmethod
    def _restore(text: str | None) -> str | None:
        if not text:
            return text
        if isinstance(text, AtomicString):  # 縮排程式碼，內容不能動
            return AtomicString(text.replace(_WIDE_MARK, ""))
        if _WIDE_RE.search(text):
            # 段落中間整行只有這種空白：當成沒有字，不在句子裡留一段空格
            text = "\n".join(
                line if line.strip() else "" for line in text.split("\n")
            )
        return text.replace(_WIDE_MARK, "")


class _WideSpacePostprocessor(Postprocessor):
    """不在文件樹裡的（原始 HTML 區塊）最後才拿掉。"""

    def run(self, text: str) -> str:
        return text.replace(_WIDE_MARK, "")


class _CodeSpanProcessor(BacktickInlineProcessor):
    """行內碼頭尾的固定寬度空白也是內容（例如說明全形空白本身的 `　`）。"""

    def handleMatch(self, m, data):  # noqa: N802 (markdown 套件的命名慣例)
        element, start, end = super().handleMatch(m, data)
        # 新版 Python-Markdown 只用正規式找起點，不再提供第 3 組。
        # 依父類別配好的範圍取內容，反斜線與未配對的反引號照原樣回傳。
        if isinstance(element, ET.Element):
            span = data[start:end]
            width = len(span) - len(span.rstrip("`"))
            content = span[width:-width]
            if _WIDE_RE.search(content):
                element.text = AtomicString(code_escape(content.strip(" \t\n")))
        return element, start, end


def keep_wide_spaces(page: str) -> str:
    """把固定寬度的空白包起來，讓 Qt 照留，不縮成半形空白。"""
    if not _HAS_WIDE_RE.search(page):
        return page
    return _WIDE_HTML_RE.sub(
        lambda m: m[0] if m[0][0] == "<"
        else f'<span style="white-space:pre-wrap">{m[0]}</span>',
        page,
    )


class QtRichTextExtension(Extension):
    """註冊 QtRichTextTreeprocessor。

    priority 設為 1，確保在 codehilite(30)、inline(20)、prettify(10)、toc(5)
    等內建處理器之後才執行，改寫的對象才會是最終結構。
    """

    def extendMarkdown(self, md) -> None:  # noqa: N802 (markdown 套件的命名慣例)
        # python-markdown 的 extra 不含 GitHub 的 ~~刪除線~~，這裡補上
        md.inlinePatterns.register(
            SimpleTagInlineProcessor(r"()~~(.*?)~~", "del"), "strikethrough", 100
        )
        # 裸網址 / www. / 郵件自動轉連結：inline(20) 之後一趟樹走訪，說明見 BareUrlTreeprocessor
        md.treeprocessors.register(BareUrlTreeprocessor(md), "bare_url", 15)
        # 要在 fenced_code(25) 之前看到圍欄，見 MermaidPreprocessor 的說明
        md.preprocessors.register(MermaidPreprocessor(md), "mermaid_fence", 27)
        # 能點的勾選框：任務行的行號記號（插、清程式碼裡的、最後清剩下的）
        md.preprocessors.register(TaskMarkPreprocessor(md), "task_mark", 29)
        md.treeprocessors.register(TaskMarkCodeTreeprocessor(md), "task_mark_code", 40)
        md.postprocessors.register(TaskMarkPostprocessor(md), "task_mark", 5)
        md.treeprocessors.register(
            QtRichTextTreeprocessor(md), "qt_rich_text", 1
        )
        # 固定寬度的空白：圍欄程式碼(25)已經收走之後、原始 HTML(20)之前標記；
        # 註腳(50)組好之後、縮排程式碼上色(30)與 inline(20)之前拿掉
        md.preprocessors.register(_WideSpaceMarkPreprocessor(md), "wide_space_mark", 22)
        md.treeprocessors.register(_WideSpaceTreeprocessor(md), "wide_space_restore", 35)
        md.postprocessors.register(_WideSpacePostprocessor(md), "wide_space_rest", 5)
        md.inlinePatterns.register(_CodeSpanProcessor(BACKTICK_RE), "backtick", 190)
        md.registerExtension(self)


def makeExtension(**kwargs):  # noqa: N802 (markdown 套件的工廠函式慣例)
    return QtRichTextExtension(**kwargs)
