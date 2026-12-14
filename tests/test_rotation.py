"""Unit tests for the rotation planner and end-to-end hard-link dedup."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from chronokeep.engine import rotation


# --------------------------------------------------------------------------- #
# Pure planner
# --------------------------------------------------------------------------- #
def test_first_run_has_no_recycle_or_linkdest():
    plan = rotation.plan_rotation([], [], retention=7, new_name="N")
    assert plan.recycle_from is None
    assert plan.link_dest is None
    assert plan.prune == ()


def test_under_retention_links_to_latest_complete_no_recycle():
    snaps = ["s3", "s2", "s1"]  # newest first
    plan = rotation.plan_rotation(snaps, snaps, retention=7, new_name="N")
    assert plan.recycle_from is None  # room to grow
    assert plan.link_dest == "s3"  # newest complete
    assert plan.prune == ()


def test_at_retention_recycles_oldest():
    snaps = ["s3", "s2", "s1"]
    plan = rotation.plan_rotation(snaps, snaps, retention=3, new_name="N")
    assert plan.recycle_from == "s1"  # oldest is recycled
    assert plan.link_dest == "s3"
    assert plan.prune == ()  # recycle keeps us at the limit


def test_over_retention_prunes_surplus():
    snaps = ["s5", "s4", "s3", "s2", "s1"]
    plan = rotation.plan_rotation(snaps, snaps, retention=3, new_name="N")
    assert plan.recycle_from == "s1"
    # keep retention-1 = 2 survivors (s5, s4); prune the rest (s3, s2)
    assert set(plan.prune) == {"s3", "s2"}


def test_linkdest_is_protected_from_recycling():
    # Only the oldest carries the completion marker (odd state): don't eat it.
    snaps = ["s3", "s2", "s1"]
    complete = ["s1"]
    plan = rotation.plan_rotation(snaps, complete, retention=3, new_name="N")
    assert plan.link_dest == "s1"
    assert plan.recycle_from == "s2"  # recycle next-oldest instead


# --------------------------------------------------------------------------- #
# End-to-end: prove the hard-link dedup actually happens on disk via rsync
# --------------------------------------------------------------------------- #
rsync_missing = shutil.which("rsync") is None


def _local_backup(src: Path, dest_root: Path, name: str) -> Path:
    """Mimic one engine run using a *local* rsync (no SSH) for testability."""
    snaps = rotation.list_snapshots(dest_root)
    complete = [n for n in snaps if rotation.is_complete(dest_root / n)]
    plan = rotation.plan_rotation(snaps, complete, retention=3, new_name=name)
    target = rotation.prepare_target(dest_root, plan)
    argv = ["rsync", "-a", "--delete"]
    if plan.link_dest:
        argv += ["--link-dest", str((dest_root / plan.link_dest).resolve())]
    argv += [str(src) + "/", str(target) + "/"]
    subprocess.run(argv, check=True, capture_output=True)
    rotation.finalize(dest_root, plan)
    return target


@pytest.mark.rsync
@pytest.mark.skipif(rsync_missing, reason="rsync not installed")
def test_unchanged_files_are_hardlinked_changed_files_are_not(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "stable.txt").write_text("i never change\n")
    (src / "volatile.txt").write_text("v1\n")
    dest = tmp_path / "dest"

    snap1 = _local_backup(src, dest, "2026-01-01T000000")

    # second run: change only volatile.txt
    (src / "volatile.txt").write_text("v2-different-content\n")
    snap2 = _local_backup(src, dest, "2026-01-02T000000")

    s1_stable = (snap1 / "stable.txt").stat()
    s2_stable = (snap2 / "stable.txt").stat()
    s1_vol = (snap1 / "volatile.txt").stat()
    s2_vol = (snap2 / "volatile.txt").stat()

    # Unchanged file: same inode across snapshots (hard-linked -> dedup).
    assert s1_stable.st_ino == s2_stable.st_ino
    assert s2_stable.st_nlink >= 2
    # Changed file: distinct inodes (real second copy, correct content).
    assert s1_vol.st_ino != s2_vol.st_ino
    assert (snap2 / "volatile.txt").read_text() == "v2-different-content\n"
    # latest points at the newest snapshot
    assert os.readlink(dest / "latest") == "2026-01-02T000000"


@pytest.mark.rsync
@pytest.mark.skipif(rsync_missing, reason="rsync not installed")
def test_recycle_and_delete_keeps_mirror_correct(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    for i in range(3):
        (src / f"f{i}.txt").write_text(f"file {i}\n")
    dest = tmp_path / "dest"

    # retention=3: make 3 snapshots, then a 4th that recycles the oldest.
    for d in range(1, 5):
        if d == 4:
            (src / "f0.txt").unlink()  # delete a file at the source
            (src / "new.txt").write_text("brand new\n")
        _local_backup(src, dest, f"2026-01-0{d}T000000")

    snaps = rotation.list_snapshots(dest)
    assert len(snaps) == 3  # retention respected
    latest = dest / snaps[0]
    assert not (latest / "f0.txt").exists()  # --delete propagated
    assert (latest / "new.txt").exists()
    assert rotation.is_complete(latest)


def test_incomplete_dir_is_recycled_before_a_good_snapshot():
    # One dead (incomplete) dir among complete ones, under retention.
    snaps = ["s4", "s3", "s2", "s1"]  # newest-first; s4 is the dead one
    complete = ["s3", "s2", "s1"]
    plan = rotation.plan_rotation(snaps, complete, retention=4, new_name="N")
    assert plan.recycle_from == "s4"  # reuse the dead dir, not a real snapshot
    assert "s4" not in plan.prune


def test_leftover_dead_dirs_are_pruned():
    snaps = ["s4", "s3", "s2", "s1"]
    complete = ["s3", "s2"]  # s4 and s1 are dead
    plan = rotation.plan_rotation(snaps, complete, retention=5, new_name="N")
    assert plan.recycle_from == "s1"  # oldest dead dir recycled
    assert "s4" in plan.prune  # the other dead dir is cleaned up


@pytest.mark.rsync
@pytest.mark.skipif(rsync_missing, reason="rsync not installed")
def test_aborted_snapshot_slot_is_reclaimed(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f.txt").write_text("hi\n")
    dest = tmp_path / "dest"
    for d in (1, 2, 3):
        _local_backup(src, dest, f"2026-02-0{d}T000000")  # 3 complete (retention=3)

    # simulate an aborted run: a snapshot dir with no completion marker
    dead = dest / "2026-02-04T000000"
    dead.mkdir()
    (dead / "partial.txt").write_text("x\n")
    assert len(rotation.list_snapshots(dest)) == 4

    _local_backup(src, dest, "2026-02-05T000000")  # next successful run

    snaps = rotation.list_snapshots(dest)
    assert len(snaps) == 3  # retention respected, dead dir didn't permanently cost a slot
    assert all(rotation.is_complete(dest / s) for s in snaps)  # nothing unmarked survives
    assert "2026-02-04T000000" not in snaps  # the dead dir was reclaimed


def test_disk_usage_counts_hardlinked_inode_once(tmp_path):
    root = tmp_path / "chain"
    root.mkdir()
    big = b"x" * 100_000
    (root / "a").write_bytes(big)
    # a hard link to the same inode must not double-count
    os.link(root / "a", root / "b")
    used = rotation.disk_usage(root)
    # one 100k inode (+ small dir overhead), not two
    assert used is not None
    assert 90_000 <= used < 150_000


def test_disk_usage_none_for_missing_path(tmp_path):
    assert rotation.disk_usage(tmp_path / "nope") is None


def test_disk_usage_py_fallback_counts_once(tmp_path):
    root = tmp_path / "c2"
    root.mkdir()
    (root / "a").write_bytes(b"y" * 50_000)
    os.link(root / "a", root / "b")
    used = rotation._disk_usage_py(root)
    assert 40_000 <= used < 80_000
