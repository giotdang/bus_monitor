"""Hardware-in-the-loop tests: need Windows, the Vector driver and a LIN channel.

Run them with ``set LIN_HIL=1`` and ``pytest -m hil tests/hil``. They are skipped everywhere else.
"""

import os
import sys

import pytest

from lin_core.bus import ChannelInfo
from lin_hw.vector import channel_infos, load_xlapi


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if "hil" in item.keywords and (os.environ.get("LIN_HIL") != "1" or sys.platform != "win32"):
            item.add_marker(
                pytest.mark.skip(reason="set LIN_HIL=1 on Windows with a Vector LIN channel")
            )


@pytest.fixture(scope="session")
def lin_channel() -> ChannelInfo:
    channels = channel_infos(load_xlapi())
    free = [c for c in channels if not c.in_use]
    if not free:
        pytest.skip("no free Vector LIN channel (close CANoe and other tools)")
    return free[0]
