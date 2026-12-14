"""Execute a backup run: build + invoke rsync, parse stats, update the DB."""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from .. import appsettings
from ..config import get_settings
from ..db import session_scope
from ..models import BackupRun, RunStatus, RunTrigger, Source
from . import rotation, ssh

# rsync exit codes that mean "done, but some files had issues" vs hard failure.
PARTIAL_CODES = {23, 24}

# Live rsync processes keyed by run id, so an operator can abort a run.
_running_procs: dict[int, subprocess.Popen] = {}
_aborted_runs: set[int] = set()


class _Aborted(Exception):
    """Raised at a checkpoint when the operator asked to abort."""


def abort_run(run_id: int) -> bool:
    """Flag a run to stop and kill its rsync if it's already running.

    Always honours the request: if the rsync process isn't live yet (e.g. we're
    still in the pre-hook or planning), the flag is picked up at the next
    checkpoint. Returns True (the abort was accepted).
    """
    _aborted_runs.add(run_id)
    proc = _running_procs.get(run_id)
    if proc is not None:
        try:
            # kill the whole process group (sshpass → ssh → rsync)
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            proc.terminate()
    return True


def _check_abort(run_id: int) -> None:
    if run_id in _aborted_runs:
        raise _Aborted


# These fields are always integers (counts / byte totals). rsync groups them with
# a locale-dependent thousands separator — ',' in C/en, '.' in de, "'" in some —
# so accept any of them and strip every non-digit before converting.
_NUM_FILES_RE = re.compile(r"Number of regular files transferred:\s*([\d.,']+)")
_TOTAL_SIZE_RE = re.compile(r"Total file size:\s*([\d.,']+)")
_XFER_SIZE_RE = re.compile(r"Total transferred file size:\s*([\d.,']+)")


def _int(text: str) -> int:
    return int(re.sub(r"\D", "", text))


def _dest_root(source: Source) -> Path:
    return get_settings().storage_dir / source.dest_subdir


def build_rsync_command(
    source: Source, target: Path, link_dest: Path | None, transport: str
) -> list[str]:
    """Assemble the rsync argv. ``transport`` is the ``ssh …`` string for -e."""
    argv: list[str] = [
        "rsync",
        "-a",  # archive: perms, times, symlinks, devices, owners
        "-R",  # relative: recreate the absolute source tree under target
        "--delete",  # mirror: drop files gone from the source
        "--numeric-ids",
        "--stats",
        "--timeout",
        str(source.timeout_seconds),
        "-e",
        transport,
    ]
    if source.one_file_system:
        argv.append("--one-file-system")
    if source.bandwidth_limit_kbps:
        argv += ["--bwlimit", str(source.bandwidth_limit_kbps)]
    if link_dest is not None:
        argv += ["--link-dest", str(link_dest.resolve())]
    for pat in source.exclude_patterns or []:
        argv += ["--exclude", pat]
    argv += list(source.extra_rsync_args or [])

    remote = f"{source.ssh_user}@{source.ssh_host}"
    for path in source.include_paths or []:
        argv.append(f"{remote}:{path}")
    argv.append(str(target) + "/")
    return argv


def run_backup(source_id: int, trigger: RunTrigger = RunTrigger.scheduled) -> int:
    """Run one backup for a source. Returns the BackupRun id."""
    with session_scope() as db:
        source = db.get(Source, source_id)
        if source is None:
            raise ValueError(f"Source {source_id} not found")
        if _is_running(db, source_id):
            raise RuntimeError(f"A run for '{source.name}' is already in progress")
        run = BackupRun(
            source_id=source_id,
            trigger=trigger,
            status=RunStatus.running,
            started_at=datetime.now(UTC),
        )
        db.add(run)
        db.flush()
        run_id = run.id
        # snapshot the config we need outside the session
        cfg = _Snap.from_source(source)

    dest_root = get_settings().storage_dir / cfg.dest_subdir
    log_parts: list[str] = []
    status = RunStatus.failed
    exit_code = None
    stats: dict[str, int] = {}
    plan = None
    transport = None
    try:
        _check_abort(run_id)  # aborted before we started
        _run_hook(cfg.pre_hook, log_parts, "pre")

        snaps = rotation.list_snapshots(dest_root)
        complete = [n for n in snaps if rotation.is_complete(dest_root / n)]
        plan = rotation.plan_rotation(snaps, complete, cfg.retention, rotation.new_snapshot_name())
        log_parts.append(
            f"[plan] new={plan.new_name} recycle={plan.recycle_from} "
            f"link_dest={plan.link_dest} prune={list(plan.prune)}"
        )
        target = rotation.prepare_target(dest_root, plan)
        link = dest_root / plan.link_dest if plan.link_dest else None

        with session_scope() as db:
            run = db.get(BackupRun, run_id)
            run.snapshot_name = plan.new_name
            run.link_dest_name = plan.link_dest
            run.recycled_from = plan.recycle_from

        _check_abort(run_id)  # aborted during pre-hook / planning
        transport = ssh.build_transport(
            cfg.auth_method, cfg.secret_enc, cfg.ssh_port, appsettings.effective_ssh_options(cfg)
        )
        argv = build_rsync_command(cfg_source_proxy(cfg), target, link, transport.command)
        if transport.password:
            argv = ["sshpass", "-e", *argv]
        log_parts.append("[rsync] " + " ".join(shlex.quote(a) for a in argv))

        env = {"SSHPASS": transport.password} if transport.password else None
        # Popen (not run) + its own process group, so abort_run() can kill it.
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_merged_env(env),
            start_new_session=True,
        )
        _running_procs[run_id] = proc
        # Close the race: an abort that arrived between Popen and registration
        # wouldn't have found a process to kill — honour it now.
        if run_id in _aborted_runs:
            abort_run(run_id)
        try:
            stdout, stderr = proc.communicate(timeout=cfg.timeout_seconds + 60)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
            raise
        finally:
            _running_procs.pop(run_id, None)

        exit_code = proc.returncode
        log_parts.append(stdout[-20000:])
        if stderr:
            log_parts.append("[stderr]\n" + stderr[-8000:])
        stats = _parse_stats(stdout)

        if run_id in _aborted_runs:
            _aborted_runs.discard(run_id)
            status = RunStatus.aborted
            log_parts.append("[aborted] stopped by operator")
        elif exit_code == 0:
            status = RunStatus.success
        elif exit_code in PARTIAL_CODES:
            status = RunStatus.partial
        else:
            status = RunStatus.failed

        if status in (RunStatus.success, RunStatus.partial):
            rotation.finalize(dest_root, plan)
            log_parts.append(f"[finalize] latest -> {plan.new_name}")

        if status != RunStatus.aborted:
            _run_hook(cfg.post_hook, log_parts, "post")
    except _Aborted:
        log_parts.append("[aborted] stopped by operator before transfer")
        status = RunStatus.aborted
    except subprocess.TimeoutExpired:
        log_parts.append("[error] rsync timed out")
        status = RunStatus.failed
    except Exception as exc:  # noqa: BLE001
        log_parts.append(f"[error] {exc!r}")
        status = RunStatus.failed
    finally:
        _aborted_runs.discard(run_id)  # never leak a stale abort flag
        if transport is not None:
            transport.cleanup()  # remove the transient private-key file
        with session_scope() as db:
            run = db.get(BackupRun, run_id)
            run.status = status
            run.finished_at = datetime.now(UTC)
            run.rsync_exit_code = exit_code
            run.num_files = stats.get("num_files")
            run.total_bytes = stats.get("total_bytes")
            run.bytes_transferred = stats.get("xfer_bytes")
            run.log = "\n".join(p for p in log_parts if p)
        # Prune run logs in a separate transaction: a failure here must not roll
        # back the status write above (that would recreate the stuck-'running' bug).
        try:
            live = set(rotation.list_snapshots(dest_root))
            with session_scope() as db:
                _prune_run_logs(db, source_id, appsettings.log_keep_for(cfg.retention), live)
        except Exception:  # noqa: BLE001
            pass
    return run_id


def _prune_run_logs(db, source_id: int, keep: int, live_snapshots: set[str]) -> None:
    """Trim run records for a source.

    Keeps the ``keep`` most recent records, plus any record whose snapshot still
    exists on disk — so we never drop the log for a snapshot you could restore.
    """
    runs = (
        db.query(BackupRun)
        .filter(BackupRun.source_id == source_id)
        .order_by(BackupRun.started_at.desc())
        .all()
    )
    for i, run in enumerate(runs):
        keep_it = i < keep or (run.snapshot_name and run.snapshot_name in live_snapshots)
        if not keep_it:
            db.delete(run)


def reconcile_interrupted_runs() -> int:
    """Flip runs left in 'running' by a crash/restart to failed. Returns count.

    At process start nothing can legitimately be running, so any ``running`` row
    is orphaned — and would otherwise block new runs via the in-progress guard.
    (Assumes a single app instance per database.)
    """
    with session_scope() as db:
        stale = db.query(BackupRun).filter(BackupRun.status == RunStatus.running).all()
        for run in stale:
            run.status = RunStatus.failed
            run.finished_at = datetime.now(UTC)
            run.log = (run.log or "") + "\n[error] interrupted by a process restart"
        return len(stale)


def _parse_stats(stdout: str) -> dict[str, int]:
    out: dict[str, int] = {}
    if m := _NUM_FILES_RE.search(stdout):
        out["num_files"] = _int(m.group(1))
    if m := _TOTAL_SIZE_RE.search(stdout):
        out["total_bytes"] = _int(m.group(1))
    if m := _XFER_SIZE_RE.search(stdout):
        out["xfer_bytes"] = _int(m.group(1))
    return out


def _is_running(db, source_id: int) -> bool:
    stmt = select(BackupRun).where(
        BackupRun.source_id == source_id, BackupRun.status == RunStatus.running
    )
    return db.execute(stmt).first() is not None


def _run_hook(hook: str | None, log: list[str], label: str) -> None:
    if not hook:
        return
    log.append(f"[{label}-hook] {hook}")
    proc = subprocess.run(hook, shell=True, capture_output=True, text=True, timeout=600)
    log.append(proc.stdout[-4000:])
    if proc.returncode != 0:
        raise RuntimeError(f"{label}-hook failed ({proc.returncode}): {proc.stderr[-2000:]}")


def _merged_env(extra: dict | None):
    import os

    env = dict(os.environ)
    # Force a deterministic locale so rsync's --stats numbers are plain integers
    # (no locale-dependent thousands grouping to misparse).
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    if extra:
        env.update(extra)
    return env


# --- lightweight detached copy of the fields we need outside the DB session ---
class _Snap:
    __slots__ = (
        "id",
        "name",
        "dest_subdir",
        "retention",
        "timeout_seconds",
        "pre_hook",
        "post_hook",
        "ssh_host",
        "ssh_port",
        "ssh_user",
        "auth_method",
        "secret_enc",
        "include_paths",
        "exclude_patterns",
        "one_file_system",
        "bandwidth_limit_kbps",
        "extra_rsync_args",
        "extra_ssh_options",
    )

    @classmethod
    def from_source(cls, s: Source) -> _Snap:
        obj = cls()
        for f in cls.__slots__:
            setattr(obj, f, getattr(s, f))
        return obj


def cfg_source_proxy(snap: _Snap) -> Source:
    """build_rsync_command only reads attributes; a _Snap quacks like a Source."""
    return snap  # type: ignore[return-value]
