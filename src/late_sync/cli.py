import argparse
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

from late_sync import (
    adherence,
    archive,
    checker,
    db,
    demo,
    enrol,
    fhir_io,
    figures,
    ingest,
    kafka,
    metrics,
    replay,
    report,
    simulate,
    story,
    study,
    truth,
    work,
)
from late_sync.completeness import day_window
from late_sync.config import NOT_MEDICAL, PERIOD_END, PERIOD_START, archive_dir
from late_sync.simulate import Settings


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="late-sync", description=NOT_MEDICAL)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create topics and tables, enrol the cohort's sensors")
    sub.add_parser("reset", help="empty the topics and the pipeline's tables")
    sim = sub.add_parser("simulate", help="send the seeded cohort's records to Kafka")
    sim.add_argument("--seed", type=int, default=1)
    sim.add_argument("--no-faults", action="store_true", help="every puff once, in order")
    sim.add_argument("--out", type=Path, help="where to write the truth file (default runs/seed-N)")
    ing = sub.add_parser("ingest", help="store records from Kafka in Postgres")
    ing.add_argument("--until-idle", action="store_true", help="stop when nothing new arrives")
    arc = sub.add_parser("archive", help="write every record from Kafka to Parquet files")
    arc.add_argument("--until-idle", action="store_true", help="stop when nothing new arrives")
    rep = sub.add_parser("replay", help="rebuild the tables from the archive and compare")
    rep.add_argument("--shuffle", type=int, metavar="SEED", help="apply records in a random order")
    rep.add_argument("--one-pass", action="store_true", help="one worker pass, not a day at a time")
    sub.add_parser("report", help="when data arrived: delay from puff to arrival and to confirmed")
    figs = sub.add_parser("figures", help="draw the README's two SVG pictures from the stored data")
    figs.add_argument("--out", type=Path, default=Path("docs"))
    fh = sub.add_parser("fhir", help="export adherence as FHIR, load it into HAPI, check it")
    fh.add_argument("action", choices=["export", "load", "check"])
    fh.add_argument(
        "--as-of",
        type=_as_of,
        help="export: the state as of this simulated time (a date, or a time with an offset); "
        "needs replay. Written to fhir/as-of-<day>/ unless --out is given",
    )
    fh.add_argument("--out", type=Path, help="export: write the bundles here")
    sub.add_parser("metrics", help="serve Prometheus metrics read from Postgres and Kafka")
    sto = sub.add_parser(
        "story", help="how one patient-day changed as syncs arrived (needs replay)"
    )
    sto.add_argument("--patient")
    sto.add_argument("--role", choices=["controller", "rescue"], default="rescue")
    sto.add_argument("--day", type=date.fromisoformat)
    dem = sub.add_parser("demo", help="the whole pipeline on one seeded run, then the checker")
    dem.add_argument("--seed", type=int, default=1)
    dem.add_argument("--fhir", action="store_true", help="also export, load and check FHIR")
    dem.add_argument("--dashboard", action="store_true", help="serve metrics during the run")
    stu = sub.add_parser("study", help="naive against completeness-aware adherence, in memory")
    stu.add_argument("--seeds", type=int, default=study.SEEDS)
    stu.add_argument("--out", type=Path, help="also write the picture here (a folder)")
    sub.add_parser("work", help="recompute every dirty patient-day (adherence worker)")
    adh = sub.add_parser("adherence", help="adherence over a range, from confirmed days only")
    adh.add_argument("patient_id")
    adh.add_argument("--role", choices=["controller", "rescue"], required=True)
    adh.add_argument("--from", dest="first", type=date.fromisoformat, default=PERIOD_START)
    adh.add_argument("--to", dest="last", type=date.fromisoformat, default=PERIOD_END)
    sub.add_parser("count", help="how many puffs are stored")
    chk = sub.add_parser("check", help="compare stored results with a run's truth file")
    chk.add_argument("run_dir", type=Path)
    args = p.parse_args(argv)

    if args.cmd == "init":
        kafka.create_topics()
        with db.connect() as conn:
            db.apply_schema(conn)
            sensors = enrol.sensors()
            db.load_sensors(conn, sensors)
        print(f"{len(sensors)} sensors enrolled")
    elif args.cmd == "reset":
        kafka.recreate_topics()
        with db.connect() as conn:
            db.apply_schema(conn)
            db.reset(conn)
        shutil.rmtree(archive_dir(), ignore_errors=True)
        print("topics, tables and the archive emptied")
    elif args.cmd == "simulate":
        settings = Settings.clean() if args.no_faults else Settings()
        run = simulate.plan_run(args.seed, enrol.sensors(), settings)
        out = args.out or Path("runs") / f"seed-{args.seed}"
        simulate.save_truth(run, out)
        sent = kafka.produce_at((d.key, d.value, d.arrival) for d in run.deliveries)
        print(f"sent {sent} records ({len(run.truth)} puffs, seed {args.seed}); truth in {out}")
    elif args.cmd == "ingest":
        with db.connect() as conn:
            stats = ingest.run(conn, until_idle=args.until_idle)
        print(
            f"read {stats.read} records: {stats.actuations} new puffs, {stats.syncs} new syncs, "
            f"rejected {dict(stats.rejected)}"
        )
    elif args.cmd == "archive":
        written = archive.run(until_idle=args.until_idle)
        on_disk, unique = archive.count_files_rows()
        print(f"archived {written} records this run; {on_disk} rows on disk, {unique} unique")
    elif args.cmd == "replay":
        records, steps = replay.rebuild(args.shuffle, stepped=not args.one_pass)
        with db.connect() as conn:
            rebuilt = replay.compare(conn)
        print(f"replayed {records} archived records in {steps} step(s) into schema replay")
        print(checker.format_report([checker.check_rebuild(rebuilt)]))
        return 0 if rebuilt.ok else 1
    elif args.cmd == "report":
        with db.connect() as conn:
            print(report.build(conn))
    elif args.cmd == "metrics":
        metrics.serve_forever()
    elif args.cmd == "figures":
        with db.connect() as conn:
            for path in figures.build(conn, args.out):
                print(f"wrote {path}")
    elif args.cmd == "study":
        study_rows = study.sweep(args.seeds)
        print(study.format_table(study_rows, args.seeds))
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            path = args.out / "late-data-study.svg"
            path.write_text(figures.study_svg(study_rows, args.seeds) + "\n")
            print(f"wrote {path}")
    elif args.cmd == "story":
        with db.connect() as conn:
            print(story.tell(conn, args.patient, args.role, args.day))
    elif args.cmd == "demo":
        return demo.run(main, args.seed, args.fhir, args.dashboard)
    elif args.cmd == "fhir":
        return _fhir(args.action, args.as_of, args.out)
    elif args.cmd == "work":
        with db.connect() as conn:
            w = work.run(conn)
        print(
            f"claimed {w.claimed} dirty days, wrote {w.days_written} changed days, "
            f"{w.replaced_confirmed} confirmed days replaced"
        )
    elif args.cmd == "adherence":
        with db.connect() as conn:
            rows = adherence.load(conn, args.patient_id, args.role, args.first, args.last)
        fig = adherence.summarise(args.role, args.first, args.last, rows)
        print(adherence.describe(fig))
        print(NOT_MEDICAL)
    elif args.cmd == "check":
        puffs, meta = truth.read(args.run_dir)
        with db.connect() as conn:
            results = checker.check(
                puffs,
                meta,
                db.stored_actuations(conn),
                db.rejection_counts(conn),
                days=[checker.StoredDay(*d) for d in db.stored_days(conn)],
                sensors=db.sensor_roles(conn),
                replaced_confirmed=db.replaced_confirmed_count(conn),
                rebuild=replay.compare(conn) if replay.exists(conn) else None,
            )
        print(checker.format_report(results))
        print(NOT_MEDICAL)
        return 1 if checker.failed(results) else 0
    else:
        with db.connect() as conn:
            print(f"{db.count_actuations(conn)} puffs stored. {NOT_MEDICAL}")
    return 0


def _as_of(text: str) -> datetime:
    """A date means the end of that local day; a time needs its offset."""
    try:
        if len(text) == 10:
            return day_window(date.fromisoformat(text))[1]
        t = datetime.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a date or a time with an offset: {text}") from None
    if t.tzinfo is None:
        raise argparse.ArgumentTypeError("a time needs an offset, e.g. 2026-09-15T12:00:00-04:00")
    return t


def _fhir(action: str, as_of: datetime | None = None, out: Path | None = None) -> int:
    if action == "export":
        effective = fhir_io.effective_as_of(as_of) if as_of else None
        try:
            with db.connect() as conn:
                folder, counts = fhir_io.export(conn, out, effective)
        except fhir_io.ReplayMissing as e:
            print(e, file=sys.stderr)
            return 2
        when = f" as of {effective.isoformat()} (day ends only)" if effective else ""
        print(
            f"wrote one bundle per patient to {folder}{when}; "
            f"Observations by status: {dict(counts)}"
        )
        print(NOT_MEDICAL)
        return 0
    fhir_io.wait_ready()
    if action == "load":
        n = fhir_io.load_cohort()
        m = fhir_io.load_adherence()
        print(f"loaded {n} cohort patients and {m} adherence bundles")
        return 0
    with db.connect() as conn:
        _, expected = fhir_io.build(conn)
    problems = fhir_io.check(expected)
    print("FHIR output matches the tables" if not problems else "\n".join(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
