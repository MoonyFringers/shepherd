# Installation Guide

This section provides instructions for installing the `shepctl`
tool on your system, both for regular use and development purposes.

---

## Installing a published binary

The release workflow builds Linux binaries. Check
[GitHub Releases](https://github.com/MoonyFringers/shepherd/releases) for a
published release with an asset for your platform. If none is available,
install from source or use a bundle.

After [preparing a checkout](#preparing-a-checkout), run this from its root:

```bash
VER=1.2.0 ./scripts/install.sh -m binary install
```

Replace `1.2.0` with the desired release version, without the `v` prefix.

## Bundles and updates

A **bundle** ships core together with one or more plugins as a single
artifact. You install it once and keep it current with `shepctl self update`.
Organizations that distribute Shepherd with their own plugins build and
host bundles on their own servers (see
[ADR-0010](decisions/0010-distribution-bundles-and-self-update.md)).

### Installing a bundle

You need Python 3.12+ with `venv` support and access to a Python package index
(PyPI by default). Download the archive and checksum from a trusted
distributor. A matching checksum checks integrity, not publisher identity.

Run as your regular user. The installer uses sudo for the system-wide part
on Linux. Replace the example archive and directory names with yours:

```bash
sha256sum -c acme-shepherd-1.0.0.tar.gz.sha256 &&
tar -xzf acme-shepherd-1.0.0.tar.gz &&
./acme-shepherd-1.0.0/install.sh install
```

On macOS, use `shasum -a 256 -c` instead of `sha256sum -c`. Proceed only if
verification succeeds. `--skip-deps` skips system dependency setup, not
Python package installation.

The bundle uses the same [install paths](#installing-from-source) as a source
install. It records `bundle.yaml` there and installs or upgrades the bundled
plugins for your user with `shepctl plugin install --force`, keeping existing
plugin settings and enabled flags.

`install.sh uninstall` removes core and keeps your config, environments
and plugins. Add `--purge` to also remove the bundled plugins.

### Updating

```bash
shepctl self info                  # installed core and bundle details
shepctl self update --check        # installed vs latest version
shepctl self update                # download, verify, reinstall core + plugins
shepctl self update --version 1.0.0 # pin a version or roll back explicitly
```

Plain `self update` won't downgrade if `LATEST` points to an older version.
An explicit version works without `LATEST` unless you also pass `--check`.
Updates still install Python dependencies, even when skipping system
dependency setup. For an install made without a bundle, rerun the original
install method with the desired version or source checkout.

### Building and publishing a bundle

Use the virtual environment from [Preparing a checkout](#preparing-a-checkout)
when running the builder:

```bash
source .venv/bin/activate
PYTHONPATH=src python3 -m bundle.build \
  --name acme-shepherd --version 1.0.0 \
  --channel https://downloads.example.com/acme-shepherd \
  --plugin acme-plugin-1.0.0.tar.gz --out dist
```

Publish `dist/acme-shepherd-1.0.0.tar.gz` and its `.sha256` under
`<channel>/1.0.0/`. Then write `1.0.0` to `<channel>/LATEST`. A channel
can be any `ftp://`, `http(s)://` or `file://` URL.

## Preparing a checkout

You need Git and Python 3.12+ with `pip` and `venv` support. On Debian or
Ubuntu, if the distribution's `python3` is at least 3.12:

```bash
sudo apt update
sudo apt install git python3 python3-pip python3-venv -y
```

On macOS with Homebrew:

```bash
brew install python bc jq rsync
```

For Docker-based workflows on macOS, make sure Docker Desktop is installed
and running before using `shepctl`.

Create a checkout-local virtual environment for the installer:

```bash
git clone https://github.com/MoonyFringers/shepherd.git
cd shepherd
python3 -m venv .venv
.venv/bin/python -m pip install -r src/requirements.txt
```

## Installing from source

From the prepared checkout:

```bash
./scripts/install.sh -m source install
```

The default core directory is `/opt/shepctl` on Linux,
`/opt/homebrew/opt/shepctl` on Apple Silicon Macs, and
`/usr/local/opt/shepctl` on Intel Macs.

This will:

1. Copy the source files into the install directory
2. Set up a Python virtual environment
3. Install dependencies from `requirements.txt`
4. Create a `shepctl` launcher accessible from your `$PATH`

To skip system dependency setup, use:

```bash
./scripts/install.sh -m source --skip-deps install
```

Verify the installation:

```bash
shepctl --help
```
