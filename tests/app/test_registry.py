"""Task 1.8: backend registry."""

import pytest

from bm_app.registry import (
    available_backends,
    create_bus,
    create_bus_for,
    register_backend,
    scan_channels,
)
from bm_core.bus import ChannelInfo
from bm_core.ldf import LdfModel
from bm_core.network import BusKind, ChannelRef
from bm_hw.simulated import SimulatedBus


def test_simulated_is_registered(demo_model: LdfModel) -> None:
    assert "simulated" in available_backends()
    bus = create_bus("simulated", demo_model)
    assert isinstance(bus, SimulatedBus)
    assert set(bus.slaves) == {"SeatCtrl", "LightSensor"}


def test_unknown_backend_lists_choices() -> None:
    with pytest.raises(KeyError, match=r"available: .*simulated"):
        create_bus("nope")


def test_register_custom_backend() -> None:
    register_backend("custom-test", lambda ldf, _channel: SimulatedBus(ldf))
    assert isinstance(create_bus("custom-test"), SimulatedBus)


def test_scan_lists_simulated_channel() -> None:
    result = scan_channels()
    sim = [c for c in result.channels if c.backend == "simulated"]
    assert sim
    assert not sim[0].in_use
    assert isinstance(create_bus_for(sim[0]), SimulatedBus)


def test_failing_backend_does_not_hide_others() -> None:
    def boom() -> list[ChannelInfo]:
        raise OSError("driver not installed")

    register_backend("broken-test", lambda ldf, _c: SimulatedBus(ldf), boom)
    try:
        result = scan_channels()
        assert result.errors["broken-test"] == "driver not installed"
        assert any(c.backend == "simulated" for c in result.channels)
    finally:
        register_backend("broken-test", lambda ldf, _c: SimulatedBus(ldf))


def test_simulated_channel_is_lin() -> None:
    channel = scan_channels().channels[0]
    assert channel.bus_kinds == frozenset({BusKind.LIN})
    assert channel.ref == ChannelRef("simulated", channel.channel_id)
    assert channel.device_key
