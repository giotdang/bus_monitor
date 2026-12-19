"""NetworkEditor: the rules behind the Network setup dialog (Qt-free).

Every edit makes a new :class:`MeasurementConfig` (the config objects are frozen)
and is checked against the rules of the multi-network spec:

- names are not empty and unique, case-insensitive (NET-04); default names are
  ``CAN1``, ``CAN2``... and ``LIN1``... (NET-02);
- one channel belongs to one network (NET-05); a duplicate gets no channel (NET-10);
- while the measurement runs, bus settings are locked but names and database
  files may change (NET-11).

Errors are raised as :class:`EditorError` with an English message for the GUI.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass

from bm_app.registry import ScanResult
from bm_core.config import MeasurementConfig
from bm_core.db import DatabaseIssue, load_network_database
from bm_core.network import (
    BusKind,
    CanParams,
    ChannelRef,
    LinParams,
    NetworkDef,
    next_network_id,
    next_network_name,
    validate_networks,
)

LOCKED_MESSAGE = "Stop the measurement to change bus settings"


class EditorError(ValueError):
    """An edit that the rules refuse; the message is shown to the user (English)."""


@dataclass(frozen=True, slots=True)
class ChannelChoice:
    """One entry of a network's channel list in the Network setup dialog."""

    ref: ChannelRef
    label: str
    enabled: bool
    note: str = ""


class NetworkEditor:
    def __init__(self, config: MeasurementConfig, *, running: bool = False) -> None:
        self.config = config
        self.running = running

    # ------------------------------------------------------------ helpers

    def network(self, network_id: int) -> NetworkDef:
        try:
            return self.config.network(network_id)
        except KeyError:
            raise EditorError(f"No network with id {network_id}") from None

    def _unlocked(self) -> None:
        if self.running:
            raise EditorError(LOCKED_MESSAGE)

    def _set_networks(self, networks: Iterable[NetworkDef]) -> None:
        self.config = dataclasses.replace(self.config, networks=tuple(networks))

    def _replace(self, network_id: int, **changes: object) -> None:
        self.network(network_id)
        self._set_networks(
            dataclasses.replace(n, **changes) if n.id == network_id else n  # type: ignore[arg-type]
            for n in self.config.networks
        )

    def _names(self, skip: int | None = None) -> list[str]:
        return [n.name for n in self.config.networks if n.id != skip]

    # ------------------------------------------------------------ edits

    def add(self, kind: BusKind) -> int:
        self._unlocked()
        nid = self._next_id()
        params: LinParams | CanParams = LinParams() if kind is BusKind.LIN else CanParams()
        name = next_network_name(kind, self._names())
        self._set_networks((*self.config.networks, NetworkDef(nid, name, kind, None, params)))
        return nid

    def _next_id(self) -> int:
        try:
            return next_network_id(n.id for n in self.config.networks)
        except ValueError as exc:
            raise EditorError(f"Cannot add a network: {exc}") from None

    def remove(self, network_id: int) -> None:
        self._unlocked()
        self.network(network_id)
        self._set_networks(n for n in self.config.networks if n.id != network_id)
        lin_state = {k: v for k, v in self.config.lin_state.items() if k != network_id}
        can_send = {k: v for k, v in self.config.can_send.items() if k != network_id}
        self.config = dataclasses.replace(self.config, lin_state=lin_state, can_send=can_send)

    def duplicate(self, network_id: int) -> int:
        self._unlocked()
        source = self.network(network_id)
        nid = self._next_id()
        taken = {name.strip().casefold() for name in self._names()}
        name = f"{source.name} copy"
        n = 2
        while name.casefold() in taken:
            name = f"{source.name} copy {n}"
            n += 1
        copy = dataclasses.replace(source, id=nid, name=name, channel=None)
        self._set_networks((*self.config.networks, copy))
        return nid

    def rename(self, network_id: int, name: str) -> None:
        self.network(network_id)
        name = name.strip()
        if not name:
            raise EditorError("Network name is empty")
        if name.casefold() in {n.strip().casefold() for n in self._names(skip=network_id)}:
            raise EditorError(f"A network named {name!r} already exists")
        self._replace(network_id, name=name)

    def set_channel(self, network_id: int, ref: ChannelRef | None) -> None:
        self._unlocked()
        self.network(network_id)
        if ref is not None:
            owner = self._owner_of(ref, skip=network_id)
            if owner is not None:
                raise EditorError(f"The channel is already used by {owner.name}")
        self._replace(network_id, channel=ref)

    def _owner_of(self, ref: ChannelRef, skip: int) -> NetworkDef | None:
        for n in self.config.networks:
            if n.id != skip and n.channel == ref:
                return n
        return None

    def set_params(self, network_id: int, params: LinParams | CanParams) -> None:
        self._unlocked()
        net = self.network(network_id)
        wanted = LinParams if net.kind is BusKind.LIN else CanParams
        if not isinstance(params, wanted):
            raise EditorError(f"{net.name} is a {net.kind.value} network")
        self._replace(network_id, params=params)

    def set_active(self, network_id: int, on: bool) -> None:
        self._unlocked()
        self._replace(network_id, enabled=on)

    def set_databases(self, network_id: int, paths: tuple[str, ...]) -> None:
        self._replace(network_id, databases=tuple(paths))

    # ------------------------------------------------------------ queries

    def channel_choices(self, network_id: int, scan: ScanResult) -> list[ChannelChoice]:
        """The channels this network may use: right bus kind, with notes for the GUI."""
        net = self.network(network_id)
        choices: list[ChannelChoice] = []
        found = False
        for info in scan.channels:
            if net.kind not in info.bus_kinds:
                continue
            found = found or info.ref == net.channel
            owner = self._owner_of(info.ref, skip=network_id)
            if owner is not None:
                choices.append(ChannelChoice(info.ref, info.device, False, f"used by {owner.name}"))
                continue
            notes = []
            if info.in_use:
                notes.append("In use")
            elif info.active:
                notes.append("Active on bus")  # a hint only: Start finds out for sure
            if net.kind is BusKind.CAN and not info.fd_capable:
                notes.append("no CAN FD")  # still allowed: the driver refuses FD at Start
            choices.append(ChannelChoice(info.ref, info.device, True, ", ".join(notes)))
        if net.channel is not None and not found:
            ref = net.channel
            label = f"{ref.backend} {ref.channel_id}"
            choices.insert(0, ChannelChoice(ref, label, True, "(not found)"))
        return choices

    def database_issues(self, network_id: int) -> list[DatabaseIssue]:
        """Load the network's files again and return every problem (AT-08 duplicate ids)."""
        return list(load_network_database(self.network(network_id)).issues)

    def problems(self) -> list[str]:
        """What would keep the configuration from running (shown, saving stays allowed)."""
        out = [i.message for i in validate_networks(self.config.networks)]
        out += [
            f"{n.name}: no channel assigned"
            for n in self.config.networks
            if n.enabled and n.channel is None
        ]
        return out
