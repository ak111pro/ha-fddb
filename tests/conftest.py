"""Load the integration's parser/api/const modules without Home Assistant.

``custom_components/fddb/__init__.py`` imports Home Assistant, so the real package
is never imported. Instead, lightweight placeholder packages are registered in
``sys.modules`` and only the HA-free submodules are loaded from their files.
"""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path
import sys
import types

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = ROOT / "custom_components" / "fddb"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _register_package(name: str, path: Path) -> None:
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    sys.modules[name] = module


if importlib.util.find_spec("homeassistant") is None:
    _register_package("custom_components", ROOT / "custom_components")
    _register_package("custom_components.fddb", PACKAGE_DIR)
else:
    # With Home Assistant installed the real package is imported, so that Home Assistant's
    # loader can set the integration up (test_migration.py, with the test harness).
    sys.path.insert(0, str(ROOT))

const = importlib.import_module("custom_components.fddb.const")
parser = importlib.import_module("custom_components.fddb.parser")
api = importlib.import_module("custom_components.fddb.api")
periods = importlib.import_module("custom_components.fddb.periods")


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
def load_fixture():
    def _load(name: str) -> str:
        return (FIXTURES / name).read_text(encoding="utf-8")

    return _load


@pytest.fixture(scope="session")
def fddb_ha():
    """The real package (with its Home Assistant imports) under a private name.

    Skips the test when Home Assistant is not installed (CI only installs the lightweight
    parser dependencies).
    """
    pytest.importorskip("homeassistant")
    name = "fddb_under_test"
    if name in sys.modules:
        return name
    spec = importlib.util.spec_from_file_location(
        name, PACKAGE_DIR / "__init__.py", submodule_search_locations=[str(PACKAGE_DIR)]
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules[name] = package
    spec.loader.exec_module(package)
    return name
