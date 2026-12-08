"""Backend registry: choose a LinBus by name (toolbar, project file, tests)."""

from __future__ import annotations

from collections.abc import Callable

from lin_core.bus import LinBus
from lin_core.ldf.model import LdfModel
from lin_hw.simulated import SimulatedBus

BusFactory = Callable[[LdfModel | None], LinBus]

_FACTORIES: dict[str, BusFactory] = {}


def register_backend(name: str, factory: BusFactory) -> None:
    _FACTORIES[name] = factory


def available_backends() -> list[str]:
    return sorted(_FACTORIES)


def create_bus(name: str, ldf: LdfModel | None = None) -> LinBus:
    try:
        factory = _FACTORIES[name]
    except KeyError:
        known = ", ".join(available_backends()) or "none"
        raise KeyError(f"unknown backend {name!r}; available: {known}") from None
    return factory(ldf)


register_backend("simulated", lambda ldf: SimulatedBus(ldf))
