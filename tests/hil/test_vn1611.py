"""First contact with real hardware. Nothing needs to be on the LIN pins unless noted."""

import time

import pytest

from lin_app.registry import create_bus_for
from lin_core.bus import ChannelInfo
from lin_core.clock import MonotonicClock
from lin_core.scheduler import Scheduler, periodic_table
from lin_core.types import BusConfig, EventKind, LinVersion, Role

pytestmark = pytest.mark.hil

CONFIG = BusConfig("hil", Role.MASTER, 19200, LinVersion.V2_1)


def test_open_start_stop_close(lin_channel: ChannelInfo) -> None:
    bus = create_bus_for(lin_channel)
    bus.open(CONFIG)
    bus.start()
    bus.stop()
    bus.close()


def test_headers_on_an_empty_bus_give_no_response(lin_channel: ChannelInfo) -> None:
    with create_bus_for(lin_channel) as bus:
        bus.open(CONFIG)
        bus.start()
        for _ in range(5):
            bus.send_header(0x10)
            time.sleep(0.03)
        events = bus.read_events(0.5)
    kinds = {e.kind for e in events}
    assert EventKind.NO_RESPONSE in kinds, (
        f"got {kinds}; is the channel powered (12 V on the LIN pin)?"
    )


def test_scheduler_jitter_stays_within_one_millisecond(lin_channel: ChannelInfo) -> None:
    with create_bus_for(lin_channel) as bus:
        bus.open(CONFIG)
        bus.start()
        scheduler = Scheduler(bus, MonotonicClock())
        scheduler.run(periodic_table(0x10, 10))
        time.sleep(5)
        scheduler.stop()
        summary = scheduler.stats.summary()
    assert summary is not None
    assert summary.count > 300
    assert max(abs(summary.min_us), abs(summary.max_us)) < 1000, summary
