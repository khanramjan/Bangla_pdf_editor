"""The owner's fonts: those installed on this Mac and those added in the app."""

import hashlib
import io
import json
import logging
import re
from functools import lru_cache
from pathlib import Path

from fontTools import cffLib
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.ttLib import TTCollection, TTFont, TTLibError

from .models import FontFile, FontKind, Match, Problem
from .pdf_fonts import PdfFont, clean_font_name, is_bijoy_name

logger = logging.getLogger(__name__)
# Many good fonts have harmless extra bytes that fontTools reports one by one.
logging.getLogger("fontTools").setLevel(logging.ERROR)

MAX_FONT_BYTES = 20 * 1024 * 1024
INSTALLED_FOLDERS = (
    Path.home() / "Library/Fonts", Path("/Library/Fonts"),
    Path("/System/Library/Fonts"), Path("/System/Library/Fonts/Supplemental"),
)
_SUFFIXES = {".ttf", ".otf", ".ttc"}
_CACHE_NAME = "installed-fonts.json"
_BANGLA_KA = 0x0995


class FontRejected(Problem):
    """The file cannot be used as a font; the message is for the owner."""


def simple_name(name: str) -> str:
    """The same font is written as "Times New Roman,Bold", "TimesNewRomanPS-BoldMT" and so on."""
    simple = re.sub(r"[^a-z0-9]", "", clean_font_name(name).lower())
    return re.sub(r"(ps)?mt$|regular$|normal$", "", simple).replace("psbold", "bold").replace("psitalic", "italic")


def _describe(font: TTFont, path: Path, face_index: int, font_id: str, installed: bool) -> FontFile:
    names = font["name"]
    family = names.getBestFamilyName() or path.stem
    style = names.getBestSubFamilyName() or "Regular"
    full = family if style.lower() == "regular" else f"{family} {style}"
    postscript = names.getDebugName(6) or full
    if _BANGLA_KA in (font.getBestCmap() or {}):
        kind = FontKind.UNICODE
    elif is_bijoy_name(family) or is_bijoy_name(postscript):
        kind = FontKind.BIJOY
    else:
        kind = FontKind.LATIN
    match_names = tuple(dict.fromkeys(simple_name(name) for name in (postscript, full, names.getDebugName(4) or full)))
    return FontFile(font_id, path, face_index, full, match_names, kind, installed)


def _outline_key(glyph_set, glyph_name: str, scale: float) -> tuple:
    pen = DecomposingRecordingPen(glyph_set)
    glyph_set[glyph_name].draw(pen)
    return tuple((command, tuple(None if point is None else (round(point[0] * scale), round(point[1] * scale))
                                 for point in points)) for command, points in pen.value)


def _sfnt_outlines(font: TTFont) -> set[tuple]:
    glyph_set, scale = font.getGlyphSet(), 1000 / font["head"].unitsPerEm
    outlines = set()
    for name in glyph_set.keys():
        try:
            outlines.add(_outline_key(glyph_set, name, scale))
        except (KeyError, IndexError, TypeError) as error:
            # Subset fonts can keep a shape whose parts were cut out; it is never drawn.
            logger.debug("Skipped glyph %s: %s", name, error)
    outlines.discard(())
    return outlines


@lru_cache(maxsize=16)
def _owner_outlines(path: Path, face_index: int) -> frozenset:
    with TTFont(path, fontNumber=face_index, lazy=True) as font:
        return frozenset(_sfnt_outlines(font))


def _embedded_outlines(pdf_font: PdfFont) -> set[tuple] | None:
    embedded = pdf_font.embedded_file()
    if embedded is None:
        return None
    kind, data = embedded
    try:
        if kind == "sfnt":
            return _sfnt_outlines(TTFont(io.BytesIO(data), lazy=True))
        fonts = cffLib.CFFFontSet()
        fonts.decompile(io.BytesIO(data), None)
        top = fonts[0]
        scale = 1000 * (top.FontMatrix[0] if hasattr(top, "FontMatrix") else 0.001)
        outlines = {_outline_key(top.CharStrings, name, scale) for name in top.CharStrings.keys()}
        return outlines - {()}
    except Exception as error:  # a damaged font can fail in many ways, and the label then says "not checked"
        logger.warning("Could not read the font %s inside the PDF: %s", pdf_font.name, error)
        return None


def match_font(pdf_font: PdfFont, fonts: list[FontFile]) -> tuple[Match, FontFile | None]:
    wanted = simple_name(pdf_font.name)
    # A font the owner added wins over an installed one with the same name.
    named = sorted((font for font in fonts if wanted in font.match_names), key=lambda font: font.installed)
    outlines = _embedded_outlines(pdf_font)
    if not outlines:
        return (Match.NOT_CHECKED, named[0]) if named else (Match.MISSING, None)
    others = [font for font in fonts if not font.installed and font not in named]
    for font in named + others:
        if len(outlines) >= 3 or font in named:
            if outlines <= _owner_outlines(font.path, font.face_index):
                return Match.EXACT, font
    return (Match.CLOSE, named[0]) if named else (Match.MISSING, None)


class FontLibrary:
    def __init__(self, folder: Path, installed_folders: tuple[Path, ...] = INSTALLED_FOLDERS) -> None:
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self._installed_folders = installed_folders
        self._installed: list[FontFile] | None = None

    def all(self) -> list[FontFile]:
        if self._installed is None:
            self._installed = self._read_installed()
        return self._read_added() + self._installed

    def refresh(self) -> None:
        """Look again, for a font installed while the app is open."""
        self._installed = None

    def get(self, font_id: str) -> FontFile | None:
        return next((font for font in self.all() if font.font_id == font_id), None)

    def add(self, data: bytes) -> FontFile:
        if len(data) > MAX_FONT_BYTES:
            raise FontRejected("This font file is bigger than 20 MB.")
        if data[:4] == b"ttcf":
            raise FontRejected("This file holds several fonts (TTC). Please add a TTF or OTF file.")
        if data[:4] not in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
            raise FontRejected("This is not a TTF or OTF font file.")
        font_id = hashlib.sha256(data).hexdigest()
        path = self.folder / f"{font_id}{'.otf' if data[:4] == b'OTTO' else '.ttf'}"
        try:
            font = TTFont(io.BytesIO(data))
            if "fvar" in font:
                raise FontRejected("Fonts with adjustable weight are not supported. Please add a normal TTF or OTF.")
            for table in ("cmap", "hmtx", "head", "name"):
                font[table]  # noqa: B018  reading a table is what checks it
            described = _describe(font, path, 0, font_id, installed=False)
            font.getGlyphSet()
        except FontRejected:
            raise
        except Exception as error:  # fontTools raises many kinds of error on a damaged file
            logger.warning("Rejected a font file: %s", error)
            raise FontRejected("This font file is damaged or not complete.") from error
        path.write_bytes(data)
        return described

    def _read_added(self) -> list[FontFile]:
        added = []
        for path in sorted(self.folder.iterdir()):
            if path.suffix.lower() in _SUFFIXES:
                added += self._read_file(path, installed=False)
        return added

    @staticmethod
    def _read_file(path: Path, installed: bool) -> list[FontFile]:
        try:
            if path.suffix.lower() == ".ttc":
                faces = len(TTCollection(path, lazy=True).fonts)
            else:
                faces = 1
            found = []
            for face_index in range(faces):
                with TTFont(path, fontNumber=face_index, lazy=True) as font:
                    if "fvar" in font or not ("glyf" in font or "CFF " in font):
                        continue
                    font_id = path.stem if not installed else (
                        hashlib.sha256(f"{path}#{face_index}".encode()).hexdigest()[:24])
                    found.append(_describe(font, path, face_index, font_id, installed))
            return [font for font in found if not font.name.startswith(".")]
        except (TTLibError, OSError, KeyError, AssertionError, ValueError) as error:
            logger.warning("Skipped font file %s: %s", path.name, error)
            return []

    def _read_installed(self) -> list[FontFile]:
        cache_path = self.folder / _CACHE_NAME
        try:
            cache = json.loads(cache_path.read_text())
        except (OSError, ValueError):
            cache = {}
        fonts, new_cache = [], {}
        for folder in self._installed_folders:
            if not folder.is_dir():
                continue
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() not in _SUFFIXES:
                    continue
                key, stamp = str(path), path.stat().st_mtime
                entry = cache.get(key)
                if not entry or entry["stamp"] != stamp:
                    entry = {"stamp": stamp, "fonts": [
                        [font.font_id, font.face_index, font.name, font.match_names, font.kind]
                        for font in self._read_file(path, installed=True)]}
                new_cache[key] = entry
                fonts += [FontFile(font_id, path, face_index, name, tuple(match_names), FontKind(kind), True)
                          for font_id, face_index, name, match_names, kind in entry["fonts"]]
        if new_cache != cache:
            cache_path.write_text(json.dumps(new_cache))
        return fonts
