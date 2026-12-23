# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.


import os
import subprocess
from copy import deepcopy
from pathlib import Path
from typing import Any, cast
from unittest.mock import mock_open, patch

import pytest
import yaml
from pytest_mock import MockerFixture
from test_util import (
    add_container_field_defaults,
    read_fixture,
)

from config import (
    Config,
    ConfigMng,
    EndpointCfg,
    EnvTemplateFragmentCfg,
    FragmentRefCfg,
    RemoteCfg,
    RemoteChunkCfg,
    ServiceTemplateRefCfg,
    parse_config,
    parse_plugin_descriptor,
)
from docker import DockerComposeEnv, DockerComposeSvc
from factory import ShpdEnvironmentFactory, ShpdServiceFactory
from ingress import allocate_ports
from util import Constants


def _load_config_manager(mocker: MockerFixture) -> ConfigMng:
    values = read_fixture("cfg", "values.conf")
    config_yaml = read_fixture("cfg", "shpd.yaml")

    mock_open1 = mock_open(read_data=values)
    mock_open2 = mock_open(read_data=config_yaml)

    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )

    cMng = ConfigMng(".shpd.conf")
    cMng.load()
    return cMng


@pytest.mark.cfg
def test_load_config(mocker: MockerFixture):
    """Test regular parsing"""

    mocker.patch.dict(
        os.environ,
        {
            "ora_container_name": "ora-cnt-1",
            "ora_hostname": "ora-host",
        },
    )

    values = read_fixture("cfg", "values.conf")
    config_yaml = read_fixture("cfg", "shpd.yaml")

    mock_open1 = mock_open(read_data=values)
    mock_open2 = mock_open(read_data=config_yaml)

    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )

    cMng = ConfigMng(".shpd.conf")
    config: Config = cMng.load_config()
    config.set_resolved()

    env_templates = config.env_templates
    assert env_templates and env_templates[0].tag == "default"
    assert env_templates[0].factory == "docker-compose"
    assert env_templates[0].service_templates
    assert env_templates[0].service_templates[0].tag == "service-default"
    assert env_templates[0].service_templates[0].template == "default"
    assert env_templates[0].networks
    assert env_templates[0].networks[0].tag == "shpdnet"
    assert env_templates[0].networks[0].name == "envnet"
    assert env_templates[0].networks[0].is_external()
    assert env_templates[0].volumes
    assert env_templates[0].volumes[0].tag == "app_data"
    assert env_templates[0].volumes[0].driver == "local"
    assert not env_templates[0].volumes[0].is_external()
    assert env_templates[0].volumes[0].driver_opts
    assert env_templates[0].volumes[0].driver_opts["device"] == "/srv/data"

    service_templates = config.service_templates
    assert service_templates and service_templates[0].tag == "oracle"
    assert service_templates[0].factory == "docker"
    assert service_templates[0].containers
    assert service_templates[0].containers[0].tag == "container-ora"
    assert service_templates[0].containers[0].image == (
        "ghcr.io/MoonyFringers/shepherd/oracle:19.3.0.0_TZ40"
    )
    assert service_templates[0].containers[0].build is None
    assert service_templates[0].containers[0].hostname == "ora-host"
    assert service_templates[0].containers[0].container_name == "ora-cnt-1"
    assert service_templates[0].containers[0].environment == []
    assert (
        service_templates[0].containers[0].ports
        and service_templates[0].containers[0].ports[0] == "1521:1521"
    )
    assert (
        service_templates[0].containers[0].volumes
        and service_templates[0].containers[0].volumes[0]
        == "app_data:/mnt/test"
    )
    assert (
        service_templates[0].properties
        and service_templates[0].properties["pump_dir_name"] == "PUMP_DIR"
    )
    assert service_templates[0].properties["root_db_name"] == "ORCLCDB"
    assert service_templates[0].properties["plug_db_name"] == "ORCLPDB1"
    assert service_templates[0].properties["sys_user"] == "sys"
    assert service_templates[0].properties["sys_psw"] == "sys"
    assert service_templates[0].properties["user"] == "docker"
    assert service_templates[0].properties["psw"] == "docker"
    assert service_templates[1].tag == "postgres"
    assert service_templates[1].factory == "docker"
    assert service_templates[1].containers
    assert service_templates[1].containers[0].image == (
        "ghcr.io/MoonyFringers/shepherd/postgres:17-3.5"
    )
    assert service_templates[1].containers[0].build
    assert service_templates[1].containers[0].build.context_path == (
        "${test_path}/envs/#{env.tag}/build"
    )
    assert service_templates[1].containers[0].build.dockerfile_path == (
        "${test_path}/envs/#{env.tag}/build/Dockerfile"
    )
    assert service_templates[1].containers[0].environment == []
    assert (
        service_templates[1].containers[0].ports
        and service_templates[1].containers[0].ports[0] == "5432:5432"
    )
    assert (
        service_templates[1].properties
        and service_templates[1].properties["sys_user"] == "sys"
    )
    assert service_templates[1].properties["sys_psw"] == "sys"
    assert service_templates[1].properties["user"] == "docker"
    assert service_templates[1].properties["psw"] == "docker"
    assert config.envs[0].template == "default"
    assert config.envs[0].factory == Constants.ENV_FACTORY_DEFAULT
    assert config.envs[0].tag == "sample-1"
    services = config.envs[0].services
    assert services and services[0].template == "postgres"
    assert services[0].factory == "docker"
    assert services[0].tag == "pg-1"
    assert services[0].containers
    assert services[0].containers[0].image == (
        "ghcr.io/MoonyFringers/shepherd/postgres:17-3.5"
    )
    properties = services[0].properties
    assert properties and properties["sys_user"] == "syspg1"
    assert properties["sys_psw"] == "syspg1"
    assert properties["user"] == "pg1"
    assert properties["psw"] == "pg1"
    upstreams = services[0].upstreams
    assert upstreams and upstreams[0].tag == "upstream-1"
    properties = upstreams[0].properties
    assert properties and properties["user"] == "pg1up"
    assert properties["psw"] == "pg1up"
    assert properties["host"] == "localhost"
    assert properties["port"] == "5432"
    assert properties["database"] == "d_pg1"
    assert properties["unix_user"] == "postgres"
    assert properties["dump_dir"] == "/dumps"
    assert upstreams[0].is_enabled()
    assert upstreams[1].tag == "upstream-2"
    properties = upstreams[1].properties
    assert properties and properties["user"] == "pg2up"
    assert properties["psw"] == "pg2up"
    assert properties["host"] == "moon"
    assert properties["port"] == "5432"
    assert properties["database"] == "d_pg2"
    assert properties["unix_user"] == "postgres"
    assert properties["dump_dir"] == "/dumps/2"
    assert not upstreams[1].is_enabled()
    assert services[1].template == "traefik"
    assert services[1].factory == "docker"
    assert services[2].template == "custom-1"
    assert services[2].tag == "primary"
    assert services[3].template == "nodejs"
    assert services[3].tag == "poke"
    assert services[3].containers
    environment = services[3].containers[0].environment
    assert environment and environment[0] == "USER=user"
    assert environment and environment[1] == "PSW=psw"
    ports = services[3].containers[0].ports
    assert config.envs[0].networks
    assert config.envs[0].networks[0].tag == "shpdnet"
    assert config.envs[0].networks[0].name == "envnet"
    assert config.envs[0].networks[0].is_external()
    assert config.envs[0].volumes
    assert config.envs[0].volumes[0].tag == "app_data"
    assert config.envs[0].volumes[0].driver == "local"
    assert not config.envs[0].volumes[0].is_external()

    assert ports and ports[0] == "3000:3000"
    assert config.templates_path == "${test_path}/templates"
    assert config.envs_path == "${test_path}/envs"
    assert config.plugins is not None
    assert config.plugins[0].id == "acme"
    assert config.plugins[0].enabled == "true"
    assert config.plugins[0].is_enabled() is True
    assert config.plugins[0].version == "1.2.3"
    assert config.plugins[0].config == {
        "region": "eu-west-1",
        "enabled_feature": True,
    }
    assert config.envs[0].status.active is True
    assert config.envs[0].status.rendered_config is None


_MINIMAL_VALUES = (
    "shpd_path=/tmp/shpd\n"
    "log_file=/tmp/shpd/shepctl.log\n"
    "log_level=WARNING\n"
    "log_stdout=false\n"
    "log_format=%(asctime)s - %(levelname)s - %(message)s\n"
)


def _load_config_with_yaml(
    mocker: MockerFixture, config_yaml: str, values: str = _MINIMAL_VALUES
) -> Config:
    mock_open1 = mock_open(read_data=values)
    mock_open2 = mock_open(read_data=config_yaml)
    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )
    cMng = ConfigMng(".shpd.conf")
    return cMng.load_config()


@pytest.mark.cfg
def test_container_endpoints_parse_and_resolve(mocker: MockerFixture):
    """`ContainerCfg.endpoints` (label + ${VAR}/#{ref}-resolvable url)
    parses and resolves like any other container field -- rendered by
    `environment/render.py`'s `build_env_status_tree` under that
    service, in both `env status` and `env up`'s completion display."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
service_templates:
  - tag: svc
    factory: docker
    containers:
      - tag: c
        image: nginx:latest
        endpoints:
          - label: http
            url: "https://app-#{env.tag}.${domain}"
            section: ingress
"""
    config = _load_config_with_yaml(
        mocker,
        config_yaml,
        values=_MINIMAL_VALUES + "domain=example.test\n",
    )
    config.set_resolved()

    assert config.service_templates
    endpoints = config.service_templates[0].containers[0].endpoints
    assert endpoints and len(endpoints) == 1
    assert endpoints[0].label == "http"
    assert endpoints[0].section == "ingress"
    # #{env.tag} only resolves once this container is nested under a
    # real EnvironmentCfg (the ref map is env-scoped) -- unresolved
    # here is correct; ${domain} still resolves via user_values.
    assert endpoints[0].url == "https://app-#{env.tag}.example.test"


@pytest.mark.cfg
def test_environment_ingress_ports_resolve_and_match_allocate_ports(
    mocker: MockerFixture,
):
    """`#{env.ingress_http_port}`/`#{env.ingress_https_port}` let a
    template embed the real, reachable ingress URL (including port --
    shepherd's traefik provider never publishes the conventional
    80/443, see `ingress.provider.allocate_ports`) in any
    `${VAR}`/`#{ref}`-resolvable field, without any plugin Python code.
    Deterministic and available without a `start()` having run in this
    process -- `EnvironmentCfg.ingress_http_port`/`ingress_https_port`
    are computed properties, not stored state."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs:
  - template: t
    factory: docker
    tag: e1
    status:
      active: true
    services:
      - tag: svc
        factory: docker
        template: t
        status:
          active: true
        containers:
          - tag: c
            image: nginx:latest
            environment:
              - "URL=https://svc-#{env.tag}.example.test:#{env.ingress_https_port}"
              - "HTTP_URL=http://svc-#{env.tag}.example.test:#{env.ingress_http_port}"
"""
    config = _load_config_with_yaml(mocker, config_yaml)
    config.set_resolved()

    env = config.envs[0]
    assert env.services
    environment = env.services[0].containers[0].environment
    assert environment

    http_port, https_port = allocate_ports("e1")
    assert env.ingress_http_port == str(http_port)
    assert env.ingress_https_port == str(https_port)
    assert environment[0] == (f"URL=https://svc-e1.example.test:{https_port}")
    assert environment[1] == (
        f"HTTP_URL=http://svc-e1.example.test:{http_port}"
    )


def test_plugin_config_resolves_template_placeholder(mocker: MockerFixture):
    """A plugin's own `config` values resolve ${VAR} placeholders in that
    plugin's service_templates, without a same-named shell/user_values
    variable (shepherd#278)."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
plugins:
  - id: acme
    enabled: true
    config:
      region: eu-west-1
service_templates:
  - tag: svc
    factory: docker
    containers:
      - tag: c
        image: nginx:latest
        build:
          context_path: ${region}
          dockerfile_path: ${region}/Dockerfile
"""
    config = _load_config_with_yaml(mocker, config_yaml)
    config.set_resolved()

    assert config.service_templates
    build = config.service_templates[0].containers[0].build
    assert build
    assert build.context_path == "eu-west-1"
    assert build.dockerfile_path == "eu-west-1/Dockerfile"


@pytest.mark.cfg
def test_build_args_parse_and_resolve(mocker: MockerFixture):
    """`ContainerCfg.build.args` ("KEY=VALUE" `docker build --build-arg`
    entries) parses and resolves like `environment`/`labels` -- a value
    can be a static literal or a dynamic ref (e.g. `#{host.uid}`)."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
service_templates:
  - tag: svc
    factory: docker
    containers:
      - tag: c
        image: nginx:latest
        build:
          context_path: .
          dockerfile_path: Dockerfile
          args:
            - "UID=#{host.uid}"
            - "GID=1000"
"""
    config = _load_config_with_yaml(mocker, config_yaml)
    config.set_resolved()

    assert config.service_templates
    build = config.service_templates[0].containers[0].build
    assert build and build.args
    assert build.args[0] == f"UID={os.getuid()}"
    assert build.args[1] == "GID=1000"


@pytest.mark.cfg
def test_host_uid_gid_refs_resolve_anywhere(mocker: MockerFixture):
    """`#{host.uid}`/`#{host.gid}` resolve to the invoking process's real
    uid/gid in any `${VAR}`/`#{ref}`-resolvable field, not just
    `build.args` -- it's a pure computed pseudo-root, not scoped to one
    field type."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
service_templates:
  - tag: svc
    factory: docker
    containers:
      - tag: c
        image: nginx:latest
        environment:
          - "OWNER=#{host.uid}:#{host.gid}"
"""
    config = _load_config_with_yaml(mocker, config_yaml)
    config.set_resolved()

    assert config.service_templates
    environment = config.service_templates[0].containers[0].environment
    assert environment == [f"OWNER={os.getuid()}:{os.getgid()}"]


@pytest.mark.cfg
def test_plugin_dir_var_is_auto_injected_per_plugin(mocker: MockerFixture):
    """`${<plugin-id>_dir}` is auto-injected (never user-declared) for
    every installed plugin, namespaced by id so it can't collide across
    plugins the way a bare `${plugin_dir}` would -- lets a plugin anchor
    `build.dockerfile_path`/`context_path` under its own install
    directory without a hand-supplied absolute host path."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
plugins:
  - id: acme-plugin
    enabled: true
service_templates:
  - tag: svc
    factory: docker
    containers:
      - tag: c
        image: nginx:latest
        build:
          context_path: ${acme-plugin_dir}/docker
          dockerfile_path: ${acme-plugin_dir}/docker/Dockerfile
"""
    config = _load_config_with_yaml(mocker, config_yaml)
    config.set_resolved()

    assert config.service_templates
    build = config.service_templates[0].containers[0].build
    assert build
    assert build.context_path == "/tmp/shpd/plugins/acme-plugin/docker"
    assert (
        build.dockerfile_path
        == "/tmp/shpd/plugins/acme-plugin/docker/Dockerfile"
    )


@pytest.mark.cfg
def test_envs_path_is_exposed_as_template_var(mocker: MockerFixture):
    """`${envs_path}` resolves to shepherd's own per-environment root, so a
    service_template can anchor persistent host state under
    `${envs_path}/#{env.tag}/...` instead of requiring a hand-supplied
    absolute host path in an environment's `config:` block."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
service_templates:
  - tag: svc
    factory: docker
    containers:
      - tag: c
        image: nginx:latest
        volumes:
          - ${envs_path}/storage:/data
"""
    config = _load_config_with_yaml(mocker, config_yaml)
    config.set_resolved()

    assert config.envs_path == "/tmp/shpd/envs"
    assert config.service_templates
    volumes = config.service_templates[0].containers[0].volumes
    assert volumes and volumes[0] == "/tmp/shpd/envs/storage:/data"


@pytest.mark.cfg
def test_envs_path_var_not_shadowed_by_stale_user_values(mocker: MockerFixture):
    """A real `~/.shpd.conf` already defines its own `envs_path` (see
    `DEFAULT_SHPD_VALUES_TEMPLATE`), raw and never tilde-expanded --
    `_resolve_str.var_repl` checks `user_values` before the resolver
    mapping, so that stale, unexpanded entry must not shadow the
    properly resolved `${envs_path}` this feature exposes."""

    values = (
        "shpd_path=~/shpd\n"
        "templates_path=${shpd_path}/templates\n"
        "envs_path=${shpd_path}/envs\n"
        "log_file=${shpd_path}/shepctl.log\n"
        "log_level=WARNING\n"
        "log_stdout=false\n"
        "log_format=%(asctime)s - %(levelname)s - %(message)s\n"
    )
    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
service_templates:
  - tag: svc
    factory: docker
    containers:
      - tag: c
        image: nginx:latest
        volumes:
          - ${envs_path}/storage:/data
"""
    config = _load_config_with_yaml(mocker, config_yaml, values=values)
    config.set_resolved()

    expected = os.path.expanduser("~/shpd/envs")
    assert config.envs_path == expected
    volumes = config.service_templates[0].containers[0].volumes
    assert volumes and volumes[0] == f"{expected}/storage:/data"
    assert "~" not in volumes[0]


@pytest.mark.cfg
def test_env_values_file_overrides_global_user_values(tmp_path: Path):
    """`envs_path/<tag>/.shpd.values` is the per-environment analogue of
    `~/.shpd.values` -- an override layer *above* the global values file
    (not merely the environment's own `config:` block), scoped to that
    environment's subtree only. Uses real files (no mocking) since the
    feature is filesystem-driven by design."""

    shpd_path = tmp_path / "shpd"
    shpd_path.mkdir()
    (shpd_path / "envs" / "myenv").mkdir(parents=True)

    conf_file = tmp_path / ".shpd.conf"
    conf_file.write_text(
        f"shpd_path={shpd_path}\n"
        "templates_path=${shpd_path}/templates\n"
        "envs_path=${shpd_path}/envs\n"
        f"log_file={shpd_path}/shepctl.log\n"
        "log_level=WARNING\n"
        "log_stdout=false\n"
        "log_format=%(asctime)s - %(levelname)s - %(message)s\n"
        "region=global-region\n"
    )

    (shpd_path / "envs" / "myenv" / ".shpd.values").write_text(
        "region=env-region\n"
    )

    (shpd_path / ".shpd.yaml").write_text("""
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs:
  - template: default
    factory: docker
    tag: myenv
    services:
      - tag: svc
        factory: docker
        template: svc
        containers:
          - tag: c
            image: nginx:latest
            environment:
              - REGION=${region}
        status:
          active: true
          rendered_config: null
    status:
      active: true
      rendered_config: null
  - template: default
    factory: docker
    tag: other
    services:
      - tag: svc
        factory: docker
        template: svc
        containers:
          - tag: c
            image: nginx:latest
            environment:
              - REGION=${region}
        status:
          active: true
          rendered_config: null
    status:
      active: true
      rendered_config: null
""")

    cMng = ConfigMng(str(conf_file))
    config = cMng.load_config()
    config.set_resolved()

    assert config.envs
    myenv = next(e for e in config.envs if e.tag == "myenv")
    other = next(e for e in config.envs if e.tag == "other")
    assert myenv.services
    assert other.services

    myenv_env = myenv.services[0].containers[0].environment
    other_env = other.services[0].containers[0].environment
    assert myenv_env and myenv_env[0] == "REGION=env-region"
    assert other_env and other_env[0] == "REGION=global-region"


@pytest.mark.cfg
def test_env_values_file_absent_falls_back_to_global(tmp_path: Path):
    """No per-environment values file is the common case -- the
    environment's subtree keeps resolving against the global
    `~/.shpd.values`."""

    shpd_path = tmp_path / "shpd"
    shpd_path.mkdir()

    conf_file = tmp_path / ".shpd.conf"
    conf_file.write_text(
        f"shpd_path={shpd_path}\n"
        "templates_path=${shpd_path}/templates\n"
        "envs_path=${shpd_path}/envs\n"
        f"log_file={shpd_path}/shepctl.log\n"
        "log_level=WARNING\n"
        "log_stdout=false\n"
        "log_format=%(asctime)s - %(levelname)s - %(message)s\n"
        "region=global-region\n"
    )

    (shpd_path / ".shpd.yaml").write_text("""
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs:
  - template: default
    factory: docker
    tag: myenv
    services:
      - tag: svc
        factory: docker
        template: svc
        containers:
          - tag: c
            image: nginx:latest
            environment:
              - REGION=${region}
        status:
          active: true
          rendered_config: null
    status:
      active: true
      rendered_config: null
""")

    cMng = ConfigMng(str(conf_file))
    config = cMng.load_config()
    config.set_resolved()

    assert config.envs
    myenv = config.envs[0]
    assert myenv.env_values is None
    assert myenv.services
    environment = myenv.services[0].containers[0].environment
    assert environment and environment[0] == "REGION=global-region"


@pytest.mark.cfg
def test_user_values_override_plugin_config(mocker: MockerFixture):
    """A user_values entry with the same key takes precedence over a
    plugin's `config` value on collision."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
plugins:
  - id: acme
    enabled: true
    config:
      region: eu-west-1
service_templates:
  - tag: svc
    factory: docker
    containers:
      - tag: c
        image: nginx:latest
        build:
          context_path: ${region}
          dockerfile_path: ${region}/Dockerfile
"""
    values = _MINIMAL_VALUES + "region=us-east-1\n"
    config = _load_config_with_yaml(mocker, config_yaml, values)
    config.set_resolved()

    build = config.service_templates[0].containers[0].build
    assert build
    assert build.context_path == "us-east-1"


@pytest.mark.cfg
def test_plugin_config_resolution_no_plugins(mocker: MockerFixture):
    """No plugins/config present: resolution behaves exactly as before,
    falling back to the environment variable."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
service_templates:
  - tag: svc
    factory: docker
    containers:
      - tag: c
        image: nginx:latest
        build:
          context_path: ${SOME_ENV_ONLY_VAR}
          dockerfile_path: ${SOME_ENV_ONLY_VAR}/Dockerfile
"""
    mocker.patch.dict(os.environ, {"SOME_ENV_ONLY_VAR": "from-env"})
    config = _load_config_with_yaml(mocker, config_yaml)
    config.set_resolved()

    build = config.service_templates[0].containers[0].build
    assert build
    assert build.context_path == "from-env"


def _load_config_manager_with_yaml(
    mocker: MockerFixture, config_yaml: str, values: str = _MINIMAL_VALUES
) -> ConfigMng:
    mock_open1 = mock_open(read_data=values)
    mock_open2 = mock_open(read_data=config_yaml)
    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )
    cMng = ConfigMng(".shpd.conf")
    cMng.load()
    return cMng


@pytest.mark.cfg
def test_set_plugin_config_value_persists(mocker: MockerFixture):
    """A plugin can persist a value into its own config block via
    ConfigMng.set_plugin_config_value (shepherd#280)."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
plugins:
  - id: acme
    enabled: true
    config:
      region: eu-west-1
"""
    cMng = _load_config_manager_with_yaml(mocker, config_yaml)
    store_mock = mocker.patch.object(cMng, "store")

    plugin = cMng.set_plugin_config_value("acme", "backend_path", "/srv/app")

    assert plugin.config == {
        "region": "eu-west-1",
        "backend_path": "/srv/app",
    }
    assert cMng.get_plugin("acme")
    assert cMng.get_plugin("acme").config == plugin.config  # type: ignore
    store_mock.assert_called_once()


@pytest.mark.cfg
def test_set_plugin_config_value_creates_config_dict_when_none(
    mocker: MockerFixture,
):
    """A plugin with no config block yet gets one created on first write."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
plugins:
  - id: acme
    enabled: true
"""
    cMng = _load_config_manager_with_yaml(mocker, config_yaml)
    mocker.patch.object(cMng, "store")

    plugin = cMng.set_plugin_config_value("acme", "backend_path", "/srv/app")

    assert plugin.config == {"backend_path": "/srv/app"}


@pytest.mark.cfg
def test_set_plugin_config_value_preserves_other_placeholders(
    mocker: MockerFixture,
):
    """Writing one key must not bake other keys' live ${VAR}
    substitutions into the stored config as literals."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
plugins:
  - id: acme
    enabled: true
    config:
      home_ref: ${MY_HOME}
"""
    mocker.patch.dict(os.environ, {"MY_HOME": "/actual/home/value"})
    cMng = _load_config_manager_with_yaml(mocker, config_yaml)
    mocker.patch.object(cMng, "store")

    plugin = cMng.set_plugin_config_value("acme", "new_key", "new_val")

    # The raw (unresolved) stored value is what store()/cfg_asdict would
    # persist — must keep the placeholder, not the live-resolved value.
    assert vars(plugin)["config"] == {
        "home_ref": "${MY_HOME}",
        "new_key": "new_val",
    }
    # The returned object stays live/resolved for normal callers.
    assert cMng.config.is_resolved()
    assert plugin.config == {
        "home_ref": "/actual/home/value",
        "new_key": "new_val",
    }


@pytest.mark.cfg
def test_set_plugin_config_value_keeps_unresolved_state(
    mocker: MockerFixture,
):
    """If the tree was already unresolved before the call, it must stay
    unresolved afterwards, not flip to resolved as a side effect."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
plugins:
  - id: acme
    enabled: true
    config:
      region: eu-west-1
"""
    cMng = _load_config_manager_with_yaml(mocker, config_yaml)
    mocker.patch.object(cMng, "store")
    cMng.config.set_unresolved()

    cMng.set_plugin_config_value("acme", "backend_path", "/srv/app")

    assert not cMng.config.is_resolved()


@pytest.mark.cfg
def test_set_plugin_config_value_unknown_plugin_raises(mocker: MockerFixture):
    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
"""
    cMng = _load_config_manager_with_yaml(mocker, config_yaml)
    mocker.patch.object(cMng, "store")

    with pytest.raises(ValueError):
        cMng.set_plugin_config_value("missing", "key", "value")

    assert cMng.config.is_resolved()


@pytest.mark.cfg
def test_environment_config_overrides_plugin_config(mocker: MockerFixture):
    """An environment's own `config` overrides its plugin's `config`
    default when resolving ${VAR} placeholders within that environment's
    own subtree (shepherd#281)."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
plugins:
  - id: acme
    enabled: true
    config:
      region: eu-west-1
envs:
  - tag: my-env
    template: t
    factory: f
    status: {}
    config:
      region: us-east-1
    services:
      - tag: svc
        factory: docker
        template: svc-template
        status: {}
        containers:
          - tag: c
            image: nginx:latest
            build:
              context_path: ${region}
              dockerfile_path: ${region}/Dockerfile
"""
    config = _load_config_with_yaml(mocker, config_yaml)
    config.set_resolved()

    build = config.envs[0].services[0].containers[0].build
    assert build
    assert build.context_path == "us-east-1"


@pytest.mark.cfg
def test_environment_without_config_falls_back_to_plugin_config(
    mocker: MockerFixture,
):
    """An environment with no `config` block resolves against its
    plugin's `config` default, unchanged (regression guard)."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
plugins:
  - id: acme
    enabled: true
    config:
      region: eu-west-1
envs:
  - tag: my-env
    template: t
    factory: f
    status: {}
    services:
      - tag: svc
        factory: docker
        template: svc-template
        status: {}
        containers:
          - tag: c
            image: nginx:latest
            build:
              context_path: ${region}
              dockerfile_path: ${region}/Dockerfile
"""
    config = _load_config_with_yaml(mocker, config_yaml)
    config.set_resolved()

    build = config.envs[0].services[0].containers[0].build
    assert build
    assert build.context_path == "eu-west-1"


@pytest.mark.cfg
def test_user_values_override_environment_config(mocker: MockerFixture):
    """`user_values` still wins over an environment's own `config` value
    on collision — the override escape hatch stays final."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
plugins:
  - id: acme
    enabled: true
    config:
      region: eu-west-1
envs:
  - tag: my-env
    template: t
    factory: f
    status: {}
    config:
      region: us-east-1
    services:
      - tag: svc
        factory: docker
        template: svc-template
        status: {}
        containers:
          - tag: c
            image: nginx:latest
            build:
              context_path: ${region}
              dockerfile_path: ${region}/Dockerfile
"""
    values = _MINIMAL_VALUES + "region=ap-south-1\n"
    config = _load_config_with_yaml(mocker, config_yaml, values)
    config.set_resolved()

    build = config.envs[0].services[0].containers[0].build
    assert build
    assert build.context_path == "ap-south-1"


@pytest.mark.cfg
def test_set_environment_config_value_persists(mocker: MockerFixture):
    """A plugin can persist a value into a specific environment's own
    config block via ConfigMng.set_environment_config_value
    (shepherd#281)."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs:
  - tag: my-env
    template: t
    factory: f
    status: {}
    config:
      region: eu-west-1
"""
    cMng = _load_config_manager_with_yaml(mocker, config_yaml)
    store_mock = mocker.patch.object(cMng, "store")

    env = cMng.set_environment_config_value(
        "my-env", "backend_path", "/srv/app"
    )

    assert env.config == {"region": "eu-west-1", "backend_path": "/srv/app"}
    store_mock.assert_called_once()
    assert cMng.config.is_resolved()


@pytest.mark.cfg
def test_set_environment_config_value_preserves_other_placeholders(
    mocker: MockerFixture,
):
    """Writing one key must not bake other keys' live ${VAR}
    substitutions into the stored config as literals."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs:
  - tag: my-env
    template: t
    factory: f
    status: {}
    config:
      home_ref: ${MY_HOME}
"""
    mocker.patch.dict(os.environ, {"MY_HOME": "/actual/home/value"})
    cMng = _load_config_manager_with_yaml(mocker, config_yaml)
    mocker.patch.object(cMng, "store")

    env = cMng.set_environment_config_value("my-env", "new_key", "new_val")

    assert vars(env)["config"] == {
        "home_ref": "${MY_HOME}",
        "new_key": "new_val",
    }
    assert cMng.config.is_resolved()


@pytest.mark.cfg
def test_set_environment_config_value_keeps_unresolved_state(
    mocker: MockerFixture,
):
    """If the tree was already unresolved before the call, it must stay
    unresolved afterwards, not flip to resolved as a side effect."""

    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs:
  - tag: my-env
    template: t
    factory: f
    status: {}
    config:
      region: eu-west-1
"""
    cMng = _load_config_manager_with_yaml(mocker, config_yaml)
    mocker.patch.object(cMng, "store")
    cMng.config.set_unresolved()

    cMng.set_environment_config_value("my-env", "backend_path", "/srv/app")

    assert not cMng.config.is_resolved()


@pytest.mark.cfg
def test_set_environment_config_value_unknown_env_raises(
    mocker: MockerFixture,
):
    config_yaml = """
templates_path: ${shpd_path}/templates
envs_path: ${shpd_path}/envs
envs: []
"""
    cMng = _load_config_manager_with_yaml(mocker, config_yaml)
    mocker.patch.object(cMng, "store")

    with pytest.raises(ValueError):
        cMng.set_environment_config_value("missing", "key", "value")

    assert cMng.config.is_resolved()


@pytest.mark.cfg
def test_core_canonical_template_lookup(mocker: MockerFixture):
    cMng = _load_config_manager(mocker)

    env_template = cMng.get_environment_template("default")
    assert env_template is not None
    assert cMng.get_environment_template("core/default") == env_template

    svc_template = cMng.get_service_template("oracle")
    assert svc_template is not None
    assert cMng.get_service_template("core/oracle") == svc_template

    assert cMng.get_service_template_path("oracle") == os.path.join(
        cMng.config.templates_path,
        Constants.SVC_TEMPLATES_DIR,
        "oracle",
    )
    assert cMng.get_service_template_path("core/oracle") == os.path.join(
        cMng.config.templates_path,
        Constants.SVC_TEMPLATES_DIR,
        "oracle",
    )


@pytest.mark.cfg
def test_core_canonical_factory_dispatch(mocker: MockerFixture):
    cMng = _load_config_manager(mocker)
    svc_factory = ShpdServiceFactory(cMng)
    env_factory = ShpdEnvironmentFactory(cMng, svc_factory)

    env_template = deepcopy(cMng.get_environment_template("default"))
    assert env_template is not None
    env_template.factory = cMng.get_canonical_env_factory_id(
        Constants.ENV_FACTORY_DEFAULT
    )

    service_template = cMng.get_service_template("oracle")
    assert service_template is not None
    service_cfg = cMng.svc_cfg_from_service_template(
        service_template, "svc-core", None
    )
    service_cfg.factory = cMng.get_canonical_svc_factory_id(
        Constants.SVC_FACTORY_DEFAULT
    )

    env_cfg = deepcopy(cMng.config.envs[0])

    assert isinstance(
        env_factory.new_environment(env_template, "sample-core"),
        DockerComposeEnv,
    )
    assert isinstance(
        svc_factory.new_service_from_cfg(env_cfg, service_cfg),
        DockerComposeSvc,
    )


@pytest.mark.cfg
def test_load_user_values_file_not_found(mocker: MockerFixture):
    """Test file_values_path does not exist"""

    mock_open1 = mock_open(read_data="{}")
    mocker.patch(
        "builtins.open",
        side_effect=[OSError("File not found"), mock_open1.return_value],
    )

    with pytest.raises(SystemExit) as exc_info:
        ConfigMng(".shpd.conf")
        assert exc_info.value.code == 1


@pytest.mark.cfg
def test_load_invalid_user_values(mocker: MockerFixture):
    """Test invalid user values"""

    mock_open1 = mock_open(read_data="key")
    mock_open2 = mock_open(read_data="{}")

    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )

    with pytest.raises(SystemExit) as exc_info:
        ConfigMng(".shpd.conf")
        assert exc_info.value.code == 1


@pytest.mark.cfg
def test_store_config_with_real_files():
    """Test storing config using real files in ./"""

    try:
        with (
            open(".shpd.yaml", "w") as config_file,
            open(".shpd.conf", "w") as values_file,
        ):
            values = read_fixture("cfg", "values.conf")
            config_yaml = read_fixture("cfg", "shpd.yaml")
            config_file.write(config_yaml)
            values_file.write(values.replace("${test_path}", "."))

        cMng = ConfigMng(values_file.name)
        config: Config = cMng.load_config()
        cMng.store_config(config)

        with open(".shpd.yaml", "r") as output_file:
            content = output_file.read()
            y1: str = yaml.dump(yaml.safe_load(content), sort_keys=True)
            expected = yaml.safe_load(config_yaml)
            expected.setdefault("env_template_fragments", None)
            expected.setdefault("remotes", None)
            for item in expected.get("env_templates", []):
                item.setdefault("ready", None)
                item.setdefault("startup_report", None)
                item.setdefault("fragments", None)
                item.setdefault("ingress", None)
            for item in expected.get("envs", []):
                item.setdefault("ready", None)
                item.setdefault("startup_report", None)
                item.setdefault("tracking_remote", None)
                item.setdefault("dehydrated", None)
                item.setdefault("config", None)
                item.setdefault("ingress", None)
            for remote in expected.get("remotes") or []:
                remote.setdefault("host", None)
                remote.setdefault("port", None)
                remote.setdefault("user", None)
                remote.setdefault("password", None)
                remote.setdefault("root_path", None)
                remote.setdefault("identity_file", None)
                remote.setdefault("local_cache", None)
                remote.setdefault("properties", None)
            add_container_field_defaults(expected)
            y2: str = yaml.dump(expected, sort_keys=True)
            assert y1 == y2

    finally:
        for file_path in (".shpd.yaml", ".shpd.conf"):
            if os.path.exists(file_path):
                os.remove(file_path)


@pytest.mark.cfg
def test_sync_environment_keeps_live_report_values_resolved(
    tmp_path: Path, mocker: MockerFixture
):
    values_file = tmp_path / ".shpd.conf"
    values_file.write_text(
        read_fixture("cfg", "values.conf").replace(
            "${test_path}", str(tmp_path)
        ),
        encoding="utf-8",
    )
    config_file = tmp_path / ".shpd.yaml"
    config_file.write_text(read_fixture("cfg", "shpd.yaml"), encoding="utf-8")
    config_mng = ConfigMng(str(values_file))
    config_mng.load()
    env = config_mng.config.envs[0]
    assert env.services
    svc = env.services[0]
    assert svc.containers
    container = svc.containers[0]
    svc.properties = {"cpuset": "0-3"}
    env.config = {"report_port": "8080"}
    container.cpuset = "#{svc.properties.cpuset}"
    container.endpoints = [
        EndpointCfg(label="HTTP", url="http://localhost:${report_port}")
    ]
    config_mng.config.set_resolved()
    env_count = len(config_mng.config.envs)
    redact = config_mng._redact_rendered_secrets

    def observe_live_values(snapshot: dict[str, Any]) -> None:
        assert container.cpuset == "0-3"
        assert container.endpoints
        assert container.endpoints[0].url == "http://localhost:8080"
        redact(snapshot)

    observer = mocker.patch.object(
        config_mng, "_redact_rendered_secrets", side_effect=observe_live_values
    )
    config_mng.add_or_set_environment(env.tag, env)

    observer.assert_called_once()
    saved = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    assert len(saved["envs"]) == env_count
    saved_container = saved["envs"][0]["services"][0]["containers"][0]
    assert saved_container["cpuset"] == "#{svc.properties.cpuset}"
    assert saved_container["endpoints"][0]["url"] == (
        "http://localhost:${report_port}"
    )


@pytest.mark.cfg
def test_store_config_omits_rendered_compose_secrets(tmp_path: Path):
    """Redact secret environment values in persisted runtime Compose YAML."""
    shpd_path = tmp_path / "shpd"
    shpd_path.mkdir()
    values_file = tmp_path / ".shpd.conf"
    values = read_fixture("cfg", "values.conf")
    values_file.write_text(
        values.replace("${test_path}", str(shpd_path))
        + "\napi_password=do-not-persist-this\n",
        encoding="utf-8",
    )
    config_file = shpd_path / ".shpd.yaml"
    config_file.write_text(read_fixture("cfg", "shpd.yaml"), encoding="utf-8")

    config_mng = ConfigMng(str(values_file))
    config = config_mng.load_config()
    config.envs[0].status.rendered_config = {
        "ungated": (
            "services:\n  dashboard:\n    environment:\n"
            "    - APP_ADMIN_PASSWORD=do-not-persist-this\n"
            "    - APP_MODE=production\n"
        )
    }

    config_mng.store_config(config)

    content = config_file.read_text(encoding="utf-8")
    assert "do-not-persist-this" not in content
    saved = yaml.safe_load(content)
    rendered = saved["envs"][0]["status"]["rendered_config"]["ungated"]
    assert "APP_ADMIN_PASSWORD=REDACTED" in rendered
    assert "APP_MODE=production" in rendered
    assert config_file.stat().st_mode & 0o777 == 0o600
    loaded = config_mng.load_config()
    assert loaded.envs[0].status.rendered_config
    assert (
        "APP_ADMIN_PASSWORD=REDACTED"
        in loaded.envs[0].status.rendered_config["ungated"]
    )


@pytest.mark.cfg
def test_load_config_change_resolve_status(mocker: MockerFixture):
    """Test regular parsing"""

    mocker.patch.dict(
        os.environ,
        {
            "ora_container_name": "ora-cnt-1",
            "ora_hostname": "ora-host",
        },
    )

    values = read_fixture("cfg", "values.conf")
    config_yaml = read_fixture("cfg", "shpd.yaml")
    mock_open1 = mock_open(read_data=values)
    mock_open2 = mock_open(read_data=config_yaml)

    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )

    cMng = ConfigMng(".shpd.conf")
    config: Config = cMng.load_config()
    config.set_unresolved()
    assert config.envs
    assert config.envs[0].services
    config.envs[0].get_yaml(True)
    config.envs[0].services[0].get_yaml(True)
    config.set_resolved()
    config.envs[0].get_yaml(False)
    config.envs[0].services[0].get_yaml(False)


@pytest.mark.cfg
def test_parse_plugin_descriptor():
    descriptor_yaml = """
id: acme
name: Acme Plugin
version: 1.2.3
plugin_api_version: 1
entrypoint:
  module: plugin.main
  class: AcmePlugin
description: Example plugin
capabilities:
  templates: true
  commands: false
default_config:
  region: eu-west-1
env_templates:
  - tag: baseline
    factory: baseline-factory
    service_templates:
      - template: api
        tag: plugin-api
    probes: null
    networks: null
    volumes: null
service_templates:
  - tag: api
    factory: api-factory
    labels: []
    properties:
      source: plugin
    containers:
      - image: busybox
        tag: app
        container_name: null
        hostname: null
        workdir: null
        volumes: []
        environment: []
        ports: []
        networks: []
        extra_hosts: []
        inits: null
        build: null
    start: null
"""

    descriptor = parse_plugin_descriptor(descriptor_yaml)

    assert descriptor.id == "acme"
    assert descriptor.name == "Acme Plugin"
    assert descriptor.version == "1.2.3"
    assert descriptor.plugin_api_version == 1
    assert descriptor.entrypoint.module == "plugin.main"
    assert descriptor.entrypoint.class_name == "AcmePlugin"
    assert descriptor.description == "Example plugin"
    assert descriptor.capabilities == {
        "templates": True,
        "commands": False,
    }
    assert descriptor.default_config == {"region": "eu-west-1"}
    assert descriptor.env_templates is not None
    assert descriptor.env_templates[0].tag == "baseline"
    assert descriptor.env_templates[0].factory == "baseline-factory"
    assert descriptor.env_templates[0].service_templates is not None
    assert descriptor.env_templates[0].service_templates[0].template == "api"
    assert descriptor.service_templates is not None
    assert descriptor.service_templates[0].tag == "api"
    assert descriptor.service_templates[0].factory == "api-factory"


@pytest.mark.cfg
def test_parse_plugin_descriptor_requires_entrypoint():
    descriptor_yaml = """
id: acme
name: Acme Plugin
version: 1.2.3
plugin_api_version: 1
"""

    with pytest.raises(ValueError):
        parse_plugin_descriptor(descriptor_yaml)


@pytest.mark.cfg
def test_parse_plugin_descriptor_rejects_non_boolean_capabilities():
    descriptor_yaml = """
id: acme
name: Acme Plugin
version: 1.2.3
plugin_api_version: 1
entrypoint:
  module: plugin.main
  class: AcmePlugin
capabilities:
  commands: "false"
  completion: "0"
"""

    with pytest.raises(ValueError):
        parse_plugin_descriptor(descriptor_yaml)


@pytest.mark.cfg
def test_parse_plugin_descriptor_allows_omitted_network_and_volume_external():
    descriptor_yaml = """
id: acme
name: Acme Plugin
version: 1.2.3
plugin_api_version: 1
entrypoint:
  module: plugin.main
  class: AcmePlugin
env_templates:
  - tag: baseline
    factory: docker-compose
    service_templates: []
    probes: []
    networks:
      - tag: default
    volumes:
      - tag: data
"""

    descriptor = parse_plugin_descriptor(descriptor_yaml)

    assert descriptor.env_templates is not None
    assert descriptor.env_templates[0].networks is not None
    assert descriptor.env_templates[0].networks[0].external == "false"
    assert descriptor.env_templates[0].volumes is not None
    assert descriptor.env_templates[0].volumes[0].external == "false"


@pytest.mark.cfg
def test_parse_plugin_enabled_supports_bool_and_placeholder():
    config_yaml = """
templates_path: ${templates_path}
envs_path: ${envs_path}
plugins:
  - id: acme
    enabled: false
    version: 1.2.3
  - id: beta
    enabled: ${plugin_enabled}
    version: 2.0.0
envs: []
"""

    config = parse_config(config_yaml)

    assert config.plugins is not None
    assert config.plugins[0].enabled == "false"
    assert config.plugins[0].is_enabled() is False
    assert config.plugins[1].enabled == "${plugin_enabled}"


@pytest.mark.cfg
def test_copy_config(mocker: MockerFixture):
    """Test copying config with mock"""

    values = read_fixture("cfg", "values.conf")
    config_yaml = read_fixture("cfg", "shpd.yaml")
    mock_open1 = mock_open(read_data=values)
    mock_open2 = mock_open(read_data=config_yaml)

    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )

    cMng = ConfigMng(".shpd.conf")
    config: Config = cMng.load_config()

    service_templates = config.service_templates
    assert service_templates
    svc_templ = service_templates[0]
    svc_templ_cloned = cMng.svc_tmpl_cfg_from_other(svc_templ)
    assert svc_templ_cloned == svc_templ

    env = config.envs[0]
    assert env
    env_cloned = cMng.env_cfg_from_other(env)
    assert env_cloned != env
    env_cloned.status = env.status
    assert env_cloned == env

    services = config.envs[0].services
    assert services
    svc = services[0]
    assert svc


@pytest.mark.cfg
def test_load_config_with_refs(mocker: MockerFixture):
    """Test loading config with references"""

    values = read_fixture("cfg", "values.conf")
    config_yaml_with_refs = read_fixture("cfg", "shpd_with_refs.yaml")
    mock_open1 = mock_open(read_data=values.replace("${test_path}", "."))
    mock_open2 = mock_open(read_data=config_yaml_with_refs)

    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )

    cMng = ConfigMng(".shpd.conf")
    config: Config = cMng.load_config()

    assert config.envs
    assert config.envs[0].template == "nginx-postgres"
    assert config.envs[0].factory == Constants.ENV_FACTORY_DEFAULT
    assert config.envs[0].tag == "foo"
    assert config.envs[0].services
    assert config.envs[0].services[0].template == "nginx"
    assert config.envs[0].services[0].factory == Constants.SVC_FACTORY_DEFAULT
    assert config.envs[0].services[0].containers
    assert config.envs[0].services[0].containers[0].image == "nginx:latest"
    assert config.envs[0].services[0].containers[0].networks
    assert config.envs[0].services[0].containers[0].networks[0] == "foo"
    assert config.envs[0].services[0].properties
    assert config.envs[0].services[0].properties["com.example.type"] == "web"
    assert config.envs[0].volumes
    assert config.envs[0].volumes[0].tag == "nginx"
    assert config.envs[0].volumes[0].driver_opts
    assert (
        config.envs[0].volumes[0].driver_opts["device"]
        == "./templates/foo/nginx"
    )
    assert config.envs[0].volumes[1].tag == "postgres"
    assert config.envs[0].volumes[1].driver_opts
    assert (
        config.envs[0].volumes[1].driver_opts["device"]
        == "./templates/foo/postgres"
    )
    assert config.envs[0].networks
    assert config.envs[0].networks[0].tag == "foo"
    assert config.envs[0].networks[0].name == "foo"
    assert config.envs[0].services[1].template == "postgres"
    assert config.envs[0].services[1].service_class == "#{not.exist}"
    assert config.envs[0].services[1].factory == Constants.SVC_FACTORY_DEFAULT
    assert config.envs[0].services[1].containers
    assert config.envs[0].services[1].containers[0].image == "postgres:14"
    assert config.envs[0].services[1].containers[0].networks
    assert config.envs[0].services[1].containers[0].networks[0] == "foo"
    assert config.envs[0].services[1].properties
    assert config.envs[0].services[1].properties["com.example.type"] == "db"


@pytest.mark.cfg
def test_store_config_with_refs_with_real_files():
    """Test storing config using real files in ./"""

    try:
        with (
            open(".shpd.yaml", "w") as config_file,
            open(".shpd.conf", "w") as values_file,
        ):
            values = read_fixture("cfg", "values.conf")
            config_yaml_with_refs = read_fixture("cfg", "shpd_with_refs.yaml")
            config_file.write(config_yaml_with_refs)
            values_file.write(values.replace("${test_path}", "."))

        cMng = ConfigMng(values_file.name)
        config: Config = cMng.load_config()
        cMng.store_config(config)

        with open(".shpd.yaml", "r") as output_file:
            content = output_file.read()
            y1: str = yaml.dump(yaml.safe_load(content), sort_keys=True)
            expected = yaml.safe_load(config_yaml_with_refs)
            expected.setdefault("env_template_fragments", None)
            expected.setdefault("plugins", None)
            expected.setdefault("remotes", None)
            for item in expected.get("env_templates", []):
                item.setdefault("ready", None)
                item.setdefault("startup_report", None)
                item.setdefault("fragments", None)
                item.setdefault("ingress", None)
            for item in expected.get("envs", []):
                item.setdefault("ready", None)
                item.setdefault("startup_report", None)
                item.setdefault("tracking_remote", None)
                item.setdefault("dehydrated", None)
                item.setdefault("config", None)
                item.setdefault("ingress", None)
            add_container_field_defaults(expected)
            y2: str = yaml.dump(expected, sort_keys=True)
            assert y1 == y2

    finally:
        for file_path in (".shpd.yaml", ".shpd.conf"):
            if os.path.exists(file_path):
                os.remove(file_path)


@pytest.mark.cfg
def test_load_config_parses_lifecycle_sections(
    mocker: MockerFixture,
):
    """
    Parse coverage for:
      - service_templates[].init / start
      - envs[].services[].start
    """

    mocker.patch.dict(
        os.environ,
        {
            "ora_container_name": "ora-cnt-1",
            "ora_hostname": "ora-host",
        },
    )
    values = read_fixture("cfg", "values.conf")
    config_yaml = read_fixture("cfg", "shpd_lifecycle.yaml")
    mock_open1 = mock_open(read_data=values)
    mock_open2 = mock_open(read_data=config_yaml)

    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )

    cMng = ConfigMng(".shpd.conf")
    config: Config = cMng.load_config()
    config.set_resolved()

    env_templates = config.env_templates
    assert env_templates

    # probes
    pg_env_tpl = env_templates[0]
    assert pg_env_tpl.probes is not None
    assert len(pg_env_tpl.probes) == 3

    created = next((p for p in pg_env_tpl.probes if p.tag == "created"), None)
    ready = next((p for p in pg_env_tpl.probes if p.tag == "ready"), None)
    live = next((p for p in pg_env_tpl.probes if p.tag == "live"), None)

    assert created is not None
    assert created.container is not None
    assert created.container.image == "busybox:1.36"
    assert created.script is not None
    assert created.script_path is None

    assert ready is not None
    assert ready.container is not None
    assert ready.script == "sh -c 'pg_isready -h db -p 5432 -U sys -d docker'"

    assert live is not None
    assert live.container is None
    assert live.script is None
    assert live.script_path is None

    svc_templates = config.service_templates
    assert svc_templates
    pg_tpl = next((s for s in svc_templates if s.tag == "postgres"), None)
    assert pg_tpl is not None

    # inits
    assert pg_tpl.containers is not None
    assert len(pg_tpl.containers) == 1
    assert pg_tpl.containers[0].inits is not None
    assert len(pg_tpl.containers[0].inits) == 1
    init0 = pg_tpl.containers[0].inits[0]
    assert init0.tag == "create-docker-user"
    assert init0.script == "sh -c 'echo init ok'"
    assert init0.script_path is None
    assert init0.when_probes == ["ready"]

    # start
    assert pg_tpl.start is not None
    assert pg_tpl.start.when_probes == ["sample-1-test-probe"]

    assert config.envs
    env0 = config.envs[0]
    assert env0.services
    db_svc = next((s for s in env0.services if s.tag == "db"), None)
    assert db_svc is not None

    assert db_svc.start is not None
    assert db_svc.start.when_probes == ["sample-1-test-probe"]


# ---------------------------------------------------------------------------
# env_template_fragments — parse_plugin_descriptor tests
# ---------------------------------------------------------------------------


@pytest.mark.cfg
def test_parse_plugin_descriptor_with_fragments_and_depends_on():
    descriptor_yaml = """
id: acme
name: Acme Plugin
version: 1.2.3
plugin_api_version: 1
entrypoint:
  module: plugin.main
  class: AcmePlugin
env_template_fragments:
  - tag: db-bundle
    service_template:
      template: api
      tag: db
    probes:
      - tag: db-ready
        container:
          tag: db-probe
          image: busybox:stable-glibc
          networks: []
        script: "sh -c 'sleep 1'"
    volumes:
      - tag: db_data
        external: false
        driver: local
    networks: []
depends_on:
  - id: other-plugin
    version: ">=1.0.0"
"""

    descriptor = parse_plugin_descriptor(descriptor_yaml)

    assert descriptor.env_template_fragments is not None
    assert len(descriptor.env_template_fragments) == 1
    frag = descriptor.env_template_fragments[0]
    assert frag.tag == "db-bundle"
    assert frag.service_template.template == "api"
    assert frag.service_template.tag == "db"
    assert frag.probes is not None
    assert frag.probes[0].tag == "db-ready"
    assert frag.volumes is not None
    assert frag.volumes[0].tag == "db_data"

    assert descriptor.depends_on is not None
    assert len(descriptor.depends_on) == 1
    dep = descriptor.depends_on[0]
    assert dep.id == "other-plugin"
    assert dep.version == ">=1.0.0"


@pytest.mark.cfg
def test_parse_plugin_descriptor_rejects_non_list_fragments():
    descriptor_yaml = """
id: acme
name: Acme Plugin
version: 1.2.3
plugin_api_version: 1
entrypoint:
  module: plugin.main
  class: AcmePlugin
env_template_fragments: not-a-list
"""

    with pytest.raises(
        ValueError, match="env_template_fragments must be a list"
    ):
        parse_plugin_descriptor(descriptor_yaml)


@pytest.mark.cfg
def test_parse_plugin_descriptor_rejects_non_list_depends_on():
    descriptor_yaml = """
id: acme
name: Acme Plugin
version: 1.2.3
plugin_api_version: 1
entrypoint:
  module: plugin.main
  class: AcmePlugin
depends_on: not-a-list
"""

    with pytest.raises(ValueError, match="depends_on must be a list"):
        parse_plugin_descriptor(descriptor_yaml)


# ---------------------------------------------------------------------------
# env_template_fragments — FragmentRefCfg parse tests
# ---------------------------------------------------------------------------


@pytest.mark.cfg
def test_parse_fragment_ref_string_shorthand():
    """A plain string in fragments: is parsed as FragmentRefCfg with no with."""
    config_yaml = """
templates_path: /tmp
envs_path: /tmp
env_templates:
  - tag: demo
    factory: docker-compose
    service_templates: []
    probes: []
    networks: []
    volumes: []
    fragments:
      - my-plugin/base
envs: []
"""
    config = parse_config(config_yaml)

    assert config.env_templates is not None
    tmpl = config.env_templates[0]
    assert tmpl.fragments is not None
    assert len(tmpl.fragments) == 1
    ref = tmpl.fragments[0]
    assert ref.id == "my-plugin/base"
    assert ref.with_values is None


@pytest.mark.cfg
def test_parse_fragment_ref_with_values():
    """Fragment ref dict form with a with: block is parsed into with_values."""
    config_yaml = """
templates_path: /tmp
envs_path: /tmp
env_templates:
  - tag: demo
    factory: docker-compose
    service_templates: []
    probes: []
    networks: []
    volumes: []
    fragments:
      - id: my-plugin/base
        with:
          key1: value1
          key2: value2
envs: []
"""
    config = parse_config(config_yaml)

    assert config.env_templates is not None
    frags = config.env_templates[0].fragments
    assert frags is not None
    ref = frags[0]
    assert ref.id == "my-plugin/base"
    assert ref.with_values == {"key1": "value1", "key2": "value2"}


# ---------------------------------------------------------------------------
# env_template_fragments — parse_config tests
# ---------------------------------------------------------------------------


@pytest.mark.cfg
def test_parse_config_with_env_template_fragments(mocker: MockerFixture):
    """Top-level env_template_fragments section is parsed and accessible."""
    values = read_fixture("cfg", "values.conf")
    config_yaml = read_fixture("cfg", "shpd_with_fragments.yaml")

    mock_open1 = mock_open(read_data=values)
    mock_open2 = mock_open(read_data=config_yaml)
    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )
    cMng = ConfigMng(".shpd.conf")

    config = cMng.load_config()

    assert config.env_template_fragments is not None
    assert len(config.env_template_fragments) == 1
    frag = config.env_template_fragments[0]
    assert frag.tag == "worker-base"
    assert frag.service_template.template == "worker"
    assert frag.service_template.tag == "job"
    assert frag.probes is not None and len(frag.probes) == 1
    assert frag.probes[0].tag == "job-ready"
    assert frag.volumes is not None and len(frag.volumes) == 1
    assert frag.volumes[0].tag == "job_data"
    assert frag.networks is not None and len(frag.networks) == 1
    assert frag.networks[0].tag == "default"

    assert config.env_templates is not None
    tmpl = config.env_templates[0]
    assert tmpl.fragments is not None and len(tmpl.fragments) == 1
    ref = tmpl.fragments[0]
    assert ref.id == "worker-base"
    assert ref.with_values == {"job_name": "my-job"}


# ---------------------------------------------------------------------------
# _apply_fragment_values tests
# ---------------------------------------------------------------------------


def _make_minimal_config_mng(mocker: MockerFixture) -> ConfigMng:
    """Return a ConfigMng backed by the fragment fixture."""
    values = read_fixture("cfg", "values.conf")
    config_yaml = read_fixture("cfg", "shpd_with_fragments.yaml")
    mock_open1 = mock_open(read_data=values)
    mock_open2 = mock_open(read_data=config_yaml)
    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )
    cMng = ConfigMng(".shpd.conf")
    cMng.load()
    return cMng


def _make_test_fragment(
    script: str = "sh -c 'echo ${db_name}'",
) -> EnvTemplateFragmentCfg:
    from config.config import (
        ContainerCfg,
        ProbeCfg,
        VolumeCfg,
    )

    return EnvTemplateFragmentCfg(
        tag="test-frag",
        service_template=ServiceTemplateRefCfg(template="svc/main", tag="svc"),
        probes=[
            ProbeCfg(
                tag="svc-ready",
                container=ContainerCfg(
                    tag="probe",
                    image="busybox:stable-glibc",
                    networks=["#{env.tag}-net"],
                ),
                script=script,
            )
        ],
        volumes=[VolumeCfg(tag="svc_data", external="false")],
        networks=[],
    )


@pytest.mark.cfg
def test_apply_fragment_values_substitutes_known_keys(mocker: MockerFixture):
    """${KEY} present in with_values is replaced in fragment content."""
    cMng = _make_minimal_config_mng(mocker)
    frag = _make_test_fragment("sh -c 'echo ${db_name}'")

    result = getattr(cMng, "_apply_fragment_values")(frag, {"db_name": "myapp"})

    assert result.probes is not None
    assert result.probes[0].script == "sh -c 'echo myapp'"


@pytest.mark.cfg
def test_apply_fragment_values_leaves_unknown_keys_intact(
    mocker: MockerFixture,
):
    """${KEY} absent from with_values is left as-is for global resolution."""
    cMng = _make_minimal_config_mng(mocker)
    frag = _make_test_fragment("sh -c 'echo ${unknown_var}'")

    result = getattr(cMng, "_apply_fragment_values")(
        frag, {"other_key": "value"}
    )

    assert result.probes is not None
    assert result.probes[0].script == "sh -c 'echo ${unknown_var}'"


@pytest.mark.cfg
def test_apply_fragment_values_leaves_ref_patterns_intact(
    mocker: MockerFixture,
):
    """#{ref.path} patterns pass through _apply_fragment_values unchanged."""
    cMng = _make_minimal_config_mng(mocker)
    frag = _make_test_fragment("sh -c 'echo ok'")
    # networks=["#{env.tag}-net"] is set in _make_test_fragment.

    result = getattr(cMng, "_apply_fragment_values")(frag, {"db_name": "myapp"})

    assert result.probes is not None
    cnt = result.probes[0].container
    assert cnt is not None
    assert cnt.networks is not None
    assert "#{env.tag}-net" in cnt.networks


# ---------------------------------------------------------------------------
# env_cfg_from_tag fragment merge tests
# ---------------------------------------------------------------------------


def _load_fragment_config_mng(mocker: MockerFixture) -> ConfigMng:
    """Return a fully loaded ConfigMng from the fragment fixture."""
    values = read_fixture("cfg", "values.conf")
    config_yaml = read_fixture("cfg", "shpd_with_fragments.yaml")
    mock_open1 = mock_open(read_data=values)
    mock_open2 = mock_open(read_data=config_yaml)
    mocker.patch("os.path.exists", return_value=True)
    mocker.patch(
        "builtins.open",
        side_effect=[mock_open1.return_value, mock_open2.return_value],
    )
    cMng = ConfigMng(".shpd.conf")
    cMng.load()
    return cMng


@pytest.mark.cfg
def test_env_cfg_from_tag_merges_core_fragment(mocker: MockerFixture):
    """Importing a core fragment adds its service, probe, volume, network."""
    cMng = _load_fragment_config_mng(mocker)

    demo_tmpl = cMng.get_environment_template("demo")
    assert demo_tmpl is not None

    env = cMng.env_cfg_from_tag(demo_tmpl, "test-env")

    # Service contributed by the fragment
    assert env.services is not None
    tags = {s.tag for s in env.services}
    assert "job" in tags

    # Probe contributed by the fragment
    assert env.probes is not None
    probe_tags = {p.tag for p in env.probes}
    assert "job-ready" in probe_tags

    # Volume contributed by the fragment
    assert env.volumes is not None
    vol_tags = {v.tag for v in env.volumes}
    assert "job_data" in vol_tags

    # Network contributed by the fragment
    assert env.networks is not None
    net_tags = {n.tag for n in env.networks}
    assert "default" in net_tags


@pytest.mark.cfg
def test_env_cfg_from_tag_applies_with_values_in_fragment(
    mocker: MockerFixture,
):
    """with: values are substituted into fragment content at merge time."""
    cMng = _load_fragment_config_mng(mocker)

    demo_tmpl = cMng.get_environment_template("demo")
    assert demo_tmpl is not None

    env = cMng.env_cfg_from_tag(demo_tmpl, "test-env")

    # The fixture fragment probe script is "sh -c 'echo ${job_name} && sleep 1'"
    # and with: {job_name: my-job}, so after merge it must be substituted.
    assert env.probes is not None
    probe = next(p for p in env.probes if p.tag == "job-ready")
    assert probe.script is not None
    assert "${job_name}" not in probe.script
    assert "my-job" in probe.script


@pytest.mark.cfg
def test_env_cfg_from_tag_fails_on_unknown_fragment(mocker: MockerFixture):
    """Referencing an unknown fragment ID causes a hard failure."""
    from config.config import EnvironmentTemplateCfg

    cMng = _load_fragment_config_mng(mocker)

    bad_tmpl = EnvironmentTemplateCfg(
        tag="bad",
        factory="docker-compose",
        service_templates=[],
        probes=[],
        networks=[],
        volumes=[],
        fragments=[FragmentRefCfg(id="does-not-exist")],
    )

    with pytest.raises(SystemExit):
        cMng.env_cfg_from_tag(bad_tmpl, "test-env")


@pytest.mark.cfg
def test_env_cfg_from_tag_fails_on_duplicate_service_tag(mocker: MockerFixture):
    """Two fragment refs with the same service tag cause a hard failure."""
    from config.config import EnvironmentTemplateCfg

    cMng = _load_fragment_config_mng(mocker)

    # Both fragments use service tag "job" (the fixture fragment does)
    dup_tmpl = EnvironmentTemplateCfg(
        tag="dup",
        factory="docker-compose",
        service_templates=[],
        probes=[],
        networks=[],
        volumes=[],
        fragments=[
            FragmentRefCfg(id="worker-base", with_values={"job_name": "a"}),
            FragmentRefCfg(id="worker-base", with_values={"job_name": "b"}),
        ],
    )

    with pytest.raises(SystemExit):
        cMng.env_cfg_from_tag(dup_tmpl, "test-env")


# ---------------------------------------------------------------------------
# ContainerCfg.healthcheck tests
# ---------------------------------------------------------------------------


@pytest.mark.cfg
def test_parse_container_healthcheck():
    """A container's healthcheck block parses into HealthcheckCfg."""
    from config.config import _parse_container

    cnt = _parse_container(
        {
            "tag": "db",
            "image": "postgres:16-alpine",
            "healthcheck": {
                "test": ["CMD-SHELL", "pg_isready -U test"],
                "interval": "5s",
                "timeout": "3s",
                "retries": 5,
                "start_period": "10s",
            },
        }
    )

    assert cnt.healthcheck is not None
    assert cnt.healthcheck.test == ["CMD-SHELL", "pg_isready -U test"]
    assert cnt.healthcheck.interval == "5s"
    assert cnt.healthcheck.timeout == "3s"
    assert cnt.healthcheck.retries == 5
    assert cnt.healthcheck.start_period == "10s"


@pytest.mark.cfg
def test_parse_container_no_healthcheck():
    """A container with no healthcheck block parses healthcheck as None."""
    from config.config import _parse_container

    cnt = _parse_container({"tag": "db", "image": "postgres:16-alpine"})

    assert cnt.healthcheck is None


@pytest.mark.docker
def test_render_container_healthcheck():
    """render_container emits a compose healthcheck: block when set."""
    from config.config import ContainerCfg, HealthcheckCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(
        tag="db",
        image="postgres:16-alpine",
        run_hostname="db",
        healthcheck=HealthcheckCfg(
            test=["CMD-SHELL", "pg_isready -U test"],
            interval="5s",
            timeout="3s",
            retries=5,
        ),
    )

    rendered = render_container(cnt, labels=None)

    assert rendered["healthcheck"] == {
        "test": ["CMD-SHELL", "pg_isready -U test"],
        "interval": "5s",
        "timeout": "3s",
        "retries": 5,
    }


@pytest.mark.docker
def test_render_container_no_healthcheck():
    """render_container omits healthcheck entirely when unset."""
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(tag="db", image="postgres:16-alpine")

    rendered = render_container(cnt, labels=None)

    assert "healthcheck" not in rendered


# ---------------------------------------------------------------------------
# ContainerCfg.labels / ContainerCfg.ingress tests
# ---------------------------------------------------------------------------


@pytest.mark.cfg
def test_parse_container_labels_and_ingress():
    """A container's `labels` and `ingress` fields parse from raw yaml/json."""
    from config.config import _parse_container

    cnt = _parse_container(
        {
            "tag": "web",
            "image": "nginx:stable",
            "labels": ["com.example.role=frontend"],
            "ingress": True,
        }
    )

    assert cnt.labels == ["com.example.role=frontend"]
    assert cnt.ingress == "true"
    assert cnt.is_ingress() is True


@pytest.mark.cfg
def test_parse_container_no_labels_or_ingress():
    """A container with no `labels`/`ingress` parses to `[]`/unset."""
    from config.config import _parse_container

    cnt = _parse_container({"tag": "db", "image": "postgres:16-alpine"})

    assert cnt.labels == []
    assert cnt.ingress is None
    assert cnt.is_ingress() is False


@pytest.mark.cfg
def test_parse_container_ingress_port():
    """A container's `ingress_port` field parses from raw yaml/json."""
    from config.config import _parse_container

    cnt = _parse_container(
        {
            "tag": "sample-app",
            "image": "sample-app:latest",
            "ingress": True,
            "ingress_port": 8085,
        }
    )

    assert cnt.ingress_port == 8085


@pytest.mark.cfg
def test_parse_container_no_ingress_port():
    """A container with no `ingress_port` parses to unset."""
    from config.config import _parse_container

    cnt = _parse_container({"tag": "db", "image": "postgres:16-alpine"})

    assert cnt.ingress_port is None


@pytest.mark.cfg
def test_parse_environment_ingress():
    """An environment's `ingress:` block parses into `IngressCfg`."""
    from config.config import _parse_environment

    item = {
        "template": "default",
        "factory": "docker-compose",
        "tag": "test-1",
        "status": {"active": True},
        "ingress": {"domain": "sslip.io", "provider": "nginx"},
    }

    env = _parse_environment(item)

    assert env.ingress is not None
    assert env.ingress.domain == "sslip.io"
    assert env.ingress.provider == "nginx"


@pytest.mark.cfg
def test_parse_environment_ingress_defaults_provider_to_traefik():
    """`provider` defaults to the core built-in when omitted."""
    from config.config import _parse_environment

    item = {
        "template": "default",
        "factory": "docker-compose",
        "tag": "test-1",
        "status": {"active": True},
        "ingress": {"domain": "sslip.io"},
    }

    env = _parse_environment(item)

    assert env.ingress is not None
    assert env.ingress.provider == "traefik"


@pytest.mark.cfg
def test_parse_environment_no_ingress():
    """An environment with no `ingress:` block parses `ingress` as `None`."""
    from config.config import _parse_environment

    item = {
        "template": "default",
        "factory": "docker-compose",
        "tag": "test-1",
        "status": {"active": True},
    }

    env = _parse_environment(item)

    assert env.ingress is None


@pytest.mark.cfg
def test_parse_environment_template_ingress():
    """An environment template's `ingress:` block parses into `IngressCfg`
    -- templates need this too, not just realized environments, so a
    plugin's reusable template can declare ingress once (see
    `env_cfg_from_tag_copies_template_ingress` below for the propagation
    half of this)."""
    from config.config import _parse_environment_template

    item = {
        "tag": "full",
        "factory": "docker-compose",
        "ingress": {"domain": "sslip.io", "provider": "nginx"},
    }

    tmpl = _parse_environment_template(item)

    assert tmpl.ingress is not None
    assert tmpl.ingress.domain == "sslip.io"
    assert tmpl.ingress.provider == "nginx"


@pytest.mark.cfg
def test_parse_environment_template_no_ingress():
    from config.config import _parse_environment_template

    item = {"tag": "full", "factory": "docker-compose"}

    tmpl = _parse_environment_template(item)

    assert tmpl.ingress is None


@pytest.mark.cfg
def test_parse_environment_template_startup_report():
    from config.config import _parse_environment_template

    tmpl = _parse_environment_template(
        {
            "tag": "full",
            "factory": "docker-compose",
            "startup_report": {
                "mode": "detailed",
                "services": ["db", "storage"],
                "sections": ["resources", "endpoints", "ingress"],
            },
        }
    )

    assert tmpl.startup_report is not None
    assert tmpl.startup_report.mode == "detailed"
    assert tmpl.startup_report.services == ["db", "storage"]
    assert tmpl.startup_report.sections == [
        "resources",
        "endpoints",
        "ingress",
    ]


@pytest.mark.cfg
@pytest.mark.parametrize(
    "startup_report",
    [
        {"mode": "verbose"},
        {"services": "db"},
        {"sections": ["ports"]},
    ],
)
def test_parse_environment_template_rejects_invalid_startup_report(
    startup_report: dict[str, Any],
):
    from config.config import _parse_environment_template

    with pytest.raises(ValueError, match="Startup report"):
        _parse_environment_template(
            {
                "tag": "full",
                "factory": "docker-compose",
                "startup_report": startup_report,
            }
        )


@pytest.mark.cfg
def test_env_cfg_from_tag_copies_template_ingress(mocker: MockerFixture):
    """`env add` must carry a template's `ingress:` block onto the
    realized environment -- otherwise a plugin-declared template's ingress
    config silently disappears the moment a user instantiates it."""
    from config.config import (
        ConfigMng,
        EnvironmentTemplateCfg,
        IngressCfg,
        StartupReportCfg,
    )

    cMng = ConfigMng.__new__(ConfigMng)
    mocker.patch.object(
        ConfigMng, "get_env_template_fragment_registry", return_value={}
    )
    mocker.patch.object(ConfigMng, "svc_cfg_from_service_template")
    tmpl = EnvironmentTemplateCfg(
        tag="full",
        factory="docker-compose",
        service_templates=None,
        probes=None,
        networks=None,
        volumes=None,
        ingress=IngressCfg(domain="sslip.io"),
        startup_report=StartupReportCfg(
            mode="detailed",
            services=["db"],
            sections=["endpoints"],
        ),
    )

    env = cMng.env_cfg_from_tag(tmpl, "my-env")

    assert env.ingress is not None
    assert env.ingress.domain == "sslip.io"
    assert env.startup_report is not None
    assert env.startup_report.mode == "detailed"
    assert env.startup_report.services == ["db"]


@pytest.mark.docker
def test_render_container_merges_service_and_container_labels():
    """render_container unions service-level and container-level labels,
    with the container's own labels winning on key conflict."""
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(
        tag="web",
        image="nginx:stable",
        run_hostname="web",
        labels=[
            "traefik.enable=true",
            "com.example.role=frontend",
        ],
    )

    rendered = render_container(
        cnt,
        labels=["traefik.enable=false", "com.example.team=platform"],
    )

    assert rendered["labels"] == [
        "traefik.enable=true",
        "com.example.team=platform",
        "com.example.role=frontend",
    ]


@pytest.mark.docker
def test_render_container_labels_service_only():
    """render_container falls back to service-level labels when the
    container declares none of its own."""
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(tag="web", image="nginx:stable", run_hostname="web")

    rendered = render_container(cnt, labels=["com.example.role=frontend"])

    assert rendered["labels"] == ["com.example.role=frontend"]


@pytest.mark.docker
def test_render_container_no_labels():
    """render_container omits `labels` entirely when neither service nor
    container declare any."""
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(tag="web", image="nginx:stable", run_hostname="web")

    rendered = render_container(cnt, labels=None)

    assert "labels" not in rendered


@pytest.mark.docker
def test_render_container_merges_volumes_and_run_volumes():
    """render_container unions declared `volumes` with render-time-injected
    `run_volumes` (e.g. the CA mount `Environment._apply_ingress_plan`
    adds to probe containers)."""
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(
        tag="db-ready",
        image="postgres:17-3.5",
        volumes=["/declared:/declared:ro"],
        run_volumes=["/ca.crt:/etc/shepherd/ca.crt:ro"],
    )

    rendered = render_container(cnt, labels=None)

    assert rendered["volumes"] == [
        "/declared:/declared:ro",
        "/ca.crt:/etc/shepherd/ca.crt:ro",
    ]


@pytest.mark.cfg
def test_parse_container_network_mode_user_group_add_and_resources():
    """A container's `network_mode`, `user`, `group_add`, `cpus`, `memory`,
    and `cpuset` fields parse from raw yaml/json."""
    from config.config import _parse_container

    cnt = _parse_container(
        {
            "tag": "sample-app",
            "image": "sample-app:latest",
            "network_mode": "host",
            "user": "1000",
            "group_add": ["docker"],
            "cpus": "0.5",
            "memory": "512m",
            "cpuset": "0-1",
        }
    )

    assert cnt.network_mode == "host"
    assert cnt.user == "1000"
    assert cnt.group_add == ["docker"]
    assert cnt.cpus == "0.5"
    assert cnt.memory == "512m"
    assert cnt.cpuset == "0-1"


@pytest.mark.cfg
def test_parse_container_no_network_mode_user_group_add_or_resources():
    """A container with none of these fields parses to unset/empty."""
    from config.config import _parse_container

    cnt = _parse_container({"tag": "db", "image": "postgres:16-alpine"})

    assert cnt.network_mode is None
    assert cnt.user is None
    assert cnt.group_add == []
    assert cnt.cpus is None
    assert cnt.memory is None
    assert cnt.cpuset is None


@pytest.mark.cfg
def test_render_container_network_mode_user_group_add():
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(
        tag="sample-app",
        image="sample-app:latest",
        network_mode="host",
        user="1000",
        group_add=["docker"],
    )

    rendered = render_container(cnt, labels=None)

    assert rendered["network_mode"] == "host"
    assert rendered["user"] == "1000"
    assert rendered["group_add"] == ["docker"]


@pytest.mark.cfg
def test_render_container_resource_limits():
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(
        tag="sample-app",
        image="sample-app:latest",
        cpus="0.5",
        memory="512m",
        cpuset="0-1",
    )

    rendered = render_container(cnt, labels=None)

    assert rendered["cpuset"] == "0-1"
    assert rendered["deploy"] == {
        "resources": {"limits": {"cpus": "0.5", "memory": "512m"}}
    }


@pytest.mark.cfg
def test_render_container_rejects_networks_and_network_mode_together():
    """Docker Compose treats `networks` and `network_mode` as mutually
    exclusive on a service -- catch the conflict at render time rather
    than letting `docker compose up` fail on invalid generated YAML."""
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(
        tag="sample-app",
        image="sample-app:latest",
        networks=["special-net"],
        network_mode="host",
    )

    with pytest.raises(ValueError, match="mutually exclusive"):
        render_container(cnt, labels=None)


@pytest.mark.cfg
def test_render_container_no_deploy_block_without_resource_limits():
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(tag="sample-app", image="sample-app:latest")

    rendered = render_container(cnt, labels=None)

    assert "deploy" not in rendered
    assert "cpuset" not in rendered
    assert "network_mode" not in rendered
    assert "user" not in rendered
    assert "group_add" not in rendered
    assert "init" not in rendered
    assert "privileged" not in rendered
    assert "cap_add" not in rendered


@pytest.mark.cfg
def test_parse_container_init_privileged_cap_add():
    """YAML booleans for `init`/`privileged` normalize to the boolify
    string form; `cap_add` parses as a list."""
    from config.config import _parse_container

    cnt = _parse_container(
        {
            "tag": "worker",
            "init": True,
            "privileged": False,
            "cap_add": ["SYS_RESOURCE"],
        }
    )

    assert cnt.init == "true"
    assert cnt.is_init() is True
    assert cnt.privileged == "false"
    assert cnt.is_privileged() is False
    assert cnt.cap_add == ["SYS_RESOURCE"]


@pytest.mark.cfg
def test_render_container_init_privileged_cap_add():
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(
        tag="worker",
        image="worker:latest",
        init="true",
        privileged="true",
        cap_add=["DAC_READ_SEARCH", "SYS_RESOURCE"],
    )

    rendered = render_container(cnt, labels=None)

    assert rendered["init"] is True
    assert rendered["privileged"] is True
    assert rendered["cap_add"] == ["DAC_READ_SEARCH", "SYS_RESOURCE"]


@pytest.mark.cfg
def test_render_container_run_environment_overrides_declared_by_key():
    """Computed `run_environment` entries replace a declared entry with
    the same key in place and append new keys; never persisted."""
    from config.config import ContainerCfg, cfg_asdict
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(
        tag="app",
        image="app:latest",
        environment=["A=1", "PROPS={}", "B=2"],
        run_environment=['PROPS={"services":[]}', "C=3"],
    )

    rendered = render_container(cnt, labels=None)

    assert rendered["environment"] == [
        "A=1",
        'PROPS={"services":[]}',
        "B=2",
        "C=3",
    ]
    assert "run_environment" not in cast(dict[str, Any], cfg_asdict(cnt))


@pytest.mark.cfg
def test_compose_project_name_normalizes_env_tag():
    """Keep valid names and distinguish tags that normalize alike."""
    from docker.docker_compose_util import compose_project_name

    assert compose_project_name("Sample-Env").startswith("sample-env-")
    assert compose_project_name("my.env v2").startswith("my-env-v2-")
    assert compose_project_name("-Env").startswith("env-")
    assert compose_project_name("test-1") == "test-1"
    assert compose_project_name("Demo") != compose_project_name("demo")
    assert compose_project_name("Demo") == compose_project_name("Demo")


@pytest.mark.cfg
def test_run_compose_passes_normalized_project_name(mocker: MockerFixture):
    from docker.docker_compose_util import compose_project_name, run_compose

    mock_run = mocker.patch(
        "docker.docker_compose_util.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=[], returncode=0, stdout="", stderr=""
        ),
    )

    run_compose("services: {}\n", "ps", project_name="Sample-Env")

    cmd = mock_run.call_args.args[0]
    assert cmd[cmd.index("-p") + 1] == compose_project_name("Sample-Env")


# ---------------------------------------------------------------------------
# ServiceTemplateRefCfg.optional tests
# ---------------------------------------------------------------------------


@pytest.mark.cfg
def test_parse_service_template_ref_optional():
    """optional: true parses and is_optional() reflects it."""
    from config.config import _parse_service_template_ref

    ref = _parse_service_template_ref(
        {"template": "crawler", "tag": "crawler", "optional": True}
    )

    assert ref.is_optional() is True


@pytest.mark.cfg
def test_parse_service_template_ref_defaults_not_optional():
    """No optional key defaults to not optional."""
    from config.config import _parse_service_template_ref

    ref = _parse_service_template_ref({"template": "db", "tag": "db"})

    assert ref.is_optional() is False


@pytest.mark.cfg
def test_env_cfg_from_tag_excludes_optional_service(mocker: MockerFixture):
    """env_cfg_from_tag omits refs marked optional from materialized services."""
    from config.config import EnvironmentTemplateCfg

    cMng = _load_config_manager(mocker)

    tmpl = EnvironmentTemplateCfg(
        tag="demo",
        factory="docker-compose",
        service_templates=[
            ServiceTemplateRefCfg(template="oracle", tag="required"),
            ServiceTemplateRefCfg(
                template="postgres", tag="extra", optional="true"
            ),
        ],
        probes=[],
        networks=[],
        volumes=[],
    )

    env = cMng.env_cfg_from_tag(tmpl, "test-env")

    assert env.services is not None
    tags = {s.tag for s in env.services}
    assert tags == {"required"}


@pytest.mark.cfg
def test_namespace_service_template_ref_preserves_optional():
    """Plugin-declared optional refs keep the flag after canonicalization.

    Regression test: _namespace_service_template_ref used to reconstruct
    ServiceTemplateRefCfg without carrying `optional`, silently defeating
    exclusion for every plugin-declared optional ref.
    """
    from plugin.runtime import PluginRuntimeMng

    ref = ServiceTemplateRefCfg(
        template="crawler", tag="crawler", optional="true"
    )

    # _namespace_service_template_ref uses no instance state; call it
    # unbound rather than constructing a full PluginRuntimeMng (which
    # eagerly loads enabled plugins in __init__).
    namespaced = PluginRuntimeMng._namespace_service_template_ref(
        None, "my-plugin", ref, {"crawler"}
    )

    assert namespaced.is_optional() is True
    assert namespaced.template == "my-plugin/crawler"


@pytest.mark.cfg
def test_parse_service_template_ref_properties_and_start():
    """A ref's per-instance `properties` (stringified) and `start` parse."""
    from config.config import _parse_service_template_ref

    ref = _parse_service_template_ref(
        {
            "template": "app",
            "tag": "storage-2",
            "properties": {"http_port": 9080, "cpuset": "0-3"},
            "start": {"when_probes": ["db-ready", "worker-ready"]},
        }
    )

    assert ref.properties == {"http_port": "9080", "cpuset": "0-3"}
    assert ref.start is not None
    assert ref.start.when_probes == ["db-ready", "worker-ready"]


@pytest.mark.cfg
def test_env_cfg_from_tag_applies_ref_overrides(mocker: MockerFixture):
    """Two refs to the same template yield distinct per-instance services:
    ref `properties` merge over the template's own, ref `start` replaces
    the template's gating, and `#{svc.properties.*}` resolves per instance.
    """
    from config.config import (
        ContainerCfg,
        EnvironmentTemplateCfg,
        ServiceTemplateCfg,
        StartCfg,
    )

    cMng = _load_config_manager(mocker)
    template = ServiceTemplateCfg(
        tag="app",
        factory="docker",
        properties={"http_port": "8080", "lanes": "LIGHT"},
        containers=[
            ContainerCfg(
                tag="app",
                image="app:latest",
                ports=["#{svc.properties.http_port}:8080"],
            )
        ],
        start=StartCfg(when_probes=["db-ready"]),
    )
    mocker.patch.object(cMng, "get_service_template", return_value=template)

    tmpl = EnvironmentTemplateCfg(
        tag="demo",
        factory="docker-compose",
        service_templates=[
            ServiceTemplateRefCfg(template="app", tag="one"),
            ServiceTemplateRefCfg(
                template="app",
                tag="two",
                properties={"http_port": "9080"},
                start=StartCfg(when_probes=["db-ready", "worker-ready"]),
            ),
        ],
        probes=[],
        networks=[],
        volumes=[],
    )

    env = cMng.env_cfg_from_tag(tmpl, "test-env")
    env.set_resolved()

    assert env.services is not None
    one, two = env.services
    assert one.properties == {"http_port": "8080", "lanes": "LIGHT"}
    assert two.properties == {"http_port": "9080", "lanes": "LIGHT"}
    assert one.start is not None and one.start.when_probes == ["db-ready"]
    assert two.start is not None
    assert two.start.when_probes == ["db-ready", "worker-ready"]
    assert one.containers is not None and two.containers is not None
    assert one.containers[0].ports == ["8080:8080"]
    assert two.containers[0].ports == ["9080:8080"]
    # The shared template itself is never mutated by an override.
    assert template.properties == {"http_port": "8080", "lanes": "LIGHT"}


@pytest.mark.cfg
def test_find_service_template_ref_matches_tag_and_template(
    mocker: MockerFixture,
):
    """`svc add` of an opted-in optional ref finds that ref (and so its
    overrides) by tag and canonical template id."""
    from config.config import EnvironmentTemplateCfg

    cMng = _load_config_manager(mocker)
    ref = ServiceTemplateRefCfg(
        template="my-plugin/hermes",
        tag="hermes",
        optional="true",
        properties={"http_port": "3001"},
    )
    env_tmpl = EnvironmentTemplateCfg(
        tag="demo",
        factory="docker-compose",
        service_templates=[ref],
        probes=[],
        networks=[],
        volumes=[],
    )
    mocker.patch.object(cMng, "get_environment_template", return_value=env_tmpl)

    assert (
        cMng.find_service_template_ref("demo", "my-plugin/hermes", "hermes")
        is ref
    )
    assert (
        cMng.find_service_template_ref("demo", "my-plugin/hermes", "other")
        is None
    )
    assert cMng.find_service_template_ref("demo", "hermes", "hermes") is None


@pytest.mark.cfg
def test_namespace_service_template_ref_preserves_overrides():
    """Plugin-declared refs keep per-instance overrides after
    canonicalization."""
    from config.config import StartCfg
    from plugin.runtime import PluginRuntimeMng

    ref = ServiceTemplateRefCfg(
        template="app",
        tag="storage",
        properties={"http_port": "8080"},
        start=StartCfg(when_probes=["db-ready"]),
    )

    namespaced = PluginRuntimeMng._namespace_service_template_ref(
        None, "my-plugin", ref, {"app"}
    )

    assert namespaced.template == "my-plugin/app"
    assert namespaced.properties == {"http_port": "8080"}
    assert namespaced.start is not None
    assert namespaced.start.when_probes == ["db-ready"]


# ---------------------------------------------------------------------------
# Remote storage config tests
# ---------------------------------------------------------------------------


@pytest.mark.cfg
def test_load_config_with_remotes(mocker: MockerFixture):
    """Fixture remotes block parses correctly; fields and defaults round-trip."""
    cMng = _load_config_manager(mocker)
    config = cMng.config

    remotes = config.remotes
    assert remotes is not None
    assert len(remotes) == 2

    prod = remotes[0]
    assert prod.name == "prod-backup"
    assert prod.type == "ftp"
    assert prod.host == "storage.example.com"
    assert prod.port == 21
    assert prod.user == "backup"
    assert prod.password == "${BACKUP_PWD}"
    assert prod.root_path == "/shepherd"
    assert prod.is_default() is True
    assert prod.chunk.min_size_kb == 512
    assert prod.chunk.avg_size_kb == 2048
    assert prod.chunk.max_size_kb == 8192
    assert prod.local_cache is not None
    assert prod.local_cache.max_size_gb == 10

    dev = remotes[1]
    assert dev.name == "dev-backup"
    assert dev.type == "sftp"
    assert dev.identity_file == "~/.ssh/id_ed25519"
    assert dev.is_default() is False


@pytest.mark.cfg
def test_load_config_remote_chunk_defaults():
    """A remote with no chunk: block gets the default chunk parameters."""
    config_yaml = """
templates_path: /tmp
envs_path: /tmp
remotes:
  - name: minimal
    type: ftp
    host: ftp.example.com
envs: []
"""
    config = parse_config(config_yaml)

    assert config.remotes is not None
    remote = config.remotes[0]
    assert remote.chunk == RemoteChunkCfg()
    assert remote.chunk.min_size_kb == 512
    assert remote.chunk.avg_size_kb == 2048
    assert remote.chunk.max_size_kb == 8192
    assert remote.local_cache is None
    assert remote.is_default() is False


@pytest.mark.cfg
def test_store_and_reload_remotes():
    """Remotes survive a store_config → re-parse round-trip."""
    try:
        with (
            open(".shpd.yaml", "w") as config_file,
            open(".shpd.conf", "w") as values_file,
        ):
            values = read_fixture("cfg", "values.conf")
            config_yaml = read_fixture("cfg", "shpd.yaml")
            config_file.write(config_yaml)
            values_file.write(values.replace("${test_path}", "."))

        cMng = ConfigMng(values_file.name)
        config: Config = cMng.load_config()
        cMng.store_config(config)

        with open(".shpd.yaml", "r") as f:
            stored_yaml = f.read()

        reloaded = parse_config(stored_yaml)
        assert reloaded.remotes is not None
        assert len(reloaded.remotes) == 2

        prod = reloaded.remotes[0]
        assert prod.name == "prod-backup"
        assert prod.is_default() is True

        dev = reloaded.remotes[1]
        assert dev.name == "dev-backup"
        assert dev.is_default() is False

    finally:
        for path in (".shpd.yaml", ".shpd.conf"):
            if os.path.exists(path):
                os.remove(path)


@pytest.mark.cfg
def test_tracking_remote_parses(mocker: MockerFixture):
    """tracking_remote on an env is parsed from the fixture."""
    cMng = _load_config_manager(mocker)
    env = cMng.config.envs[0]
    assert env.tracking_remote == "prod-backup"


@pytest.mark.cfg
def test_tracking_remote_round_trip():
    """tracking_remote survives a store_config → re-parse round-trip."""
    try:
        with (
            open(".shpd.yaml", "w") as config_file,
            open(".shpd.conf", "w") as values_file,
        ):
            values = read_fixture("cfg", "values.conf")
            config_yaml = read_fixture("cfg", "shpd.yaml")
            config_file.write(config_yaml)
            values_file.write(values.replace("${test_path}", "."))

        cMng = ConfigMng(values_file.name)
        config: Config = cMng.load_config()
        cMng.store_config(config)

        with open(".shpd.yaml", "r") as f:
            stored_yaml = f.read()

        reloaded = parse_config(stored_yaml)
        assert reloaded.envs[0].tracking_remote == "prod-backup"

    finally:
        for path in (".shpd.yaml", ".shpd.conf"):
            if os.path.exists(path):
                os.remove(path)


@pytest.mark.cfg
def test_add_remote_rejects_duplicate_name(mocker: MockerFixture):
    """add_remote raises ValueError when a remote with the same name exists."""
    cMng = _load_config_manager(mocker)

    duplicate = RemoteCfg(name="prod-backup", type="ftp")
    with pytest.raises(ValueError, match="prod-backup"):
        cMng.add_remote(duplicate)


@pytest.mark.cfg
def test_render_container_drops_empty_list_entries():
    """Entries resolving to an empty string (an unset optional
    per-instance property) are dropped instead of rendered as `""`."""
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    cnt = ContainerCfg(
        tag="app",
        image="app:latest",
        ports=["8080:8080", "", " "],
        volumes=["", "/data:/data"],
        environment=["A=1", ""],
        extra_hosts=[""],
        cap_add=[""],
        group_add=[""],
    )

    rendered = render_container(cnt, labels=None)

    assert rendered["ports"] == ["8080:8080"]
    assert rendered["volumes"] == ["/data:/data"]
    assert rendered["environment"] == ["A=1"]
    assert "extra_hosts" not in rendered
    assert "cap_add" not in rendered
    assert "group_add" not in rendered


@pytest.mark.cfg
def test_resolver_resolves_strings_in_nested_plain_containers():
    """`${VAR}` inside a list of dicts (a network's `ipam.config`) is
    resolved, not only one level deep."""
    from config.config import NetworkCfg

    net = NetworkCfg(
        tag="private",
        ipam={
            "config": [
                {
                    "subnet": "${subnet}",
                    "ip_range": "${ip}/32",
                    "aux": [["${ip}"]],
                }
            ]
        },
    )
    net.set_resolver({"subnet": "10.42.2.0/24", "ip": "10.42.2.2"})

    assert net.ipam == {
        "config": [
            {
                "subnet": "10.42.2.0/24",
                "ip_range": "10.42.2.2/32",
                "aux": [["10.42.2.2"]],
            }
        ]
    }


@pytest.mark.cfg
def test_resolver_sibling_property_refs_do_not_recurse():
    """`#{svc.properties.x}` inside `svc.properties` resolves only the
    referenced leaf instead of re-resolving the whole dict (which used to
    recurse without bound and hang every command touching the service)."""
    import threading

    from config.config import ServiceCfg

    svc = ServiceCfg(
        tag="storage",
        factory="docker",
        template="app",
        properties={
            "jmx_host_port": "8081",
            "debug_host_port": "8787",
            "jmx_url": "tcp://${ip}:#{svc.properties.jmx_host_port}",
            "debug_url": "tcp://${ip}:#{svc.properties.debug_host_port}",
            "ingress_url": "https://#{svc.tag}.#{svc.properties.jmx_url}",
            "missing": "#{svc.properties.nope}",
        },
    )
    svc.set_resolver({"ip": "127.0.0.1"})

    result: dict[str, object] = {}
    worker = threading.Thread(
        target=lambda: result.update(props=svc.properties), daemon=True
    )
    worker.start()
    worker.join(timeout=5)

    assert not worker.is_alive(), "property resolution did not terminate"
    assert result["props"] == {
        "jmx_host_port": "8081",
        "debug_host_port": "8787",
        "jmx_url": "tcp://127.0.0.1:8081",
        "debug_url": "tcp://127.0.0.1:8787",
        "ingress_url": "https://storage.tcp://127.0.0.1:8081",
        "missing": "#{svc.properties.nope}",
    }


@pytest.mark.cfg
def test_render_container_network_aliases():
    """Aliases apply on every declared network, or `default`."""
    from config.config import ContainerCfg
    from docker.docker_compose_util import render_container

    on_default = render_container(
        ContainerCfg(tag="pg", network_aliases=["db", ""]), labels=None
    )
    on_declared = render_container(
        ContainerCfg(tag="pg", networks=["a", "b"], network_aliases=["db"]),
        labels=None,
    )

    assert on_default["networks"] == {"default": {"aliases": ["db"]}}
    assert on_declared["networks"] == {
        "a": {"aliases": ["db"]},
        "b": {"aliases": ["db"]},
    }
    with pytest.raises(ValueError, match="network_aliases"):
        render_container(
            ContainerCfg(tag="pg", network_mode="host", network_aliases=["db"]),
            labels=None,
        )


def test_config_fixtures_match_previous_round_trip() -> None:
    from config.config import _parse_config_data, cfg_asdict
    from util.yaml_loader import safe_load

    fixtures = Path(__file__).parent / "fixtures"
    for path in fixtures.rglob("shpd*.yaml"):
        data = safe_load(path.read_text(encoding="utf-8"))
        old = parse_config(yaml.dump(data, sort_keys=False))
        new = _parse_config_data(deepcopy(data))
        assert cfg_asdict(new, raw=True) == cfg_asdict(old, raw=True), path


@pytest.mark.parametrize("with_date", [False, True])
def test_anchored_config_matches_previous_load_and_store(
    tmp_path: Path, with_date: bool
) -> None:
    from config.config import _parse_config_data
    from util.yaml_loader import safe_load

    values = read_fixture("cfg", "values.conf").replace(
        "${test_path}", str(tmp_path)
    )
    values_path = tmp_path / "values.conf"
    values_path.write_text(values, encoding="utf-8")
    manager = ConfigMng(str(values_path))
    config_path = Path(manager.constants.SHPD_CONFIG_FILE)
    document = """\
templates_path: /tmp/templates
envs_path: /tmp/envs
plugins:
  - id: first
    config: &shared
      list: [one, two]
      date: 2020-01-02
      1: value
  - id: second
    config: *shared
env_templates: []
service_templates: []
envs: []
"""
    if not with_date:
        document = document.replace("      date: 2020-01-02\n", "")
    config_path.write_text(document, encoding="utf-8")
    raw = safe_load(document)
    model = _parse_config_data(deepcopy(raw))
    assert model.plugins and model.plugins[0].config and model.plugins[1].config
    model.plugins[0].config["list"].append("three")
    assert raw["plugins"][0]["config"]["list"] == ["one", "two"]
    assert model.plugins[1].config["list"] == ["one", "two", "three"]

    original_builder = _parse_config_data
    with patch(
        "config.config._parse_config_data",
        side_effect=lambda data: original_builder(
            safe_load(yaml.dump(data, sort_keys=False))
        ),
    ):
        old = manager.load_config()
    manager.store_config(old)
    old_text = config_path.read_text(encoding="utf-8")
    assert ("&id001" in old_text) is with_date
    config_path.write_text(document, encoding="utf-8")
    new = manager.load_config()
    manager.store_config(new)
    assert config_path.read_text(encoding="utf-8") == old_text
