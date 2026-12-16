"""Task 3.8: tools/run_config.py runs a configuration without the GUI."""

import importlib.util
import sys
import uuid
from pathlib import Path
from types import ModuleType

import pytest

from bm_core.config import CanSendRow, LinNetworkState, MeasurementConfig, save_config
from bm_core.network import BusKind, CanParams, ChannelRef, LinParams, NetworkDef
from bm_core.types import Role

from .conftest import SAMPLE

TOOL = Path(__file__).resolve().parents[2] / "tools" / "run_config.py"


def load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_config", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_config"] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


def write_config(folder: Path) -> Path:
    config = MeasurementConfig(
        networks=(
            NetworkDef(
                1,
                "LIN1",
                BusKind.LIN,
                ChannelRef("simulated", "virtual-0"),
                LinParams(Role.MASTER, 19200),
                (str(SAMPLE),),
            ),
            NetworkDef(
                2,
                "CAN1",
                BusKind.CAN,
                ChannelRef("simulated", f"vcan-run-{uuid.uuid4().hex}"),
                CanParams(),
            ),
        ),
        lin_state={1: LinNetworkState()},
        can_send={
            2: (CanSendRow("", 0x1A0, data=bytes(8), cycle_ms=10, enabled=True),),
        },
    )
    path = folder / "run.bmcfg"
    save_config(path, config)
    return path


def test_runs_lin_and_can_and_prints_statistics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = load_tool().main([str(write_config(tmp_path)), "--seconds", "0.3"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "LIN1" in out
    assert "CAN1" in out
    assert "p99" in out
    assert "CAN1: cyclic 0x1A0" in out
    assert "Disconnected" in out


def test_list_prints_channels(capsys: pytest.CaptureFixture[str]) -> None:
    assert load_tool().main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "simulated vcan-0" in out
    assert "simulated virtual-0" in out


def test_unknown_schedule_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = load_tool().main([str(write_config(tmp_path)), "--seconds", "0.1", "--schedule", "Nope"])
    assert code == 2
    assert "no schedule 'Nope'" in capsys.readouterr().out
