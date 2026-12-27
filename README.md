# Bangla PDF line editor

Change one line of Bangla text in a typed PDF and keep its font, size, colour and place. It runs only on this Mac.

## Start

    uv run python -m bangla_pdf

The editor opens in the browser. Press Ctrl+C in the terminal to stop it.

## Use

1. Install the font on the Mac, or add its TTF or OTF file under **Fonts**.
2. Open a PDF, click a line and type normal Unicode Bangla. For SutonnyMJ the editor converts it to Bijoy.
3. Check the preview, press **Apply**, then **Save as new PDF**. The original file is never changed.

## Font match

- **Exact match**: the letter shapes in the PDF are the same as in your font file.
- **Close**: the name is the same but the shapes differ, so it is another version of the font.
- **Same name, shapes not checked**: the PDF holds no font to compare with.
- **Font missing**: install or add the font first, or choose another one.

## Not supported

Scans, text drawn as shapes, text in reusable blocks, password-protected or signed PDFs, and forms with fields.

## Notes

- PyMuPDF is under the AGPL licence. Look at its terms before sharing this app with anyone.
- Font files stay in `fonts/` and out of git. Follow each font's own licence.
