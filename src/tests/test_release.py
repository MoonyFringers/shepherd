# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

import os
import subprocess
from pathlib import Path

import pytest


def test_release_creates_ci_tag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = Path(__file__).resolve().parents[2] / "scripts" / "release.sh"
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src").mkdir()

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", *args], cwd=repo, text=True
        ).strip()

    git("init", "--quiet", "--template=")
    git("config", "user.name", "Release Test")
    git("config", "user.email", "release@example.invalid")
    git("config", "commit.gpgsign", "false")
    git("config", "tag.gpgSign", "false")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    cliff = bin_dir / "git-cliff"
    cliff.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$2" > "$4"\n', encoding="utf-8"
    )
    cliff.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir), prepend=os.pathsep)

    subprocess.run(["bash", str(script), "1.2.3"], cwd=repo, check=True)

    assert git("tag", "--list") == "v1.2.3"
    assert git("rev-parse", "v1.2.3^{commit}") == git("rev-parse", "HEAD")
    assert git("show", "HEAD:src/version") == "1.2.3"
    assert git("show", "HEAD:CHANGELOG.md") == "v1.2.3"
