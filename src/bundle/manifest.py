# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

"""``bundle.yaml``: the descriptor shipped in, and installed from, a bundle.

A bundle is a ``<name>-<version>.tar.gz`` with a single top-level directory:

    <name>-<version>/
      bundle.yaml        # this descriptor
      install.sh         # generic bundle installer (scripts/bundle-install.sh)
      core/              # shepherd core sources (src/, scripts/)
      plugins/*.tar.gz   # plugin archives, as accepted by `plugin install`

A channel is a base URL (ftp://, http(s)://, file://) laid out as:

    <channel>/LATEST                                # latest version string
    <channel>/<version>/<name>-<version>.tar.gz
    <channel>/<version>/<name>-<version>.tar.gz.sha256
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Optional, cast

import yaml
from packaging.version import InvalidVersion, Version

BUNDLE_MANIFEST_FILE = "bundle.yaml"
LATEST_FILE = "LATEST"

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


@dataclass(frozen=True)
class BundlePlugin:
    id: str
    version: str
    archive: str  # path relative to the bundle root, under plugins/


@dataclass(frozen=True)
class BundleManifest:
    name: str
    version: str
    core_version: str
    channel: str
    plugins: list[BundlePlugin] = field(default_factory=lambda: [])

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "core_version": self.core_version,
            "channel": self.channel,
            "plugins": [
                {"id": p.id, "version": p.version, "archive": p.archive}
                for p in self.plugins
            ],
        }


def validate_name(name: str) -> str:
    if not _NAME_RE.match(name):
        raise ValueError(
            f"Invalid bundle name '{name}': use lowercase letters, digits, "
            "'.', '_' or '-'."
        )
    return name


def validate_version(version: str) -> str:
    try:
        Version(version)
    except InvalidVersion as e:
        raise ValueError(f"Invalid bundle version '{version}': {e}") from e
    return version


def _require_str(data: dict[str, Any], key: str, where: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: '{key}' must be a non-empty string.")
    return value.strip()


def _parse_plugin(item: Any) -> BundlePlugin:
    if not isinstance(item, dict):
        raise ValueError("bundle.yaml: each 'plugins' entry must be a mapping.")
    data = cast(dict[str, Any], item)
    where = "bundle.yaml plugin entry"
    archive = _require_str(data, "archive", where)
    parts = PurePosixPath(archive).parts
    if (
        PurePosixPath(archive).is_absolute()
        or ".." in parts
        or not parts
        or parts[0] != "plugins"
    ):
        raise ValueError(
            f"{where}: archive '{archive}' must be a relative path under "
            "'plugins/'."
        )
    return BundlePlugin(
        id=_require_str(data, "id", where),
        version=str(data.get("version") or ""),
        archive=archive,
    )


def parse_manifest(data: Any) -> BundleManifest:
    if not isinstance(data, dict):
        raise ValueError("bundle.yaml: top level must be a mapping.")
    raw = cast(dict[str, Any], data)
    where = "bundle.yaml"
    plugins_data: Any = raw.get("plugins") or []
    if not isinstance(plugins_data, list):
        raise ValueError("bundle.yaml: 'plugins' must be a list.")
    return BundleManifest(
        name=validate_name(_require_str(raw, "name", where)),
        version=validate_version(str(raw.get("version") or "").strip()),
        core_version=str(raw.get("core_version") or "").strip(),
        channel=_require_str(raw, "channel", where),
        plugins=[_parse_plugin(p) for p in cast(list[Any], plugins_data)],
    )


def load_manifest(path: str | Path) -> BundleManifest:
    with open(path, "r", encoding="utf-8") as f:
        return parse_manifest(yaml.safe_load(f))


def save_manifest(manifest: BundleManifest, path: str | Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(manifest.to_dict(), f, sort_keys=False)


def archive_name(name: str, version: str) -> str:
    return f"{name}-{version}.tar.gz"


def _join(channel: str, *parts: str) -> str:
    return "/".join([channel.rstrip("/"), *parts])


def latest_url(channel: str) -> str:
    return _join(channel, LATEST_FILE)


def archive_url(channel: str, name: str, version: str) -> str:
    return _join(channel, version, archive_name(name, version))


def checksum_url(channel: str, name: str, version: str) -> str:
    return archive_url(channel, name, version) + ".sha256"


def main(argv: Optional[list[str]] = None) -> int:
    """Tiny query CLI used by the shell bundle installer."""
    parser = argparse.ArgumentParser(prog="python -m bundle.manifest")
    parser.add_argument(
        "field",
        choices=["name", "version", "plugin-archives", "plugin-ids"],
    )
    parser.add_argument("manifest")
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
    except (OSError, ValueError, yaml.YAMLError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.field == "name":
        print(manifest.name)
    elif args.field == "version":
        print(manifest.version)
    elif args.field == "plugin-archives":
        for p in manifest.plugins:
            print(p.archive)
    else:
        for p in manifest.plugins:
            print(p.id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
