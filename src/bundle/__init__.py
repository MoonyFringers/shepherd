# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

"""Distribution bundles: core + plugins shipped and updated as one unit.

See ADR 0010 and ``docs/install.md`` ("Bundles and updates"). Submodules
are imported directly (``bundle.manifest``, ``bundle.build``,
``bundle.update``) so each stays runnable with ``python -m``.
"""
