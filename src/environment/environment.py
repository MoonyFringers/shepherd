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
import shutil
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from typing import IO, Any, Callable, Optional

from config import ConfigMng, EnvironmentCfg, EnvironmentTemplateCfg
from config.config import ContainerCfg, EndpointCfg, ServiceCfg, StartCfg
from ingress import (
    CORE_INGRESS_PROVIDER_TYPE_IDS,
    IngressContainerRef,
    IngressPlan,
    IngressProvider,
    TraefikIngressProvider,
    allocate_ports,
)
from service import Service, ServiceFactory
from util import Util
from util.constants import DEFAULT_COMPOSE_COMMAND_LOG_LIMIT
from util.yaml_loader import safe_load

from .render import (
    EndpointsStatus,
    build_command_error_panel,
    build_command_log_panel,
    build_env_details_tree,
    build_env_status_tree,
    build_probe_error_from_results,
    build_probe_status_tree,
    build_startup_report,
    collect_env_status,
    dump_grouped_yaml,
    format_service_gate_details,
    format_service_gate_glyphs,
    render_env_summary,
)
from .status_wait import (
    WaitForEnvStateHooks,
    wait_for_env_state,
    watch_probe_state,
)

DEFAULT_STATUS_POLL_SECONDS = 1.0

# Fixed, documented mount path for the local CA certificate inside every
# probe container of an ingress-enabled environment (see
# `Environment._apply_ingress_plan`). A probe script trusts HTTPS ingress
# by pointing its HTTP client at this path (e.g. `curl --cacert
# /etc/shepherd/ca.crt ...`).
PROBE_CA_CERT_MOUNT_PATH = "/etc/shepherd/ca.crt"


@dataclass
class ProbeRunResult:
    tag: str
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    duration_ms: Optional[int] = None
    timed_out: bool = False


@dataclass
class PullImageProgress:
    """Streaming pull state for a single image, keyed by image in
    ``Environment._pull_state``."""

    service: str
    image: str
    status: str
    percent: Optional[int] = None


class NonRecoverableStartError(RuntimeError):
    """Raised when environment start cannot continue safely."""


class NonRecoverableStopError(RuntimeError):
    """Raised when environment teardown (``docker compose down``) fails."""


class Environment(ABC):

    services: list[Service]

    def __init__(
        self,
        configMng: ConfigMng,
        svcFactory: ServiceFactory,
        envCfg: EnvironmentCfg,
        cli_flags: Optional[dict[str, Any]] = None,
    ):
        self.configMng = configMng
        self.svcFactory = svcFactory
        self.envCfg = envCfg
        self.cli_flags = cli_flags or {}
        self.services = (
            [
                self.svcFactory.new_service_from_cfg(
                    envCfg, svcCfg, cli_flags=self.cli_flags
                )
                for svcCfg in envCfg.services
            ]
            if envCfg.services
            else []
        )
        self._command_log_limit = int(
            self.cli_flags.get(
                "show_commands_limit", DEFAULT_COMPOSE_COMMAND_LOG_LIMIT
            )
        )
        if self._command_log_limit < 0:
            self._command_log_limit = 0
        self._command_log: deque[str] = deque(maxlen=self._command_log_limit)
        self._command_log_lock = threading.Lock()
        self._command_error_lock = threading.Lock()
        self._command_error: Optional[dict[str, str]] = None
        self._pull_state: dict[str, PullImageProgress] = {}
        self._pull_state_lock = threading.Lock()

    def _is_verbose(self) -> bool:
        return bool(self.cli_flags.get("verbose", False))

    def _is_quiet(self) -> bool:
        return bool(self.cli_flags.get("quiet", False))

    def _is_details(self) -> bool:
        return bool(self.cli_flags.get("details", False))

    @abstractmethod
    def clone_impl(self, dst_env_tag: str) -> Environment:
        """Clone the environment."""
        pass

    def clone(self, dst_env_tag: str) -> Environment:
        """Clone the environment."""
        return self.clone_impl(dst_env_tag)

    def start(self, timeout_seconds: Optional[int] = 60):
        """
        Start the environment in gate phases.

        Flow:
        - Render and persist the full gated config map once.
        - Start immediately-open gates (usually `ungated`).
        - Poll probes and open additional gates as they become eligible.
        - Run eligible init hooks after each successful gate-open cycle.

        If any gate start or init reports a non-recoverable failure,
        start rolls back with a best-effort `stop()` and re-raises.
        """
        self.clear_command_log()
        self.clear_command_error()
        self.clear_pull_state()
        self.on_start_cycle_begin()
        ingress = self._apply_ingress_plan()
        self.envCfg.status.rendered_config = self.render_target(True)
        self.sync_config()
        self.ensure_resources()

        # Keys are gate identities (`ungated`, `probe-a|probe-b`, ...).
        rendered_config = self.envCfg.status.rendered_config or {}
        pending_gate_keys = set(rendered_config.keys())
        started_gate_keys: set[str] = set()

        try:
            started_now = self.start_impl(
                started_gate_keys=started_gate_keys,
                probe_results=None,
            )
            started_gate_keys.update(started_now)
            pending_gate_keys -= started_now
            self.run_inits(
                started_gate_keys=started_gate_keys,
                probe_results=None,
            )
            if ingress is not None and "ungated" in started_gate_keys:
                # The proxy is always planned into the `ungated` gate (see
                # `_apply_ingress_plan`), which always starts in this first
                # cycle -- so `apply()` belongs here, not in the gated loop
                # below. Must be idempotent per the `IngressProvider`
                # contract; this call site only ever fires once per
                # `start()`.
                ingress_provider, ingress_plan = ingress
                ingress_provider.apply(ingress_plan)

            started_at = time.monotonic()
            while pending_gate_keys:
                # Re-evaluate probe state and attempt newly open gates.
                probe_results = self.check_probes(
                    probe_tag=None,
                    fail_fast=False,
                    timeout_seconds=120,
                )
                if not probe_results:
                    break

                started_now = self.start_impl(
                    started_gate_keys=started_gate_keys,
                    probe_results=probe_results,
                )
                started_gate_keys.update(started_now)
                pending_gate_keys -= started_now
                self.run_inits(
                    started_gate_keys=started_gate_keys,
                    probe_results=probe_results,
                )
                if not started_now:
                    # Nothing new opened this cycle; back off until
                    # next probe poll.
                    if timeout_seconds is not None:
                        elapsed = int(time.monotonic() - started_at)
                        if elapsed >= timeout_seconds:
                            break
                    time.sleep(1.0)
                    continue
        except NonRecoverableStartError:
            try:
                self.stop()
            except BaseException:
                logging.exception(
                    "Failed rollback stop after start failure for env '%s'",
                    self.envCfg.tag,
                )
            raise

    def _apply_ingress_plan(
        self,
    ) -> Optional[tuple[IngressProvider, IngressPlan]]:
        """
        Wire ingress for this `start()`, if `self.envCfg.ingress` opts in.

        Computes the plan from *declared* config (never running state, to
        stay idempotent across the gated startup loop -- see ADR-0008),
        issues/refreshes the environment's TLS certificate to cover exactly
        the planned SANs, writes the proxy's dynamic TLS config to disk,
        merges routing labels into the matching containers via the
        transient `ContainerCfg.run_labels` (never the declared `labels`,
        which would otherwise persist stale routes after a rename), and
        appends the proxy as a real, transient `Service`.

        Called once, before the render freeze -- returns `(provider, plan)`
        for the caller to `apply()` once the proxy's gate is up, or `None`
        when there is nothing to do (no `ingress:` config, or no container
        declares `ingress: true`).
        """
        # `getattr` rather than direct attribute access: unit tests widely
        # build lightweight `SimpleNamespace` doubles for `EnvironmentCfg`
        # that only set the fields their scenario touches. A real
        # `EnvironmentCfg` always has `ingress` (default `None`).
        ingress_cfg = getattr(self.envCfg, "ingress", None)
        if ingress_cfg is None:
            return None

        ingress_containers = [
            IngressContainerRef(service_tag=svcCfg.tag, container=container)
            for svcCfg in self.envCfg.services or []
            for container in svcCfg.containers or []
            if getattr(container, "is_ingress", lambda: False)()
        ]
        if not ingress_containers:
            return None

        from tls import CertificateAuthorityMng

        ca_mng = CertificateAuthorityMng(self.configMng)
        cert_path, key_path = ca_mng.leaf_cert_paths(self.envCfg.tag)
        dynamic_config_path = os.path.join(
            self.get_path(), "ingress", "dynamic.yml"
        )

        provider = self._resolve_ingress_provider(
            ingress_cfg.provider,
            domain=ingress_cfg.domain,
            cert_path=cert_path,
            key_path=key_path,
            dynamic_config_path=dynamic_config_path,
        )
        plan = provider.plan(self.envCfg, ingress_containers)

        ca_mng.ensure_ca([ingress_cfg.domain])
        ca_mng.issue_leaf_cert(self.envCfg.tag, list(plan.sans))

        if plan.proxy_dynamic_config is not None:
            os.makedirs(os.path.dirname(dynamic_config_path), exist_ok=True)
            with open(dynamic_config_path, "w", encoding="utf-8") as f:
                f.write(plan.proxy_dynamic_config)

        # Probes run as one-off `docker compose run --rm` containers with
        # no access to the host's trust store, so a probe script that
        # curls an ingress-fronted HTTPS endpoint has no CA to validate
        # against. Mount the CA certificate into every probe's container
        # at a fixed, documented path -- automatic, not something a probe
        # author has to know to declare, and cheap since it only happens
        # when this environment actually has ingress configured.
        for probe in self.envCfg.probes or []:
            if probe.container is not None:
                probe.container.run_volumes = [
                    f"{ca_mng.ca_cert_path()}:{PROBE_CA_CERT_MOUNT_PATH}:ro"
                ]

        containers_by_key = {
            (svcCfg.tag, container.tag): container
            for svcCfg in self.envCfg.services or []
            for container in svcCfg.containers or []
        }
        for container_plan in plan.container_plans:
            key = (container_plan.service_tag, container_plan.container_tag)
            container = containers_by_key.get(key)
            if container is not None:
                container.run_labels = list(container_plan.labels)

        proxy_svc_cfg = self._build_ingress_proxy_svc_cfg(
            plan, ingress_containers
        )
        proxy_svc = self.svcFactory.new_service_from_cfg(
            self.envCfg, proxy_svc_cfg, cli_flags=self.cli_flags
        )
        # Never persisted: `to_config()` filters services carrying this
        # marker back out before writing `.shpd.yaml`, since this
        # `ServiceCfg` is recomputed fresh on every `start()` and was never
        # part of the environment's declared config.
        setattr(proxy_svc, "_shepherd_ingress_transient", True)
        self.services.append(proxy_svc)

        return provider, plan

    def _resolve_ingress_provider(
        self,
        type_id: str,
        *,
        domain: str,
        cert_path: str,
        key_path: str,
        dynamic_config_path: str,
    ) -> IngressProvider:
        """Resolve `type_id` to an `IngressProvider` instance: the core
        `"traefik"` built-in (constructed directly, mirroring how
        `RemoteMng._build_backend` handles its own built-ins before falling
        through to the plugin registry), or a plugin-registered provider
        via `self.configMng.pluginRuntimeMng` -- the same late-bound
        attachment point `factory/shpd_env_factory.py` and
        `factory/shpd_svc_factory.py` already use to resolve plugin
        factories, so no `Environment.__init__` change is needed to reach
        it. Plugin providers are constructed with no arguments (see
        `IngressProviderFactory`); a plugin wanting the core-computed cert
        paths must fetch them itself via `CertificateAuthorityMng`.
        """
        if type_id in CORE_INGRESS_PROVIDER_TYPE_IDS:
            # Deterministic, env-tag-scoped host ports -- two environments
            # both running ingress must not collide on the conventional
            # :80/:443 (see `ingress.allocate_ports`).
            http_port, https_port = allocate_ports(self.envCfg.tag)
            return TraefikIngressProvider(
                domain=domain,
                http_port=http_port,
                https_port=https_port,
                tls_cert_path=cert_path,
                tls_key_path=key_path,
                dynamic_config_host_path=dynamic_config_path,
            )
        plugin_runtime_mng = self.configMng.pluginRuntimeMng
        if plugin_runtime_mng is not None:
            provider = plugin_runtime_mng.build_ingress_provider(type_id)
            if provider is not None:
                return provider
        Util.print_error_and_die(
            f"Unknown ingress provider '{type_id}' for environment "
            f"'{self.envCfg.tag}'."
        )
        raise SystemExit(1)  # unreachable: print_error_and_die exits above

    def _build_ingress_proxy_svc_cfg(
        self,
        plan: IngressPlan,
        ingress_containers: list[IngressContainerRef],
    ) -> ServiceCfg:
        """Translate `plan.proxy_spec` (a config-model-free description --
        see `ingress.IngressProxySpec`) into a real `ServiceCfg`. Providers
        never construct `ServiceCfg`/`ContainerCfg` themselves: only core
        knows the factory/template ids a `ServiceCfg` needs to dispatch
        correctly (`ConfigMng.is_core_svc_factory_id`)."""
        spec = plan.proxy_spec
        start_cfg = (
            None
            if plan.proxy_gate == "ungated"
            else StartCfg(when_probes=plan.proxy_gate.split("|"))
        )
        # The proxy must be able to reach every ingress-flagged container,
        # not just whatever lands on compose's implicit default network. A
        # container with an explicit `networks:` list only joins those
        # networks -- not the default one -- so a container on a custom
        # network is otherwise unreachable by the proxy. `"default"` is
        # compose's own name for its implicit network; listing it
        # explicitly alongside custom networks is standard compose
        # behavior, so it's included whenever any ingress container relies
        # on the implicit default (i.e. declares no `networks` of its own).
        proxy_networks: set[str] = set()
        for ref in ingress_containers:
            if getattr(ref.container, "network_mode", None):
                # A `network_mode`-networked container (e.g. `host`) is not
                # attached to any compose bridge network -- joining it to
                # "default" (or any network) would not make it reachable by
                # the proxy the way a normal container is. Routing to such
                # a container needs a different mechanism entirely (e.g.
                # the proxy reaching it via the host network), which this
                # provider does not implement -- fail loudly rather than
                # silently produce a proxy that can never reach it.
                raise ValueError(
                    f"container '{ref.container.tag}': ingress routing to "
                    "a container with 'network_mode' set is not supported."
                )
            container_networks = getattr(ref.container, "networks", None)
            if container_networks:
                proxy_networks.update(container_networks)
            else:
                proxy_networks.add("default")
        proxy_container = ContainerCfg(
            tag=spec.container_tag,
            image=spec.image,
            command=list(spec.command) or None,
            volumes=list(spec.volumes) or None,
            environment=list(spec.environment) or None,
            ports=list(spec.ports) or None,
            networks=sorted(proxy_networks) or None,
            labels=list(spec.labels) or None,
        )
        return ServiceCfg(
            tag=spec.service_tag,
            factory=self.configMng.constants.SVC_FACTORY_DEFAULT,
            template="ingress-proxy",
            containers=[proxy_container],
            start=start_cfg,
        )

    def add_command_log(self, command: str) -> None:
        """Add a command entry to the environment log."""
        if not command or self._command_log_limit <= 0:
            return
        with self._command_log_lock:
            self._command_log.append(command)

    def get_command_log(self) -> list[str]:
        """Return a snapshot of recent command entries."""
        with self._command_log_lock:
            return list(self._command_log)

    def clear_command_log(self) -> None:
        """Clear recent command entries."""
        with self._command_log_lock:
            self._command_log.clear()

    def get_command_log_limit(self) -> int:
        return self._command_log_limit

    def is_command_log_enabled(self) -> bool:
        return bool(self.cli_flags.get("show_commands", False)) and (
            self._command_log_limit > 0
        )

    def set_command_error(self, title: str, body: str) -> None:
        if not title or not body:
            return
        with self._command_error_lock:
            self._command_error = {"title": title, "body": body}

    def clear_command_error(self) -> None:
        with self._command_error_lock:
            self._command_error = None

    def set_pull_state(self, entries: dict[str, PullImageProgress]) -> None:
        """Replace the current pull state (keyed by image)."""
        with self._pull_state_lock:
            self._pull_state = dict(entries)

    def update_pull_progress(
        self, image: str, progress: PullImageProgress
    ) -> None:
        """Update the progress entry for a single image being pulled."""
        with self._pull_state_lock:
            self._pull_state[image] = progress

    def get_pull_state(self) -> dict[str, PullImageProgress]:
        """Return a snapshot of the current pull state."""
        with self._pull_state_lock:
            return dict(self._pull_state)

    def clear_pull_state(self) -> None:
        """Clear the current pull state."""
        with self._pull_state_lock:
            self._pull_state = {}

    def get_command_error(self) -> Optional[dict[str, str]]:
        with self._command_error_lock:
            return dict(self._command_error) if self._command_error else None

    def stop(self):
        """Halt the environment."""
        return self.stop_impl()

    def reload(self):
        """Reload the environment."""
        return self.reload_impl()

    def get_logs(
        self,
        follow: bool = False,
        tail: Optional[int] = None,
        since: Optional[str] = None,
    ):
        """Show logs (combined stdout+stderr) for every service/container in
        the environment."""
        return self.get_logs_impl(follow=follow, tail=tail, since=since)

    def render(self, resolved: bool) -> str:
        """Render the environment configuration."""
        return self.envCfg.get_yaml(resolved)

    def render_target(self, resolved: bool = False) -> dict[str, str]:
        """
        Render the environment configuration in the target system.
        """
        return self.render_target_impl(resolved)

    def render_target_merged(self, resolved: bool = False) -> str:
        """
        Render the environment configuration in the target system as a single
        merged config.
        """
        rendered = self.render_target(resolved)
        return rendered.get("ungated", "")

    def render_target_grouped(self, resolved: bool = False) -> str:
        """
        Render the environment configuration in the target system
        grouped by gate.
        """
        rendered = self.render_target(resolved)
        return dump_grouped_yaml(rendered)

    def render_probes(
        self, probe_tag: Optional[str], resolved: bool
    ) -> Optional[str]:
        """
        Render the environment probes configuration.
        """
        return self.envCfg.get_probes_yaml(probe_tag, resolved)

    def render_probes_target(
        self, probe_tag: Optional[str], resolved: bool
    ) -> Optional[str]:
        """
        Render the environment probes configuration in the target system.
        """
        return self.render_probes_target_impl(probe_tag, resolved)

    def check_probes(
        self,
        probe_tag: Optional[str] = None,
        fail_fast: bool = True,
        timeout_seconds: Optional[int] = 120,
    ) -> list[ProbeRunResult]:
        """
        Run environment probes synchronously against the running environment.

        Semantics:
          - If probe_tag is provided: run only that probe.
          - Otherwise: run all probes (sequentially).
          - fail_fast: stop at first failure.
          - timeout_seconds: per-probe timeout.
        """
        return self.check_probes_impl(
            probe_tag=probe_tag,
            fail_fast=fail_fast,
            timeout_seconds=timeout_seconds,
        )

    @abstractmethod
    def check_probes_impl(
        self,
        probe_tag: Optional[str],
        fail_fast: bool,
        timeout_seconds: Optional[int],
    ) -> list[ProbeRunResult]:
        pass

    def status(self) -> list[dict[str, str]]:
        """Get environment status."""
        return self.status_impl()

    def is_running(self) -> bool:
        """Return ``True`` if any service in this environment is running.

        Delegates to :meth:`status_impl` so that the check goes through the
        concrete backend (e.g. ``docker compose ps``) rather than relying on
        the potentially-stale ``rendered_config`` field in the config.
        """
        try:
            services = self.status_impl()
        except Exception:
            return False
        return any(
            str(svc.get("State", "")).lower() == "running" for svc in services
        )

    def on_start_cycle_begin(self) -> None:
        """Hook called once at the beginning of environment start."""
        return None

    def run_inits(
        self,
        started_gate_keys: set[str],
        probe_results: Optional[list[ProbeRunResult]],
    ) -> None:
        """Hook for running service/container init flows during start."""
        return None

    def to_config(self) -> EnvironmentCfg:
        """To config"""
        # Exclude services `_apply_ingress_plan` appended transiently: they
        # are recomputed fresh on every `start()` from `envCfg.ingress` and
        # were never part of the declared config, so persisting one would
        # leave a "ghost" service in `.shpd.yaml` that duplicates on the
        # next `start()`.
        self.envCfg.services = [
            svc.svcCfg
            for svc in self.services
            if not getattr(svc, "_shepherd_ingress_transient", False)
        ]
        return self.envCfg

    def get_path(self) -> str:
        """Return the directory of the environment."""
        return os.path.join(self.configMng.config.envs_path, self.envCfg.tag)

    def get_path_for_tag(self, env_tag: str) -> str:
        """Return the directory for the environment with a given tag."""
        return os.path.join(self.configMng.config.envs_path, env_tag)

    def volumes_need_elevated_permissions(self) -> bool:
        """Return True if any volume path requires sudo to archive.

        Backends override this for backends where host-side paths can be owned
        by container users.  The default is False (no volumes, or volumes that
        are always accessible without privilege escalation).
        """
        return False

    def get_volume_tar_streams(
        self, allow_sudo: bool = False
    ) -> list[tuple[str, IO[bytes]]]:
        """Return one ``(volume_tag, tar_stream)`` pair per environment volume.

        Each stream is uncompressed, rooted at ``.`` (entries like
        ``./subdir/file``).  The tag binds the stream to the volume for
        identity-preserving restore.  The default returns an empty list;
        backends override this.  Pass ``allow_sudo=True`` only after the user
        has consented to elevated-privilege operations.
        """
        return []

    def remove_local_volumes(self) -> None:
        """Remove all local volume data for this environment.

        Backends override this to clean up bind-mount device directories and
        any backend-managed volumes (e.g. Docker named volumes).  The default
        is a no-op for backends that have no local volume state.
        """
        pass

    def restore_local_volumes(self) -> None:
        """Restore backend-managed volumes from the extracted tar data.

        Called by ``RemoteMng.hydrate`` after the snapshot tar has been
        extracted into the env directory.  Backends override this to, e.g.,
        populate Docker named volumes from ``{env_path}/volumes/{tag}/``.
        Bind-mount volumes are handled implicitly by the tar extraction and
        do not need an explicit restore step.
        """
        pass

    def ensure_resources(self):
        """Ensure the environment resources are available."""
        return self.ensure_resources_impl()

    @abstractmethod
    def stop_impl(self):
        """Halt the environment."""
        pass

    @abstractmethod
    def start_impl(
        self,
        started_gate_keys: set[str],
        probe_results: Optional[list[ProbeRunResult]] = None,
    ) -> set[str]:
        """Start the environment."""
        pass

    @abstractmethod
    def reload_impl(self):
        """Reload the environment."""
        pass

    @abstractmethod
    def get_logs_impl(
        self,
        follow: bool = False,
        tail: Optional[int] = None,
        since: Optional[str] = None,
    ):
        """Show logs (combined stdout+stderr) for every service/container in
        the environment."""
        pass

    @abstractmethod
    def render_target_impl(self, resolved: bool = False) -> dict[str, str]:
        """
        Render the environment configuration in the target system.
        """
        pass

    @abstractmethod
    def render_probes_target_impl(
        self, probe_tag: Optional[str], resolved: bool
    ) -> Optional[str]:
        """
        Render the environment probes configuration in the target system.
        """
        pass

    @abstractmethod
    def status_impl(self) -> list[dict[str, str]]:
        """Get environment status."""
        pass

    @abstractmethod
    def ensure_resources_impl(self):
        """Ensure the environment resources are available."""
        pass

    def realize(self):
        """Realize the environment."""
        Util.ensure_dir(
            self.get_path(),
            self.envCfg.tag,
        )

        for service in self.services:
            if not self.configMng.get_service_template(service.svcCfg.template):
                Util.print_error_and_die(
                    f"Service Template: '{service.svcCfg.template}' "
                    f"does not exist."
                )
            svc_t_path = self.configMng.get_service_template_path(
                service.svcCfg.template
            )
            if svc_t_path is not None:
                # Template has file resources: copy them into the env dir.
                Util.copy_dir(
                    svc_t_path,
                    os.path.join(self.get_path(), service.svcCfg.tag),
                )
            # svc_t_path is None only for descriptor-only templates that
            # carry no file resources (e.g. pure factory/config templates).
            # If the template was registered but its directory was removed
            # from disk after installation the path resolver already returns
            # None rather than a non-existent path, so no extra guard is
            # needed here.

        self.sync_config()

    def realize_from(self, src_env: Environment):
        """Realize the environment."""
        Util.copy_dir(src_env.get_path(), self.get_path())
        self.sync_config()

    def move_to(self, dst_env_tag: str):
        """Move the environment to a new tag."""
        old_tag = self.envCfg.tag
        Util.move_dir(self.get_path(), self.get_path_for_tag(dst_env_tag))
        self.configMng.remove_environment(self.envCfg.tag)
        self.envCfg.tag = dst_env_tag
        # `rendered_config` and any issued leaf certificate are keyed by
        # the old tag (router names, SANs) and go stale on rename: clear
        # the former so a subsequent `start()` re-renders under the new
        # tag, and drop the latter so ingress (if configured) reissues a
        # fresh certificate instead of serving a certificate for a
        # hostname that no longer resolves to this environment.
        self.envCfg.status.rendered_config = None
        if self.envCfg.ingress is not None:
            from tls import CertificateAuthorityMng

            CertificateAuthorityMng(self.configMng).remove_leaf_cert(old_tag)
        self.sync_config()

    def sync_config(self):
        """Sync the environment configuration."""
        self.configMng.add_or_set_environment(self.envCfg.tag, self.to_config())

    def get_tag(self) -> str:
        """Return the tag of the environment."""
        return self.envCfg.tag

    def set_tag(self, tag: str):
        """Set the tag of the environment."""
        self.envCfg.tag = tag

    def add_service(self, service: Service):
        """Add a service to the environment."""
        self.services.append(service)
        self.sync_config()

    def remove_service(self, service: Service):
        """Remove a service from the environment."""
        self.services.remove(service)
        self.sync_config()

    def get_services(self) -> list[Service]:
        """Return the list of services in the environment."""
        return self.services

    def get_report_endpoints(
        self, running_services: set[str]
    ) -> dict[str, list[EndpointCfg]]:
        """Override declared endpoints for running services in status views."""
        return {}

    def get_service(self, svc_name: str) -> Optional[Service]:
        """Get a service by name."""
        for service in self.services:
            if service.svcCfg.tag == svc_name:
                return service
        return None


class EnvironmentFactory(ABC):
    """
    Factory class for environments.
    """

    def __init__(
        self, config: ConfigMng, cli_flags: Optional[dict[str, Any]] = None
    ):
        self.config = config
        self.cli_flags = cli_flags or {}

    def new_environment(
        self,
        env_tmpl_cfg: EnvironmentTemplateCfg,
        env_tag: str,
    ) -> Environment:
        """
        Create an environment.
        """
        return self.new_environment_impl(env_tmpl_cfg, env_tag)

    def new_environment_cfg(self, envCfg: EnvironmentCfg) -> Environment:
        """
        Create an environment.
        """
        return self.new_environment_cfg_impl(envCfg)

    @abstractmethod
    def new_environment_impl(
        self,
        env_tmpl_cfg: EnvironmentTemplateCfg,
        env_tag: str,
    ) -> Environment:
        """
        Create an environment.
        """
        pass

    @abstractmethod
    def new_environment_cfg_impl(self, envCfg: EnvironmentCfg) -> Environment:
        """
        Create an environment.
        """
        pass


class EnvironmentMng:

    def __init__(
        self,
        cli_flags: dict[str, Any],
        configMng: ConfigMng,
        envFactory: EnvironmentFactory,
        svcFactory: ServiceFactory,
    ):
        self.cli_flags = cli_flags
        self.configMng = configMng
        self.envFactory = envFactory
        self.svcFactory = svcFactory
        # Default status snapshot cadence used by wait/status loops.
        self._status_poll_seconds = DEFAULT_STATUS_POLL_SECONDS

    def _is_verbose(self) -> bool:
        return bool(self.cli_flags.get("verbose", False))

    def _is_quiet(self) -> bool:
        return bool(self.cli_flags.get("quiet", False))

    def _is_details(self) -> bool:
        return bool(self.cli_flags.get("details", False))

    def get_environment_from_tag(
        self, env_tag: Optional[str]
    ) -> Optional[Environment]:
        if env_tag and env_tag.strip():
            envCfg = self.configMng.get_environment(env_tag)
            if not envCfg:
                Util.print_error_and_die(
                    f"Environment: '{env_tag}' does not exist."
                )
        else:
            envCfg = self.configMng.get_active_environment()
            if not envCfg:
                Util.print_error_and_die("No active environment configured.")

        if envCfg:
            env = self.envFactory.new_environment_cfg(envCfg)
            return env
        else:
            return None

    def get_environment_from_cfg(self, env_cfg: EnvironmentCfg) -> Environment:
        env = self.envFactory.new_environment_cfg(env_cfg)
        return env

    def add_env(self, env_template: str, env_tag: str):
        """Initialize an environment."""
        if self.configMng.get_environment(env_tag):
            Util.print_error_and_die(
                f"Environment: '{env_tag}' already exists."
            )
        if envTmplCfg := self.configMng.get_environment_template(env_template):
            env = self.envFactory.new_environment(
                envTmplCfg,
                env_tag,
            )
            env.realize()
            Util.print(f"{env_tag}")
        else:
            Util.print_error_and_die(
                f"Environment Template: '{env_template}' " f"does not exist."
            )

    def clone_env(self, src_env_tag: str, dst_env_tag: str):
        """Clone an environment."""
        envCfg = self.configMng.get_environment(src_env_tag)
        if not envCfg:
            Util.print_error_and_die(
                f"Environment: '{src_env_tag}' does not exist."
            )
        else:
            env = self.envFactory.new_environment_cfg(envCfg)
            clonedEnv = env.clone(dst_env_tag)
            clonedEnv.realize_from(env)
            Util.print(dst_env_tag)

    def rename_env(self, src_env_tag: str, dst_env_tag: str):
        """Rename an environment."""
        envCfg = self.configMng.get_environment(src_env_tag)
        if not envCfg:
            Util.print_error_and_die(
                f"Environment: '{src_env_tag}' does not exist."
            )
        else:
            env = self.envFactory.new_environment_cfg(envCfg)
            env.move_to(dst_env_tag)
            Util.print(dst_env_tag)

    def checkout_env(self, env_tag: str):
        """Checkout an environment."""
        envCfg = self.configMng.get_environment(env_tag)
        if not envCfg:
            Util.print_error_and_die(
                f"Environment: '{env_tag}' does not exist."
            )
        else:
            envCfg.status.active = True
            self.configMng.set_active_environment(env_tag)
            Util.print(env_tag)

    def delete_env(self, env_tag: str):
        """Delete an environment."""
        envCfg = self.configMng.get_environment(env_tag)
        if not envCfg:
            Util.print_error_and_die(
                f"Environment: '{env_tag}' does not exist."
            )
        else:
            if not self.cli_flags["yes"]:
                if not Util.confirm(
                    f"Are you sure you want to "
                    f"delete the environment '{env_tag}'?"
                ):
                    Util.console.print("Aborted.", style="yellow")
                    return

            env = self.envFactory.new_environment_cfg(envCfg)
            self._delete_environment_dir(env.get_path())
            self.configMng.remove_environment(env.envCfg.tag)
            if envCfg.ingress is not None:
                from tls import CertificateAuthorityMng

                CertificateAuthorityMng(self.configMng).remove_leaf_cert(
                    env.envCfg.tag
                )
            Util.print(env.envCfg.tag)

    def _delete_environment_dir(self, env_dir: str) -> None:
        """Delete one environment directory with optional sudo retry."""
        try:
            shutil.rmtree(env_dir)
            return
        except PermissionError as exc:
            if not self._can_retry_delete_with_sudo():
                Util.print_error_and_die(
                    f"Failed to remove directory: {env_dir}\nError: {exc}"
                )
            if not Util.confirm(
                "Permission denied while deleting environment files. "
                "Retry with elevated privileges using sudo?"
            ):
                Util.print_error_and_die(
                    f"Failed to remove directory: {env_dir}\nError: {exc}"
                )
            self._delete_dir_with_sudo(env_dir)
            return
        except OSError as exc:
            Util.print_error_and_die(
                f"Failed to remove directory: {env_dir}\nError: {exc}"
            )

    def _can_retry_delete_with_sudo(self) -> bool:
        """Return true when a sudo retry can be offered on this host.

        Only POSIX systems with sudo available support the elevated-permission
        retry path. Windows is excluded both because sudo does not exist there
        and because Docker Desktop on Windows manages bind-mount paths inside
        a WSL2/Hyper-V VM, so the root-owned file problem does not arise on
        the host filesystem.
        """
        return os.name == "posix" and shutil.which("sudo") is not None

    def _delete_dir_with_sudo(self, env_dir: str) -> None:
        """Delete one environment directory using a two-step elevated approach.

        Rather than running `sudo rm -rf` directly, we use sudo only to
        transfer ownership of the directory tree to the current user
        (`sudo chown -R <uid>:<gid>`), then let the Python process remove the
        tree with `shutil.rmtree`. This limits the blast radius of the
        elevated call: sudo only touches ownership on a Shepherd-managed path
        and rm never runs as root.

        Note: `chmod u+rwX` is not sufficient here because `u` refers to the
        owner of each file (typically root when Docker writes bind-mount
        volumes), not to the current user. Transferring ownership is the
        correct fix.
        """
        uid = os.getuid()
        gid = os.getgid()
        chown_result = subprocess.run(
            ["sudo", "chown", "-R", f"{uid}:{gid}", env_dir],
            check=False,
            text=True,
            capture_output=True,
        )
        if chown_result.returncode != 0:
            stderr = (chown_result.stderr or "").strip()
            Util.print_error_and_die(
                "Failed to transfer ownership with sudo: "
                f"{env_dir}" + (f"\nError: {stderr}" if stderr else "")
            )
        try:
            shutil.rmtree(env_dir)
        except OSError as exc:
            Util.print_error_and_die(
                f"Failed to remove directory after sudo chown: "
                f"{env_dir}\nError: {exc}"
            )

    def list_envs(self):
        """List all available environments."""
        envs = self.configMng.get_environments()
        if not envs:
            Util.console.print("[yellow]No environments available.[/yellow]")
            return

        rows = [[env.tag, env.template] for env in envs]

        Util.render_table(
            title="Environments",
            columns=[
                {"header": "Tag", "style": "cyan"},
                {"header": "Template", "style": "magenta"},
            ],
            rows=rows,
        )
        Util.console.print(
            f"{len(envs)} environment(s) found.", highlight=False
        )

    def list_env_templates(self):
        """List all registered environment templates (built-in and
        plugin-contributed)."""
        templates = self.configMng.get_environment_templates()
        if not templates:
            Util.console.print(
                "[yellow]No environment templates registered.[/yellow]"
            )
            return

        rows = [[t.tag, t.factory] for t in templates]

        Util.render_table(
            title="Environment Templates",
            columns=[
                {"header": "Tag", "style": "cyan"},
                {"header": "Factory", "style": "magenta"},
            ],
            rows=rows,
        )
        Util.console.print(
            f"{len(templates)} environment template(s) found.",
            highlight=False,
        )

    def start_env(
        self,
        envCfg: EnvironmentCfg,
        timeout_seconds: Optional[int] = 60,
        watch: bool = False,
        keep_output: bool = False,
        report: Optional[str] = None,
    ):
        """Start an environment."""
        if timeout_seconds is not None and timeout_seconds < 0:
            Util.print_error_and_die(
                "Timeout must be greater than or equal to 0."
            )
        env = self.get_environment_from_cfg(envCfg)
        started = time.monotonic()
        try:
            self.wait_for_env_up(
                env,
                timeout_seconds=timeout_seconds,
                start_action=lambda: env.start(timeout_seconds=timeout_seconds),
                watch_after=watch,
                keep_output=keep_output,
            )
        except NonRecoverableStartError as e:
            message = (
                str(e)
                or "Environment start failed due to a non-recoverable error."
            )
            Util.print_error_and_die(message)
            return
        elapsed_seconds = time.monotonic() - started
        report_cfg = envCfg.startup_report
        report_mode = report or (
            report_cfg.mode if report_cfg is not None else "summary"
        )
        if report_mode == "none":
            Util.print(env.envCfg.tag)
            return
        grouped, _, _, _, endpoints = self._collect_env_status(
            env,
            include_gates=False,
        )
        if not grouped:
            Util.print(env.envCfg.tag)
            return
        Util.console.print(
            build_startup_report(
                env,
                grouped,
                endpoints,
                mode=report_mode,
                elapsed_seconds=elapsed_seconds,
                services=report_cfg.services if report_cfg else None,
                sections=report_cfg.sections if report_cfg else None,
            )
        )

    def stop_env(self, envCfg: EnvironmentCfg, wait: bool = True):
        """Halt an environment."""
        env = self.get_environment_from_cfg(envCfg)
        try:
            if wait:
                self.wait_for_env_down(env, stop_action=env.stop)
            else:
                env.stop()
        except NonRecoverableStopError as e:
            # Teardown failed: keep `rendered_config` so a retried `env halt`
            # can still target the same compose files instead of silently
            # no-op'ing.
            message = str(e) or "Environment teardown failed."
            Util.print_error_and_die(message)
            return
        env.envCfg.status.rendered_config = None
        env.sync_config()
        Util.print(env.envCfg.tag)

    def reload_env(self, envCfg: EnvironmentCfg, watch: bool = False):
        """Reload an environment."""
        env = self.get_environment_from_cfg(envCfg)
        if not env.is_running():
            Util.print_error_and_die(
                f"Environment '{env.envCfg.tag}' is not started."
            )

        env.reload()
        if watch:
            self.wait_for_env_up(
                env,
                timeout_seconds=None,
                start_action=None,
                watch_after=True,
            )
        Util.print(env.envCfg.tag)

    def logs_env(
        self,
        envCfg: EnvironmentCfg,
        follow: bool = False,
        tail: Optional[int] = None,
        since: Optional[str] = None,
    ):
        """Show logs (combined stdout+stderr) for every service in an
        environment."""
        env = self.get_environment_from_cfg(envCfg)
        if not env.is_running():
            Util.print_error_and_die(
                f"Environment '{env.envCfg.tag}' is not started."
            )
        env.get_logs(follow=follow, tail=tail, since=since)

    def render_env(
        self,
        env_tag: str,
        target: bool,
        resolved: bool,
        output: str = "yaml",
        grouped: bool = False,
    ) -> Optional[str]:
        """Render an environment configuration."""
        env = self.get_environment_from_tag(env_tag)
        if env:
            if target:
                if grouped:
                    rendered = env.render_target_grouped(resolved)
                else:
                    rendered = env.render_target_merged(resolved)
                if output == "json":
                    return json.dumps(safe_load(rendered), indent=2)
                return rendered
            if output == "json":
                return env.envCfg.get_json(resolved)
            return env.render(resolved)
        return None

    def describe_env(self, env_tag: Optional[str]) -> None:
        """Render a kubectl-like single-row environment summary."""
        env = self.get_environment_from_tag(env_tag)
        if not env:
            return

        render_env_summary(env)
        if self._is_details():
            Util.console.print(self._build_env_details_tree(env))

    def _build_env_details_tree(self, env: Environment):
        """Build the details tree shown below the environment summary."""
        return build_env_details_tree(env)

    def render_probes(
        self,
        envCfg: EnvironmentCfg,
        probe_tag: Optional[str],
        target: bool,
        resolved: bool,
    ) -> Optional[str]:
        """Render a probe configuration."""
        env = self.get_environment_from_cfg(envCfg)
        if target:
            return env.render_probes_target(probe_tag, resolved)
        return env.render_probes(probe_tag, resolved)

    def check_probes(self, envCfg: EnvironmentCfg, probe_tag: Optional[str]):
        """Check probes."""
        env = self.get_environment_from_cfg(envCfg)

        if not env.is_running():
            Util.print_error_and_die(
                f"Environment '{env.envCfg.tag}' is not started."
            )

        results = env.check_probes(
            probe_tag=probe_tag,
            fail_fast=True,
            timeout_seconds=120,
        )

        title = f"[white]{envCfg.tag}[/white] probes"
        probe_error = build_probe_error_from_results(results)
        command_log = (
            env.get_command_log() if env.is_command_log_enabled() else None
        )
        command_log_limit = (
            env.get_command_log_limit() if command_log is not None else None
        )
        Util.console.print(
            self._build_probe_status_tree(
                results,
                title=title,
                probe_error=probe_error,
                command_log=command_log,
                command_log_limit=command_log_limit,
            )
        )

        # ---- aggregate exit code ----
        for r in results:
            if r.exit_code != 0:
                return r.exit_code

        return 0

    def _build_probe_status_tree(
        self,
        results: list[ProbeRunResult],
        *,
        title: str,
        probe_error: Optional[dict[str, str]] = None,
        command_log: Optional[list[str]] = None,
        command_log_limit: Optional[int] = None,
    ):
        return build_probe_status_tree(
            results,
            title=title,
            probe_error=probe_error,
            command_log=command_log,
            command_log_limit=command_log_limit,
        )

    def watch_probes(
        self,
        envCfg: EnvironmentCfg,
        probe_tag: Optional[str],
        poll_seconds: int = 5,
        probe_timeout_seconds: int = 120,
    ) -> None:
        """Continuously run probes and render results until interrupted."""
        env = self.get_environment_from_cfg(envCfg)
        if not env.is_running():
            Util.print_error_and_die(
                f"Environment '{env.envCfg.tag}' is not started."
            )
        title = f"[white]{envCfg.tag}[/white] probes"
        watch_probe_state(
            env,
            probe_tag=probe_tag,
            title=title,
            poll_seconds=poll_seconds,
            probe_timeout_seconds=probe_timeout_seconds,
        )

    def status_env(
        self,
        envCfg: EnvironmentCfg,
        watch: bool = False,
        report: Optional[str] = None,
    ):
        """Get environment status."""
        env = self.get_environment_from_cfg(envCfg)
        if watch and report is not None:
            Util.print_error_and_die(
                "The --report option cannot be used with --watch."
            )
            return
        if watch:
            self.wait_for_env_up(
                env,
                timeout_seconds=None,
                start_action=None,
                watch_after=True,
                progress_label="Checking",
            )
            return
        grouped, _, _, has_containers, endpoints = self._collect_env_status(
            env,
            include_gates=False,
        )
        if not has_containers or not grouped:
            Util.console.print(
                f"[yellow]No services found for "
                f"environment '{envCfg.tag}'[/yellow]"
            )
            return
        if report is not None:
            report_cfg = envCfg.startup_report
            Util.console.print(
                build_startup_report(
                    env,
                    grouped,
                    endpoints,
                    mode=report,
                    elapsed_seconds=None,
                    services=report_cfg.services if report_cfg else None,
                    sections=report_cfg.sections if report_cfg else None,
                )
            )
            return
        Util.console.print(
            self._build_env_status_tree(
                envCfg.tag,
                grouped,
                endpoints=endpoints,
            )
        )

    def wait_for_env_up(
        self,
        env: Environment,
        timeout_seconds: Optional[int] = None,
        start_action: Optional[Callable[[], Any]] = None,
        watch_after: bool = False,
        progress_label: str = "Starting",
        keep_output: bool = False,
    ):
        self._wait_for_env_state(
            env,
            timeout_seconds=timeout_seconds,
            action=start_action,
            wait_until_up=True,
            watch_after=watch_after,
            progress_label=progress_label,
            keep_output=keep_output,
        )

    def wait_for_env_down(
        self,
        env: Environment,
        timeout_seconds: Optional[int] = None,
        stop_action: Optional[Callable[[], Any]] = None,
        watch_after: bool = False,
    ):
        self._wait_for_env_state(
            env,
            timeout_seconds=timeout_seconds,
            action=stop_action,
            wait_until_up=False,
            watch_after=watch_after,
        )

    def _wait_for_env_state(
        self,
        env: Environment,
        timeout_seconds: Optional[int],
        action: Optional[Callable[[], Any]],
        wait_until_up: bool,
        watch_after: bool = False,
        progress_label: str = "Starting",
        keep_output: bool = False,
    ):
        hooks = WaitForEnvStateHooks(
            status_poll_seconds=self._status_poll_seconds,
            is_quiet=self._is_quiet,
            get_required_gate_tags=self._get_required_gate_tags,
            evaluate_gate_status=self._evaluate_gate_status,
            collect_env_status=self._collect_env_status,
            build_env_status=self._build_env_status_tree,
            remaining_timeout_seconds=self._remaining_timeout_seconds,
        )
        wait_for_env_state(
            env,
            timeout_seconds=timeout_seconds,
            action=action,
            wait_until_up=wait_until_up,
            watch_after=watch_after,
            progress_label=progress_label,
            keep_output=keep_output,
            hooks=hooks,
        )

    def _build_env_status_tree(
        self,
        env_tag: str,
        grouped: dict[str, list[list[str]]],
        status_suffix: Optional[str] = None,
        command_log: Optional[list[str]] = None,
        command_log_limit: Optional[int] = None,
        command_error: Optional[dict[str, str]] = None,
        command_error_limit: Optional[int] = None,
        hidden_columns: Optional[set[str]] = None,
        flashing_containers: Optional[set[str]] = None,
        flashing_probes: Optional[set[tuple[str, str]]] = None,
        flashing_summary_keys: Optional[set[str]] = None,
        endpoints: Optional[EndpointsStatus] = None,
    ):
        return build_env_status_tree(
            env_tag,
            grouped,
            details_enabled=self._is_details(),
            status_suffix=status_suffix,
            command_log=command_log,
            command_log_limit=command_log_limit,
            command_error=command_error,
            command_error_limit=command_error_limit,
            hidden_columns=hidden_columns,
            flashing_containers=flashing_containers,
            flashing_probes=flashing_probes,
            flashing_summary_keys=flashing_summary_keys,
            endpoints=endpoints,
        )

    def _build_command_log_panel(
        self, command_log: list[str], command_log_limit: int
    ):
        return build_command_log_panel(command_log, command_log_limit)

    def _build_command_error_panel(
        self,
        command_error: dict[str, str],
        command_error_limit: Optional[int],
    ):
        return build_command_error_panel(command_error, command_error_limit)

    def _remaining_timeout_seconds(
        self, started_at: float, timeout_seconds: Optional[int]
    ) -> Optional[int]:
        if timeout_seconds is None:
            return None
        elapsed = int(time.monotonic() - started_at)
        remaining = timeout_seconds - elapsed
        return remaining if remaining > 0 else 0

    def _collect_env_status(
        self,
        env: Environment,
        gate_status: Optional[dict[str, Optional[bool]]] = None,
        include_gates: bool = True,
    ) -> tuple[
        dict[str, list[list[str]]],
        bool,
        bool,
        bool,
        EndpointsStatus,
    ]:
        return collect_env_status(
            env,
            details_enabled=True,
            gate_status=gate_status,
            include_gates=include_gates,
        )

    def _format_service_gate_glyphs(
        self,
        svc: Service,
        gate_status: Optional[dict[str, Optional[bool]]] = None,
    ) -> str:
        return format_service_gate_glyphs(svc, gate_status=gate_status)

    def _format_service_gate_details(
        self,
        svc: Service,
        gate_status: Optional[dict[str, Optional[bool]]] = None,
    ) -> str:
        return format_service_gate_details(svc, gate_status=gate_status)

    def _get_required_gate_tags(self, env: Environment) -> set[str]:
        """
        Collect probe tags required to consider the environment "up".

        Sources:
        - `env.ready.when_probes` (environment-level readiness gate)
        - service `start.when_probes` (service-level gate dependencies)

        If `env.ready` is not configured, only service gate tags are required;
        if neither source contributes tags, up/down waits use container state
        only.
        """
        required: set[str] = set()
        env_cfg = getattr(env, "envCfg", None)
        ready_cfg = getattr(env_cfg, "ready", None) if env_cfg else None
        ready_when_probes = (
            ready_cfg.when_probes
            if ready_cfg and ready_cfg.when_probes
            else None
        )
        if ready_when_probes:
            required.update(ready_when_probes)

        for svc in env.get_services():
            when_probes = (
                svc.svcCfg.start.when_probes
                if svc.svcCfg.start and svc.svcCfg.start.when_probes
                else None
            )
            if when_probes:
                required.update(when_probes)
        return required

    def _evaluate_gate_status(
        self,
        env: Environment,
        required_gate_tags: set[str],
    ) -> dict[str, Optional[bool]]:
        status: dict[str, Optional[bool]] = {
            tag: None for tag in required_gate_tags
        }
        if not required_gate_tags:
            return status
        try:
            results = env.check_probes(
                probe_tag=None,
                fail_fast=False,
                timeout_seconds=10,
            )
        except Exception as e:
            logging.debug(
                "Gate evaluation failed for env '%s': %s", env.envCfg.tag, e
            )
            return status

        for r in results:
            if r.tag in status:
                status[r.tag] = (r.exit_code == 0) and not r.timed_out
        return status

    def add_service(
        self,
        env_tag: Optional[str],
        svc_tag: str,
        svc_template: str,
        svc_class: Optional[str],
    ):
        """Add a service to an environment."""
        env = self.get_environment_from_tag(env_tag)

        if env:
            envCfg = env.to_config()
            if env.get_service(svc_tag):
                Util.print_error_and_die(
                    f"Service: '{svc_tag}' already "
                    f"defined in environment: '{envCfg.tag}'."
                )
            svc_type_cfg = self.configMng.get_service_template(svc_template)

            if svc_type_cfg:
                svcCfg = self.configMng.svc_cfg_from_service_template(
                    svc_type_cfg, svc_tag, svc_class
                )
                if ref := self.configMng.find_service_template_ref(
                    envCfg.template, svc_template, svc_tag
                ):
                    self.configMng.apply_service_template_ref_overrides(
                        svcCfg, ref
                    )
            else:
                svcCfg = self.configMng.svc_cfg_from_tag(
                    svc_template,
                    svc_tag,
                    svc_class,
                )

            try:
                service = self.svcFactory.new_service_from_cfg(
                    envCfg, svcCfg, cli_flags=self.cli_flags
                )
                env.add_service(service)
                Util.print(
                    f"Service '{service.svcCfg.tag}' added to "
                    f"environment '{env.envCfg.tag}'."
                )
            except ValueError as e:
                Util.print_error_and_die(f"Failed to create service: {e}")
