# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only

import os
import subprocess
from pathlib import Path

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
