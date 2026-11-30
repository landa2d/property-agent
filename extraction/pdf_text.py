"""PDF -> plain text, deterministically (SPEC §7, D32).

Justified PDF text comes back with a line break at every printed line and runs of spaces between
words, so the text is reduced to single spaces. Clause texts and quotes taken from it are
compared in that form, which keeps "a quote is an exact substring of its clause" checkable.
The page footer ("Página 1 de 3") is dropped.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

_FOOTER = re.compile(r"^\s*Página \d+ de \d+\s*$", re.MULTILINE)
_SPACE = re.compile(r"\s+")


def squash(text: str) -> str:
    """Collapse every run of whitespace to one space."""
    return _SPACE.sub(" ", text).strip()


@dataclass(frozen=True)
class Document:
    text: str  # the whole document, squashed
    page_starts: list[int]  # offset in `text` where each page begins

    def page_at(self, offset: int) -> int:
        """1-based page number of a text offset."""
        return bisect.bisect_right(self.page_starts, offset)


def read_pdf(path: Path) -> Document:
    parts: list[str] = []
    starts: list[int] = []
    offset = 0
    for page in PdfReader(path).pages:
        text = squash(_FOOTER.sub(" ", page.extract_text() or ""))
        starts.append(offset)
        parts.append(text)
        offset += len(text) + 1  # the joining space
    return Document(text=" ".join(parts), page_starts=starts)
