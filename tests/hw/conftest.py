import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from bm_core.bus import LinBus
from bm_core.can import CanBus
from bm_core.clock import FakeClock
from bm_core.ldf import LdfModel, load_ldf
from bm_hw.simulated import SimulatedBus
from bm_hw.virtual_can import VirtualCanBus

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


CanBusFactory = Callable[[], CanBus]


@pytest.fixture(params=["virtual", "vector-fake"])
def can_bus_factory(request: pytest.FixtureRequest) -> Iterator[CanBusFactory]:
    """Backends that must pass the CanBus contract (Vector on a fake port)."""
    created: list[CanBus] = []

    def make() -> CanBus:
        bus: CanBus
        if request.param == "virtual":
            # a channel of its own per bus, so tests never hear each other
            bus = VirtualCanBus(f"contract-{uuid.uuid4().hex}")
        elif request.param == "vector-fake":
            bus = _fake_vector_can_bus()
        else:  # pragma: no cover
            raise AssertionError(request.param)
        created.append(bus)
        return bus

    yield make
    for bus in created:
        bus.close()


def _fake_vector_can_bus() -> CanBus:
    from bm_hw.vector.vector_can import VectorCanBus

    from .fake_can_port import CHANNELS, Opener

    return VectorCanBus(CHANNELS[0].channel_id, open_port=Opener(), channels=lambda: CHANNELS)
