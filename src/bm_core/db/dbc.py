"""A DBC file as a :class:`SignalDatabase`, read with cantools.

This is the only module of ``bm_core`` that imports cantools (import-linter).
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from typing import Any

import cantools
from cantools.database.can import Database, Message

from bm_core.codec import DecodedSignal, Value
from bm_core.db.base import (
    DatabaseIssue,
    DatabaseLoadError,
    FrameInfo,
    FrameKey,
    IssueLevel,
    format_key,
)
from bm_core.network import BusKind

_LINE = re.compile(r"\bline (\d+)")


class DbcDatabase:
    kind = BusKind.CAN

    def __init__(self, database: Database, source: str) -> None:
        self.source = source
        self.issues: tuple[DatabaseIssue, ...] = ()
        self._messages: dict[FrameKey, Message] = {}
        self._mux_only: dict[FrameKey, Message] = {}  # decodes an unknown multiplexer value
        self._info: dict[FrameKey, FrameInfo] = {}
        for msg in database.messages:
            key = FrameKey(msg.frame_id, bool(msg.is_extended_frame))
            self._messages[key] = msg
            self._info[key] = FrameInfo(
                key=key,
                name=msg.name,
                length=msg.length,
                sender=msg.senders[0] if msg.senders else "",
                signals=tuple(s.name for s in msg.signals),
                fd=bool(msg.is_fd),
                source=source,
            )
            muxes = [s for s in msg.signals if s.is_multiplexer and s.multiplexer_ids is None]
            if muxes:
                self._mux_only[key] = Message(
                    frame_id=msg.frame_id,
                    name=msg.name,
                    length=msg.length,
                    signals=muxes,
                    is_extended_frame=msg.is_extended_frame,
                    strict=False,
                )

    @classmethod
    def load(cls, path: str) -> DbcDatabase:
        try:
            database = cantools.database.load_file(path, database_format="dbc", strict=False)
        except Exception as exc:  # cantools parse errors, OSError, decode errors
            raise DatabaseLoadError(_issue(path, exc)) from exc
        assert isinstance(database, Database)
        return cls(database, path)

    @classmethod
    def from_string(cls, text: str, source: str = "<string>") -> DbcDatabase:
        try:
            database = cantools.database.load_string(text, database_format="dbc", strict=False)
        except Exception as exc:
            raise DatabaseLoadError(_issue(source, exc)) from exc
        assert isinstance(database, Database)
        return cls(database, source)

    def frame(self, key: FrameKey) -> FrameInfo | None:
        return self._info.get(key)

    def frames(self) -> Iterable[FrameInfo]:
        return self._info.values()

    def decode(self, key: FrameKey, data: bytes) -> list[DecodedSignal]:
        msg = self._messages.get(key)
        if msg is None:
            return []
        try:
            return _decode(msg, data)
        except Exception:
            pass
        mux = self._mux_only.get(key)  # e.g. a multiplexer value the DBC does not define
        if mux is not None:
            try:
                return _decode(mux, data)
            except Exception:
                pass
        return []  # an odd frame on the bus must not break the display

    def encode(
        self, key: FrameKey, values: Mapping[str, Value], base: bytes | None = None
    ) -> bytes:
        """Payload of the frame with ``values`` applied; see ``SignalDatabase.encode``.

        Signals left out keep what ``base`` holds (zeros when ``base`` is None). For a
        multiplexed frame only the signals of the multiplexer value in ``base`` can be set.
        """
        msg = self._messages.get(key)
        if msg is None:
            raise KeyError(f"no frame {format_key(key)} in {self.source}")
        payload = bytes(msg.length) if base is None else bytes(base).ljust(msg.length, b"\x00")
        current = msg.decode(
            payload[: msg.length],
            decode_choices=False,
            scaling=True,
            allow_truncated=True,
            allow_excess=True,
        )
        assert isinstance(current, dict)
        unknown = [name for name in values if name not in current]
        if unknown:
            raise KeyError(f"frame {msg.name} has no signal(s): {', '.join(sorted(unknown))}")
        merged: dict[str, Any] = {**current, **values}
        try:
            return _merge_untouched(msg, merged, payload[: msg.length])
        except Exception as exc:  # cantools: out of range, wrong type, bad multiplexer
            raise ValueError(f"{msg.name}: {exc}") from exc


def _merge_untouched(msg: Message, values: dict[str, Any], base: bytes) -> bytes:
    """Encode ``values``; bits no signal of the frame covers keep what ``base`` holds.

    cantools either zeroes (padding False) or sets (padding True) the bits between
    signals; the difference of the two is exactly that gap, so the user's own filler
    bytes survive a signal edit.
    """
    options: dict[str, Any] = {"scaling": True, "strict": True}
    zeros = bytes(msg.encode(values, padding=False, **options))
    ones = bytes(msg.encode(values, padding=True, **options))
    gap = bytes(a ^ b for a, b in zip(zeros, ones, strict=True))  # 1 where no signal sits
    return bytes(d | (f & g) for d, f, g in zip(zeros, base, gap, strict=True))


def _decode(msg: Message, data: bytes) -> list[DecodedSignal]:
    options: dict[str, Any] = {"allow_truncated": True, "allow_excess": True}
    physical = msg.decode(data, decode_choices=False, scaling=True, **options)
    raw = msg.decode(data, decode_choices=False, scaling=False, **options)
    assert isinstance(physical, dict)
    assert isinstance(raw, dict)
    out: list[DecodedSignal] = []
    for signal in msg.signals:
        if signal.name not in physical:
            continue
        raw_number = _number(raw[signal.name])
        raw_value = int(raw_number) if math.isfinite(raw_number) else 0
        logical = None
        if signal.choices and raw_value in signal.choices:
            logical = str(signal.choices[raw_value])
        out.append(
            DecodedSignal(
                name=signal.name,
                raw=raw_value,
                physical=_number(physical[signal.name]),
                unit=signal.unit or "",
                logical=logical,
            )
        )
    return out


def _number(value: object) -> float:
    """cantools gives int or float here (choices are not decoded)."""
    if not isinstance(value, int | float):
        raise TypeError(f"unexpected decoded value {value!r}")
    return value


def _issue(source: str, exc: Exception) -> DatabaseIssue:
    message = str(exc) or type(exc).__name__
    if isinstance(exc, OSError) and exc.strerror:
        message = exc.strerror
    match = _LINE.search(message)
    return DatabaseIssue(
        source, IssueLevel.ERROR, message.splitlines()[0], int(match.group(1)) if match else None
    )
