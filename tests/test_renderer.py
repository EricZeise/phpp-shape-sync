import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from phpp_shape_sync.renderer import render_shape

FIXTURES = Path(__file__).resolve().parent / "fixtures"
_MAP_PARSER_SRC = Path("/Users/smini/Documents/Coding/PHX_pyxl/src")


@pytest.fixture
def mini_markdown() -> str:
    data = json.loads((FIXTURES / "mini_shape.json").read_text())
    return render_shape(data, "TEST_VERSION")


def test_pattern_a_label_anchored_table(mini_markdown: str) -> None:
    assert "| Field Key | Label (`locator_string`) |" in mini_markdown
    assert "| `field_a` | Label A | A | B | 1 | M |" in mini_markdown


def test_pattern_a_null_option_rendered(mini_markdown: str) -> None:
    assert "`2`: *(null)*" in mini_markdown


def test_unit_named_field_tagged_literal_even_if_value_looks_like_a_cell_ref(mini_markdown: str) -> None:
    """Regression test: a unit string like "M2" or "W/W" structurally
    resembles a cell reference (1-3 letters + digits), which would
    otherwise mislabel it (address) instead of (literal) -- e.g. the real
    upstream `footprint_unit: "M2"`/`SEER_unit`. Checking the field name
    (`*_unit`/`unit`) resolves this precisely, confirmed against both the
    real EN_10_6IP and EN_10_6 (SI) hand files, where these are always
    (literal).
    """
    assert "- `footprint_unit` (literal): `M2`" in mini_markdown
    assert "- `footprint_unit` (address): `M2`" not in mini_markdown
    assert "- `SEER_unit` (literal): `W/W`" in mini_markdown


def test_depth0_scalar_config_bullet(mini_markdown: str) -> None:
    assert "**Configuration:**" in mini_markdown
    assert "- `config_x` (literal): `5`" in mini_markdown


def test_input_item_both_column_and_row_is_a_bullet(mini_markdown: str) -> None:
    assert "- `single_addr`: col `C`, row `100` (M2)" in mini_markdown


def test_options_only_dict_renders_as_options_bullet(mini_markdown: str) -> None:
    assert "**opts_field options:** `0`: no; `1`: yes" in mini_markdown


def test_header_entry_block(mini_markdown: str) -> None:
    assert "### section_c" in mini_markdown
    assert '- Header locator: col `H`, string `"Header C"`' in mini_markdown
    assert '- Entry locator: col `H`, string `"Entry C"`' in mini_markdown


def test_scalar_nested_in_section_tagged_address(mini_markdown: str) -> None:
    assert "- `flag` (address): `Z11`" in mini_markdown


def test_scalar_siblings_of_an_input_item_still_become_a_table(mini_markdown: str) -> None:
    """Regression test: a dict mixing one InputItem field with plain
    column-letter scalar fields (e.g. ELEC_NON_RES.lighting_rows.inputs,
    which mixes `installed_power` with 22 plain scalar fields) must still
    table-ize the scalar siblings -- they were previously wrongly demoted
    to bullets solely because an InputItem sibling was also present in the
    same dict, even though the two partitions render as separate blocks.
    """
    assert "| `solo_input_item` | S | W/FT2 |" in mini_markdown
    assert "| Field | Column |\n|-------|--------|\n| `scalar_one` | C |" in mini_markdown
    assert "- `scalar_one` (literal): `C`" not in mini_markdown


def test_bare_number_sibling_of_row_shaped_input_items_joins_the_row_table(mini_markdown: str) -> None:
    """Regression test: a bare int/float sibling of row-shaped InputItem
    fields (e.g. DHW branch_piping's `num_taps: 4`, alongside `water_temp`/
    `diameter`/`total_length` InputItems) represents an implicit row
    number and must join the same row table -- not fall to a bullet in
    `items`, where `_read_row_offset_section` (which only ever iterates
    `row_fields`) would silently never read it.
    """
    assert "| `row_item_one` | 1 | F |" in mini_markdown
    assert "| `row_item_two` | 2 | IN |" in mini_markdown
    assert "| `bare_count` | 4 |  |" in mini_markdown
    assert "- `bare_count` (literal): `4`" not in mini_markdown


def test_non_column_scalar_dict_stays_bullets_not_mislabeled_as_table(mini_markdown: str) -> None:
    """Regression test: a dict of purely descriptive (non-column-letter)
    scalar text -- e.g. Variants ventilation.input_item_names, none of
    whose values are real columns -- must stay bullets. Broadening the
    depth>=1 table rule to apply unconditionally (the earlier fix for
    Climate.ud_block) went too far and mislabeled this kind of dict as a
    "Field | Column" table, which is actively wrong: these values were
    never column references.
    """
    assert "- `name_one` (literal): `Ventilation type`" in mini_markdown
    assert "- `name_two` (literal): `Design air flow rate (maximum)`" in mini_markdown
    assert "| `name_one` | Ventilation type |" not in mini_markdown


def test_row_shaped_input_item_dict_becomes_table(mini_markdown: str) -> None:
    assert "| Field | Row | Unit |" in mini_markdown
    assert "| `item1` | 1 | U |" in mini_markdown
    assert "| `item2` | 2 | U |" in mini_markdown


def test_nested_flat_column_dict_becomes_table(mini_markdown: str) -> None:
    assert "| Field | Column |" in mini_markdown
    assert "| `colA` | C |" in mini_markdown


def test_depth0_flat_scalar_dict_becomes_bullets_not_table(mini_markdown: str) -> None:
    assert "### columns_block" in mini_markdown
    assert "- `c1` (literal): `A`" in mini_markdown
    assert "- `c2` (literal): `B`" in mini_markdown


def test_appliance_table(mini_markdown: str) -> None:
    assert "| Appliance | Data Row | Selection Row | Options |" in mini_markdown
    assert "| `dishwasher` | 10 | 9 | `1`: opt1 |" in mini_markdown
    assert "| `fridge` | 11 |  |  |" in mini_markdown


def test_named_ranges_hint_tags_named_range_kind(mini_markdown: str) -> None:
    assert "- `nr1` (named_range): `Foo_Bar`" in mini_markdown


def test_empty_stub_and_none_fields_are_skipped(mini_markdown: str) -> None:
    assert "empty_stub" not in mini_markdown
    assert "unset_field" not in mini_markdown


def test_mini_shape_parses_via_real_map_parser(mini_markdown: str, tmp_path) -> None:
    if not _MAP_PARSER_SRC.exists():
        pytest.skip("PHX_pyxl sibling repo not present on this machine")

    out_file = tmp_path / "mini_new.md"
    out_file.write_text(mini_markdown, encoding="utf-8")

    if str(_MAP_PARSER_SRC) not in sys.path:
        sys.path.insert(0, str(_MAP_PARSER_SRC))
    from phpp_tool.map_parser import parse_field_map

    result = parse_field_map(out_file)
    assert "TEST" in result


def test_real_en_10_6ip_shape_renders_without_error() -> None:
    data = json.loads((FIXTURES / "EN_10_6IP.json").read_text())
    markdown = render_shape(data, "EN_10_6IP")
    assert len(re.findall(r"(?m)^## ", markdown)) == 31  # one H2 per worksheet
    assert "None" not in markdown


def test_real_en_10_6ip_shape_parses_via_real_map_parser(tmp_path) -> None:
    if not _MAP_PARSER_SRC.exists():
        pytest.skip("PHX_pyxl sibling repo not present on this machine")

    data = json.loads((FIXTURES / "EN_10_6IP.json").read_text())
    markdown = render_shape(data, "EN_10_6IP")
    out_file = tmp_path / "EN_10_6IP_new.md"
    out_file.write_text(markdown, encoding="utf-8")

    if str(_MAP_PARSER_SRC) not in sys.path:
        sys.path.insert(0, str(_MAP_PARSER_SRC))
    from phpp_tool.map_parser import parse_field_map

    result = parse_field_map(out_file)
    assert len(result) == 31


def test_label_with_raw_pipe_round_trips_unescaped(tmp_path) -> None:
    """Regression test: a locator_string/options value containing a literal
    `|` (e.g. VERIFICATION.phi_certification_class's real upstream label,
    "Class | Primary energy method") must be written RAW, not escaped as
    `\\|`. map_parser.py's _parse_label_row state machine already collects
    every non-column cell and rejoins with " | ", so raw round-trips
    correctly -- escaping it instead leaves a stray backslash that
    corrupts the row on reparse. Confirmed against the real hand-maintained
    field map, which stores this exact label unescaped.
    """
    if not _MAP_PARSER_SRC.exists():
        pytest.skip("PHX_pyxl sibling repo not present on this machine")

    data = json.loads((FIXTURES / "EN_10_6IP.json").read_text())
    markdown = render_shape(data, "EN_10_6IP")

    assert "Class | Primary energy method" in markdown
    assert "Class \\| Primary energy method" not in markdown

    out_file = tmp_path / "EN_10_6IP_new.md"
    out_file.write_text(markdown, encoding="utf-8")

    if str(_MAP_PARSER_SRC) not in sys.path:
        sys.path.insert(0, str(_MAP_PARSER_SRC))
    from phpp_tool.map_parser import parse_field_map

    result = parse_field_map(out_file)
    spec = result["VERIFICATION"]["fields"]["phi_certification_class"]
    assert spec["locator_string"] == "Class | Primary energy method"
    assert spec["options"]["10"] == "10-Classic | PER (renewable)"
