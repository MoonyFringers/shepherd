# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.


from __future__ import annotations

import builtins
import functools
import logging
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, List, Optional

import click
import yaml

from completion import CompletionMng
from config import ConfigMng, EnvironmentCfg
from config.config import EnvironmentLookups, RemoteCfg
from environment import EnvironmentMng
from factory import ShpdEnvironmentFactory, ShpdServiceFactory
from plugin import PluginMng, PluginRuntimeMng
from remote import RemoteMng
from remote.remote_progress import (
    run_dehydrate_with_progress,
    run_hydrate_with_progress,
    run_pull_with_progress,
    run_push_with_progress,
)
from service import ServiceMng
from util import Util, setup_logging
from util.constants import DEFAULT_COMPOSE_COMMAND_LOG_LIMIT

_CORE_DIR = Path(__file__).resolve().parent


def _load_startup_config(config_mng: ConfigMng) -> None:
    """Create the default if needed and report invalid config files."""
    Util.ensure_config_file(config_mng.constants)
    try:
        config_mng.load()
    except (yaml.YAMLError, OSError) as exc:
        Util.print_error_and_die(
            f"Invalid config file: {config_mng.constants.SHPD_CONFIG_FILE}\n"
            f"Error: {exc}"
        )


if TYPE_CHECKING:
    from tls import CertificateAuthorityMng


class ShepherdMng:
    """
    Composition root for CLI managers/factories.

    The click context stores one instance per invocation so command handlers
    share the same loaded config and CLI flags.

    `load_runtime_plugins` keeps the bootstrap split explicit:
    normal commands eagerly load enabled plugins and fail fast on runtime
    errors, while the administrative `plugin` scope and raw completion entry
    point can opt into the safe path that skips external plugin imports.
    """

    def __init__(
        self,
        cli_flags: dict[str, Any] = {},
        *,
        load_runtime_plugins: bool = True,
        plugin_runtime_mng: Optional[PluginRuntimeMng] = None,
    ):
        shpd_conf = os.environ.get("SHPD_CONF") or "~/.shpd.conf"
        Util.ensure_config_values_file(shpd_conf)
        self.configMng = ConfigMng(shpd_conf)
        setup_logging(
            self.configMng.constants.LOG_FILE,
            self.configMng.constants.LOG_FORMAT,
            self.configMng.constants.LOG_LEVEL,
            self.configMng.constants.LOG_STDOUT,
        )
        logging.debug(
            "### shepctl version:%s started",
            self.configMng.constants.APP_VERSION,
        )
        self.cli_flags = cli_flags
        Util.ensure_shpd_dirs(self.configMng.constants)
        _load_startup_config(self.configMng)
        self.configMng.ensure_dirs()
        self.pluginMng = PluginMng(self.cli_flags, self.configMng)
        self.svcFactory = ShpdServiceFactory(self.configMng)
        self.envFactory = ShpdEnvironmentFactory(
            self.configMng, self.svcFactory, cli_flags=self.cli_flags
        )
        self.environmentMng = EnvironmentMng(
            self.cli_flags, self.configMng, self.envFactory, self.svcFactory
        )
        self.serviceMng = ServiceMng(
            self.cli_flags,
            self.configMng,
            self.svcFactory,
            lambda envCfg: self.envFactory.new_environment_cfg(
                envCfg
            ).render_target(resolved=True),
        )
        self.remoteMng = RemoteMng(self.configMng)
        self._tls_mng: Optional[CertificateAuthorityMng] = None
        self.pluginRuntimeMng = plugin_runtime_mng
        if self.pluginRuntimeMng is None and load_runtime_plugins:
            self.pluginRuntimeMng = PluginRuntimeMng(
                self.configMng,
                self.environmentMng,
                self.serviceMng,
                self.remoteMng,
            )
        elif self.pluginRuntimeMng is not None and load_runtime_plugins:
            # Pre-bootstrapped during Click resolution: inject managers now
            # that they are available.
            self.pluginRuntimeMng.attach_managers(
                self.environmentMng, self.serviceMng, self.remoteMng
            )
        self.remoteMng.attach_plugin_runtime(self.pluginRuntimeMng)
        self.configMng.set_plugin_runtime_mng(self.pluginRuntimeMng)
        self.completionMng = CompletionMng(
            self.cli_flags,
            self.configMng,
            (
                None
                if self.pluginRuntimeMng is None
                else self.pluginRuntimeMng.registry
            ),
            self.remoteMng,
        )

    @property
    def tlsMng(self) -> CertificateAuthorityMng:
        if self._tls_mng is None:
            from tls import CertificateAuthorityMng

            self._tls_mng = CertificateAuthorityMng(self.configMng)
        return self._tls_mng


def _load_plugin_runtime_for_click(ctx: click.Context) -> PluginRuntimeMng:
    """
    Load and cache the runtime plugin manager for Click command resolution.

    Click resolves commands before the root callback creates `ShepherdMng`, so
    plugin-provided scopes and verbs need a small pre-bootstrap path. The
    cached runtime manager lives on the root Click context to avoid repeated
    loads during one invocation.
    """
    root_ctx = ctx.find_root()
    runtime_mng = root_ctx.meta.get("plugin_runtime_mng")
    if runtime_mng is not None:
        return runtime_mng

    shpd_conf = os.environ.get("SHPD_CONF") or "~/.shpd.conf"
    Util.ensure_config_values_file(shpd_conf)
    configMng = ConfigMng(shpd_conf)
    Util.ensure_shpd_dirs(configMng.constants)
    _load_startup_config(configMng)
    configMng.ensure_dirs()
    runtime_mng = PluginRuntimeMng(configMng)
    root_ctx.meta["plugin_runtime_mng"] = runtime_mng
    return runtime_mng


class PluginRootGroup(click.Group):
    """Root Click group extended with runtime plugin scopes."""

    def list_commands(self, ctx: click.Context) -> list[str]:
        commands = builtins.list(super().list_commands(ctx))
        registry = _load_plugin_runtime_for_click(ctx).registry
        for scope in sorted(registry.commands):
            if scope not in commands:
                commands.append(scope)
        return commands

    def get_command(
        self, ctx: click.Context, cmd_name: str
    ) -> Optional[click.Command]:
        command = super().get_command(ctx, cmd_name)
        if command is not None:
            return command

        registry = _load_plugin_runtime_for_click(ctx).registry
        if cmd_name in registry.commands:
            return PluginScopeGroup(
                name=cmd_name,
                help=f"Manage plugin scope '{cmd_name}'.",
            )
        return None


class PluginScopeGroup(click.Group):
    """Click scope group extended with runtime plugin verbs."""

    def list_commands(self, ctx: click.Context) -> list[str]:
        commands = builtins.list(super().list_commands(ctx))
        if self.name == "plugin":
            return commands

        registry = _load_plugin_runtime_for_click(ctx).registry
        for verb in sorted(registry.commands.get(self.name or "", {})):
            if verb not in commands:
                commands.append(verb)
        return commands

    def get_command(
        self, ctx: click.Context, cmd_name: str
    ) -> Optional[click.Command]:
        command = super().get_command(ctx, cmd_name)
        if command is not None or self.name == "plugin":
            return command

        registry = _load_plugin_runtime_for_click(ctx).registry
        registered = registry.commands.get(self.name or "", {}).get(cmd_name)
        if registered is None:
            return None
        return registered.spec.command


def _get_active_env_or_raise(shepherd: ShepherdMng) -> EnvironmentCfg:
    envCfg = shepherd.configMng.get_active_environment()
    if not envCfg:
        raise click.UsageError("No active environment found.")
    return envCfg


def require_active_env(func: Callable[..., Any]) -> Callable[..., Any]:
    """
    Ensure an active environment exists before running a command handler.

    Decorated handlers receive `envCfg` injected as the first argument after
    `shepherd`, which keeps command functions small and consistent.
    """

    @functools.wraps(func)
    def wrapper(
        shepherd: ShepherdMng, *args: List[str], **kwargs: dict[str, str]
    ) -> Callable[..., Any]:
        return func(
            shepherd, _get_active_env_or_raise(shepherd), *args, **kwargs
        )

    return wrapper


def require_hydrated_env(func: Callable[..., Any]) -> Callable[..., Any]:
    """Like require_active_env but also rejects dehydrated environments."""

    @functools.wraps(func)
    def wrapper(
        shepherd: ShepherdMng, *args: List[str], **kwargs: dict[str, str]
    ) -> Callable[..., Any]:
        envCfg = _get_active_env_or_raise(shepherd)
        if envCfg.dehydrated:
            raise click.UsageError(
                f"Environment '{envCfg.tag}' is dehydrated. "
                "Restore local data with 'env hydrate' first."
            )
        return func(shepherd, envCfg, *args, **kwargs)

    return wrapper


@click.group(cls=PluginRootGroup)
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose mode.")
@click.option("--quiet", is_flag=True, help="Suppress command output.")
@click.option(
    "-y",
    "--yes",
    is_flag=True,
    help="Automatic yes to prompts; run non-interactively.",
)
@click.pass_context
def cli(
    ctx: click.Context,
    verbose: bool,
    quiet: bool,
    yes: bool,
):
    """Shepherd CLI:
    A tool to manage your environments, services, and databases.
    """
    # Taken before any config is read, so that a later change is seen as newer.
    ctx.meta["completion_cache_start"] = (
        time.time_ns(),
        EnvironmentLookups.count,
    )

    filling = False
    if ctx.invoked_subcommand == "__complete_cached":
        from completion.cached_command import limit_background_fill

        filling = limit_background_fill()

    cli_flags = {
        "verbose": verbose,
        "quiet": quiet,
        "details": False,
        "show_commands": False,
        "show_commands_limit": DEFAULT_COMPOSE_COMMAND_LOG_LIMIT,
        "yes": yes,
    }

    if ctx.obj is None:
        # Plugin administration and self-maintenance must keep working when
        # a plugin is broken, so they skip external plugin imports.
        load_runtime_plugins = ctx.invoked_subcommand not in ("plugin", "self")
        preloaded_runtime = ctx.meta.get("plugin_runtime_mng")
        if preloaded_runtime is None:
            ctx.obj = ShepherdMng(
                cli_flags,
                load_runtime_plugins=load_runtime_plugins,
            )
        else:
            ctx.obj = ShepherdMng(
                cli_flags,
                load_runtime_plugins=load_runtime_plugins,
                plugin_runtime_mng=preloaded_runtime,
            )
        # A verb added to an *existing* core scope (e.g. `env doctor`) is
        # found by Click's normal static lookup at every level up to the
        # verb itself, so `_load_plugin_runtime_for_click` (which only
        # runs when `get_command` falls through to the plugin registry)
        # never fires while resolving the scope -- only later, resolving
        # the unknown verb under it. Without this, that later call sees no
        # cached runtime in `ctx.meta` and builds a second, throwaway
        # `PluginRuntimeMng` with no managers attached, so the plugin
        # command's `PluginContext.environment`/`.service`/`.remote` stay
        # `None` despite `attach_managers` having already run on the real
        # one above. Caching the real, fully-attached instance here closes
        # that gap -- any later lazy lookup reuses it instead of building
        # a disconnected one.
        runtime_mng = getattr(ctx.obj, "pluginRuntimeMng", None)
        if runtime_mng is not None:
            ctx.meta["plugin_runtime_mng"] = runtime_mng

    # A provider that stores config must not make fills start each other.
    if not filling:
        ctx.call_on_close(
            functools.partial(_refresh_completions, ConfigMng.store_count)
        )


def _refresh_completions(store_count: int) -> None:
    """Refresh cached completions if config was stored since `store_count`."""
    if ConfigMng.store_count != store_count:
        from completion.cached_command import spawn_fill

        spawn_fill(_CORE_DIR)


@cli.command(name="test", hidden=True)
def empty():
    """Empty testing purpose stub."""
    pass


def _apply_show_commands_flags(
    shepherd: ShepherdMng, show_commands: bool, show_commands_limit: int
) -> None:
    """Apply shared status-panel command logging flags to the live CLI state."""
    shepherd.cli_flags["show_commands"] = show_commands
    shepherd.cli_flags["show_commands_limit"] = show_commands_limit


def _apply_details_flag(shepherd: ShepherdMng, details: bool) -> None:
    """Apply shared details-mode flag to the live CLI state."""
    shepherd.cli_flags["details"] = details


@cli.command(
    name="__complete",
    hidden=True,
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
@click.pass_obj
def complete(shepherd: ShepherdMng, args: Any):
    """
    Internal shell completion entrypoint.
    Usage: shepctl __complete <args...>

    This command disables Click’s usual option parsing
    to treat all arguments as raw strings.
    """
    completions = shepherd.completionMng.get_completions(builtins.list(args))
    for c in completions:
        click.echo(c)


@cli.command(
    name="__complete_cached",
    hidden=True,
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
@click.pass_context
def complete_cached(ctx: click.Context, args: Any) -> None:
    """Return completion candidates and update safe local cache entries."""
    from completion.cached_command import serve

    start_ns, start_lookups = ctx.meta["completion_cache_start"]
    serve(
        ctx.obj.completionMng,
        builtins.list(args),
        _CORE_DIR,
        start_ns=start_ns,
        start_lookups=start_lookups,
    )


# =====================================================
# ENV
# =====================================================
@cli.group(cls=PluginScopeGroup)
def env():
    """Manage environments."""
    pass


@env.command(name="get")
@click.argument("tag", required=False)
@click.option("-o", "--output", type=click.Choice(["yaml", "json"]))
@click.option(
    "-t", "--target", is_flag=True, help="Get the target configuration."
)
@click.option(
    "--by-gate",
    is_flag=True,
    help="Return target configuration grouped by gate.",
)
@click.option(
    "-r", "--resolved", is_flag=True, help="Get the resolved configuration."
)
@click.option("--details", is_flag=True, help="Show container details.")
@click.pass_obj
def get_env(
    shepherd: ShepherdMng,
    tag: str,
    output: Optional[str],
    target: bool,
    by_gate: bool,
    resolved: bool,
    details: bool,
):
    """Get environment details or config."""
    if (target or resolved or by_gate) and not output:
        raise click.UsageError(
            "--target, --resolved, and --by-gate require --output"
        )
    if by_gate and not target:
        raise click.UsageError("--by-gate requires --target")
    _apply_details_flag(shepherd, details)
    if output:
        click.echo(
            shepherd.environmentMng.render_env(
                tag, target, resolved, output=output, grouped=by_gate
            )
        )
        return
    shepherd.environmentMng.describe_env(tag)


@env.command(name="add")
@click.argument("template", required=True)
@click.argument("tag", required=True)
@click.pass_obj
def add_env(shepherd: ShepherdMng, template: str, tag: str):
    """Add a new environment."""
    shepherd.environmentMng.add_env(template, tag)


@env.group(name="config")
def env_config():
    """Manage an environment's own `config:` block (${VAR} overrides)."""


@env_config.command(name="set")
@click.argument("key", required=True)
@click.argument("value", required=True)
@click.argument("env_tag", required=False)
@click.pass_obj
def set_env_config(
    shepherd: ShepherdMng, key: str, value: str, env_tag: Optional[str]
):
    """Set KEY=VALUE in ENV_TAG's (or the checked-out env's) config block.

    Overrides a plugin's own config defaults for that environment's
    ${VAR} template resolution -- still overridable by ~/.shpd.values or
    a per-environment values file.
    """
    env_tag = _resolve_env_tag(shepherd, env_tag)
    try:
        shepherd.configMng.set_environment_config_value(env_tag, key, value)
    except ValueError as e:
        raise click.UsageError(str(e))


@env_config.command(name="unset")
@click.argument("key", required=True)
@click.argument("env_tag", required=False)
@click.pass_obj
def unset_env_config(shepherd: ShepherdMng, key: str, env_tag: Optional[str]):
    """Remove KEY from ENV_TAG's (or the checked-out env's) config block."""
    env_tag = _resolve_env_tag(shepherd, env_tag)
    try:
        shepherd.configMng.remove_environment_config_value(env_tag, key)
    except ValueError as e:
        raise click.UsageError(str(e))


@env_config.command(name="get")
@click.argument("env_tag", required=False)
@click.pass_obj
def get_env_config(shepherd: ShepherdMng, env_tag: Optional[str]):
    """Print ENV_TAG's (or the checked-out env's) config block."""
    env_tag = _resolve_env_tag(shepherd, env_tag)
    envCfg = shepherd.configMng.get_environment(env_tag)
    if not envCfg:
        raise click.UsageError(f"Environment '{env_tag}' not found.")
    if not envCfg.config:
        click.echo("{}")
        return
    click.echo(yaml.dump(envCfg.config, sort_keys=False))


@env.command(name="clone")
@click.argument("src_tag", required=True)
@click.argument("dst_tag", required=True)
@click.pass_obj
def clone_env(shepherd: ShepherdMng, src_tag: str, dst_tag: str):
    """Clone an environment."""
    shepherd.environmentMng.clone_env(src_tag, dst_tag)


@env.command(name="rename")
@click.argument("src_tag", required=True)
@click.argument("dst_tag", required=True)
@click.pass_obj
def rename_env(shepherd: ShepherdMng, src_tag: str, dst_tag: str):
    """Rename an environment."""
    shepherd.environmentMng.rename_env(src_tag, dst_tag)


# =====================================================
# CHECKOUT
# =====================================================
@env.command(name="checkout")
@click.argument("tag", required=True)
@click.pass_obj
def checkout(shepherd: ShepherdMng, tag: str):
    """Checkout an environment."""
    shepherd.environmentMng.checkout_env(tag)


# =====================================================
# DELETE
# =====================================================
@env.command(name="delete")
@click.argument("tag", required=True)
@click.pass_obj
def delete_env(shepherd: ShepherdMng, tag: str):
    """Delete an environment.

    May prompt for sudo to recover ownership of container-written files.
    """
    shepherd.environmentMng.delete_env(tag)


# =====================================================
# LIST
# =====================================================
@env.command(name="list")
@click.pass_obj
def list_envs(shepherd: ShepherdMng):
    """List environments."""
    shepherd.environmentMng.list_envs()


@env.command(name="templates")
@click.pass_obj
def list_env_templates(shepherd: ShepherdMng):
    """List registered environment templates."""
    shepherd.environmentMng.list_env_templates()


# =====================================================
# UP
# =====================================================
@env.command(name="up")
@click.option(
    "--show-commands",
    is_flag=True,
    help="Show recent commands in status panels.",
)
@click.option(
    "--show-commands-limit",
    type=int,
    default=DEFAULT_COMPOSE_COMMAND_LOG_LIMIT,
    show_default=True,
    help="Number of recent commands to display.",
)
@click.option(
    "-t",
    "--timeout",
    type=int,
    default=120,
    show_default=True,
    help="Maximum seconds to wait for all containers to be running.",
)
@click.option(
    "-w",
    "--watch",
    is_flag=True,
    help="Keep updating the output until interrupted.",
)
@click.option(
    "--keep-output",
    is_flag=True,
    help=(
        "On start failure, preserve the status display and keep "
        "updating it until interrupted. Useful with --show-commands "
        "to inspect the command log after an init script error."
    ),
)
@click.option(
    "--report",
    type=click.Choice(["none", "summary", "detailed"]),
    default=None,
    help="Override the configured startup report.",
)
@click.pass_obj
@require_hydrated_env
def up_env(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    show_commands: bool,
    show_commands_limit: int,
    timeout: Optional[int],
    watch: bool,
    keep_output: bool,
    report: Optional[str],
):
    """Start environment."""
    _apply_show_commands_flags(shepherd, show_commands, show_commands_limit)
    shepherd.environmentMng.start_env(
        envCfg,
        timeout_seconds=timeout,
        watch=watch,
        keep_output=keep_output,
        report=report,
    )


# =====================================================
# HALT
# =====================================================
@env.command(name="halt")
@click.option(
    "--no-wait",
    is_flag=True,
    help="Return after issuing the stop command without waiting.",
)
@click.pass_obj
@require_hydrated_env
def halt_env(shepherd: ShepherdMng, envCfg: EnvironmentCfg, no_wait: bool):
    """Stop environment."""
    shepherd.environmentMng.stop_env(envCfg, wait=not no_wait)


# =====================================================
# RELOAD
# =====================================================
@env.command(name="reload")
@click.option(
    "--show-commands",
    is_flag=True,
    help="Show recent commands in status panels.",
)
@click.option(
    "--show-commands-limit",
    type=int,
    default=DEFAULT_COMPOSE_COMMAND_LOG_LIMIT,
    show_default=True,
    help="Number of recent commands to display.",
)
@click.option(
    "-w",
    "--watch",
    is_flag=True,
    help="Keep updating the output until interrupted.",
)
@click.pass_obj
@require_hydrated_env
def reload_env(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    show_commands: bool,
    show_commands_limit: int,
    watch: bool,
):
    """Reload environment."""
    _apply_show_commands_flags(shepherd, show_commands, show_commands_limit)
    shepherd.environmentMng.reload_env(envCfg, watch=watch)


# =====================================================
# STATUS
# =====================================================
@env.command(name="status")
@click.option(
    "--show-commands",
    is_flag=True,
    help="Show recent commands in status panels.",
)
@click.option(
    "--show-commands-limit",
    type=int,
    default=DEFAULT_COMPOSE_COMMAND_LOG_LIMIT,
    show_default=True,
    help="Number of recent commands to display.",
)
@click.option(
    "-w",
    "--watch",
    is_flag=True,
    help="Keep updating the output until interrupted.",
)
@click.option(
    "--report",
    type=click.Choice(["summary", "detailed"]),
    default=None,
    help="Render a persistent report instead of the status tree.",
)
@click.pass_obj
@require_hydrated_env
def status_env(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    show_commands: bool,
    show_commands_limit: int,
    watch: bool,
    report: Optional[str],
):
    """Show environment status."""
    _apply_show_commands_flags(shepherd, show_commands, show_commands_limit)
    shepherd.environmentMng.status_env(envCfg, watch=watch, report=report)


@env.command(name="logs")
@click.option(
    "-f", "--follow", is_flag=True, help="Follow log output as it's produced."
)
@click.option(
    "--tail",
    type=int,
    default=None,
    help="Number of lines to show from the end of the logs.",
)
@click.option(
    "--since",
    default=None,
    help="Show logs since timestamp or relative duration (e.g. 10m, 1h).",
)
@click.pass_obj
@require_hydrated_env
def logs_env(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    follow: bool = False,
    tail: Optional[int] = None,
    since: Optional[str] = None,
):
    """Show logs for every service in the environment (combined
    stdout+stderr, interleaved and prefixed by service name)."""
    shepherd.environmentMng.logs_env(
        envCfg, follow=follow, tail=tail, since=since
    )


def _resolve_env_tag(shepherd: ShepherdMng, env_tag: Optional[str]) -> str:
    if env_tag:
        return env_tag
    active = shepherd.configMng.get_active_environment()
    if not active:
        raise click.UsageError(
            "No environment checked out. Pass ENV_TAG explicitly."
        )
    return active.tag


@env.command(name="push")
@click.argument("env_tag", required=False)
@click.option(
    "--remote",
    "remote_name",
    default=None,
    help="Name of the remote to push to (defaults to the configured default).",
)
@click.option(
    "--set-tracking-remote",
    "set_tracking",
    is_flag=True,
    default=False,
    help="Persist this remote as the env's tracking remote.",
)
@click.option(
    "--labels",
    default=None,
    help="Comma-separated key=value labels to attach to the snapshot.",
)
@click.pass_obj
def push_env(
    shepherd: ShepherdMng,
    env_tag: Optional[str],
    remote_name: Optional[str],
    set_tracking: bool,
    labels: Optional[str],
) -> None:
    """Push a new snapshot of ENV_TAG (or the checked-out env) to a remote."""
    env_tag = _resolve_env_tag(shepherd, env_tag)
    existing = shepherd.configMng.get_environment(env_tag)
    if existing and existing.dehydrated:
        raise click.UsageError(
            f"Environment '{env_tag}' is dehydrated. "
            "Restore local data with 'env hydrate' first."
        )
    label_list = [lbl.strip() for lbl in labels.split(",")] if labels else []
    run_push_with_progress(
        shepherd.remoteMng,
        env_name=env_tag,
        environment_mng=shepherd.environmentMng,
        remote_name=remote_name,
        set_tracking=set_tracking,
        labels=label_list,
    )


@env.command(name="dehydrate")
@click.argument("env_tag", required=False)
@click.pass_obj
def dehydrate_env(shepherd: ShepherdMng, env_tag: Optional[str]) -> None:
    """Strip local data for ENV_TAG (or the checked-out env)."""
    env_tag = _resolve_env_tag(shepherd, env_tag)
    run_dehydrate_with_progress(
        shepherd.remoteMng,
        env_name=env_tag,
        environment_mng=shepherd.environmentMng,
    )


@env.command(name="pull")
@click.argument("env_tag", required=False)
@click.option(
    "--remote",
    "remote_name",
    default=None,
    help="Remote to pull from (defaults to the configured default).",
)
@click.option(
    "--snapshot-id",
    default=None,
    help="Snapshot ID to restore (defaults to the latest).",
)
@click.option(
    "--replace",
    is_flag=True,
    default=False,
    help="Overwrite an env that already has local data (and its config).",
)
@click.pass_obj
def pull_env(
    shepherd: ShepherdMng,
    env_tag: Optional[str],
    remote_name: Optional[str],
    snapshot_id: Optional[str],
    replace: bool,
) -> None:
    """Restore ENV_TAG (or the checked-out env) from a remote snapshot.

    An env unknown locally is created; a dehydrated one is hydrated. An env
    with local data is overwritten only with --replace. List what a remote
    holds with 'shepctl remote envs'."""
    env_tag = _resolve_env_tag(shepherd, env_tag)
    existing = shepherd.configMng.get_environment(env_tag)
    if (
        replace
        and existing is not None
        and not existing.dehydrated
        and not shepherd.cli_flags.get("yes")
    ):
        if not Util.confirm(
            f"Replace the local data and config of '{env_tag}' with the "
            "remote snapshot? Local changes since that snapshot are lost."
        ):
            Util.console.print("Aborted.", style="yellow")
            return
    run_pull_with_progress(
        shepherd.remoteMng,
        env_name=env_tag,
        remote_name=remote_name,
        snapshot_id=snapshot_id,
        environment_mng=shepherd.environmentMng,
        replace=replace,
    )


@env.command(name="hydrate")
@click.argument("env_tag", required=False)
@click.option(
    "--remote",
    "remote_name",
    default=None,
    help="Remote to pull from (defaults to the configured default).",
)
@click.option(
    "--snapshot-id",
    default=None,
    help="Snapshot ID to restore (defaults to the latest).",
)
@click.pass_obj
def hydrate_env(
    shepherd: ShepherdMng,
    env_tag: Optional[str],
    remote_name: Optional[str],
    snapshot_id: Optional[str],
) -> None:
    """Restore local data for ENV_TAG (or the checked-out env) from a remote."""
    env_tag = _resolve_env_tag(shepherd, env_tag)
    run_hydrate_with_progress(
        shepherd.remoteMng,
        env_name=env_tag,
        environment_mng=shepherd.environmentMng,
        remote_name=remote_name,
        snapshot_id=snapshot_id,
    )


# =====================================================
# SVC
# =====================================================
@cli.group(cls=PluginScopeGroup)
def svc():
    """Manage services."""
    pass


@svc.command(name="templates")
@click.pass_obj
def list_svc_templates(shepherd: ShepherdMng):
    """List registered service templates."""
    shepherd.serviceMng.list_svc_templates()


@svc.command(name="get")
@click.argument("tag", required=True)
@click.option("-o", "--output", type=click.Choice(["yaml", "json"]))
@click.option(
    "-t", "--target", is_flag=True, help="Get the target configuration."
)
@click.option(
    "-r", "--resolved", is_flag=True, help="Get the resolved configuration."
)
@click.option("--details", is_flag=True, help="Show container details.")
@click.pass_obj
@require_active_env
def get_svc(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    tag: str,
    output: Optional[str],
    target: bool,
    resolved: bool,
    details: bool,
):
    """Get service details or config."""
    if (target or resolved) and not output:
        raise click.UsageError("--target and --resolved require --output")
    _apply_details_flag(shepherd, details)
    if output:
        click.echo(
            shepherd.serviceMng.render_svc(
                envCfg, tag, target, resolved, output=output
            )
        )
        return
    shepherd.serviceMng.describe_svc(envCfg, tag)


@svc.command(name="add")
@click.argument("svc_template", required=True)
@click.argument("svc_tag", required=True)
@click.argument("svc_class", required=False)
@click.pass_obj
@require_active_env
def add_svc(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    svc_template: str,
    svc_tag: str,
    svc_class: Optional[str] = None,
):
    """Add a new service."""
    shepherd.environmentMng.add_service(
        envCfg.tag, svc_tag, svc_template, svc_class
    )


@svc.command(name="up")
@click.argument("svc_tag", required=True)
@click.argument("cnt_tag", required=False)
@click.pass_obj
@require_active_env
def up_svc(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    svc_tag: str,
    cnt_tag: Optional[str] = None,
):
    """Start service."""
    shepherd.serviceMng.start_svc(envCfg, svc_tag, cnt_tag)


@svc.command(name="halt")
@click.argument("svc_tag", required=True)
@click.argument("cnt_tag", required=False)
@click.pass_obj
@require_active_env
def halt_svc(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    svc_tag: str,
    cnt_tag: Optional[str] = None,
):
    """Stop service."""
    shepherd.serviceMng.stop_svc(envCfg, svc_tag, cnt_tag)


@svc.command(name="reload")
@click.argument("svc_tag", required=True)
@click.argument("cnt_tag", required=False)
@click.pass_obj
@require_active_env
def reload_svc(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    svc_tag: str,
    cnt_tag: Optional[str] = None,
):
    """Reload service."""
    shepherd.serviceMng.reload_svc(envCfg, svc_tag, cnt_tag)


@svc.command(name="build")
@click.argument("svc_tag", required=True)
@click.argument("cnt_tag", required=False)
@click.pass_obj
@require_active_env
def build(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    svc_tag: str,
    cnt_tag: Optional[str] = None,
):
    """Build service."""
    shepherd.serviceMng.build_svc(envCfg, svc_tag, cnt_tag)


@svc.command(name="logs")
@click.argument("svc_tag", required=True)
@click.argument("cnt_tag", required=False)
@click.option(
    "-f", "--follow", is_flag=True, help="Follow log output as it's produced."
)
@click.option(
    "--tail",
    type=int,
    default=None,
    help="Number of lines to show from the end of the logs.",
)
@click.option(
    "--since",
    default=None,
    help="Show logs since timestamp or relative duration (e.g. 10m, 1h).",
)
@click.pass_obj
@require_active_env
def logs(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    svc_tag: str,
    cnt_tag: Optional[str] = None,
    follow: bool = False,
    tail: Optional[int] = None,
    since: Optional[str] = None,
):
    """Show service logs (combined stdout+stderr)."""
    shepherd.serviceMng.logs_svc(
        envCfg, svc_tag, cnt_tag, follow=follow, tail=tail, since=since
    )


@svc.command(name="shell")
@click.argument("svc_tag", required=True)
@click.argument("cnt_tag", required=False)
@click.pass_obj
@require_active_env
def shell(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    svc_tag: str,
    cnt_tag: Optional[str] = None,
):
    """Get a shell session for a service."""
    shepherd.serviceMng.shell_svc(envCfg, svc_tag, cnt_tag)


# =====================================================
# PROBE
# =====================================================
@cli.group(cls=PluginScopeGroup)
def probe():
    """Manage probes."""
    pass


@probe.command(name="get")
@click.argument("probe_tag", required=False)
@click.option(
    "-o", "--output", type=click.Choice(["yaml", "json"]), default="yaml"
)
@click.option(
    "-t", "--target", is_flag=True, help="Get the target configuration."
)
@click.option(
    "-r", "--resolved", is_flag=True, help="Get the resolved configuration."
)
@click.option("-a", "--all", is_flag=True, help="Get all probes.")
@click.pass_obj
@require_active_env
def get_probe(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    probe_tag: Optional[str],
    output: Optional[str],
    target: bool,
    resolved: bool,
    all: bool,
):
    """Get probe details."""
    if all:
        probe_tag = None
    if output:
        click.echo(
            shepherd.environmentMng.render_probes(
                envCfg, probe_tag, target, resolved
            )
        )


@probe.command(name="check")
@click.argument("probe_tag", required=False)
@click.option("-a", "--all", is_flag=True, help="Check all probes.")
@click.option(
    "-w",
    "--watch",
    is_flag=True,
    help=(
        "Continuously re-run probes and keep the display updated. "
        "Interactive only — exits 0 on Ctrl+C regardless of probe state."
    ),
)
@click.option(
    "--show-commands",
    is_flag=True,
    help="Show recent probe commands in the output panel.",
)
@click.option(
    "--show-commands-limit",
    type=int,
    default=DEFAULT_COMPOSE_COMMAND_LOG_LIMIT,
    show_default=True,
    help="Number of recent commands to display.",
)
@click.pass_obj
@require_active_env
def check_probe(
    shepherd: ShepherdMng,
    envCfg: EnvironmentCfg,
    probe_tag: Optional[str],
    all: bool,
    watch: bool,
    show_commands: bool,
    show_commands_limit: int,
):
    """Run probe checks and return a process exit code based on results."""
    if all:
        probe_tag = None
    _apply_show_commands_flags(shepherd, show_commands, show_commands_limit)
    if watch:
        shepherd.environmentMng.watch_probes(envCfg, probe_tag)
        return
    exit_code = shepherd.environmentMng.check_probes(envCfg, probe_tag)
    sys.exit(exit_code)


# =====================================================
# PLUGIN
# =====================================================
@cli.group(cls=PluginScopeGroup)
def plugin():
    """Manage plugins."""
    pass


@plugin.command(name="list")
@click.pass_obj
def list_plugins(shepherd: ShepherdMng):
    """List installed plugins."""
    shepherd.pluginMng.list_plugins()


@plugin.command(name="get")
@click.argument("plugin_id", required=True)
@click.option(
    "-o",
    "--output",
    type=click.Choice(["yaml", "json"]),
    default="yaml",
    show_default=True,
)
@click.pass_obj
def get_plugin(shepherd: ShepherdMng, plugin_id: str, output: str):
    """Get plugin details."""
    click.echo(shepherd.pluginMng.render_plugin(plugin_id, output))


@plugin.command(name="install")
@click.argument(
    "archive_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=str),
)
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="Replace an already-installed plugin.",
)
@click.pass_obj
def install_plugin(shepherd: ShepherdMng, archive_path: str, force: bool):
    """Install a plugin archive into the managed plugin root."""
    shepherd.pluginMng.install_plugin(archive_path, force=force)


@plugin.command(name="enable")
@click.argument("plugin_id", required=True)
@click.pass_obj
def enable_plugin(shepherd: ShepherdMng, plugin_id: str):
    """Enable one installed plugin."""
    shepherd.pluginMng.enable_plugin(plugin_id)


@plugin.command(name="disable")
@click.argument("plugin_id", required=True)
@click.pass_obj
def disable_plugin(shepherd: ShepherdMng, plugin_id: str):
    """Disable one installed plugin."""
    shepherd.pluginMng.disable_plugin(plugin_id)


@plugin.command(name="remove")
@click.argument("plugin_id", required=True)
@click.pass_obj
def remove_plugin(shepherd: ShepherdMng, plugin_id: str):
    """Remove one installed plugin."""
    shepherd.pluginMng.remove_plugin(plugin_id)


# =====================================================
# SELF
# =====================================================
@cli.group(name="self", cls=PluginScopeGroup)
def self_scope():
    """Inspect and update this Shepherd installation."""
    pass


@self_scope.command(name="info")
@click.pass_obj
def self_info(shepherd: ShepherdMng):
    """Show this Shepherd installation's version and bundle details."""
    from bundle.update import UpdateError, UpdateMng, find_installed_manifest

    manifest_path = find_installed_manifest(Path(__file__).resolve().parent)
    if manifest_path is None:
        Util.print(
            f"{shepherd.configMng.constants.APP_NAME} "
            f"{shepherd.configMng.constants.APP_VERSION}"
        )
        Util.print("Bundle: not installed from a bundle")
        return

    try:
        mng = UpdateMng(manifest_path)
    except UpdateError as e:
        Util.print_error_and_die(f"Cannot read bundle manifest: {e}")
        return

    bundle = mng.manifest
    Util.print(f"{shepherd.configMng.constants.APP_NAME} {bundle.core_version}")
    Util.print(f"Bundle: {bundle.name} {bundle.version}")
    Util.print(f"Update channel: {bundle.channel}")


@self_scope.command(name="update")
@click.option(
    "--check",
    "check_only",
    is_flag=True,
    help="Only report whether a newer bundle is available.",
)
@click.option(
    "--version",
    "target_version",
    default=None,
    help="Install this bundle version instead of the latest.",
)
@click.option(
    "--channel",
    default=None,
    help="Override the update channel URL recorded at install time.",
)
@click.option(
    "--force", is_flag=True, help="Reinstall even when already up to date."
)
@click.option(
    "--with-deps",
    is_flag=True,
    help="Also re-check system dependencies (Docker, OS packages).",
)
@click.pass_obj
def update(
    shepherd: ShepherdMng,
    check_only: bool,
    target_version: Optional[str],
    channel: Optional[str],
    force: bool,
    with_deps: bool,
):
    """Update this bundle installation (core + bundled plugins)."""
    from packaging.version import Version

    from bundle.update import (
        TMPDIR_PREFIX,
        UpdateError,
        UpdateMng,
        find_installed_manifest,
    )

    manifest_path = find_installed_manifest(Path(__file__).resolve().parent)
    if manifest_path is None:
        Util.print_error_and_die(
            "This shepctl was not installed from a bundle, so it has no "
            "update channel. Update it with the method used to install it."
        )
        return
    try:
        mng = UpdateMng(manifest_path, channel=channel)
        result = mng.check() if target_version is None or check_only else None
    except UpdateError as e:
        Util.print_error_and_die(f"Update check failed: {e}")
        return

    installed = mng.manifest.version
    name = mng.manifest.name
    if result is not None:
        target = result.latest
        already_installed = not result.available
        Util.print(f"{name}: installed {installed}, latest {target}")
        if Version(target) < Version(installed):
            Util.print(
                "The channel lists an older version. "
                "Use --version to downgrade explicitly."
            )
            return
        if check_only:
            Util.print(
                "Up to date." if already_installed else "Update available."
            )
            return
    else:
        assert target_version is not None
        target = target_version
        already_installed = target == installed
        Util.print(f"{name}: installed {installed}, target {target}")

    if already_installed and not force:
        Util.print("Already up to date.")
        return
    if not shepherd.cli_flags.get("yes") and not Util.confirm(
        f"Install {name} {target} (replaces {installed})?"
    ):
        Util.console.print("Aborted.", style="yellow")
        return

    work_dir = Path(tempfile.mkdtemp(prefix=TMPDIR_PREFIX))
    try:
        bundle_root = mng.download(target, work_dir)
    except UpdateError as e:
        shutil.rmtree(work_dir, ignore_errors=True)
        Util.print_error_and_die(f"Update failed: {e}")
        return
    Util.print(f"Installing {name} {target}...")
    mng.apply(bundle_root, work_dir, ensure_deps=with_deps)


# =====================================================
# REMOTE
# =====================================================
@cli.group(cls=PluginScopeGroup)
def remote():
    """Manage remote storage backends."""
    pass


@remote.command(name="add")
@click.argument("name", required=True)
@click.option("--ftp", "backend_type", flag_value="ftp", help="FTP transport.")
@click.option(
    "--sftp", "backend_type", flag_value="sftp", help="SFTP transport."
)
@click.option(
    "--registry",
    "backend_type",
    flag_value="registry",
    help="OCI container registry transport.",
)
@click.option("--host", required=True, help="Remote server hostname.")
@click.option("--user", default=None, help="Login username.")
@click.option(
    "--anon",
    is_flag=True,
    default=False,
    help="Use anonymous FTP login (FTP only).",
)
@click.option(
    "--port",
    type=int,
    default=None,
    help="Server port (default: 21 for FTP, 22 for SFTP).",
)
@click.option(
    "--password",
    default=None,
    help="Login password. Supports ${VAR} placeholders.",
)
@click.option(
    "--identity-file",
    default=None,
    help="Path to SSH private key (SFTP only). Supports ${VAR} placeholders.",
)
@click.option(
    "--root-path",
    required=True,
    help="Root directory on the remote for the chunk store "
    "(repository name for --registry).",
)
@click.option(
    "--insecure",
    is_flag=True,
    default=False,
    help="Connect over plain HTTP instead of HTTPS (--registry only).",
)
@click.option(
    "--set-default",
    is_flag=True,
    default=False,
    help="Mark this remote as the default.",
)
@click.pass_obj
def add_remote(
    shepherd: ShepherdMng,
    name: str,
    backend_type: Optional[str],
    host: str,
    user: Optional[str],
    anon: bool,
    port: Optional[int],
    password: Optional[str],
    identity_file: Optional[str],
    root_path: str,
    insecure: bool,
    set_default: bool,
) -> None:
    """Register a new remote storage backend."""
    if not backend_type:
        raise click.UsageError(
            "Specify a transport with --ftp, --sftp, or --registry."
        )
    if anon and backend_type != "ftp":
        raise click.UsageError("--anon is only valid for FTP remotes.")
    if insecure and backend_type != "registry":
        raise click.UsageError("--insecure is only valid for --registry.")
    if backend_type == "ftp":
        if anon and (user or password):
            raise click.UsageError(
                "--anon cannot be combined with --user or --password."
            )
        if not anon and not (user and password):
            raise click.UsageError(
                "FTP remotes require --user and --password, or --anon."
            )
        if anon:
            user = "anonymous"
            password = ""
    if backend_type == "sftp" and not password and not identity_file:
        raise click.UsageError(
            "SFTP remotes require --password or --identity-file."
        )
    properties: Optional[dict[str, Any]] = (
        {"insecure": True} if insecure else None
    )
    remote_cfg = RemoteCfg(
        name=name,
        type=backend_type,
        host=host,
        port=port,
        user=user,
        password=password,
        root_path=root_path,
        identity_file=identity_file,
        default="true" if set_default else "false",
        properties=properties,
    )
    try:
        shepherd.configMng.add_remote(remote_cfg)
    except ValueError as exc:
        raise click.UsageError(str(exc)) from exc
    Util.print(f"Remote '{name}' registered.")


@remote.command(name="list")
@click.pass_obj
def list_remotes(shepherd: ShepherdMng) -> None:
    """List registered remote storage backends."""
    shepherd.remoteMng.display_registered()


@remote.command(name="delete")
@click.argument("name", required=True)
@click.pass_obj
def delete_remote(shepherd: ShepherdMng, name: str) -> None:
    """Unregister a remote (does not delete remote data)."""
    if shepherd.configMng.get_remote(name) is None:
        raise click.UsageError(f"Remote '{name}' is not configured.")
    shepherd.configMng.remove_remote(name)
    Util.print(f"Remote '{name}' removed.")


@remote.command(name="modify")
@click.argument("name", required=True)
@click.option("--host", default=None, help="New hostname or IP address.")
@click.option("--port", type=int, default=None, help="New port number.")
@click.option("--user", default=None, help="New username.")
@click.option("--password", default=None, help="New password.")
@click.option(
    "--anon",
    is_flag=True,
    default=False,
    help="Switch FTP remote to anonymous login.",
)
@click.option(
    "--identity-file",
    default=None,
    help="New path to SSH identity file (SFTP only).",
)
@click.option("--root-path", default=None, help="New root path on remote.")
@click.option(
    "--insecure/--no-insecure",
    default=None,
    help="Toggle plain-HTTP mode (--registry only).",
)
@click.option(
    "--set-default",
    is_flag=True,
    default=False,
    help="Mark this remote as the default.",
)
@click.pass_obj
def modify_remote(
    shepherd: ShepherdMng,
    name: str,
    host: Optional[str],
    port: Optional[int],
    user: Optional[str],
    password: Optional[str],
    anon: bool,
    identity_file: Optional[str],
    root_path: Optional[str],
    insecure: Optional[bool],
    set_default: bool,
) -> None:
    """Modify an existing remote storage backend."""
    if anon and (user or password):
        raise click.UsageError(
            "--anon cannot be combined with --user or --password."
        )
    updates: dict[str, Any] = {}
    if host:
        updates["host"] = host
    if port is not None:
        updates["port"] = port
    if anon:
        updates["user"] = "anonymous"
        updates["password"] = ""
    else:
        if user:
            updates["user"] = user
        if password:
            updates["password"] = password
    if identity_file:
        updates["identity_file"] = identity_file
    if root_path:
        updates["root_path"] = root_path
    if insecure is not None:
        existing = shepherd.configMng.get_remote(name)
        if existing is None:
            raise click.UsageError(f"Remote '{name}' is not configured.")
        properties = dict(existing.properties or {})
        properties["insecure"] = insecure
        updates["properties"] = properties
    if set_default:
        updates["default"] = "true"
    if not updates:
        raise click.UsageError("No modifications specified.")
    try:
        shepherd.configMng.update_remote(name, **updates)
    except ValueError as e:
        raise click.UsageError(str(e))
    Util.print(f"Remote '{name}' updated.")


@remote.command(name="envs")
@click.option(
    "--remote",
    "remote_name",
    default=None,
    help="Remote name (uses default if omitted).",
)
@click.pass_obj
def list_remote_envs(shepherd: ShepherdMng, remote_name: Optional[str]) -> None:
    """List environments available on a remote."""
    shepherd.remoteMng.display_envs(remote_name)


@remote.command(name="get")
@click.argument("env_name", required=False)
@click.option(
    "--remote",
    "remote_name",
    default=None,
    help="Remote name (uses default if omitted).",
)
@click.pass_obj
def get_remote_env(
    shepherd: ShepherdMng, env_name: Optional[str], remote_name: Optional[str]
) -> None:
    """List snapshots for ENV_NAME (or the checked-out env) on a remote."""
    env_name = _resolve_env_tag(shepherd, env_name)
    shepherd.remoteMng.display_snapshots(env_name, remote_name)


@remote.command(name="prune")
@click.option(
    "--remote",
    "remote_name",
    default=None,
    help="Remote name (uses default if omitted).",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Report orphan chunks without deleting them.",
)
@click.pass_obj
def prune_remote(
    shepherd: ShepherdMng, remote_name: Optional[str], dry_run: bool
) -> None:
    """Delete orphan chunks on a remote."""
    shepherd.remoteMng.prune(remote_name, dry_run=dry_run)


@remote.command(name="drop")
@click.argument("env_name", required=False)
@click.option(
    "--remote",
    "remote_name",
    default=None,
    help="Remote name (uses default if omitted).",
)
@click.option(
    "--snapshot-id",
    default=None,
    help="Drop only this snapshot (default: every snapshot of ENV_NAME).",
)
@click.pass_obj
def drop_remote_env(
    shepherd: ShepherdMng,
    env_name: Optional[str],
    remote_name: Optional[str],
    snapshot_id: Optional[str],
) -> None:
    """Delete ENV_NAME's (or the checked-out env's) snapshots from a remote.

    The local env is untouched."""
    env_name = _resolve_env_tag(shepherd, env_name)
    if not shepherd.cli_flags.get("yes"):
        target = (
            f"snapshot '{snapshot_id}' of '{env_name}'"
            if snapshot_id
            else f"every snapshot of '{env_name}'"
        )
        if not Util.confirm(f"Delete {target} from the remote?"):
            Util.console.print("Aborted.", style="yellow")
            return
    shepherd.remoteMng.drop(env_name, remote_name, snapshot_id=snapshot_id)


# =====================================================
# TLS
# =====================================================
@cli.group(cls=PluginScopeGroup)
def tls():
    """Manage the local certificate authority used for HTTPS ingress."""
    pass


@tls.command(name="fingerprint")
@click.pass_obj
def fingerprint_tls(shepherd: ShepherdMng) -> None:
    """Show the local CA's SHA-256 fingerprint."""
    from tls import CaNotInitializedError

    try:
        fingerprint = shepherd.tlsMng.fingerprint()
    except CaNotInitializedError as exc:
        Util.print_error_and_die(str(exc))
        return
    Util.print(fingerprint)


@tls.command(name="rotate")
@click.option(
    "--domain",
    "domains",
    multiple=True,
    required=True,
    help="DNS domain the CA is permitted to certify (repeatable).",
)
@click.pass_obj
def rotate_tls(shepherd: ShepherdMng, domains: tuple[str, ...]) -> None:
    """Regenerate the local CA, invalidating every issued certificate.

    Every environment's leaf certificate was signed by the old CA and no
    longer validates once the new one is trusted; each is reissued lazily
    the next time it's needed."""
    if not shepherd.cli_flags.get("yes"):
        if not Util.confirm(
            "This regenerates the local CA and invalidates every "
            "certificate issued from it. Continue?"
        ):
            Util.console.print("Aborted.", style="yellow")
            return
    info = shepherd.tlsMng.rotate(list(domains))
    Util.print(info.fingerprint_sha256)


@tls.command(name="remove")
@click.pass_obj
def remove_tls(shepherd: ShepherdMng) -> None:
    """Remove the local CA and every issued certificate."""
    if not shepherd.cli_flags.get("yes"):
        if not Util.confirm(
            "This removes the local CA and every certificate issued "
            "from it. Continue?"
        ):
            Util.console.print("Aborted.", style="yellow")
            return
    shepherd.tlsMng.remove()
    Util.print("Local CA removed.")


@tls.command(name="list")
@click.pass_obj
def list_tls(shepherd: ShepherdMng) -> None:
    """List environments with a live leaf certificate."""
    env_tags = shepherd.tlsMng.list_envs()
    Util.render_table(
        title=None,
        columns=[{"header": "Environment", "style": "cyan"}],
        rows=[[tag] for tag in env_tags],
    )


if __name__ == "__main__":
    cli(obj=None)
