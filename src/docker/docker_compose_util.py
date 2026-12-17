# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

import hashlib
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from config.config import ContainerCfg
from util import Util

_INVALID_PROJECT_NAME_CHARS = re.compile(r"[^a-z0-9_-]")
_VALID_PROJECT_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")


def compose_project_name(env_tag: str) -> str:
    """
    Map an environment tag to a valid Docker Compose project name.

    Compose only accepts lowercase alphanumerics, `-` and `_`, starting
    with an alphanumeric -- environment tags are not that strict (e.g. a
    mixed-case `Sample-Env`), so every compose invocation and
    every rendered `name:` goes through this one mapping.
    """
    if _VALID_PROJECT_NAME.fullmatch(env_tag):
        return env_tag

    name = _INVALID_PROJECT_NAME_CHARS.sub("-", env_tag.lower()).lstrip("-_")
    name = name or "shepherd"
    suffix = hashlib.sha256(env_tag.encode("utf-8")).hexdigest()[:12]
    return f"{name}-{suffix}"


def run_compose(
    yamls: str | Iterable[str],
    *args: str,
    capture: bool = False,
    project_name: Optional[str] = None,
    timeout_seconds: Optional[int] = None,
    log_command: bool = True,
    on_command: Optional[Callable[[str], None]] = None,
) -> subprocess.CompletedProcess[str]:
    """
    Run a docker compose command with one or more YAML definitions.

    For multi-file Compose usage, order matters:
      - base files first
      - overlay files later (they override/extend earlier ones)

    Example:
      run_compose([base_yaml, overlay_yaml], "up", "-d", "new-service")

    Notes:
      - YAML inputs are materialized into temporary files and passed via `-f`.
      - Compose timeout is normalized to return code `124` so callers can treat
        timeouts consistently with probe/start orchestration logic.
    """

    if isinstance(yamls, str):
        yaml_list = [yamls]
    else:
        yaml_list = list(yamls)

    if not yaml_list:
        raise ValueError("run_compose: at least one YAML must be provided")

    tmp_paths: list[Path] = []

    try:
        for yml in yaml_list:
            with tempfile.NamedTemporaryFile(
                "w", suffix=".yml", delete=False
            ) as tmp:
                tmp.write(yml)
                tmp_paths.append(Path(tmp.name))

        cmd: list[str] = ["docker", "compose"]
        if project_name:
            cmd += ["-p", compose_project_name(project_name)]
        for p in tmp_paths:
            cmd += ["-f", str(p)]
        cmd += list(args)

        if log_command and on_command:
            try:
                on_command(" ".join(cmd))
            except Exception as e:
                logging.debug("Failed to record docker compose command: %s", e)

        try:
            result = subprocess.run(
                cmd,
                check=False,
                text=True,
                capture_output=capture,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as e:
            # Normalize the timeout into a CompletedProcess-like result
            stdout = (
                e.stdout
                if isinstance(e.stdout, str)
                else (e.stdout.decode() if e.stdout else "")
            )
            stderr = (
                e.stderr
                if isinstance(e.stderr, str)
                else (e.stderr.decode() if e.stderr else "")
            )
            return subprocess.CompletedProcess(
                cmd, returncode=124, stdout=stdout, stderr=stderr
            )

        logging.debug(
            f"docker compose command run:\n"
            f"CMD: {' '.join(cmd)}\n"
            f"with exit code {result.returncode}\n"
            f"STDOUT:\n{result.stdout}\n"
            f"STDERR:\n{result.stderr}"
        )

        if result.returncode != 0:
            logging.warning(
                "docker compose command failed "
                f"with exit code {result.returncode}\n"
                f"CMD: {' '.join(cmd)}\n"
                f"STDOUT:\n{result.stdout}\n"
                f"STDERR:\n{result.stderr}"
            )

        return result

    finally:
        for p in tmp_paths:
            try:
                p.unlink(missing_ok=True)
            except Exception as e:
                logging.debug(f"Failed to remove temp compose file {p}: {e}")


def run_compose_pull_stream(
    yamls: str | Iterable[str],
    *services: str,
    project_name: Optional[str] = None,
    on_line: Optional[Callable[[str], None]] = None,
) -> subprocess.CompletedProcess[str]:
    """
    Run `docker compose pull <services>` streaming stdout line-by-line.

    Each decoded line is passed to `on_line` as it arrives, so callers can
    parse per-image pull progress while the command is still running.
    """
    if isinstance(yamls, str):
        yaml_list = [yamls]
    else:
        yaml_list = list(yamls)

    if not yaml_list:
        raise ValueError(
            "run_compose_pull_stream: at least one YAML must be provided"
        )

    tmp_paths: list[Path] = []
    try:
        for yml in yaml_list:
            with tempfile.NamedTemporaryFile(
                "w", suffix=".yml", delete=False
            ) as tmp:
                tmp.write(yml)
                tmp_paths.append(Path(tmp.name))

        cmd: list[str] = ["docker", "compose"]
        if project_name:
            cmd += ["-p", compose_project_name(project_name)]
        for p in tmp_paths:
            cmd += ["-f", str(p)]
        cmd += ["pull", *services]

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        lines: list[str] = []
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\n")
            lines.append(line)
            if on_line:
                try:
                    on_line(line)
                except Exception as e:
                    logging.debug("Failed handling pull progress line: %s", e)
        returncode = proc.wait()

        logging.debug(
            f"docker compose pull command run:\n"
            f"CMD: {' '.join(cmd)}\n"
            f"with exit code {returncode}\n"
            f"OUTPUT:\n{chr(10).join(lines)}"
        )

        return subprocess.CompletedProcess(
            cmd, returncode=returncode, stdout="\n".join(lines), stderr=""
        )
    finally:
        for p in tmp_paths:
            try:
                p.unlink(missing_ok=True)
            except Exception as e:
                logging.debug(f"Failed to remove temp compose file {p}: {e}")


def logs_compose_args(
    *,
    follow: bool = False,
    tail: Optional[int] = None,
    since: Optional[str] = None,
) -> list[str]:
    """
    Build the `docker compose logs` flag list shared by service- and
    environment-level log commands.
    """
    args: list[str] = []
    if follow:
        args.append("--follow")
    if tail is not None:
        args += ["--tail", str(tail)]
    if since:
        args += ["--since", since]
    return args


def build_docker_image(
    dockerfile_path: Path,
    context_path: Path,
    tag: str,
    *,
    build_args: Optional[list[str]] = None,
    ssh: Optional[list[str]] = None,
    verbose: bool = True,
) -> subprocess.CompletedProcess[str]:
    """
    Build a Docker image using the specified Dockerfile and context
    directory.

    Args:
        dockerfile_path (Path): Path to the Dockerfile.
        context_path (Path): Path to the Docker build context (directory).
        tag (str): The resulting image tag, e.g. "myapp:latest".
        build_args (Optional[list[str]]): "KEY=VALUE" entries passed as
            `docker build --build-arg`.
        ssh (Optional[list[str]]): BuildKit SSH agent sockets/keys passed
            as `docker build --ssh` (e.g. `default`), for Dockerfiles
            using `RUN --mount=type=ssh`.

    Returns:
        subprocess.CompletedProcess[str]: The result of the docker build
        command.
    """

    if not dockerfile_path.exists():
        Util.print_error_and_die(f"Dockerfile not found: {dockerfile_path}")

    if not context_path.exists() or not context_path.is_dir():
        Util.print_error_and_die(
            f"Invalid Docker build context: {context_path}"
        )

    cmd = [
        "docker",
        "build",
        "-t",
        tag,
        "-f",
        str(dockerfile_path),
    ]
    for arg in build_args or []:
        cmd += ["--build-arg", arg]
    for ssh_spec in ssh or []:
        cmd += ["--ssh", ssh_spec]
    cmd += [
        "--progress=auto",
        str(context_path),
    ]

    logging.info(f"Building Docker image '{tag}'")
    logging.debug(f"Docker build command: {' '.join(cmd)}")

    # `--ssh` is a BuildKit-only flag; force BuildKit on for engines that
    # still default to the legacy builder.
    env = {**os.environ, "DOCKER_BUILDKIT": "1"} if ssh else None

    if verbose:
        process = subprocess.run(
            cmd,
            check=False,
            text=True,
            stdout=None,
            stderr=None,
            env=env,
        )
    else:
        process = subprocess.run(
            cmd,
            check=False,
            text=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )

    if process.returncode != 0:
        logging.warning(
            f"Docker build failed with exit code {process.returncode}"
        )
        Util.print_error_and_die(f"Docker build failed for image '{tag}'")

    logging.info(f"Docker image '{tag}' built successfully.")
    return process


def render_container(
    cnt: ContainerCfg, labels: Optional[list[str]]
) -> dict[str, Any]:
    """
    Render a compose service fragment from container config.

    Only populated/non-empty fields are emitted, keeping rendered compose YAML
    compact and avoiding noisy null/default entries.
    """
    container_def: dict[str, Any] = {}
    if cnt.image:
        container_def["image"] = cnt.image
    if cnt.run_hostname:
        container_def["hostname"] = cnt.run_hostname
    if cnt.run_container_name:
        container_def["container_name"] = cnt.run_container_name
    if cnt.workdir:
        container_def["working_dir"] = cnt.workdir
    if cnt.command:
        container_def["command"] = cnt.command
    if cnt.is_init():
        container_def["init"] = True
    if cnt.is_privileged():
        container_def["privileged"] = True
    if cap_add := _non_empty(cnt.cap_add):
        container_def["cap_add"] = cap_add
    all_volumes = _non_empty((cnt.volumes or []) + (cnt.run_volumes or []))
    if all_volumes:
        container_def["volumes"] = [
            Util.translate_volume_binding(volume) for volume in all_volumes
        ]
    all_environment = _non_empty(
        _merge_environment(cnt.environment, cnt.run_environment)
    )
    if all_environment:
        container_def["environment"] = all_environment
    if ports := _non_empty(cnt.ports):
        container_def["ports"] = ports
    if cnt.networks and cnt.network_mode:
        raise ValueError(
            f"container '{cnt.tag}': 'networks' and 'network_mode' are "
            "mutually exclusive in Docker Compose -- set only one."
        )
    aliases = _non_empty(cnt.network_aliases)
    if aliases and cnt.network_mode:
        raise ValueError(
            f"container '{cnt.tag}': 'network_aliases' needs a network, "
            "not 'network_mode'."
        )
    if aliases:
        container_def["networks"] = {
            net: {"aliases": aliases} for net in cnt.networks or ["default"]
        }
    elif cnt.networks:
        container_def["networks"] = cnt.networks
    if cnt.network_mode:
        container_def["network_mode"] = cnt.network_mode
    if extra_hosts := _non_empty(cnt.extra_hosts):
        container_def["extra_hosts"] = extra_hosts
    if cnt.user:
        container_def["user"] = cnt.user
    if group_add := _non_empty(cnt.group_add):
        container_def["group_add"] = group_add
    if cnt.cpuset:
        container_def["cpuset"] = cnt.cpuset
    if cnt.cpus or cnt.memory:
        limits: dict[str, Any] = {}
        if cnt.cpus:
            limits["cpus"] = cnt.cpus
        if cnt.memory:
            limits["memory"] = cnt.memory
        container_def["deploy"] = {"resources": {"limits": limits}}
    if cnt.healthcheck:
        healthcheck_def: dict[str, Any] = {"test": cnt.healthcheck.test}
        if cnt.healthcheck.interval:
            healthcheck_def["interval"] = cnt.healthcheck.interval
        if cnt.healthcheck.timeout:
            healthcheck_def["timeout"] = cnt.healthcheck.timeout
        if cnt.healthcheck.retries is not None:
            healthcheck_def["retries"] = cnt.healthcheck.retries
        if cnt.healthcheck.start_period:
            healthcheck_def["start_period"] = cnt.healthcheck.start_period
        container_def["healthcheck"] = healthcheck_def
    merged_labels = _merge_labels(labels, cnt.labels, cnt.run_labels)
    if merged_labels:
        container_def["labels"] = merged_labels
    return container_def


def _non_empty(entries: Optional[list[str]]) -> list[str]:
    """
    Drop entries that resolved to an empty string.

    Lets a template make a list entry optional per instance -- e.g.
    `ports: ["#{svc.properties.ssh_port_map}"]` publishes nothing when
    that property is left empty, instead of rendering an invalid `""`.
    """
    return [entry for entry in entries or [] if str(entry).strip()]


def _merge_environment(
    declared: Optional[list[str]],
    run: Optional[list[str]],
) -> list[str]:
    """
    Merge declared and run (computed, transient) ``"KEY=VALUE"`` entries.

    A run entry replaces a declared entry with the same key in place, so
    a value computed at render time (``ContainerCfg.run_environment``)
    always wins over a stale or placeholder declared one; new keys are
    appended in order.
    """
    if not run:
        return list(declared or [])
    merged: dict[str, str] = {}
    for entry in (declared or []) + run:
        key = entry.partition("=")[0]
        merged[key] = entry
    return list(merged.values())


def _merge_labels(
    service_labels: Optional[list[str]],
    container_labels: Optional[list[str]],
    run_labels: Optional[list[str]] = None,
) -> list[str]:
    """
    Merge service-level, container-level, and run (ingress-computed,
    transient) ``"key=value"`` labels.

    Precedence on key conflict: service < container < run. Container-level
    labels let a plugin target routing/ingress labels at one container in a
    multi-container service without labeling the whole service; run labels
    (``ContainerCfg.run_labels``) win over both since they are computed
    fresh on every `start()` (e.g. by `Environment._apply_ingress_plan`) and
    must never be shadowed by a stale declared label of the same key.
    """
    merged: dict[str, str] = {}
    for entry in service_labels or []:
        key, _, value = entry.partition("=")
        merged[key] = value
    for entry in container_labels or []:
        key, _, value = entry.partition("=")
        merged[key] = value
    for entry in run_labels or []:
        key, _, value = entry.partition("=")
        merged[key] = value
    return [f"{key}={value}" for key, value in merged.items()]


def build_container(container: ContainerCfg, *, verbose: bool = False) -> None:
    """
    Validate build config and execute Docker image build for a container.
    """
    if not container.build:
        Util.print_error_and_die(
            f"Container '{container.tag}' "
            f"does not have a build configuration."
        )

    if build := container.build:
        if not build.dockerfile_path:
            Util.print_error_and_die(
                f"Container '{container.tag}' "
                f"build configuration is missing "
                f"a Dockerfile path."
            )
        if not build.context_path:
            Util.print_error_and_die(
                f"Container '{container.tag}' "
                f"build configuration is missing "
                f"a build context path."
            )

        if build.dockerfile_path and build.context_path:
            build_docker_image(
                Path(build.dockerfile_path),
                Path(build.context_path),
                container.image or "",
                build_args=build.args,
                ssh=build.ssh,
                verbose=verbose,
            )
