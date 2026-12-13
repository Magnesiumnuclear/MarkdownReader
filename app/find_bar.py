"""文件內搜尋列（Ctrl+F）。

Enter 找下一個、Shift+Enter 找上一個、Esc 關閉，並以背景色高亮所有符合項，
目前所在的那一項使用另一種顏色以便辨識。外觀同樣由集中 QSS 控制。

【大文件上的兩個成本，以及對應的處置】
1. 比對要掃過整份文件。每按一個鍵就掃一次，長文件會打到卡字，因此輸入改走
   防抖：停手 DEBOUNCE_MS 之後才真的掃。Enter 會先把還在等的那次兌現，
   不會拿上一個鍵打完時的舊結果來跳。
2. 高亮是把 N 個 ExtraSelection 交給 Qt。按「下一個」時其實只有兩筆換色
   （原本那筆變回一般色、新的那筆變成強調色），所以整份 selection 留著重用、
   只換那兩筆；另外以 MAX_HIGHLIGHTS 限制同時交出去的筆數。

【Mermaid 圖表裡的字也搜得到】
圖表是畫成圖片嵌進文件的，圖裡的文字在 QTextDocument 裡完全不存在（一張圖就是
一個 U+FFFC 字元），document.find 看不到它。所以另外走一條：問 mermaid.diagram_hits
拿這張圖裡所有命中，高亮則是帶著搜尋詞把圖重畫一張、推回文件
（見 _sync_diagram_highlights）。外面不能用 ExtraSelection 上色——圖片背景是透明的，
那會把整張圖刷成一片黃。

【一張圖有幾筆命中就算幾筆】
_matches 是「文件位置」的清單，而整張圖只佔一個字元。有三筆命中的圖就把同一個
位置放三次——總數、上一筆／下一筆因此都正確，而 _matches 仍是單純的 int 清單，
_sync_highlights 用 index - low 索引的快路徑不受影響。排序後同一張圖的幾筆必然
相鄰，所以「這是圖裡第幾筆」= 目前索引減掉這個位置的第一個索引（見 _hit_ordinal）。
序號的順序由 diagram_hits 決定，是**畫面順序**（由上而下、由左而右）：序列圖的
參與者標籤上下各畫一排，照場景清單的順序會變成「上、下、中間」這種跳法。

【只重畫螢幕上看得到的圖】
重畫一張圖要 3.2ms，全部命中的圖都重畫（實測 40 張要 145ms）會卡在 UI 執行緒上、
比防抖還久。所以只同步可見範圍內的那幾張，其餘維持乾淨的圖，等捲過去再補。
_pushed 記著每張圖目前推進去的是什麼狀態，沒變就完全不做事。

【比對選項：區分大小寫（Alt+C）與全字（Alt+W）】
兩者都直接映射到 QTextDocument 的 FindFlag，比對邏輯本身一行都不必自己寫。
選項存進 QSettings、由 viewer 落盤（比照設定面板：元件送訊號、viewer 寫設定）。

【浮動面板】
搜尋列不在版面裡，是浮在內文上的覆蓋層（和設定面板同類），抓住空白處或
左端的把手可以拖到內文區的任何位置。位置記成「最近的角落 + 對該角落的位移」
：使用者把它放在右上，視窗變寬時它要跟著右邊走——存絕對座標的話會停在原地，
愈拉愈往中間跑。位置同樣由 viewer 落盤，viewer 在顯示與視窗改變大小時呼叫
reposition() 餵入允許範圍（內文區的矩形）。

浮動的代價是它會蓋住內文，所以跳到相符項之後要檢查那一筆是否剛好被面板壓住，
是的話往外多捲一點（_reveal_current）。
"""

from __future__ import annotations

from bisect import bisect_left

from PyQt6.QtCore import (
    QEvent, QObject, QPoint, QRect, Qt, QTimer, QUrl, pyqtSignal,
)
from PyQt6.QtGui import QColor, QKeySequence, QShortcut, QTextCursor, QTextDocument
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QTextBrowser, QTextEdit, QWidget

from . import config, icons, mermaid, styles
from .language import t
from .title_bar import IconButton


class FindBar(QWidget):
    """浮在內文上的搜尋面板（可拖曳）。"""

    closed = pyqtSignal()
    # (區分大小寫, 全字)。由 viewer 接去寫 QSettings——搜尋列不自己碰設定，
    # 和設定面板同一個分工（元件送訊號、viewer 落盤）。
    optionsChanged = pyqtSignal(bool, bool)
    # (角落, dx, dy)。拖曳放開時發出，一樣由 viewer 落盤。
    placementChanged = pyqtSignal(str, int, int)

    # 停止輸入多久（毫秒）之後才真的去掃文件
    DEBOUNCE_MS = 120
    # 一次最多交給 Qt 幾筆高亮。比對數量本身不受此限（狀態列的 N / M 仍是實數），
    # 有上限的只是「畫出來」這件事；超過時取以目前這筆為中心的一段窗格，
    # 使用者所在的位置附近一定畫得到。
    MAX_HIGHLIGHTS = 2000
    # 浮動面板的目標寬度；視窗更窄時縮到允許範圍內
    FLOAT_WIDTH = 520
    # 捲動停手多久（毫秒）之後才補畫新進畫面的圖表高亮。和輸入防抖同量級：
    # 每個捲動事件都重畫的話，一次滑過十張圖就是十次重畫。
    SCROLL_DEBOUNCE_MS = 120

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("findBar")
        # 【浮動之後才需要】純 QWidget 預設不套用 QSS 的 background-color 與
        # border，要開 WA_StyledBackground 才會由樣式表繪製（設定面板早就踩過，
        # 見 settings_panel 的同一行）。以前搜尋列排在版面裡、底下沒有東西，
        # 背景沒畫出來也看不出來；改成浮在內文上之後，整塊面板是透明的——
        # 內文直接透出來，輸入框看起來就跟頁面同色、像是印在文章上。
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._browser: QTextBrowser | None = None
        # 重畫圖表高亮要知道主題（畫家依主題查色票）。閱讀區也記了一份，
        # 但這裡要能在 apply_theme 之前就有值，所以自己留一個保底。
        self._theme = config.DEFAULT_THEME
        self._match_bg = QColor("#fff3c4")
        self._current_bg = QColor("#ffd33d")
        self._text_color = QColor("#1f2328")
        self._matches: list[int] = []
        self._current_index = -1
        # 圖表相符：文件位置 -> mermaid 鍵。這些位置也在 _matches 裡（一張圖算一筆），
        # 但高亮畫在圖片內部，不能走 ExtraSelection（見模組說明）。
        self._diagram_matches: dict[int, str] = {}
        # 鍵 -> 上次推進文件的高亮狀態（None = 乾淨的圖）。沒變就不重畫。
        self._pushed: dict[str, "mermaid.Highlight | None"] = {}
        self._case_sensitive = config.DEFAULT_FIND_CASE_SENSITIVE
        self._whole_words = config.DEFAULT_FIND_WHOLE_WORDS
        # 高亮快取：_selections 對應 _matches[_window[0]:_window[1]]，
        # _painted_current 是目前畫成強調色的那一筆在 _matches 裡的索引
        self._selections: list[QTextEdit.ExtraSelection] = []
        self._window: tuple[int, int] = (0, 0)
        self._painted_current = -1
        # 浮動位置：錨定角落 + 對角落的位移；_allowed 是最近一次 reposition
        # 拿到的允許範圍（拖曳夾住用），_drag_grab 是按下點在面板內的偏移
        self._corner = config.DEFAULT_FIND_BAR_CORNER
        self._corner_offset = QPoint(*config.DEFAULT_FIND_BAR_OFFSET)
        self._allowed = QRect()
        self._drag_grab: QPoint | None = None

        tool_size = config.TOOL_BUTTON_SIZE

        # 面板本體的游標提示「這裡可以拖」；子元件各有自己的游標會蓋回去，
        # 所以只有空白處與把手會顯示移動游標。
        self.setCursor(Qt.CursorShape.SizeAllCursor)

        # 左端的拖曳把手。QLabel 不吃滑鼠事件，按下去會穿透到面板本體，
        # 正好落進下面的拖曳處理；它存在的意義是給「可以拖」一個看得見的記號。
        self.grip = QLabel(self)
        self.grip.setObjectName("findGrip")
        self.grip.setFixedWidth(config.ICON_PIXEL_SIZE)
        self.grip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.grip.setToolTip(t("find.move"))

        self.input = QLineEdit(self)
        self.input.setObjectName("findInput")
        self.input.setPlaceholderText(t("find.placeholder"))
        self.input.setClearButtonEnabled(False)
        self.input.installEventFilter(self)

        self.status = QLabel("", self)
        self.status.setObjectName("findStatus")

        # 比對選項緊貼輸入框右側：它們修飾的是「這個搜尋詞怎麼比」，
        # 和右邊那組「跳到哪一筆」的導覽按鈕是兩回事。
        self.case_button = IconButton(
            "case_sensitive", "find.caseSensitive", self,
            checkable=True, size=tool_size,
        )
        self.word_button = IconButton(
            "whole_word", "find.wholeWords", self, checkable=True, size=tool_size
        )

        self.prev_button = IconButton("arrow_up", "find.prev", self, size=tool_size)
        self.next_button = IconButton("arrow_down", "find.next", self, size=tool_size)
        self.close_button = IconButton("close", "find.close", self, size=tool_size)
        # 一份清單，apply_theme／apply_language 都走它：多一顆按鈕卻漏加進某個
        # 迴圈的話，症狀是「只有那一顆停在舊主題或舊語言」，很難一眼看見。
        self._buttons = (
            self.case_button, self.word_button,
            self.prev_button, self.next_button, self.close_button,
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 5, 8, 5)
        layout.setSpacing(4)
        layout.addWidget(self.grip)
        layout.addWidget(self.input, 1)
        layout.addWidget(self.case_button)
        layout.addWidget(self.word_button)
        layout.addWidget(self.status)
        layout.addWidget(self.prev_button)
        layout.addWidget(self.next_button)
        layout.addWidget(self.close_button)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(self.DEBOUNCE_MS)
        self._debounce.timeout.connect(self._recompute)

        self._scroll_debounce = QTimer(self)
        self._scroll_debounce.setSingleShot(True)
        self._scroll_debounce.setInterval(self.SCROLL_DEBOUNCE_MS)
        self._scroll_debounce.timeout.connect(self._sync_diagram_highlights)

        self.input.textChanged.connect(self._on_text_changed)
        self.case_button.toggled.connect(self._on_option_toggled)
        self.word_button.toggled.connect(self._on_option_toggled)
        self.prev_button.clicked.connect(lambda: self.search(forward=False))
        self.next_button.clicked.connect(lambda: self.search(forward=True))
        self.close_button.clicked.connect(self.deactivate)

        # Alt+C／Alt+W：tooltip 上就是這樣寫的，所以只要搜尋列開著就該生效，
        # 不能只在輸入框有焦點時才作用（剛用滑鼠捲過文件的人按了會沒反應）。
        # 走 button.click() 而不是直接改旗標：和滑鼠點按走同一條路徑，
        # 勾選狀態、圖示著色與重算不會有兩份實作。
        for sequence, button in (("Alt+C", self.case_button),
                                 ("Alt+W", self.word_button)):
            QShortcut(QKeySequence(sequence), self,
                      activated=lambda b=button: self._toggle_option_shortcut(b))

        self.hide()

    # -- 對外介面 ------------------------------------------------------------
    def set_options(self, case_sensitive: bool, whole_words: bool) -> None:
        """依既有設定同步兩個選項（不反向送出 optionsChanged）。

        比照 settings_panel.sync 的分工：這是「載入時把外觀對上設定」，
        不是使用者的操作，送出訊號只會讓 viewer 把剛讀到的值再寫回去一次。

        比對規則變了就得重掃，否則畫面上的高亮與按鈕狀態會對不起來。今天兩個
        呼叫端（建構、恢復預設）都發生在搜尋列收起時，這行是空跑的——留著是
        因為「這個方法只會在收起時被呼叫」不是這個方法自己能保證的事。
        """
        self._case_sensitive = bool(case_sensitive)
        self._whole_words = bool(whole_words)
        self.case_button.set_checked_silently(self._case_sensitive)
        self.word_button.set_checked_silently(self._whole_words)
        if self.isVisible():
            self._debounce.stop()
            self._recompute()

    def set_placement(self, corner: str, dx: int, dy: int) -> None:
        """依既有設定同步位置來源（不反向送出 placementChanged）。

        非法值退回預設，比照 viewer 對主題模式等設定的白名單處理。
        """
        if corner not in config.FIND_BAR_CORNERS:
            corner = config.DEFAULT_FIND_BAR_CORNER
        self._corner = corner
        self._corner_offset = QPoint(max(0, int(dx)), max(0, int(dy)))
        if not self._allowed.isNull():
            self.reposition(self._allowed)

    def reposition(self, allowed: QRect) -> None:
        """依「角落 + 位移」把面板放進允許範圍，超出就夾回來。

        allowed 是內文區在父元件座標系裡的矩形，由 viewer 餵入——
        面板自己不知道版面長什麼樣，也不該知道。
        """
        self._allowed = QRect(allowed)
        width = min(self.FLOAT_WIDTH, allowed.width() - 16)
        height = self.sizeHint().height()
        right_edge = allowed.x() + allowed.width()
        bottom_edge = allowed.y() + allowed.height()
        if "L" in self._corner:
            x = allowed.x() + self._corner_offset.x()
        else:
            x = right_edge - width - self._corner_offset.x()
        if "T" in self._corner:
            y = allowed.y() + self._corner_offset.y()
        else:
            y = bottom_edge - height - self._corner_offset.y()
        x = max(allowed.x(), min(x, right_edge - width))
        y = max(allowed.y(), min(y, bottom_edge - height))
        self.setGeometry(x, y, width, height)

    def _commit_placement(self) -> None:
        """拖曳放開：把目前位置換算成「最近的角落 + 位移」並通知落盤。

        以面板中心落在允許範圍的哪半邊決定錨定角落——放在右半邊就跟右邊走，
        視窗變寬時面板貼著右緣移動，這是瀏覽器搜尋框的行為。
        """
        if self._allowed.isNull():
            return
        allowed, geom = self._allowed, self.geometry()
        right_edge = allowed.x() + allowed.width()
        bottom_edge = allowed.y() + allowed.height()
        left = geom.center().x() < allowed.center().x()
        top = geom.center().y() < allowed.center().y()
        self._corner = ("T" if top else "B") + ("L" if left else "R")
        dx = (geom.x() - allowed.x()) if left else (right_edge - geom.x() - geom.width())
        dy = (geom.y() - allowed.y()) if top else (bottom_edge - geom.y() - geom.height())
        self._corner_offset = QPoint(max(0, dx), max(0, dy))
        self.placementChanged.emit(
            self._corner, self._corner_offset.x(), self._corner_offset.y()
        )

    # -- 拖曳 ----------------------------------------------------------------
    # 只有落在空白處（版面邊距、把手、狀態文字）的按壓會到這裡；
    # 輸入框和按鈕都自己吃掉滑鼠事件，拖不動它們。
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_grab = event.position().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_grab is None or not (
            event.buttons() & Qt.MouseButton.LeftButton
        ):
            super().mouseMoveEvent(event)
            return
        target = self.mapToParent(event.position().toPoint() - self._drag_grab)
        if not self._allowed.isNull():
            target.setX(max(self._allowed.x(), min(
                target.x(),
                self._allowed.x() + self._allowed.width() - self.width())))
            target.setY(max(self._allowed.y(), min(
                target.y(),
                self._allowed.y() + self._allowed.height() - self.height())))
        self.move(target)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_grab is not None:
            self._drag_grab = None
            self._commit_placement()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def attach(self, browser: QTextBrowser) -> None:
        # 捲動時要補畫新進畫面的圖表高亮，所以要盯著捲軸。接在這裡而不是 viewer：
        # 換分頁的四個入口都會經過 attach，接一次就全涵蓋。斷開用 try/except
        # 是既有慣例（同 viewer.take_tab 拆訊號的那段）。
        if self._browser is not None and self._browser is not browser:
            try:
                self._browser.verticalScrollBar().valueChanged.disconnect(
                    self._on_scrolled
                )
            except TypeError:
                pass
            # 每個分頁有自己的文件；推進舊分頁的高亮圖要撤掉，不然切回那個
            # 分頁時圖上還留著高亮，而且之後換主題、字級也不會重畫
            self._restore_diagrams()
        self._browser = browser
        browser.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        # 換了文件，快取裡那些 QTextCursor 全都綁在舊文件上，不能再用；
        # 推進舊文件的圖也跟著作廢
        self._pushed.clear()
        self._diagram_matches = {}
        self._invalidate_highlights()

    def _on_scrolled(self, _value: int) -> None:
        if self.isVisible() and self._diagram_matches:
            self._scroll_debounce.start()

    def apply_theme(self, theme: str) -> None:
        self._theme = theme
        colors = styles.palette(theme)
        self._match_bg = QColor(colors["find_match_bg"])
        self._current_bg = QColor(colors["find_current_bg"])
        self._text_color = QColor(colors["text"])
        for button in self._buttons:
            button.apply_theme(theme)
        self.grip.setPixmap(
            icons.pixmap("drag_handle", colors["text_faint"], config.ICON_PIXEL_SIZE)
        )
        # 配色換了，快取裡每一筆 selection 的 format 都是舊色，整份重做
        self._invalidate_highlights()
        if self.isVisible():
            self._sync_highlights()

    def apply_language(self) -> None:
        """語言切換：靜態文字重設，狀態文字交給既有的重算路徑。"""
        self.input.setPlaceholderText(t("find.placeholder"))
        self.grip.setToolTip(t("find.move"))
        for button in self._buttons:
            button.apply_language()
        if self.isVisible():
            # 「N / M」與「無相符」是狀態衍生的，refresh_for_new_document 本來
            # 就是為了「狀態衍生文字要重算」而存在，直接重用
            self.refresh_for_new_document()

    def refresh_for_new_document(self) -> None:
        """文件被重建（重新渲染、換主題、換字級）之後重新比對。

        setHtml 是把同一個 QTextDocument 清空再填回，先前建好的 QTextCursor
        會整批被折到位置 0——快取裡的高亮會整片塌在文件開頭。比對位置本身也
        可能因為內容變了而失效，所以整個重算，不是只重畫。
        """
        if not self.isVisible():
            return
        self._debounce.stop()
        self._recompute()

    def activate(self) -> None:
        """顯示搜尋列並聚焦；若閱讀區有選取文字則帶入為搜尋詞。"""
        if self._browser is not None:
            selected = self._browser.textCursor().selectedText().strip()
            if selected and " " not in selected:
                self.input.setText(selected)
        # 正常路徑是 viewer.show_find 先 reposition 過才 activate；這條保底是
        # 給「沒經過 viewer 直接 activate」的呼叫端（測試就是），不然第一次
        # show 會用 QWidget 的預設幾何（640x480、蓋在左上角）。
        if self._allowed.isNull() and self.parentWidget() is not None:
            self.reposition(self.parentWidget().rect())
        self.show()
        self.raise_()   # 浮動面板不在版面裡，疊放順序要自己保證
        self.input.setFocus()
        self.input.selectAll()
        # 上面的 setText 可能已經排了一次防抖；這裡是明確的「立刻算」
        self._debounce.stop()
        self._recompute()

    def deactivate(self) -> None:
        self._debounce.stop()
        self._scroll_debounce.stop()
        self.hide()
        self._clear_highlights()
        self._matches = []
        self._current_index = -1
        # 收工前把推進去的高亮圖換回乾淨的，不然關掉搜尋圖上還留著黃色
        self._diagram_matches = {}
        self._restore_diagrams()
        if self._browser is not None:
            cursor = self._browser.textCursor()
            cursor.clearSelection()
            self._browser.setTextCursor(cursor)
            self._browser.setFocus()
        self.closed.emit()

    # -- 搜尋 ----------------------------------------------------------------
    def _on_text_changed(self, text: str) -> None:
        # 清空只是把高亮拿掉、沒有掃描成本，立刻做比較跟手；
        # 有內容才防抖，避免每按一個鍵就掃一次整份文件
        if not text:
            self._debounce.stop()
            self._recompute()
            return
        self._debounce.start()

    def _toggle_option_shortcut(self, button: IconButton) -> None:
        """快捷鍵入口。收起來的搜尋列不該還吃 Alt+C／Alt+W。

        QShortcut 的 WindowShortcut 情境本來就會略過隱藏的元件，這道判斷是
        寫給「哪天有人把搜尋列改成用透明度或 stacked widget 藏起來」的保險
        ——那時 isVisible() 仍是 True，靜靜地切換一個看不見的選項最難查。
        """
        if self.isVisible():
            button.click()

    def _on_option_toggled(self, _checked: bool) -> None:
        """兩顆選項按鈕共用：讀回目前狀態、通知外部落盤、立刻重算。

        不進防抖：點按鈕是一次明確的操作（不像打字會連續發生），
        等 120ms 才變只會看起來遲鈍。
        """
        self._case_sensitive = self.case_button.isChecked()
        self._whole_words = self.word_button.isChecked()
        self.optionsChanged.emit(self._case_sensitive, self._whole_words)
        self._debounce.stop()
        self._recompute()

    def _find_flags(self) -> QTextDocument.FindFlag:
        """把兩個選項換成 QTextDocument 的比對旗標。

        【全字在中文上的實際效果】Qt 的「全字」是以詞邊界判定，而中文不用空白
        斷詞，所以一整串沒有空白的中文會被當成同一個詞：在「全文搜尋」裡找
        「搜尋」開了全字之後不算相符（實測），只有整串剛好等於搜尋詞才算。
        這是 FindWholeWords 一貫的語意、和其他編輯器一致，不另外做中文特例。
        """
        flags = QTextDocument.FindFlag(0)
        if self._case_sensitive:
            flags |= QTextDocument.FindFlag.FindCaseSensitively
        if self._whole_words:
            flags |= QTextDocument.FindFlag.FindWholeWords
        return flags

    def _flush_pending(self) -> bool:
        """把還在等的防抖立刻兌現，回傳是否真的兌現了。"""
        if not self._debounce.isActive():
            return False
        self._debounce.stop()
        self._recompute()
        return True

    def _recompute(self) -> None:
        """重新計算所有符合位置，並跳到游標之後的第一個。"""
        self._debounce.stop()
        self._matches = []
        self._current_index = -1
        self._diagram_matches = {}
        self._invalidate_highlights()
        needle = self.input.text()
        if self._browser is None or not needle:
            self._clear_highlights()
            self._restore_diagrams()
            self.status.setText("")
            return

        document = self._browser.document()
        cursor = QTextCursor(document)
        flags = self._find_flags()
        while True:
            cursor = document.find(needle, cursor, flags)
            if cursor.isNull():
                break
            self._matches.append(cursor.selectionStart())

        # 圖表裡的字 document.find 看不到，另外算一次（見模組說明）。
        # 有幾筆就放幾次同一個位置——整張圖只佔一個字元，重複就是它的多重性。
        for position, key in self._diagram_images():
            hits = mermaid.diagram_hits(
                key, document.defaultFont(), self._browser.column_width(),
                needle, self._case_sensitive, self._whole_words,
            )
            if hits:
                self._diagram_matches[position] = key
                self._matches.extend([position] * len(hits))
        if self._diagram_matches:
            # 上一筆／下一筆要照文件先後走，插進來的圖表位置得排回去
            self._matches.sort()

        if not self._matches:
            self._clear_highlights()
            self._restore_diagrams()
            self.status.setText(t("find.noMatch"))
            return

        anchor = self._browser.textCursor().selectionStart()
        self._current_index = next(
            (i for i, pos in enumerate(self._matches) if pos >= anchor), 0
        )
        self._goto_current()

    def search(self, forward: bool = True) -> None:
        """跳到下一個／上一個符合項（循環）。"""
        # 防抖還在等的話先兌現——Enter 不能拿上一個鍵打完時的舊結果來跳。
        # 兌現本身會跳到游標之後的第一筆，接著再前進一步，結果與沒有防抖時
        # 「打字即比對、Enter 再往下一筆」完全一致。
        flushed = self._flush_pending()
        if not self._matches:
            if not flushed:
                self._recompute()
            return
        step = 1 if forward else -1
        self._current_index = (self._current_index + step) % len(self._matches)
        self._goto_current()

    def _goto_current(self) -> None:
        if self._browser is None or not self._matches:
            return
        start = self._matches[self._current_index]
        cursor = QTextCursor(self._browser.document())
        cursor.setPosition(start)
        if start not in self._diagram_matches:
            # 圖表那一筆刻意不選取：選到圖片字元會被 Qt 塗成一整片，
            # 高亮是畫在圖片裡面的
            cursor.setPosition(
                start + len(self.input.text()), QTextCursor.MoveMode.KeepAnchor
            )
        self._browser.setTextCursor(cursor)
        self._browser.ensureCursorVisible()
        # 圖表：游標只指到圖片本身，捲進畫面的是整張圖。命中的那個字可能在
        # 圖的下半部、還在畫面外，所以再捲一次到那一筆，並拿它的矩形去閃避浮動面板。
        if start in self._diagram_matches:
            target = self._scroll_to_hit(start)
        else:
            target = None
            self._center_if_near_edge(self._browser.cursorRect())
        self._reveal_current(target)
        total = len(self._matches)
        # 沒有全部畫出來就要講：捲到遠處看見沒上色的相符字會像是壞掉。
        # 整句一個鍵而不是拼接——英文的括號是半形，那是翻譯的一部分。
        key = "find.countCapped" if total > self.MAX_HIGHLIGHTS else "find.count"
        self.status.setText(t(
            key, current=self._current_index + 1, total=total, cap=self.MAX_HIGHLIGHTS
        ))
        self._sync_highlights()
        self._sync_diagram_highlights()

    def _center_if_near_edge(self, rect: QRect) -> QRect:
        """目前這一筆太靠近畫面上下緣（或在畫面外）時，捲到讓它位於畫面正中。

        ensureCursorVisible 只捲「剛好看得到」的最小量，從畫面外跳過來的那筆
        會貼在最上或最下一行，很難一眼找到。已經在畫面中段的就不動，免得
        連按下一筆時同一屏內的相符項也讓畫面一直跳。

        rect 是 viewport 座標；回傳捲動後的新矩形（給面板閃避用）。
        """
        view_h = self._browser.viewport().height()
        band = max(view_h // 6, rect.height() * 2)
        if band * 2 + rect.height() >= view_h:
            return rect  # 視窗太矮，沒有「中段」可言
        if rect.top() >= band and rect.bottom() <= view_h - band:
            return rect
        scrollbar = self._browser.verticalScrollBar()
        before = scrollbar.value()
        scrollbar.setValue(before + rect.center().y() - view_h // 2)
        return rect.translated(0, before - scrollbar.value())

    def _reveal_current(self, target: QRect | None = None) -> None:
        """目前這一筆若剛好被浮動面板壓住，往外多捲一點讓它露出來。

        ensureCursorVisible 只保證游標在 viewport 裡，不知道上面浮著一塊面板。
        兩個方向都試：面板在下就把內容再往上捲、在上就往下捲，選捲動量小的
        那個；兩邊都捲不動（文件太短或已到頂/底）就算了，不硬捲。

        target 是要讓開的矩形（viewport 座標），預設是游標。圖表那一筆要傳
        「圖裡那個字」的矩形進來——整張圖往往比視窗還高，拿游標矩形去算會
        永遠判定被壓住而亂捲。
        """
        if self._browser is None or not self.isVisible():
            return
        viewport = self._browser.viewport()
        bar = QRect(
            viewport.mapFromGlobal(self.mapToGlobal(QPoint(0, 0))), self.size()
        )
        cursor_rect = target if target is not None else self._browser.cursorRect()
        if not bar.intersects(cursor_rect):
            return
        margin = 8
        scrollbar = self._browser.verticalScrollBar()
        # 值加大＝內容上移＝游標矩形往上跑
        push_up = cursor_rect.bottom() - bar.top() + margin
        push_down = bar.bottom() - cursor_rect.top() + margin
        can_up = scrollbar.value() + push_up <= scrollbar.maximum()
        can_down = scrollbar.value() - push_down >= scrollbar.minimum()
        if can_up and (not can_down or push_up <= push_down):
            scrollbar.setValue(scrollbar.value() + push_up)
        elif can_down:
            scrollbar.setValue(scrollbar.value() - push_down)

    def _hit_ordinal(self, position: int) -> int:
        """目前這一筆是這張圖裡的第幾筆（0-based）。

        _matches 排序過，同一個位置的幾筆必然相鄰，所以用二分找到第一個就能
        相減。不是圖表、或索引不在範圍內時回 -1。
        """
        if position not in self._diagram_matches:
            return -1
        first = bisect_left(self._matches, position)
        ordinal = self._current_index - first
        return ordinal if ordinal >= 0 else -1

    def _scroll_to_hit(self, position: int) -> "QRect | None":
        """把圖裡目前那一筆捲進畫面，回傳它在 viewport 裡的矩形。

        圖片在文件裡是一個字元，命中的字可能在圖的下半部；只靠
        ensureCursorVisible 只保證「圖」進畫面，那個字仍可能在畫面外。
        diagram_hits 給的座標已經算過縮放，加上圖片所在段落的頂端就是文件座標。
        段落的內距會讓它差幾個像素——捲動只要「看得到」，不必到像素精準。
        """
        key = self._diagram_matches.get(position)
        ordinal = self._hit_ordinal(position)
        if key is None or ordinal < 0:
            return None
        document = self._browser.document()
        hits = mermaid.diagram_hits(
            key, document.defaultFont(), self._browser.column_width(),
            self.input.text(), self._case_sensitive, self._whole_words,
        )
        if not 0 <= ordinal < len(hits):
            return None
        hit = hits[ordinal]
        block = document.documentLayout().blockBoundingRect(
            document.findBlock(position)
        )
        top = block.top() + hit.y
        scrollbar = self._browser.verticalScrollBar()
        # 回傳的是 viewport 座標：面板閃避是 2D 判斷，x 也要對齊，
        # 不然面板明明壓在那個字上、卻因為 x 差了一個左邊界而判成沒壓到。
        rect = QRect(
            int(block.left() + hit.x - self._browser.horizontalScrollBar().value()),
            int(top - scrollbar.value()), int(hit.w), int(hit.h),
        )
        return self._center_if_near_edge(rect)

    # -- 高亮 ----------------------------------------------------------------
    def _window_bounds(self) -> tuple[int, int]:
        """這次要畫 _matches 的哪一段。"""
        total = len(self._matches)
        if total <= self.MAX_HIGHLIGHTS:
            return 0, total
        # 超過上限：取以目前這筆為中心的一段窗格。但只有在目前這筆跑出窗格外
        # 時才重新置中——每次都置中的話窗格會跟著滑動一格，下面那條快路徑就
        # 永遠用不到，等於白做。
        low, high = self._window
        if high - low == self.MAX_HIGHLIGHTS and low <= self._current_index < high:
            return low, high
        low = max(
            0,
            min(self._current_index - self.MAX_HIGHLIGHTS // 2,
                total - self.MAX_HIGHLIGHTS),
        )
        return low, low + self.MAX_HIGHLIGHTS

    def _make_selection(self, start: int, current: bool) -> QTextEdit.ExtraSelection:
        selection = QTextEdit.ExtraSelection()
        cursor = QTextCursor(self._browser.document())
        cursor.setPosition(start)
        cursor.setPosition(
            start + len(self.input.text()), QTextCursor.MoveMode.KeepAnchor
        )
        selection.cursor = cursor
        if start in self._diagram_matches:
            # 圖表：高亮畫在圖片內部，外面一上色就會蓋住整張圖。這一筆仍要留在
            # 清單裡不能抽掉——_sync_highlights 是用 index - low 索引的。
            return selection
        selection.format.setBackground(self._current_bg if current else self._match_bg)
        selection.format.setForeground(self._text_color)
        return selection

    def _sync_highlights(self) -> None:
        """把高亮同步到目前狀態；能只換兩筆就不要重建整份。"""
        if self._browser is None:
            return
        low, high = self._window_bounds()
        if self._selections and (low, high) == self._window:
            # 【快路徑】窗格沒動，換的只有「目前是哪一筆」：把原本那筆改回一般
            # 色、新的那筆改成強調色，其餘 N-2 筆的 selection 原封不動地重用。
            # 按住「下一個」連跳時走的就是這裡。
            for index in {self._painted_current, self._current_index}:
                if low <= index < high:
                    self._selections[index - low] = self._make_selection(
                        self._matches[index], index == self._current_index
                    )
        else:
            self._selections = [
                self._make_selection(self._matches[i], i == self._current_index)
                for i in range(low, high)
            ]
            self._window = (low, high)
        self._painted_current = self._current_index
        self._browser.setExtraSelections(self._selections)

    def _invalidate_highlights(self) -> None:
        """丟掉高亮快取。文件、配色或比對結果換過之後一定要呼叫。"""
        self._selections = []
        self._window = (0, 0)
        self._painted_current = -1

    def _clear_highlights(self) -> None:
        self._invalidate_highlights()
        if self._browser is not None:
            self._browser.setExtraSelections([])


    # -- 圖表高亮 ------------------------------------------------------------
    def _diagram_images(self) -> list[tuple[int, str]]:
        """文件裡每張 Mermaid 圖的 (字元位置, 鍵)。

        直接掃文件片段，不另外快取：實測 40 張圖只要 0.05ms，維護一份會過期的
        對照表反而是負債（重新渲染、分段補上都會讓它失效）。
        """
        if self._browser is None:
            return []
        found: list[tuple[int, str]] = []
        prefix = mermaid.SCHEME + ":"
        block = self._browser.document().begin()
        while block.isValid():
            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                fmt = fragment.charFormat()
                if fmt.isImageFormat():
                    name = fmt.toImageFormat().name()
                    if name.startswith(prefix):
                        found.append((fragment.position(), name[len(prefix):]))
                iterator += 1
            block = block.next()
        return found

    def _visible_span(self) -> tuple[float, float]:
        """目前畫面在文件座標裡的上下界。"""
        bar = self._browser.verticalScrollBar()
        top = float(bar.value())
        return top, top + self._browser.viewport().height()

    def _sync_diagram_highlights(self) -> None:
        """把可見範圍內的圖換成帶高亮的版本，其餘維持乾淨的圖。

        【為什麼只做可見的】重畫一張要 3.2ms，命中的全部重畫（實測 40 張 145ms）
        會卡住介面。可見的通常只有一兩張，代價落在 3-7ms。捲過去的那些由
        _on_scrolled 的防抖補上。

        推同尺寸的圖不會讓文件重排（實測高度與 revision 都不變），所以這裡只是
        換一張圖片並要求重畫那一個字元，成本就是繪製本身。
        """
        if self._browser is None or not self.isVisible():
            return
        self._scroll_debounce.stop()
        images = self._diagram_images()
        if not images and not self._pushed:
            return
        document = self._browser.document()
        top, bottom = self._visible_span()
        layout = document.documentLayout()
        current_pos = (
            self._matches[self._current_index]
            if 0 <= self._current_index < len(self._matches) else -1
        )
        needle = self.input.text()
        alive: set[str] = set()
        for position, key in images:
            alive.add(key)
            want: "mermaid.Highlight | None" = None
            if position in self._diagram_matches and needle:
                rect = layout.blockBoundingRect(document.findBlock(position))
                if rect.bottom() >= top and rect.top() <= bottom:
                    want = mermaid.Highlight(
                        needle, self._case_sensitive, self._whole_words,
                        self._hit_ordinal(position) if position == current_pos else -1,
                    )
            self._push_diagram(position, key, want)
        # 已經不在文件裡的鍵（換過文件）不必還原，直接忘掉
        for key in [k for k in self._pushed if k not in alive]:
            self._pushed.pop(key, None)

    def _restore_diagrams(self) -> None:
        """把所有推過高亮的圖換回乾淨的版本。"""
        if self._browser is None or not self._pushed:
            self._pushed.clear()
            return
        for position, key in self._diagram_images():
            if key in self._pushed:
                self._push_diagram(position, key, None)
        self._pushed.clear()

    def release_pushed_images(self) -> None:
        """撤掉推進目前文件的所有高亮圖。文件重建（setHtml）或換文件之前呼叫。

        addResource 推進去的圖不會被 setHtml 清掉，而且優先於 loadResource：
        不撤的話，換主題、換字級之後圖表會一直顯示推進去的舊圖。
        """
        self._restore_diagrams()

    def _push_diagram(
        self, position: int, key: str, want: "mermaid.Highlight | None"
    ) -> None:
        """需要時把圖重畫一張推回文件。狀態沒變就什麼都不做——這是效能護欄。"""
        if self._pushed.get(key, None) == want:
            return
        document = self._browser.document()
        url = QUrl(f"{mermaid.SCHEME}:{key}")
        if want is None:
            # 換回乾淨的圖：撤掉推進去的那張，交還給 loadResource，不要再推一張
            # 乾淨的上去——推上去的會一直釘在文件裡，之後換主題、字級都不會跟著變
            # （搜尋過再關掉，把字級調大，圖還停在原本的大小）。
            document.addResource(QTextDocument.ResourceType.ImageResource, url, None)
            document.markContentsDirty(position, 1)
            self._pushed.pop(key, None)
            return
        image = mermaid.render(
            key, self._theme, self._browser.column_width(),
            document.defaultFont(), self._browser.devicePixelRatioF() or 1.0,
            want,
        )
        if image is None:
            return
        document.addResource(QTextDocument.ResourceType.ImageResource, url, image)
        document.markContentsDirty(position, 1)
        self._pushed[key] = want

    # -- 鍵盤 ----------------------------------------------------------------
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self.input and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.deactivate()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                backward = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                self.search(forward=not backward)
                return True
        return super().eventFilter(watched, event)
