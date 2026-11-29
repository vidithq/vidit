"""Bidirectional conversion between Vidit sanitized HTML and OSA 0.5.0 Markdown.

OSA 0.5.0 defines Markdown fields (``event.proof.text`` and ``case.description``) as
CommonMark with GFM strikethrough and no raw HTML.
"""

from __future__ import annotations

import re
from typing import Any

import nh3
from markdown_it import MarkdownIt
from markdownify import MarkdownConverter

from app.services.sanitize import _TEXT_TAGS, sanitize_html

_HTML_TAG_START = re.compile(r"<(?=[A-Za-z/!?])")
_HEADING_NORMALISE = (
    (re.compile(r"<(/?)h1\b"), r"<\1h2"),
    (re.compile(r"<(/?)h[456]\b"), r"<\1h3"),
)
_MD_PARSER = MarkdownIt("commonmark", {"html": False}).enable("strikethrough")


class _OsaMarkdownConverter(MarkdownConverter):
    """Strip-safe Markdown converter that escapes tag-like ``<`` outside code."""

    def process_text(self, el: Any, parent_tags: set[str] | None = None) -> str:
        # markdownify ships without type stubs, so mypy cannot resolve superclass methods.
        text: str = super().process_text(el, parent_tags=parent_tags)  # type: ignore[misc]
        if not ((parent_tags or set()) & {"code", "pre"}):
            text = _HTML_TAG_START.sub(r"\<", text)
        return text


def html_to_osa_markdown(html: str | None) -> str:
    """Convert Vidit rich-text HTML to CommonMark + GFM strikethrough with no raw HTML.

    Images are stripped because proof images travel in ``proof.media``.
    """
    if not html or not html.strip():
        return ""
    cleaned = nh3.clean(
        html,
        tags=_TEXT_TAGS,
        clean_content_tags={"script", "style"},
        attributes={"*": set(), "a": {"href"}},
        link_rel=None,
        url_schemes={"http", "https"},
    )
    if not cleaned.strip():
        return ""
    converted = _OsaMarkdownConverter(
        heading_style="ATX",
        bullets="-",
        autolinks=False,
    ).convert(cleaned)
    return converted.strip()


def osa_markdown_to_html(markdown: str | None, *, allow_images: bool = False) -> str:
    """Render OSA 0.5.0 Markdown to Vidit's canonical sanitized HTML."""
    if not markdown or not markdown.strip():
        return ""
    rendered = _MD_PARSER.render(markdown)
    for pattern, repl in _HEADING_NORMALISE:
        rendered = pattern.sub(repl, rendered)
    return sanitize_html(rendered, allow_images=allow_images)
