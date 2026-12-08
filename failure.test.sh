#!/usr/bin/env bash
# Test 3 - terminate one application instance and confirm the service stays available.
# Usage: ./scripts/failure_test.sh <app_url> <asg_name>
#   (both values are Terraform outputs: app_url, asg_name)
set -euo pipefail

URL="${1:?Usage: $0 <app_url> <asg_name>}"
ASG="${2:?Usage: $0 <app_url> <asg_name>}"
URL="${URL%/}"

echo "Instances currently in $ASG:"
aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "$ASG" \
  --query 'AutoScalingGroups[0].Instances[].[InstanceId,AvailabilityZone,LifecycleState,HealthStatus]' \
  --output table

VICTIM="$(aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "$ASG" \
  --query 'AutoScalingGroups[0].Instances[?LifecycleState==`InService`].InstanceId | [0]' --output text)"

echo "Terminating $VICTIM (the Auto Scaling group should launch a replacement)..."
aws autoscaling terminate-instance-in-auto-scaling-group \
  --instance-id "$VICTIM" --no-should-decrement-desired-capacity >/dev/null

OK=0
FAIL=0
for i in $(seq 1 90); do
  CODE="$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$URL/health" || true)"
  if [ "$CODE" = "200" ]; then OK=$((OK + 1)); else FAIL=$((FAIL + 1)); fi
  printf '%3ss  HTTP %s\n' "$i" "$CODE"
  sleep 2
done

echo
echo "Requests served: $OK ok, $FAIL failed (a few failures right at the start are normal while"
echo "the load balancer's health check notices the missing instance)."
echo "Instances now:"
aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "$ASG" \
  --query 'AutoScalingGroups[0].Instances[].[InstanceId,AvailabilityZone,LifecycleState,HealthStatus]' \
  --output table
