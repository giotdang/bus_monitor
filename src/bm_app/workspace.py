"""Workspace: the configuration the user has open, its file and whether it is saved (Qt-free).

- First run without a configuration: one network ``LIN1`` from the old Connect
  settings (CFG-05).
- The app reopens the last configuration but never starts on its own (CFG-06).
- A v1 project file opens as a configuration with ``LIN1``; it is not
  overwritten, saving asks for a new ``.bmcfg`` name.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from pathlib import Path

from bm_app.measurement import Measurement
from bm_app.settings import (
    forget_last_config,
    load_connect_settings,
    load_last_config,
    network_from_connect_settings,
    remember_config,
)
from bm_core.config import (
    CanSendRow,
    ConfigError,
    LinNetworkState,
    MeasurementConfig,
    load_config,
    save_config,
)
from bm_core.project import responses_from_responder

APP_TITLE = "Bus Monitor"
CONFIG_SUFFIX = ".bmcfg"


class Workspace:
    def __init__(
        self,
        config: MeasurementConfig,
        path: Path | None = None,
        *,
        settings_file: Path | None = None,
    ) -> None:
        self.config = config
        self.path = path
        self.dirty = False
        self._settings_file = settings_file

    # ------------------------------------------------------------ creating

    @classmethod
    def new_default(cls, *, settings_file: Path | None = None) -> Workspace:
        """A configuration with ``LIN1`` built from the old Connect settings (CFG-05)."""
        net = network_from_connect_settings(load_connect_settings(settings_file))
        return cls(MeasurementConfig(networks=(net,)), settings_file=settings_file)

    @classmethod
    def open(cls, path: str | Path, *, settings_file: Path | None = None) -> Workspace:
        """Read a ``.bmcfg`` file or a v1 project file; raises :class:`ConfigError`."""
        path = Path(path)
        try:
            config = load_config(path).config
        except ConfigError:
            raise
        except ValueError as exc:  # a v1 project file that its own reader refuses
            raise ConfigError(f"{path}: {exc}") from None
        if path.suffix.lower() != CONFIG_SUFFIX:
            ws = cls(config, None, settings_file=settings_file)
            ws.dirty = True  # imported: the old file stays as it is
            return ws
        remember_config(path.resolve(), settings_file)
        return cls(config, path, settings_file=settings_file)

    @classmethod
    def startup(cls, *, settings_file: Path | None = None) -> tuple[Workspace, str | None]:
        """The workspace the app opens with, and a warning when the last file is broken."""
        last = load_last_config(settings_file)
        if last is not None:
            if not Path(last).exists():
                forget_last_config(settings_file)
            else:
                try:
                    return cls.open(last, settings_file=settings_file), None
                except ConfigError as exc:
                    forget_last_config(settings_file)
                    warning = f"Cannot open the last configuration {last}: {exc}"
                    return cls.new_default(settings_file=settings_file), warning
        return cls.new_default(settings_file=settings_file), None

    # ------------------------------------------------------------ saving

    def save(self) -> None:
        if self.path is None:
            raise ValueError("This configuration has no file yet: use Save as")
        self.save_as(self.path)

    def save_as(self, path: str | Path) -> None:
        path = Path(path)
        save_config(path, self.config)
        self.path = path
        self.dirty = False
        remember_config(path.resolve(), self._settings_file)

    def replace_config(self, config: MeasurementConfig) -> None:
        if config != self.config:
            self.config = config
            self.dirty = True

    def mark_clean(self) -> None:
        self.dirty = False

    def title(self) -> str:
        name = self.path.name if self.path is not None else "Untitled"
        return f"{APP_TITLE} — {name}" + (" *" if self.dirty else "")

    # ------------------------------------------------------------ measurement

    def capture(
        self,
        measurement: Measurement,
        can_send: Mapping[int, tuple[CanSendRow, ...]] | None = None,
    ) -> None:
        """Take what the user set up in the docks into the configuration (before saving
        or rebuilding): responder rows, simulated nodes and the schedule of each LIN
        network, and the CAN Send rows the dock holds (``None`` keeps the saved ones)."""
        lin_state = dict(self.config.lin_state)
        for runtime in measurement.lin_runtimes():
            responder = runtime.responder
            if responder is None:
                continue
            old = lin_state.get(runtime.id)
            table = runtime.scheduler.table if runtime.scheduler is not None else None
            state = LinNetworkState(
                responses=responses_from_responder(responder),
                simulated_nodes=tuple(sorted(responder.simulated_nodes)),
                schedule=table.name if table is not None else old.schedule if old else None,
            )
            if old is None and state == LinNetworkState():
                continue  # nothing set up: not a change worth saving
            lin_state[runtime.id] = state
        config = dataclasses.replace(self.config, lin_state=lin_state)
        if can_send is not None:
            config = dataclasses.replace(config, can_send=dict(can_send))
        self.replace_config(config)
