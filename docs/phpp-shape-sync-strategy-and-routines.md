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
     metadata.py         (provenance comment block: source commit, generated/normalized timestamps)
        ↓
     cli.py              (Click CLI: list-versions / check / generate / normalize / timestamps)
```

### Shape-driven rendering, not per-worksheet hardcoding

The local markdown format supports six addressing strategies (label-anchored, header+entry blocks, named ranges, absolute addresses, column/row-offset tables, fixed literal bullets) — its exact grammar was reverse-engineered by reading `PHX_pyxl/src/phpp_tool/map_parser.py` end-to-end. Rather than hardcoding output per worksheet (31 worksheet keys, ~30 distinct pydantic shapes in PHX's `shape_model.py`), `renderer.py` dispatches generically on the *shape* of each JSON value, so it keeps working if PHX adds fields without needing code changes here. The dispatch rules (which nested dict becomes a table vs. bullets vs. its own heading) were derived empirically against the real shape file, not guessed — see the docstring on `_render_dict_field` in `renderer.py` for the exact rules and the evidence behind each one.

Two deliberate simplifications versus the hand-written files:
- No `(input)`/`(output)` tag is emitted — upstream JSON carries no such marker; it was added by hand locally.
- A few depth-0 flat scalar dicts (e.g. `summary_rows`, `PV.columns`) always render as bullets here, even in the handful of spots where the hand-written file inconsistently used a table for the identical shape. Both forms parse to equivalent data.

### `*_unit`/`unit` fields are always tagged `(literal)`, by field name, not value shape

`_render_scalar_bullet`'s `(literal)`/`(address)`/`(named_range)` classification checks the value's text shape (does it look like a cell reference? a named range?) — but a short unit string like `"M2"` or `"W/W"` structurally matches the cell-reference shape (1-3 letters + digits) by coincidence, which would otherwise tag `footprint_unit`/`SEER_unit`/etc. `(address)` where the hand file has `(literal)`. Confirmed via the real shape data that every `*_unit`/`unit`-named field across both `EN_10_6IP` and `EN_10_6` is *always* a descriptive unit label, never a real cell reference or named range, so the field's **name** is checked first and settles it precisely (`key == "unit" or key.endswith("_unit")` → `(literal)`, no shape-guessing needed) — more robust than pattern-matching the value, which is inherently ambiguous for short unit codes. Reproduced identically in both audits before the fix (`footprint_unit: "M2"`/`"FT2"` tagged `(address)`), gone in both after it.

### Provenance metadata: knowing which upstream commit a file came from

PH-Tools/PHX can edit a shape file's *content* to fix bugs without changing its version stem — confirmed directly (`gh api "repos/PH-Tools/PHX/commits?path=PHX/PHPP/phpp_localization/EN_10_6IP.json&per_page=1"`): `EN_10_6IP.json` was last touched 2025-09-30, while its six siblings were all last touched 2025-03-08. Without a record of *which* upstream state a given `output/*.md` came from, two files sharing the same `<version>_new.md` name from different days are indistinguishable.

`metadata.py` embeds a small `key: value` block inside a single HTML comment in the file's preamble (before the first `## ` heading) — the same region `normalize`'s own `<!-- normalized: ... -->` annotations already live in safely, invisible to `map_parser.py` and to any hand-written file that predates this feature:

```
<!-- phpp-shape-sync metadata
     source_version: EN_10_6IP
     source_commit_sha: 6e248142dffe9241dc5ef0d80d63ce2a7c084162
     source_commit_date: 2025-09-30T12:17:31Z
     generated_at: 2026-07-02T18:50:42Z
     normalized_at: 2026-07-02T18:51:10Z
     normalized_against: /Users/smini/Documents/Coding/PHX_pyxl/Data/Example_IP.xlsx
     normalized_workbook_mtime: 2026-06-29T18:03:10Z
-->
```

`generate` writes `source_version`/`source_commit_sha`/`source_commit_date` (from `github_source.get_file_last_commit()`, best-effort — never blocks `generate` if the extra API call fails) and `generated_at`. `normalize` merges in `normalized_at`/`normalized_against`/`normalized_workbook_mtime` via `upsert_metadata_block()`, which updates the *existing* block in place rather than adding a second one, so a normalized file still carries its original `generate`-time provenance. The `timestamps` command (see Commands below) reads this block back out, for one file or as a comparison between two.

### Validation loop

`generate` and `normalize` both reuse the real parser instead of re-implementing one: after writing output, they import `map_parser.py` directly from PHX_pyxl (an installed `phpp_tool`, else the `PHX_PYXL_SRC` folder, else the sibling checkout `../PHX_pyxl/src`; `sys.path` insert, read-only) and call `parse_field_map()` on the freshly written file, so "does this file actually parse under the real tool" is answered immediately.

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
├── pyproject.toml             ← deps: click, requests, openpyxl; dev group: pytest, Ruff, isort, ty, coverage
├── uv.lock                    ← locked development environment (`uv sync`)
├── scripts/                   ← check_ratchet.py / run_with_coverage.py + their baselines (Step 2 of the review gate)
├── src/
│   └── phpp_shape_sync/
│       ├── __init__.py
│       ├── cli.py             ← Click CLI: list-versions / check / generate / normalize / timestamps, validates via PHX_pyxl's map_parser
│       ├── github_source.py   ← list/fetch upstream shape JSON + get_file_last_commit() (unauthenticated GitHub API, PH-Tools/PHX)
│       ├── atomic.py          ← atomic file output (temp file beside the destination, then replace) used by cache.py and cli.py
│       ├── cache.py           ← persists last-seen JSON per version under cache/
│       ├── diff.py            ← structural dict diff (added/removed/changed leaf paths)
│       ├── renderer.py        ← shape JSON -> local markdown field-map renderer (the core piece)
│       ├── normalizer.py      ← cross-checks a generated file against a real .xlsx via openpyxl + PHX_pyxl's locators
│       └── metadata.py        ← reads/writes the provenance comment block (source commit, generated/normalized timestamps)
├── cache/                     ← gitignored; snapshots of last-seen upstream JSON, one per version
├── output/                    ← generated `<version>_new.md` / `<version>_normalized.md` files land here
└── tests/
    ├── test_renderer.py       ← per-pattern unit tests + real-fixture integration test
    ├── test_diff.py
    ├── test_normalizer.py     ← per-scenario tests against a synthetic openpyxl-built workbook fixture
    ├── test_atomic.py         ← a failed write leaves the previous file (and cache snapshot) intact, no temp file behind
    ├── test_metadata.py       ← extract/render/upsert round-tripping, including a simulated generate->normalize sequence
    └── fixtures/
        ├── mini_shape.json    ← small synthetic shape covering every renderer pattern
        └── EN_10_6IP.json     ← real upstream shape file, saved for offline/deterministic tests
```

---

## Commands

### Setup

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### Running the test suite

```bash
uv run pytest tests/ -v          # 54 tests, no network needed (PHX_pyxl is found as an installed package, via PHX_PYXL_SRC, or as ../PHX_pyxl)
```

### `phpp-shape-sync list-versions` — list upstream PHPP shape-file versions

```bash
phpp-shape-sync list-versions [--timestamps/--no-timestamps]
```

- `--timestamps/--no-timestamps` — also show each version's last upstream commit date, via `github_source.get_file_last_commit()` (one extra API call per version; default: `--no-timestamps`). A shape file's content can be edited without its version stem changing, so this can genuinely differ between neighbors — confirmed for real: `EN_10_6IP` was last touched 2025-09-30 while its six siblings were all last touched 2025-03-08.

Lists every shape-file version available in PH-Tools/PHX's `phpp_localization/` directory, noting which local field-map file each of the two in-use versions (`EN_10_6`, `EN_10_6IP`) corresponds to.

Example:

```bash
phpp-shape-sync list-versions --timestamps
```

### `phpp-shape-sync check` — report what changed upstream since the last check

```bash
phpp-shape-sync check VERSION
```

- `VERSION` (positional, required) — an upstream shape-file stem, e.g. `EN_10_6IP` or `EN_10_6`. Fetched fresh from PH-Tools/PHX and diffed against the last-cached snapshot for the same version.

Example:

```bash
phpp-shape-sync check EN_10_6IP
```

### `phpp-shape-sync generate` — render a candidate field-map file

```bash
phpp-shape-sync generate VERSION [--validate/--no-validate]
```

- `VERSION` (positional, required) — an upstream shape-file stem, e.g. `EN_10_6IP` or `EN_10_6`.
- `--validate/--no-validate` — validate the generated file parses via `PHX_pyxl`'s real `map_parser.py` (default: `--validate`).

Example:

```bash
phpp-shape-sync generate EN_10_6IP
```

Writes `output/<VERSION>_new.md`.

### `phpp-shape-sync normalize` — cross-check a candidate against a real workbook

```bash
phpp-shape-sync normalize MAP_FILE PHPP_XLSX [--validate/--no-validate] [--suggest-fixes/--no-suggest-fixes]
```

- `MAP_FILE` (positional, required) — path to a candidate field-map markdown file (typically `generate`'s output).
- `PHPP_XLSX` (positional, required) — path to a real, representative PHPP `.xlsx` workbook to resolve locators against (~20s: openpyxl loads it twice).
- `--validate/--no-validate` — validate the normalized file parses via `PHX_pyxl`'s real `map_parser.py` (default: `--validate`).
- `--suggest-fixes/--no-suggest-fixes` — fuzzy-match unresolved locators against real workbook text and auto-apply single, unambiguous, high-confidence fixes (always annotated); weaker matches are listed as suggestions instead (default: `--no-suggest-fixes` — off, never guesses unless asked).

Examples:

```bash
phpp-shape-sync normalize output/EN_10_6IP_new.md ../PHX_pyxl/Data/Example_IP.xlsx
phpp-shape-sync normalize output/EN_10_6IP_new.md ../PHX_pyxl/Data/Example_IP.xlsx --suggest-fixes
```

Writes `output/<stem>_normalized.md`. Then review by hand, e.g.:

```bash
diff output/EN_10_6IP_normalized.md ../PHX_pyxl/phpp-field-mapping/EN_10_6_IP.md
```

### `phpp-shape-sync timestamps` — show or compare embedded provenance metadata

```bash
phpp-shape-sync timestamps MAP_FILE [MAP_FILE2]
```

- `MAP_FILE` (positional, required) — a `generate`d/`normalize`d markdown field-map file to read the provenance metadata block from (see "Provenance metadata" above).
- `MAP_FILE2` (positional, optional) — a second such file. When given, both files' metadata are shown, followed by a comparison: whether they share the same `source_version`/`source_commit_sha` (identical upstream content vs. genuinely different), which was `generated_at`/`normalized_at` more recently, and whether one has been normalized and the other hasn't.

Neither argument needs to have a metadata block at all — a hand-written file, or one generated before this feature existed, is reported as "No phpp-shape-sync metadata found" rather than raising an error.

Examples:

```bash
phpp-shape-sync timestamps output/EN_10_6IP_new.md
phpp-shape-sync timestamps output/EN_10_6IP_new.md output/EN_10_6IP_normalized.md
```

---

## Known Limitations

`generate` + `normalize` (optionally `--suggest-fixes`) is not guaranteed to produce a file that's structurally identical to a hand-edited field map from the same source, even after every known renderer bug is fixed. Verified by parsing both a pipeline output and its real `PHX_pyxl/phpp-field-mapping/*.md` counterpart through the actual `map_parser.py` and diffing the *parsed dicts* (not text) — for both localizations in active use:

- **`EN_10_6IP`** (IP/imperial) vs. `EN_10_6_IP.md`: 890 of ~931 leaf values identical.
- **`EN_10_6`** (SI) vs. `EN_10_6_SI.md`: 1010 of ~1054 leaf values identical (95.8%) — audited the same way after the `EN_10_6IP` fixes below already existed, and found **no new bug patterns**: the exact same categories recur (the `row`/`row_offset` alias, the `UVALUES` `variants_*` placement style, new upstream fields the hand file hasn't absorbed), and none of `EN_10_6IP`'s unit-drift problem, since the SI hand file already uses SI units correctly. One SI-specific, already-understood finding: `normalize` renamed `## U-Values` → `## U-values` (case only) — matches known issue #18 in the top-level `HANDOFF.md` ("purely a casing mismatch"), harmless because `resolve_sheet_name()` already matches case-insensitively.

The residual differences in both cases fall into the same categories:

### 1. Cosmetic-only — zero functional impact

- **`row` vs `row_offset` key naming** on DHW piping row-tables — purely which table header text the renderer emits (`Field | Row | Unit` vs `Field | Row Offset | Unit`); `reader.py` consumes both identically via `.get("row_offset", field_spec.get("row", 0))`.
- **Prose, headings, `<!-- normalized: ... -->` audit comments** — `map_parser.py` never reads free text outside its recognized bullet/table/heading structures.
- A handful of depth-0 flat scalar dicts (e.g. `summary_rows`, `PV.columns`) render as bullets here even where the hand file inconsistently used a table for the identical shape (see "Shape-driven rendering" above) — both forms parse to equivalent literal values.

### 2. Genuine upstream drift the hand file hasn't absorbed yet

The largest surviving category (~123 changed leaf values in the `EN_10_6IP` case) is almost entirely **stale SI units in a file named `_IP`**: `ADDNL_VENT`, `AREAS`, `COMPONENTS`, `WINDOWS`, `COOLING_UNITS`, `CLIMATE`, `UVALUES`, and `SHADING` all still carry metric units (`MM`, `M2`, `W/MK`, `M3/HR`) in the hand-maintained file, while `generate`'s pipeline correctly resolves imperial units (`IN`, `FT2`, `BTU/HR-FT-F`, `CFM`) from current upstream JSON — on top of the already-documented `IP_`-prefixed named ranges and the `U-Values`→`R-Values` sheet rename. This is upstream having moved on, not a rendering defect; a human has to decide whether and how to backport it into the hand-maintained files, which `normalize` deliberately never does automatically (see Constraints below).

### 3. Locator issues needing a human, not a renderer fix

- **`ADDNL_VENT.ducts`'s entry marker only resolves against a filled workbook.** Run `normalize` against `Empty_IP.xlsx` (a genuinely blank template) and this locator stays unresolved even with `--suggest-fixes`, because the repeating block's `"1"` row marker simply isn't present as text anywhere in a template with no data entered yet. Run against `Example_IP.xlsx` (filled with real data) and it resolves cleanly. **Always prefer a filled, representative workbook over a blank template when running `normalize`** — a blank template can under-resolve repeating-block locators that a filled example satisfies.

### 4. The table-vs-bullets classification is a heuristic, not a guarantee

`_render_dict_field`'s decision for a flat scalar dict nested inside a section (table vs. bullets) is a **majority vote**: it renders as a `Field | Column` table when column-shaped values outnumber non-column ones (`column_like * 2 > len(non_none)`), tolerating a minority of stray non-column values (e.g. Climate `ud_block.input_columns`, 24/25 real columns with one `summer_delta_t_unit: "DELTA-F"` outlier) without mistaking a dict of mostly-non-column values (e.g. Variants `ventilation.input_item_names`, 0 real columns) for one. This threshold was tuned against every case found in the real `EN_10_6IP`/`EN_10_6` shape files, including two real bugs it fixed along the way:

- A dict mixing exactly one genuine column (e.g. `UVALUES.constructor`'s `result_val_col: "R"`) among many non-column config values (`rsi_row_offset`, `phpp_id_num_col_offset`, etc.) must **not** table-ize the whole group — an earlier `any()`-based version did, mislabeling `rsi_row_offset: 4` as if `4` were a column letter (the same class of danger as the historical `DELTA-C` bug that once crashed `PHX_xlwg`'s AppleScript call outright).
- A dict's own table-worthiness must not depend on whether a *sibling* partition (an `InputItem` field like `installed_power` or `display_name`) also happens to live in the same dict — they render as separate blocks regardless, so gating one partition's decision on another's presence previously demoted `ELEC_NON_RES.lighting_rows`'s 22 scalar fields to bullets for no good reason.
- A bare int/float scalar sibling of row-shaped `InputItem` fields (e.g. `DHW.branch_piping`'s `num_taps: 4`) is treated as an implicit row number and folded into the same row table — left as a scalar it would land in `items`, where `_read_row_offset_section` (which only ever iterates `row_fields`) would silently never read it.

Despite this tuning, **the majority-vote rule is not proven correct for every shape upstream could ever introduce** — a future dict with, say, an even split of column-like and non-column values, or a very small sample size, has no verified-correct answer here. Any new PHPP version's shape file is worth spot-checking with `generate` + `normalize` + a manual diff against the corresponding hand file before trusting the classification blindly, exactly as this project's own test suite (`tests/test_renderer.py`) does for the cases discovered so far.

### 5. Provenance metadata is best-effort, not guaranteed complete

`generate`'s `source_commit_sha`/`source_commit_date` fields come from a second, separate GitHub API call (`get_file_last_commit()`) beyond the shape-file fetch itself — if that call fails or is rate-limited, `generate` still succeeds and still writes a metadata block, just without those two fields (`source_version`/`generated_at` are always present, since they don't depend on the network). `timestamps`/`list-versions --timestamps` handle a missing field by omitting it from the comparison rather than erroring, but a file generated during a GitHub outage or rate-limit window will have a visibly thinner provenance record than usual.

---

## Constraints

- **Never overwrite the real field maps** — `generate`/`normalize` only ever write to this project's own `output/` directory.
- **Manual run only** — no scheduling; the user runs `check`/`generate`/`normalize` by hand.
- **Read-only with respect to PHX_pyxl/PHX_xlwg** — the only interaction with those sibling repos is importing `map_parser.py` and `locators.py` (never modified).
- **`normalize` never guesses at a broken locator by default** — anything that doesn't resolve against the representative workbook (missing sheet, label not found, undefined named range) is flagged with an inline comment for human review. `--suggest-fixes` is opt-in, and even then only auto-applies a fix when it's both high-confidence (≥ 0.90 similarity) and unambiguous (no close second candidate) — anything weaker is listed as a suggestion, never applied.
- **`normalize` only validates a locator when the real reader would actually use it** — `_section_locator_requirements()` mirrors `reader.py`'s own dispatch precedence (an `entry_row_start` override can make a `header_locator`/`entry_locator` partially or entirely unused), so a locator the real pipeline never consults is never flagged as broken.
- **No auth required** — PH-Tools/PHX is a public repo; `GITHUB_TOKEN` is honored if set (raises the unauthenticated rate limit) but not required.
- **Output is always a candidate, not authoritative** — even a clean `Validation OK` parse result only proves the file is well-formed, not that every stylistic choice matches the hand-tuned original; always diff before applying anything by hand.
