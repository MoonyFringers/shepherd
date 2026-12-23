# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner
from pytest_mock import MockerFixture
from test_util import read_fixture

from shepctl import ShepherdMng


@pytest.fixture
def shpd_conf(tmp_path: Path, mocker: MockerFixture) -> tuple[Path, Path]:
    """Fixture to create a temporary home directory and .shpd.conf file."""
    temp_home = tmp_path / "home"
    temp_home.mkdir()

    config_file = temp_home / ".shpd.conf"
    values = read_fixture("completion", "values.conf")
    config_file.write_text(values.replace("${test_path}", str(temp_home)))

    os.environ["SHPD_CONF"] = str(config_file)
    return temp_home, config_file


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def _write_completion_config_with_plugins(config_path: Path) -> None:
    shpd_config = yaml.safe_load(read_fixture("completion", "shpd.yaml"))
    shpd_config["plugins"] = [
        {
            "id": "acme",
            "enabled": True,
            "version": "1.2.3",
            "config": {"region": "eu-west-1"},
        },
        {
            "id": "acme-extra",
            "enabled": False,
            "version": "1.0.0",
            "config": None,
        },
    ]
    config_path.write_text(yaml.dump(shpd_config, sort_keys=False))


def _install_runtime_fixture_plugin(shpd_path: Path) -> None:
    fixture_root = (
        Path(__file__).resolve().parent
        / "fixtures"
        / "plugins"
        / "runtime_plugin"
    )
    plugin_dir = shpd_path / "plugins" / "runtime-plugin"
    shutil.copytree(fixture_root, plugin_dir)


@pytest.mark.compl
def test_completion_no_args(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions([])
    assert completions == sm.completionMng.SCOPES, "Expected scopes only"


@pytest.mark.compl
def test_completion_global_flags_prefix(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(["--q"])
    assert completions == ["--quiet"], "Expected filtered global flag"


@pytest.mark.compl
@pytest.mark.parametrize("args", [["env", "-"], ["svc", "-"], ["probe", "-"]])
def test_completion_scope_prefix_does_not_suggest_root_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
    args: list[str],
):
    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(args)
    assert completions == [], "Expected no root flags after choosing a scope"


@pytest.mark.compl
def test_completion_add(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"

    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(["env"])
    assert (
        completions == sm.completionMng.scope_verbs["env"]
    ), "Expected env verbs"


@pytest.mark.compl
def test_completion_plugin_scope(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(["plugin"])
    assert (
        completions == sm.completionMng.scope_verbs["plugin"]
    ), "Expected plugin verbs"


@pytest.mark.compl
def test_completion_includes_plugin_scope_and_scope_extension(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_yaml = shpd_path / ".shpd.yaml"
    _write_completion_config_with_plugins(shpd_yaml)
    _install_runtime_fixture_plugin(shpd_path)
    shpd_config = yaml.safe_load(shpd_yaml.read_text())
    shpd_config["plugins"] = [
        {
            "id": "runtime-plugin",
            "enabled": True,
            "version": "1.0.0",
            "config": None,
        }
    ]
    shpd_yaml.write_text(yaml.dump(shpd_config, sort_keys=False))

    sm = ShepherdMng()

    assert "observability" in sm.completionMng.get_completions([])
    assert "doctor" in sm.completionMng.get_completions(["env"])


@pytest.mark.compl
def test_completion_executes_runtime_plugin_provider(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = yaml.safe_load(read_fixture("completion", "shpd.yaml"))
    shpd_config["plugins"] = [
        {
            "id": "runtime-plugin",
            "enabled": True,
            "version": "1.0.0",
            "config": None,
        }
    ]
    shpd_yaml.write_text(yaml.dump(shpd_config, sort_keys=False))
    _install_runtime_fixture_plugin(shpd_path)

    sm = ShepherdMng()

    assert sm.completionMng.get_completions(["observability", "tail"]) == [
        "logs",
        "metrics",
        "traces",
    ]
    assert sm.completionMng.get_completions(["env", "doctor"]) == [
        "containers",
        "network",
        "volumes",
    ]


@pytest.mark.compl
@pytest.mark.parametrize(
    "args",
    [
        ["plugin", "get"],
        ["plugin", "enable"],
        ["plugin", "disable"],
        ["plugin", "remove"],
    ],
)
def test_completion_plugin_id_verbs(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
    args: list[str],
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    _write_completion_config_with_plugins(shpd_yaml)

    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(args)
    assert completions == [
        "acme",
        "acme-extra",
    ], "Expected plugin id completion"


@pytest.mark.compl
def test_completion_plugin_id_prefix(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    _write_completion_config_with_plugins(shpd_yaml)

    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(["plugin", "get", "ac"])
    assert completions == [
        "acme",
        "acme-extra",
    ], "Expected filtered plugin id completion"


@pytest.mark.compl
def test_completion_add_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "add"])
    assert (
        completions == sm.configMng.get_environment_template_tags()
    ), "Expected add-env completion"


@pytest.mark.compl
def test_completion_add_env_includes_plugin_templates(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = yaml.safe_load(read_fixture("completion", "shpd.yaml"))
    shpd_config["plugins"] = [
        {
            "id": "runtime-plugin",
            "enabled": True,
            "version": "1.0.0",
            "config": None,
        }
    ]
    shpd_yaml.write_text(yaml.dump(shpd_config, sort_keys=False))
    _install_runtime_fixture_plugin(shpd_path)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "add"])
    assert "runtime-plugin/baseline" in completions


@pytest.mark.compl
def test_completion_add_svc_1(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "add"])
    assert completions == ["t1", "t2"], "Expected add svc -1- completion"


@pytest.mark.compl
def test_completion_add_svc_includes_plugin_templates(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = yaml.safe_load(read_fixture("completion", "shpd.yaml"))
    shpd_config["plugins"] = [
        {
            "id": "runtime-plugin",
            "enabled": True,
            "version": "1.0.0",
            "config": None,
        }
    ]
    shpd_yaml.write_text(yaml.dump(shpd_config, sort_keys=False))
    _install_runtime_fixture_plugin(shpd_path)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "add"])
    assert "runtime-plugin/api" in completions


@pytest.mark.compl
def test_completion_add_svc_2(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "add", "t1"])
    assert completions == [], "Expected add svc -2- completion"


@pytest.mark.compl
def test_completion_add_svc_3(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(
        ["svc", "add", "t1", "svc-tag"]
    )
    assert completions == ["foo-class"], "Expected add svc -3- completion"


@pytest.mark.compl
def test_completion_clone(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env"])
    assert (
        completions == sm.completionMng.SCOPE_VERBS["env"]
    ), "Expected env verbs"


@pytest.mark.compl
def test_completion_clone_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "clone"])
    assert completions == [
        "test-1",
        "test-2",
        "test-3",
    ], "Expected env clone completion"


@pytest.mark.compl
def test_completion_rename(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env"])
    assert (
        completions == sm.completionMng.SCOPE_VERBS["env"]
    ), "Expected env verbs"


@pytest.mark.compl
def test_completion_rename_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "rename"])
    assert completions == [
        "test-1",
        "test-2",
        "test-3",
    ], "Expected env rename completion"


@pytest.mark.compl
def test_completion_checkout_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "checkout"])
    assert completions == [
        "test-2",
        "test-3",
    ], "Expected env checkout completion"


@pytest.mark.compl
def test_completion_delete(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env"])
    assert (
        completions == sm.completionMng.SCOPE_VERBS["env"]
    ), "Expected env verbs"


@pytest.mark.compl
def test_completion_delete_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "delete"])
    assert completions == [
        "test-1",
        "test-2",
        "test-3",
    ], "Expected env delete completion"


@pytest.mark.compl
def test_completion_list(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "list"])
    assert completions == [], "Expected list completion"


@pytest.mark.compl
def test_completion_start(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env"])
    assert (
        completions == sm.completionMng.SCOPE_VERBS["env"]
    ), "Expected env verbs"


@pytest.mark.compl
def test_completion_start_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "up"])
    assert completions == [
        "--show-commands",
        "--show-commands-limit",
        "-t",
        "--timeout",
        "-w",
        "--watch",
        "--keep-output",
        "--report",
    ], "Expected env up flags"


@pytest.mark.compl
def test_completion_start_env_with_option_prefix(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "up", "--sh"])
    assert completions == [
        "--show-commands",
        "--show-commands-limit",
    ], "Expected filtered env up flags"


@pytest.mark.compl
@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["env", "up", "--report", ""], ["none", "summary", "detailed"]),
        (["env", "up", "--report", "det"], ["detailed"]),
        (["env", "status", "--report", ""], ["summary", "detailed"]),
        (["env", "status", "--report", "sum"], ["summary"]),
    ],
)
def test_completion_env_report_values(
    shpd_conf: tuple[Path, Path],
    args: list[str],
    expected: list[str],
):
    sm = ShepherdMng(load_runtime_plugins=False)

    assert sm.completionMng.get_completions(args) == expected


@pytest.mark.compl
def test_completion_start_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "up"])
    assert completions == ["red", "white"], "Expected up svc completion"


@pytest.mark.compl
def test_completion_start_svc_cnt_1(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "up", "red"])
    assert completions == [
        "container-1",
        "container-2",
    ], "Expected up svc completion"


@pytest.mark.compl
def test_completion_stop(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env"])
    assert (
        completions == sm.completionMng.SCOPE_VERBS["env"]
    ), "Expected env verbs"


@pytest.mark.compl
def test_completion_stop_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "halt"])
    assert completions == ["--no-wait"], "Expected env halt flags"


@pytest.mark.compl
def test_completion_stop_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "halt"])
    assert completions == ["red", "white"], "Expected halt svc completion"


@pytest.mark.compl
def test_completion_stop_svc_cnt_1(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "halt", "red"])
    assert completions == [
        "container-1",
        "container-2",
    ], "Expected halt svc completion"


@pytest.mark.compl
def test_completion_reload(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env"])
    assert (
        completions == sm.completionMng.SCOPE_VERBS["env"]
    ), "Expected env verbs"


@pytest.mark.compl
def test_completion_reload_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "reload"])
    assert completions == [
        "--show-commands",
        "--show-commands-limit",
        "-w",
        "--watch",
    ], "Expected env reload flags"


@pytest.mark.compl
def test_completion_reload_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "reload"])
    assert completions == ["red", "white"], "Expected reload svc completion"


@pytest.mark.compl
def test_completion_reload_svc_cnt_1(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "reload", "red"])
    assert completions == [
        "container-1",
        "container-2",
    ], "Expected reload svc completion"


@pytest.mark.compl
@pytest.mark.parametrize(
    "args",
    [
        ["svc", "up", "red", "container-1"],
        ["svc", "halt", "red", "container-1"],
        ["svc", "reload", "red", "container-1"],
    ],
)
def test_completion_svc_after_final_positional_has_no_more_suggestions(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
    args: list[str],
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(args)
    assert completions == []


@pytest.mark.compl
def test_completion_get(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env"])
    assert (
        completions == sm.completionMng.SCOPE_VERBS["env"]
    ), "Expected env verbs"


@pytest.mark.compl
def test_completion_get_env_oyaml(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "get", "-oyaml"])
    assert completions == [
        "test-1",
        "test-2",
        "test-3",
    ], "Expected get env -oyaml completion"


@pytest.mark.compl
def test_completion_get_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "get"])
    assert completions == [
        "test-1",
        "test-2",
        "test-3",
    ], "Expected get env completion"


@pytest.mark.compl
def test_completion_get_svc_oyaml(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "get", "-oyaml"])
    assert completions == ["red", "white"], "Expected get svc -oyaml completion"


@pytest.mark.compl
def test_completion_build_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "build"])
    assert completions == ["red", "white"], "Expected build svc completion"


@pytest.mark.compl
def test_completion_build_svc_cnt_1(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "build", "red"])
    assert completions == [
        "container-1",
        "container-2",
    ], "Expected build svc completion"


@pytest.mark.compl
def test_completion_logs_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "logs"])
    assert completions == ["red", "white"], "Expected logs svc completion"


@pytest.mark.compl
def test_completion_logs_svc_cnt_1(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "logs", "red"])
    assert completions == [
        "container-1",
        "container-2",
    ], "Expected logs svc completion"


@pytest.mark.compl
def test_completion_shell_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "shell"])
    assert completions == ["red", "white"], "Expected shell svc completion"


@pytest.mark.compl
def test_completion_shell_svc_cnt_1(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["svc", "shell", "red"])
    assert completions == [
        "container-1",
        "container-2",
    ], "Expected shell svc completion"


@pytest.mark.compl
def test_completion_status_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "status"])
    assert completions == [
        "--show-commands",
        "--show-commands-limit",
        "-w",
        "--watch",
        "--report",
    ], "Expected status env flags"


@pytest.mark.compl
def test_completion_push_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "push"])
    # Only non-dehydrated envs (test-1, test-2); test-3 is dehydrated.
    assert completions == [
        "test-1",
        "test-2",
    ], "Expected push completion to exclude dehydrated envs"


@pytest.mark.compl
def test_completion_push_env_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    """'env push <tag>' completes available option flags."""
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(
        ["env", "push", "test-1", "-"]
    )
    assert "--remote" in completions
    assert "--set-tracking-remote" in completions
    assert "--labels" in completions


@pytest.mark.compl
def test_completion_pull_env_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    """'env pull <tag>' completes available option flags."""
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(
        ["env", "pull", "test-1", "-"]
    )
    assert "--remote" in completions
    assert "--snapshot-id" in completions


@pytest.mark.compl
def test_completion_hydrate_env_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    """'env hydrate <tag>' completes available option flags."""
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(
        ["env", "hydrate", "test-3", "-"]
    )
    assert "--remote" in completions
    assert "--snapshot-id" in completions


@pytest.mark.compl
def test_completion_dehydrate_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "dehydrate"])
    # Only non-dehydrated envs; test-3 is already dehydrated.
    assert completions == [
        "test-1",
        "test-2",
    ], "Expected dehydrate completion to exclude dehydrated envs"


@pytest.mark.compl
def test_completion_pull_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "pull"])
    # pull has no local-env completion (env does not exist locally yet),
    # only option flags are suggested as fallback.
    assert "test-1" not in completions
    assert "test-2" not in completions
    assert "test-3" not in completions


@pytest.mark.compl
def test_completion_hydrate_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "hydrate"])
    # Only dehydrated envs; test-3 is the only one.
    assert completions == [
        "test-3",
    ], "Expected hydrate completion to include only dehydrated envs"


@pytest.mark.compl
def test_completion_get_env_shows_tags_only(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "get"])
    assert completions == [
        "test-1",
        "test-2",
        "test-3",
    ], "Expected get env tags only"


@pytest.mark.compl
def test_completion_get_env_after_output_value_keeps_env_tags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(
        ["env", "get", "--output", "yaml"]
    )
    assert completions == [
        "test-1",
        "test-2",
        "test-3",
    ], "Expected get env tags after output value"


@pytest.mark.compl
@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (
            ["env", "get", "test-1"],
            [
                "-o",
                "--output",
                "-t",
                "--target",
                "--by-gate",
                "-r",
                "--resolved",
                "--details",
            ],
        ),
        (
            ["svc", "get", "red"],
            [
                "-o",
                "--output",
                "-t",
                "--target",
                "-r",
                "--resolved",
                "--details",
            ],
        ),
        (
            ["probe", "get", "db-live"],
            [
                "-o",
                "--output",
                "-t",
                "--target",
                "-r",
                "--resolved",
                "-a",
                "--all",
            ],
        ),
    ],
)
def test_completion_get_resource_after_positional_shows_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
    args: list[str],
    expected: list[str],
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(args)
    assert completions == expected


@pytest.mark.compl
def test_completion_get_env_output_value_choices(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["env", "get", "--output"])
    assert completions == ["yaml", "json"], "Expected output value choices"


@pytest.mark.compl
def test_completion_get_svc_output_value_choices_with_empty_current_arg(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(
        ["svc", "get", "cache", "-o", ""]
    )
    assert completions == ["yaml", "json"], "Expected output choices after -o "


@pytest.mark.compl
def test_completion_get_svc_output_value_choices_with_prefix(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(
        ["svc", "get", "cache", "-o", "y"]
    )
    assert completions == ["yaml"], "Expected filtered output value choices"


@pytest.mark.compl
@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (
            ["env", "get", "-"],
            [
                "-o",
                "--output",
                "-t",
                "--target",
                "--by-gate",
                "-r",
                "--resolved",
                "--details",
            ],
        ),
        (
            ["svc", "get", "-"],
            [
                "-o",
                "--output",
                "-t",
                "--target",
                "-r",
                "--resolved",
                "--details",
            ],
        ),
        (
            ["probe", "get", "-"],
            [
                "-o",
                "--output",
                "-t",
                "--target",
                "-r",
                "--resolved",
                "-a",
                "--all",
            ],
        ),
    ],
)
def test_completion_get_resource_flag_prefix_only_shows_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
    args: list[str],
    expected: list[str],
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(args)
    assert completions == expected


@pytest.mark.compl
def test_completion_get_probe_oyaml(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["probe", "get", "-oyaml"])
    assert completions == [
        "db-live",
        "db-ready",
    ], "Expected get probe -oyaml completion"


@pytest.mark.compl
def test_completion_get_probe(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("completion", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    sm = ShepherdMng()
    completions = sm.completionMng.get_completions(["probe", "get"])
    assert completions == [
        "db-live",
        "db-ready",
    ], "Expected get probe completion"


@pytest.mark.compl
def test_completion_plugin_install_shows_force_flag(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(["plugin", "install", ""])
    assert "--force" in completions


@pytest.mark.compl
def test_completion_env_up_shows_keep_output_flag(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(["env", "up", ""])
    assert "--keep-output" in completions


@pytest.mark.compl
def test_completion_probe_check_shows_watch_flag(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(["probe", "check", ""])
    assert "-w" in completions
    assert "--watch" in completions
    assert "--show-commands-limit" in completions


# =============================================================================
# REMOTE completion
# =============================================================================


def _write_shpd_yaml(shpd_path: Path) -> None:
    """Write the completion fixture yaml (includes two remotes) to *shpd_path*."""
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_yaml.write_text(read_fixture("completion", "shpd.yaml"))


def _remote_sm(shpd_conf: tuple[Path, Path]) -> "ShepherdMng":
    """Return a ShepherdMng with the completion fixture yaml loaded."""
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    _write_shpd_yaml(shpd_path)
    return ShepherdMng(load_runtime_plugins=False)


@pytest.mark.compl
def test_completion_remote_scope_in_scopes(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote' scope is included in the top-level scope list."""
    sm = ShepherdMng(load_runtime_plugins=False)
    assert "remote" in sm.completionMng.get_completions([])


@pytest.mark.compl
def test_completion_remote_verbs(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """Completing 'remote' returns the expected verb list."""
    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(["remote"])
    assert completions == [
        "add",
        "list",
        "delete",
        "modify",
        "envs",
        "get",
        "prune",
        "drop",
    ]


@pytest.mark.compl
def test_completion_remote_delete_remote_names(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote delete' completes to all registered remote names."""
    sm = _remote_sm(shpd_conf)
    completions = sm.completionMng.get_completions(["remote", "delete"])
    assert completions == ["ftp-prod", "sftp-backup"]


@pytest.mark.compl
def test_completion_remote_delete_prefix_filter(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote delete ftp' completes only names starting with 'ftp'."""
    sm = _remote_sm(shpd_conf)
    completions = sm.completionMng.get_completions(["remote", "delete", "ftp"])
    assert completions == ["ftp-prod"]


@pytest.mark.compl
def test_completion_remote_delete_after_valid_name(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """No completions after a full remote name has been provided."""
    sm = _remote_sm(shpd_conf)
    completions = sm.completionMng.get_completions(
        ["remote", "delete", "ftp-prod"]
    )
    assert completions == []


@pytest.mark.compl
def test_completion_remote_envs_no_extra_args(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote envs' with no positional args suggests the --remote option."""
    sm = _remote_sm(shpd_conf)
    completions = sm.completionMng.get_completions(["remote", "envs"])
    assert completions == ["--remote"]


@pytest.mark.compl
def test_completion_remote_envs_remote_option_value(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote envs --remote' returns all registered remote names."""
    sm = _remote_sm(shpd_conf)
    completions = sm.completionMng.get_completions(
        ["remote", "envs", "--remote"]
    )
    assert completions == ["ftp-prod", "sftp-backup"]


@pytest.mark.compl
def test_completion_remote_envs_remote_option_prefix(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote envs --remote ftp-' returns only names starting with 'ftp-'."""
    sm = _remote_sm(shpd_conf)
    completions = sm.completionMng.get_completions(
        ["remote", "envs", "--remote", "ftp-"]
    )
    assert completions == ["ftp-prod"]


@pytest.mark.compl
def test_completion_remote_get_env_names(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote get' completes ENV_NAME from the default remote index."""
    from config.config import RemoteCfg
    from storage.snapshot import IndexCatalogue, IndexCatalogueEntry

    sm = _remote_sm(shpd_conf)
    fake_cfg = RemoteCfg(
        name="ftp-prod", type="ftp", host="h", user="u", root_path="/"
    )
    fake_catalogue = IndexCatalogue(
        updated_at="2026-01-01T00:00:00Z",
        environments={
            "my-env": IndexCatalogueEntry(
                latest_snapshot="snap-1",
                snapshot_count=1,
                last_backup="2026-01-01T00:00:00Z",
                labels=[],
                total_size_bytes=0,
                stored_size_bytes=0,
            ),
            "other-env": IndexCatalogueEntry(
                latest_snapshot="snap-2",
                snapshot_count=1,
                last_backup="2026-01-01T00:00:00Z",
                labels=[],
                total_size_bytes=0,
                stored_size_bytes=0,
            ),
        },
    )
    mocker.patch.object(
        sm.remoteMng,
        "list_envs",
        return_value=(fake_cfg, fake_catalogue),
    )

    completions = sm.completionMng.get_completions(["remote", "get"])
    assert sorted(completions) == ["my-env", "other-env"]


@pytest.mark.compl
def test_completion_remote_get_env_names_prefix(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote get my-' filters env names by the given prefix."""
    from config.config import RemoteCfg
    from storage.snapshot import IndexCatalogue, IndexCatalogueEntry

    sm = _remote_sm(shpd_conf)
    fake_cfg = RemoteCfg(
        name="ftp-prod", type="ftp", host="h", user="u", root_path="/"
    )
    fake_catalogue = IndexCatalogue(
        updated_at="2026-01-01T00:00:00Z",
        environments={
            "my-env": IndexCatalogueEntry(
                latest_snapshot="snap-1",
                snapshot_count=1,
                last_backup="2026-01-01T00:00:00Z",
                labels=[],
                total_size_bytes=0,
                stored_size_bytes=0,
            ),
            "other-env": IndexCatalogueEntry(
                latest_snapshot="snap-2",
                snapshot_count=1,
                last_backup="2026-01-01T00:00:00Z",
                labels=[],
                total_size_bytes=0,
                stored_size_bytes=0,
            ),
        },
    )
    mocker.patch.object(
        sm.remoteMng,
        "list_envs",
        return_value=(fake_cfg, fake_catalogue),
    )

    completions = sm.completionMng.get_completions(["remote", "get", "my-"])
    assert completions == ["my-env"]


@pytest.mark.compl
def test_completion_remote_get_remote_option_value(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote get <env> --remote' returns all registered remote names."""
    sm = _remote_sm(shpd_conf)
    completions = sm.completionMng.get_completions(
        ["remote", "get", "my-env", "--remote"]
    )
    assert completions == ["ftp-prod", "sftp-backup"]


@pytest.mark.compl
def test_completion_remote_add_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote add -' suggests all add-command flags."""
    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(["remote", "add", "-"])
    assert "--ftp" in completions
    assert "--sftp" in completions
    assert "--host" in completions
    assert "--user" in completions
    assert "--root-path" in completions
    assert "--set-default" in completions


@pytest.mark.compl
def test_completion_remote_prune_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote prune -' suggests --remote and --dry-run."""
    sm = ShepherdMng(load_runtime_plugins=False)
    completions = sm.completionMng.get_completions(["remote", "prune", "-"])
    assert "--remote" in completions
    assert "--dry-run" in completions


@pytest.mark.compl
def test_completion_remote_drop_env_names_and_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'remote drop' completes remote env names and its own flags."""
    from config.config import RemoteCfg
    from storage.snapshot import IndexCatalogue, IndexCatalogueEntry

    sm = _remote_sm(shpd_conf)
    fake_cfg = RemoteCfg(
        name="ftp-prod", type="ftp", host="h", user="u", root_path="/"
    )
    entry = IndexCatalogueEntry(
        latest_snapshot="snap-1",
        snapshot_count=1,
        last_backup="2026-01-01T00:00:00Z",
        labels=[],
        total_size_bytes=0,
        stored_size_bytes=0,
    )
    mocker.patch.object(
        sm.remoteMng,
        "list_envs",
        return_value=(
            fake_cfg,
            IndexCatalogue(
                updated_at="2026-01-01T00:00:00Z",
                environments={"my-env": entry},
            ),
        ),
    )

    assert sm.completionMng.get_completions(["remote", "drop"]) == ["my-env"]
    flags = sm.completionMng.get_completions(["remote", "drop", "my-env", "-"])
    assert "--remote" in flags
    assert "--snapshot-id" in flags


def _mock_remote_contents(
    sm: "ShepherdMng",
    mocker: MockerFixture,
    env_names: list[str],
    snapshot_ids: list[str],
) -> None:
    from config.config import RemoteCfg
    from storage.snapshot import (
        IndexCatalogue,
        IndexCatalogueEntry,
        SnapshotManifest,
    )

    cfg = RemoteCfg(name="ftp-prod", type="ftp", host="h", root_path="/")
    entry = IndexCatalogueEntry(
        latest_snapshot="",
        snapshot_count=1,
        last_backup="2026-01-01T00:00:00Z",
        labels=[],
        total_size_bytes=0,
        stored_size_bytes=0,
    )
    mocker.patch.object(
        sm.remoteMng,
        "list_envs",
        return_value=(
            cfg,
            IndexCatalogue(
                updated_at="2026-01-01T00:00:00Z",
                environments={name: entry for name in env_names},
            ),
        ),
    )
    manifests = [
        SnapshotManifest(
            snapshot_id=sid,
            environment="x",
            shepherd_version="0",
            created_at="2026-01-01T00:00:00Z",
            chunks=[],
            chunk_count=0,
            total_size_bytes=0,
            stored_size_bytes=0,
        )
        for sid in snapshot_ids
    ]
    mocker.patch.object(
        sm.remoteMng, "list_snapshots", return_value=(cfg, manifests)
    )


@pytest.mark.compl
def test_completion_pull_offers_remote_envs(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
) -> None:
    """'env pull' suggests the remote's envs (local ones too: they can be
    replaced); flags once one is chosen."""
    sm = _remote_sm(shpd_conf)
    _mock_remote_contents(sm, mocker, ["test-1", "remote-only"], [])

    assert sm.completionMng.get_completions(["env", "pull"]) == [
        "test-1",
        "remote-only",
    ]
    assert sm.completionMng.get_completions(
        ["env", "pull", "remote-only", ""]
    ) == ["--remote", "--snapshot-id", "--replace"]


@pytest.mark.compl
@pytest.mark.parametrize(
    "args",
    [
        ["env", "pull", "e", "--snapshot-id"],
        ["env", "hydrate", "e", "--snapshot-id"],
        ["remote", "drop", "e", "--snapshot-id"],
    ],
)
def test_completion_snapshot_id_values(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
    args: list[str],
) -> None:
    """'--snapshot-id' completes the env's snapshot ids, prefix-filtered."""
    sm = _remote_sm(shpd_conf)
    ids = ["2026-02-01T00:00:00Z-bbbbbb", "2026-01-01T00:00:00Z-aaaaaa"]
    _mock_remote_contents(sm, mocker, ["e"], ids)

    assert sm.completionMng.get_completions(args) == ids
    assert sm.completionMng.get_completions(args + ["2026-01"]) == [ids[1]]
    sm.remoteMng.list_snapshots.assert_called_with("e")  # type: ignore[attr-defined]


@pytest.mark.compl
@pytest.mark.parametrize("verb", ["push", "pull", "hydrate"])
def test_completion_env_remote_option_value(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
    verb: str,
) -> None:
    """'env push|pull|hydrate --remote' completes registered remotes."""
    sm = _remote_sm(shpd_conf)
    assert sm.completionMng.get_completions(["env", verb, "--remote"]) == [
        "ftp-prod",
        "sftp-backup",
    ]
    assert sm.completionMng.get_completions(
        ["env", verb, "--remote", "sf"]
    ) == ["sftp-backup"]


@pytest.mark.compl
@pytest.mark.parametrize(
    "args",
    [
        ["env", "pull", "--snapshot-id"],
        ["env", "hydrate", "--snapshot-id"],
        ["remote", "drop", "--snapshot-id"],
    ],
)
def test_completion_snapshot_id_defaults_to_checked_out_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
    args: list[str],
) -> None:
    """With no env name typed, '--snapshot-id' completes the snapshots of
    the checked-out env, and nothing when no env is checked out."""
    from config import ConfigMng

    sm = _remote_sm(shpd_conf)
    ids = ["2026-01-01T00:00:00Z-aaaaaa"]
    _mock_remote_contents(sm, mocker, ["test-1"], ids)
    active = sm.configMng.get_active_environment()
    assert active is not None

    assert sm.completionMng.get_completions(args) == ids
    sm.remoteMng.list_snapshots.assert_called_with(active.tag)  # type: ignore[attr-defined]

    mocker.patch.object(ConfigMng, "get_active_environment", return_value=None)
    assert sm.completionMng.get_completions(args) == []


@pytest.mark.parametrize("command", ["__complete", "__complete_cached"])
@pytest.mark.parametrize(
    "args", [["env"], ["env", "up", ""], ["svc", "up", ""]]
)
def test_local_completion_does_not_import_remote_or_tls_dependencies(
    tmp_path: Path, args: list[str], command: str
) -> None:
    import json
    import subprocess
    import sys

    values = tmp_path / "values.conf"
    values.write_text(
        read_fixture("completion", "values.conf").replace(
            "${test_path}", str(tmp_path)
        ),
        encoding="utf-8",
    )
    (tmp_path / ".shpd.yaml").write_text(
        read_fixture("completion", "shpd.yaml"), encoding="utf-8"
    )
    src = Path(__file__).resolve().parents[1]
    script = """
import json, runpy, sys
sys.argv = [sys.argv[1], sys.argv[3], *json.loads(sys.argv[2])]
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
for name in ('paramiko', 'requests', 'urllib3', 'cryptography',
             'urllib.request', 'ftplib'):
    if name in sys.modules:
        raise AssertionError(name + ' was imported')
"""
    env = os.environ.copy()
    env.update(
        SHPD_CONF=str(values),
        HOME=str(tmp_path),
        XDG_CACHE_HOME=str(tmp_path / "cache"),
        PYTHONPATH=str(src),
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(src / "shepctl.py"),
            json.dumps(args),
            command,
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_cached_command_writes_normalized_entry(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from completion.completion_cache import cache_directory, encode_key, parse
    from shepctl import cli

    home, conf = shpd_conf
    mocker.patch.dict(os.environ, {"XDG_CACHE_HOME": str(home / "cache")})
    mocker.patch("completion.cached_command.subprocess.Popen")
    live = runner.invoke(cli, ["__complete", "svc", "get", "--output", ""])
    result = runner.invoke(
        cli, ["__complete_cached", "svc", "get", "--output", "j"]
    )
    assert result.exit_code == 0, repr(result.exception)
    assert result.output == live.output
    directory = cache_directory(str(conf))
    key = encode_key(["svc", "get", "--output", ""])
    assert directory is not None and key is not None
    entry = directory / key
    _, candidates = parse(entry.read_text(encoding="utf-8"))
    assert candidates == live.output.splitlines()
    assert entry.stat().st_mode & 0o777 == 0o600
    for path in (directory, directory.parent, directory.parent.parent):
        assert path.stat().st_mode & 0o777 == 0o700


def test_completion_result_tracks_plugin_opt_in(
    shpd_conf: tuple[Path, Path], mocker: MockerFixture
) -> None:
    from plugin import PluginCompletionSpec
    from plugin.runtime import PluginRegistry

    sm = ShepherdMng(load_runtime_plugins=False)
    registry = PluginRegistry()
    sm.completionMng.plugin_registry = registry
    provider = mocker.Mock(return_value=["plugin-value"])
    registry.completion_providers["env"] = [
        PluginCompletionSpec("env", provider)
    ]
    unsafe = sm.completionMng.get_completion_result(
        ["env", "up", ""], cache_only=True
    )
    assert not unsafe.cacheable
    provider.assert_not_called()
    registry.completion_providers["env"] = [
        PluginCompletionSpec("env", provider, cacheable=True)
    ]
    safe = sm.completionMng.get_completion_result(
        ["env", "up", ""], cache_only=True
    )
    assert safe.cacheable
    assert "plugin-value" in safe.candidates


def test_completion_result_skips_remote_in_cache_mode(
    shpd_conf: tuple[Path, Path], mocker: MockerFixture
) -> None:
    sm = _remote_sm(shpd_conf)
    list_envs = mocker.patch.object(sm.remoteMng, "list_envs")
    list_snapshots = mocker.patch.object(sm.remoteMng, "list_snapshots")
    for words in (["env", "pull", ""], ["env", "pull", "--snapshot-id", ""]):
        result = sm.completionMng.get_completion_result(words, cache_only=True)
        assert not result.cacheable, words
    list_envs.assert_not_called()
    list_snapshots.assert_not_called()


def test_cached_command_respects_disable_and_unwritable_location(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from shepctl import cli

    home, _ = shpd_conf
    args = ["svc", "get", "--output", "j"]
    live = runner.invoke(cli, ["__complete", *args])
    blocked = home / "blocked"
    blocked.write_text("x", encoding="utf-8")
    mocker.patch.dict(os.environ, {"XDG_CACHE_HOME": str(blocked)})
    assert (
        runner.invoke(cli, ["__complete_cached", *args]).output == live.output
    )
    mocker.patch.dict(os.environ, {"SHEPCTL_COMPLETION_CACHE": "0"})
    assert (
        runner.invoke(cli, ["__complete_cached", *args]).output == live.output
    )


def test_non_opted_provider_receives_original_partial(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from plugin import PluginCompletionSpec
    from plugin.runtime import PluginRegistry
    from shepctl import cli

    home, conf = shpd_conf
    mocker.patch.dict(os.environ, {"XDG_CACHE_HOME": str(home / "cache")})
    sm = ShepherdMng(load_runtime_plugins=False)
    registry = PluginRegistry()
    provider = mocker.Mock(return_value=["beta"])
    registry.completion_providers["env"] = [
        PluginCompletionSpec("env", provider)
    ]
    sm.completionMng.plugin_registry = registry
    result = runner.invoke(
        cli, ["__complete_cached", "env", "up", "be"], obj=sm
    )
    assert result.exit_code == 0, repr(result.exception)
    assert "beta" in result.output
    provider.assert_called_once_with(["env", "up", "be"])
    from completion.completion_cache import cache_directory, encode_key

    directory = cache_directory(str(conf))
    key = encode_key(["env", "up", ""])
    assert directory is not None and key is not None
    assert not (directory / key).exists()


def test_environment_variable_results_are_never_cached(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from shepctl import cli

    home, _ = shpd_conf
    cache = home / "cache"
    mocker.patch.dict(
        os.environ,
        {"XDG_CACHE_HOME": str(cache), "CACHE_TEST_SECRET": "private-value"},
    )
    config = home / ".shpd.yaml"
    data = yaml.safe_load(read_fixture("completion", "shpd.yaml"))
    data["env_templates"][0]["tag"] = "${CACHE_TEST_SECRET}"
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    result = runner.invoke(cli, ["__complete_cached", "env", "add", ""])
    assert result.exit_code == 0, repr(result.exception)
    assert "private-value" in result.output
    assert not any(
        "private-value" in path.read_text(encoding="utf-8")
        for path in cache.rglob("*")
        if path.is_file()
    )
    assert not list(cache.rglob("3.env.add."))


def test_unused_environment_variables_do_not_prevent_caching(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from shepctl import cli

    home, _ = shpd_conf
    cache = home / "cache"
    mocker.patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)})
    mocker.patch("completion.cached_command.subprocess.Popen")
    data = yaml.safe_load(read_fixture("completion", "shpd.yaml"))
    data["service_templates"][0]["properties"] = {"x": "${NOT_SET_ANYWHERE}"}
    (home / ".shpd.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    result = runner.invoke(cli, ["__complete_cached", "env", "add", ""])
    assert result.exit_code == 0, repr(result.exception)
    assert list(cache.rglob("3.env.add."))


def test_environment_dependent_values_file_disables_caching(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from shepctl import cli

    home, conf = shpd_conf
    cache = home / "cache"
    mocker.patch.dict(
        os.environ, {"XDG_CACHE_HOME": str(cache), "FROM_ENV": "x"}
    )
    with open(conf, "a", encoding="utf-8") as values:
        values.write("\nextra=${FROM_ENV}\n")
    result = runner.invoke(cli, ["__complete_cached", "env", ""])
    assert result.exit_code == 0, repr(result.exception)
    assert "up" in result.output
    assert not any(path.is_file() for path in cache.rglob("*"))


def test_storing_config_refreshes_an_existing_cache(
    shpd_conf: tuple[Path, Path], mocker: MockerFixture
) -> None:
    from completion.cached_command import FILL_VARIABLE, spawn_fill
    from completion.completion_cache import cache_directory
    from config import ConfigMng
    from shepctl import _refresh_completions

    home, conf = shpd_conf
    mocker.patch.dict(os.environ, {"XDG_CACHE_HOME": str(home / "cache")})
    popen = mocker.patch("completion.cached_command.subprocess.Popen")
    sm = ShepherdMng(load_runtime_plugins=False)
    directory = cache_directory(str(conf))
    assert directory is not None

    before = ConfigMng.store_count
    # Any manager counts: plugin commands may hold a different one.
    ConfigMng.store(sm.configMng)
    _refresh_completions(before)
    popen.assert_not_called()  # completion was never used

    directory.mkdir(parents=True)
    _refresh_completions(ConfigMng.store_count)
    popen.assert_not_called()  # nothing was stored

    _refresh_completions(before)
    popen.assert_called_once()
    assert popen.call_args.kwargs["env"][FILL_VARIABLE] == "common"
    assert popen.call_args.kwargs["start_new_session"] is True

    mocker.patch("completion.cached_command.os.geteuid", return_value=0)
    mocker.patch.dict(os.environ, {"SUDO_USER": "someone"})
    spawn_fill(home)
    popen.assert_called_once()


def test_resolved_tags_never_reach_cache_files(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from completion.cached_command import FILL_VARIABLE
    from shepctl import cli

    home, _ = shpd_conf
    cache = home / "cache"
    mocker.patch.dict(
        os.environ,
        {
            "XDG_CACHE_HOME": str(cache),
            "TAG_SECRET": "private-value",
            FILL_VARIABLE: "common",
        },
    )
    alarm = mocker.patch("completion.cached_command.signal.alarm")
    data = yaml.safe_load(read_fixture("completion", "shpd.yaml"))
    data["envs"][0]["tag"] = "${TAG_SECRET}"
    (home / ".shpd.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    time.sleep(0.1)  # entries must be newer than the files just written
    result = runner.invoke(cli, ["__complete_cached", ""])
    assert result.exit_code == 0, repr(result.exception)
    assert result.output == ""
    alarm.assert_called_once()  # the process cannot outlive its limit
    files = [path for path in cache.rglob("*") if path.is_file()]
    for path in files:
        assert "private-value" not in path.read_text(encoding="utf-8")


def test_exiting_provider_does_not_stop_a_fill(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from completion.cached_command import FILL_VARIABLE
    from completion.completion import CompletionMng
    from completion.completion_cache import cache_directory
    from shepctl import cli

    home, conf = shpd_conf
    mocker.patch.dict(
        os.environ,
        {"XDG_CACHE_HOME": str(home / "cache"), FILL_VARIABLE: "common"},
    )
    mocker.patch("completion.cached_command.signal.alarm")
    answer = CompletionMng.get_completion_result

    def exit_for_env(
        self: CompletionMng, args: list[str], *, cache_only: bool = False
    ) -> Any:
        if args[0] == "env":
            sys.exit(1)
        return answer(self, args, cache_only=cache_only)

    mocker.patch.object(CompletionMng, "get_completion_result", exit_for_env)
    directory = cache_directory(str(conf))
    assert directory is not None
    runner.invoke(cli, ["__complete_cached", ""])  # creates the workspace
    time.sleep(0.1)  # entries must be newer than the files just written
    assert runner.invoke(cli, ["__complete_cached", ""]).exit_code == 0
    assert (directory / "filled").exists()
    assert (directory / "2.svc.").exists()
    assert not (directory / "2.env.").exists()


def test_only_one_fill_runs_at_a_time(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    import fcntl

    from completion.cached_command import FILL_VARIABLE
    from completion.completion_cache import cache_directory
    from shepctl import cli

    home, conf = shpd_conf
    mocker.patch.dict(
        os.environ,
        {"XDG_CACHE_HOME": str(home / "cache"), FILL_VARIABLE: "common"},
    )
    mocker.patch("completion.cached_command.signal.alarm")
    directory = cache_directory(str(conf))
    assert directory is not None
    directory.mkdir(parents=True)
    with open(directory / ".lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        runner.invoke(cli, ["__complete_cached", ""])
        assert not (directory / "filled").exists()
    time.sleep(0.1)  # entries must be newer than the files just written
    runner.invoke(cli, ["__complete_cached", ""])
    assert (directory / "filled").exists()


def test_prefill_core_entries_match_live_completions(
    shpd_conf: tuple[Path, Path], tmp_path: Path, mocker: MockerFixture
) -> None:
    import subprocess
    import sys

    from completion.completion_cache import (
        cache_directory,
        encode_key,
        read_entry,
    )

    home, conf = shpd_conf
    cache = tmp_path / "isolated-cache"
    mocker.patch.dict(
        os.environ, {"XDG_CACHE_HOME": str(cache), "HOME": str(home)}
    )
    sm = ShepherdMng(load_runtime_plugins=False)
    directory = cache_directory(str(conf))
    assert directory is not None
    last_key = "filled"
    time.sleep(0.2)
    source = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable,
            str(source / "shepctl.py"),
            "__complete_cached",
            "env",
            "up",
            "",
        ],
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    deadline = time.monotonic() + 4
    while not (directory / last_key).exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert (directory / last_key).exists()
    for scope, verbs in sm.completionMng.CORE_SCOPE_VERBS.items():
        for verb in verbs:
            for partial in ("", "-"):
                args = [scope, verb, partial]
                key = encode_key(args)
                assert key is not None
                expected = sm.completionMng.get_completion_result(
                    args, cache_only=True
                )
                cached = read_entry(directory / key)
                if expected.cacheable:
                    assert cached == expected.candidates, args
                else:
                    assert cached is None, args


def test_opted_plugin_result_is_written(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from completion.completion_cache import cache_directory, encode_key, parse
    from plugin import PluginCompletionSpec
    from plugin.runtime import PluginRegistry
    from shepctl import cli

    home, conf = shpd_conf
    mocker.patch.dict(os.environ, {"XDG_CACHE_HOME": str(home / "cache")})
    mocker.patch("completion.cached_command.subprocess.Popen")
    sm = ShepherdMng(load_runtime_plugins=False)
    registry = PluginRegistry()
    provider = mocker.Mock(return_value=["opted-value"])
    registry.completion_providers["env"] = [
        PluginCompletionSpec("env", provider, cacheable=True)
    ]
    sm.completionMng.plugin_registry = registry
    result = runner.invoke(
        cli, ["__complete_cached", "env", "up", "opt"], obj=sm
    )
    assert result.exit_code == 0, repr(result.exception)
    assert "opted-value" in result.output
    provider.assert_called_once_with(["env", "up", ""])
    directory = cache_directory(str(conf))
    key = encode_key(["env", "up", ""])
    assert directory is not None and key is not None
    _, candidates = parse((directory / key).read_text(encoding="utf-8"))
    assert "opted-value" in candidates


def test_runtime_retains_completion_cache_flag(
    shpd_conf: tuple[Path, Path],
) -> None:
    from plugin import PluginCompletionSpec, PluginRuntimeMng

    sm = ShepherdMng(load_runtime_plugins=False)
    runtime = PluginRuntimeMng(sm.configMng)
    spec = PluginCompletionSpec("env", lambda _: ["answer"], cacheable=True)
    runtime._register_completion_providers("example", [spec])
    assert runtime.registry.completion_providers["env"][0].cacheable is True


def test_remote_cached_command_uses_live_answer_without_entry(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from completion.completion_cache import cache_directory, encode_key
    from shepctl import cli

    home, conf = shpd_conf
    mocker.patch.dict(os.environ, {"XDG_CACHE_HOME": str(home / "cache")})
    sm = _remote_sm(shpd_conf)
    _mock_remote_contents(sm, mocker, ["remote-one", "elsewhere"], [])
    mocker.patch(
        "completion.remote_lookup.RemoteLookup.get",
        return_value=["remote-one", "elsewhere"],
    )
    result = runner.invoke(
        cli, ["__complete_cached", "env", "pull", "remote"], obj=sm
    )
    assert result.exit_code == 0, repr(result.exception)
    live = runner.invoke(cli, ["__complete", "env", "pull", "remote"], obj=sm)
    assert result.output == live.output
    assert "remote-one" in result.output
    directory = cache_directory(str(conf))
    key = encode_key(["env", "pull", ""])
    assert directory is not None and key is not None
    assert not (directory / key).exists()


def test_background_refresh_supplies_remote_names(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    """The prompt shows what the separate refresh process stored."""
    from completion.cached_command import FILL_VARIABLE
    from shepctl import cli

    home, _ = shpd_conf
    mocker.patch.dict(os.environ, {"XDG_CACHE_HOME": str(home / "cache")})
    popen = mocker.patch("completion.cached_command.subprocess.Popen")
    mocker.patch("completion.cached_command.signal.alarm")
    # Ask in this process, where the remote's contents are mocked.
    mocker.patch(
        "completion.remote_lookup._call_in_child",
        side_effect=lambda function, _seconds: function(),
    )
    sm = _remote_sm(shpd_conf)
    _mock_remote_contents(sm, mocker, ["one", "two"], ["2026:1", "2025:1"])
    mocker.patch.object(
        sm.configMng,
        "get_default_remote",
        return_value=sm.remoteMng.list_envs(remote_name=None)[0],
    )

    def run(*args: str, fill: str = "") -> list[str]:
        mocker.patch.dict(os.environ, {FILL_VARIABLE: fill})
        result = runner.invoke(cli, ["__complete_cached", "--", *args], obj=sm)
        assert result.exit_code == 0, repr(result.exception)
        return result.output.splitlines()

    assert run("envs", fill="remote") == []
    assert run("snapshots", "one", fill="remote") == []
    popen.reset_mock()
    assert run("env", "pull", "") == ["one", "two"]
    ids = run("env", "pull", "one", "--snapshot-id", "2026")
    assert ids == ["2026:1"]
    for call in popen.call_args_list:
        assert call.kwargs["env"][FILL_VARIABLE] != "remote"


@pytest.mark.parametrize("problem", ["relative path", "linked plugin"])
def test_untrackable_workspace_is_answered_live(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
) -> None:
    from shepctl import cli

    home, conf = shpd_conf
    mocker.patch.dict(os.environ, {"XDG_CACHE_HOME": str(home / "cache")})
    mocker.patch("completion.cached_command.subprocess.Popen")
    monkeypatch.chdir(home)
    if problem == "relative path":
        conf.write_text(conf.read_text().replace(str(home), "."))
    else:
        (home / "source").mkdir()
        (home / "plugins").mkdir()
        (home / "plugins" / "linked").symlink_to(home / "source")
    result = runner.invoke(cli, ["__complete_cached", "--", "svc", ""])
    assert result.exit_code == 0, repr(result.exception)
    assert "logs" in result.output.splitlines()
    assert not list((home / "cache").rglob("2.svc.*"))


def test_fill_skips_names_too_long_for_a_file(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from completion.cached_command import FILL_VARIABLE
    from completion.completion_cache import cache_directory
    from shepctl import cli

    home, conf = shpd_conf
    mocker.patch.dict(
        os.environ,
        {"XDG_CACHE_HOME": str(home / "cache"), FILL_VARIABLE: "common"},
    )
    mocker.patch("completion.cached_command.signal.alarm")
    mocker.patch(
        "completion.cached_command.common_requests",
        return_value=[["x" * 300, ""], ["svc", ""]],
    )
    directory = cache_directory(str(conf))
    assert directory is not None
    runner.invoke(cli, ["__complete_cached", ""])  # creates the workspace
    time.sleep(0.1)  # entries must be newer than the files just written
    runner.invoke(cli, ["__complete_cached", ""])
    assert (directory / "2.svc.").exists()
    assert (directory / "filled").exists()


def test_fill_does_not_follow_a_linked_lock(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
) -> None:
    from completion.cached_command import FILL_VARIABLE
    from completion.completion_cache import cache_directory
    from shepctl import cli

    home, conf = shpd_conf
    mocker.patch.dict(
        os.environ,
        {"XDG_CACHE_HOME": str(home / "cache"), FILL_VARIABLE: "common"},
    )
    mocker.patch("completion.cached_command.signal.alarm")
    directory = cache_directory(str(conf))
    assert directory is not None
    directory.mkdir(parents=True)
    (directory / ".lock").symlink_to(home / "victim")
    result = runner.invoke(cli, ["__complete_cached", ""])
    assert result.exit_code == 0, repr(result.exception)
    assert not (home / "victim").exists()
    assert not (directory / "filled").exists()


def test_one_file_build_starts_fills_with_itself(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    from completion.cached_command import spawn_fill

    mocker.patch(
        "completion.cached_command.cache_directory", lambda _: tmp_path
    )
    mocker.patch.object(sys, "frozen", True, create=True)
    popen = mocker.patch(
        "completion.cached_command.subprocess.Popen",
        side_effect=OSError("cannot start"),  # must not reach the user
    )
    spawn_fill(tmp_path)
    command = popen.call_args.args[0]
    assert command == [sys.executable, "__complete_cached", "--", ""]
    env = popen.call_args.kwargs["env"]
    assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
