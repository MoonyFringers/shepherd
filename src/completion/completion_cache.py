# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only

"""Primitives for the on-disk completion cache.

Keys use UTF-8 filesystem bytes. Encode each byte outside ASCII letters,
ASCII digits, ``_`` and ``-`` as ``%XX`` with uppercase hex. Join encoded
words with ``.`` and prefix the decimal word count followed by ``.``. A key
longer than 200 bytes is not usable. The namespace is the key of two
words: the raw SHPD_CONF value (default ``~/.shpd.conf``) and HOME, which ``~``
in the config depends on.

An entry is UTF-8 text: ``SHEPCTL-COMPLETION-1``, followed by zero or more
``E<TAB>path`` or ``A<TAB>path`` dependency lines, an empty line, then one
candidate per line. Paths use the same byte encoding as a word. E means an
existing path no newer than the entry; A means a path that must remain absent.
Candidates containing control characters cannot be represented and are not
written. Unknown versions and malformed files are cache misses.
"""

from __future__ import annotations

import os
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

VERSION = "SHEPCTL-COMPLETION-1"
MAX_KEY_LENGTH = 200
# File timestamps come from a coarse clock that can lag by a tick (10 ms).
MTIME_MARGIN_NS = 20_000_000
_SAFE = frozenset(
    b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
)


def encode_word(word: str) -> str:
    return "".join(
        chr(byte) if byte in _SAFE else f"%{byte:02X}"
        for byte in os.fsencode(word)
    )


def decode_word(word: str) -> str:
    data = bytearray()
    i = 0
    while i < len(word):
        c = word[i]
        if c == "%":
            if i + 2 >= len(word):
                raise ValueError("incomplete escape")
            digits = word[i + 1 : i + 3]
            if any(ch not in "0123456789ABCDEF" for ch in digits):
                raise ValueError("invalid escape")
            data.append(int(digits, 16))
            i += 3
        elif ord(c) in _SAFE:
            data.append(ord(c))
            i += 1
        else:
            raise ValueError("invalid encoded byte")
    return os.fsdecode(bytes(data))


def encode_key(words: Sequence[str]) -> Optional[str]:
    key = f"{len(words)}." + ".".join(encode_word(word) for word in words)
    return key if len(key) <= MAX_KEY_LENGTH else None


def namespace(conf: str) -> Optional[str]:
    return encode_key([conf, os.environ.get("HOME", "")])


def _is_foreign_home() -> bool:
    """Whether this is root in someone's home, as `sudo` can leave it.

    Files created there would lock the owner out of their own cache.
    """
    if os.geteuid() != 0:
        return False
    try:
        return os.stat(os.path.expanduser("~")).st_uid != 0
    except OSError:
        return True


def cache_directory(conf: str) -> Optional[Path]:
    if os.environ.get("SHEPCTL_COMPLETION_CACHE") == "0":
        return None
    # A relative path names a different file in each working directory.
    if not conf.startswith(("/", "~")):
        return None
    encoded = namespace(conf)
    if encoded is None or _is_foreign_home():
        return None
    root = os.environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache"
    )
    if not os.path.isabs(root):
        return None
    return Path(root) / "shepctl" / "completion" / encoded


@dataclass(frozen=True)
class Dependency:
    path: Path
    exists: bool


def snapshot_dependencies(paths: Sequence[Path]) -> list[Dependency]:
    return [Dependency(path, path.exists()) for path in dict.fromkeys(paths)]


def _controls(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def serialize(
    dependencies: Sequence[Dependency], candidates: Sequence[str]
) -> str:
    lines = [VERSION]
    for dep in dependencies:
        lines.append(
            f"{'E' if dep.exists else 'A'}\t{encode_word(str(dep.path))}"
        )
    lines.append("")
    for candidate in candidates:
        if _controls(candidate):
            raise ValueError("invalid candidate")
        lines.append(candidate)
    return "\n".join(lines) + "\n"


def parse(text: str) -> tuple[list[Dependency], list[str]]:
    lines = text.split("\n")
    if not lines or lines[0] != VERSION or not text.endswith("\n"):
        raise ValueError("invalid cache version")
    try:
        # The last line is always empty and does not count.
        separator = lines.index("", 1, len(lines) - 1)
    except ValueError as exc:
        raise ValueError("missing separator") from exc
    deps: list[Dependency] = []
    for line in lines[1:separator]:
        if len(line) < 3 or line[:2] not in ("E\t", "A\t"):
            raise ValueError("invalid dependency")
        path = decode_word(line[2:])
        if not path or "\0" in path or not os.path.isabs(path):
            raise ValueError("invalid dependency path")
        deps.append(Dependency(Path(path), line[0] == "E"))
    candidates = lines[separator + 1 : -1]
    if any(_controls(candidate) for candidate in candidates):
        raise ValueError("invalid candidate")
    return deps, candidates


def read_entry(path: Path) -> Optional[list[str]]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "r", encoding="utf-8") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                return None
            deps, candidates = parse(file.read())
        for dep in deps:
            try:
                current = dep.path.stat()
            except FileNotFoundError:
                if dep.exists:
                    return None
                continue
            if not dep.exists or current.st_mtime_ns > info.st_mtime_ns:
                return None
        return candidates
    except (OSError, UnicodeError, ValueError):
        return None


def prepare_directory(directory: Path) -> bool:
    """Create private cache directories and check they are writable."""
    try:
        parents = [directory]
        if (
            directory.parent.name == "completion"
            and directory.parent.parent.name == "shepctl"
        ):
            parents = [directory.parent.parent, directory.parent, directory]
        for path in parents:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
                return False
            path.chmod(0o700)
        fd, name = tempfile.mkstemp(prefix=".tmp-", dir=directory)
        try:
            os.write(fd, b"x")  # an empty file fits on a full disk
        finally:
            os.close(fd)
            os.unlink(name)
        return True
    except OSError:
        return False


def write_entry(
    directory: Path,
    key: str,
    dependencies: Sequence[Dependency],
    candidates: Sequence[str],
    start_ns: int,
) -> bool:
    """Atomically publish an entry with an mtime before computation began."""
    if os.environ.get("SHEPCTL_COMPLETION_CACHE") == "0":
        return False
    if len(key) > MAX_KEY_LENGTH or "/" in key or not key:
        return False
    if not prepare_directory(directory):
        return False
    timestamp = max(0, start_ns - MTIME_MARGIN_NS)
    try:
        write_atomically(
            directory / key, serialize(dependencies, candidates), timestamp
        )
        return True
    except (OSError, ValueError):
        return False


def write_atomically(
    target: Path, content: str, mtime_ns: Optional[int] = None
) -> None:
    """Replace `target` with a private file, leaving nothing on failure."""
    fd, temporary = tempfile.mkstemp(prefix=".tmp-", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(content)
        if mtime_ns is not None:
            os.utime(temporary, ns=(mtime_ns, mtime_ns))
        os.replace(temporary, target)
    except BaseException:
        os.unlink(temporary)
        raise


def prune(directory: Path) -> None:
    try:
        for entry in directory.iterdir():
            if entry.name.startswith(".tmp-"):
                try:
                    if entry.lstat().st_mtime < time.time() - 3600:
                        entry.unlink()
                except OSError:
                    pass
                continue
            if entry.name != ".lock" and read_entry(entry) is None:
                try:
                    entry.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def normalize_request(words: Sequence[str]) -> Optional[list[str]]:
    """Normalize the partial word, or bypass options with attached values."""
    if not words:
        return [""]
    if any(word.startswith("-") and "=" in word for word in words):
        return None
    partial = words[-1]
    return [*words[:-1], "-" if partial.startswith("-") else ""]


def collect_dependencies(
    conf: Path,
    config: Path,
    env_values: Sequence[Path],
    plugins: Path,
    core: Path,
    executable: Optional[Path] = None,
) -> list[Dependency]:
    """Collect file and directory inputs that may affect completion.

    Directory dependencies catch additions, deletions and replacement with an
    older file. The values file's own directory is left out: it is usually the
    home directory, which changes all the time. Do not follow directory
    symlinks during either source walk.
    """
    paths = [
        conf,
        config,
        config.parent,
        *env_values,
        *(path.parent for path in env_values),
        plugins,
    ]
    # An atomic replacement of a symlink's target changes only the target's
    # own directory.
    for path in (conf, config, *env_values):
        if path.is_symlink():
            target = path.resolve()
            paths.extend([target, target.parent])
    if executable is not None:
        paths.extend([executable, executable.parent])
    else:
        completion = core / "completion"
        paths.extend([core, core / "version", core / "shepctl.py", completion])
        paths.extend(sorted(completion.glob("*.py")))

    def fail(error: OSError) -> None:
        raise error

    if plugins.is_dir():
        for current, dirs, files in os.walk(
            plugins, followlinks=False, onerror=fail
        ):
            if any((Path(current) / name).is_symlink() for name in dirs):
                raise OSError("plugin directory symlink cannot be tracked")
            dirs[:] = [name for name in dirs if name != "__pycache__"]
            paths.append(Path(current))
            for name in files:
                if name.endswith(".py") or name == "plugin.yaml":
                    path = Path(current) / name
                    if path.is_symlink():
                        raise OSError("plugin source symlink cannot be tracked")
                    paths.append(path)
    return snapshot_dependencies(paths)
