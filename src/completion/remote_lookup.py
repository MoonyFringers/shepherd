# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only

"""Remote names for completion, without making the prompt wait for a remote.

Answers come from the last known listing. A separate process refreshes it, so
a slow or unreachable remote can delay a prompt only on the very first lookup,
and then only for `FIRST_WAIT_SECONDS`. No credentials are stored.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import select
import signal
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional, cast

from .completion_cache import write_atomically

if TYPE_CHECKING:
    from remote import RemoteMng

FRESH_SECONDS = 60
FIRST_WAIT_SECONDS = 3.0
REFRESH_TIMEOUT_SECONDS = 30
KEEP_SECONDS = 30 * 24 * 3600

# A listing is requested with these words: ["envs"] or ["snapshots", ENV].
Listing = list[str]


class RemoteLookup:
    """Listings of the default remote, kept in `directory`.

    Without a directory (cache disabled or unusable) the remote is asked
    directly, but for no longer than `FIRST_WAIT_SECONDS`.
    """

    def __init__(
        self,
        remote_mng: RemoteMng,
        directory: Optional[Path],
        spawn: Callable[[Listing], None],
    ) -> None:
        self._remote_mng = remote_mng
        self._directory = directory
        self._spawn = spawn

    def get(self, listing: Listing) -> list[str]:
        """Return the last known listing; have it refreshed if it is old."""
        if self._directory is None:
            return (
                _call_in_child(lambda: self._ask(listing), FIRST_WAIT_SECONDS)
                or []
            )
        path = self._path(listing)
        if path is None:
            return []
        values = _read(path)
        if values is not None:
            if not 0 <= time.time() - _mtime(path) < FRESH_SECONDS:
                self._spawn(listing)
            return values
        self._spawn(listing)
        deadline = time.monotonic() + FIRST_WAIT_SECONDS
        while time.monotonic() < deadline:
            time.sleep(0.05)
            values = _read(path)
            if values is not None:
                return values
        try:
            path.parent.mkdir(mode=0o700, exist_ok=True)
            _store_unknown(path)
        except OSError:
            pass
        return []

    def refresh(self, listing: Listing) -> None:
        """Ask the remote and store the listing. Runs in its own process."""
        path = self._path(listing)
        if path is None or self._directory is None:
            return
        self._directory.mkdir(mode=0o700, exist_ok=True)
        lock = os.open(
            path.with_suffix(".lock"),
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
        )
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._refresh_locked(listing, path)
        except BlockingIOError:
            pass  # another process is already asking
        finally:
            os.close(lock)

    def _refresh_locked(self, listing: Listing, path: Path) -> None:
        values = _call_in_child(
            lambda: self._ask(listing), REFRESH_TIMEOUT_SECONDS
        )
        if values is None:
            _store_unknown(path)  # keeps older values
            return
        write_atomically(path, json.dumps(values))
        _prune(path.parent)

    def _ask(self, listing: Listing) -> list[str]:
        if listing[0] == "envs":
            _, catalogue = self._remote_mng.list_envs(remote_name=None)
            return list(catalogue.environments.keys())
        _, manifests = self._remote_mng.list_snapshots(listing[1])
        return [manifest.snapshot_id for manifest in manifests]

    def _path(self, listing: Listing) -> Optional[Path]:
        """The listing's file, bound to where the remote points to."""
        remote = self._remote_mng.configMng.get_default_remote()
        if remote is None or self._directory is None:
            return None
        identity: list[Any] = [
            remote.name,
            remote.type,
            remote.host,
            remote.port,
            remote.user,
            remote.root_path,
            remote.properties,
            listing,
        ]
        digest = hashlib.sha256(
            json.dumps(identity, default=str).encode()
        ).hexdigest()
        return self._directory / f"{digest}.json"


def _prune(directory: Path) -> None:
    for path in directory.iterdir():
        if time.time() - _mtime(path) > KEEP_SECONDS:
            path.unlink(missing_ok=True)


def _call_in_child(
    function: Callable[[], list[str]], seconds: float
) -> Optional[list[str]]:
    """Return the function's result, or None if it fails or takes too long.

    Only killing a process reliably stops a DNS lookup, a thread or a plugin
    that swallows exceptions, so the function runs in a child.
    """
    reader, writer = os.pipe()
    pid = os.fork()
    if pid == 0:  # pragma: no cover - coverage cannot see a killed child
        try:
            # Stops the child even if this process dies while waiting.
            signal.signal(signal.SIGALRM, signal.SIG_DFL)
            signal.alarm(math.ceil(seconds) + 1)
            os.close(reader)
            with os.fdopen(writer, "w", encoding="utf-8") as file:
                json.dump(function(), file)
        finally:
            # Skip exit handlers, which would wait for unfinished threads.
            os._exit(0)
    os.close(writer)
    try:
        deadline = time.monotonic() + seconds
        data = b""
        while select.select(
            [reader], [], [], max(0.0, deadline - time.monotonic())
        )[0]:
            chunk = os.read(reader, 65536)
            if not chunk:
                return _parse(data)
            data += chunk
        return None
    finally:
        os.close(reader)
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _parse(data: bytes) -> Optional[list[str]]:
    try:
        values = json.loads(data)
    except ValueError:
        return None
    if not isinstance(values, list):
        return None
    return [v for v in cast(list[Any], values) if isinstance(v, str)]


def _read(path: Path) -> Optional[list[str]]:
    try:
        return _parse(path.read_bytes())
    except OSError:
        return None


def _store_unknown(path: Path) -> None:
    """Without a listing, store an empty one that is already old.

    Later prompts then keep asking for a refresh, but no longer wait.
    """
    if _read(path) is None:
        then = time.time_ns() - FRESH_SECONDS * 1_000_000_000
        write_atomically(path, "[]", then)
