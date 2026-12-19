"""Shared helpers for GUI tests: one simulated LIN network with the sample LDF."""

from pathlib import Path

from bm_app.measurement import Measurement
from bm_app.workspace import Workspace
from bm_core.config import MeasurementConfig
from bm_core.network import BusKind, ChannelRef, LinParams, NetworkDef
from bm_core.types import Role

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"


def sim_network(
    net_id: int = 1, channel_id: str = "virtual-0", role: Role = Role.MASTER, **kw: object
) -> NetworkDef:
    fields: dict[str, object] = {
        "id": net_id,
        "name": f"LIN{net_id}",
        "kind": BusKind.LIN,
        "channel": ChannelRef("simulated", channel_id),
        "params": LinParams(role),
        "databases": (str(SAMPLE),),
    }
    fields.update(kw)
    return NetworkDef(**fields)  # type: ignore[arg-type]


def sim_config(*nets: NetworkDef) -> MeasurementConfig:
    return MeasurementConfig(networks=nets or (sim_network(),))


def sim_measurement(role: Role = Role.MASTER) -> Measurement:
    """A measurement with LIN1 on the simulated backend, its channel claimed."""
    measurement = Measurement(sim_config(sim_network(role=role)))
    report = measurement.connect()
    assert report.failed == {}
    return measurement


def sim_workspace(*nets: NetworkDef) -> Workspace:
    return Workspace(sim_config(*nets))
