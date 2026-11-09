import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from phpp_shape_sync.normalizer import normalize, phpp_tool_available

pytestmark = pytest.mark.skipif(
    not phpp_tool_available(),
    reason="PHX_pyxl is neither installed nor checked out next to this repository (or at PHX_PYXL_SRC)",
)

FIXTURE_MARKDOWN = """\
# Field Map Test

!!! note "Locator pattern"
    test

---

## TestSheet

Worksheet key: `TESTKEY`

| Field Key | Label (`locator_string`) | Locator Col | Input Col | Row Offset | Unit | Options |
|-----------|-------------------------|-------------|-----------|------------|------|---------|
| `field_input` | Label A | A | B | 0 |  |  |
| `field_output` | Label B | A | B | 0 |  |  |
| `field_missing` | Label Missing | A | B | 0 |  |  |

### block_section

- Header locator: col `D`, string `"Block Header"`
- Entry locator: col `D`, string `"Entry Marker"`

| Field | Column |
|-------|--------|
| `col_a` | E |

**Configuration:**

- `some_named_range` (named_range): `DoesNotExist`

---

## MissingSheet

Worksheet key: `MISSINGKEY`

| Field Key | Label (`locator_string`) | Locator Col | Input Col | Row Offset | Unit | Options |
|-----------|-------------------------|-------------|-----------|------------|------|---------|
| `other_field` | Other Label | A | B | 0 |  |  |

---
"""


@pytest.fixture
def fixture_paths(tmp_path):
    from openpyxl import Workbook

    map_path = tmp_path / "candidate.md"
    map_path.write_text(FIXTURE_MARKDOWN, encoding="utf-8")

    wb = Workbook()
    ws = wb.active
    ws.title = "TESTSHEET"  # differs in case from the markdown heading "TestSheet"
    ws["A1"] = "Label A"
    ws["B1"] = 42  # literal -- field_input should resolve to (input)
    ws["A2"] = "Label B"
    ws["B2"] = "=A1+1"  # formula -- field_output should resolve to (output)
    # field_missing's "Label Missing" is deliberately absent from the sheet.
    ws["D1"] = "Block Header"
    ws["D2"] = "Entry Marker"
    ws["E2"] = "some value"

    xlsx_path = tmp_path / "representative.xlsx"
    wb.save(xlsx_path)

    return map_path, xlsx_path


def test_sheet_name_corrected_case_insensitively(fixture_paths):
    map_path, xlsx_path = fixture_paths
    text, report = normalize(map_path, xlsx_path)

    assert report.sheets_renamed == {"TestSheet": "TESTSHEET"}
    assert "## TESTSHEET" in text
    assert (
        '<!-- normalized: renamed from "TestSheet" to match workbook sheet "TESTSHEET" -->' in text
    )


def test_literal_cell_tagged_input(fixture_paths):
    map_path, xlsx_path = fixture_paths
    text, report = normalize(map_path, xlsx_path)

    assert "TESTKEY.field_input" in report.fields_tagged_input
    assert "| `field_input` (input) | Label A |" in text


def test_formula_cell_tagged_output(fixture_paths):
    map_path, xlsx_path = fixture_paths
    text, report = normalize(map_path, xlsx_path)

    assert "TESTKEY.field_output" in report.fields_tagged_output
    assert "| `field_output` (output) | Label B |" in text


def test_missing_label_left_untagged_and_flagged(fixture_paths):
    map_path, xlsx_path = fixture_paths
    text, report = normalize(map_path, xlsx_path)

    assert "TESTKEY.field_missing" in report.fields_unresolved
    # Untagged -- no (input)/(output) inserted for a field that couldn't be found.
    assert "| `field_missing` | Label Missing |" in text
    assert "field `field_missing`: locator not found" in text


def test_missing_sheet_flagged_and_fields_untouched(fixture_paths):
    map_path, xlsx_path = fixture_paths
    text, report = normalize(map_path, xlsx_path)

    assert "MissingSheet" in report.sheets_not_found
    assert "<!-- normalized: sheet not found in workbook -->" in text
    # No crash, no tag applied to a field in a worksheet whose sheet doesn't exist.
    assert "| `other_field` (input) |" not in text
    assert "| `other_field` (output) |" not in text


def test_resolvable_block_locators_not_flagged(fixture_paths):
    map_path, xlsx_path = fixture_paths
    _, report = normalize(map_path, xlsx_path)

    assert report.locators_unresolved == []


def test_unresolved_named_range_flagged(fixture_paths):
    map_path, xlsx_path = fixture_paths
    text, report = normalize(map_path, xlsx_path)

    assert "TESTKEY.block_section.some_named_range (named_range: DoesNotExist)" in (
        report.named_ranges_unresolved
    )
    assert "not defined in workbook" in text


def test_normalized_output_still_parses(fixture_paths):
    map_path, xlsx_path = fixture_paths
    text, _ = normalize(map_path, xlsx_path)

    out_file = map_path.parent / "normalized.md"
    out_file.write_text(text, encoding="utf-8")

    from phpp_tool.map_parser import parse_field_map

    result = parse_field_map(out_file)
    assert set(result) == {"TESTKEY", "MISSINGKEY"}
    assert result["TESTKEY"]["fields"]["field_input"]["io"] == "input"
    assert result["TESTKEY"]["fields"]["field_output"]["io"] == "output"


# ---------------------------------------------------------------------------
# Dispatch-precedence fix: a header_locator that reader.py's real dispatch
# never actually consults (because entry_row_start overrides it, mirroring
# CLIMATE.ud_block) must not be flagged, while one that's still genuinely
# consulted for a non-blocking cross-check must be reported as "soft", not
# "unresolved".
# ---------------------------------------------------------------------------

FUZZY_MARKDOWN = """\
# Fuzzy Fix Test

---

## FuzzySheet

Worksheet key: `FUZZYKEY`

| Field Key | Label (`locator_string`) | Locator Col | Input Col | Row Offset | Unit | Options |
|-----------|-------------------------|-------------|-----------|------------|------|---------|
| `field_close` | Labl Close Match | A | B | 0 |  |  |
| `field_ambiguous` | Label Ambig X | A | B | 0 |  |  |

### dispatch_section

- Header locator: col `D`, string `"Never Searched Header"`
- `start_row` (literal): `5`

| Field | Column |
|-------|--------|
| `col_a` | E |

### soft_section

- Header locator: col `D`, string `"Soft Header"`
- Entry locator: col `D`, string `"Soft Entry Marker Wrong"`
- `entry_row_start` (literal): `10`

| Field | Column |
|-------|--------|
| `col_b` | E |

---
"""


@pytest.fixture
def fuzzy_fixture_paths(tmp_path):
    from openpyxl import Workbook

    map_path = tmp_path / "fuzzy_candidate.md"
    map_path.write_text(FUZZY_MARKDOWN, encoding="utf-8")

    wb = Workbook()
    ws = wb.active
    ws.title = "FuzzySheet"
    ws["A1"] = "Label Close Match"  # markdown has a typo: "Labl Close Match"
    ws["B1"] = 1
    ws["A2"] = "Label Ambig One"
    ws["B2"] = 2
    ws["A3"] = "Label Ambig Two"
    ws["B3"] = 3
    ws["D1"] = "Soft Header"
    # D-column deliberately has no "Soft Entry Marker Wrong" text anywhere --
    # the entry_locator search for soft_section is expected to fail.

    xlsx_path = tmp_path / "fuzzy_representative.xlsx"
    wb.save(xlsx_path)

    return map_path, xlsx_path


def test_dispatch_precedence_skips_unused_header_locator(fuzzy_fixture_paths):
    map_path, xlsx_path = fuzzy_fixture_paths
    text, report = normalize(map_path, xlsx_path)

    # dispatch_section's header_locator is never actually consulted by
    # reader.py's real read path once `start_row` (-> entry_row_start) is
    # present with no entry_locator -- must not be flagged at all.
    assert "FUZZYKEY.dispatch_section (header)" not in report.locators_unresolved
    assert "FUZZYKEY.dispatch_section (header)" not in report.locators_soft_mismatch
    # The exact phrasing used for a flagged locator -- must never appear for
    # dispatch_section, whose header_locator is genuinely unused.
    assert "section `dispatch_section`:" not in text


def test_dispatch_precedence_reports_soft_mismatch_not_hard_failure(fuzzy_fixture_paths):
    map_path, xlsx_path = fuzzy_fixture_paths
    _, report = normalize(map_path, xlsx_path)

    # soft_section's entry_locator string is genuinely wrong and does fail
    # to resolve, but entry_row_start is present, so the real reader.py only
    # treats this as a non-blocking staleness warning -- must land in the
    # soft bucket, not be reported as a hard "unresolved" failure.
    assert "FUZZYKEY.soft_section (entry)" in report.locators_soft_mismatch
    assert "FUZZYKEY.soft_section (entry)" not in report.locators_unresolved


def test_suggest_fixes_off_by_default_leaves_typo_unresolved(fuzzy_fixture_paths):
    map_path, xlsx_path = fuzzy_fixture_paths
    text, report = normalize(map_path, xlsx_path)  # suggest_fixes defaults to False

    assert "FUZZYKEY.field_close" in report.fields_unresolved
    assert report.fields_autofixed == []
    assert "| `field_close` | Labl Close Match |" in text


def test_suggest_fixes_autofixes_unambiguous_high_confidence_typo(fuzzy_fixture_paths):
    map_path, xlsx_path = fuzzy_fixture_paths
    text, report = normalize(map_path, xlsx_path, suggest_fixes=True)

    assert "FUZZYKEY.field_close" in report.fields_tagged_input
    assert any(n.startswith("FUZZYKEY.field_close:") for n in report.fields_autofixed)
    assert "| `field_close` (input) | Label Close Match |" in text
    assert "auto-fixed via fuzzy match" in text


def test_suggest_fixes_does_not_autofix_ambiguous_candidates(fuzzy_fixture_paths):
    map_path, xlsx_path = fuzzy_fixture_paths
    text, report = normalize(map_path, xlsx_path, suggest_fixes=True)

    # Two similarly-scored candidates ("Label Ambig One" / "Label Ambig Two")
    # -- must not silently pick one; stays unresolved with both surfaced.
    assert "FUZZYKEY.field_ambiguous" in report.fields_unresolved
    assert not any(n.startswith("FUZZYKEY.field_ambiguous:") for n in report.fields_autofixed)
    assert "similar:" in text
    assert "Label Ambig One" in text
    assert "Label Ambig Two" in text


def test_suggest_fixes_output_still_parses(fuzzy_fixture_paths):
    map_path, xlsx_path = fuzzy_fixture_paths
    text, _ = normalize(map_path, xlsx_path, suggest_fixes=True)

    out_file = map_path.parent / "fuzzy_normalized.md"
    out_file.write_text(text, encoding="utf-8")

    from phpp_tool.map_parser import parse_field_map

    result = parse_field_map(out_file)
    assert result["FUZZYKEY"]["fields"]["field_close"]["io"] == "input"


def test_rewrite_field_label_writes_new_label_raw_not_escaped():
    """The new label must be written as a raw `|`, never escaped as `\\|` --
    map_parser.py already tolerates and correctly reconstructs a genuine
    pipe in a label (see renderer.py's _render_pattern_a_table), so
    escaping would just leave a stray backslash on reparse.
    """
    from phpp_shape_sync.normalizer import _rewrite_field_label

    chunk = [
        "## Test",
        "",
        "| Field Key | Label | Locator Col | Input Col | Row Offset | Unit | Options |",
        "|---|---|---|---|---|---|---|",
        "| `phi_certification_class` | Old Label | T | T | 1 |  | opts |",
    ]
    changed = _rewrite_field_label(
        chunk, "phi_certification_class", "Class | Primary energy method"
    )

    assert changed
    assert (
        chunk[4]
        == "| `phi_certification_class` | Class | Primary energy method | T | T | 1 |  | opts |"
    )


def test_rewrite_field_label_handles_preexisting_raw_pipe_in_old_label():
    """Regression test: an OLD label that already contains a raw, unescaped
    `|` (the real-world `phi_certification_class` case, once `generate`
    stopped escaping it) must not be mistaken for a cell boundary -- the
    row's column count must be preserved after rewriting.
    """
    from phpp_shape_sync.normalizer import _rewrite_field_label

    chunk = [
        "## Test",
        "",
        "| Field Key | Label | Locator Col | Input Col | Row Offset | Unit | Options |",
        "|---|---|---|---|---|---|---|",
        "| `phi_certification_class` (input) | Class | Primary energy method | T | T | 1 |  | opts |",
    ]
    changed = _rewrite_field_label(
        chunk, "phi_certification_class", "Class | Primary energy method (fixed)"
    )

    assert changed
    assert chunk[4] == (
        "| `phi_certification_class` (input) | Class | Primary energy method (fixed) "
        "| T | T | 1 |  | opts |"
    )


def test_rewrite_field_label_handles_legacy_escaped_pipe_in_old_label():
    """Backward-compatibility check: a file generated before this fix may
    still have an escaped `\\|` in an old label -- must still find the real
    cell boundary correctly.
    """
    from phpp_shape_sync.normalizer import _rewrite_field_label

    chunk = [
        "## Test",
        "",
        "| Field Key | Label | Locator Col | Input Col | Row Offset | Unit | Options |",
        "|---|---|---|---|---|---|---|",
        "| `phi_certification_class` (input) | Class \\| Primary energy method | T | T | 1 |  | opts |",
    ]
    changed = _rewrite_field_label(
        chunk, "phi_certification_class", "Class | Primary energy method"
    )

    assert changed
    assert chunk[4] == (
        "| `phi_certification_class` (input) | Class | Primary energy method "
        "| T | T | 1 |  | opts |"
    )
