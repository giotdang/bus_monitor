"""LDF description model and loader.

The rest of the application only sees :class:`LdfModel`; ``ldfparser`` is an
implementation detail of :mod:`lin_core.ldf.loader` and can be replaced.
"""

from lin_core.ldf.loader import LdfLoadResult, load_ldf
from lin_core.ldf.model import (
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
