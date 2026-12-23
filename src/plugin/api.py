# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

from __future__ import annotations

from abc import ABC
from dataclasses import dataclass
from typing import (
    Any,
    Callable,
    Protocol,
    Sequence,
    TypeAlias,
    runtime_checkable,
)

import click

from config import ConfigMng
from config.config import RemoteCfg
from environment import EnvironmentFactory
from ingress import IngressProvider
from plugin.context import PluginContext
from remote import RemoteBackend
from service import ServiceFactory


@runtime_checkable
class CompletionProvider(Protocol):
    """
    Object-based completion provider shape.

    Implement this protocol when you want to encapsulate completion logic
    in a class instead of a bare function.  The runtime accepts either a
    ``CompletionProvider`` instance or a plain callable — see
    :data:`CompletionProviderType`.
    """

    def get_completions(self, args: list[str]) -> list[str]:
        """Return completion suggestions for the given raw argument list."""
        ...


# ---------------------------------------------------------------------------
# Provider type aliases — use these to annotate your provider arguments.
# ---------------------------------------------------------------------------

CompletionProviderType: TypeAlias = (
    Callable[[list[str]], list[str]] | CompletionProvider
)
"""
Accepted value for :attr:`PluginCompletionSpec.provider`.

Either a bare callable ``f(args: list[str]) -> list[str]`` *or* an object
that implements the :class:`CompletionProvider` protocol.
"""

SvcFactoryProvider: TypeAlias = (
    ServiceFactory | Callable[[ConfigMng], ServiceFactory]
)
"""
Accepted value for :attr:`PluginSvcFactorySpec.provider`.

Pass the **class** (not an instance) of your ``ServiceFactory`` subclass —
the runtime calls it with ``(configMng,)`` to produce the instance.  A
pre-built instance or a builder callable with the same signature are also
accepted.
"""

EnvFactoryProvider: TypeAlias = (
    EnvironmentFactory
    | Callable[
        [ConfigMng, ServiceFactory, dict[str, Any] | None],
        EnvironmentFactory,
    ]
)
"""
Accepted value for :attr:`PluginEnvFactorySpec.provider`.

Pass the **class** of your ``EnvironmentFactory`` subclass — the runtime
calls it with ``(configMng, svc_factory, cli_flags)`` to produce the
instance.  A pre-built instance or a builder callable with the same
signature are also accepted.
"""

RemoteBackendProvider: TypeAlias = (
    RemoteBackend | Callable[[RemoteCfg], RemoteBackend]
)
"""
Accepted value for :attr:`PluginRemoteBackendSpec.provider`.

Pass the **class** of your ``RemoteBackend`` subclass — the runtime calls
it with the resolved :class:`~config.config.RemoteCfg` to produce the
instance.  Read plugin-specific connection parameters from
``cfg.properties``.  A pre-built ``RemoteBackend`` instance is also
accepted (no factory call is made in that case).
"""

IngressProviderFactory: TypeAlias = (
    IngressProvider | Callable[[], IngressProvider]
)
"""
Accepted value for :attr:`PluginIngressProviderSpec.provider`.

Pass the **class** of your ``IngressProvider`` subclass (called with no
arguments — configure it via a zero-argument closure/factory instead if it
needs constructor parameters), or a pre-built instance (no factory call is
made in that case).
"""


@dataclass(frozen=True)
class PluginCommandSpec:
    """
    One executable scope and verb contribution declared by a plugin.

    ``command`` must be a ready-to-register Click command for the declared
    verb. Shepherd validates that the Click command name matches ``verb``
    before exposing it through the runtime registry.
    """

    scope: str
    verb: str
    command: click.Command


@dataclass(frozen=True)
class PluginCompletionSpec:
    """
    One completion provider contribution keyed by scope.

    ``provider`` must be a callable ``f(args: list[str]) -> list[str]``.
    If you have a class implementing :class:`CompletionProvider`, pass its
    bound method: ``provider=my_obj.get_completions``.

    Set ``cacheable`` to true only when the result depends only on
    Shepherd's config, values files and plugin sources.

    The runtime validates the shape before adding the provider to the
    registry.
    """

    scope: str
    provider: Callable[[list[str]], list[str]]
    cacheable: bool = False


@dataclass(frozen=True)
class PluginEnvFactorySpec:
    """
    One environment factory contribution declared by a plugin.

    ``provider`` must satisfy :data:`EnvFactoryProvider` — typically the
    **class** of your ``EnvironmentFactory`` subclass.  The runtime
    instantiates it with ``(configMng, svc_factory, cli_flags)`` on demand.
    """

    id: str
    provider: EnvFactoryProvider


@dataclass(frozen=True)
class PluginSvcFactorySpec:
    """
    One service factory contribution declared by a plugin.

    ``provider`` must satisfy :data:`SvcFactoryProvider` — typically the
    **class** of your ``ServiceFactory`` subclass.  The runtime instantiates
    it with ``(configMng,)`` on demand.
    """

    id: str
    provider: SvcFactoryProvider


@dataclass(frozen=True)
class PluginRemoteBackendSpec:
    """One remote storage backend transport contributed by a plugin.

    ``type_id`` is the value placed in ``RemoteCfg.type`` to select this
    transport (e.g. ``"s3"`` or ``"azure-blob"``).  It must not collide
    with the core built-ins ``"ftp"`` and ``"sftp"``.

    ``provider`` must satisfy :data:`RemoteBackendProvider` — either the
    **class** of your ``RemoteBackend`` subclass (called with the resolved
    ``RemoteCfg``) or a pre-built instance.  Read plugin-specific
    connection parameters from ``cfg.properties``.
    """

    type_id: str
    provider: RemoteBackendProvider


@dataclass(frozen=True)
class PluginIngressProviderSpec:
    """One ingress/reverse-proxy provider contributed by a plugin.

    ``type_id`` selects this provider (e.g. ``"nginx"`` or ``"caddy"``). It
    must not collide with the core built-in ``"traefik"``.

    ``provider`` must satisfy :data:`IngressProviderFactory` -- either the
    **class** of your ``IngressProvider`` subclass (called with no
    arguments) or a pre-built instance.
    """

    type_id: str
    provider: IngressProviderFactory


class ShepherdPlugin(ABC):
    """
    Root runtime interface implemented by external plugins.

    Shepherd instantiates the concrete subclass with a :class:`PluginContext`
    that provides access to the core config, environment, and service
    managers.  Store it and use it in command handlers:

    .. code-block:: python

        class MyPlugin(ShepherdPlugin):
            def __init__(self, context: PluginContext) -> None:
                super().__init__(context)
                # self.context is now available

    A concrete plugin exposes its capabilities by overriding the
    contribution getters below.  Returning an empty sequence means that the
    plugin does not participate in that extension area.
    """

    def __init__(self, context: PluginContext) -> None:
        self.context = context

    def get_commands(self) -> Sequence[PluginCommandSpec]:
        """Return scope and verb contributions declared by the plugin."""
        return ()

    def get_completion_providers(self) -> Sequence[PluginCompletionSpec]:
        """Return completion providers grouped by the scopes they serve."""
        return ()

    def get_env_factories(self) -> Sequence[PluginEnvFactorySpec]:
        """Return environment factories owned by the plugin."""
        return ()

    def get_service_factories(self) -> Sequence[PluginSvcFactorySpec]:
        """Return service factories owned by the plugin."""
        return ()

    def get_remote_backends(self) -> Sequence[PluginRemoteBackendSpec]:
        """Return remote storage backend transport contributions."""
        return ()

    def get_ingress_providers(self) -> Sequence[PluginIngressProviderSpec]:
        """Return ingress/reverse-proxy provider contributions."""
        return ()
