#!/usr/bin/env bash
set -euo pipefail

# Headless JMeter runner helper that executes a JMX plan and builds an HTML dashboard.
JMX_FILE="${1:?Usage: run_jmeter.sh <jmx_file> <results_dir> [extra jmeter args...]}"
RESULTS_DIR="${2:?Usage: run_jmeter.sh <jmx_file> <results_dir> [extra jmeter args...]}"
shift 2

mkdir -p "${RESULTS_DIR}/html-report"
JTL_FILE="${RESULTS_DIR}/results.jtl"

jmeter -n \
  -t "${JMX_FILE}" \
  -l "${JTL_FILE}" \
  -e -o "${RESULTS_DIR}/html-report" \
  -Jjtl_path="${JTL_FILE}" \
  "$@"
