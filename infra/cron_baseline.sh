#!/usr/bin/env bash
set -euo pipefail

# Scheduled baseline run trigger script for cron.
API_URL="${API_BASE_URL:-http://localhost:8000}"
HAR1="${PTLC_SCHEDULED_HAR1:-/opt/ptlc/sample_data/demo_shop_har1.json}"
HAR2="${PTLC_SCHEDULED_HAR2:-/opt/ptlc/sample_data/demo_shop_har2.json}"
RECIPIENTS="${PTLC_SCHEDULED_EMAILS:-perf-team@example.org}"

PREP_JSON=$(curl -fsS -X POST "${API_URL}/api/v1/runs/prepare" \
  -F "har1=@${HAR1}" \
  -F "har2=@${HAR2}" \
  -F "workload_preset=load" \
  -F "baseline_mode=pinned" \
  -F "email_recipients=${RECIPIENTS}")

RUN_ID=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["run_id"])' <<< "${PREP_JSON}")
curl -fsS -X POST "${API_URL}/api/v1/runs/${RUN_ID}/trigger" -H "Content-Type: application/json" -d '{}'
echo ""
echo "Triggered scheduled baseline run ${RUN_ID}"
