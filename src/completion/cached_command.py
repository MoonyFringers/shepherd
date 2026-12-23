# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only

"""Serve completions while keeping the on-disk cache filled.

The bash completion script answers from the cache and calls this code only on
a miss. See `completion_cache` for the file format.
"""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import click

from config.config import EnvironmentLookups

from .completion_cache import (
    Dependency,
    cache_directory,
    collect_dependencies,
    encode_key,
    normalize_request,
    prepare_directory,
    prune,
    read_entry,
    write_entry,
)
from .remote_lookup import REFRESH_TIMEOUT_SECONDS, RemoteLookup

if TYPE_CHECKING:
    from config import ConfigMng

    from .completion import CompletionMng


# Tells a background `__complete_cached` what to fill instead of answering.
FILL_VARIABLE = "SHEPCTL_COMPLETION_FILL"
FILL_COMMON = "common"
FILL_REMOTE = "remote"  # the arguments are a RemoteLookup listing
FILL_TIMEOUT_SECONDS = 20
# Leaves a refresh its own limit, plus time to start.
REMOTE_FILL_TIMEOUT_SECONDS = REFRESH_TIMEOUT_SECONDS + 15
# Written last, so a valid marker means a completed fill. Never a request key,
# which starts with a digit.
FILL_MARKER = "filled"


def limit_background_fill() -> bool:
    """In a background fill, bound its whole life; return whether it is one.

    Loading a plugin can hang before any fill starts.
    """
    fill = os.environ.get(FILL_VARIABLE)
    if not fill:
        return False
    signal.alarm(
        REMOTE_FILL_TIMEOUT_SECONDS
        if fill == FILL_REMOTE
        else FILL_TIMEOUT_SECONDS
    )
    return True


def _conf() -> str:
    return os.environ.get("SHPD_CONF") or "~/.shpd.conf"


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _emit(candidates: list[str]) -> None:
    for candidate in candidates:
        click.echo(candidate)
    sys.stdout.flush()


def _dependencies(
    config_mng: ConfigMng, core: Path
) -> Optional[list[Dependency]]:
    values = Path(config_mng.file_values_path)
    config = Path(config_mng.constants.SHPD_CONFIG_FILE)
    env_values = [Path(path) for path in config_mng.env_values_paths]
    plugins = Path(config_mng.constants.SHPD_PLUGINS_DIR)
    # A relative path names a different file in each working directory.
    if not all(
        path.is_absolute() for path in (values, config, *env_values, plugins)
    ):
        return None
    try:
        return collect_dependencies(
            values,
            config,
            env_values,
            plugins,
            core,
            Path(sys.executable).resolve() if _is_frozen() else None,
        )
    except OSError:
        return None


def common_requests(manager: CompletionMng) -> list[list[str]]:
    """Every request a user reaches by typing only a scope and a verb."""
    heads: list[list[str]] = [[]]
    for scope, verbs in manager.scope_verbs.items():
        heads.append([scope])
        heads.extend([scope, verb] for verb in verbs)
    return [[*head, partial] for head in heads for partial in ("", "-")]


def serve(
    manager: CompletionMng,
    args: list[str],
    core: Path,
    *,
    start_ns: int,
    start_lookups: int,
) -> None:
    """Print the candidates for `args` and update the cache.

    `start_ns` and `start_lookups` are the clock and the environment lookup
    count taken before the config was read.
    """
    filling = os.environ.get(FILL_VARIABLE)
    request = normalize_request(args)
    key = encode_key(request) if request is not None else None
    directory = cache_directory(_conf())
    if directory is not None and not prepare_directory(directory):
        directory = None
    # Lookups made while loading the values files and config affect every
    # answer.
    dependencies = (
        _dependencies(manager.configMng, core)
        if directory is not None and EnvironmentLookups.count == start_lookups
        else None
    )
    remote_mng = manager.completionRemoteMng.remoteMng
    lookup = (
        RemoteLookup(
            remote_mng,
            directory / "remote" if directory is not None else None,
            lambda listing: _spawn(core, FILL_REMOTE, listing),
        )
        if remote_mng is not None
        else None
    )
    manager.completionRemoteMng.lookup = lookup
    if filling == FILL_REMOTE:
        if lookup is not None:
            lookup.refresh(args)
        return
    if directory is None or dependencies is None:
        if not filling:
            _emit(manager.get_completions(args))
        return
    if filling:
        _fill(manager, directory, dependencies, start_ns)
        return

    result = (
        manager.get_completion_result(request, cache_only=True)
        if request is not None
        and key is not None
        and manager.is_storable(request)
        else None
    )
    if result is not None and key is not None and result.cacheable:
        _emit(result.candidates)
        write_entry(directory, key, dependencies, result.candidates, start_ns)
    else:
        _emit(manager.get_completions(args))
    if read_entry(directory / FILL_MARKER) is None:
        spawn_fill(core)


def _fill(
    manager: CompletionMng,
    directory: Path,
    dependencies: list[Dependency],
    start_ns: int,
) -> None:
    """Write every common entry, unless another process is doing so."""
    try:
        lock = os.open(
            directory / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
        )
    except OSError:
        return
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _fill_locked(manager, directory, dependencies, start_ns)
    except OSError:
        pass  # another process is filling
    finally:
        os.close(lock)


def _fill_locked(
    manager: CompletionMng,
    directory: Path,
    dependencies: list[Dependency],
    start_ns: int,
) -> None:
    for words in common_requests(manager):
        key = encode_key(words)
        if key is None:
            continue
        try:
            entry = manager.get_completion_result(words, cache_only=True)
        except (Exception, SystemExit):
            continue  # one broken provider must not stop the others
        if entry.cacheable:
            write_entry(
                directory, key, dependencies, entry.candidates, start_ns
            )
    write_entry(directory, FILL_MARKER, dependencies, [], start_ns)
    prune(directory)


def spawn_fill(core: Path) -> None:
    """Refill the cache in the background, if completion has ever used it."""
    directory = cache_directory(_conf())
    if directory is None or not directory.is_dir():
        return
    _spawn(core, FILL_COMMON, [""])


def _spawn(core: Path, fill: str, args: list[str]) -> None:
    """Run `__complete_cached` in the background to do one kind of fill."""
    command = [sys.executable]
    env = {**os.environ, FILL_VARIABLE: fill}
    if _is_frozen():
        # Let the child unpack itself: this process's files are about to go.
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    else:
        command.append(str(core / "shepctl.py"))
    try:
        subprocess.Popen(
            [*command, "__complete_cached", "--", *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        )
    except OSError:
        pass
