"""Phase 4, task 4.3: Workspace, the open configuration file and its life cycle."""

import json
from pathlib import Path

import pytest

from bm_app.measurement import Measurement
from bm_app.settings import (
    ConnectSettings,
    load_last_config,
    load_recent,
    remember_config,
    save_connect_settings,
)
from bm_app.workspace import Workspace
from bm_core.config import CanSendRow, ConfigError, MeasurementConfig
from bm_core.network import BusKind, ChannelRef, LinParams, NetworkDef
from bm_core.types import LinVersion, Role

from .conftest import SAMPLE


def lin1() -> NetworkDef:
    return NetworkDef(
        1, "LIN1", BusKind.LIN, ChannelRef("simulated", "virtual-0"), LinParams(), (str(SAMPLE),)
    )


def test_first_run_builds_lin1_from_old_settings() -> None:
    save_connect_settings(
        ConnectSettings("vector", "3", Role.SLAVE, 9600, LinVersion.V2_0, str(SAMPLE))
    )
    ws, warning = Workspace.startup()
    assert warning is None
    assert ws.path is None
    assert not ws.dirty
    (net,) = ws.config.networks
    assert net.name == "LIN1"
    assert net.channel == ChannelRef("vector", "3")
    assert net.params == LinParams(Role.SLAVE, 9600, LinVersion.V2_0)
    assert net.databases == (str(SAMPLE),)


def test_save_open_roundtrip_marks_clean_and_updates_recent(tmp_path: Path) -> None:
    ws = Workspace(MeasurementConfig(networks=(lin1(),)))
    ws.replace_config(MeasurementConfig(networks=(lin1(),), window_state="abc"))
    assert ws.dirty
    with pytest.raises(ValueError, match="Save as"):
        ws.save()
    target = tmp_path / "bench.bmcfg"
    ws.save_as(target)
    assert not ws.dirty
    assert ws.path == target
    assert ws.title() == "Bus Monitor — bench.bmcfg"
    again = Workspace.open(target)
    assert again.config.window_state == "abc"
    assert again.config.networks[0].databases == (str(SAMPLE),)
    assert not again.dirty
    assert load_last_config() == str(target)
    # Recent: newest first, no duplicates, at most 8
    for i in range(10):
        remember_config(tmp_path / f"c{i}.bmcfg")
    remember_config(tmp_path / "c5.bmcfg")
    recent = load_recent()
    assert len(recent) == 8
    assert recent[0] == str(tmp_path / "c5.bmcfg")
    assert len(set(recent)) == 8
    ws.replace_config(MeasurementConfig())
    assert ws.title() == "Bus Monitor — bench.bmcfg *"


def test_startup_loads_last_config_and_survives_a_missing_one(tmp_path: Path) -> None:
    target = tmp_path / "last.bmcfg"
    Workspace(MeasurementConfig(networks=(lin1(),))).save_as(target)
    ws, warning = Workspace.startup()
    assert ws.path == target
    assert warning is None
    target.unlink()
    ws, warning = Workspace.startup()
    assert ws.path is None
    assert warning is None  # a file that is gone is simply forgotten
    target.write_text("{broken", encoding="utf-8")
    remember_config(target)
    ws, warning = Workspace.startup()
    assert ws.path is None
    assert warning is not None
    assert "last.bmcfg" in warning


def test_open_v1_project_file(tmp_path: Path) -> None:
    v1 = tmp_path / "old.json"
    v1.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "backend": "simulated",
                "channel": "virtual-0",
                "role": "SLAVE",
                "baudrate": 9600,
                "ldf_path": str(SAMPLE),
                "schedule": "NormalTable",
            }
        ),
        encoding="utf-8",
    )
    ws = Workspace.open(v1)
    (net,) = ws.config.networks
    assert net.name == "LIN1"
    assert net.params.role is Role.SLAVE  # type: ignore[union-attr]
    assert ws.config.lin_state[1].schedule == "NormalTable"
    assert ws.path is None  # saving asks for a new .bmcfg name, the old file stays
    assert ws.dirty


def test_open_broken_file_raises(tmp_path: Path) -> None:
    bad = tmp_path / "bad.bmcfg"
    bad.write_text("not json", encoding="utf-8")
    with pytest.raises(ConfigError):
        Workspace.open(bad)


def test_capture_takes_responder_rows_and_schedule() -> None:
    config = MeasurementConfig(networks=(lin1(),))
    ws = Workspace(config)
    m = Measurement(config)
    m.prepare()
    runtime = m.runtime(1)
    assert runtime.responder is not None
    assert runtime.ldf is not None
    runtime.responder.simulate_nodes({"LightSensor"})
    runtime.responder.set_raw(0x21, b"\x05")
    m.start()
    assert runtime.scheduler is not None
    runtime.scheduler.run(runtime.ldf.schedules["NormalTable"])
    ws.capture(m)
    m.stop()
    state = ws.config.lin_state[1]
    assert state.schedule == "NormalTable"
    assert "LightSensor" in state.simulated_nodes
    assert any(r.frame_id == 0x21 and r.data == b"\x05" for r in state.responses)
    assert ws.dirty
    ws.mark_clean()
    ws.capture(m)  # nothing changed since
    assert not ws.dirty


def test_capture_takes_can_send_rows() -> None:
    config = MeasurementConfig(networks=(lin1(),))
    ws = Workspace(config)
    m = Measurement(config)
    m.prepare()
    rows = (CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),)
    ws.capture(m, {2: rows})
    assert ws.config.can_send[2] == rows
    assert ws.dirty


def test_capture_without_can_send_keeps_the_rows() -> None:
    rows = (CanSendRow(can_id=0x1A0, data=bytes(8)),)
    config = MeasurementConfig(networks=(lin1(),), can_send={2: rows})
    ws = Workspace(config)
    m = Measurement(config)
    m.prepare()
    ws.capture(m)
    assert ws.config.can_send[2] == rows
