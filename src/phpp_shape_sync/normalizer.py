"""Cross-checks a field-map markdown file against a real PHPP workbook.

`generate`'s candidate output is missing two things every real, functioning
field map has: `(input)`/`(output)` tags on label-anchored fields (upstream
JSON carries no such marker) and a sheet name that actually matches the
workbook's tab (upstream's `name` field can drift from the real tab name --
e.g. PHX's IP shape now calls a sheet "R-Values" while the workbook's tab
may still read "U-Values"). `normalize()` resolves both against a real,
representative workbook and patches the *original markdown text* in place
(never re-renders from the parsed dict, which would lose formatting), the
same "patch precisely, don't reserialize" philosophy as `surgical_writer.py`
elsewhere in this project family.

By default, still never guesses: anything that doesn't resolve against the
workbook is flagged with an inline comment for human review, never
auto-corrected. `suggest_fixes=True` opts into a stricter, still-cautious
extra step: unresolved locators are fuzzy-matched (via stdlib `difflib`)
against real workbook text (the same column for label/block locators, the
workbook's defined names for named ranges), and only a single, unambiguous,
high-confidence match gets auto-applied -- always with a visible
`<!-- normalized: auto-fixed ... -->` annotation, never silently. Anything
weaker than that is listed as a suggestion in the unresolved comment instead
of being applied.
"""

from __future__ import annotations

import difflib
import importlib.util
import os
import re
import sys
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string

# PHX_pyxl's map_parser.py and locators.py are pure-Python (no third-party
# deps), so it's safe to import directly from a PHX_pyxl checkout rather than
# vendoring a copy. Where to find it: an installed `phpp_tool` package wins;
# otherwise the PHX_PYXL_SRC environment variable (the checkout's `src` folder),
# otherwise the sibling checkout `../PHX_pyxl/src` next to this repository.
MAP_PARSER_SRC = Path(
    os.environ.get("PHX_PYXL_SRC") or Path(__file__).resolve().parents[3] / "PHX_pyxl" / "src"
)

# Fuzzy-match thresholds for --suggest-fixes (difflib.SequenceMatcher ratios,
# 0..1). Deliberately conservative: two workbook labels that differ by one
# character (e.g. "Storage type 1" vs "Storage type 2") can score above 0.9,
# so a high absolute score alone isn't enough to auto-apply -- the best
# candidate must also beat the second-best by _UNIQUENESS_GAP, or be the
# only candidate found at all.
_HIGH_CONFIDENCE = 0.90
_LOW_CONFIDENCE = 0.5
_UNIQUENESS_GAP = 0.08


def phpp_tool_available() -> bool:
    """True if PHX_pyxl's `phpp_tool` can be imported (installed, or found at `MAP_PARSER_SRC`)."""
    return importlib.util.find_spec("phpp_tool") is not None or MAP_PARSER_SRC.exists()


def ensure_phpp_tool_importable() -> None:
    if importlib.util.find_spec("phpp_tool") is not None:
        return
    if str(MAP_PARSER_SRC) not in sys.path:
        sys.path.insert(0, str(MAP_PARSER_SRC))


@dataclass
class NormalizeReport:
    sheets_renamed: dict[str, str] = field(default_factory=dict)
    sheets_not_found: list[str] = field(default_factory=list)
    fields_tagged_input: list[str] = field(default_factory=list)
    fields_tagged_output: list[str] = field(default_factory=list)
    fields_unresolved: list[str] = field(default_factory=list)
    fields_autofixed: list[str] = field(default_factory=list)
    locators_unresolved: list[str] = field(default_factory=list)
    locators_soft_mismatch: list[str] = field(default_factory=list)
    locators_autofixed: list[str] = field(default_factory=list)
    named_ranges_unresolved: list[str] = field(default_factory=list)
    named_ranges_autofixed: list[str] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        lines = [f"Sheets renamed: {len(self.sheets_renamed)}"]
        for old, new in self.sheets_renamed.items():
            lines.append(f"  {old!r} -> {new!r}")
        if self.sheets_not_found:
            lines.append(f"Sheets NOT found in workbook: {len(self.sheets_not_found)}")
            lines.extend(f"  {name!r}" for name in self.sheets_not_found)
        lines.append(f"Fields tagged (input): {len(self.fields_tagged_input)}")
        lines.append(f"Fields tagged (output): {len(self.fields_tagged_output)}")
        if self.fields_autofixed:
            lines.append(f"Fields auto-fixed (fuzzy match): {len(self.fields_autofixed)}")
            lines.extend(f"  {name}" for name in self.fields_autofixed)
        if self.fields_unresolved:
            lines.append(f"Fields NOT found in workbook: {len(self.fields_unresolved)}")
            lines.extend(f"  {name}" for name in self.fields_unresolved)
        if self.locators_autofixed:
            lines.append(f"Block locators auto-fixed (fuzzy match): {len(self.locators_autofixed)}")
            lines.extend(f"  {name}" for name in self.locators_autofixed)
        if self.locators_unresolved:
            lines.append(f"Block locators NOT found: {len(self.locators_unresolved)}")
            lines.extend(f"  {name}" for name in self.locators_unresolved)
        if self.locators_soft_mismatch:
            lines.append(
                f"Block locators cross-check mismatch (non-blocking): {len(self.locators_soft_mismatch)}"
            )
            lines.extend(f"  {name}" for name in self.locators_soft_mismatch)
        if self.named_ranges_autofixed:
            lines.append(
                f"Named ranges auto-fixed (fuzzy match): {len(self.named_ranges_autofixed)}"
            )
            lines.extend(f"  {name}" for name in self.named_ranges_autofixed)
        if self.named_ranges_unresolved:
            lines.append(f"Named ranges NOT found: {len(self.named_ranges_unresolved)}")
            lines.extend(f"  {name}" for name in self.named_ranges_unresolved)
        return lines


def normalize(
    map_path: Path, workbook_path: Path, *, suggest_fixes: bool = False
) -> tuple[str, NormalizeReport]:
    """Resolve *map_path* against *workbook_path* and return (patched text, report)."""
    ensure_phpp_tool_importable()
    from phpp_tool.locators import find_row_in_col, is_label_anchored_formula, resolve_sheet_name
    from phpp_tool.map_parser import parse_field_map

    field_map = parse_field_map(map_path)
    original_text = Path(map_path).read_text(encoding="utf-8")
    preamble, chunks_by_heading = _split_into_worksheet_chunks(original_text)

    warnings.filterwarnings("ignore", category=UserWarning)
    wb_vals = load_workbook(str(workbook_path), data_only=True)
    wb_fmls = load_workbook(str(workbook_path), data_only=False)

    report = NormalizeReport()

    try:
        for ws_key, ws_spec in field_map.items():
            heading = ws_spec["sheet_name"]
            chunk = chunks_by_heading.get(heading)
            if chunk is None:
                continue  # shouldn't happen -- heading always comes from this same text

            ws_unresolved: list[str] = []
            ws_autofixed: list[str] = []

            real_name = resolve_sheet_name(heading, wb_vals.sheetnames)
            if real_name is None:
                report.sheets_not_found.append(heading)
                _insert_after_heading(chunk, "sheet not found in workbook")
                continue

            if real_name != heading:
                report.sheets_renamed[heading] = real_name
                chunk[0] = f"## {real_name}"
                _insert_after_heading(
                    chunk,
                    f'renamed from "{heading}" to match workbook sheet "{real_name}"',
                )
                heading = real_name

            ws_pair = (wb_vals[real_name], wb_fmls[real_name])

            field_specs: dict[str, dict[str, Any]] = dict(ws_spec.get("fields") or {})
            for sec_spec in ws_spec.get("sections", {}).values():
                field_specs.update(sec_spec.get("fields") or {})

            for field_key, spec in field_specs.items():
                if not spec.get("locator_string"):
                    continue
                locator_string = spec["locator_string"]
                is_formula = is_label_anchored_formula(
                    ws_pair,
                    spec["locator_col"],
                    locator_string,
                    spec["input_col"],
                    spec.get("row_offset", 0),
                )
                qualified = f"{ws_key}.{field_key}"
                fixed_label: str | None = None

                if is_formula is None and suggest_fixes:
                    candidates = _find_close_matches(
                        locator_string, _column_text_values(ws_pair[0], spec["locator_col"])
                    )
                    fix = _best_auto_fix(candidates)
                    if fix is not None:
                        resolved = is_label_anchored_formula(
                            ws_pair,
                            spec["locator_col"],
                            fix,
                            spec["input_col"],
                            spec.get("row_offset", 0),
                        )
                        if resolved is not None:
                            is_formula = resolved
                            fixed_label = fix
                    elif candidates:
                        report.fields_unresolved.append(qualified)
                        ws_unresolved.append(
                            f"field `{field_key}`: locator not found "
                            f"(similar: {_format_candidates(candidates)})"
                        )
                        continue

                if is_formula is None:
                    report.fields_unresolved.append(qualified)
                    ws_unresolved.append(f"field `{field_key}`: locator not found")
                    continue

                io = "output" if is_formula else "input"
                (
                    report.fields_tagged_output if io == "output" else report.fields_tagged_input
                ).append(qualified)
                if fixed_label is not None:
                    _rewrite_field_label(chunk, field_key, fixed_label)
                    note = f'{qualified}: "{locator_string}" -> "{fixed_label}"'
                    report.fields_autofixed.append(note)
                    ws_autofixed.append(
                        f'field `{field_key}` label: "{locator_string}" -> "{fixed_label}"'
                    )
                _tag_field_row(chunk, field_key, io)

            for sec_name, sec_spec in ws_spec.get("sections", {}).items():
                header_req, entry_req = _section_locator_requirements(sec_spec)

                header = sec_spec.get("header_locator")
                if header and header.get("string") is not None and header_req != "unused":
                    _check_and_maybe_fix_locator(
                        chunk,
                        ws_pair,
                        find_row_in_col,
                        "Header",
                        sec_name,
                        ws_key,
                        header["col"],
                        header["string"],
                        header_req,
                        suggest_fixes,
                        report,
                        ws_autofixed,
                        ws_unresolved,
                    )

                entry = sec_spec.get("entry_locator")
                if entry and entry.get("string") and entry_req != "unused":
                    _check_and_maybe_fix_locator(
                        chunk,
                        ws_pair,
                        find_row_in_col,
                        "Entry",
                        sec_name,
                        ws_key,
                        entry["col"],
                        entry["string"],
                        entry_req,
                        suggest_fixes,
                        report,
                        ws_autofixed,
                        ws_unresolved,
                    )

            for scope, key, value in _collect_named_range_items(ws_spec):
                if value in wb_vals.defined_names:
                    continue
                qualified = f"{ws_key}.{scope}{key} (named_range: {value})"
                fixed = None
                candidates: list[tuple[str, float]] = []
                if suggest_fixes:
                    candidates = _find_close_matches(value, list(wb_vals.defined_names.keys()))
                    fixed = _best_auto_fix(candidates)

                if fixed is not None:
                    _rewrite_named_range_value(chunk, key, value, fixed)
                    report.named_ranges_autofixed.append(
                        f'{ws_key}.{scope}{key}: "{value}" -> "{fixed}"'
                    )
                    ws_autofixed.append(f'`{key}` (named_range): "{value}" -> "{fixed}"')
                    continue

                report.named_ranges_unresolved.append(qualified)
                msg = f"`{key}` (named_range): `{value}` not defined in workbook"
                if candidates:
                    msg += f" (similar: {_format_candidates(candidates)})"
                ws_unresolved.append(msg)

            if ws_autofixed:
                _insert_comment_block(
                    chunk, "auto-fixed via fuzzy match -- verify these", ws_autofixed
                )
            if ws_unresolved:
                _insert_comment_block(chunk, "unresolved against workbook", ws_unresolved)
    finally:
        wb_vals.close()
        wb_fmls.close()

    body = "\n".join(
        line for chunk in chunks_by_heading_ordered(field_map, chunks_by_heading) for line in chunk
    )
    patched = preamble.rstrip("\n") + "\n\n" + body if preamble.strip() else body
    if not patched.endswith("\n"):
        patched += "\n"
    return patched, report


# ---------------------------------------------------------------------------
# Dispatch-precedence classifier
# ---------------------------------------------------------------------------


def _section_locator_requirements(sec_spec: dict[str, Any]) -> tuple[str, str]:
    """Mirror `PHX_pyxl/src/phpp_tool/reader.py`'s `_read_section` dispatch.

    Determines whether a section's header_locator / entry_locator are
    actually resolved by the real read pipeline:
      - "hard": required for the section to produce any data at all.
      - "soft": still cross-checked by the real reader, but only as a
        non-blocking "field map may be stale" warning -- an
        `entry_row_start` literal already makes the section work regardless.
      - "unused": never consulted by any read path for this section shape.

    Confirmed by direct inspection against the real code and a real field
    map: `CLIMATE.ud_block` has a `start_row` literal (-> entry_row_start)
    and no `entry_locator` at all, so `resolve_block`'s `if entry_string:`
    cross-check gate never fires -- its header_locator is pure decoration,
    never searched, in the real reader.py. Validating it as "hard" was a
    false positive; this classifier exists to not repeat that mistake for
    any other section shape.
    """
    has_header = "header_locator" in sec_spec
    has_entry = "entry_locator" in sec_spec
    has_col_fields = "column_fields" in sec_spec
    has_row_fields = "row_fields" in sec_spec

    items = sec_spec.get("items") or {}
    entry_row_start = (
        items.get("entry_row_start") or items.get("entry_start_row") or items.get("start_row")
    )
    entry_string = (sec_spec.get("entry_locator") or {}).get("string", "")

    if has_header and has_entry and has_row_fields and not has_col_fields:
        # _read_row_offset_section: header_locator is a routing condition
        # only, never actually searched; entry_locator is always resolved.
        return "unused", "hard"

    if has_col_fields and has_row_fields:
        # _read_column_row_section: header_locator is never consulted.
        return ("unused", "hard") if entry_row_start is None else ("unused", "soft")

    if (has_header and has_entry and has_col_fields) or (
        has_col_fields and entry_row_start is not None
    ):
        # _read_block_section / resolve_block: both locators are gated
        # together by entry_row_start + whether an entry string exists.
        if entry_row_start is not None:
            return ("soft", "soft") if entry_string else ("unused", "unused")
        return "hard", "hard"

    if has_col_fields and not has_header:
        # _read_static_column_section: neither locator is ever used.
        return "unused", "unused"

    if has_header and not has_entry and not has_col_fields:
        # _read_header_only: header_locator is directly, unconditionally resolved.
        return "hard", "unused"

    return ("hard" if has_header else "unused"), ("hard" if has_entry else "unused")


def _check_and_maybe_fix_locator(
    chunk: list[str],
    ws_pair: tuple[Any, Any],
    find_row_in_col: Callable[..., int | None],
    kind: str,
    sec_name: str,
    ws_key: str,
    col: str,
    string: str,
    requirement: str,
    suggest_fixes: bool,
    report: NormalizeReport,
    ws_autofixed: list[str],
    ws_unresolved: list[str],
) -> None:
    if find_row_in_col(ws_pair[0], col, string) is not None:
        return

    qualified = f"{ws_key}.{sec_name} ({kind.lower()})"

    if requirement == "soft":
        report.locators_soft_mismatch.append(qualified)
        ws_unresolved.append(
            f"section `{sec_name}`: {kind.lower()} locator cross-check mismatch "
            "(non-blocking -- an entry_row_start override is in use for this section)"
        )
        return

    fixed = None
    candidates: list[tuple[str, float]] = []
    if suggest_fixes:
        candidates = _find_close_matches(string, _column_text_values(ws_pair[0], col))
        fix = _best_auto_fix(candidates)
        if fix is not None and find_row_in_col(ws_pair[0], col, fix) is not None:
            fixed = fix

    if fixed is not None:
        _rewrite_locator_line(chunk, kind, col, string, fixed)
        report.locators_autofixed.append(f'{qualified}: "{string}" -> "{fixed}"')
        ws_autofixed.append(f'section `{sec_name}` {kind.lower()}: "{string}" -> "{fixed}"')
        return

    report.locators_unresolved.append(qualified)
    msg = f"section `{sec_name}`: {kind.lower()} locator not found"
    if candidates:
        msg += f" (similar: {_format_candidates(candidates)})"
    ws_unresolved.append(msg)


# ---------------------------------------------------------------------------
# Fuzzy matching (--suggest-fixes)
# ---------------------------------------------------------------------------


def _column_text_values(ws_vals: Any, col: str) -> list[str]:
    col_idx = column_index_from_string(col)
    last_row = ws_vals.max_row or 1
    values: list[str] = []
    for row in range(1, last_row + 1):
        val = ws_vals.cell(row=row, column=col_idx).value
        if isinstance(val, str) and val.strip():
            values.append(val)
    return values


def _find_close_matches(
    needle: str, haystack: list[str], limit: int = 3
) -> list[tuple[str, float]]:
    """Return up to *limit* (candidate, ratio) pairs scoring >= _LOW_CONFIDENCE."""
    needle_n = " ".join(needle.split()).casefold()
    scored: list[tuple[str, float]] = []
    seen: set[str] = set()
    for cand in haystack:
        if cand in seen:
            continue
        seen.add(cand)
        cand_n = " ".join(cand.split()).casefold()
        if not cand_n or cand_n == needle_n:
            continue
        ratio = difflib.SequenceMatcher(None, needle_n, cand_n).ratio()
        if ratio >= _LOW_CONFIDENCE:
            scored.append((cand, ratio))
    scored.sort(key=lambda t: t[1], reverse=True)
    return scored[:limit]


def _best_auto_fix(candidates: list[tuple[str, float]]) -> str | None:
    """Return the winning candidate text if it's unambiguously high-confidence."""
    if not candidates:
        return None
    best_val, best_score = candidates[0]
    if best_score < _HIGH_CONFIDENCE:
        return None
    if len(candidates) > 1 and (best_score - candidates[1][1]) < _UNIQUENESS_GAP:
        return None
    return best_val


def _format_candidates(candidates: list[tuple[str, float]]) -> str:
    return "; ".join(f'"{val}" ({score:.2f})' for val, score in candidates)


# ---------------------------------------------------------------------------
# Text chunking / patching helpers
# ---------------------------------------------------------------------------


def _split_into_worksheet_chunks(text: str) -> tuple[str, dict[str, list[str]]]:
    """Split markdown text into a preamble and one line-list per `## ` heading.

    Each chunk covers its heading line through just before the next `## `
    heading (or end of file). Chunks are mutated in place by the caller and
    later re-joined -- this avoids ever having to recompute cross-chunk line
    offsets after an insert.
    """
    lines = text.splitlines()
    heading_indices = [i for i, line in enumerate(lines) if line.startswith("## ")]
    if not heading_indices:
        return text, {}

    preamble = "\n".join(lines[: heading_indices[0]])
    chunks: dict[str, list[str]] = {}
    for n, start in enumerate(heading_indices):
        end = heading_indices[n + 1] if n + 1 < len(heading_indices) else len(lines)
        heading_text = lines[start][len("## ") :].strip()
        chunks[heading_text] = lines[start:end]
    return preamble, chunks


def chunks_by_heading_ordered(
    field_map: dict[str, Any], chunks_by_heading: dict[str, list[str]]
) -> list[list[str]]:
    """Return chunks in field_map iteration order (matches original file order)."""
    seen: set[str] = set()
    ordered: list[list[str]] = []
    for ws_spec in field_map.values():
        heading = ws_spec["sheet_name"]
        # The heading may have been rewritten in place (rename) -- chunks_by_heading
        # is keyed by the *original* heading text, and chunk[0] reflects any rename.
        if heading in chunks_by_heading and heading not in seen:
            ordered.append(chunks_by_heading[heading])
            seen.add(heading)
    return ordered


def _insert_after_heading(chunk: list[str], note: str) -> None:
    chunk.insert(1, f"<!-- normalized: {note} -->")


def _insert_comment_block(chunk: list[str], title: str, notes: list[str]) -> None:
    insert_at = len(chunk)
    for i in range(len(chunk) - 1, -1, -1):
        if chunk[i].strip() == "---":
            insert_at = i
            break
    block = ["", f"<!-- normalized: {title}:"] + [f"     {note}" for note in notes] + ["-->"]
    chunk[insert_at:insert_at] = block


_FIELD_ROW_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _tag_field_row(chunk: list[str], field_key: str, io: str) -> None:
    pattern = _FIELD_ROW_RE_CACHE.get(field_key)
    if pattern is None:
        pattern = re.compile(
            r"^(\|\s*`" + re.escape(field_key) + r"`)(\s*\((?:input|output)\))?(\s*\|.*)$"
        )
        _FIELD_ROW_RE_CACHE[field_key] = pattern
    for i, line in enumerate(chunk):
        m = pattern.match(line)
        if m:
            chunk[i] = f"{m.group(1)} ({io}){m.group(3)}"
            return


_LABEL_ROW_KEY_RE = re.compile(r"^`(.+?)`\s*(?:\((?:input|output)\))?$")
_LABEL_ROW_COL_RE = re.compile(r"^[A-Z]{1,3}$")


def _rewrite_field_label(chunk: list[str], field_key: str, new_label: str) -> bool:
    """Replace a label-anchored field row's label cell(s) with *new_label*.

    Written raw, never escaped: `map_parser.py`'s `_parse_label_row` already
    tolerates a genuine `|` inside a label (e.g. the real upstream
    `phi_certification_class` label, "Class | Primary energy method"),
    reconstructing it correctly -- see `renderer.py`'s
    `_render_pattern_a_table` for the full reasoning.

    That same raw pipe makes this fundamentally not a fixed-position
    replacement: a single regex can't tell "this `|` is a real cell
    boundary" from "this `|` is part of the label" without knowing how many
    cells follow. So this mirrors `_parse_label_row`'s own state machine
    instead of guessing -- split the row into raw cells, then walk forward
    from the field-key cell collecting label fragments until a cell shaped
    like a 1-3 letter `locator_col` code is found, exactly as the real
    parser does.
    """
    for i, line in enumerate(chunk):
        stripped = line.strip()
        if not (stripped.startswith("|") and stripped.endswith("|")):
            continue
        raw_cells = [c.strip() for c in stripped.strip("|").split("|")]
        if not raw_cells:
            continue
        m = _LABEL_ROW_KEY_RE.match(raw_cells[0])
        if not m or m.group(1) != field_key:
            continue

        label_end = 1
        while label_end < len(raw_cells) and not _LABEL_ROW_COL_RE.match(raw_cells[label_end]):
            label_end += 1
        if label_end >= len(raw_cells):
            continue  # no locator_col cell found -- not a row we can safely rewrite

        new_cells = [*raw_cells[:1], new_label, *raw_cells[label_end:]]
        chunk[i] = "| " + " | ".join(new_cells) + " |"
        return True
    return False


def _rewrite_locator_line(
    chunk: list[str], kind: str, col: str, old_string: str, new_string: str
) -> bool:
    """Replace a `- Header/Entry locator: col X, string "OLD"` line's string in place."""
    pattern = re.compile(
        r"^(-\s+"
        + re.escape(kind)
        + r"\s+locator:\s*col\s+`"
        + re.escape(col)
        + r'`\s*,\s*string\s+`")'
        + re.escape(old_string)
        + r'("`)$'
    )
    for i, line in enumerate(chunk):
        m = pattern.match(line)
        if m:
            chunk[i] = f"{m.group(1)}{new_string}{m.group(2)}"
            return True
    return False


def _rewrite_named_range_value(chunk: list[str], key: str, old_value: str, new_value: str) -> bool:
    """Replace a `` - `key` (named_range): `OLD` `` bullet's value in place."""
    pattern = re.compile(
        r"^(-\s+`" + re.escape(key) + r"`\s*\(named_range\):\s*`)" + re.escape(old_value) + r"(`)$"
    )
    for i, line in enumerate(chunk):
        m = pattern.match(line)
        if m:
            chunk[i] = f"{m.group(1)}{new_value}{m.group(2)}"
            return True
    return False


def _collect_named_range_items(ws_spec: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Return (scope_label, key, value) for every (named_range)-tagged scalar item."""
    results: list[tuple[str, str, str]] = []
    config_kind = ws_spec.get("config_kind") or {}
    for key, value in (ws_spec.get("config") or {}).items():
        if config_kind.get(key) == "named_range" and isinstance(value, str):
            results.append(("", key, value))
    for sec_name, sec_spec in ws_spec.get("sections", {}).items():
        items_kind = sec_spec.get("items_kind") or {}
        for key, value in (sec_spec.get("items") or {}).items():
            if items_kind.get(key) == "named_range" and isinstance(value, str):
                results.append((f"{sec_name}.", key, value))
    return results
