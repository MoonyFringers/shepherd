# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_util import read_fixture

from completion.completion_cache import (
    Dependency,
    cache_directory,
    encode_key,
    write_entry,
)

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/shepctl_completion.sh"


def _complete(
    tmp_path: Path, candidates: str, partial: str = "", failure: bool = False
) -> subprocess.CompletedProcess[bytes]:
    script = r"""
source "$SHEP_SCRIPT"
shepctl() {
    if [[ "$FAIL" == 1 ]]; then
        printf 'error on stdout\n'
        printf 'error on stderr\n' >&2
        return 1
    fi
    printf '%s\n' "$CANDIDATES"
}
COMP_WORDS=(shepctl "$PARTIAL")
COMP_CWORD=1
_shepctl_completion
printf '%s\0' "${COMPREPLY[@]}"
"""
    env = os.environ.copy()
    env.update(
        SHEP_SCRIPT=str(SCRIPT),
        CANDIDATES=candidates,
        PARTIAL=partial,
        FAIL="1" if failure else "0",
        HOME=str(tmp_path),
    )
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        check=True,
    )


def _words(output: bytes) -> list[str]:
    return [word.decode() for word in output.split(b"\0") if word]


def test_literal_candidates_do_not_execute_or_expand(tmp_path: Path) -> None:
    marker = tmp_path / "injected"
    payload = f"$(touch {marker})"
    backtick = f"`touch {marker}`"
    (tmp_path / "match.txt").touch()
    result = _complete(
        tmp_path,
        "\n".join([payload, backtick, "a;b", "*.txt", "'quote'", '"q"']),
    )
    assert _words(result.stdout) == [
        f"\\$\\(touch\\ {marker}\\)",
        f"\\`touch\\ {marker}\\`",
        "a\\;b",
        "\\*.txt",
        "\\'quote\\'",
        '\\"q\\"',
    ]
    assert not marker.exists()
    assert result.stderr == b""


def test_prefix_colons_and_controls(tmp_path: Path) -> None:
    result = _complete(
        tmp_path, "name:one\nname:two\nname=three\nother\nname:\tbad", "name:"
    )
    assert _words(result.stdout) == ["name:one", "name:two"]
    assert _words(_complete(tmp_path, "key=value\nkey2", "key=").stdout) == [
        "key=value"
    ]


def test_failure_is_silent(tmp_path: Path) -> None:
    result = _complete(tmp_path, "ignored", failure=True)
    assert _words(result.stdout) == []
    assert result.stderr == b""


def test_bash_completion_colon_helpers(tmp_path: Path) -> None:
    script = r"""
source "$SHEP_SCRIPT"
shepctl() { printf '%s\n' 'host:123' 'host:456'; }
_get_comp_words_by_ref() {
    cur='host:1'
    words=(shepctl 'host:1')
    cword=1
}
__ltrim_colon_completions() {
    [[ "$1" == 'host:1' ]] || return 1
    COMPREPLY=("${COMPREPLY[@]#host:}")
}
COMP_WORDS=(shepctl host : 1)
COMP_CWORD=3
_shepctl_completion
printf '%s\0' "${COMPREPLY[@]}"
"""
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script],
        cwd=tmp_path,
        env={**os.environ, "SHEP_SCRIPT": str(SCRIPT), "HOME": str(tmp_path)},
        capture_output=True,
        check=True,
    )
    assert _words(result.stdout) == ["123"]


def test_nul_response_is_rejected_without_warning(tmp_path: Path) -> None:
    script = r"""
source "$SHEP_SCRIPT"
shepctl() { printf 'bad\0candidate\ngood\n'; }
COMP_WORDS=(shepctl '')
COMP_CWORD=1
_shepctl_completion
printf '%s\0' "${COMPREPLY[@]}"
"""
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script],
        cwd=tmp_path,
        env={**os.environ, "SHEP_SCRIPT": str(SCRIPT), "HOME": str(tmp_path)},
        capture_output=True,
        check=True,
    )
    assert _words(result.stdout) == []
    assert result.stderr == b""


def _cached(
    tmp_path: Path, words: list[str], **extra: str
) -> tuple[list[str], int]:
    """Complete `words`; return the candidates and the shepctl call count."""
    script = r"""
source "$SHEP_SCRIPT"
shepctl() { echo x >>"$CALLS"; printf 'live\n'; }
COMP_WORDS=(shepctl "$@")
COMP_CWORD=$#
_shepctl_completion
printf '%s\0' "${COMPREPLY[@]}"
"""
    calls = tmp_path / "calls"
    calls.write_text("")
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script, "bash", *words],
        env={
            **os.environ,
            "SHEP_SCRIPT": str(SCRIPT),
            "CALLS": str(calls),
            "SHPD_CONF": str(tmp_path / "my conf"),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
            **extra,
        },
        capture_output=True,
        check=True,
    )
    assert result.stderr == b""
    return _words(result.stdout), len(calls.read_text().splitlines())


@pytest.fixture
def entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A valid entry for `env up`, with an existing and an absent path."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    source = tmp_path / "sóurce %41 file"
    source.write_text("one")
    old = time.time() - 100
    os.utime(source, (old, old))
    directory = cache_directory(str(tmp_path / "my conf"))
    key = encode_key(["env", "up", ""])
    assert directory is not None and key is not None
    assert write_entry(
        directory,
        key,
        [Dependency(source, True), Dependency(tmp_path / "gone", False)],
        ["alpha", "alps", "beta", "$(touch injected)"],
        time.time_ns(),
    )
    return directory / key


def test_cached_answer_starts_no_process(tmp_path: Path, entry: Path) -> None:
    assert _cached(tmp_path, ["env", "up", "al"]) == (["alpha", "alps"], 0)
    words, calls = _cached(tmp_path, ["env", "up", ""])
    assert calls == 0
    assert words[-1] == "\\$\\(touch\\ injected\\)"
    assert not (tmp_path / "injected").exists()
    assert _cached(tmp_path, ["env", "halt", ""]) == (["live"], 1)


def test_changed_inputs_invalidate(tmp_path: Path, entry: Path) -> None:
    source = tmp_path / "sóurce %41 file"
    (tmp_path / "gone").write_text("now here")
    assert _cached(tmp_path, ["env", "up", ""])[1] == 1
    (tmp_path / "gone").unlink()
    assert _cached(tmp_path, ["env", "up", ""])[1] == 0
    os.utime(source)
    assert _cached(tmp_path, ["env", "up", ""])[1] == 1
    source.unlink()
    assert _cached(tmp_path, ["env", "up", ""])[1] == 1


@pytest.mark.parametrize(
    "content",
    [
        "",
        "SHEPCTL-COMPLETION-2\n\nbad\n",
        "SHEPCTL-COMPLETION-1\nno separator\n",
        "SHEPCTL-COMPLETION-1\nE\t%2Fmissing\n\nbad\n",
        "SHEPCTL-COMPLETION-1\nE\t$(touch injected)\n\nbad\n",
        "SHEPCTL-COMPLETION-1\nX\t%2F\n\nbad\n",
        "SHEPCTL-COMPLETION-1\nA\t%2F%Q\n\nbad\n",
        "SHEPCTL-COMPLETION-1\nA\trelative\n\nbad\n",
    ],
)
def test_corrupt_entries_fall_back(
    tmp_path: Path, entry: Path, content: str
) -> None:
    entry.write_text(content)
    assert _cached(tmp_path, ["env", "up", ""]) == (["live"], 1)


def test_untrusted_or_disabled_cache_is_ignored(
    tmp_path: Path, entry: Path
) -> None:
    words = ["env", "up", ""]
    assert _cached(tmp_path, words, SHEPCTL_COMPLETION_CACHE="0")[1] == 1
    assert _cached(tmp_path, words, SHPD_CONF="relative")[1] == 1
    moved = entry.with_name("moved")
    entry.rename(moved)
    entry.symlink_to(moved)
    assert _cached(tmp_path, words)[1] == 1


def test_attached_option_values_bypass_the_cache(
    tmp_path: Path, entry: Path
) -> None:
    assert _cached(tmp_path, ["env", "up", "--report=s"])[1] == 1


@pytest.mark.parametrize(
    "words",
    [
        [""],
        ["env", "up", ""],
        ["a.b", "x/y", "50%", "é ü", "$(x)", "a\nb", "-", "日本"],
        ["~/.shpd.conf"],
    ],
)
def test_bash_and_python_keys_agree(words: list[str]) -> None:
    result = subprocess.run(
        [
            "bash",
            "--noprofile",
            "--norc",
            "-c",
            'source "$0"; _shepctl_cache_key "$@"; printf %s "$REPLY"',
            str(SCRIPT),
            *words,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == encode_key(words)


def _real(
    tmp_path: Path, words: list[str], conf: str = "", **extra: str
) -> list[str]:
    """Complete with the real CLI behind the real script."""
    values = tmp_path / ".shpd.conf"
    if not values.exists():
        text = read_fixture("completion", "values.conf")
        values.write_text(text.replace("${test_path}", conf or str(tmp_path)))
        config = read_fixture("completion", "shpd.yaml")
        (tmp_path / ".shpd.yaml").write_text(config)
    script = r"""
source "$SHEP_SCRIPT"
shepctl() { "$PYTHON" "$SHEPCTL" "$@"; }
COMP_WORDS=(shepctl "$@")
COMP_CWORD=$#
_shepctl_completion
printf '%s\0' "${COMPREPLY[@]}"
"""
    env = {
        **os.environ,
        "SHEP_SCRIPT": str(SCRIPT),
        "PYTHON": sys.executable,
        "SHEPCTL": str(SCRIPT.parents[1] / "src/shepctl.py"),
        "HOME": str(tmp_path),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        **extra,
    }
    env.pop("SHPD_CONF", None)
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script, "bash", *words],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        check=True,
    )
    assert result.stderr == b""
    return _words(result.stdout)


def _entries(tmp_path: Path) -> list[str]:
    return [
        path.name
        for path in (tmp_path / "cache").rglob("[0-9]*")
        if path.is_file()
    ]


def test_options_reach_the_real_cli_on_a_miss(tmp_path: Path) -> None:
    disabled = {"SHEPCTL_COMPLETION_CACHE": "0"}
    assert "--timeout" in _real(tmp_path, ["env", "up", "--"], **disabled)
    words = _real(tmp_path, ["env", "up", "--help", ""], **disabled)
    assert not any("Usage" in word for word in words)


@pytest.mark.parametrize(
    "secret", [["--password", "hunter2"], ["--password", "=", "hunter2"]]
)
def test_typed_values_never_become_file_names(
    tmp_path: Path, secret: list[str]
) -> None:
    words = ["remote", "add", "name", *secret, ""]
    assert "--host" in _real(tmp_path, words)
    assert (tmp_path / "cache/shepctl/completion").is_dir()
    assert not [p for p in tmp_path.rglob("*hunter2*")]


def test_home_in_the_values_file_keeps_the_cache(tmp_path: Path) -> None:
    _real(tmp_path, ["env", "checkout", ""], conf="${HOME}")
    assert "3.env.checkout." in _entries(tmp_path)


def test_relative_workspace_is_not_cached(tmp_path: Path) -> None:
    _real(tmp_path, ["env", "checkout", ""], conf=".")
    assert _entries(tmp_path) == []


def test_older_shepctl_is_asked_the_old_way(tmp_path: Path) -> None:
    script = r"""
source "$SHEP_SCRIPT"
shepctl() { [[ "$1" == __complete ]] || return 2; shift; printf '%s\n' "$*"; }
COMP_WORDS=(shepctl env "")
COMP_CWORD=2
_shepctl_completion
printf '%s\0' "${COMPREPLY[@]}"
"""
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script],
        env={**os.environ, "SHEP_SCRIPT": str(SCRIPT), "HOME": str(tmp_path)},
        capture_output=True,
        check=True,
    )
    assert _words(result.stdout) == ["env\\ "]


def test_missing_locale_prints_nothing(tmp_path: Path, entry: Path) -> None:
    script = r"""
{ LC_ALL=xx_XX.UTF-8; } 2>/dev/null
source "$SHEP_SCRIPT"
COMP_WORDS=(shepctl env up al)
COMP_CWORD=3
_shepctl_completion
printf '%s\0' "${COMPREPLY[@]}"
"""
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script],
        env={
            **os.environ,
            "SHEP_SCRIPT": str(SCRIPT),
            "SHPD_CONF": str(tmp_path / "my conf"),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
        },
        capture_output=True,
        check=True,
    )
    assert _words(result.stdout) == ["alpha", "alps"]
    assert result.stderr == b""
