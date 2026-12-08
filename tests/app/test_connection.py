"""Task 2.3: turning Connect dialog choices into a Session."""

from pathlib import Path

import pytest

from lin_app.connection import ConnectionRequest, ConnectionSetupError, open_session
from lin_core.bus import ChannelInfo
from lin_core.types import Role

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"
SIM = ChannelInfo("simulated", "virtual-0", "Virtual bus")


def test_open_session_with_ldf() -> None:
    session = open_session(ConnectionRequest(SIM, Role.SLAVE, ldf_path=SAMPLE))
    assert session.ldf is not None
    assert session.config.role is Role.SLAVE


def test_unsupported_role_is_refused() -> None:
    channel = ChannelInfo("simulated", "x", "Listen only", roles=(Role.SLAVE,))
    with pytest.raises(ConnectionSetupError, match="does not support this role"):
        open_session(ConnectionRequest(channel, Role.MASTER))


def test_channel_in_use_is_refused() -> None:
    channel = ChannelInfo("simulated", "x", "Busy", in_use=True)
    with pytest.raises(ConnectionSetupError, match="in use"):
        open_session(ConnectionRequest(channel, Role.MASTER))


def test_bad_ldf_path_message(tmp_path: Path) -> None:
    with pytest.raises(ConnectionSetupError, match="Cannot load LDF"):
        open_session(ConnectionRequest(SIM, Role.MASTER, ldf_path=tmp_path / "missing.ldf"))


def test_bad_baudrate_message() -> None:
    with pytest.raises(ConnectionSetupError, match="baudrate"):
        open_session(ConnectionRequest(SIM, Role.MASTER, baudrate=50))
