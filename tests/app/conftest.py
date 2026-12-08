from pathlib import Path

import pytest

from lin_core.ldf import LdfModel, load_ldf

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"


@pytest.fixture(scope="session")
def demo_model() -> LdfModel:
    model = load_ldf(SAMPLE).model
    assert model is not None
    return model
