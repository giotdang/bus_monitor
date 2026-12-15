"""Task 1.4: behaviour every LinBus backend shares (state machine and argument checks)."""

import pytest

from bm_core.bus import BusError, BusState, LinBus
from bm_core.network import BusKind
from bm_core.types import LinConfig, Role

from .conftest import BusFactory


def state(bus: LinBus) -> BusState:
    """Read the state through a call so mypy does not narrow it between steps."""
    return bus.state


MASTER = LinConfig(channel="test", role=Role.MASTER)
SLAVE = LinConfig(channel="test", role=Role.SLAVE)


def test_lifecycle(bus_factory: BusFactory) -> None:
    bus = bus_factory()
    assert state(bus) is BusState.CLOSED
    bus.open(MASTER)
    assert state(bus) is BusState.OPEN
    assert bus.config is MASTER
    bus.start()
    assert state(bus) is BusState.RUNNING
    bus.stop()
    assert state(bus) is BusState.OPEN
    bus.start()  # restart after stop
    bus.close()
    assert state(bus) is BusState.CLOSED
    with pytest.raises(BusError, match="not open"):
        _ = bus.config


def test_wrong_order_is_rejected(bus_factory: BusFactory) -> None:
    bus = bus_factory()
    with pytest.raises(BusError, match="CLOSED"):
        bus.start()
    bus.open(MASTER)
    with pytest.raises(BusError, match="OPEN"):
        bus.open(MASTER)
    with pytest.raises(BusError, match="RUNNING"):
        bus.send_header(0x10)


def test_stop_and_close_are_idempotent(bus_factory: BusFactory) -> None:
    bus = bus_factory()
    bus.stop()
    bus.close()
    bus.open(MASTER)
    bus.close()
    bus.close()
    assert bus.state is BusState.CLOSED


def test_context_manager_closes(bus_factory: BusFactory) -> None:
    with bus_factory() as bus:
        bus.open(MASTER)
        bus.start()
    assert bus.state is BusState.CLOSED


def test_slave_cannot_send_header_or_sleep(bus_factory: BusFactory) -> None:
    bus = bus_factory()
    bus.open(SLAVE)
    bus.start()
    with pytest.raises(BusError, match="only a master"):
        bus.send_header(0x10)
    with pytest.raises(BusError, match="only a master"):
        bus.send_sleep()


def test_argument_checks(bus_factory: BusFactory) -> None:
    bus = bus_factory()
    bus.open(MASTER)
    bus.start()
    with pytest.raises(ValueError, match="must be 0"):
        bus.send_header(0x40)
    with pytest.raises(ValueError, match=r"1\.\.8 bytes"):
        bus.set_response(0x10, b"")
    with pytest.raises(ValueError, match=r"1\.\.8 bytes"):
        bus.set_response(0x10, bytes(9))


def test_response_can_be_set_before_start(bus_factory: BusFactory) -> None:
    bus = bus_factory()
    bus.open(SLAVE)
    bus.set_response(0x20, b"\x01\x02\x03\x04")
    bus.enable_response(0x20, False)
    bus.start()
    bus.enable_response(0x20, True)


def test_read_events_when_closed_is_empty(bus_factory: BusFactory) -> None:
    assert bus_factory().read_events(0) == []


def test_contract_time_starts_near_zero_after_start(bus_factory: BusFactory) -> None:
    """Phase 1: event times count from the bus's own start (Measurement adds offsets)."""
    bus = bus_factory()
    bus.open(MASTER)
    bus.start()
    assert 0 <= bus.now_us() < 1_000_000


def test_contract_lin_bus_kind(bus_factory: BusFactory) -> None:
    assert bus_factory().kind is BusKind.LIN
