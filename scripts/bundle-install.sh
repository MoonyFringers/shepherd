#!/bin/bash

# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

# Generic shepherd bundle installer, shipped as `<bundle>/install.sh` by
# `python -m bundle.build`. Installs the bundled core (system-wide, via
# core's own installer and sudo) and then the bundled plugins for the
# invoking user. Run it as your regular user, not with sudo.
# See docs/install.md, "Bundles and updates".

set -euo pipefail

BUNDLE_DIR="$(CDPATH= cd -- "$(dirname "${BASH_SOURCE[0]}")" >/dev/null && pwd)"
CORE_DIR="$BUNDLE_DIR/core"
MANIFEST="$BUNDLE_DIR/bundle.yaml"
BOOT_VENV="$CORE_DIR/.venv"
SKIP_DEPS=false
PURGE=false

# `shepctl self update` hands over its download directory; drop it when done.
if [ -n "${SHPD_BUNDLE_TMPDIR:-}" ]; then
  case "$(basename "$SHPD_BUNDLE_TMPDIR")" in
    shpd-update-*) trap 'rm -rf -- "$SHPD_BUNDLE_TMPDIR"' EXIT ;;
  esac
fi

usage() {
  cat <<EOF
usage: install.sh [options] <install|uninstall>

  -s, --skip-deps   Do not install/check system dependencies (Docker, ...).
      --purge       uninstall: also remove the bundled plugins (and their
                    config) from the invoking user's shepherd config.
  -h, --help        Show this help.

commands:
  install           Install or upgrade shepctl and the bundled plugins.
  uninstall         Remove shepctl (user config and environments are kept).
EOF
}

info() { printf '\033[0;36m%s\033[0m\n' "$*"; }
die() {
  printf '\033[0;31mError: %s\033[0m\n' "$*" >&2
  exit 1
}

ensure_python() {
  command -v python3 >/dev/null 2>&1 || die "python3 (>= 3.12) is required."
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' ||
    die "python3 >= 3.12 is required (found $(python3 --version 2>&1))."
}

# core's installer is Python (click, rich, ...): give it a private venv.
ensure_boot_venv() {
  if [ ! -x "$BOOT_VENV/bin/python3" ]; then
    info "Preparing installer environment..."
    if ! python3 -m venv "$BOOT_VENV" >/dev/null 2>&1; then
      rm -rf "$BOOT_VENV"
      if [ "$SKIP_DEPS" = false ] && command -v apt-get >/dev/null 2>&1; then
        sudo apt-get update -qq
        sudo apt-get install -y -qq python3-venv
        python3 -m venv "$BOOT_VENV"
      else
        die "python3 venv support is missing" \
          "(Debian/Ubuntu: sudo apt install python3-venv)."
      fi
    fi
  fi
  "$BOOT_VENV/bin/python3" -m pip install -q --disable-pip-version-check \
    -r "$CORE_DIR/src/requirements.txt"
}

manifest() {
  PYTHONPATH="$CORE_DIR/src" "$BOOT_VENV/bin/python3" -m bundle.manifest \
    "$1" "$MANIFEST"
}

# Plugins live in the user's ~/.shpd: never install them as root by mistake.
run_as_user() {
  if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ] &&
    [ "$SUDO_USER" != root ]; then
    sudo -u "$SUDO_USER" -H "$@"
  else
    "$@"
  fi
}

shepctl_bin() {
  if [ -n "${SYMLINK_DIR:-}" ] && [ -x "$SYMLINK_DIR/shepctl" ]; then
    echo "$SYMLINK_DIR/shepctl"
  else
    command -v shepctl || true
  fi
}

do_install() {
  ensure_python
  ensure_boot_venv
  local name version shepctl archive
  name="$(manifest name)"
  version="$(manifest version)"
  info "Installing $name $version..."

  local args=(-m source)
  if [ "$SKIP_DEPS" = true ]; then
    args+=(--skip-deps)
  fi
  "$CORE_DIR/scripts/install.sh" "${args[@]}" install \
    --bundle-manifest "$MANIFEST"

  shepctl="$(shepctl_bin)"
  [ -n "$shepctl" ] || die "shepctl not found on PATH after install."
  while IFS= read -r archive; do
    [ -n "$archive" ] || continue
    info "Installing plugin $(basename "$archive")..."
    run_as_user "$shepctl" plugin install --force "$BUNDLE_DIR/$archive"
  done < <(manifest plugin-archives)

  info "$name $version installed. Check for updates with: shepctl self update --check"
}

do_uninstall() {
  ensure_python
  ensure_boot_venv
  local shepctl plugin_id
  shepctl="$(shepctl_bin)"
  if [ "$PURGE" = true ] && [ -n "$shepctl" ]; then
    while IFS= read -r plugin_id; do
      [ -n "$plugin_id" ] || continue
      if run_as_user "$shepctl" plugin get "$plugin_id" >/dev/null 2>&1; then
        run_as_user "$shepctl" plugin remove "$plugin_id"
      fi
    done < <(manifest plugin-ids)
  fi
  "$CORE_DIR/scripts/install.sh" uninstall
}

COMMAND=""
while [ $# -gt 0 ]; do
  case "$1" in
    -s | --skip-deps) SKIP_DEPS=true ;;
    --purge) PURGE=true ;;
    -h | --help)
      usage
      exit 0
      ;;
    install | uninstall) COMMAND="$1" ;;
    *)
      usage >&2
      exit 2
      ;;
  esac
  shift
done

case "$COMMAND" in
  install) do_install ;;
  uninstall) do_uninstall ;;
  *)
    usage >&2
    exit 2
    ;;
esac
