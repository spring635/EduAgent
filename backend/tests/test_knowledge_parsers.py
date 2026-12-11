import io
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import knowledge_parsers as parsers
from app.services.knowledge_evidence_identity import compute_content_sha256
from app.services.knowledge_parsers import DocumentParseError
from app.services.knowledge_parsers import EXPECTED_LIBRARY_VERSIONS
from app.services.knowledge_parsers import MARKDOWN_PARSER_VERSION
from app.services.knowledge_parsers import PARSER_CONTRACT_VERSION
from app.services.knowledge_parsers import PARSER_VERSIONS
from app.services.knowledge_parsers import SUPPORTED_PARSER_VERSIONS
from app.services.knowledge_parsers import SourceSnapshot
from app.services.knowledge_parsers import is_supported_parser_version
from app.services.knowledge_parsers import parse_document
from app.services.knowledge_parsers import parse_local_document
from app.services.knowledge_parsers import parser_signature
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase


def _pdf_bytes(*, text: str | None = None, image_only: bool = False) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject
    from pypdf.generic import DictionaryObject
    from pypdf.generic import NameObject
    from pypdf.generic import NumberObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    resources = DictionaryObject()
    if text:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        resources[NameObject("/Font")] = DictionaryObject(
            {NameObject("/F1"): writer._add_object(font)}
        )
        content = DecodedStreamObject()
        content.set_data(
            f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
        )
        page.replace_contents(content)
    if image_only:
        image = DecodedStreamObject()
        image.set_data(b"\x00")
        image.update(
            {
                NameObject("/Type"): NameObject("/XObject"),
                NameObject("/Subtype"): NameObject("/Image"),
                NameObject("/Width"): NumberObject(1),
                NameObject("/Height"): NumberObject(1),
                NameObject("/ColorSpace"): NameObject("/DeviceGray"),
                NameObject("/BitsPerComponent"): NumberObject(8),
            }
        )
        resources[NameObject("/XObject")] = DictionaryObject(
            {NameObject("/Image1"): writer._add_object(image)}
        )
    if resources:
        page[NameObject("/Resources")] = resources
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def _encrypted_pdf_bytes() -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.encrypt("test-password")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def _docx_bytes() -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("DOCX Demo", level=0)
    document.add_heading("Grounding", level=1)
    document.add_paragraph("Keep paragraph provenance.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Key"
    table.cell(0, 1).text = "Value"
    table.cell(1, 0).text = "mode"
    table.cell(1, 1).text = "offline"
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _empty_docx_bytes() -> bytes:
    from docx import Document

    output = io.BytesIO()
    Document().save(output)
    return output.getvalue()


def _pptx_bytes() -> bytes:
    from pptx import Presentation

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "Retrieval"
    slide.placeholders[1].text = "Keep the exact retrieved evidence."
    slide.notes_slide.notes_text_frame.text = "Explain the source anchor."
    output = io.BytesIO()
    presentation.save(output)
    return output.getvalue()


def _empty_pptx_bytes() -> bytes:
    from pptx import Presentation

    output = io.BytesIO()
    Presentation().save(output)
    return output.getvalue()


def _assert_parse_error(
    code: str,
    snapshot: SourceSnapshot,
) -> DocumentParseError:
    with pytest.raises(DocumentParseError) as captured:
        parse_document(snapshot)
    assert captured.value.code == code
    assert captured.value.sections == ()
    assert captured.value.to_dict()["section_count"] == 0
    return captured.value


def test_source_snapshot_normalizes_local_path_and_captures_raw_hash(tmp_path):
    source = tmp_path / "demo.md"
    source.write_bytes(b"# Demo\n\nBody.\n")

    snapshot = SourceSnapshot.from_file(
        source,
        source_path=r"nested\demo.md",
        media_type="text/markdown; charset=utf-8",
        source_version=" source-v1 ",
    )

    assert snapshot.source_path == "nested/demo.md"
    assert snapshot.media_type == "text/markdown"
    assert snapshot.source_version == "source-v1"
    assert snapshot.size_bytes == len(snapshot.content)
    assert len(snapshot.snapshot_sha256) == 64
    assert parse_local_document(source).source_path == "demo.md"


@pytest.mark.parametrize(
    "source_path",
    ["", "../demo.md", "/absolute.md", r"C:\demo.md", "https://example.test/x.md"],
)
def test_source_snapshot_rejects_unsafe_or_nonlocal_paths(source_path):
    with pytest.raises(DocumentParseError) as captured:
        SourceSnapshot(source_path=source_path, content=b"text")

    assert captured.value.code == "invalid_source_path"
    assert captured.value.sections == ()


def test_source_snapshot_reports_a_missing_local_source(tmp_path):
    missing = tmp_path / "missing.md"

    with pytest.raises(DocumentParseError) as captured:
        SourceSnapshot.from_file(missing)

    assert captured.value.code == "source_missing"
    assert captured.value.sections == ()


def test_source_snapshot_from_file_uses_bounded_read(monkeypatch, tmp_path):
    source = tmp_path / "bounded.md"
    source.write_bytes(b"12345")
    monkeypatch.setattr(parsers, "MAX_SOURCE_BYTES", 4)
    original_stat = Path.stat
    stat_calls = 0

    def staged_stat(path, *args, **kwargs):
        nonlocal stat_calls
        actual = original_stat(path, *args, **kwargs)
        if path == source:
            stat_calls += 1
            if stat_calls <= 2:
                return SimpleNamespace(
                    st_size=4,
                    st_mtime_ns=actual.st_mtime_ns,
                    st_mode=actual.st_mode,
                )
        return actual

    def unbounded_read_forbidden(*_args, **_kwargs):
        raise AssertionError("from_file must not call Path.read_bytes")

    monkeypatch.setattr(Path, "stat", staged_stat)
    monkeypatch.setattr(Path, "read_bytes", unbounded_read_forbidden)

    with pytest.raises(DocumentParseError) as captured:
        SourceSnapshot.from_file(source)

    assert captured.value.code == "source_too_large"
    assert captured.value.sections == ()
    assert stat_calls >= 3


def test_markdown_keeps_v2_heading_occurrence_and_line_anchors():
    raw = b"""---
title: RAG Demo
---
# RAG Demo

## Evaluation

First result.

## Evaluation

Second result.
"""

    parsed = parse_document(SourceSnapshot("nested\\rag.md", raw))

    assert parsed.contract_version == PARSER_CONTRACT_VERSION
    assert parsed.parser_version == MARKDOWN_PARSER_VERSION
    assert parsed.parser_library == "eduagent"
    assert parsed.source_sha256 == compute_content_sha256(raw.decode("utf-8"))
    assert parsed.snapshot_sha256 != parsed.source_sha256
    assert [section.heading_path for section in parsed.sections] == [
        ("RAG Demo", "Evaluation"),
        ("RAG Demo", "Evaluation"),
    ]
    assert [section.occurrence_index for section in parsed.sections] == [1, 2]
    assert [section.content for section in parsed.sections] == [
        "First result.",
        "Second result.",
    ]
    assert parsed.sections[0].locator == {
        "type": "markdown_lines",
        "heading_line": 6,
        "line_start": 8,
        "line_end": 8,
    }
    assert parsed.sections[1].locator["heading_line"] == 10
    assert parsed.to_dict()["section_count"] == 2
    with pytest.raises(TypeError):
        parsed.sections[0].locator["line_start"] = 999


def test_markdown_without_subheadings_preserves_v2_fallback():
    parsed = parse_document(
        SourceSnapshot("plain.md", b"# Plain\n\nFallback body.\n")
    )

    assert parsed.document_title == "Plain"
    assert parsed.sections[0].heading_path == ("Plain",)
    assert parsed.sections[0].content == "Fallback body."


def test_markdown_sections_match_existing_v2_canonical_parser(tmp_path):
    raw = b"""---
title: Compatibility
---
# Compatibility

## Nested

First.

### Child

Second.

## Nested

Third.
"""
    source = tmp_path / "compat.md"
    source.write_bytes(raw)

    parsed = parse_local_document(source)
    legacy_chunks, _manifest = MarkdownKnowledgeBase(tmp_path)._load_knowledge()

    assert [
        (
            section.heading_path,
            section.occurrence_index,
            section.content,
            section.content_sha256,
        )
        for section in parsed.sections
    ] == [
        (
            tuple(chunk.heading_path),
            chunk.occurrence_index,
            chunk.content,
            chunk.content_sha256,
        )
        for chunk in legacy_chunks
    ]
    assert parsed.source_sha256 == legacy_chunks[0].source_sha256
    assert all(chunk.parser_version == parsed.parser_version for chunk in legacy_chunks)


def test_pdf_extracts_page_text_with_one_based_page_anchor():
    raw = _pdf_bytes(text="Hello PDF")

    first = parse_document(SourceSnapshot("guide.pdf", raw))
    second = parse_document(SourceSnapshot("guide.pdf", raw))

    assert first == second
    assert first.parser_version == "pdf-page-v1"
    assert first.parser_library == "pypdf"
    assert first.parser_library_version == "6.14.2"
    assert first.sections[0].content == "Hello PDF"
    assert first.sections[0].locator == {"type": "pdf_page", "page": 1}


def test_pdf_blank_scanned_encrypted_and_corrupt_fail_explicitly():
    _assert_parse_error(
        "empty_document",
        SourceSnapshot("blank.pdf", _pdf_bytes()),
    )
    _assert_parse_error(
        "scanned_pdf_unsupported",
        SourceSnapshot("scan.pdf", _pdf_bytes(image_only=True)),
    )
    _assert_parse_error(
        "encrypted_pdf",
        SourceSnapshot("secret.pdf", _encrypted_pdf_bytes()),
    )
    _assert_parse_error(
        "corrupt_document",
        SourceSnapshot("broken.pdf", b"%PDF-not-a-document"),
    )


def test_pdf_page_limit_is_fail_closed(monkeypatch):
    monkeypatch.setattr(parsers, "MAX_PAGES_OR_SLIDES", 0)

    _assert_parse_error(
        "page_limit_exceeded",
        SourceSnapshot("guide.pdf", _pdf_bytes(text="text")),
    )


@pytest.mark.parametrize("failure_mode", ["cumulative_bytes", "reader_limit"])
def test_pdf_expanded_content_limit_is_fail_closed_before_text_extraction(
    monkeypatch,
    failure_mode,
):
    import pypdf
    from pypdf.errors import LimitReachedError

    class FakeContents:
        def get_data(self):
            if failure_mode == "reader_limit":
                raise LimitReachedError("bounded decompression stopped")
            return b"12345"

    class FakePage:
        def get_contents(self):
            return FakeContents()

        def extract_text(self):
            raise AssertionError("text extraction must not run past expansion gate")

    class FakeReader:
        is_encrypted = False
        metadata = None
        pages = [FakePage()]

    monkeypatch.setattr(pypdf, "PdfReader", lambda *_args, **_kwargs: FakeReader())
    monkeypatch.setattr(parsers, "MAX_EXPANDED_BYTES", 4)

    _assert_parse_error(
        "expanded_size_limit_exceeded",
        SourceSnapshot("bounded.pdf", b"%PDF"),
    )


def test_docx_extracts_heading_paragraph_and_table_anchors():
    raw = _docx_bytes()

    parsed = parse_document(SourceSnapshot("docs/demo.docx", raw))

    assert parsed.parser_version == "docx-structure-v1"
    assert parsed.parser_library == "python-docx"
    assert parsed.parser_library_version == "1.2.0"
    assert parsed.document_title == "DOCX Demo"
    assert [section.heading_path for section in parsed.sections] == [
        ("DOCX Demo", "Grounding"),
        ("DOCX Demo", "Grounding"),
    ]
    assert parsed.sections[0].locator == {
        "type": "docx_paragraph",
        "paragraph": 3,
    }
    assert parsed.sections[1].locator == {"type": "docx_table", "table": 1}
    assert "mode | offline" in parsed.sections[1].content


def test_docx_corruption_and_expansion_limit_are_explicit(monkeypatch):
    _assert_parse_error(
        "corrupt_document",
        SourceSnapshot("broken.docx", b"not-a-zip"),
    )

    monkeypatch.setattr(parsers, "MAX_EXPANDED_BYTES", 100)
    _assert_parse_error(
        "expanded_size_limit_exceeded",
        SourceSnapshot("large.docx", _docx_bytes()),
    )


def test_openxml_archive_member_limit_is_fail_closed(monkeypatch):
    monkeypatch.setattr(parsers, "MAX_ARCHIVE_MEMBERS", 1)

    _assert_parse_error(
        "archive_member_limit_exceeded",
        SourceSnapshot("many-members.docx", _docx_bytes()),
    )


def test_pptx_extracts_shape_and_speaker_note_anchors():
    raw = _pptx_bytes()

    parsed = parse_document(SourceSnapshot("slides/demo.pptx", raw))

    assert parsed.parser_version == "pptx-slide-v1"
    assert parsed.parser_library == "python-pptx"
    assert parsed.parser_library_version == "1.0.2"
    assert [section.locator["type"] for section in parsed.sections] == [
        "pptx_shape",
        "pptx_notes",
    ]
    assert parsed.sections[0].locator == {
        "type": "pptx_shape",
        "slide": 1,
        "shape": 2,
    }
    assert parsed.sections[0].heading_path == ("demo", "Retrieval")
    assert parsed.sections[1].content == "Explain the source anchor."


def test_pptx_slide_limit_is_fail_closed(monkeypatch):
    monkeypatch.setattr(parsers, "MAX_PAGES_OR_SLIDES", 0)

    _assert_parse_error(
        "slide_limit_exceeded",
        SourceSnapshot("slides.pptx", _pptx_bytes()),
    )


def test_html_uses_only_snapshot_and_removes_dangerous_content(monkeypatch):
    def network_forbidden(*_args, **_kwargs):
        raise AssertionError("parser attempted network access")

    monkeypatch.setattr(socket, "create_connection", network_forbidden)
    monkeypatch.setattr(socket, "socket", network_forbidden)
    html = b"""<!doctype html>
<html>
  <head><title>Local HTML</title><script>secret script</script></head>
  <body>
    <h1>Grounding</h1>
    <p>Safe local paragraph.</p>
    <iframe src="https://example.test/">remote frame text</iframe>
    <form><p>unsafe form text</p></form>
    <img src="https://example.test/image.png">
  </body>
</html>"""

    parsed = parse_document(SourceSnapshot("snapshot.html", html))

    assert parsed.parser_version == "html-structure-v1"
    assert parsed.parser_library == "beautifulsoup4"
    assert parsed.parser_library_version == "4.15.0"
    assert parsed.sections[0].heading_path == ("Local HTML", "Grounding")
    assert parsed.sections[0].content == "Safe local paragraph."
    serialized = str(parsed.to_dict())
    assert "secret script" not in serialized
    assert "remote frame" not in serialized
    assert "unsafe form" not in serialized
    assert "example.test" not in serialized


def test_all_five_parser_routes_complete_with_network_sockets_forbidden(monkeypatch):
    snapshots = [
        SourceSnapshot("offline.md", b"# Offline\n\nLocal markdown."),
        SourceSnapshot("offline.pdf", _pdf_bytes(text="Local PDF")),
        SourceSnapshot("offline.docx", _docx_bytes()),
        SourceSnapshot("offline.pptx", _pptx_bytes()),
        SourceSnapshot(
            "offline.html",
            b"<html><body><h1>Offline</h1><p>Local HTML</p></body></html>",
        ),
    ]

    def network_forbidden(*_args, **_kwargs):
        raise AssertionError("parser attempted network access")

    monkeypatch.setattr(socket, "create_connection", network_forbidden)
    monkeypatch.setattr(socket, "socket", network_forbidden)

    parsed = [parse_document(snapshot) for snapshot in snapshots]
    repeated = [parse_document(snapshot) for snapshot in snapshots]

    assert [document.parser_version for document in parsed] == [
        "markdown-heading-v2",
        "pdf-page-v1",
        "docx-structure-v1",
        "pptx-slide-v1",
        "html-structure-v1",
    ]
    assert all(document.sections for document in parsed)
    assert repeated == parsed


def test_html_empty_snapshot_fails_without_partial_sections():
    _assert_parse_error(
        "empty_document",
        SourceSnapshot("empty.html", b"<html><script>only unsafe</script></html>"),
    )


def test_all_five_formats_fail_closed_when_no_text_is_extractable():
    snapshots = [
        SourceSnapshot("empty.md", b"\n"),
        SourceSnapshot("empty.pdf", _pdf_bytes()),
        SourceSnapshot("empty.docx", _empty_docx_bytes()),
        SourceSnapshot("empty.pptx", _empty_pptx_bytes()),
        SourceSnapshot("empty.html", b"<html><body></body></html>"),
    ]

    for snapshot in snapshots:
        _assert_parse_error("empty_document", snapshot)


def test_large_html_node_count_hits_linear_section_gate(monkeypatch):
    monkeypatch.setattr(parsers, "MAX_SECTIONS", 3)
    html = b"<html><body><p>1</p><p>2</p><p>3</p><p>4</p></body></html>"

    _assert_parse_error(
        "section_limit_exceeded",
        SourceSnapshot("many-nodes.html", html),
    )


@pytest.mark.parametrize("source_path", ["legacy.doc", "legacy.ppt"])
def test_legacy_binary_office_formats_are_explicitly_unsupported(source_path):
    _assert_parse_error(
        "legacy_binary_format_unsupported",
        SourceSnapshot(source_path, b"legacy"),
    )


def test_size_and_character_limits_fail_without_partial_sections(monkeypatch):
    monkeypatch.setattr(parsers, "MAX_SOURCE_BYTES", 3)
    _assert_parse_error(
        "source_too_large",
        SourceSnapshot("large.md", b"1234"),
    )

    monkeypatch.setattr(parsers, "MAX_SOURCE_BYTES", 1024)
    monkeypatch.setattr(parsers, "MAX_EXTRACTED_CHARACTERS", 3)
    _assert_parse_error(
        "character_limit_exceeded",
        SourceSnapshot("text.md", b"# Text\n\n1234"),
    )


def test_format_mismatch_and_unknown_format_are_explicit():
    _assert_parse_error(
        "media_type_mismatch",
        SourceSnapshot("doc.pdf", b"text", media_type="text/html"),
    )
    _assert_parse_error(
        "unsupported_format",
        SourceSnapshot("doc.txt", b"text/plain"),
    )


def test_parser_signature_and_allowlist_report_actual_pinned_versions():
    signature = parser_signature()

    assert SUPPORTED_PARSER_VERSIONS == frozenset(PARSER_VERSIONS.values())
    assert all(
        is_supported_parser_version(version)
        for version in SUPPORTED_PARSER_VERSIONS
    )
    assert not is_supported_parser_version("forged-parser-v999")
    assert not is_supported_parser_version(None)
    assert signature["markdown"] == {
        "contract_version": PARSER_CONTRACT_VERSION,
        "parser_version": MARKDOWN_PARSER_VERSION,
        "parser_library": "eduagent",
        "parser_library_version": MARKDOWN_PARSER_VERSION,
    }
    for format_name, distribution in {
        "pdf": "pypdf",
        "docx": "python-docx",
        "pptx": "python-pptx",
        "html": "beautifulsoup4",
    }.items():
        assert signature[format_name]["parser_library"] == distribution
        assert (
            signature[format_name]["parser_library_version"]
            == EXPECTED_LIBRARY_VERSIONS[distribution]
        )
