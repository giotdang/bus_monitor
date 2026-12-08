import importlib

import pytest


@pytest.mark.parametrize("name", ["lin_core", "lin_hw", "lin_app", "lin_gui"])
def test_package_imports(name: str) -> None:
    assert importlib.import_module(name) is not None


def test_core_version() -> None:
    import lin_core

    assert lin_core.__version__ == "0.1.0"
