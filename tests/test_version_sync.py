"""Every declared version must match ``version.txt``.

The guard is duplicated in CI (``.github/workflows/version-sync.yml``), but a
local check keeps the feedback loop short: ``python -m pytest tests``.  When the
repository is installed as a package (the sdist does not ship ``scripts/``) the
module is skipped instead of failing.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "sync_version.py"

_REQUIRED = (
    "version.txt",
    "library.json",
    "library.properties",
    "idf_component.yml",
    "src/pyjet3d/__init__.py",
)

pytestmark = pytest.mark.skipif(
    not SCRIPT.is_file() or not all((ROOT / name).is_file() for name in _REQUIRED),
    reason="not a full source checkout (version manifests or scripts/ missing)",
)


def _load_sync_module():
    spec = importlib.util.spec_from_file_location("sync_version", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses look their own module up in sys.modules while executing, so a
    # module created from a path must be registered before exec_module().
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


@pytest.fixture(scope="module")
def sync_module():
    return _load_sync_module()


def test_version_txt_is_well_formed(sync_module):
    tag, version = sync_module.read_version(ROOT)
    assert re.fullmatch(r"v\d+\.\d+\.\d+([.-][0-9A-Za-z.-]+)?", tag), tag
    assert version == tag[1:]


def test_all_manifests_are_in_sync(sync_module):
    messages: list[str] = []
    status = sync_module.sync(ROOT, check=True, out=messages.append)
    assert status == 0, "\n".join(messages)


def test_individual_manifests_match(sync_module):
    _tag, version = sync_module.read_version(ROOT)

    library = json.loads((ROOT / "library.json").read_text(encoding="utf-8"))
    assert library["version"] == version

    properties = (ROOT / "library.properties").read_text(encoding="utf-8")
    assert re.search(rf"(?m)^version={re.escape(version)}$", properties), properties

    component = (ROOT / "idf_component.yml").read_text(encoding="utf-8")
    assert re.search(
        rf'(?m)^version:\s*"{re.escape(version)}"$', component
    ), component

    init_py = (ROOT / "src" / "pyjet3d" / "__init__.py").read_text(encoding="utf-8")
    fallback = re.search(
        r'except PackageNotFoundError:\s*\n\s*return "([^"]*)"', init_py
    )
    assert fallback is not None, "pyjet3d __version__ fallback not found"
    assert fallback.group(1) == version
