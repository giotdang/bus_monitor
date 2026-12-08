from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from lin_core.bus import LinBus
from lin_core.clock import FakeClock
from lin_core.ldf import LdfModel, load_ldf
from lin_hw.simulated import SimulatedBus

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"


@pytest.fixture(scope="session")
def demo_model() -> LdfModel:
    model = load_ldf(SAMPLE).model
    assert model is not None
    return model


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


BusFactory = Callable[[], LinBus]


@pytest.fixture(params=["simulated"])
def bus_factory(request: pytest.FixtureRequest, demo_model: LdfModel) -> Iterator[BusFactory]:
    """Backends that must pass the LinBus contract. Replay and Vector join later."""
    created: list[LinBus] = []

    def make() -> LinBus:
        bus: LinBus
        if request.param == "simulated":
            bus = SimulatedBus(demo_model, clock=FakeClock())
        else:  # pragma: no cover
            raise AssertionError(request.param)
        created.append(bus)
        return bus

    yield make
    for bus in created:
        bus.close()
