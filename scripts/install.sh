#!/bin/bash

# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

cd "$(dirname "$0")/.."

PYTHON_BIN=".venv/bin/python3"
if [ -x "$PYTHON_BIN" ]; then
  PYTHON="$PYTHON_BIN"
else
  PYTHON="python3"
fi

OS_NAME="$(uname -s)"

# If no arguments or --help, run without sudo
if [ $# -eq 0 ] || [[ "$1" == "--help" ]]; then
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src $PYTHON -m installer.install "$@"
elif [ "$OS_NAME" = "Darwin" ] && [ "$1" = "uninstall" ]; then
  sudo PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src $PYTHON -m installer.install "$@"
elif [ "$OS_NAME" = "Darwin" ]; then
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src $PYTHON -m installer.install "$@"
else
  sudo VER="${VER:-latest}" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src \
    "$PYTHON" -m installer.install "$@"
fi
