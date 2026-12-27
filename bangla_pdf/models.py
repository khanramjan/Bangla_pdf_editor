"""Data shared by the reader, the shaper and the writer."""

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from .geometry import Matrix, Point


class Problem(Exception):
    """Something the owner should be told, in plain words."""


class FontKind(StrEnum):
    UNICODE = "unicode"
    BIJOY = "bijoy"
    LATIN = "latin"


class Match(StrEnum):
    EXACT = "exact"
    CLOSE = "close"
    NOT_CHECKED = "not_checked"
    MISSING = "missing"


class Align(StrEnum):
    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"
    JUSTIFY = "justify"


class Fit(StrEnum):
    KEEP = "keep"
    NARROW = "narrow"
    REDUCE = "reduce"


@dataclass(frozen=True)
class FontFile:
    font_id: str
    path: Path
    face_index: int
    name: str
    match_names: tuple[str, ...]
    kind: FontKind
    installed: bool  # True: found in the Mac's font folders. False: added in the app.


@dataclass(frozen=True)
class Glyph:
    """One drawn glyph and the drawing command it came from."""

    operator_index: int
    element_index: int
    code_index: int
    code: bytes
    text: str
    origin: Point  # page space, without rise
    advance: float  # page space, along the baseline
    advance_in_text: float  # before horizontal scaling: width plus letter and word spacing
    font_width: float  # the width the PDF font gives this glyph, in ems
    span_id: int | None  # set when the text came from /ActualText


@dataclass(frozen=True)
class Style:
    font_name: str
    font_resource: str
    is_bijoy: bool
    size: float
    char_spacing: float
    word_spacing: float
    horizontal_scale: float
    rise: float
    render_mode: int
    matrix: Matrix  # text matrix times page matrix; only the first four numbers matter
    color_commands: tuple  # the original colour and line-width commands, copied unchanged


@dataclass(frozen=True)
class Word:
    text: str
    is_space: bool
    start: float  # along the baseline, page space
    end: float
    glyphs: tuple[Glyph, ...]


@dataclass(frozen=True)
class Piece:
    style: Style
    words: tuple[Word, ...]

    @property
    def text(self) -> str:
        return "".join(word.text for word in self.words)

    @property
    def start(self) -> float:
        return self.words[0].start

    @property
    def end(self) -> float:
        return self.words[-1].end


@dataclass(frozen=True)
class Line:
    line_id: str
    pieces: tuple[Piece, ...]
    direction: Point  # unit vector along the baseline
    baseline: float  # distance of the baseline from the origin, across the direction
    height: float  # biggest visible font size on the line
    clip: tuple[float, float, float, float] | None
    locked_reason: str | None
    justified: bool = False

    @property
    def start(self) -> float:
        return self.pieces[0].start

    @property
    def end(self) -> float:
        return self.pieces[-1].end

    @property
    def text(self) -> str:
        return "".join(piece.text for piece in self.pieces)

    def point_at(self, along: float) -> Point:
        ux, uy = self.direction
        return (along * ux - self.baseline * uy, along * uy + self.baseline * ux)

    def corners(self, start: float | None = None, end: float | None = None) -> list[Point]:
        """Four page-space corners around the line, or around a wider stretch of its baseline."""
        ux, uy = self.direction
        above, below = self.height * 1.0, self.height * 0.4
        points = []
        for along in (self.start if start is None else start, self.end if end is None else end):
            x, y = self.point_at(along)
            points += [(x - uy * above, y + ux * above), (x + uy * below, y - ux * below)]
        return points


@dataclass(frozen=True)
class NewPiece:
    """What the owner typed. `old_index` is the piece it replaces, or whose style it copies."""

    text: str
    old_index: int
    font_id: str | None
    is_added: bool = False


@dataclass(frozen=True)
class PlacedGlyph:
    code: bytes
    x: float  # in ems from the token's start
    y: float
    font_width: float  # in ems


@dataclass
class Token:
    """A word or a space, placed along the baseline from the start of the line."""

    text: str
    is_space: bool
    start: float
    width: float
    glyphs: tuple[PlacedGlyph, ...]


@dataclass
class LaidPiece:
    style: Style
    font: FontFile | None  # None: redraw the old glyphs with the PDF's own font
    tokens: list[Token]
    old_index: int
    scale: float = 1.0  # of width when narrowed, of size when reduced
    in_place: bool = False  # nothing about this piece changes, so its drawing commands stay


@dataclass
class Layout:
    pieces: list[LaidPiece]
    start: float
    width: float
    fits: bool
    fit: Fit
    scale: float
    missing: list[str]
