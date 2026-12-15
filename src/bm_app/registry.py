"""Backend registry: choose a LinBus by name and scan for available channels."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from bm_core.bus import Bus, ChannelInfo, LinBus
from bm_core.ldf.model import LdfModel
from bm_core.network import BusKind, NetworkDef
from bm_hw.simulated import SimulatedBus
from bm_hw.vector import VectorXlBus, channel_infos, load_xlapi

# factory(ldf, channel_id) -> bus; channel_id None means "the backend's default"
BusFactory = Callable[[LdfModel | None, str | None], LinBus]
DiscoverFn = Callable[[], list[ChannelInfo]]


@dataclass(frozen=True, slots=True)
class ScanResult:
    channels: list[ChannelInfo] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)  # backend -> message


_FACTORIES: dict[str, BusFactory] = {}
_DISCOVERERS: dict[str, DiscoverFn] = {}


def register_backend(name: str, factory: BusFactory, discover: DiscoverFn | None = None) -> None:
    _FACTORIES[name] = factory
    if discover is None:
        _DISCOVERERS.pop(name, None)
    else:
        _DISCOVERERS[name] = discover


def available_backends() -> list[str]:
    return sorted(_FACTORIES)


def scan_channels() -> ScanResult:
    """Ask every backend for its channels.

    A backend whose driver is missing or whose scan fails is reported in
    ``errors`` and never hides the channels of the others.
    """
    channels: list[ChannelInfo] = []
    errors: dict[str, str] = {}
    for name in sorted(_DISCOVERERS):
        try:
            channels.extend(_DISCOVERERS[name]())
        except Exception as exc:  # third-party drivers raise anything
            errors[name] = str(exc) or type(exc).__name__
    return ScanResult(channels, errors)


def create_bus(name: str, ldf: LdfModel | None = None, channel_id: str | None = None) -> LinBus:
    try:
        factory = _FACTORIES[name]
    except KeyError:
        known = ", ".join(available_backends()) or "none"
        raise KeyError(f"unknown backend {name!r}; available: {known}") from None
    return factory(ldf, channel_id)


def create_bus_for(channel: ChannelInfo, ldf: LdfModel | None = None) -> LinBus:
    """Create the bus for a channel returned by :func:`scan_channels`."""
    return create_bus(channel.backend, ldf, channel.channel_id)


class NetworkSetupError(RuntimeError):
    """A network cannot be connected as configured (message is shown to the user)."""


def create_bus_for_network(net: NetworkDef, ldf: LdfModel | None = None) -> Bus[Any, Any]:
    """The bus for a configured network, on the channel it is mapped to."""
    if net.channel is None:
        raise NetworkSetupError(f"{net.name}: no channel assigned")
    if net.kind is not BusKind.LIN:
        raise NetworkSetupError(f"{net.name}: {net.kind.value} networks are not supported yet")
    try:
        return create_bus(net.channel.backend, ldf, net.channel.channel_id)
    except KeyError as exc:
        raise NetworkSetupError(f"{net.name}: {exc.args[0]}") from None


def _simulated_channels() -> list[ChannelInfo]:
    return [
        ChannelInfo(
            "simulated",
            "virtual-0",
            "Virtual bus",
            bus_kinds=frozenset({BusKind.LIN}),
            device_key="Virtual",
        )
    ]


register_backend("simulated", lambda ldf, _channel: SimulatedBus(ldf), _simulated_channels)


def _vector_channels() -> list[ChannelInfo]:
    return channel_infos(load_xlapi())  # raises XlNotAvailableError without the Vector driver


register_backend(
    "vector",
    lambda ldf, channel_id: VectorXlBus(load_xlapi, channel_id, ldf),
    _vector_channels,
)
