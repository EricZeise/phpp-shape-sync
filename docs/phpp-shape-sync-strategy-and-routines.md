# phpp-shape-sync: Strategy and Routine Reference

## What this project is

A standalone Python CLI that checks [PH-Tools/PHX](https://github.com/PH-Tools/PHX) — the open-source library the hand-maintained PHPP field maps were originally derived from — for updates to its PHPP "shape" files, and renders a candidate local-format field-map markdown file from them.

The field maps in `PHX_pyxl/phpp-field-mapping/` and `PHX_xlwg/phpp-field-mapping/` (`EN_10_6_IP.md`/`EN_10_6_SI.md`) are hand-written locator dictionaries. They were originally reverse-engineered from PHX's own internal shape config, shipped upstream as JSON at `PHX/PHPP/phpp_localization/*.json`. Since PHPP itself gets periodically revised (cell positions move between versions) and PHX is actively maintained, upstream can drift out from under the local copies with no warning — confirmed in practice: PHX's IP shape now calls the U-Values sheet `"R-Values"` and uses `IP_`-prefixed named ranges, neither reflected locally. This tool makes that drift visible.

### Sync pipeline

```
PH-Tools/PHX (GitHub)  →  fetch shape JSON  →  diff vs. last-seen cache  →  render  →  output/<version>_new.md
                                                                                              ↓
                                                            representative PHPP .xlsx  →  normalize  →  output/<version>_normalized.md
```

A `generate`d candidate is missing two things every real field map has, because upstream JSON doesn't carry them at all: `(input)`/`(output)` tags on label-anchored fields, and a sheet name guaranteed to match a real workbook's tab (upstream's `name` field can itself be stale — see `renderer.py`'s docstring). `normalize` closes that gap by opening an actual PHPP workbook with openpyxl and resolving every locator against it, the same way `PHX_pyxl/src/phpp_tool/reader.py` does for a real read.

### This tool never writes into PHX_pyxl or PHX_xlwg

Output always lands as a brand-new file for manual review/diff, never overwriting the real field maps. The known hand-applied corrections in those files (DHW locator wording, `duct_assign_9` column, case-sensitivity fixes — see `field-map-corrections-4-6-7-9-11.md`) must never be silently clobbered by a sync.

---

## Architecture

```
github_source.py     (list/fetch upstream shape JSON, unauthenticated GitHub API)
        ↓
   cache.py           (persist last-seen JSON per version, for diffing)
        ↓
 ┌──────┴──────┐
 diff.py      renderer.py   (structural change report / shape-driven markdown renderer)
 └──────┬──────┘
     normalizer.py       (cross-check a generated file against a real workbook via openpyxl)
        ↓
     cli.py              (Click CLI: list-versions / check / generate / normalize)
```

### Shape-driven rendering, not per-worksheet hardcoding

The local markdown format supports six addressing strategies (label-anchored, header+entry blocks, named ranges, absolute addresses, column/row-offset tables, fixed literal bullets) — its exact grammar was reverse-engineered by reading `PHX_pyxl/src/phpp_tool/map_parser.py` end-to-end. Rather than hardcoding output per worksheet (31 worksheet keys, ~30 distinct pydantic shapes in PHX's `shape_model.py`), `renderer.py` dispatches generically on the *shape* of each JSON value, so it keeps working if PHX adds fields without needing code changes here. The dispatch rules (which nested dict becomes a table vs. bullets vs. its own heading) were derived empirically against the real shape file, not guessed — see the docstring on `_render_dict_field` in `renderer.py` for the exact rules and the evidence behind each one.

Two deliberate simplifications versus the hand-written files:
- No `(input)`/`(output)` tag is emitted — upstream JSON carries no such marker; it was added by hand locally.
- A few depth-0 flat scalar dicts (e.g. `summary_rows`, `PV.columns`) always render as bullets here, even in the handful of spots where the hand-written file inconsistently used a table for the identical shape. Both forms parse to equivalent data.

### Validation loop

`generate` and `normalize` both reuse the real parser instead of re-implementing one: after writing output, they import `map_parser.py` directly from the `PHX_pyxl` sibling repo (`sys.path` insert, read-only) and call `parse_field_map()` on the freshly written file, so "does this file actually parse under the real tool" is answered immediately.

### `normalize`: patch the original text, don't re-render

`normalizer.py` parses a candidate markdown file with `map_parser.parse_field_map()` to know what to check, opens a representative `.xlsx` with a dual `openpyxl.load_workbook()` (`data_only=True`/`False`, same as `PHX_pyxl/src/phpp_tool/reader.py`), and resolves each locator against it using `PHX_pyxl/src/phpp_tool/locators.py` directly (`resolve_sheet_name`, `find_row_in_col`, `is_label_anchored_formula`) rather than reimplementing cell resolution. It then edits the **original markdown text in place** — never re-renders from the parsed dict, which would lose the input file's exact formatting. This mirrors `surgical_writer.py`'s "patch precisely, don't reserialize" philosophy elsewhere in this project family. Findings become:

- `(input)`/`(output)` tags inserted directly into a label-anchored field's table row (formula → output, literal → input).
- A corrected `## <heading>` line plus an explanatory `<!-- normalized: renamed from "X" ... -->` comment on the line beneath it, when `resolve_sheet_name()` finds the real tab under a different name/case.
- A single aggregated `<!-- normalized: unresolved against workbook: ... -->` comment block per worksheet (inserted just before its closing `---`, never mid-table — an HTML comment line between table rows would break `map_parser`'s table-row detection) listing every field, block header/entry locator, or `(named_range)` item that didn't resolve.

By default, `normalize` never auto-corrects — everything unresolved is flagged only. `--suggest-fixes` opts into a second pass, described below.

### Dispatch-precedence: don't validate a locator the real reader never uses

An early version of `normalize` validated every section's `header_locator`/`entry_locator` uniformly, which produced a false positive: `CLIMATE.ud_block` has a `start_row` literal (→ `entry_row_start`) and no `entry_locator` at all, so `reader.py`'s `resolve_block()` never actually calls `_discover_start_row()` for it (gated behind `if entry_string:`, which is empty) — the header locator is pure decoration in the markdown, never searched by the real read pipeline. Flagging it as "not found" was noise, not signal.

`_section_locator_requirements()` fixes this by mirroring `reader.py`'s `_read_section()` dispatch chain exactly (same conditions, same order) to classify each locator as one of:
- **`hard`** — required for the section to produce any data at all; a failure here is reported as a normal "unresolved" entry.
- **`soft`** — still cross-checked by the real reader, but only as a non-blocking "field map may be stale" warning (an `entry_row_start` override already makes the section work regardless); reported separately via `locators_soft_mismatch`, not lumped in with hard failures.
- **`unused`** — never consulted by any read path for that section's shape; skipped entirely, no report at all.

### `--suggest-fixes`: fuzzy-matched, unambiguous-only auto-fixes

Off by default. When enabled, every locator/named-range that still fails to resolve (after the dispatch-precedence check above) is fuzzy-matched via stdlib `difflib.SequenceMatcher` against real workbook text — the same column for a label-anchored field or block locator, `wb_vals.defined_names.keys()` for a `(named_range)` item. A fix is only auto-applied (rewritten into the text, always with a visible `<!-- normalized: auto-fixed via fuzzy match -- verify these: ... -->` annotation) when it's both:
- **high-confidence** (`difflib` ratio ≥ 0.90), and
- **unambiguous** (beats the next-best candidate by ≥ 0.08, or is the only candidate found) — this guards against cases like `"Storage type 1"` vs `"Storage type 2"`, which can score above 0.9 on ratio alone despite being genuinely different labels.

Anything weaker than that is listed as a suggestion in the unresolved comment (`(similar: "X" (0.87); "Y" (0.61))`) rather than applied. Confirmed against the real `EN_10_6IP.json` candidate + `Empty_IP.xlsx`: `--suggest-fixes` correctly auto-fixed `DHW.recirc_piping`'s entry locator from `"...forward and return flows"` to `"...flow and return"` — the exact wording drift documented as known issue #4 in the top-level `HANDOFF.md` — with no human input required.

### `phi_certification_class`: a self-inflicted bug, not a `map_parser.py` gap

An earlier version of `renderer.py` escaped every `|` in a label/options cell as `\|`, on the assumption that `map_parser.py` needed it to avoid a broken row. That assumption was wrong, and testing it directly proved it: parsing the *real* hand-maintained file's raw, unescaped `phi_certification_class` row (`"Class | Primary energy method"`) returns the correct `locator_string` and `options` — `_parse_label_row`'s state machine already collects every non-`locator_col`-shaped cell into `label_parts`/`options_parts` and rejoins them with `" | "`, so a genuine pipe round-trips correctly on its own. `map_parser.py` never needed a fix.

The escaping was the actual bug: `_split_table_line`'s plain `line.split("|")` doesn't know about backslash-escaping, so it split `\|` into a stray backslash stuck to the wrong cell. Fixed by removing the escaping entirely in `_render_pattern_a_table`/`_render_appliance_table` (raw pipes now write through unchanged, matching the real hand file's own convention), and by rewriting `normalizer.py`'s `_rewrite_field_label` to mirror `_parse_label_row`'s own cell-walking logic instead of a single regex, since a raw pipe inside a label makes "find the cell boundary" fundamentally ambiguous without that same state-machine awareness. Confirmed end-to-end: `phi_certification_class` now resolves and tags correctly on a plain `normalize` run — no `--suggest-fixes` workaround needed for this case anymore.

---

## Repository structure

```
phpp-shape-sync/
├── docs/
│   └── phpp-shape-sync-strategy-and-routines.md  ← this file
├── README.md
├── pyproject.toml             ← deps: click, requests, openpyxl (dev: pytest)
├── src/
│   └── phpp_shape_sync/
│       ├── __init__.py
│       ├── cli.py             ← Click CLI: list-versions / check / generate / normalize, validates via PHX_pyxl's map_parser
│       ├── github_source.py   ← list/fetch upstream shape JSON (unauthenticated GitHub API, PH-Tools/PHX)
│       ├── cache.py           ← persists last-seen JSON per version under cache/
│       ├── diff.py            ← structural dict diff (added/removed/changed leaf paths)
│       ├── renderer.py        ← shape JSON -> local markdown field-map renderer (the core piece)
│       └── normalizer.py      ← cross-checks a generated file against a real .xlsx via openpyxl + PHX_pyxl's locators
├── cache/                     ← gitignored; snapshots of last-seen upstream JSON, one per version
├── output/                    ← generated `<version>_new.md` / `<version>_normalized.md` files land here
└── tests/
    ├── test_renderer.py       ← per-pattern unit tests + real-fixture integration test
    ├── test_diff.py
    ├── test_normalizer.py     ← per-scenario tests against a synthetic openpyxl-built workbook fixture
    └── fixtures/
        ├── mini_shape.json    ← small synthetic shape covering every renderer pattern
        └── EN_10_6IP.json     ← real upstream shape file, saved for offline/deterministic tests
```

---

## Commands

```bash
# Install in dev mode
python3.13 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run tests (38 tests, no network needed)
pytest tests/ -v

# List PHPP shape-file versions available upstream
phpp-shape-sync list-versions

# Fetch one version and report what's changed since the last check
phpp-shape-sync check EN_10_6IP

# Render a candidate field-map file to output/<version>_new.md, validated
# against PHX_pyxl's real map_parser.py
phpp-shape-sync generate EN_10_6IP

# Cross-check that candidate against a real workbook -- adds (input)/(output)
# tags and corrects sheet names, flags anything that doesn't resolve
# (~20s: openpyxl loads the full PHPP workbook twice)
phpp-shape-sync normalize output/EN_10_6IP_new.md ../PHX_pyxl/Data/Example_IP.xlsx

# Same, but also fuzzy-match and auto-apply unambiguous, high-confidence
# fixes for locators that don't resolve (always visibly annotated)
phpp-shape-sync normalize output/EN_10_6IP_new.md ../PHX_pyxl/Data/Example_IP.xlsx --suggest-fixes

# Then review by hand, e.g.:
diff output/EN_10_6IP_normalized.md ../PHX_pyxl/phpp-field-mapping/EN_10_6_IP.md
```

---

## Constraints

- **Never overwrite the real field maps** — `generate`/`normalize` only ever write to this project's own `output/` directory.
- **Manual run only** — no scheduling; the user runs `check`/`generate`/`normalize` by hand.
- **Read-only with respect to PHX_pyxl/PHX_xlwg** — the only interaction with those sibling repos is importing `map_parser.py` and `locators.py` (never modified).
- **`normalize` never guesses at a broken locator by default** — anything that doesn't resolve against the representative workbook (missing sheet, label not found, undefined named range) is flagged with an inline comment for human review. `--suggest-fixes` is opt-in, and even then only auto-applies a fix when it's both high-confidence (≥ 0.90 similarity) and unambiguous (no close second candidate) — anything weaker is listed as a suggestion, never applied.
- **`normalize` only validates a locator when the real reader would actually use it** — `_section_locator_requirements()` mirrors `reader.py`'s own dispatch precedence (an `entry_row_start` override can make a `header_locator`/`entry_locator` partially or entirely unused), so a locator the real pipeline never consults is never flagged as broken.
- **No auth required** — PH-Tools/PHX is a public repo; `GITHUB_TOKEN` is honored if set (raises the unauthenticated rate limit) but not required.
- **Output is always a candidate, not authoritative** — even a clean `Validation OK` parse result only proves the file is well-formed, not that every stylistic choice matches the hand-tuned original; always diff before applying anything by hand.
