"""PDF work that runs in the child process. Everything passed in and out is plain data."""

import base64
import io
import time

import pikepdf
import pymupdf

from . import guard
from .fonts import match_font
from .layout import lay_out, room_for
from .models import Align, Fit, FontFile, FontKind, Line, Match, NewPiece, Piece, Problem
from .pdf_fonts import PdfFont
from .reader import PageContent, read_page, visible_size
from .writer import replace_line

OPEN_CHECK_SECONDS = 10
PREVIEW_DPI = 200
_MAX_PICTURE_PIXELS = 40_000_000


def _page(pdf: pikepdf.Pdf, page_index: int) -> PageContent:
    if not 0 <= page_index < len(pdf.pages):
        raise Problem("There is no such page.")
    return read_page(pdf, page_index)


def open_document(data: bytes) -> list[dict]:
    pdf = guard.open_pdf(data)
    started, has_text = time.monotonic(), False
    for page_index in range(len(pdf.pages)):
        # Stop scanning for editable text once the initial check reaches its time limit.
        if time.monotonic() - started > OPEN_CHECK_SECONDS:
            has_text = True
            break
        lines = _page(pdf, page_index).lines
        has_text = has_text or any(line.locked_reason is None for line in lines)
    if not has_text:
        raise Problem("No text that can be edited was found. This looks like a scan or a picture.")
    with pymupdf.open(stream=data, filetype="pdf") as document:
        return [{"width": page.rect.width, "height": page.rect.height} for page in document]


def _picture(data: bytes, page_index: int, dpi: int, corners: list | None = None) -> bytes:
    with pymupdf.open(stream=data, filetype="pdf") as document:
        page = document[page_index]
        area = page.rect
        if corners:
            to_picture = page.transformation_matrix * page.rotation_matrix
            points = [pymupdf.Point(corner) * to_picture for corner in corners]
            area = pymupdf.Rect(min(p.x for p in points), min(p.y for p in points),
                                max(p.x for p in points), max(p.y for p in points)) & page.rect
        while area.width * area.height * (dpi / 72) ** 2 > _MAX_PICTURE_PIXELS and dpi > 36:
            dpi //= 2
        return page.get_pixmap(dpi=dpi, clip=area).tobytes("png")


def page_picture(data: bytes, page_index: int, dpi: int) -> bytes:
    return _picture(data, page_index, dpi)


def _color(piece: Piece) -> str | None:
    for command in reversed(piece.style.color_commands):
        operator, values = str(command.operator), [value for value in command.operands]
        if operator in ("rg", "sc", "scn") and len(values) == 3:
            return "#" + "".join(f"{round(max(0, min(1, float(value))) * 255):02x}" for value in values)
        if operator == "g" or (operator in ("sc", "scn") and len(values) == 1 and not isinstance(values[0], pikepdf.Name)):
            return "#" + f"{round(max(0, min(1, float(values[0]))) * 255):02x}" * 3
    return None


def _piece_font(pdf: pikepdf.Pdf, page_index: int, piece: Piece) -> PdfFont:
    return PdfFont(pdf.pages[page_index].resources.Font[piece.style.font_resource])


def _describe_line(line: Line, matches: dict[str, tuple[Match, FontFile | None]], to_picture, page_rect) -> dict:
    points = [pymupdf.Point(corner) * to_picture for corner in line.corners()]
    left, top = min(p.x for p in points), min(p.y for p in points)
    pieces = []
    for piece in line.pieces:
        match, font = matches.get(piece.style.font_resource, (Match.MISSING, None))
        pieces.append({
            "text": piece.text, "font": piece.style.font_name or "Unknown font", "bijoy": piece.style.is_bijoy,
            "size": round(visible_size(piece.style), 1), "color": _color(piece), "match": match,
            "fontId": font.font_id if font else None, "fontFile": font.name if font else None,
        })
    return {
        "id": line.line_id, "text": line.text, "locked": line.locked_reason, "justified": line.justified,
        "box": {"left": left / page_rect.width, "top": top / page_rect.height,
                "width": (max(p.x for p in points) - left) / page_rect.width,
                "height": (max(p.y for p in points) - top) / page_rect.height},
        "pieces": pieces,
    }


def page_lines(data: bytes, page_index: int, fonts: list[FontFile]) -> list[dict]:
    pdf = guard.open_pdf(data)
    content = _page(pdf, page_index)
    matches: dict[str, tuple[Match, FontFile | None]] = {}
    for line in content.lines:
        for piece in line.pieces if line.locked_reason is None else ():
            if piece.style.font_resource not in matches:
                matches[piece.style.font_resource] = match_font(_piece_font(pdf, page_index, piece), fonts)
    with pymupdf.open(stream=data, filetype="pdf") as document:
        page = document[page_index]
        to_picture = page.transformation_matrix * page.rotation_matrix
        return [_describe_line(line, matches, to_picture, page.rect) for line in content.lines]


def _message(line: Line, layout, new_pieces: list[NewPiece], fonts: dict[str, FontFile]) -> str | None:
    if layout.missing:
        letters = " ".join(layout.missing)
        used = [fonts[piece.font_id] for piece in new_pieces if piece.font_id in fonts]
        if any(font.kind is FontKind.BIJOY for font in used):
            return (f"The font has no shape for: {letters}. English letters need their own part with an English font. "
                    "Use “Add a part”.")
        return f"The font has no shape for: {letters}"
    if not layout.fits:
        if layout.fit is Fit.NARROW:
            return "Still too long, even 5% narrower. Use a smaller size or shorten the text."
        if layout.fit is Fit.REDUCE:
            return "Still too long, even at half the size. Please shorten the text."
        return "This text is too long for the line. Choose narrower, smaller size, or shorten it."
    if layout.scale < 1:
        percent = max(1, round((1 - layout.scale) * 100))
        if layout.fit is Fit.REDUCE:
            return f"Size is now {line.height * layout.scale:.1f} pt instead of {line.height:.1f} pt."
        return f"Letters are {percent}% narrower."
    return None


def edit_line(data: bytes, page_index: int, line_id: str, expected_text: str, new_pieces: list[NewPiece],
              align: Align, fit: Fit, fonts: dict[str, FontFile], keep: bool) -> dict:
    """Build the edited page. With `keep`, return the new file; otherwise return before and after pictures."""
    pdf = guard.open_pdf(data)
    content = _page(pdf, page_index)
    line = next((line for line in content.lines if line.line_id == line_id), None)
    if line is None or line.text != expected_text:
        raise Problem("This line has changed. Please click it again.")
    if line.locked_reason:
        raise Problem(line.locked_reason)
    page_box = tuple(float(value) for value in pdf.pages[page_index].cropbox)
    room = room_for(line, content.lines, page_box)
    layout = lay_out(line, new_pieces, fonts, align, fit, room)
    message = _message(line, layout, new_pieces, fonts)
    may_apply = layout.fits and not layout.missing
    if keep and not may_apply:
        raise Problem(message)
    corners = line.corners(min(line.start, layout.start) - line.height,
                           max(line.end, layout.start + layout.width) + line.height)
    replace_line(pdf, page_index, content, line, layout)
    output = io.BytesIO()
    pdf.save(output)
    edited = output.getvalue()
    if keep:
        return {"data": edited}
    return {
        "mayApply": may_apply, "fits": layout.fits, "empty": not layout.pieces, "message": message,
        "before": base64.b64encode(_picture(data, page_index, PREVIEW_DPI, corners)).decode(),
        "after": base64.b64encode(_picture(edited, page_index, PREVIEW_DPI, corners)).decode(),
    }
