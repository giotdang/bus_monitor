"""Build an :class:`LdfModel` from an LDF file using ``ldfparser``.

Loading never raises for a bad file: problems come back as :class:`LdfIssue`
entries. A syntax error stops the load (``model`` is None) and carries the line
and column reported by the parser; semantic problems found afterwards are
warnings and the model is still returned.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import ldfparser

from lin_core.ldf.model import (
    Encoding,
    FrameDef,
    FrameKind,
    IssueSeverity,
    LdfIssue,
    LdfModel,
    LogicalValue,
    MasterDef,
    PhysicalRange,
    ScheduleDef,
    SignalDef,
    SignalPlacement,
    SlaveDef,
    Slot,
)
from lin_core.types import LinVersion

MASTER_REQUEST_ID = 0x3C
SLAVE_RESPONSE_ID = 0x3D


@dataclass(frozen=True)
class LdfLoadResult:
    model: LdfModel | None
    issues: tuple[LdfIssue, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return self.model is not None

    @property
    def errors(self) -> tuple[LdfIssue, ...]:
        return tuple(i for i in self.issues if i.severity is IssueSeverity.ERROR)

    @property
    def warnings(self) -> tuple[LdfIssue, ...]:
        return tuple(i for i in self.issues if i.severity is IssueSeverity.WARNING)


def load_ldf(path: str | Path, encoding: str | None = None) -> LdfLoadResult:
    """Parse ``path`` and convert it. Never raises for content problems."""
    path = Path(path)
    if not path.is_file():
        return _fail(f"file not found: {path}")
    try:
        raw = ldfparser.parse_ldf(str(path), encoding=encoding)
    except UnicodeDecodeError as exc:
        return _fail(f"cannot decode file ({exc.reason}); try another encoding")
    except Exception as exc:  # lark syntax errors and ldfparser semantic errors
        line = getattr(exc, "line", None)
        column = getattr(exc, "column", None)
        message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return _fail(message, line if isinstance(line, int) else None, column)

    issues: list[LdfIssue] = []
    try:
        model = _convert(raw, issues)
    except Exception as exc:  # unexpected structure from the parser
        return _fail(f"unsupported LDF content: {type(exc).__name__}: {exc}")
    issues.extend(_validate(model))
    return LdfLoadResult(model=model, issues=tuple(issues))


def _fail(message: str, line: int | None = None, column: Any = None) -> LdfLoadResult:
    col = column if isinstance(column, int) else None
    return LdfLoadResult(None, (LdfIssue(IssueSeverity.ERROR, message, line, col),))


def _warn(issues: list[LdfIssue], message: str) -> None:
    issues.append(LdfIssue(IssueSeverity.WARNING, message))


# --------------------------------------------------------------------- conversion


def _convert(raw: Any, issues: list[LdfIssue]) -> LdfModel:
    version = LinVersion.parse(str(raw.get_protocol_version()))
    encodings = {enc.name: _convert_encoding(enc) for enc in raw.get_signal_encoding_types()}
    signals: dict[str, SignalDef] = {}
    for sig in [*raw.get_signals(), *raw.get_diagnostic_signals()]:
        signals[sig.name] = _convert_signal(sig, encodings)

    frames: dict[int, FrameDef] = {}
    for frame in raw.get_unconditional_frames():
        frames[frame.frame_id] = _convert_frame(frame, signals, FrameKind.UNCONDITIONAL)
    master_name = raw.get_master().name
    for frame in raw.get_diagnostic_frames():
        publisher = master_name if frame.frame_id == MASTER_REQUEST_ID else None
        frames[frame.frame_id] = _convert_frame(
            frame, signals, FrameKind.DIAGNOSTIC, publisher=publisher
        )

    skipped = len(list(raw.get_event_triggered_frames())) + len(list(raw.get_sporadic_frames()))
    if skipped:
        _warn(issues, f"{skipped} event-triggered/sporadic frame(s) ignored (not yet supported)")

    schedules = {
        table.name: _convert_schedule(table, issues) for table in raw.get_schedule_tables()
    }

    master = raw.get_master()
    return LdfModel(
        version=version,
        baudrate=int(raw.get_baudrate()),
        master=MasterDef(
            name=master.name,
            timebase_ms=_ms(master.timebase),
            jitter_ms=_ms(master.jitter),
        ),
        slaves=tuple(_convert_slave(slave) for slave in raw.get_slaves()),
        signals=signals,
        frames=frames,
        schedules=schedules,
        channel=raw.get_channel() or None,
    )


def _ms(seconds: Any) -> float:
    return round(float(seconds) * 1000.0, 6)


def _convert_encoding(enc: Any) -> Encoding:
    physical: list[PhysicalRange] = []
    logical: list[LogicalValue] = []
    for conv in enc.get_converters():
        if isinstance(conv, ldfparser.PhysicalValue):
            physical.append(
                PhysicalRange(
                    raw_min=int(conv.phy_min),
                    raw_max=int(conv.phy_max),
                    scale=float(conv.scale),
                    offset=float(conv.offset),
                    unit=conv.unit or "",
                )
            )
        elif isinstance(conv, ldfparser.LogicalValue):
            logical.append(LogicalValue(raw=int(conv.phy_value), text=str(conv.info or "")))
    return Encoding(name=enc.name, physical=tuple(physical), logical=tuple(logical))


def _convert_signal(sig: Any, encodings: dict[str, Encoding]) -> SignalDef:
    init = sig.init_value
    init_value: int | tuple[int, ...] = (
        tuple(int(b) for b in init) if isinstance(init, list | tuple) else int(init)
    )
    publisher = getattr(sig, "publisher", None)
    subscribers = getattr(sig, "subscribers", None) or []
    encoding_type = getattr(sig, "encoding_type", None)
    return SignalDef(
        name=sig.name,
        width=int(sig.width),
        init=init_value,
        publisher=publisher.name if publisher is not None else "",
        subscribers=tuple(node.name for node in subscribers),
        encoding=encodings.get(encoding_type.name) if encoding_type is not None else None,
    )


def _convert_frame(
    frame: Any,
    signals: dict[str, SignalDef],
    kind: FrameKind,
    publisher: str | None = None,
) -> FrameDef:
    if kind is FrameKind.UNCONDITIONAL:
        publisher = frame.publisher.name if frame.publisher is not None else None
    placements = tuple(
        SignalPlacement(offset=int(offset), signal=signals[sig.name])
        for offset, sig in frame.signal_map
    )
    return FrameDef(
        id=int(frame.frame_id),
        name=frame.name,
        length=int(frame.length),
        publisher=publisher,
        signals=placements,
        kind=kind,
    )


def _convert_slave(slave: Any) -> SlaveDef:
    protocol = getattr(slave, "lin_protocol", None)
    response_error = getattr(slave, "response_error", None)
    nad = getattr(slave, "configured_nad", None)
    return SlaveDef(
        name=slave.name,
        protocol=LinVersion.parse(str(protocol)) if protocol is not None else None,
        configured_nad=int(nad) if nad is not None else None,
        response_error=response_error.name if response_error is not None else None,
    )


def _convert_schedule(table: Any, issues: list[LdfIssue]) -> ScheduleDef:
    slots: list[Slot] = []
    for entry in table.schedule:
        delay = _ms(entry.delay)
        frame = getattr(entry, "frame", None)
        if isinstance(entry, ldfparser.schedule.LinFrameEntry) and frame is not None:
            frame_id = getattr(frame, "frame_id", None)
            if frame_id is None:
                _warn(issues, f"schedule {table.name}: slot {frame.name} skipped (no frame id)")
                continue
            slots.append(Slot(frame_id=int(frame_id), delay_ms=delay, label=frame.name))
        elif isinstance(entry, ldfparser.schedule.SlaveResponseEntry):
            slots.append(Slot(frame_id=SLAVE_RESPONSE_ID, delay_ms=delay, label="SlaveResp"))
        else:
            # MasterReq and node-configuration commands (AssignNad, ...) all use 0x3C.
            label = type(entry).__name__.removesuffix("Entry")
            if label == "MasterRequest":
                label = "MasterReq"
            slots.append(Slot(frame_id=MASTER_REQUEST_ID, delay_ms=delay, label=label))
    return ScheduleDef(name=table.name, slots=tuple(slots))


# --------------------------------------------------------------------- validation


def _validate(model: LdfModel) -> Iterable[LdfIssue]:
    # Signal layout (overlap, overflow) is already rejected by ldfparser.
    issues: list[LdfIssue] = []
    timebase = model.master.timebase_ms
    for table in model.schedules.values():
        if not table.slots:
            _warn(issues, f"schedule {table.name} is empty")
        for slot in table.slots:
            if slot.frame_id not in model.frames:
                _warn(issues, f"schedule {table.name}: frame 0x{slot.frame_id:02X} not defined")
            if timebase > 0 and not _is_multiple(slot.delay_ms, timebase):
                _warn(
                    issues,
                    f"schedule {table.name}: delay {slot.delay_ms} ms of {slot.label} "
                    f"is not a multiple of the {timebase} ms timebase",
                )
    return issues


def _is_multiple(value: float, base: float) -> bool:
    ratio = value / base
    return abs(ratio - round(ratio)) < 1e-6
