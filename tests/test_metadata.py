import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from phpp_shape_sync.metadata import extract_metadata, render_metadata_block, upsert_metadata_block

SAMPLE_TEXT = (
    "# PHPP Field Mapping Reference — EN_10_6IP (generated)\n"
    "\n"
    "Some prose.\n"
    "\n"
    "---\n"
    "\n"
    "## Verification\n"
)


def test_extract_metadata_returns_empty_dict_when_no_block_present():
    assert extract_metadata(SAMPLE_TEXT) == {}
    assert extract_metadata("") == {}


def test_render_metadata_block_format():
    block = render_metadata_block(
        {"source_version": "EN_10_6IP", "generated_at": "2026-07-02T18:50:42Z"}
    )
    assert block == (
        "<!-- phpp-shape-sync metadata\n"
        "     source_version: EN_10_6IP\n"
        "     generated_at: 2026-07-02T18:50:42Z\n"
        "-->"
    )


def test_upsert_inserts_block_after_title_when_none_exists():
    text = upsert_metadata_block(SAMPLE_TEXT, {"source_version": "EN_10_6IP"})
    lines = text.splitlines()
    assert lines[0] == "# PHPP Field Mapping Reference — EN_10_6IP (generated)"
    assert lines[1] == ""
    assert lines[2] == "<!-- phpp-shape-sync metadata"
    assert extract_metadata(text) == {"source_version": "EN_10_6IP"}
    # Original content is otherwise untouched.
    assert "## Verification" in text
    assert "Some prose." in text


def test_upsert_inserts_at_top_when_no_title_line():
    text = upsert_metadata_block("## Verification\n", {"source_version": "EN_10_6IP"})
    assert text.startswith("<!-- phpp-shape-sync metadata")
    assert extract_metadata(text) == {"source_version": "EN_10_6IP"}


def test_upsert_merges_into_existing_block_without_duplicating():
    text = upsert_metadata_block(
        SAMPLE_TEXT, {"source_version": "EN_10_6IP", "generated_at": "2026-07-02T18:50:42Z"}
    )
    text2 = upsert_metadata_block(
        text,
        {"normalized_at": "2026-07-02T19:00:00Z", "normalized_against": "/foo/Example_IP.xlsx"},
    )

    assert text2.count("<!-- phpp-shape-sync metadata") == 1
    assert extract_metadata(text2) == {
        "source_version": "EN_10_6IP",
        "generated_at": "2026-07-02T18:50:42Z",
        "normalized_at": "2026-07-02T19:00:00Z",
        "normalized_against": "/foo/Example_IP.xlsx",
    }
    # generate-time fields survive the normalize-time update untouched.
    assert "## Verification" in text2


def test_upsert_overwrites_a_field_that_already_existed():
    text = upsert_metadata_block(SAMPLE_TEXT, {"generated_at": "2026-07-02T18:50:42Z"})
    text2 = upsert_metadata_block(text, {"generated_at": "2026-07-03T09:00:00Z"})
    assert extract_metadata(text2) == {"generated_at": "2026-07-03T09:00:00Z"}
    assert text2.count("generated_at") == 1


def test_full_generate_then_normalize_round_trip_shape():
    """Simulates the real generate -> normalize sequence end to end."""
    generated = upsert_metadata_block(
        SAMPLE_TEXT,
        {
            "source_version": "EN_10_6IP",
            "source_commit_sha": "6e248142dffe9241dc5ef0d80d63ce2a7c084162",
            "source_commit_date": "2025-09-30T12:17:31Z",
            "generated_at": "2026-07-02T18:50:42Z",
        },
    )
    normalized = upsert_metadata_block(
        generated,
        {
            "normalized_at": "2026-07-02T18:51:10Z",
            "normalized_against": "/Users/smini/Documents/Coding/PHX_pyxl/Data/Example_IP.xlsx",
            "normalized_workbook_mtime": "2026-06-29T18:03:10Z",
        },
    )

    fields = extract_metadata(normalized)
    assert fields["source_version"] == "EN_10_6IP"
    assert fields["source_commit_sha"] == "6e248142dffe9241dc5ef0d80d63ce2a7c084162"
    assert fields["normalized_against"].endswith("Example_IP.xlsx")
    assert normalized.count("<!-- phpp-shape-sync metadata") == 1
