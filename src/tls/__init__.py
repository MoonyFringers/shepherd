# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

"""Local certificate authority and leaf-certificate issuance."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .cert import (
        CaInfo,
        CaNotInitializedError,
        CertificateAuthorityMng,
        LeafCert,
        TlsError,
    )


__all__ = [
    "CaInfo",
    "CaNotInitializedError",
    "CertificateAuthorityMng",
    "LeafCert",
    "TlsError",
]


def __getattr__(name: str) -> Any:
    if name == "cert" or name in __all__:
        cert = import_module(".cert", __name__)
        return cert if name == "cert" else getattr(cert, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
