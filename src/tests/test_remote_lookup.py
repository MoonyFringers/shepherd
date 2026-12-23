# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only

import errno
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from pytest_mock import MockerFixture
from test_util import read_fixture

from completion import remote_lookup
from completion.remote_lookup import RemoteLookup
from config.config import RemoteCfg


class Remote:
    """A RemoteMng stand-in whose answer and default remote can change."""

    def __init__(self) -> None:
        self.cfg = RemoteCfg(name="main", type="ftp", host="one.example")
        self.cfg.password = "hunter2"
        self.names = ["alpha", "beta"]
        self.error: Exception | None = None
        self.configMng = SimpleNamespace(get_default_remote=lambda: self.cfg)

    def list_envs(self, remote_name: str | None) -> tuple[None, Any]:
        if self.error:
            raise self.error
        return None, SimpleNamespace(environments=dict.fromkeys(self.names))

    def list_snapshots(self, env: str) -> tuple[None, list[Any]]:
        return None, [SimpleNamespace(snapshot_id=f"{env}:1")]


@pytest.fixture
def remote() -> Remote:
    return Remote()


@pytest.fixture
def spawned() -> list[list[str]]:
    return []


@pytest.fixture
def lookup(
    tmp_path: Path,
    remote: Remote,
    spawned: list[list[str]],
    mocker: MockerFixture,
) -> RemoteLookup:
    mocker.patch.object(remote_lookup, "FIRST_WAIT_SECONDS", 0.1)
    return RemoteLookup(
        remote,  # type: ignore[arg-type]
        tmp_path / "remote",
        spawned.append,
    )


def _age(directory: Path, seconds: float) -> None:
    for path in directory.glob("*.json"):
        then = time.time() - seconds
        os.utime(path, (then, then))


def test_first_lookup_gives_up_quickly(
    lookup: RemoteLookup, spawned: list[list[str]]
) -> None:
    assert lookup.get(["envs"]) == []
    assert spawned == [["envs"]]


def test_known_values_return_at_once_and_refresh_when_old(
    lookup: RemoteLookup,
    remote: Remote,
    spawned: list[list[str]],
    tmp_path: Path,
) -> None:
    lookup.refresh(["envs"])
    lookup.refresh(["snapshots", "alpha"])
    assert lookup.get(["envs"]) == ["alpha", "beta"]
    assert lookup.get(["snapshots", "alpha"]) == ["alpha:1"]
    assert spawned == []

    remote.names = ["gamma"]
    _age(tmp_path / "remote", 120)
    assert lookup.get(["envs"]) == ["alpha", "beta"]
    assert spawned == [["envs"]]
    lookup.refresh(["envs"])
    assert lookup.get(["envs"]) == ["gamma"]


def test_failures_keep_old_values_and_stop_later_waits(
    lookup: RemoteLookup, remote: Remote, mocker: MockerFixture
) -> None:
    remote.error = OSError("unreachable")
    lookup.refresh(["envs"])
    sleep = mocker.patch.object(remote_lookup.time, "sleep")
    assert lookup.get(["envs"]) == []
    sleep.assert_not_called()

    remote.error = None
    lookup.refresh(["envs"])
    remote.error = OSError("unreachable")
    lookup.refresh(["envs"])
    assert lookup.get(["envs"]) == ["alpha", "beta"]


def test_another_remote_never_shows_old_values(
    lookup: RemoteLookup, remote: Remote
) -> None:
    lookup.refresh(["envs"])
    remote.cfg.host = "two.example"
    assert lookup.get(["envs"]) == []


@pytest.mark.parametrize(
    "field, value",
    [
        ("name", "other"),
        ("type", "sftp"),
        ("port", 2121),
        ("user", "other"),
        ("root_path", "/other"),
        ("properties", {"insecure": True}),
    ],
)
def test_changed_settings_name_another_listing(
    lookup: RemoteLookup, remote: Remote, field: str, value: Any
) -> None:
    lookup.refresh(["envs"])
    setattr(remote.cfg, field, value)
    assert lookup.get(["envs"]) == []


def test_direct_lookup_is_time_limited(
    remote: Remote, mocker: MockerFixture
) -> None:
    mocker.patch.object(remote_lookup, "FIRST_WAIT_SECONDS", 0.2)
    direct = RemoteLookup(remote, None, lambda _: None)  # type: ignore
    assert direct.get(["envs"]) == ["alpha", "beta"]
    mocker.patch.object(remote, "list_envs", side_effect=lambda **_: _hang())
    start = time.monotonic()
    assert direct.get(["envs"]) == []
    assert time.monotonic() - start < 2


def _hang() -> None:
    """Hang where neither an exception nor a Python signal handler helps."""
    signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGALRM])
    while True:
        try:
            time.sleep(10)
        except BaseException:
            pass


def test_hanging_refresh_is_killed_and_later_prompts_do_not_wait(
    lookup: RemoteLookup, remote: Remote, mocker: MockerFixture
) -> None:
    mocker.patch.object(remote_lookup, "REFRESH_TIMEOUT_SECONDS", 0.2)
    mocker.patch.object(remote, "list_envs", side_effect=lambda **_: _hang())
    fork = mocker.spy(os, "fork")
    start = time.monotonic()
    lookup.refresh(["envs"])
    assert time.monotonic() - start < 2
    with pytest.raises(ProcessLookupError):
        os.kill(fork.spy_return, 0)
    sleep = mocker.patch.object(remote_lookup.time, "sleep")
    assert lookup.get(["envs"]) == []
    sleep.assert_not_called()


def test_only_the_first_prompt_waits_for_a_running_refresh(
    lookup: RemoteLookup,
    remote: Remote,
    spawned: list[list[str]],
    mocker: MockerFixture,
) -> None:
    assert lookup.get(["envs"]) == []
    sleep = mocker.patch.object(remote_lookup.time, "sleep")
    assert lookup.get(["envs"]) == []
    sleep.assert_not_called()
    assert spawned == [["envs"], ["envs"]]  # still asks for a refresh
    lookup.refresh(["envs"])
    assert lookup.get(["envs"]) == ["alpha", "beta"]


def test_one_refresh_at_a_time(
    lookup: RemoteLookup, remote: Remote, tmp_path: Path
) -> None:
    lookup.refresh(["envs"])
    remote.names = ["gamma"]
    (lock,) = (tmp_path / "remote").glob("*.lock")
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        lookup.refresh(["envs"])
        assert lookup.get(["envs"]) == ["alpha", "beta"]
    lookup.refresh(["envs"])
    assert lookup.get(["envs"]) == ["gamma"]


def test_listing_from_the_future_is_refreshed(
    lookup: RemoteLookup, spawned: list[list[str]], tmp_path: Path
) -> None:
    lookup.refresh(["envs"])
    _age(tmp_path / "remote", -3600)
    assert lookup.get(["envs"]) == ["alpha", "beta"]
    assert spawned == [["envs"]]


def test_unused_listings_are_removed(
    lookup: RemoteLookup, tmp_path: Path
) -> None:
    lookup.refresh(["snapshots", "alpha"])
    _age(tmp_path / "remote", remote_lookup.KEEP_SECONDS + 60)
    lookup.refresh(["envs"])
    assert len(list((tmp_path / "remote").glob("*.json"))) == 1


def test_failed_write_leaves_no_temporary_file(
    lookup: RemoteLookup, tmp_path: Path, mocker: MockerFixture
) -> None:
    mocker.patch(
        "completion.completion_cache.os.replace",
        side_effect=OSError(errno.ENOSPC, "full"),
    )
    assert lookup.get(["envs"]) == []
    assert list((tmp_path / "remote").iterdir()) == []


def test_files_are_private_and_hold_no_credentials(
    lookup: RemoteLookup, tmp_path: Path
) -> None:
    lookup.refresh(["envs"])
    directory = tmp_path / "remote"
    assert directory.stat().st_mode & 0o777 == 0o700
    for path in directory.iterdir():
        assert path.stat().st_mode & 0o777 == 0o600
        assert "hunter2" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("cache", ["1", "0"])
def test_silent_server_cannot_block_the_prompt(
    tmp_path: Path, cache: str
) -> None:
    """End to end, against a server that accepts and never answers."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        (tmp_path / "conf").write_text(
            read_fixture("completion", "values.conf").replace(
                "${test_path}", str(tmp_path)
            ),
            encoding="utf-8",
        )
        data = yaml.safe_load(read_fixture("completion", "shpd.yaml"))
        data["remotes"] = [
            {
                "name": "silent",
                "type": "ftp",
                "host": "127.0.0.1",
                "port": server.getsockname()[1],
                "user": "u",
                "password": "p",
                "root_path": "/",
                "default": "true",
            }
        ]
        (tmp_path / ".shpd.yaml").write_text(json.dumps(data), encoding="utf-8")
        env = {
            **os.environ,
            "HOME": str(tmp_path),
            "SHPD_CONF": str(tmp_path / "conf"),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
            "SHEPCTL_COMPLETION_CACHE": cache,
        }
        shepctl = Path(__file__).resolve().parents[1] / "shepctl.py"
        result = subprocess.run(
            [sys.executable, str(shepctl), "__complete_cached"]
            + ["env", "pull", ""],
            env=env,
            capture_output=True,
            text=True,
            timeout=remote_lookup.FIRST_WAIT_SECONDS + 5,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        # No names are known, so only the options are offered.
        assert all(o.startswith("--") for o in result.stdout.splitlines())
        assert bool(list(tmp_path.rglob("*.lock"))) == (cache == "1")
    # Closing the server ends the background refresh.


def test_first_prompt_shows_a_refresh_that_finishes_in_time(
    tmp_path: Path, remote: Remote
) -> None:
    def refresh(listing: list[str]) -> None:
        lookup.refresh(listing)

    lookup = RemoteLookup(
        remote, tmp_path / "remote", refresh  # type: ignore[arg-type]
    )
    assert lookup.get(["envs"]) == ["alpha", "beta"]


def test_without_a_default_remote_nothing_is_asked(
    tmp_path: Path,
    lookup: RemoteLookup,
    remote: Remote,
    spawned: list[list[str]],
) -> None:
    remote.cfg = None  # type: ignore[assignment]
    assert lookup.get(["envs"]) == []
    lookup.refresh(["envs"])
    assert spawned == []
    assert not (tmp_path / "remote").exists()


@pytest.mark.parametrize("content", ["{}", "not json", ""])
def test_damaged_listing_is_replaced(
    lookup: RemoteLookup, tmp_path: Path, content: str
) -> None:
    lookup.refresh(["envs"])
    (path,) = (tmp_path / "remote").glob("*.json")
    path.write_text(content, encoding="utf-8")
    assert lookup.get(["envs"]) == []
    lookup.refresh(["envs"])
    assert lookup.get(["envs"]) == ["alpha", "beta"]


def test_dangling_link_in_the_directory_is_removed(
    lookup: RemoteLookup, tmp_path: Path
) -> None:
    lookup.refresh(["envs"])
    link = tmp_path / "remote" / "link"
    link.symlink_to(tmp_path / "missing")
    lookup.refresh(["envs"])
    assert not link.is_symlink()
    assert lookup.get(["envs"]) == ["alpha", "beta"]
