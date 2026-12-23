# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only

import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml

from util.yaml_loader import safe_load


def test_uses_c_loader_when_available() -> None:
    if not hasattr(yaml, "CSafeLoader"):
        pytest.skip("libyaml is unavailable")
    with patch.object(yaml, "load", wraps=yaml.load) as load:
        assert safe_load("value: 1") == {"value": 1}
        assert load.call_args.kwargs["Loader"] is yaml.CSafeLoader


@pytest.mark.parametrize("fallback", [False, True])
def test_safe_loaders(monkeypatch: pytest.MonkeyPatch, fallback: bool) -> None:
    if not fallback and not hasattr(yaml, "CSafeLoader"):
        pytest.skip("libyaml is unavailable")
    if fallback:
        monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    with patch.object(yaml, "load", wraps=yaml.load) as load:
        assert safe_load("value: 1") == {"value": 1}
        if fallback:
            assert load.call_args.kwargs["Loader"] is yaml.SafeLoader
    for document in ("invalid: [", "!!python/object/apply:os.system ['true']"):
        with pytest.raises(yaml.YAMLError):
            safe_load(document)


def test_loaders_match_config_fixtures() -> None:
    if not hasattr(yaml, "CSafeLoader"):
        pytest.skip("libyaml is unavailable")
    fixtures = Path(__file__).parent / "fixtures" / "cfg"
    for path in fixtures.glob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        c_data: Any = yaml.load(text, Loader=yaml.CSafeLoader)
        py_data: Any = yaml.load(text, Loader=yaml.SafeLoader)
        assert c_data == py_data


@pytest.mark.parametrize(
    "document, expected",
    [
        (yaml.dump({"path": "/data\udce9"}), {"path": "/data\udce9"}),
        ("a: |\n  \tindented\n  x\n", {"a": "\tindented\nx\n"}),
    ],
)
def test_documents_only_pyyaml_accepts_still_load(
    tmp_path: Path, document: str, expected: Any
) -> None:
    assert safe_load(document) == expected
    path = tmp_path / "config.yaml"
    path.write_text(document, encoding="utf-8")
    with path.open(encoding="utf-8") as stream:
        assert safe_load(stream) == expected


def test_bundle_tools_need_only_yaml_and_packaging() -> None:
    """Distributors build bundles without the rest of core's packages."""
    code = (
        "import sys; import yaml, packaging.version; before = set(sys.modules);"
        "import bundle.build, bundle.manifest;"
        "names = {m.split('.')[0] for m in set(sys.modules) - before};"
        "print(*sorted(names - set(sys.stdlib_module_names)))"
    )
    src = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": str(src)},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.split() == ["bundle"]
