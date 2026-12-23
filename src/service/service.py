# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Optional

from config import ConfigMng, EnvironmentCfg, ServiceCfg
from util import Util
from util.yaml_loader import safe_load

from .render import build_svc_details_tree, render_svc_summary


@dataclass
class ExecResult:
    """Captured result of a non-interactive `exec` into a service
    container -- the scriptable counterpart to `get_shell` (interactive)
    and `get_logs` (streaming, no exit code)."""

    stdout: str
    stderr: str
    returncode: int


class Service(ABC):

    def __init__(
        self,
        configMng: ConfigMng,
        envCfg: EnvironmentCfg,
        svcCfg: ServiceCfg,
        cli_flags: Optional[dict[str, Any]] = None,
    ):
        self.configMng = configMng
        self.envCfg = envCfg
        self.svcCfg = svcCfg
        self.cli_flags = cli_flags or {}
        self.name = self.canonical_name()
        self._generate_containers_names()

    def _is_verbose(self) -> bool:
        return bool(self.cli_flags.get("verbose", False))

    def _is_quiet(self) -> bool:
        return bool(self.cli_flags.get("quiet", False))

    def canonical_name(self) -> str:
        """
        Get the canonical name of the service.
        """
        return f"{self.svcCfg.tag}-{self.envCfg.tag}"

    def _generate_containers_names(self):
        """
        Derive runtime host/container names for each declared container.

        Naming is stable and environment-scoped (`<container>-<service>-<env>`)
        unless explicitly overridden in config (`hostname`, `container_name`).
        This runs once at service construction so all downstream render/compose
        code can rely on `run_hostname` and `run_container_name` being
        populated.
        """
        if self.svcCfg.containers:
            if len(self.svcCfg.containers) > 1:
                for container in self.svcCfg.containers:
                    container.run_hostname = (
                        container.hostname
                        if container.hostname
                        else (
                            f"{container.tag}-"
                            f"{self.svcCfg.tag}-{self.envCfg.tag}"
                        )
                    )
                    container.run_container_name = (
                        container.container_name
                        if container.container_name
                        else (
                            f"{container.tag}-"
                            f"{self.svcCfg.tag}-{self.envCfg.tag}"
                        )
                    )
            elif len(self.svcCfg.containers) == 1:
                container = self.svcCfg.containers[0]
                container.run_hostname = (
                    container.hostname
                    if container.hostname
                    else f"{container.tag}-"
                    f"{self.svcCfg.tag}-{self.envCfg.tag}"
                )
                container.run_container_name = (
                    container.container_name
                    if container.container_name
                    else f"{container.tag}-"
                    f"{self.svcCfg.tag}-{self.envCfg.tag}"
                )

    def render(self, resolved: bool) -> str:
        """Render the service configuration."""
        return self.svcCfg.get_yaml(resolved)

    def render_target(self, resolved: bool) -> str:
        """
        Render the service configuration in the target system.
        """
        return self.render_target_impl(resolved)

    def build(self, cnt_tag: Optional[str] = None):
        """Build the service."""
        return self.build_impl(cnt_tag)

    def start(self, cnt_tag: Optional[str] = None):
        """Start the service."""
        return self.start_impl(cnt_tag)

    def stop(self, cnt_tag: Optional[str] = None):
        """Stop the service."""
        return self.stop_impl(cnt_tag)

    def reload(self, cnt_tag: Optional[str] = None):
        """Reload the service."""
        return self.reload_impl(cnt_tag)

    def get_logs(
        self,
        cnt_tag: Optional[str] = None,
        follow: bool = False,
        tail: Optional[int] = None,
        since: Optional[str] = None,
    ):
        """Show the service logs (combined stdout+stderr)."""
        return self.get_logs_impl(
            cnt_tag, follow=follow, tail=tail, since=since
        )

    def get_shell(self, cnt_tag: Optional[str] = None):
        """Get a shell session for the service."""
        return self.get_shell_impl(cnt_tag)

    def exec(self, cmd: list[str], cnt_tag: Optional[str] = None) -> ExecResult:
        """Run a command inside the service container, capturing output."""
        return self.exec_impl(cmd, cnt_tag)

    @abstractmethod
    def render_target_impl(self, resolved: bool) -> str:
        """
        Render the service configuration in the target system.
        """
        pass

    @abstractmethod
    def build_impl(self, cnt_tag: Optional[str] = None):
        """Build the service."""
        pass

    @abstractmethod
    def start_impl(self, cnt_tag: Optional[str] = None):
        """Start the service."""
        pass

    @abstractmethod
    def stop_impl(self, cnt_tag: Optional[str] = None):
        """Stop the service."""
        pass

    @abstractmethod
    def reload_impl(self, cnt_tag: Optional[str] = None):
        """Reload the service."""
        pass

    @abstractmethod
    def get_logs_impl(
        self,
        cnt_tag: Optional[str] = None,
        follow: bool = False,
        tail: Optional[int] = None,
        since: Optional[str] = None,
    ):
        """Show the service logs (combined stdout+stderr)."""
        pass

    @abstractmethod
    def get_shell_impl(self, cnt_tag: Optional[str] = None):
        """Get a shell session for the service."""
        pass

    @abstractmethod
    def exec_impl(
        self, cmd: list[str], cnt_tag: Optional[str] = None
    ) -> ExecResult:
        """Run a command inside the service container, capturing output."""
        pass

    def to_config(self) -> ServiceCfg:
        return self.svcCfg


class ServiceFactory(ABC):
    """
    Factory class for services.
    """

    def __init__(self, config: ConfigMng):
        self.config = config

    @classmethod
    def get_name(cls) -> str:
        return cls.get_name_impl()

    def new_service_from_cfg(
        self,
        envCfg: EnvironmentCfg,
        svcCfg: ServiceCfg,
        cli_flags: Optional[dict[str, Any]] = None,
    ) -> Service:
        """
        Create a new service.
        """
        return self.new_service_from_cfg_impl(envCfg, svcCfg, cli_flags)

    @classmethod
    @abstractmethod
    def get_name_impl(cls) -> str:
        pass

    @abstractmethod
    def new_service_from_cfg_impl(
        self,
        envCfg: EnvironmentCfg,
        svcCfg: ServiceCfg,
        cli_flags: Optional[dict[str, Any]] = None,
    ) -> Service:
        """
        Create a new service.
        """
        pass


class ServiceMng:

    def __init__(
        self,
        cli_flags: dict[str, Any],
        configMng: ConfigMng,
        svcFactory: ServiceFactory,
        render_env_target: Callable[[EnvironmentCfg], dict[str, str]],
    ):
        self.cli_flags = cli_flags
        self.configMng = configMng
        self.svcFactory = svcFactory
        self.render_env_target = render_env_target

    def _is_details(self) -> bool:
        return bool(self.cli_flags.get("details", False))

    def list_svc_templates(self):
        """List all registered service templates (built-in and
        plugin-contributed)."""
        templates = self.configMng.get_service_templates()
        if not templates:
            Util.console.print(
                "[yellow]No service templates registered.[/yellow]"
            )
            return

        rows = [[t.tag, t.factory] for t in templates]

        Util.render_table(
            title="Service Templates",
            columns=[
                {"header": "Tag", "style": "cyan"},
                {"header": "Factory", "style": "magenta"},
            ],
            rows=rows,
        )
        Util.console.print(
            f"{len(templates)} service template(s) found.",
            highlight=False,
        )

    def get_service(
        self, envCfg: EnvironmentCfg, svc_tag: str
    ) -> Optional[Service]:
        """
        Resolve a concrete service instance from the environment config.

        The manager returns `None` when the service tag is absent and leaves
        user-facing error policy to higher-level CLI flows.
        """
        if svcCfg := envCfg.get_service(svc_tag):
            return self.svcFactory.new_service_from_cfg(
                envCfg, svcCfg, cli_flags=self.cli_flags
            )
        else:
            return None

    def build_svc(
        self,
        envCfg: EnvironmentCfg,
        svc_tag: str,
        cnt_tag: Optional[str] = None,
    ):
        """Build a service."""
        service = self.get_service(envCfg, svc_tag)
        if service:
            service.build(cnt_tag)

    def start_svc(
        self,
        envCfg: EnvironmentCfg,
        svc_tag: str,
        cnt_tag: Optional[str] = None,
    ):
        """Start a service."""
        service = self.get_service(envCfg, svc_tag)
        if service:
            cached_config = envCfg.status.rendered_config
            if cached_config:
                try:
                    envCfg.status.rendered_config = self.render_env_target(
                        envCfg
                    )
                    service.start(cnt_tag)
                finally:
                    envCfg.status.rendered_config = cached_config
            else:
                service.start(cnt_tag)

    def stop_svc(
        self,
        envCfg: EnvironmentCfg,
        svc_tag: str,
        cnt_tag: Optional[str] = None,
    ):
        """Halt a service."""
        service = self.get_service(envCfg, svc_tag)
        if service:
            service.stop(cnt_tag)

    def reload_svc(
        self,
        envCfg: EnvironmentCfg,
        svc_tag: str,
        cnt_tag: Optional[str] = None,
    ):
        """Reload a service."""
        service = self.get_service(envCfg, svc_tag)
        if service:
            service.reload(cnt_tag)

    def render_svc(
        self,
        envCfg: EnvironmentCfg,
        svc_tag: str,
        target: bool,
        resolved: bool,
        output: str = "yaml",
    ) -> Optional[str]:
        """Render a service configuration."""
        service = self.get_service(envCfg, svc_tag)
        if service:
            if target:
                rendered = service.render_target(resolved)
                if output == "json":
                    return json.dumps(safe_load(rendered), indent=2)
                return rendered
            if output == "json":
                return service.svcCfg.get_json(resolved)
            return service.render(resolved)
        return None

    def describe_svc(self, envCfg: EnvironmentCfg, svc_tag: str) -> None:
        """Render a kubectl-like single-row service summary."""
        service = self.get_service(envCfg, svc_tag)
        if not service:
            return

        render_svc_summary(service)
        if self._is_details():
            Util.console.print(self._build_svc_details_tree(service))

    def _build_svc_details_tree(self, service: Service):
        """Build the details tree shown below the service summary."""
        return build_svc_details_tree(service)

    def logs_svc(
        self,
        envCfg: EnvironmentCfg,
        svc_tag: str,
        cnt_tag: Optional[str] = None,
        follow: bool = False,
        tail: Optional[int] = None,
        since: Optional[str] = None,
    ):
        """Get service logs (combined stdout+stderr)."""
        service = self.get_service(envCfg, svc_tag)
        if service:
            service.get_logs(cnt_tag, follow=follow, tail=tail, since=since)

    def shell_svc(
        self,
        envCfg: EnvironmentCfg,
        svc_tag: str,
        cnt_tag: Optional[str] = None,
    ):
        """Get a shell session for a service."""
        service = self.get_service(envCfg, svc_tag)
        if service:
            service.get_shell(cnt_tag)

    def exec_svc(
        self,
        envCfg: EnvironmentCfg,
        svc_tag: str,
        cmd: list[str],
        cnt_tag: Optional[str] = None,
    ) -> Optional[ExecResult]:
        """Run a command inside a service container, capturing output."""
        service = self.get_service(envCfg, svc_tag)
        if service:
            return service.exec(cmd, cnt_tag)
        return None
