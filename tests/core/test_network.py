"""Phase 1, task 1.1: network definitions and their validation."""

import dataclasses

import pytest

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
from bm_core.types import Role

VEC = ChannelRef("vector", "1:0:0")


def lin(nid: int, name: str = "", **kw: object) -> NetworkDef:
    fields: dict[str, object] = {
        "id": nid,
        "name": name or f"LIN{nid}",
        "kind": BusKind.LIN,
        "channel": None,
        "params": LinParams(),
    }
    fields.update(kw)
    return NetworkDef(**fields)  # type: ignore[arg-type]


def can(nid: int, name: str = "", **kw: object) -> NetworkDef:
    fields: dict[str, object] = {
        "id": nid,
        "name": name or f"CAN{nid}",
        "kind": BusKind.CAN,
        "channel": None,
        "params": CanParams(),
    }
    fields.update(kw)
    return NetworkDef(**fields)  # type: ignore[arg-type]


def test_valid_config_has_no_issues() -> None:
    nets = [lin(1, channel=VEC), can(2, channel=ChannelRef("vector", "2:0:1"))]
    assert validate_networks(nets) == []


def test_validate_flags_duplicate_names_case_insensitive() -> None:
    issues = validate_networks([lin(1, "Body"), can(2, "body")])
    assert [i.field for i in issues] == ["name"]
    assert issues[0].network == 2


def test_empty_name_is_an_issue() -> None:
    issues = validate_networks([lin(1, "  ")])
    assert [i.field for i in issues] == ["name"]


def test_validate_flags_channel_used_twice() -> None:
    issues = validate_networks([lin(1, channel=VEC), lin(2, channel=VEC)])
    assert [i.field for i in issues] == ["channel"]
    assert issues[0].network == 2


def test_validate_ignores_disabled_for_channel_clash() -> None:
    nets = [lin(1, channel=VEC), lin(2, channel=VEC, enabled=False)]
    assert validate_networks(nets) == []


def test_validate_flags_params_kind_mismatch() -> None:
    issues = validate_networks([can(1, params=LinParams())])
    assert [i.field for i in issues] == ["params"]


def test_validate_flags_duplicate_ids() -> None:
    issues = validate_networks([lin(1), can(1)])
    assert [i.field for i in issues] == ["id"]


@pytest.mark.parametrize(
    ("net", "path"),
    [(can(1), "a.ldf"), (lin(1), "a.dbc"), (lin(1), "noext")],
)
def test_validate_flags_wrong_database_extension(net: NetworkDef, path: str) -> None:
    issues = validate_networks([dataclasses.replace(net, databases=(path,))])
    assert [i.field for i in issues] == ["databases"]


def test_database_extension_is_case_insensitive() -> None:
    assert validate_networks([dataclasses.replace(can(1), databases=("X.DBC",))]) == []


def test_can_params_requires_data_bitrate_when_fd() -> None:
    with pytest.raises(ValueError, match="data bitrate"):
        CanParams(fd=True)
    assert CanParams(fd=True, data_bitrate=2_000_000).fd


@pytest.mark.parametrize(
    "kwargs",
    [
        {"bitrate": 5_000},
        {"bitrate": 2_000_000},
        {"fd": True, "data_bitrate": 9_000_000},
        {"fd": True, "data_bitrate": 500_000},
    ],
)
def test_can_params_ranges(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError, match="bit/s"):
        CanParams(**kwargs)  # type: ignore[arg-type]


def test_lin_params_baudrate_range() -> None:
    with pytest.raises(ValueError, match="LIN baudrate"):
        LinParams(baudrate=50_000)
    assert LinParams(role=Role.SLAVE, baudrate=10417).role is Role.SLAVE


def test_next_network_name() -> None:
    assert next_network_name(BusKind.CAN, ["CAN1", "LIN1"]) == "CAN2"
    assert next_network_name(BusKind.LIN, ["can1", "lin1", "LIN3"]) == "LIN2"
    assert next_network_name(BusKind.LIN, []) == "LIN1"


def test_next_network_id() -> None:
    assert next_network_id([]) == 1
    assert next_network_id([1, 5]) == 6
    with pytest.raises(ValueError, match="at most"):
        next_network_id([255])
