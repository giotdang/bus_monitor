"""Several database files on one network, merged in list order (DB-03, DB-05).

The file listed first wins when two files define the same frame key; the
duplicate is reported as a warning, not an error, because overlapping DBC
files are common in practice.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import PurePath

from bm_core.codec import DecodedSignal, Value
from bm_core.db.base import (
    DatabaseIssue,
    DatabaseLoadError,
    FrameInfo,
    FrameKey,
    IssueLevel,
    SignalDatabase,
    format_key,
)
from bm_core.db.dbc import DbcDatabase
from bm_core.db.ldf_db import LdfDatabase
from bm_core.network import DATABASE_EXTENSIONS, BusKind, NetworkDef


class MergedDatabase:
    def __init__(
        self,
        kind: BusKind,
        parts: Sequence[SignalDatabase],
        load_issues: Sequence[DatabaseIssue] = (),
    ) -> None:
        self.kind = kind
        self.parts: tuple[SignalDatabase, ...] = tuple(parts)
        self.load_issues: tuple[DatabaseIssue, ...] = tuple(load_issues)  # files that failed
        self.source = ", ".join(PurePath(p.source).name for p in self.parts)
        self._owner: dict[FrameKey, SignalDatabase] = {}
        warnings: list[DatabaseIssue] = []
        for part in self.parts:
            for info in part.frames():
                first = self._owner.get(info.key)
                if first is None:
                    self._owner[info.key] = part
                    continue
                kept, dropped = PurePath(first.source).name, PurePath(part.source).name
                warnings.append(
                    DatabaseIssue(
                        part.source,
                        IssueLevel.WARNING,
                        f"ID {format_key(info.key)} is defined in {kept} and {dropped}; "
                        f"using {kept}",
                    )
                )
        own = [i for p in self.parts for i in p.issues]
        self.issues: tuple[DatabaseIssue, ...] = (*load_issues, *own, *warnings)

    def frame(self, key: FrameKey) -> FrameInfo | None:
        part = self._owner.get(key)
        return None if part is None else part.frame(key)

    def decode(self, key: FrameKey, data: bytes) -> list[DecodedSignal]:
        part = self._owner.get(key)
        return [] if part is None else part.decode(key, data)

    def encode(
        self, key: FrameKey, values: Mapping[str, Value], base: bytes | None = None
    ) -> bytes:
        part = self._owner.get(key)
        if part is None:
            raise KeyError(f"no frame {format_key(key)} in {self.source or 'the databases'}")
        return part.encode(key, values, base)

    def frames(self) -> Iterable[FrameInfo]:
        for key, part in self._owner.items():
            info = part.frame(key)
            if info is not None:
                yield info


def load_database_file(path: str) -> SignalDatabase:
    """Read one file by its extension; raises :class:`DatabaseLoadError`."""
    suffix = PurePath(path).suffix.lower()
    if suffix == ".dbc":
        return DbcDatabase.load(path)
    if suffix == ".ldf":
        return LdfDatabase.load(path)
    raise DatabaseLoadError(
        DatabaseIssue(path, IssueLevel.ERROR, f"unsupported database file type {suffix!r}")
    )


def load_network_database(
    net: NetworkDef, *, preloaded: Mapping[str, SignalDatabase] | None = None
) -> MergedDatabase:
    """Every database file of ``net``; a file that fails is reported, the others are used."""
    parts: list[SignalDatabase] = []
    issues: list[DatabaseIssue] = []
    wanted = DATABASE_EXTENSIONS[net.kind]
    for path in net.databases:
        if PurePath(path).suffix.lower() != wanted:  # DB-01: an LDF never decodes CAN
            issues.append(
                DatabaseIssue(
                    path, IssueLevel.ERROR, f"a {net.kind.value} network needs {wanted} files"
                )
            )
            continue
        if preloaded is not None and path in preloaded:
            parts.append(preloaded[path])
            continue
        try:
            parts.append(load_database_file(path))
        except DatabaseLoadError as exc:
            issues.append(exc.issue)
    return MergedDatabase(net.kind, parts, issues)
