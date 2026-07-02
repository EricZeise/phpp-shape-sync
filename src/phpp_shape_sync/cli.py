"""CLI for phpp-shape-sync.

    phpp-shape-sync list-versions [--timestamps]
    phpp-shape-sync check <version>
    phpp-shape-sync generate <version> [--no-validate]
    phpp-shape-sync normalize <map_file> <phpp_xlsx> [--no-validate]
    phpp-shape-sync timestamps <map_file> [<map_file2>]

`version` is an upstream shape-file stem from PH-Tools/PHX's
phpp_localization/ directory, e.g. EN_10_6IP or EN_10_6.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import click

from phpp_shape_sync import cache, github_source
from phpp_shape_sync.diff import diff_shapes
from phpp_shape_sync.github_source import GitHubSourceError
from phpp_shape_sync.metadata import extract_metadata, upsert_metadata_block
from phpp_shape_sync.normalizer import MAP_PARSER_SRC, ensure_phpp_tool_importable, normalize
from phpp_shape_sync.renderer import render_shape

OUTPUT_DIR = Path(__file__).resolve().parent.parent.parent / "output"

# The two upstream versions actually in use locally today, and which
# hand-maintained field-map file each one was originally derived from --
# shown by `list-versions` so it's obvious what to diff generated output
# against. See HANDOFF.md for the full picture.
_KNOWN_LOCAL_COUNTERPARTS = {
    "EN_10_6": "EN_10_6_SI.md (PHX_pyxl/PHX_xlwg, phpp-field-mapping/)",
    "EN_10_6IP": "EN_10_6_IP.md (PHX_pyxl/PHX_xlwg, phpp-field-mapping/)",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@click.group()
def main() -> None:
    """Check PH-Tools/PHX for PHPP shape-file updates and generate candidate field maps."""


@main.command("list-versions")
@click.option(
    "--timestamps/--no-timestamps",
    default=False,
    help=(
        "Show each version's last upstream commit date (one extra API call "
        "per version -- a shape file's content can be edited without its "
        "version stem changing, so this can differ from its neighbors)."
    ),
)
def list_versions_cmd(timestamps: bool) -> None:
    """List the PHPP shape-file versions available upstream."""
    try:
        versions = github_source.list_versions(with_timestamps=timestamps)
    except GitHubSourceError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    if not versions:
        click.echo("No shape files found upstream.")
        return

    for entry in versions:
        counterpart = _KNOWN_LOCAL_COUNTERPARTS.get(entry["version"])
        line = f"{entry['version']:<12} {entry['size']:>7} bytes  sha {entry['sha'][:10]}"
        if timestamps:
            date = entry.get("last_commit_date") or "unknown"
            line += f"  last upstream change: {date}"
        if counterpart:
            line += f"  -> {counterpart}"
        click.echo(line)


@main.command("check")
@click.argument("version")
def check_cmd(version: str) -> None:
    """Fetch VERSION and report what changed since the last cached snapshot."""
    try:
        new_data = github_source.fetch_shape_json(version)
    except GitHubSourceError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    old_data = cache.load_cached(version)
    lines = diff_shapes(old_data, new_data)

    if old_data is None:
        click.echo(f"No prior cache for {version!r} -- treating everything as new.")
    if not lines:
        click.echo(f"No changes for {version!r} since last check.")
    else:
        click.echo(f"{len(lines)} change(s) for {version!r}:")
        for line in lines:
            click.echo(f"  {line}")

    cache.save_cache(version, new_data)


@main.command("generate")
@click.argument("version")
@click.option(
    "--validate/--no-validate",
    default=True,
    help="Validate the generated file parses via PHX_pyxl's map_parser.py.",
)
def generate_cmd(version: str, validate: bool) -> None:
    """Render VERSION's upstream shape JSON to a candidate markdown field map."""
    try:
        data = github_source.fetch_shape_json(version)
    except GitHubSourceError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    cache.save_cache(version, data)

    fields = {"source_version": version}
    commit = github_source.get_file_last_commit(version)
    if commit:
        fields["source_commit_sha"] = commit["sha"]
        fields["source_commit_date"] = commit["date"]
    fields["generated_at"] = _utc_now()
    markdown = upsert_metadata_block(render_shape(data, version), fields)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / f"{version}_new.md"
    out_path.write_text(markdown, encoding="utf-8")
    click.echo(f"Wrote {out_path}")

    counterpart = _KNOWN_LOCAL_COUNTERPARTS.get(version)
    if counterpart:
        click.echo(f"Review against: {counterpart}")

    if validate:
        _validate_output(out_path)


@main.command("normalize")
@click.argument("map_file", type=click.Path(exists=True, path_type=Path))
@click.argument("phpp_xlsx", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--validate/--no-validate",
    default=True,
    help="Validate the normalized file parses via PHX_pyxl's map_parser.py.",
)
@click.option(
    "--suggest-fixes/--no-suggest-fixes",
    default=False,
    help=(
        "Fuzzy-match unresolved locators against real workbook text and "
        "auto-apply single, unambiguous, high-confidence fixes (always "
        "annotated); weaker matches are listed as suggestions instead. "
        "Off by default -- normalize never guesses unless asked."
    ),
)
def normalize_cmd(map_file: Path, phpp_xlsx: Path, validate: bool, suggest_fixes: bool) -> None:
    """Cross-check MAP_FILE against a real, representative PHPP_XLSX workbook.

    Fills in (input)/(output) tags on label-anchored fields and corrects
    sheet names to match the workbook's actual tabs -- the two things a
    `generate`d candidate can't derive from upstream JSON alone. Anything
    that doesn't resolve against the workbook is flagged with an inline
    comment for human review. With --suggest-fixes, unresolved locators are
    also fuzzy-matched against the workbook; only unambiguous, high-confidence
    matches get auto-applied (always visibly annotated), everything else is
    listed as a suggestion rather than applied.
    """
    click.echo(f"Opening {phpp_xlsx} (this can take ~20s for a full PHPP workbook)...")
    try:
        patched, report = normalize(map_file, phpp_xlsx, suggest_fixes=suggest_fixes)
    except Exception as exc:  # noqa: BLE001 -- surface openpyxl/parser errors plainly
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    workbook_fields = {
        "normalized_at": _utc_now(),
        "normalized_against": str(phpp_xlsx),
    }
    try:
        mtime = datetime.fromtimestamp(phpp_xlsx.stat().st_mtime, tz=timezone.utc)
        workbook_fields["normalized_workbook_mtime"] = mtime.strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        pass
    patched = upsert_metadata_block(patched, workbook_fields)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = map_file.stem
    if stem.endswith("_new"):
        stem = stem[: -len("_new")]
    out_path = OUTPUT_DIR / f"{stem}_normalized.md"
    out_path.write_text(patched, encoding="utf-8")
    click.echo(f"Wrote {out_path}")
    click.echo("")
    for line in report.summary_lines():
        click.echo(line)

    if validate:
        _validate_output(out_path)


_METADATA_FIELD_ORDER = [
    "source_version",
    "source_commit_sha",
    "source_commit_date",
    "generated_at",
    "normalized_at",
    "normalized_against",
    "normalized_workbook_mtime",
]


@main.command("timestamps")
@click.argument("map_file", type=click.Path(exists=True, path_type=Path))
@click.argument("map_file2", type=click.Path(exists=True, path_type=Path), required=False)
def timestamps_cmd(map_file: Path, map_file2: Path | None) -> None:
    """Show MAP_FILE's embedded phpp-shape-sync metadata, or compare two files.

    Reads the provenance comment `generate`/`normalize` embed (source
    version, upstream commit, when it was generated/normalized, and
    against which workbook) -- not present at all on a hand-written file
    or one generated before this feature existed, which is reported
    plainly rather than treated as an error.
    """
    _print_metadata(map_file)
    if map_file2 is None:
        return

    click.echo("")
    _print_metadata(map_file2)
    click.echo("")
    click.echo("Comparison:")
    _compare_metadata(map_file, map_file2)


def _print_metadata(path: Path) -> None:
    fields = extract_metadata(path.read_text(encoding="utf-8"))
    click.echo(f"{path}")
    if not fields:
        click.echo("  No phpp-shape-sync metadata found (hand-written file, or "
                   "generated before this feature existed).")
        return
    ordered_keys = [k for k in _METADATA_FIELD_ORDER if k in fields]
    ordered_keys += [k for k in fields if k not in _METADATA_FIELD_ORDER]
    for key in ordered_keys:
        click.echo(f"  {key + ':':<28} {fields[key]}")


def _compare_metadata(path1: Path, path2: Path) -> None:
    fields1 = extract_metadata(path1.read_text(encoding="utf-8"))
    fields2 = extract_metadata(path2.read_text(encoding="utf-8"))

    if not fields1 or not fields2:
        click.echo("  At least one file has no metadata -- nothing to compare.")
        return

    v1, v2 = fields1.get("source_version"), fields2.get("source_version")
    if v1 and v2 and v1 != v2:
        click.echo(f"  Different source versions: {v1!r} vs {v2!r}.")
    elif v1 and v2:
        click.echo(f"  Same source version: {v1!r}.")

    c1, c2 = fields1.get("source_commit_sha"), fields2.get("source_commit_sha")
    if c1 and c2:
        if c1 == c2:
            click.echo("  Same upstream commit -- both generated from identical source content.")
        else:
            click.echo(f"  Different upstream commits ({c1[:10]} vs {c2[:10]}) -- "
                       "source content may differ even if the version stem matches.")

    g1, g2 = fields1.get("generated_at"), fields2.get("generated_at")
    if g1 and g2 and g1 != g2:
        newer = path1 if g1 > g2 else path2
        click.echo(f"  {newer} was generated more recently ({max(g1, g2)}).")

    n1, n2 = "normalized_at" in fields1, "normalized_at" in fields2
    if n1 != n2:
        normalized_path = path1 if n1 else path2
        unnormalized_path = path2 if n1 else path1
        click.echo(f"  {normalized_path} has been normalized; {unnormalized_path} has not.")
    elif n1 and n2:
        na1, na2 = fields1.get("normalized_at"), fields2.get("normalized_at")
        if na1 and na2 and na1 != na2:
            newer = path1 if na1 > na2 else path2
            click.echo(f"  {newer} was normalized more recently ({max(na1, na2)}).")


def _validate_output(path: Path) -> None:
    ensure_phpp_tool_importable()
    try:
        from phpp_tool.map_parser import FieldMapError, parse_field_map
    except ImportError as exc:
        click.echo(
            f"Skipping validation -- couldn't import map_parser from "
            f"{MAP_PARSER_SRC}: {exc}",
            err=True,
        )
        return

    try:
        result = parse_field_map(path)
    except FieldMapError as exc:
        click.echo(f"Validation FAILED: {exc}", err=True)
        sys.exit(1)

    click.echo(f"Validation OK -- {len(result)} worksheet(s) parsed cleanly.")


if __name__ == "__main__":
    main()
