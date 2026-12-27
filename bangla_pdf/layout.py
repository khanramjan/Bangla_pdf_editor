"""Turn the owner's new text into placed glyphs, and fit them on the old line."""

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import uharfbuzz

from .bijoy import UnsupportedText, compose_dotted_letters, to_bijoy

from .models import (
    Align, Fit, FontFile, FontKind, LaidPiece, Layout, Line, NewPiece, Piece, PlacedGlyph, Problem, Style, Token,
)
from .reader import em_width

NARROWEST = 0.95
SMALLEST = 0.5
SPACE_SHRINK = 0.25  # a justified line may lose this much of its spaces before the text counts as too long
FIT_TOLERANCE = 0.05
MAX_TEXT_LENGTH = 2000
_JOINERS = "\u200c\u200d"
_INVISIBLE = "\u200b\u00ad\ufeff\u2060"
_SCRIPT_RUN = re.compile(f"[\u0964\u0965\u0980-\u09ff{_JOINERS}]+|[^\u0964\u0965\u0980-\u09ff{_JOINERS}]+")
_HYPHEN_GLYPHS = str.maketrans("‐‑", "--")
_KHA_WITH_CHANDRABINDU = "খাঁ"
_BIJOY_KHA_WITH_CHANDRABINDU = to_bijoy(_KHA_WITH_CHANDRABINDU)
_CHANDRABINDU_LIFT = 0.12  # em


def clean_text(text: str) -> str:
    if len(text) > MAX_TEXT_LENGTH:
        raise Problem("This text is too long for one line.")
    text = re.sub(r"[\r\n\t\u00a0\u2028\u2029]+", " ", text)
    text = text.translate({ord(character): None for character in _INVISIBLE})
    for character in text:
        if unicodedata.category(character) in ("Cc", "Cs") or (
                unicodedata.category(character) == "Cf" and character not in _JOINERS):
            raise Problem(f"The text has a hidden control character (U+{ord(character):04X}). Please remove it.")
    return text


@lru_cache(maxsize=16)
def _shaping_font(path: Path, face_index: int) -> tuple[uharfbuzz.Font, int]:
    face = uharfbuzz.Face(uharfbuzz.Blob.from_file_path(str(path)), face_index)
    return uharfbuzz.Font(face), face.upem


def _glyph_code(glyph_id: int) -> bytes:
    return glyph_id.to_bytes(2)


def _shape_unicode(text: str, font: FontFile, letter_gap: float) -> tuple[list[PlacedGlyph], float, list[str]]:
    shaping_font, units = _shaping_font(font.path, font.face_index)
    placed, position, missing = [], 0.0, []
    # Older Nikosh fonts place a separate nukta after the base glyph. Shape the
    # equivalent dotted letters together while keeping the typed text for PDF extraction.
    for run in _SCRIPT_RUN.findall(compose_dotted_letters(text)):
        buffer = uharfbuzz.Buffer()
        buffer.add_str(run)
        buffer.guess_segment_properties()
        kha_starts = {match.start() for match in re.finditer(_KHA_WITH_CHANDRABINDU, run)}
        # Nikosh can join the aa sign and chandrabindu into one glyph. Keep the
        # mark separate in this cluster so it can move without moving the vowel.
        features = {"abvs": [(start, start + len(_KHA_WITH_CHANDRABINDU), False) for start in sorted(kha_starts)]}
        uharfbuzz.shape(shaping_font, buffer, features if kha_starts else None)
        infos, positions = buffer.glyph_infos, buffer.glyph_positions
        chandrabindu = shaping_font.get_nominal_glyph(ord("ঁ")) if kha_starts else None
        for index, (info, place) in enumerate(zip(infos, positions, strict=True)):
            if info.codepoint == 0:
                missing.append(run[info.cluster])
            font_width = shaping_font.get_glyph_h_advance(info.codepoint) / units
            lift = _CHANDRABINDU_LIFT if info.cluster in kha_starts and info.codepoint == chandrabindu else 0.0
            placed.append(PlacedGlyph(_glyph_code(info.codepoint), position + place.x_offset / units,
                                      place.y_offset / units + lift, font_width))
            position += place.x_advance / units
            # Extra letter spacing goes between letters, never inside a joined one.
            if index + 1 == len(infos) or infos[index + 1].cluster != info.cluster:
                position += letter_gap
    return placed, position, missing


def _shape_bijoy(text: str, font: FontFile, letter_gap: float) -> tuple[list[PlacedGlyph], float, list[str]]:
    try:
        codes = to_bijoy(text)
    except UnsupportedText as error:
        return [], 0.0, error.characters
    shaping_font, units = _shaping_font(font.path, font.face_index)
    placed, position, missing = [], 0.0, []
    kha_marks = {match.end() - 1 for match in re.finditer(re.escape(_BIJOY_KHA_WITH_CHANDRABINDU), codes)}
    for index, character in enumerate(codes):
        glyph_id = shaping_font.get_nominal_glyph(ord(character))
        if not glyph_id:
            # Older Bijoy files keep their glyphs in the "symbol" range.
            byte = character.encode("cp1252", errors="ignore") or b"\x00"
            glyph_id = shaping_font.get_nominal_glyph(0xF000 + byte[0])
        if not glyph_id:
            missing.append(text)
            continue
        width = shaping_font.get_glyph_h_advance(glyph_id) / units
        lift = _CHANDRABINDU_LIFT if index in kha_marks else 0.0
        placed.append(PlacedGlyph(_glyph_code(glyph_id), position, lift, width))
        position += width + (letter_gap if width else 0)
    return placed, position, missing


def _new_tokens(text: str, font: FontFile, old: Piece, line: Line) -> tuple[list[Token], list[str]]:
    style = old.style
    em = em_width(style)
    letter_gap = style.char_spacing / style.size
    raised = _raise_of(old, line)
    tokens, missing = [], []
    single_byte = any(len(glyph.code) == 1 for word in old.words for glyph in word.glyphs)
    for part in re.findall(r"\s+|\S+", text):
        shape = _shape_bijoy if font.kind is FontKind.BIJOY else _shape_unicode
        # Use the short hyphen glyph these fonts share. Keep the original
        # characters in the token so the saved PDF preserves the typed text.
        glyphs, width, part_missing = shape(part.translate(_HYPHEN_GLYPHS), font, letter_gap)
        missing += part_missing
        is_space = not part.strip()
        if is_space and single_byte:
            width += len(part) * style.word_spacing / style.size
        if raised:
            glyphs = [PlacedGlyph(glyph.code, glyph.x, glyph.y + raised, glyph.font_width) for glyph in glyphs]
        tokens.append(Token(part, is_space, 0.0, width * em, tuple(glyphs)))
    return tokens, missing


def _across(line: Line, point: tuple[float, float]) -> float:
    return point[1] * line.direction[0] - point[0] * line.direction[1]


def _raise_of(piece: Piece, line: Line) -> float:
    """How far a piece sits above the line's baseline, in ems."""
    glyph = next(glyph for word in piece.words for glyph in word.glyphs)
    return _rise_in_ems(line, glyph.origin, piece.style)


def _rise_in_ems(line: Line, origin: tuple[float, float], style: Style) -> float:
    distance = _across(line, origin) - line.baseline
    size = style.size * (style.matrix[2] ** 2 + style.matrix[3] ** 2) ** 0.5
    return 0.0 if abs(distance) < 1e-4 else distance / size


def _old_tokens(piece: Piece, line: Line) -> list[Token]:
    em = em_width(piece.style)
    ux, uy = line.direction
    tokens = []
    for word in piece.words:
        glyphs = () if word.is_space else tuple(
            PlacedGlyph(glyph.code, (glyph.origin[0] * ux + glyph.origin[1] * uy - word.start) / em,
                        _rise_in_ems(line, glyph.origin, piece.style), glyph.font_width)
            for glyph in word.glyphs)
        tokens.append(Token(word.text, word.is_space, 0.0, word.end - word.start, glyphs))
    return tokens


def room_for(line: Line, lines: list[Line], page_box: tuple[float, float, float, float]) -> tuple[float, float]:
    """The furthest left and right this line may reach along its baseline."""
    ux, uy = line.direction

    def span(box: tuple[float, float, float, float]) -> tuple[float, float]:
        ends = [x * ux + y * uy for x in (box[0], box[2]) for y in (box[1], box[3])]
        return min(ends), max(ends)

    alike = [other for other in lines
             if abs(other.direction[0] - ux) < 0.01 and abs(other.direction[1] - uy) < 0.01]
    page_start, page_end = span(page_box)
    first, last = min(other.start for other in alike), max(other.end for other in alike)
    left = min(first, page_start + max(0.0, page_end - last))
    right = max(last, page_end - max(0.0, first - page_start))
    if line.clip:
        clip_start, clip_end = span(line.clip)
        left, right = max(left, clip_start), min(right, clip_end)
    for other in alike:
        if other is line or abs(other.baseline - line.baseline) > 0.8 * max(other.height, line.height):
            continue
        gap = 0.25 * line.height
        if other.start >= line.end - FIT_TOLERANCE:
            right = min(right, other.start - gap)
        elif other.end <= line.start + FIT_TOLERANCE:
            left = max(left, other.end + gap)
    return min(left, line.start), max(right, line.end)


def _width_limit(line: Line, room: tuple[float, float], align: Align) -> float:
    left, right = room
    if align is Align.JUSTIFY:
        return line.end - line.start
    if align is Align.RIGHT:
        return line.end - left
    if align is Align.CENTER:
        middle = (line.start + line.end) / 2
        return 2 * min(middle - left, right - middle)
    return right - line.start


def lay_out(line: Line, new_pieces: list[NewPiece], fonts: dict[str, FontFile], align: Align, fit: Fit,
            room: tuple[float, float]) -> Layout:
    pieces: list[LaidPiece] = []
    missing: list[str] = []
    cursor, previous = 0.0, None
    for new in new_pieces:
        if not 0 <= new.old_index < len(line.pieces):
            raise Problem("This line has changed. Please click it again.")
        old = line.pieces[new.old_index]
        text = clean_text(new.text)
        if not text:
            continue
        keep_old = text == clean_text(old.text) and new.font_id is None and not new.is_added
        if keep_old:
            laid = LaidPiece(old.style, None, _old_tokens(old, line), new.old_index)
        else:
            font = fonts.get(new.font_id or "")
            if font is None:
                raise Problem(f"The font {old.style.font_name or 'of this text'} is not on this Mac. "
                              "Install it or add it under Fonts.")
            tokens, piece_missing = _new_tokens(text, font, old, line)
            missing += piece_missing
            laid = LaidPiece(old.style, font, tokens, new.old_index)
        if previous is not None and not new.is_added and new.old_index == previous + 1:
            cursor += old.start - line.pieces[previous].end
        previous = None if new.is_added else new.old_index
        for token in laid.tokens:
            token.start = cursor
            cursor += token.width
        pieces.append(laid)
    while pieces and pieces[-1].tokens and pieces[-1].tokens[-1].is_space:
        pieces[-1].tokens.pop()
    pieces = [piece for piece in pieces if piece.tokens]
    if not pieces:
        return Layout([], line.start, 0.0, True, fit, 1.0, missing)
    return _fit(line, pieces, align, fit, _width_limit(line, room, align), list(dict.fromkeys(missing)))


def _fit(line: Line, pieces: list[LaidPiece], align: Align, fit: Fit, limit: float, missing: list[str]) -> Layout:
    def width_now() -> float:
        last = pieces[-1].tokens[-1]
        return last.start + last.width

    spaces = [token for piece in pieces for token in piece.tokens if token.is_space]
    needed = width_now()
    if align is Align.JUSTIFY:
        needed -= SPACE_SHRINK * sum(token.width for token in spaces)
    scale = 1.0
    if needed > limit + FIT_TOLERANCE and fit is not Fit.KEEP:
        scale = max(NARROWEST if fit is Fit.NARROW else SMALLEST, limit / needed)
        for piece in pieces:
            piece.scale = scale
            for token in piece.tokens:
                token.start *= scale
                token.width *= scale
    fits = needed * scale <= limit + FIT_TOLERANCE
    if align is Align.JUSTIFY and spaces and fits:
        extra, shift = (limit - width_now()) / len(spaces), 0.0
        for piece in pieces:
            for token in piece.tokens:
                token.start += shift
                if token.is_space:
                    token.width += extra
                    shift += extra
    width = width_now()
    start = line.start
    if align is Align.CENTER:
        start = (line.start + line.end - width) / 2
    elif align is Align.RIGHT:
        start = line.end - width
    for piece in pieces:
        if piece.font is None and scale == 1.0:
            old = line.pieces[piece.old_index]
            words = [word for word in old.words][:len(piece.tokens)]
            piece.in_place = all(abs(start + token.start - word.start) < 0.005
                                 for token, word in zip(piece.tokens, words, strict=False))
    return Layout(pieces, start, width, fits, fit, scale, missing)
