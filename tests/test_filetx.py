from datetime import datetime

import pytest

import novelharness.filetx as filetx_mod
from novelharness.errors import NotFoundError
from novelharness.filetx import (
    move_to_trash,
    restore_files,
    snapshot_files,
    write_file_safe,
)


def test_snapshot_and_restore_existing_and_new_files(tmp_path):
    old = tmp_path / "a.txt"
    old.write_text("cũ", encoding="utf-8")
    new = tmp_path / "sub" / "b.txt"

    snap = snapshot_files([old, new])

    assert snap == {old: "cũ".encode("utf-8"), new: None}

    old.write_text("mới", encoding="utf-8")
    new.parent.mkdir(parents=True)
    new.write_text("tạo mới", encoding="utf-8")

    restore_files(snap)

    assert old.read_text(encoding="utf-8") == "cũ"
    assert not new.exists()


def test_snapshot_restore_after_delete_recreates_parent_dirs_and_dedups(tmp_path):
    path = tmp_path / "deep" / "nested" / "x.bin"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\x00\x01\x02")

    snap = snapshot_files([path, path])

    assert list(snap) == [path]
    path.unlink()
    path.parent.rmdir()

    restore_files(snap)

    assert path.read_bytes() == b"\x00\x01\x02"


def test_write_file_safe_creates_parents_without_backup(tmp_path):
    cache_dir = tmp_path / "proj" / ".harness"
    target = tmp_path / "proj" / "story" / "new.md"

    write_file_safe(cache_dir, target, "nội dung\n")

    assert target.read_text(encoding="utf-8") == "nội dung\n"
    assert not (cache_dir / "history").exists()


def test_write_file_safe_backs_up_existing_file_under_history(tmp_path):
    cache_dir = tmp_path / "proj" / ".harness"
    target = tmp_path / "proj" / "story" / "a.md"
    target.parent.mkdir(parents=True)
    target.write_text("bản cũ", encoding="utf-8")

    write_file_safe(cache_dir, target, "bản mới")

    assert target.read_text(encoding="utf-8") == "bản mới"
    history = cache_dir / "history"
    backups = list(history.iterdir())
    assert len(backups) == 1
    assert backups[0].name.endswith("-a.md")
    assert backups[0].read_text(encoding="utf-8") == "bản cũ"

    write_file_safe(cache_dir, target, "bản mới 2")

    backups_again = list(history.iterdir())
    assert len(backups_again) == 2
    assert target.read_text(encoding="utf-8") == "bản mới 2"


def test_move_to_trash_moves_file_with_stamp(tmp_path):
    cache_dir = tmp_path / ".harness"
    src = tmp_path / "story" / "bible" / "x.md"
    src.parent.mkdir(parents=True)
    src.write_text("nội dung", encoding="utf-8")

    dest = move_to_trash(cache_dir, src)

    assert not src.exists()
    assert dest.parent == cache_dir / "trash"
    assert dest.name.endswith("-x.md")
    assert dest.read_text(encoding="utf-8") == "nội dung"


def test_move_to_trash_moves_directory_and_handles_collision(tmp_path, monkeypatch):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 30, 10, 20, 30)

    monkeypatch.setattr(filetx_mod, "datetime", FixedDatetime)
    cache_dir = tmp_path / ".harness"
    src = tmp_path / "thu-muc"
    src.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")

    first = move_to_trash(cache_dir, src)

    assert first == cache_dir / "trash" / "20261230-102030-thu-muc"
    assert first.is_dir()
    assert (first / "a.txt").read_text(encoding="utf-8") == "x"

    src.mkdir()
    (src / "b.txt").write_text("y", encoding="utf-8")

    second = move_to_trash(cache_dir, src)

    assert second == cache_dir / "trash" / "20261230-102030-2-thu-muc"
    assert second.is_dir()
    assert (second / "b.txt").read_text(encoding="utf-8") == "y"


def test_move_to_trash_missing_source_raises(tmp_path):
    with pytest.raises(NotFoundError):
        move_to_trash(tmp_path / ".harness", tmp_path / "khong-co")
