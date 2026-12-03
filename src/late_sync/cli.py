import argparse
import sys
from datetime import date
from pathlib import Path

from late_sync import adherence, checker, db, enrol, ingest, kafka, simulate, truth, work
from late_sync.config import NOT_MEDICAL, PERIOD_END, PERIOD_START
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
        print("topics and tables emptied")
    elif args.cmd == "simulate":
        settings = Settings.clean() if args.no_faults else Settings()
        run = simulate.plan_run(args.seed, enrol.sensors(), settings)
        out = args.out or Path("runs") / f"seed-{args.seed}"
        simulate.save_truth(run, out)
        sent = kafka.produce((d.key, d.value) for d in run.deliveries)
        print(f"sent {sent} records ({len(run.truth)} puffs, seed {args.seed}); truth in {out}")
    elif args.cmd == "ingest":
        with db.connect() as conn:
            stats = ingest.run(conn, until_idle=args.until_idle)
        print(
            f"read {stats.read} records: {stats.actuations} new puffs, {stats.syncs} new syncs, "
            f"rejected {dict(stats.rejected)}"
        )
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
            )
        print(checker.format_report(results))
        print(NOT_MEDICAL)
        return 1 if checker.failed(results) else 0
    else:
        with db.connect() as conn:
            print(f"{db.count_actuations(conn)} puffs stored. {NOT_MEDICAL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
