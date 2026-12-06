#!/usr/bin/env bash
# One command: start the local stack, run a seeded simulation through the whole pipeline, and
# print the checker's report. Exit code 1 if any invariant fails. Local only (ADR 0009).
#   ./demo.sh                 Kafka and Postgres only
#   ./demo.sh --fhir          also load FHIR into HAPI (a minute or two more)
#   ./demo.sh --dashboard     also start Prometheus and Grafana (http://127.0.0.1:3000)
set -euo pipefail
cd "$(dirname "$0")"

profiles=()
flags=()
for arg in "$@"; do
  case "$arg" in
    --fhir) profiles+=(--profile fhir); flags+=(--fhir) ;;
    --dashboard) profiles+=(--profile observe); flags+=(--dashboard) ;;
    *) echo "usage: ./demo.sh [--fhir] [--dashboard]" >&2; exit 2 ;;
  esac
done

for tool in docker uv; do
  command -v "$tool" >/dev/null || { echo "$tool is needed (see README)" >&2; exit 1; }
done

docker compose ${profiles[@]+"${profiles[@]}"} up -d --wait
uv sync --locked
exec uv run late-sync demo ${flags[@]+"${flags[@]}"}
