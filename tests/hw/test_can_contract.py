"""Task 3.3: behaviour every CanBus backend shares (state machine, sending rules, time base)."""

import pytest

from bm_core.bus import BusError, BusState
from bm_core.can import CanBus, CanConfig, CanTx
from bm_core.network import BusKind

from .conftest import CanBusFactory

CLASSIC = CanConfig(channel="test")
FD = CanConfig(channel="test", fd=True, data_bitrate=2_000_000)
LISTEN = CanConfig(channel="test", listen_only=True)


def state(bus: CanBus) -> BusState:
    """Read the state through a call so mypy does not narrow it between steps."""
    return bus.state


def test_lifecycle(can_bus_factory: CanBusFactory) -> None:
    bus = can_bus_factory()
    assert state(bus) is BusState.CLOSED
    bus.open(CLASSIC)
    assert state(bus) is BusState.OPEN
    assert bus.config is CLASSIC
    bus.start()
    assert state(bus) is BusState.RUNNING
    bus.stop()
    assert state(bus) is BusState.OPEN
    bus.start()  # restart after stop
    bus.close()
    assert state(bus) is BusState.CLOSED
    with pytest.raises(BusError, match="not open"):
        _ = bus.config


def test_wrong_order_is_rejected(can_bus_factory: CanBusFactory) -> None:
    bus = can_bus_factory()
    with pytest.raises(BusError, match="CLOSED"):
        bus.start()
    bus.open(CLASSIC)
    with pytest.raises(BusError, match="OPEN"):
        bus.open(CLASSIC)
    with pytest.raises(BusError, match="RUNNING"):
        bus.send(CanTx(0x100))


def test_stop_and_close_are_idempotent(can_bus_factory: CanBusFactory) -> None:
    bus = can_bus_factory()
    bus.stop()
    bus.close()
    bus.open(CLASSIC)
    bus.close()
    bus.close()
    assert bus.state is BusState.CLOSED


def test_context_manager_closes(can_bus_factory: CanBusFactory) -> None:
    with can_bus_factory() as bus:
        bus.open(CLASSIC)
        bus.start()
    assert bus.state is BusState.CLOSED


def test_read_events_when_closed_is_empty(can_bus_factory: CanBusFactory) -> None:
    assert can_bus_factory().read_events(0) == []


def test_time_starts_near_zero_after_start(can_bus_factory: CanBusFactory) -> None:
    bus = can_bus_factory()
    bus.open(CLASSIC)
    bus.start()
    assert 0 <= bus.now_us() < 1_000_000


def test_listen_only_cannot_send(can_bus_factory: CanBusFactory) -> None:
    bus = can_bus_factory()
    bus.open(LISTEN)
    bus.start()
    assert not bus.can_transmit
    with pytest.raises(BusError, match="listen-only"):
        bus.send(CanTx(0x100))


def test_fd_frame_needs_fd_channel(can_bus_factory: CanBusFactory) -> None:
    bus = can_bus_factory()
    bus.open(CLASSIC)
    bus.start()
    with pytest.raises(BusError, match="without CAN FD"):
        bus.send(CanTx(0x100, bytes(12), fd=True))


def test_kind_is_can(can_bus_factory: CanBusFactory) -> None:
    assert can_bus_factory().kind is BusKind.CAN
    assert FD.fd
