"""Phase 3, task 3.1: CanBus, CanConfig and CanTx."""

import pytest

from bm_core.bus import BusError
from bm_core.can import CanBus, CanConfig, CanTx
from bm_core.network import BusKind, CanParams
from bm_core.types import CanEvent


class _FakeCan(CanBus):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[CanTx] = []

    def now_us(self) -> int:
        return 0

    def _do_open(self, config: CanConfig) -> None:
        pass

    def _do_start(self) -> None:
        pass

    def _do_stop(self) -> None:
        pass

    def _do_close(self) -> None:
        pass

    def _do_read_events(self, timeout_s: float) -> list[CanEvent]:
        return []

    def _do_send(self, tx: CanTx) -> None:
        self.sent.append(tx)


def test_can_tx_validation() -> None:
    with pytest.raises(ValueError, match="11-bit"):
        CanTx(0x800)
    assert CanTx(0x800, extended=True).can_id == 0x800
    with pytest.raises(ValueError, match="FD data length"):
        CanTx(1, bytes(9), fd=True)
    assert len(CanTx(1, bytes(12), fd=True).data) == 12
    with pytest.raises(ValueError, match="8 bytes"):
        CanTx(1, bytes(9))
    with pytest.raises(ValueError, match="brs"):
        CanTx(1, brs=True)
    with pytest.raises(ValueError, match="remote"):
        CanTx(1, fd=True, remote=True)


def test_config_from_params() -> None:
    config = CanConfig.from_params("57:0:0", CanParams(500_000, True, 2_000_000, listen_only=True))
    assert config == CanConfig("57:0:0", 500_000, True, 2_000_000, None, True)


def test_send_rejected_when_listen_only_or_not_running() -> None:
    bus = _FakeCan()
    bus.open(CanConfig("c0"))
    with pytest.raises(BusError):
        bus.send(CanTx(1))
    assert bus.can_transmit
    bus.start()
    bus.send(CanTx(1, b"\x01"))
    with pytest.raises(BusError, match="FD"):
        bus.send(CanTx(1, bytes(12), fd=True))
    assert bus.sent == [CanTx(1, b"\x01")]
    bus.close()

    silent = _FakeCan()
    silent.open(CanConfig("c1", listen_only=True))
    silent.start()
    assert not silent.can_transmit
    with pytest.raises(BusError, match="listen-only"):
        silent.send(CanTx(1))
    silent.close()


def test_can_bus_kind() -> None:
    assert _FakeCan.kind is BusKind.CAN
