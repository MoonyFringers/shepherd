# shepctl

`shepctl` is the Shepherd command-line interface for managing
environments, services, and probes.

## Global Options

These options apply to every command:

- `-v`, `--verbose`: enable verbose mode
- `--quiet`: suppress command output
- `-y`, `--yes`: answer yes to prompts automatically

## Command Overview

Top-level scopes currently available:

- `env`
- `plugin`
- `probe`
- `self`
- `svc`

## Commands

### `env`

Manage environments.

#### `env get [TAG]`

Get environment configuration.

Options:

- `-o`, `--output [yaml|json]`: output format
- `-t`, `--target`: return target configuration
- `--by-gate`: group target configuration by gate, requires `--target`
- `-r`, `--resolved`: return resolved configuration

#### `env add TEMPLATE TAG`

Create a new environment from an environment template.

#### `env clone SRC_TAG DST_TAG`

Clone an environment.

#### `env rename SRC_TAG DST_TAG`

Rename an environment.

#### `env checkout TAG`

Set the active environment.

#### `env delete TAG`

Delete an environment.

#### `env list`

List environments.

#### `env up`

Start the active environment.

Shared environment options:

- `--show-commands`: show recent command history in status panels
- `--show-commands-limit INTEGER`: number of commands to display
- `--timeout INTEGER`: max seconds to wait for containers to be running
- `-w`, `--watch`: keep updating output until interrupted

Requires an active environment.

#### `env halt`

Stop the active environment.

Options:

- `--no-wait`: return immediately after sending the stop command

Requires an active environment.

#### `env reload`

Reload the active environment.

Options:

- `--show-commands`: show recent command history in status panels
- `--show-commands-limit INTEGER`: number of commands to display
- `--report [none|summary|detailed]`: override the configured startup report
- `-w`, `--watch`: keep updating output until interrupted

By default, `env up` prints a one-line startup summary after the live
status display. Configure a detailed report on an environment template
or realized environment:

```yaml
startup_report:
  mode: detailed
  services: [db, storage, storage-2]
  sections: [resources, endpoints, ingress]
```

`services` selects and orders report details; it does not change startup
or readiness checks. `sections` accepts `resources`, `endpoints`, and
`ingress`. The CLI `--report` option overrides only the mode. Use
`--report none` to suppress the startup report. Retrieve the same
snapshot outside startup with `env status --report detailed` (or
`--report summary`); this option cannot be combined with `--watch`.
The live status tree and detailed reports use the same endpoint URLs:
runtime endpoints supplied by the environment take precedence over declared
endpoints for running services.

Requires an active environment.

#### `env status`

Show status for the active environment.

Options:

- `--show-commands`: show recent command history in status panels
- `--show-commands-limit INTEGER`: number of commands to display
- `-w`, `--watch`: keep updating output until interrupted

Requires an active environment.

### `probe`

Manage probes.

#### `probe get [PROBE_TAG]`

Get probe configuration for the active environment.

Options:

- `-o`, `--output [yaml|json]`: output format
- `-t`, `--target`: return target configuration
- `-r`, `--resolved`: return resolved configuration
- `-a`, `--all`: return all probes

Requires an active environment.

#### `probe check [PROBE_TAG]`

Run probes for the active environment and exit with a probe-based status
code.

Options:

- `-a`, `--all`: run all probes

Requires an active environment.

### `plugin`

Manage installed plugins.

#### `plugin list`

List the persisted plugin inventory from the main config.

#### `plugin get PLUGIN_ID`

Get one plugin entry from the persisted inventory.

Options:

- `-o`, `--output [yaml|json]`: output format

#### `plugin install ARCHIVE_PATH`

Install a plugin archive into the managed plugin root under
`<shpd_path>/plugins/<plugin-id>/` (default: `~/shpd/plugins/<plugin-id>/`).

The archive must contain exactly one `plugin.yaml` descriptor.

Options:

- `--force`: replace an already-installed plugin (upgrade). Its enabled flag
  and persisted `config` values are kept; keys the new version adds to
  `default_config` are added with their defaults.

#### `plugin enable PLUGIN_ID`

Enable one installed plugin in the persisted inventory.

#### `plugin disable PLUGIN_ID`

Disable one installed plugin in the persisted inventory.

#### `plugin remove PLUGIN_ID`

Remove one installed plugin from both the persisted inventory and the managed
plugin root.

### `self`

Inspect and update the Shepherd installation.

#### `self info`

Show the core version and, for bundle installs, the bundle name, version and
update channel.

#### `self update`

Update a bundle installation (core plus bundled plugins) from the channel
recorded when the bundle was installed. Only available for installations
made from a bundle; for other installs, rerun the original install method.
Runtime plugins are not loaded, so this also works when a plugin is broken.
See [Bundles and updates](install.md#bundles-and-updates).

Options:

- `--check`: only report the installed and latest versions
- `--version VERSION`: install this bundle version instead of the latest
  (also allows downgrades). Skips reading `LATEST` unless `--check` is given.
- `--channel URL`: override the recorded channel URL
- `--force`: reinstall even when already up to date
- `--with-deps`: also re-check system dependencies (Docker, OS packages)

Without `--version`, the command won't install a version older than the
current one. It asks for confirmation unless `-y` is given, checks the
bundle's SHA-256 checksum, and runs its `install.sh`, which may prompt for
sudo. Use trusted channels: the checksum does not authenticate the publisher.

### `svc`

Manage services.

#### `svc get TAG`

Get service configuration for the active environment.

Options:

- `-o`, `--output [yaml|json]`: output format
- `-t`, `--target`: return target configuration
- `-r`, `--resolved`: return resolved configuration

Requires an active environment.

#### `svc add SVC_TEMPLATE SVC_TAG [SVC_CLASS]`

Add a service to the active environment.

Requires an active environment.

#### `svc up SVC_TAG [CNT_TAG]`

Start a service, optionally targeting one container.

Requires an active environment.

#### `svc halt SVC_TAG [CNT_TAG]`

Stop a service, optionally targeting one container.

Requires an active environment.

#### `svc reload SVC_TAG [CNT_TAG]`

Reload a service, optionally targeting one container.

Requires an active environment.

#### `svc build SVC_TAG [CNT_TAG]`

Build a service, optionally targeting one container.

Requires an active environment.

#### `svc logs SVC_TAG [CNT_TAG]`

Show service logs, optionally for a specific container.

Requires an active environment.

#### `svc shell SVC_TAG [CNT_TAG]`

Open a shell for a service, optionally for a specific container.

Requires an active environment.

## Notes

- Many commands operate on the active environment selected with `env checkout`.
- Plugin lifecycle commands are grouped under `plugin`.
- Commands that manage environment runtime state are centered around
  `env up`, `env halt`, `env reload`, and `env status`.
- Service-oriented commands (`svc build`, `svc logs`, `svc shell`,
  `svc up`, `svc halt`, `svc reload`) all target the active environment.
- Bash completion caches its answers under `~/.cache/shepctl/completion`
  (or `$XDG_CACHE_HOME`) and refreshes them when the config, plugins or
  Shepherd itself change. Set `SHEPCTL_COMPLETION_CACHE=0` to disable this.
