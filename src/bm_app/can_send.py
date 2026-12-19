"""The CAN Send rows of one network (CTX-01…08): send once, or on a cycle.

A :class:`CanSendTable` holds the rows the user set up for one CAN network and
keeps them in step with that network's :class:`~bm_core.can.CyclicSender`. It has
no Qt: the dock is a thin view on it, and everything here is testable on a
virtual CAN channel.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass, field

from bm_app.measurement import NetworkRuntime, NetworkState
from bm_core.bus import BusError
from bm_core.can import CanTx, CyclicSender, SendRejected
from bm_core.can.cyclic import MAX_PERIOD_MS, MIN_PERIOD_MS
from bm_core.codec import DecodedSignal, Value
from bm_core.config import CanSendRow
from bm_core.db import FrameInfo, FrameKey
from bm_core.db.merge import MergedDatabase


class SendRowError(ValueError):
    """The row cannot be used as it stands; the message is shown on the dock."""


@dataclass(slots=True)
class _RowState:
    row: CanSendRow
    handle: int | None = None  # cyclic handle while bound to a runtime
    error: str = field(default="")  # last send error, shown by the dock


def _tx_of(row: CanSendRow) -> CanTx:
    try:
        return CanTx(
            can_id=row.can_id,
            data=row.data,
            extended=row.extended,
            fd=row.fd,
            brs=row.brs,
        )
    except ValueError as exc:
        raise SendRowError(str(exc)) from None


def _check_cycle(row: CanSendRow) -> None:
    if row.cycle_ms and not MIN_PERIOD_MS <= row.cycle_ms <= MAX_PERIOD_MS:
        raise SendRowError(
            f"cycle must be 0 (manual) or {MIN_PERIOD_MS}..{MAX_PERIOD_MS} ms, got {row.cycle_ms}"
        )


class CanSendTable:
    def __init__(self, rows: Iterable[CanSendRow] = ()) -> None:
        self._states: list[_RowState] = []
        for row in rows:
            _tx_of(row)
            _check_cycle(row)
            self._states.append(_RowState(_normalised(row)))
        self._runtime: NetworkRuntime | None = None

    # ------------------------------------------------------------ rows

    @property
    def rows(self) -> tuple[CanSendRow, ...]:
        return tuple(state.row for state in self._states)

    def config_rows(self) -> tuple[CanSendRow, ...]:
        """What goes into ``MeasurementConfig.can_send`` for this network (CTX-08)."""
        return self.rows

    def errors(self) -> dict[int, str]:
        return {i: s.error for i, s in enumerate(self._states) if s.error}

    def add(self, row: CanSendRow | None = None) -> int:
        new = _normalised(row if row is not None else CanSendRow())
        _tx_of(new)
        _check_cycle(new)
        self._states.append(_RowState(new))
        index = len(self._states) - 1
        self._attach(index)
        return index

    def remove(self, index: int) -> None:
        self._detach(index)
        del self._states[index]

    def replace(self, index: int, row: CanSendRow) -> None:
        """New content for a row; a cyclic row keeps its deadline grid (CTX-06)."""
        new = _normalised(row)
        tx = _tx_of(new)
        _check_cycle(new)
        state = self._states[index]
        old = state.row
        state.row = new
        state.error = ""
        if new.cycle_ms != old.cycle_ms or (state.handle is None) != (new.cycle_ms == 0):
            self._detach(index)  # the period changed: a new grid
            self._attach(index)
            return
        cyclic = self._cyclic()
        if state.handle is not None and cyclic is not None:
            cyclic.update(state.handle, tx)

    def set_enabled(self, index: int, on: bool) -> None:
        state = self._states[index]
        if on and not state.row.cycle_ms:
            raise SendRowError("set a cycle in ms before switching the row on")
        state.row = dataclasses.replace(state.row, enabled=on)
        if on:
            state.error = ""
        cyclic = self._cyclic()
        if state.handle is not None and cyclic is not None:
            cyclic.set_enabled(state.handle, on)

    def apply_frame_name(self, index: int, name: str) -> None:
        """Take id, flags and length from the database frame ``name`` (CTX-07)."""
        state = self._states[index]
        if not name:
            self.replace(index, dataclasses.replace(state.row, name=""))
            return
        info = self._frame_by_name(name)
        if info is None:
            raise SendRowError(f"no frame named {name} in the network's databases")
        data = state.row.data[: info.length].ljust(info.length, b"\x00")
        self.replace(
            index,
            dataclasses.replace(
                state.row,
                name=info.name,
                can_id=info.key.frame_id,
                extended=info.key.extended,
                fd=info.fd,
                data=bytes(data),
            ),
        )

    def frame_names(self) -> list[str]:
        database = self._database()
        if database is None:
            return []
        return sorted(info.name for info in database.frames())

    # ------------------------------------------------------------ sending

    def tx(self, index: int) -> CanTx:
        return _tx_of(self._states[index].row)

    def send_once(self, index: int) -> None:
        """Send the row now (CTX-03); a rejected send is reported, not raised."""
        state = self._states[index]
        tx = _tx_of(state.row)
        runtime = self._runtime
        if runtime is None or runtime.state is not NetworkState.RUNNING:
            raise SendRowError("start the measurement first (F9)")
        try:
            runtime.send(tx)
        except (SendRejected, BusError) as exc:
            state.error = str(exc)
            return
        state.error = ""

    def sync_from_sender(self) -> bool:
        """Take over rows the sender switched off after a failed send; True when any did.

        Stop also switches every row off in the sender (MEA-03), so only a row with a
        recorded error counts: the ticks themselves are the table's, and Start sends again.
        """
        cyclic = self._cyclic()
        runtime = self._runtime
        if cyclic is None or runtime is None or runtime.state is not NetworkState.RUNNING:
            return False
        changed = False
        for state in self._states:
            if state.handle is None or not state.row.enabled:
                continue
            error = cyclic.error(state.handle)
            if error is None or cyclic.enabled(state.handle):
                continue
            state.row = dataclasses.replace(state.row, enabled=False)
            state.error = str(error)
            changed = True
        return changed

    # ------------------------------------------------------------ signals

    def frame(self, index: int) -> FrameInfo | None:
        """The database frame of the row, by name first, then by id."""
        database = self._database()
        if database is None:
            return None
        row = self._states[index].row
        if row.name:
            info = self._frame_by_name(row.name)
            return info
        return database.frame(FrameKey(row.can_id, row.extended))

    def signals(self, index: int) -> list[DecodedSignal]:
        info = self.frame(index)
        database = self._database()
        if info is None or database is None:
            return []
        return database.decode(info.key, self._states[index].row.data)

    def set_signal(self, index: int, name: str, value: Value) -> None:
        """Write one signal into the row's data (CTX-05); cyclic rows pick it up next send."""
        info = self.frame(index)
        database = self._database()
        if info is None or database is None:
            raise SendRowError("this row has no database frame; edit Data instead")
        row = self._states[index].row
        base = row.data[: info.length].ljust(info.length, b"\x00")
        try:
            data = database.encode(info.key, {name: value}, bytes(base))
        except (KeyError, ValueError) as exc:
            raise SendRowError(str(exc).strip("'")) from None
        self.replace(index, dataclasses.replace(row, data=data))

    # ------------------------------------------------------------ binding

    def bind(self, runtime: NetworkRuntime | None) -> None:
        """Point the table at a network runtime (or none) and re-add every cyclic row.

        Called whenever the measurement rebuilds its runtimes (prepare, Start): Stop
        switches every row of the sender off, so the table is the memory of what the
        user ticked.
        """
        for index in range(len(self._states)):
            self._detach(index)
        self._runtime = runtime
        for index in range(len(self._states)):
            self._attach(index)

    def _attach(self, index: int) -> None:
        state = self._states[index]
        cyclic = self._cyclic()
        if cyclic is None or not state.row.cycle_ms:
            state.handle = None
            return
        state.handle = cyclic.add(_tx_of(state.row), state.row.cycle_ms, enabled=state.row.enabled)

    def _detach(self, index: int) -> None:
        state = self._states[index]
        cyclic = self._cyclic()
        if state.handle is not None and cyclic is not None:
            cyclic.remove(state.handle)
        state.handle = None

    def _cyclic(self) -> CyclicSender | None:
        return None if self._runtime is None else self._runtime.cyclic

    def _database(self) -> MergedDatabase | None:
        return None if self._runtime is None else self._runtime.database

    def _frame_by_name(self, name: str) -> FrameInfo | None:
        database = self._database()
        if database is None:
            return None
        for info in database.frames():
            if info.name == name:
                return info
        return None


def _normalised(row: CanSendRow) -> CanSendRow:
    """A row with no cycle can never be switched on."""
    if row.cycle_ms == 0 and row.enabled:
        return dataclasses.replace(row, enabled=False)
    return row


__all__ = ["CanSendTable", "SendRowError"]
