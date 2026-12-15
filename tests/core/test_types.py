"""Task 1.1: value types."""

import dataclasses

import pytest

from bm_core.types import (
    CAN_FD_LENGTHS,
    CanEvent,
    CanEventKind,
    EventKind,
    LinConfig,
    LinEvent,
    LinVersion,
    Role,
    check_frame_id,
    with_network,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.3", LinVersion.V1_3),
        ("2.0", LinVersion.V2_0),
        ("2.1", LinVersion.V2_1),
        ("2.2", LinVersion.V2_2),
        ("2.2A", LinVersion.V2_2),
        (" 2.2a ", LinVersion.V2_2),
    ],
)
def test_lin_version_parse(text: str, expected: LinVersion) -> None:
    assert LinVersion.parse(text) is expected


def test_lin_version_parse_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        LinVersion.parse("3.0")


def test_check_frame_id() -> None:
    assert check_frame_id(0x3F) == 0x3F
    with pytest.raises(ValueError, match="must be 0"):
        check_frame_id(0x40)


def test_bus_config_defaults() -> None:
    cfg = LinConfig(channel="sim:0", role=Role.MASTER)
    assert cfg.baudrate == 19200
    assert cfg.version is LinVersion.V2_1


@pytest.mark.parametrize("baud", [999, 20001])
def test_bus_config_rejects_bad_baudrate(baud: int) -> None:
    with pytest.raises(ValueError, match="baudrate"):
        LinConfig(channel="sim:0", role=Role.SLAVE, baudrate=baud)


def test_lin_event_is_immutable_and_reports_dlc() -> None:
    event = LinEvent(t_us=10, kind=EventKind.FRAME, frame_id=0x10, data=b"\x16\x64")
    assert event.dlc == 2
    assert not event.is_error
    with pytest.raises(dataclasses.FrozenInstanceError):
        event.t_us = 20  # type: ignore[misc]


def test_lin_event_error_kinds() -> None:
    assert LinEvent(t_us=0, kind=EventKind.NO_RESPONSE, frame_id=0x20).is_error
    assert not LinEvent(t_us=0, kind=EventKind.WAKEUP).is_error


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"frame_id": 0x40}, "must be 0"),
        ({"frame_id": 0x10, "data": bytes(9)}, "at most 8"),
        ({"frame_id": 0x10, "checksum": 0x100}, "one byte"),
    ],
)
def test_lin_event_validation(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        LinEvent(t_us=0, kind=EventKind.FRAME, **kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------- phase 1, task 1.2: CAN events


def test_can_event_rejects_11bit_overflow() -> None:
    with pytest.raises(ValueError, match="11-bit"):
        CanEvent(0, CanEventKind.FRAME, can_id=0x800)
    assert CanEvent(0, CanEventKind.FRAME, can_id=0x800, extended=True).can_id == 0x800
    with pytest.raises(ValueError, match="29-bit"):
        CanEvent(0, CanEventKind.FRAME, can_id=0x2000_0000, extended=True)


def test_can_event_fd_length() -> None:
    assert CanEvent(0, CanEventKind.FRAME, data=bytes(64), fd=True).dlc == 64
    with pytest.raises(ValueError, match="at most 8"):
        CanEvent(0, CanEventKind.FRAME, data=bytes(9))
    with pytest.raises(ValueError, match="CAN FD"):
        CanEvent(0, CanEventKind.FRAME, data=bytes(13), fd=True)
    assert set(CAN_FD_LENGTHS) >= {0, 8, 12, 64}


def test_can_event_is_error() -> None:
    assert CanEvent(0, CanEventKind.ERROR_FRAME).is_error
    assert CanEvent(0, CanEventKind.BUS_OFF).is_error
    assert not CanEvent(0, CanEventKind.FRAME).is_error
    assert not CanEvent(0, CanEventKind.ERROR_ACTIVE).is_error


def test_with_network_keeps_fields() -> None:
    event = LinEvent(5, EventKind.FRAME, 0x21, b"\x01")
    tagged = with_network(event, 3)
    assert tagged.network == 3
    assert dataclasses.replace(tagged, network=0) == event
    can = with_network(CanEvent(7, CanEventKind.FRAME, can_id=0x100, data=b"\x02"), 4)
    assert isinstance(can, CanEvent)
    assert (can.network, can.can_id, can.data) == (4, 0x100, b"\x02")


def test_lin_event_network_defaults_to_zero() -> None:
    assert LinEvent(0, EventKind.FRAME).network == 0
