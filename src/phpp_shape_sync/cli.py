"""CLI for phpp-shape-sync.

    phpp-shape-sync list-versions
    phpp-shape-sync check <version>
    phpp-shape-sync generate <version> [--no-validate]
    phpp-shape-sync normalize <map_file> <phpp_xlsx> [--no-validate]

`version` is an upstream shape-file stem from PH-Tools/PHX's
phpp_localization/ directory, e.g. EN_10_6IP or EN_10_6.
"""

from __future__ import annotations

import sys
from pathlib import Path

import click

from phpp_shape_sync import cache, github_source
from phpp_shape_sync.diff import diff_shapes
from phpp_shape_sync.github_source import GitHubSourceError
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


@click.group()
def main() -> None:
    """Check PH-Tools/PHX for PHPP shape-file updates and generate candidate field maps."""


@main.command("list-versions")
def list_versions_cmd() -> None:
    """List the PHPP shape-file versions available upstream."""
    try:
        versions = github_source.list_versions()
    except GitHubSourceError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    if not versions:
        click.echo("No shape files found upstream.")
        return

    for entry in versions:
        counterpart = _KNOWN_LOCAL_COUNTERPARTS.get(entry["version"])
        line = f"{entry['version']:<12} {entry['size']:>7} bytes  sha {entry['sha'][:10]}"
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

    markdown = render_shape(data, version)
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
