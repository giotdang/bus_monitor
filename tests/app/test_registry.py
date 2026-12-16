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


def test_simulated_scan_lists_two_can_two_lin() -> None:
    channels = [c for c in scan_channels().channels if c.backend == "simulated"]
    by_id = {c.channel_id: c for c in channels}
    assert sorted(by_id) == ["vcan-0", "vcan-1", "virtual-0", "virtual-1"]
    for lin in ("virtual-0", "virtual-1"):
        assert by_id[lin].bus_kinds == frozenset({BusKind.LIN})
        assert not by_id[lin].fd_capable
    for can in ("vcan-0", "vcan-1"):
        assert by_id[can].bus_kinds == frozenset({BusKind.CAN})
        assert by_id[can].fd_capable
        assert by_id[can].roles == ()
    assert {c.device_key for c in channels} == {"Virtual"}


def test_can_network_gets_a_virtual_can_bus() -> None:
    from bm_app.registry import create_bus_for_network
    from bm_core.network import CanParams, NetworkDef
    from bm_hw.virtual_can import VirtualCanBus

    net = NetworkDef(2, "CAN1", BusKind.CAN, ChannelRef("simulated", "vcan-0"), CanParams())
    bus = create_bus_for_network(net)
    assert isinstance(bus, VirtualCanBus)
    assert bus.channel_id == "vcan-0"
