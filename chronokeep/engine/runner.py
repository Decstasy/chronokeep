"""Execute a backup run: build + invoke rsync, parse stats, update the DB."""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import threading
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

# Live progress keyed by run id, updated from rsync's --info=progress2 stream.
# In-memory on purpose: single uvicorn worker, same assumption as _running_procs,
# and it spares SQLite a write every second. Gone the moment a run finishes.
_progress: dict[int, dict] = {}

# Source ids whose manual run has been requested but whose BackupRun row may not
# exist yet (APScheduler drops the one-off job before the worker inserts the row).
# Bridges that gap so "Run now" gives immediate feedback instead of looking idle.
_requested: set[int] = set()


def mark_requested(source_id: int) -> None:
    _requested.add(source_id)


def is_requested(source_id: int) -> bool:
    return source_id in _requested

# One rsync --info=progress2 line, e.g.
#   "     40,000,000  52%  866.27MB/s    0:00:11 (xfr#1, ir-chk=1112/1114)"
# The (xfr#…, …-chk=a/b) tail is absent on the very first ticks.
_PROGRESS_RE = re.compile(
    r"^\s*([\d,]+)\s+(\d+)%\s+(\S+)\s+(\d+:\d{2}:\d{2})"
    r"(?:\s+\(xfr#(\d+),\s+\w+-chk=(\d+)/(\d+)\))?\s*$"
)


def _parse_progress_line(text: str) -> dict | None:
    """Parse one rsync progress2 line into a progress dict, or None if it isn't
    a progress line (so real output — the stats block, errors — is left alone)."""
    m = _PROGRESS_RE.match(text)
    if not m:
        return None
    xfr, chk_rem, chk_tot = m.group(5), m.group(6), m.group(7)
    return {
        "pct": int(m.group(2)),
        "bytes": int(m.group(1).replace(",", "")),
        "rate": m.group(3),
        "elapsed": m.group(4),
        "files": int(xfr) if xfr else None,
        "chk_remaining": int(chk_rem) if chk_rem else None,
        "chk_total": int(chk_tot) if chk_tot else None,
    }


def progress_for(run_id: int) -> dict | None:
    """Live progress snapshot for a run, or None once it's finished/not started."""
    return _progress.get(run_id)


def _set_phase(run_id: int, phase: str) -> None:
    cur = _progress.get(run_id) or {}
    cur["phase"] = phase
    _progress[run_id] = cur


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


def _pump_stdout(pipe, run_id: int, out_lines: list[str]) -> None:
    """Drain rsync stdout on its own thread: progress2 lines (CR-delimited and
    transient) feed the live-progress dict; everything else — crucially the
    final --stats block — is kept for the transcript and stats parsing."""
    buf = b""
    try:
        while True:
            chunk = pipe.read1(65536)
            if not chunk:
                break
            buf += chunk
            parts = re.split(rb"[\r\n]", buf)
            buf = parts.pop()  # trailing partial token, finished next read
            for raw in parts:
                if not raw:
                    continue
                tok = raw.decode("utf-8", "replace")
                prog = _parse_progress_line(tok)
                if prog is not None:
                    prog["phase"] = "transferring"
                    _progress[run_id] = prog
                else:
                    out_lines.append(tok)
        tail = buf.decode("utf-8", "replace").strip()
        if tail and _parse_progress_line(tail) is None:
            out_lines.append(tail)
    finally:
        pipe.close()


def _drain(pipe, chunks: list[str]) -> None:
    try:
        for chunk in iter(lambda: pipe.read1(65536), b""):
            chunks.append(chunk.decode("utf-8", "replace"))
    finally:
        pipe.close()


# rsync --stats fields are integers grouped with a locale-dependent thousands
# separator (',' in C/en, '.' in de, "'" in some), so accept any of them and strip
# non-digits. Lines are anchored with ^ (re.M) because the labels share prefixes
# ("Number of files" vs "Number of regular files transferred"). Only integer
# counts/bytes are captured — locale-formatted decimals (throughput, speedup,
# times) are skipped and derived for display instead, so the decimal separator
# flipping between old (de) and new (C) logs can never corrupt stored data.
_NUM = r"([\d.,']+)"
_STAT_FIELDS: dict[str, re.Pattern[str]] = {
    "total_files": re.compile(rf"^Number of files:\s*{_NUM}", re.M),
    "created_files": re.compile(rf"^Number of created files:\s*{_NUM}", re.M),
    "deleted_files": re.compile(rf"^Number of deleted files:\s*{_NUM}", re.M),
    "num_files": re.compile(rf"^Number of regular files transferred:\s*{_NUM}", re.M),
    "total_bytes": re.compile(rf"^Total file size:\s*{_NUM}", re.M),
    "xfer_bytes": re.compile(rf"^Total transferred file size:\s*{_NUM}", re.M),
    "literal_bytes": re.compile(rf"^Literal data:\s*{_NUM}", re.M),
    "matched_bytes": re.compile(rf"^Matched data:\s*{_NUM}", re.M),
    "bytes_sent": re.compile(rf"^Total bytes sent:\s*{_NUM}", re.M),
    "bytes_received": re.compile(rf"^Total bytes received:\s*{_NUM}", re.M),
}
# The "(reg: N, dir: N, link: N, …)" breakdown on the "Number of files" line.
_FILES_BREAKDOWN_RE = re.compile(r"^Number of files:\s*[\d.,']+\s*\(([^)]*)\)", re.M)
_BREAKDOWN_PAIR_RE = re.compile(rf"(\w+):\s*{_NUM}")


def _int(text: str) -> int | None:
    digits = re.sub(r"\D", "", text)
    return int(digits) if digits else None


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
        "--info=progress2",  # whole-transfer progress line for live feedback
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

    # Validate the *effective* identity at this sink: ssh_user is inheritable
    # and a source may predate the save-time checks, so a bad value could still
    # reach here. Fail the run (caught upstream) rather than build a bad argv.
    remote_user = ssh.validate_ssh_user(source.ssh_user)
    remote_host = ssh.validate_ssh_host(source.ssh_host)

    # End option parsing: everything below is an operand (remote sources + the
    # local target), so a host or path beginning with '-' can't be read as an
    # rsync option.
    argv.append("--")
    remote = ssh.rsync_remote(remote_user, remote_host)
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
        _set_phase(run_id, "preparing")  # immediate feedback before rsync starts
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
        # Binary pipes: we tokenise on CR/LF ourselves to pull progress2 updates.
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_merged_env(env),
            start_new_session=True,
        )
        _running_procs[run_id] = proc
        _set_phase(run_id, "transferring")
        # Close the race: an abort that arrived between Popen and registration
        # wouldn't have found a process to kill — honour it now.
        if run_id in _aborted_runs:
            abort_run(run_id)
        # Reader threads keep both pipes drained (no deadlock) while the main
        # thread waits with a wall-clock timeout backing up rsync's own --timeout.
        out_lines: list[str] = []
        err_chunks: list[str] = []
        t_out = threading.Thread(
            target=_pump_stdout, args=(proc.stdout, run_id, out_lines), daemon=True
        )
        t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
        t_out.start()
        t_err.start()
        try:
            proc.wait(timeout=cfg.timeout_seconds + 60)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            proc.wait()
            raise
        finally:
            t_out.join(10)
            t_err.join(10)
            _running_procs.pop(run_id, None)
            # Keep an entry so the UI shows "finishing" through finalize + hooks +
            # the du; the outer finally clears it once the run row is written.
            _set_phase(run_id, "finishing")

        stdout = "\n".join(out_lines)
        stderr = "".join(err_chunks)
        exit_code = proc.returncode
        log_parts.append(stdout[-20000:])
        if stderr:
            log_parts.append("[stderr]\n" + stderr[-8000:])
        # Defensive: a parse hiccup must never skip finalize below (which would
        # orphan a good snapshot). _parse_stats is best-effort, but guard anyway.
        try:
            stats = _parse_stats(stdout)
        except Exception:  # noqa: BLE001
            stats = {}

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
        _requested.discard(source_id)  # row exists now (or we failed) — gap closed
        _progress.pop(run_id, None)  # clear preparing/transferring/finishing phase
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
            extended = {
                k: v for k, v in stats.items() if k not in ("num_files", "total_bytes", "xfer_bytes")
            }
            run.stats_json = extended or None
            run.log = "\n".join(p for p in log_parts if p)
        # Prune run logs in a separate transaction: a failure here must not roll
        # back the status write above (that would recreate the stuck-'running' bug).
        try:
            live = set(rotation.list_snapshots(dest_root))
            with session_scope() as db:
                _prune_run_logs(db, source_id, appsettings.log_keep_for(cfg.retention), live)
        except Exception:  # noqa: BLE001
            pass
        # Refresh the cached on-disk size (the chain changed). Separate try/session
        # for the same reason — a slow/failing du must not disturb the status write.
        try:
            used = rotation.disk_usage(dest_root)
            with session_scope() as db:
                src = db.get(Source, source_id)
                if src is not None:
                    src.storage_bytes = used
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


def _parse_stats(stdout: str) -> dict:
    """Parse rsync --stats output into integer fields. Best-effort, never raises."""
    out: dict = {}
    try:
        for key, rx in _STAT_FIELDS.items():
            if m := rx.search(stdout):
                v = _int(m.group(1))
                if v is not None:
                    out[key] = v
        if m := _FILES_BREAKDOWN_RE.search(stdout):
            breakdown = {}
            for kind, raw in _BREAKDOWN_PAIR_RE.findall(m.group(1)):
                v = _int(raw)
                if v is not None:
                    breakdown[kind] = v
            if breakdown:
                out["breakdown"] = breakdown
    except Exception:  # noqa: BLE001 — stats are cosmetic; never fail a run on a parse error
        pass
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
    # Force a deterministic locale so rsync's --stats numbers always group the same
    # way (C groups with ',', which the parser handles) rather than following the
    # host locale (e.g. de_DE groups with '.'). Only the rsync subprocess is
    # affected; user hooks run via _run_hook without this.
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
