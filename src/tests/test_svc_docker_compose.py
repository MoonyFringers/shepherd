# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner
from pytest_mock import MockerFixture
from test_util import add_container_field_defaults, read_fixture

from shepctl import ShepherdMng, cli
from util import Util

svc_env_running_ps_output = (
    '{"Service":"container-1-test-test-1","State":"running"}\n'
    '{"Service":"container-1-test-1-test-1","State":"running"}\n'
    '{"Service":"container-2-test-1-test-1","State":"running"}\n'
    '{"Service":"container-1-test-2-test-1","State":"running"}\n'
    '{"Service":"container-1-test-3-test-1","State":"running"}\n'
    '{"Service":"container-1-test-4-test-1","State":"running"}\n'
)


def normalize_expected_bind_paths(content: str) -> str:
    return content.replace(
        "/home/test/.ssh:/home/test/.ssh",
        Util.translate_volume_binding("/home/test/.ssh:/home/test/.ssh"),
    )


def mock_subprocess_with_running_ps(mocker: MockerFixture):
    def fake_run(
        *args: object, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        cmd = args[0] if args and isinstance(args[0], list) else []
        if "ps" in cmd:
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout=svc_env_running_ps_output,
                stderr="",
            )
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        )

    return mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        side_effect=fake_run,
    )


@pytest.fixture
def shpd_conf(tmp_path: Path, mocker: MockerFixture) -> tuple[Path, Path]:
    """Fixture to create a temporary home directory and .shpd.conf file."""
    temp_home = tmp_path / "home"
    temp_home.mkdir()

    config_file = temp_home / ".shpd.conf"
    values = read_fixture("svc_docker", "values.conf")
    config_file.write_text(values.replace("${test_path}", str(temp_home)))

    envs = temp_home / "envs"
    envs.mkdir()
    (envs / "test-1" / "build").mkdir(parents=True)
    (envs / "test-1" / "build" / "Dockerfile").write_text("FROM alpine:latest")

    os.environ["SHPD_CONF"] = str(config_file)
    return temp_home, config_file


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.mark.docker
def test_svc_render_default_compose_service(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["svc", "get", "test", "-oyaml"])
    assert result.exit_code == 0

    expected = (
        "template: default\n"
        "factory: docker\n"
        "tag: test\n"
        "start: null\n"
        "containers:\n"
        "  - image: test-image:latest\n"
        "    tag: container-1\n"
        "    workdir: /test\n"
        "    container_name: null\n"
        "    hostname: null\n"
        "    volumes:\n"
        "      - /home/test/.ssh:/home/test/.ssh\n"
        "      - /etc/ssh:/etc/ssh\n"
        "    environment:\n"
        "     - POSTGRES_PASSWORD=psw\n"
        "     - POSTGRES_USER=sys\n"
        "     - POSTGRES_DB=docker\n"
        "    ports:\n"
        "      - 80:80\n"
        "      - 443:443\n"
        "      - 8080:8080\n"
        "    networks:\n"
        "      - default\n"
        "    extra_hosts:\n"
        "      - host.docker.internal:host-gateway\n"
        "    inits: null\n"
        "    healthcheck: null\n"
        "    build:\n"
        "      context_path: '#{cfg.envs_path}/#{env.tag}/build'\n"
        "      dockerfile_path: '#{cnt.build.context_path}/Dockerfile'\n"
        "service_class: null\n"
        "labels:\n"
        "- com.example.label1=value1\n"
        "- com.example.label2=value2\n"
        "properties: {}\n"
        "upstreams: []\n"
        "status:\n"
        "  active: true\n"
        "  rendered_config: null\n\n"
    )

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    expected_obj = yaml.safe_load(expected)
    add_container_field_defaults(expected_obj)
    y2: str = yaml.dump(expected_obj, sort_keys=True)
    assert y1 == y2


@pytest.mark.docker
def test_svc_render_default_compose_service_resolved(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["svc", "get", "test", "-oyaml", "-r"])
    assert result.exit_code == 0

    expected = (
        "template: default\n"
        "factory: docker\n"
        "tag: test\n"
        "start: null\n"
        "service_class: null\n"
        "containers:\n"
        "  - image: test-image:latest\n"
        "    tag: container-1\n"
        "    workdir: /test\n"
        "    container_name: null\n"
        "    hostname: null\n"
        "    volumes:\n"
        "      - /home/test/.ssh:/home/test/.ssh\n"
        "      - /etc/ssh:/etc/ssh\n"
        "    environment:\n"
        "     - POSTGRES_PASSWORD=psw\n"
        "     - POSTGRES_USER=sys\n"
        "     - POSTGRES_DB=docker\n"
        "    ports:\n"
        "      - 80:80\n"
        "      - 443:443\n"
        "      - 8080:8080\n"
        "    networks:\n"
        "      - default\n"
        "    extra_hosts:\n"
        "      - host.docker.internal:host-gateway\n"
        "    inits: null\n"
        "    healthcheck: null\n"
        "    build:\n"
        f"     context_path: {str(shpd_path)}/envs/test-1/build\n"
        f"     dockerfile_path: {str(shpd_path)}/envs/test-1/build/Dockerfile\n"
        "labels:\n"
        "- com.example.label1=value1\n"
        "- com.example.label2=value2\n"
        "properties: {}\n"
        "upstreams: []\n"
        "status:\n"
        "  active: true\n"
        "  rendered_config: null\n\n"
    )

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    expected_obj = yaml.safe_load(expected)
    add_container_field_defaults(expected_obj)
    y2: str = yaml.dump(expected_obj, sort_keys=True)
    assert y1 == y2


@pytest.mark.docker
def test_svc_target_as_json_equals_yaml(
    shpd_conf: tuple[Path, Path], runner: CliRunner
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    (shpd_path / ".shpd.yaml").write_text(
        read_fixture("svc_docker", "shpd.yaml")
    )

    as_yaml = runner.invoke(cli, ["svc", "get", "test", "-oyaml", "-t"])
    as_json = runner.invoke(cli, ["svc", "get", "test", "-ojson", "-t"])
    assert as_json.exit_code == 0
    assert json.loads(as_json.output) == yaml.safe_load(as_yaml.output)


@pytest.mark.docker
def test_svc_render_target_compose_service(
    shpd_conf: tuple[Path, Path], runner: CliRunner, mocker: MockerFixture
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["svc", "get", "test", "-oyaml", "-t"])
    assert result.exit_code == 0

    expected = (
        "services:\n"
        "   container-1-test-test-1:\n"
        "     image: test-image:latest\n"
        "     hostname: container-1-test-test-1\n"
        "     working_dir: /test\n"
        "     container_name: container-1-test-test-1\n"
        "     labels:\n"
        "     - com.example.label1=value1\n"
        "     - com.example.label2=value2\n"
        "     environment:\n"
        "     - POSTGRES_PASSWORD=psw\n"
        "     - POSTGRES_USER=sys\n"
        "     - POSTGRES_DB=docker\n"
        "     volumes:\n"
        "     - /home/test/.ssh:/home/test/.ssh\n"
        "     - /etc/ssh:/etc/ssh\n"
        "     ports:\n"
        "     - 80:80\n"
        "     - 443:443\n"
        "     - 8080:8080\n"
        "     extra_hosts:\n"
        "     - host.docker.internal:host-gateway\n"
        "     networks:\n"
        "     - default\n\n"
    )

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    y2: str = yaml.dump(
        yaml.safe_load(normalize_expected_bind_paths(expected)),
        sort_keys=True,
    )
    assert y1 == y2


@pytest.mark.docker
def test_start_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "up", "-d", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "up", "test"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_start_svc_cnt_2(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "up", "-d", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "up", "test-1", "container-2"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_stop_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "stop", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "halt", "test"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_stop_svc_cnt_2(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "stop", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "halt", "test-1", "container-2"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_reload_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "restart", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "reload", "test"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_reload_svc_cnt_2(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "restart", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "reload", "test-1", "container-2"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_logs_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "logs", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "logs", "test"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_logs_svc_cnt_2(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "logs", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "logs", "test-1", "container-2"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_logs_svc_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "logs", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(
        cli,
        ["svc", "logs", "test", "--follow", "--tail", "50", "--since", "10m"],
    )
    assert result.exit_code == 0
    mock_subproc.assert_called_once()
    logs_cmd = mock_subproc.call_args.args[0]
    assert "--follow" in logs_cmd
    assert "--tail" in logs_cmd
    assert "50" in logs_cmd
    assert "--since" in logs_cmd
    assert "10m" in logs_cmd


@pytest.mark.docker
def test_shell_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "shell", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "shell", "test"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_shell_svc_cnt_2(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "shell", "test-test-1"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "shell", "test-1", "container-2"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_exec_svc_captures_output(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    """The scriptable counterpart to `shell_svc` -- disables `-T` pseudo-tty
    allocation and returns an ExecResult instead of streaming to the
    terminal, so plugin code can inspect stdout/stderr/exit code."""
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subprocess_with_running_ps(mocker)
    result = runner.invoke(cli, ["env", "up"])
    assert result.exit_code == 0

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "exec", "-T", "test-test-1", "id"],
            returncode=0,
            stdout="uid=0(root)\n",
            stderr="",
        ),
    )

    sm = ShepherdMng()
    envCfg = sm.configMng.get_environment("test-1")
    assert envCfg

    exec_result = sm.serviceMng.exec_svc(envCfg, "test", ["id"])

    assert exec_result is not None
    assert exec_result.stdout == "uid=0(root)\n"
    assert exec_result.stderr == ""
    assert exec_result.returncode == 0
    mock_subproc.assert_called_once()
    exec_cmd = mock_subproc.call_args.args[0]
    assert "-T" in exec_cmd
    assert "id" in exec_cmd


@pytest.mark.docker
def test_exec_svc_unknown_service_returns_none(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subprocess_with_running_ps(mocker)
    result = runner.invoke(cli, ["env", "up"])
    assert result.exit_code == 0

    sm = ShepherdMng()
    envCfg = sm.configMng.get_environment("test-1")
    assert envCfg

    assert sm.serviceMng.exec_svc(envCfg, "does-not-exist", ["id"]) is None


@pytest.mark.docker
def test_build_svc(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "build", "test-test-1"],
            returncode=0,
            stdout="mocked docker build output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "build", "test"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_build_svc_cnt_2(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "build", "test-test-1"],
            returncode=0,
            stdout="mocked docker build output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "build", "test-1", "container-2"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_build_svc_missing_build(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "build", "test-1-test-1"],
            returncode=0,
            stdout="mocked docker build output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "build", "test-1"])
    assert result.exit_code == 1
    mock_subproc.assert_not_called()


@pytest.mark.docker
def test_build_svc_missing_build_dockerfile(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "build", "test-2-test-1"],
            returncode=0,
            stdout="mocked docker build output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "build", "test-2"])
    assert result.exit_code == 1
    mock_subproc.assert_not_called()


@pytest.mark.docker
def test_build_svc_missing_build_context_path(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "build", "test-3-test-1"],
            returncode=0,
            stdout="mocked docker build output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "build", "test-3"])
    assert result.exit_code == 1
    mock_subproc.assert_not_called()


@pytest.mark.docker
def test_build_svc_dockerfile_does_not_exist(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("svc_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "build", "test-4-test-1"],
            returncode=0,
            stdout="mocked docker build output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["svc", "build", "test-4"])
    assert result.exit_code == 1
    mock_subproc.assert_not_called()


@pytest.mark.docker
def test_build_container_passes_build_args(
    tmp_path: Path,
    mocker: MockerFixture,
):
    """`BuildCfg.args` ("KEY=VALUE" entries) are passed through to
    `docker build` as `--build-arg`."""
    from config import ContainerCfg
    from config.config import BuildCfg
    from docker.docker_compose_util import build_container

    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("FROM scratch\n")

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "build"],
            returncode=0,
            stdout="",
            stderr="",
        ),
    )

    container = ContainerCfg(
        tag="c",
        image="test-image:latest",
        build=BuildCfg(
            context_path=str(tmp_path),
            dockerfile_path=str(dockerfile),
            args=["UID=1000", "GID=1000"],
        ),
    )

    build_container(container, verbose=False)

    mock_subproc.assert_called_once()
    cmd = mock_subproc.call_args.args[0]
    assert "--build-arg" in cmd
    uid_index = cmd.index("--build-arg")
    assert cmd[uid_index + 1] == "UID=1000"
    assert "GID=1000" in cmd


@pytest.mark.docker
def test_build_container_passes_ssh_with_buildkit(
    tmp_path: Path,
    mocker: MockerFixture,
):
    """`BuildCfg.ssh` entries become `docker build --ssh` flags, with
    BuildKit forced on (the flag is BuildKit-only)."""
    from config import ContainerCfg
    from config.config import BuildCfg
    from docker.docker_compose_util import build_container

    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("FROM scratch\n")

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "build"],
            returncode=0,
            stdout="",
            stderr="",
        ),
    )

    container = ContainerCfg(
        tag="c",
        image="test-image:latest",
        build=BuildCfg(
            context_path=str(tmp_path),
            dockerfile_path=str(dockerfile),
            ssh=["default"],
        ),
    )

    build_container(container, verbose=False)

    cmd = mock_subproc.call_args.args[0]
    assert cmd[cmd.index("--ssh") + 1] == "default"
    assert mock_subproc.call_args.kwargs["env"]["DOCKER_BUILDKIT"] == "1"


@pytest.mark.docker
def test_build_container_without_ssh_keeps_default_env(
    tmp_path: Path,
    mocker: MockerFixture,
):
    from config import ContainerCfg
    from config.config import BuildCfg
    from docker.docker_compose_util import build_container

    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("FROM scratch\n")

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "build"],
            returncode=0,
            stdout="",
            stderr="",
        ),
    )

    container = ContainerCfg(
        tag="c",
        image="test-image:latest",
        build=BuildCfg(
            context_path=str(tmp_path),
            dockerfile_path=str(dockerfile),
        ),
    )

    build_container(container, verbose=False)

    cmd = mock_subproc.call_args.args[0]
    assert "--ssh" not in cmd
    assert mock_subproc.call_args.kwargs["env"] is None
