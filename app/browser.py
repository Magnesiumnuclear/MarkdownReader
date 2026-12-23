"""Markdown 閱讀區。

從 viewer.py 抽出來獨立成模組：每個分頁都要有自己的一份，若留在 viewer 裡，
document_tab 匯入它就會和 viewer 形成循環匯入。
"""

from __future__ import annotations

import html

from PyQt6.QtCore import QByteArray, QEvent, QObject, QPoint, QPointF, QUrl, Qt
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QTextCursor,
    QTextDocument,
    QTextImageFormat,
)
from PyQt6.QtWidgets import QApplication, QFrame, QTextBrowser, QWidget

from . import config, icons, mermaid, qt_html, styles
from .language import t

# 按鈕的狀態寫在圖片網址的最後一段（一般狀態不寫）。換狀態是改那個字元的
# 圖片名稱，不是 addResource 推圖：推進去的圖不會被 setHtml 清掉、又優先於
# loadResource，換主題、字級之後按鈕會卡在舊圖。
_BUTTON_STATES = ("normal", "hover", "pressed", "focus")


class MarkdownBrowser(QTextBrowser):
    """負責自訂資源載入的閱讀區。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("contentView")
        self._theme = config.DEFAULT_THEME
        self._language = config.DEFAULT_LANGUAGE
        # 按鈕：網址（不含狀態）-> 標籤；畫好的按鈕：網址 -> (邏輯寬, 有沒有截斷, 縮排層數, 表格欄數)
        self._button_labels: dict[str, str] = {}
        self._button_sizes: dict[str, tuple[float, bool, int, int]] = {}
        # 滑鼠停著、按著、鍵盤選到的按鈕在文件裡的字元位置
        self._hover_pos: int | None = None
        self._pressed_pos: int | None = None
        self._focus_pos: int | None = None
        # 每次 setHtml 加一：放開滑鼠時用來判斷「點下去之後文件有沒有被重建」
        self._button_generation = 0
        # 焦點框只在鍵盤操作時畫（同瀏覽器的 :focus-visible）：滑鼠點連結時
        # Qt 也會把它選起來，那時再畫一圈框只是雜訊
        self._keyboard_focus = False
        # 滑鼠按下時游標底下的連結與位置（見 mouseReleaseEvent）
        self._press_link: tuple[str, QPoint] = ("", QPoint())
        # 狀態列正在顯示「Tab 選到的勾選框」的提示（離開時要換回來）
        self._task_announced = False
        # 解析後的圖片 url -> (alt 文字, 原始 src)。破圖佔位要用（見 set_image_alts）
        self._image_alts: dict[str, tuple[str, str]] = {}
        # 內文欄的實際寬度（像素），由 viewer 在算完內文寬度後餵入。Mermaid 圖表
        # 要縮到欄寬內，而欄寬取決於「內文寬度」設定，不是 viewport 寬——
        # 閱讀區自己算不出來（見 viewer._apply_content_width）。0 代表還不知道。
        self._column_width = 0
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.document().setDocumentMargin(styles.DOCUMENT_MARGIN)
        # 滑鼠離開閱讀區的 Leave 是送給 viewport 的，覆寫 leaveEvent 收不到
        self.viewport().installEventFilter(self)
        # 滾輪捲動時沒有 mouseMove，按鈕被捲離游標還會亮著；捲完照游標位置重算
        self.verticalScrollBar().valueChanged.connect(self._sync_hover_to_cursor)
        self.horizontalScrollBar().valueChanged.connect(self._sync_hover_to_cursor)
        self.selectionChanged.connect(self._sync_focus)

    def set_theme(self, theme: str) -> None:
        self._theme = theme

    def set_language(self, code: str) -> None:
        """按鈕的字型跟內文一樣隨介面語言換（styles.font_ui）。"""
        self._language = code

    def setHtml(self, text: str) -> None:  # noqa: N802
        # 文件要重建：按鈕的位置與狀態全部作廢，新文件的按鈕從一般狀態開始
        self._hover_pos = self._pressed_pos = self._focus_pos = None
        self._button_sizes = {}
        self._button_generation += 1
        super().setHtml(text)

    def set_content_column_width(self, width: float) -> None:
        """記下內文欄寬。一定要在 setHtml 之前設好——圖片資源是排版時載入的。"""
        self._column_width = max(0, int(width))

    def column_width(self) -> int:
        """內文欄寬；viewer 還沒餵入時退回 viewport 減去邊距（和圖片縮放同一個算法）。

        搜尋列重畫圖表高亮時也要用同一個寬度，不然推回去的圖尺寸會和原本的
        對不上、害文件重排——所以這是公開的，兩邊共用同一份算法。
        """
        if self._column_width > 0:
            return self._column_width
        available = self.viewport().width()
        if available < 100:
            available = self.width()
        return max(0, available - 2 * styles.DOCUMENT_MARGIN - 8)

    def content_limit(self) -> int:
        """行內圖片（一般圖片、破圖佔位）可用的最大寬度：欄寬再少一條直向捲軸。

        以前用「可視寬度減邊距」，沒扣掉「內文寬度」上限造成的左右留白：欄寬
        900、視窗 1470 時圖被放到 1440，整份文件凸出去，底下冒出橫向捲軸。
        少一條捲軸是因為圖是在 setHtml 排版時載入的，那時文件可能還不夠長、
        直向捲軸還沒出現；內容補完捲軸冒出來，不限內文寬度時欄寬會跟著少掉
        這一條，剛好等於欄寬的圖就凸出去。
        """
        return max(0, self.column_width() - self.verticalScrollBar().sizeHint().width())

    def set_image_alts(self, alts: dict[str, str]) -> None:
        """記下這份文件每張圖的 alt 文字，供破圖佔位顯示。

        鍵要先用文件的 baseUrl 解析過：loadResource 收到的是 Qt 解析後的絕對
        url，不是 HTML 裡的原始 src（實測 docs/a.png 會變成
        file:///.../docs/a.png），拿原始 src 當鍵一定查不到。

        一定要在 setHtml 之前呼叫，而且 baseUrl 要先設好。
        """
        base = self.document().baseUrl()
        resolved: dict[str, tuple[str, str]] = {}
        labels: dict[str, str] = {}
        for src, alt in alts.items():
            key = base.resolved(QUrl(src)).toString() if not base.isEmpty() else src
            resolved[key] = (alt, src)
            # 按鈕的標籤就放在 alt（HTML 裡是跳脫過的，&amp; 要換回 &）
            if src.startswith(qt_html.BUTTON_SCHEME + ":"):
                labels[src] = html.unescape(alt)
        self._image_alts = resolved
        self._button_labels = labels

    def loadResource(self, resource_type: int, url: QUrl):  # noqa: N802
        # 按鈕：<img src="mdbutton:...">，要知道主題、字級、欄寬才畫得出來
        if url.scheme() == qt_html.BUTTON_SCHEME:
            try:
                return self._button_image(url)
            except Exception:
                # 排版呼叫鏈上的例外會變成當機對話框。手寫的怪網址（缺欄位、
                # 序號不是數字、文件裡沒有這顆按鈕）退回破圖佔位就好
                return self._broken_image(url)

        # 任務清單的核取方塊：Qt 不渲染 <input>，改以 QPainter 即時繪製
        if url.scheme() == qt_html.CHECKBOX_SCHEME:
            colors = styles.palette(self._theme)
            checked = url.toString().endswith("checkbox-on")
            return icons.checkbox_pixmap(checked, colors["text_muted"], colors["accent"])

        # Mermaid 圖表：文件裡是 <img src="mermaid:鍵">，這裡才真的畫。
        # 畫要知道主題、字級、欄寬與 DPR，都是這一刻才確定的東西。
        if url.scheme() == mermaid.SCHEME:
            try:
                image = mermaid.render(
                    url.path(),
                    self._theme,
                    self.column_width(),
                    self.document().defaultFont(),
                    self.devicePixelRatioF() or 1.0,
                )
            except Exception:
                # 這裡在 Qt 排版的呼叫鏈上，例外漏出去就是整個程式的當機對話框。
                # 解析期的上限應該擋掉一切病態輸入，這是最後一道保險：
                # 畫不出來就退回破圖佔位，一張圖壞不該拖垮整份文件。
                image = None
            # 登錄表被擠掉才會查不到；退回破圖佔位，alt 會寫著 Mermaid
            return image if image is not None else self._broken_image(url)

        resource = super().loadResource(resource_type, url)

        # 過寬的圖片等比縮到可視寬度，避免撐爆版面（Qt 不會自動縮圖）
        if resource_type == QTextDocument.ResourceType.ImageResource.value:
            image = self._as_image(resource)
            if image is None or image.isNull():
                # 載不到就自己畫一張。回傳 null 的話 Qt 會用它內建的
                # :/qt-project.org/styles/commonstyle/images/file-16.png
                # ——一個 16x16 的灰色小檔案圖，不顯示 alt、也不說是哪個路徑壞了。
                return self._broken_image(url)
            limit = self.content_limit()
            if limit > 80 and image.width() > limit:
                return image.scaledToWidth(
                    limit, Qt.TransformationMode.SmoothTransformation
                )
            return image
        return resource

    # -- 按鈕 ----------------------------------------------------------------
    @property
    def has_buttons(self) -> bool:
        return bool(self._button_labels)

    def button_cap(self, depth: int, columns: int) -> float:
        """一顆按鈕可用的最大寬度：欄寬扣掉縮排、表格平分，再留重繪門檻的餘裕。"""
        room = self.content_limit() - depth * config.BUTTON_INDENT_PX
        if columns:
            room = room / columns - config.BUTTON_CELL_PADDING_PX
        return max(0.0, room - config.BUTTON_RESIZE_SLACK)

    def button_font(self) -> QFont:
        """按鈕標籤的字型：和內文同一個家族（隨介面語言）、同一個字級，半粗。"""
        family = styles.font_ui(self._language).split(",")[0].strip().strip('"')
        font = QFont(family)
        # 點數用閱讀區的 DPI 換成像素，和 Qt 排內文時的換算相同。不用 QFontInfo：
        # 字型還沒解析（沒有可用字型的環境）時它回 -1，按鈕會被畫成 1px 大
        default = self.document().defaultFont()
        if default.pointSizeF() > 0:
            pixels = round(default.pointSizeF() * self.logicalDpiY() / 72)
        else:
            pixels = default.pixelSize()
        font.setPixelSize(max(1, pixels))
        font.setWeight(QFont.Weight.DemiBold)
        return font

    def buttons_outgrown(self) -> bool:
        """欄寬變了之後，有沒有按鈕要照新寬度重畫。

        被截斷的一定要（變寬可以多顯示幾個字、變窄會凸出去）；沒截斷的只有
        放不進新的寬度上限時才要。其他按鈕尺寸不受欄寬影響，不必為它們重排。
        """
        for width, elided, depth, columns in self._button_sizes.values():
            if elided or width > self.button_cap(depth, columns):
                return True
        return False

    def _button_image(self, url: QUrl) -> QImage:
        parts = url.path().split("/")
        variant, depth, columns = parts[0], int(parts[2]), int(parts[3])
        int(parts[1])  # 序號：不是數字就是手寫的怪網址
        state = parts[4] if len(parts) > 4 else "normal"
        if variant not in qt_html.BUTTON_VARIANTS or state not in _BUTTON_STATES:
            raise ValueError(url.toString())
        base = f"{qt_html.BUTTON_SCHEME}:{'/'.join(parts[:4])}"
        label = self._button_labels[base]

        dpr = self.devicePixelRatioF() or 1.0
        image, elided = icons.button_image(
            label, self.button_font(), variant, state, styles.palette(self._theme),
            self.button_cap(depth, columns), dpr,
        )
        self._button_sizes[base] = (image.width() / dpr, elided, depth, columns)
        return image

    def _button_format(self, position: int) -> QTextImageFormat | None:
        """文件裡這個位置的字元若是按鈕圖片，回傳它的格式。"""
        document = self.document()
        if position < 0 or position >= document.characterCount() - 1:
            return None
        cursor = QTextCursor(document)
        # 游標的 charFormat 是「游標前面那個字元」的格式
        cursor.setPosition(position + 1)
        fmt = cursor.charFormat()
        if not fmt.isImageFormat():
            return None
        image = fmt.toImageFormat()
        return image if image.name().startswith(qt_html.BUTTON_SCHEME + ":") else None

    def _button_at(self, point: QPoint) -> int | None:
        """viewport 上這一點底下的按鈕位置；不在按鈕上回傳 None。"""
        if not self.anchorAt(point):
            return None
        target = QPointF(
            point.x() + self.horizontalScrollBar().value(),
            point.y() + self.verticalScrollBar().value(),
        )
        # 行內圖片整個框裡 hitTest 都回傳圖片本身的位置（實測左緣到右緣都是），
        # 不像文字會在右半邊回傳下一個位置
        position = self.document().documentLayout().hitTest(
            target, Qt.HitTestAccuracy.ExactHit
        )
        return position if self._button_format(position) is not None else None

    def _refresh_button(self, position: int) -> None:
        """依目前的滑鼠、按下、鍵盤焦點狀態，換掉這顆按鈕的圖片名稱。"""
        image = self._button_format(position)
        if image is None:
            return
        base = "/".join(image.name().split("/")[:4])
        if position == self._pressed_pos:
            state = "pressed"
        elif position == self._hover_pos:
            state = "hover"
        elif position == self._focus_pos:
            state = "focus"
        else:
            state = "normal"
        name = base if state == "normal" else f"{base}/{state}"
        if image.name() == name:
            return
        image.setName(name)
        cursor = QTextCursor(self.document())
        cursor.setPosition(position)
        cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
        # 只換名稱，連結（anchorHref）、對齊這些都沿用原本的格式
        cursor.setCharFormat(image)

    def _hover_to(self, target: int | None) -> None:
        if target == self._hover_pos:
            return
        previous, self._hover_pos = self._hover_pos, target
        for position in (previous, target):
            if position is not None:
                self._refresh_button(position)

    def _sync_hover_to_cursor(self, _value: int = 0) -> None:
        if not self._button_labels:
            return
        point = self.viewport().mapFromGlobal(QCursor.pos())
        inside = self.viewport().rect().contains(point)
        self._hover_to(self._button_at(point) if inside else None)

    def _sync_focus(self) -> None:
        """鍵盤 Tab 選到按鈕時畫焦點框，並在狀態列顯示連結目標。"""
        if not self._button_labels:
            return
        cursor = self.textCursor()
        target = None
        if (
            self._keyboard_focus
            and cursor.hasSelection()
            and cursor.selectionEnd() - cursor.selectionStart() == 1
        ):
            if self._button_format(cursor.selectionStart()) is not None:
                target = cursor.selectionStart()
        if target == self._focus_pos:
            return
        previous, self._focus_pos = self._focus_pos, target
        for position in (previous, target):
            if position is not None:
                self._refresh_button(position)
        # 滑鼠移上去時 Qt 會發 highlighted 讓狀態列顯示目標，Tab 選到時不會
        if target is not None:
            probe = QTextCursor(self.document())
            probe.setPosition(target + 1)
            self.highlighted.emit(QUrl(probe.charFormat().anchorHref()))
        else:
            self.highlighted.emit(QUrl())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        super().mouseMoveEvent(event)
        if self._button_labels:
            self._hover_to(self._button_at(event.position().toPoint()))

    def focusNextPrevChild(self, forward: bool) -> bool:  # noqa: N802
        # Tab／Shift+Tab 在連結之間移動走的是這裡，不會進 keyPressEvent；而且
        # Qt 這樣移動選取時不發 selectionChanged（也不發 highlighted），要自己同步
        self._keyboard_focus = True
        moved = super().focusNextPrevChild(forward)
        self._sync_focus()
        self._announce_task_focus()
        return moved

    # -- 勾選框 --------------------------------------------------------------
    def set_checkbox_checked(self, position: int, checked: bool) -> None:
        """把這個位置的勾選框換成勾／沒勾的圖（寫回成功後用，不重新渲染）。"""
        cursor = QTextCursor(self.document())
        cursor.setPosition(position)
        cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
        fmt = cursor.charFormat()
        if not fmt.isImageFormat():
            return
        image = fmt.toImageFormat()
        image.setName(qt_html.CHECKBOX_ON if checked else qt_html.CHECKBOX_OFF)
        cursor.setCharFormat(image)

    def _announce_task_focus(self) -> None:
        """Tab 選到可點的勾選框時，讓狀態列顯示「按一下會怎樣」（同按鈕的補發）。"""
        cursor = self.textCursor()
        href = ""
        if cursor.hasSelection() and cursor.selectionEnd() - cursor.selectionStart() == 1:
            probe = QTextCursor(self.document())
            probe.setPosition(cursor.selectionStart() + 1)
            fmt = probe.charFormat()
            if fmt.isImageFormat() and fmt.anchorHref().startswith(qt_html.TASK_SCHEME + ":"):
                href = fmt.anchorHref()
        if href:
            self._task_announced = True
            self.highlighted.emit(QUrl(href))
        elif self._task_announced:
            self._task_announced = False
            # 移到按鈕上時 _sync_focus 已經換成按鈕的目標，不要再把它清掉
            if self._focus_pos is None:
                self.highlighted.emit(QUrl())

    def keyPressEvent(self, event) -> None:  # noqa: N802
        self._keyboard_focus = True
        super().keyPressEvent(event)
        self._sync_focus()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._keyboard_focus = False
        point = event.position().toPoint()
        left = event.button() == Qt.MouseButton.LeftButton
        # 記下按在哪個連結上，放開時才分得出「點連結」與「從連結上拖曳選字」
        self._press_link = (self.anchorAt(point), point) if left else ("", point)
        if self._button_labels and left:
            target = self._button_at(point)
            if target is not None:
                self._pressed_pos = target
                self._refresh_button(target)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        pressed, generation = self._pressed_pos, self._button_generation
        point = event.position().toPoint()
        link, press_point = self._press_link
        clicked_link = (
            bool(link)
            and event.button() == Qt.MouseButton.LeftButton
            and self.anchorAt(point) == link
            and (point - press_point).manhattanLength() < QApplication.startDragDistance()
        )
        # 放開才發 anchorClicked；點下去可能開新分頁、跳錨點，也可能重建文件
        super().mouseReleaseEvent(event)
        if generation != self._button_generation:
            return
        if clicked_link:
            self._drop_link_selection()
        if pressed is not None:
            self._pressed_pos = None
            self._refresh_button(pressed)
        # 滑鼠點過之後，先前用 Tab 選到的那顆不再畫焦點框
        self._sync_focus()

    def _drop_link_selection(self) -> None:
        """滑鼠點連結後 Qt 會把那個連結選起來當鍵盤焦點，畫一圈虛線框；清掉它。

        理由同焦點框只在鍵盤操作時畫（:focus-visible）：用滑鼠點的，那一圈框只是
        雜訊。setTextCursor 會把畫面捲回游標——點「#錨點」時 anchorClicked 已經
        捲到目標，不先記住捲動位置的話會被拉回連結那裡。
        """
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return
        vertical = self.verticalScrollBar().value()
        horizontal = self.horizontalScrollBar().value()
        cursor.clearSelection()
        self.setTextCursor(cursor)
        self.verticalScrollBar().setValue(vertical)
        self.horizontalScrollBar().setValue(horizontal)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if (
            watched is self.viewport()
            and event.type() == QEvent.Type.Leave
            and self._hover_pos is not None
        ):
            self._hover_to(None)
        return super().eventFilter(watched, event)

    def _broken_image(self, url: QUrl) -> QImage:
        """圖片載不到時的替代圖：圖示 + alt 文字 + 作者寫的那個路徑。

        路徑顯示原始 src 而不是解析後的絕對 url——作者要修的是自己寫的那一行。
        取不到（例如文件裡沒有對應的 alt 記錄）才退回 url。
        """
        colors = styles.palette(self._theme)
        muted = QColor(colors["text_muted"])
        alt, src = self._image_alts.get(url.toString(), ("", ""))
        shown = src or url.toLocalFile() or url.toString()

        icon_px, pad, gap = 24, 14, 10
        # 【用像素字級而不是點數】點數要靠「畫布的邏輯 DPI」換算成像素，而
        # QFontMetrics 量的是螢幕的 DPI、QPainter 畫在 QImage 上用的是圖片的
        # DPI——兩者不一致時，量出來的尺寸和實際畫出來的大小會對不上，框就會
        # 把文字裁掉。像素字級沒有這個換算，量測與繪製必定一致。
        title_font = QFont()
        title_font.setPixelSize(14)
        path_font = QFont("Consolas")
        path_font.setPixelSize(11)
        fm_title, fm_path = QFontMetrics(title_font), QFontMetrics(path_font)

        limit = max(200, self.content_limit())
        text_limit = limit - pad * 2 - icon_px - gap
        title = fm_title.elidedText(
            alt or t("image.notFound"), Qt.TextElideMode.ElideRight, text_limit
        )
        # 路徑從中間省略：開頭的資料夾與結尾的檔名都比中間有用
        path_line = fm_path.elidedText(
            shown, Qt.TextElideMode.ElideMiddle, text_limit
        )

        width = min(limit, pad * 2 + icon_px + gap + max(
            fm_title.horizontalAdvance(title), fm_path.horizontalAdvance(path_line)
        ))
        height = max(pad * 2 + icon_px,
                     pad * 2 + fm_title.height() + 4 + fm_path.height())

        # 【一定要照裝置像素比繪製】不然在高 DPI 螢幕上，這張圖會以 1x 畫好再
        # 被放大到 1.5x／2x，框線與文字全都糊掉——旁邊的內文是 Qt 直接以螢幕
        # 解析度畫的，一比就看得出來。作法與 icons.pixmap 相同：以實體像素開圖、
        # 把畫筆座標系縮放回邏輯單位（下面的繪製程式碼因此不必改）、最後標上
        # devicePixelRatio 讓 Qt 知道這張圖每單位有幾個像素。
        dpr = self.devicePixelRatioF() or 1.0
        image = QImage(
            max(1, int(round(width * dpr))),
            max(1, int(round(height * dpr))),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.fill(QColor(0, 0, 0, 0))
        # devicePixelRatio 一定要等畫完才標（icons.pixmap 也是這個順序）：
        # 先標的話 QPainter 會自己套一次 DPR 變換，加上下面這行就等於縮放兩次，
        # 內容會被畫成 1.5 倍大而溢出框外。
        painter = QPainter(image)
        painter.scale(dpr, dpr)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        pen = QPen(muted)
        pen.setWidth(1)
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRoundedRect(1, 1, int(width) - 3, int(height) - 3, 6, 6)
        painter.drawPixmap(
            pad, (int(height) - icon_px) // 2,
            icons.pixmap("image_broken", colors["text_muted"], icon_px),
        )
        text_x = pad + icon_px + gap
        painter.setPen(QPen(QColor(colors["text"])))
        painter.setFont(title_font)
        painter.drawText(text_x, pad + fm_title.ascent(), title)
        painter.setPen(QPen(muted))
        painter.setFont(path_font)
        painter.drawText(
            text_x, pad + fm_title.height() + 4 + fm_path.ascent(), path_line
        )
        painter.end()
        image.setDevicePixelRatio(dpr)
        return image

    @staticmethod
    def _as_image(resource) -> QImage | None:
        if isinstance(resource, QImage):
            return resource
        if isinstance(resource, QPixmap):
            return resource.toImage()
        if isinstance(resource, (QByteArray, bytes, bytearray)):
            image = QImage()
            if image.loadFromData(QByteArray(bytes(resource))):
                return image
        return None
