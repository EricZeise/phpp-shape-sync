# phpp-shape-sync — Handoff (updated 2026-07-02, end of session)

**Read this first if picking up mid-session.** For full architectural detail, read `docs/phpp-shape-sync-strategy-and-routines.md` (the "Part 2"-equivalent command reference, plus a `## Known Limitations` section) and `README.md`. This file is the "what's the state, what changed, what's next" briefing — it doesn't repeat what those already say in full.

---

## Repo state: uncommitted changes again

`https://github.com/EricZeise/phpp-shape-sync` (public) is at commit `70c203b`. Since then, the SI-version diff audit and the `*_unit` field-name classification fix (below) updated `renderer.py`, `README.md`, `docs/...`, tests/fixtures, and this file — all currently **uncommitted**:

```
 M HANDOFF.md
 M README.md
 M docs/phpp-shape-sync-strategy-and-routines.md
 M src/phpp_shape_sync/renderer.py
 M tests/fixtures/mini_shape.json
 M tests/test_renderer.py
```

```
70c203b Fix renderer table-vs-bullets bugs, add provenance metadata, docs pass
3c0ff08 Initial commit: phpp-shape-sync
```

`.venv/`, `cache/*.json`, and `output/*.md` stay gitignored (never committed) — only source, tests, fixtures, docs, and `.gitkeep` placeholders are tracked. Commits only happen on explicit request (this project's established norm) — check `git status` and ask before assuming it's safe to reset/discard.

---

## What this project is

A standalone Python CLI that checks [PH-Tools/PHX](https://github.com/PH-Tools/PHX) for updates to its PHPP "shape" JSON (`PHX/PHPP/phpp_localization/*.json`) and generates/cross-checks candidate field-map markdown files for `PHX_pyxl`/`PHX_xlwg` (sibling repos at `/Users/smini/Documents/Coding/PHX_pyxl/`, `/Users/smini/Documents/Coding/PHX_xlwg/`) — never overwriting the real hand-maintained field maps there. Built from scratch this session.

## Current state

- **54 tests pass**, `uv run pytest tests/ -v`, no network needed (a handful skip only if PHX_pyxl is neither installed, nor at `PHX_PYXL_SRC`, nor checked out next to this repository). Since 2026-11-09 the project follows PH-Demonstrator's review gate (`uv`, Ruff, isort, ty -- see README "Review gate"); the hardcoded `/Users/smini/Documents/Coding/PHX_pyxl/src` path (stale since PHX_pyxl moved under `PHX/`, which had silently skipped 20 tests) is gone, and output / cache files are written atomically. Step 2 of the review followed (README "Step 2"): wider Ruff families, `scripts/check_ratchet.py` + `scripts/run_with_coverage.py` with baselines.
- **Five CLI commands**, all implemented and verified against the real PH-Tools/PHX repo and real PHPP workbooks:
  | Command | Does |
  |---|---|
  | `list-versions [--timestamps]` | Lists upstream shape versions; `--timestamps` adds each one's last-commit date |
  | `check VERSION` | Diffs a version against the last-cached snapshot |
  | `generate VERSION [--validate]` | Renders a candidate `.md` from upstream JSON, embeds provenance metadata |
  | `normalize MAP_FILE PHPP_XLSX [--validate] [--suggest-fixes]` | Cross-checks a candidate against a real workbook, adds `(input)`/`(output)` tags, corrects sheet names, optionally fuzzy-fixes unresolved locators |
  | `timestamps MAP_FILE [MAP_FILE2]` | Shows/compares the embedded provenance metadata |
- **GitHub:** public, 2 commits, working tree clean (see above).

## Architecture (one-liner per module)

```
github_source.py  → list/fetch upstream shape JSON + get_file_last_commit() (unauthenticated GitHub API)
cache.py          → persists last-seen JSON per version, for check's diffing
diff.py           → structural dict diff (added/removed/changed leaf paths)
renderer.py       → shape JSON → local markdown field-map (the core piece; shape-driven, not per-worksheet)
normalizer.py     → cross-checks a generated file against a real .xlsx via openpyxl + PHX_pyxl's locators.py
metadata.py       → provenance comment block (source commit, generated/normalized timestamps)
cli.py            → Click CLI wiring all of the above together
```

`renderer.py` and `normalizer.py` both import directly from the `PHX_pyxl` sibling repo (`map_parser.py`, `locators.py`) rather than reimplementing cell/locator resolution — this is intentional and load-bearing; don't vendor copies.

## Key decisions and bugs found this session (why things are the way they are)

Read `docs/phpp-shape-sync-strategy-and-routines.md`'s "Provenance metadata", "Dispatch-precedence", "`--suggest-fixes`", and `## Known Limitations` sections for the full evidence trail. Condensed:

1. **`renderer.py` never escapes a raw `|` in a label/options cell.** An earlier version did (`\|`), on the wrong assumption that `map_parser.py` needed it. Verified directly against the real hand file that it doesn't — `map_parser.py`'s `_parse_label_row` already reconstructs a raw embedded pipe correctly via its own state machine. The escaping was the actual bug (`map_parser.py` has no `\|`-unescape logic).
2. **Table-vs-bullets classification for a nested flat scalar dict is a majority vote** (`column_like * 2 > len(non_none)` in `_render_dict_field`), not `any()` or `all()` — tuned against three real bugs found by diffing generated output against the real hand file structurally (not just as text): `ELEC_NON_RES.lighting_rows`/`UVALUES.constructor` wrongly falling to bullets because a sibling `InputItem` field was present, and `UVALUES.constructor.rsi_row_offset` almost getting mislabeled as a column letter. **This heuristic is not proven correct for every shape upstream could ever introduce** — spot-check new PHPP versions against their hand file before trusting it blindly.
3. **`normalize` only validates a locator when the real reader would actually use it** (`_section_locator_requirements()` mirrors `reader.py`'s dispatch chain) — fixes a false positive where `CLIMATE.ud_block`'s header locator was flagged broken even though `reader.py` never searches for it.
4. **`--suggest-fixes` auto-applies a fix only when high-confidence (≥0.90 `difflib` ratio) AND unambiguous** (beats runner-up by ≥0.08) — guards against cases like `"Storage type 1"` vs `"Storage type 2"` scoring deceptively high on similarity alone.
5. **A deep structural diff** (parsing both real and generated files through `map_parser.py` and comparing the parsed dicts, not text) has now been run for **both** localizations in active use: `generate`+`normalize --suggest-fixes` output for `EN_10_6IP` comes out **890 of ~931 leaf values identical** to `EN_10_6_IP.md`; `EN_10_6` (SI) comes out **1010 of ~1054 identical (95.8%)** against `EN_10_6_SI.md`, audited the same way and confirming **no new bug patterns** — same recurring categories (the `row`/`row_offset` alias, `UVALUES` `variants_*` placement style, new upstream fields the hand file hasn't absorbed yet), none of `EN_10_6IP`'s unit-drift problem (SI hand file already uses SI units correctly), and one already-known, harmless finding: `normalize` renamed `## U-Values` → `## U-values` (case only — matches known issue #18 in the top-level `HANDOFF.md`). One known locator limitation remains, IP-specific: `ADDNL_VENT.ducts`'s entry marker only resolves against a filled workbook, not a blank template.
6. **A unit string like `footprint_unit: "M2"` or `SEER_unit: "W/W"` structurally matches the cell-reference regex** (1-3 letters + digits) and would get mistagged `(address)` instead of `(literal)` if classified by value shape alone — first found during the SI audit above and initially left as a documented "known, accepted" limitation (an explanatory code comment only, no actual code change). The user directly challenged that call: *"The 'M2' is a unit (meters squared - e.g. M^2 without the ^). I thought that you had come up with a resolution to this issue yesterday, Please check."* Checking confirmed no fix had actually been implemented — only documented as accepted, twice. **Now genuinely fixed** in `_render_scalar_bullet()` by classifying on the **field name** first (`key == "unit" or key.endswith("_unit")`), before falling through to value-shape heuristics — verified safe by enumerating every `*_unit`/`unit`-named field in the real shape JSON (all are always descriptive unit labels, never real cell references). This is what moved the counts in item 5 above from 888→890 (IP) and 1008→1010 (SI). Regression test: `test_unit_named_field_tagged_literal_even_if_value_looks_like_a_cell_ref` in `test_renderer.py`. **Lesson:** when a limitation is dismissed as "acceptable" without a concrete tried-and-rejected alternative, that's a sign to keep looking rather than document around it.

## Environment / quick start

```bash
cd /Users/smini/Documents/Coding/PHX/phpp-shape-sync
uv sync                     # builds .venv from uv.lock
uv run pytest tests/ -v

# Real run against the sibling repos already on this machine:
phpp-shape-sync generate EN_10_6IP
phpp-shape-sync normalize output/EN_10_6IP_new.md ../PHX_pyxl/Data/Example_IP.xlsx --suggest-fixes
phpp-shape-sync timestamps output/EN_10_6IP_new.md output/EN_10_6IP_normalized.md
```

`GITHUB_TOKEN` env var is optional (raises the unauthenticated GitHub API rate limit; not required for normal use).

## Suggested next steps

- **Commit and push the current uncommitted changes** (see repo-state section above) — the SI audit's doc updates plus the `*_unit` field-name classification fix (code + test + fixture + docs), not yet asked-for.
- **Both `EN_10_6IP` (IP) and `EN_10_6` (SI) are now diff-audited** — the other 5 upstream shape versions (`EN_10_3`, `EN_10_4A`, `EN_10_4IP`, `EN_9_6A`, `EN_9_7IP`) have no corresponding local hand file to audit against at all, so there's nothing further to diff-audit here unless `PHX_pyxl`/`PHX_xlwg` add support for one of those PHPP versions.
- **Consider whether the two still-open field-map-data issues** (stale SI units in the `_IP` hand file; `ADDNL_VENT.ducts` needing a filled workbook) are worth acting on in `PHX_pyxl`/`PHX_xlwg` themselves — `phpp-shape-sync` surfaces these but deliberately never edits those repos.
- **The table-vs-bullets majority-vote heuristic (`renderer.py`) is tuned, not proven** — if a future PHPP version's shape JSON introduces a genuinely new dict shape, verify `generate`'s output against that version's hand file (once one exists) before trusting it.
- **Remember to commit and push again** once new work accumulates — this project's norm (established this session) is commits only on explicit request, so uncommitted work can build up silently across a long session.
