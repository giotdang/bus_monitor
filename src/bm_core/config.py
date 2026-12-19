"""Measurement configuration file (``.bmcfg``): the networks and everything set up on them.

Plain JSON with a ``schema_version`` (2). Reading is forgiving like the v1
project file: missing fields take their defaults, unknown fields are ignored,
and a v1 project file opens as a configuration with one LIN network. A file
from a *newer* version, or a value that cannot be understood, is a
:class:`ConfigError` naming the field.

Problems between networks (two networks on one channel, duplicate names) do
not stop loading: they come back as ``LoadResult.issues`` so the user can open
the file and fix it in Network setup (connecting is refused until then).
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any

from bm_core._json_reader import ConfigError, JsonReader
from bm_core.network import (
    BusKind,
    CanParams,
    ChannelRef,
    ConfigIssue,
    LinParams,
    NetworkDef,
    validate_networks,
)
from bm_core.project import (
    ProjectConfig,
    ResponseConfig,
    response_from_json,
    response_to_json,
)
from bm_core.project import from_dict as project_from_dict
from bm_core.types import CAN_FD_LENGTHS, MAX_CAN_EXT_ID, Role

SCHEMA_VERSION = 2

__all__ = [
    "SCHEMA_VERSION",
    "CanSendRow",
    "ConfigError",
    "LinNetworkState",
    "LoadResult",
    "MeasurementConfig",
    "TraceWindowConfig",
    "load_config",
    "save_config",
]


# --------------------------------------------------------------------- sections


@dataclass(frozen=True, slots=True)
class LinNetworkState:
    """What the user set up on a LIN network: responder and schedule."""

    responses: tuple[ResponseConfig, ...] = ()
    simulated_nodes: tuple[str, ...] = ()
    schedule: str | None = None  # schedule table selected last


@dataclass(frozen=True, slots=True)
class CanSendRow:
    """One line of the CAN Send dock (phase 5)."""

    name: str = ""  # DBC frame name, empty = raw id
    can_id: int = 0
    extended: bool = False
    fd: bool = False
    brs: bool = False
    data: bytes = b""
    cycle_ms: int = 0  # 0 = only on Send
    enabled: bool = False  # cyclic sending switched on


@dataclass(frozen=True, slots=True)
class TraceWindowConfig:
    """An extra Trace window and its filter."""

    title: str
    networks: tuple[int, ...] = ()  # empty = every network
    text: str = ""
    errors_only: bool = False


@dataclass(frozen=True, slots=True)
class MeasurementConfig:
    networks: tuple[NetworkDef, ...] = ()
    lin_state: Mapping[int, LinNetworkState] = field(default_factory=dict)  # key: NetworkDef.id
    can_send: Mapping[int, tuple[CanSendRow, ...]] = field(default_factory=dict)
    traces: tuple[TraceWindowConfig, ...] = ()
    window_state: str | None = None  # opaque: base64 of the GUI's dock layout

    def network(self, network_id: int) -> NetworkDef:
        for net in self.networks:
            if net.id == network_id:
                return net
        raise KeyError(network_id)


@dataclass(frozen=True, slots=True)
class LoadResult:
    config: MeasurementConfig
    issues: list[ConfigIssue]


# --------------------------------------------------------------------- JSON <-> objects


def to_dict(config: MeasurementConfig) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "networks": [_network_to_json(n) for n in config.networks],
        "lin_state": {
            str(nid): {
                "responses": [response_to_json(r) for r in state.responses],
                "simulated_nodes": list(state.simulated_nodes),
                "schedule": state.schedule,
            }
            for nid, state in sorted(config.lin_state.items())
        },
        "can_send": {
            str(nid): [_send_row_to_json(r) for r in rows]
            for nid, rows in sorted(config.can_send.items())
        },
        "traces": [
            {
                "title": t.title,
                "networks": list(t.networks),
                "text": t.text,
                "errors_only": t.errors_only,
            }
            for t in config.traces
        ],
        "window_state": config.window_state,
    }


def _network_to_json(net: NetworkDef) -> dict[str, Any]:
    params: dict[str, Any]
    if isinstance(net.params, LinParams):
        params = {
            "role": net.params.role.name,
            "baudrate": net.params.baudrate,
            "version": net.params.version.value,
        }
    else:
        params = {
            "bitrate": net.params.bitrate,
            "fd": net.params.fd,
            "data_bitrate": net.params.data_bitrate,
            "listen_only": net.params.listen_only,
            "sample_point": net.params.sample_point,
        }
    return {
        "id": net.id,
        "name": net.name,
        "kind": net.kind.value,
        "channel": (
            None
            if net.channel is None
            else {"backend": net.channel.backend, "channel_id": net.channel.channel_id}
        ),
        "params": params,
        "databases": list(net.databases),
        "enabled": net.enabled,
    }


def _send_row_to_json(row: CanSendRow) -> dict[str, Any]:
    return {
        "name": row.name,
        "can_id": row.can_id,
        "extended": row.extended,
        "fd": row.fd,
        "brs": row.brs,
        "data": row.data.hex(" "),
        "cycle_ms": row.cycle_ms,
        "enabled": row.enabled,
    }


def from_dict(raw: Any) -> MeasurementConfig:
    root = JsonReader(raw, "")
    version = root.get("schema_version", int, SCHEMA_VERSION)
    if version > SCHEMA_VERSION:
        raise ConfigError(
            f"schema_version: the file was saved by a newer version (schema {version}, this "
            f"app reads up to {SCHEMA_VERSION}); update the application"
        )
    if version < 2:
        return from_project(project_from_dict(raw))

    networks = tuple(
        _network(JsonReader(item, f"networks[{i}]"))
        for i, item in enumerate(root.array("networks"))
    )
    lin_state: dict[int, LinNetworkState] = {}
    for key, item in root.section("lin_state").items():
        reader = JsonReader(item, f"lin_state.{key}")
        lin_state[_network_key(key, "lin_state")] = LinNetworkState(
            responses=tuple(response_from_json(r) for r in reader.array("responses")),
            simulated_nodes=tuple(reader.strings("simulated_nodes")),
            schedule=reader.get("schedule", str, None, nullable=True),
        )
    can_send: dict[int, tuple[CanSendRow, ...]] = {}
    for key, items in root.section("can_send").items():
        if not isinstance(items, list):
            raise ConfigError(f"can_send.{key}: expected a list")
        can_send[_network_key(key, "can_send")] = tuple(
            _send_row(JsonReader(item, f"can_send.{key}[{i}]")) for i, item in enumerate(items)
        )
    traces = []
    for i, item in enumerate(root.array("traces")):
        reader = JsonReader(item, f"traces[{i}]")
        traces.append(
            TraceWindowConfig(
                title=reader.get("title", str, f"Trace {i + 2}"),
                networks=tuple(reader.ints("networks")),
                text=reader.get("text", str, ""),
                errors_only=reader.get("errors_only", bool, False),
            )
        )
    return MeasurementConfig(
        networks=networks,
        lin_state=lin_state,
        can_send=can_send,
        traces=tuple(traces),
        window_state=root.get("window_state", str, None, nullable=True),
    )


def _network_key(key: str, path: str) -> int:
    try:
        return int(key)
    except ValueError:
        raise ConfigError(f"{path}: key {key!r} is not a network id") from None


def _network(reader: JsonReader) -> NetworkDef:
    nid = reader.get("id", int, None)
    if nid is None:
        raise ConfigError(f"{reader.path}.id: missing")
    kind = reader.choice("kind", ("CAN", "LIN"), "")
    bus = BusKind(kind)
    params_reader = reader.section("params")
    params: LinParams | CanParams
    try:
        if bus is BusKind.LIN:
            defaults = LinParams()
            params = LinParams(
                role=params_reader.enum("role", Role, defaults.role),
                baudrate=params_reader.get("baudrate", int, defaults.baudrate),
                version=params_reader.version("version", defaults.version),
            )
        else:
            can_defaults = CanParams()
            sample_point = params_reader.get("sample_point", (int, float), None, nullable=True)
            params = CanParams(
                bitrate=params_reader.get("bitrate", int, can_defaults.bitrate),
                fd=params_reader.get("fd", bool, False),
                data_bitrate=params_reader.get("data_bitrate", int, None, nullable=True),
                listen_only=params_reader.get("listen_only", bool, False),
                sample_point=None if sample_point is None else float(sample_point),
            )
    except ValueError as exc:
        if isinstance(exc, ConfigError):
            raise
        raise ConfigError(f"{params_reader.path}: {exc}") from None
    channel_reader = reader.section("channel")
    channel = None
    if channel_reader.present:
        channel = ChannelRef(
            backend=channel_reader.get("backend", str, ""),
            channel_id=channel_reader.get("channel_id", str, ""),
        )
    return NetworkDef(
        id=nid,
        name=reader.get("name", str, ""),
        kind=bus,
        channel=channel,
        params=params,
        databases=tuple(reader.strings("databases")),
        enabled=reader.get("enabled", bool, True),
    )


def _send_row(reader: JsonReader) -> CanSendRow:
    extended = reader.get("extended", bool, False)
    fd = reader.get("fd", bool, False)
    can_id = reader.get("can_id", int, 0)
    if not 0 <= can_id <= (MAX_CAN_EXT_ID if extended else 0x7FF):
        raise ConfigError(f"{reader.path}.can_id: out of range: {can_id:#x}")
    text = reader.get("data", str, "")
    try:
        data = bytes.fromhex(text)
    except ValueError:
        raise ConfigError(f"{reader.path}.data: not hex bytes: {text!r}") from None
    if reader.get("brs", bool, False) and not fd:
        raise ConfigError(f"{reader.path}.brs: bit rate switch needs a CAN FD frame")
    if (fd and len(data) not in CAN_FD_LENGTHS) or (not fd and len(data) > 8):
        raise ConfigError(f"{reader.path}.data: {len(data)} bytes is not a valid length")
    cycle = reader.get("cycle_ms", int, 0)
    if not 0 <= cycle <= 10_000:
        raise ConfigError(f"{reader.path}.cycle_ms: must be 0..10000, got {cycle}")
    return CanSendRow(
        name=reader.get("name", str, ""),
        can_id=can_id,
        extended=extended,
        fd=fd,
        brs=reader.get("brs", bool, False),
        data=data,
        cycle_ms=cycle,
        enabled=reader.get("enabled", bool, False),
    )


def from_project(project: ProjectConfig) -> MeasurementConfig:
    """A v1 project (one LIN bus) as a configuration with network ``LIN1``."""
    net = NetworkDef(
        id=1,
        name="LIN1",
        kind=BusKind.LIN,
        channel=ChannelRef(project.backend, project.channel) if project.channel else None,
        params=LinParams(project.role, project.baudrate, project.version),
        databases=(project.ldf_path,) if project.ldf_path else (),
    )
    state = LinNetworkState(
        responses=project.responses,
        simulated_nodes=project.simulated_nodes,
        schedule=project.schedule,
    )
    return MeasurementConfig(
        networks=(net,), lin_state={1: state}, window_state=project.window_state
    )


# --------------------------------------------------------------------- files


def save_config(path: str | Path, config: MeasurementConfig) -> None:
    """Write ``config`` atomically. Database paths inside the file's folder are stored
    relative to it, so the folder can be moved or shared (CFG-03)."""
    path = Path(path)
    folder = path.resolve().parent
    config = replace(
        config,
        networks=tuple(
            replace(n, databases=tuple(_relative(p, folder) for p in n.databases))
            for n in config.networks
        ),
    )
    text = json.dumps(to_dict(config), indent=2, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def load_config(path: str | Path) -> LoadResult:
    """Read a configuration; relative database paths become absolute."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror or exc}") from None
    except UnicodeDecodeError:
        raise ConfigError(f"{path} is not UTF-8 text") from None
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path} is not valid JSON (line {exc.lineno}): {exc.msg}") from None
    config = from_dict(raw)
    folder = path.resolve().parent
    config = replace(
        config,
        networks=tuple(
            replace(n, databases=tuple(_absolute(p, folder) for p in n.databases))
            for n in config.networks
        ),
    )
    return LoadResult(config, validate_networks(config.networks))


def _relative(path: str, folder: Path) -> str:
    p = Path(path)
    if not p.is_absolute():
        return path
    try:
        return str(PurePosixPath(p.resolve().relative_to(folder)))
    except ValueError:
        return path


def _absolute(path: str, folder: Path) -> str:
    p = Path(path)
    return path if p.is_absolute() else str(folder / p)
