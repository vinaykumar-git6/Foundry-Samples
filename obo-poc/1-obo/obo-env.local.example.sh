# Copy to obo-env.local.sh (gitignored) and fill in your values. Sourced by obo-env.sh.
# Keep the simple form export NAME="value": obo-helpers.ps1 reads this file too.

export TENANT_ID="<tenant-id>"                         # Microsoft Entra tenant ID
export RESOURCE_GROUP="<resource-group>"               # resource group of the Foundry account
export FOUNDRY_ACCOUNT="<foundry-account>"             # Foundry account (resource) name
export FOUNDRY_PROJECT="<foundry-project>"             # Foundry project name

export AGENT_NAME="<agent-name>"                       # prompt agent to create (step 2)
export AGENT_IDENTITY_ID="<agent-identity-id>"         # agent identity principal ID (output of step 2)
export BLUEPRINT_CLIENT_ID="<blueprint-client-id>"     # agent blueprint client ID (output of step 2)
export BLUEPRINT_NAME="<blueprint-name>"               # managed blueprint name (output of step 2)
export CLIENT_APP_NAME="<client-app-name>"             # display name of the test client app (step 4)
export CLIENT_APP_ID="<client-app-id>"                 # client ID of the test client app (output of step 4)

export API_APP_ID="<api-app-id>"                       # client ID of the MCP API app registration
export API_SP_ID="<api-sp-object-id>"                  # object ID of its service principal
export TOOLS_READ_SCOPE_ID="<tools-read-scope-id>"     # ID of its delegated scope tools.read
export AZUREML_SP_ID="<azureml-sp-object-id>"          # object ID of the Azure Machine Learning Services service principal in your tenant
export APIM_MCP_URL="<apim-gateway-url>/learn-mcp/api/mcp"  # MCP URL in APIM (also the API's Application ID URI here)
export MCP_API_NAME="<mcp-api-name>"                   # APIM API ID of the MCP server (gateway log queries)
export LOG_WORKSPACE="<log-analytics-workspace>"       # Log Analytics workspace with the APIM gateway logs

export TOOLBOX_NAME="<toolbox-name>"                   # toolbox to create (step 8)
export TOOLBOX_CONNECTION_NAME="<toolbox-connection-name>"  # connection agent -> toolbox (step 9)
export OBO_CONNECTION_NAME="<obo-connection-name>"     # connection toolbox -> APIM, AgentOnBehalfOfUser (step 7)