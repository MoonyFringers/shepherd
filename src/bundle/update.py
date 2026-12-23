# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

"""``shepctl self update``: refresh a bundle installation from its channel."""

from __future__ import annotations

import os
import shutil
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn, Optional

from packaging.version import Version

from bundle.build import sha256_file
from bundle.manifest import (
    BUNDLE_MANIFEST_FILE,
    BundleManifest,
    archive_name,
    archive_url,
    checksum_url,
    latest_url,
    load_manifest,
    validate_version,
)

MANIFEST_ENV = "SHPD_BUNDLE_MANIFEST"
TMPDIR_ENV = "SHPD_BUNDLE_TMPDIR"
TMPDIR_PREFIX = "shpd-update-"
FETCH_TIMEOUT_SECONDS = 60


class UpdateError(Exception):
    pass


@dataclass(frozen=True)
class UpdateCheck:
    name: str
    installed: str
    latest: str

    @property
    def available(self) -> bool:
        return Version(self.latest) > Version(self.installed)


def find_installed_manifest(app_dir: Path) -> Optional[Path]:
    """Locate the ``bundle.yaml`` the bundle installer placed next to core.

    ``SHPD_BUNDLE_MANIFEST`` overrides discovery. Otherwise look in the
    directory holding ``shepctl.py`` (source installs) and, for frozen
    builds, next to the executable.
    """
    override = os.environ.get(MANIFEST_ENV)
    if override:
        return Path(override)
    candidates = [app_dir / BUNDLE_MANIFEST_FILE]
    if getattr(sys, "frozen", False):
        candidates.append(
            Path(sys.executable).resolve().parent / BUNDLE_MANIFEST_FILE
        )
    return next((c for c in candidates if c.is_file()), None)


def _fetch_text(url: str) -> str:
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT_SECONDS) as r:
            return r.read().decode("utf-8")
    except OSError as e:
        raise UpdateError(f"Cannot fetch {url}: {e}") from e


def _download(url: str, dest: Path) -> None:
    import urllib.request

    try:
        with (
            urllib.request.urlopen(url, timeout=FETCH_TIMEOUT_SECONDS) as r,
            open(dest, "wb") as f,
        ):
            shutil.copyfileobj(r, f)
    except OSError as e:
        raise UpdateError(f"Cannot download {url}: {e}") from e


class UpdateMng:
    def __init__(self, manifest_path: Path, channel: Optional[str] = None):
        try:
            self.manifest: BundleManifest = load_manifest(manifest_path)
        except (OSError, ValueError) as e:
            raise UpdateError(
                f"Cannot read bundle manifest '{manifest_path}': {e}"
            ) from e
        self.channel = (channel or self.manifest.channel).rstrip("/")

    def latest_version(self) -> str:
        text = _fetch_text(latest_url(self.channel)).strip()
        try:
            return validate_version(
                text.splitlines()[0].strip() if text else ""
            )
        except ValueError as e:
            raise UpdateError(
                f"Channel {self.channel} has an invalid LATEST: {e}"
            ) from e

    def check(self) -> UpdateCheck:
        return UpdateCheck(
            name=self.manifest.name,
            installed=self.manifest.version,
            latest=self.latest_version(),
        )

    def download(self, version: str, work_dir: Path) -> Path:
        """Fetch, verify and extract *version*; return the bundle root."""
        try:
            validate_version(version)
        except ValueError as e:
            raise UpdateError(str(e)) from e
        name = self.manifest.name
        archive = work_dir / archive_name(name, version)
        _download(archive_url(self.channel, name, version), archive)

        expected = _fetch_text(checksum_url(self.channel, name, version))
        expected_digest = expected.split()[0].lower() if expected else ""
        if sha256_file(archive) != expected_digest:
            raise UpdateError(
                f"Checksum mismatch for {archive.name}; refusing to install."
            )

        extract_dir = work_dir / "extract"
        extract_dir.mkdir()
        try:
            with tarfile.open(archive, "r:gz") as tar:
                tar.extractall(extract_dir, filter="data")
        except (tarfile.TarError, OSError) as e:
            raise UpdateError(f"Cannot extract {archive.name}: {e}") from e

        root = extract_dir / f"{name}-{version}"
        if not (root / "install.sh").is_file():
            raise UpdateError(f"{archive.name} has no {root.name}/install.sh.")
        try:
            new_manifest = load_manifest(root / BUNDLE_MANIFEST_FILE)
        except (OSError, ValueError) as e:
            raise UpdateError(f"{archive.name}: {e}") from e
        if new_manifest.name != name or new_manifest.version != version:
            raise UpdateError(
                f"{archive.name} contains bundle "
                f"{new_manifest.name} {new_manifest.version}, expected "
                f"{name} {version}."
            )
        return root

    def apply(
        self, bundle_root: Path, work_dir: Path, ensure_deps: bool = False
    ) -> NoReturn:
        """Replace this process with the new bundle's installer.

        exec (rather than a child process) because the installer rewrites
        the very install tree this interpreter runs from; the installer
        removes *work_dir* on exit.
        """
        args = ["bash", str(bundle_root / "install.sh"), "install"]
        if not ensure_deps:
            args.append("--skip-deps")
        env = dict(os.environ)
        env[TMPDIR_ENV] = str(work_dir)
        sys.stdout.flush()
        sys.stderr.flush()
        os.execvpe("bash", args, env)
