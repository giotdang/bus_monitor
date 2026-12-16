"""Task 3.5 on real hardware: VectorCanBus with two wired CAN channels (Chi's bench).

Wire VN1610 CAN1 to the VN1611 CAN channel with 120 Ω termination at both ends.
"""

import time

import pytest

from bm_core.bus import BusError
from bm_core.can import CanConfig, CanTx
from bm_core.types import CanEvent, CanEventKind, Direction
from bm_hw.vector.vector_can import VectorCanBus

pytestmark = pytest.mark.hil

CONFIG = CanConfig("hil", bitrate=500_000)


def test_open_and_close_three_times(can_pair: tuple[str, str]) -> None:
    for _ in range(3):
        bus = VectorCanBus(can_pair[0])
        bus.open(CONFIG)
        bus.start()
        bus.stop()
        bus.close()


def test_hundred_frames_arrive(can_pair: tuple[str, str]) -> None:
    with VectorCanBus(can_pair[0]) as sender, VectorCanBus(can_pair[1]) as receiver:
        for bus in (receiver, sender):
            bus.open(CONFIG)
            bus.start()
        for i in range(100):
            sender.send(CanTx(0x100 + (i % 8), i.to_bytes(2, "big")))
            time.sleep(0.002)
        got: list[CanEvent] = []
        deadline = time.monotonic() + 3
        while len(got) < 100 and time.monotonic() < deadline:
            got.extend(
                e
                for e in receiver.read_events(0.1)
                if e.kind is CanEventKind.FRAME and e.direction is Direction.RX
            )
    assert len(got) == 100
    assert [int.from_bytes(e.data, "big") for e in got] == list(range(100))


def test_channel_held_by_canoe_is_in_use(can_pair: tuple[str, str]) -> None:
    """Run with CANoe measuring on BM_CAN_A; skipped otherwise."""
    probe = VectorCanBus(can_pair[0])
    try:
        probe.open(CONFIG)
    except BusError:
        pass
    else:
        probe.close()
        pytest.skip("start a CANoe measurement on BM_CAN_A to run this check")
    with pytest.raises(BusError, match="in use by another application"):
        VectorCanBus(can_pair[0]).open(CONFIG)
