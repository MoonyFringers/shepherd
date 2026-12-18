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
import re
import subprocess
import time
from typing import IO, Any, Optional, cast, override

import yaml

from config import ConfigMng, EnvironmentCfg
from config.config import InitCfg, ProbeCfg, VolumeCfg
from environment import Environment
from environment.environment import (
    NonRecoverableStartError,
    NonRecoverableStopError,
    ProbeRunResult,
    PullImageProgress,
)
from service import ServiceFactory
from util.util import Util

from .docker_compose_util import (
    compose_project_name,
    logs_compose_args,
    render_container,
    run_compose,
    run_compose_pull_stream,
)

# `docker compose pull` output has no per-line service attribution: layer
# lines are keyed by a short layer hash, not by service or image. Each
# image's layers are bracketed by summary lines ("Image <ref> Pulling" /
# "Image <ref> Pulled"), and compose pulls images sequentially, so we track
# a "current image" and attribute layer lines to it on a best-effort basis.
_PULL_IMAGE_LINE_RE = re.compile(
    r"^\s*Image\s+(?P<image>\S+)\s+(?P<status>Pulling|Pulled)\s*$"
)
_PULL_LAYER_LINE_RE = re.compile(
    r"^\s*(?P<layer>[0-9a-fA-F]{6,})\s+"
    r"(?P<status>Pulling fs layer|Waiting|Downloading|"
    r"Verifying Checksum|Download complete|Extracting|"
    r"Pull complete|Already exists)"
)


class _PullProgressTracker:
    """Stateful, best-effort parser for `docker compose pull` output."""

    def __init__(self) -> None:
        self._current_image: Optional[str] = None
        self._layers_seen: set[str] = set()
        self._layers_done: set[str] = set()

    def parse(self, line: str) -> Optional[tuple[str, str, Optional[int]]]:
        """Feed one output line; returns (image, status, percent) or
        None if the line carries no attributable progress."""
        image_match = _PULL_IMAGE_LINE_RE.match(line)
        if image_match:
            image = image_match.group("image")
            status = image_match.group("status")
            if status == "Pulling":
                self._current_image = image
                self._layers_seen = set()
                self._layers_done = set()
                return image, "pulling", None
            self._current_image = None
            return image, "pulled", 100

        if not self._current_image:
            return None
        layer_match = _PULL_LAYER_LINE_RE.match(line)
        if not layer_match:
            return None
        layer = layer_match.group("layer")
        status = layer_match.group("status")
        self._layers_seen.add(layer)
        if status in ("Pull complete", "Already exists"):
            self._layers_done.add(layer)
        percent = round(len(self._layers_done) / len(self._layers_seen) * 100)
        return self._current_image, status, percent


def _is_bind_mount(vol: VolumeCfg) -> bool:
    """Return True when *vol* is a local bind-mount (type=none, o=bind)."""
    return bool(
        vol.driver == "local"
        and vol.driver_opts
        and vol.driver_opts.get("type") == "none"
        and vol.driver_opts.get("o") == "bind"
    )


_NETWORK_FS_TYPES = frozenset({"nfs", "nfs4", "cifs", "smb", "smb3"})


def _is_network_mount(vol: VolumeCfg) -> bool:
    """Return True when *vol* is a local-driver mount of a network share.

    Such a volume only holds a mount definition: its data lives on the
    remote share (often another service of the same env whose data dir is
    already part of the env directory), and with the env stopped the share
    may not even be reachable. It is neither archived nor restored.
    """
    return bool(
        vol.driver in (None, "local")
        and vol.driver_opts
        and str(vol.driver_opts.get("type", "")).lower() in _NETWORK_FS_TYPES
    )


class _ProcStream:
    """Wraps subprocess stdout; calls ``proc.wait()`` on close.

    Using ``proc.stdout`` directly would leave the child process as a zombie
    until it is garbage-collected.  This wrapper ensures the process is reaped
    as soon as the caller is done reading.
    """

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        assert proc.stdout is not None
        self._proc = proc
        self._inner: IO[bytes] = proc.stdout
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def read(self, n: int = -1) -> bytes:
        return self._inner.read(n)

    def flush(self) -> None:
        self._inner.flush()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._inner.close()
            self._proc.wait()

    def __enter__(self) -> _ProcStream:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class DockerComposeEnv(Environment):
    _command_category_width = 16

    def __init__(
        self,
        config: ConfigMng,
        svcFactory: ServiceFactory,
        envCfg: EnvironmentCfg,
        cli_flags: Optional[dict[str, Any]] = None,
    ):
        """Initialize a Docker Compose environment."""
        super().__init__(config, svcFactory, envCfg, cli_flags=cli_flags)
        self._started_init_keys: set[str] = set()

    @override
    def ensure_resources_impl(self):
        """Ensure the environment resources are available."""
        if self.envCfg.volumes:
            for vol in self.envCfg.volumes:
                if _is_bind_mount(vol):
                    assert vol.driver_opts is not None
                    device_path = vol.driver_opts.get("device")
                    if device_path:
                        Util.ensure_dir(
                            Util.translate_host_path(device_path), vol.tag
                        )

    @override
    def volumes_need_elevated_permissions(self) -> bool:
        """Return True if any bind-mount volume path requires sudo to archive.

        Uses a recursive ``os.walk`` check (same approach as
        ``TarStreamProducer._is_env_readable``) so that directories whose
        root is accessible but whose contents are owned by a container user
        (e.g. a postgres data directory) are correctly detected.  Docker
        named/external volumes are excluded — they are streamed via a
        ``docker run`` container, so host-side permission checks do not apply.
        """
        for vol in self.envCfg.volumes or []:
            if _is_bind_mount(vol):
                assert vol.driver_opts is not None
                device = vol.driver_opts.get("device", "")
                if device and not self._is_path_tree_readable(device):
                    return True
        return False

    def _resolved_volume_name(self, vol: VolumeCfg) -> str:
        """Return the actual Docker volume name for a non-bind-mount volume.

        External volumes use their own explicit name. Volumes shepherd
        renders itself never carry a `name:` entry in the generated compose
        YAML, so Compose applies its default project-scoped naming
        (`<project>_<volume>`) — and every compose invocation in this class
        runs with `-p compose_project_name(envCfg.tag)` (see `_run_compose`).
        Resolving to bare
        `vol.tag` here would look up a volume Compose never created; Docker
        would silently auto-vivify an empty one instead of erroring.
        """
        if vol.is_external() and vol.name:
            return vol.name
        return f"{compose_project_name(self.envCfg.tag)}_{vol.tag}"

    @override
    def get_volume_tar_streams(
        self, allow_sudo: bool = False
    ) -> list[tuple[str, IO[bytes]]]:
        """Return one ``(volume_tag, tar_stream)`` pair per volume.

        Bind-mounts are streamed directly from the host path (sudo only when
        ``allow_sudo=True`` *and* the path is not fully readable by the
        current process).  Named and external volumes are streamed via a
        temporary ``docker run`` container so no knowledge of Docker's
        internal volume storage layout is required.  Network-share mounts
        and named volumes Docker does not know yet (env never started) are
        skipped: there is no local data to archive, and streaming a missing
        volume would make ``docker run`` silently create an empty one.
        """
        if not self.envCfg.volumes:
            return []
        result: list[tuple[str, IO[bytes]]] = []
        for vol in self.envCfg.volumes:
            if _is_network_mount(vol):
                continue
            if _is_bind_mount(vol):
                assert vol.driver_opts is not None
                device = vol.driver_opts.get("device", "")
                result.append(
                    (vol.tag, self._path_tar_stream(device, allow_sudo))
                )
            else:
                vol_name = self._resolved_volume_name(vol)
                if not self._docker_volume_exists(vol_name):
                    continue
                result.append(
                    (vol.tag, self._docker_volume_tar_stream(vol_name))
                )
        return result

    def _docker_volume_exists(self, vol_name: str) -> bool:
        return (
            subprocess.run(
                ["docker", "volume", "inspect", vol_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            == 0
        )

    def _is_path_tree_readable(self, path: str) -> bool:
        return Util.is_tree_readable(path)

    def _path_tar_stream(
        self, path: str, allow_sudo: bool = False
    ) -> IO[bytes]:
        readable = self._is_path_tree_readable(path)
        cmd = (
            ["sudo", "tar", "-cC", path, "."]
            if not readable and allow_sudo
            else ["tar", "-cC", path, "."]
        )
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        return cast(IO[bytes], _ProcStream(proc))

    def _docker_volume_tar_stream(self, vol_name: str) -> IO[bytes]:
        proc = subprocess.Popen(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{vol_name}:/mnt",
                "busybox:stable-glibc",
                "tar",
                "-cC",
                "/mnt",
                ".",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return cast(IO[bytes], _ProcStream(proc))

    @override
    def remove_local_volumes(self) -> None:
        for vol in self.envCfg.volumes or []:
            if _is_bind_mount(vol):
                assert vol.driver_opts is not None
                device = Util.translate_host_path(
                    vol.driver_opts.get("device", "")
                )
                if device:
                    Util.delete_dir(device)
            else:
                vol_name = self._resolved_volume_name(vol)
                subprocess.run(
                    ["docker", "volume", "rm", "--force", vol_name],
                    check=True,
                )

    @override
    def restore_local_volumes(self) -> None:
        for vol in self.envCfg.volumes or []:
            if _is_bind_mount(vol) or _is_network_mount(vol):
                continue
            vol_name = self._resolved_volume_name(vol)
            src = os.path.join(self.get_path(), "volumes", vol.tag)
            if not os.path.isdir(src):
                logging.warning(
                    "Volume snapshot directory missing, skipping restore: %s",
                    src,
                )
                continue
            try:
                subprocess.run(
                    ["docker", "volume", "create", vol_name], check=True
                )
                subprocess.run(
                    [
                        "docker",
                        "run",
                        "--rm",
                        "-v",
                        f"{src}:/src:ro",
                        "-v",
                        f"{vol_name}:/dst",
                        "busybox:stable-glibc",
                        "sh",
                        "-c",
                        "cp -a /src/. /dst/",
                    ],
                    check=True,
                )
            except subprocess.CalledProcessError as exc:
                raise RuntimeError(
                    f"Failed to restore Docker volume '{vol_name}': {exc}"
                ) from exc

    @override
    def clone_impl(self, dst_env_tag: str) -> DockerComposeEnv:
        """Clone the environment."""
        clonedCfg = self.configMng.env_cfg_from_other(self.to_config())
        clonedCfg.tag = dst_env_tag
        clonedEnv = DockerComposeEnv(
            self.configMng,
            self.svcFactory,
            clonedCfg,
            cli_flags=self.cli_flags,
        )
        return clonedEnv

    @override
    def start_impl(
        self,
        started_gate_keys: set[str],
        probe_results: Optional[list[ProbeRunResult]] = None,
    ) -> set[str]:
        """
        Start only gates whose probe requirements are currently satisfied.

        Each gate is brought up using a compose stack that includes:
        - all previously started gates
        - the gate being opened now
        This keeps dependencies visible to compose while preserving
        phased start.
        """
        rendered_map = self.envCfg.status.rendered_config or {}
        if not rendered_map:
            return set()

        probe_status: dict[str, bool] = {"base": True}
        if probe_results:
            for result in probe_results:
                probe_status[result.tag] = (
                    result.exit_code == 0
                ) and not result.timed_out

        started_now: set[str] = set()
        for gate_key in rendered_map:
            if gate_key in started_gate_keys:
                continue

            if gate_key != "ungated":
                required_tags = [tag for tag in gate_key.split("|") if tag]
                if not required_tags:
                    continue
                if not all(
                    probe_status.get(tag, False) for tag in required_tags
                ):
                    continue

            # Include already-open gates so compose operates on one
            # coherent view.
            compose_stack = [
                rendered_map[k]
                for k in rendered_map.keys()
                if k in started_gate_keys or k == gate_key
            ]
            missing = self._find_missing_images(compose_stack)
            if missing:
                try:
                    pull_result = self._run_compose_pull_streaming(
                        compose_stack,
                        missing,
                        category=f"pull:{gate_key}",
                    )
                finally:
                    self.clear_pull_state()
                if pull_result.returncode != 0:
                    raise NonRecoverableStartError(
                        f"Failed to pull images for gate '{gate_key}' "
                        f"for environment '{self.envCfg.tag}'."
                    )
            cp = self._run_compose(
                compose_stack,
                "up",
                "-d",
                capture=not self._is_verbose(),
                category=f"start:{gate_key}",
            )
            if cp.returncode != 0:
                raise NonRecoverableStartError(
                    f"Failed to start gate '{gate_key}' "
                    f"for environment '{self.envCfg.tag}'."
                )
            started_now.add(gate_key)

        return started_now

    @override
    def on_start_cycle_begin(self) -> None:
        self._started_init_keys.clear()

    @override
    def run_inits(
        self,
        started_gate_keys: set[str],
        probe_results: Optional[list[ProbeRunResult]],
    ) -> None:
        """Run container init scripts that are now eligible and
        not yet executed."""
        rendered_map = self.envCfg.status.rendered_config or {}
        if not rendered_map:
            return

        probe_status: dict[str, bool] = {"base": True}
        if probe_results:
            for result in probe_results:
                probe_status[result.tag] = (
                    result.exit_code == 0
                ) and not result.timed_out

        self._run_eligible_inits(
            rendered_map=rendered_map,
            active_gate_keys=started_gate_keys,
            probe_status=probe_status,
        )

    def _service_gate_key(self, service: Any) -> str:
        when_probes = (
            service.svcCfg.start.when_probes
            if service.svcCfg.start and service.svcCfg.start.when_probes
            else None
        )
        return "|".join(when_probes) if when_probes else "ungated"

    def _are_probes_open(
        self, when_probes: Optional[list[str]], probe_status: dict[str, bool]
    ) -> bool:
        required_tags = when_probes or []
        if not required_tags:
            return True
        return all(probe_status.get(tag, False) for tag in required_tags)

    def _run_eligible_inits(
        self,
        *,
        rendered_map: dict[str, str],
        active_gate_keys: set[str],
        probe_status: dict[str, bool],
    ) -> None:
        """
        Execute init scripts once, after both service gate and
        init gate are open.
        """
        for svc in self.services:
            gate_key = self._service_gate_key(svc)
            if gate_key not in active_gate_keys:
                continue

            containers = svc.svcCfg.containers or []
            for container in containers:
                service_name = container.run_container_name or ""
                if not service_name:
                    continue
                for init in container.inits or []:
                    if not self._is_init_eligible(
                        svc_tag=svc.svcCfg.tag,
                        container_tag=container.tag,
                        init=init,
                        probe_status=probe_status,
                    ):
                        continue

                    compose_stack = [
                        rendered_map[k]
                        for k in rendered_map.keys()
                        if k in active_gate_keys
                    ]
                    script = init.script or init.script_path or ""
                    if not script:
                        continue

                    init_key = f"{svc.svcCfg.tag}|{container.tag}|{init.tag}"
                    cp = self._run_compose(
                        compose_stack,
                        "exec",
                        "-T",
                        service_name,
                        "sh",
                        "-lc",
                        script,
                        capture=not self._is_verbose(),
                        category=f"init:{init_key}",
                    )
                    if cp.returncode != 0:
                        self._record_compose_failure(
                            cp, category=f"init:{init_key}"
                        )
                        raise NonRecoverableStartError(
                            f"Failed to run init '{init.tag}' "
                            f"for container '{container.tag}' "
                            f"in environment '{self.envCfg.tag}'."
                        )
                    self._started_init_keys.add(init_key)

    def _is_init_eligible(
        self,
        *,
        svc_tag: str,
        container_tag: str,
        init: InitCfg,
        probe_status: dict[str, bool],
    ) -> bool:
        # `_started_init_keys` guarantees idempotency across
        # probe polling cycles.
        init_key = f"{svc_tag}|{container_tag}|{init.tag}"
        if init_key in self._started_init_keys:
            return False
        return self._are_probes_open(init.when_probes, probe_status)

    @override
    def stop_impl(self):
        """Halt the environment."""
        rendered_map = self.envCfg.status.rendered_config
        if rendered_map:
            result = self._run_compose(
                list(rendered_map.values()),
                "down",
                capture=not self._is_verbose(),
                category="stop",
            )
            if result.returncode != 0:
                raise NonRecoverableStopError(
                    f"Failed to halt environment '{self.envCfg.tag}' "
                    f"(docker compose down exited {result.returncode})."
                )

    @override
    def reload_impl(self):
        """Reload the environment."""
        rendered_map = self.envCfg.status.rendered_config
        if rendered_map:
            self._run_compose(
                list(rendered_map.values()),
                "restart",
                capture=not self._is_verbose(),
                category="reload",
            )

    @override
    def get_logs_impl(
        self,
        follow: bool = False,
        tail: Optional[int] = None,
        since: Optional[str] = None,
    ):
        """
        Show logs (combined stdout+stderr) for every service/container in the
        environment, interleaved and prefixed by service name — the same
        behavior as running `docker compose logs` with no service argument.
        """
        rendered_map = self.envCfg.status.rendered_config
        if not rendered_map:
            Util.print_error_and_die(
                f"Environment: '{self.envCfg.tag}' is not running."
            )
            return
        log_args = logs_compose_args(follow=follow, tail=tail, since=since)
        # `follow` blocks and streams live, so it is never buffered/captured.
        capture = not self._is_verbose() and not follow
        self._run_compose(
            list(rendered_map.values()),
            "logs",
            *log_args,
            capture=capture,
            category="logs",
        )

    @override
    def render_target_impl(self, resolved: bool = False) -> dict[str, str]:
        """
        Render the full docker-compose YAML configuration for the environment.

        Args:
            resolved: If True, ensure placeholders in envCfg and child services
                      are resolved before rendering.
        """
        was_resolved = self.envCfg.is_resolved()
        changed_state = False

        try:
            if resolved and not was_resolved:
                self.envCfg.set_resolved()
                changed_state = True
            elif not resolved and was_resolved:
                self.envCfg.set_unresolved()
                changed_state = True

            ungated_compose_config: dict[str, Any] = {
                "name": compose_project_name(self.envCfg.tag),
                "services": {},
                "networks": {},
                "volumes": {},
            }

            gated_compose_config: dict[str, Any] = {
                "ungated": ungated_compose_config,
            }

            # --- Networks ---
            if self.envCfg.networks:
                for net in self.envCfg.networks:
                    net_config = {}

                    if net.is_external():
                        if net.name:
                            net_config["name"] = net.name
                        net_config["external"] = True
                    else:
                        if net.name:
                            net_config["name"] = net.name
                        if net.driver:
                            net_config["driver"] = net.driver
                        if net.attachable is not None:
                            net_config["attachable"] = net.is_attachable()
                        if net.enable_ipv6 is not None:
                            net_config["enable_ipv6"] = net.is_enable_ipv6()
                        if net.internal is not None:
                            net_config["internal"] = net.is_internal()
                        if net.driver_opts:
                            net_config["driver_opts"] = net.driver_opts
                        if net.ipam:
                            net_config["ipam"] = net.ipam

                    ungated_compose_config["networks"][net.tag] = net_config

            # --- Volumes ---
            if self.envCfg.volumes:
                for vol in self.envCfg.volumes:
                    vol_config = {}

                    if vol.is_external():
                        if vol.name:
                            vol_config["name"] = vol.name
                        vol_config["external"] = True
                    else:
                        if vol.driver:
                            vol_config["driver"] = vol.driver
                        if vol.driver_opts:
                            driver_opts = dict(vol.driver_opts)
                            device_path = driver_opts.get("device")
                            if device_path:
                                driver_opts["device"] = (
                                    Util.translate_host_path(device_path)
                                )
                            vol_config["driver_opts"] = driver_opts
                        if vol.labels:
                            vol_config["labels"] = vol.labels

                    ungated_compose_config["volumes"][vol.tag] = vol_config

            # --- Services ---
            for svc in self.services:
                when_probes = (
                    svc.svcCfg.start.when_probes
                    if svc.svcCfg.start and svc.svcCfg.start.when_probes
                    else None
                )

                probe_key = "|".join(when_probes) if when_probes else "ungated"

                if probe_key not in gated_compose_config:
                    gated_compose_config[probe_key] = {
                        "name": compose_project_name(self.envCfg.tag),
                        "services": {},
                    }
                compose_config = gated_compose_config[probe_key]

                svc_yaml = yaml.safe_load(
                    svc.render_target_impl(resolved=resolved)
                )
                compose_config["services"].update(svc_yaml["services"])

            # --- Render YAML ---
            rendered_gated_map: dict[str, str] = {}
            for probe_key, compose_config in gated_compose_config.items():
                rendered_yaml = yaml.dump(compose_config, sort_keys=False)
                rendered_gated_map[probe_key] = rendered_yaml

            return rendered_gated_map
        finally:
            if changed_state:
                if was_resolved:
                    self.envCfg.set_resolved()
                else:
                    self.envCfg.set_unresolved()

    @override
    def render_target_merged(self, resolved: bool = False) -> str:
        rendered = self.render_target(resolved)
        base_yaml = rendered.get("ungated")
        if not base_yaml:
            return ""

        base_cfg = cast(dict[str, Any], yaml.safe_load(base_yaml) or {})
        base_services = cast(
            dict[str, Any], base_cfg.setdefault("services", {})
        )
        base_networks = cast(
            dict[str, Any], base_cfg.setdefault("networks", {})
        )
        base_volumes = cast(dict[str, Any], base_cfg.setdefault("volumes", {}))

        for gate_key, gate_yaml in rendered.items():
            if gate_key == "ungated":
                continue
            gate_cfg = cast(dict[str, Any], yaml.safe_load(gate_yaml) or {})
            base_services.update(gate_cfg.get("services") or {})
            base_networks.update(gate_cfg.get("networks") or {})
            base_volumes.update(gate_cfg.get("volumes") or {})

        return yaml.dump(base_cfg, sort_keys=False)

    def render_probe_service(
        self, probe: ProbeCfg, labels: Optional[list[str]] = None
    ) -> Optional[dict[str, Any]]:
        """
        Render a probe as a docker-compose service definition.
        """
        if not probe.container:
            return None

        svc = render_container(probe.container, labels)

        if probe.script:
            svc["command"] = probe.script

        svc.setdefault("restart", "no")

        return svc

    @override
    def render_probes_target_impl(
        self, probe_tag: Optional[str], resolved: bool
    ) -> Optional[str]:
        was_resolved = self.envCfg.is_resolved()
        changed_state = False

        if not self.envCfg.probes:
            return None

        try:
            if resolved and not was_resolved:
                self.envCfg.set_resolved()
                changed_state = True
            elif not resolved and was_resolved:
                self.envCfg.set_unresolved()
                changed_state = True

            compose_config: dict[str, Any] = {
                "name": compose_project_name(self.envCfg.tag),
                "services": {},
            }
            services_def: dict[str, Any] = compose_config["services"]

            probes = self.envCfg.probes
            if probe_tag is not None:
                probes = [p for p in probes if p.tag == probe_tag]
                if not probes:
                    return None

            for probe in probes:
                svc = self.render_probe_service(probe, labels=None)
                if svc:
                    services_def[probe.tag] = svc

            if not services_def:
                return None

            return yaml.dump(compose_config, sort_keys=False)

        finally:
            if changed_state:
                if was_resolved:
                    self.envCfg.set_resolved()
                else:
                    self.envCfg.set_unresolved()

    @override
    def check_probes_impl(
        self,
        probe_tag: Optional[str],
        fail_fast: bool,
        timeout_seconds: Optional[int],
    ) -> list[ProbeRunResult]:
        """Check probes in the environment."""
        base_yaml = (
            self.envCfg.status.rendered_config["ungated"]
            if self.envCfg.status.rendered_config
            else None
        )
        if not base_yaml:
            return []

        if not self.envCfg.probes:
            return []

        probes = self.envCfg.probes
        if probe_tag is not None:
            probes = [p for p in probes if p.tag == probe_tag]
        if not probes:
            if probe_tag is not None:
                available = self.configMng.get_probe_tags(self.envCfg)
                if available:
                    tags = ", ".join(available)
                    Util.print_error_and_die(
                        f"Probe '{probe_tag}' not found in environment "
                        f"'{self.envCfg.tag}'. Available probes: {tags}."
                    )
                Util.print_error_and_die(
                    f"Probe '{probe_tag}' not found in environment "
                    f"'{self.envCfg.tag}'."
                )
            return []

        probes_yaml = self.render_probes_target(probe_tag=None, resolved=True)
        if not probes_yaml:
            return []

        results: list[ProbeRunResult] = []

        for p in probes:
            probe_service = p.tag

            started = time.time()
            timed_out = False

            # Execute probe container and capture its exit code/output
            # --no-deps: do not start dependencies
            # --rm: remove container after it exits
            cp = self._run_compose(
                [base_yaml, probes_yaml],
                "run",
                "--rm",
                "--no-deps",
                probe_service,
                capture=True,
                timeout_seconds=timeout_seconds,
                category=f"probe:{probe_service}",
            )

            duration_ms = int((time.time() - started) * 1000)

            # Timeout normalization
            if cp.returncode == 124:
                timed_out = True

            res = ProbeRunResult(
                tag=p.tag,
                exit_code=cp.returncode,
                stdout=cp.stdout or "",
                stderr=cp.stderr or "",
                duration_ms=duration_ms,
                timed_out=timed_out,
            )
            results.append(res)

            ok = (cp.returncode == 0) and not timed_out
            if fail_fast and not ok:
                break

        return results

    def status_impl(self) -> list[dict[str, str]]:
        """Get environment status (list of services with state)."""

        rendered_map = self.envCfg.status.rendered_config
        yaml = rendered_map.get("ungated") if rendered_map else None
        if not yaml:
            # Resolved: the tree normally already is, so this does not
            # toggle it. An unresolved render would flip the shared config
            # tree while `env up`'s worker thread is rendering/preparing
            # resources from it (status is polled concurrently).
            yaml = self.render_target_impl(resolved=True)["ungated"]

        result = self._run_compose(
            yaml,
            "ps",
            "--format",
            "json",
            capture=True,
            log_command=False,
        )
        stdout_str = result.stdout.strip()

        services: list[dict[str, str]] = []
        for line in stdout_str.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if obj:
                    services.append(obj)
            except json.JSONDecodeError:
                logging.debug(
                    "Ignoring non-JSON docker compose ps line for env '%s': %r",
                    self.envCfg.tag,
                    line,
                )
                continue

        logging.debug(
            "Collected %d docker compose status row(s) for env '%s'.",
            len(services),
            self.envCfg.tag,
        )
        return services

    def _find_missing_images(
        self, compose_stack: list[str]
    ) -> list[tuple[str, str, str]]:
        """Return (service_tag, compose_service_key, image) triples for
        images in the active compose stack that are absent locally.

        Use the rendered stack for resolved image names and valid pull
        targets, and the Shepherd service tags for progress display.
        """
        service_tags = {
            container.run_container_name: svc.svcCfg.tag
            for svc in self.services
            for container in svc.svcCfg.containers or []
        }
        entries: list[tuple[str, str, str]] = []
        seen_images: set[str] = set()
        for compose_yaml in compose_stack:
            config = cast(dict[str, Any], yaml.safe_load(compose_yaml))
            services = cast(
                dict[str, dict[str, Any]], config.get("services") or {}
            )
            for key, definition in services.items():
                img = cast(Optional[str], definition.get("image"))
                if not img or img in seen_images:
                    continue
                seen_images.add(img)
                result = subprocess.run(
                    [
                        "docker",
                        "image",
                        "inspect",
                        "--format",
                        "{{.Id}}",
                        img,
                    ],
                    capture_output=True,
                    text=True,
                )
                if result.returncode != 0:
                    entries.append((service_tags.get(key, key), key, img))
        return entries

    def _run_compose_pull_streaming(
        self,
        compose_stack: list[str],
        missing: list[tuple[str, str, str]],
        *,
        category: str,
    ) -> subprocess.CompletedProcess[str]:
        """Run `docker compose pull` for *missing* services, updating
        structured per-image pull progress as output streams in."""
        image_to_tag = {image: svc_tag for svc_tag, _, image in missing}
        services = [
            compose_service_key for _, compose_service_key, _ in missing
        ]
        tracker = _PullProgressTracker()

        def on_line(line: str) -> None:
            parsed = tracker.parse(line)
            if not parsed:
                return
            image, status, percent = parsed
            svc_tag = image_to_tag.get(image)
            if not svc_tag:
                return
            self.update_pull_progress(
                image,
                PullImageProgress(
                    service=svc_tag,
                    image=image,
                    status=status,
                    percent=percent,
                ),
            )

        should_log = self.is_command_log_enabled()
        result = run_compose_pull_stream(
            compose_stack,
            *services,
            project_name=self.envCfg.tag,
            on_line=on_line,
        )
        if should_log:
            self._log_compose_result(result, category=category)
        if result.returncode != 0:
            self._record_compose_failure(result, category=category)
        return result

    def _run_compose(
        self,
        yamls: str | list[str],
        *args: str,
        capture: bool = False,
        timeout_seconds: Optional[int] = None,
        log_command: bool = True,
        category: Optional[str] = None,
    ):
        """
        Unified compose execution wrapper with command/error tracking hooks.
        """
        should_log = log_command and self.is_command_log_enabled()
        result = run_compose(
            yamls,
            *args,
            capture=capture,
            project_name=self.envCfg.tag,
            timeout_seconds=timeout_seconds,
            log_command=False,
            on_command=None,
        )
        if should_log:
            self._log_compose_result(result, category=category)
        if (
            category
            and self._is_failure_tracked_category(category)
            and result.returncode != 0
        ):
            self._record_compose_failure(result, category=category)
        return result

    # Categories whose failures are surfaced via `_record_compose_failure`
    # (command-error panel + a raised exception for the caller to handle).
    # Exact-match categories go here; categories that carry a per-gate/init
    # suffix (e.g. `start:ungated`, `start:db-ready|cache-ready`) are matched
    # by prefix instead. Add new lifecycle categories to one of these two
    # sets/prefixes rather than growing the condition ad hoc.
    _FAILURE_TRACKED_EXACT_CATEGORIES = frozenset({"stop"})
    _FAILURE_TRACKED_CATEGORY_PREFIXES = ("start:",)

    @classmethod
    def _is_failure_tracked_category(cls, category: str) -> bool:
        return category in cls._FAILURE_TRACKED_EXACT_CATEGORIES or any(
            category.startswith(prefix)
            for prefix in cls._FAILURE_TRACKED_CATEGORY_PREFIXES
        )

    def _log_compose_result(
        self,
        result: Any,
        *,
        category: Optional[str],
    ) -> None:
        if not self.is_command_log_enabled():
            return
        exit_code = getattr(result, "returncode", None)
        if exit_code == 0:
            dot = "[bold green]●[/bold green]"
        elif exit_code == 124:
            dot = "[bold yellow]●[/bold yellow]"
        else:
            dot = "[bold red]●[/bold red]"

        cmd = getattr(result, "args", None)
        if isinstance(cmd, list):
            cmd_str = " ".join(cast(list[str], cmd))
        else:
            cmd_str = str(cmd) if cmd is not None else ""

        category_label = (category or "-").ljust(self._command_category_width)
        prefix = f"[cyan]{category_label}[/cyan] "
        suffix = (
            f" [dim](exit {exit_code})[/dim]" if exit_code is not None else ""
        )
        self.add_command_log(f"{dot} {prefix}{cmd_str}{suffix}")

    def _record_compose_failure(
        self,
        result: Any,
        *,
        category: str,
    ) -> None:
        stdout = (getattr(result, "stdout", "") or "").strip()
        stderr = (getattr(result, "stderr", "") or "").strip()
        parts: list[str] = []
        if stdout:
            parts.append("--- stdout ---")
            parts.append(stdout)
        if stderr:
            parts.append("--- stderr ---")
            parts.append(stderr)
        if not parts:
            return
        body = "\n".join(parts)
        self.set_command_error(
            f"Docker compose {category} failed",
            body,
        )
