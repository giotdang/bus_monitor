"""Typed, forgiving access to JSON objects for configuration files.

Errors name the field path (``networks[0].params.bitrate``) so a hand-edited
file can be fixed from the message alone.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from bm_core.types import LinVersion


class ConfigError(ValueError):
    """A configuration file cannot be read; the message names the problem and the field."""


class JsonReader:
    """Typed access to a JSON object that reports errors with the field path."""

    def __init__(self, raw: Any, path: str) -> None:
        self._present = raw is not None
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise ConfigError(f"{path or 'file'}: expected an object")
        self._raw: dict[str, Any] = raw
        self._path = path

    @property
    def path(self) -> str:
        return self._path or "file"

    @property
    def present(self) -> bool:
        """False when the object was missing or null in the file."""
        return self._present

    def items(self) -> list[tuple[str, Any]]:
        return list(self._raw.items())

    def _name(self, key: str) -> str:
        return f"{self._path}.{key}" if self._path else key

    def get(
        self, key: str, kind: type | tuple[type, ...], default: Any, nullable: bool = False
    ) -> Any:
        if key not in self._raw:
            return default
        value = self._raw[key]
        if value is None and nullable:
            return None
        # bool is an int in Python; do not accept true/false for numbers or the reverse.
        kinds = kind if isinstance(kind, tuple) else (kind,)
        if not isinstance(value, kinds) or (bool not in kinds and isinstance(value, bool)):
            names = " or ".join(k.__name__ for k in kinds)
            raise ConfigError(f"{self._name(key)}: expected {names}, got {value!r}")
        return value

    def section(self, key: str) -> JsonReader:
        return JsonReader(self._raw.get(key), self._name(key))

    def array(self, key: str) -> list[Any]:
        value = self._raw.get(key, [])
        if not isinstance(value, list):
            raise ConfigError(f"{self._name(key)}: expected a list")
        return value

    def strings(self, key: str) -> list[str]:
        items = self.array(key)
        if not all(isinstance(i, str) for i in items):
            raise ConfigError(f"{self._name(key)}: expected a list of strings")
        return items

    def ints(self, key: str) -> list[int]:
        items = self.array(key)
        if not all(isinstance(i, int) and not isinstance(i, bool) for i in items):
            raise ConfigError(f"{self._name(key)}: expected a list of integers")
        return items

    def frame_ids(self, key: str) -> list[int]:
        items = self.array(key)
        for i in items:
            if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i <= 0x3F:
                raise ConfigError(f"{self._name(key)}: frame ids must be 0..63, got {i!r}")
        return items

    def enum[E: Enum](self, key: str, enum: type[E], default: E) -> E:
        if key not in self._raw:
            return default
        return _enum_member(self._name(key), enum, self._raw[key])

    def opt_enum[E: Enum](self, key: str, enum: type[E]) -> E | None:
        value = self._raw.get(key)
        if value is None:
            return None
        return _enum_member(self._name(key), enum, value)

    def enums[E: Enum](self, key: str, enum: type[E]) -> list[E]:
        return [_enum_member(self._name(key), enum, v) for v in self.array(key)]

    def choice(self, key: str, choices: tuple[str, ...], default: str) -> str:
        value = self.get(key, str, default)
        if value not in choices:
            raise ConfigError(f"{self._name(key)}: must be one of {', '.join(choices)}")
        return str(value)

    def version(self, key: str, default: LinVersion) -> LinVersion:
        if key not in self._raw:
            return default
        try:
            return LinVersion.parse(str(self._raw[key]))
        except ValueError as exc:
            raise ConfigError(f"{self._name(key)}: {exc}") from None


def _enum_member[E: Enum](path: str, enum: type[E], value: Any) -> E:
    if isinstance(value, str) and value in enum.__members__:
        return enum[value]
    choices = ", ".join(enum.__members__)
    raise ConfigError(f"{path}: {value!r} is not one of {choices}")
