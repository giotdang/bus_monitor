"""Networks: the buses a measurement runs, each on one physical channel.

A network is what the user adds or removes in Network setup (like CANoe's
Simulation Setup): a name, a bus type, the channel it is mapped to, the bus
parameters and the database files used to decode it. Everything here is
immutable and free of I/O; :func:`validate_networks` reports every problem
of a configuration instead of stopping at the first one, so the GUI can show
them all and a hand-edited file still opens.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import PurePath

from bm_core.types import LinVersion, Role

MIN_LIN_BAUDRATE = 1000
MAX_LIN_BAUDRATE = 20000
MIN_CAN_BITRATE = 10_000
MAX_CAN_BITRATE = 1_000_000
MIN_CAN_DATA_BITRATE = 1_000_000
MAX_CAN_DATA_BITRATE = 8_000_000
MAX_NETWORK_ID = 255  # stored in one byte of a trace row


class BusKind(Enum):
    CAN = "CAN"
    LIN = "LIN"


#: database file extensions each bus type accepts (lower case)
DATABASE_EXTENSIONS = {BusKind.CAN: ".dbc", BusKind.LIN: ".ldf"}


@dataclass(frozen=True, slots=True)
class ChannelRef:
    """A physical channel as stored in a configuration (see ``ChannelInfo``)."""

    backend: str
    channel_id: str


@dataclass(frozen=True, slots=True)
class LinParams:
    role: Role = Role.MASTER
    baudrate: int = 19200
    version: LinVersion = LinVersion.V2_2

    def __post_init__(self) -> None:
        if not MIN_LIN_BAUDRATE <= self.baudrate <= MAX_LIN_BAUDRATE:
            raise ValueError(
                f"LIN baudrate must be {MIN_LIN_BAUDRATE}..{MAX_LIN_BAUDRATE} bit/s, "
                f"got {self.baudrate}"
            )


@dataclass(frozen=True, slots=True)
class CanParams:
    bitrate: int = 500_000
    fd: bool = False
    data_bitrate: int | None = None  # required when fd is on
    listen_only: bool = False
    sample_point: float | None = None  # None = the driver's default

    def __post_init__(self) -> None:
        if not MIN_CAN_BITRATE <= self.bitrate <= MAX_CAN_BITRATE:
            raise ValueError(
                f"CAN bitrate must be {MIN_CAN_BITRATE}..{MAX_CAN_BITRATE} bit/s, "
                f"got {self.bitrate}"
            )
        if self.fd and self.data_bitrate is None:
            raise ValueError("CAN FD needs a data bitrate")
        if self.data_bitrate is not None and not (
            MIN_CAN_DATA_BITRATE <= self.data_bitrate <= MAX_CAN_DATA_BITRATE
        ):
            raise ValueError(
                f"CAN FD data bitrate must be {MIN_CAN_DATA_BITRATE}..{MAX_CAN_DATA_BITRATE} "
                f"bit/s, got {self.data_bitrate}"
            )
        if self.sample_point is not None and not 0.5 <= self.sample_point < 1.0:
            raise ValueError(f"sample point must be 0.5..1.0, got {self.sample_point}")


@dataclass(frozen=True, slots=True)
class NetworkDef:
    id: int  # stable inside a configuration; the trace stores it in one byte
    name: str  # unique (case-insensitive), e.g. "Body_CAN"
    kind: BusKind
    channel: ChannelRef | None
    params: LinParams | CanParams
    databases: tuple[str, ...] = ()  # DBC/LDF paths; the first LDF drives schedule and nodes
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class ConfigIssue:
    """One problem of a configuration; ``message`` is shown to the user (English)."""

    network: int | None
    field: str
    message: str


_PARAMS_FOR = {BusKind.CAN: CanParams, BusKind.LIN: LinParams}


def validate_networks(networks: Sequence[NetworkDef]) -> list[ConfigIssue]:
    """Every problem of ``networks``, in list order. An empty list means usable.

    Only enabled networks compete for channels: a disabled network may keep the
    channel of an enabled one, so the user can swap setups without editing them.
    """
    issues: list[ConfigIssue] = []
    ids: set[int] = set()
    names: dict[str, str] = {}
    channels: dict[ChannelRef, str] = {}
    for net in networks:
        if net.id in ids:
            issues.append(ConfigIssue(net.id, "id", f"Network id {net.id} is used twice"))
        elif not 1 <= net.id <= MAX_NETWORK_ID:
            issues.append(
                ConfigIssue(net.id, "id", f"Network id must be 1..{MAX_NETWORK_ID}, got {net.id}")
            )
        ids.add(net.id)

        name = net.name.strip()
        if not name:
            issues.append(ConfigIssue(net.id, "name", "Network name is empty"))
        elif name.casefold() in names:
            issues.append(ConfigIssue(net.id, "name", f"Network name {name!r} is used twice"))
        else:
            names[name.casefold()] = name

        if not isinstance(net.params, _PARAMS_FOR[net.kind]):
            issues.append(
                ConfigIssue(
                    net.id, "params", f"{name or net.id}: parameters are not for {net.kind.value}"
                )
            )

        ext = DATABASE_EXTENSIONS[net.kind]
        for path in net.databases:
            if PurePath(path).suffix.lower() != ext:
                issues.append(
                    ConfigIssue(
                        net.id,
                        "databases",
                        f"{name or net.id}: {path} is not a {ext} file",
                    )
                )

        if net.enabled and net.channel is not None:
            owner = channels.get(net.channel)
            if owner is not None:
                issues.append(
                    ConfigIssue(
                        net.id,
                        "channel",
                        f"{name or net.id}: the channel is already used by {owner}",
                    )
                )
            else:
                channels[net.channel] = name or str(net.id)
    return issues


def next_network_name(kind: BusKind, existing: Iterable[str]) -> str:
    """The first free default name for ``kind``: "CAN1", "CAN2", ... (case-insensitive)."""
    taken = {name.strip().casefold() for name in existing}
    n = 1
    while f"{kind.value}{n}".casefold() in taken:
        n += 1
    return f"{kind.value}{n}"


def next_network_id(existing: Iterable[int]) -> int:
    nid = max(existing, default=0) + 1
    if nid > MAX_NETWORK_ID:
        raise ValueError(f"at most {MAX_NETWORK_ID} networks")
    return nid
