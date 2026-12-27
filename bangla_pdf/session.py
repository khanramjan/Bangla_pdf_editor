"""The one open file, its edits and undo."""

import threading
from pathlib import PurePosixPath

from . import jobs
from .fonts import FontLibrary
from .models import Align, Fit, NewPiece, Problem
from .worker import Worker


class Session:
    def __init__(self, worker: Worker, fonts: FontLibrary) -> None:
        self._worker = worker
        self._fonts = fonts
        self._lock = threading.Lock()
        self._versions: list[bytes] = []  # the first is the file as opened; the last is the current one
        self.name = ""
        self.pages: list[dict] = []

    def open(self, name: str, data: bytes) -> None:
        pages = self._worker.run(jobs.open_document, data)
        # The name comes from outside, so only its last part is kept, and it is never used as a path here.
        base = PurePosixPath(name.replace("\\", "/")).name
        self.name = "".join(letter for letter in base if letter.isprintable())[:150] or "document.pdf"
        self.pages, self._versions = pages, [data]

    @property
    def can_undo(self) -> bool:
        return len(self._versions) > 1

    def _current(self) -> bytes:
        if not self._versions:
            raise Problem("Open a PDF first.")
        return self._versions[-1]

    def picture(self, page_index: int, dpi: int) -> bytes:
        self._check_page(page_index)
        return self._worker.run(jobs.page_picture, self._current(), page_index, dpi)

    def lines(self, page_index: int) -> list[dict]:
        self._check_page(page_index)
        return self._worker.run(jobs.page_lines, self._current(), page_index, self._fonts.all())

    def preview(self, page_index: int, line_id: str, old_text: str, pieces: list[NewPiece], align: Align, fit: Fit) -> dict:
        return self._edit(page_index, line_id, old_text, pieces, align, fit, keep=False)

    def apply(self, page_index: int, line_id: str, old_text: str, pieces: list[NewPiece], align: Align, fit: Fit) -> None:
        with self._lock:
            edited = self._edit(page_index, line_id, old_text, pieces, align, fit, keep=True)
            self._versions.append(edited["data"])

    def _edit(self, page_index: int, line_id: str, old_text: str, pieces: list[NewPiece], align: Align, fit: Fit,
              keep: bool) -> dict:
        self._check_page(page_index)
        wanted = {piece.font_id for piece in pieces if piece.font_id}
        fonts = {font.font_id: font for font in self._fonts.all() if font.font_id in wanted}
        return self._worker.run(
            jobs.edit_line, self._current(), page_index, line_id, old_text, pieces, align, fit, fonts, keep)

    def undo(self) -> bool:
        with self._lock:
            if not self.can_undo:
                return False
            self._versions.pop()
            return True

    def save(self) -> tuple[str, bytes]:
        stem = self.name[:-4] if self.name.lower().endswith(".pdf") else self.name
        return f"{stem}-edited.pdf", self._current()

    def _check_page(self, page_index: int) -> None:
        if not 0 <= page_index < len(self.pages):
            raise Problem("There is no such page.")
