"""The one-command demo: the existing commands, in order, on one seeded run (spec 13, criterion 1).

It calls the same `main()` as the shell does, so there is no second copy of any step. The exit
code is the checker's: 1 if any invariant fails.
"""

import contextlib
import threading
from collections.abc import Callable

from late_sync import metrics
from late_sync.config import metrics_addr, metrics_port

Main = Callable[[list[str]], int]


def steps(seed: int, fhir: bool = False) -> list[list[str]]:
    run_dir = f"runs/seed-{seed}"
    out = [
        ["init"],
        ["reset"],
        ["simulate", "--seed", str(seed)],
        ["ingest", "--until-idle"],
        ["archive", "--until-idle"],
        ["work"],
        ["replay"],
        ["check", run_dir],
        ["report"],
        ["story"],
    ]
    if fhir:
        out += [["fhir", "export"], ["fhir", "load"], ["fhir", "check"]]
    return out


def run(main: Main, seed: int = 1, fhir: bool = False, dashboard: bool = False) -> int:
    collector = metrics.start() if dashboard else None
    if collector is not None:
        print(
            f"metrics at http://{metrics_addr()}:{metrics_port()}/metrics (Grafana: 127.0.0.1:3000)"
        )
    result = 0
    try:
        for argv in steps(seed, fhir):
            print(f"\n$ late-sync {' '.join(argv)}", flush=True)
            rc = main(argv)
            if rc != 0:
                result = rc  # a failed invariant is reported at the end, after the report
                if argv[0] != "check":
                    return rc  # any other failed step: stop
        if collector is not None:
            print("\nThe run is done; metrics keep serving. Ctrl-C to stop.", flush=True)
            with contextlib.suppress(KeyboardInterrupt):
                threading.Event().wait()
    finally:
        if collector is not None:
            collector.close()
    return result
