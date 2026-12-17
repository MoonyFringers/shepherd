# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

"""Unit tests for the integration suite's Docker availability probe.

Not marked `integration`: these run in the default suite and never
contact a real daemon.
"""

from __future__ import annotations

import importlib
import subprocess

import pytest
from docker_probe import docker_daemon_available
from pytest_mock import MockerFixture


@pytest.mark.parametrize(
    "outcome",
    [
        subprocess.TimeoutExpired(["docker", "info"], 30),
        FileNotFoundError("docker"),
    ],
)
def test_docker_probe_treats_errors_as_unavailable(
    mocker: MockerFixture, outcome: Exception
):
    mocker.patch("docker_probe.subprocess.run", side_effect=outcome)

    assert docker_daemon_available() is False


@pytest.mark.parametrize(("returncode", "expected"), [(0, True), (1, False)])
def test_docker_probe_reports_daemon_status(
    mocker: MockerFixture, returncode: int, expected: bool
):
    mocker.patch(
        "docker_probe.subprocess.run",
        return_value=subprocess.CompletedProcess([], returncode),
    )

    assert docker_daemon_available() is expected


def test_integration_modules_do_not_probe_docker_on_import(
    mocker: MockerFixture,
):
    import test_env_lifecycle
    import test_env_probes
    import test_ftp_sftp_backends

    run = mocker.patch("subprocess.run")
    for module in (test_env_lifecycle, test_env_probes, test_ftp_sftp_backends):
        importlib.reload(module)

    run.assert_not_called()
