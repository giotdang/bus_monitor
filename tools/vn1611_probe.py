"""First-contact check for a Vector LIN channel. Needs Windows, the Vector driver, no CANoe.

    python tools/vn1611_probe.py            # list channels, open the first free one, send headers

It prints every step, so when something fails you can paste the output back.
"""

from __future__ import annotations

import sys
import time

from lin_app.registry import create_bus_for, scan_channels
from lin_core.clock import MonotonicClock
from lin_core.scheduler import Scheduler, periodic_table
from lin_core.types import BusConfig, LinVersion, Role


def main() -> int:
    result = scan_channels()
    print("Scan problems:", result.errors or "none")
    channels = [c for c in result.channels if c.backend == "vector"]
    for c in channels:
        print(f"  {c.backend} {c.channel_id}: {c.device} {'(IN USE)' if c.in_use else ''}")
    free = [c for c in channels if not c.in_use]
    if not free:
        print("No free Vector LIN channel found.")
        return 1
    channel = free[0]
    print("Opening", channel.device, "as master, 19200 bit/s, LIN 2.1")
    bus = create_bus_for(channel)
    bus.open(BusConfig(channel.device, Role.MASTER, 19200, LinVersion.V2_1))
    bus.start()
    scheduler = Scheduler(bus, MonotonicClock())
    scheduler.run(periodic_table(0x10, 10))
    time.sleep(3)
    scheduler.stop()
    events = bus.read_events(0.2)
    print(f"{len(events)} events read after the schedule stopped; first ones:")
    for e in events[:10]:
        print("  ", e)
    print("Jitter:", scheduler.stats.summary())
    bus.close()
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
