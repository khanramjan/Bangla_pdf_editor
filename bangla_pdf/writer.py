"""Remove a line's old glyphs from the drawing commands and draw the new ones in their place."""

import io
from collections import defaultdict

import pikepdf
from fontTools import subset
from fontTools.ttLib import TTFont
from pikepdf import Array, Dictionary, Name, Operator, String

from .geometry import Matrix, invert, multiply
from .models import Fit, FontFile, Glyph, LaidPiece, Layout, Line, PlacedGlyph, Problem
from .reader import MarkedSpan, PageContent

_NOT_NEEDED_IN_PDF = ["GSUB", "GPOS", "GDEF", "BASE", "JSTF", "morx", "mort", "kern", "kerx", "feat", "DSIG", "name",
                      "post", "OS/2", "cmap", "hdmx", "VDMX", "LTSH", "gasp", "trak", "ankr", "prop", "opbd", "lcar"]


def _command(operands: list, operator: str) -> pikepdf.ContentStreamInstruction:
    return pikepdf.ContentStreamInstruction(operands, Operator(operator))


def _number(value: float) -> float:
    return round(value, 5) + 0.0


def _subset_font(font: FontFile, glyph_ids: set[int]) -> tuple[bytes, bool]:
    options = subset.Options()
    options.retain_gids = True  # the PDF refers to glyphs by number
    options.notdef_outline = True
    options.layout_features = []
    options.drop_tables = [*options.drop_tables, *(tag for tag in _NOT_NEEDED_IN_PDF if tag != "cmap")]
    with TTFont(font.path, fontNumber=font.face_index) as full:
        is_cff = "CFF " in full
        subsetter = subset.Subsetter(options)
        subsetter.populate(gids=sorted(glyph_ids | {0}))
        subsetter.subset(full)
        full.flavor = None
        output = io.BytesIO()
        full.save(output)
    return output.getvalue(), is_cff


def _to_unicode_map(texts: dict[int, str]) -> bytes:
    rows = [f"<{glyph_id:04X}> <{text.encode('utf-16-be').hex().upper()}>" for glyph_id, text in sorted(texts.items())]
    blocks = "\n".join(
        f"{len(rows[start:start + 100])} beginbfchar\n" + "\n".join(rows[start:start + 100]) + "\nendbfchar"
        for start in range(0, len(rows), 100))
    return ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
            f"1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n{blocks}\n"
            "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n").encode()


def _embed_font(pdf: pikepdf.Pdf, font: FontFile, glyphs: dict[int, float]) -> pikepdf.Object:
    data, is_cff = _subset_font(font, set(glyphs))
    with TTFont(font.path, fontNumber=font.face_index, lazy=True) as full:
        scale = 1000 / full["head"].unitsPerEm
        head, hhea = full["head"], full["hhea"]
        box = [round(value * scale) for value in (head.xMin, head.yMin, head.xMax, head.yMax)]
        ascent, descent = round(hhea.ascent * scale), round(hhea.descent * scale)
        order = full.getGlyphOrder()
        texts = {}
        for code_point, glyph_name in sorted((full.getBestCmap() or {}).items(), reverse=True):
            glyph_id = full.getGlyphID(glyph_name)
            if glyph_id in glyphs and glyph_id < len(order):
                texts[glyph_id] = chr(code_point)
        postscript = full["name"].getDebugName(6) or font.name
    base_name = Name("/AAAAAA+" + "".join(letter for letter in postscript if letter.isascii() and letter.isalnum()
                                          or letter == "-"))
    font_stream = pdf.make_stream(data)
    if is_cff:
        font_stream.Subtype = Name.OpenType
    else:
        font_stream.Length1 = len(data)
    descriptor = Dictionary(
        Type=Name.FontDescriptor, FontName=base_name, Flags=4, FontBBox=Array(box), ItalicAngle=0,
        Ascent=ascent, Descent=descent, CapHeight=ascent, StemV=80)
    descriptor["/FontFile3" if is_cff else "/FontFile2"] = font_stream
    widths = Array()
    for glyph_id, width in sorted(glyphs.items()):
        widths.extend([glyph_id, Array([_number(width * 1000)])])
    descendant = Dictionary(
        Type=Name.Font, Subtype=Name.CIDFontType0 if is_cff else Name.CIDFontType2, BaseFont=base_name,
        CIDSystemInfo=Dictionary(Registry=String("Adobe"), Ordering=String("Identity"), Supplement=0),
        FontDescriptor=pdf.make_indirect(descriptor), W=widths, DW=0)
    if not is_cff:
        descendant.CIDToGIDMap = Name.Identity
    return pdf.make_indirect(Dictionary(
        Type=Name.Font, Subtype=Name.Type0, BaseFont=base_name, Encoding=Name("/Identity-H"),
        DescendantFonts=Array([pdf.make_indirect(descendant)]), ToUnicode=pdf.make_stream(_to_unicode_map(texts))))


def _own_font_resources(page: pikepdf.Page) -> pikepdf.Object:
    """Resources can be shared between pages, so this page gets its own copy before a font is added."""
    resources = Dictionary(dict(page.resources.items()))
    resources.Font = Dictionary(dict(resources.get("/Font", Dictionary()).items()))
    page.obj.Resources = resources
    return page.obj.Resources.Font


def _blank_out(instructions: list, removed: list[Glyph], font_sizes: dict[int, float]) -> dict[int, list]:
    """Swap removed glyphs for empty moves of the same width, so nothing after them shifts."""
    by_command: dict[int, set[tuple[int, int]]] = defaultdict(set)
    details: dict[tuple[int, int, int], Glyph] = {}
    for glyph in removed:
        by_command[glyph.operator_index].add((glyph.element_index, glyph.code_index))
        details[(glyph.operator_index, glyph.element_index, glyph.code_index)] = glyph
    replacements: dict[int, list] = {}
    for index, gone in by_command.items():
        operator, operands = str(instructions[index].operator), instructions[index].operands
        shown = operands[-1]
        code_length = len(details[(index, *next(iter(gone)))].code)
        rebuilt = Array()
        for element_index, element in enumerate(shown if isinstance(shown, Array) else [shown]):
            if not isinstance(element, String):
                rebuilt.append(element)
                continue
            data, kept, move = bytes(element), b"", 0.0
            for code_index in range((len(data) + code_length - 1) // code_length):
                if (element_index, code_index) in gone:
                    if kept:
                        rebuilt.append(String(kept))
                        kept = b""
                    glyph = details[(index, element_index, code_index)]
                    move -= glyph.advance_in_text * 1000 / font_sizes[index]
                else:
                    if move:
                        rebuilt.append(_number(move))
                        move = 0.0
                    kept += data[code_index * code_length:(code_index + 1) * code_length]
            if move:
                rebuilt.append(_number(move))
            if kept:
                rebuilt.append(String(kept))
        before = []
        if operator == '"':
            before = [_command([operands[0]], "Tw"), _command([operands[1]], "Tc")]
        if operator in ("'", '"'):
            before.append(_command([], "T*"))
        replacements[index] = [*before, _command([rebuilt], "TJ")]
    return replacements


def _without_old_text(instruction: pikepdf.ContentStreamInstruction, resources: pikepdf.Object):
    """The same marked block, without the hidden copy of the old text."""
    tag, properties = instruction.operands[0], instruction.operands[1]
    if isinstance(properties, Name):
        properties = resources.Properties[str(properties)]
    kept = {key: value for key, value in properties.items() if key not in ("/ActualText", "/Alt", "/E")}
    return _command([tag, Dictionary(kept)], "BDC")


def _forget_in_structure(pdf: pikepdf.Pdf, page: pikepdf.Page, mcids: set[int]) -> None:
    """Tagged PDFs can keep another hidden copy of the text in their structure tree."""
    root = pdf.Root.get("/StructTreeRoot")
    if root is None or not mcids:
        return
    seen: set[tuple[int, int]] = set()
    stack = [(root, (), None)]
    while stack:
        element, parents, element_page = stack.pop()
        if element.is_indirect:
            if element.objgen in seen:
                continue
            seen.add(element.objgen)
        element_page = element.get("/Pg", element_page)
        children = element.get("/K")
        for child in children if isinstance(children, Array) else [] if children is None else [children]:
            if isinstance(child, Dictionary) and "/MCID" not in child:
                stack.append((child, (*parents, element), element_page))
                continue
            child_page = child.get("/Pg", element_page) if isinstance(child, Dictionary) else element_page
            mcid = int(child.MCID) if isinstance(child, Dictionary) else int(child)
            if mcid in mcids and child_page is not None and child_page.objgen == page.obj.objgen:
                for holder in (*parents, element):
                    for key in ("/ActualText", "/Alt", "/E"):
                        if key in holder:
                            del holder[key]


def _show_glyphs(glyphs: list[PlacedGlyph]) -> Array:
    """One TJ list; numbers move the pen where a glyph does not start at the end of the one before."""
    shown, codes, pen = Array(), b"", glyphs[0].x
    for glyph in glyphs:
        move = glyph.x - pen
        if abs(move) > 1e-5:
            if codes:
                shown.append(String(codes))
                codes = b""
            shown.append(_number(-move * 1000))
        codes += glyph.code
        pen = glyph.x + glyph.font_width
    shown.append(String(codes))
    return shown


def _draw_piece(piece: LaidPiece, layout: Layout, line: Line, resource: str, to_local: Matrix) -> list:
    style = piece.style
    size = style.size * (layout.scale if layout.fit is Fit.REDUCE else 1.0)
    stretch = style.horizontal_scale * (layout.scale if layout.fit is Fit.NARROW else 1.0)
    has_fill = any(str(command.operator) in ("g", "rg", "k", "cs", "sc", "scn") for command in style.color_commands)
    commands = [
        _command([], "q"), *([] if has_fill else [_command([0], "g")]), *style.color_commands, _command([], "BT"),
        _command([Name(resource), _number(size)], "Tf"), _command([0], "Tc"), _command([0], "Tw"),
        _command([_number(stretch * 100)], "Tz"), _command([_number(style.rise)], "Ts"),
        _command([style.render_mode], "Tr"),
    ]
    a, b, c, d = style.matrix[:4]
    for token in piece.tokens:
        if not token.glyphs:
            continue
        commands.append(_command([Name.Span, Dictionary(
            ActualText=String(token.text))], "BDC"))
        x, y = line.point_at(layout.start + token.start)
        rows: list[list[PlacedGlyph]] = []
        for glyph in token.glyphs:
            if rows and abs(rows[-1][0].y - glyph.y) < 1e-6:
                rows[-1].append(glyph)
            else:
                rows.append([glyph])
        for row in rows:
            across, up = row[0].x * size * stretch, row[0].y * size
            placed = (a, b, c, d, x + across * a + up * c, y + across * b + up * d)
            commands.append(_command([_number(value) for value in multiply(placed, to_local)], "Tm"))
            commands.append(_command([_show_glyphs(row)], "TJ"))
        commands.append(_command([], "EMC"))
    return [*commands, _command([], "ET"), _command([], "Q")]


def replace_line(pdf: pikepdf.Pdf, page_index: int, content: PageContent, line: Line, layout: Layout) -> None:
    if line.locked_reason:
        raise Problem(line.locked_reason)
    page = pdf.pages[page_index]
    resources = page.resources
    staying = {piece.old_index for piece in layout.pieces if piece.in_place}
    changing = [piece for index, piece in enumerate(line.pieces) if index not in staying]
    removed = [glyph for piece in changing for word in piece.words for glyph in word.glyphs]
    if not removed:
        return
    # A space can be drawn in another font than its piece, so each command's own size is looked up.
    font_sizes = _sizes_at(content, {glyph.operator_index for glyph in removed})
    replacements = _blank_out(content.instructions, removed, font_sizes)

    spans: dict[int, MarkedSpan] = {}
    for index in replacements:
        for span in content.spans_at[index]:
            spans[span.operator_index] = span
    for index, span in spans.items():
        if span.actual_text is not None:
            replacements[index] = [_without_old_text(content.instructions[index], resources)]
    _forget_in_structure(pdf, page, {span.mcid for span in spans.values() if span.mcid is not None})

    first = min(glyph.operator_index for glyph in removed)
    if first not in content.end_text_after:
        raise Problem("This part of the PDF is not built correctly, so the line cannot be edited.")
    insert_after = content.end_text_after[first]
    to_local = invert(content.ctm_at[first])

    drawing = [piece for piece in layout.pieces if not piece.in_place]
    new_fonts: dict[FontFile, dict[int, float]] = defaultdict(dict)
    for piece in drawing:
        if piece.font:
            for token in piece.tokens:
                for glyph in token.glyphs:
                    new_fonts[piece.font][int.from_bytes(glyph.code)] = glyph.font_width
    font_names: dict[FontFile, str] = {}
    if new_fonts:
        entries = _own_font_resources(page)
        for font, glyphs in new_fonts.items():
            number = 1
            while f"/BPE{number}" in entries:
                number += 1
            font_names[font] = f"/BPE{number}"
            entries[font_names[font]] = _embed_font(pdf, font, glyphs)

    drawn = [command for piece in drawing for command in _draw_piece(
        piece, layout, line, font_names[piece.font] if piece.font else piece.style.font_resource, to_local)]
    commands = []
    for index, instruction in enumerate(content.instructions):
        commands += replacements.get(index, [instruction])
        if index == insert_after:
            commands += drawn
    page.obj.Contents = pdf.make_stream(pikepdf.unparse_content_stream(commands))


def _sizes_at(content: PageContent, wanted: set[int]) -> dict[int, float]:
    sizes, stack, size = {}, [], 1.0
    for index, instruction in enumerate(content.instructions):
        operator = str(instruction.operator)
        if operator == "q":
            stack.append(size)
        elif operator == "Q" and stack:
            size = stack.pop()
        elif operator == "Tf":
            size = float(instruction.operands[1])
        elif index in wanted:
            sizes[index] = size
    return sizes
