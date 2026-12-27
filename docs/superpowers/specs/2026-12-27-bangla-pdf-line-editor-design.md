# Bangla PDF line editor: design

Status: draft, waiting for approval. Date: 2026-12-27.

"Asked" = the owner said it. "Our call" = our proposal, open to correction.

## Intent
Asked: change Bangla text inside an existing PDF so the new text has the same font, size and look as the old, with
SutonnyMJ and Nikosh supported. For the owner's own use on their Mac.

## Goals (version 1)
- Open a typed (not scanned) PDF, click one line, change its text, save a new PDF.
- The new line keeps the font, size, colour, start position and baseline of the old one.
- Everything else on the page stays as it was.
- Correct Bangla joining: conjuncts, vowel signs, reph, and mixed Bangla and English on one line.
- The user always types normal Unicode Bangla, for both font kinds.
- Say so plainly whenever an exact match is not possible. Never swap a font silently.

## Not in version 1
- Scanned PDFs, OCR, text turned into shapes.
- Moving text between lines or pages; adding images; rebuilding a whole page.
- Online use, accounts, several users.
- PDFs that are encrypted, digitally signed or fillable forms: the app explains why and does not edit them.

## Must not become
- A tool for changing identity cards, certificates or other issued records. It is not built, tuned or tested for them.
  Our call: a PDF that is itself a National ID, passport, birth registration, driving licence or certificate is refused
  at open, judged by its title and layout words together. A letter or form that only mentions an ID number still opens.
  The check runs after Bijoy text is converted. It can miss files, so it is not a guarantee.

## Constraints
- **Fonts are added by the owner.** SutonnyMJ is commercial. Nikosh is free to download, but its redistribution
  licence could not be confirmed, so it is not shipped in the project either. A Fonts screen takes a TTF or OTF file
  once and remembers it. Font files stay out of git.
- **Two kinds of font.** Nikosh is Unicode and needs text shaping. SutonnyMJ is Bijoy: Bangla letters sit on Latin
  codes, so text is converted from Unicode to Bijoy before drawing and back to Unicode for editing.
- **Most PDFs store only the glyphs they used, and some store no font at all**, so new text is drawn with the owner's
  full font file, never with the font inside the PDF.
- **Any SutonnyMJ or Nikosh file the owner adds is supported**, bold and italic included, each as its own file. The font
  kind is read from the file, not guessed from the name (SutonnyOMJ, for example, is Unicode, not Bijoy).
- **Text read from a Unicode Bangla PDF is often wrong**, because joined glyphs may have no correct text mapping. The
  edit box shows a picture of the original line above the text it read, and the user corrects or retypes it.

## Approaches
1. **Line editor (picked by the owner).** Remove the old line's drawing commands and draw the new line in place. Best
   match and the smallest change to the file. Long text needs a rule.
2. Cover and retype. Quickest, but the old text stays in the file and patches show on coloured backgrounds.
3. Convert to a Word-like file. Good for rewriting, but the layout shifts, which defeats the purpose.

## How it behaves
    +--------------------------------------------------+
    | Open PDF   Fonts   Undo   Save as...    Page 1/3 |
    |--------------------------------------------------|
    |  [page picture; the line under the mouse is      |
    |   outlined; click to edit]                       |
    |--------------------------------------------------|
    | Original: (picture of the line)                  |
    | New text: [______________________________]       |
    | Font: SutonnyMJ 12 pt   Match: exact             |
    | Preview: (picture)            [Cancel] [Apply]   |
    +--------------------------------------------------+

- **Mixed lines.** A line is a row of pieces, each with its own font, size, colour and match label. SutonnyMJ cannot
  draw English, so the English part keeps its own font (Times New Roman, for example), which must be added too. New
  text takes the style of the piece it is typed in; new English in a pure SutonnyMJ line asks which font to use.
- **Match label.** Exact: the shared glyphs have the same outlines and widths, whatever the name says. Close: same name,
  different outlines (another version). Not checked: the PDF holds no font to compare, so only the name was used.
  Missing: font not added; Apply is off until the owner adds it or picks another font by hand.
- **Bold or slant faked by the program that made the PDF** is copied from the old line's drawing settings.
- **Longer text.** The default keeps the size and lets the line grow up to the next text or the page margin. If it still
  does not fit, the owner chooses: make it narrower (at most 5%), reduce the size, or shorten it. Nothing is
  shrunk without asking.
- **Alignment and spacing.** The old line's letter and word spacing is reused. Left edge is kept by default; the owner
  can pick centre or right. A justified line is spaced out again to the same right edge.
- **A letter the font lacks** is named, and Apply is off.
- **Undo** steps back one edit at a time until the file is closed.
- **Save** always writes a new file, by default `<name>-edited.pdf`. The original is never overwritten.

## How it is built (our call)
- A small Python server on 127.0.0.1 only, with a plain browser page. No cloud calls.
- Python 3.13 in a uv environment with a lockfile (the Mac's 3.15 may lack ready builds of these packages).
- Packages, which need the owner's yes: `pymupdf` (read and draw pages; AGPL, fine for private use, must be looked at
  again before sharing the app), `pikepdf` (edit the PDF's drawing commands), `uharfbuzz` (Bangla shaping), `fonttools`
  (inspect and subset fonts), `starlette` and `uvicorn` (local server), `pytest`.
- The Bijoy converter is either an existing open one with a clear licence that passes our tests, or our own table.
- Parts, each testable alone: PDF reader (lines and styles), font library (match and compare), Bijoy converter, shaper,
  line writer, local server, page.
- The line writer removes only the drawing commands of the chosen line. It does not use redaction, which can also
  delete neighbouring letters.

## Safety
- PDFs and fonts are untrusted: size and page limits, a time limit, parsing in a separate process, no scripts run.
- The server checks the Host header and a per-run token, so other websites cannot reach it. Text is never put on the
  page as HTML. File names from the browser are never used as paths.

## Done when
- For a made-up set of PDFs (Nikosh, SutonnyMJ, mixed text, coloured background, rotated page), replacing a line with
  the same text gives a page picture that matches the original within anti-aliasing noise.
- After a real change, nothing outside the edited line changes in the page picture, and the old text is gone from
  the file.
- A list of at least 100 Bangla words with conjuncts survives Unicode to Bijoy to Unicode unchanged, compared after
  Unicode normalising (ড়, ঢ় and য় each have two valid spellings).
- The checks also pass on real PDFs made by other programs (Word and a browser at least), not only on made-up ones.
- The saved file opens in Preview and in one other PDF reader.
- SutonnyMJ tests need the owner's font file. Until it is added they are reported as not run, never as passed.

## First step
A small throwaway test on one Nikosh line and one SutonnyMJ line, to prove the match before building the screens.
Needs from the owner: both font files, and one ordinary PDF (letter, notice or invoice).
