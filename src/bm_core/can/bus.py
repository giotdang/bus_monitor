"""CAN bus: open config, one frame to send, and the bus class every CAN backend extends."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass

from bm_core.bus import Bus, BusError, BusState
from bm_core.network import BusKind, CanParams
from bm_core.types import (
    CAN_FD_LENGTHS,
    MAX_CAN_DATA_LENGTH,
    MAX_CAN_EXT_ID,
    MAX_CAN_STD_ID,
    CanEvent,
)


@dataclass(frozen=True, slots=True)
class CanConfig:
    channel: str
    bitrate: int = 500_000
    fd: bool = False
    data_bitrate: int | None = None
    sample_point: float | None = None  # 0.5..1.0, None = the backend's default
    listen_only: bool = False

    @classmethod
    def from_params(cls, channel: str, params: CanParams) -> CanConfig:
        return cls(
            channel,
            params.bitrate,
            params.fd,
            params.data_bitrate,
            params.sample_point,
            params.listen_only,
        )


@dataclass(frozen=True, slots=True)
class CanTx:
    """One frame to send (once, or as one row of the cyclic sender)."""

    can_id: int
    data: bytes = b""
    extended: bool = False
    fd: bool = False
    brs: bool = False  # bit rate switch, FD only
    remote: bool = False

    def __post_init__(self) -> None:
        limit = MAX_CAN_EXT_ID if self.extended else MAX_CAN_STD_ID
        if not 0 <= self.can_id <= limit:
            width = "29-bit" if self.extended else "11-bit"
            raise ValueError(f"{width} CAN id must be 0..{limit:#x}, got {self.can_id!r}")
        if self.fd:
            if len(self.data) not in CAN_FD_LENGTHS:
                raise ValueError(f"CAN FD data length must be one of {CAN_FD_LENGTHS}")
            if self.remote:
                raise ValueError("CAN FD has no remote frames")
        else:
            if len(self.data) > MAX_CAN_DATA_LENGTH:
                raise ValueError(f"classic CAN data is at most 8 bytes, got {len(self.data)}")
            if self.brs:
                raise ValueError("brs (bit rate switch) needs a CAN FD frame")


class SendRejected(BusError):
    """The channel's settings forbid this frame (listen-only, FD on a classic channel).

    The bus itself is fine: a cyclic row that hits this is switched off, the network runs on.
    """


class CanBus(Bus[CanConfig, CanEvent]):
    kind = BusKind.CAN

    @property
    def can_transmit(self) -> bool:
        """False in listen-only mode (the controller neither sends nor acknowledges)."""
        return self._config is not None and not self._config.listen_only

    def send(self, tx: CanTx) -> None:
        """Queue one frame for sending; does not wait for the bus."""
        with self._state_lock:
            self._require(BusState.RUNNING)
            config = self.config
            if config.listen_only:
                raise SendRejected(f"{config.channel}: listen-only, sending is off")
            if tx.fd and not config.fd:
                raise SendRejected(f"{config.channel}: CAN FD frame on a channel without CAN FD")
        self._do_send(tx)

    @abstractmethod
    def _do_send(self, tx: CanTx) -> None: ...
