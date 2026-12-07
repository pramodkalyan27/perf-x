#!/usr/bin/env bash
set -euo pipefail

# Tear down all Azure resources provisioned for PTLC Pipeline.
RG_NAME="${1:-ptlc-rg}"

echo "Deleting resource group '${RG_NAME}' and all enclosed resources..."
az group delete --name "${RG_NAME}" --yes --no-wait
echo "Deletion initiated."
