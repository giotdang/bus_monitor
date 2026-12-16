"""Remember the user's choices between app runs (Qt-free).

Sections: ``connect`` (the single LIN connection of older versions, used to
build ``LIN1`` on the first run), ``last_config`` and ``recent`` (configuration
files, newest first).

Stored as JSON in the user's config folder:

- Windows: ``%APPDATA%\\LIN Monitor\\settings.json``
- elsewhere: ``$XDG_CONFIG_HOME/lin-monitor/settings.json`` (``~/.config`` by default)

``LIN_MONITOR_CONFIG_DIR`` overrides the folder (tests, portable installs). A
missing, unreadable or partly invalid file never stops the app: unknown or bad
values fall back to the defaults.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from bm_core.network import BusKind, ChannelRef, LinParams, NetworkDef
from bm_core.types import LinVersion, Role

FILE_NAME = "settings.json"
ENV_DIR = "LIN_MONITOR_CONFIG_DIR"
DEFAULT_BAUDRATE = 19200
MIN_BAUDRATE = 1000
MAX_BAUDRATE = 20000
MAX_RECENT = 8


@dataclass(frozen=True, slots=True)
class ConnectSettings:
    backend: str | None = None
    channel_id: str | None = None
    role: Role = Role.MASTER
    baudrate: int = DEFAULT_BAUDRATE
    version: LinVersion = LinVersion.V2_2
    ldf_path: str = ""

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["role"] = self.role.name
        data["version"] = self.version.value
        return data

    @classmethod
    def from_json(cls, data: object) -> ConnectSettings:
        result = cls()
        if not isinstance(data, dict):
            return result
        backend = data.get("backend")
        if isinstance(backend, str):
            result = replace(result, backend=backend)
        channel_id = data.get("channel_id")
        if isinstance(channel_id, str):
            result = replace(result, channel_id=channel_id)
        role = data.get("role")
        if isinstance(role, str) and role in Role.__members__:
            result = replace(result, role=Role[role])
        baud = data.get("baudrate")
        if isinstance(baud, int) and MIN_BAUDRATE <= baud <= MAX_BAUDRATE:
            result = replace(result, baudrate=baud)
        version = data.get("version")
        if isinstance(version, str):
            with contextlib.suppress(ValueError):
                result = replace(result, version=LinVersion(version))
        ldf = data.get("ldf_path")
        if isinstance(ldf, str):
            result = replace(result, ldf_path=ldf)
        return result


def config_dir() -> Path:
    override = os.environ.get(ENV_DIR)
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Roaming") / "LIN Monitor"
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "lin-monitor"


def settings_path() -> Path:
    return config_dir() / FILE_NAME


def _read_all(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_connect_settings(path: Path | None = None) -> ConnectSettings:
    return ConnectSettings.from_json(_read_all(path or settings_path()).get("connect"))


def save_connect_settings(settings: ConnectSettings, path: Path | None = None) -> bool:
    """Write the settings; other sections of the file are kept. False if writing failed."""
    path = path or settings_path()
    data = _read_all(path)
    data["connect"] = settings.to_json()
    return _write_all(path, data)


def load_last_config(path: Path | None = None) -> str | None:
    """The configuration file open when the app last saved or opened one (CFG-06)."""
    value = _read_all(path or settings_path()).get("last_config")
    return value if isinstance(value, str) and value else None


def load_recent(path: Path | None = None) -> list[str]:
    """Recently used configuration files, newest first (at most ``MAX_RECENT``)."""
    value = _read_all(path or settings_path()).get("recent")
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, str) and v][:MAX_RECENT]


def remember_config(config_file: str | Path, path: Path | None = None) -> bool:
    """Put ``config_file`` first in Recent (no duplicates) and make it the last config."""
    path = path or settings_path()
    data = _read_all(path)
    name = str(config_file)
    recent = [name] + [r for r in load_recent(path) if r != name]
    data["recent"] = recent[:MAX_RECENT]
    data["last_config"] = name
    return _write_all(path, data)


def forget_last_config(path: Path | None = None) -> bool:
    path = path or settings_path()
    data = _read_all(path)
    data.pop("last_config", None)
    return _write_all(path, data)


def _write_all(path: Path, data: dict[str, Any]) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def network_from_connect_settings(settings: ConnectSettings) -> NetworkDef:
    """The single LIN connection of older versions as network ``LIN1`` (CFG-05)."""
    channel = None
    if settings.backend and settings.channel_id:
        channel = ChannelRef(settings.backend, settings.channel_id)
    return NetworkDef(
        id=1,
        name="LIN1",
        kind=BusKind.LIN,
        channel=channel,
        params=LinParams(settings.role, settings.baudrate, settings.version),
        databases=(settings.ldf_path,) if settings.ldf_path else (),
    )
