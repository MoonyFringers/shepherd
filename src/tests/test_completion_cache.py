# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only

import errno
import os
import time
from pathlib import Path

import pytest

from completion.completion_cache import (
    Dependency,
    cache_directory,
    decode_word,
    encode_key,
    encode_word,
    parse,
    prepare_directory,
    prune,
    read_entry,
    serialize,
    write_entry,
)


@pytest.mark.parametrize("word", ["", "hello", "a.b/%", "hé llö", "$(x)"])
def test_word_encoding_round_trip(word: str) -> None:
    assert decode_word(encode_word(word)) == word


def test_key_encoding_is_unambiguous() -> None:
    assert encode_key(["a.b", "", "x/y"]) == "3.a%2Eb..x%2Fy"
    assert encode_key(["a", "b"]) != encode_key(["a.b"])
    assert encode_key(["x" * 201]) is None


def test_round_trip_and_bad_data(tmp_path: Path) -> None:
    deps = [Dependency(tmp_path / "space name", True)]
    assert parse(serialize(deps, ["one", "two"])) == (deps, ["one", "two"])
    for value in ("invalid\n\n", "SHEPCTL-COMPLETION-1\nE\t%GG\n\n"):
        with pytest.raises(ValueError):
            parse(value)
    with pytest.raises(ValueError):
        serialize(deps, ["bad\tvalue"])


def test_write_read_invalidate_and_prune(tmp_path: Path) -> None:
    dep = tmp_path / "dep"
    dep.write_text("original", encoding="utf-8")
    absent = tmp_path / "missing"
    cache = tmp_path / "cache"
    start = time.time_ns() + 1_000_000_000
    deps = [Dependency(dep, True), Dependency(absent, False)]
    assert write_entry(cache, "2.a.b", deps, ["answer"], start)
    entry = cache / "2.a.b"
    assert entry.stat().st_mode & 0o777 == 0o600
    assert cache.stat().st_mode & 0o777 == 0o700
    assert read_entry(entry) == ["answer"]
    absent.touch()
    assert read_entry(entry) is None
    prune(cache)
    assert not entry.exists()


def test_change_during_computation_invalidates(tmp_path: Path) -> None:
    dep = tmp_path / "dep"
    dep.touch()
    start = time.time_ns()
    dep.write_text("changed", encoding="utf-8")
    cache = tmp_path / "cache"
    assert write_entry(cache, "1.x", [Dependency(dep, True)], ["x"], start)
    assert read_entry(cache / "1.x") is None


def test_symlinks_invalid_and_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target"
    target.write_text(serialize([], ["unsafe"]), encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(target)
    assert read_entry(link) is None
    monkeypatch.setenv("SHEPCTL_COMPLETION_CACHE", "0")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert cache_directory("conf") is None
    assert not write_entry(tmp_path / "cache", "1.x", [], ["x"], time.time_ns())
    assert not (tmp_path / "cache").exists()


def test_normalize_request() -> None:
    from completion.completion_cache import normalize_request

    assert normalize_request([]) == [""]
    assert normalize_request(["env", "up", "foo"]) == ["env", "up", ""]
    assert normalize_request(["env", "up", "--ver"]) == ["env", "up", "-"]
    assert normalize_request(["env", "up", "--output=json"]) is None
    assert normalize_request(["env", "--x=y", "up", ""]) is None


def test_collect_dependencies_tracks_sources_and_directories(
    tmp_path: Path,
) -> None:
    from completion.completion_cache import collect_dependencies

    core = tmp_path / "core"
    (core / "completion").mkdir(parents=True)
    (core / "completion" / "completion.py").touch()
    (core / ".venv").mkdir()
    (core / ".venv" / "ignored.py").touch()
    plugins = tmp_path / "plugins"
    (plugins / "plugin" / "pkg").mkdir(parents=True)
    (plugins / "plugin" / "plugin.yaml").touch()
    (plugins / "plugin" / "pkg" / "main.py").touch()
    conf = tmp_path / "config-values"
    config = tmp_path / ".shpd.yaml"
    values = tmp_path / "env" / ".shpd.values"
    dependencies = collect_dependencies(conf, config, [values], plugins, core)
    paths = {dependency.path for dependency in dependencies}
    assert {conf, config, tmp_path, values, plugins, core / "version"} <= paths
    assert plugins / "plugin" / "plugin.yaml" in paths
    assert plugins / "plugin" / "pkg" / "main.py" in paths
    assert core / "completion" / "completion.py" in paths
    assert core / ".venv" / "ignored.py" not in paths


def test_unwritable_location_fails_silently(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("x", encoding="utf-8")
    assert not write_entry(blocked / "cache", "1.x", [], ["x"], time.time_ns())


def test_prune_removes_only_stale_temporary_files(tmp_path: Path) -> None:
    old = tmp_path / ".tmp-old"
    new = tmp_path / ".tmp-new"
    old.touch()
    new.touch()
    os.utime(old, (time.time() - 3700, time.time() - 3700))
    prune(tmp_path)
    assert not old.exists()
    assert new.exists()


def test_frozen_dependencies_use_executable(tmp_path: Path) -> None:
    from completion.completion_cache import collect_dependencies

    binary = tmp_path / "shepctl"
    binary.touch()
    paths = {
        dependency.path
        for dependency in collect_dependencies(
            tmp_path / "conf",
            tmp_path / "config",
            [],
            tmp_path / "plugins",
            tmp_path,
            binary,
        )
    }
    assert binary in paths
    assert tmp_path / "version" not in paths


@pytest.mark.parametrize(
    "kind",
    [
        "conf",
        "config",
        "env",
        "descriptor",
        "plugin_source",
        "core_version",
        "completion_source",
    ],
)
@pytest.mark.parametrize("change", ["modify", "delete", "atomic_old"])
def test_dependency_files_invalidate_on_changes(
    tmp_path: Path, kind: str, change: str
) -> None:
    from completion.completion_cache import collect_dependencies

    base = tmp_path / "inputs"
    env_dir = base / "env"
    plugin_dir = base / "plugins" / "test"
    core = base / "core"
    for directory in (env_dir, plugin_dir, core / "completion"):
        directory.mkdir(parents=True, exist_ok=True)
    files = {
        "conf": base / "conf",
        "config": base / ".shpd.yaml",
        "env": env_dir / ".shpd.values",
        "descriptor": plugin_dir / "plugin.yaml",
        "plugin_source": plugin_dir / "main.py",
        "core_version": core / "version",
        "completion_source": core / "completion" / "manager.py",
    }
    for path in files.values():
        path.write_text("old", encoding="utf-8")
    (core / "shepctl.py").touch()
    old = time.time() - 3
    for path in [
        *files.values(),
        core / "shepctl.py",
        env_dir,
        plugin_dir,
        plugin_dir.parent,
        core / "completion",
        core,
        base,
    ]:
        os.utime(path, (old, old))
    deps = collect_dependencies(
        files["conf"], files["config"], [files["env"]], plugin_dir.parent, core
    )
    cache = tmp_path / "cache"
    assert write_entry(cache, "1.x", deps, ["ok"], time.time_ns())
    entry = cache / "1.x"
    assert read_entry(entry) == ["ok"]
    target = files[kind]
    if change == "delete":
        target.unlink()
    elif change == "atomic_old":
        replacement = target.with_name("replacement")
        replacement.write_text("new", encoding="utf-8")
        os.utime(replacement, (old, old))
        os.replace(replacement, target)
    else:
        target.write_text("new", encoding="utf-8")
    assert read_entry(entry) is None


def test_creating_absent_environment_values_invalidates(tmp_path: Path) -> None:
    from completion.completion_cache import collect_dependencies

    base = tmp_path / "inputs"
    env = base / "env"
    env.mkdir(parents=True)
    core = base / "core"
    core.mkdir()
    values = env / ".shpd.values"
    old = time.time() - 3
    for path in (env, core, base):
        os.utime(path, (old, old))
    deps = collect_dependencies(
        base / "conf", base / ".shpd.yaml", [values], base / "plugins", core
    )
    entry_dir = tmp_path / "cache"
    assert write_entry(entry_dir, "1.x", deps, ["ok"], time.time_ns())
    assert read_entry(entry_dir / "1.x") == ["ok"]
    values.write_text("a=b\n", encoding="utf-8")
    assert read_entry(entry_dir / "1.x") is None


def test_plugin_symlink_sources_disable_dependency_collection(
    tmp_path: Path,
) -> None:
    from completion.completion_cache import collect_dependencies

    plugins = tmp_path / "plugins"
    plugin = plugins / "example"
    plugin.mkdir(parents=True)
    source = tmp_path / "external.py"
    source.touch()
    (plugin / "main.py").symlink_to(source)
    with pytest.raises(OSError):
        collect_dependencies(
            tmp_path / "conf",
            tmp_path / "config",
            [],
            plugins,
            tmp_path / "core",
        )


def test_symlinked_config_tracks_its_target(tmp_path: Path) -> None:
    from completion.completion_cache import collect_dependencies

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "real.yaml").write_text("envs: []\n", encoding="utf-8")
    config = tmp_path / "shpd.yaml"
    config.symlink_to(elsewhere / "real.yaml")
    paths = {
        dep.path
        for dep in collect_dependencies(
            tmp_path / "conf", config, [], tmp_path / "plugins", tmp_path
        )
    }
    assert {elsewhere.resolve(), (elsewhere / "real.yaml").resolve()} <= paths


def test_full_disk_makes_the_directory_unusable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: object) -> int:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr("completion.completion_cache.os.write", full)
    assert not prepare_directory(tmp_path / "cache")
    assert list((tmp_path / "cache").iterdir()) == []


def test_root_does_not_use_the_cache_in_another_users_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.getuid() == 0:
        pytest.skip("needs a home that root does not own")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SHEPCTL_COMPLETION_CACHE", raising=False)
    assert cache_directory("~/conf") is not None
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    assert cache_directory("~/conf") is None


@pytest.mark.parametrize("word", ["%4", "%zz", "a/b"])
def test_malformed_encoding_is_rejected(word: str) -> None:
    with pytest.raises(ValueError):
        decode_word(word)


@pytest.mark.parametrize(
    "body",
    [
        "E\t%2Fcut-off\n",
        "X\t%2Fpath\n\n",
        "E\trelative\n\n",
        "E\t%2Fa%00b\n\n",
        "\ncontrol\x1bcharacter\n",
    ],
)
def test_malformed_entries_are_misses(tmp_path: Path, body: str) -> None:
    text = f"SHEPCTL-COMPLETION-1\n{body}"
    with pytest.raises(ValueError):
        parse(text)
    entry = tmp_path / "entry"
    entry.write_text(text, encoding="utf-8")
    assert read_entry(entry) is None


def test_relative_locations_are_not_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert cache_directory("conf") is None
    monkeypatch.setenv("XDG_CACHE_HOME", "cache")
    assert cache_directory("/conf") is None


def test_root_without_a_home_does_not_use_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("HOME", str(tmp_path / "missing"))
    assert cache_directory("/conf") is None


def test_files_of_another_user_are_not_trusted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    assert write_entry(cache, "1.x", [], ["x"], time.time_ns())
    assert read_entry(cache / "1.x") == ["x"]
    other = os.getuid() + 1
    monkeypatch.setattr(os, "getuid", lambda: other)
    assert read_entry(cache / "1.x") is None
    assert not write_entry(cache, "1.y", [], ["y"], time.time_ns())
    assert not (cache / "1.y").exists()


def test_unusable_keys_and_candidates_are_not_written(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    for key in ("", "../escape", "x" * 201):
        assert not write_entry(cache, key, [], ["x"], time.time_ns())
    assert not write_entry(cache, "1.x", [], ["a\nb"], time.time_ns())
    assert not cache.exists() or list(cache.iterdir()) == []


def test_prune_continues_after_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prune(tmp_path / "missing")
    old = tmp_path / ".tmp-old"
    old.touch()
    os.utime(old, (0, 0))
    (tmp_path / "stuck").touch()
    (tmp_path / "removable").touch()
    unlink = Path.unlink

    def fail_for_some(path: Path, missing_ok: bool = False) -> None:
        if path.name != "removable":
            raise PermissionError(path)
        unlink(path, missing_ok)

    monkeypatch.setattr(Path, "unlink", fail_for_some)
    prune(tmp_path)
    assert {path.name for path in tmp_path.iterdir()} == {".tmp-old", "stuck"}


@pytest.mark.parametrize("problem", ["linked directory", "unreadable"])
def test_untrackable_plugin_directories_are_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    from completion.completion_cache import collect_dependencies

    plugins = tmp_path / "plugins"
    plugins.mkdir()
    if problem == "linked directory":
        (tmp_path / "source").mkdir()
        (plugins / "example").symlink_to(tmp_path / "source")
    else:

        def denied(path: object) -> None:
            raise PermissionError(path)

        monkeypatch.setattr(os, "scandir", denied)
    with pytest.raises(OSError):
        collect_dependencies(
            tmp_path / "conf",
            tmp_path / "config",
            [],
            plugins,
            tmp_path / "core",
        )
