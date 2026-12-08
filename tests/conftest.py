from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLES = REPO_ROOT / "samples"


@pytest.fixture
def demo_ldf_path() -> Path:
    """Hand-written sample LDF (assumption until a real LDF is available)."""
    return SAMPLES / "demo_lin22.ldf"
