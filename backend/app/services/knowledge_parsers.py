from __future__ import annotations

import hashlib
import io
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from types import MappingProxyType
from typing import Any

from app.services.knowledge_evidence_identity import compute_content_sha256
from app.services.knowledge_evidence_identity import normalize_chunk_content
from app.services.knowledge_evidence_identity import normalize_source_path


PARSER_CONTRACT_VERSION = "knowledge.parser.v1"
MARKDOWN_PARSER_VERSION = "markdown-heading-v2"
PARSER_VERSIONS: Mapping[str, str] = {
    "markdown": MARKDOWN_PARSER_VERSION,
    "pdf": "pdf-page-v1",
    "docx": "docx-structure-v1",
    "pptx": "pptx-slide-v1",
    "html": "html-structure-v1",
}
SUPPORTED_PARSER_VERSIONS = frozenset(PARSER_VERSIONS.values())
EXPECTED_LIBRARY_VERSIONS: Mapping[str, str] = {
    "pypdf": "6.14.2",
    "python-docx": "1.2.0",
    "python-pptx": "1.0.2",
    "beautifulsoup4": "4.15.0",
}

MAX_SOURCE_BYTES = 25 * 1024 * 1024
MAX_EXPANDED_BYTES = 100 * 1024 * 1024
MAX_PAGES_OR_SLIDES = 1000
MAX_EXTRACTED_CHARACTERS = 2_000_000
MAX_SECTIONS = 10_000
MAX_ARCHIVE_MEMBERS = 10_000

_FRONT_MATTER_PATTERN = re.compile(
    r"\A---\s*\n(?P<meta>.*?)\n---\s*\n?",
    re.DOTALL,
)
_MARKDOWN_HEADING_PATTERN = re.compile(
    r"^(?P<level>#{1,6})\s+(?P<title>.+?)\s*$"
)
_DOCX_HEADING_STYLE_PATTERN = re.compile(r"^Heading\s*([1-9])$", re.IGNORECASE)
_DOCX_HEADING_ID_PATTERN = re.compile(r"^Heading([1-9])$", re.IGNORECASE)

_FORMAT_MEDIA_TYPES: Mapping[str, str] = {
    "markdown": "text/markdown",
    "pdf": "application/pdf",
    "docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ),
    "pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    ),
    "html": "text/html",
}
_EXTENSION_FORMATS: Mapping[str, str] = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".pdf": "pdf",
    ".docx": "docx",
    ".pptx": "pptx",
    ".html": "html",
    ".htm": "html",
}
_MEDIA_TYPE_FORMATS: Mapping[str, str] = {
    "text/markdown": "markdown",
    "text/x-markdown": "markdown",
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (
        "docx"
    ),
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": (
        "pptx"
    ),
    "text/html": "html",
    "application/xhtml+xml": "html",
}
_LEGACY_EXTENSIONS = {".doc", ".ppt"}
_DANGEROUS_HTML_ELEMENTS = (
    "applet",
    "base",
    "button",
    "embed",
    "form",
    "iframe",
    "input",
    "link",
    "meta",
    "noscript",
    "object",
    "option",
    "script",
    "select",
    "style",
    "template",
    "textarea",
)
_HTML_BLOCK_ELEMENTS = ("p", "li", "pre", "blockquote", "table")
_HEX_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class DocumentParseError(ValueError):
    """A fail-closed parse error. A failed parse never exposes partial sections."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        source_path: str,
        detail: str | None = None,
    ) -> None:
        self.code = str(code).strip()
        self.message = str(message).strip()
        self.source_path = str(source_path).strip()
        self.detail = str(detail).strip() if detail else None
        self.sections: tuple[ParsedSection, ...] = ()
        suffix = f" ({self.detail})" if self.detail else ""
        super().__init__(f"{self.code}: {self.message}{suffix}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "source_path": self.source_path,
            "detail": self.detail,
            "section_count": 0,
        }


@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    source_path: str
    content: bytes
    media_type: str | None = None
    source_version: str | None = None

    def __post_init__(self) -> None:
        raw_source_path = str(self.source_path or "").strip()
        normalized_path = _strict_source_path(raw_source_path)
        if not isinstance(self.content, (bytes, bytearray, memoryview)):
            raise DocumentParseError(
                "invalid_snapshot",
                "source content must be immutable bytes",
                source_path=raw_source_path,
            )
        normalized_media_type = _normalize_media_type(self.media_type)
        normalized_version = str(self.source_version or "").strip() or None
        object.__setattr__(self, "source_path", normalized_path)
        object.__setattr__(self, "content", bytes(self.content))
        object.__setattr__(self, "media_type", normalized_media_type)
        object.__setattr__(self, "source_version", normalized_version)

    @property
    def size_bytes(self) -> int:
        return len(self.content)

    @property
    def snapshot_sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()

    @classmethod
    def from_file(
        cls,
        path: str | Path,
        *,
        source_path: str | None = None,
        media_type: str | None = None,
        source_version: str | None = None,
    ) -> SourceSnapshot:
        local_path = Path(path)
        display_path = str(source_path or local_path.name)
        try:
            before = local_path.stat()
        except FileNotFoundError as exc:
            raise DocumentParseError(
                "source_missing",
                "local source does not exist",
                source_path=display_path,
            ) from exc
        except OSError as exc:
            raise DocumentParseError(
                "source_read_failed",
                "local source metadata could not be read",
                source_path=display_path,
                detail=type(exc).__name__,
            ) from exc
        if not local_path.is_file():
            raise DocumentParseError(
                "source_not_file",
                "local source is not a regular file",
                source_path=display_path,
            )
        if before.st_size > MAX_SOURCE_BYTES:
            raise DocumentParseError(
                "source_too_large",
                "local source exceeds the 25 MiB limit",
                source_path=display_path,
            )
        try:
            with local_path.open("rb") as source_handle:
                content = source_handle.read(MAX_SOURCE_BYTES + 1)
            after = local_path.stat()
        except FileNotFoundError as exc:
            raise DocumentParseError(
                "source_missing",
                "local source disappeared while being read",
                source_path=display_path,
            ) from exc
        except OSError as exc:
            raise DocumentParseError(
                "source_read_failed",
                "local source could not be read",
                source_path=display_path,
                detail=type(exc).__name__,
            ) from exc
        if len(content) > MAX_SOURCE_BYTES or after.st_size > MAX_SOURCE_BYTES:
            raise DocumentParseError(
                "source_too_large",
                "local source exceeds the 25 MiB limit",
                source_path=display_path,
            )
        if (
            before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or len(content) != after.st_size
        ):
            raise DocumentParseError(
                "source_changed_during_read",
                "local source changed while the snapshot was being captured",
                source_path=display_path,
            )
        return cls(
            source_path=display_path,
            content=content,
            media_type=media_type,
            source_version=source_version,
        )


@dataclass(frozen=True, slots=True)
class ParsedSection:
    section_index: int
    title: str
    heading_path: tuple[str, ...]
    occurrence_index: int
    content: str
    locator: Mapping[str, str | int]
    content_sha256: str = field(init=False)

    def __post_init__(self) -> None:
        if isinstance(self.section_index, bool) or self.section_index < 1:
            raise ValueError("section_index must be a positive integer")
        normalized_content = normalize_chunk_content(str(self.content or ""))
        if not normalized_content:
            raise ValueError("section content must not be empty")
        normalized_path = tuple(
            str(item).strip() for item in self.heading_path if str(item).strip()
        )
        if not normalized_path:
            raise ValueError("heading_path must not be empty")
        if isinstance(self.occurrence_index, bool) or self.occurrence_index < 1:
            raise ValueError("occurrence_index must be a positive integer")
        normalized_title = str(self.title or "").strip() or normalized_path[-1]
        normalized_locator: dict[str, str | int] = {}
        for key, value in self.locator.items():
            normalized_key = str(key).strip()
            if not normalized_key or isinstance(value, bool) or not isinstance(
                value, (str, int)
            ):
                raise ValueError("locator values must be strings or integers")
            normalized_locator[normalized_key] = value
        if not normalized_locator.get("type"):
            raise ValueError("locator.type is required")
        object.__setattr__(self, "title", normalized_title)
        object.__setattr__(self, "heading_path", normalized_path)
        object.__setattr__(self, "content", normalized_content)
        object.__setattr__(self, "locator", MappingProxyType(normalized_locator))
        object.__setattr__(
            self,
            "content_sha256",
            compute_content_sha256(normalized_content),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_index": self.section_index,
            "title": self.title,
            "heading_path": list(self.heading_path),
            "occurrence_index": self.occurrence_index,
            "content": self.content,
            "locator": dict(self.locator),
            "content_sha256": self.content_sha256,
        }


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    source_path: str
    media_type: str
    document_title: str
    parser_version: str
    parser_library: str
    parser_library_version: str
    source_sha256: str
    snapshot_sha256: str
    source_size_bytes: int
    sections: tuple[ParsedSection, ...]
    extracted_characters: int
    contract_version: str = PARSER_CONTRACT_VERSION

    def __post_init__(self) -> None:
        if self.contract_version != PARSER_CONTRACT_VERSION:
            raise ValueError("unsupported parser contract version")
        if not self.source_path or not self.media_type or not self.document_title:
            raise ValueError("parsed document identity fields are required")
        if not self.parser_version or not self.parser_library:
            raise ValueError("parser identity fields are required")
        if not self.parser_library_version:
            raise ValueError("parser library version is required")
        if not _HEX_SHA256.fullmatch(self.source_sha256):
            raise ValueError("source_sha256 must be a lowercase SHA-256")
        if not _HEX_SHA256.fullmatch(self.snapshot_sha256):
            raise ValueError("snapshot_sha256 must be a lowercase SHA-256")
        if self.source_size_bytes < 0:
            raise ValueError("source_size_bytes must not be negative")
        if not self.sections:
            raise ValueError("a successful parse must contain at least one section")
        if tuple(section.section_index for section in self.sections) != tuple(
            range(1, len(self.sections) + 1)
        ):
            raise ValueError("section indexes must be contiguous and one-based")
        actual_characters = sum(len(section.content) for section in self.sections)
        if self.extracted_characters != actual_characters:
            raise ValueError("extracted character count does not match sections")
        if actual_characters > MAX_EXTRACTED_CHARACTERS:
            raise ValueError("extracted character limit exceeded")

    @property
    def section_count(self) -> int:
        return len(self.sections)

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "source_path": self.source_path,
            "media_type": self.media_type,
            "document_title": self.document_title,
            "parser_version": self.parser_version,
            "parser_library": self.parser_library,
            "parser_library_version": self.parser_library_version,
            "source_sha256": self.source_sha256,
            "snapshot_sha256": self.snapshot_sha256,
            "source_size_bytes": self.source_size_bytes,
            "section_count": self.section_count,
            "extracted_characters": self.extracted_characters,
            "sections": [section.to_dict() for section in self.sections],
        }


class _ParsedSections(list[ParsedSection]):
    def __init__(self) -> None:
        super().__init__()
        self.extracted_characters = 0


def parser_signature() -> dict[str, dict[str, str]]:
    """Return stable parser identities and the actually imported distribution versions."""

    signature: dict[str, dict[str, str]] = {}
    for format_name in sorted(PARSER_VERSIONS):
        if format_name == "markdown":
            library = "eduagent"
            library_version = MARKDOWN_PARSER_VERSION
        else:
            library = {
                "pdf": "pypdf",
                "docx": "python-docx",
                "pptx": "python-pptx",
                "html": "beautifulsoup4",
            }[format_name]
            library_version = _distribution_version(library, source_path="")
        signature[format_name] = {
            "contract_version": PARSER_CONTRACT_VERSION,
            "parser_version": PARSER_VERSIONS[format_name],
            "parser_library": library,
            "parser_library_version": library_version,
        }
    return signature


def is_supported_parser_version(value: object) -> bool:
    return isinstance(value, str) and value in SUPPORTED_PARSER_VERSIONS


def parse_local_document(
    path: str | Path,
    *,
    source_path: str | None = None,
    media_type: str | None = None,
    source_version: str | None = None,
) -> ParsedDocument:
    return parse_document(
        SourceSnapshot.from_file(
            path,
            source_path=source_path,
            media_type=media_type,
            source_version=source_version,
        )
    )


def parse_document(snapshot: SourceSnapshot) -> ParsedDocument:
    if not isinstance(snapshot, SourceSnapshot):
        raise DocumentParseError(
            "invalid_snapshot",
            "parse_document requires a SourceSnapshot",
            source_path="",
        )
    if snapshot.size_bytes > MAX_SOURCE_BYTES:
        raise DocumentParseError(
            "source_too_large",
            "source snapshot exceeds the 25 MiB limit",
            source_path=snapshot.source_path,
        )
    if snapshot.size_bytes == 0:
        raise DocumentParseError(
            "empty_document",
            "source snapshot is empty",
            source_path=snapshot.source_path,
        )
    format_name = _detect_format(snapshot)
    parser = {
        "markdown": _parse_markdown,
        "pdf": _parse_pdf,
        "docx": _parse_docx,
        "pptx": _parse_pptx,
        "html": _parse_html,
    }[format_name]
    try:
        return parser(snapshot)
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError(
            "corrupt_document",
            "source could not be parsed",
            source_path=snapshot.source_path,
            detail=type(exc).__name__,
        ) from exc


def _parse_markdown(snapshot: SourceSnapshot) -> ParsedDocument:
    text = _decode_utf8(snapshot)
    metadata_values, body, body_start_line = _split_front_matter(text)
    document_title = (
        str(metadata_values.get("title") or "").strip()
        or _first_markdown_heading(body)
        or Path(snapshot.source_path).stem
    )
    sections = _markdown_sections(
        body,
        document_title=document_title,
        body_start_line=body_start_line,
        source_path=snapshot.source_path,
    )
    return _parsed_document(
        snapshot,
        format_name="markdown",
        document_title=document_title,
        parser_library="eduagent",
        parser_library_version=MARKDOWN_PARSER_VERSION,
        source_sha256=compute_content_sha256(text),
        sections=sections,
    )


def _parse_pdf(snapshot: SourceSnapshot) -> ParsedDocument:
    try:
        from pypdf import PdfReader
        from pypdf.errors import LimitReachedError
    except ImportError as exc:
        raise _dependency_error("pypdf", snapshot.source_path) from exc
    library_version = _distribution_version("pypdf", snapshot.source_path)
    try:
        reader = PdfReader(io.BytesIO(snapshot.content), strict=False)
        if reader.is_encrypted:
            raise DocumentParseError(
                "encrypted_pdf",
                "encrypted PDF sources are not supported",
                source_path=snapshot.source_path,
            )
        page_count = len(reader.pages)
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError(
            "corrupt_document",
            "PDF structure could not be read",
            source_path=snapshot.source_path,
            detail=type(exc).__name__,
        ) from exc
    if page_count > MAX_PAGES_OR_SLIDES:
        raise DocumentParseError(
            "page_limit_exceeded",
            "PDF exceeds the 1000 page limit",
            source_path=snapshot.source_path,
        )
    metadata_title = ""
    try:
        metadata_title = str(getattr(reader.metadata, "title", "") or "").strip()
    except Exception:
        metadata_title = ""
    document_title = metadata_title or Path(snapshot.source_path).stem
    sections = _ParsedSections()
    occurrence: dict[tuple[str, ...], int] = {}
    has_image_only_content = False
    expanded_bytes = 0
    for page_number, page in enumerate(reader.pages, start=1):
        try:
            page_contents = page.get_contents()
            if page_contents is not None:
                expanded_bytes += len(page_contents.get_data())
            if expanded_bytes > MAX_EXPANDED_BYTES:
                raise DocumentParseError(
                    "expanded_size_limit_exceeded",
                    "PDF content stream expansion exceeds the 100 MiB limit",
                    source_path=snapshot.source_path,
                )
            extracted = normalize_chunk_content(page.extract_text() or "")
            has_image_only_content = has_image_only_content or _pdf_page_has_images(page)
        except LimitReachedError as exc:
            raise DocumentParseError(
                "expanded_size_limit_exceeded",
                "PDF content stream exceeded the parser expansion limit",
                source_path=snapshot.source_path,
            ) from exc
        except DocumentParseError:
            raise
        except Exception as exc:
            raise DocumentParseError(
                "corrupt_document",
                "PDF page content could not be extracted",
                source_path=snapshot.source_path,
                detail=type(exc).__name__,
            ) from exc
        if not extracted:
            continue
        heading = _first_content_line(extracted) or f"Page {page_number}"
        heading_path = (document_title, heading)
        _append_section(
            sections,
            occurrence,
            title=heading,
            heading_path=heading_path,
            content=extracted,
            locator={"type": "pdf_page", "page": page_number},
            source_path=snapshot.source_path,
        )
    if not sections and has_image_only_content:
        raise DocumentParseError(
            "scanned_pdf_unsupported",
            "image-only or scanned PDFs require OCR, which is not enabled",
            source_path=snapshot.source_path,
        )
    return _parsed_document(
        snapshot,
        format_name="pdf",
        document_title=document_title,
        parser_library="pypdf",
        parser_library_version=library_version,
        source_sha256=snapshot.snapshot_sha256,
        sections=sections,
    )


def _parse_docx(snapshot: SourceSnapshot) -> ParsedDocument:
    _validate_openxml_container(
        snapshot,
        required_member="word/document.xml",
    )
    try:
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:
        raise _dependency_error("python-docx", snapshot.source_path) from exc
    library_version = _distribution_version("python-docx", snapshot.source_path)
    try:
        document = Document(io.BytesIO(snapshot.content))
    except Exception as exc:
        raise DocumentParseError(
            "corrupt_document",
            "DOCX structure could not be read",
            source_path=snapshot.source_path,
            detail=type(exc).__name__,
        ) from exc

    core_title = ""
    try:
        core_title = str(document.core_properties.title or "").strip()
    except Exception:
        core_title = ""
    document_title = core_title or Path(snapshot.source_path).stem
    hierarchy: dict[int, str] = {}
    sections = _ParsedSections()
    occurrence: dict[tuple[str, ...], int] = {}
    paragraph_index = 0
    table_index = 0
    try:
        body_children = document.element.body.iterchildren()
        for child in body_children:
            local_name = child.tag.rsplit("}", 1)[-1]
            if local_name == "p":
                paragraph_index += 1
                paragraph = Paragraph(child, document)
                text = normalize_chunk_content(paragraph.text or "")
                if not text:
                    continue
                style_name = str(getattr(paragraph.style, "name", "") or "")
                style_id = str(getattr(paragraph.style, "style_id", "") or "")
                if _is_docx_title_style(style_name, style_id):
                    if not core_title:
                        document_title = text
                    hierarchy.clear()
                    continue
                heading_level = _docx_heading_level(style_name, style_id)
                if heading_level is not None:
                    hierarchy = {
                        level: title
                        for level, title in hierarchy.items()
                        if level < heading_level
                    }
                    hierarchy[heading_level] = text
                    continue
                heading_path = _hierarchical_path(document_title, hierarchy)
                _append_section(
                    sections,
                    occurrence,
                    title=heading_path[-1],
                    heading_path=heading_path,
                    content=text,
                    locator={
                        "type": "docx_paragraph",
                        "paragraph": paragraph_index,
                    },
                    source_path=snapshot.source_path,
                )
            elif local_name == "tbl":
                table_index += 1
                table = Table(child, document)
                table_text = _docx_table_text(table)
                if not table_text:
                    continue
                heading_path = _hierarchical_path(document_title, hierarchy)
                _append_section(
                    sections,
                    occurrence,
                    title=heading_path[-1],
                    heading_path=heading_path,
                    content=table_text,
                    locator={"type": "docx_table", "table": table_index},
                    source_path=snapshot.source_path,
                )
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError(
            "corrupt_document",
            "DOCX content could not be extracted",
            source_path=snapshot.source_path,
            detail=type(exc).__name__,
        ) from exc
    return _parsed_document(
        snapshot,
        format_name="docx",
        document_title=document_title,
        parser_library="python-docx",
        parser_library_version=library_version,
        source_sha256=snapshot.snapshot_sha256,
        sections=sections,
    )


def _parse_pptx(snapshot: SourceSnapshot) -> ParsedDocument:
    _validate_openxml_container(
        snapshot,
        required_member="ppt/presentation.xml",
    )
    try:
        from pptx import Presentation
    except ImportError as exc:
        raise _dependency_error("python-pptx", snapshot.source_path) from exc
    library_version = _distribution_version("python-pptx", snapshot.source_path)
    try:
        presentation = Presentation(io.BytesIO(snapshot.content))
        slide_count = len(presentation.slides)
    except Exception as exc:
        raise DocumentParseError(
            "corrupt_document",
            "PPTX structure could not be read",
            source_path=snapshot.source_path,
            detail=type(exc).__name__,
        ) from exc
    if slide_count > MAX_PAGES_OR_SLIDES:
        raise DocumentParseError(
            "slide_limit_exceeded",
            "PPTX exceeds the 1000 slide limit",
            source_path=snapshot.source_path,
        )
    core_title = ""
    try:
        core_title = str(presentation.core_properties.title or "").strip()
    except Exception:
        core_title = ""
    document_title = core_title or Path(snapshot.source_path).stem
    sections = _ParsedSections()
    occurrence: dict[tuple[str, ...], int] = {}
    try:
        for slide_number, slide in enumerate(presentation.slides, start=1):
            title_shape = slide.shapes.title
            slide_title = (
                normalize_chunk_content(title_shape.text)
                if title_shape is not None and getattr(title_shape, "has_text_frame", False)
                else ""
            )
            slide_title = slide_title or f"Slide {slide_number}"
            heading_path = (document_title, slide_title)
            title_shape_id = getattr(title_shape, "shape_id", None)
            for shape_index, shape in enumerate(slide.shapes, start=1):
                if (
                    title_shape_id is not None
                    and getattr(shape, "shape_id", None) == title_shape_id
                ):
                    continue
                shape_text = _pptx_shape_text(shape)
                if not shape_text:
                    continue
                _append_section(
                    sections,
                    occurrence,
                    title=slide_title,
                    heading_path=heading_path,
                    content=shape_text,
                    locator={
                        "type": "pptx_shape",
                        "slide": slide_number,
                        "shape": shape_index,
                    },
                    source_path=snapshot.source_path,
                )
            if getattr(slide, "has_notes_slide", False):
                notes_text = normalize_chunk_content(
                    slide.notes_slide.notes_text_frame.text or ""
                )
                if notes_text:
                    _append_section(
                        sections,
                        occurrence,
                        title=slide_title,
                        heading_path=heading_path,
                        content=notes_text,
                        locator={"type": "pptx_notes", "slide": slide_number},
                        source_path=snapshot.source_path,
                    )
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError(
            "corrupt_document",
            "PPTX content could not be extracted",
            source_path=snapshot.source_path,
            detail=type(exc).__name__,
        ) from exc
    return _parsed_document(
        snapshot,
        format_name="pptx",
        document_title=document_title,
        parser_library="python-pptx",
        parser_library_version=library_version,
        source_sha256=snapshot.snapshot_sha256,
        sections=sections,
    )


def _parse_html(snapshot: SourceSnapshot) -> ParsedDocument:
    try:
        from bs4 import BeautifulSoup
        from bs4 import Comment
    except ImportError as exc:
        raise _dependency_error("beautifulsoup4", snapshot.source_path) from exc
    library_version = _distribution_version("beautifulsoup4", snapshot.source_path)
    text = _decode_utf8(snapshot)
    try:
        soup = BeautifulSoup(text, "html.parser")
        for element in soup.find_all(_DANGEROUS_HTML_ELEMENTS):
            element.decompose()
        for comment in soup.find_all(string=lambda item: isinstance(item, Comment)):
            comment.extract()
        document_title = (
            normalize_chunk_content(soup.title.get_text(" ", strip=True))
            if soup.title is not None
            else ""
        ) or Path(snapshot.source_path).stem
        root = soup.body or soup
        hierarchy: dict[int, str] = {}
        sections = _ParsedSections()
        occurrence: dict[tuple[str, ...], int] = {}
        node_ordinal = 0
        selectors: Sequence[str] = (
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            *_HTML_BLOCK_ELEMENTS,
        )
        for element in root.find_all(selectors):
            node_ordinal += 1
            element_text = normalize_chunk_content(
                element.get_text(" ", strip=True)
            )
            if not element_text:
                continue
            tag_name = str(element.name or "").lower()
            if tag_name.startswith("h") and tag_name[1:].isdigit():
                level = int(tag_name[1:])
                hierarchy = {
                    stored_level: title
                    for stored_level, title in hierarchy.items()
                    if stored_level < level
                }
                hierarchy[level] = element_text
                if level == 1 and document_title == Path(snapshot.source_path).stem:
                    document_title = element_text
                continue
            heading_path = _hierarchical_path(document_title, hierarchy)
            _append_section(
                sections,
                occurrence,
                title=heading_path[-1],
                heading_path=heading_path,
                content=element_text,
                locator={
                    "type": "html_node",
                    "tag": tag_name,
                    "ordinal": node_ordinal,
                },
                source_path=snapshot.source_path,
            )
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError(
            "corrupt_document",
            "HTML snapshot could not be parsed",
            source_path=snapshot.source_path,
            detail=type(exc).__name__,
        ) from exc
    return _parsed_document(
        snapshot,
        format_name="html",
        document_title=document_title,
        parser_library="beautifulsoup4",
        parser_library_version=library_version,
        source_sha256=compute_content_sha256(text),
        sections=sections,
    )


def _parsed_document(
    snapshot: SourceSnapshot,
    *,
    format_name: str,
    document_title: str,
    parser_library: str,
    parser_library_version: str,
    source_sha256: str,
    sections: Sequence[ParsedSection],
) -> ParsedDocument:
    if not sections:
        raise DocumentParseError(
            "empty_document",
            "source contains no extractable text sections",
            source_path=snapshot.source_path,
        )
    extracted_characters = sum(len(section.content) for section in sections)
    if extracted_characters > MAX_EXTRACTED_CHARACTERS:
        raise DocumentParseError(
            "character_limit_exceeded",
            "extracted text exceeds the 2,000,000 character limit",
            source_path=snapshot.source_path,
        )
    return ParsedDocument(
        source_path=snapshot.source_path,
        media_type=_FORMAT_MEDIA_TYPES[format_name],
        document_title=str(document_title or "").strip()
        or Path(snapshot.source_path).stem,
        parser_version=PARSER_VERSIONS[format_name],
        parser_library=parser_library,
        parser_library_version=parser_library_version,
        source_sha256=source_sha256,
        snapshot_sha256=snapshot.snapshot_sha256,
        source_size_bytes=snapshot.size_bytes,
        sections=tuple(sections),
        extracted_characters=extracted_characters,
    )


def _append_section(
    sections: _ParsedSections,
    occurrence: dict[tuple[str, ...], int],
    *,
    title: str,
    heading_path: Sequence[str],
    content: str,
    locator: Mapping[str, str | int],
    source_path: str,
) -> None:
    normalized_content = normalize_chunk_content(content)
    if not normalized_content:
        return
    if len(sections) >= MAX_SECTIONS:
        raise DocumentParseError(
            "section_limit_exceeded",
            "extracted structure exceeds the 10,000 section limit",
            source_path=source_path,
        )
    projected_size = sections.extracted_characters + len(normalized_content)
    if projected_size > MAX_EXTRACTED_CHARACTERS:
        raise DocumentParseError(
            "character_limit_exceeded",
            "extracted text exceeds the 2,000,000 character limit",
            source_path=source_path,
        )
    normalized_path = tuple(str(item).strip() for item in heading_path if str(item).strip())
    key = normalized_path
    occurrence_index = occurrence.get(key, 0) + 1
    occurrence[key] = occurrence_index
    sections.append(
        ParsedSection(
            section_index=len(sections) + 1,
            title=title,
            heading_path=normalized_path,
            occurrence_index=occurrence_index,
            content=normalized_content,
            locator=locator,
        )
    )
    sections.extracted_characters = projected_size


def _markdown_sections(
    body: str,
    *,
    document_title: str,
    body_start_line: int,
    source_path: str,
) -> list[ParsedSection]:
    lines = body.splitlines()
    headings: list[tuple[int, int, str]] = []
    for line_index, line in enumerate(lines):
        match = _MARKDOWN_HEADING_PATTERN.match(line)
        if match is not None:
            headings.append(
                (
                    line_index,
                    len(match.group("level")),
                    match.group("title").strip(),
                )
            )
    sections = _ParsedSections()
    occurrence: dict[tuple[str, ...], int] = {}
    if headings:
        hierarchy: dict[int, str] = {}
        for heading_index, (line_index, level, heading) in enumerate(headings):
            hierarchy = {
                stored_level: title
                for stored_level, title in hierarchy.items()
                if stored_level < level
            }
            hierarchy[level] = heading
            content_end_exclusive = (
                headings[heading_index + 1][0]
                if heading_index + 1 < len(headings)
                else len(lines)
            )
            if level == 1:
                continue
            content_lines = lines[line_index + 1 : content_end_exclusive]
            content = "\n".join(content_lines).strip()
            if not content:
                continue
            heading_path_values = [
                hierarchy[stored_level]
                for stored_level in sorted(hierarchy)
                if stored_level <= level
            ]
            if (
                not heading_path_values
                or heading_path_values[0] != document_title
            ):
                heading_path_values.insert(0, document_title)
            first_relative, last_relative = _content_line_bounds(
                lines,
                line_index + 1,
                content_end_exclusive,
            )
            _append_section(
                sections,
                occurrence,
                title=heading,
                heading_path=heading_path_values,
                content=content,
                locator={
                    "type": "markdown_lines",
                    "heading_line": body_start_line + line_index,
                    "line_start": body_start_line + first_relative,
                    "line_end": body_start_line + last_relative,
                },
                source_path=source_path,
            )
    if sections:
        return sections

    cleaned = _strip_markdown_document_title(body, document_title).strip()
    if not cleaned:
        return []
    first_relative, last_relative = _content_line_bounds(lines, 0, len(lines))
    _append_section(
        sections,
        occurrence,
        title=document_title,
        heading_path=(document_title,),
        content=cleaned,
        locator={
            "type": "markdown_lines",
            "heading_line": body_start_line + first_relative,
            "line_start": body_start_line + first_relative,
            "line_end": body_start_line + last_relative,
        },
        source_path=source_path,
    )
    return sections


def _content_line_bounds(
    lines: Sequence[str],
    start: int,
    end: int,
) -> tuple[int, int]:
    nonempty = [index for index in range(start, end) if lines[index].strip()]
    if not nonempty:
        return start, max(start, end - 1)
    return nonempty[0], nonempty[-1]


def _split_front_matter(text: str) -> tuple[dict[str, Any], str, int]:
    match = _FRONT_MATTER_PATTERN.match(text)
    if match is None:
        return {}, text, 1
    metadata_values: dict[str, Any] = {}
    for raw_line in match.group("meta").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        metadata_values[key.strip()] = value.strip().strip("\"'")
    body_start_line = text[: match.end()].count("\n") + 1
    return metadata_values, text[match.end() :], body_start_line


def _first_markdown_heading(body: str) -> str:
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped.lstrip("#").strip()
    return ""


def _strip_markdown_document_title(body: str, document_title: str) -> str:
    lines = body.splitlines()
    if lines and lines[0].strip().lstrip("#").strip() == document_title:
        return "\n".join(lines[1:])
    return body


def _detect_format(snapshot: SourceSnapshot) -> str:
    extension = Path(snapshot.source_path).suffix.lower()
    if extension in _LEGACY_EXTENSIONS:
        raise DocumentParseError(
            "legacy_binary_format_unsupported",
            f"legacy {extension} files are not supported",
            source_path=snapshot.source_path,
        )
    extension_format = _EXTENSION_FORMATS.get(extension)
    media_format = _MEDIA_TYPE_FORMATS.get(snapshot.media_type or "")
    if extension_format and media_format and extension_format != media_format:
        raise DocumentParseError(
            "media_type_mismatch",
            "source extension and media type identify different formats",
            source_path=snapshot.source_path,
        )
    format_name = extension_format or media_format
    if format_name is None:
        raise DocumentParseError(
            "unsupported_format",
            "only Markdown, PDF, DOCX, PPTX, and HTML snapshots are supported",
            source_path=snapshot.source_path,
        )
    return format_name


def _validate_openxml_container(
    snapshot: SourceSnapshot,
    *,
    required_member: str,
) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(snapshot.content)) as archive:
            total_expanded = 0
            names: set[str] = set()
            for member_index, item in enumerate(archive.infolist(), start=1):
                if member_index > MAX_ARCHIVE_MEMBERS:
                    raise DocumentParseError(
                        "archive_member_limit_exceeded",
                        "Open XML source exceeds the 10,000 member limit",
                        source_path=snapshot.source_path,
                    )
                member_name = item.filename.replace("\\", "/")
                names.add(member_name)
                if item.flag_bits & 0x1:
                    raise DocumentParseError(
                        "encrypted_archive_unsupported",
                        "encrypted Open XML sources are not supported",
                        source_path=snapshot.source_path,
                    )
                if (
                    member_name.startswith("/")
                    or re.match(r"^[A-Za-z]:", member_name)
                    or ".." in member_name.split("/")
                ):
                    raise DocumentParseError(
                        "unsafe_archive_member",
                        "Open XML source contains an unsafe member path",
                        source_path=snapshot.source_path,
                    )
                total_expanded += item.file_size
                if total_expanded > MAX_EXPANDED_BYTES:
                    raise DocumentParseError(
                        "expanded_size_limit_exceeded",
                        "Open XML expansion exceeds the 100 MiB limit",
                        source_path=snapshot.source_path,
                    )
            if "[Content_Types].xml" not in names or required_member not in names:
                raise DocumentParseError(
                    "corrupt_document",
                    "Open XML container is missing required members",
                    source_path=snapshot.source_path,
                )
    except DocumentParseError:
        raise
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise DocumentParseError(
            "corrupt_document",
            "Open XML container could not be read",
            source_path=snapshot.source_path,
            detail=type(exc).__name__,
        ) from exc


def _decode_utf8(snapshot: SourceSnapshot) -> str:
    try:
        return snapshot.content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentParseError(
            "text_decode_error",
            "text snapshots must be UTF-8 encoded",
            source_path=snapshot.source_path,
        ) from exc


def _strict_source_path(value: str) -> str:
    if not value or "\x00" in value:
        raise DocumentParseError(
            "invalid_source_path",
            "source path must be a non-empty relative path",
            source_path=value,
        )
    slash_normalized = value.replace("\\", "/")
    if (
        slash_normalized.startswith("/")
        or re.match(r"^[A-Za-z]:", slash_normalized)
        or "://" in slash_normalized
        or ".." in slash_normalized.split("/")
    ):
        raise DocumentParseError(
            "invalid_source_path",
            "source path must be a safe relative path",
            source_path=value,
        )
    normalized = normalize_source_path(slash_normalized)
    if not normalized:
        raise DocumentParseError(
            "invalid_source_path",
            "source path must be a non-empty relative path",
            source_path=value,
        )
    return normalized


def _normalize_media_type(value: str | None) -> str | None:
    normalized = str(value or "").split(";", 1)[0].strip().lower()
    return normalized or None


def _distribution_version(distribution: str, source_path: str) -> str:
    try:
        return metadata.version(distribution)
    except metadata.PackageNotFoundError as exc:
        raise _dependency_error(distribution, source_path) from exc


def _dependency_error(distribution: str, source_path: str) -> DocumentParseError:
    return DocumentParseError(
        "parser_dependency_unavailable",
        f"required parser distribution {distribution} is unavailable",
        source_path=source_path,
    )


def _pdf_page_has_images(page: Any) -> bool:
    try:
        if len(page.images) > 0:
            return True
    except Exception:
        pass
    try:
        resources = page.get("/Resources") or {}
        xobjects = resources.get("/XObject")
        return bool(xobjects)
    except Exception:
        return False


def _docx_heading_level(style_name: str, style_id: str) -> int | None:
    for pattern, value in (
        (_DOCX_HEADING_STYLE_PATTERN, style_name),
        (_DOCX_HEADING_ID_PATTERN, style_id),
    ):
        match = pattern.match(value.strip())
        if match is not None:
            return int(match.group(1))
    return None


def _is_docx_title_style(style_name: str, style_id: str) -> bool:
    return style_name.strip().lower() == "title" or style_id.strip().lower() == "title"


def _hierarchical_path(
    document_title: str,
    hierarchy: Mapping[int, str],
) -> tuple[str, ...]:
    values = [
        hierarchy[level].strip()
        for level in sorted(hierarchy)
        if hierarchy[level].strip()
    ]
    if not values or values[0] != document_title:
        values.insert(0, document_title)
    return tuple(values)


def _docx_table_text(table: Any) -> str:
    rows = []
    for row in table.rows:
        cells = [normalize_chunk_content(cell.text or "") for cell in row.cells]
        if any(cells):
            rows.append(" | ".join(cells))
    return normalize_chunk_content("\n".join(rows))


def _pptx_shape_text(shape: Any) -> str:
    if getattr(shape, "has_table", False):
        rows = []
        for row in shape.table.rows:
            cells = [normalize_chunk_content(cell.text or "") for cell in row.cells]
            if any(cells):
                rows.append(" | ".join(cells))
        return normalize_chunk_content("\n".join(rows))
    if getattr(shape, "has_text_frame", False):
        return normalize_chunk_content(shape.text or "")
    return ""


def _first_content_line(value: str) -> str:
    for line in value.splitlines():
        normalized = line.strip()
        if normalized:
            return normalized[:160]
    return ""
