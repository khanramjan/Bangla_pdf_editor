"""PDF loading and format validation."""

import io

import pikepdf

from .models import Problem

MAX_PDF_BYTES = 50 * 1024 * 1024
MAX_PAGES = 500


def open_pdf(data: bytes) -> pikepdf.Pdf:
    """Open a supported PDF or raise a Problem explaining the format limitation."""
    if len(data) > MAX_PDF_BYTES:
        raise Problem("This PDF is bigger than 50 MB.")
    if b"%PDF-" not in data[:1024]:
        raise Problem("This file is not a PDF.")
    try:
        pdf = pikepdf.open(io.BytesIO(data))
    except pikepdf.PasswordError as error:
        raise Problem("This PDF is locked with a password, so it cannot be edited.") from error
    except pikepdf.PdfError as error:
        raise Problem("This PDF is damaged and could not be opened.") from error
    if pdf.is_encrypted:
        raise Problem("This PDF is protected, so it cannot be edited.")
    if not pdf.pages:
        raise Problem("This PDF has no pages.")
    if len(pdf.pages) > MAX_PAGES:
        raise Problem("This PDF has more than 500 pages.")
    form = pdf.Root.get("/AcroForm")
    if form is not None:
        if int(form.get("/SigFlags", 0)) & 1:
            raise Problem("This PDF is digitally signed. Editing it would break the signature.")
        if len(form.get("/Fields", [])):
            raise Problem("This PDF is a form with fields to fill in. The editor does not support those yet.")
    return pdf
