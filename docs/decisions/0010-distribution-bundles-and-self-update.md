---
status: "proposed"
date: 2026-12-18
decision-makers:
  - '@giubacc'
---

# Distribution Bundles and `shepctl self update`

## Context and Problem Statement

Shepherd core is installed system-wide (`scripts/install.sh`, root,
`/opt/shepctl`), while plugins are installed per user into the managed
plugin root with `shepctl plugin install` (ADR-0004). A distributor
shipping Shepherd together with its own plugins needs:

- one artifact and one command to install core **and** plugins;
- artifacts hosted on its own infrastructure (e.g. an internal FTP
  server), not necessarily on GitHub;
- a way to update an existing installation from the tool itself,
  instead of re-running a bootstrap script by hand.

How should core support this without baking any one organization's
hosting or plugins into core?

## Decision Drivers

- Core stays distribution-agnostic: no organization-specific URLs,
  names or plugins in core.
- Install and update must be the same code path, so an update can never
  do less than a fresh install.
- Updating must work even when an installed plugin fails to load.
- Reuse the existing installer and `plugin install --force` (which
  already preserves plugin `enabled`/`config` across upgrades).
- Simple hosting: any static file server (ftp, http(s), file).

## Considered Options

- A. Generic bundle format, builder, installer and `shepctl self update` in
  core; organization-specific bundle definition and publishing in the
  organization's plugin repository.
- B. Everything in the organization's plugin (bundle scripts plus a
  plugin-provided update command).
- C. Native OS packages (`.deb` in an internal apt repository).
- D. Python packages on a private index (pip/pipx).

## Decision Outcome

Chosen option: "A", because it is the only option that keeps core
agnostic while giving every distributor the same install/update
semantics, and it works for the per-user plugin model as it is today.

- **Bundle**: `<name>-<version>.tar.gz` containing `bundle.yaml`
  (name, version, core version, channel URL, bundled plugins),
  `install.sh` (`scripts/bundle-install.sh`), core sources under
  `core/` and plugin archives under `plugins/`. Built with
  `python -m bundle.build`.
- **Channel**: a base URL holding `LATEST` (a version string) and
  `<version>/<name>-<version>.tar.gz` plus its `.sha256`.
- **Install**: `install.sh install` runs core's source installer (via
  sudo), records `bundle.yaml` in the install dir, then runs
  `shepctl plugin install --force` for each bundled plugin as the
  invoking user.
- **Update**: `shepctl self update` reads the recorded `bundle.yaml` and
  checks `LATEST` by default. `--version` can pin a version or downgrade
  without reading `LATEST` unless `--check` is also given. It verifies the
  download's checksum and runs the new bundle's `install.sh`, skipping
  system dependency setup unless requested. Runtime plugins are not loaded.

### Consequences

- Good, because any distributor can support install/update by writing
  a bundle definition and a publish script.
- Good, because core and bundled plugins always move together at
  versions the distributor tested together.
- Bad, because updates need sudo on Linux and access to a Python package
  index (PyPI by default) to rebuild the venv.
- Bad, because the `.sha256` only protects integrity, not authenticity:
  a channel served over plain FTP can be tampered with together with
  its checksum. Signing bundles (e.g. GPG/minisign) is a follow-up.
- Neutral: installations not made from a bundle have no channel;
  `shepctl self update` says so and does nothing.

### Confirmation

Unit tests in `src/tests/test_bundle.py` (format, builder, updater) and
`test_shepherd.py` (`shepctl self update`). The `bundle-install-test` CI job
builds two bundles with `examples/plugins/hello-plugin`, installs the
first, updates to the second with `shepctl self update` and uninstalls.

## Pros and Cons of the Options

### B. Everything in the organization's plugin

- Good, because no core change.
- Bad, because a plugin would replace the core that hosts it, and
  update breaks exactly when the plugin cannot load.
- Bad, because every distributor re-implements the same logic.

### C. Native OS packages

- Good, because apt handles dependencies and upgrades.
- Bad, because plugins are per user (`~/shpd/plugins`), which a
  system package cannot install; macOS is not covered.

### D. Python packages on a private index

- Good, because pipx handles isolation and upgrades.
- Bad, because core is not packaged for pip today and plugins are
  loaded from the managed plugin root, not site-packages.
