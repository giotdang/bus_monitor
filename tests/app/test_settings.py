"""Connect settings are remembered between dialog openings and app runs."""

import json
from pathlib import Path

from lin_app.connection import ConnectionRequest, settings_from_request
from lin_app.settings import (
    ConnectSettings,
    load_connect_settings,
    save_connect_settings,
    settings_path,
)
from lin_core.bus import ChannelInfo
from lin_core.types import LinVersion, Role


def test_defaults_without_a_file() -> None:
    assert not settings_path().exists()
    assert load_connect_settings() == ConnectSettings()


def test_round_trip(tmp_path: Path) -> None:
    request = ConnectionRequest(
        ChannelInfo("vector", "3", "VN1611 Ch3"),
        Role.SLAVE,
        9600,
        LinVersion.V2_0,
        tmp_path / "car.ldf",
    )
    assert save_connect_settings(settings_from_request(request))
    loaded = load_connect_settings()
    assert loaded == ConnectSettings(
        "vector", "3", Role.SLAVE, 9600, LinVersion.V2_0, str(tmp_path / "car.ldf")
    )


def test_other_sections_of_the_file_are_kept() -> None:
    path = settings_path()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"window": {"x": 1}}), encoding="utf-8")
    save_connect_settings(ConnectSettings(baudrate=10400))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["window"] == {"x": 1}
    assert data["connect"]["baudrate"] == 10400


def test_broken_file_gives_defaults() -> None:
    path = settings_path()
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert load_connect_settings() == ConnectSettings()


def test_bad_values_fall_back_one_by_one() -> None:
    path = settings_path()
    path.parent.mkdir(parents=True)
    bad = {"role": "BOSS", "baudrate": 99999, "version": "9.9", "ldf_path": 5, "backend": "vector"}
    path.write_text(json.dumps({"connect": bad}), encoding="utf-8")
    loaded = load_connect_settings()
    assert loaded == ConnectSettings(backend="vector")


def test_unwritable_location_is_reported_not_raised(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert not save_connect_settings(ConnectSettings(), blocker / "settings.json")
