# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from click.testing import CliRunner
from pytest_mock import MockerFixture
from test_util import add_container_field_defaults, read_fixture

from config.config import (
    ContainerCfg,
    EnvironmentCfg,
    IngressCfg,
    ProbeCfg,
    ServiceCfg,
)
from docker.docker_compose_env import DockerComposeEnv, _PullProgressTracker
from environment.environment import (
    PROBE_CA_CERT_MOUNT_PATH,
    NonRecoverableStartError,
    ProbeRunResult,
    PullImageProgress,
)
from shepctl import ShepherdMng, cli
from util import Util
from util.constants import Constants

docker_compose_ps_output = """
{"Command":"\\\"docker-entrypoint.s…\\\"","CreatedAt":"2025-09-08 12:22:01 +0200 CEST","ExitCode":0,"Health":"","ID":"cc1200024a2a","Image":"postgres:14","Labels":"com.docker.compose.oneoff=False","LocalVolumes":"1","Mounts":"beppe_postgres","Name":"db-instance","Names":"db-instance","Networks":"beppe_beppe","Ports":"0.0.0.0:5432-\u003e5432/tcp, [::]:5432-\u003e5432/tcp","Project":"beppe","Publishers":[{"URL":"0.0.0.0","TargetPort":5432,"PublishedPort":5432,"Protocol":"tcp"},{"URL":"::","TargetPort":5432,"PublishedPort":5432,"Protocol":"tcp"}],"RunningFor":"About a minute ago","Service":"test-1-test-1","Size":"0B","State":"running","Status":"Up About a minute"}
{"Command":"\"docker-entrypoint.s…\"","Status":"Wrong JSON"}
"""

test_env_running_ps_output = (
    '{"Service":"container-1-test-1-test-1","State":"running"}\n'
    '{"Service":"container-1-test-2-test-1","State":"running"}\n'
)


def normalize_expected_bind_paths(content: str) -> str:
    return content.replace(
        "/home/test/.ssh:/home/test/.ssh",
        Util.translate_volume_binding("/home/test/.ssh:/home/test/.ssh"),
    )


def mock_subprocess_with_running_ps(mocker: MockerFixture):
    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmd = args[0] if args else []
        if "ps" in cmd:
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout=test_env_running_ps_output,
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


def mock_subprocess_running_ps_and(
    mocker: MockerFixture, action_stdout: str
) -> MagicMock:
    """Patch subprocess so that ``ps`` returns running-service JSON and all
    other commands return *action_stdout*.

    Used when a second CLI action is invoked after ``env up``:
    :func:`is_running` calls ``docker compose ps`` under the hood, so the mock
    must handle both the ps probe and the action's own subprocess call.
    """

    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmd = args[0] if args else []
        if "ps" in cmd:
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout=test_env_running_ps_output,
                stderr="",
            )
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=action_stdout,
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
    values = read_fixture("env_docker", "values.conf")
    config_file.write_text(values.replace("${test_path}", str(temp_home)))

    os.environ["SHPD_CONF"] = str(config_file)
    return temp_home, config_file


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.mark.docker
def test_env_render_compose_env_ext_net(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["env", "get", "test-1", "-oyaml"])
    assert result.exit_code == 0

    expected = """
template: default
factory: docker-compose
tag: test-1
services:
- template: default
  factory: docker
  tag: test-1
  service_class: null
  upstreams: []
  start: null
  containers:
  - image: busybox:stable-glibc
    build: null
    tag: container-1
    container_name: null
    hostname: null
    workdir: /test
    volumes:
    - /home/test/.ssh:/home/test/.ssh
    - /etc/ssh:/etc/ssh
    environment: []
    ports:
    - 80:80
    - 443:443
    - 8080:8080
    networks:
    - default
    extra_hosts:
    - host.docker.internal:host-gateway
    inits: null
    healthcheck: null
  labels:
  - com.example.label1=value1
  - com.example.label2=value2
  - domain=sslip.io
  properties: {}
  status:
    active: true
    rendered_config: null
- template: default
  factory: docker
  tag: test-2
  service_class: null
  upstreams: []
  start: null
  containers:
  - image: busybox:stable-glibc
    tag: container-1
    build: null
    container_name: null
    hostname: null
    workdir: /test
    volumes:
    - /home/test/.ssh:/home/test/.ssh
    - /etc/ssh:/etc/ssh
    environment: []
    ports:
    - 80:80
    - 443:443
    - 8080:8080
    networks:
    - default
    extra_hosts:
    - host.docker.internal:host-gateway
    inits: null
    healthcheck: null
  labels:
  - com.example.label1=value1
  - com.example.label2=value2
  properties: {}
  status:
    active: true
    rendered_config: null
probes:
  - tag: db-ready
    container:
      tag: db-ready
      image: postgres:17-3.5
      hostname: null
      container_name: null
      workdir: null
      volumes: []
      environment: []
      ports: []
      networks:
        - "#{env.tag}"
      extra_hosts: []
      inits: null
      healthcheck: null
      build: null
    script: sh -c 'pg_isready -h db -p 5432 -U sys -d docker'
    script_path: null
  - tag: db-live
    container:
      tag: db-live
      image: postgres:17-3.5
      hostname: null
      container_name: null
      workdir: null
      volumes: []
      environment: []
      ports: []
      networks:
        - "#{env.tag}"
      extra_hosts: []
      inits: null
      healthcheck: null
      build: null
    script: sh -c 'pg_isready -h db -p 5432 -U docker -d docker'
    script_path: null
networks:
- tag: default
  name: envnet
  external: true
  driver: null
  attachable: null
  enable_ipv6: null
  driver_opts: null
  ipam: null
volumes:
- tag: app_data_ext
  external: true
  name: nfs-1
  driver: null
  driver_opts: null
  labels: null
status:
  active: true
  rendered_config: null
"""

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    expected_obj = yaml.safe_load(expected)
    expected_obj.setdefault("ready", None)
    expected_obj.setdefault("startup_report", None)
    expected_obj.setdefault("tracking_remote", None)
    expected_obj.setdefault("dehydrated", None)
    expected_obj.setdefault("config", None)
    expected_obj.setdefault("ingress", None)
    add_container_field_defaults(expected_obj)
    y2: str = yaml.dump(expected_obj, sort_keys=True)
    assert y1 == y2


@pytest.mark.docker
def test_env_render_compose_env_resolved(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["env", "get", "test-1", "-oyaml", "-r"])
    assert result.exit_code == 0

    expected = """
template: default
factory: docker-compose
tag: test-1
services:
- template: default
  factory: docker
  tag: test-1
  service_class: null
  upstreams: []
  start: null
  containers:
  - image: busybox:stable-glibc
    tag: container-1
    container_name: null
    build: null
    hostname: null
    workdir: /test
    volumes:
    - /home/test/.ssh:/home/test/.ssh
    - /etc/ssh:/etc/ssh
    environment: []
    ports:
    - 80:80
    - 443:443
    - 8080:8080
    networks:
    - default
    extra_hosts:
    - host.docker.internal:host-gateway
    inits: null
    healthcheck: null
  labels:
  - com.example.label1=value1
  - com.example.label2=value2
  - domain=sslip.io
  properties: {}
  status:
    active: true
    rendered_config: null
- template: default
  factory: docker
  tag: test-2
  service_class: null
  upstreams: []
  start: null
  containers:
  - image: busybox:stable-glibc
    build: null
    tag: container-1
    container_name: null
    hostname: null
    workdir: /test
    volumes:
    - /home/test/.ssh:/home/test/.ssh
    - /etc/ssh:/etc/ssh
    environment: []
    ports:
    - 80:80
    - 443:443
    - 8080:8080
    networks:
    - default
    extra_hosts:
    - host.docker.internal:host-gateway
    inits: null
    healthcheck: null
  labels:
  - com.example.label1=value1
  - com.example.label2=value2
  properties: {}
  status:
    active: true
    rendered_config: null
probes:
  - tag: db-ready
    container:
      tag: db-ready
      image: postgres:17-3.5
      hostname: null
      container_name: null
      workdir: null
      volumes: []
      environment: []
      ports: []
      networks:
        - test-1
      extra_hosts: []
      inits: null
      healthcheck: null
      build: null
    script: sh -c 'pg_isready -h db -p 5432 -U sys -d docker'
    script_path: null
  - tag: db-live
    container:
      tag: db-live
      image: postgres:17-3.5
      hostname: null
      container_name: null
      workdir: null
      volumes: []
      environment: []
      ports: []
      networks:
        - test-1
      extra_hosts: []
      inits: null
      healthcheck: null
      build: null
    script: sh -c 'pg_isready -h db -p 5432 -U docker -d docker'
    script_path: null
networks:
- tag: default
  name: envnet
  external: true
  driver: null
  attachable: null
  enable_ipv6: null
  driver_opts: null
  ipam: null
volumes:
- tag: app_data_ext
  external: true
  name: nfs-1
  driver: null
  driver_opts: null
  labels: null
status:
  active: true
  rendered_config: null
"""

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    expected_obj = yaml.safe_load(expected)
    expected_obj.setdefault("ready", None)
    expected_obj.setdefault("startup_report", None)
    expected_obj.setdefault("tracking_remote", None)
    expected_obj.setdefault("dehydrated", None)
    expected_obj.setdefault("config", None)
    expected_obj.setdefault("ingress", None)
    add_container_field_defaults(expected_obj)
    y2: str = yaml.dump(expected_obj, sort_keys=True)
    assert y1 == y2


@pytest.mark.docker
def test_env_render_target_compose_env_ext_net(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["env", "get", "test-1", "-oyaml", "-t"])
    assert result.exit_code == 0

    expected = (
        "name: test-1\n"
        "services:\n"
        "  container-1-test-1-test-1:\n"
        "    image: busybox:stable-glibc\n"
        "    hostname: container-1-test-1-test-1\n"
        "    container_name: container-1-test-1-test-1\n"
        "    working_dir: /test\n"
        "    labels:\n"
        "    - com.example.label1=value1\n"
        "    - com.example.label2=value2\n"
        "    - domain=sslip.io\n"
        "    volumes:\n"
        "    - /home/test/.ssh:/home/test/.ssh\n"
        "    - /etc/ssh:/etc/ssh\n"
        "    ports:\n"
        "    - 80:80\n"
        "    - 443:443\n"
        "    - 8080:8080\n"
        "    extra_hosts:\n"
        "    - host.docker.internal:host-gateway\n"
        "    networks:\n"
        "    - default\n"
        "  container-1-test-2-test-1:\n"
        "    image: busybox:stable-glibc\n"
        "    hostname: container-1-test-2-test-1\n"
        "    container_name: container-1-test-2-test-1\n"
        "    working_dir: /test\n"
        "    labels:\n"
        "    - com.example.label1=value1\n"
        "    - com.example.label2=value2\n"
        "    volumes:\n"
        "    - /home/test/.ssh:/home/test/.ssh\n"
        "    - /etc/ssh:/etc/ssh\n"
        "    ports:\n"
        "    - 80:80\n"
        "    - 443:443\n"
        "    - 8080:8080\n"
        "    extra_hosts:\n"
        "    - host.docker.internal:host-gateway\n"
        "    networks:\n"
        "    - default\n"
        "networks:\n"
        "  default:\n"
        "    name: envnet\n"
        "    external: true\n"
        "volumes:\n"
        "  app_data_ext:\n"
        "    name: nfs-1\n"
        "    external: true\n\n"
    )

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    y2: str = yaml.dump(
        yaml.safe_load(normalize_expected_bind_paths(expected)),
        sort_keys=True,
    )
    assert y1 == y2


@pytest.mark.docker
def test_env_target_as_json_equals_yaml(
    shpd_conf: tuple[Path, Path], runner: CliRunner
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    (shpd_path / ".shpd.yaml").write_text(
        read_fixture("env_docker", "shpd.yaml")
    )

    as_yaml = runner.invoke(cli, ["env", "get", "test-1", "-oyaml", "-t"])
    as_json = runner.invoke(cli, ["env", "get", "test-1", "-ojson", "-t"])
    assert as_json.exit_code == 0
    assert json.loads(as_json.output) == yaml.safe_load(as_yaml.output)


@pytest.mark.docker
def test_env_render_target_compose_env_resolved(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["env", "get", "test-1", "-oyaml", "-t", "-r"])
    assert result.exit_code == 0

    expected = (
        "name: test-1\n"
        "services:\n"
        "  container-1-test-1-test-1:\n"
        "    image: busybox:stable-glibc\n"
        "    hostname: container-1-test-1-test-1\n"
        "    container_name: container-1-test-1-test-1\n"
        "    working_dir: /test\n"
        "    labels:\n"
        "    - com.example.label1=value1\n"
        "    - com.example.label2=value2\n"
        "    - domain=sslip.io\n"
        "    volumes:\n"
        "    - /home/test/.ssh:/home/test/.ssh\n"
        "    - /etc/ssh:/etc/ssh\n"
        "    ports:\n"
        "    - 80:80\n"
        "    - 443:443\n"
        "    - 8080:8080\n"
        "    extra_hosts:\n"
        "    - host.docker.internal:host-gateway\n"
        "    networks:\n"
        "    - default\n"
        "  container-1-test-2-test-1:\n"
        "    image: busybox:stable-glibc\n"
        "    hostname: container-1-test-2-test-1\n"
        "    container_name: container-1-test-2-test-1\n"
        "    working_dir: /test\n"
        "    labels:\n"
        "    - com.example.label1=value1\n"
        "    - com.example.label2=value2\n"
        "    volumes:\n"
        "    - /home/test/.ssh:/home/test/.ssh\n"
        "    - /etc/ssh:/etc/ssh\n"
        "    ports:\n"
        "    - 80:80\n"
        "    - 443:443\n"
        "    - 8080:8080\n"
        "    extra_hosts:\n"
        "    - host.docker.internal:host-gateway\n"
        "    networks:\n"
        "    - default\n"
        "networks:\n"
        "  default:\n"
        "    name: envnet\n"
        "    external: true\n"
        "volumes:\n"
        "  app_data_ext:\n"
        "    name: nfs-1\n"
        "    external: true\n\n"
    )

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    y2: str = yaml.dump(
        yaml.safe_load(normalize_expected_bind_paths(expected)),
        sort_keys=True,
    )
    assert y1 == y2


@pytest.mark.docker
def test_env_render_target_compose_env_int_net(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["env", "get", "test-2", "-oyaml", "-t"])
    assert result.exit_code == 0

    expected = (
        "name: test-2\n"
        "services:\n"
        "  container-1-test-1-test-2:\n"
        "    image: busybox:stable-glibc\n"
        "    hostname: container-1-test-1-test-2\n"
        "    container_name: container-1-test-1-test-2\n"
        "    working_dir: /test\n"
        "    labels:\n"
        "    - com.example.label1=value1\n"
        "    - com.example.label2=value2\n"
        "    volumes:\n"
        "    - /home/test/.ssh:/home/test/.ssh\n"
        "    - /etc/ssh:/etc/ssh\n"
        "    ports:\n"
        "    - 80:80\n"
        "    - 443:443\n"
        "    - 8080:8080\n"
        "    extra_hosts:\n"
        "    - host.docker.internal:host-gateway\n"
        "    networks:\n"
        "    - internal_net\n"
        "  container-1-test-2-test-2:\n"
        "    image: busybox:stable-glibc\n"
        "    hostname: container-1-test-2-test-2\n"
        "    container_name: container-1-test-2-test-2\n"
        "    working_dir: /test\n"
        "    labels:\n"
        "    - com.example.label1=value1\n"
        "    - com.example.label2=value2\n"
        "    volumes:\n"
        "    - /home/test/.ssh:/home/test/.ssh\n"
        "    - /etc/ssh:/etc/ssh\n"
        "    ports:\n"
        "    - 80:80\n"
        "    - 443:443\n"
        "    - 8080:8080\n"
        "    extra_hosts:\n"
        "    - host.docker.internal:host-gateway\n"
        "    networks:\n"
        "    - internal_net\n"
        "networks:\n"
        "  internal_net:\n"
        "    name: test-2-internal\n"
        "    driver: bridge\n"
        "    attachable: true\n"
        "    enable_ipv6: false\n"
        "    internal: true\n"
        "    driver_opts:\n"
        "      com.docker.network.bridge.name: br-internal\n"
        "    ipam:\n"
        "      driver: default\n"
        "      config:\n"
        "      - subnet: 172.30.0.0/16\n"
        "        gateway: 172.30.0.1\n"
        "volumes:\n"
        "  app_data:\n"
        "    driver: local\n"
        "    driver_opts:\n"
        "      type: none\n"
        "      o: bind\n"
        "      device: /srv/data\n"
        "    labels:\n"
        "      env: production\n\n"
    )

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    y2: str = yaml.dump(
        yaml.safe_load(normalize_expected_bind_paths(expected)),
        sort_keys=True,
    )
    assert y1 == y2


@pytest.mark.docker
def test_start_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)
    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])
    assert result.exit_code == 0
    assert mock_subproc.call_count >= 2
    assert any(
        "ps" in (call.args[0] if call.args else [])
        for call in mock_subproc.call_args_list
    )

    sm = ShepherdMng()
    env = sm.configMng.get_environment("test-1")
    assert env
    assert env.status.active is True
    assert env.status.rendered_config


@pytest.mark.docker
def test_start_impl_starts_only_available_gates(mocker: MockerFixture):
    env_cfg = SimpleNamespace(
        tag="gated-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(
            rendered_config={
                "ungated": "name: gated-env\nservices: {}\n",
                "db-ready": "name: gated-env\nservices:\n  db: {}\n",
                "db-ready|db-live": "name: gated-env\nservices:\n  api: {}\n",
            }
        ),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)

    run_compose_mock = mocker.patch(
        "docker.docker_compose_env.run_compose",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "up", "-d"],
            returncode=0,
            stdout="",
            stderr="",
        ),
    )

    started = env.start_impl(started_gate_keys=set(), probe_results=None)
    assert started == {"ungated"}
    assert run_compose_mock.call_count == 1
    assert run_compose_mock.call_args_list[0].args[0] == [
        "name: gated-env\nservices: {}\n"
    ]

    started = env.start_impl(
        started_gate_keys={"ungated"},
        probe_results=[
            ProbeRunResult(tag="db-ready", exit_code=0),
            ProbeRunResult(tag="db-live", exit_code=1),
        ],
    )
    assert started == {"db-ready"}
    assert run_compose_mock.call_count == 2
    assert run_compose_mock.call_args_list[1].args[0] == [
        "name: gated-env\nservices: {}\n",
        "name: gated-env\nservices:\n  db: {}\n",
    ]


@pytest.mark.docker
def test_status_impl_fallback_render_keeps_config_resolved(
    mocker: MockerFixture,
):
    """With no stored render (cold start after halt), status is polled
    while `env up` renders on another thread: the fallback render must not
    flip the shared config tree to unresolved."""
    env_cfg = SimpleNamespace(
        tag="cold-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(rendered_config=None),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    render = mocker.patch.object(
        env,
        "render_target_impl",
        return_value={"ungated": "name: cold-env\nservices: {}\n"},
    )
    mocker.patch(
        "docker.docker_compose_env.run_compose",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "ps"],
            returncode=0,
            stdout="",
            stderr="",
        ),
    )

    assert env.status_impl() == []
    render.assert_called_once_with(resolved=True)


@pytest.mark.docker
def test_start_impl_logs_compose_command_with_category(mocker: MockerFixture):
    env_cfg = SimpleNamespace(
        tag="log-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(
            rendered_config={
                "ungated": "name: log-env\nservices: {}\n",
            }
        ),
    )
    env = DockerComposeEnv(
        mocker.Mock(),
        mocker.Mock(),
        env_cfg,
        cli_flags={"show_commands": True, "show_commands_limit": 5},
    )

    mocker.patch(
        "docker.docker_compose_env.run_compose",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "up", "-d"],
            returncode=0,
            stdout="",
            stderr="",
        ),
    )

    env.start_impl(started_gate_keys=set(), probe_results=None)
    log = env.get_command_log()
    assert len(log) == 1
    assert "[bold green]●[/bold green]" in log[0]
    assert "start:ungated" in log[0]
    assert "exit 0" in log[0]


@pytest.mark.docker
def test_start_impl_records_compose_failure_output(mocker: MockerFixture):
    env_cfg = SimpleNamespace(
        tag="log-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(
            rendered_config={
                "ungated": "name: log-env\nservices: {}\n",
            }
        ),
    )
    env = DockerComposeEnv(
        mocker.Mock(),
        mocker.Mock(),
        env_cfg,
        cli_flags={"show_commands": True, "show_commands_limit": 5},
    )

    mocker.patch(
        "docker.docker_compose_env.run_compose",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "up", "-d"],
            returncode=1,
            stdout="out",
            stderr="err",
        ),
    )

    with pytest.raises(NonRecoverableStartError):
        env.start_impl(started_gate_keys=set(), probe_results=None)
    err = env.get_command_error()
    assert err is not None
    assert "Docker compose start:ungated failed" == err["title"]
    assert "--- stdout ---" in err["body"]
    assert "--- stderr ---" in err["body"]


# Captured from a real `docker compose pull` run (compose v5.4.0 / Docker
# 29.7.1) against a single-image, multi-layer pull. Layer lines are keyed
# by a short hash, not by service/image -- only the "Image ... Pulling/
# Pulled" bookends name the image, hence the stateful tracker.
_REAL_PULL_OUTPUT = [
    " Image nginx:alpine Pulling ",
    " 3cd534fe98c6 Pulling fs layer 0B",
    " 1223f016b4e4 Pulling fs layer 0B",
    " 3cd534fe98c6 Downloading 32.16kB",
    " 3cd534fe98c6 Download complete 0B",
    " 3cd534fe98c6 Extracting 1.891MB",
    " 3cd534fe98c6 Pull complete 0B",
    " 1223f016b4e4 Download complete 0B",
    " 1223f016b4e4 Extracting 627B",
    " 1223f016b4e4 Pull complete 0B",
    " Image nginx:alpine Pulled ",
]


def test_pull_progress_tracker_tracks_current_image_bookends() -> None:
    tracker = _PullProgressTracker()

    assert tracker.parse(" Image nginx:alpine Pulling ") == (
        "nginx:alpine",
        "pulling",
        None,
    )
    assert tracker.parse(" Image nginx:alpine Pulled ") == (
        "nginx:alpine",
        "pulled",
        100,
    )


def test_pull_progress_tracker_ignores_layer_lines_before_pulling() -> None:
    tracker = _PullProgressTracker()
    assert tracker.parse(" 3cd534fe98c6 Downloading 32.16kB") is None


def test_pull_progress_tracker_percent_reflects_completed_layer_fraction() -> (
    None
):
    tracker = _PullProgressTracker()
    results = [tracker.parse(line) for line in _REAL_PULL_OUTPUT]
    non_none = [r for r in results if r is not None]

    assert non_none[0] == ("nginx:alpine", "pulling", None)
    assert non_none[-1] == ("nginx:alpine", "pulled", 100)

    # After the first layer's "Pull complete", 1 of 2 seen layers is done.
    pull_complete_events = [r for r in non_none if r[1] == "Pull complete"]
    assert pull_complete_events[0] == ("nginx:alpine", "Pull complete", 50)
    assert pull_complete_events[1] == ("nginx:alpine", "Pull complete", 100)


def test_pull_progress_tracker_ignores_unrecognized_lines() -> None:
    tracker = _PullProgressTracker()
    tracker._current_image = "nginx:alpine"
    assert tracker.parse("[+] Pulling 2/2") is None
    assert tracker.parse("") is None


@pytest.mark.docker
def test_pull_state_round_trip(mocker: MockerFixture) -> None:
    env_cfg = SimpleNamespace(tag="test-env", services=[], volumes=[])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)

    assert env.get_pull_state() == {}

    web_progress = PullImageProgress(
        service="web", image="nginx:latest", status="Pulling", percent=None
    )
    env.set_pull_state({"nginx:latest": web_progress})
    assert env.get_pull_state() == {"nginx:latest": web_progress}

    db_progress = PullImageProgress(
        service="db", image="postgres:14", status="Downloading", percent=42
    )
    env.update_pull_progress("postgres:14", db_progress)
    assert env.get_pull_state() == {
        "nginx:latest": web_progress,
        "postgres:14": db_progress,
    }

    env.clear_pull_state()
    assert env.get_pull_state() == {}


@pytest.mark.docker
def test_find_missing_images_returns_absent_images(
    mocker: MockerFixture,
) -> None:
    env_cfg = SimpleNamespace(tag="test-env", services=[], volumes=[])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    env.services = [
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="db",
                containers=[
                    SimpleNamespace(
                        image="caddy:2",
                        run_container_name="db-db-test-env",
                    )
                ],
            )
        ),
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="cache",
                containers=[
                    SimpleNamespace(
                        image="nginx:stable",
                        run_container_name="cache-cache-test-env",
                    )
                ],
            )
        ),
    ]

    def fake_inspect(
        *args: Any, **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        cmd = args[0] if args else []
        image = cmd[-1]
        returncode = 0 if image == "caddy:2" else 1
        return subprocess.CompletedProcess(
            args=cmd, returncode=returncode, stdout="", stderr=""
        )

    mocker.patch(
        "docker.docker_compose_env.subprocess.run", side_effect=fake_inspect
    )

    missing = env._find_missing_images(
        [
            "services:\n"
            "  db-db-test-env: {image: 'caddy:2'}\n"
            "  cache-cache-test-env: {image: 'nginx:stable'}\n"
        ]
    )

    assert missing == [("cache", "cache-cache-test-env", "nginx:stable")]


@pytest.mark.docker
def test_find_missing_images_deduplicates_shared_images(
    mocker: MockerFixture,
) -> None:
    """The same image used by two services is only inspected once."""
    env_cfg = SimpleNamespace(tag="test-env", services=[], volumes=[])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    env.services = [
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="svc1",
                containers=[
                    SimpleNamespace(
                        image="nginx:latest",
                        run_container_name="svc1-svc1-test-env",
                    )
                ],
            )
        ),
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="svc2",
                containers=[
                    SimpleNamespace(
                        image="nginx:latest",
                        run_container_name="svc2-svc2-test-env",
                    )
                ],
            )
        ),
    ]

    mock_run = mocker.patch(
        "docker.docker_compose_env.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr=""
        ),
    )

    missing = env._find_missing_images(
        [
            "services:\n"
            "  svc1-svc1-test-env: {image: 'nginx:latest'}\n"
            "  svc2-svc2-test-env: {image: 'nginx:latest'}\n"
        ]
    )

    assert missing == [("svc1", "svc1-svc1-test-env", "nginx:latest")]
    assert mock_run.call_count == 1


@pytest.mark.docker
def test_start_impl_pulls_missing_images_with_progress_before_up(
    mocker: MockerFixture,
) -> None:
    env_cfg = SimpleNamespace(
        tag="pull-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(
            rendered_config={
                "ungated": (
                    "name: pull-env\nservices:\n"
                    "  nginx-web-pull-env: {image: 'nginx:latest'}\n"
                ),
                "db-ready": (
                    "name: pull-env\nservices:\n"
                    "  gated-pull-env: {image: 'nginx:latest'}\n"
                ),
            }
        ),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    env.services = [
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="gated",
                containers=[
                    SimpleNamespace(
                        image="${web_image}",
                        run_container_name="gated-pull-env",
                    )
                ],
            )
        ),
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="web",
                containers=[
                    SimpleNamespace(
                        image="${web_image}",
                        run_container_name="nginx-web-pull-env",
                    )
                ],
            )
        ),
    ]
    inspect = mocker.patch(
        "docker.docker_compose_env.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr=""
        ),
    )

    seen_pull_state: list[dict[str, Any]] = []

    def fake_pull_stream(
        yamls: Any,
        *services: str,
        project_name: Any = None,
        on_line: Any = None,
    ) -> subprocess.CompletedProcess[str]:
        assert services == ("nginx-web-pull-env",)
        if on_line:
            on_line(" Image nginx:latest Pulling ")
            on_line(" abc123 Pulling fs layer 0B")
            on_line(" abc123 Downloading 10MB")
            seen_pull_state.append(dict(env.get_pull_state()))
        return subprocess.CompletedProcess(
            args=["docker", "compose", "pull", "nginx-web-pull-env"],
            returncode=0,
            stdout="",
            stderr="",
        )

    mocker.patch(
        "docker.docker_compose_env.run_compose_pull_stream",
        side_effect=fake_pull_stream,
    )
    mocker.patch(
        "docker.docker_compose_env.run_compose",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "up", "-d"],
            returncode=0,
            stdout="",
            stderr="",
        ),
    )

    assert env.start_impl(started_gate_keys=set()) == {"ungated"}

    assert inspect.call_count == 1
    assert inspect.call_args.args[0][-1] == "nginx:latest"
    assert len(seen_pull_state) == 1
    progress = seen_pull_state[0]["nginx:latest"]
    assert progress.service == "web"
    assert progress.status == "Downloading"
    assert progress.percent == 0
    assert env.get_pull_state() == {}


@pytest.mark.docker
def test_start_impl_clears_pull_state_on_pull_failure(
    mocker: MockerFixture,
) -> None:
    env_cfg = SimpleNamespace(
        tag="pull-fail-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(
            rendered_config={
                "ungated": (
                    "name: pull-fail-env\nservices:\n"
                    "  nginx-web-pull-fail-env: {image: 'nginx:latest'}\n"
                ),
            }
        ),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    env.services = [
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="web",
                containers=[
                    SimpleNamespace(
                        image="nginx:latest",
                        run_container_name="nginx-web-pull-fail-env",
                    )
                ],
            )
        ),
    ]
    mocker.patch(
        "docker.docker_compose_env.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr=""
        ),
    )
    mocker.patch(
        "docker.docker_compose_env.run_compose_pull_stream",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "pull", "nginx-web-pull-fail-env"],
            returncode=1,
            stdout="",
            stderr="pull failed",
        ),
    )

    with pytest.raises(NonRecoverableStartError):
        env.start_impl(started_gate_keys=set(), probe_results=None)

    assert env.get_pull_state() == {}


@pytest.mark.docker
def test_start_rolls_back_with_stop_on_non_recoverable_gate_failure(
    mocker: MockerFixture,
):
    env_cfg = SimpleNamespace(
        tag="rollback-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(rendered_config=None),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    rendered_map = {
        "ungated": "name: rollback-env\nservices:\n  app: {}\n",
    }
    mocker.patch.object(env, "render_target", return_value=rendered_map)
    mocker.patch.object(env, "ensure_resources_impl")

    run_compose_mock = mocker.patch(
        "docker.docker_compose_env.run_compose",
        side_effect=[
            subprocess.CompletedProcess(
                args=["docker", "compose", "up", "-d"],
                returncode=1,
                stdout="up-out",
                stderr="up-err",
            ),
            subprocess.CompletedProcess(
                args=["docker", "compose", "down"],
                returncode=0,
                stdout="",
                stderr="",
            ),
        ],
    )

    with pytest.raises(
        NonRecoverableStartError,
        match="Failed to start gate 'ungated' for environment 'rollback-env'.",
    ):
        env.start(timeout_seconds=5)

    assert run_compose_mock.call_count == 2
    assert run_compose_mock.call_args_list[0].args[1:3] == ("up", "-d")
    assert run_compose_mock.call_args_list[1].args[1:2] == ("down",)


@pytest.mark.docker
def test_start_runs_init_when_probe_turns_true(mocker: MockerFixture):
    env_cfg = SimpleNamespace(
        tag="init-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(rendered_config=None),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    env.services = [
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="db",
                start=None,
                containers=[
                    SimpleNamespace(
                        tag="pg",
                        run_container_name="db-init-env",
                        inits=[
                            SimpleNamespace(
                                tag="create-user",
                                script="echo init ok",
                                script_path=None,
                                when_probes=["ready"],
                            )
                        ],
                    )
                ],
            )
        )
    ]
    rendered_map = {
        "ungated": "name: init-env\nservices:\n  db-init-env: {}\n",
        "ready": "name: init-env\nservices:\n  ready-svc: {}\n",
    }
    mocker.patch.object(env, "render_target", return_value=rendered_map)
    mocker.patch.object(
        env,
        "check_probes",
        return_value=[
            ProbeRunResult(tag="ready", exit_code=0),
        ],
    )
    mocker.patch.object(env, "ensure_resources_impl")

    run_compose_mock = mocker.patch(
        "docker.docker_compose_env.run_compose",
        side_effect=[
            subprocess.CompletedProcess(
                args=["docker", "compose", "up", "-d"],
                returncode=0,
                stdout="",
                stderr="",
            ),
            subprocess.CompletedProcess(
                args=["docker", "compose", "exec", "-T"],
                returncode=0,
                stdout="",
                stderr="",
            ),
            subprocess.CompletedProcess(
                args=["docker", "compose", "exec", "-T"],
                returncode=0,
                stdout="",
                stderr="",
            ),
        ],
    )

    env.start(timeout_seconds=5)
    assert run_compose_mock.call_count == 3
    assert run_compose_mock.call_args_list[2].args[1:] == (
        "exec",
        "-T",
        "db-init-env",
        "sh",
        "-lc",
        "echo init ok",
    )


@pytest.mark.docker
def test_start_runs_init_in_enclosing_container(mocker: MockerFixture):
    env_cfg = SimpleNamespace(
        tag="enclosing-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(rendered_config=None),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    env.services = [
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="svc",
                start=None,
                containers=[
                    SimpleNamespace(
                        tag="api",
                        run_container_name="api-enclosing-env",
                        inits=[
                            SimpleNamespace(
                                tag="init-api",
                                script="echo api",
                                script_path=None,
                                when_probes=[],
                            )
                        ],
                    ),
                    SimpleNamespace(
                        tag="worker",
                        run_container_name="worker-enclosing-env",
                        inits=[
                            SimpleNamespace(
                                tag="init-worker",
                                script="echo worker",
                                script_path=None,
                                when_probes=[],
                            )
                        ],
                    ),
                ],
            )
        )
    ]
    rendered_map = {
        "ungated": (
            "name: enclosing-env\n"
            "services:\n"
            "  api-enclosing-env: {}\n"
            "  worker-enclosing-env: {}\n"
        ),
    }
    mocker.patch.object(env, "render_target", return_value=rendered_map)
    mocker.patch.object(env, "ensure_resources_impl")

    run_compose_mock = mocker.patch(
        "docker.docker_compose_env.run_compose",
        side_effect=[
            subprocess.CompletedProcess(
                args=["docker", "compose", "up", "-d"],
                returncode=0,
                stdout="",
                stderr="",
            ),
            subprocess.CompletedProcess(
                args=["docker", "compose", "exec", "-T"],
                returncode=0,
                stdout="",
                stderr="",
            ),
            subprocess.CompletedProcess(
                args=["docker", "compose", "exec", "-T"],
                returncode=0,
                stdout="",
                stderr="",
            ),
        ],
    )

    env.start(timeout_seconds=5)
    assert run_compose_mock.call_count == 3
    assert run_compose_mock.call_args_list[1].args[1:4] == (
        "exec",
        "-T",
        "api-enclosing-env",
    )
    assert run_compose_mock.call_args_list[2].args[1:4] == (
        "exec",
        "-T",
        "worker-enclosing-env",
    )


@pytest.mark.docker
def test_start_records_init_compose_failure_output(mocker: MockerFixture):
    env_cfg = SimpleNamespace(
        tag="init-fail-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(rendered_config=None),
    )
    env = DockerComposeEnv(
        mocker.Mock(),
        mocker.Mock(),
        env_cfg,
        cli_flags={"show_commands": True, "show_commands_limit": 5},
    )
    env.services = [
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="svc",
                start=None,
                containers=[
                    SimpleNamespace(
                        tag="api",
                        run_container_name="api-init-fail-env",
                        inits=[
                            SimpleNamespace(
                                tag="seed",
                                script="echo seed",
                                script_path=None,
                                when_probes=[],
                            )
                        ],
                    )
                ],
            )
        )
    ]
    rendered_map = {
        "ungated": "name: init-fail-env\nservices:\n  api-init-fail-env: {}\n",
    }
    mocker.patch.object(env, "render_target", return_value=rendered_map)
    mocker.patch.object(env, "ensure_resources_impl")

    run_compose_mock = mocker.patch(
        "docker.docker_compose_env.run_compose",
        side_effect=[
            subprocess.CompletedProcess(
                args=["docker", "compose", "up", "-d"],
                returncode=0,
                stdout="",
                stderr="",
            ),
            subprocess.CompletedProcess(
                args=["docker", "compose", "exec", "-T"],
                returncode=1,
                stdout="init-out",
                stderr="init-err",
            ),
            subprocess.CompletedProcess(
                args=["docker", "compose", "down"],
                returncode=0,
                stdout="",
                stderr="",
            ),
        ],
    )

    with pytest.raises(
        NonRecoverableStartError,
        match=(
            "Failed to run init 'seed' for container 'api' in environment "
            "'init-fail-env'."
        ),
    ):
        env.start(timeout_seconds=5)

    assert run_compose_mock.call_count == 3
    err = env.get_command_error()
    assert err is not None
    assert "Docker compose init:svc|api|seed failed" == err["title"]
    assert "--- stdout ---" in err["body"]
    assert "init-out" in err["body"]
    assert "--- stderr ---" in err["body"]
    assert "init-err" in err["body"]
    assert run_compose_mock.call_args_list[2].args[1:2] == ("down",)


@pytest.mark.docker
def test_start_does_not_rerun_init_across_probe_poll_cycles(
    mocker: MockerFixture,
):
    env_cfg = SimpleNamespace(
        tag="init-dedup-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(rendered_config=None),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    env.services = [
        SimpleNamespace(
            svcCfg=SimpleNamespace(
                tag="svc",
                start=SimpleNamespace(when_probes=["ready"]),
                containers=[
                    SimpleNamespace(
                        tag="api",
                        run_container_name="api-init-dedup-env",
                        inits=[
                            SimpleNamespace(
                                tag="seed",
                                script="echo seed once",
                                script_path=None,
                                when_probes=["ready"],
                            )
                        ],
                    )
                ],
            )
        )
    ]
    rendered_map = {
        "ungated": "name: init-dedup-env\nservices:\n  base: {}\n",
        "ready": "name: init-dedup-env\nservices:\n  api-init-dedup-env: {}\n",
        "never": "name: init-dedup-env\nservices:\n  never-up: {}\n",
    }
    mocker.patch.object(env, "render_target", return_value=rendered_map)
    check_probes_mock = mocker.patch.object(
        env,
        "check_probes",
        side_effect=[
            [
                ProbeRunResult(tag="ready", exit_code=0),
                ProbeRunResult(tag="never", exit_code=1),
            ],
            [
                ProbeRunResult(tag="ready", exit_code=0),
                ProbeRunResult(tag="never", exit_code=1),
            ],
            [],
        ],
    )
    mocker.patch.object(env, "ensure_resources_impl")
    sleep_mock = mocker.patch("environment.environment.time.sleep")

    run_compose_mock = mocker.patch(
        "docker.docker_compose_env.run_compose",
        side_effect=[
            subprocess.CompletedProcess(
                args=["docker", "compose", "up", "-d"],
                returncode=0,
                stdout="",
                stderr="",
            ),
            subprocess.CompletedProcess(
                args=["docker", "compose", "up", "-d"],
                returncode=0,
                stdout="",
                stderr="",
            ),
            subprocess.CompletedProcess(
                args=["docker", "compose", "exec", "-T"],
                returncode=0,
                stdout="",
                stderr="",
            ),
        ],
    )

    env.start(timeout_seconds=5)

    assert check_probes_mock.call_count == 3
    sleep_mock.assert_called_once_with(1.0)
    assert run_compose_mock.call_count == 3
    assert run_compose_mock.call_args_list[2].args[1:] == (
        "exec",
        "-T",
        "api-init-dedup-env",
        "sh",
        "-lc",
        "echo seed once",
    )


@pytest.mark.docker
def test_render_target_merged_includes_gated_services(mocker: MockerFixture):
    env_cfg = SimpleNamespace(
        tag="merge-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(rendered_config=None),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)

    rendered_map = {
        "ungated": "name: merge-env\nservices: {base: {}}\n",
        "db-ready": "name: merge-env\nservices: {db: {}}\n",
    }
    mocker.patch.object(env, "render_target", return_value=rendered_map)

    merged_yaml = env.render_target_merged()
    merged = yaml.safe_load(merged_yaml)
    assert "services" in merged
    assert "base" in merged["services"]
    assert "db" in merged["services"]


@pytest.mark.docker
def test_render_target_grouped_uses_literal_blocks(mocker: MockerFixture):
    env_cfg = SimpleNamespace(
        tag="group-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(rendered_config=None),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)

    rendered_map = {
        "ungated": "name: group-env\nservices: {base: {}}\n",
        "db-ready": "name: group-env\nservices: {db: {}}\n",
    }
    mocker.patch.object(env, "render_target", return_value=rendered_map)

    grouped_yaml = env.render_target_grouped()
    assert "ungated: |" in grouped_yaml
    assert "\\n" not in grouped_yaml


@pytest.mark.docker
def test_start_loops_and_unblocks_gated_compose(mocker: MockerFixture):
    env_cfg = SimpleNamespace(
        tag="loop-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(rendered_config=None),
    )
    config_mng = mocker.Mock()
    env = DockerComposeEnv(config_mng, mocker.Mock(), env_cfg)

    rendered_map = {
        "ungated": "name: loop-env\nservices: {}\n",
        "db-ready": "name: loop-env\nservices:\n  db: {}\n",
    }
    mocker.patch.object(env, "render_target", return_value=rendered_map)
    check_probes_mock = mocker.patch.object(env, "check_probes")
    check_probes_mock.return_value = [
        ProbeRunResult(tag="db-ready", exit_code=0),
    ]
    mocker.patch.object(env, "ensure_resources_impl")

    run_compose_mock = mocker.patch(
        "docker.docker_compose_env.run_compose",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "up", "-d"],
            returncode=0,
            stdout="",
            stderr="",
        ),
    )

    env.start()

    assert env_cfg.status.rendered_config == rendered_map
    assert run_compose_mock.call_count == 2
    assert run_compose_mock.call_args_list[0].args[0] == [
        rendered_map["ungated"]
    ]
    assert run_compose_mock.call_args_list[1].args[0] == [
        rendered_map["ungated"],
        rendered_map["db-ready"],
    ]
    check_probes_mock.assert_called_once_with(
        probe_tag=None,
        fail_fast=False,
        timeout_seconds=120,
    )


@pytest.mark.docker
def test_start_retries_gates_until_probe_turns_true(mocker: MockerFixture):
    env_cfg = SimpleNamespace(
        tag="retry-env",
        services=[],
        volumes=[],
        status=SimpleNamespace(rendered_config=None),
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)

    rendered_map = {
        "ungated": "name: retry-env\nservices: {}\n",
        "db-ready": "name: retry-env\nservices:\n  db: {}\n",
    }
    mocker.patch.object(env, "render_target", return_value=rendered_map)
    check_probes_mock = mocker.patch.object(
        env,
        "check_probes",
        side_effect=[
            [ProbeRunResult(tag="db-ready", exit_code=1)],
            [ProbeRunResult(tag="db-ready", exit_code=0)],
        ],
    )
    mocker.patch.object(env, "ensure_resources_impl")
    sleep_mock = mocker.patch("environment.environment.time.sleep")

    run_compose_mock = mocker.patch(
        "docker.docker_compose_env.run_compose",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "up", "-d"],
            returncode=0,
            stdout="",
            stderr="",
        ),
    )

    env.start(timeout_seconds=5)

    assert run_compose_mock.call_count == 2
    assert run_compose_mock.call_args_list[0].args[0] == [
        rendered_map["ungated"]
    ]
    assert run_compose_mock.call_args_list[1].args[0] == [
        rendered_map["ungated"],
        rendered_map["db-ready"],
    ]
    assert check_probes_mock.call_count == 2
    sleep_mock.assert_called_once_with(1.0)


@pytest.mark.docker
def test_stop_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "down"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["env", "halt"])
    assert result.exit_code == 0
    assert mock_subproc.call_count >= 2
    assert any(
        "ps" in (call.args[0] if call.args else [])
        for call in mock_subproc.call_args_list
    )

    sm = ShepherdMng()
    env = sm.configMng.get_environment("test-1")
    assert env
    assert env.status.active is True
    assert env.status.rendered_config is None


@pytest.mark.docker
def test_stop_env_failure_keeps_rendered_config(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    """A failed `docker compose down` must be reported as an error and must
    not discard `rendered_config`, otherwise a retried `env halt` silently
    no-ops instead of retrying the teardown."""
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])
    assert result.exit_code == 0

    sm = ShepherdMng()
    env_before = sm.configMng.get_environment("test-1")
    assert env_before
    rendered_config_before = env_before.status.rendered_config
    assert rendered_config_before

    mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "down"],
            returncode=1,
            stdout="",
            stderr="network has active endpoints",
        ),
    )

    result = runner.invoke(cli, ["env", "halt"])
    assert result.exit_code != 0

    sm = ShepherdMng()
    env_after = sm.configMng.get_environment("test-1")
    assert env_after
    assert env_after.status.rendered_config == rendered_config_before


@pytest.mark.docker
def test_env_up_wires_ingress_proxy(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    """`env up` on an environment declaring `ingress:` issues a TLS
    certificate, writes the proxy's dynamic TLS config, renders the proxy
    as a real service, and never persists it back into `.shpd.yaml`."""
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"

    shpd_config = yaml.safe_load(read_fixture("env_docker", "shpd.yaml"))
    env = shpd_config["envs"][0]
    assert env["tag"] == "test-1"
    env["ingress"] = {"domain": "sslip.io"}
    svc = env["services"][0]
    assert svc["tag"] == "test-1"
    svc["containers"][0]["ingress"] = True
    shpd_yaml.write_text(yaml.dump(shpd_config, sort_keys=False))

    running_ps_output = test_env_running_ps_output + (
        '{"Service":"proxy-ingress-test-1","State":"running"}\n'
    )

    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmd = args[0] if args else []
        if "ps" in cmd:
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout=running_ps_output, stderr=""
            )
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        )

    mocker.patch(
        "docker.docker_compose_util.subprocess.run", side_effect=fake_run
    )

    result = runner.invoke(cli, ["env", "up"])
    assert result.exit_code == 0, result.output

    ca_dir = shpd_path / "ca"
    assert (ca_dir / "ca.crt").exists()
    leaf_dir = ca_dir / "leaf" / "test-1"
    assert (leaf_dir / "leaf.crt").exists()
    assert (leaf_dir / "leaf.key").exists()

    dynamic_config_path = (
        shpd_path / "envs" / "test-1" / "ingress" / "dynamic.yml"
    )
    assert dynamic_config_path.exists()
    dynamic_config = yaml.safe_load(dynamic_config_path.read_text())
    assert dynamic_config["tls"]["certificates"][0]["certFile"] == (
        "/certs/leaf.crt"
    )

    sm = ShepherdMng()
    env_after = sm.configMng.get_environment("test-1")
    assert env_after
    rendered = env_after.status.rendered_config or {}
    assert "proxy-ingress-test-1" in rendered.get("ungated", "")
    assert "traefik.enable=true" in rendered.get("ungated", "")
    assert "container-1-test-1-test-1" in rendered.get(
        "ungated", ""
    ), "the declared ingress-flagged container must still render"

    # The synthetic proxy service must never be persisted into the
    # declared config -- it is recomputed fresh on every `start()`.
    persisted_service_tags = {svc.tag for svc in env_after.services or []}
    assert persisted_service_tags == {"test-1", "test-2"}


@pytest.mark.docker
def test_apply_ingress_plan_mounts_ca_into_probes(
    tmp_path: Path, mocker: MockerFixture
):
    """A probe that curls an ingress-fronted HTTPS endpoint has no CA to
    trust otherwise (`compose run --rm` probes see no host trust store):
    `_apply_ingress_plan` must mount the local CA into every probe's
    container, additive to its own declared `volumes`, without persisting
    the mount into declared config (`run_volumes` is transient)."""

    class FakeConfigMng:
        pass

    configMng = FakeConfigMng()
    configMng.constants = Constants(
        SHPD_CONFIG_VALUES_FILE=str(tmp_path / ".shpd.conf"),
        SHPD_PATH=str(tmp_path),
        LOG_FILE=str(tmp_path / "log"),
        LOG_LEVEL="INFO",
        RAW_LOG_STDOUT="false",
        LOG_FORMAT="%(message)s",
    )
    configMng.pluginRuntimeMng = None
    configMng.config = SimpleNamespace(envs_path=str(tmp_path / "envs"))

    envCfg = EnvironmentCfg(
        template="default",
        factory="docker-compose",
        tag="test-1",
        services=[
            ServiceCfg(
                tag="web",
                factory="docker",
                template="default",
                containers=[
                    ContainerCfg(
                        tag="app", image="nginx:stable", ingress="true"
                    )
                ],
            )
        ],
        probes=[
            ProbeCfg(
                tag="db-ready",
                container=ContainerCfg(
                    tag="db-ready",
                    image="postgres:17-3.5",
                    volumes=["/declared:/declared:ro"],
                ),
                script="true",
            )
        ],
        networks=None,
        volumes=None,
        ingress=IngressCfg(domain="sslip.io"),
    )

    env = DockerComposeEnv(configMng, mocker.Mock(), envCfg, cli_flags={})
    result = env._apply_ingress_plan()
    assert result is not None

    probe_container = envCfg.probes[0].container
    assert probe_container is not None
    assert probe_container.run_volumes is not None
    ca_mount = probe_container.run_volumes[0]
    assert ca_mount.endswith(f":{PROBE_CA_CERT_MOUNT_PATH}:ro")
    assert ca_mount.startswith(str(tmp_path))
    # Declared volumes are untouched -- the CA mount is additive.
    assert probe_container.volumes == ["/declared:/declared:ro"]

    rendered_probes = env.render_probes_target(probe_tag=None, resolved=True)
    assert rendered_probes is not None
    assert PROBE_CA_CERT_MOUNT_PATH in rendered_probes
    assert "/declared:/declared:ro" in rendered_probes


def _fake_config_mng_for_ingress(tmp_path: Path):
    class FakeConfigMng:
        pass

    configMng = FakeConfigMng()
    configMng.constants = Constants(
        SHPD_CONFIG_VALUES_FILE=str(tmp_path / ".shpd.conf"),
        SHPD_PATH=str(tmp_path),
        LOG_FILE=str(tmp_path / "log"),
        LOG_LEVEL="INFO",
        RAW_LOG_STDOUT="false",
        LOG_FORMAT="%(message)s",
    )
    configMng.pluginRuntimeMng = None
    configMng.config = SimpleNamespace(envs_path=str(tmp_path / "envs"))
    return configMng


def _ingress_env_cfg(tag: str) -> EnvironmentCfg:
    return EnvironmentCfg(
        template="default",
        factory="docker-compose",
        tag=tag,
        services=[
            ServiceCfg(
                tag="web",
                factory="docker",
                template="default",
                containers=[
                    ContainerCfg(
                        tag="app", image="nginx:stable", ingress="true"
                    )
                ],
            )
        ],
        probes=None,
        networks=None,
        volumes=None,
        ingress=IngressCfg(domain="sslip.io"),
    )


@pytest.mark.docker
def test_apply_ingress_plan_wires_proxy_onto_ingress_container_networks(
    tmp_path: Path, mocker: MockerFixture
):
    """The proxy must be able to reach every ingress-flagged container --
    not just whatever lands on compose's implicit default network. A
    container on an explicit custom network only joins that network (not
    the default one too), so the proxy must join both the custom network
    and compose's implicit `"default"` (for the sibling container that
    declares no `networks` of its own) or routing to one of them silently
    fails."""
    envCfg = EnvironmentCfg(
        template="default",
        factory="docker-compose",
        tag="test-1",
        services=[
            ServiceCfg(
                tag="web",
                factory="docker",
                template="default",
                containers=[
                    ContainerCfg(
                        tag="app", image="nginx:stable", ingress="true"
                    )
                ],
            ),
            ServiceCfg(
                tag="api",
                factory="docker",
                template="default",
                containers=[
                    ContainerCfg(
                        tag="app",
                        image="nginx:stable",
                        ingress="true",
                        networks=["special-net"],
                    )
                ],
            ),
        ],
        probes=None,
        networks=None,
        volumes=None,
        ingress=IngressCfg(domain="sslip.io"),
    )
    svcFactory = mocker.Mock()
    env = DockerComposeEnv(
        _fake_config_mng_for_ingress(tmp_path),
        svcFactory,
        envCfg,
        cli_flags={},
    )

    env._apply_ingress_plan()

    proxy_svc_cfg = svcFactory.new_service_from_cfg.call_args.args[1]
    assert proxy_svc_cfg.containers[0].networks == ["default", "special-net"]


@pytest.mark.docker
def test_apply_ingress_plan_rejects_network_mode_ingress_container(
    tmp_path: Path, mocker: MockerFixture
):
    """A `network_mode`-networked container (e.g. `host`) is not attached
    to any compose bridge network, so joining the proxy to "default" (the
    fallback for a container with no explicit `networks`) would not
    actually make it reachable -- this combination must fail loudly
    rather than silently produce an unreachable route."""
    envCfg = EnvironmentCfg(
        template="default",
        factory="docker-compose",
        tag="test-1",
        services=[
            ServiceCfg(
                tag="web",
                factory="docker",
                template="default",
                containers=[
                    ContainerCfg(
                        tag="app",
                        image="nginx:stable",
                        ingress="true",
                        network_mode="host",
                    )
                ],
            )
        ],
        probes=None,
        networks=None,
        volumes=None,
        ingress=IngressCfg(domain="sslip.io"),
    )
    env = DockerComposeEnv(
        _fake_config_mng_for_ingress(tmp_path),
        mocker.Mock(),
        envCfg,
        cli_flags={},
    )

    with pytest.raises(ValueError, match="network_mode"):
        env._apply_ingress_plan()


@pytest.mark.docker
def test_apply_ingress_plan_uses_deterministic_per_env_ports(
    tmp_path: Path, mocker: MockerFixture
):
    """Two environments both running ingress must not collide on the
    conventional :80/:443 -- `_resolve_ingress_provider` must actually
    call `ingress.allocate_ports` (previously built and unit-tested, but
    never wired in, so every environment silently used the traefik
    defaults)."""
    from ingress import allocate_ports

    env_a = DockerComposeEnv(
        _fake_config_mng_for_ingress(tmp_path / "a"),
        mocker.Mock(),
        _ingress_env_cfg("env-a"),
        cli_flags={},
    )
    env_b = DockerComposeEnv(
        _fake_config_mng_for_ingress(tmp_path / "b"),
        mocker.Mock(),
        _ingress_env_cfg("env-b"),
        cli_flags={},
    )

    result_a = env_a._apply_ingress_plan()
    result_b = env_b._apply_ingress_plan()
    assert result_a is not None
    assert result_b is not None

    http_a, https_a = allocate_ports("env-a")
    http_b, https_b = allocate_ports("env-b")
    assert (http_a, https_a) != (80, 443)

    ports_a = result_a[1].proxy_spec.ports
    ports_b = result_b[1].proxy_spec.ports
    assert ports_a == (f"{http_a}:80", f"{https_a}:443")
    assert ports_b == (f"{http_b}:80", f"{https_b}:443")
    assert ports_a != ports_b


@pytest.mark.docker
def test_reload_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mock_subprocess_running_ps_and(
        mocker, "mocked docker compose output"
    )

    result = runner.invoke(cli, ["env", "reload"])
    assert result.exit_code == 0
    mock_subproc.assert_called()

    sm = ShepherdMng()
    env = sm.configMng.get_environment("test-1")
    assert env
    assert env.status.active is True
    assert env.status.rendered_config


@pytest.mark.docker
def test_reload_env_env_not_started(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "restart"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["env", "reload"])
    assert result.exit_code != 0


@pytest.mark.docker
def test_env_logs(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mock_subprocess_running_ps_and(
        mocker, "mocked docker compose output"
    )

    result = runner.invoke(cli, ["env", "logs"])
    assert result.exit_code == 0
    mock_subproc.assert_called()
    assert any(
        "logs" in (call.args[0] if call.args else [])
        for call in mock_subproc.call_args_list
    )


@pytest.mark.docker
def test_env_logs_flags(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])

    mock_subproc = mock_subprocess_running_ps_and(
        mocker, "mocked docker compose output"
    )

    result = runner.invoke(
        cli, ["env", "logs", "--follow", "--tail", "50", "--since", "10m"]
    )
    assert result.exit_code == 0

    logs_calls = [
        call.args[0]
        for call in mock_subproc.call_args_list
        if call.args and "logs" in call.args[0]
    ]
    assert logs_calls, "Expected a 'docker compose logs' invocation"
    logs_cmd = logs_calls[0]
    assert "--follow" in logs_cmd
    assert "--tail" in logs_cmd
    assert "50" in logs_cmd
    assert "--since" in logs_cmd
    assert "10m" in logs_cmd


@pytest.mark.docker
def test_env_logs_env_not_started(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "logs"],
            returncode=0,
            stdout="mocked docker compose output",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["env", "logs"])
    assert result.exit_code != 0


@pytest.mark.docker
def test_status_env(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose", "ps", "--format", "json"],
            returncode=0,
            stdout=docker_compose_ps_output,
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["env", "status"])
    assert result.exit_code == 0
    mock_subproc.assert_called_once()


@pytest.mark.docker
def test_probe_render(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["probe", "get", "db-ready", "-oyaml"])
    assert result.exit_code == 0

    expected = """
probes:
- tag: db-ready
  container:
    tag: db-ready
    image: postgres:17-3.5
    hostname: null
    container_name: null
    workdir: null
    volumes: []
    environment: []
    ports: []
    networks:
    - '#{env.tag}'
    extra_hosts: []
    inits: null
    healthcheck: null
    build: null
  script: sh -c 'pg_isready -h db -p 5432 -U sys -d docker'
  script_path: null
"""

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    expected_obj = yaml.safe_load(expected)
    add_container_field_defaults(expected_obj)
    y2: str = yaml.dump(expected_obj, sort_keys=True)
    assert y1 == y2


@pytest.mark.docker
def test_probe_render_resolved(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["probe", "get", "db-ready", "-oyaml", "-r"])
    assert result.exit_code == 0

    expected = """
probes:
- tag: db-ready
  container:
    tag: db-ready
    image: postgres:17-3.5
    hostname: null
    container_name: null
    workdir: null
    volumes: []
    environment: []
    ports: []
    networks:
    - test-1
    extra_hosts: []
    inits: null
    healthcheck: null
    build: null
  script: sh -c 'pg_isready -h db -p 5432 -U sys -d docker'
  script_path: null
"""

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    expected_obj = yaml.safe_load(expected)
    add_container_field_defaults(expected_obj)
    y2: str = yaml.dump(expected_obj, sort_keys=True)
    assert y1 == y2


@pytest.mark.docker
def test_probe_render_target(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(cli, ["probe", "get", "db-ready", "-oyaml", "-t"])
    assert result.exit_code == 0

    expected = """
name: test-1
services:
  db-ready:
    image: postgres:17-3.5
    networks:
    - '#{env.tag}'
    command: sh -c 'pg_isready -h db -p 5432 -U sys -d docker'
    restart: 'no'

"""

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    y2: str = yaml.dump(yaml.safe_load(expected), sort_keys=True)
    assert y1 == y2


@pytest.mark.docker
def test_probe_render_target_resolved(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    result = runner.invoke(
        cli, ["probe", "get", "db-ready", "-oyaml", "-t", "-r"]
    )
    assert result.exit_code == 0

    expected = """
name: test-1
services:
  db-ready:
    image: postgres:17-3.5
    networks:
    - test-1
    command: sh -c 'pg_isready -h db -p 5432 -U sys -d docker'
    restart: 'no'

"""

    y1: str = yaml.dump(yaml.safe_load(result.output), sort_keys=True)
    y2: str = yaml.dump(yaml.safe_load(expected), sort_keys=True)
    assert y1 == y2


@pytest.mark.docker
def test_check_probe(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])
    assert result.exit_code == 0

    mock_subproc = mock_subprocess_running_ps_and(
        mocker, "db:5432 - accepting connections"
    )

    result = runner.invoke(cli, ["probe", "check"])
    assert result.exit_code == 0
    mock_subproc.assert_called()


@pytest.mark.docker
def test_check_prob_env_not_started(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["docker", "compose"],
            returncode=0,
            stdout="db:5432 - accepting connections",
            stderr="",
        ),
    )

    result = runner.invoke(cli, ["probe", "check"])
    assert result.exit_code != 0


@pytest.mark.docker
def test_check_probe_flag_verbose(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])
    assert result.exit_code == 0

    mock_subproc = mock_subprocess_running_ps_and(
        mocker, "db:5432 - accepting connections"
    )

    result = runner.invoke(cli, ["-v", "probe", "check"])
    assert result.exit_code == 0
    mock_subproc.assert_called()


@pytest.mark.docker
def test_check_probe_with_probe_tag(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])
    assert result.exit_code == 0

    mock_subproc = mock_subprocess_running_ps_and(
        mocker, "db:5432 - accepting connections"
    )

    result = runner.invoke(cli, ["probe", "check", "db-ready"])
    assert result.exit_code == 0
    mock_subproc.assert_called()


@pytest.mark.docker
def test_check_probe_with_missing_probe_tag(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_config = read_fixture("env_docker", "shpd.yaml")
    shpd_yaml.write_text(shpd_config)

    mock_subproc = mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])
    assert result.exit_code == 0

    mock_subprocess_running_ps_and(mocker, "db:5432 - accepting connections")

    result = runner.invoke(cli, ["probe", "check", "no-such-probe"])
    assert result.exit_code == 1
    assert "Probe 'no-such-probe' not found" in result.output


@pytest.mark.docker
def test_check_probe_timeout(
    shpd_conf: tuple[Path, Path],
    runner: CliRunner,
    mocker: MockerFixture,
):
    shpd_path = shpd_conf[0]
    shpd_path.mkdir(parents=True, exist_ok=True)
    shpd_yaml = shpd_path / ".shpd.yaml"
    shpd_yaml.write_text(read_fixture("env_docker", "shpd.yaml"))

    mock_subprocess_with_running_ps(mocker)

    result = runner.invoke(cli, ["env", "up"])
    assert result.exit_code == 0

    # 2) "check probe" triggers timeout
    mock_subproc = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        side_effect=subprocess.TimeoutExpired(
            cmd=["sh", "-c", "pg_isready"], timeout=1
        ),
    )

    result = runner.invoke(cli, ["probe", "check", "db-ready"])

    assert result.exit_code != 0
    mock_subproc.assert_called_once()


# ---------------------------------------------------------------------------
# get_volume_tar_streams
# ---------------------------------------------------------------------------


def _make_env_cfg_with_volumes(volumes: list[object]) -> object:
    return SimpleNamespace(
        tag="test-env",
        services=[],
        volumes=volumes,
        status=SimpleNamespace(rendered_config=None),
    )


def _bind_vol(tag: str, device: str) -> object:
    return SimpleNamespace(
        tag=tag,
        driver="local",
        driver_opts={"type": "none", "o": "bind", "device": device},
        name=None,
        external="false",
        is_external=lambda: False,
    )


def _named_vol(tag: str) -> object:
    return SimpleNamespace(
        tag=tag,
        driver=None,
        driver_opts=None,
        name=None,
        external="false",
        is_external=lambda: False,
    )


def _nfs_vol(tag: str) -> object:
    return SimpleNamespace(
        tag=tag,
        driver="local",
        driver_opts={"type": "nfs", "o": "addr=10.0.0.2", "device": ":/data"},
        name=None,
        external="false",
        is_external=lambda: False,
    )


def _external_vol(tag: str, name: str) -> object:
    return SimpleNamespace(
        tag=tag,
        driver=None,
        driver_opts=None,
        name=name,
        external="true",
        is_external=lambda: True,
    )


@pytest.mark.env
def test_volumes_need_elevated_permissions_readable(
    mocker: MockerFixture,
) -> None:
    """volumes_need_elevated_permissions returns False when all paths are readable."""
    env_cfg = _make_env_cfg_with_volumes([_bind_vol("db_data", "/data/db")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mocker.patch.object(env, "_is_path_tree_readable", return_value=True)
    assert env.volumes_need_elevated_permissions() is False


@pytest.mark.env
def test_volumes_need_elevated_permissions_unreadable(
    mocker: MockerFixture,
) -> None:
    """volumes_need_elevated_permissions returns True when a path is unreadable."""
    env_cfg = _make_env_cfg_with_volumes([_bind_vol("db_data", "/data/db")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mocker.patch.object(env, "_is_path_tree_readable", return_value=False)
    assert env.volumes_need_elevated_permissions() is True


@pytest.mark.env
def test_volume_streams_empty(mocker: MockerFixture) -> None:
    """No volumes → empty list returned."""
    env_cfg = _make_env_cfg_with_volumes([])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    assert env.get_volume_tar_streams() == []


@pytest.mark.env
def test_volume_streams_bind_mount_readable(mocker: MockerFixture) -> None:
    """Bind-mount whose path is readable → ``tar -cC`` (no sudo)."""
    env_cfg = _make_env_cfg_with_volumes([_bind_vol("db_data", "/data/db")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)

    mocker.patch.object(env, "_is_path_tree_readable", return_value=True)
    mock_popen = mocker.patch(
        "docker.docker_compose_env.subprocess.Popen",
        return_value=mocker.Mock(stdout=mocker.Mock()),
    )

    streams = env.get_volume_tar_streams()

    assert len(streams) == 1
    tag, _ = streams[0]
    assert tag == "db_data"
    cmd = mock_popen.call_args[0][0]
    assert cmd == ["tar", "-cC", "/data/db", "."]


@pytest.mark.env
def test_volume_streams_bind_mount_sudo(mocker: MockerFixture) -> None:
    """Bind-mount with unreadable path and allow_sudo=True → ``sudo tar -cC``."""
    env_cfg = _make_env_cfg_with_volumes([_bind_vol("db_data", "/data/db")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)

    mocker.patch.object(env, "_is_path_tree_readable", return_value=False)
    mock_popen = mocker.patch(
        "docker.docker_compose_env.subprocess.Popen",
        return_value=mocker.Mock(stdout=mocker.Mock()),
    )

    streams = env.get_volume_tar_streams(allow_sudo=True)

    assert len(streams) == 1
    tag, _ = streams[0]
    assert tag == "db_data"
    cmd = mock_popen.call_args[0][0]
    assert cmd == ["sudo", "tar", "-cC", "/data/db", "."]


@pytest.mark.env
def test_volume_streams_named_volume(mocker: MockerFixture) -> None:
    """Named volume → ``docker run --rm -v <env>_<tag>:/mnt``.

    Compose project-prefixes non-external volume names by default (every
    compose invocation in this class runs with ``-p envCfg.tag``), so the
    real Docker volume is ``<env.tag>_<vol.tag>``, not the bare tag.
    """
    env_cfg = _make_env_cfg_with_volumes([_named_vol("uploads")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mocker.patch.object(env, "_docker_volume_exists", return_value=True)

    mock_popen = mocker.patch(
        "docker.docker_compose_env.subprocess.Popen",
        return_value=mocker.Mock(stdout=mocker.Mock()),
    )

    streams = env.get_volume_tar_streams()

    assert len(streams) == 1
    tag, _ = streams[0]
    assert tag == "uploads"
    cmd = mock_popen.call_args[0][0]
    assert "docker" in cmd
    assert "test-env_uploads:/mnt" in cmd


@pytest.mark.env
def test_resolved_volume_name_prefixes_non_external(
    mocker: MockerFixture,
) -> None:
    """Non-external volumes resolve to Compose's default project-scoped
    name (``<env.tag>_<vol.tag>``), matching what ``docker compose -p
    envCfg.tag`` actually creates for a volume with no explicit ``name:``.
    """
    env_cfg = _make_env_cfg_with_volumes([_named_vol("uploads")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    assert env._resolved_volume_name(_named_vol("uploads")) == (
        "test-env_uploads"
    )


@pytest.mark.env
def test_resolved_volume_name_external_uses_own_name(
    mocker: MockerFixture,
) -> None:
    """External volumes are never prefixed — they use their own name."""
    env_cfg = _make_env_cfg_with_volumes([])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    assert (
        env._resolved_volume_name(_external_vol("ext_vol", "prod_db_backup"))
        == "prod_db_backup"
    )


@pytest.mark.env
def test_volume_streams_external_volume(mocker: MockerFixture) -> None:
    """External volume uses ``vol.name`` (not tag) for the docker run volume arg."""
    env_cfg = _make_env_cfg_with_volumes(
        [_external_vol("ext_vol", "prod_db_backup")]
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mocker.patch.object(env, "_docker_volume_exists", return_value=True)

    mock_popen = mocker.patch(
        "docker.docker_compose_env.subprocess.Popen",
        return_value=mocker.Mock(stdout=mocker.Mock()),
    )

    streams = env.get_volume_tar_streams()

    assert len(streams) == 1
    tag, _ = streams[0]
    assert tag == "ext_vol"
    cmd = mock_popen.call_args[0][0]
    assert "prod_db_backup:/mnt" in cmd


@pytest.mark.env
def test_volume_streams_skip_network_and_missing_volumes(
    mocker: MockerFixture,
) -> None:
    """NFS-share mounts are never archived, and a named volume Docker does
    not know is skipped instead of being auto-created by ``docker run``."""
    env_cfg = _make_env_cfg_with_volumes(
        [_nfs_vol("nfs_root"), _named_vol("uploads")]
    )
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mock_run = mocker.patch(
        "docker.docker_compose_env.subprocess.run",
        return_value=mocker.Mock(returncode=1),
    )
    mock_popen = mocker.patch("docker.docker_compose_env.subprocess.Popen")

    assert env.get_volume_tar_streams() == []

    mock_popen.assert_not_called()
    mock_run.assert_called_once()
    assert mock_run.call_args[0][0] == [
        "docker",
        "volume",
        "inspect",
        "test-env_uploads",
    ]


# ---------------------------------------------------------------------------
# remove_local_volumes
# ---------------------------------------------------------------------------


@pytest.mark.env
def test_remove_local_volumes_bind_mount(mocker: MockerFixture) -> None:
    """Bind-mount volumes are removed via Util.delete_dir."""
    env_cfg = _make_env_cfg_with_volumes([_bind_vol("db_data", "/data/db")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mock_delete = mocker.patch("docker.docker_compose_env.Util.delete_dir")
    mocker.patch(
        "docker.docker_compose_env.Util.translate_host_path",
        side_effect=lambda p: p,
    )

    env.remove_local_volumes()

    mock_delete.assert_called_once_with("/data/db")


@pytest.mark.env
def test_remove_local_volumes_named_volume(mocker: MockerFixture) -> None:
    """Named volumes are removed via ``docker volume rm --force``."""
    env_cfg = _make_env_cfg_with_volumes([_named_vol("uploads")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mock_run = mocker.patch("docker.docker_compose_env.subprocess.run")

    env.remove_local_volumes()

    mock_run.assert_called_once()
    cmd = mock_run.call_args[0][0]
    assert cmd == ["docker", "volume", "rm", "--force", "test-env_uploads"]


@pytest.mark.env
def test_remove_local_volumes_no_volumes(mocker: MockerFixture) -> None:
    """No-op when the environment has no volumes."""
    env_cfg = _make_env_cfg_with_volumes([])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mock_run = mocker.patch("docker.docker_compose_env.subprocess.run")
    mock_delete = mocker.patch("docker.docker_compose_env.Util.delete_dir")

    env.remove_local_volumes()

    mock_run.assert_not_called()
    mock_delete.assert_not_called()


# ---------------------------------------------------------------------------
# restore_local_volumes
# ---------------------------------------------------------------------------


@pytest.mark.env
def test_restore_local_volumes_named_volume(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    """Named volume is created and populated from snapshot dir."""
    vol_src = tmp_path / "volumes" / "uploads"
    vol_src.mkdir(parents=True)
    env_cfg = _make_env_cfg_with_volumes([_named_vol("uploads")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mocker.patch.object(env, "get_path", return_value=str(tmp_path))
    mock_run = mocker.patch("docker.docker_compose_env.subprocess.run")

    env.restore_local_volumes()

    assert mock_run.call_count == 2
    first_cmd = mock_run.call_args_list[0][0][0]
    assert first_cmd == ["docker", "volume", "create", "test-env_uploads"]
    second_cmd = mock_run.call_args_list[1][0][0]
    assert "busybox:stable-glibc" in second_cmd


@pytest.mark.env
def test_restore_local_volumes_missing_src_warns(
    mocker: MockerFixture, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Missing snapshot directory logs a warning and skips restore."""
    env_cfg = _make_env_cfg_with_volumes([_named_vol("uploads")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mocker.patch.object(env, "get_path", return_value=str(tmp_path))
    mock_run = mocker.patch("docker.docker_compose_env.subprocess.run")

    with caplog.at_level(logging.WARNING):
        env.restore_local_volumes()

    mock_run.assert_not_called()
    assert any("missing" in r.message.lower() for r in caplog.records)


@pytest.mark.env
def test_restore_local_volumes_docker_error_raises(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    """CalledProcessError from docker is re-raised as RuntimeError."""
    vol_src = tmp_path / "volumes" / "uploads"
    vol_src.mkdir(parents=True)
    env_cfg = _make_env_cfg_with_volumes([_named_vol("uploads")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mocker.patch.object(env, "get_path", return_value=str(tmp_path))
    mocker.patch(
        "docker.docker_compose_env.subprocess.run",
        side_effect=subprocess.CalledProcessError(1, "docker"),
    )

    with pytest.raises(RuntimeError, match="Failed to restore Docker volume"):
        env.restore_local_volumes()


@pytest.mark.env
def test_restore_local_volumes_skips_network_mounts(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    """NFS-share mounts are not recreated as plain local volumes."""
    (tmp_path / "volumes" / "nfs_root").mkdir(parents=True)
    env_cfg = _make_env_cfg_with_volumes([_nfs_vol("nfs_root")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mocker.patch.object(env, "get_path", return_value=str(tmp_path))
    mock_run = mocker.patch("docker.docker_compose_env.subprocess.run")

    env.restore_local_volumes()

    mock_run.assert_not_called()


@pytest.mark.env
def test_restore_local_volumes_skips_bind_mounts(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    """Bind-mount volumes are always skipped during restore."""
    env_cfg = _make_env_cfg_with_volumes([_bind_vol("db_data", "/data/db")])
    env = DockerComposeEnv(mocker.Mock(), mocker.Mock(), env_cfg)
    mocker.patch.object(env, "get_path", return_value=str(tmp_path))
    mock_run = mocker.patch("docker.docker_compose_env.subprocess.run")

    env.restore_local_volumes()

    mock_run.assert_not_called()
