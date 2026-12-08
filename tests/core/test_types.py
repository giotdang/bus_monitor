"""Task 1.1: value types."""

import dataclasses

import pytest

from lin_core.types import (
    BusConfig,
    EventKind,
    LinEvent,
    LinVersion,
    Role,
    check_frame_id,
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
    cfg = BusConfig(channel="sim:0", role=Role.MASTER)
    assert cfg.baudrate == 19200
    assert cfg.version is LinVersion.V2_1


@pytest.mark.parametrize("baud", [999, 20001])
def test_bus_config_rejects_bad_baudrate(baud: int) -> None:
    with pytest.raises(ValueError, match="baudrate"):
        BusConfig(channel="sim:0", role=Role.SLAVE, baudrate=baud)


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
