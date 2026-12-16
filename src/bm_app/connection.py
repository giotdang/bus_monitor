"""Turn the user's choices in the Connect dialog into a connected Measurement (Qt-free).

The Connect dialog still sets up one LIN network; Network setup replaces it in phase 4.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from bm_app.measurement import Measurement
from bm_app.registry import NetworkSetupError
from bm_app.settings import ConnectSettings
from bm_core.bus import ChannelInfo
from bm_core.config import MeasurementConfig
from bm_core.network import BusKind, LinParams, NetworkDef
from bm_core.types import LinVersion, Role


class ConnectionSetupError(RuntimeError):
    """The connection request cannot be turned into a session (message is shown to the user)."""


@dataclass(frozen=True, slots=True)
class ConnectionRequest:
    channel: ChannelInfo
    role: Role
    baudrate: int = 19200
    version: LinVersion = LinVersion.V2_2
    ldf_path: Path | None = None


def check_request(request: ConnectionRequest) -> None:
    """Raise ConnectionSetupError with an English message if the request is not usable."""
    if request.role not in request.channel.roles:
        raise ConnectionSetupError(f"{request.channel.device} does not support this role")
    if request.channel.in_use:
        raise ConnectionSetupError(f"{request.channel.device} is in use by another application")


def config_from_request(request: ConnectionRequest) -> MeasurementConfig:
    """A configuration with the one LIN network the Connect dialog describes."""
    try:
        params = LinParams(request.role, request.baudrate, request.version)
    except ValueError as exc:
        raise ConnectionSetupError(str(exc)) from exc
    net = NetworkDef(
        id=1,
        name="LIN1",
        kind=BusKind.LIN,
        channel=request.channel.ref,
        params=params,
        databases=(str(request.ldf_path),) if request.ldf_path is not None else (),
    )
    return MeasurementConfig(networks=(net,))


def open_measurement(request: ConnectionRequest) -> Measurement:
    """Check the request, then connect its network; any failure is a ConnectionSetupError."""
    check_request(request)
    measurement = Measurement(config_from_request(request))
    try:
        report = measurement.connect()
    except NetworkSetupError as exc:
        raise ConnectionSetupError(str(exc)) from exc
    if report.failed:
        measurement.disconnect()
        raise ConnectionSetupError(next(iter(report.failed.values())))
    return measurement


def settings_from_request(request: ConnectionRequest) -> ConnectSettings:
    """What to remember of a request, so the Connect dialog opens with it next time."""
    return ConnectSettings(
        backend=request.channel.backend,
        channel_id=request.channel.channel_id,
        role=request.role,
        baudrate=request.baudrate,
        version=request.version,
        ldf_path=str(request.ldf_path) if request.ldf_path is not None else "",
    )
