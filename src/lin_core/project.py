"""Project file: everything needed to get back to the same setup (LOG-05).

Plain JSON with a ``schema_version``. Reading is forgiving, so files written by
an older version or edited by hand keep working: missing fields take their
defaults and unknown fields are ignored. A file from a *newer* version, or a
value that cannot be understood, is an error that names the field.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any

from lin_core.responder import ResponseState, SlaveResponder
from lin_core.trace_store import TraceFilter
from lin_core.types import (
    BusConfig,
    ChecksumModel,
    Direction,
    EventKind,
    Fault,
    LinVersion,
    Role,
)

SCHEMA_VERSION = 1


class ProjectError(ValueError):
    """The project file cannot be read; the message names the problem and the field."""


# --------------------------------------------------------------------- sections


@dataclass(frozen=True, slots=True)
class ResponseConfig:
    frame_id: int
    data: bytes
    checksum: ChecksumModel | None = None
    enabled: bool = True
    fault: Fault | None = None

    @classmethod
    def from_state(cls, state: ResponseState) -> ResponseConfig:
        return cls(state.frame_id, state.data, state.checksum, state.enabled, state.fault)


@dataclass(frozen=True, slots=True)
class FilterConfig:
    frame_ids: tuple[int, ...] = ()
    kinds: tuple[EventKind, ...] = ()
    direction: Direction | None = None
    errors_only: bool = False
    text: str = ""  # free-text search, applied by the GUI (needs frame/signal names)

    def to_trace_filter(self) -> TraceFilter:
        return TraceFilter(
            frame_ids=frozenset(self.frame_ids),
            kinds=frozenset(self.kinds),
            direction=self.direction,
            errors_only=self.errors_only,
        )


@dataclass(frozen=True, slots=True)
class LogConfig:
    enabled: bool = False
    format: str = "asc"  # "asc" or "csv"
    directory: str = ""
    split_mb: int = 0  # 0 = never split


@dataclass(frozen=True, slots=True)
class ProjectConfig:
    backend: str = "simulated"
    channel: str = ""
    role: Role = Role.MASTER
    baudrate: int = 19200
    version: LinVersion = LinVersion.V2_1
    ldf_path: str | None = None  # relative to the project file when possible
    simulated_nodes: tuple[str, ...] = ()
    schedule: str | None = None  # schedule table selected last
    responses: tuple[ResponseConfig, ...] = ()
    filter: FilterConfig = field(default_factory=FilterConfig)
    log: LogConfig = field(default_factory=LogConfig)
    window_state: str | None = None  # opaque: base64 of the GUI's dock layout

    def bus_config(self) -> BusConfig:
        return BusConfig(
            channel=self.channel, role=self.role, baudrate=self.baudrate, version=self.version
        )

    def resolve_ldf_path(self, project_file: str | Path) -> Path | None:
        if not self.ldf_path:
            return None
        path = Path(self.ldf_path)
        return path if path.is_absolute() else Path(project_file).resolve().parent / path


# --------------------------------------------------------------------- responder glue


def responses_from_responder(responder: SlaveResponder) -> tuple[ResponseConfig, ...]:
    return tuple(ResponseConfig.from_state(s) for s in responder.states())


def apply_to_responder(project: ProjectConfig, responder: SlaveResponder) -> None:
    """Load simulated nodes and responses from the project into ``responder``."""
    if project.simulated_nodes:
        responder.simulate_nodes(project.simulated_nodes)
    for r in project.responses:
        responder.set_raw(r.frame_id, r.data, r.checksum)
        responder.inject_fault(r.frame_id, r.fault)
        responder.enable(r.frame_id, r.enabled)


# --------------------------------------------------------------------- JSON <-> objects


def to_dict(project: ProjectConfig) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "backend": project.backend,
        "channel": project.channel,
        "role": project.role.name,
        "baudrate": project.baudrate,
        "version": project.version.value,
        "ldf_path": project.ldf_path,
        "simulated_nodes": list(project.simulated_nodes),
        "schedule": project.schedule,
        "responses": [
            {
                "frame_id": r.frame_id,
                "data": r.data.hex(" "),
                "checksum": r.checksum.name if r.checksum else None,
                "enabled": r.enabled,
                "fault": r.fault.name if r.fault else None,
            }
            for r in project.responses
        ],
        "filter": {
            "frame_ids": list(project.filter.frame_ids),
            "kinds": [k.name for k in project.filter.kinds],
            "direction": project.filter.direction.name if project.filter.direction else None,
            "errors_only": project.filter.errors_only,
            "text": project.filter.text,
        },
        "log": {
            "enabled": project.log.enabled,
            "format": project.log.format,
            "directory": project.log.directory,
            "split_mb": project.log.split_mb,
        },
        "window_state": project.window_state,
    }


def from_dict(raw: Any) -> ProjectConfig:
    root = _Reader(raw, "")
    version = root.get("schema_version", int, SCHEMA_VERSION)
    if version > SCHEMA_VERSION:
        raise ProjectError(
            f"project was saved by a newer version (schema {version}, this app reads "
            f"up to {SCHEMA_VERSION}); update the application"
        )
    if version < 1:
        raise ProjectError(f"schema_version must be 1 or more, got {version}")
    defaults = ProjectConfig()

    responses = tuple(_response(item) for item in root.array("responses"))
    seen: set[int] = set()
    for r in responses:
        if r.frame_id in seen:
            raise ProjectError(f"responses: frame id 0x{r.frame_id:02X} appears twice")
        seen.add(r.frame_id)

    flt = root.section("filter")
    log = root.section("log")
    baudrate = root.get("baudrate", int, defaults.baudrate)
    if not 1000 <= baudrate <= 20000:
        raise ProjectError(f"baudrate: must be 1000..20000, got {baudrate}")
    return ProjectConfig(
        backend=root.get("backend", str, defaults.backend),
        channel=root.get("channel", str, defaults.channel),
        role=root.enum("role", Role, defaults.role),
        baudrate=baudrate,
        version=root.version("version", defaults.version),
        ldf_path=root.get("ldf_path", str, None, nullable=True),
        simulated_nodes=tuple(root.strings("simulated_nodes")),
        schedule=root.get("schedule", str, None, nullable=True),
        responses=responses,
        filter=FilterConfig(
            frame_ids=tuple(flt.frame_ids("frame_ids")),
            kinds=tuple(flt.enums("kinds", EventKind)),
            direction=flt.opt_enum("direction", Direction),
            errors_only=flt.get("errors_only", bool, False),
            text=flt.get("text", str, ""),
        ),
        log=LogConfig(
            enabled=log.get("enabled", bool, False),
            format=log.choice("format", ("asc", "csv"), "asc"),
            directory=log.get("directory", str, ""),
            split_mb=log.get("split_mb", int, 0),
        ),
        window_state=root.get("window_state", str, None, nullable=True),
    )


def _response(item: Any) -> ResponseConfig:
    reader = _Reader(item, "responses[]")
    frame_id = reader.get("frame_id", int, None)
    if frame_id is None or not 0 <= frame_id <= 0x3F:
        raise ProjectError(f"responses[].frame_id: must be 0..63, got {frame_id!r}")
    text = reader.get("data", str, "")
    try:
        data = bytes.fromhex(text)
    except ValueError:
        raise ProjectError(f"responses[].data: not hex bytes: {text!r}") from None
    if not 1 <= len(data) <= 8:
        raise ProjectError(f"responses[].data: needs 1..8 bytes, got {len(data)}")
    return ResponseConfig(
        frame_id=frame_id,
        data=data,
        checksum=reader.opt_enum("checksum", ChecksumModel),
        enabled=reader.get("enabled", bool, True),
        fault=reader.opt_enum("fault", Fault),
    )


class _Reader:
    """Typed access to a JSON object that reports errors with the field path."""

    def __init__(self, raw: Any, path: str) -> None:
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise ProjectError(f"{path or 'project'}: expected an object")
        self._raw: dict[str, Any] = raw
        self._path = path

    def _name(self, key: str) -> str:
        return f"{self._path}.{key}" if self._path else key

    def get(self, key: str, kind: type, default: Any, nullable: bool = False) -> Any:
        if key not in self._raw:
            return default
        value = self._raw[key]
        if value is None and nullable:
            return None
        # bool is an int in Python; do not accept true/false for numbers or the reverse.
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            raise ProjectError(f"{self._name(key)}: expected {kind.__name__}, got {value!r}")
        return value

    def section(self, key: str) -> _Reader:
        return _Reader(self._raw.get(key), self._name(key))

    def array(self, key: str) -> list[Any]:
        value = self._raw.get(key, [])
        if not isinstance(value, list):
            raise ProjectError(f"{self._name(key)}: expected a list")
        return value

    def strings(self, key: str) -> list[str]:
        items = self.array(key)
        if not all(isinstance(i, str) for i in items):
            raise ProjectError(f"{self._name(key)}: expected a list of strings")
        return items

    def frame_ids(self, key: str) -> list[int]:
        items = self.array(key)
        for i in items:
            if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i <= 0x3F:
                raise ProjectError(f"{self._name(key)}: frame ids must be 0..63, got {i!r}")
        return items

    def enum[E: Enum](self, key: str, enum: type[E], default: E) -> E:
        if key not in self._raw:
            return default
        return _enum_member(self._name(key), enum, self._raw[key])

    def opt_enum[E: Enum](self, key: str, enum: type[E]) -> E | None:
        value = self._raw.get(key)
        if value is None:
            return None
        return _enum_member(self._name(key), enum, value)

    def enums[E: Enum](self, key: str, enum: type[E]) -> list[E]:
        return [_enum_member(self._name(key), enum, v) for v in self.array(key)]

    def choice(self, key: str, choices: tuple[str, ...], default: str) -> str:
        value = self.get(key, str, default)
        if value not in choices:
            raise ProjectError(f"{self._name(key)}: must be one of {', '.join(choices)}")
        return str(value)

    def version(self, key: str, default: LinVersion) -> LinVersion:
        if key not in self._raw:
            return default
        try:
            return LinVersion.parse(str(self._raw[key]))
        except ValueError as exc:
            raise ProjectError(f"{self._name(key)}: {exc}") from None


def _enum_member[E: Enum](path: str, enum: type[E], value: Any) -> E:
    if isinstance(value, str) and value in enum.__members__:
        return enum[value]
    choices = ", ".join(enum.__members__)
    raise ProjectError(f"{path}: {value!r} is not one of {choices}")


# --------------------------------------------------------------------- files


def save_project(path: str | Path, project: ProjectConfig) -> None:
    """Write ``project`` to ``path`` atomically. An absolute LDF path inside the
    project folder is stored relative, so the folder can be moved or shared."""
    path = Path(path)
    project = _with_relative_ldf(project, path)
    text = json.dumps(to_dict(project), indent=2, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def load_project(path: str | Path) -> ProjectConfig:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProjectError(f"cannot read {path}: {exc.strerror or exc}") from None
    except UnicodeDecodeError:
        raise ProjectError(f"{path} is not UTF-8 text") from None
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProjectError(f"{path} is not valid JSON (line {exc.lineno}): {exc.msg}") from None
    return from_dict(raw)


def _with_relative_ldf(project: ProjectConfig, project_file: Path) -> ProjectConfig:
    if not project.ldf_path:
        return project
    ldf = Path(project.ldf_path)
    if not ldf.is_absolute():
        return project
    try:
        relative = ldf.resolve().relative_to(project_file.resolve().parent)
    except ValueError:
        return project
    return ProjectConfig(**{**_fields(project), "ldf_path": str(PurePosixPath(relative))})


def _fields(project: ProjectConfig) -> dict[str, Any]:
    return {name: getattr(project, name) for name in ProjectConfig.__dataclass_fields__}
