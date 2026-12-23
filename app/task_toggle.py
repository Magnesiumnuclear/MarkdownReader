"""點勾選框寫回 .md：找到那一行、驗證、只改那一個字元。

勾選框的連結是 mdtask:行號:摘要（qt_html.TaskMarkPreprocessor 在轉換前插的記號）。
行號是 front matter 剝掉之後、Markdown 看到的那一份的第幾行；摘要是那一行
標記之後文字的 crc32。寫回前兩樣都要對得上，對不上就拒絕——寧可請使用者
再點一次，也不寫錯行。

寫法是**原地改那一個字元的位元組**（[ ] 與 [x] 中間那個，空白與 x 都是 ASCII，
任何支援的編碼下長度都不變）：不整檔重寫、不寫暫存檔再換名，檔案的身分、
權限、硬連結都不變，也不會留下寫到一半的半份檔案。
"""

from __future__ import annotations

import dataclasses
import logging
import os
import re
from datetime import datetime

from . import document, qt_html
from .language import t

_LINE_BREAK_RE = re.compile(r"\r\n|\r|\n")
_LINE_BREAK_BYTES_RE = re.compile(rb"\r\n|\r|\n")
# 位元組層的任務行開頭：前綴與「[」全是 ASCII，在 ASCII 相容的編碼下照位元組比對。
# 不寫 ^：match(raw, 起點) 本來就從起點比，^ 在 pos > 0 時反而永遠不成立
_TASK_LEAD_BYTES_RE = re.compile(rb"(?:[ \t]*>)*[ \t]*(?:[-*+]|\d+[.)])[ \t]+\[")
# 換行位元組（0x0A、0x0D）不會出現在這些編碼的雙位元組字元裡，可以直接在位元組上切行
_ASCII_COMPATIBLE = {"utf-8", "utf-8-sig", "cp950", "big5", "gbk"}


class ToggleError(Exception):
    """寫不回去：message 給狀態列看；reload 表示畫面和檔案對不上，要重新載入。"""

    def __init__(self, key: str, *, reload: bool = False, **args) -> None:
        self.key = key
        self.reload = reload
        self.args_map = args
        super().__init__(key)

    @property
    def message(self) -> str:
        return t(self.key, **self.args_map)


@dataclasses.dataclass(frozen=True)
class Toggled:
    text: str            # 切換後的全文
    line: int            # 原文的第幾行（0 起算）
    char_index: int      # 標記字元在原文的位置


def body_line_offset(text: str) -> int:
    """front matter 剝掉了原文的幾行（Markdown 看到的第 0 行是原文的第幾行）。

    不能用 text.split("\\n") 數：Markdown 把單獨的 \\r 也算換行，front matter 裡
    夾著單獨的 \\r 時會少算一行，行號整個錯位。body 一定是原文的尾端，用它的
    起點位置、照同一套換行規則數。
    """
    _table, body = document.split_front_matter(text)
    start = len(text) - len(body)
    return len(_LINE_BREAK_RE.findall(text, 0, start))


def _line_span(text: str, index: int) -> tuple[int, int] | None:
    """原文第 index 行（0 起算）的 [起點, 終點)，不含換行字元。"""
    start = 0
    for number, match in enumerate(_LINE_BREAK_RE.finditer(text)):
        if number == index:
            return start, match.start()
        start = match.end()
    # 最後一行（後面沒有換行）
    if index == len(_LINE_BREAK_RE.findall(text)):
        return start, len(text)
    return None


def toggle_in_text(text: str, body_line: int, digest: str, checked: bool) -> Toggled:
    """在文字裡切換那一行的勾選；對不上（行不是任務、狀態或摘要不符）就丟 ToggleError。"""
    line = body_line_offset(text) + body_line
    span = _line_span(text, line)
    match = qt_html.TASK_LINE_RE.match(text[span[0]:span[1]]) if span else None
    if (
        match is None
        or (match.group("mark") in "xX") != checked
        or qt_html.task_digest(match.group("rest")) != digest
    ):
        raise ToggleError("status.taskMismatch", reload=True)
    index = span[0] + match.start("mark")
    new_mark = " " if checked else "x"
    return Toggled(text[:index] + new_mark + text[index + 1:], line, index)


def _byte_position(raw: bytes, text: str, codec: str, toggled: Toggled) -> tuple[int, str]:
    """標記字元在檔案位元組裡的位置，和寫入用的單一字元編碼。"""
    if codec in _ASCII_COMPATIBLE:
        bom = 3 if codec == "utf-8-sig" else 0
        start = bom
        for number, match in enumerate(_LINE_BREAK_BYTES_RE.finditer(raw, bom)):
            if number == toggled.line:
                break
            start = match.end()
        lead = _TASK_LEAD_BYTES_RE.match(raw, start)
        if lead is None:
            raise ToggleError("status.taskMismatch", reload=True)
        return lead.end(), "ascii"
    if codec in ("utf-16", "utf-32"):
        # BOM 決定位元組順序；Python 的 utf-16／utf-32 編碼固定輸出小端加 BOM，
        # 不能拿來整檔重編。這裡只把前面的文字照原本的順序編碼算長度
        width = 2 if codec == "utf-16" else 4
        little = {2: b"\xff\xfe", 4: b"\xff\xfe\x00\x00"}[width]
        big = {2: b"\xfe\xff", 4: b"\x00\x00\xfe\xff"}[width]
        if raw.startswith(little):
            bom, order = width, "le"
        elif raw.startswith(big):
            bom, order = width, "be"
        else:
            bom, order = 0, "le"   # 沒有 BOM 時 Python 依本機（小端）解碼
        variant = f"{codec}-{order}"
        return bom + len(text[:toggled.char_index].encode(variant)), variant
    raise ToggleError("status.taskEncodingUnsafe", encoding=codec)


def write_toggle(
    path: str, text: str, meta: document.DocumentMeta, body_line: int, digest: str,
    checked: bool,
) -> tuple[Toggled, document.DocumentMeta]:
    """切換勾選並寫回檔案，回傳 (切換結果, 新的 meta)。失敗丟 ToggleError，檔案不動。"""
    if meta.uncertain or not meta.codec:
        raise ToggleError("status.taskEncodingUnsafe", encoding=meta.encoding)
    try:
        raw = document._read_bytes(path)
    except FileNotFoundError:
        raise ToggleError("status.taskChanged", reload=True) from None
    except PermissionError:
        raise ToggleError("status.taskLocked", path=path) from None
    except OSError as error:
        raise ToggleError("status.taskWriteFailed", error=str(error)) from None
    # 以內容為準判斷「在外面被改過」：戳記只有 (修改時間, 大小)，勾選又是同大小的
    # 修改，戳記可能一樣；反過來只動了修改時間、內容沒變時照常寫
    try:
        current = raw.decode(meta.codec)
    except (UnicodeDecodeError, LookupError):
        current = None
    if current != text:
        raise ToggleError("status.taskChanged", reload=True)

    toggled = toggle_in_text(text, body_line, digest, checked)
    position, char_codec = _byte_position(raw, text, meta.codec, toggled)
    old = text[toggled.char_index].encode(char_codec)
    new = toggled.text[toggled.char_index].encode(char_codec)
    if raw[position:position + len(old)] != old:
        raise ToggleError("status.taskMismatch", reload=True)

    if not os.access(path, os.W_OK):
        raise ToggleError("status.taskReadOnly", path=path)
    try:
        with open(path, "r+b") as handle:
            handle.seek(position)
            handle.write(new)
            handle.flush()
            # 寫進去了就算寫好；fsync 失敗（網路磁碟、雲端預留位置檔）只記一筆，
            # 不能說成「寫回失敗」——那時檔案其實已經改了
            try:
                os.fsync(handle.fileno())
            except OSError:
                logging.getLogger(__name__).warning("勾選寫回後 fsync 失敗：%s", path)
            handle.seek(position)
            if handle.read(len(new)) != new:
                raise ToggleError("status.taskWriteFailed", error="read-back mismatch")
    except PermissionError:
        # 沒有唯讀屬性卻打不開來寫：被別的程式獨佔
        raise ToggleError("status.taskLocked", path=path) from None
    except OSError as error:
        raise ToggleError("status.taskWriteFailed", error=str(error)) from None

    try:
        modified = datetime.fromtimestamp(os.path.getmtime(path))
    except OSError:
        modified = datetime.now()
    # 字數是「非空白字元數」：空白換成 x 多一個，反過來少一個
    new_meta = dataclasses.replace(
        meta, modified=modified, char_count=meta.char_count + (-1 if checked else 1)
    )
    return toggled, new_meta
