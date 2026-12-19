"""Run a .bmcfg measurement without the GUI and print what happens (hardware tests).

    python tools/run_config.py --list                         # channel ids for a .bmcfg
    python tools/run_config.py bench.bmcfg --seconds 600      # connect, start, run, report
    python tools/run_config.py bench.bmcfg --schedule Normal  # LIN masters run this table

What it does:

- connects every enabled network and prints the connect report (a network that
  fails, e.g. a channel CANoe holds, is listed and the others run on);
- starts; LIN master networks run the chosen schedule (``--schedule``, else the
  one saved in the file, else the first of the LDF); CAN networks switch on the
  saved Send rows that are enabled and have a cycle time;
- prints one line per network every second: frames Rx/Tx, errors, state;
- at the end prints LIN schedule jitter (p50/p99/max), CAN cycle lateness
  (mean/p99/max) and the events drained per network;
- always stops and disconnects, also on Ctrl+C.

Paste the whole output back when reporting a hardware test.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass

from bm_app.measurement import Measurement, NetworkRuntime
from bm_app.registry import NetworkSetupError, scan_channels
from bm_core.can import CanTx
from bm_core.config import ConfigError, MeasurementConfig, load_config
from bm_core.network import BusKind, LinParams
from bm_core.scheduler import JitterSummary
from bm_core.types import BusEvent, Direction, Role

DRAIN_PERIOD_S = 0.05


@dataclass
class _Counts:
    rx: int = 0
    tx: int = 0
    errors: int = 0
    events: int = 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.list:
        return _list_channels()
    if args.config is None:
        print("give a .bmcfg file (or --list)")
        return 2
    try:
        loaded = load_config(args.config)
    except ConfigError as exc:
        print(f"Cannot load {args.config}: {exc}")
        return 2
    for issue in loaded.issues:
        print(f"Config: {issue.message}")
    return _run(loaded.config, args.seconds, args.schedule)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("config", nargs="?", help="measurement configuration (.bmcfg)")
    parser.add_argument("--seconds", type=float, default=10.0, help="how long to run")
    parser.add_argument("--schedule", help="LIN schedule table for master networks")
    parser.add_argument("--list", action="store_true", help="list channels and their ids")
    return parser


def _list_channels() -> int:
    result = scan_channels()
    for backend, message in sorted(result.errors.items()):
        print(f"{backend}: scan problem: {message}")
    for c in result.channels:
        kinds = "+".join(sorted(k.value for k in c.bus_kinds))
        extra = " FD" if c.fd_capable else ""
        state = " (in use)" if c.in_use else (" (active)" if c.active else "")
        print(f"{c.backend} {c.channel_id}: {c.device} [{kinds}{extra}]{state}")
    return 0


def _run(config: MeasurementConfig, seconds: float, schedule: str | None) -> int:
    measurement = Measurement(config)
    counts: dict[int, _Counts] = {}
    cyclic_rows: list[tuple[NetworkRuntime, int, str]] = []
    runtimes: list[NetworkRuntime] = []
    code = 0
    try:
        try:
            report = measurement.connect()
        except NetworkSetupError as exc:
            print(f"Configuration refused: {exc}")
            return 2
        _print_report("Connect", measurement, report.failed, report.warnings)
        if not measurement.networks:
            print("No network connected.")
            return 1
        try:
            _check_schedules(measurement, config, schedule)
        except ValueError as exc:
            print(exc)
            return 2
        started = measurement.start()
        new_failures = {k: v for k, v in started.failed.items() if k not in report.failed}
        _print_report("Start", measurement, new_failures, started.warnings)
        _start_traffic(measurement, config, schedule, cyclic_rows)
        counts = {nid: _Counts() for nid in measurement.networks}
        deadline = time.monotonic() + seconds
        next_line = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            time.sleep(DRAIN_PERIOD_S)
            _count(measurement.drain(), counts)
            if time.monotonic() >= next_line:
                next_line += 1.0
                _print_status(measurement, counts)
        _count(measurement.drain(), counts)
        _print_status(measurement, counts)
    except KeyboardInterrupt:
        print("Interrupted.")
        code = 130
    finally:
        runtimes = list(measurement.networks.values())  # disconnect forgets them
        _shutdown(measurement)
    _print_summary(runtimes, counts, cyclic_rows)
    return code


def _print_report(
    step: str, measurement: Measurement, failed: dict[int, str], warnings: dict[int, str]
) -> None:
    names = {n.id: n.name for n in measurement.config.networks}
    for nid, message in sorted(failed.items()):
        print(f"{step}: {names.get(nid, nid)} FAILED: {message}")
    for nid, message in sorted(warnings.items()):
        print(f"{step}: {names.get(nid, nid)} warning: {message}")
    if step == "Connect":
        ok = ", ".join(r.name for r in measurement.networks.values()) or "none"
        print(f"Connect: connected {ok}")


def _schedule_for(
    runtime: NetworkRuntime, config: MeasurementConfig, wanted: str | None
) -> str | None:
    """Name of the table a LIN master runs, None for slaves and LIN without LDF."""
    params = runtime.definition.params
    if not isinstance(params, LinParams) or params.role is not Role.MASTER:
        return None
    if runtime.ldf is None or not runtime.ldf.schedules:
        return None
    if wanted is not None:
        return wanted
    state = config.lin_state.get(runtime.id)
    if state is not None and state.schedule in runtime.ldf.schedules:
        return state.schedule
    return next(iter(runtime.ldf.schedules))


def _check_schedules(
    measurement: Measurement, config: MeasurementConfig, wanted: str | None
) -> None:
    for runtime in measurement.lin_runtimes():
        name = _schedule_for(runtime, config, wanted)
        if name is not None and runtime.ldf is not None and name not in runtime.ldf.schedules:
            known = ", ".join(runtime.ldf.schedules)
            raise ValueError(f"{runtime.name}: no schedule {name!r} (LDF has: {known})")


def _start_traffic(
    measurement: Measurement,
    config: MeasurementConfig,
    wanted: str | None,
    cyclic_rows: list[tuple[NetworkRuntime, int, str]],
) -> None:
    for runtime in measurement.networks.values():
        if runtime.kind is BusKind.LIN:
            name = _schedule_for(runtime, config, wanted)
            if name is not None and runtime.scheduler is not None and runtime.ldf is not None:
                runtime.scheduler.run(runtime.ldf.schedules[name])
                print(f"{runtime.name}: running schedule {name}")
            continue
        cyclic = runtime.cyclic
        if cyclic is None:
            continue
        for row in config.can_send.get(runtime.id, ()):
            if not (row.enabled and row.cycle_ms > 0):
                continue
            tx = CanTx(row.can_id, row.data, extended=row.extended, fd=row.fd, brs=row.brs)
            handle = cyclic.add(tx, row.cycle_ms)
            label = f"0x{row.can_id:X}" + (f" {row.name}" if row.name else "")
            cyclic_rows.append((runtime, handle, label))
            print(f"{runtime.name}: cyclic {label} every {row.cycle_ms} ms")


def _count(events: list[BusEvent], counts: dict[int, _Counts]) -> None:
    for e in events:
        c = counts.get(e.network)
        if c is None:
            continue
        c.events += 1
        if e.is_error:
            c.errors += 1
        elif e.kind.name == "FRAME":
            if e.direction is Direction.TX:
                c.tx += 1
            else:
                c.rx += 1


def _print_status(measurement: Measurement, counts: dict[int, _Counts]) -> None:
    for nid, runtime in measurement.networks.items():
        c = counts.get(nid, _Counts())
        error = f" ({runtime.last_error})" if runtime.last_error else ""
        print(
            f"{runtime.name}: rx {c.rx} tx {c.tx} errors {c.errors} "
            f"state {runtime.state.name}{error}"
        )


def _shutdown(measurement: Measurement) -> None:
    try:
        measurement.stop()
    except Exception as exc:
        print(f"Stop: {exc}")
    try:
        measurement.disconnect()
    except Exception as exc:
        print(f"Disconnect: {exc}")
    print("Disconnected.")


def _fmt(summary: JitterSummary | None, *, middle: str) -> str:
    if summary is None:
        return "no samples"
    mid = summary.p50_us if middle == "p50" else summary.mean_us
    return (
        f"{middle} {mid:.0f} µs, p99 {summary.p99_us:.0f} µs, max {summary.max_us:.0f} µs "
        f"({summary.count} samples, {summary.resyncs} resyncs)"
    )


def _print_summary(
    runtimes: list[NetworkRuntime],
    counts: dict[int, _Counts],
    cyclic_rows: list[tuple[NetworkRuntime, int, str]],
) -> None:
    print("Summary:")
    for runtime in runtimes:
        if runtime.scheduler is not None and runtime.scheduler.stats.summary() is not None:
            jitter = _fmt(runtime.scheduler.stats.summary(), middle="p50")
            print(f"{runtime.name}: schedule jitter {jitter}")
    for runtime, handle, label in cyclic_rows:
        assert runtime.cyclic is not None
        summary = runtime.cyclic.stats(handle).summary()
        print(f"{runtime.name}: cyclic {label} lateness {_fmt(summary, middle='mean')}")
    for runtime in runtimes:
        print(f"{runtime.name}: {counts.get(runtime.id, _Counts()).events} events drained")


if __name__ == "__main__":
    sys.exit(main())
