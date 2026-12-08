#!/usr/bin/env bash
# Delete everything at the end of a working session to avoid charges
# (the NAT gateway, load balancer and Multi-AZ database are billed by the hour).
# Re-create later with: terraform -chdir=terraform apply
set -euo pipefail

cd "$(dirname "$0")/../terraform"
read -r -p "This destroys ALL resources of this project. Type 'destroy' to continue: " ANSWER
[ "$ANSWER" = "destroy" ] || { echo "Aborted."; exit 1; }
terraform destroy
