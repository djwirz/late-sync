import argparse
import sys

from late_sync import db, enrol, ingest, kafka
from late_sync.config import NOT_MEDICAL
from late_sync.simulate import records_for


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="late-sync", description=NOT_MEDICAL)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create topics and tables, enrol the cohort's sensors")
    sim = sub.add_parser("simulate", help="send the seeded cohort's puffs to Kafka")
    sim.add_argument("--seed", type=int, default=1)
    ing = sub.add_parser("ingest", help="store records from Kafka in Postgres")
    ing.add_argument("--until-idle", action="store_true", help="stop when nothing new arrives")
    sub.add_parser("count", help="how many puffs are stored")
    args = p.parse_args(argv)

    if args.cmd == "init":
        kafka.create_topics()
        with db.connect() as conn:
            db.apply_schema(conn)
            sensors = enrol.sensors()
            db.load_sensors(conn, sensors)
        print(f"{len(sensors)} sensors enrolled")
    elif args.cmd == "simulate":
        sent = kafka.produce(r for s in enrol.sensors() for r in records_for(s, args.seed))
        print(f"sent {sent} puffs (seed {args.seed})")
    elif args.cmd == "ingest":
        with db.connect() as conn:
            read, stored = ingest.run(conn, until_idle=args.until_idle)
        print(f"read {read} records, stored {stored} new")
    else:
        with db.connect() as conn:
            print(f"{db.count_actuations(conn)} puffs stored. {NOT_MEDICAL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
