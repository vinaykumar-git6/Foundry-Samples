// Idea-to-Delivery prototype on Azure Container Apps.
// Subscription scope so `what-if` works before the resource group exists.
targetScope = 'subscription'

@description('Short name used in resource names (lowercase letters/digits).')
@maxLength(12)
param name string = 'idea2dlv'

@description('Region for the new resources. Defaults to the deployment location.')
param location string = deployment().location

param resourceGroupName string = 'rg-${name}'

@description('Existing Microsoft Foundry (AIServices) account the app calls.')
param foundryAccountName string

@description('Resource group of the existing Foundry account.')
param foundryResourceGroup string

@description('Foundry project endpoint, e.g. https://<account>.services.ai.azure.com/api/projects/<project>')
param foundryProjectEndpoint string

param modelDeploymentName string

@description('CIDR ranges allowed to call the API (prototype has no end-user auth yet). Example: ["203.0.113.10/32"]')
@minLength(1)
param allowedIpRanges array

@description('Container image to run. Leave empty on the first deployment (before the image is built).')
param containerImage string = ''

@description('Comma-separated gates that may auto-approve when a stage has no findings, e.g. "product_owner".')
param autoApproveGates string = ''

param tags object = {
  project: 'idea-to-delivery'
  environment: 'prototype'
}

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
  tags: tags
}

module app 'modules/app.bicep' = {
  name: 'idea2delivery-app'
  scope: rg
  params: {
    name: name
    location: location
    tags: tags
    foundryProjectEndpoint: foundryProjectEndpoint
    modelDeploymentName: modelDeploymentName
    allowedIpRanges: allowedIpRanges
    containerImage: containerImage
    autoApproveGates: autoApproveGates
  }
}

module foundryAccess 'modules/foundry-role.bicep' = {
  name: 'idea2delivery-foundry-access'
  scope: resourceGroup(foundryResourceGroup)
  params: {
    foundryAccountName: foundryAccountName
    principalId: app.outputs.workerPrincipalId
  }
}

output resourceGroupName string = rg.name
output acrName string = app.outputs.acrName
output acrLoginServer string = app.outputs.acrLoginServer
output apiAppName string = app.outputs.apiAppName
output appUrl string = app.outputs.appUrl
output storageAccountName string = app.outputs.storageAccountName
output schedulerEndpoint string = app.outputs.schedulerEndpoint
output taskHubDashboardUrl string = app.outputs.taskHubDashboardUrl
