"""Signal packing and value conversion (raw <-> physical <-> logical).

LIN bit order: bit offset 0 is the least significant bit of data byte 0, and
scalar signals are little-endian. Byte-array signals start on a byte boundary
and keep the byte order they have in the frame.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from lin_core.ldf.model import FrameDef, PhysicalRange, SignalDef, SignalPlacement

Value = int | float | str | bytes


@dataclass(frozen=True, slots=True)
class DecodedSignal:
    name: str
    raw: int | bytes
    physical: float | None = None
    unit: str = ""
    logical: str | None = None

    @property
    def display(self) -> str:
        """Human-readable value: logical text, else physical with unit, else raw."""
        if self.logical is not None:
            return self.logical
        if self.physical is not None:
            text = f"{self.physical:g}"
            return f"{text} {self.unit}" if self.unit else text
        if isinstance(self.raw, bytes):
            return self.raw.hex(" ").upper()
        return str(self.raw)


# --------------------------------------------------------------------- bit level


def _mask(width: int) -> int:
    return (1 << width) - 1


def extract_raw(data: bytes, offset: int, width: int) -> int:
    """Unsigned value of ``width`` bits starting at bit ``offset``."""
    if offset < 0 or width <= 0 or offset + width > len(data) * 8:
        raise ValueError(f"bits {offset}..{offset + width - 1} outside {len(data)}-byte data")
    return (int.from_bytes(data, "little") >> offset) & _mask(width)


def insert_raw(data: bytearray, offset: int, width: int, value: int) -> None:
    """Write ``value`` into ``width`` bits at ``offset`` of ``data`` (in place)."""
    if offset < 0 or width <= 0 or offset + width > len(data) * 8:
        raise ValueError(f"bits {offset}..{offset + width - 1} outside {len(data)}-byte data")
    if not 0 <= value <= _mask(width):
        raise ValueError(f"raw value {value} does not fit in {width} bits")
    whole = int.from_bytes(data, "little")
    whole = (whole & ~(_mask(width) << offset)) | (value << offset)
    data[:] = whole.to_bytes(len(data), "little")


def _byte_slice(placement: SignalPlacement) -> slice:
    if placement.offset % 8 or placement.signal.width % 8:
        raise ValueError(f"byte-array signal {placement.signal.name} is not byte aligned")
    start = placement.offset // 8
    return slice(start, start + placement.signal.width // 8)


# --------------------------------------------------------------------- conversion


def _find_range(signal: SignalDef, raw: int) -> PhysicalRange | None:
    if signal.encoding is None:
        return None
    for rng in signal.encoding.physical:
        if rng.raw_min <= raw <= rng.raw_max:
            return rng
    return None


def raw_to_value(signal: SignalDef, raw: int | bytes) -> DecodedSignal:
    if isinstance(raw, bytes) or signal.encoding is None:
        return DecodedSignal(signal.name, raw)
    for logical in signal.encoding.logical:
        if logical.raw == raw:
            return DecodedSignal(signal.name, raw, logical=logical.text)
    rng = _find_range(signal, raw)
    if rng is not None:
        physical = raw * rng.scale + rng.offset
        return DecodedSignal(signal.name, raw, physical=round(physical, 9), unit=rng.unit)
    return DecodedSignal(signal.name, raw)


def value_to_raw(signal: SignalDef, value: Value, *, raw: bool = False) -> int | bytes:
    """Convert a user value to the raw value of ``signal``.

    - ``str``: a logical value text from the signal's encoding.
    - ``int``/``float``: a physical value when the signal has a physical encoding
      (and ``raw`` is False), otherwise the raw value itself.
    - ``bytes``: the content of a byte-array signal.
    """
    if signal.is_byte_array:
        if not isinstance(value, bytes | bytearray):
            raise TypeError(f"{signal.name} is a byte array; pass bytes")
        if len(value) != signal.width // 8:
            raise ValueError(f"{signal.name} needs {signal.width // 8} bytes, got {len(value)}")
        return bytes(value)
    if isinstance(value, bytes | bytearray):
        raise TypeError(f"{signal.name} is a scalar signal; bytes are not accepted")
    if isinstance(value, str):
        return _logical_to_raw(signal, value)
    if isinstance(value, bool):
        value = int(value)
    ranges = signal.encoding.physical if signal.encoding is not None else ()
    if raw or not ranges:
        if isinstance(value, float) and not value.is_integer():
            raise ValueError(f"raw value for {signal.name} must be an integer, got {value}")
        result = int(value)
    else:
        result = _physical_to_raw(signal, float(value), ranges)
    if not 0 <= result <= _mask(signal.width):
        raise ValueError(f"{signal.name}: raw value {result} does not fit in {signal.width} bits")
    return result


def _logical_to_raw(signal: SignalDef, text: str) -> int:
    if signal.encoding is not None:
        for logical in signal.encoding.logical:
            if logical.text == text:
                return logical.raw
        choices = ", ".join(repr(v.text) for v in signal.encoding.logical)
    else:
        choices = ""
    raise ValueError(f"{signal.name}: unknown logical value {text!r}; choices: {choices or 'none'}")


def _physical_to_raw(signal: SignalDef, value: float, ranges: tuple[PhysicalRange, ...]) -> int:
    for rng in ranges:
        if rng.scale == 0:
            continue
        candidate = round((value - rng.offset) / rng.scale)
        if rng.raw_min <= candidate <= rng.raw_max:
            return candidate
    limits = ", ".join(
        f"{r.raw_min * r.scale + r.offset:g}..{r.raw_max * r.scale + r.offset:g} {r.unit}".strip()
        for r in ranges
    )
    raise ValueError(f"{signal.name}: physical value {value:g} out of range ({limits})")


# --------------------------------------------------------------------- frames


def initial_data(frame: FrameDef) -> bytes:
    """Frame payload built from every signal's init value (unused bits are 0)."""
    data = bytearray(frame.length)
    for placement in frame.signals:
        init = placement.signal.init
        if isinstance(init, tuple):
            data[_byte_slice(placement)] = bytes(init)
        else:
            insert_raw(data, placement.offset, placement.signal.width, init)
    return bytes(data)


def decode(frame: FrameDef, data: bytes) -> list[DecodedSignal]:
    """Decode the signals of ``frame`` that lie completely inside ``data``."""
    decoded: list[DecodedSignal] = []
    for placement in frame.signals:
        signal = placement.signal
        if placement.offset + signal.width > len(data) * 8:
            continue  # response shorter than the LDF frame
        raw: int | bytes
        if signal.is_byte_array:
            raw = bytes(data[_byte_slice(placement)])
        else:
            raw = extract_raw(data, placement.offset, signal.width)
        decoded.append(raw_to_value(signal, raw))
    return decoded


def encode(
    frame: FrameDef,
    values: Mapping[str, Value],
    base: bytes | None = None,
    *,
    raw: bool = False,
) -> bytes:
    """Payload of ``frame`` with ``values`` applied.

    Signals not named in ``values`` keep their content from ``base`` (or their
    init value when ``base`` is None).
    """
    placements = {p.signal.name: p for p in frame.signals}
    unknown = set(values) - set(placements)
    if unknown:
        raise KeyError(f"frame {frame.name} has no signal(s): {', '.join(sorted(unknown))}")
    if base is None:
        data = bytearray(initial_data(frame))
    elif len(base) != frame.length:
        raise ValueError(f"frame {frame.name} is {frame.length} bytes, base has {len(base)}")
    else:
        data = bytearray(base)
    for name, value in values.items():
        placement = placements[name]
        converted = value_to_raw(placement.signal, value, raw=raw)
        if isinstance(converted, bytes):
            data[_byte_slice(placement)] = converted
        else:
            insert_raw(data, placement.offset, placement.signal.width, converted)
    return bytes(data)
