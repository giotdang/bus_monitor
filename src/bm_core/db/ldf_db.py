"""An LDF file as a :class:`SignalDatabase` (wraps :class:`LdfModel` and the codec)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from bm_core.codec import DecodedSignal, Value, decode, encode
from bm_core.db.base import (
    DatabaseIssue,
    DatabaseLoadError,
    FrameInfo,
    FrameKey,
    IssueLevel,
    format_key,
)
from bm_core.ldf.loader import load_ldf
from bm_core.ldf.model import LdfModel
from bm_core.network import BusKind


class LdfDatabase:
    kind = BusKind.LIN

    def __init__(self, model: LdfModel, source: str) -> None:
        self.source = source
        self.issues: tuple[DatabaseIssue, ...] = ()
        self._model = model
        self._info = {
            FrameKey(fid): FrameInfo(
                key=FrameKey(fid),
                name=frame.name,
                length=frame.length,
                sender=frame.publisher or "",
                signals=tuple(p.signal.name for p in frame.signals),
                fd=False,
                source=source,
            )
            for fid, frame in model.frames.items()
        }

    @classmethod
    def load(cls, path: str) -> LdfDatabase:
        result = load_ldf(path)
        if result.model is None:
            first = result.errors[0] if result.errors else None
            raise DatabaseLoadError(
                DatabaseIssue(
                    path,
                    IssueLevel.ERROR,
                    first.message if first else "cannot load LDF",
                    first.line if first else None,
                )
            )
        return cls(result.model, path)

    def model(self) -> LdfModel:
        return self._model

    def frame(self, key: FrameKey) -> FrameInfo | None:
        return self._info.get(key)

    def decode(self, key: FrameKey, data: bytes) -> list[DecodedSignal]:
        if key.extended or key.frame_id not in self._model.frames:
            return []
        return decode(self._model.frames[key.frame_id], data)

    def encode(
        self, key: FrameKey, values: Mapping[str, Value], base: bytes | None = None
    ) -> bytes:
        """Payload of the frame with ``values`` applied; see ``SignalDatabase.encode``."""
        if key.extended or key.frame_id not in self._model.frames:
            raise KeyError(f"no LIN frame {format_key(key)} in {self.source}")
        return encode(self._model.frames[key.frame_id], values, base)

    def frames(self) -> Iterable[FrameInfo]:
        return self._info.values()
