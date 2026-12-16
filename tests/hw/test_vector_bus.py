"""Task 3.x: VectorXlBus against FakeXlApi (no hardware)."""

import ctypes
import dataclasses
import sys
import time

import pytest

from bm_app.measurement import NetworkRuntime, NetworkState
from bm_app.registry import available_backends, create_bus, scan_channels
from bm_core.bus import BusError, BusState, LinBus
from bm_core.ldf import LdfModel
from bm_core.network import BusKind, ChannelRef, LinParams, NetworkDef
from bm_core.scheduler import periodic_table
from bm_core.types import (
    ChecksumModel,
    Direction,
    EventKind,
    Fault,
    LinConfig,
    LinEvent,
    LinVersion,
    Role,
)
from bm_hw.vector import VectorXlBus, XlNotAvailableError, channel_infos, load_xlapi
from bm_hw.vector import xlapi as xl
from bm_hw.vector.fake import FakeXlApi, default_vn1611_channel

MASTER = LinConfig("VN1611", Role.MASTER, 19200, LinVersion.V2_2)
SLAVE = LinConfig("VN1611", Role.SLAVE, 19200, LinVersion.V2_2)


def make(api: FakeXlApi, ldf: LdfModel | None = None) -> VectorXlBus:
    return VectorXlBus(api, None, ldf)


def drain(bus: LinBus, want: int, timeout_s: float = 1.0) -> list[LinEvent]:
    events: list[LinEvent] = []
    deadline = time.monotonic() + timeout_s
    while len(events) < want and time.monotonic() < deadline:
        events += bus.read_events(0.05)
    return events


# ------------------------------------------------------------------ ctypes layout


def test_event_layout_matches_vxlapi() -> None:
    assert ctypes.sizeof(xl.XLevent) == xl.XLEVENT_SIZE == 48
    assert xl.XLevent.timeStamp.offset == 8
    assert xl.XLevent.tagData.offset == 16
    assert ctypes.sizeof(xl.XLchannelConfig) == 227  # packed, as python-can's xlclass
    assert ctypes.sizeof(xl.XLlinStatPar) == 16


def test_unpack_lin_message() -> None:
    raw = xl.XLevent()
    raw.tag = xl.LIN_MSG
    raw.timeStamp = 5_000_000
    raw.tagData.linMsg.id = 0x10
    raw.tagData.linMsg.dlc = 2
    raw.tagData.linMsg.flags = xl.XL_LIN_MSGFLAG_TX
    raw.tagData.linMsg.data[0] = 0xAA
    raw.tagData.linMsg.data[1] = 0xBB
    raw.tagData.linMsg.crc = 0x42
    event = xl._unpack(raw)
    assert (event.frame_id, event.dlc, event.data, event.crc) == (0x10, 2, b"\xaa\xbb", 0x42)
    assert event.msg_flags == xl.XL_LIN_MSGFLAG_TX
    assert event.t_ns == 5_000_000


@pytest.mark.skipif(sys.platform == "win32", reason="the library may really be installed")
def test_library_missing_is_reported_cleanly() -> None:
    with pytest.raises(XlNotAvailableError, match="only available on Windows"):
        load_xlapi()


# ------------------------------------------------------------------ discovery


def test_channel_infos_describe_a_lin_channel() -> None:
    can_only = xl.XlChannelInfo(
        index=0, mask=1, hw_type=63, hw_index=0, hw_channel=0, name="VN1611 CAN",
        serial=1, lin_capable=False, on_bus=False,
    )  # fmt: skip
    api = FakeXlApi([can_only, default_vn1611_channel()])
    infos = channel_infos(api)
    assert len(infos) == 1
    assert infos[0].backend == "vector"
    assert "VN1611" in infos[0].device
    assert infos[0].channel_id == "63:0:1"
    assert not infos[0].in_use
    assert api.calls_named("close_driver")  # the driver is released after scanning


def test_vector_backend_is_registered_and_scan_never_raises() -> None:
    assert "vector" in available_backends()
    result = scan_channels()  # no Vector driver here: reported as a scan problem
    assert any(c.backend == "simulated" for c in result.channels)
    assert "vector" in result.errors or any(c.backend == "vector" for c in result.channels)
    assert isinstance(create_bus("vector"), VectorXlBus)  # creating needs no DLL


# ------------------------------------------------------------------ opening


def test_open_configures_the_port_from_config_and_ldf(demo_model: LdfModel) -> None:
    api = FakeXlApi()
    bus = make(api, demo_model)
    bus.open(MASTER)
    assert bus.state is BusState.OPEN
    assert (api.mode, api.baudrate, api.version) == (
        xl.XL_LIN_MASTER,
        19200,
        xl.XL_LIN_VERSION_2_1,  # LIN 2.2 is configured as 2.1
    )
    frame = demo_model.frame("MasterCmd")
    assert api.dlc_table[frame.id] == frame.length
    assert api.dlc_table[0x3B] == xl.XL_LIN_UNDEFINED_DLC  # not in the LDF
    assert api.checksum_table[frame.id] == xl.XL_LIN_CHECKSUM_ENHANCED
    assert not api.activated  # nothing on the bus until start
    bus.close()
    assert api.port is None
    assert not api.driver_open


def test_slave_role_and_old_version_without_ldf() -> None:
    api = FakeXlApi()
    bus = make(api)
    bus.open(LinConfig("VN1611", Role.SLAVE, 9600, LinVersion.V1_3))
    assert (api.mode, api.baudrate, api.version) == (xl.XL_LIN_SLAVE, 9600, xl.XL_LIN_VERSION_1_3)
    assert set(api.checksum_table) == {xl.XL_LIN_CHECKSUM_CLASSIC}  # LIN 1.3: classic everywhere
    bus.close()


def test_channel_in_use_by_another_application_is_refused() -> None:
    # Another application holds init access: xlOpenPort grants nothing.
    api = FakeXlApi()
    api.grant = 0
    bus = make(api)
    with pytest.raises(BusError, match="in use"):
        bus.open(MASTER)
    assert bus.state is BusState.CLOSED
    assert api.port is None
    assert not api.driver_open


def test_on_bus_flag_is_only_a_hint() -> None:
    # isOnBus may still be set from an earlier session; the grant decides, not the flag.
    api = FakeXlApi([_with(default_vn1611_channel(), on_bus=True)])
    infos = channel_infos(api)
    assert infos[0].active
    assert not infos[0].in_use
    bus = make(api)
    bus.open(MASTER)
    bus.start()
    bus.close()
    assert api.port is None


def test_connect_disconnect_many_times_releases_everything() -> None:
    api = FakeXlApi()
    for _ in range(5):
        bus = make(api)
        bus.open(MASTER)
        bus.start()
        bus.send_header(0x10)
        bus.close()
        assert api.port is None
        assert not api.activated
        assert api.driver_refs == 0


def test_close_releases_port_even_when_deactivate_fails() -> None:
    api = FakeXlApi()
    bus = make(api)
    bus.open(MASTER)
    bus.start()
    api.fail_on["deactivate_channel"] = 118
    with pytest.raises(BusError):
        bus.close()
    assert bus.state is BusState.CLOSED
    assert api.port is None
    assert api.driver_refs == 0
    api.fail_on.clear()
    bus.open(MASTER)  # the channel can be claimed again
    bus.close()


def test_open_buses_are_closed_at_exit() -> None:
    from bm_hw.vector.bus import close_all_buses

    api = FakeXlApi()
    bus = make(api)
    bus.open(MASTER)
    bus.start()
    close_all_buses()
    assert bus.state is BusState.CLOSED
    assert api.port is None
    assert api.driver_refs == 0


def _with(channel: xl.XlChannelInfo, **changes: object) -> xl.XlChannelInfo:
    return dataclasses.replace(channel, **changes)  # type: ignore[arg-type]


def test_no_lin_channel_gives_a_helpful_error() -> None:
    api = FakeXlApi([])
    with pytest.raises(BusError, match="no LIN-capable channel"):
        make(api).open(MASTER)


def test_driver_error_becomes_bus_error_and_releases_everything() -> None:
    api = FakeXlApi()
    api.fail_on["lin_set_channel_params"] = 101
    bus = make(api)
    with pytest.raises(BusError, match="cannot open the channel"):
        bus.open(MASTER)
    assert api.port is None
    assert not api.driver_open


def test_unknown_channel_id_is_refused() -> None:
    bus = VectorXlBus(FakeXlApi(), "99:9:9")
    with pytest.raises(BusError, match="not found"):
        bus.open(MASTER)


# ------------------------------------------------------------------ traffic


def test_master_header_without_response_is_no_response(demo_model: LdfModel) -> None:
    api = FakeXlApi()
    with make(api, demo_model) as bus:
        bus.open(MASTER)
        bus.start()
        assert api.activated
        bus.send_header(0x11)
        (event,) = drain(bus, 1)
    assert event.kind is EventKind.NO_RESPONSE
    assert event.frame_id == 0x11


def test_master_with_own_response_is_a_tx_frame_with_right_checksum(demo_model: LdfModel) -> None:
    api = FakeXlApi()
    frame = demo_model.frame("MasterCmd")
    with make(api, demo_model) as bus:
        bus.open(MASTER)
        bus.set_response(frame.id, bytes([1, 2]))
        bus.start()
        bus.send_header(frame.id)
        (event,) = drain(bus, 1)
    assert event.kind is EventKind.FRAME
    assert event.direction is Direction.TX
    assert event.data == bytes([1, 2])
    assert event.checksum_model is ChecksumModel.ENHANCED
    assert api.calls_named("lin_set_slave")[0][1:] == (
        frame.id, bytes([1, 2]), 2, xl.XL_LIN_CALC_CHECKSUM_ENHANCED,
    )  # fmt: skip


def test_response_of_another_node_is_rx(demo_model: LdfModel) -> None:
    api = FakeXlApi()
    api.add_external_slave(0x20, bytes([0xFF, 0xFF, 0, 0]))
    with make(api, demo_model) as bus:
        bus.open(MASTER)
        bus.start()
        bus.send_header(0x20)
        (event,) = drain(bus, 1)
    assert event.direction is Direction.RX
    assert event.kind is EventKind.FRAME
    assert event.data == bytes([0xFF, 0xFF, 0, 0])


def test_wrong_checksum_fault_uses_the_other_model(demo_model: LdfModel) -> None:
    api = FakeXlApi()
    frame = demo_model.frame("MasterCmd")
    with make(api, demo_model) as bus:
        bus.open(MASTER)
        bus.set_response(frame.id, bytes([1, 2]), ChecksumModel.CLASSIC)
    assert api.calls_named("lin_set_slave")[0][4] == xl.XL_LIN_CALC_CHECKSUM


def test_enable_and_disable_response(demo_model: LdfModel) -> None:
    api = FakeXlApi()
    frame = demo_model.frame("MasterCmd")
    with make(api, demo_model) as bus:
        bus.open(MASTER)
        bus.set_response(frame.id, bytes([1, 2]))
        bus.start()
        bus.enable_response(frame.id, False)
        bus.send_header(frame.id)
        (event,) = drain(bus, 1)
    assert event.kind is EventKind.NO_RESPONSE


def test_crc_error_flag_becomes_checksum_error(demo_model: LdfModel) -> None:
    api = FakeXlApi()
    with make(api, demo_model) as bus:
        bus.open(SLAVE)
        bus.start()
        api.push_event(
            xl.XlEvent(xl.LIN_MSG, 2_000_000, 0, 0x12, 1, xl.XL_LIN_MSGFLAG_CRCERROR, b"\x05", 0x00)
        )
        (event,) = drain(bus, 1)
    assert event.kind is EventKind.CHECKSUM_ERROR
    assert event.data == b"\x05"
    assert event.direction is Direction.RX


def test_other_event_types_are_mapped(demo_model: LdfModel) -> None:
    api = FakeXlApi()
    with make(api, demo_model) as bus:
        bus.open(SLAVE)
        bus.start()
        for tag in (xl.LIN_SYNCERR, xl.LIN_ERRMSG, xl.LIN_WAKEUP, xl.LIN_SLEEP, xl.LIN_CRCINFO):
            api.push_event(xl.XlEvent(tag, 1_000_000, 0, 0x10))
        events = drain(bus, 4)
    assert [e.kind for e in events] == [
        EventKind.SYNC_ERROR,
        EventKind.BUS_ERROR,
        EventKind.WAKEUP,
        EventKind.SLEEP,
    ]  # CRCINFO is consumed silently
    assert events[0].t_us == 1000  # nanoseconds to microseconds


def test_slave_cannot_send_headers() -> None:
    api = FakeXlApi()
    with make(api) as bus:
        bus.open(SLAVE)
        bus.start()
        with pytest.raises(BusError, match="only a master"):
            bus.send_header(0x10)


def test_driver_failure_while_sending_is_a_bus_error() -> None:
    api = FakeXlApi()
    with make(api) as bus:
        bus.open(MASTER)
        bus.start()
        api.fail_on["lin_send_request"] = 113
        with pytest.raises(BusError, match="cannot send header"):
            bus.send_header(0x10)


def test_stop_releases_the_channel_for_other_tools() -> None:
    api = FakeXlApi()
    bus = make(api)
    bus.open(MASTER)
    bus.start()
    bus.stop()
    assert not api.activated
    assert bus.state is BusState.OPEN
    bus.close()


def test_wakeup_and_unimplemented_sleep() -> None:
    api = FakeXlApi()
    with make(api) as bus:
        bus.open(MASTER)
        bus.start()
        bus.send_wakeup()
        assert drain(bus, 1)[0].kind is EventKind.WAKEUP
        with pytest.raises(BusError, match="not implemented"):
            bus.send_sleep()


# ------------------------------------------------------------------ with the application layer


def test_runtime_runs_a_schedule_on_the_vector_backend(demo_model: LdfModel) -> None:
    api = FakeXlApi()
    api.add_external_slave(0x20, bytes([0xFF, 0xFF, 0, 0]))
    net = NetworkDef(
        1,
        "LIN1",
        BusKind.LIN,
        ChannelRef("vector", "VN1611"),
        LinParams(Role.MASTER, 19200, LinVersion.V2_2),
    )
    runtime = NetworkRuntime(net, VectorXlBus(api, None, demo_model), demo_model)
    assert runtime.responder is not None
    assert runtime.scheduler is not None
    runtime.responder.set_raw(0x10, bytes([3, 0]))
    runtime.responder.inject_fault(0x10, Fault.WRONG_CHECKSUM)
    events: list[LinEvent] = []
    runtime.start(0)
    try:
        runtime.scheduler.run(periodic_table(0x10, 5))
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and len(events) < 3:
            events += [e for e in runtime.drain() if isinstance(e, LinEvent)]
            time.sleep(0.01)
        runtime.scheduler.stop()
        assert runtime.state is NetworkState.RUNNING
    finally:
        runtime.close()
    events += [e for e in runtime.drain() if isinstance(e, LinEvent)]
    assert len(events) >= 3
    first = events[0]
    assert first.frame_id == 0x10
    assert api.calls_named("lin_set_slave")


# ------------------------------------------------------------------ phase 3: CAN in the scan


def test_scan_lists_can_and_lin_channels() -> None:
    def channel(
        index: int, name: str, *, lin_capable: bool = False, **kw: bool
    ) -> xl.XlChannelInfo:
        return xl.XlChannelInfo(
            index=index, mask=1 << index, hw_type=57, hw_index=0, hw_channel=index, name=name,
            serial=7, lin_capable=lin_capable, on_bus=False, **kw,
        )  # fmt: skip

    api = FakeXlApi(
        [
            channel(0, "VN1630 LIN", lin_capable=True),
            channel(1, "VN1630 CAN FD", can_capable=True, fd_capable=True),
            channel(2, "VN1630 CAN", can_capable=True),
            channel(3, "VN1630 D/IO"),  # neither: not listed
        ]
    )
    by_name = {c.device.split(" (")[0]: c for c in channel_infos(api)}
    assert sorted(by_name) == ["VN1630 CAN", "VN1630 CAN FD", "VN1630 LIN"]
    assert by_name["VN1630 LIN"].bus_kinds == frozenset({BusKind.LIN})
    assert by_name["VN1630 LIN"].roles == (Role.MASTER, Role.SLAVE)
    fd = by_name["VN1630 CAN FD"]
    assert fd.bus_kinds == frozenset({BusKind.CAN})
    assert fd.fd_capable
    assert fd.roles == ()
    classic = by_name["VN1630 CAN"]
    assert classic.bus_kinds == frozenset({BusKind.CAN})
    assert not classic.fd_capable
    assert {c.device_key for c in by_name.values()} == {"S/N 7"}


def test_lin_start_does_not_reset_the_device_clock() -> None:
    api = FakeXlApi()
    api.device_time_ns = 5_000_000_000  # the device has been running for 5 s
    bus = make(api)
    bus.open(MASTER)
    bus.start()
    assert api.calls_named("activate_channel") == [("activate_channel", False)]
    api.push_event(xl.XlEvent(xl.LIN_WAKEUP, 5_002_000_000, 0, flag=1))
    (event,) = drain(bus, 1)
    assert event.t_us == 2000
    bus.close()


def test_registry_creates_vector_can_bus() -> None:
    from bm_app.registry import create_bus_for_network
    from bm_core.network import CanParams
    from bm_hw.vector.vector_can import VectorCanBus

    net = NetworkDef(3, "CAN1", BusKind.CAN, ChannelRef("vector", "57:0:0"), CanParams())
    bus = create_bus_for_network(net)  # nothing is opened here
    assert isinstance(bus, VectorCanBus)
    assert bus.channel_id == "57:0:0"


def test_lin_start_falls_back_to_clock_reset_without_sync_time() -> None:
    api = FakeXlApi()
    api.fail_on["get_sync_time"] = 0x0F  # some drivers do not offer xlGetSyncTime
    api.device_time_ns = 5_000_000_000
    bus = make(api)
    bus.open(MASTER)
    bus.start()
    assert api.calls_named("activate_channel") == [("activate_channel", True)]
    api.push_event(xl.XlEvent(xl.LIN_WAKEUP, 2_000_000, 0, flag=1))
    (event,) = drain(bus, 1)
    assert event.t_us == 2000
    bus.close()
