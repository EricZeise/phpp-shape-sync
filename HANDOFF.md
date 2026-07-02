# phpp-shape-sync — Handoff (updated 2026-07-02, end of session)

**Read this first if picking up mid-session.** For full architectural detail, read `docs/phpp-shape-sync-strategy-and-routines.md` (the "Part 2"-equivalent command reference, plus a `## Known Limitations` section) and `README.md`. This file is the "what's the state, what changed, what's next" briefing — it doesn't repeat what those already say in full.

---

## ⚠️ Uncommitted work — read before doing anything else

GitHub (`https://github.com/EricZeise/phpp-shape-sync`, public) only has **one commit** — the initial scaffold. Everything built since then (the entire `normalize` command, `--suggest-fixes`, three real renderer bug fixes, all doc updates, and the provenance-metadata feature) is sitting **uncommitted** in the working tree:

```
 M README.md
 M docs/phpp-shape-sync-strategy-and-routines.md
 M src/phpp_shape_sync/cli.py
 M src/phpp_shape_sync/github_source.py
 M src/phpp_shape_sync/renderer.py
 M tests/fixtures/mini_shape.json
 M tests/test_renderer.py
?? src/phpp_shape_sync/metadata.py
?? tests/test_metadata.py
```

This was deliberate — commits were never requested, and per this project's own working norms, commits only happen when explicitly asked. But it means **a `git reset --hard` or similar right now would destroy most of this session's work**. First thing to do in a new session: either commit this (ask the user first) or at minimum confirm it's still there before touching git.

---

## What this project is

A standalone Python CLI that checks [PH-Tools/PHX](https://github.com/PH-Tools/PHX) for updates to its PHPP "shape" JSON (`PHX/PHPP/phpp_localization/*.json`) and generates/cross-checks candidate field-map markdown files for `PHX_pyxl`/`PHX_xlwg` (sibling repos at `/Users/smini/Documents/Coding/PHX_pyxl/`, `/Users/smini/Documents/Coding/PHX_xlwg/`) — never overwriting the real hand-maintained field maps there. Built from scratch this session.

## Current state

- **48 tests pass**, `pytest tests/ -v`, no network needed (a handful skip if the `PHX_pyxl` sibling repo isn't present).
- **Five CLI commands**, all implemented and verified against the real PH-Tools/PHX repo and real PHPP workbooks:
  | Command | Does |
  |---|---|
  | `list-versions [--timestamps]` | Lists upstream shape versions; `--timestamps` adds each one's last-commit date |
  | `check VERSION` | Diffs a version against the last-cached snapshot |
  | `generate VERSION [--validate]` | Renders a candidate `.md` from upstream JSON, embeds provenance metadata |
  | `normalize MAP_FILE PHPP_XLSX [--validate] [--suggest-fixes]` | Cross-checks a candidate against a real workbook, adds `(input)`/`(output)` tags, corrects sheet names, optionally fuzzy-fixes unresolved locators |
  | `timestamps MAP_FILE [MAP_FILE2]` | Shows/compares the embedded provenance metadata |
- **GitHub:** public, one commit, work not yet pushed past that (see warning above).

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
5. **A deep structural diff** (parsing both real and generated files through `map_parser.py` and comparing the parsed dicts, not text) found `generate`+`normalize --suggest-fixes` output for `EN_10_6IP` currently comes out **888 of ~931 leaf values identical** to the real hand file; the remainder is almost entirely genuine SI-vs-IP unit drift the hand file hasn't absorbed yet (a real, useful finding, not a rendering defect) plus one known locator limitation (`ADDNL_VENT.ducts`'s entry marker only resolves against a filled workbook, not a blank template).

## Environment / quick start

```bash
cd /Users/smini/Documents/Coding/phpp-shape-sync
source .venv/bin/activate   # venv already exists, python3.13
pytest tests/ -v

# Real run against the sibling repos already on this machine:
phpp-shape-sync generate EN_10_6IP
phpp-shape-sync normalize output/EN_10_6IP_new.md /Users/smini/Documents/Coding/PHX_pyxl/Data/Example_IP.xlsx --suggest-fixes
phpp-shape-sync timestamps output/EN_10_6IP_new.md output/EN_10_6IP_normalized.md
```

`GITHUB_TOKEN` env var is optional (raises the unauthenticated GitHub API rate limit; not required for normal use).

## Suggested next steps

- **Decide whether to commit and push the uncommitted work** (see warning at top) — nothing past the initial scaffold is backed up on GitHub right now.
- **Run the same `generate`/`normalize` pipeline against `EN_10_6` (the SI version)** and its corresponding `EN_10_6_SI.md` hand file — everything so far has been verified against `EN_10_6IP` specifically; the SI path exercises the same code but hasn't been diff-audited the same way.
- **Consider whether the two still-open field-map-data issues** (stale SI units in the `_IP` hand file; `ADDNL_VENT.ducts` needing a filled workbook) are worth acting on in `PHX_pyxl`/`PHX_xlwg` themselves — `phpp-shape-sync` surfaces these but deliberately never edits those repos.
- **The table-vs-bullets majority-vote heuristic (`renderer.py`) is tuned, not proven** — if a future PHPP version's shape JSON introduces a genuinely new dict shape, verify `generate`'s output against that version's hand file (once one exists) before trusting it.
