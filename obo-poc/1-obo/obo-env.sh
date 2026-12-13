# shellcheck shell=bash
# Shared variables for the OBO proof of concept.
# Load into the current shell (do not execute):  source ./obo-env.sh
# Your environment values live in obo-env.local.sh (gitignored). Copy obo-env.local.example.sh to start.
# Intentionally no "set -euo pipefail": this file is sourced into an interactive shell.

OBO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ ! -f "${OBO_DIR}/obo-env.local.sh" ]; then
  echo "Missing ${OBO_DIR}/obo-env.local.sh. Copy obo-env.local.example.sh to obo-env.local.sh and fill in your values." >&2
  return 1 2>/dev/null || exit 1
fi
# shellcheck source=/dev/null
source "${OBO_DIR}/obo-env.local.sh"

export SUBSCRIPTION_ID="${AZURE_SUBSCRIPTION_ID:-$(az account show --query id -o tsv)}"  # current az login unless set

# Foundry data plane (agents, toolboxes, blueprints) - token resource https://ai.azure.com
export PROJ="https://${FOUNDRY_ACCOUNT}.services.ai.azure.com/api/projects/${FOUNDRY_PROJECT}"
# Azure Resource Manager (project connections) - token resource https://management.azure.com
export ARM="https://management.azure.com/subscriptions/${SUBSCRIPTION_ID}/resourceGroups/${RESOURCE_GROUP}/providers/Microsoft.CognitiveServices/accounts/${FOUNDRY_ACCOUNT}/projects/${FOUNDRY_PROJECT}"
export FOUNDRY_RESOURCE="https://ai.azure.com"

# Git Bash on Windows rewrites arguments that start with "/" into Windows paths; disable that.
export MSYS_NO_PATHCONV=1

# Render the request payloads (*.json with ${VAR} placeholders) into gitignored *.local.json copies
# that the az rest commands in README.md send:  render_payloads
render_payloads() {
  local f
  for f in conn toolbox agent blueprint-permissions; do
    envsubst < "${OBO_DIR}/${f}.json" > "${OBO_DIR}/${f}.local.json" || return 1
    echo "wrote ${f}.local.json"
  done
}

az account set --subscription "${SUBSCRIPTION_ID}"