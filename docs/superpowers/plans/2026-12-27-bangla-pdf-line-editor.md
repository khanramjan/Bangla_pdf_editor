# Bangla PDF Line Editor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local browser app that replaces one line of Bangla text in a typed PDF, keeping its font, size, colour and position.

**Architecture:** Our own walker reads the page's drawing commands with pikepdf and records which command drew each glyph, so a clicked line maps exactly to the commands to remove. New text is converted (Bijoy fonts) or shaped with HarfBuzz (Unicode fonts) and drawn from the owner's full font file. PyMuPDF only turns pages into pictures. A Starlette server on 127.0.0.1 serves one plain page; PDF work runs in a child process.

**Tech Stack:** Python 3.13, uv, pikepdf, uharfbuzz, fonttools, pymupdf, starlette, uvicorn, pytest; plain HTML, CSS and JavaScript.

**Spec:** docs/superpowers/specs/2026-12-27-bangla-pdf-line-editor-design.md

## Global Constraints

- Only the seven approved packages. Anything more needs the owner's yes.
- Font files and PDFs never enter git (`.gitignore` covers both). Added fonts live in `fonts/`.
- Server binds to 127.0.0.1 only. No network calls from the app or the page.
- The original PDF is never written to. Default save name: `<name>-edited.pdf`.
- Never swap a font, shrink text or drop a letter without saying so.
- Narrowing is at most 5% (`Tz` not below 95% of the old value).
- Not for ID cards, certificates or other issued records: no test file, tuning or sample may be one.
- Limits: PDF 50 MB, 500 pages; font 20 MB; each PDF job 20 seconds.
- SutonnyMJ and Nikosh tests skip with the reason "font file not added"; a skip is reported as not run.
- Full names in code, no swallowed errors, comments say why. `gitleaks git --pre-commit --staged` before each commit.
- The whole test run stays under one minute; independent test files run side by side.

## Review Focus

- The same line edited twice: the second edit must start from the new text, with nothing left of the first. (Task 6)
- One visual line drawn as many small commands, one per glyph, as Word does: it must be one clickable line, and its
  neighbours must not move when it is removed. (Tasks 2 and 6)
- Text inside a reusable block (form XObject) or a Type 3 font: shown as "cannot be edited here", never half-edited. (Task 2)
- Pasted text with line breaks, tabs, zero-width characters or control codes: breaks and tabs become spaces, ZWJ and
  ZWNJ are kept, other control codes are refused by name. (Task 5)
- New text left empty: the line is removed only after the owner confirms. (Task 8)

## Files

    bangla_pdf/models.py      shared data classes
    bangla_pdf/reader.py      drawing commands -> glyphs -> lines
    bangla_pdf/fonts.py       font library, font kind, match label
    bangla_pdf/bijoy.py       Unicode <-> Bijoy
    bangla_pdf/shaper.py      text + font -> positioned glyphs, fitting
    bangla_pdf/writer.py      remove old glyphs, draw new ones
    bangla_pdf/guard.py       refuse files the app must not or cannot edit
    bangla_pdf/worker.py      child process with a time limit
    bangla_pdf/session.py     open file, undo, save
    bangla_pdf/server.py      routes, token and Host check
    bangla_pdf/static/        index.html, app.js, style.css
    tests/make_pdfs.py        builds all test PDFs and the test Bijoy font

---

### Task 1: Throwaway match test (gate)

**Files:** scratchpad only; nothing is kept. **Needs:** Nikosh, SutonnyMJ and one ordinary PDF from the owner.

- [ ] **Step 1:** List the PDF's fonts, how each is embedded, and the program that made it.
- [ ] **Step 2:** For one Nikosh line and one SutonnyMJ line, compare the embedded glyph outlines with the owner's files.
- [ ] **Step 3:** Redraw each line with the same text and compare 300 dpi pictures. Pass: no pixel differs by more than
  32 of 255 except along glyph edges.
- [ ] **Step 4:** Show the owner before and after pictures. If either font fails, stop and revise the design.

If the files have not arrived, do Tasks 2 to 5 first. Task 6 does not start until this gate passes.

### Task 2: Read lines from the drawing commands

**Files:** Create `bangla_pdf/__init__.py`, `bangla_pdf/models.py`, `bangla_pdf/reader.py`, `tests/make_pdfs.py`, `tests/test_reader.py`

**Interfaces (Produces):**

```python
@dataclass(frozen=True)
class GlyphRef:      # one glyph and the command that drew it
    operator_index: int; element_index: int; code_index: int
    code: int; text: str; origin: tuple[float, float]; advance: float
@dataclass(frozen=True)
class Piece:         # neighbouring glyphs with one style
    font_name: str; font_resource: str; size: float; text: str; glyphs: tuple[GlyphRef, ...]
    color_operators: tuple[tuple[str, tuple], ...]   # original colour commands, copied as they are
    char_spacing: float; word_spacing: float; horizontal_scale: float; rise: float; render_mode: int
    matrix: tuple[float, float, float, float, float, float]
@dataclass(frozen=True)
class Line:
    line_id: str; page_index: int; pieces: tuple[Piece, ...]
    box: tuple[float, float, float, float]; justified: bool; locked_reason: str | None

def read_lines(pdf: pikepdf.Pdf, page_index: int) -> list[Line]
```

- `font_name` has the subset prefix removed (`ABCDEF+Nikosh` becomes `Nikosh`). `/ActualText` wins over the font's own
  text map when both exist.
- One line = same baseline and direction (within 0.2 of the size), gaps under 2 sizes. `justified` = both edges match
  a neighbouring line within 1 pt while word gaps differ.

- [ ] **Step 1:** Write failing tests: `test_one_line_drawn_glyph_by_glyph_is_one_line`, `test_two_columns_are_two_lines`,
  `test_mixed_fonts_make_two_pieces`, `test_color_size_and_spacing_are_read`, `test_rotated_page_box`,
  `test_quote_operators_are_read` (`'` and `"`), `test_form_xobject_text_is_locked`, `test_type3_text_is_locked`.
- [ ] **Step 2:** Run `uv run pytest tests/test_reader.py -q`; expect import failures.
- [ ] **Step 3:** Implement. Track `q Q cm BT ET Tf Tm Td TD T* Tc Tw Tz TL Ts Tr`, the colour commands and `BDC/EMC`.
- [ ] **Step 4:** Run again; expect all pass. **Step 5:** Commit `feat: read editable lines from a PDF page`.

### Task 3: Bijoy converter

**Files:** Create `bangla_pdf/bijoy.py`, `tests/test_bijoy.py`, `tests/data/bangla_words.txt`

**Interfaces (Produces):** `to_bijoy(text: str) -> str`, `to_unicode(text: str) -> str`, `class UnsupportedText(ValueError)` with `.characters: list[str]`

- Our own table, so no new package. Longest conjunct first. Vowel signs ি ে ৈ move before the whole cluster, ো and ৌ
  split, reph moves after the cluster. ASCII digits and English are not passed in; the caller splits them out.

- [ ] **Step 1:** Write failing tests: `test_known_pairs` with `("আমি", "Avwg")`, `("বাংলা", "evsjv")`,
  `("বাংলাদেশ", "evsjv‡`k")`; `test_round_trip_word_list` over at least 100 conjunct words, comparing
  `unicodedata.normalize("NFC", ...)` on both sides; `test_reph_and_pre_base_vowels` for কর্মী, বর্ষ, স্ত্রী, কৌশল, ক্ষেত্রে;
  `test_unknown_character_is_named`.
- [ ] **Step 2:** Run `uv run pytest tests/test_bijoy.py -q`; expect failure. **Step 3:** Implement.
- [ ] **Step 4:** Run; expect pass. A round trip can hide a wrong table, so once SutonnyMJ is added, draw the word list
  in it beside the Unicode font and look at every word. **Step 5:** Commit `feat: convert between Unicode and Bijoy`.

### Task 4: Font library and match label

**Files:** Create `bangla_pdf/fonts.py`, `tests/test_fonts.py`; extend `tests/make_pdfs.py` with `make_bijoy_test_font()` (simple shapes on Latin codes)

**Interfaces (Produces):**

```python
class FontKind(StrEnum): UNICODE = "unicode"; BIJOY = "bijoy"; LATIN = "latin"
class Match(StrEnum): EXACT = "exact"; CLOSE = "close"; NOT_CHECKED = "not_checked"; MISSING = "missing"
@dataclass(frozen=True)
class FontFile: font_id: str; path: Path; postscript_name: str; family: str; kind: FontKind
class FontLibrary:
    def __init__(self, folder: Path) -> None
    def add(self, data: bytes) -> FontFile          # raises FontRejected with a plain message
    def all(self) -> list[FontFile]
    def match(self, pdf: pikepdf.Pdf, page_index: int, piece: Piece) -> tuple[Match, FontFile | None]
```

- Stored as `<sha256>.ttf` or `.otf`; the uploaded name is never used as a path. Kind: Bengali code points in the
  character map mean UNICODE; a Bijoy family name (Sutonny and `MJ` ending) without them means BIJOY; otherwise LATIN.
- EXACT needs every shared glyph to have equal outlines and widths, scaled to 1000 units, within 1 unit.

- [ ] **Step 1:** Write failing tests: one per match label, `test_kind_of_unicode_font_with_sutonny_name`,
  `test_collection_and_broken_files_are_rejected`, `test_same_file_added_twice_is_one_font`, `test_font_over_20_mb_is_rejected`.
- [ ] **Step 2:** Run `uv run pytest tests/test_fonts.py -q`; expect failure. **Step 3:** Implement.
- [ ] **Step 4:** Run; expect pass. **Step 5:** Commit `feat: add font library and match labels`.

### Task 5: Shape and fit new text

**Files:** Create `bangla_pdf/shaper.py`, `tests/test_shaper.py`

**Interfaces (Consumes):** `Piece`, `Line`, `FontFile`, `to_bijoy`. **(Produces):**

```python
@dataclass(frozen=True)
class NewPiece: text: str; font: FontFile; style: Piece
@dataclass(frozen=True)
class ShapedGlyph: glyph_id: int; x: float; y: float; advance: float
@dataclass(frozen=True)
class ShapedPiece: source: NewPiece; glyphs: tuple[ShapedGlyph, ...]; width: float; missing: tuple[str, ...]
class Align(StrEnum): LEFT = "left"; CENTER = "center"; RIGHT = "right"; JUSTIFY = "justify"
class Fit(StrEnum): KEEP = "keep"; NARROW = "narrow"; REDUCE = "reduce"

def clean_text(text: str) -> str
def shape(piece: NewPiece) -> ShapedPiece
def available_width(line: Line, page_lines: list[Line], page_box: tuple[float, float, float, float]) -> float
def lay_out(pieces: list[ShapedPiece], line: Line, width_limit: float, align: Align, fit: Fit) -> tuple[list[ShapedPiece], bool]  # False: does not fit
```

- [ ] **Step 1:** Write failing tests: `test_conjunct_is_one_joined_glyph` (ক্ষ in a Mac Bangla font),
  `test_bijoy_font_uses_converted_codes`, `test_missing_letter_is_named`, `test_long_text_reports_no_fit`,
  `test_narrow_never_goes_below_95_percent`, `test_justify_reaches_old_right_edge`, `test_original_spacing_is_reused`,
  `test_clean_text_handles_breaks_joiners_and_control_codes`.
- [ ] **Step 2:** Run `uv run pytest tests/test_shaper.py -q`; expect failure. **Step 3:** Implement.
- [ ] **Step 4:** Run; expect pass. **Step 5:** Commit `feat: shape and fit replacement text`.

### Task 6: Replace the line in the PDF

**Files:** Create `bangla_pdf/writer.py`, `tests/test_writer.py`, `tests/compare_pages.py`

**Interfaces (Consumes):** Tasks 2, 4, 5. **(Produces):** `replace_line(pdf: pikepdf.Pdf, line: Line, pieces: list[ShapedPiece]) -> None`; `render_page(data: bytes, page_index: int, dpi: int) -> bytes` (PNG)

How, because the tests do not decide it:
- **Remove:** swap each old glyph code for a `TJ` number equal to its advance, spacing included, so later text in the same
  command stays put. Rewrite `Tj`, `'` and `"` as `TJ` with their side effects. Drop `/ActualText` that held the old text,
  in the page and in the structure tree.
- **Draw:** right after the enclosing `ET`, add `q BT ... ET Q` with the old matrix, colour commands, render mode and rise.
  Embed the font as a subset that keeps glyph numbers (Type 0, Identity-H) with a `ToUnicode` map, and wrap the text in
  `/Span` with `/ActualText` holding the Unicode text, so a second edit and search read it correctly.
- If two pages share one content stream, copy it for this page first.

- [ ] **Step 1:** Write failing tests: `test_same_text_gives_same_picture`, `test_nothing_outside_the_line_changes` (plain,
  coloured background, rotated page), `test_text_after_the_line_in_the_same_command_does_not_move`,
  `test_old_text_is_gone_from_the_saved_file` (search every decoded stream), `test_second_edit_replaces_the_first`,
  `test_shared_content_stream_changes_one_page_only`, `test_saved_file_opens_in_pymupdf_and_pikepdf`.
- [ ] **Step 2:** Run `uv run pytest tests/test_writer.py -q`; expect failure. **Step 3:** Implement.
- [ ] **Step 4:** Run; expect pass. Then the same checks on the owner's PDF and on one PDF each from Word and a browser.
- [ ] **Step 5:** Commit `feat: replace a line in place`.

### Task 7: Guard, child process and session

**Files:** Create `bangla_pdf/guard.py`, `bangla_pdf/worker.py`, `bangla_pdf/session.py`, `tests/test_guard.py`, `tests/test_session.py`

**Interfaces (Produces):**

```python
def check_document(data: bytes) -> str | None           # None = may be edited, else a plain reason
def run_job(job: Callable[..., T], *arguments: object, timeout_seconds: float = 20) -> T   # raises JobFailed
class Session:
    @classmethod
    def open(cls, name: str, data: bytes) -> "Session"  # raises DocumentRefused
    def lines(self, page_index: int) -> list[Line]
    def preview(self, line_id: str, pieces: list[NewPiece], align: Align, fit: Fit) -> bytes
    def apply(self, line_id: str, pieces: list[NewPiece], align: Align, fit: Fit) -> None
    def undo(self) -> bool
    def save(self) -> tuple[str, bytes]                 # ("<name>-edited.pdf", data)
```

- Refuse: encrypted, signed, form fields, over the limits, no text at all ("This looks like a scan"), and issued records.
  An issued record needs its title plus at least two of that record's field labels on one page, in Bangla or English,
  after Bijoy conversion.

- [ ] **Step 1:** Write failing tests: one per refusal; `test_letter_mentioning_an_id_number_opens`;
  `test_issued_record_words_in_bijoy_are_refused` (plain made-up text, no card layout); `test_corrupt_pdf_gives_a_plain_reason`;
  `test_slow_job_is_stopped`; `test_undo_steps_back_one_edit_at_a_time`; `test_save_keeps_the_original_bytes`.
- [ ] **Step 2:** Run `uv run pytest tests/test_guard.py tests/test_session.py -q`; expect failure. **Step 3:** Implement.
- [ ] **Step 4:** Run; expect pass. **Step 5:** Commit `feat: add document checks, undo and save`.

### Task 8: Local server and page

**Files:** Create `bangla_pdf/server.py`, `bangla_pdf/__main__.py`, `bangla_pdf/static/index.html`, `app.js`, `style.css`, `tests/test_server.py`, `README.md`

**Interfaces (Consumes):** `Session`, `FontLibrary`. **(Produces):** `create_app(token: str, fonts_folder: Path) -> Starlette`; `uv run python -m bangla_pdf` starts it and opens the browser.

- Routes: `POST /api/open`, `GET /api/pages/{n}/image`, `GET /api/pages/{n}/lines`, `POST /api/preview`, `POST /api/apply`,
  `POST /api/undo`, `GET /api/save`, `GET` and `POST /api/fonts`.
- Every `/api` call needs the `X-App-Token` header and a Host of `127.0.0.1:<port>` or `localhost:<port>`. The token
  reaches the page in the URL fragment. Files go up as the raw request body, so no form package is needed.
  Content-Security-Policy: `default-src 'self'; img-src 'self' blob:`. The page sets text with `textContent` only.
- Screen as drawn in the spec. Apply is off for Missing, for a named missing letter and while text does not fit. When it
  does not fit, show three choices: narrower, smaller size, shorten. Empty text asks "Remove this line?" inside the page.

- [ ] **Step 1:** Write failing tests that start the app on a free port and call it with `http.client`:
  `test_no_token_is_refused`, `test_wrong_host_is_refused`, `test_open_edit_undo_save`, `test_too_large_upload_is_refused`,
  `test_bad_numbers_and_unknown_line_give_400`, `test_error_text_has_no_file_paths`.
- [ ] **Step 2:** Run `uv run pytest tests/test_server.py -q`; expect failure. **Step 3:** Implement.
- [ ] **Step 4:** Run; expect pass. **Step 5:** Commit `feat: add the editor page`.

### Task 9: Final check (20 minutes at most)

- [ ] **Step 1:** Run the test files side by side; list every skip as not run.
- [ ] **Step 2:** At the same time, a fresh tester that did not build it uses the app in the browser: open, edit, preview,
  change of mind, undo, save, bad files, font added late, long text, empty text, second edit.
- [ ] **Step 3:** Open a saved file in Preview and Chrome and look at the edited line in both.
- [ ] **Step 4:** Run `/security-review` on the change. Fix what is found, rerun only the failed step, commit.
- [ ] **Step 5:** Tell the owner what was checked and what was not.
