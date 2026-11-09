# phpp-shape-sync

Checks [PH-Tools/PHX](https://github.com/PH-Tools/PHX) for updates to its PHPP
"shape" files (`PHX/PHPP/phpp_localization/*.json`) and renders a candidate
local-format field-map markdown file from them, for manual review against
the hand-maintained field maps in `PHX_pyxl/phpp-field-mapping/` and
`PHX_xlwg/phpp-field-mapping/`.

Background: those hand-maintained field maps were originally derived from
PHX's own internal shape config. PHPP itself gets periodically revised (cell
positions move between versions) and PHX is actively maintained, so upstream
can drift out from under the local copies with no warning. This tool makes
that drift visible.

**This tool never writes into `PHX_pyxl/` or `PHX_xlwg/`.** Output always
lands as a new file for review — it does not overwrite the real field maps
or their known hand-applied corrections.

## Usage

```bash
uv sync                      # .venv from pyproject.toml + uv.lock (brew install uv); or: pip install -e ".[dev]"

# See what PHPP versions/localizations PHX ships upstream
phpp-shape-sync list-versions

# Same, but also show each version's last upstream commit date (one extra
# API call per version) -- a shape file's content can be edited without
# its version stem changing, so this can differ between neighbors.
phpp-shape-sync list-versions --timestamps

# Fetch one version and report what's changed since the last check
# (first run has no cache, so everything is reported as new)
phpp-shape-sync check EN_10_6IP

# Render a candidate field-map file to output/<version>_new.md, and
# validate it actually parses via PHX_pyxl's real map_parser.py
phpp-shape-sync generate EN_10_6IP

# Cross-check that candidate against a real, representative PHPP workbook:
# adds (input)/(output) tags and corrects sheet names by inspecting the
# workbook's actual structure, flags anything that doesn't resolve.
# Writes output/EN_10_6IP_normalized.md. ~20s (openpyxl loads a full PHPP
# workbook twice).
phpp-shape-sync normalize output/EN_10_6IP_new.md ../PHX_pyxl/Data/Example_IP.xlsx

# Add --suggest-fixes to also fuzzy-match unresolved locators against real
# workbook text and auto-apply single, unambiguous, high-confidence fixes
# (always visibly annotated); weaker matches are listed as suggestions
# instead of applied.
phpp-shape-sync normalize output/EN_10_6IP_new.md ../PHX_pyxl/Data/Example_IP.xlsx --suggest-fixes

# Then review by hand, e.g.:
diff output/EN_10_6IP_normalized.md ../PHX_pyxl/phpp-field-mapping/EN_10_6_IP.md

# Show the provenance metadata generate/normalize embedded in a file, or
# compare two files' metadata (same upstream commit? which is newer? has
# either been normalized?)
phpp-shape-sync timestamps output/EN_10_6IP_new.md
phpp-shape-sync timestamps output/EN_10_6IP_new.md output/EN_10_6IP_normalized.md
```

`GITHUB_TOKEN` is optional (raises the unauthenticated GitHub API rate limit
if you hit it — PH-Tools/PHX is a public repo, so no auth is required for
normal use).

## How the renderer works

The local markdown format supports six addressing strategies (label-anchored,
header+entry blocks, named ranges, absolute addresses, column/row-offset
tables, fixed literal bullets) — reverse-engineered by reading
`PHX_pyxl/src/phpp_tool/map_parser.py`. Rather than hardcoding per-worksheet
output, `renderer.py` dispatches generically on the *shape* of each JSON
value, so it keeps working if PHX adds fields without needing code changes
here. See the docstrings in `renderer.py`, especially `_render_dict_field`,
for the exact (non-obvious, empirically-derived) rules for when a nested
dict becomes a table vs. bullets vs. its own heading.

Two deliberate simplifications versus the hand-written files:
- No `(input)`/`(output)` tag is emitted — upstream JSON carries no such
  marker; it was added by hand locally. (`normalize`, below, fills this in.)
- A few depth-0 flat scalar dicts (e.g. `summary_rows`, `PV.columns`) always
  render as bullets here, matching most of the hand-written file's own
  convention, even in spots where the hand-written file inconsistently used
  a table for the identical shape. Both forms parse to equivalent data.

A raw `|` inside a label or options value (e.g. the real upstream
`phi_certification_class` label, `"Class | Primary energy method"`) is
written unescaped, on purpose — `map_parser.py`'s `_parse_label_row` state
machine already collects every non-`locator_col`-shaped cell and rejoins it
with `" | "`, so it round-trips correctly. An earlier version of this
renderer escaped it as `\|` on the assumption `map_parser.py` needed that;
testing against the real hand file proved that wrong (it parses the raw
version correctly) and the escaping was the actual bug — `map_parser.py`
has no `\|`-unescape logic, so it split the escaped form into a stray
backslash on the wrong cell instead.

Output is only ever a *candidate* file — always diff it against the real
field map before applying anything by hand.

## How `normalize` works

A `generate`d candidate is missing the two things above that only a real
workbook can supply. `normalizer.py` parses the candidate with
`map_parser.parse_field_map()`, opens a representative `.xlsx` with a dual
`openpyxl.load_workbook()` (`data_only=True`/`False`, same as
`PHX_pyxl/src/phpp_tool/reader.py`), and resolves every locator against it
using `PHX_pyxl/src/phpp_tool/locators.py` directly — `resolve_sheet_name()`
for case-insensitive sheet matching, `find_row_in_col()`/
`is_label_anchored_formula()` to find a label and check whether its target
cell holds a formula.

It then **patches the original markdown text in place** rather than
re-rendering from the parsed dict (which would lose the input's exact
formatting): `(input)`/`(output)` gets inserted into a label-anchored
field's table row, a stale `## <heading>` gets corrected with an explanatory
comment beneath it, and anything that doesn't resolve (missing sheet, label
not found, undefined named range) gets flagged with a single aggregated
`<!-- normalized: unresolved against workbook: ... -->` comment block per
worksheet — placed just before that worksheet's closing `---`, never
mid-table, since an HTML comment between table rows would break
`map_parser`'s table-row detection.

**A locator is only validated when the real reader would actually use it.**
`_section_locator_requirements()` mirrors `PHX_pyxl/src/phpp_tool/reader.py`'s
own dispatch precedence: a section with an `entry_row_start` override (e.g.
`CLIMATE.ud_block`, which has a `start_row` literal and no `entry_locator`
at all) can make its `header_locator`/`entry_locator` partially or entirely
unused in the real read pipeline. Validating every locator uniformly used to
flag `ud_block` as broken even though `reader.py` never actually searches
for it — fixed by classifying each locator as `hard` (failure = reported as
unresolved), `soft` (still cross-checked, but only a non-blocking
staleness warning in the real reader — reported separately, not as a hard
failure), or `unused` (never consulted at all — not reported).

**By default, nothing is ever auto-corrected or fuzzy-matched** — unresolved
locators are flagged for human review only. Pass `--suggest-fixes` to opt
into fuzzy-matching (stdlib `difflib`) unresolved locators against real
workbook text (the same column for labels/block locators, `defined_names`
for named ranges); a fix is only auto-applied — always with a visible
`<!-- normalized: auto-fixed via fuzzy match -- verify these: ... -->`
annotation — when it's both high-confidence (similarity ≥ 0.90) *and*
unambiguous (beats the runner-up by ≥ 0.08, or is the only candidate). This
guards against cases like `"Storage type 1"` vs `"Storage type 2"`, which
can score above 0.9 on similarity alone despite being different labels.
Weaker matches are listed as suggestions in the unresolved comment instead.
Confirmed for real: `--suggest-fixes` correctly found and applied the exact
DHW wording fix already documented as known issue #4 in the top-level
`HANDOFF.md`, with no human input.

Output lands at `output/<stem>_normalized.md` (`_new` suffix stripped from
the input's stem if present) — same "never overwrite" rule as `generate`.

## Provenance metadata

PH-Tools/PHX can edit a shape file's *content* to fix bugs without changing
its version stem — confirmed for real: `EN_10_6IP.json` was last touched
2025-09-30 while its six siblings were all last touched 2025-03-08. So two
`output/EN_10_6IP_new.md` files from different days aren't distinguishable
by name alone. `generate` and `normalize` embed a small `key: value` block
inside an HTML comment (invisible to `map_parser.py`, same as `normalize`'s
own `<!-- normalized: ... -->` annotations) recording the upstream commit,
when `generate` ran, and — once normalized — when and against which
workbook. `phpp-shape-sync timestamps FILE [FILE2]` reads it back out, for
one file or as a comparison between two. A hand-written file, or one
generated before this feature existed, is reported as having no metadata
rather than raising an error.

## Known limitations

`generate` + `normalize` is not guaranteed to produce a file structurally
identical to a hand-edited field map from the same source. Verified by
parsing both through the real `map_parser.py` and diffing the *parsed
dicts* (not text) for both localizations in active use: 890 of ~931 leaf
values identical for `EN_10_6IP` (IP), 1010 of ~1054 (95.8%) for `EN_10_6`
(SI) — the SI audit found no new bug patterns, just the same categories
below plus one already-known, harmless case-only sheet rename
(`U-Values`→`U-values`). The rest are either genuinely cosmetic (a
`row`/`row_offset` key-naming choice `reader.py` treats identically,
stylistic table-vs-bullets choices), real upstream drift the hand file
hasn't absorbed yet (stale SI units surviving in the `_IP` file,
`IP_`-prefixed named ranges), or one known locator limitation:
**`ADDNL_VENT.ducts`'s entry marker only resolves against a filled
workbook, not a blank template** — always prefer a filled, representative
`.xlsx` over a blank one when running `normalize`. (A `footprint_unit: "M2"`
value structurally resembling a cell address used to get mistagged
`(address)` instead of `(literal)` here too — fixed by checking the field
name, not the value's shape; see `docs/phpp-shape-sync-strategy-and-routines.md`'s
"Shape-driven rendering" section.)

The table-vs-bullets classification for a nested flat scalar dict is a
**majority vote** (table when column-shaped values outnumber non-column
ones), tuned against every real case found so far but not proven correct
for every shape upstream could ever introduce — spot-check a new PHPP
version's output against the corresponding hand file before trusting it
blindly.

Provenance metadata is best-effort: `source_commit_sha`/`source_commit_date`
come from a second GitHub API call beyond the shape-file fetch itself, so a
file generated during an API failure or rate-limit window will have a
visibly thinner metadata block (missing those two fields, but never a
crash).

Full detail, including three real renderer bugs the table-vs-bullets
tuning uncovered and fixed along the way, is in
[`docs/phpp-shape-sync-strategy-and-routines.md`](docs/phpp-shape-sync-strategy-and-routines.md#known-limitations).

## Tests

```bash
pytest tests/ -v
```

Covers each renderer shape pattern against a synthetic fixture
(`tests/fixtures/mini_shape.json`), an integration test against a real,
saved shape file (`tests/fixtures/EN_10_6IP.json`), `normalize` against
small workbooks built with openpyxl at test time (`test_normalizer.py` —
sheet-name correction, input/output tagging, unresolved-field/sheet/
named-range annotation, the dispatch-precedence hard/soft/unused
classification, and `--suggest-fixes`' auto-fix/suggest-only/regression
behavior), and the provenance metadata block's extract/render/upsert
round-tripping including a simulated `generate`-then-`normalize` sequence
(`test_metadata.py`). Tests that validate output actually parses via
`map_parser.py` are skipped if the `PHX_pyxl` sibling repo isn't present
on the machine.

## Where PHX_pyxl is found

`generate` and `normalize` validate their output with PHX_pyxl's real `map_parser.py` (and `normalize` resolves locators with its `locators.py`). They look for it in this order: an installed `phpp_tool` package, the `PHX_PYXL_SRC` environment variable (the checkout's `src` folder), then the sibling checkout `../PHX_pyxl/src` next to this repository. (Until 2026-11-09 this was a hardcoded absolute path from before PHX_pyxl moved under `PHX/`, so on that layout validation was skipped and 20 tests silently skipped; they all run now.)

## Review gate

The Step 1 gate of PH-Demonstrator's `CodeReview.md` -- all must pass before a commit:

```bash
uv run ruff check . && uv run ruff format --check . && uv run isort --check-only . \
  && uv run ty check --error-on-warning && uv lock --check && uv run pytest -q
```

Settings are in `pyproject.toml` (line length 100, target Python 3.10, the minimum supported). Everything the tool writes -- the cached upstream snapshot and the generated / normalized candidate maps -- goes through `atomic.py` (temp file beside the destination, then replace), so an interrupted run leaves the previous file intact.

### Step 2 (detailed review)

```bash
uv run python scripts/check_ratchet.py       # report-only complexity / design counts and noqa / ty: ignore counts may only go down
uv run python scripts/run_with_coverage.py   # pytest under coverage (7.17.2, Python 3.11+ only) against scripts/coverage_baseline.json
```

Ruff also enforces SIM, PERF, FURB, RUF, ARG, S, T20, N and BLE (ignored on purpose: `S101` -- the tests' asserts; the CLI and scripts may print). Baselines (2026-11-09): 14 report-only findings (`C901` 3, `PLR` 11), 1 `noqa` (a deliberate broad `except` that surfaces openpyxl / parser errors plainly), coverage 61.06 % (the network code in `github_source.py` and the CLI commands that need real workbooks are the uncovered part). `uv lock --upgrade --dry-run` found nothing newer and `pip-audit` found no known vulnerabilities.

