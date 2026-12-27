"""Walk a page's drawing commands and group the drawn glyphs into lines a person would see."""


import re
from dataclasses import dataclass, field, replace

import pikepdf

from .bijoy import to_unicode
from .geometry import IDENTITY, Matrix, intersect, multiply, transform, x_scale, y_scale
from .models import Glyph, Line, Piece, Style, Word
from .pdf_fonts import PdfFont

SHOW_TEXT = {"Tj", "TJ", "'", '"'}
_COLOR_SPACES = {"cs": "fill", "g": "fill", "rg": "fill", "k": "fill",
                 "CS": "stroke", "G": "stroke", "RG": "stroke", "K": "stroke"}
_COLOR_VALUES = {"sc": "fill", "scn": "fill", "SC": "stroke", "SCN": "stroke"}
_PATH_PAINTING = {"n", "f", "F", "f*", "S", "s", "B", "B*", "b", "b*"}
_BANGLA = re.compile("[\u0980-\u09ff]")
_SEEN_CLUSTER = re.compile("([\u09bf\u09c7\u09c8])([\u0995-\u09b9\u09ce]\u09bc?(?:\u09cd[\u0995-\u09b9]\u09bc?)*)([\u09be\u09d7]?)")
_MAX_FORM_DEPTH = 5

BASELINE_TOLERANCE = 0.3  # of the font size
MAX_GAP = 2.0  # of the font size; anything wider starts another line, such as the next column
SPACE_GAP = 0.18  # of the font size; a gap this wide with no space glyph is still a space

LOCKED_FORM = "This text sits inside a reusable block, so it cannot be edited here."
LOCKED_SCAN = "This is hidden text over a scanned picture, so it cannot be edited here."
LOCKED_VERTICAL = "This text is stretched or drawn in a way the editor cannot copy."


@dataclass
class _State:
    ctm: Matrix = IDENTITY
    font_resource: str = ""
    font: PdfFont | None = None
    size: float = 0.0
    char_spacing: float = 0.0
    word_spacing: float = 0.0
    horizontal_scale: float = 1.0
    leading: float = 0.0
    rise: float = 0.0
    render_mode: int = 0
    colors: dict = field(default_factory=dict)
    clip: tuple | None = None


@dataclass
class MarkedSpan:
    span_id: int
    operator_index: int
    actual_text: str | None
    mcid: int | None


@dataclass
class _DrawnGlyph:
    glyph: Glyph
    style: Style
    direction: tuple[float, float]
    start: float
    baseline: float
    clip: tuple | None
    locked_reason: str | None

    @property
    def end(self) -> float:
        return self.start + self.glyph.advance


@dataclass
class PageContent:
    instructions: list
    lines: list[Line]
    ctm_at: dict[int, Matrix]  # page matrix at each text-showing command
    end_text_after: dict[int, int]  # text-showing command -> the ET that closes it
    spans_at: dict[int, tuple[MarkedSpan, ...]]


class _Walker:
    def __init__(self) -> None:
        self.glyphs: list[_DrawnGlyph] = []
        self.ctm_at: dict[int, Matrix] = {}
        self.end_text_after: dict[int, int] = {}
        self.spans_at: dict[int, tuple[MarkedSpan, ...]] = {}
        self._fonts: dict[tuple, PdfFont] = {}
        self._next_span_id = 0
        self._spans_already_read: set[int] = set()

    def walk(self, instructions: list, resources: pikepdf.Object, state: _State, form_depth: int) -> None:
        stack: list[_State] = []
        text_matrix = line_matrix = IDENTITY
        spans: list[MarkedSpan] = []
        open_text: list[int] = []
        path: list[tuple] = []
        clip_pending = False
        for index, instruction in enumerate(instructions):
            operator, operands = str(instruction.operator), instruction.operands
            if operator == "q":
                stack.append(replace(state, colors=dict(state.colors)))
            elif operator == "Q":
                state = stack.pop() if stack else state
            elif operator == "cm":
                state.ctm = multiply(_numbers(operands), state.ctm)
            elif operator == "BT":
                text_matrix = line_matrix = IDENTITY
            elif operator == "ET":
                for shown in open_text:
                    self.end_text_after[shown] = index
                open_text = []
            elif operator == "Tf":
                state.font_resource, state.size = str(operands[0]), float(operands[1])
                state.font = self._font(resources, state.font_resource)
            elif operator == "Tc":
                state.char_spacing = float(operands[0])
            elif operator == "Tw":
                state.word_spacing = float(operands[0])
            elif operator == "Tz":
                state.horizontal_scale = float(operands[0]) / 100
            elif operator == "TL":
                state.leading = float(operands[0])
            elif operator == "Ts":
                state.rise = float(operands[0])
            elif operator == "Tr":
                state.render_mode = int(operands[0])
            elif operator == "Tm":
                text_matrix = line_matrix = _numbers(operands)
            elif operator in ("Td", "TD"):
                x, y = float(operands[0]), float(operands[1])
                if operator == "TD":
                    state.leading = -y
                text_matrix = line_matrix = multiply((1, 0, 0, 1, x, y), line_matrix)
            elif operator == "T*":
                text_matrix = line_matrix = multiply((1, 0, 0, 1, 0, -state.leading), line_matrix)
            elif operator in SHOW_TEXT:
                if operator == '"':
                    state.word_spacing, state.char_spacing = float(operands[0]), float(operands[1])
                if operator in ("'", '"'):
                    text_matrix = line_matrix = multiply((1, 0, 0, 1, 0, -state.leading), line_matrix)
                if form_depth == 0:
                    open_text.append(index)
                    self.ctm_at[index] = state.ctm
                    self.spans_at[index] = tuple(spans)
                text_matrix = self._show(index, operands[-1], state, text_matrix, spans, form_depth)
            elif operator in _COLOR_SPACES:
                kind = _COLOR_SPACES[operator]
                state.colors[kind] = (instruction,)
            elif operator in _COLOR_VALUES:
                kind = _COLOR_VALUES[operator]
                space = tuple(item for item in state.colors.get(kind, ()) if str(item.operator) in ("cs", "CS"))
                state.colors[kind] = space + (instruction,)
            elif operator == "w":
                state.colors["width"] = (instruction,)
            elif operator == "re":
                x, y, width, height = (float(value) for value in operands)
                corners = [transform(point, state.ctm) for point in
                           ((x, y), (x + width, y), (x, y + height), (x + width, y + height))]
                path.append((min(p[0] for p in corners), min(p[1] for p in corners),
                             max(p[0] for p in corners), max(p[1] for p in corners)))
            elif operator in ("m", "l", "c", "v", "y"):
                path.append(())  # not a plain rectangle, so its clip is not tracked
            elif operator in ("W", "W*"):
                clip_pending = True
            elif operator in _PATH_PAINTING:
                if clip_pending and len(path) == 1 and path[0]:
                    state.clip = intersect(state.clip, path[0]) if state.clip else path[0]
                path, clip_pending = [], False
            elif operator in ("BDC", "BMC"):
                spans.append(self._open_span(index, operands, resources))
            elif operator == "EMC" and spans:
                spans.pop()
            elif operator == "Do" and form_depth < _MAX_FORM_DEPTH:
                self._walk_form(str(operands[0]), resources, state, form_depth)

    def _walk_form(self, name: str, resources: pikepdf.Object, state: _State, form_depth: int) -> None:
        form = _lookup(resources, "/XObject", name)
        if not isinstance(form, pikepdf.Stream) or str(form.get("/Subtype", "")) != "/Form":
            return
        inner = replace(state, colors=dict(state.colors))
        inner.ctm = multiply(_numbers(form.get("/Matrix", IDENTITY)), state.ctm)
        self.walk(list(pikepdf.parse_content_stream(form)), form.get("/Resources", resources), inner, form_depth + 1)

    def _font(self, resources: pikepdf.Object, name: str) -> PdfFont | None:
        font = _lookup(resources, "/Font", name)
        if font is None:
            return None
        key = font.objgen if font.is_indirect else (name, id(resources))
        if key not in self._fonts:
            self._fonts[key] = PdfFont(font)
        return self._fonts[key]

    def _open_span(self, index: int, operands: list, resources: pikepdf.Object) -> MarkedSpan:
        self._next_span_id += 1
        properties = operands[1] if len(operands) > 1 else None
        if isinstance(properties, pikepdf.Name):
            properties = _lookup(resources, "/Properties", str(properties))
        actual_text = mcid = None
        if isinstance(properties, pikepdf.Dictionary):
            actual_text = str(properties.ActualText) if "/ActualText" in properties else None
            mcid = int(properties.MCID) if "/MCID" in properties else None
        return MarkedSpan(self._next_span_id, index, actual_text, mcid)

    def _show(self, index: int, shown: pikepdf.Object, state: _State, text_matrix: Matrix,
              spans: list[MarkedSpan], form_depth: int) -> Matrix:
        font = state.font
        if font is None or not state.size:
            return text_matrix
        actual = next((span for span in reversed(spans) if span.actual_text is not None), None)
        for element_index, element in enumerate(shown if isinstance(shown, pikepdf.Array) else [shown]):
            if not isinstance(element, pikepdf.String):
                move = -float(element) / 1000 * state.size * state.horizontal_scale
                text_matrix = multiply((1, 0, 0, 1, move, 0), text_matrix)
                continue
            for code_index, code in enumerate(font.split_codes(bytes(element))):
                advance = font.width(code) * state.size + state.char_spacing
                if len(code) == 1 and code == b" ":
                    advance += state.word_spacing
                text = font.text(code)
                if actual is not None:
                    text = "" if actual.span_id in self._spans_already_read else actual.actual_text
                    self._spans_already_read.add(actual.span_id)
                matrix = multiply(text_matrix, state.ctm)
                self._add_glyph(Glyph(
                    index, element_index, code_index, code, text, (matrix[4], matrix[5]),
                    advance * state.horizontal_scale * x_scale(matrix), advance, font.width(code),
                    actual.span_id if actual else None,
                ), state, matrix, form_depth)
                text_matrix = multiply((1, 0, 0, 1, advance * state.horizontal_scale, 0), text_matrix)
        return text_matrix

    def _add_glyph(self, glyph: Glyph, state: _State, matrix: Matrix, form_depth: int) -> None:
        length = x_scale(matrix)
        if not length or not y_scale(matrix):
            return
        ux, uy = matrix[0] / length, matrix[1] / length
        x, y = glyph.origin
        font = state.font
        locked = font.locked_reason
        if form_depth:
            locked = LOCKED_FORM
        elif state.render_mode == 3:
            locked = LOCKED_SCAN
        elif state.render_mode > 3 or state.size < 0 or state.horizontal_scale <= 0:
            locked = LOCKED_VERTICAL
        commands = tuple(command for kind in ("fill", "stroke", "width") for command in state.colors.get(kind, ()))
        style = Style(
            font.name, state.font_resource, font.is_bijoy, state.size, state.char_spacing, state.word_spacing,
            state.horizontal_scale, state.rise, state.render_mode,
            tuple(round(value, 6) for value in matrix[:4]) + (0.0, 0.0), commands,
        )
        self.glyphs.append(_DrawnGlyph(glyph, style, (ux, uy), x * ux + y * uy, y * ux - x * uy, state.clip, locked))


def _numbers(values) -> Matrix:
    return tuple(float(value) for value in values)


def _lookup(resources: pikepdf.Object, group: str, name: str) -> pikepdf.Object | None:
    entries = resources.get(group) if isinstance(resources, pikepdf.Dictionary) else None
    return entries.get(name) if isinstance(entries, pikepdf.Dictionary) else None


def visible_size(style: Style) -> float:
    return style.size * y_scale(style.matrix)


def em_width(style: Style) -> float:
    """Page units covered by one em along the baseline."""
    return style.size * style.horizontal_scale * x_scale(style.matrix)


def _same_line(first: _DrawnGlyph, second: _DrawnGlyph) -> bool:
    size = max(visible_size(first.style), visible_size(second.style))
    turned = first.direction[0] * second.direction[1] - first.direction[1] * second.direction[0]
    facing = first.direction[0] * second.direction[0] + first.direction[1] * second.direction[1]
    return (abs(turned) < 0.01 and facing > 0 and abs(first.baseline - second.baseline) <= BASELINE_TOLERANCE * size
            and (first.locked_reason is None) == (second.locked_reason is None))


def _runs(glyphs: list[_DrawnGlyph]) -> list[list[_DrawnGlyph]]:
    """Glyphs drawn one after the other along one baseline. Drawing order is kept, so marks stay by their letter."""
    runs: list[list[_DrawnGlyph]] = []
    run_end = 0.0
    for glyph in glyphs:
        size = visible_size(glyph.style)
        if runs and _same_line(runs[-1][0], glyph) and -1.5 * size <= glyph.start - run_end <= MAX_GAP * size:
            runs[-1].append(glyph)
            run_end = max(run_end, glyph.end)
        else:
            runs.append([glyph])
            run_end = glyph.end
    return runs


def _join_runs(runs: list[list[_DrawnGlyph]]) -> list[list[_DrawnGlyph]]:
    joined: list[list[_DrawnGlyph]] = []
    for run in sorted(runs, key=lambda item: min(glyph.start for glyph in item)):
        start = min(glyph.start for glyph in run)
        size = max(visible_size(glyph.style) for glyph in run)
        for line in joined:
            gap = start - max(glyph.end for glyph in line)
            if _same_line(line[0], run[0]) and -0.5 * size <= gap <= MAX_GAP * size:
                line.extend(run)
                break
        else:
            joined.append(list(run))
    return joined


def _is_space(glyph: _DrawnGlyph) -> bool:
    return bool(glyph.glyph.text) and not glyph.glyph.text.strip()


def _style_key(style: Style) -> tuple:
    commands = tuple((str(command.operator), tuple(str(value) for value in command.operands))
                     for command in style.color_commands)
    return (style.font_name, round(visible_size(style), 1), round(em_width(style), 1), round(style.rise, 1),
            style.render_mode, commands)


def _word_text(glyphs: list[_DrawnGlyph]) -> str:
    text = "".join(glyph.glyph.text for glyph in glyphs)
    if _BANGLA.search(text):
        if any(glyph.glyph.span_id for glyph in glyphs) or text[0] not in "িেৈ":
            return text
        # The file lists signs in the order they are seen, so put them back behind their letters.
        return _SEEN_CLUSTER.sub(_after_letter, text)
    return to_unicode(text) if glyphs[0].style.is_bijoy else text


def _after_letter(match: re.Match) -> str:
    sign, body, after = match.groups()
    if sign == "ে" and after:
        return body + {"া": "ো", "ৗ": "ৌ"}[after]
    return body + sign + after


def _words(glyphs: list[_DrawnGlyph]) -> tuple[Word, ...]:
    words: list[Word] = []
    group: list[_DrawnGlyph] = []

    def close_group() -> None:
        if group:
            is_space = _is_space(group[0])
            words.append(Word(
                " " * len(group) if is_space else _word_text(group), is_space, min(item.start for item in group),
                max(item.end for item in group), tuple(item.glyph for item in group),
            ))
            group.clear()

    for glyph in glyphs:
        if group:
            end = max(item.end for item in group)
            same_span = glyph.glyph.span_id is not None and glyph.glyph.span_id == group[-1].glyph.span_id
            gap_is_space = glyph.start - end > SPACE_GAP * visible_size(glyph.style) and not same_span
            if _is_space(glyph) != _is_space(group[0]):
                close_group()
            elif gap_is_space and not _is_space(glyph):
                close_group()
                words.append(Word(" ", True, end, glyph.start, ()))
        group.append(glyph)
    close_group()
    return tuple(words)


def _pieces(glyphs: list[_DrawnGlyph]) -> tuple[Piece, ...]:
    groups: list[list[_DrawnGlyph]] = []
    for glyph in glyphs:
        # Programs often draw the space between two Bangla words in another font. It belongs to the word before it.
        if groups and (_is_space(glyph) or _style_key(glyph.style) == _style_key(groups[-1][0].style)):
            groups[-1].append(glyph)
        else:
            groups.append([glyph])
    return tuple(Piece(group[0].style, _words(group)) for group in groups)


def _trim(glyphs: list[_DrawnGlyph]) -> list[_DrawnGlyph]:
    first = next((i for i, glyph in enumerate(glyphs) if not _is_space(glyph)), len(glyphs))
    last = next((i for i in range(len(glyphs), 0, -1) if not _is_space(glyphs[i - 1])), 0)
    return glyphs[first:last]


def _reading_order(glyphs: list[_DrawnGlyph]) -> tuple:
    """Top to bottom, then left to right. An edited line is drawn last, so drawing order would misplace it."""
    first = glyphs[0]
    return (round(first.direction[0], 2), round(first.direction[1], 2), -round(first.baseline), first.start)


def _build_line(glyphs: list[_DrawnGlyph], number: int) -> Line:
    clip = None
    for glyph in glyphs:
        if glyph.clip:
            clip = intersect(clip, glyph.clip) if clip else glyph.clip
    locked = next((glyph.locked_reason for glyph in glyphs if glyph.locked_reason), None)
    return Line(f"line-{number}", _pieces(glyphs), glyphs[0].direction, glyphs[0].baseline,
                max(visible_size(glyph.style) for glyph in glyphs), clip, locked)


def _is_justified(line: Line, lines: list[Line]) -> bool:
    for other in lines:
        if other is line or abs(other.direction[0] - line.direction[0]) > 0.01:
            continue
        near = 0 < abs(other.baseline - line.baseline) < 2.5 * line.height
        if near and abs(other.start - line.start) < 1 and abs(other.end - line.end) < 1:
            return True
    return False


def read_page(pdf: pikepdf.Pdf, page_index: int) -> PageContent:
    page = pdf.pages[page_index]
    instructions = list(pikepdf.parse_content_stream(page))
    walker = _Walker()
    walker.walk(instructions, page.resources, _State(), 0)
    groups = [_trim(group) for group in _join_runs(_runs(walker.glyphs))]
    groups = sorted((group for group in groups if group), key=_reading_order)
    lines = [_build_line(group, number) for number, group in enumerate(groups)]
    lines = [replace(line, justified=_is_justified(line, lines)) for line in lines]
    return PageContent(instructions, lines, walker.ctm_at, walker.end_text_after, walker.spans_at)
