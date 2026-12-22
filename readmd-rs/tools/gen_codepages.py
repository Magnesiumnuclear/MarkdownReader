"""用 Python 內建的 cp950、gbk 編碼器產生解碼表 src/codepages/{cp950,gbk}.bin。

原版用 Python 的 `bytes.decode("cp950")`、`bytes.decode("gbk")`（嚴格模式）猜編碼。
Rust 的 encoding_rs 走網頁標準：Big5 含香港增補字、GBK 其實是 GB18030，
兩者都比 Python 寬，會把原版認不出來的檔案（例如簡體 GBK 檔）誤判成 cp950。
所以直接把 Python 的表拿過來，結果在構造上就跟原版一致。

表格格式：前導位元組 0x81..=0xFE（126 個）× 後隨位元組 0x40..=0xFE（191 個），
每格一個 little-endian u16 碼位，0 表示這個組合不合法。兩個編碼器的單位元組
0x80..=0xFF 都不合法、沒有四位元組序列、所有結果都是 BMP 內的單一字元（下面會檢查）。

執行：py -3.13 -X utf8 readmd-rs/tools/gen_codepages.py
"""

from __future__ import annotations

import hashlib
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent.parent / "src" / "codepages"
LEADS = range(0x81, 0xFF)
TRAILS = range(0x40, 0xFF)


def decode_pair(codec: str, lead: int, trail: int) -> int:
    try:
        text = bytes([lead, trail]).decode(codec)
    except UnicodeDecodeError:
        return 0
    assert len(text) == 1 and 0 < ord(text) <= 0xFFFF, (codec, hex(lead), hex(trail), text)
    return ord(text)


def build(codec: str) -> bytes:
    for single in range(0x80, 0x100):
        try:
            bytes([single]).decode(codec)
        except UnicodeDecodeError:
            continue
        raise AssertionError(f"{codec} 接受單位元組 {single:#x}，表格格式要改")
    table = bytearray()
    for lead in LEADS:
        for trail in TRAILS:
            table += decode_pair(codec, lead, trail).to_bytes(2, "little")
    return bytes(table)


def check_big5_is_redundant() -> None:
    """原版在 cp950 之後還試 big5；只要 big5 接受的 cp950 都接受，那一步就永遠用不到。"""
    for lead in LEADS:
        for trail in TRAILS:
            if decode_pair("big5", lead, trail) and not decode_pair("cp950", lead, trail):
                raise AssertionError(f"big5 接受但 cp950 不接受：{lead:#x} {trail:#x}")


def main() -> None:
    check_big5_is_redundant()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for codec in ("cp950", "gbk"):
        data = build(codec)
        path = OUT_DIR / f"{codec}.bin"
        path.write_bytes(data)
        valid = sum(1 for i in range(0, len(data), 2) if data[i] or data[i + 1])
        print(f"{path.name}: {len(data)} 位元組、{valid} 個合法組合、sha256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main()
