"""Task 1.8: backend registry."""

import pytest

from lin_app.registry import available_backends, create_bus, register_backend
from lin_core.ldf import LdfModel
from lin_hw.simulated import SimulatedBus


def test_simulated_is_registered(demo_model: LdfModel) -> None:
    assert "simulated" in available_backends()
    bus = create_bus("simulated", demo_model)
    assert isinstance(bus, SimulatedBus)
    assert set(bus.slaves) == {"SeatCtrl", "LightSensor"}


def test_unknown_backend_lists_choices() -> None:
    with pytest.raises(KeyError, match=r"available: .*simulated"):
        create_bus("nope")


def test_register_custom_backend() -> None:
    register_backend("custom-test", lambda ldf: SimulatedBus(ldf))
    assert isinstance(create_bus("custom-test"), SimulatedBus)
