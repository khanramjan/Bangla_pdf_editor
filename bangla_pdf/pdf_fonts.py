"""Fonts as a PDF stores them: glyph codes, widths and the text each code stands for."""

import re

import pikepdf
import pymupdf
from fontTools import agl

_SUBSET_PREFIX = re.compile(r"^[A-Z]{6}\+")
_BIJOY_NAME = re.compile(r"(?<!O)MJ(?![a-z])")
_HEX_PAIR = re.compile(rb"<([0-9A-Fa-f\s]*)>\s*<([0-9A-Fa-f\s]*)>")
_RANGE = re.compile(rb"<([0-9A-Fa-f\s]+)>\s*<([0-9A-Fa-f\s]+)>\s*(<[0-9A-Fa-f\s]*>|\[[^\]]*\])")
_MAX_RANGE = 65536


def clean_font_name(name: str) -> str:
    return _SUBSET_PREFIX.sub("", name.lstrip("/"))


def is_bijoy_name(name: str) -> bool:
    """SutonnyMJ and its family. SutonnyOMJ is a Unicode font, so it does not count."""
    return bool(_BIJOY_NAME.search(name))


def _hex_text(data: bytes) -> str:
    digits = re.sub(rb"\s", b"", data).decode()
    try:
        return bytes.fromhex(digits).decode("utf-16-be", errors="ignore").replace("\x00", "")
    except ValueError:
        return ""


def parse_to_unicode(data: bytes) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for block in re.findall(rb"beginbfchar(.*?)endbfchar", data, re.S):
        for code, text in _HEX_PAIR.findall(block):
            if code.strip():
                mapping[int(re.sub(rb"\s", b"", code), 16)] = _hex_text(text)
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", data, re.S):
        for first, last, target in _RANGE.findall(block):
            start, end = (int(re.sub(rb"\s", b"", value), 16) for value in (first, last))
            if end - start > _MAX_RANGE:
                continue
            if target.startswith(b"["):
                for offset, text in enumerate(re.findall(rb"<([^>]*)>", target)):
                    mapping[start + offset] = _hex_text(text)
                continue
            base = _hex_text(target[1:-1])
            if base:
                for offset in range(end - start + 1):
                    last_code = ord(base[-1]) + offset
                    if last_code < 0x110000:
                        mapping[start + offset] = base[:-1] + chr(last_code)
    return mapping


class PdfFont:
    """One font resource. `locked_reason` is set when its text cannot be edited."""

    def __init__(self, font: pikepdf.Object) -> None:
        self.font = font
        self.subtype = str(font.get("/Subtype", ""))
        self.name = clean_font_name(str(font.get("/BaseFont", "")))
        self.is_bijoy = is_bijoy_name(self.name)
        self.locked_reason: str | None = None
        self.code_length = 1
        self._widths: dict[int, float] = {}
        self._default_width = 0.0
        self._width_unit = 0.001
        self._texts: dict[int, str] = {}
        to_unicode = font.get("/ToUnicode")
        if isinstance(to_unicode, pikepdf.Stream):
            self._texts = parse_to_unicode(to_unicode.read_bytes())
        if self.subtype == "/Type3":
            self.locked_reason = "This text is drawn as shapes, not with a real font, so it cannot be edited here."
            self._width_unit = abs(float(font.FontMatrix[0]))
            self._read_simple()
        elif self.subtype == "/Type0":
            self._read_composite()
        else:
            self._read_simple()

    def _read_composite(self) -> None:
        self.code_length = 2
        if str(self.font.get("/Encoding", "")) != "/Identity-H":
            self.locked_reason = "This text uses a letter coding the editor does not support yet."
        descendant = self.font.DescendantFonts[0]
        self._default_width = float(descendant.get("/DW", 1000))
        entries = list(descendant.get("/W", []))
        position = 0
        while position + 1 < len(entries):
            first = int(entries[position])
            second = entries[position + 1]
            if isinstance(second, pikepdf.Array):
                for offset, width in enumerate(second):
                    self._widths[first + offset] = float(width)
                position += 2
            elif position + 2 < len(entries):
                last = min(int(second), first + _MAX_RANGE)
                for code in range(first, last + 1):
                    self._widths[code] = float(entries[position + 2])
                position += 3
            else:
                break

    def _read_simple(self) -> None:
        first = int(self.font.get("/FirstChar", 0))
        for offset, width in enumerate(self.font.get("/Widths", [])):
            self._widths[first + offset] = float(width)
        descriptor = self.font.get("/FontDescriptor")
        if descriptor is not None:
            self._default_width = float(descriptor.get("/MissingWidth", 0))
        encoding = self.font.get("/Encoding")
        differences: list = []
        base = "cp1252"
        if isinstance(encoding, pikepdf.Dictionary):
            differences = list(encoding.get("/Differences", []))
            encoding = encoding.get("/BaseEncoding")
        if encoding is not None and str(encoding) == "/MacRomanEncoding":
            base = "mac_roman"
        texts = {code: bytes([code]).decode(base, errors="ignore") or chr(code) for code in range(32, 256)}
        code = 0
        for entry in differences:
            if isinstance(entry, pikepdf.Name):
                texts[code] = agl.toUnicode(str(entry)[1:])
                code += 1
            else:
                code = int(entry)
        self._texts = texts | self._texts
        if not self._widths and self.subtype != "/Type3":
            self._use_standard_widths()

    def _use_standard_widths(self) -> None:
        # The 14 standard fonts may leave their widths out of the file.
        lowered = self.name.lower()
        family = "co" if "courier" in lowered else "ti" if "times" in lowered else "he"
        bold, slanted = "bold" in lowered, "italic" in lowered or "oblique" in lowered
        plain = {"co": "cour", "ti": "tiro", "he": "helv"}[family]
        code_name = {(True, True): family + "bi", (True, False): family + "bo", (False, True): family + "it"}.get(
            (bold, slanted), plain)
        standard = pymupdf.Font(code_name)
        for code, text in self._texts.items():
            if len(text) == 1:
                self._widths[code] = standard.glyph_advance(ord(text)) * 1000

    def split_codes(self, data: bytes) -> list[bytes]:
        return [data[start:start + self.code_length] for start in range(0, len(data), self.code_length)]

    def width(self, code: bytes) -> float:
        """Advance in ems."""
        return self._widths.get(int.from_bytes(code), self._default_width) * self._width_unit

    def text(self, code: bytes) -> str:
        return self._texts.get(int.from_bytes(code), "")

    def embedded_file(self) -> tuple[str, bytes] | None:
        """("sfnt" or "cff", data) of the font inside the PDF, or None."""
        holder = self.font.DescendantFonts[0] if self.subtype == "/Type0" else self.font
        descriptor = holder.get("/FontDescriptor")
        if descriptor is None:
            return None
        if "/FontFile2" in descriptor:
            return "sfnt", descriptor.FontFile2.read_bytes()
        if "/FontFile3" in descriptor:
            stream = descriptor.FontFile3
            return ("sfnt" if str(stream.get("/Subtype", "")) == "/OpenType" else "cff"), stream.read_bytes()
        return None
