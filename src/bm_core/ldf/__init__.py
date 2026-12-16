"""LDF description model and loader.

The rest of the application only sees :class:`LdfModel`; ``ldfparser`` is an
implementation detail of :mod:`bm_core.ldf.loader` and can be replaced.
"""

from bm_core.ldf.loader import LdfLoadResult, load_ldf
from bm_core.ldf.model import (
    Encoding,
    FrameDef,
    FrameKind,
    IssueSeverity,
    LdfIssue,
    LdfModel,
    LogicalValue,
    MasterDef,
    PhysicalRange,
    ScheduleDef,
    SignalDef,
    SignalPlacement,
    SlaveDef,
    Slot,
)

__all__ = [
    "Encoding",
    "FrameDef",
    "FrameKind",
    "IssueSeverity",
    "LdfIssue",
    "LdfLoadResult",
    "LdfModel",
    "LogicalValue",
    "MasterDef",
    "PhysicalRange",
    "ScheduleDef",
    "SignalDef",
    "SignalPlacement",
    "SlaveDef",
    "Slot",
    "load_ldf",
]
