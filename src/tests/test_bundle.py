# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

from __future__ import annotations

import hashlib
import io
import tarfile
from pathlib import Path

import pytest
import yaml
from pytest_mock import MockerFixture

from bundle import build, manifest, update
from bundle.build import build_bundle
from bundle.manifest import BundleManifest, load_manifest, parse_manifest
from bundle.update import UpdateError, UpdateMng, find_installed_manifest


def make_plugin_archive(
    dest_dir: Path, plugin_id: str = "acme", version: str = "1.2.3"
) -> Path:
    archive = dest_dir / f"{plugin_id}-{version}.tar.gz"
    data = yaml.safe_dump({"id": plugin_id, "version": version}).encode()
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo(f"{plugin_id}/plugin.yaml")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return archive


def make_core_root(root: Path, version: str = "9.9.9") -> Path:
    for rel, text in {
        "src/shepctl.py": "",
        "src/version": f"{version}\n",
        "src/requirements.txt": "",
        "src/bundle/manifest.py": "",
        "src/tests/test_x.py": "",
        "src/bundle/__pycache__/manifest.cpython-312.pyc": "",
        "scripts/install.sh": "#!/bin/bash\n",
        "scripts/shepctl_completion.sh": "",
        "scripts/bundle-install.sh": "#!/bin/bash\n",
        "LICENSE": "",
    }.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def publish(
    tmp_path: Path,
    versions: list[str],
    latest: str,
    name: str = "acme-shepherd",
) -> str:
    """Build bundles into a file:// channel laid out like a real one."""
    channel_dir = tmp_path / "channel"
    channel_dir.mkdir()
    channel = channel_dir.as_uri()
    core_root = make_core_root(tmp_path / "core")
    plugin = make_plugin_archive(tmp_path)
    for version in versions:
        build_bundle(
            name=name,
            version=version,
            channel=channel,
            plugin_archives=[plugin],
            out_dir=channel_dir / version,
            core_root=core_root,
        )
    (channel_dir / "LATEST").write_text(f"{latest}\n")
    return channel


def write_installed_manifest(
    path: Path, channel: str, version: str = "1.0.0"
) -> Path:
    manifest.save_manifest(
        BundleManifest(
            name="acme-shepherd",
            version=version,
            core_version="9.9.9",
            channel=channel,
        ),
        path,
    )
    return path


@pytest.mark.shpd
class TestManifest:
    def test_parse_round_trip(self, tmp_path: Path) -> None:
        data = {
            "name": "acme-shepherd",
            "version": "1.0.0",
            "core_version": "0.3.0",
            "channel": "ftp://host/acme",
            "plugins": [
                {"id": "acme", "version": "1.2.3", "archive": "plugins/a.tgz"}
            ],
        }
        path = tmp_path / "bundle.yaml"
        manifest.save_manifest(parse_manifest(data), path)
        assert yaml.safe_load(path.read_text()) == data
        assert load_manifest(path).plugins[0].id == "acme"

    @pytest.mark.parametrize(
        "override, error",
        [
            ({"name": "Bad Name"}, "Invalid bundle name"),
            ({"version": "not-a-version"}, "Invalid bundle version"),
            ({"channel": ""}, "'channel' must be a non-empty string"),
            ({"plugins": "x"}, "'plugins' must be a list"),
            (
                {"plugins": [{"id": "a", "archive": "../evil.tgz"}]},
                "under 'plugins/'",
            ),
            (
                {"plugins": [{"id": "a", "archive": "/plugins/a.tgz"}]},
                "under 'plugins/'",
            ),
        ],
    )
    def test_parse_rejects_invalid(
        self, override: dict[str, object], error: str
    ) -> None:
        data: dict[str, object] = {
            "name": "acme",
            "version": "1.0.0",
            "channel": "ftp://host/acme",
        }
        data.update(override)
        with pytest.raises(ValueError, match=error):
            parse_manifest(data)

    def test_channel_urls(self) -> None:
        assert manifest.latest_url("ftp://h/c/") == "ftp://h/c/LATEST"
        assert (
            manifest.archive_url("ftp://h/c", "acme", "1.0.0")
            == "ftp://h/c/1.0.0/acme-1.0.0.tar.gz"
        )
        assert (
            manifest.checksum_url("ftp://h/c", "acme", "1.0.0")
            == "ftp://h/c/1.0.0/acme-1.0.0.tar.gz.sha256"
        )

    def test_query_cli(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = tmp_path / "bundle.yaml"
        manifest.save_manifest(
            parse_manifest(
                {
                    "name": "acme",
                    "version": "1.0.0",
                    "channel": "ftp://h/c",
                    "plugins": [
                        {"id": "p1", "archive": "plugins/p1.tgz"},
                        {"id": "p2", "archive": "plugins/p2.tgz"},
                    ],
                }
            ),
            path,
        )
        assert manifest.main(["plugin-archives", str(path)]) == 0
        assert manifest.main(["plugin-ids", str(path)]) == 0
        assert capsys.readouterr().out.split() == [
            "plugins/p1.tgz",
            "plugins/p2.tgz",
            "p1",
            "p2",
        ]
        assert manifest.main(["name", str(tmp_path / "missing.yaml")]) == 1


@pytest.mark.shpd
class TestBuild:
    def test_build_bundle(self, tmp_path: Path) -> None:
        core_root = make_core_root(tmp_path / "core")
        plugin = make_plugin_archive(tmp_path)

        archive = build_bundle(
            name="acme-shepherd",
            version="1.0.0",
            channel="ftp://host/acme/",
            plugin_archives=[plugin],
            out_dir=tmp_path / "out",
            core_root=core_root,
        )

        assert archive.name == "acme-shepherd-1.0.0.tar.gz"
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        assert (
            Path(f"{archive}.sha256").read_text()
            == f"{digest}  acme-shepherd-1.0.0.tar.gz\n"
        )
        with tarfile.open(archive) as tar:
            members = {m.name: m for m in tar.getmembers()}
            root = "acme-shepherd-1.0.0"
            assert members[f"{root}/install.sh"].mode & 0o777 == 0o755
            assert f"{root}/core/src/bundle/manifest.py" in members
            assert f"{root}/core/scripts/install.sh" in members
            assert f"{root}/core/LICENSE" in members
            assert f"{root}/plugins/acme-1.2.3.tar.gz" in members
            assert not any("/tests/" in n for n in members)
            assert not any("__pycache__" in n for n in members)
            assert all(m.uid == 0 and m.uname == "" for m in members.values())
            f = tar.extractfile(f"{root}/bundle.yaml")
            assert f is not None
            built = parse_manifest(yaml.safe_load(f))
        assert built.core_version == "9.9.9"
        assert built.channel == "ftp://host/acme/"
        assert [(p.id, p.version, p.archive) for p in built.plugins] == [
            ("acme", "1.2.3", "plugins/acme-1.2.3.tar.gz")
        ]

    def test_build_rejects_archive_without_descriptor(
        self, tmp_path: Path
    ) -> None:
        bad = tmp_path / "bad.tar.gz"
        with tarfile.open(bad, "w:gz"):
            pass
        assert (
            build.main(
                [
                    "--name",
                    "acme",
                    "--version",
                    "1.0.0",
                    "--channel",
                    "ftp://h/c",
                    "--plugin",
                    str(bad),
                    "--out",
                    str(tmp_path / "out"),
                    "--core-root",
                    str(make_core_root(tmp_path / "core")),
                ]
            )
            == 1
        )

    def test_build_rejects_duplicate_plugin(self, tmp_path: Path) -> None:
        plugin = make_plugin_archive(tmp_path)
        with pytest.raises(ValueError, match="bundled twice"):
            build_bundle(
                name="acme",
                version="1.0.0",
                channel="ftp://h/c",
                plugin_archives=[plugin, plugin],
                out_dir=tmp_path / "out",
                core_root=make_core_root(tmp_path / "core"),
            )


@pytest.mark.shpd
class TestUpdate:
    def test_find_installed_manifest(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(update.MANIFEST_ENV, raising=False)
        assert find_installed_manifest(tmp_path) is None
        (tmp_path / "bundle.yaml").write_text("")
        assert find_installed_manifest(tmp_path) == tmp_path / "bundle.yaml"
        monkeypatch.setenv(update.MANIFEST_ENV, "/elsewhere/bundle.yaml")
        assert find_installed_manifest(tmp_path) == Path(
            "/elsewhere/bundle.yaml"
        )

    def test_check(self, tmp_path: Path) -> None:
        channel = publish(tmp_path, [], latest="1.10.0")
        installed = write_installed_manifest(tmp_path / "b.yaml", channel)

        result = UpdateMng(installed).check()

        assert (result.installed, result.latest) == ("1.0.0", "1.10.0")
        assert result.available
        write_installed_manifest(installed, channel, version="1.10.0")
        assert not UpdateMng(installed).check().available

    def test_check_channel_override_and_bad_latest(
        self, tmp_path: Path
    ) -> None:
        channel = publish(tmp_path, [], latest="garbage")
        installed = write_installed_manifest(
            tmp_path / "b.yaml", "ftp://unused.invalid/"
        )
        with pytest.raises(UpdateError, match="invalid LATEST"):
            UpdateMng(installed, channel=channel).check()

    def test_check_unreachable_channel(self, tmp_path: Path) -> None:
        installed = write_installed_manifest(
            tmp_path / "b.yaml", (tmp_path / "nowhere").as_uri()
        )
        with pytest.raises(UpdateError, match="Cannot fetch"):
            UpdateMng(installed).check()

    def test_unreadable_manifest(self, tmp_path: Path) -> None:
        with pytest.raises(UpdateError, match="Cannot read bundle manifest"):
            UpdateMng(tmp_path / "missing.yaml")

    def test_download(self, tmp_path: Path) -> None:
        channel = publish(tmp_path, ["1.1.0"], latest="1.1.0")
        installed = write_installed_manifest(tmp_path / "b.yaml", channel)
        work = tmp_path / "work"
        work.mkdir()

        root = UpdateMng(installed).download("1.1.0", work)

        assert root == work / "extract" / "acme-shepherd-1.1.0"
        assert (root / "install.sh").is_file()
        assert load_manifest(root / "bundle.yaml").version == "1.1.0"

    def test_download_checksum_mismatch(self, tmp_path: Path) -> None:
        channel = publish(tmp_path, ["1.1.0"], latest="1.1.0")
        sha = tmp_path / "channel/1.1.0/acme-shepherd-1.1.0.tar.gz.sha256"
        sha.write_text("0" * 64 + "  acme-shepherd-1.1.0.tar.gz\n")
        installed = write_installed_manifest(tmp_path / "b.yaml", channel)
        work = tmp_path / "work"
        work.mkdir()

        with pytest.raises(UpdateError, match="Checksum mismatch"):
            UpdateMng(installed).download("1.1.0", work)
        assert not (work / "extract").exists()

    def test_download_rejects_other_bundle(self, tmp_path: Path) -> None:
        channel = publish(tmp_path, ["1.1.0"], latest="1.1.0", name="other")
        channel_dir = tmp_path / "channel" / "1.1.0"
        for suffix in ("", ".sha256"):
            (channel_dir / f"other-1.1.0.tar.gz{suffix}").rename(
                channel_dir / f"acme-shepherd-1.1.0.tar.gz{suffix}"
            )
        installed = write_installed_manifest(tmp_path / "b.yaml", channel)
        work = tmp_path / "work"
        work.mkdir()

        with pytest.raises(UpdateError, match="has no acme-shepherd-1.1.0"):
            UpdateMng(installed).download("1.1.0", work)

    def test_download_missing_version(self, tmp_path: Path) -> None:
        channel = publish(tmp_path, [], latest="1.1.0")
        installed = write_installed_manifest(tmp_path / "b.yaml", channel)
        with pytest.raises(UpdateError, match="Cannot download"):
            UpdateMng(installed).download("1.1.0", tmp_path)
        with pytest.raises(UpdateError, match="Invalid bundle version"):
            UpdateMng(installed).download("nope", tmp_path)

    @pytest.mark.parametrize(
        "ensure_deps, expected",
        [
            (False, ["install", "--skip-deps"]),
            (True, ["install"]),
        ],
    )
    def test_apply_execs_bundle_installer(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
        ensure_deps: bool,
        expected: list[str],
    ) -> None:
        installed = write_installed_manifest(tmp_path / "b.yaml", "ftp://h/c")
        execvpe = mocker.patch("bundle.update.os.execvpe")

        UpdateMng(installed).apply(
            tmp_path / "root", tmp_path / "work", ensure_deps=ensure_deps
        )

        file, args, env = execvpe.call_args.args
        assert file == "bash"
        assert args == [
            "bash",
            str(tmp_path / "root" / "install.sh"),
            *expected,
        ]
        assert env[update.TMPDIR_ENV] == str(tmp_path / "work")
