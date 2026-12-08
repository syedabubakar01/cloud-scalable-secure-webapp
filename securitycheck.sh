#!/usr/bin/env bash
# Test 5 - confirm the database is not reachable from the internet.
# Run this from a machine OUTSIDE the VPC (your laptop).
# Usage: ./scripts/security_check.sh <db_endpoint>      (Terraform output: db_endpoint)
set -uo pipefail

HOST="${1:?Usage: $0 <db_endpoint>}"

echo "Trying to open a TCP connection to $HOST:3306 from outside the VPC..."
if timeout 8 bash -c "exec 3<>/dev/tcp/$HOST/3306" 2>/dev/null; then
  echo "FAIL: the database accepted a connection from the internet."
  exit 1
else
  echo "PASS: connection refused / timed out - the database is not publicly reachable."
fi
