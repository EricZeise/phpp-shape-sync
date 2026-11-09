"""Atomic output: a failure at any point leaves the previous file untouched and no temporary file."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from phpp_shape_sync import atomic, cache
from phpp_shape_sync.atomic import atomic_write_bytes, atomic_write_text


def _only(folder: Path, name: str) -> bool:
    return sorted(p.name for p in folder.iterdir()) == [name]


def test_writes_a_new_file_and_creates_its_folder(tmp_path: Path) -> None:
    target = tmp_path / "output" / "x_new.md"
    atomic_write_text(target, "# candidate\n")
    assert target.read_text(encoding="utf-8") == "# candidate\n"
    assert _only(target.parent, "x_new.md")
    assert stat.S_IMODE(target.stat().st_mode) == 0o644


def test_replaces_an_existing_file_and_keeps_its_mode(tmp_path: Path) -> None:
    target = tmp_path / "out.bin"
    target.write_bytes(b"old")
    target.chmod(0o600)
    atomic_write_bytes(target, b"new")
    assert target.read_bytes() == b"new"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert _only(tmp_path, "out.bin")


def test_a_failure_while_replacing_keeps_the_old_file(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "out.bin"
    target.write_bytes(b"old")

    def boom(*_args, **_kwargs):
        raise OSError("cannot replace")

    monkeypatch.setattr(atomic.os, "replace", boom)
    with pytest.raises(OSError, match="cannot replace"):
        atomic_write_bytes(target, b"new")
    assert target.read_bytes() == b"old"
    assert _only(tmp_path, "out.bin")


def test_a_failure_while_writing_keeps_the_old_file(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "out.bin"
    target.write_bytes(b"old")

    def boom(_fd):
        raise OSError("disk full")

    monkeypatch.setattr(atomic.os, "fsync", boom)
    with pytest.raises(OSError, match="disk full"):
        atomic_write_bytes(target, b"new")
    assert target.read_bytes() == b"old"
    assert _only(tmp_path, "out.bin")


def test_a_failed_cache_save_keeps_the_previous_snapshot(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    cache.save_cache("EN_10_6IP", {"v": 1})
    monkeypatch.setattr(atomic.os, "replace", lambda *_a, **_k: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(OSError):
        cache.save_cache("EN_10_6IP", {"v": 2})
    monkeypatch.undo()
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    assert cache.load_cached("EN_10_6IP") == {"v": 1}
    assert len(list(tmp_path.iterdir())) == 1
