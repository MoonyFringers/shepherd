# Installation Guide

This section provides instructions for installing the `shepctl`
tool on your system, both for regular use and development purposes.

---

## Standard Installation (Using Released Versions)

To install a specific released version, set the `VER`
environment variable and run the installation script:

```bash
VER=0.0.0 sh -c "$(curl -sfL https://raw.githubusercontent.com/MoonyFringers/shepherd/main/scripts/install.sh)"
```

> Replace `0.0.0` with the desired version.

## Bundles and updates

A **bundle** ships core together with one or more plugins as a single
artifact. You install it once and keep it current with `shepctl self update`.
Organizations that distribute Shepherd with their own plugins build and
host bundles on their own servers (see
[ADR-0010](decisions/0010-distribution-bundles-and-self-update.md)).

### Installing a bundle

Run as your regular user (it uses sudo for the system-wide part):

```bash
tar -xzf <name>-<version>.tar.gz
<name>-<version>/install.sh install   # --skip-deps: no Docker/OS packages
```

This installs core into `/opt/shepctl` (as `-m source` does), records the
bundle's `bundle.yaml` there, and installs or upgrades the bundled plugins
for your user with `shepctl plugin install --force`. Existing plugin
`enabled` flags and `config` values are kept.

`install.sh uninstall` removes core and keeps your config, environments
and plugins. Add `--purge` to also remove the bundled plugins.

### Updating

```bash
shepctl self info                 # installed core and bundle details
shepctl self update --check       # installed vs latest version
shepctl self update               # download, verify, reinstall core + plugins
```

### Building and publishing a bundle

```bash
PYTHONPATH=src python3 -m bundle.build \
  --name acme-shepherd --version 1.0.0 \
  --channel https://downloads.example.com/acme-shepherd \
  --plugin acme-plugin-1.0.0.tar.gz --out dist
```

Publish `dist/acme-shepherd-1.0.0.tar.gz` and its `.sha256` under
`<channel>/1.0.0/`. Then write `1.0.0` to `<channel>/LATEST`. A channel
can be any `ftp://`, `http(s)://` or `file://` URL.

## Development Installation (From Source)

### Prerequisites

Ensure the following tools are installed:

* **Python 3.12+**
* **pip**
* **virtualenv**

To install them on Debian-based systems:

```bash
sudo apt update
sudo apt install python3 python3-pip python3-venv -y
```

To install them on macOS with Homebrew:

```bash
brew install python bc jq rsync
```

For Docker-based workflows on macOS, make sure Docker Desktop is installed
and running before using `shepctl`.

### Step 1: Clone the Repository

```bash
git clone git@github.com:MoonyFringers/shepherd.git
cd shepherd
```

### Step 2: Install from Source

Use the `source` method to install `shepctl` for development:

```bash
cd scripts
./install.sh -m source install
```

On Apple Silicon Macs, the installer defaults to the Homebrew prefix under
`/opt/homebrew`. On Intel Macs, it defaults to `/usr/local`.

This will:

1. Copy the source files into the install directory
2. Set up a Python virtual environment
3. Install dependencies from `requirements.txt`
4. Create a `shepctl` launcher accessible from your `$PATH`

> 📌 **Skip dependency installation:** If all requirements are already
> installed, use:

```bash
./install.sh -m source --skip-deps install
```

### Step 3: Run the Tool

After installation, you can invoke the tool with:

```bash
shepctl
```
