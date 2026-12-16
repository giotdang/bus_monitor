"""Turning Connect dialog choices into a connected Measurement with one LIN network."""

from pathlib import Path

import pytest

from bm_app.connection import ConnectionRequest, ConnectionSetupError, open_measurement
from bm_core.bus import ChannelInfo
from bm_core.types import Role

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"
SIM = ChannelInfo("simulated", "virtual-0", "Virtual bus")


def test_open_measurement_with_ldf() -> None:
    measurement = open_measurement(ConnectionRequest(SIM, Role.SLAVE, ldf_path=SAMPLE))
    runtime = measurement.runtime(1)
    assert runtime.ldf is not None
    assert runtime.config is not None
    assert runtime.config.role is Role.SLAVE
    assert runtime.definition.channel == SIM.ref
    measurement.disconnect()


def test_unsupported_role_is_refused() -> None:
    channel = ChannelInfo("simulated", "x", "Listen only", roles=(Role.SLAVE,))
    with pytest.raises(ConnectionSetupError, match="does not support this role"):
        open_measurement(ConnectionRequest(channel, Role.MASTER))


def test_channel_in_use_is_refused() -> None:
    channel = ChannelInfo("simulated", "x", "Busy", in_use=True)
    with pytest.raises(ConnectionSetupError, match="in use"):
        open_measurement(ConnectionRequest(channel, Role.MASTER))


def test_bad_ldf_path_message(tmp_path: Path) -> None:
    with pytest.raises(ConnectionSetupError, match=r"(?i)cannot load LDF"):
        open_measurement(ConnectionRequest(SIM, Role.MASTER, ldf_path=tmp_path / "missing.ldf"))


def test_bad_baudrate_message() -> None:
    with pytest.raises(ConnectionSetupError, match="baudrate"):
        open_measurement(ConnectionRequest(SIM, Role.MASTER, baudrate=50))
