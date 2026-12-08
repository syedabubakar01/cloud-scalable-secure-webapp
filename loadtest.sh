#!/usr/bin/env bash
# Test 4 - generate repeated CPU-heavy requests so the Auto Scaling group scales out.
# Usage: ./scripts/load_test.sh <app_url> [duration_seconds] [concurrency]
set -euo pipefail

URL="${1:?Usage: $0 <app_url> [duration_seconds] [concurrency]}"
URL="${URL%/}"
DURATION="${2:-300}"
CONCURRENCY="${3:-20}"
RESULTS="$(mktemp)"
trap 'rm -f "$RESULTS"' EXIT

echo "Sending load to $URL for ${DURATION}s with $CONCURRENCY parallel workers..."
echo "Watch the CloudWatch dashboard: CPU should cross the target and instances should be added."

END=$((SECONDS + DURATION))

worker() {
  while [ "$SECONDS" -lt "$END" ]; do
    curl -s -o /dev/null -m 30 -w '%{http_code}\n' "$URL/compute?n=100000" >> "$RESULTS" || echo "000" >> "$RESULTS"
  done
}

for _ in $(seq 1 "$CONCURRENCY"); do
  worker &
done
wait

echo
echo "HTTP status codes returned:"
sort "$RESULTS" | uniq -c
