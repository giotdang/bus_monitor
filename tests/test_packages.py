import importlib

import pytest


@pytest.mark.parametrize("name", ["bm_core", "bm_hw", "bm_app", "bm_gui"])
def test_package_imports(name: str) -> None:
    assert importlib.import_module(name) is not None


def test_core_version() -> None:
    import bm_core

    assert bm_core.__version__ == "0.1.0"
