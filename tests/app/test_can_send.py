"""Phase 5, task 5.2: the CAN Send rows of one network (CTX-01…08)."""

import time
import uuid
from pathlib import Path

import pytest

from bm_app.can_send import CanSendTable, SendRowError
from bm_app.measurement import Measurement, NetworkRuntime
from bm_core.config import CanSendRow, MeasurementConfig
from bm_core.db import FrameKey
from bm_core.network import BusKind, CanParams, ChannelRef, NetworkDef
from bm_core.types import CanEvent, Direction

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
DBC = str(SAMPLES / "demo_body.dbc")


def can_net(nid: int = 2, channel: str = "", *, databases: tuple[str, ...] = (), **params: object):
    return NetworkDef(
        nid,
        f"CAN{nid}",
        BusKind.CAN,
        ChannelRef("simulated", channel or f"vcan-send-{uuid.uuid4().hex}"),
        CanParams(**params),  # type: ignore[arg-type]
        databases,
    )


def running(net: NetworkDef) -> tuple[Measurement, NetworkRuntime]:
    measurement = Measurement(MeasurementConfig(networks=(net,)))
    assert measurement.connect().failed == {}
    measurement.start()
    return measurement, measurement.runtime(net.id)


def prepared(net: NetworkDef) -> tuple[Measurement, NetworkRuntime]:
    measurement = Measurement(MeasurementConfig(networks=(net,)))
    measurement.prepare()
    return measurement, measurement.runtime(net.id)


def wait_for(measurement: Measurement, can_id: int, timeout_s: float = 3.0) -> list[CanEvent]:
    got: list[CanEvent] = []
    deadline = time.monotonic() + timeout_s
    while not got and time.monotonic() < deadline:
        got = [
            e
            for e in measurement.drain()
            if isinstance(e, CanEvent) and e.can_id == can_id and e.direction is Direction.TX
        ]
        time.sleep(0.005)
    return got


def test_bind_adds_only_cyclic_rows() -> None:
    measurement, runtime = prepared(can_net())
    table = CanSendTable(
        (
            CanSendRow(can_id=0x1A0, data=bytes(8)),
            CanSendRow(can_id=0x1A1, data=bytes(8), cycle_ms=10),
        )
    )
    table.bind(runtime)
    assert runtime.cyclic is not None
    assert len(runtime.cyclic.handles()) == 1
    measurement.disconnect()


def test_enable_sends_on_the_bus() -> None:
    measurement, runtime = running(can_net())
    table = CanSendTable(
        (CanSendRow(can_id=0x1A0, data=bytes([1, 2, 3, 4, 5, 6, 7, 8]), cycle_ms=10),)
    )
    table.bind(runtime)
    table.set_enabled(0, True)
    got = wait_for(measurement, 0x1A0)
    measurement.disconnect()
    assert got, "no TX frame arrived"
    assert got[0].data == bytes([1, 2, 3, 4, 5, 6, 7, 8])


def test_change_data_while_cyclic_keeps_the_handle() -> None:
    measurement, runtime = running(can_net())
    table = CanSendTable((CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),))
    table.bind(runtime)
    assert runtime.cyclic is not None
    before = runtime.cyclic.handles()
    table.replace(0, CanSendRow(can_id=0x1A0, data=bytes([9] * 8), cycle_ms=10, enabled=True))
    assert runtime.cyclic.handles() == before
    measurement.clear()
    got = wait_for(measurement, 0x1A0)
    measurement.disconnect()
    assert got
    assert got[-1].data == bytes([9] * 8)


def test_remove_stops_the_cyclic_row() -> None:
    measurement, runtime = running(can_net())
    table = CanSendTable((CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),))
    table.bind(runtime)
    assert wait_for(measurement, 0x1A0)
    table.remove(0)
    assert runtime.cyclic is not None
    assert runtime.cyclic.handles() == []
    flush = time.monotonic() + 0.1  # frames already queued before the remove
    while time.monotonic() < flush:
        measurement.drain()
        time.sleep(0.005)
    time.sleep(0.1)
    rest = [e for e in measurement.drain() if isinstance(e, CanEvent) and e.can_id == 0x1A0]
    measurement.disconnect()
    assert rest == []
    assert table.rows == ()


def test_cycle_zero_switches_the_row_off() -> None:
    measurement, runtime = prepared(can_net())
    table = CanSendTable((CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),))
    table.bind(runtime)
    table.replace(0, CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=0, enabled=True))
    assert table.rows[0].enabled is False
    assert runtime.cyclic is not None
    assert runtime.cyclic.handles() == []
    measurement.disconnect()


def test_rebind_after_stop_restores_enabled_rows() -> None:
    net = can_net()
    measurement, runtime = running(net)
    table = CanSendTable((CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),))
    table.bind(runtime)
    assert wait_for(measurement, 0x1A0)
    measurement.stop()
    measurement.start()
    table.bind(measurement.runtime(net.id))
    got = wait_for(measurement, 0x1A0)
    measurement.disconnect()
    assert got


def test_frame_name_fills_id_and_length() -> None:
    measurement, runtime = prepared(can_net(databases=(DBC,)))
    table = CanSendTable((CanSendRow(),))
    table.bind(runtime)
    table.apply_frame_name(0, "BodyStatus")
    row = table.rows[0]
    measurement.disconnect()
    assert row.can_id == 0x1A0
    assert row.extended is False
    assert row.fd is False
    assert len(row.data) == 8
    assert row.name == "BodyStatus"


def test_signal_edit_updates_data() -> None:
    measurement, runtime = prepared(can_net(databases=(DBC,)))
    table = CanSendTable((CanSendRow(name="BodyStatus", can_id=0x1A0, data=bytes(8)),))
    table.bind(runtime)
    table.set_signal(0, "Speed", 100.0)
    signals = {s.name: s for s in table.signals(0)}
    measurement.disconnect()
    assert signals["Speed"].physical == 100.0


def test_unknown_frame_name_keeps_sending_by_id() -> None:
    measurement, runtime = running(can_net(databases=(DBC,)))
    table = CanSendTable((CanSendRow(name="Gone", can_id=0x123, data=bytes(8)),))
    table.bind(runtime)
    assert table.frame(0) is None
    assert table.signals(0) == []
    table.send_once(0)
    got = wait_for(measurement, 0x123)
    measurement.disconnect()
    assert got
    assert table.errors() == {}


def test_send_once_without_running_raises() -> None:
    measurement, runtime = prepared(can_net())
    table = CanSendTable((CanSendRow(can_id=0x1A0, data=bytes(8)),))
    table.bind(runtime)
    with pytest.raises(SendRowError, match=r"[Ss]tart"):
        table.send_once(0)
    measurement.disconnect()


def test_listen_only_send_is_reported_not_raised() -> None:
    measurement, runtime = running(can_net(listen_only=True))
    table = CanSendTable((CanSendRow(can_id=0x1A0, data=bytes(8)),))
    table.bind(runtime)
    table.send_once(0)
    errors = table.errors()
    state = runtime.state
    measurement.disconnect()
    assert "listen-only" in errors[0]
    assert state.name == "RUNNING"


def test_invalid_row_is_rejected() -> None:
    table = CanSendTable()
    index = table.add()
    with pytest.raises(SendRowError):
        table.replace(index, CanSendRow(can_id=0x800))


def test_config_rows_round_trip() -> None:
    rows = (
        CanSendRow(name="BodyStatus", can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),
        CanSendRow(can_id=0x1A1, data=b"\x01"),
    )
    assert CanSendTable(rows).config_rows() == rows


def test_sync_from_sender_ignores_a_row_switched_off_without_an_error() -> None:
    """Only a failed send takes a tick away; Stop and the like leave the table alone."""
    measurement, runtime = running(can_net())
    table = CanSendTable((CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),))
    table.bind(runtime)
    assert runtime.cyclic is not None
    runtime.cyclic.set_enabled(runtime.cyclic.handles()[0], False)
    assert table.sync_from_sender() is False
    assert table.rows[0].enabled is True
    measurement.disconnect()


def test_frame_names_lists_the_database_frames() -> None:
    measurement, runtime = prepared(can_net(databases=(DBC,)))
    table = CanSendTable()
    table.bind(runtime)
    names = table.frame_names()
    measurement.disconnect()
    assert "BodyStatus" in names
    assert names == sorted(names)


def test_fd_row_keeps_a_valid_length() -> None:
    table = CanSendTable()
    index = table.add(CanSendRow(can_id=0x300, fd=True, data=bytes(64)))
    assert len(table.rows[index].data) == 64
    with pytest.raises(SendRowError):
        table.replace(index, CanSendRow(can_id=0x300, fd=True, data=bytes(9)))


def test_set_signal_without_a_database_raises() -> None:
    table = CanSendTable((CanSendRow(can_id=0x1A0, data=bytes(8)),))
    with pytest.raises(SendRowError):
        table.set_signal(0, "Speed", 1.0)


def test_decode_key_matches_the_frame(tmp_path: Path) -> None:
    measurement, runtime = prepared(can_net(databases=(DBC,)))
    table = CanSendTable((CanSendRow(name="BodyStatus", can_id=0x1A0, data=bytes(8)),))
    table.bind(runtime)
    info = table.frame(0)
    measurement.disconnect()
    assert info is not None
    assert info.key == FrameKey(0x1A0)


def test_stop_does_not_untick_rows() -> None:
    """Stop switches every row off in the sender (MEA-03); the table keeps the ticks."""
    net = can_net()
    measurement, runtime = running(net)
    table = CanSendTable((CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),))
    table.bind(runtime)
    assert wait_for(measurement, 0x1A0)
    measurement.stop()
    assert table.sync_from_sender() is False
    assert table.rows[0].enabled is True
    measurement.start()
    table.bind(measurement.runtime(net.id))
    got = wait_for(measurement, 0x1A0)
    measurement.disconnect()
    assert got


def test_cyclic_rejection_sets_the_row_error() -> None:
    measurement, runtime = running(can_net(listen_only=True))
    table = CanSendTable((CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),))
    table.bind(runtime)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not table.errors():
        table.sync_from_sender()
        time.sleep(0.01)
    errors = table.errors()
    enabled = table.rows[0].enabled
    state = runtime.state
    measurement.disconnect()
    assert enabled is False
    assert "listen-only" in errors[0]
    assert state.name == "RUNNING"
