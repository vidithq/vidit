"""The instance's Terms of Service document: Markdown with its version in the front matter."""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

VERSION_MAX_LENGTH = 32
_DOCUMENT = re.compile(
    r'\A---\nversion: "?(?P<version>[^"\n]+)"?\n---\n(?P<markdown>.+)\Z', re.DOTALL
)


@dataclass(frozen=True)
class TermsDocument:
    version: str
    markdown: str


@lru_cache(maxsize=1)
def read_terms_document(path: str) -> TermsDocument:
    try:
        match = _DOCUMENT.match(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"TERMS_FILE cannot be read: {exc}") from exc
    version = match["version"].strip() if match else ""
    if match is None or not version or len(version) > VERSION_MAX_LENGTH:
        raise ValueError(
            "TERMS_FILE must open with a front matter block that holds only "
            f'`version: "..."` ({VERSION_MAX_LENGTH} characters at most), followed by Markdown.'
        )
    return TermsDocument(version=version, markdown=match["markdown"])
