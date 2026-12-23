# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

"""Remote storage backends and orchestration manager."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

from .backend import RemoteBackend
from .remote_mng import RemoteMng

__all__ = [
    "FTPBackend",
    "RegistryBackend",
    "RemoteBackend",
    "RemoteMng",
    "SFTPBackend",
]


if TYPE_CHECKING:
    from .ftp_backend import FTPBackend
    from .registry_backend import RegistryBackend
    from .sftp_backend import SFTPBackend


_LAZY = {
    "FTPBackend": "ftp_backend",
    "SFTPBackend": "sftp_backend",
    "RegistryBackend": "registry_backend",
}


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        return getattr(import_module(f".{_LAZY[name]}", __name__), name)
    if name in _LAZY.values():
        return import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
