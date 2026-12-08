"""Helpers that write small LDF files for tests."""

from pathlib import Path

HEADER = """LIN_description_file;
LIN_protocol_version = "1.3";
LIN_language_version = "1.3";
LIN_speed = 19.2 kbps;
"""


def write_ldf(path: Path, body: str) -> Path:
    path.write_text(HEADER + body, encoding="utf-8")
    return path


def generated_ldf(n_frames: int, signals_per_frame: int) -> str:
    """An LDF with n_frames 8-byte frames, each holding signals_per_frame 8-bit signals."""
    sigs, frames, slots = [], [], []
    for f in range(n_frames):
        names = [f"S{f}_{s}" for s in range(signals_per_frame)]
        sigs += [f"  {n}: 8, 0, M, S;" for n in names]
        body = "\n".join(f"    {n}, {8 * i};" for i, n in enumerate(names))
        frames.append(f"  F{f}: {f}, M, 8 {{\n{body}\n  }}")
        slots.append(f"    F{f} delay 10 ms;")
    return (
        "Nodes {\n  Master: M, 5 ms, 0.1 ms;\n  Slaves: S;\n}\n"
        "Signals {\n" + "\n".join(sigs) + "\n}\n"
        "Frames {\n" + "\n".join(frames) + "\n}\n"
        "Schedule_tables {\n  All {\n" + "\n".join(slots) + "\n  }\n}\n"
    )
