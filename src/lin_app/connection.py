"""Turn the user's choices in the Connect dialog into a ready Session (Qt-free)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lin_app.registry import create_bus_for
from lin_app.session import Session
from lin_app.settings import ConnectSettings
from lin_core.bus import ChannelInfo
from lin_core.ldf.loader import load_ldf
from lin_core.ldf.model import LdfModel
from lin_core.types import BusConfig, LinVersion, Role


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


def load_request_ldf(path: Path | None) -> LdfModel | None:
    if path is None:
        return None
    result = load_ldf(path)
    if result.model is None:
        first = result.errors[0].message if result.errors else "unknown error"
        raise ConnectionSetupError(f"Cannot load LDF: {first}")
    return result.model


def open_session(request: ConnectionRequest) -> Session:
    check_request(request)
    ldf = load_request_ldf(request.ldf_path)
    try:
        config = BusConfig(request.channel.device, request.role, request.baudrate, request.version)
    except ValueError as exc:
        raise ConnectionSetupError(str(exc)) from exc
    return Session(create_bus_for(request.channel, ldf), config, ldf)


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
