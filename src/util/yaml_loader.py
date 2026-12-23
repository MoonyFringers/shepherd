# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only

"""Safe YAML loading with an optional libyaml acceleration."""

from typing import Any

import yaml


def safe_load(stream: Any) -> Any:
    """Load standard YAML types only, using libyaml when available.

    libyaml rejects some documents that PyYAML accepts, including ones that
    `yaml.dump` writes, so PyYAML has the last word on a failure.
    """
    if hasattr(stream, "read"):
        stream = stream.read()
    fast_loader = getattr(yaml, "CSafeLoader", None)
    if fast_loader is not None:
        try:
            return yaml.load(stream, Loader=fast_loader)
        except (yaml.YAMLError, UnicodeError):
            pass
    return yaml.load(stream, Loader=yaml.SafeLoader)
