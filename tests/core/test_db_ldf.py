"""Phase 2, task 2.1: the SignalDatabase protocol and the LDF database."""

from pathlib import Path

import pytest

from bm_core.codec import decode, encode
from bm_core.db import DatabaseLoadError, FrameKey, LdfDatabase, SignalDatabase, key_of
from bm_core.trace_store import TraceStore
from bm_core.types import CanEvent, CanEventKind, EventKind, LinEvent

from ..conftest import SAMPLES

SAMPLE = SAMPLES / "demo_lin22.ldf"


@pytest.fixture
def db() -> LdfDatabase:
    return LdfDatabase.load(str(SAMPLE))


def test_ldf_frame_info(db: LdfDatabase) -> None:
    model = db.model()
    frame = model.frames[0x30]
    info = db.frame(FrameKey(0x30))
    assert info is not None
    assert info.name == frame.name
    assert info.length == frame.length
    assert "Light_Lux" in info.signals
    assert info.source == str(SAMPLE)
    assert not info.fd
    assert isinstance(db, SignalDatabase)


def test_ldf_decode_matches_codec(db: LdfDatabase) -> None:
    data = bytes([5, 0, 0])
    assert db.decode(FrameKey(0x30), data) == decode(db.model().frames[0x30], data)


def test_ldf_unknown_or_extended_key(db: LdfDatabase) -> None:
    assert db.frame(FrameKey(0x3F)) is None
    assert db.frame(FrameKey(0x30, True)) is None
    assert db.decode(FrameKey(0x3F), bytes(8)) == []
    assert db.issues == ()


def test_key_of_event_and_row() -> None:
    lin = LinEvent(1, EventKind.FRAME, 0x21, data=b"\x01")
    can = CanEvent(2, CanEventKind.FRAME, can_id=0x18DAF110, extended=True, data=b"\x01")
    assert key_of(lin) == FrameKey(0x21)
    assert key_of(can) == FrameKey(0x18DAF110, True)
    store = TraceStore(8)
    store.extend([lin, can])
    assert key_of(store.row(0)) == FrameKey(0x21)
    assert key_of(store.row(1)) == FrameKey(0x18DAF110, True)
    assert key_of(LinEvent(3, EventKind.SYNC_ERROR)) is None


def test_ldf_load_error_names_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.ldf"
    bad.write_text("this is not an LDF", encoding="utf-8")
    with pytest.raises(DatabaseLoadError) as info:
        LdfDatabase.load(str(bad))
    assert info.value.issue.source == str(bad)
    assert "bad.ldf" in str(info.value.issue)


def test_encode_lin_frame_updates_one_signal(db: LdfDatabase) -> None:
    frame = db.model().frames[0x30]
    base = db.encode(FrameKey(0x30), {})
    assert len(base) == frame.length
    name = frame.signals[0].signal.name
    data = db.encode(FrameKey(0x30), {name: 7}, base=base)
    assert data == encode(frame, {name: 7}, base)


def test_encode_unknown_lin_frame_raises(db: LdfDatabase) -> None:
    with pytest.raises(KeyError):
        db.encode(FrameKey(0x3E), {})
