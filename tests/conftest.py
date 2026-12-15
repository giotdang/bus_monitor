from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLES = REPO_ROOT / "samples"


@pytest.fixture
def demo_ldf_path() -> Path:
    """Hand-written sample LDF (assumption until a real LDF is available)."""
    return SAMPLES / "demo_lin22.ldf"


@pytest.fixture(autouse=True)
def _isolated_config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Never read or write the real user settings from a test."""
    folder = tmp_path / "config"
    monkeypatch.setenv("LIN_MONITOR_CONFIG_DIR", str(folder))
    return folder
