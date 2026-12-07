#!/usr/bin/env bash
set -euo pipefail

# Deploy PTLC Pipeline Azure free-tier infrastructure (B1s VM, Blob Storage, Key Vault, App Insights, Budget Alert).
RG_NAME="${1:-ptlc-rg}"
LOCATION="${2:-eastus}"
SSH_KEY_PATH="${3:-$HOME/.ssh/id_rsa.pub}"
BUDGET_EMAIL="${4:?Usage: ./azure_deploy.sh <rg> <location> <ssh_pub_key_path> <budget_alert_email>}"

SSH_PUB_KEY="$(cat "${SSH_KEY_PATH}")"
BUDGET_START="$(date -u +%Y-%m-01)"

az group create --name "${RG_NAME}" --location "${LOCATION}"

DEPLOY_OUT=$(az deployment group create \
  --resource-group "${RG_NAME}" \
  --template-file "$(dirname "$0")/main.bicep" \
  --parameters \
    sshPublicKey="${SSH_PUB_KEY}" \
    budgetAlertEmail="${BUDGET_EMAIL}" \
    budgetStartDate="${BUDGET_START}" \
  --query "properties.outputs" -o json)

KV_NAME=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["keyVaultName"]["value"])' <<< "${DEPLOY_OUT}")
VM_IP=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["vmPublicIp"]["value"])' <<< "${DEPLOY_OUT}")

echo "Provisioned Key Vault: ${KV_NAME} | VM Public IP: ${VM_IP}"
echo "Store secrets in Key Vault without putting them in source control:"
echo "  az keyvault secret set --vault-name ${KV_NAME} --name GITHUB-TOKEN --value \"<your-token>\""
echo "  az keyvault secret set --vault-name ${KV_NAME} --name SMTP-PASSWORD --value \"<your-app-pass>\""
echo "  az keyvault secret set --vault-name ${KV_NAME} --name PTLC-WEBHOOK-TOKEN --value \"<your-webhook-secret>\""
