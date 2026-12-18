# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

"""Build a distribution bundle (core sources + plugin archives).

Usage (from a core checkout)::

    PYTHONPATH=src python3 -m bundle.build \\
        --name acme-shepherd --version 1.0.0 \\
        --channel https://downloads.example.com/acme-shepherd \\
        --plugin acme-plugin-1.0.0.tar.gz --out dist

Writes ``<out>/<name>-<version>.tar.gz`` and its ``.sha256`` companion,
ready to be published under ``<channel>/<version>/``.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Optional, cast

import yaml

from bundle.manifest import (
    BUNDLE_MANIFEST_FILE,
    BundleManifest,
    BundlePlugin,
    archive_name,
    save_manifest,
    validate_name,
    validate_version,
)

DEFAULT_CORE_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_DESCRIPTOR_FILE = "plugin.yaml"
CORE_SCRIPTS = ["install.sh", "shepctl_completion.sh"]
CORE_TOP_FILES = ["LICENSE", "LICENSE-COMMERCIAL"]
SRC_IGNORE = shutil.ignore_patterns(
    "tests",
    "__pycache__",
    "*.pyc",
    "build",
    "dist",
    "htmlcov",
    ".pytest_cache",
    ".coverage",
    "coverage.xml",
    "*.spec",
    ".venv",
)


def read_plugin_descriptor(archive: Path) -> tuple[str, str]:
    """Return ``(id, version)`` from the shallowest plugin.yaml in *archive*."""
    with tarfile.open(archive, "r:*") as tar:
        candidates = [
            m
            for m in tar.getmembers()
            if m.isfile()
            and PurePosixPath(m.name).name == PLUGIN_DESCRIPTOR_FILE
        ]
        if not candidates:
            raise ValueError(
                f"Plugin archive '{archive}' contains no "
                f"{PLUGIN_DESCRIPTOR_FILE}."
            )
        member = min(candidates, key=lambda m: len(PurePosixPath(m.name).parts))
        f = tar.extractfile(member)
        if f is None:
            raise ValueError(f"Cannot read {member.name} from '{archive}'.")
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid {PLUGIN_DESCRIPTOR_FILE} in '{archive}'.")
    descriptor = cast(dict[str, Any], data)
    plugin_id = descriptor.get("id")
    if not isinstance(plugin_id, str) or not plugin_id:
        raise ValueError(f"Plugin archive '{archive}' has no 'id'.")
    return plugin_id, str(descriptor.get("version") or "")


def read_core_version(core_root: Path) -> str:
    version_file = core_root / "src" / "version"
    if version_file.is_file():
        return version_file.read_text(encoding="utf-8").strip()
    return ""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stage_core(core_root: Path, dest: Path) -> None:
    src_dir = core_root / "src"
    scripts_dir = core_root / "scripts"
    if not (src_dir / "shepctl.py").is_file():
        raise ValueError(f"'{core_root}' is not a shepherd core checkout.")
    shutil.copytree(src_dir, dest / "src", ignore=SRC_IGNORE)
    (dest / "scripts").mkdir(parents=True)
    for script in CORE_SCRIPTS:
        shutil.copy2(scripts_dir / script, dest / "scripts" / script)
    for name in CORE_TOP_FILES:
        if (core_root / name).is_file():
            shutil.copy2(core_root / name, dest / name)


def _normalize(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def build_bundle(
    *,
    name: str,
    version: str,
    channel: str,
    plugin_archives: list[Path],
    out_dir: Path,
    core_root: Path = DEFAULT_CORE_ROOT,
) -> Path:
    """Assemble the bundle and return the path of the written archive."""
    validate_name(name)
    validate_version(version)
    if not channel.strip():
        raise ValueError("A bundle channel URL is required.")

    root_name = f"{name}-{version}"
    out_dir.mkdir(parents=True, exist_ok=True)
    archive_path = out_dir / archive_name(name, version)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / root_name
        (root / "plugins").mkdir(parents=True)
        _stage_core(core_root, root / "core")
        installer = root / "install.sh"
        shutil.copy2(core_root / "scripts" / "bundle-install.sh", installer)
        installer.chmod(0o755)

        plugins: list[BundlePlugin] = []
        seen: set[str] = set()
        for archive in plugin_archives:
            plugin_id, plugin_version = read_plugin_descriptor(archive)
            if plugin_id in seen:
                raise ValueError(f"Plugin '{plugin_id}' is bundled twice.")
            seen.add(plugin_id)
            rel = f"plugins/{archive.name}"
            shutil.copy2(archive, root / rel)
            plugins.append(BundlePlugin(plugin_id, plugin_version, rel))

        save_manifest(
            BundleManifest(
                name=name,
                version=version,
                core_version=read_core_version(core_root),
                channel=channel.strip(),
                plugins=plugins,
            ),
            root / BUNDLE_MANIFEST_FILE,
        )

        with tarfile.open(archive_path, "w:gz") as tar:
            tar.add(root, arcname=root_name, filter=_normalize)

    checksum = sha256_file(archive_path)
    Path(f"{archive_path}.sha256").write_text(
        f"{checksum}  {archive_path.name}\n", encoding="utf-8"
    )
    return archive_path


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bundle.build",
        description="Build a shepherd distribution bundle.",
    )
    parser.add_argument("--name", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--channel", required=True)
    parser.add_argument(
        "--plugin",
        action="append",
        default=[],
        type=Path,
        help="Plugin archive to bundle (repeatable).",
    )
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument("--core-root", type=Path, default=DEFAULT_CORE_ROOT)
    args = parser.parse_args(argv)
    try:
        path = build_bundle(
            name=args.name,
            version=args.version,
            channel=args.channel,
            plugin_archives=cast(list[Path], args.plugin),
            out_dir=args.out,
            core_root=args.core_root.resolve(),
        )
    except (OSError, ValueError, tarfile.TarError, yaml.YAMLError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(os.fspath(path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
